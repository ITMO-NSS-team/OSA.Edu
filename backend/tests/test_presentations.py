from __future__ import annotations

import asyncio
from dataclasses import replace
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import httpx
import pymupdf
from fastapi import FastAPI

from backend.app.llm.client import InvalidModelResponse, ModelHttpError, _gemini, _openrouter, ask_structured_json
from backend.app.presentations.config import Settings
from backend.app.presentations.criteria import load_profile
from backend.app.presentations.evidence import evidence_for_model, image_context, validate_evidence
from backend.app.presentations.extraction import extract_snapshot, validate_pdf
from backend.app.presentations.models import Evidence, Fact, NumericTable, PresentationResult
from backend.app.presentations.numeric import audit_numeric_table
from pydantic import ValidationError
from backend.app.presentations.pipeline import PIPELINE_REVISION, PresentationPipeline
from backend.app.presentations.queue import PresentationQueue
from backend.app.presentations.reporting import report_to_pdf
from backend.app.presentations.router import get_queue, router
from backend.app.presentations.scoring import calculate_score
from backend.app.util import empty_usage
from scripts.evaluate_presentations import SourceCache


def make_pdf(path, count=2, *, rotated=False, image_only=False):
    with pymupdf.open() as document:
        for number in range(1, count+1):
            page = document.new_page(width=960, height=540)
            if not image_only:
                page.insert_text((50, 60), f'Slide {number}: task method experiment F1 0.84', fontsize=24)
            else:
                page.draw_rect(pymupdf.Rect(50, 50, 200, 150), color=(0, 0, 1), fill=(0, 0, 1))
            if rotated:
                page.set_rotation(90)
        document.save(path)


def source_evidence(slide):
    if slide['textBlocks']:
        block = slide['textBlocks'][0]
        return {'source': 'text', 'slideNumber': slide['number'], 'blockId': block['id'], 'quote': block['text']}
    image = slide['image']
    return {'source': 'image', 'slideNumber': slide['number'], 'coordinateSpace': 'raster_px',
            'imageId': image['imageId'], 'bbox': [0, 0, image['widthPx'], image['heightPx']],
            'observation': 'A blue rectangle.'}


class FakeModel:
    """Exercise the real pipeline/schema while replacing only the provider boundary."""
    def __init__(self, *, violation=None, absence=False, reject=False, forged=False,
                 fail_stage=None, malformed_stage=None, duplicate=False):
        self.violation, self.absence, self.reject, self.forged = violation, absence, reject, forged
        self.fail_stage, self.malformed_stage, self.duplicate = fail_stage, malformed_stage, duplicate
        self.calls = []

    async def __call__(self, **kwargs):
        payload = json.loads(kwargs['user_message'])
        stage = payload['operation']
        self.calls.append((stage, payload, len(kwargs.get('images') or [])))
        if stage == self.fail_stage:
            raise ModelHttpError('dummy credential must never appear in result', 401)
        if stage == self.malformed_stage:
            return {'value': {'invalid': True}, 'usage': empty_usage()}
        if stage == 'slide_analysis':
            slide = payload['slide']
            value = {'title': f"Slide {slide['number']}", 'types': ['results'], 'description': 'Source slide description.',
                'facts': [{'kind': 'result', 'value': 'F1 0.84', 'evidence': [source_evidence(slide)]}]}
        elif stage == 'structure':
            value = {'sections': [{'title': 'Project', 'slideNumbers': [slide['number'] for slide in payload['slides']]}]}
        elif stage == 'criteria_check':
            slide = next(slide for slide in payload['slides'] if slide['number'] == payload['scopeSlideNumbers'][0])
            rows = []
            for rule in payload['rules']:
                violation = rule['id'] == self.violation
                evidence = [] if violation and self.absence else [source_evidence(slide)]
                if self.forged and evidence:
                    evidence = [{'source': 'text', 'slideNumber': slide['number'], 'blockId': 'invented', 'quote': 'invented'}]
                rows.append({'ruleId': rule['id'], 'status': 'violation' if violation else 'pass',
                    'explanation': 'A criterion result grounded in the source.', 'evidence': evidence,
                    'basis': 'absence' if violation and self.absence else 'observed', 'rootCause': 'Missing problem statement'})
            value = {'results': rows + rows if self.duplicate else rows}
        elif stage == 'evidence_scan':
            value = {'observations': [{'slideNumber': number, 'relation': 'neutral',
                'explanation': 'No relevant visual counterexample in this source slide.', 'evidence': []}
                for number in payload['imageSlideNumbers']]}
        elif stage == 'evidence_validation':
            if not payload['rule']:
                raise AssertionError('Verifier must receive the actual requirement')
            value = {'verdict': 'rejected' if self.reject else 'confirmed', 'reason': 'Independent source review.'}
        elif stage == 'summary':
            value = {'text': 'Summary based only on verified findings and the supplied score.'}
        else:
            raise AssertionError(stage)
        return {'value': value, 'usage': empty_usage()}


