"""Conservative, source-linked conflict flags; never choose a semantic winner."""
import re

from .evidence import validate_evidence
from .models import Evidence

# Only explicit broad absence, not missing controls, fairness, units or labels.
ABSENT_COMPARISON = re.compile(
    r'(?:без представленных сравнительных результатов|'
    r'(?:нет|отсутству[а-я]*)\s+(?:представленных\s+)?(?:численных\s+)?(?:результатов\s+сравнения|сравнительных\s+результат[а-я]*)|'
    r'(?:численных\s+)?результатов\s+сравнения\s*(?:[^.!?]{0,80})?\bнет\b|'
    r'сравнение\s+отсутствует|сравнительных\s+результатов\s+нет|'
    r'(?:no|without)\s+(?:quantitative\s+)?comparative results|comparison results are absent)', re.I)


def claims_absence(text):
    for match in ABSENT_COMPARISON.finditer(text):
        sentence = re.split(r'[.!?]', text[:match.start()])[-1]
        if re.search(r'(?:нельзя|не следует)\s+(?:говорить|утверждать)|не означает|do not claim', sentence, re.I):
            continue
        if re.search(r'на слайде?\s+\d+|on slide\s+\d+', sentence, re.I):
            continue
        return True
    return False


def source_witness(check, pages, snapshot):
    if check['ruleId'] not in {'P9', 'P10'}:
        return False
    if check['status'] == 'pass':
        evidence, errors = validate_evidence([Evidence.model_validate(e) for e in check.get('evidence', [])], snapshot, set(check['slideNumbers']))
        if not errors and pages & {e['slideNumber'] for e in evidence}:
            return True
    if check.get('basis') == 'absence':
        for note in (check.get('verification') or {}).get('imageNotes', []):
            if note['relation'] != 'contradicts' or note['slideNumber'] not in pages:
                continue
            evidence, errors = validate_evidence([Evidence.model_validate(e) for e in note.get('evidence', [])], snapshot, {note['slideNumber']})
            if evidence and not errors:
                return True
    return False


def detect_conflicts(checks, facts, snapshot, *, language='ru'):
    conflicts = []
    for check in checks:
        check['conflictIds'] = []
    for claimant in checks:
        if claimant['kind'] != 'requirement' or claimant['status'] != 'violation' or not claims_absence(
                claimant.get('rootCause', '') + '. ' + claimant['explanation']):
            continue
        # A local absence cannot contradict evidence on another slide. The
        # implemented detector is intentionally limited to deck-wide claims.
        if claimant['scope'] != 'deck':
            continue
        supporting = []
        others = set()
        for fact in facts:
            if fact['kind'] not in {'result', 'comparison'}:
                continue
            evidence, errors = validate_evidence([Evidence.model_validate(e) for e in fact['evidence']],
                                                 snapshot, set(claimant['slideNumbers']))
            if errors or not evidence:
                continue
            pages = {e['slideNumber'] for e in evidence}
            witnesses = [c for c in checks if c['id'] != claimant['id'] and source_witness(c, pages, snapshot)]
            if witnesses:
                supporting.append((fact, pages))
                others.update(c['id'] for c in witnesses)
        if not supporting:
            continue
        identifier = f'conflict-{len(conflicts)+1}'
        ids = [claimant['id'], *sorted(others)]
        conflicts.append({'id': identifier, 'code': 'absence_vs_source', 'status': 'needs_review',
            'checkIds': ids, 'slideNumbers': sorted(set().union(*(pages for _, pages in supporting))),
            'factIds': [fact['id'] for fact, _ in supporting],
            'message': ('A claim of missing comparison may conflict with source-linked results from another check. '
                        'Manual review is needed; source linkage does not prove a scientific conclusion.' if language == 'en' else
                        'Утверждение об отсутствии сравнения расходится с результатами другой проверки '
                        'и фактами с исходными ссылками. Требуется ручная проверка; наличие ссылки не доказывает научный вывод.')})
        for check in checks:
            if check['id'] in ids:
                check['conflictIds'].append(identifier)
    return conflicts
