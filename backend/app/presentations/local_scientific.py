from __future__ import annotations

import asyncio
from collections import Counter
from typing import Literal

from pydantic import Field
from pydantic import ValidationError

from ..llm.client import salvage_json_objects
from .evidence import validate_evidence
from .models import CheckResponse, Evidence, Model, Verification

HYBRID_RULES = {f'P{i}' for i in (*range(2, 12), 14, 15)}
GLOBAL_RULES = {'P1', 'P16'}
BATCH_SIZE = 4

LOCAL_INSTRUCTION = (
    'Для каждого критерия верни одну строку ruleId со всеми релевантными смысловыми группами '
    'целевых слайдов. Пустой groups допустим. Объединяй связанные материалы, например описание '
    'метода, условия, сравнения, результаты и приложения. В каждой группе перечисли относящиеся '
    'к ней слайды из всей презентации, включая хотя бы один целевой слайд. Приложения и разделы '
    'презентации равноправны, тип слайда служит подсказкой. Смотри нативный текст и изображения. '
    'Выдели все самостоятельные потенциальные проблемы, которые видны на целевых слайдах, '
    'с конкретным evidence из целевых слайдов. Если здесь не видна опора или объяснение, '
    'сформулируй, какой вопрос проверить по другим слайдам, без вердикта о нарушении. '
    'Локальные наблюдения не доказывают отсутствие сведений во всей презентации. '
    'Не создавай замечание только из-за того, что слайд не относится к требованию. '
    'Одинаковый тезис в одной группе записывай один раз. Разные проблемы сохраняй отдельными строками.'
)
GLOBAL_INSTRUCTION = (
    'Используй группы и локальные наблюдения как указатели на источники. Для P1/P16 проверь '
    'всю презентацию с учётом групп. Для каждого переданного localFinding верни отдельное '
    'решение в localFindings с тем же id. Сверь исходные материалы и возможные опровержения '
    'во всех разделах и приложениях. confirmed — самостоятельное нарушение исходного требования '
    'после сверки всей презентации, rejected — требование выполнено или наблюдение необоснованно, '
    'uncertain — недостаточно данных. Для confirmed дай точную формулировку и исходные ссылки. '
    'basis=absence допустим лишь после проверки всей области. Одно подтверждённое нарушение '
    'достаточно для статуса violation по правилу. Независимые проблемы сохрани даже при совпадении '
    'итоговых статусов. Глобальный результат results может учитывать и самостоятельно найденные проблемы.'
)
REVIEW_INSTRUCTION = (
    'Дополнительно проверь каждый localFinding независимо, по тем же условиям критерия, '
    'по всем источникам и с учётом визуального просмотра. В localFindings верни ровно один '
    'вердикт на каждый id. Подтверждай конкретную формулировку целиком. Используй covered_by_primary '
    'лишь для подтверждённого замечания, уже полностью отражённого в итоговой формулировке по критерию '
    '(с учётом предложенной correction). Дубли других замечаний отмечай rejected с указанием причины. '
    'При неполной проверке используй uncertain.'
)


class LocalObservation(Model):
    explanation: str = Field(min_length=1, max_length=1600)
    evidence: list[Evidence] = Field(max_length=8)


class SemanticGroup(Model):
    topic: str = Field(min_length=1, max_length=240)
    slideNumbers: list[int] = Field(min_length=1)
    observations: list[LocalObservation]


class LocalRule(Model):
    ruleId: str
    groups: list[SemanticGroup]


class LocalBatch(Model):
    rules: list[LocalRule]


def recover_local(value):
    """Keep complete rule rows and sound groups from malformed local output."""
    roots = salvage_json_objects(value, required_key='ruleId') if isinstance(value, str) else (
        value.get('rules', []) if isinstance(value, dict) else [])
    groups, complete, seen = {}, set(), {}

    def visit(row):
        if not isinstance(row, dict) or not isinstance(row.get('ruleId'), str):
            return
        rule_id, children = row['ruleId'], row.get('groups')
        # A truncated-response scan can return both a parent and its nested
        # children. Identical rediscoveries should count only once.
        if any(previous == row for previous in seen.setdefault(rule_id, [])):
            return
        seen[rule_id].append(row)
        try:
            valid = LocalRule.model_validate(row)
        except ValidationError:
            if isinstance(children, list):
                for child in children:
                    if isinstance(child, dict) and 'ruleId' in child:
                        visit(child)
                        continue
                    try:
                        group = SemanticGroup.model_validate(child)
                    except ValidationError:
                        if not isinstance(child, dict) or not isinstance(child.get('observations'), list):
                            continue
                        observations = []
                        for item in child['observations']:
                            try:
                                observations.append(LocalObservation.model_validate(item))
                            except ValidationError:
                                continue
                        try:
                            group = SemanticGroup.model_validate({**child, 'observations': observations})
                        except ValidationError:
                            continue
                    groups.setdefault(rule_id, []).append(group)
        else:
            groups.setdefault(rule_id, []).extend(valid.groups)
            complete.add(rule_id)

    if isinstance(roots, list):
        for root in roots:
            visit(root)
    duplicates = {rule for rule, rows in seen.items() if len(rows) > 1}
    complete.difference_update(duplicates)
    return ([LocalRule(ruleId=rule_id, groups=items) for rule_id, items in groups.items()
             if rule_id not in duplicates], complete)


