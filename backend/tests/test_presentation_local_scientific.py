from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

import pymupdf

from backend.app.presentations.config import Settings
from backend.app.presentations.criteria import load_profile
from backend.app.presentations.local_scientific import HYBRID_RULES, LocalScientificChecks
from backend.app.presentations.pipeline import PresentationPipeline
from backend.app.presentations.reporting import report_to_pdf
from backend.app.util import empty_usage
from backend.tests.test_presentations import FakeModel, make_pdf, source_evidence


class LocalScientificTests(unittest.IsolatedAsyncioTestCase):
    async def test_profile_with_no_hybrid_deck_rules_needs_no_local_requests(self):
        settings = Settings(local_scientific_checks=True)
        pipe = PresentationPipeline(settings, ask=FakeModel())
        local = LocalScientificChecks(pipe)
        await local.collect([{'id': 'P8', 'scope': 'slide'}, {'id': 'P1', 'scope': 'deck'}])
        self.assertEqual(local.audit()['batches'], [])
        self.assertEqual(local.audit()['findings'], [])

    async def simulate(self, root, *, enabled):
        source = root / 'source.pdf'
        make_pdf(source, count=7)
        fake = FakeModel(violation='P8')

        async def ask(**kwargs):
            payload = json.loads(kwargs['user_message'])
            if payload['operation'] == 'local_scientific':
                anchor = payload['scopeSlideNumbers']
                evidence = source_evidence(payload['slides'][0])
                rows = [{'ruleId': rule['id'], 'groups': []} for rule in payload['rules']]
                if 1 in anchor:
                    p8 = next(row for row in rows if row['ruleId'] == 'P8')
                    p8['groups'] = [{'topic': 'Method and appendix', 'slideNumbers': [1, 7],
                        'observations': [{'explanation': name, 'evidence': [evidence]}
                                         for name in ('Supported finding', 'Invalid quote', 'Appendix resolves it',
                                                      'Lost by reviewer', 'Covered by primary', 'Second independent issue')]}]
                fake.calls.append(('local_scientific', payload, len(kwargs['images'])))
                return {'value': {'rules': rows}, 'usage': empty_usage()}
            response = await fake(**kwargs)
            if payload['operation'] == 'criteria_check' and 'localAnalysis' in payload:
                decisions = []
                for row in payload['localAnalysis']['localFindings']:
                    label = row['explanation']
                    decision = {'id': row['id'], 'verdict': 'confirmed', 'reason': 'Cross-slide check.',
                                'explanation': label}
                    if label == 'Invalid quote':
                        decision['evidence'] = [{**row['evidence'][0], 'quote': 'Invented quote'}]
                    if label == 'Appendix resolves it':
                        decision['verdict'] = 'rejected'
                    decisions.append(decision)
                response['value']['localFindings'] = decisions
            if payload['operation'] == 'evidence_validation' and 'localFindings' in payload:
                statuses = {'Covered by primary': 'covered_by_primary'}
                response['value']['localFindings'] = [
                    {'id': row['id'], 'verdict': statuses.get(row['explanation'], 'confirmed'),
                     'reason': 'I checked the images and native text.'}
                    for row in payload['localFindings'] if row['explanation'] != 'Lost by reviewer']
            return response

        async def progress(*args):
            pass

        pipe = PresentationPipeline(Settings(local_scientific_checks=enabled), ask=ask)
        job = {'provider': 'openrouter', 'model': 'test', 'language': 'en',
               'criteria': load_profile(), 'filePath': str(source), 'originalName': source.name}
        result, _ = await pipe.run(job, root / 'out', progress)
        return result, fake.calls

    async def test_complete_rule_coverage_and_pdf_findings_keep_the_original_score(self):
        with tempfile.TemporaryDirectory() as old, tempfile.TemporaryDirectory() as new:
            baseline, old_calls = await self.simulate(Path(old), enabled=False)
            localized, calls = await self.simulate(Path(new), enabled=True)
            audit = json.loads((Path(new) / 'out/local_scientific.json').read_text())

        self.assertEqual(localized['score'], baseline['score'])
        self.assertEqual(localized['plan'], baseline['plan'])
        self.assertFalse(any(stage == 'local_scientific' for stage, _, _ in old_calls))
        local = [(payload, images) for stage, payload, images in calls if stage == 'local_scientific']
        self.assertEqual([payload['scopeSlideNumbers'] for payload, _ in local], [[1, 2, 3, 4], [5, 6, 7]])
        self.assertTrue(all({row['id'] for row in payload['rules']} == HYBRID_RULES
                            and len(payload['scopeSlideNumbers']) == images for payload, images in local))
        self.assertEqual(localized['diagnostics'], [])
        self.assertEqual(audit['groupsByRule']['P8'][0]['slideNumbers'], [1, 7])
        for stage, payload, _ in calls:
            if stage != 'criteria_check':
                continue
            if len(payload['scopeSlideNumbers']) == 1:
                self.assertNotIn('localAnalysis', payload)
            else:
                self.assertEqual(len(payload['slides']), 7)
                if {'P1', 'P16'}.intersection(rule['id'] for rule in payload['rules']):
                    self.assertIn('P8', payload['localAnalysis']['groupsByRule'])
        states = {row['explanation']: row for row in audit['findings']}
        self.assertEqual(states['Appendix resolves it']['global']['verdict'], 'rejected')
        self.assertTrue(states['Invalid quote']['global']['evidenceErrors'])
        self.assertEqual(states['Lost by reviewer']['reviews'][0]['verdict'], 'missing')
        self.assertFalse(states['Lost by reviewer']['report']['included'])
        self.assertEqual(states['Covered by primary']['report']['via'], 'covered_by_primary')
        p8 = next(row for row in localized['checks'] if row['ruleId'] == 'P8')
        self.assertTrue(p8['verification']['imageCoverageComplete'])
        self.assertEqual(len(p8['additionalFindings']), 2)
        with pymupdf.open(stream=report_to_pdf('source.pdf', localized), filetype='pdf') as pdf:
            text = ' '.join(page.get_text() for page in pdf)
        self.assertIn('Supported finding', text)
        self.assertIn('Second independent issue', text)
        self.assertNotIn('Invalid quote', text)
        self.assertNotIn('Lost by reviewer', text)
