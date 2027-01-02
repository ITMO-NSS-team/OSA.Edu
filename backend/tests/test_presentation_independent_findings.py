from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

import pymupdf

from backend.app.presentations.config import Settings
from backend.app.presentations.criteria import load_profile
from backend.app.presentations.evidence import source_context
from backend.app.presentations.extraction import extract_snapshot
from backend.app.presentations.independent_findings import (
    DecisionBatch, DuplicateBatch, aggregate_findings, deduplicate_findings, init_trace, prepare_findings,
    process_findings, recover_decisions,
)
from backend.app.presentations.local_scientific import LocalBatch, LocalScientificChecks, recover_local
from backend.app.presentations.pipeline import PresentationPipeline
from backend.app.presentations.reporting import report_to_pdf
from backend.app.presentations.scoring import calculate_score
from backend.app.util import empty_usage
from backend.tests.test_presentations import FakeModel, make_pdf, source_evidence


class IndependentFindingTests(unittest.IsolatedAsyncioTestCase):
    async def test_opt_in_pipeline_writes_independent_findings_through_the_normal_entry_point(self):
        baseline = FakeModel()
        observed = []

        async def ask(**kwargs):
            payload = json.loads(kwargs['user_message'])
            stage = payload['operation']
            observed.append(stage)
            if stage == 'local_scientific':
                rows = [{'ruleId': rule['id'], 'groups': []} for rule in payload['rules']]
                next(row for row in rows if row['ruleId'] == 'P15')['groups'] = [
                    {'topic': 'Effects', 'slideNumbers': [1], 'observations': [
                        {'explanation': 'Clarify the measured effect.',
                         'evidence': [source_evidence(payload['slides'][0])]}]}]
                value = {'rules': rows}
            elif stage in {'finding_global', 'finding_reviewer'}:
                value = {'results': [{'findingId': row['findingId'], 'verdict': 'recommendation',
                                      'reason': 'A grounded clarification.'} for row in payload['findings']]}
            elif stage == 'finding_deduplication':
                value = {'groups': []}
            else:
                return await baseline(**kwargs)
            return {'value': value, 'usage': empty_usage()}

        async def progress(*args):
            pass

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'source.pdf'
            make_pdf(source)
            pipe = PresentationPipeline(Settings(independent_findings=True), ask=ask)
            result, _ = await pipe.run({'provider': 'openrouter', 'model': 'test', 'language': 'en',
                'criteria': load_profile(), 'filePath': str(source), 'originalName': source.name}, root / 'out', progress)
            trace = json.loads((root / 'out' / 'independent_findings.json').read_text())

        self.assertIn('finding_global', observed)
        self.assertIn('finding_reviewer', observed)
        check = next(row for row in result['checks'] if row['ruleId'] == 'P15')
        self.assertEqual(check['status'], 'pass')
        self.assertEqual(check['additionalFindings'][0]['status'], 'recommendation')
        self.assertTrue(next(iter(trace['findings'].values()))['publication']['included'])

    async def test_missing_rewrite_does_not_drop_two_distinct_violations_or_double_penalize(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / 'source.pdf'
            make_pdf(path, 3)
            snapshot = extract_snapshot(path, root, path.name, Settings())
        slides = source_context(snapshot, {})
        evidence = source_evidence(slides[0])
        seeds = prepare_findings([
            {'id': key, 'ruleId': 'P15', 'explanation': label,
             'topic': 'Effects', 'slideNumbers': [1, 3], 'anchorSlides': [1],
             'evidence': [evidence], 'localEvidenceErrors': []}
            for key, label in [('a', 'Distinct economy claim'), ('b', 'Distinct structural claim'),
                              ('c', 'Duplicate economy claim'), ('d', 'Candidate without reply'),
                              ('e', 'Unsupported candidate')]], snapshot, archive=True)
        rule = {'id': 'P15', 'scope': 'deck', 'kind': 'requirement', 'severity': 'major',
                'weight': 2, 'requirement': 'Conclusions require support.'}

        class Pipe:
            fatal, numbers, facts, sections, errors = False, {1, 2, 3}, [], [], []
            rules, context = [rule], slides

            async def call(self, operation, schema, payload, **kwargs):
                if operation == 'finding_deduplication':
                    return DuplicateBatch(groups=[{'canonicalId': 'a', 'duplicateIds': ['c'], 'reason': 'Same economy.'}])
                verdicts = {'e': 'rejected'} if operation == 'finding_reviewer' else {}
                return DecisionBatch(results=[
                    {'findingId': item['findingId'], 'verdict': verdicts.get(item['findingId'], 'violation'),
                     'reason': 'Checked with the full source.'}
                    for item in payload['findings'] if item['findingId'] != 'd'])

        pipe = Pipe()
        pipe.snapshot = snapshot
        trace = init_trace(seeds)
        await process_findings(pipe, seeds, trace)
        rows = trace['findings']
        self.assertEqual(rows['d']['reason'], 'missing_decision')
        self.assertEqual(rows['e']['status'], 'rejected')
        self.assertTrue(rows['a']['evidenceValidation']['valid'])
        check = {'id': 'P15:deck', 'ruleId': 'P15', 'kind': 'requirement', 'scope': 'deck',
                 'status': 'pass', 'evidence': [], 'slideNumbers': [1, 2, 3], 'explanation': 'Existing pass.',
                 'technicalStatus': 'complete'}
        checks = [check]
        existing, found, aliases = await deduplicate_findings(pipe, rows, checks, trace)
        aggregate_findings(checks, existing, found, aliases)
        score = calculate_score(checks, [rule])
        self.assertEqual(score['plannedChecks'], 1)
        self.assertEqual(score['value'], 0)
        self.assertEqual(check['primaryFindingId'], 'a')
        self.assertEqual(len(check['additionalFindings']), 1)
        self.assertEqual(rows['c']['duplicateOf']['findingId'], 'a')
        result = {'checks': checks, 'criteria': {'rules': [rule], 'label': 'Test profile'},
                  'language': 'en', 'snapshot': snapshot, 'score': score, 'outcome': 'completed', 'summary': 'Summary'}
        with pymupdf.open(stream=report_to_pdf('source.pdf', result), filetype='pdf') as pdf:
            text = ' '.join(page.get_text() for page in pdf)
        self.assertIn('Distinct economy claim', text)
        self.assertIn('Distinct structural claim', text)
        self.assertNotIn('Duplicate economy claim', text)

    def test_partial_packets_keep_well_formed_rules_and_observations(self):
        observation = {'explanation': 'A real observation', 'evidence': []}
        recoverable = {'topic': 'Context', 'slideNumbers': [1], 'observations': [observation, {'bad': True}]}
        rows, complete = recover_local({'rules': [{'ruleId': 'P8', 'groups': [recoverable, {'ruleId': 'P9', 'groups': []}]}]})
        self.assertEqual(complete, {'P9'})
        self.assertEqual(len(next(row for row in rows if row.ruleId == 'P8').groups[0].observations), 1)
        truncated = '{"rules":[{"ruleId":"P8","groups":[]},{"ruleId":"P9",'
        self.assertEqual(recover_local(truncated)[1], {'P8'})
        self.assertEqual(recover_decisions('{"results":[{"findingId":"ok","verdict":"rejected","reason":"source"},'
                                           '{"findingId":"lost",').results[0]['findingId'], 'ok')

    async def test_local_retry_sends_only_missing_rules_in_smaller_slide_packets(self):
        calls = []

        class Pipe:
            settings, numbers, context, sections, facts, errors, fatal = (
                Settings(independent_findings=True), {1, 2, 3, 4}, [], [], [], [], False)

            async def call(self, operation, model, payload, **kwargs):
                rules = [rule['id'] for rule in payload['rules']]
                calls.append((payload['scopeSlideNumbers'], rules))
                if len(payload['scopeSlideNumbers']) == 4:
                    return LocalBatch(rules=[{'ruleId': 'P8', 'groups': []}])
                return LocalBatch(rules=[{'ruleId': rule, 'groups': []} for rule in rules])

        local = LocalScientificChecks(Pipe())
        await local.collect([{'id': rule, 'scope': 'deck'} for rule in ('P8', 'P11')])
        self.assertEqual(calls, [([1, 2, 3, 4], ['P8', 'P11']), ([1, 2], ['P11']), ([3, 4], ['P11'])])
        self.assertEqual(local.audit()['batches'][0]['missingRules'], [])
