from __future__ import annotations

from copy import deepcopy
import json
import unittest

from backend.app.presentations.visual import reuse_analysis
from backend.tests.test_presentation_stage3 import run
from backend.tests.test_presentations import FakeModel


class VisualRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def with_scan(self, mutate, rules=('P9',)):
        normal = FakeModel(violation='P9', absence=True)
        sent = []

        async def fake(**kwargs):
            result = await normal(**kwargs)
            operation, payload, _ = normal.calls[-1]
            if operation == 'evidence_scan' and payload['candidate']['ruleId'] == 'P9':
                numbers = payload['imageSlideNumbers']
                sent.append(numbers)
                return mutate(result, payload)
            return result

        result, pipe = await run(fake, rules, pages=7)
        check = result['checks'][0]
        return result, pipe, check['verification']['visualAnalysis'], sent

    async def test_complete_batch_does_not_repeat_and_unclear_is_distinct_from_neutral(self):
        def unclear(result, payload):
            if 1 in payload['imageSlideNumbers']:
                result['value']['observations'][0]['relation'] = 'unclear'
            return result

        result, _, audit, calls = await self.with_scan(unclear)
        self.assertEqual(calls, [[1, 2, 3, 4, 5, 6], [7]])
        self.assertTrue(audit['complete'])
        self.assertEqual([row['outcome'] for row in audit['batches'][0]['slides'][:2]], ['unclear', 'neutral'])
        self.assertEqual(result['checks'][0]['status'], 'uncertain')  # absence cannot be inferred
        self.assertEqual(len(result['factStore']['facts']), 7)

    async def test_retries_only_missing_slides_and_merges_batches(self):
        for missing in ({3}, {2, 4, 6}):
            with self.subTest(missing=missing):
                def incomplete(result, payload):
                    if len(payload['imageSlideNumbers']) == 6:
                        result['value']['observations'] = [
                            o for o in result['value']['observations'] if o['slideNumber'] not in missing]
                    return result

                result, _, audit, calls = await self.with_scan(incomplete)
                self.assertEqual(calls, [[1, 2, 3, 4, 5, 6], sorted(missing), [7]])
                self.assertTrue(audit['complete'])
                originals = audit['batches'][0]
                retry = audit['batches'][1]
                self.assertEqual(retry['retryOf'], originals['id'])
                self.assertEqual({row['slideNumber'] for row in originals['slides'] if row['outcome'] == 'missing'},
                                 missing)
                self.assertEqual([n['slideNumber'] for n in result['checks'][0]['verification']['imageNotes']],
                                 list(range(1, 8)))
                self.assertEqual(result['checks'][0]['status'], 'violation')
                self.assertEqual(result['score']['value'], 0)

    async def test_invalid_image_id_and_wrong_slide_are_retried_locally(self):
        def mismatched(result, payload):
            if len(payload['imageSlideNumbers']) == 6:
                notes = result['value']['observations']
                notes[0]['evidence'] = [{'slideNumber': 1, 'source': 'image', 'imageId': 's1-forged',
                    'coordinateSpace': 'raster_px', 'bbox': [0, 0, 5, 5], 'observation': 'Wrong PNG'}]
                notes[1]['slideNumber'] = 27  # out of scope, cannot replace expected slide 2
            return result

        result, _, audit, calls = await self.with_scan(mismatched)
        self.assertEqual(calls[1], [1, 2])
        self.assertEqual(audit['batches'][0]['unexpectedSlideNumbers'], [27])
        self.assertEqual(audit['batches'][0]['slides'][0]['reason'], 'invalid_evidence')
        self.assertTrue(audit['complete'])
        self.assertEqual(result['checks'][0]['technicalReasons'], [])

    async def test_partial_schema_keeps_unique_rows_only(self):
        def malformed(result, payload):
            if len(payload['imageSlideNumbers']) == 6:
                notes = result['value']['observations']
                notes[1]['unexpected'] = True
                result['value'] = {'observations': [*notes[:3], notes[2]], **notes[3]}
            return result

        result, _, audit, calls = await self.with_scan(malformed)
        self.assertEqual(calls[1], [2, 3, 5, 6])
        self.assertEqual([row.get('reason') for row in audit['batches'][0]['slides']],
                         [None, 'schema_validation', 'duplicate_observation', None,
                          'missing_observation', 'missing_observation'])
        self.assertTrue(result['diagnostics'][0]['recovered'])
        self.assertTrue(result['completion']['technicalComplete'])

    async def test_unparseable_reply_leaves_no_valid_notes_and_is_retried_once(self):
        failed = False

        def unparseable(result, payload):
            nonlocal failed
            if len(payload['imageSlideNumbers']) == 6 and not failed:
                failed = True
                error = json.JSONDecodeError('truncated', '{', 1)
                error.raw_response = '{'
                raise error
            return result

        result, _, audit, calls = await self.with_scan(unparseable)
        self.assertEqual(calls, [[1, 2, 3, 4, 5, 6], [1, 2, 3, 4, 5, 6], [7]])
        self.assertTrue(audit['complete'])
        self.assertEqual({row['reason'] for row in audit['batches'][0]['slides']}, {'parse_error'})
        self.assertTrue(result['diagnostics'][0]['recovered'])

    async def test_retry_limit_preserves_partial_json_and_independent_rule(self):
        def no_slide_two(result, payload):
            result['value']['observations'] = [o for o in result['value']['observations'] if o['slideNumber'] != 2]
            return result

        result, _, audit, calls = await self.with_scan(no_slide_two, ('P9', 'P10'))
        self.assertEqual(calls, [[1, 2, 3, 4, 5, 6], [2], [7]])
        self.assertFalse(audit['complete'])
        self.assertEqual(audit['batches'][1]['slides'][0]['outcome'], 'missing')
        self.assertEqual([check['status'] for check in result['checks']], ['uncertain', 'pass'])
        self.assertEqual(result['summaryStatus'], 'generated')
        self.assertIsNone(result['score']['value'])
        self.assertIn('incomplete_evidence_review', result['checks'][0]['technicalReasons'])

    async def test_reuse_requires_source_identity_image_ids_and_analysis_version(self):
        normal = FakeModel(violation='P9', absence=True)

        async def fake(**kwargs):
            result = await normal(**kwargs)
            operation, payload, _ = normal.calls[-1]
            if operation == 'evidence_validation' and payload['candidate']['status'] == 'violation':
                result['value'] = {'verdict': 'rejected', 'reason': 'Replace after checking sources.',
                    'correction': {'ruleId': 'P9', 'status': 'pass', 'explanation': 'Quantitative result.',
                                   'evidence': [{'source': 'text', 'slideNumber': 1, 'blockId': 's1-b1',
                                                 'quote': 'experiment F1 0.84'}]}}
            return result

        result, _ = await run(fake, ('P9',), pages=7)
        check = result['checks'][0]
        self.assertEqual(check['status'], 'pass')
        self.assertEqual(len([s for s, _, _ in normal.calls if s == 'evidence_scan']), 2)
        final = check['verification']['visualAnalysis']
        self.assertEqual(len(final['reused']), 7)
        first = check['reviewHistory'][0]
        identity = {key: final[key] for key in ('sourceSha256', 'version')}
        image_ids = {row['slideNumber']: row['imageId'] for row in final['reused']}
        self.assertTrue(reuse_analysis(first, identity, image_ids))
        self.assertIsNone(reuse_analysis(first, identity | {'version': 'other'}, image_ids))
        self.assertIsNone(reuse_analysis(first, identity | {'sourceSha256': 'other'}, image_ids))
        self.assertIsNone(reuse_analysis(first, identity, image_ids | {1: 's1-other'}))
        altered = deepcopy(first)
        altered['imageNotes'][0]['slideNumber'] = 2
        self.assertIsNone(reuse_analysis(altered, identity, image_ids))
