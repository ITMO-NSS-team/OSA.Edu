from __future__ import annotations

import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from backend.app.llm import client
from backend.app.presentations.config import Settings
from backend.app.presentations.evidence import evidence_for_model, image_context, validate_evidence
from backend.app.presentations.models import Evidence, Summary
from backend.app.presentations.pipeline import PresentationPipeline
from backend.app.util import empty_usage
from backend.tests.test_presentations import FakeModel, make_pdf


def block(id, text, y, x=10):
    return {'id': id, 'text': text, 'bbox': [x, y, x + 150, y + 15]}


def slide(number, blocks):
    return {'number': number, 'textBlocks': blocks, 'width': 960, 'height': 540,
            'image': {'sha256': str(number) * 64, 'width': 1600, 'height': 900}}


class TextRecoveryTests(unittest.TestCase):
    def validate(self, quote, blocks, *, ref='s1-b1'):
        return validate_evidence([Evidence(source='text', slideNumber=1, blockId=ref, quote=quote)],
                                 {'slides': [slide(1, blocks)]}, {1}, from_model=True)

    def test_exact_quote_uses_its_block_even_if_other_block_repeats_it(self):
        accepted, errors = self.validate('Measured F1', [block('s1-b1', 'Measured F1', 10),
                                                       block('s1-b2', 'Measured F1', 70)])
        self.assertEqual(errors, [])
        self.assertEqual(accepted[0]['blockId'], 's1-b1')
        self.assertNotIn('recovery', accepted[0])

    def test_spaces_unicode_typography_and_hard_hyphen_keep_literal_source(self):
        source = 'Café\u00a0  «bottleneck-\nвариантов»'
        accepted, errors = self.validate('Cafe\u0301 "bottleneck-вариантов"', [block('s1-b1', source, 10)])
        self.assertEqual(errors, [])
        self.assertEqual(accepted[0]['quote'], source)
        self.assertEqual(accepted[0]['recovery'], 'normalized_text')

    def test_new_anchor_and_multi_block_quote_must_be_unique_and_adjacent(self):
        blocks = [block('s1-b1', 'One measured value', 10), block('s1-b2', 'F1 0.84 on held-out data', 28)]
        snapshot = {'slides': [slide(1, blocks)]}
        accepted, errors = self.validate('measured value F1 0.84', blocks, ref='s1-missing')
        self.assertEqual(errors, [])
        self.assertEqual(accepted[0]['blockIds'], ['s1-b1', 's1-b2'])
        self.assertEqual(accepted[0]['bbox'], [10, 10, 160, 43])
        wire = evidence_for_model(accepted, snapshot)
        self.assertNotIn('blockIds', wire[0])
        self.assertEqual(validate_evidence([Evidence.model_validate(wire[0])], snapshot, {1}, from_model=True),
                         (accepted, []))
        accepted, errors = self.validate('value F1', [blocks[0], block('s1-b2', 'F1 0.84', 28, x=400)])
        self.assertFalse(accepted)
        self.assertTrue(errors)

    def test_duplicate_missing_paraphrase_and_different_measurement_are_rejected(self):
        blocks = [block('s1-b1', 'Two separate Python environments\nF1 0.842', 10),
                  block('s1-b2', 'Two  separate Python environments', 60)]
        for quote in ('two separate Python environments', 'Runs under every Python version', 'F1 0.84', '0.42'):
            with self.subTest(quote=quote):
                accepted, errors = self.validate(quote, blocks)
                self.assertFalse(accepted)
                self.assertTrue(errors)

    def test_urls_preserve_identity_and_allow_surrounding_whitespace_and_quotes(self):
        url = 'https://example.test/Results/rt-iot2022?src=a%2Fb'
        blocks = [block('s1-b1', f'Репозиторий\u00a0\n«{url}»', 10)]
        accepted, errors = self.validate(f'Репозиторий "{url}"', blocks)
        self.assertTrue(accepted)
        self.assertFalse(errors)
        for wrong in (url.replace('rt-iot', 'rt_iot'), url.replace('Results', 'results'),
                      url.replace('Results', 'Resuⅼts'), url.replace('%2F', '/'), url + '&another=yes',
                      url.split('?')[0], url.replace('rt-iot', 'rt-\niot')):
            with self.subTest(wrong=wrong):
                accepted, errors = self.validate(wrong, blocks)
                self.assertFalse(accepted)
                self.assertTrue(errors)

    def test_visual_coordinates_require_same_source_after_round_trip(self):
        first, second = slide(1, []), slide(2, [])
        snapshot = {'slides': [first, second]}
        original = Evidence(slideNumber=1, source='image', coordinateSpace='raster_px',
                            imageId=image_context(first)['imageId'], bbox=[0, 100, 1500, 800], observation='Graph')
        accepted, errors = validate_evidence([original], snapshot, {1, 2}, from_model=True)
        self.assertEqual(errors, [])
        wire = evidence_for_model(accepted, snapshot)
        for bad in ({'imageId': None}, {'slideNumber': 2}, {'bbox': [0, 100, 1601, 800]},
                    {'bbox': [0, 800, 1500, 100]}, {'coordinateSpace': 'pdf_points'}):
            value = Evidence.model_validate(wire[0] | bad)
            actual, errors = validate_evidence([value], snapshot, {1, 2}, from_model=True)
            self.assertFalse(actual)
            self.assertTrue(errors)
        self.assertEqual(validate_evidence([Evidence.model_validate(wire[0])], snapshot, {1, 2}, from_model=True),
                         (accepted, []))


