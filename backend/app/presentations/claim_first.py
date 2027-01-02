"""Claim-first scientific review. Only the current source, criteria and model are inputs."""
from __future__ import annotations

import asyncio
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
import re
from typing import Literal

from pydantic import Field, PositiveInt, ValidationError, model_validator

from .claim_recovery import completed_rows, source_blocks, split_columns
from .evidence import validate_evidence
from .independent_findings import (REVIEW, RANK, FindingDecision, decision_sources,
    deduplicate_findings, independent_decisions, merge_evidence, packets)
from .models import Evidence, Model

REVIEW_CHECKS = """
Для каждого ID сначала сопоставь тезис с источником (claimSupport: supported, unclear или absent),
потом оцени конкретное нарушение (defect: confirmed, unresolved или unproven) и укажи,
снимают ли его данные других слайдов (refutedElsewhere). Если снимают, перечисли эти
слайды в contextSlides и приведи основание в reason. Без второго источника оставь false.
Для глобальной проверки отсутствия оцени по claimSupport, есть ли в работе основание
применить правило. Не требуй дословного совпадения с текстом критерия.
В reason обоснуй вердикт по правилу. Для исходного violation при любом другом вердикте
заполни changeBasis конкретной причиной изменения решения. Для остальных оставь null.
confirmed совместим только с violation, unresolved с uncertain, unproven с rejected или recommendation.
При прямом расхождении сравнимых чисел с категоричным выводом назови оба значения и проверь
базу и направление. Статистическая значимость и наличие численной разницы — разные вопросы.
Не подтверждай причинность и оптимальность без основания. При спорной трактовке оставь
uncertain. Для recommendation нужно показать, почему нарушения нет, а уточнение полезно.
Для rejected поясни, что конкретно снимает претензию. Не снижай статус из-за возможности
перефразировать тезис. В explanation опиши проблему, её следствие и конкретное действие,
не комментируй работу проверяющего. Пересчитай доли, изменения и единицы в предлагаемом тексте.
Если расчёт не воспроизводится, дай инструкцию без готового числа.
"""


class ReviewedFinding(FindingDecision):
    """RC3 only. Contradictory decisions go through the bounded missing-ID retry."""
    claimSupport: Literal['supported', 'unclear', 'absent']
    defect: Literal['confirmed', 'unresolved', 'unproven']
    refutedElsewhere: bool = Field(strict=True)
    changeBasis: str | None = Field(default=None, max_length=600)

    def needs_revision(self, finding):
        if self.refutedElsewhere and not set(self.contextSlides).difference(finding['anchorSlides']):
            return 'missing_counter_source'
        if finding['initialStatus'] == 'violation' and self.verdict != 'violation' and not (self.changeBasis or '').strip():
            return 'missing_change_basis'
        return None

    @model_validator(mode='after')
    def coherent(self):
        if not self.reason.strip():
            raise ValueError('Missing decision basis')
        if self.refutedElsewhere and (not self.contextSlides or self.verdict not in ('recommendation', 'rejected')):
            raise ValueError('A resolved question needs a source and a non-accusatory decision')
        expected = {'violation': 'confirmed', 'uncertain': 'unresolved',
                    'recommendation': 'unproven', 'rejected': 'unproven'}
        if self.defect != expected[self.verdict]:
            raise ValueError('Decision conflicts with the assessed defect')
        if self.verdict == 'violation' and self.claimSupport != 'supported':
            raise ValueError('Missing basis for the claim')
        if self.verdict in ('recommendation', 'uncertain') and not (self.explanation or '').strip():
            raise ValueError('An advisory edit cannot reuse an accusation')
        return self


GLOBAL = {'P1', 'P16'}
METADATA = re.compile(r'библиографическ|ссылка на|тема проекта|статус публикации|план публикации|'
                      r'название работы|научный руководитель|bibliograph|publication (status|plan)|project title', re.I)
