"""Lossless author view over saved presentation decisions, without model calls."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .evidence import image_context

# Group related edits, never replace an adjudicated decision with a new one.
# These are editing tasks, not new presentation criteria.
TASKS = {
    'numbers': ('Сверьте числа, единицы и базу расчёта', 'Check the numbers, units and denominator'),
    'cost': ('Сопоставьте время и затраты в одинаковых условиях', 'Compare runtime and resources under the same conditions'),
    'protocol': ('Опишите данные и процедуру проверки', 'Describe the data and evaluation protocol'),
    'statistics': ('Укажите группы сравнения и статистический тест', 'Specify the comparison groups and statistical test'),
    'parameter': ('Расшифруйте обозначения и параметры', 'Define the symbols and parameters'),
    'comparison': ('Покажите прямое сравнение или сузьте вывод', 'Show a direct comparison or narrow the claim'),
    'P1': ('Свяжите разделы доклада', 'Connect the sections of the talk'),
    'P2': ('Сформулируйте проблему', 'State the problem'),
    'P3': ('Объясните практическое значение проблемы', 'Explain why the problem matters'),
    'P4': ('Опишите существующие подходы', 'Describe prior approaches'),
    'P5': ('Уточните ограничения аналогов', 'Clarify the limitations of existing approaches'),
    'P6': ('Выделите собственный вклад', 'Identify your contribution'),
    'P7': ('Объясните основные шаги метода', 'Explain the main steps of the method'),
    'P8': ('Уточните условия эксперимента', 'Clarify experimental conditions'),
    'P9': ('Добавьте измеримые результаты', 'Add quantitative results'),
    'P10': ('Уточните основание сравнения', 'Clarify the basis of comparison'),
    'P11': ('Свяжите интерпретацию с результатами', 'Connect the interpretation to the results'),
    'P12': ('Сделайте данные на графиках и в таблицах читаемыми', 'Make charts and tables legible'),
    'P13': ('Сократите текст до ключевых тезисов', 'Reduce text to key points'),
    'P14': ('Обозначьте границы применимости', 'State the limitations'),
    'P15': ('Подкрепите вывод данными или уточните формулировку', 'Support or qualify the conclusion'),
    'P16': ('Свяжите задачу, метод и результат', 'Connect the problem, method and result'),
    'review': ('Проверьте вручную', 'Check manually'),
    'missing': ('Проверка не завершена', 'Review incomplete'),
}
SECTIONS = {
    'fix': ('Что исправить', 'Edits'),
    'advice': ('Что можно улучшить', 'Suggestions'),
    'review': ('Что стоит перепроверить', 'Questions to check'),
    'missing': ('Что не удалось проверить', 'Unchecked items'),
}


def section_labels(plan):
    if plan.get('version') != 'RC3':
        return SECTIONS
    return {
        'fix': ('Необходимо исправить', 'Required edits'),
        'review': ('Необходимо уточнить', 'Questions to resolve'),
        'advice': ('Рекомендуется улучшить', 'Suggestions'),
    }


def supplement_text(part):
    slides = ', '.join(map(str, part['targets']))
    label = f"Слайды {slides}" if len(part['targets'])>1 else f"Слайд {slides}" if slides else "Вся работа"
    return f"{part['rule']} · {label} — {part['text']}"


_PREFIX = re.compile(r'^\s*(?:слайды?|slides?)\s+(\d{1,5}(?:,\s*\d{1,5})*)[.:]\s*', re.I)
_INTRO = re.compile(r'постановка проблем|актуальност|мотиваци|problem statement|motivation', re.I)
_RESULT = re.compile(r'результат|вывод|results?|conclusion', re.I)
_ACTION = re.compile(r'\b(укаж|опиш|привед|добав|замен|покаж|согласу|исправ|уточн|огранич|сформулир|объясн|specify|add|show|clarify|provide)', re.I)


def task(rule, text):
    if rule not in {'P8', 'P9', 'P10', 'P11', 'P15'}:
        return rule
    t = text.casefold()
    if re.search(r'значени\w* и рол|обозначени|расшифр|meaning of|define the parameter', t):
        return 'parameter'
    if re.search(r'расходят|несогласован|несоответств|противореч|(?:исправ|согласу|согласов)\w* (?:процент|дол[юи]|числитель)|inconsisten|contradict', t) and re.search(r'\d', t):
        return 'numbers'
    if rule == 'P8' and re.search(r'разделя|разбиен|отделен|происхожд|источник|training split', t):
        return 'protocol'
    if re.search(r'\bврем[яе]|скорост|ускорени|вычислительн|затрат|ресурс|памят|runtime|latency|memory|cost', t):
        return 'cost'
    if rule == 'P8':
        if re.search(r'статистич|значимост|statistical', t):
            return 'statistics'
        if re.search(r'обуч|состав|источник|выборк|разбиен|происхожд|процедур|training|dataset|protocol', t):
            return 'protocol'
    if re.search(r'сопоставим|сравнен|сравнива|превосход|аналог|baseline|compar|outperform', t):
        return 'comparison'
    return rule


@dataclass
class Signature:
    task: str
    stems: set[str]
    names: set[str]
    values: set[str]
    anchors: set[tuple]
    pages: set[int]
    scope: tuple
    text: str


def signature(item):
    text = item['text'].casefold().replace('ё', 'е')
    stems = {w[:6] for w in re.findall(r'[а-яa-z]{5,}', text)}
    stems -= {'слайд', 'слайде', 'слайда', 'укажит', 'добавь', 'дополн', 'привед', 'ограни',
              'покажи', 'данные', 'данных', 'данным', 'данной', 'резуль', 'подтве', 'которы', 'вывод', 'формул'}
    names = set(re.findall(r'(?<!\w)[a-z][a-z0-9._+-]{2,}\b', text)) if item['language'] == 'ru' else set()
    numeric = re.sub(r'(?:слайд\w*|slides?)\s+\d+(?:[–-]\d+)?', '', text)
    numeric = re.sub(r'(?<=\d)\s+%', '%', numeric).replace('−', '-')
    values = set(re.findall(r'(?<!\w)[+-]?\d+(?:[.,]\d+)?%?', numeric))
    ev = item['evidence']
    anchors = {(e['slideNumber'], e.get('blockId') or tuple(e.get('bbox') or []))
               for e in ev if e.get('blockId') or e.get('bbox')}
    pages = set(item['targets']) | {e['slideNumber'] for e in ev}
    scope = (item['section'], item['targets'][0] if item['slideScoped'] and item['targets'] else None)
    return Signature(item['task'], stems, names, values, anchors, pages, scope, text)


def related(a, b):
    """Only collapse the preview. Require shared subject and compatible edit, never page alone."""
    if a.scope != b.scope:
        return False
    if a.text == b.text:
        return True
    if not a.pages.intersection(b.pages):
        return False
    shared = len(a.anchors & b.anchors)
    entity = bool(a.names & b.names)
    evaluation = {a.task, b.task} <= {'protocol', 'P9'}
    if a.task != b.task and not (evaluation and entity and shared >= 2) and not {a.task, b.task} <= {'P9', 'P11', 'P15', 'comparison'}:
        return False
    if a.task != 'statistics' and a.names and b.names and not a.names.intersection(b.names):
        return False
    if a.values and b.values and not a.values.intersection(b.values):
        return False
    # A shared metric alone says nothing about which entity was measured.
    if a.task == 'cost':
        def costs(t):
            return bool(re.search(r'\bврем|ускорени|runtime|latency', t)), bool(re.search(r'затрат|ресурс|сложност|memory|cost', t))
        if costs(a.text) != costs(b.text):
            return False
    if a.task in {'P11', 'P15'} and b.task in {'P11', 'P15'}:
        def subjects(t):
            return set(re.findall(r'(?:\bдля |в категории )(?:модели )?([а-яa-z]{4,})', t))
        if subjects(a.text) and subjects(b.text) and not subjects(a.text) & subjects(b.text):
            return False
    common = len(a.stems & b.stems)
    overlap = common / max(1, min(len(a.stems), len(b.stems)))
    anchor = bool(a.anchors & b.anchors)
    if a.task in {'P12', 'P13'}:
        return anchor and overlap >= .8 and common >= 5
    if evaluation and entity and shared >= 2 and common >= 2:
        return True
    if a.task == b.task == 'comparison' and shared >= 3 and common >= 2:
        return True
    if a.task == b.task == 'statistics' and shared >= 2 and common >= 2:
        return True
    if a.task == b.task == 'numbers' and anchor and len(a.values & b.values) >= 2 and (
            common >= 2 or len(a.values & b.values) >= 3):
        return True
    if a.task != b.task:
        return anchor and common >= 3 and overlap >= .34
    if a.task in {'protocol', 'statistics', 'comparison', 'cost', 'numbers'}:
        if common >= 2 and (anchor or a.names & b.names) and overlap >= .22:
            return True
    return common >= 4 and overlap >= (.42 if anchor else .65)


def repeated_statements(check, slides, excluded):
    """Offer navigation only when a final observation explicitly identifies a repetition."""
    seen = set(excluded)
    for note in (check.get('verification') or {}).get('imageNotes', []):
        if not isinstance(note, dict) or note.get('relation') not in ('supports', 'contradicts'):
            continue
        n = note.get('slideNumber')
        if n not in slides or n in seen:
            continue
        if not re.search(r'повторя|дублиру|повторен|повторён|reiterat|repeat', note.get('explanation', ''), re.I):
            continue
        page = slides[n]
        for ref in note.get('evidence', []):
            if ref.get('slideNumber') != n or ref.get('source') != 'image':
                continue
            if not ref.get('imageId') or ref['imageId'] != (image_context(page) or {}).get('imageId'):
                continue
            quotes = re.findall(r'[«“"]([^»”"]{10,})[»”"]', ref.get('observation', ''))
            if any(q.casefold() in ' '.join(page.get('text', '').casefold().split()) for q in quotes):
                yield ref
                seen.add(n)
                break


def best_excerpt(item):
    def rank(ref):
        quote = ' '.join((ref.get('quote') or ref.get('observation') or '').split()).casefold()
        text = item['text'].casefold()
        verbatim = any(q in quote for q in re.findall(r'[«“"]([^»”"]{5,})[»”"]', text))
        tokens = set(re.findall(r'\d+(?:[.,]\d+)?|\w{5,}', quote))
        common = tokens.intersection(re.findall(r'\d+(?:[.,]\d+)?|\w{5,}', text))
        return verbatim, len(common), ref['slideNumber'] in item['targets']
    refs = [ref for ref in item['evidence'] if ref.get('quote') or ref.get('observation')]
    return max(refs, key=rank, default=None)


def collect(result):
    language = result.get('language', 'ru')
    types = {s['number']: ' '.join((s.get('analysis') or {}).get('types', [])) for s in result.get('slides', [])}
    valid = {s['number']: s for s in result.get('snapshot', {}).get('slides', [])}
    for c in result['checks']:
        rule = c['ruleId']
        for row in [c, *(c.get('additionalFindings') or [])]:
            primary = row is c
            status = row.get('status') or c['status']
            if status in ('pass', 'not_applicable') and not c.get('conflictIds'):
                continue
            if primary and status == 'violation' and c['kind'] == 'recommendation':
                status = 'recommendation'
            section = {'violation': 'fix', 'recommendation': 'advice', 'not_checked': 'missing'}.get(status, 'review')
            message = row['explanation'].strip()
            targets = c.get('slideNumbers', []) if c['scope'] == 'slide' else []
            prefix = _PREFIX.match(message)
            if prefix and set(numbers := list(map(int, prefix[1].split(',')))) <= valid.keys():
                targets = numbers
                message = message[prefix.end():] or message
            note = ''
            evidence = row.get('evidence') or []
            if c.get('conflictIds'):
                section, note = 'review', 'conflict'
            elif primary and c.get('evidenceStatus') == 'rejected':
                section, note = 'review', 'rejected'
                message = ' '.join((c.get('verification') or {}).get('reasons', [])) or TASKS['review'][language == 'en']
            elif section == 'fix' and rule == 'P15' and targets and all(
                    _INTRO.search(types.get(n, '')) and not _RESULT.search(types[n]) for n in targets):
                section, note = 'review', 'motivation'
            elif section == 'fix' and not evidence:
                section, note = 'review', 'no_source'
            elif c.get('technicalStatus') == 'incomplete':
                note = 'incomplete'
            yield dict(id=(c.get('primaryFindingId') or 'primary:' + c['id']) if primary else row['id'],
                       rule=rule, status=status, section=section, text=message, note=note, targets=targets,
                       repeats=list(repeated_statements(c, valid, {e['slideNumber'] for e in evidence}))
                       if primary and section == 'fix' else [],
                       evidence=evidence, language=language, slideScoped=c['scope'] == 'slide', task=task(rule, message))


def compatible(item, sig, other, other_sig):
    # One interpretation can trigger both a result and a conclusion rule.
    # Group only the preview, retaining both decisions and their sources.
    claim = re.fullmatch(r'(c\d+\.\d+)\.\d+', item['id'])
    if (claim and other['id'].rsplit('.', 1)[0] == claim[1]
            and {item['rule'], other['rule']} == {'P11', 'P15'}
            and sig.scope == other_sig.scope and sig.values and sig.values == other_sig.values
            and len(sig.stems & other_sig.stems) >= 3):
        return True
    # Multiple deck-level decisions can each contain independent secondary claims.
    # Group those only for repeated text or a numerical comparison with shared values.
    if item['id'].startswith('primary:') and other['id'].startswith('primary:'):
        if sig.text != other_sig.text and not (sig.task == other_sig.task == 'numbers'
                                               and len(sig.values & other_sig.values) >= 2):
            return False
    return related(sig, other_sig)


def priority(item):
    text = item['text']
    # Prefer specific instructions with a source over a long generic description.
    return (not bool(_ACTION.search(text)), not bool(item['targets']), not bool(item['evidence']),
            -len(set(re.findall(r'попыт|процедур|метрик|выборк|параметр|единиц|критери|настрой|attempt|setting', text, re.I))),
            -min(3, len(set(re.findall(r'\d+(?:[.,]\d+)?', text)))), abs(len(text) - 190), item['id'])


NOTES = {
    'motivation': ('Проверьте, описывает ли автор мотивацию или заявляет измеренный результат.',
                   'Check whether this is motivation or a measured outcome.'),
    'no_source': ('Место не подтверждено ссылкой. Сверьте со всей работой.', 'No source anchor. Check the full presentation.'),
    'conflict': ('Решения по критериям расходятся.', 'Criterion decisions conflict.'),
    'rejected': ('Первоначальная претензия отклонена.', 'The initial finding was rejected.'),
    'incomplete': ('Проверка критерия неполная.', 'Criterion review incomplete.'),
}


def attach_details(cards, trace):
    """Expose reviewed aliases only under an existing, published destination."""
    by_id = {i['id']: c for c in cards for i in c['items']}
    # aggregate_findings moves an earlier uncertain primary into the prior slot.
    for key, card in list(by_id.items()):
        if key.startswith('prior:'):
            by_id.setdefault('primary:' + key[6:], card)
    records = trace.get('findings') if isinstance(trace, dict) else None
    if not isinstance(records, dict):
        return
    for key, row in records.items():
        if not isinstance(row, dict) or not isinstance(row.get('duplicateOf'), dict) or not row.get('ruleId'):
            continue
        target = (row.get('duplicateOf') or {}).get('findingId')
        if not isinstance(target, str) or target not in by_id or key in by_id:
            continue
        if row.get('status') not in ('violation', 'uncertain', 'recommendation'):
            continue
        if not isinstance(row.get('validatedEvidence'), list) or not row['validatedEvidence']:
            continue
        if not all(isinstance(e, dict) and isinstance(e.get('slideNumber'), int) for e in row['validatedEvidence']):
            continue
        if not isinstance(row.get('explanation'), str) or not row['explanation']:
            continue
        card = by_id[target]
        if 'conflict' in {i['note'] for i in card['items']}:
            continue
        card.setdefault('details', []).append(dict(id=key, rule=row['ruleId'], status=row['status'],
            text=row['explanation'], targets=row.get('anchorSlides', []), evidence=row['validatedEvidence']))


def revision_plan(result, *, group=True, trace=None):
    english = result.get('language') == 'en'
    buckets = []
    for item in sorted(collect(result), key=priority):
        sig = signature(item)
        # Compare with every member so a compound sentence cannot bridge unrelated topics.
        bucket = next((b for b in buckets if all(compatible(item, sig, x, other) for x, other in b)), None) if group else None
        if bucket is None:
            bucket = []
            buckets.append(bucket)
        bucket.append((item, sig))

    cards = []
    for bucket in buckets:
        items = [item for item, _ in bucket]
        lead = items[0]
        section = lead['section']
        title = section if section in ('missing', 'review') else lead['task']
        targets = sorted({n for i in items for n in i['targets']})
        sources = sorted({e['slideNumber'] for i in items for e in i['evidence']})
        heading = TASKS.get(title, TASKS['review'])[english]
        if title == 'cost' and not english:
            t = lead['text'].casefold()
            runtime = bool(re.search(r'\bврем|ускорени|скорост', t))
            resources = bool(re.search(r'затрат|ресурс|сложност|памят', t))
            if runtime and not resources:
                heading = 'Сверьте вывод о скорости с измеренным временем'
            elif resources and not runtime:
                heading = 'Уточните, как измерены вычислительные затраты'
        cards.append(dict(section=section, title=heading,
                          rules=list(dict.fromkeys(i['rule'] for i in items)), targets=targets, sources=sources,
                          notes=list(dict.fromkeys(NOTES[i['note']][english] for i in items if i['note'])),
                          repeats=list({e['slideNumber']: e for i in items for e in i['repeats']}.values()),
                          items=items))
    cards.sort(key=lambda c: (list(SECTIONS).index(c['section']), c['items'][0]['task'] != 'numbers',
                              min(c['targets'] or c['sources'] or [10**6]), c['title']))
    incomplete = (result.get('outcome') != 'completed' or bool(result.get('conflicts'))
                  or (result.get('completion') or {}).get('technicalComplete') is False
                  or any(c['status'] == 'not_checked' or c.get('conflictIds') or
                         c.get('technicalStatus') == 'incomplete' for c in result['checks']))
    if trace:
        attach_details(cards, trace)
    return dict(incomplete=incomplete, cards=cards)
