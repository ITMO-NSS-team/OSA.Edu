"""Verify scientific observations individually while scoring the existing rules."""
from __future__ import annotations

from collections import Counter
from hashlib import sha256
from typing import Literal

from pydantic import Field

from ..llm.client import salvage_json_objects
from ..util import normalized_quote
from .claim_review import identify_rows
from .evidence import validate_evidence
from .models import Evidence, Model

Disposition = Literal['violation', 'recommendation', 'uncertain', 'rejected']
RANK = {'uncertain': 0, 'recommendation': 1, 'violation': 2}

ASSESS = (
    'Для каждого findingId независимо проверь конкретный тезис и замечание по соответствующему правилу. '
    'Используй весь материал, включая приложения, и отличай отсутствие на одном слайде от отсутствия '
    'в презентации. Если другой слайд снимает вопрос, отклони его и назови этот источник. '
    'Независимая проблема может быть полезна, даже если исходный научный вывод в целом верен. '
    'violation — доказанный существенный недостаток по правилу, recommendation — полезное уточнение '
    'без нарушения, uncertain — конкретный вопрос, требующий проверки, rejected — вопрос снят, '
    'не относится к правилу или исходный вывод не подтверждается в указанной формулировке. '
    'Не отклоняй находку из-за похожей соседней строки: объединение выполняется позже. '
    'claim — конкретный тезис автора, reason — основание решения и сведения с других слайдов. '
    'explanation — по необходимости более узкая формулировка для отчёта. Если исходное наблюдение '
    'точно описывает проблему, сохрани его. Новую или существенно изменённую формулировку '
    'подкрепи evidence из источника. contextSlides — номера дополнительных проверенных источников. '
    'Каждый ID должен появиться ровно один раз. Не создавай новых ID и требований.'
)
REVIEW = (
    'Ты независимо перепроверяешь каждый findingId по его правилу, тезису, формулировке и исходным источникам. '
    'Проверь, что цитаты, числа, строки таблиц и координаты действительно поддерживают именно эту '
    'формулировку, и что другие слайды или приложения не снимают вопрос. Учитывай достаточность '
    'представленной визуальной информации. Не объявляй отсутствие или числовое противоречие, '
    'если не просмотрены нужные материалы. violation означает обоснованное нарушение, '
    'recommendation — доказанное полезное уточнение без нарушения, uncertain — обоснованный вопрос '
    'без решающего подтверждения, rejected — проблема снята или не доказана даже в узкой формулировке. '
    'Если исходный тезис верен при разумной трактовке, можно подтвердить уточнение об этой трактовке. '
    'При сужении или исправлении формулировки приложи проверяемые исходные ссылки. '
    'Не переоценивай правило целиком и не выбирай единственное самое важное замечание. '
    'Верни по одному решению для каждого данного ID.'
)
DEDUP = (
    'Найди только смысловые повторы уже проверенных строк. Объединяй, если строки имеют один '
    'конкретный предмет, претензию и требуемое исправление. Общий раздел, правило, слайды или научный '
    'тезис недостаточны. Сохраняй разные метрики, эффекты и причины отдельно, даже внутри одного правила. '
    'Предпочитай сохранённое основное замечание, если оно прямо и полностью содержит тот же пункт '
    'и имеет не менее определённый статус. Дай непересекающиеся группы с canonicalId, duplicateIds '
    'и reason. Строки без повторов не перечисляй. При сомнении оставляй обе строки.'
)


class FindingDecision(Model):
    findingId: str
    verdict: Disposition
    reason: str = Field(min_length=1, max_length=1800)
    claim: str | None = Field(default=None, max_length=1300)
    explanation: str | None = Field(default=None, max_length=1800)
    evidence: list[Evidence] = Field(default_factory=list, max_length=12)
    contextSlides: list[int] = Field(default_factory=list)

    def needs_revision(self, finding):
        return None


class DecisionBatch(Model):
    results: list[dict]


class DuplicateGroup(Model):
    canonicalId: str
    duplicateIds: list[str] = Field(min_length=1)
    reason: str = Field(min_length=1)


class DuplicateBatch(Model):
    groups: list[DuplicateGroup]


