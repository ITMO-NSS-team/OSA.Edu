from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from backend.app.presentations.claim_numbers import NumberReference, NumericCell, audit_numbers
from backend.app.presentations.claim_review import (
    ClaimDecision, ClaimReviewBatch, ClaimSeed, assign_claims, collect_claim_reviews, finalize_claims, identify_rows,
)
from backend.app.presentations.config import Settings
from backend.app.presentations.evidence import validate_evidence
from backend.app.presentations.models import Evidence, Verification

SNAPSHOT = {'source': {'sha256': 'x' * 64}, 'slides': [{
    'number': 1, 'width': 100, 'height': 100, 'image': {'sha256': 'b' * 64, 'width': 200, 'height': 200},
    'textBlocks': [{'id': 's1-a', 'text': 'Model A\n0.965\n0.970', 'bbox': [0, 0, 40, 30]},
                   {'id': 's1-b', 'text': 'Model B\n0.965\n0.968', 'bbox': [0, 30, 40, 60]},
                   {'id': 's1-c', 'text': 'The model is better.', 'bbox': [0, 60, 40, 100]}],
}]}
A = Evidence(slideNumber=1, source='text', blockId='s1-a', quote='Model A\n0.965\n0.970')
B = Evidence(slideNumber=1, source='text', blockId='s1-b', quote='Model B\n0.965\n0.968')
C = Evidence(slideNumber=1, source='text', blockId='s1-c', quote='The model is better.')
CELL = NumericCell(cellId='f1/a/median', source=A, documentSha256='x'*64, series='F1', row='Model A',
                   column='median', unit='ratio', aggregate='median', literal='0.965', trust='native_pdf', textLine=1)
NUMBER = NumberReference(cellId=CELL.cellId, value=Decimal('.965'), literal='0.965', unit='ratio', aggregate='median')


def seed(text='The model is better.', **kwargs):
    return ClaimSeed(slideNumber=1, statement=text, initialStatus='violation', evidence=[C], **kwargs)


def decision(key, status='pass', evidence=None, numbers=None, reason='Supports the stated scope.'):
    return ClaimDecision(claimId=key, status=status, reason=reason,
                         evidence=[C] if evidence is None else evidence, numbers=numbers or [])


class ClaimContractTests(unittest.TestCase):
    def test_one_claim_preserved_and_uses_unchanged_default(self):
        claims, _ = assign_claims('x', [seed()])
        key = next(iter(claims))
        result = finalize_claims(claims, {key: decision(key)}, [], SNAPSHOT, [], validate_numeric=True)
        self.assertEqual(result['status'], 'pass')
        self.assertEqual(json.loads(json.dumps(result))['claims'][0]['initialStatus'], 'violation')
        self.assertEqual(result['claims'][0]['claimId'], key)
        self.assertEqual(Settings().reviewer_mode, 'full')
        self.assertEqual(Settings(reviewer_mode='selective').reviewer_mode, 'selective')
        self.assertEqual(Verification.model_validate({'verdict': 'confirmed', 'reason': 'Old report'}).verdict,
                         'confirmed')

    def test_duplicate_seeds_and_ids_are_deterministic(self):
        claims, duplicates = assign_claims('x', [seed(), seed('The  model is better.'), seed('Independent claim')])
        self.assertEqual(len(claims), 2)
        self.assertEqual(duplicates, [next(iter(claims))])
        self.assertEqual(set(assign_claims('x', [seed('Independent claim'), seed()])[0]), set(claims))
        self.assertNotEqual(set(assign_claims('another document', [seed()])[0]), {next(iter(claims))})

    def test_missing_duplicate_and_unexpected_decisions_never_merge(self):
        row = decision('first').model_dump(mode='json', exclude_none=True)
        invalid = decision('bad').model_dump(mode='json', exclude_none=True) | {'status': 'unrecognized'}
        good = decision('valid').model_dump(mode='json', exclude_none=True)
        kept, unresolved, diag = identify_rows(
            [row, row, {'status': 'pass'}, invalid, good, {'claimId':'extra'}],
            {'first', 'absent', 'bad', 'valid'})
        self.assertEqual(list(kept), ['valid'])
        self.assertEqual(unresolved, {'first':'duplicate_decision','absent':'missing_decision','bad':'invalid_decision'})
        self.assertEqual(diag['malformedRows'], 1)
        self.assertEqual(diag['unexpectedIds'], ['extra'])

    def test_invalid_evidence_of_one_claim_does_not_change_others(self):
        claims, _ = assign_claims('x', [seed(), seed('Separate result'), seed('Another statement')])
        one, two, three = claims
        reviews = {one: decision(one, 'violation'), two: decision(two, evidence=[C.model_copy(update={'quote':'fake'})])}
        result = finalize_claims(claims, reviews, [], SNAPSHOT, [], validate_numeric=True)
        self.assertEqual([x['status'] for x in result['claims']], ['violation', 'uncertain', 'uncertain'])
        self.assertEqual(result['status'], 'violation')
        self.assertFalse(result['coverageComplete'])
        self.assertEqual(result['claims'][1]['issues'], ['invalid_review_evidence'])
        self.assertEqual(result['claims'][2]['issues'], ['missing_decision'])
        reviews[one] = decision(one, 'pass')
        result = finalize_claims(claims, reviews, [], SNAPSHOT, [], validate_numeric=True)
        self.assertEqual(result['status'], 'uncertain')
        self.assertEqual(result['claims'][0]['initialStatus'], 'violation')

    def test_evidence_from_adjacent_slide_alone_does_not_close_claim(self):
        snapshot = deepcopy(SNAPSHOT)
        snapshot['slides'].append({
            'number': 2, 'width': 100, 'height': 100,
            'textBlocks': [{'id': 's2-a', 'text': 'A different result.', 'bbox': [0, 0, 30, 30]}],
        })
        other = Evidence(slideNumber=2, source='text', blockId='s2-a', quote='A different result.')
        claims = {'a': seed()}
        result = finalize_claims(claims, {'a': decision('a', evidence=[other])}, [], snapshot, [],
                                 validate_numeric=False)
        self.assertEqual(result['claims'][0]['status'], 'uncertain')
        self.assertEqual(result['claims'][0]['issues'], ['invalid_review_evidence'])


class ClaimRetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_row_retried_alone_and_prior_result_unchanged(self):
        claims = {'a': seed(), 'b': seed('Separate result'), 'c': seed('Yet another result')}
        reply1 = ClaimReviewBatch(results=[decision('a').model_dump(mode='json'),
                                          decision('c', 'violation').model_dump(mode='json')])
        reply2 = ClaimReviewBatch(results=[decision('b', 'uncertain').model_dump(mode='json')])
        pipe = SimpleNamespace(call=AsyncMock(side_effect=[reply1, reply2]), fatal=False)
        found, attempts = await collect_claim_reviews(pipe, claims, {'id':'P11'}, [], [], [], [], retry_missing=True)
        self.assertEqual([item['requested'] for item in attempts], [['a','b','c'], ['b']])
        self.assertEqual([row.status for row in found.values()], ['pass','violation','uncertain'])
        self.assertEqual(pipe.call.await_count, 2)

    async def test_retry_limit_keeps_input_and_leaves_unresolved(self):
        claims = {'a': seed(), 'b': seed('Separate result')}
        pipe = SimpleNamespace(call=AsyncMock(return_value=ClaimReviewBatch(
            results=[decision('a').model_dump(mode='json')])), fatal=False)
        reviews, attempts = await collect_claim_reviews(pipe, claims, {'id':'P11'}, [], [], [], [], retry_missing=True)
        out = finalize_claims(claims, reviews, attempts, SNAPSHOT, [], validate_numeric=False)
        self.assertEqual(out['claims'][1]['statement'], 'Separate result')
        self.assertEqual(out['claims'][1]['issues'], ['missing_decision'])
        self.assertEqual(out['status'], 'uncertain')
        self.assertEqual(pipe.call.await_count, 2)


class NumericProofTests(unittest.TestCase):
    def audit(self, reference=NUMBER, evidence=None, cells=None, reason='', snapshot=SNAPSHOT):
        refs, _ = validate_evidence([A] if evidence is None else evidence, snapshot, {1}, from_model=True)
        return audit_numbers([reference], reason, [CELL] if cells is None else cells,
                             snapshot, {1}, refs, required=True)[0]

    def test_correct_value_and_wrong_digit(self):
        self.assertEqual(self.audit()['status'], 'verified')
        wrong = NUMBER.model_copy(update={'value': Decimal('.968'), 'literal':'0.968'})
        result = self.audit(wrong)
        self.assertEqual(result['reason'], 'value_mismatch')
        self.assertEqual(result['sourceLiteral'], '0.965')
        self.assertEqual(result['reference']['literal'], '0.968')

    def test_same_number_different_row_units_and_aggregates(self):
        self.assertEqual(self.audit(evidence=[B])['reason'], 'cell_not_covered_by_evidence')
        self.assertEqual(self.audit(NUMBER.model_copy(update={'unit':'%'}))['reason'], 'unit_mismatch')
        self.assertEqual(self.audit(NUMBER.model_copy(update={'aggregate':'mean'}))['reason'], 'aggregate_mismatch')

    def test_ambiguity_unknown_cells_and_snapshot_identity(self):
        self.assertEqual(self.audit(cells=[CELL, CELL])['reason'], 'ambiguous_cell')
        self.assertEqual(self.audit(cells=[])['reason'], 'unknown_cell')
        stale = deepcopy(SNAPSHOT)
        stale['source']['sha256'] = 'y' * 64
        self.assertEqual(self.audit(snapshot=stale)['reason'], 'different_document')

    def test_unverified_visual_number_and_number_without_cell(self):
        visual = Evidence(slideNumber=1, source='image', coordinateSpace='raster_px', imageId='s1-'+'b'*16,
                          bbox=[0, 0, 70, 70], observation='Unindexed plot.')
        refs, _ = validate_evidence([visual], SNAPSHOT, {1}, from_model=True)
        rows = audit_numbers([], 'The value is 0.968.', [], SNAPSHOT, {1}, refs, required=True)
        self.assertIn('required_numeric_reference_missing', [row['reason'] for row in rows])
        self.assertIn('unlinked_measurement', [row['reason'] for row in rows])
        self.assertEqual(self.audit(evidence=[visual], cells=[])['status'], 'unverifiable')

    def test_same_raw_review_projected_with_and_without_numeric_gate(self):
        claims = {'one':seed(requiresNumeric=True)}
        reviews = {'one':decision('one', 'violation', evidence=[A],
                                   numbers=[NUMBER.model_copy(update={'value':Decimal('.968'), 'literal':'0.968'})])}
        b = finalize_claims(claims, reviews, [], SNAPSHOT, [CELL], validate_numeric=False)
        c = finalize_claims(claims, reviews, [], SNAPSHOT, [CELL], validate_numeric=True)
        self.assertEqual([b['status'], c['status']], ['violation','uncertain'])
        self.assertEqual(b['claims'][0]['reviewNumbers'], c['claims'][0]['reviewNumbers'])
        self.assertEqual(c['claims'][0]['issues'], ['numeric_evidence_unverified'])