class CriteriaAndExtractionTests(unittest.TestCase):
    def test_explicit_coordinates_round_trip_for_landscape_portrait_and_rotated_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / 'different-sizes.pdf'
            with pymupdf.open() as pdf:
                for width, height, rotation in [(960, 540, 0), (500, 741, 0), (960, 540, 90)]:
                    page = pdf.new_page(width=width, height=height)
                    page.set_rotation(rotation)
                pdf.save(path)
            snapshot = extract_snapshot(path, root / 'rendered', path.name, Settings(image_size=735))
            for slide in snapshot['slides']:
                with self.subTest(slide=slide['number']):
                    image = image_context(slide)
                    self.assertEqual(max(image['widthPx'], image['heightPx']), 735)
                    raw = Evidence(source='image', slideNumber=slide['number'], coordinateSpace='raster_px',
                                   imageId=image['imageId'], observation='Visible rectangle.',
                                   bbox=[0, image['heightPx']/4, image['widthPx'], image['heightPx']*.75])
                    accepted, errors = validate_evidence([raw], snapshot, {slide['number']}, from_model=True)
                    self.assertEqual(errors, [])
                    self.assertEqual(accepted[0]['bbox'], [0, slide['height']/4, slide['width'], slide['height']*.75])
                    self.assertEqual(accepted[0]['coordinateSpace'], 'pdf_points')
                    self.assertEqual(evidence_for_model(accepted, snapshot)[0], raw.model_dump(exclude_none=True))

    def test_live_evidence_rejects_bad_units_geometry_and_slide_binding(self):
        slide = {'number': 1, 'width': 960, 'height': 540, 'textBlocks': [],
                 'image': {'sha256': 'a'*64, 'width': 1600, 'height': 900}}
        snapshot = {'slides': [slide]}
        raw = Evidence(source='image', slideNumber=1, coordinateSpace='raster_px',
                       imageId=image_context(slide)['imageId'], bbox=[100, 100, 1500, 880], observation='Graph.')
        for update in [{'coordinateSpace': None}, {'coordinateSpace': 'pdf_points'},
                       {'coordinateSpace': 'normalized'}, {'imageId': None}, {'imageId': 's2-'+'a'*16},
                       {'bbox': None}, {'bbox': [0, 0, 1601, 900]}, {'bbox': [0, 0, 10, 901]},
                       {'bbox': [0, 70, 50, 20]}, {'observation': ''}]:
            with self.subTest(update=update):
                accepted, errors = validate_evidence([raw.model_copy(update=update)], snapshot, {1}, from_model=True)
                self.assertEqual(accepted, [])
                self.assertEqual(len(errors), 1)
        self.assertEqual(validate_evidence([raw], snapshot, {2}, from_model=True)[0], [])
        with self.assertRaises(ValidationError):
            Evidence(**(raw.model_dump() | {'bbox': [0, 1, 2]}))

    def test_known_fact_kind_aliases_do_not_discard_a_whole_slide(self):
        evidence = [{'source':'text','slideNumber':1,'blockId':'s1-b1','quote':'Source'}]
        self.assertEqual(Fact(kind='problem', value='Problem statement', evidence=evidence).kind, 'task')
        self.assertEqual(Fact(kind='tool', value='Python tooling', evidence=evidence).kind, 'method')
        with self.assertRaises(ValidationError):
            Fact(kind='invented-label', value='Unsupported', evidence=evidence)

    def test_csv_bom_scope_examples_and_revision(self):
        profile = load_profile()
        self.assertEqual([rule['id'] for rule in profile['rules']], [f'P{n}' for n in range(1,17)])
        self.assertEqual(len(profile['revision']), 64)
        self.assertEqual([rule['id'] for rule in profile['rules'] if rule['scope'] == 'slide'], ['P12', 'P13'])
        self.assertTrue(all(rule['correct'] and rule['incorrect'] for rule in profile['rules']))

    def test_duplicate_and_empty_criteria_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'criteria.csv'
            path.write_text('Group,Number,Requirement,Correct,Incorrect\na,P1,req,yes,no\na,P1,req,yes,no\n')
            with self.assertRaises(ValueError):
                load_profile(path)
            path.write_text('Group,Number,Requirement,Correct,Incorrect\n')
            with self.assertRaises(ValueError):
                load_profile(path)

    def test_optional_metadata_overrides_are_honored(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'criteria.csv'
            path.write_text('Group,Number,Requirement,Correct,Incorrect,Scope,Kind,Weight\na,P13,req,yes,no,deck,requirement,2\n')
            rule = load_profile(path)['rules'][0]
            self.assertEqual((rule['scope'], rule['kind'], rule['weight']), ('deck', 'requirement', 2))

    def test_malformed_csv_row_is_reported_as_validation_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'criteria.csv'
            path.write_text('Group,Number,Requirement,Correct,Incorrect\na,P1\n')
            with self.assertRaises(ValueError):
                load_profile(path)

    def test_widescreen_and_rotated_pdf_keep_geometry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rotated in (False, True):
                source = root / f'{rotated}.pdf'
                make_pdf(source, count=1, rotated=rotated)
                snapshot = extract_snapshot(source, root / str(rotated), 'test.pdf', Settings(image_size=800))
                slide = snapshot['slides'][0]
                self.assertIn('F1 0.84', slide['text'])
                self.assertAlmostEqual(slide['image']['width'] / slide['image']['height'], slide['width'] / slide['height'], places=2)
                for block in slide['textBlocks']:
                    x0, y0, x1, y1 = block['bbox']
                    self.assertTrue(0 <= x0 < x1 <= slide['width'])
                    self.assertTrue(0 <= y0 < y1 <= slide['height'])
                self.assertTrue((root / str(rotated) / slide['image']['path']).is_file())

    def test_image_only_slide_is_not_faked_as_extracted_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'image.pdf'
            make_pdf(source, count=1, image_only=True)
            slide = extract_snapshot(source, Path(tmp) / 'out', source.name, Settings())['slides'][0]
            self.assertEqual(slide['textExtraction'], 'image_only')
            self.assertEqual(slide['textBlocks'], [])

    def test_page_and_text_limits_do_not_silently_truncate(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'slides.pdf'
            make_pdf(source)
            with self.assertRaises(ValueError):
                validate_pdf(source, 1)
            with self.assertRaises(ValueError):
                extract_snapshot(source, Path(tmp) / 'out', source.name, Settings(max_text_chars=5))


class PipelineTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / 'input.pdf'
        make_pdf(self.source)
        self.settings = Settings(root=self.root / 'data', image_size=500)
        self.profile = load_profile()
        self.job = {'id': 'test', 'originalName': 'test.pdf', 'filePath': str(self.source),
                    'provider': 'openrouter', 'model': 'test-vision', 'language': 'en', 'criteria': self.profile}

    async def asyncTearDown(self):
        self.temp.cleanup()

    async def run_pipeline(self, fake):
        pipeline = PresentationPipeline(self.settings, ask=fake)
        result, path = await pipeline.run(self.job, self.root / 'out', AsyncMock())
        self.assertTrue(path.exists())
        PresentationResult.model_validate(result)
        return result

    async def test_image_only_pipeline_binds_png_and_exports_nullable_layout(self):
        image_only = self.root / 'image-only.pdf'
        make_pdf(image_only, count=1, image_only=True)
        self.job['filePath'] = str(image_only)
        fake = FakeModel()
        result = await self.run_pipeline(fake)
        self.assertEqual(result['score']['value'], 100)
        self.assertEqual(result['factStore']['facts'][0]['evidence'][0]['bbox'], [0, 0, 960, 540])
        self.assertIsNone(result['slides'][0]['layout']['minFontSizePt'])
        self.assertIsNone(result['slides'][0]['layout']['medianFontSizePt'])
        self.assertTrue(report_to_pdf('image-only.pdf', result).startswith(b'%PDF'))
        packet = next(payload for operation, payload, _ in fake.calls if operation == 'slide_analysis')
        self.assertEqual(packet['attachedImages'], [{'slideNumber': 1, **packet['slide']['image']}])
        self.assertEqual(result['checks'][0]['evidence'][0]['imageId'], packet['slide']['image']['imageId'])

    def test_attachment_bytes_must_match_the_snapshot(self):
        pipe = PresentationPipeline(self.settings)
        pipe.output = self.root / 'rendered'
        pipe.snapshot = extract_snapshot(self.source, pipe.output, self.source.name, self.settings)
        (pipe.output / pipe.snapshot['slides'][0]['image']['path']).write_bytes(b'replaced image')
        with self.assertRaisesRegex(ValueError, 'does not match the snapshot'):
            pipe.image_inputs([1])

    async def test_selective_retains_required_review_and_records_real_usage(self):
        from dataclasses import replace

        class UsageModel(FakeModel):
            async def __call__(self, **kwargs):
                response = await super().__call__(**kwargs)
                if kwargs['operation'] == 'presentation_evidence_validation':
                    response['usage'].update(requests=1, estimatedInputTokens=8, requestDurationMs=10,
                                             traces=[{'promptTokens': 12, 'completionTokens': 5, 'costUsd': .001}])
                return response

        original = await self.run_pipeline(UsageModel(violation='P13'))
        self.settings = replace(self.settings, reviewer_mode='selective')
        selective = await self.run_pipeline(UsageModel(violation='P13'))
        for result in (original, selective):
            self.assertEqual(result['score']['value'], 100)
            self.assertEqual(result['issueGroups'][0]['slideNumbers'], [1, 2])
            required = next(c for c in result['checks'] if c['ruleId'] == 'P8')['reviewAudit']
            self.assertTrue(required['called'])
            self.assertEqual(required['usage']['evidence_validation']['completionTokens'], 5)
            self.assertEqual(required['usage']['evidence_validation']['costUsd'], .001)
        checks = [c for c in selective['checks'] if c['ruleId'] == 'P13']
        self.assertTrue(all(c['reviewAudit']['reason'] == 'recommendation' for c in checks))
        self.assertTrue(all(not c['reviewAudit']['called'] and not c['reviewDecisions'] for c in checks))
        self.assertTrue(all(c['status'] == 'violation' and c['evidenceStatus'] == 'source_linked' for c in checks))

    async def test_selective_does_not_send_invalid_evidence_for_semantic_override(self):
        from dataclasses import replace
        self.settings = replace(self.settings, reviewer_mode='selective')
        result = await self.run_pipeline(FakeModel(forged=True))
        for check in result['checks']:
            audit = check['reviewAudit']
            self.assertEqual((audit['initialStatus'], audit['statusBeforeReview'], audit['finalStatus']),
                             ('pass', 'uncertain', 'uncertain'))
            self.assertFalse(audit['called'])

    async def test_full_native_pipeline_has_all_criteria_and_reusable_sources(self):
        fake = FakeModel()
        result = await self.run_pipeline(fake)
        self.assertEqual(result['outcome'], 'completed')
        self.assertEqual(result['score']['value'], 100)
        self.assertEqual(len(result['checks']), 18)
        self.assertEqual({check['ruleId'] for check in result['checks']}, {f'P{n}' for n in range(1,17)})
        self.assertEqual(len(result['snapshot']['slides']), 2)
        self.assertEqual(len(result['factStore']['facts']), 2)
        self.assertEqual(result['criteria']['revision'], self.profile['revision'])
        self.assertTrue(all(row['validation'] == 'source_linked' for row in result['factStore']['facts']))
        self.assertEqual(next(payload['score']['value'] for stage,payload,_ in fake.calls if stage == 'summary'), 100)
        self.assertNotIn('data:image', json.dumps(result))

    async def test_forged_quotes_cannot_become_confirmed_results(self):
        result = await self.run_pipeline(FakeModel(forged=True))
        self.assertEqual(result['outcome'], 'partial')
        self.assertIsNone(result['score']['value'])
        self.assertTrue(all(check['status'] == 'uncertain' for check in result['checks']))
        self.assertTrue(all(check['validationErrors'] for check in result['checks']))

    async def test_rejected_finding_is_uncertain_not_a_pass(self):
        result = await self.run_pipeline(FakeModel(violation='P2', reject=True))
        check = next(check for check in result['checks'] if check['ruleId'] == 'P2')
        self.assertEqual((check['status'], check['evidenceStatus']), ('uncertain', 'rejected'))
        self.assertIsNone(result['score']['value'])
        self.assertEqual(result['issueGroups'], [])

    async def test_absence_validation_covers_all_source_images_in_batches(self):
        make_pdf(self.root / 'seven.pdf', count=7)
        self.job['filePath'] = str(self.root / 'seven.pdf')
        fake = FakeModel(violation='P2', absence=True)
        result = await self.run_pipeline(fake)
        calls = [(payload, count) for stage,payload,count in fake.calls
                 if stage == 'evidence_scan' and payload['candidate']['ruleId'] == 'P2']
        self.assertEqual([count for _,count in calls], [6,1])
        self.assertEqual([number for payload,_ in calls for number in payload['imageSlideNumbers']], list(range(1,8)))
        check = next(check for check in result['checks'] if check['ruleId'] == 'P2')
        self.assertEqual((check['status'], check['evidenceStatus']), ('violation', 'confirmed'))
        self.assertTrue(check['verification']['imageCoverageComplete'])
        self.assertEqual(len(check['verification']['imageNotes']), 7)
        resolutions = [payload for stage,payload,_ in fake.calls
                       if stage == 'evidence_validation' and payload['candidate']['ruleId'] == 'P2']
        self.assertEqual(len(resolutions), 1)
        self.assertEqual(len(resolutions[0]['visualInspection']['observations']), 7)
        self.assertEqual(result['score']['value'], 93)

    async def test_recommendations_do_not_lower_score(self):
        result = await self.run_pipeline(FakeModel(violation='P13'))
        self.assertEqual(result['score']['value'], 100)
        self.assertEqual(len(result['issueGroups']), 1)
        self.assertEqual(result['issueGroups'][0]['slideNumbers'], [1,2])

    async def test_provider_failure_retains_snapshot_and_marks_not_checked(self):
        fake = FakeModel(fail_stage='slide_analysis')
        result = await self.run_pipeline(fake)
        self.assertEqual(result['outcome'], 'partial')
        self.assertIsNone(result['score']['value'])
        self.assertEqual(result['summaryStatus'], 'fallback')
        self.assertTrue(all(check['status'] == 'not_checked' for check in result['checks']))
        self.assertTrue((self.root / 'out' / 'snapshot.json').exists())
        self.assertNotIn('dummy credential', json.dumps(result))
        self.assertEqual(len(fake.calls), 1)

    async def test_duplicate_model_rows_are_not_treated_as_success(self):
        result = await self.run_pipeline(FakeModel(duplicate=True))
        self.assertTrue(all(check['status'] == 'not_checked' for check in result['checks']))
        self.assertEqual(result['score']['coverage'], 0)

    async def test_broken_summary_keeps_checks_and_suppresses_score(self):
        result = await self.run_pipeline(FakeModel(malformed_stage='summary'))
        self.assertEqual(result['summaryStatus'], 'fallback')
        self.assertEqual(result['outcome'], 'partial')
        self.assertEqual(result['score']['coverage'], 1)
        self.assertIsNone(result['score']['value'])

    async def test_source_links_reject_out_of_scope_and_out_of_bounds(self):
        snapshot = extract_snapshot(self.source, self.root / 'source', 'test.pdf', self.settings)
        first = snapshot['slides'][0]
        items = [Evidence.model_validate(source_evidence(first)),
            Evidence(source='image', slideNumber=1, bbox=[0,0,9999,10], observation='outside'),
            Evidence.model_validate(source_evidence(snapshot['slides'][1]))]
        valid, errors = validate_evidence(items, snapshot, {1})
        self.assertEqual(len(valid), 1)
        self.assertEqual(len(errors), 2)

    async def test_deck_violation_scans_full_domain_despite_observed_basis(self):
        fake = FakeModel(violation='P8')
        result = await self.run_pipeline(fake)
        check = next(check for check in result['checks'] if check['ruleId'] == 'P8')
        self.assertEqual(check['basis'], 'observed')
        self.assertEqual(check['verification']['imageSlideNumbers'], [1,2])

    async def test_important_positive_decisions_are_independently_verified(self):
        result = await self.run_pipeline(FakeModel())
        for check in result['checks']:
            if check['ruleId'] in {'P8','P9','P10','P11','P15','P16'}:
                self.assertEqual(check['verification']['verdict'], 'confirmed')

    async def test_reviewer_correction_is_validated_and_then_verified_again(self):
        class CorrectingModel(FakeModel):
            async def __call__(self, **kwargs):
                payload = json.loads(kwargs['user_message'])
                candidate = payload.get('candidate', {})
                if payload['operation'] == 'evidence_validation' and candidate.get('ruleId') == 'P10' and candidate.get('status') == 'pass':
                    self.calls.append((payload['operation'], payload, len(kwargs.get('images') or [])))
                    return {'value': {'verdict': 'rejected', 'reason': 'Only an overview, no result comparison.',
                        'correction': {'ruleId': 'P10', 'status': 'violation', 'explanation': 'No comparable baseline result.',
                            'evidence': [], 'basis': 'absence', 'rootCause': 'Missing comparison'}}, 'usage': empty_usage()}
                return await super().__call__(**kwargs)
        result = await self.run_pipeline(CorrectingModel())
        check = next(check for check in result['checks'] if check['ruleId'] == 'P10')
        self.assertEqual(check['status'], 'violation')
        self.assertEqual(check['evidenceStatus'], 'confirmed')
        self.assertEqual(check['initialAssessment']['status'], 'pass')
        self.assertEqual([item['verdict'] for item in check['reviewHistory']], ['rejected','confirmed'])
        self.assertEqual(check['verification']['imageSlideNumbers'], [1,2])
        self.assertEqual(result['score']['value'], 93)

    async def test_invalid_reviewer_correction_cannot_be_published_as_violation(self):
        class ForgingReviewer(FakeModel):
            async def __call__(self, **kwargs):
                payload = json.loads(kwargs['user_message'])
                if payload['operation'] == 'evidence_validation' and payload['candidate']['ruleId'] == 'P10':
                    return {'value': {'verdict': 'rejected', 'reason': 'Invalid positive decision.',
                        'correction': {'ruleId': 'P10', 'status': 'violation', 'explanation': 'Invented evidence.',
                            'evidence': [{'slideNumber':1,'source':'text','blockId':'invented','quote':'invented'}]}},
                            'usage': empty_usage()}
                return await super().__call__(**kwargs)
        result = await self.run_pipeline(ForgingReviewer())
        check = next(check for check in result['checks'] if check['ruleId'] == 'P10')
        self.assertEqual(check['status'], 'uncertain')
        self.assertTrue(check['validationErrors'])
        self.assertIsNone(result['score']['value'])

    async def test_missing_image_batch_observation_blocks_global_confirmation(self):
        make_pdf(self.root / 'seven.pdf', count=7)
        self.job['filePath'] = str(self.root / 'seven.pdf')
        class IncompleteScan(FakeModel):
            async def __call__(self, **kwargs):
                response = await super().__call__(**kwargs)
                if json.loads(kwargs['user_message'])['operation'] == 'evidence_scan':
                    response['value']['observations'] = response['value']['observations'][:-1]
                return response
        result = await self.run_pipeline(IncompleteScan(violation='P2', absence=True))
        check = next(check for check in result['checks'] if check['ruleId'] == 'P2')
        self.assertEqual(check['status'], 'uncertain')
        self.assertFalse(check['verification']['imageCoverageComplete'])
        self.assertIsNone(result['score']['value'])

    async def test_overbroad_violation_can_be_narrowed_without_losing_the_real_issue(self):
        class NarrowingReviewer(FakeModel):
            async def __call__(self, **kwargs):
                payload = json.loads(kwargs['user_message'])
                candidate = payload.get('candidate', {})
                if payload['operation'] == 'evidence_validation' and candidate.get('ruleId') == 'P8' and candidate.get('explanation') != 'Evaluation split is not specified.':
                    return {'value': {'verdict': 'rejected', 'reason': 'Data counts exist; only evaluation split is missing.',
                        'correction': {'ruleId':'P8','status':'violation','basis':'absence',
                            'explanation':'Evaluation split is not specified.','evidence':[]}}, 'usage':empty_usage()}
                return await super().__call__(**kwargs)
        result = await self.run_pipeline(NarrowingReviewer(violation='P8'))
        check = next(check for check in result['checks'] if check['ruleId'] == 'P8')
        self.assertEqual(check['status'], 'violation')
        self.assertEqual(check['explanation'], 'Evaluation split is not specified.')
        self.assertEqual(check['initialAssessment']['status'], 'violation')
        self.assertEqual(check['evidenceStatus'], 'confirmed')


class ApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.pdf = self.root / 'input.pdf'
        make_pdf(self.pdf)
        self.fake = FakeModel()
        self.queue = PresentationQueue(Settings(root=self.root / 'jobs', image_size=300),
            pipeline_factory=lambda settings: PresentationPipeline(settings, ask=self.fake))
        self.app = FastAPI()
        self.app.include_router(router)
        self.app.dependency_overrides[get_queue] = lambda: self.queue
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url='http://test')
        self.readiness = patch.object(Settings, 'readiness', return_value=(True, None))
        self.readiness.start()

    async def asyncTearDown(self):
        await self.queue.stop()
        await self.client.aclose()
        self.readiness.stop()
        self.temp.cleanup()

    async def upload(self):
        # FakeModel implements the criterion-based flow. RC3 uses ClaimModel.
        return await self.client.post('/api/presentations/jobs', data={'candidate': 'false'},
            files={'file': ('slides.pdf', self.pdf.read_bytes(), 'application/pdf')})

    async def wait_terminal(self, identifier):
        for _ in range(200):
            response = await self.client.get(f'/api/presentations/jobs/{identifier}')
            job = response.json()
            if job['status'] not in {'queued', 'running'}:
                return job
            await asyncio.sleep(0.01)
        self.fail('Queue did not complete')

    async def test_upload_queue_results_images_and_schema(self):
        response = await self.upload()
        self.assertEqual(response.status_code, 201)
        created = response.json()
        self.assertNotIn('filePath', created)
        job = await self.wait_terminal(created['id'])
        self.assertEqual(job['status'], 'completed')
        root = f"/api/presentations/jobs/{job['id']}"
        for suffix in ('result', 'report.json', 'snapshot', 'slides/1/image'):
            response = await self.client.get(f'{root}/{suffix}')
            self.assertEqual(response.status_code, 200, suffix)
        self.assertEqual((await self.client.get(f'{root}/slides/3/image')).status_code, 404)
        self.assertEqual((await self.client.post(f'{root}/retry')).status_code, 409)
        schema = (await self.client.get('/api/presentations/schema')).json()
        self.assertIn('snapshot', schema['properties'])
        self.assertEqual((await self.client.get('/api/presentations/jobs')).json()[0]['id'], job['id'])

    async def test_bad_pdf_is_rejected_without_orphan_directory(self):
        response = await self.client.post('/api/presentations/jobs', files={'file': ('bad.pdf', b'not pdf')})
        self.assertEqual(response.status_code, 422)
        self.assertFalse(any(path.is_dir() for path in self.queue.settings.root.glob('*')))

    async def test_model_selection_and_two_independent_uploads(self):
        class MeteredModel(FakeModel):
            async def __call__(self, **kwargs):
                result = await super().__call__(**kwargs)
                seen_models.append(kwargs['model'])
                result['usage'].update(requests=1, requestDurationMs=7,
                    traces=[{'promptTokens': 40, 'completionTokens': 10, 'cachedPromptTokens': 6, 'costUsd': .001}])
                return result

        seen_models = []
        self.fake = MeteredModel()
        self.queue.settings = replace(self.queue.settings, model='configured/model')
        runtime = (await self.client.get('/api/presentations/status')).json()
        self.assertEqual(runtime['reviewerMode'], 'full')
        self.assertIn('openai/gpt-6-luna', {item['id'] for item in runtime['models']})
        file = {'file': ('slides.pdf', self.pdf.read_bytes(), 'application/pdf')}
        rejected = await self.client.post('/api/presentations/jobs', files=file, data={'model': 'unknown/model'})
        self.assertEqual(rejected.status_code, 422)
        previous_calls = 0
        job_ids, hashes = set(), set()
        for _ in range(2):
            response = await self.client.post('/api/presentations/jobs', files=file,
                data={'model': 'openai/gpt-6-luna', 'profile': 'project-presentation', 'language': 'en'})
            self.assertEqual(response.status_code, 201)
            job = await self.wait_terminal(response.json()['id'])
            self.assertEqual((job['status'], job['model'], job['reviewerMode'], job['language']),
                             ('completed', 'openai/gpt-6-luna', 'full', 'en'))
            result = (await self.client.get(f"/api/presentations/jobs/{job['id']}/report.json")).json()
            usage, run = result['usage'], result['run']
            job_ids.add(run['jobId'])
            hashes.add(result['snapshot']['source']['sha256'])
            calls = len(self.fake.calls) - previous_calls
            previous_calls = len(self.fake.calls)
            self.assertGreater(calls, 0)
            self.assertEqual(len(result['criteria']['rules']), 16)
            self.assertEqual((run['jobId'], run['attempt'], run['pipelineRevision']),
                             (job['id'], 1, PIPELINE_REVISION))
            self.assertIn('slide_analysis', run['promptHashes'])
            self.assertEqual((usage['calls'], usage['requests'], usage['costMeasurements']), (calls, calls, calls))
            self.assertEqual((usage['promptTokens'], usage['completionTokens'], usage['cachedPromptTokens']),
                             (calls * 40, calls * 10, calls * 6))
            self.assertAlmostEqual(usage['costUsd'], calls * .001)
            sidecar = self.queue.settings.root / job['id'] / 'attempts/1/run.json'
            self.assertEqual(json.loads(sidecar.read_bytes())['usage'], usage)
        self.assertEqual(len(job_ids), 2)
        self.assertEqual(len(hashes), 1)
        self.assertEqual(set(seen_models), {'openai/gpt-6-luna'})
        self.assertEqual(sum(stage == 'slide_analysis' for stage, *_ in self.fake.calls), 4)

    async def test_pdf_download_uses_saved_result_without_model_calls(self):
        created = (await self.upload()).json()
        job = await self.wait_terminal(created['id'])
        # Existing saved checks can be exported even when the provider is unavailable.
        calls = len(self.fake.calls)
        with patch.object(Settings, 'readiness', return_value=(False, 'Unavailable')):
            response = await self.client.get(f'/api/presentations/jobs/{job["id"]}/report.pdf')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['content-type'], 'application/pdf')
        self.assertIn('attachment;', response.headers['content-disposition'])
        self.assertIn('slides-presentation-report.pdf', response.headers['content-disposition'])
        self.assertEqual(len(self.fake.calls), calls)
        with pymupdf.open(stream=response.content, filetype='pdf') as document:
            text = ''.join(page.get_text() for page in document)
        self.assertIn('Проверка презентации', text)
        self.assertIn('100/100', text)
        self.assertIn('P16', text)

    async def test_revision_plan_is_opt_in_and_does_not_change_archive(self):
        created = (await self.upload()).json()
        job = await self.wait_terminal(created['id'])
        url = f'/api/presentations/jobs/{job["id"]}'
        calls = len(self.fake.calls)
        archive = (await self.client.get(url + '/report.json')).content
        self.assertNotIn('revisionPlan', (await self.client.get(url + '/result')).json())
        with patch.object(Settings, 'readiness', return_value=(False, 'Unavailable')):
            result = (await self.client.get(url + '/result?with_plan=true')).json()
            response = await self.client.get(url + '/report.pdf?view=plan')
        self.assertIn('cards', result['revisionPlan'])
        self.assertEqual(response.status_code, 200)
        self.assertIn('presentation-plan.pdf', response.headers['content-disposition'])
        with pymupdf.open(stream=response.content, filetype='pdf') as pdf:
            self.assertIn('План правок', pdf[0].get_text())
        self.assertEqual((await self.client.get(url + '/report.json')).content, archive)
        self.assertEqual(len(self.fake.calls), calls)

    async def test_partial_pdf_and_unicode_filename(self):
        self.fake.fail_stage = 'slide_analysis'
        response = await self.client.post('/api/presentations/jobs', data={'candidate': 'false'},
            files={'file': ('Агаркова.pdf', self.pdf.read_bytes(), 'application/pdf')})
        job = await self.wait_terminal(response.json()['id'])
        self.assertEqual(job['status'], 'partial')
        response = await self.client.get(f'/api/presentations/jobs/{job["id"]}/report.pdf')
        self.assertEqual(response.status_code, 200)
        from urllib.parse import unquote
        self.assertIn('Агаркова-presentation-report.pdf', unquote(response.headers['content-disposition']))
        with pymupdf.open(stream=response.content, filetype='pdf') as document:
            text = ''.join(page.get_text() for page in document)
        self.assertIn('Проверка неполная', text)
        self.assertIn('Не рассчитана', text)
        self.assertIn('Не удалось проверить', text)

    async def test_pdf_is_unavailable_until_result_exists(self):
        started = asyncio.Event()
        class BlockingPipeline:
            async def run(self, job, output, progress):
                started.set()
                await asyncio.Event().wait()
        self.queue.pipeline_factory = lambda _: BlockingPipeline()
        job = (await self.upload()).json()
        await asyncio.wait_for(started.wait(), 2)
        self.assertEqual((await self.client.get(f'/api/presentations/jobs/{job["id"]}/report.pdf')).status_code, 409)
        self.assertEqual((await self.client.get('/api/presentations/jobs/00000000000000000000000000000000/report.pdf')).status_code, 404)

    async def test_retry_preserves_criteria_revision_and_creates_new_attempt(self):
        self.fake.fail_stage = 'slide_analysis'
        created = (await self.upload()).json()
        first = await self.wait_terminal(created['id'])
        self.assertEqual(first['status'], 'partial')
        self.fake.fail_stage = None
        root = f"/api/presentations/jobs/{created['id']}"
        retried = (await self.client.post(f'{root}/retry')).json()
        self.assertEqual(retried['attempts'], 2)
        self.assertFalse(retried['resultAvailable'])
        second = await self.wait_terminal(created['id'])
        self.assertEqual(second['status'], 'completed')
        self.assertEqual(first['profile']['revision'], second['profile']['revision'])
        self.assertTrue((self.queue.settings.root / created['id'] / 'attempts/1/result.json').exists())
        self.assertTrue((self.queue.settings.root / created['id'] / 'attempts/2/result.json').exists())

    async def test_shutdown_marks_active_job_failed_and_keeps_queued_job(self):
        started = asyncio.Event()
        class BlockingPipeline:
            async def run(self, job, output, progress):
                started.set()
                await asyncio.Event().wait()
        self.queue.pipeline_factory = lambda _: BlockingPipeline()
        first = (await self.upload()).json()
        await asyncio.wait_for(started.wait(), 2)
        second = (await self.upload()).json()
        await self.queue.stop()
        self.assertEqual(self.queue.store.get(first['id'])['status'], 'failed')
        self.assertEqual(self.queue.store.get(second['id'])['status'], 'queued')


class MultimodalTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_openrouter_measured_billing_survives_malformed_reply_and_is_counted_once(self):
        billed = {'prompt_tokens': 40, 'completion_tokens': 10, 'cost': 0,
                  'prompt_tokens_details': {'cached_tokens': 6}}
        valid = {'usage': billed, 'choices': [{'message': {'content': '{"ok":true}'}}]}
        malformed = {'usage': billed, 'choices': [{'message': {'content': ''}}]}
        with patch('backend.app.llm.client.httpx.AsyncClient') as factory, \
                patch('backend.app.llm.client.reserve_model_capacity',
                      AsyncMock(return_value=SimpleNamespace(wait_ms=0, release=lambda: None))), \
                patch.dict('os.environ', {'OPENROUTER_API_KEY': 'dummy'}):
            factory.return_value.__aenter__.return_value.post.side_effect = [
                httpx.Response(200, json=valid), httpx.Response(200, json=malformed)]
            args = dict(provider='openrouter', model='example', system_prompt='test',
                        user_message='{}', operation='presentation_summary')
            successful = (await ask_structured_json(**args))['usage']
            with self.assertRaises(InvalidModelResponse) as error:
                await ask_structured_json(**args)
            for usage in (successful, error.exception.llm_usage):
                self.assertEqual(usage['requests'], 1)
                self.assertEqual(len(usage['traces']), 1)
                trace = usage['traces'][0]
                self.assertEqual((trace['promptTokens'], trace['completionTokens'],
                                  trace['cachedPromptTokens'], trace['costUsd']), (40, 10, 6, 0))

    async def test_openrouter_receives_image_and_native_text(self):
        response = httpx.Response(200, json={'choices': [{'message': {'content': '{"ok":true}'}}]})
        client = AsyncMock()
        client.post.return_value = response
        with patch('backend.app.llm.client.httpx.AsyncClient') as factory, patch.dict('os.environ', {'OPENROUTER_API_KEY': 'dummy'}):
            factory.return_value.__aenter__.return_value = client
            await _openrouter('vision', 'system', 'native text', 'test', False, empty_usage(),
                              images=[{'mimeType': 'image/png', 'data': 'YWJj'}])
        content = client.post.call_args.kwargs['json']['messages'][1]['content']
        self.assertEqual(content[0], {'type': 'text', 'text': 'native text'})
        self.assertEqual(content[1]['image_url']['url'], 'data:image/png;base64,YWJj')

    async def test_gemini_receives_inline_image_and_native_text(self):
        response = httpx.Response(200, json={'candidates': [{'content': {'parts': [{'text': '{"ok":true}'}]}}]})
        client = AsyncMock()
        client.post.return_value = response
        with patch('backend.app.llm.client.httpx.AsyncClient') as factory, patch.dict('os.environ', {'GOOGLE_API_KEY': 'dummy'}):
            factory.return_value.__aenter__.return_value = client
            await _gemini('vision', 'system', 'native text', 'test', images=[{'mimeType': 'image/png', 'data': 'YWJj'}])
        parts = client.post.call_args.kwargs['json']['contents'][0]['parts']
        self.assertEqual(parts[0]['text'], 'native text')
        self.assertEqual(parts[1]['inlineData'], {'mimeType': 'image/png', 'data': 'YWJj'})

    async def test_text_only_provider_rejects_images_explicitly(self):
        with self.assertRaises(ValueError):
            await ask_structured_json(provider='host', model='text-only', system_prompt='', user_message='',
                                      operation='test', images=[{'mimeType': 'image/png', 'data': 'YWJj'}])