EXTRACT = """Для каждой страницы из targets верни отдельную запись. Рассмотри текст и изображение.
Разложи содержание на все самостоятельные проверяемые утверждения. Отделяй описание задачи,
вклад, метод, условия опыта, численный результат, сравнение, интерпретацию, ограничение и вывод.
Не смешивай разные эффекты, объекты или выводы даже внутри одной фразы. Сохраняй единицы,
базу сравнения, область действия «все», «лучше», «без роста», модальность и отрицание.
Одна строка сравнения может содержать несколько значений. Не порождай все возможные пары ячеек.
Укажи block (ID текстового блока этой страницы или image), related (номера страниц с основаниями,
условиями или исключениями, включая приложения), rules (только релевантные ID из rules).
В visual кратко опиши существенные данные рисунков. Имена, заголовки и навигацию пропускай.
Если утверждений нет, дай причину в empty. Не выноси оценок."""
ASSESS = """Дай ровно одну самостоятельную строку на каждый id из units. В checks укажи статус по КАЖДОМУ
назначенному ему правилу и только по ним. В reason кратко обоснуй решения со ссылками на страницы.
Сверяй утверждение с первичными фрагментами, связанными слайдами, таблицами, оговорками и приложениями.
Проверь направление эффекта, числитель и знаменатель, сравнимость данных и масштаб обобщения,
включая исключения и отсутствующие измерения. Не объявляй малое различие статистически значимым.
Мотивация и планы не являются заявленными экспериментальными результатами.
Разные самостоятельные проблемы заноси отдельно в problems, даже при одном правиле. Не дублируй
одну претензию по нескольким критериям. Для каждого violation или uncertain обязательно укажи проблему
с тем же rule и status, для pass и not_applicable не создавай проблем. target — физический номер слайда,
где нужно исправить формулировку или добавить пояснение. Сформулируй для автора точную правку
и её причину. Если возможно, предложи проверяемую замену. При uncertain задай конкретный вопрос.
В evidence используй точные ID блоков из pages, для графики — объект визуального evidence из SYSTEM.
Для отсутствия укажи место, где сделано требующее основания заявление, и basis=absence.
Указывай неизвестность только при существенной неопределенности. Не предъявляй требований сверх правил."""
LOCAL = """Оцени эти тезисы независимо. Общую нехватку методики, ограничений или описания всей работы
оставь проверке полноты, не копируй её для каждого тезиса. Допустимо локализовать конкретную нехватку
для данного результата только после сверки со всем документом."""
FULL = """Это проверка полноты документа. Используй реестр и итоги локального анализа как указатели.
Проверь каждую цель и каждый эксперимент во всей презентации, в том числе по P8 условия измерения,
по P14 границы выводов, даже если соответствующий тезис не найден. Не повторяй локальные проблемы.
Здесь pass означает, что дополнительных проблем полноты не обнаружено. Для P1 и P16 проверь
общую логику доклада в свете локального анализа. Не отождествляй единичный дефект и провал всей работы."""
REVIEW_EDITS = """ В explanation дай готовую для автора правку и короткое обоснование. Сохрани
конкретный предмет и все существенные параметры. Не выдавай за нарушение отсутствие сведений
на одной странице. Не требуй собственных измерений для исходной мотивации или описания будущих работ.
Сначала установи, что проблема действительно относится к sourceClaim и следует из requirement и guidance.
Отклони перенос ошибки с другого слайда на нерелевантный тезис. Для P4 наличие описания подхода достаточно,
если не доказана конкретная ошибка. Не требуй в каждой строке обзора ссылку или проверку внешней статьи.
Не утверждай, что эти сведения ложны из-за невозможности внешней проверки. Не требуй обосновывать
общие слова статистическим тестом, если автор не заявляет статистическую значимость. Избегай
формальных претензий к гипотезам и планам. Сохраняй сильные претензии к внутренним противоречиям.
Проверяй и предлагаемую правку. Сверь область утверждения с реально показанными режимами,
диапазонами, группами и осями графиков. Вывод или его повтор не служат измерением. Если нужный
режим не показан, предложи показать данные или ограничить фразу исследованными вариантами.
Не подставляй непроверенные результаты, причины или условия даже в пример готовой замены.
При расхождении с графиком приведи его номер и значения. Различай арифметическую ошибку
и неоднозначную запись. Если смысл верен и нужно лишь сделать обозначения явнее, дай совет.
Если исходные ссылки пригодны, оставь evidence пустым для их повторного использования."""


class Claim(Model):
    text: str = Field(min_length=1)
    block: str
    kind: str
    rules: list[str]
    related: list[PositiveInt] = Field(default_factory=list)


class InventoryPage(Model):
    page: PositiveInt
    visual: str = ''
    empty: str = ''
    claims: list[Claim]


class Inventory(Model):
    results: list[InventoryPage]


class Problem(Model):
    rule: str
    target: PositiveInt
    text: str = Field(min_length=1)
    status: Literal['violation', 'uncertain']
    basis: Literal['absence', 'observed']
    evidence: list[str | Evidence] = Field(min_length=1)


