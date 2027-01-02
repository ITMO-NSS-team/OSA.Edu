from __future__ import annotations

from collections import defaultdict
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import HRFlowable, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from ..pdf_reporting import _register_fonts, _safe
from ..user_pdf_reporting import _styles


def _slide_ranges(numbers):
    """Compact slide references without dropping any slide numbers."""
    ranges = []
    for number in sorted(set(numbers)):
        if ranges and number == ranges[-1][-1] + 1:
            ranges[-1].append(number)
        else:
            ranges.append([number])
    return ', '.join(str(row[0]) if len(row) == 1 else f'{row[0]}–{row[-1]}' for row in ranges)


def report_to_pdf(name: str, result: dict) -> bytes:
    """Render the saved presentation result; no model calls or score recalculation."""
    regular, bold = _register_fonts()
    styles = _styles(regular, bold)
    english = result.get('language') == 'en'

    def t(ru, en):
        return en if english else ru

    def p(value, style='body'):
        return Paragraph(_safe(str(value)), styles[style])

    labels = {
        'violation': t('Нужно исправить', 'Needs correction'),
        'pass': t('Выполнено', 'Passed'),
        'uncertain': t('Требует ручной проверки', 'Needs manual review'),
        'not_checked': t('Не удалось проверить', 'Not checked'),
        'not_applicable': t('Не применяется', 'Not applicable'),
    }
    checks = result.get('checks', [])
    rules = {rule['id']: rule for rule in result.get('criteria', {}).get('rules', [])}
    score = result.get('score', {})
    complete = (result.get('outcome') == 'completed' and score.get('complete', True)
                and not any(c['kind'] == 'requirement' and c.get('conflictIds') for c in checks))
    score_value = score.get('value') if complete else None
    buffer = BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=16*mm, rightMargin=16*mm,
        topMargin=16*mm, bottomMargin=18*mm, author='OSA.Edu',
        title=f'{t("Проверка презентации", "Presentation review")} — {name}')
    story = [p('OSA.Edu', 'eyebrow'), p(t('Проверка презентации', 'Presentation review'), 'title'),
             p(name, 'document_name'), Spacer(1, 5*mm)]
    requirements = [check for check in checks if check['kind'] == 'requirement']
    requirement_coverage = score.get('requirementCoverage')
    if requirement_coverage is None:
        assessed = sum(check['status'] in {'pass', 'violation', 'not_applicable'} for check in requirements)
        requirement_coverage = assessed / len(requirements) if requirements else 0
    rows = [
        (t('Статус', 'Status'), t('Проверка завершена', 'Review completed') if complete else
         t('Проверка неполная', 'Incomplete review')),
        (t('Оценка', 'Score'), f'{score_value}/100' if score_value is not None else t('Не рассчитана', 'Not calculated')),
        (t('Профиль', 'Profile'), result.get('criteria', {}).get('label', '')),
        (t('Слайдов', 'Slides'), len(result.get('snapshot', {}).get('slides', []))),
        (t('Покрытие проверок', 'Review coverage'), f'{score.get("coverage", 0):.0%}'),
        (t('Покрытие требований', 'Requirement coverage'), f'{requirement_coverage:.0%}'),
    ]
    completion = result.get('completion')
    claim_first = result.get('engine', {}).get('version') == '5-claims'
    if claim_first and not complete and completion and completion['technicalComplete']:
        rows[0] = (t('Статус', 'Status'), t('Есть вопросы для ручной проверки', 'Some questions require review'))
    if completion:
        rows.extend([
            (t('Техническая полнота проверок', 'Technical check completeness'), f'{completion["technicalCoverage"]:.0%}'),
            (t('Содержательная определённость', 'Content determinacy'), f'{completion["contentCoverage"]:.0%}'),
        ])
    if result.get('createdAt'):
        rows.append((t('Дата проверки', 'Review date'), result['createdAt']))
    metadata = Table([[p(label, 'metric_label'), p(value, 'metric_value')] for label, value in rows],
                     colWidths=[55*mm, 119*mm], hAlign='LEFT')
    metadata.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#F5F6F7')),
        ('BOX', (0, 0), (-1, -1), 0.5, colors.HexColor('#D9DDE1')),
        ('INNERGRID', (0, 0), (-1, -1), 0.35, colors.HexColor('#E2E5E8')),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 7), ('RIGHTPADDING', (0, 0), (-1, -1), 7),
        ('TOPPADDING', (0, 0), (-1, -1), 6), ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))
    story.extend([metadata, Spacer(1, 4*mm)])
    if not complete:
        story.append(p(t('Часть результатов не подтверждена или не получена. Итоговый балл не выставлен.',
                         'Some results were not confirmed or obtained. The overall score is withheld.'), 'notice'))
    if completion and not completion['technicalComplete']:
        story.append(p(t('Есть технически незавершённые проверки или этапы.', 'Some checks or stages are technically incomplete.'), 'notice'))
    reason_text = {
        'technical_incomplete': t('Часть требований технически не проверена.', 'Some requirements are technically incomplete.'),
        'uncertain_requirements': t('По обязательным требованиям осталась неопределённость.', 'Some required decisions remain uncertain.'),
        'cross_criterion_conflict': t('Есть неразрешённый конфликт между критериями.', 'There is an unresolved cross-criterion conflict.'),
        'no_applicable_requirements': t('Нет применимых требований для расчёта балла.', 'No applicable requirements to score.'),
        'missing_checks': t('Не получены все обязательные проверки.', 'Some required checks are missing.'),
        'analysis_incomplete': t('Исходный анализ или один из этапов не завершён.', 'Source analysis or another stage is incomplete.'),
        'summary_unavailable': t('Резюме не сформировано; результат неполон.', 'Summary unavailable; the result is incomplete.'),
    }
    if score_value is None:
        for reason in score.get('blockedReasons', []):
            story.append(p(reason_text.get(reason, reason), 'notice'))
        bounds = score.get('range')
        if bounds:
            story.append(p(f'{t("Потенциальный диапазон", "Potential range")}: {bounds["lower"]}–{bounds["upper"]}/100. ' +
                t('Не итоговая оценка. Предполагается, что определённые решения не изменятся.',
                  'Not a final score. Assumes already resolved decisions remain unchanged.'), 'notice'))
    story.append(p(t('Рекомендации по перегруженности текста не влияют на итоговый балл.',
                     'Text density recommendations do not affect the overall score.'), 'muted'))
    findings = [check for check in checks if check['status'] == 'violation' and check['kind'] == 'requirement' and not check.get('conflictIds')]
    recommendations = [check for check in checks if check['status'] == 'violation' and check['kind'] == 'recommendation' and not check.get('conflictIds')]
    uncertain = [check for check in checks if check['status'] == 'uncertain' and not check.get('conflictIds')]
    unchecked = [check for check in checks if check['status'] == 'not_checked']
    extra = [(check, item) for check in checks for item in check.get('additionalFindings') or []
             if item.get('status') in {'recommendation', 'uncertain'}]
    additional_violations = sum(item.get('status') == 'violation' for check in findings
                                for item in check.get('additionalFindings') or [])
    author_plan = result.get('revisionPlan') or {}
    unified = author_plan.get('version') in ('RC2','RC3')
    if unified:
        from .revision_plan import section_labels, supplement_text
        cards = author_plan['cards']
        story.append(p(' · '.join(f"{labels[0]} — {sum(c['section']==k for c in cards)}" for k, labels in section_labels(author_plan).items())))
        for notice in author_plan['warnings']:
            story.append(p(notice, 'notice'))
    elif claim_first:
        counts = [
            (t('Замечания', 'Findings'), len(findings) + additional_violations),
            (t('Рекомендации', 'Recommendations'), len(recommendations) +
             sum(item['status'] == 'recommendation' for _, item in extra)),
            (t('Проверить вручную', 'Manual review'), len(uncertain) +
             sum(item['status'] == 'uncertain' for _, item in extra)),
            (t('Не проверено', 'Not checked'), len(unchecked))]
        story.append(p(' · '.join(f'{label}: {count}' for label, count in counts)))
    else:
        story.append(p(' · '.join(f'{label}: {len(items)}' for label, items in [
            (t('Замечания', 'Findings'), findings), (t('Рекомендации', 'Recommendations'), recommendations),
            (t('Проверить вручную', 'Manual review'), uncertain), (t('Не проверено', 'Not checked'), unchecked),
        ])))
    if not claim_first and (extra or additional_violations):
        story.append(p(t(f'Самостоятельные дополнительные пункты: {len(extra) + additional_violations}',
                         f'Independent additional items: {len(extra) + additional_violations}'), 'muted'))

    def section(title):
        story.extend([Spacer(1, 4*mm), p(title, 'section'),
                      HRFlowable(width='100%', thickness=0.6, color=colors.HexColor('#D9DDE1'), spaceAfter=3*mm)])

    section(t('Резюме', 'Summary'))
    story.append(p(result.get('summary') or t('Резюме недоступно.', 'Summary unavailable.')))
    author_plan = result.get('revisionPlan')
    if author_plan and author_plan.get('version') == 'RC1':
        story.append(p('RC1 · Проверка утверждений и читаемости', 'muted'))
        for warning in author_plan.get('warnings', []):
            story.append(p(warning, 'notice'))
        proposed = [(item, card) for card in author_plan['cards'] for item in card['items']
                    if item['id'].startswith('visual:') or item.get('changes')]
        if proposed:
            section('Уточнения к правкам и проверка читаемости · RC1')
            story.append(p('Здесь приведены уточнённые формулировки. Далее сохранены исходные решения проверки.', 'muted'))
            for item, card in proposed:
                story.append(KeepTogether([
                    p(f"{item['rule']} · слайды {_slide_ranges(item['targets'])}"),
                    *(p(note, 'muted') for note in card['notes']),
                    p(item['text']),
                ]))
    diagnostics = [d for d in result.get('diagnostics', []) if not d.get('recovered')]
    if diagnostics:
        section(t('Неполные этапы проверки', 'Incomplete review stages'))
        for item in diagnostics:
            story.append(p(item.get('message') or t(
                f'Не завершён этап {item.get("stage", "")}.',
                f'The {item.get("stage", "")} stage did not complete.'), 'notice'))

    if result.get('conflicts'):
        section(t('Конфликты результатов — проверить вручную', 'Result conflicts — manual review'))
        for conflict in result['conflicts']:
            story.append(p(conflict['message'] if not english else
                'A missing-comparison claim may conflict with source-linked results from another check. Manual review is needed.', 'notice'))
            story.append(p(f'{", ".join(conflict["checkIds"])} · {t("слайды", "slides")} {_slide_ranges(conflict["slideNumbers"])}'))

    def location(check):
        if check['scope'] == 'deck':
            return t('Вся презентация', 'Whole presentation')
        return f'{t("Слайды", "Slides")}: {_slide_ranges(check["slideNumbers"])}'

    def append_finding(finding, label):
        slides = _slide_ranges(sorted({item['slideNumber'] for item in finding['evidence']}))
        story.append(p(f'{label} · {t("слайды", "slides")} {slides}', 'label'))
        story.append(p(finding['explanation']))
        for evidence in finding['evidence']:
            story.append(p(f'{t("Слайд", "Slide")} {evidence["slideNumber"]} · '
                           f'{evidence.get("quote") or evidence.get("observation", "")}', 'quote'))

    def append_check(check):
        rule = rules.get(check['ruleId'], {})
        story.extend([p(f'{check["ruleId"]} · {location(check)}', 'subsection'),
                      p(rule.get('requirement', check['ruleId']), 'rule_title')])
        rejected = check.get('evidenceStatus') == 'rejected'
        status_label = (labels['uncertain'] if check.get('conflictIds') else
                        t('Рекомендация — без влияния на балл', 'Recommendation — excluded from score')
                        if check['kind'] == 'recommendation' and check['status'] == 'violation' else labels[check['status']])
        story.append(p(status_label, 'label'))
        if check.get('technicalStatus') == 'incomplete':
            story.append(p(t('Проверка технически неполна.', 'This check is technically incomplete.'), 'notice'))
        if check.get('conflictIds'):
            story.append(p(t('Решение конфликтует с другими результатами; требуется ручная проверка.',
                             'Decision conflicts with other results; manual review is required.'), 'notice'))
        if rejected:
            story.append(p(t('Исходное замечание не подтверждено проверкой доказательств.',
                             'The initial finding was not supported by the evidence review.'), 'notice'))
        legacy_rejected = rejected and not check.get('reviewDecisions')
        explanation = check.get('explanation', '')
        if legacy_rejected:
            explanation = t('Предыдущее решение отклонено. ', 'The previous decision was rejected. ') + ' '.join(
                (check.get('verification') or {}).get('reasons', []))
        story.append(p(explanation))
        initial = check.get('initialAssessment')
        if legacy_rejected or (initial and (initial['status'] != check['status'] or initial['explanation'] != explanation)):
            story.append(p(t('Первоначальная формулировка:', 'Initial assessment:'), 'label'))
            story.append(p(initial['explanation'] if initial else check.get('explanation', ''), 'muted'))
        for revision in check.get('reviewDecisions', []):
            story.append(p(f'{t("История решения", "Decision history")}: {revision["assessment"]["status"]} → {revision["finalStatus"]}', 'muted'))
            if revision.get('correction'):
                story.append(p(f'{t("Предложенная коррекция", "Proposed correction")}: {revision["correction"]["explanation"]}', 'muted'))
        for evidence in check.get('evidence', []):
            source = t('Цитата', 'Quote') if evidence['source'] == 'text' else t('Наблюдение', 'Observation')
            story.append(p(f'{t("Слайд", "Slide")} {evidence["slideNumber"]} · {source}', 'label'))
            story.append(p(evidence.get('quote') or evidence.get('observation', ''), 'quote'))
        for finding in check.get('additionalFindings') or []:
            if finding.get('status') in {None, 'violation'} and not check.get('conflictIds'):
                append_finding(finding, t('Отдельное замечание', 'Additional finding'))
        verification = check.get('verification')
        if verification:
            verdict = {
                'confirmed': t('Подтверждено', 'Confirmed'),
                'rejected': t('Замечание отклонено', 'Finding rejected'),
                'uncertain': t('Недостаточно данных', 'Insufficient evidence'),
            }.get(verification['verdict'], verification['verdict'])
            story.append(p(f'{t("Проверка доказательств", "Evidence review")}: {verdict}', 'label'))
            for reason in verification.get('reasons', []):
                story.append(p(reason, 'muted'))
        for error in check.get('validationErrors', []):
            story.append(p(error, 'notice'))
        story.append(Spacer(1, 3*mm))

    if unified:
        # Use the same reviewed publication as the short plan and the browser.
        for key, titles in section_labels(author_plan).items():
            subset = [c for c in cards if c['section'] == key]
            if not subset:
                continue
            section(titles[0])
            for card in subset:
                for i, item in enumerate(card['items']):
                    targets = item['targets']
                    location_text = f"Слайд {targets[0]}" if targets else "Вся работа"
                    if len(targets)>1:
                        location_text += " · Связанные слайды " + _slide_ranges(targets[1:])
                    rules_text = ', '.join(dict.fromkeys([item['rule'], *item.get('alsoRules', [])]))
                    story.append(KeepTogether([
                        p(f"{rules_text} · {location_text}", 'subsection'),
                        *(p(note, 'notice') for note in card['notes'] if not i),
                        p(item['text'])]))
                    for part in item.get('supplements', []):
                        story.append(p(supplement_text(part)))
                    for e in [*item['evidence'], *item.get('repeats', [])]:
                        story.append(p(f"Слайд {e['slideNumber']} · {e.get('quote') or e.get('observation','')}", 'quote'))
    else:
        section(t('Замечания по требованиям', 'Requirement findings'))
        if not findings:
            story.append(p(t('В обработанных результатах нет подтверждённых замечаний по требованиям.',
                             'No confirmed requirement findings in the available results.'), 'muted'))
        for check in findings:
            append_check(check)
        for title, items in [(t('Рекомендации', 'Recommendations'), recommendations),
                             (t('Требует ручной проверки', 'Needs manual review'), uncertain),
                             (t('Не удалось проверить', 'Not checked'), unchecked)]:
            if items:
                section(title)
                for check in items:
                    append_check(check)

        for status, title in [('recommendation', t('Научные рекомендации', 'Scientific recommendations')),
                              ('uncertain', t('Научные вопросы для уточнения', 'Scientific questions to clarify'))]:
            notes = [(check, item) for check, item in extra if item['status'] == status]
            if notes:
                section(title)
                for check, item in notes:
                    append_finding(item, check['ruleId'])

        conflicted = [check for check in checks if check.get('conflictIds')]
        if conflicted:
            section(t('Результаты с конфликтом — не подтверждённые нарушения', 'Conflicted results — not confirmed findings'))
            for check in conflicted:
                append_check(check)

        revised = [check for check in checks if check['status'] in {'pass', 'not_applicable'} and check.get('initialAssessment')
                   and check['initialAssessment']['status'] != check['status']]
        if revised:
            section(t('Пересмотренные решения — не нарушения', 'Revised decisions — not findings'))
            for check in revised:
                append_check(check)

    section(t('Сводка по критериям', 'Criterion overview'))
    by_rule = defaultdict(list)
    for check in checks:
        by_rule[check['ruleId']].append(check)
    for rule_id in dict.fromkeys([*rules, *by_rule]):
        rule = rules.get(rule_id, {})
        story.append(p(f'{rule_id} · {rule.get("requirement", "")}', 'subsection'))
        if rule.get('kind') == 'recommendation':
            story.append(p(t('Рекомендация — без влияния на балл', 'Recommendation — excluded from score'), 'muted'))
        grouped = defaultdict(list)
        for check in by_rule[rule_id]:
            grouped['conflict' if check.get('conflictIds') else check['status']].append(check)
        if not grouped:
            story.append(p(labels['not_checked'], 'muted'))
        for status in [*labels, 'conflict']:
            items = grouped[status]
            if not items:
                continue
            status_label = (t('Конфликт — ручная проверка', 'Conflict — manual review') if status == 'conflict' else
                            t('Рекомендация', 'Recommendation') if status == 'violation' and rule.get('kind') == 'recommendation' else labels[status])
            reference = (t('вся презентация', 'whole presentation') if all(check['scope'] == 'deck' for check in items)
                         else f'{t("слайды", "slides")} {_slide_ranges(number for check in items for number in check["slideNumbers"])}')
            story.append(p(f'{status_label}: {len(items)} · {reference}', 'muted'))

    if result.get('structure'):
        section(t('Структура презентации', 'Presentation structure'))
        for item in result['structure']:
            story.append(p(f'{item["title"]} · {t("слайды", "slides")} {_slide_ranges(item["slideNumbers"])}'))

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(regular, 8)
        canvas.setFillColor(colors.HexColor('#6B7178'))
        canvas.drawString(doc.leftMargin, 9*mm, t('OSA.Edu — проверка презентации', 'OSA.Edu — presentation review'))
        canvas.drawRightString(A4[0]-doc.rightMargin, 9*mm, f'{t("Страница", "Page")} {canvas.getPageNumber()}')
        canvas.restoreState()

    document.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()