class ScoringTests(unittest.TestCase):
    def test_slide_count_does_not_multiply_criterion_weight(self):
        rules = [{'id': 'deck', 'kind': 'requirement', 'weight': 1},
                 {'id': 'slide', 'kind': 'requirement', 'weight': 1}]
        checks = [{'ruleId': 'deck', 'status': 'pass'}] + [{'ruleId': 'slide', 'status': 'violation'}] * 20
        self.assertEqual(calculate_score(checks, rules)['value'], 50)

    def test_uncertainty_cannot_be_removed_from_score_denominator(self):
        rules = [{'id': 'P1', 'kind': 'requirement', 'weight': 1},
                 {'id': 'P2', 'kind': 'requirement', 'weight': 1}]
        checks = [{'ruleId': 'P1', 'status': 'pass'}, {'ruleId': 'P2', 'status': 'uncertain'}]
        score = calculate_score(checks, rules)
        self.assertIsNone(score['value'])
        self.assertEqual(score['coverage'], 0.5)

    def test_no_applicable_requirements_does_not_invent_a_perfect_score(self):
        score = calculate_score([{'ruleId': 'P1', 'status': 'not_applicable'}],
                                [{'id': 'P1', 'kind': 'requirement', 'weight': 1}])
        self.assertIsNone(score['value'])
        self.assertTrue(score['complete'])

    def test_uncertain_recommendation_does_not_block_a_complete_requirement_score(self):
        score = calculate_score([{'ruleId':'P1','status':'pass'}, {'ruleId':'P13','status':'uncertain'}],
            [{'id':'P1','kind':'requirement','weight':1}, {'id':'P13','kind':'recommendation','weight':1}])
        self.assertEqual(score['value'], 100)
        self.assertTrue(score['complete'])
        self.assertEqual(score['coverage'], 0.5)
        self.assertEqual(score['requirementCoverage'], 1)