class Decision(Model):
    id: str
    checks: dict[str, Literal['pass', 'violation', 'uncertain', 'not_applicable']]
    reason: str = Field(min_length=1)
    problems: list[Problem] = Field(default_factory=list)


class Decisions(Model):
    results: list[Decision]


def recover(schema, raw):
    rows = []
    if isinstance(raw, dict) and isinstance(raw.get('results'), list):
        for row in raw['results']:
            try:
                rows.append(schema.model_validate(row))
            except ValidationError:
                continue
    return rows


def batches(seq, size):
    return [seq[i:i + size] for i in range(0, len(seq), size)]


def quantities(row):
    """A duplicate cannot silently lose a second numerical comparison."""
    text = row['explanation'].split('. ', 1)[-1].replace('−', '-')
    text = re.sub(r'(?:слайд\w*|slides?)\s+\d+(?:[–-]\d+)?', '', text, flags=re.I)
    return {n.replace(',', '.') for n in re.findall(r'(?<!\w)-?\d+(?:[.,]\d+)?%?(?!\w)', text)}


def visual_links(rows, visual):
    """Find related exhibits even if the extraction batch missed a cross-reference."""
    def terms(text):
        return {word.casefold() for word in re.findall(r'[A-Za-z][A-Za-z0-9@_-]{2,}|[А-Яа-яЁё]{6,}', text)}

    exhibits = {n: terms(s) for n, s in visual.items() if s}
    frequency = Counter(word for words in exhibits.values() for word in words)
    for row in rows:
        words = terms(row['sourceClaim'])
        ranked = []
        for n, tokens in exhibits.items():
            if n in row['anchorSlides'] or n in row['relatedSlides']:
                continue
            shared = tokens & words
            if len(shared) >= 2 or any(re.search('[a-z]', w) and frequency[w] <= 2 for w in shared):
                ranked.append((-sum(1 / frequency[w] for w in sorted(shared)), n))
        row['contextSlides'] = list(dict.fromkeys([*row['anchorSlides'], *row['relatedSlides'],
                                                   *(n for _, n in sorted(ranked)[:2])]))[:6]


def linked_evidence(problem, blocks, snapshot, images, *, repair=False):
    refs = []
    for value in problem.evidence:
        if isinstance(value, str):
            if value not in blocks:
                return None
            n, text = blocks[value]
            value = Evidence(source='text', slideNumber=n, blockId=value, quote=text)
        if value.source == 'image' and value.slideNumber not in images:
            return None
        refs.append(value)
    valid, errors = validate_evidence(refs, snapshot, {s['number'] for s in snapshot['slides']}, from_model=True)
    if repair and errors:
        repaired = split_columns(refs, snapshot)
        if repaired != refs:
            valid, errors = validate_evidence(repaired, snapshot, {s['number'] for s in snapshot['slides']}, from_model=True)
    return valid if valid and not errors else None


