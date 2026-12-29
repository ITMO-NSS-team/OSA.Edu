from __future__ import annotations

from collections import Counter

from ..util import normalized_quote


def postprocess(checks):
    groups = {}
    for check in checks:
        if check['status'] != 'violation' or check.get('conflictIds'):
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
    reasons = []
    if any(c['status'] == 'not_checked' or c.get('technicalStatus') == 'incomplete' for c in requirements):
        reasons.append('technical_incomplete')
    if any(c['status'] == 'uncertain' for c in requirements):
        reasons.append('uncertain_requirements')
    if any(c.get('conflictIds') for c in requirements):
        reasons.append('cross_criterion_conflict')
    passed_weight = evaluated_weight = lower_weight = upper_weight = potential_weight = 0.0
    for rule in rules:
        if rule['kind'] == 'recommendation':
            continue
        results = by_rule[rule['id']]
        unresolved = [c for c in results if c['status'] in {'uncertain', 'not_checked'}
                      or c.get('conflictIds') or c.get('technicalStatus') == 'incomplete']
        if not results or unresolved:
            complete = False
        applicable = [c for c in results if c['status'] != 'not_applicable' or c in unresolved]
        if not applicable and results:
            continue
        weight = rule['weight']
        count = len(applicable) or 1
        passed = sum(c['status'] == 'pass' and c not in unresolved for c in applicable)
        unknown = len(unresolved) if results else 1
        potential_weight += weight
        lower_weight += weight * passed/count
        upper_weight += weight * (passed+unknown)/count
        if not unresolved and results:
            evaluated_weight += weight
            passed_weight += weight * passed/count
    if not potential_weight:
        reasons.append('no_applicable_requirements')
    if not requirements or any(not by_rule[r['id']] for r in rules if r['kind'] == 'requirement'):
        reasons.append('missing_checks')
    complete = complete and not any(code != 'no_applicable_requirements' for code in reasons)
    return {'value': round(100 * passed_weight / evaluated_weight) if complete and evaluated_weight else None,
            'scale': 100, 'coverage': terminal / planned if planned else 0,
            'requirementCoverage': required_terminal / len(requirements) if requirements else 0,
            'complete': complete, 'counts': counts, 'plannedChecks': planned,
            'range': {'lower': round(100 * lower_weight / potential_weight),
                      'upper': round(100 * upper_weight / potential_weight),
                      'assumption': 'resolved_checks_unchanged'} if potential_weight else None,
            'blockedReasons': reasons,
            'policy': 'weighted-criterion-pass-rate-v3; recommendations excluded; unresolved requirements withheld; conditional bounds'}
