"""Opt-in P11 claim contract, using PresentationPipeline.call as the Reviewer."""
from __future__ import annotations

from collections import Counter
from hashlib import sha256
from typing import Any, Literal

from pydantic import Field, ValidationError

from ..util import normalized_quote
from .claim_numbers import NumberReference, audit_numbers
from .evidence import validate_evidence
from .models import Evidence, Model

Status = Literal['pass', 'violation', 'uncertain']


class ClaimSeed(Model):
    slideNumber: int = Field(ge=1)
    statement: str = Field(min_length=1, max_length=1000)
    initialStatus: Status
    evidence: list[Evidence] = Field(min_length=1, max_length=12)
    initialNumbers: list[NumberReference] = Field(default_factory=list, max_length=16)
    requiresNumeric: bool = False


class ClaimDecision(Model):
    claimId: str = Field(min_length=1, max_length=40)
    status: Status
    reason: str = Field(min_length=1, max_length=2500)
    evidence: list[Evidence] = Field(default_factory=list, max_length=16)
    numbers: list[NumberReference] = Field(default_factory=list, max_length=24)


class ClaimReviewBatch(Model):
    # The envelope is validated at the provider boundary. Validate each
    # row separately so one malformed decision cannot discard its neighbors.
    results: list[Any] = Field(max_length=32)


INSTRUCTION = (
    'Работай только с P11 и перечисленными тезисами. Верни одну строку results для каждого claimId, '
    'сохрани точный идентификатор. Не подменяй тезис соседним и не добавляй новые ID. '
    'pass — интерпретация поддержана в заявленной области; violation — установлен конкретный '
    'существенный дефект интерпретации; uncertain — доступных данных недостаточно для решения. '
    'Различай эмпирический эффект, описательную ассоциацию и рекомендацию. '
    'Сравнивай локальные значения при одинаковой метрике, строках и сериях; локальный пример '
    'не опровергает глобальный максимум и не заменяет проверку агрегата. '
    'У каждой строки верни собственные точные evidence. Для каждого числового значения в reason '
    'верни numbers, выбирая cellId, единицу и агрегат из numericLocators и читая значение из источника. '
    'Если проверка зависит от числа, которое нельзя привязать к независимому источнику, укажи '
    'uncertain или ограничь вывод непроверяемой частью. Исходные числа и факты — гипотезы, перепроверь их. '
    'Укажи краткие проверяемые основания в reason, сохраняя различие между истинностью '
    'локального примера и обоснованностью общего вывода автора.'
)


def assign_claims(document_sha, seeds):
    unique, duplicates = {}, []
    for seed in seeds:
        content = f'{document_sha}\nP11\n{seed.slideNumber}\n{normalized_quote(seed.statement)}'
        claim_id = 'p11-' + sha256(content.encode()).hexdigest()[:16]
        if claim_id in unique:
            duplicates.append(claim_id)
        else:
            unique[claim_id] = seed
    return unique, duplicates


def identify_rows(raw, expected, *, schema=ClaimDecision, id_field='claimId'):
    counts, decisions, unexpected = Counter(), {}, []
    malformed = 0
    for value in raw:
        claim_id = value.get(id_field) if isinstance(value, dict) else None
        if not isinstance(claim_id, str):
            malformed += 1
            continue
        if claim_id not in expected:
            unexpected.append(claim_id)
            continue
        counts[claim_id] += 1
        try:
            decisions[claim_id] = schema.model_validate(value)
        except ValidationError:
            continue
    missing = {claim_id: ('missing_decision' if counts[claim_id] == 0 else
                          'duplicate_decision' if counts[claim_id] > 1 else 'invalid_decision')
               for claim_id in expected if counts[claim_id] != 1 or claim_id not in decisions}
    return ({key: decisions[key] for key in expected if key not in missing}, missing,
            {'unexpectedIds': unexpected, 'malformedRows': malformed, 'unresolved': missing})