def profile(*rules):
    return {'id': 'demo', 'label': 'demo', 'source': 'fixture', 'revision': '1', 'rules': [
        {'id': rule, 'group': 'Science', 'requirement': 'Support the claim.', 'correct': 'Yes', 'incorrect': 'No',
         'scope': 'deck', 'kind': 'requirement', 'severity': 'major', 'weight': 1, 'verifyPass': True}
        for rule in rules]}


async def run(model, rules, pages=2):
    async def progress(*args):
        pass

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'source.pdf'
        make_pdf(path, count=pages)
        pipe = PresentationPipeline(Settings(concurrency=1, image_size=350), ask=model)
        result, _ = await pipe.run({'filePath': str(path), 'originalName': path.name, 'provider': 'openrouter',
                                    'model': 'demo', 'language': 'en', 'criteria': profile(*rules)},
                                   path.parent / 'output', progress)
    return result, pipe


class PipelineRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_kuklo_shape_does_not_stop_independent_reviews_or_summary(self):
        normal = FakeModel(violation='P9', absence=True)

        async def fake(**kwargs):
            result = await normal(**kwargs)
            operation, payload, _ = normal.calls[-1]
            if operation == 'evidence_scan' and payload['candidate']['ruleId'] == 'P9':
                notes = result['value']['observations']
                if payload['imageSlideNumbers'] == list(range(1, 7)):
                    result['value'] = {'observations': notes[:2], **notes[2]}
                elif len(notes) > 1:
                    result['value'] = {'observations': notes[:1]}
            return result

        result, pipe = await run(fake, ('P9', 'P10'), pages=7)
        checks = {c['ruleId']: c for c in result['checks']}
        self.assertFalse(pipe.fatal)
        self.assertEqual(checks['P9']['status'], 'uncertain')
        self.assertIn('technical_error', checks['P9']['uncertaintyReasons'])
        self.assertEqual(checks['P10']['status'], 'pass')
        self.assertEqual(result['summaryStatus'], 'generated')
        self.assertEqual(result['diagnostics'][0]['category'], 'schema_validation')
        self.assertEqual(result['diagnostics'][0]['checkId'], 'P9:deck')
        self.assertIsNone(result['score']['value'])

    async def test_one_invalid_candidate_and_its_duplicates_do_not_cancel_valid_rule(self):
        normal = FakeModel()

        async def fake(**kwargs):
            result = await normal(**kwargs)
            if kwargs['operation'] == 'presentation_criteria_check':
                rows = result['value']['results']
                rows[0] = rows[0] | {'status': 'forbidden'}
                rows.extend([rows[1] | {'unknown': 'duplicate'}])
            return result

        result, _ = await run(fake, ('P8', 'P9', 'P10'))
        self.assertEqual([c['status'] for c in result['checks']], ['not_checked', 'not_checked', 'pass'])
        self.assertEqual(result['diagnostics'][0]['ruleIds'], ['P8', 'P9'])
        self.assertIsNone(result['score']['value'])

    async def test_recovered_quote_does_not_confirm_a_rejected_claim(self):
        normal = FakeModel(violation='P8', reject=True)

        async def fake(**kwargs):
            result = await normal(**kwargs)
            if kwargs['operation'] == 'presentation_criteria_check':
                for ref in result['value']['results'][0]['evidence']:
                    ref['quote'] = ref['quote'].replace('method experiment', 'method\u00a0  experiment')
                    ref['blockId'] = 'wrong'
            return result

        result, _ = await run(fake, ('P8',))
        check = result['checks'][0]
        self.assertEqual(check['evidence'][0]['recovery'], 'normalized_text')
        self.assertEqual(check['status'], 'uncertain')
        self.assertEqual(check['uncertaintyReasons'], ['insufficient_evidence'])
        self.assertEqual(result['issueGroups'], [])

    async def test_diagnostics_distinguish_operational_failures(self):
        parse = ValueError('raw response must not be persisted')
        parse.raw_response = 'unparseable'
        cases = [
            (client.ModelHttpError('temporary', 503), 'provider_api', False),
            (client.ModelHttpError('forbidden', 403), 'provider_api', True),
            (httpx.ReadTimeout('deadline'), 'timeout', False),
            (httpx.ConnectError('no connection'), 'transport', False),
            (httpx.UnsupportedProtocol('bad local configuration'), 'internal_error', False),
            (client.InvalidModelResponse('bad envelope'), 'invalid_response', False),
            (parse, 'parse_error', False),
            (RuntimeError('local forbidden timeout'), 'internal_error', False),
            (FileNotFoundError('missing PNG'), 'missing_data', False),
        ]
        for error, category, fatal in cases:
            with self.subTest(category=category):
                ask = AsyncMock(side_effect=error)
                pipe = PresentationPipeline(Settings(), ask=ask)
                pipe.snapshot, pipe.provider, pipe.model, pipe.language = {'slides': []}, 'openrouter', 'demo', 'en'
                self.assertIsNone(await pipe.call('summary', Summary, {}))
                self.assertEqual(pipe.errors[0]['category'], category)
                self.assertEqual(pipe.fatal, fatal)
                self.assertNotIn(str(error), json.dumps(pipe.errors))

    async def test_png_that_does_not_match_snapshot_is_never_sent(self):
        ask = AsyncMock(return_value={'value': {'text': 'Done'}, 'usage': empty_usage()})
        pipe = PresentationPipeline(Settings(), ask=ask)
        pipe.provider, pipe.model, pipe.language = 'openrouter', 'demo', 'en'
        pipe.snapshot = {'slides': [slide(1, [])]}
        pipe.snapshot['slides'][0]['image'].update(path='1.png', mimeType='image/png')
        with tempfile.TemporaryDirectory() as tmp:
            pipe.output = Path(tmp)
            (pipe.output / '1.png').write_bytes(b'changed source image')
            self.assertIsNone(await pipe.call('summary', Summary, {}, image_numbers=[1]))
            ask.assert_not_awaited()
            self.assertEqual(pipe.errors[0]['category'], 'missing_data')
            self.assertEqual(pipe.errors[0]['slideNumbers'], [1])
            self.assertIsNotNone(await pipe.call('summary', Summary, {}))

    async def test_only_transient_provider_failures_are_retried(self):
        good = ('{"text":"done"}', {})
        cases = [
            ([client.ModelHttpError('temporary', 503), good], None, 2),
            ([httpx.ReadTimeout('timeout'), good], None, 2),
            ([RuntimeError('local timeout'), good], RuntimeError, 1),
            ([httpx.UnsupportedProtocol('local configuration'), good], httpx.UnsupportedProtocol, 1),
            ([client.InvalidModelResponse('unavailable'), good], client.InvalidModelResponse, 1),
            ([('not JSON', {}), good], ValueError, 1),
        ]
        for replies, error, calls in cases:
            with self.subTest(error=error, calls=calls):
                transport = AsyncMock(side_effect=replies)
                reserve = AsyncMock(return_value=SimpleNamespace(wait_ms=0, release=lambda: None))
                with patch.object(client, '_openrouter', transport), patch.object(client, 'reserve_model_capacity', reserve), \
                        patch.object(client, 'adaptive_attempt_limit', return_value=2), \
                        patch.object(client, 'penalize_model_capacity'), patch.object(asyncio, 'sleep', AsyncMock()):
                    call = client.ask_structured_json(provider='openrouter', model='demo', system_prompt='test',
                                                      user_message='{}', operation='presentation_summary')
                    if error:
                        with self.assertRaises(error):
                            await call
                    else:
                        self.assertEqual((await call)['value'], {'text': 'done'})
                self.assertEqual(transport.await_count, calls)
