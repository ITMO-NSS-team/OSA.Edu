import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock

from backend.app.presentations.config import Settings
from backend.app.presentations.claim_first import quantities, visual_links
from backend.app.presentations.criteria import load_profile
from backend.app.presentations.pipeline import PresentationPipeline
from backend.app.presentations.revision_plan import revision_plan
from backend.tests.test_presentations import FakeModel, make_pdf


class ClaimModel(FakeModel):
    invalid = False
    empty = False
    omit = False
    drift = False
    bibliography = False
    bad_review = False
    drift_always = False
    malformed = False
    advice = False

    async def __call__(self, **kwargs):
        data = json.loads(kwargs['user_message'])
        op = data['operation']
        if op == 'claim_inventory':
            rows = [dict(page=n, claims=[dict(text=f'Measurement {n}', kind='result', rules=['P11'],
                    block=next(iter(data['pages'][str(n)])), related=[3-n])]) for n in data['targets']]
            if self.bibliography:
                rows[1]['claims'][0].update(kind='библиографическая запись', rules=[])
            if self.empty:
                rows = [r for r in rows if r['page'] != 1]
        elif op == 'claim_binding':
            unit = data['sourceClaim']
            rows = [dict(id=unit['id'], checks=dict.fromkeys(unit['rules'], 'pass'),
                         reason='The measurement itself matches the table.')]
        elif op in ('claim_assessment', 'claim_completeness'):
            rows = []
            for u in data['units']:
                if self.omit and u['id'] == 'c1.1' and not data['attempt']:
                    continue
                checks = dict.fromkeys(u['rules'], 'pass')
                problems = []
                if u['page'] == 1 or u['id'] == 'global.P8':
                    rule = u['rules'][0]
                    checks[rule] = 'violation'
                    problems = [dict(rule=rule, target=1, status='violation',
                        basis='absence' if rule == 'P8' else 'observed', text='Fix '+issue,
                        evidence=['fake' if self.invalid else 's1-b1'])
                        for issue in (['protocol'] if rule == 'P8' else ['runtime','accuracy'])]
                if self.malformed and u['id'] == 'c1.1' and not data['attempt']:
                    rows.append({'bad': True})
                    continue
                if self.advice and u['id'] == 'c1.1':
                    checks['P11'] = 'uncertain'
                    for problem in problems:
                        problem['status'] = 'uncertain'
                if (self.drift_always or self.drift and not data['attempt']) and u['id'] == 'c1.1':
                    problems[0].update(target=2,evidence=['s2-b1'])
                rows.append(dict(id=u['id'], checks=checks, reason='Checked both pages', problems=problems))
        elif op == 'finding_reviewer':
            rows = [dict(findingId=x['findingId'], verdict='violation', reason='Checked independently.')
                    for x in data['findings']]
            if self.advice:
                rows[0]['verdict'] = 'recommendation'
            if 'claimSupport' in data['decisionSchema']['properties']:
                for row in rows:
                    row.update(claimSupport='supported', refutedElsewhere=False,
                               defect='confirmed' if row['verdict']=='violation' else 'unproven',
                               explanation=next(x['problem'] for x in data['findings'] if x['findingId']==row['findingId']))
            if self.bad_review and 'Предыдущая замена' not in data['instruction']:
                rows[0]['evidence'] = [dict(slideNumber=1, source='text', blockId='s1-b1', quote='invented')]
        elif op == 'finding_deduplication':
            return {'value': {'groups':[]}}
        else:
            return await super().__call__(**kwargs)
        self.calls.append((op,data,len(kwargs.get('images') or [])))
        return {'value': {'results':rows}}