def local_rows(reply):
    if isinstance(reply, tuple):
        return reply
    rows = reply.rules if reply else []
    counts = Counter(row.ruleId for row in rows)
    return [row for row in rows if counts[row.ruleId] == 1], {rule for rule, count in counts.items() if count == 1}


class GlobalFinding(Model):
    id: str
    verdict: Literal['confirmed', 'rejected', 'uncertain']
    reason: str = Field(min_length=1, max_length=1600)
    explanation: str | None = Field(default=None, min_length=1, max_length=1600)
    evidence: list[Evidence] = Field(default_factory=list, max_length=12)
    basis: Literal['observed', 'absence'] = 'observed'


class LocalizedCheckResponse(CheckResponse):
    localFindings: list[GlobalFinding] = Field(default_factory=list)


class ReviewedFinding(Model):
    id: str
    verdict: Literal['confirmed', 'covered_by_primary', 'rejected', 'uncertain']
    reason: str = Field(min_length=1, max_length=1600)


class LocalizedVerification(Verification):
    localFindings: list[ReviewedFinding] = Field(default_factory=list)


def unique_by_id(rows):
    counts = Counter(row.id for row in rows)
    return {row.id: row for row in rows if counts[row.id] == 1}


class LocalScientificChecks:
    def __init__(self, pipe):
        self.pipe = pipe
        self.batches = []
        self.groups = {rule: [] for rule in sorted(HYBRID_RULES)}
        self.findings = {}

    async def collect(self, rules):
        pipe = self.pipe
        rules = [rule for rule in rules if rule['id'] in HYBRID_RULES and rule['scope'] == 'deck']
        if not rules:
            return
        requested = {rule['id'] for rule in rules}
        numbers = sorted(pipe.numbers)
        outline = [{'number': slide['number'], 'analysis': slide['analysis']} for slide in pipe.context]
        batches = [numbers[index:index+BATCH_SIZE] for index in range(0, len(numbers), BATCH_SIZE)]

        async def scan(batch, selected):
            return await pipe.call('local_scientific', LocalBatch, {
                'rules': selected, 'scopeSlideNumbers': batch, 'structure': pipe.sections, 'outline': outline,
                'slides': [slide for slide in pipe.context if slide['number'] in batch],
                'sharedFacts': [fact for fact in pipe.facts if any(
                    item['slideNumber'] in batch for item in fact['evidence'])],
                'instruction': LOCAL_INSTRUCTION + (
                    ' Поля заполняй кратко. Для установленного факта без потенциальной проблемы оставь observations пустым.'
                    if pipe.settings.independent_findings else ''),
            }, image_numbers=batch, **({'recover': recover_local} if pipe.settings.independent_findings else {}))

        def remember(rows, batch, allowed):
            invalid = set()
            for row in rows:
                if row.ruleId not in allowed:
                    continue
                for group in row.groups:
                    slides = set(group.slideNumbers)
                    if not slides <= pipe.numbers or not slides.intersection(batch):
                        invalid.add(row.ruleId)
                        continue
                    self.groups[row.ruleId].append({'topic': group.topic, 'slideNumbers': sorted(slides)})
                    for observation in group.observations:
                        finding_id = f'{row.ruleId}-local-{len(self.findings)+1}'
                        evidence, errors = validate_evidence(observation.evidence, pipe.snapshot, set(batch), from_model=True)
                        self.findings[finding_id] = {
                            'id': finding_id, 'ruleId': row.ruleId, 'explanation': observation.explanation,
                            'topic': group.topic, 'slideNumbers': sorted(slides), 'anchorSlides': batch,
                            'evidence': evidence, 'rawEvidence': [item.model_dump() for item in observation.evidence],
                            'localEvidenceErrors': errors, 'global': {'verdict': 'missing'}, 'reviews': [],
                        }
            return invalid

        for index, (batch, reply) in enumerate(zip(batches, await asyncio.gather(*(scan(batch, rules) for batch in batches))), 1):
            rows, complete = local_rows(reply)
            if pipe.settings.independent_findings:
                complete -= remember(rows, batch, requested)
                missing = requested - complete
                initial_errors = [error for error in pipe.errors if error['stage'] == 'local_scientific'
                                  and error.get('slideNumbers') == batch]
                retries = []
                if missing and not pipe.fatal:
                    selected = [rule for rule in rules if rule['id'] in missing]
                    recovered = set(missing)
                    for offset in range(0, len(batch), 2):
                        smaller = batch[offset:offset+2]
                        before = len(pipe.errors)
                        rerun = await scan(smaller, selected)
                        retried_rows, covered = local_rows(rerun)
                        covered -= remember(retried_rows, smaller, missing)
                        recovered.intersection_update(covered)
                        if missing <= covered:
                            for error in pipe.errors[before:]:
                                if error['stage'] == 'local_scientific':
                                    error['recovered'] = True
                        retries.append({'slideNumbers': smaller, 'completedRules': sorted(covered & missing)})
                    complete.update(recovered)
                    missing.difference_update(recovered)
                if not missing:
                    for error in initial_errors:
                        error['recovered'] = True
                self.batches.append({'batch': index, 'slideNumbers': batch, 'completedRules': sorted(complete & requested),
                                     'missingRules': sorted(missing), 'retries': retries})
            else:
                counts = Counter(row.ruleId for row in reply.rules) if reply else {}
                self.batches.append({'batch': index, 'slideNumbers': batch, 'ruleCounts': dict(counts)})
                missing = requested - complete
                for rule_id in remember(rows, batch, requested):
                    pipe.errors.append({'stage': 'local_scientific', 'type': 'InvalidSemanticGroup',
                        'category': 'missing_data', 'ruleIds': [rule_id], 'slideNumbers': batch})
            if missing:
                pipe.errors.append({'stage': 'local_scientific', 'type': 'IncompleteLocalBatch',
                    'category': 'missing_data', 'ruleIds': sorted(missing), 'slideNumbers': batch})

    def context(self, rules):
        requested = {rule['id'] for rule in rules}
        groups = self.groups if requested & GLOBAL_RULES else {
            rule: groups for rule, groups in self.groups.items() if rule in requested}
        return {'groupsByRule': groups, 'localFindings': [
            {key: row[key] for key in ('id', 'ruleId', 'explanation', 'topic', 'slideNumbers', 'anchorSlides', 'evidence')}
            for row in self.findings.values() if row['ruleId'] in requested],
            **({'deckObservations': [{key: row[key] for key in ('ruleId', 'explanation', 'slideNumbers')}
                                      for row in self.findings.values() if row['ruleId'] not in requested]}
               if requested & GLOBAL_RULES else {})}

    def accept_global(self, ids, reply, numbers):
        results = unique_by_id(reply.localFindings if isinstance(reply, LocalizedCheckResponse) else [])
        for finding in ids:
            row, decision = self.findings[finding['id']], results.get(finding['id'])
            if decision is None:
                continue
            evidence, errors = validate_evidence(decision.evidence, self.pipe.snapshot, set(numbers), from_model=True)
            if not decision.evidence and not row['localEvidenceErrors']:
                evidence = row['evidence']
            if decision.verdict == 'confirmed' and (not decision.explanation or not evidence):
                errors.append('Подтверждённое замечание требует формулировку и корректную ссылку.')
            row['global'] = {**decision.model_dump(), 'evidence': evidence, 'evidenceErrors': errors}

    def review_context(self, rule_id):
        return [{'id': row['id'], 'explanation': row['global']['explanation'],
                 'basis': row['global']['basis'], 'evidence': row['global']['evidence']}
                for row in self.findings.values() if row['ruleId'] == rule_id
                and row['global']['verdict'] == 'confirmed' and not row['global']['evidenceErrors']]

    def accept_review(self, findings, reply, complete, *, unclear_images):
        results = unique_by_id(reply.localFindings if isinstance(reply, LocalizedVerification) else [])
        for finding in findings:
            decision = results.get(finding['id'])
            value = decision.model_dump() if decision else {'verdict': 'missing'}
            self.findings[finding['id']]['reviews'].append(
                {**value, 'coverageComplete': complete and not (unclear_images and finding['basis'] == 'absence')})

    def finish(self, checks):
        by_rule = {check['ruleId']: check for check in checks if check['scope'] == 'deck'}
        for row in self.findings.values():
            check = by_rule[row['ruleId']]
            last_review = row['reviews'][-1] if row['reviews'] else {}
            verdict = last_review.get('verdict')
            included = (check['status'] == 'violation' and not check.get('conflictIds')
                        and last_review.get('coverageComplete') and verdict in {'confirmed', 'covered_by_primary'})
            row['report'] = {'checkId': check['id'], 'checkStatus': check['status'],
                             'included': bool(included), 'via': verdict if included else None}
            if included and verdict == 'confirmed':
                check.setdefault('additionalFindings', []).append({
                    'id': row['id'], 'explanation': row['global']['explanation'], 'evidence': row['global']['evidence']})
    def audit(self):
        return {'batches': self.batches, 'groupsByRule': self.groups, 'findings': list(self.findings.values())}
