"""Mechanical completeness; semantic uncertainty never becomes a PASS."""


def check_technical_reasons(check):
    reasons = list(check.get('technicalReasons', []))
    if check.get('validationErrors'):
        reasons.append('invalid_evidence')
    if check['status'] == 'not_checked':
        reasons.append('missing_check')
    if not check.get('coverage', {}).get('complete', True):
        reasons.append('incomplete_source_analysis')
    review = check.get('verification')
    if review and not review.get('imageCoverageComplete', True):
        reasons.append('incomplete_evidence_review')
    return list(dict.fromkeys(reasons))


def uncertainty_reasons(check, technical):
    causes = []
    if check.get('conflictIds'):
        causes.append('semantic_disagreement')
    if check['status'] not in {'uncertain', 'not_checked'} and not technical:
        return causes
    invalid = {'invalid_evidence', 'invalid_review_evidence'}
    if invalid.intersection(technical):
        causes.append('invalid_evidence')
    if set(technical) - invalid - {'missing_evidence'}:
        causes.append('technical_error')
    if 'missing_evidence' in technical and not invalid.intersection(technical):
        causes.append('insufficient_evidence')
    review = check.get('verification') or {}
    decision = (check.get('reviewDecisions') or [{}])[-1]
    correction = decision.get('correction') or {}
    proposed = correction.get('status')
    reviewed = (decision.get('assessment') or {}).get('status')
    if check['status'] == 'uncertain' and review.get('reasons'):
        if (proposed in {'pass', 'violation', 'not_applicable'} and proposed != reviewed
                and 'semantic_disagreement' not in causes):
            causes.append('semantic_disagreement')
        elif (review.get('imageCoverageComplete', True) and (
                decision.get('modelVerdict') == 'rejected' or
                any(note['relation'] == 'unclear' for note in review.get('imageNotes', [])))):
            if 'insufficient_evidence' not in causes:
                causes.append('insufficient_evidence')
    if not causes and check['status'] == 'uncertain':
        causes.append('model_uncertainty')
    return causes


def completion_details(checks, diagnostics=(), *, source_complete=True, summary_generated=True):
    technical, uncertain, conflicts = [], [], []
    for check in checks:
        reasons = check_technical_reasons(check)
        check['technicalReasons'] = reasons
        check['technicalStatus'] = 'incomplete' if reasons else 'complete'
        check['uncertaintyReasons'] = uncertainty_reasons(check, reasons)
        if reasons:
            technical.append(check['id'])
        if check['status'] == 'uncertain':
            uncertain.append(check['id'])
        if check.get('conflictIds'):
            conflicts.append(check['id'])
    stages = list(dict.fromkeys(d['stage'] for d in diagnostics if not d.get('recovered')))
    if not source_complete and 'slide_analysis' not in stages:
        stages.append('slide_analysis')
    if not summary_generated and 'summary' not in stages:
        stages.append('summary')
    determinate = sum(c['status'] in {'pass', 'violation', 'not_applicable'} and not c.get('conflictIds') for c in checks)
    return {'technicalComplete': not technical and not stages,
            'technicalCoverage': (len(checks)-len(technical))/len(checks) if checks else 0,
            'contentDeterminate': bool(checks) and determinate == len(checks),
            'contentCoverage': determinate/len(checks) if checks else 0,
            'technicalCheckIds': technical, 'uncertainCheckIds': uncertain,
            'conflictCheckIds': conflicts, 'incompleteStages': stages}