def recover_decisions(value):
    if isinstance(value, str):
        return DecisionBatch(results=salvage_json_objects(value, required_key='findingId'))
    if isinstance(value, dict) and isinstance(value.get('results'), list):
        return DecisionBatch(results=[row for row in value['results'] if isinstance(row, dict)])
    return None


def prepare_findings(raw, snapshot, *, archive=False):
    rows = {}
    for seed in raw:
        evidence = [Evidence.model_validate(item) for item in seed['evidence']]
        source = snapshot['source']['sha256']
        identity = '\n'.join([source, seed['ruleId'], normalized_quote(seed['explanation']),
                              ','.join(map(str, sorted({item.slideNumber for item in evidence}
                                                       or set(seed['anchorSlides']))))])
        key = seed['id'] if archive else f"f-{sha256(identity.encode()).hexdigest()[:20]}"
        row = rows.setdefault(key, {
            'findingId': key, 'ruleId': seed['ruleId'],
            'sourceClaim': ' '.join((item.quote or item.observation) for item in evidence)[:1200],
            'problem': seed['explanation'], 'topic': seed['topic'],
            'relatedSlides': seed['slideNumbers'], 'anchorSlides': seed['anchorSlides'],
            'evidence': [], 'discoveryIds': [], 'initialEvidenceErrors': [],
        })
        if archive and row['discoveryIds']:
            raise ValueError(f'Duplicate archived candidate ID: {key}')
        row['discoveryIds'].append(seed['id'])
        row['relatedSlides'] = sorted(set(row['relatedSlides']) | set(seed['slideNumbers']))
        row['evidence'] = merge_evidence(row['evidence'], seed['evidence'])
        row['initialEvidenceErrors'].extend(seed['localEvidenceErrors'])
    return rows


def merge_evidence(left, right):
    keyed = {}
    for item in [*left, *right]:
        normalized = normalized_quote(item.get('quote') or item.get('observation', ''))
        key = (item['slideNumber'], item['source'], item.get('blockId'), tuple(item.get('bbox', ())), normalized)
        keyed.setdefault(key, item)
    return list(keyed.values())


def source_images(row):
    evidence_numbers = list(dict.fromkeys(item['slideNumber'] for item in row['evidence']))
    numbers = [*evidence_numbers, *row.get('contextSlides', []), *row['relatedSlides']]
    return list(dict.fromkeys(numbers))[:6]


def packets(rows, *, size=6):
    batch, images = {}, set()
    for key, row in rows.items():
        scope = set(source_images(row))
        if batch and (len(batch) == size or len(images | scope) > 6):
            yield batch, sorted(images)
            batch, images = {}, set()
        batch[key] = row
        images.update(scope)
    if batch:
        yield batch, sorted(images)


async def independent_decisions(pipe, rows, operation, instruction, *, schema=FindingDecision):
    decisions, unresolved, attempts = {}, {}, []
    pending = rows
    for packet_size in (6, 3):
        missing_this_round = {}
        for batch, images in packets(pending, size=packet_size):
            ids = {row['ruleId'] for row in batch.values()}
            facts = [{'kind': fact['kind'], 'value': fact['value'],
                      'sourceSlides': sorted({ref['slideNumber'] for ref in fact['evidence']})}
                     for fact in pipe.facts]
            retry_note = ''
            if unresolved and schema is not FindingDecision:
                retry_note = (' Исправь только перечисленные решения с ошибками. '
                              'Проверь совместимость defect и verdict, changeBasis при понижении и '
                              'contextSlides при опровержении. Причины по ID — ' +
                              ', '.join(f'{key} {unresolved[key]}' for key in batch))
            reply = await pipe.call(operation, DecisionBatch, {
                'rules': [rule for rule in pipe.rules if rule['id'] in ids],
                'slides': pipe.context, 'structure': pipe.sections, 'sharedFacts': facts,
                'findings': list(batch.values()), 'instruction': instruction + retry_note,
                'decisionSchema': schema.model_json_schema(),
            }, image_numbers=images, recover=recover_decisions)
            accepted, missing, audit = identify_rows(reply.results if reply else [], batch,
                                                      schema=schema, id_field='findingId')
            if reply is None:
                missing = dict.fromkeys(batch, 'response_unavailable')
            # Context IDs, even if supplied by the model, may only refer to this document.
            for key, decision in list(accepted.items()):
                if not set(decision.contextSlides) <= pipe.numbers:
                    accepted.pop(key)
                    missing[key] = 'invalid_context_slides'
                elif reason := decision.needs_revision(batch[key]):
                    accepted.pop(key)
                    missing[key] = reason
            decisions.update(accepted)
            missing_this_round.update(missing)
            attempts.append({**audit, 'unresolved': missing, 'requested': list(batch), 'imageSlideNumbers': images})
        unresolved = missing_this_round
        pending = {key: rows[key] for key in unresolved}
        if not pending or pipe.fatal:
            break
    if unresolved:
        pipe.errors.append({'stage': operation, 'type': 'IncompleteFindingDecisions',
                            'category': 'missing_data', 'ruleIds': sorted({rows[key]['ruleId'] for key in unresolved}),
                            'message': f'Нет окончательного решения по {len(unresolved)} замечаниям.'})
    return decisions, unresolved, attempts


