from __future__ import annotations

from collections import defaultdict
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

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
    complete = result.get('outcome') == 'completed' and score.get('complete', True)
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
    story.append(p(t('Рекомендации по перегруженности текста не влияют на итоговый балл.',
                     'Text density recommendations do not affect the overall score.'), 'muted'))
    findings = [check for check in checks if check['status'] == 'violation' and check['kind'] == 'requirement']
    recommendations = [check for check in checks if check['status'] == 'violation' and check['kind'] == 'recommendation']
    uncertain = [check for check in checks if check['status'] == 'uncertain']
    unchecked = [check for check in checks if check['status'] == 'not_checked']
    story.append(p(' · '.join(f'{label}: {len(items)}' for label, items in [
        (t('Замечания', 'Findings'), findings), (t('Рекомендации', 'Recommendations'), recommendations),
        (t('Проверить вручную', 'Manual review'), uncertain), (t('Не проверено', 'Not checked'), unchecked),
    ])))

    def section(title):
        story.extend([Spacer(1, 4*mm), p(title, 'section'),
                      HRFlowable(width='100%', thickness=0.6, color=colors.HexColor('#D9DDE1'), spaceAfter=3*mm)])

    section(t('Резюме', 'Summary'))
    story.append(p(result.get('summary') or t('Резюме недоступно.', 'Summary unavailable.')))
    diagnostics = result.get('diagnostics', [])
    if diagnostics:
        section(t('Неполные этапы проверки', 'Incomplete review stages'))
        for item in diagnostics:
            story.append(p(item.get('message') or t(
                f'Не завершён этап {item.get("stage", "")}.',
                f'The {item.get("stage", "")} stage did not complete.'), 'notice'))

    def location(check):
        if check['scope'] == 'deck':
            return t('Вся презентация', 'Whole presentation')
        return f'{t("Слайды", "Slides")}: {_slide_ranges(check["slideNumbers"])}'

    def append_check(check):
        rule = rules.get(check['ruleId'], {})
        story.extend([p(f'{check["ruleId"]} · {location(check)}', 'subsection'),
                      p(rule.get('requirement', check['ruleId']), 'rule_title')])
        rejected = check.get('evidenceStatus') == 'rejected'
        if rejected:
            story.extend([p(t('Исходное замечание не подтверждено проверкой доказательств.',
                              'The initial finding was not supported by the evidence review.'), 'notice'),
                          p(t('Первоначальная формулировка:', 'Initial assessment:'), 'label')])
        story.append(p(check.get('explanation', '')))
        for evidence in check.get('evidence', []):
            source = t('Цитата', 'Quote') if evidence['source'] == 'text' else t('Наблюдение', 'Observation')
            story.append(p(f'{t("Слайд", "Slide")} {evidence["slideNumber"]} · {source}', 'label'))
            story.append(p(evidence.get('quote') or evidence.get('observation', ''), 'quote'))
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
            grouped[check['status']].append(check)
        if not grouped:
            story.append(p(labels['not_checked'], 'muted'))
        for status in labels:
            items = grouped[status]
            if not items:
                continue
            status_label = t('Рекомендация', 'Recommendation') if status == 'violation' and rule.get('kind') == 'recommendation' else labels[status]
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