class ClaimFirstTests(unittest.IsolatedAsyncioTestCase):
    def test_numeric_detail_prevents_lossy_merge(self):
        first = quantities({'explanation': 'Слайд 1. Рост 4,3 п.п. по A и 8,9 п.п. по B.'})
        second = quantities({'explanation': 'Слайд 2. Рост 4.3 п.п. по A.'})
        self.assertTrue(second < first)

    def test_find_chart_outside_original_packet(self):
        row = dict(sourceClaim='Throughput increases with queue depth', anchorSlides=[9], relatedSlides=[5])
        visual_links([row], {2: 'Chart of throughput by queue depth', 3: 'Other data', 5: 'Queue',
                             9: 'Throughput increases with queue depth'})
        self.assertEqual(row['contextSlides'], [9,5,2])

    async def run_case(self, **flags):
        model = ClaimModel()
        for k,v in flags.items():
            setattr(model,k,v)
        with tempfile.TemporaryDirectory() as folder:
            pdf = Path(folder)/'deck.pdf'
            make_pdf(pdf)
            job = dict(id='sample', originalName=pdf.name, filePath=str(pdf), provider='openrouter',
                       model='test', language='en', criteria=load_profile())
            pipe = PresentationPipeline(Settings(claim_first=True, image_size=500), ask=model)
            result,_ = await pipe.run(job, Path(folder)/'run', AsyncMock())
            trace = json.loads((Path(folder)/'run/independent_findings.json').read_text())
        return result, trace, model.calls

    async def test_no_deck_fallback_and_all_dispositions(self):
        r,t,calls = await self.run_case()
        self.assertEqual(len(r['checks']),18)
        self.assertEqual(len(t['units']),16)
        self.assertEqual(len(t['findings']),3)
        self.assertIn('global.P14',t['units'])
        self.assertTrue(all(c['scope']=='slide' for op,p,_ in calls if op=='criteria_check' for c in p['rules']))
        self.assertEqual(sum(op=='criteria_check' for op,_,_ in calls),2)
        self.assertTrue(all(len(p['localAnalysis'])==2 for op,p,_ in calls if op=='claim_completeness'))
        self.assertEqual(len(t['units']['c1.1']['after']),2)
        self.assertEqual(t['units']['c2.1']['reviewState'],'not_referred')
        self.assertEqual(sum(len(c['items']) for c in revision_plan(r)['cards']),3)

    async def test_incomplete_inventory_never_supports_absence(self):
        r,t,_ = await self.run_case(empty=True)
        self.assertEqual(t['missingPages'],[1])
        self.assertEqual(next(c for c in r['checks'] if c['ruleId']=='P8')['status'],'uncertain')
        self.assertFalse(r['completion']['technicalComplete'])

    async def test_invalid_source_is_not_silently_passed(self):
        r,t,_ = await self.run_case(invalid=True)
        self.assertIn('P11',t['missingRules'])
        self.assertEqual(r['outcome'],'partial')
        self.assertNotIn('violation',[c['status'] for c in r['checks']])

    async def test_only_missing_ids_retried(self):
        r,t,calls = await self.run_case(omit=True)
        retry = [u['id'] for op,d,_ in calls if op=='claim_assessment' and d['attempt'] for u in d['units']]
        self.assertEqual(retry,['c1.1'])
        self.assertFalse(t['missingRules'])

    async def test_unrelated_target_is_repaired_not_silently_counted(self):
        _,t,calls = await self.run_case(drift=True)
        self.assertEqual(t['findings']['c1.1.1']['anchorSlides'], [1])
        self.assertEqual([[u['id'] for u in payload['units']] for op,payload,_ in calls
                          if op == 'claim_assessment' and payload['attempt']], [['c1.1']])

    async def test_metadata_kept_in_context_without_fabricated_findings(self):
        _,t,calls = await self.run_case(bibliography=True)
        self.assertEqual(t['contextOnly'][0]['id'],'c2.1')
        self.assertNotIn('c2.1',t['units'])
        self.assertTrue(all('2' in payload['pages'] for op,payload,_ in calls if op == 'claim_completeness'))

    async def test_forged_review_source_requires_fresh_review(self):
        _,t,calls = await self.run_case(bad_review=True)
        self.assertEqual(len([op for op,_,_ in calls if op=='finding_reviewer']), 2)
        row = t['findings']['c1.1.1']
        self.assertIn('invalidReview',row)
        self.assertNotIn('invented',str(row['validatedEvidence']))

    async def test_repeated_drift_requires_literal_check(self):
        _,t,calls = await self.run_case(drift_always=True)
        self.assertEqual([d['sourceClaim']['id'] for op,d,_ in calls if op == 'claim_binding'], ['c1.1'])
        self.assertEqual(t['units']['c1.1']['before']['checks'], {'P11': 'pass'})
        self.assertFalse(t['units']['c1.1']['findings'])
        self.assertFalse(t['missingRules'])

    async def test_recovery_requires_all_decisions(self):
        for invalid in [False, True]:
            r,t,_ = await self.run_case(malformed=True, invalid=invalid)
            error = next(e for e in r['diagnostics'] if e['stage'] == 'claim_assessment')
            self.assertEqual(bool(error.get('recovered')), not invalid)
            self.assertEqual(r['completion']['technicalComplete'], not invalid)

    async def test_uncertainty_can_yield_advice_but_no_accusation(self):
        _,t,_ = await self.run_case(advice=True)
        self.assertEqual(t['units']['c1.1']['after'],
                         {'c1.1.1': 'recommendation', 'c1.1.2': 'uncertain'})

    async def test_merged_target_pages_survive_rendering(self):
        r,_,_ = await self.run_case()
        check = next(c for c in r['checks'] if c['ruleId']=='P11')
        check['explanation'] = 'Слайды 1, 2. Исправьте оба вывода.'
        items = [i for c in revision_plan(r)['cards'] for i in c['items']]
        item = next(i for i in items if i['id'] == check['primaryFindingId'])
        self.assertEqual(item['targets'], [1,2])
        self.assertEqual(item['text'], 'Исправьте оба вывода.')