def decision_sources(seed, decision, snapshot, scope):
    # An explicitly invalid replacement is not silently replaced by the seed.
    if decision.evidence:
        return validate_evidence(decision.evidence, snapshot, scope, from_model=True)
    return validate_evidence([Evidence.model_validate(item) for item in seed['evidence']], snapshot, scope)


async def process_findings(pipe, seeds, trace):
    global_decisions, unresolved, attempts = await independent_decisions(pipe, seeds, 'finding_global', ASSESS)
    trace['globalAttempts'] = attempts
    ready = {}
    records = trace['findings']
    for key, seed in seeds.items():
        decision = global_decisions.get(key)
        row = records[key]
        if decision is None:
            row.update(status='technical_incomplete', reason=unresolved[key])
            continue
        row['global'] = decision.model_dump(exclude_none=True)
        if decision.verdict == 'rejected':
            row.update(status='rejected', reason=decision.reason)
            continue
        evidence, errors = decision_sources(seed, decision, pipe.snapshot, pipe.numbers)
        row['evidenceValidation'] = {'valid': bool(evidence) and not errors, 'errors': errors}
        if errors or not evidence:
            row.update(status='technical_incomplete', reason='invalid_global_evidence')
            continue
        ready[key] = {**seed, 'evidence': evidence, 'claim': decision.claim or seed['sourceClaim'],
                      'reviewText': decision.explanation or seed['problem'],
                      'contextSlides': decision.contextSlides}

    reviewed, missing, attempts = await independent_decisions(pipe, ready, 'finding_reviewer', REVIEW)
    trace['reviewAttempts'] = attempts
    for key, item in ready.items():
        row, review = records[key], reviewed.get(key)
        if review is None:
            row.update(status='technical_incomplete', reason=missing[key])
            continue
        row['reviewer'] = review.model_dump(exclude_none=True)
        if review.verdict == 'rejected':
            row.update(status='rejected', reason=review.reason)
            continue
        evidence, errors = decision_sources(item, review, pipe.snapshot, pipe.numbers)
        if errors or not evidence:
            row.update(status='technical_incomplete', reason='invalid_reviewer_evidence', reviewerEvidenceErrors=errors)
            continue
        status = min((global_decisions[key].verdict, review.verdict), key=RANK.get)
        explanation = review.explanation or item['reviewText']
        if not review.explanation and not global_decisions[key].explanation:
            explanation = f'{explanation}\n{review.reason}'
        row.update(status=status, reason=review.reason, validatedEvidence=evidence, explanation=explanation)


def primary_rows(checks):
    return {f"primary:{check['id']}": {
        'findingId': f"primary:{check['id']}", 'ruleId': check['ruleId'], 'explanation': check['explanation'],
        'status': ('recommendation' if check['kind'] == 'recommendation' else check['status']),
        'validatedEvidence': check['evidence']}
        for check in checks if check['status'] in {'violation', 'uncertain'} and not check.get('conflictIds')}