class ClaimFirst:
    def __init__(self, pipe):
        self.pipe = pipe
        self.rules = {r['id']: r for r in pipe.rules if r['scope'] == 'deck'}
        self.local = [k for k in self.rules if k not in GLOBAL]
        self.pages = {s['number']: {b['id']: b['text'] for b in s['textBlocks']} for s in pipe.snapshot['slides']}
        self.blocks = {k: (n, v) for n, blocks in self.pages.items() for k, v in blocks.items()}
        self.trace = {'mode': 'claim_first', 'source': pipe.snapshot['source']['sha256'],
                      'inventory': {}, 'units': {}, 'findings': {}, 'packets': []}
        pipe.finding_trace = self.trace
        self.missing = set()

    async def inventory(self, targets):
        found = {}
        multi_block = {}
        # Preserve evidence across the normal retries. Do not relax the response schema.
        attempts = {n: [] for n in targets}
        def partial(raw):
            if self.pipe.settings.candidate:
                raw = completed_rows(raw)
            if self.pipe.settings.candidate and isinstance(raw,dict) and isinstance(raw.get('results'),list):
                for row in raw['results']:
                    if not isinstance(row,dict) or type(row.get('page')) is not int or row['page'] not in pending:
                        continue
                    try:
                        parsed = InventoryPage.model_validate({'claims': [], **row})
                    except ValidationError:
                        attempts[row['page']].append({})
                    else:
                        attempts[row['page']].append(parsed.model_dump())
            return Inventory(results=recover(InventoryPage,raw))

        for attempt in range(2):
            pending = [n for n in targets if n not in found]
            if not pending or self.pipe.fatal:
                break
            seen = {n:len(attempts[n]) for n in pending}
            reply = await self.pipe.call('claim_inventory', Inventory, {
                'instruction': EXTRACT, 'targets': pending, 'attempt': attempt,
                'rules': [{'id': k, 'requirement': self.rules[k]['requirement']} for k in self.local],
                'pages': {n: self.pages[n] for n in pending}, 'structure': self.pipe.sections,
                'outline': {n: (a or {}).get('title', '') for n, a in self.pipe.analyses.items()},
            }, image_numbers=pending, recover=partial)
            rows = reply.results if reply else []
            if self.pipe.settings.candidate:
                for r in rows:
                    if r.page in pending and len(attempts[r.page]) == seen[r.page]:
                        attempts[r.page].append(r.model_dump())
            counts = Counter(r.page for r in rows)
            for row in rows:
                if row.page not in pending or counts[row.page] != 1:
                    continue
                if not row.claims and not row.empty.strip():
                    continue
                parsed = row.model_dump()
                if self.pipe.settings.candidate:
                    for claim in parsed['claims']:
                        ids = source_blocks(claim['block'], self.pages[row.page])
                        if ids:
                            claim['block'] = ids[0]
                            if len(ids) > 1:
                                claim['blockIds'] = ids
                if any(not c['text'].strip() or (c['block'] != 'image' and c['block'] not in self.pages[row.page])
                       or not set(c['rules']) <= set(self.local) or not set(c['related']) <= self.pipe.numbers
                       for c in parsed['claims']):
                    continue
                if any(c.get('blockIds') for c in parsed['claims']):
                    # A span may hide independent statements. Prefer the normal retry's
                    # single-block inventory, keeping a fully validated fallback.
                    prior = multi_block.get(row.page, {})
                    if len(parsed['claims']) > len(prior.get('claims', [])):
                        multi_block[row.page] = parsed
                    continue
                found[row.page] = parsed
        if self.pipe.settings.candidate:
            for n, span in multi_block.items():
                if n not in found or not found[n]['claims']:
                    found[n] = span
                    self.trace.setdefault('recoveredSpans', []).append(n)
            from .candidate_plan import metadata
            for n in sorted(set(targets)-found.keys()):
                history = attempts[n]
                page = self.pipe.snapshot['slides'][n-1]
                if not metadata(page, self.pipe.analyses.get(n), history, len(self.pipe.numbers)):
                    continue
                found[n] = next(row for row in history if not row['claims'] and row['empty'].strip())
                self.trace.setdefault('verifiedMetadata', {})[n] = history
        return found

    def register(self, inventory):
        self.trace['inventory'] = inventory
        self.trace['missingPages'] = sorted(self.pipe.numbers - set(inventory))
        # Confirmed non-content pages remain in the inventory and page text, not the visual evidence index.
        self.visual = {n: row['visual'] for n, row in inventory.items()
                       if n not in self.trace.get('verifiedMetadata', {})}
        units = []
        self.trace['contextOnly'] = []
        self.packet_slots = {}
        for n, row in sorted(inventory.items()):
            for i, claim in enumerate(row['claims'], 1):
                self.packet_slots[f'c{n}.{i}'] = len(self.packet_slots)
                rules = set(claim['rules'])
                if not rules and METADATA.search(claim['kind']):
                    self.trace['contextOnly'].append(dict(page=n, id=f'c{n}.{i}', claim=claim))
                    continue
                if 'P9' in rules or ('P10' in rules and 'P4' not in rules):
                    rules.add('P11')
                if not rules:
                    rules.update(self.local)
                units.append({**claim, 'id': f'c{n}.{i}', 'page': n,
                              'rules': [r for r in self.local if r in rules]})
        questions = [dict(id='global.'+k, rules=[k], page=None, text=r['requirement'], related=[])
                     for k, r in self.rules.items()]
        self.trace['registryHash'] = sha256(json.dumps([units,questions], sort_keys=True).encode()).hexdigest()
        self.trace['units'] = {u['id']: dict(unit=u, before=None, findings=[]) for u in units+questions}
        return units, questions

    def accept(self, unit, decision, images):
        if set(decision.checks) != set(unit['rules']) or not decision.reason.strip():
            return None
        needed = {k for k, v in decision.checks.items() if v in ('violation', 'uncertain')}
        if {p.rule for p in decision.problems} != needed:
            return None
        refs = []
        # A rule can cover two problems of different certainty. The rule-level
        # check must agree with the strongest, never promote the weaker problem.
        if self.pipe.settings.candidate:
            for rule in needed:
                statuses = {p.status for p in decision.problems if p.rule == rule}
                if decision.checks[rule] != ('violation' if 'violation' in statuses else 'uncertain'):
                    return None
        for p in decision.problems:
            if p.target not in self.pipe.numbers or not p.text.strip() or (
                    not self.pipe.settings.candidate and p.status != decision.checks[p.rule]):
                return None
            links = linked_evidence(p, self.blocks, self.pipe.snapshot, images, repair=self.pipe.settings.candidate)
            if not links:
                return None
            # A different slide may provide a counterexample but not replace the claim.
            if unit['page'] is not None and (p.target != unit['page'] or
                    not any(e['slideNumber'] == unit['page'] for e in links)):
                return None
            refs.append(links)
        return refs

    async def assess(self, units, local_index=None):
        output = {}
        attempts = []
        for attempt in range(3):
            group = [u for u in units if u['id'] not in output]
            if not group or self.pipe.fatal:
                break
            subjects = list(dict.fromkeys(u['page'] for u in group if u['page']))
            links = Counter(n for u in group for n in u['related'] if n not in subjects)
            images = (subjects + [n for n, _ in links.most_common()])[:6]
            if attempt and local_index is not None:
                # Missing information sometimes points at image-only pages.
                pending = {u['id'] for u in group}
                images = list(dict.fromkeys(p['target'] for row in attempts[-1]['decisions']
                    if row['id'] in pending for p in row['problems'] if p['target'] in self.pages))[:6]
            rules = [v for k, v in self.rules.items() if any(k in u['rules'] for u in group)]
            payload = dict(instruction=ASSESS + ('\n' + LOCAL if local_index is None else '\n' + FULL),
                           units=group, pages=self.pages, visual=self.visual, rules=rules,
                           structure=self.pipe.sections, attempt=attempt)
            if local_index is not None:
                payload['localAnalysis'] = local_index
                if any('P8' in u['rules'] for u in group):
                    payload['methodReview'] = (
                        'По P8 составь для себя перечень разных измеряемых результатов. Для каждого '
                        'отдельно проверь, понятно ли, на каких данных и как получена величина. '
                        'Описание основной метрики не объясняет автоматически остальные метрики. '
                        'Проверь нестандартные измерения, условия отбора и сравнения. Не требуй '
                        'деталей, не влияющих на интерпретацию или не предусмотренных правилом.')
            if attempt:
                payload['correction'] = (
                    'Независимо перепроверь только оставшиеся ID. Сверь состав checks, статусы и точность ссылок. '
                    'Для тезиса с page проверь строго написанное в text, target должен совпасть с page и хотя бы '
                    'одно доказательство должно указывать на эту страницу. Другие страницы — дополнительные '
                    'источники. Если проблема относится исключительно к иному тезису, не переноси её сюда. '
                    'Если критерий к тезису не относится, верни not_applicable. Обзор чужой работы не является '
                    'выводом автора о собственных измерениях. Для глобальных вопросов page=null выбери '
                    'обоснованный target и процитируй реальный блок или приложенное изображение.')
            if attempt == 2:
                payload['repair'] = ('Предыдущая привязка не прошла проверку. Для текстового доказательства '
                    'используй точный ключ из pages, для визуального — imageId текущего PNG и координаты '
                    'в пикселях. Верни checks для каждого указанного ID правила ровно один раз. Не меняй '
                    'вердикт ради прохождения технической проверки.')
            response = await self.pipe.call('claim_assessment' if local_index is None else 'claim_completeness',
                Decisions, payload, image_numbers=images, recover=lambda x: Decisions(results=recover(Decision, completed_rows(x) if self.pipe.settings.candidate else x)))
            rows = response.results if response else []
            counts = Counter(r.id for r in rows)
            for unit in group:
                key = unit['id']
                if counts[key] != 1:
                    continue
                decision = next(r for r in rows if r.id == key)
                refs = self.accept(unit, decision, images)
                if refs is not None:
                    output[key] = (decision, refs)
            attempts.append(dict(expected=[u['id'] for u in group], images=images,
                                 decisions=[r.model_dump(exclude_none=True) for r in rows],
                                 missing=[u['id'] for u in group if u['id'] not in output]))
        return output, attempts

    async def resolve_binding(self, unit, attempts):
        """One focused adjudication if a local verdict kept drifting to a different claim."""
        previous = [r for r in attempts[-1]['decisions'] if r['id'] == unit['id']]
        drift = any(p['target'] != unit['page'] for r in previous for p in r['problems'])
        # On a complete outage, do not fan a failed batch out into individual requests.
        if not drift and not (self.pipe.settings.candidate and previous):
            return None
        page = unit['page']
        images = list(dict.fromkeys([page, *unit['related']]))[:6]
        response = await self.pipe.call('claim_binding', Decisions, {
            'instruction': (
                ('Разреши ошибку адресации. Предыдущий ответ указывает на ДРУГОЕ утверждение. ' if drift else
                 'Предыдущий ответ не прошёл валидацию. Выполни проверку заново. Для текстовых '
                 'ссылок указывай в evidence только точные ID из pages. ') +
                'Проверь только буквальное содержание sourceClaim в пределах его формулировки. '
                'Сопоставь его с полным контекстом, но не переноси сюда оценку фраз на других страницах. '
                'В частности, сообщение численного значения и вывод о превосходстве — независимые тезисы. '
                'Поясни в reason, что утверждается на целевой странице. Если интерпретации в самом '
                'тезисе нет, критерий интерпретации для него может быть not_applicable. Это не отменяет '
                'проверки соответствующей интерпретации в её собственной записи. Верни одну строку с '
                'тем же id, в checks все назначенные правила, в problems только собственные нарушения '
                'и неопределённости этого тезиса. Для них target равен page, среди доказательств '
                'обязателен его блок или фрагмент изображения. Если проблем нет, problems=[].'),
            'sourceClaim': unit, 'sourceBlock': (' '.join(self.pages[page][k] for k in unit['blockIds'])
                if unit.get('blockIds') else self.pages[page].get(unit['block'])),
            'rules': [self.rules[k] for k in unit['rules']], 'pages': self.pages, 'visual': self.visual,
            'structure': self.pipe.sections}, image_numbers=images)
        decisions = response.results if response else []
        attempts.append(dict(expected=[unit['id']], images=images, operation='claim_binding',
                             decisions=[r.model_dump(exclude_none=True) for r in decisions], missing=[unit['id']]))
        if len(decisions) != 1 or decisions[0].id != unit['id']:
            return None
        refs = self.accept(unit, decisions[0], images)
        if refs is not None:
            attempts[-1]['missing'] = []
            return decisions[0], refs
        return None

    async def assess_all(self, units, size, local_index=None):
        # Preserve stable packet boundaries when context-only records are skipped.
        groups = {}
        for index, unit in enumerate(units):
            slot = self.packet_slots.get(unit['id'], index)
            groups.setdefault(slot // size, []).append(unit)
        responses = await asyncio.gather(*(self.assess(batch, local_index) for batch in groups.values()))
        for group, (output, attempts) in zip(groups.values(), responses):
            if local_index is None and attempts and not self.pipe.fatal:
                last_attempt = attempts[-1]
                for unit in group:
                    if unit['id'] not in output:
                        audit = [last_attempt]
                        resolved = await self.resolve_binding(unit, audit)
                        attempts.extend(audit[1:])
                        if resolved:
                            output[unit['id']] = resolved
            self.trace['packets'].append(attempts)
            for key, (decision, refs) in output.items():
                entry = self.trace['units'][key]
                unit = entry['unit']
                entry['before'] = decision.model_dump(exclude_none=True)
                for i, (p, ev) in enumerate(zip(decision.problems, refs), 1):
                    fid = f'{key}.{i}'
                    entry['findings'].append(fid)
                    self.trace['findings'][fid] = dict(findingId=fid, unitId=key, ruleId=p.rule,
                        sourceClaim=unit['text'], problem=p.text, initial=p.model_dump(exclude_none=True),
                        anchorSlides=[p.target], contextSlides=[p.target], relatedSlides=unit['related'],
                        evidence=ev, status='technical_incomplete', reason='pending')
        for u in units:
            if self.trace['units'][u['id']]['before'] is None:
                self.missing.update(u['rules'])

    async def review(self):
        rows = self.trace['findings']
        visual_links(rows.values(), self.visual)
        # Packets are disjoint. Concurrency and the provider budget are enforced by pipe.call.
        ready = {key: {k: row[k] for k in ('findingId', 'ruleId', 'sourceClaim', 'problem', 'anchorSlides',
                                          'evidence', 'contextSlides', 'relatedSlides')} for key, row in rows.items()}
        instruction = REVIEW + REVIEW_EDITS
        schema = FindingDecision
        if self.pipe.settings.candidate:
            schema = ReviewedFinding
            instruction += REVIEW_CHECKS
            for key, finding in ready.items():
                finding.update(initialStatus=rows[key]['initial']['status'], basis=rows[key]['initial']['basis'])
        batches_to_check = [batch for batch, _ in packets(ready)]
        reviewed = await asyncio.gather(*(independent_decisions(
            self.pipe, batch, 'finding_reviewer', instruction, schema=schema) for batch in batches_to_check))
        results = {k: v for decisions, _, _ in reviewed for k, v in decisions.items()}
        missing = {k: v for _, errors, _ in reviewed for k, v in errors.items()}
        self.trace['reviewAttempts'] = [attempt for _, _, attempts in reviewed for attempt in attempts]
        for key, row in rows.items():
            decision = results.get(key)
            if decision is None:
                row['reason'] = missing.get(key, 'missing_review')
                self.missing.add(row['ruleId'])
                continue
            row.update(reviewer=decision.model_dump(exclude_none=True), reason=decision.reason)
            if decision.verdict == 'rejected':
                row['status'] = 'rejected'
                continue
            refs, errors = decision_sources(row, decision, self.pipe.snapshot, self.pipe.numbers)
            if errors or not refs:
                row['invalidReview'] = row['reviewer']
                repairs, _, retry = await independent_decisions(self.pipe, {key: ready[key]}, 'finding_reviewer',
                    instruction + ' Предыдущая замена ссылок некорректна. Сверь исходные ссылки. '
                    'При новом доказательстве проверь ID и координаты относительно приложенного PNG.', schema=schema)
                self.trace['reviewAttempts'].extend(retry)
                decision = repairs.get(key)
                if decision:
                    row.update(reviewer=decision.model_dump(exclude_none=True), reason=decision.reason)
                    if decision.verdict == 'rejected':
                        row['status'] = 'rejected'
                        continue
                    refs, errors = decision_sources(row, decision, self.pipe.snapshot, self.pipe.numbers)
            if not decision or errors or not refs:
                row.update(reason='invalid_reviewer_evidence', validationErrors=errors)
                self.missing.add(row['ruleId'])
                continue
            # A suggestion does not accuse the author of an error. For violations
            # require agreement of both stages, even if the reviewer is confident.
            status = decision.verdict
            if status == 'violation' and row['initial']['status'] != 'violation':
                status = 'uncertain'
            if row['initial']['basis'] == 'absence' and self.incomplete:
                status = 'uncertain'
            prefix = 'Slide' if self.pipe.language == 'en' else 'Слайд'
            row.update(status=status, validatedEvidence=refs,
                       explanation=f"{prefix} {row['anchorSlides'][0]}. {decision.explanation or row['problem']}")
        if self.pipe.settings.candidate:
            self.trace['reviewChanges'] = {
                k: dict(before=r['initial']['status'], after=r['status'], reason=r['reason'],
                        reviewer=r.get('reviewer')) for k, r in rows.items()
                if r['initial']['status'] != r['status']
            }
        for entry in self.trace['units'].values():
            entry['after'] = {fid: rows[fid]['status'] for fid in entry['findings']}
            entry['reviewState'] = ('missing' if not entry['before'] else
                                    'incomplete' if 'technical_incomplete' in entry['after'].values() else
                                    'reviewed' if entry['findings'] else 'not_referred')

    def rule_result(self, rule):
        k = rule['id']
        entries = [e for e in self.trace['units'].values() if k in e['unit']['rules']]
        rows = [r for r in self.trace['findings'].values() if r['ruleId'] == k]
        checked = [e for e in entries if e['before']]
        primary = max((r for r in rows if r['status'] in ('violation', 'uncertain') and not r.get('duplicateOf')),
                      key=lambda r: RANK[r['status']], default=None)
        reasons = []
        if self.incomplete:
            reasons.append('incomplete_inventory')
        if k in self.missing:
            reasons.append('missing_claim_decision')
        state = 'not_checked' if not checked else 'uncertain' if reasons else 'pass'
        if state == 'pass' and all(e['before']['checks'][k] == 'not_applicable' for e in checked):
            state = 'not_applicable'
        global_row = self.trace['units']['global.' + k]['before']
        text = global_row['reason'] if global_row else ''
        if reasons:
            text = ('Some claims or sources could not be verified.' if self.pipe.language == 'en'
                    else 'Не удалось проверить часть утверждений или источников.')
        elif rows:
            text = ('No confirmed violations after review.' if self.pipe.language == 'en'
                    else 'После перепроверки нарушений по критерию не подтверждено.')
        ev = []
        if primary:
            state, text, ev = primary['status'], primary['explanation'], primary['validatedEvidence']
            primary['publication'] = dict(included=True, checkId=k+':deck', via='primary')
        elif state in ('pass', 'not_applicable'):
            for e in checked:
                unit = e['unit']
                if unit.get('block') in self.blocks and e['before']['checks'][k] == 'pass':
                    ev = [dict(slideNumber=self.blocks[k][0], source='text', blockId=k, quote=self.blocks[k][1])
                          for k in unit.get('blockIds', [unit['block']])]
                    break
        result = dict(id=k+':deck', ruleId=k, scope='deck', slideNumbers=sorted(self.pipe.numbers),
                      status=state, kind=rule['kind'], severity=rule['severity'], weight=rule['weight'],
                      explanation=text, evidence=ev, evidenceStatus='confirmed' if state == 'violation' else
                      'source_linked' if ev else 'unverified', validationErrors=[], technicalReasons=reasons,
                      rootCause=text[:280] if state == 'violation' else '', basis='observed',
                      coverage=dict(complete=not reasons, slideNumbers=sorted(self.pipe.numbers)))
        if primary:
            result.update(primaryFindingId=primary['findingId'], basis=primary['initial']['basis'])
        for row in rows:
            if row.get('publication') or row.get('duplicateOf') or row['status'] not in RANK:
                continue
            result.setdefault('additionalFindings', []).append(dict(id=row['findingId'], status=row['status'],
                explanation=row['explanation'], evidence=row['validatedEvidence']))
            row['publication'] = dict(included=True, checkId=k+':deck', via='additional')
        return result

    async def run(self):
        pipe = self.pipe
        parts = await asyncio.gather(*(self.inventory(ns) for ns in batches(sorted(pipe.numbers), 3)))
        units, questions = self.register({n:r for part in parts for n,r in part.items()})
        self.incomplete = not units or bool(self.trace['missingPages']) or any(a is None for a in pipe.analyses.values())
        await self.assess_all(units, 6)
        local = [dict(id=u['id'], page=u['page'], text=u['text'],
                      assessment=self.trace['units'][u['id']]['before']) for u in units]
        await self.assess_all(questions, 4, local)
        await self.review()
        complete = {
            'claim_inventory': not self.trace['missingPages'],
            'claim_assessment': all(self.trace['units'][u['id']]['before'] for u in units),
            'claim_binding': all(self.trace['units'][u['id']]['before'] for u in units),
            'claim_completeness': all(self.trace['units'][u['id']]['before'] for u in questions),
            'finding_reviewer': all(r['status'] != 'technical_incomplete'
                                    for r in self.trace['findings'].values()),
        }
        for error in pipe.errors:
            if complete.get(error['stage']) and error.get('category') in {
                    'schema_validation', 'parse_error', 'invalid_response'}:
                error['recovered'] = True
        found = self.trace['findings']
        # The shared deduplicator mutates evidence. Commit only compatible merges.
        _, _, aliases = await deduplicate_findings(pipe, deepcopy(found), [], self.trace)
        applied = {}
        for key, alias in aliases.items():
            row, canonical = found[key], found[alias['findingId']]
            if ((row['ruleId'], row['status']) == (canonical['ruleId'], canonical['status'])
                    and quantities(row) <= quantities(canonical)):
                applied[key] = alias
                canonical['validatedEvidence'] = merge_evidence(canonical['validatedEvidence'], row['validatedEvidence'])
                row['duplicateOf'] = alias
                row['publication'] = dict(included=False, checkId=row['ruleId']+':deck', via='duplicate')
                canonical['anchorSlides'] = sorted(set(canonical['anchorSlides'] + row['anchorSlides']))
        for row in self.trace['findings'].values():
            if len(row['anchorSlides']) > 1 and row.get('explanation'):
                label = 'Slides' if pipe.language == 'en' else 'Слайды'
                numbers = ', '.join(map(str, row['anchorSlides']))
                row['explanation'] = f"{label} {numbers}. {row['explanation'].split('. ', 1)[1]}"
            if row['status'] not in RANK:
                row['publication'] = dict(included=False, reason=row['status'])
        self.trace['deduplication']['applied'] = applied
        self.trace['missingRules'] = sorted(self.missing)
        return [self.rule_result(r) for r in self.rules.values()]
