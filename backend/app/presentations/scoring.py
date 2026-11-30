from __future__ import annotations

from collections import Counter

from ..util import normalized_quote


def postprocess(checks):
    groups = {}
    for check in checks:
        if check['status'] != 'violation':
            continue
        # Exact root-cause groups within a rule avoid merging unrelated rules.
        key = (check['ruleId'], normalized_quote(check.get('rootCause') or check['explanation']))
        group = groups.setdefault(key, {'ruleId': check['ruleId'], 'kind': check['kind'],
            'severity': check['severity'], 'title': check.get('rootCause') or check['explanation'],
            'findingIds': [], 'slideNumbers': []})
        group['findingIds'].append(check['id'])
        group['slideNumbers'] = sorted(set(group['slideNumbers']) | set(check['slideNumbers']))
    return sorted(groups.values(), key=lambda group: (group['kind'] == 'recommendation', group['severity'] == 'minor', group['ruleId']))


def calculate_score(checks, rules):
    # Aggregate per criterion first: a long deck must not outweigh deck criteria
    # merely because its two visual criteria generate more execution units.
    by_rule = {rule['id']: [check for check in checks if check['ruleId'] == rule['id']] for rule in rules}
    counts = dict(Counter(check['status'] for check in checks))
    planned = len(checks)
    terminal = sum(check['status'] in {'pass', 'violation', 'not_applicable'} for check in checks)
    kinds = {rule['id']: rule['kind'] for rule in rules}
    requirements = [check for check in checks if kinds.get(check['ruleId']) == 'requirement']
    required_terminal = sum(check['status'] in {'pass', 'violation', 'not_applicable'} for check in requirements)
    complete = bool(requirements) and required_terminal == len(requirements)
    passed_weight = evaluated_weight = 0.0
    for rule in rules:
        if rule['kind'] == 'recommendation':
            continue
        results = by_rule[rule['id']]
        if not results or any(check['status'] in {'not_checked', 'uncertain'} for check in results):
            complete = False
            continue
        applicable = [check for check in results if check['status'] != 'not_applicable']
        if not applicable:
            continue
        evaluated_weight += rule['weight']
        passed_weight += rule['weight'] * sum(check['status'] == 'pass' for check in applicable) / len(applicable)
    return {'value': round(100 * passed_weight / evaluated_weight) if complete and evaluated_weight else None,
            'scale': 100, 'coverage': terminal / planned if planned else 0,
            'requirementCoverage': required_terminal / len(requirements) if requirements else 0,
            'complete': complete, 'counts': counts, 'plannedChecks': planned,
            'policy': 'weighted-criterion-pass-rate-v2; recommendations excluded from score and score completeness; incomplete requirements withheld'}