def apply_duplicate_groups(groups, published):
    references = Counter(key for group in groups for key in [group.canonicalId, *group.duplicateIds])
    aliases = {}
    for group in groups:
        keys = [group.canonicalId, *group.duplicateIds]
        if any(key not in published or references[key] != 1 for key in keys):
            continue
        primary = [key for key in keys if key.startswith('primary:')]
        # A rule decision is never suppressed. Supplemental duplicates may
        # use its text only if it preserves their substantive disposition.
        if len(primary) > 1:
            continue
        canonical = primary[0] if primary else group.canonicalId
        row = published[canonical]
        if any(RANK[published[key]['status']] > RANK[row['status']] for key in keys):
            continue
        for key in keys:
            if key != canonical:
                aliases[key] = {'findingId': canonical, 'reason': group.reason}
                row['validatedEvidence'] = merge_evidence(row['validatedEvidence'], published[key]['validatedEvidence'])
    return aliases


async def deduplicate_findings(pipe, records, checks, trace):
    existing = primary_rows(checks)
    found = {key: row for key, row in records.items() if row['status'] in RANK}
    published = existing | found
    wire = [{**{field: row[field] for field in ('findingId', 'ruleId', 'status', 'explanation')},
             'sourceSlides': sorted({ref['slideNumber'] for ref in row['validatedEvidence']})}
            for row in published.values()]
    reply = await pipe.call('finding_deduplication', DuplicateBatch, {'instruction': DEDUP, 'findings': wire}) if found else None
    groups = reply.groups if reply else []
    # Identical local findings within the same rule have a deterministic fallback.
    used = {key for group in groups for key in [group.canonicalId, *group.duplicateIds]}
    same = {}
    for key, row in published.items():
        if key not in used:
            identity = (row['ruleId'], row['status'], normalized_quote(row['explanation']))
            same.setdefault(identity, []).append(key)
    groups = groups + [DuplicateGroup(canonicalId=ids[0], duplicateIds=ids[1:], reason='Identical formulation.')
                       for ids in same.values() if len(ids) > 1]
    aliases = apply_duplicate_groups(groups, published)
    trace['deduplication'] = {'modelReturned': reply is not None, 'groups': [row.model_dump() for row in groups],
                             'duplicates': aliases}
    return existing, found, aliases


def aggregate_findings(checks, existing, found, aliases):
    by_rule = {check['ruleId']: check for check in checks if check['scope'] == 'deck'}
    for check in checks:
        archived = existing.get(f"primary:{check['id']}")
        if archived:
            check['evidence'] = archived['validatedEvidence']
    # Keep one check per rule, with an ordinary primary row plus all remaining findings.
    for key, row in sorted(found.items(), key=lambda pair: -RANK[pair[1]['status']]):
        check = by_rule[row['ruleId']]
        row['publication'] = {'checkId': check['id'], 'included': False}
        if key in aliases:
            row['duplicateOf'] = aliases[key]
            continue
        row['publication']['included'] = True
        status = row['status']
        if status == 'violation' and check['status'] != 'violation':
            if check['status'] == 'uncertain' and check['evidence']:
                check.setdefault('additionalFindings', []).append({
                    'id': f"prior:{check['id']}", 'explanation': check['explanation'],
                    'evidence': check['evidence'], 'status': 'uncertain'})
            for field in ('verification', 'initialAssessment', 'reviewHistory', 'reviewDecisions', 'reviewAudit'):
                check.pop(field, None)
            check.update(status='violation', explanation=row['explanation'], evidence=row['validatedEvidence'],
                         rootCause=row['explanation'][:280], evidenceStatus='confirmed', basis='observed',
                         primaryFindingId=key)
            row['publication']['via'] = 'primary'
        else:
            check.setdefault('additionalFindings', []).append({'id': key, 'explanation': row['explanation'],
                'evidence': row['validatedEvidence'], 'status': status})
            row['publication']['via'] = 'additional'


def init_trace(seeds):
    return {'findings': {key: {**seed, 'status': 'technical_incomplete', 'reason': 'not_processed',
                              'global': None, 'evidenceValidation': None, 'reviewer': None, 'duplicateOf': None,
                              'publication': {'included': False}}
                         for key, seed in seeds.items()}}


def apply_publication_conflicts(trace, checks):
    by_id = {check['id']: check for check in checks}
    for row in trace['findings'].values():
        publication = row['publication']
        check = by_id.get(publication.get('checkId'))
        if publication['included'] and row['status'] == 'violation' and check and check.get('conflictIds'):
            publication.update(included=False, reason='rule_conflict')
