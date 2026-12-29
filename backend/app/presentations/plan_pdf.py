"""Printable companion to the full presentation report."""
from __future__ import annotations

from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import HRFlowable, KeepTogether, Paragraph, SimpleDocTemplate, Spacer

from ..pdf_reporting import _register_fonts, _safe
from .reporting import _slide_ranges
from .revision_plan import section_labels, supplement_text, best_excerpt, revision_plan


def plan_to_pdf(name, result):
    plan = result.get('revisionPlan') or revision_plan(result)
    en = result.get('language') == 'en'
    regular, bold = _register_fonts()
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=18*mm, rightMargin=18*mm,
                            topMargin=19*mm, bottomMargin=19*mm, author='OSA.Edu',
                            title=('Revision plan' if en else 'План правок') + ' — ' + name)
    ink, muted, teal = '#15324A', '#425D72', '#006859'
    palette = dict(fix=teal, advice='#265399', review='#8A4B08', missing='#775037')

    def p(value, size=10, color=ink, strong=False, **kwargs):
        return Paragraph(_safe(str(value)), ParagraphStyle('plan', fontName=bold if strong else regular,
            fontSize=size, leading=size * 1.35, textColor=colors.HexColor(color), spaceAfter=4, **kwargs))

    def furniture(canvas, document):
        canvas.saveState()
        canvas.setFillColor(colors.HexColor(teal))
        canvas.setFont(bold, 10)
        canvas.drawString(20*mm, A4[1] - 13*mm, 'OSA.Edu')
        canvas.setFillColor(colors.HexColor(muted))
        canvas.setFont(regular, 9)
        canvas.drawRightString(A4[0] - 20*mm, 11*mm, str(document.page))
        canvas.drawString(20*mm, 11*mm, 'Presentation review' if en else 'Проверка презентации')
        canvas.restoreState()

    story = [p('Revision plan' if en else 'План правок', 22, ink, True), p(name, 10, muted)]
    claims = result.get('engine', {}).get('version') == '5-claims'
    if plan.get('version') in ('RC1','RC2','RC3'):
        story.append(p(plan['version'] + ' · Проверка утверждений и читаемости', 10, teal, True))
    for warning in plan.get('warnings', []):
        story.append(p(warning, 10, palette['review'], True))
    if claims and result.get('summaryStatus') == 'generated':
        story.append(p('Where to start' if en else 'С чего начать', 13, teal, True))
        story.extend(p(line) for line in result['summary'].splitlines() if line.strip())
    if plan['incomplete'] and not plan.get('warnings') and claims and result.get('completion', {}).get('technicalComplete'):
        story.append(p('All checks ran. Questions for you are listed separately.' if en else
                       'Все проверки выполнены. Вопросы, которые требуют вашей оценки, собраны отдельно.', 10, palette['review']))
    elif plan['incomplete'] and not plan.get('warnings'):
        story.append(p('Review incomplete. Check unverified items separately.' if en else
                       'Проверка неполная. Отдельно сверьте неподтверждённые пункты.', 10, palette['review'], True))
    if plan.get('version') == 'RC3':
        palette.update(fix='#9C342B',review='#805000',advice='#265399')
        story.append(p('Все обязательные правки приведены ниже. Доказательства и связанные советы доступны в полном отчёте.', 9, muted))
    else:
        story.append(p('One example per topic. See the full report for related comments and evidence.' if en else
                   'По каждой теме приведён один пример. Другие замечания и доказательства есть в полном отчёте.', 9, muted))
    if not plan['cards'] and not plan.get('warnings'):
        story.append(p('No edits recorded.' if en else 'В результатах проверки нет замечаний.'))
    for section, labels in section_labels(plan).items():
        cards = [c for c in plan['cards'] if c['section'] == section]
        if not cards:
            continue
        color = palette[section]
        story.append(p(f'{labels[en]}   /   {len(cards)}', 15, color, True, spaceBefore=9, keepWithNext=True))
        compact = claims and section in ('advice', 'review') and len(cards) > 10
        for card in cards:
            lead = card['items'][0]
            parts = [', '.join(card['rules'])]
            if plan.get('version') in ('RC1','RC2','RC3') and lead['targets'] and len(card['targets'])>1:
                parts.append(f"Основной слайд · {lead['targets'][0]}")
                parts.append('Связанные · ' + _slide_ranges([n for n in card['targets'] if n != lead['targets'][0]]))
            elif card['targets']:
                parts.append(('Edit on ' if en else 'Место правки · ') + _slide_ranges(card['targets']))
            if card['sources']:
                parts.append(('Sources ' if en else 'Источники · ') + _slide_ranges(card['sources']))
            if not card['sources'] and not card['targets']:
                parts.append('Whole presentation' if en else 'Вся презентация')
            if len(card['items']) > 1:
                parts.append(('Related items ' if en else 'В группе · ') + str(len(card['items'])))
            if compact:
                # The full item and its references remain together without a repeated task heading.
                block = [p('    /    '.join(parts), 9, color, True, spaceBefore=4),
                         *(p(note, 9, palette['review']) for note in card['notes']),
                         p(lead['text'], 9.5), *(p(supplement_text(x), 9.5, leftIndent=9) for x in lead.get('supplements', []))]
                story.append(KeepTogether(block))
                continue
            block = [HRFlowable(width='100%', thickness=.5, color=colors.HexColor('#C8D6DE'), spaceAfter=6),
                     p('    /    '.join(parts), 9, color, True)]
            if section in ('fix', 'advice'):
                block.append(p(card['title'], 11, ink, True))
            block += [p(note, 9, palette['review']) for note in card['notes']]
            block.append(p(lead['text'], 10))
            block.extend(p(supplement_text(x), 9.5, leftIndent=9) for x in lead.get('supplements', []))
            if section == 'fix':
                direct = [e for e in lead['evidence'] if e['slideNumber'] in lead['targets'][:1]]
                e = best_excerpt(dict(lead, evidence=direct)) if direct and plan.get('version') in ('RC2','RC3') else best_excerpt(lead)
                if e:
                    quote = ' '.join((e.get('quote') or e['observation']).split())
                    if len(quote) > 176:
                        quote = quote[:176].rsplit(' ', 1)[0] + '…'
                    label = ('Slide' if en else 'Слайд') if e.get('quote') else ('Image' if en else 'Изображение')
                    block.append(p(f"{label} {e['slideNumber']}  /  {quote}", 9, muted, leftIndent=9))
                for ref in card['repeats']:
                    label = 'Also check slide' if en else 'Сверьте также слайд'
                    block.append(p(f"{label} {ref['slideNumber']}  /  {ref['observation']}", 9, teal, leftIndent=9))
            block.append(Spacer(1, 5))
            story.append(KeepTogether(block))
    doc.build(story, onFirstPage=furniture, onLaterPages=furniture)
    return buffer.getvalue()