class NumericAuditTests(unittest.TestCase):
    def table(self, rows, columns=None):
        return NumericTable(metric='F1', columns=columns or ['A','B'], rows=rows,
            evidence=[{'slideNumber':1,'source':'image','bbox':[0,0,10,10],'observation':'Table values.'}])

    def test_best_average_does_not_require_winning_every_dataset(self):
        table = self.table([{'label':'x','values':[0.8,0.9]}, {'label':'y','values':[0.95,0.94]},
                            {'label':'z','values':[0.95,0.94]}])
        audit = audit_numeric_table(table)
        self.assertGreater(audit['means']['B'], audit['means']['A'])
        self.assertEqual(audit['wins'], {'A':2,'B':1})

    def test_incomplete_rows_are_excluded_for_all_variants_equally(self):
        audit = audit_numeric_table(self.table([{'label':'complete','values':[0.8,0.9]},
                                               {'label':'missing','values':[1.0,None]}]))
        self.assertEqual(audit['means'], {'A':0.8,'B':0.9})
        self.assertEqual(audit['excludedRows'], ['missing'])

    def test_malformed_table_does_not_produce_statistics(self):
        self.assertIsNone(audit_numeric_table(self.table([{'label':'x','values':[1]}])))
        self.assertIsNone(audit_numeric_table(self.table([{'label':'x','values':[1,2]}], columns=['A','A'])))


class SourceCacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_identical_source_requests_are_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = SourceCache(Path(tmp))
            kwargs = {'operation':'presentation_slide_analysis', 'model':'vision-v1', 'provider':'openrouter',
                      'system_prompt':'source instructions', 'user_message':'source slide',
                      'images':[{'mimeType':'image/png','data':'original-image'}]}
            response = {'value':{'title':'Source','types':[],'description':'Description.','facts':[]}, 'usage':empty_usage()}
            with patch('scripts.evaluate_presentations.ask_structured_json', new=AsyncMock(return_value=response)) as ask:
                await cache(**kwargs)
                await cache(**kwargs)
                await cache(**{**kwargs, 'model':'vision-v2'})
                await cache(**{**kwargs, 'images':[{'mimeType':'image/png','data':'changed-image'}]})
                self.assertEqual(ask.await_count, 3)
                self.assertEqual(cache.hits, 1)

    async def test_criterion_decisions_are_always_fresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = SourceCache(Path(tmp))
            with patch('scripts.evaluate_presentations.ask_structured_json', new=AsyncMock(return_value={'value':{}})) as ask:
                await cache(operation='presentation_criteria_check', user_message='same criteria')
                await cache(operation='presentation_criteria_check', user_message='same criteria')
                self.assertEqual(ask.await_count, 2)
                self.assertEqual(cache.hits, 0)


class HardeningPipelineIntegrationTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = PipelineTests.asyncSetUp
    asyncTearDown = PipelineTests.asyncTearDown
    run_pipeline = PipelineTests.run_pipeline

    async def test_advice_review_error_does_not_invalidate_resolved_requirement_score(self):
        class AdviceFailure(FakeModel):
            async def __call__(self, **kwargs):
                payload=json.loads(kwargs['user_message'])
                if payload['operation']=='evidence_validation' and payload['candidate']['ruleId']=='P13':
                    raise ValueError('Simulated nonfatal advice review failure')
                return await super().__call__(**kwargs)
        result=await self.run_pipeline(AdviceFailure(violation='P13'))
        self.assertEqual(result['score']['value'],100)
        self.assertEqual(result['outcome'],'completed')
        self.assertFalse(result['completion']['technicalComplete'])
        self.assertTrue(result['diagnostics'])
        self.assertFalse(result['completion']['contentDeterminate'])

    async def test_semantic_uncertainty_has_conditional_bounds_without_technical_failure(self):
        class SemanticUnknown(FakeModel):
            async def __call__(self, **kwargs):
                response=await super().__call__(**kwargs)
                if json.loads(kwargs['user_message'])['operation']=='criteria_check':
                    for row in response['value']['results']:
                        if row['ruleId']=='P8':row['status']='uncertain'
                return response
        result=await self.run_pipeline(SemanticUnknown())
        self.assertIsNone(result['score']['value'])
        self.assertEqual(result['score']['range']['lower'],93)
        self.assertEqual(result['score']['range']['upper'],100)
        self.assertTrue(result['completion']['technicalComplete'])
        self.assertFalse(result['completion']['contentDeterminate'])
        self.assertEqual(result['score']['blockedReasons'],['uncertain_requirements'])

    async def test_summary_failure_remains_explicit_without_erasing_conditional_score(self):
        result=await self.run_pipeline(FakeModel(malformed_stage='summary'))
        self.assertIsNone(result['score']['value'])
        self.assertIn('summary_unavailable',result['score']['blockedReasons'])
        self.assertEqual(result['score']['range']['lower'],100)
        self.assertEqual(result['score']['range']['upper'],100)
        self.assertIn('summary',result['completion']['incompleteStages'])


if __name__ == '__main__':
    unittest.main()