async def collect_claim_reviews(pipe, claims, rule, slides, facts, cells, images, *, retry_missing=False):
    """Call the existing Reviewer transport once per packet and optionally retry gaps."""
    if rule['id'] != 'P11':
        raise ValueError('The experimental claim Reviewer currently supports P11.')
    pending, accepted, attempts = dict(claims), {}, []
    for _ in range(2 if retry_missing else 1):
        if not pending or pipe.fatal:
            break
        payload = {'rule': rule, 'slides': slides, 'sharedFacts': facts,
                   'scopeSlideNumbers': [slide['number'] for slide in slides],
                   'imageSlideNumbers': list(images),
                   'claims': [{'claimId': key, **seed.model_dump(mode='json', exclude_none=True)}
                              for key, seed in pending.items()],
                   'numericLocators': [cell.locator() for cell in cells],
                   'decisionSchema': ClaimDecision.model_json_schema(), 'instruction': INSTRUCTION}
        reply = await pipe.call('evidence_validation', ClaimReviewBatch, payload, image_numbers=images)
        resolved, missing, batch_audit = identify_rows(reply.results if reply else [], pending)
        accepted.update(resolved)
        attempts.append({'requested': list(pending), **batch_audit})
        pending = {key: claims[key] for key in missing}
        if reply is None:
            break  # Transport or whole-envelope failure already has diagnostics.
    return accepted, attempts


def finalize_claims(claims, decisions, attempts, snapshot, cells, *, validate_numeric):
    """Project the same Reviewer decisions with or without the numeric gate."""
    scope = {slide['number'] for slide in snapshot['slides']}
    missing = {key: reason for attempt in attempts for key, reason in attempt['unresolved'].items()}
    output = []
    for claim_id, seed in claims.items():
        review = decisions.get(claim_id)
        initial, initial_errors = validate_evidence(seed.evidence, snapshot, {seed.slideNumber}, from_model=True)
        evidence, errors = validate_evidence(review.evidence, snapshot, scope, from_model=True) if review else ([], [])
        reasons = []
        if not review:
            reasons.append(missing.get(claim_id, 'missing_decision'))
        if initial_errors or not initial:
            reasons.append('invalid_claim_source')
        if errors or (review and review.status != 'uncertain'
                      and not any(ref['slideNumber'] == seed.slideNumber for ref in evidence)):
            reasons.append('invalid_review_evidence')
        initial_numbers = []
        numeric = []
        if validate_numeric:
            initial_numbers = audit_numbers(seed.initialNumbers, '', cells, snapshot, scope, evidence + initial,
                                            required=False)
            if review:
                numeric = audit_numbers(review.numbers, review.reason, cells, snapshot, scope, evidence,
                                        required=seed.requiresNumeric)
                if any(row['status'] != 'verified' for row in numeric):
                    reasons.append('numeric_evidence_unverified')
        status = review.status if review and not reasons else 'uncertain'
        output.append({'claimId': claim_id, **seed.model_dump(mode='json', exclude_none=True),
                       'reviewedStatus': review.status if review else None,
                       'reviewReason': review.reason if review else None,
                       'reviewNumbers': [item.model_dump(mode='json') for item in review.numbers] if review else [],
                       'status': status, 'validatedEvidence': evidence, 'issues': reasons,
                       'evidenceErrors': initial_errors + errors,
                       'initialNumericAudit': initial_numbers, 'numericAudit': numeric})

    statuses = {row['status'] for row in output}
    # A supported material violation fails P11. Missing decisions prevent PASS,
    # and are retained even when another claim already fails the rule.
    status = 'violation' if 'violation' in statuses else 'pass' if statuses == {'pass'} else 'uncertain'
    return {'ruleId': 'P11', 'status': status, 'coverageComplete': all(row['reviewedStatus'] is not None
                                                                   for row in output) and bool(output),
            'claims': output, 'attempts': attempts}
