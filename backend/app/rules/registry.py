from __future__ import annotations

import csv
import json
import re
from functools import lru_cache
from io import StringIO
from typing import Any

from ..config import RULES_DIR, CONFIG_DIR
from .manifest import load_rule_manifest, runtime_metadata
from .vkrcheck import VKR_RULES

# Search/report keywords are intentionally lexical. They do not influence runtime
# engine, scope or severity; those values come only from the canonical manifest.
STOP_WORDS = {
    'это','как','что','для','или','при','также','так','все','всех','его','ее','она','они','над','под','без','после','перед',
    'если','где','когда','который','которые','данных','работы','работа','главе','глава','раздел','текст','текста','тексте',
    'быть','может','должен','должна','должны','было','были','будет','будут','чтобы','этого','этой','этих','этом','такой',
    'такие','такого','требование','совет'
}

PROFILE_LABELS = {'full': 'Полный', 'core': 'Ядро', 'vkrcheck': 'VkrCheck', 'itmo_master': 'ВКР ИТМО (магистратура)', 'video': 'Видеодоклад (транскрипт, MVP)'}


def profile_label(profile: str | None) -> str:
    return PROFILE_LABELS.get(profile or '', '—')


def map_prompt_for_profile(prompt: str, profile: str) -> str:
    if profile != 'itmo_master':
        return prompt
    guidance = (CONFIG_DIR / 'itmo_master' / 'map-guidance.txt').read_text(encoding='utf-8').strip()
    return prompt if guidance in prompt else prompt + '\n\n' + guidance


def tokenize(value: str) -> list[str]:
    parts = re.sub(r'[^0-9A-Za-zА-Яа-яЁё]+', ' ', value.lower().replace('ё', 'е')).split()
    return list(dict.fromkeys(p for p in parts if len(p) >= 3 and p not in STOP_WORDS))


def _title(requirement: str) -> str:
    compact = re.sub(r'\s+', ' ', requirement).strip()
    sentence = re.split(r'[.!?](?:\s|$)', compact)[0] or compact
    return sentence


def _empty(value: str | None):
    value = (value or '').strip()
    return value if value and value != '–' else None


def _read_rows(path, delimiter: str) -> list[list[str]]:
    text = path.read_text(encoding='utf-8-sig')
    return list(csv.reader(StringIO(text), delimiter=delimiter, quotechar='"'))


def _catalog_item(*, rid: str, number: str, category: str, requirement: str, layer: str, source_label: str, source_line: int, correct: str | None = None, incorrect: str | None = None) -> dict[str, Any]:
    # Runtime metadata comes from the manifest, not natural-language wording,
    # so editing a CSV sentence cannot reroute a check or change its severity.
    meta = runtime_metadata(rid)
    item: dict[str, Any] = {
        'id': rid,
        'sourceNumber': number,
        'category': category,
        'title': _title(requirement),
        'requirement': requirement,
        'sourceLabel': source_label,
        'sourceLine': source_line,
        'layer': layer,
        **meta,
        'keywords': tokenize(f'{category} {requirement} {incorrect or ""}'),
    }
    if correct:
        item['correctExample'] = correct
    if incorrect:
        item['incorrectExample'] = incorrect
    return item


@lru_cache(maxsize=1)
def load_rule_registry() -> dict[str, list[dict[str, Any]]]:
    core_rows = _read_rows(RULES_DIR / 'core.csv', ',')
    soft_rows = _read_rows(RULES_DIR / 'soft.csv', ';')
    core: list[dict[str, Any]] = []
    soft: list[dict[str, Any]] = []

    for idx, row in enumerate(core_rows[1:], start=2):
        if len(row) < 3 or not row[1].strip():
            continue
        number = row[1].strip()
        category = re.sub(r'^Группа\s+\d+\.\s*', '', row[0], flags=re.I).strip()
        requirement = row[2].strip()
        rid = 'CORE-' + re.sub(r'[^0-9A-Za-zА-Яа-яЁё]+', '-', number).strip('-')
        core.append(_catalog_item(
            rid=rid,
            number=number,
            category=category,
            requirement=requirement,
            layer='core',
            source_label='ShalytoAI_csv_rules.txt',
            source_line=idx,
            correct=_empty(row[3]) if len(row) > 3 else None,
            incorrect=_empty(row[4]) if len(row) > 4 else None,
        ))

    for idx, row in enumerate(soft_rows[1:], start=2):
        if len(row) < 3 or not row[0].strip():
            continue
        number, category, requirement = row[0].strip(), row[1].strip(), row[2].strip()
        rid = f'SOFT-{number.zfill(3)}'
        soft.append(_catalog_item(
            rid=rid,
            number=number,
            category=category,
            requirement=requirement,
            layer='soft',
            source_label='ShalytoAI_csv_rules(soft).txt',
            source_line=idx,
            incorrect=_empty(row[3]) if len(row) > 3 else None,
        ))

    itmo = json.loads((CONFIG_DIR / 'itmo_master' / 'catalog.json').read_text(encoding='utf-8'))['rules']
    automation = json.loads((CONFIG_DIR / 'itmo_master' / 'automation.json').read_text(encoding='utf-8'))
    itmo = [{**item, **runtime_metadata(item['id']), 'keywords': tokenize(item['requirement']),
             'automation': automation[item['id']],
             'sourceUrl': f"/api/rule-sources/itmo_master.pdf#page={item['normativeReference']['pages'][0]}"}
            for item in itmo]
    video: list[dict[str, Any]] = []
    for idx, row in enumerate(_read_rows(RULES_DIR / 'video.csv', ',')[1:], start=2):
        if len(row) != 5 or not re.fullmatch(r'V\d+', row[1].strip()):
            raise RuntimeError(f'Invalid video criterion at rules-data/video.csv:{idx}')
        group, number, requirement, correct, incorrect = (cell.strip() for cell in row)
        unavailable = number == 'V1'  # Reading slides cannot be judged from speech alone.
        video.append({
            'id': f'VIDEO-{number}', 'sourceNumber': number,
            'category': re.sub(r'^Группа\s+\d+\.\s*', '', group, flags=re.I).strip(),
            'title': _title(requirement), 'requirement': requirement,
            'correctExample': correct, 'incorrectExample': incorrect,
            'sourceLabel': 'video_criteria.csv', 'sourceLine': idx,
            'layer': 'video', 'mode': 'manual' if unavailable else 'semantic',
            'scope': 'document', 'severity': 'major', 'weight': 3,
            'dedupKey': f'video:{number}',
            'engineKind': 'unavailable' if unavailable else 'semantic',
            'requiredFacts': ['document_text'],
            'routing': (
                {'strategy': 'unavailable', 'reason': 'Нужны запись выступления и слайды: по одному транскрипту нельзя определить, зачитывает ли докладчик текст слайдов.'}
                if unavailable else {'strategy': 'llm', 'selectors': ['whole_document'], 'exhaustive': True}
            ),
            'ruleGuidance': (
                'Оценивай только слова, доступные в транскрипте, с учётом меток времени. '
                'Не приписывай докладчику содержание слайдов, жесты, интонацию или визуальные результаты. '
                'Транскрипция может содержать ошибки распознавания: при существенной неоднозначности верни uncertain. '
                'Для V13–V15 сначала установи, есть ли в записи соответствующие вопросы или замечания комиссии; '
                'если их нет, верни not_applicable. Если есть, оценивай конкретные пары вопрос–ответ. '
                'Не объявляй отсутствие элемента нарушением по одному отрывку: просматривай всю запись.'
            ),
            'keywords': tokenize(f'{group} {requirement} {incorrect}'),
        })
    catalog_ids = {item['id'] for item in [*core, *soft, *itmo]}
    manifest_ids = set(load_rule_manifest().rules)
    missing = sorted(catalog_ids - manifest_ids)
    orphan = sorted(manifest_ids - catalog_ids)
    if missing or orphan:
        raise RuntimeError(
            'Rule catalog/manifest mismatch. '
            f'Missing in manifest: {missing[:10]}; orphan manifest entries: {orphan[:10]}.'
        )
    return {'core': core, 'soft': soft, 'all': [*core, *soft], 'vkrcheck': VKR_RULES, 'itmo_master': itmo, 'video': video}


def parse_user_rules(value: str) -> list[dict[str, Any]]:
    """User rules are explicit semantic rules, not inferred catalog rules."""
    result = []
    for idx, requirement in enumerate([x.strip() for x in value.splitlines() if len(x.strip()) >= 8][:30], start=1):
        result.append({
            'id': f'USR-{idx:02d}',
            'sourceNumber': str(idx),
            'category': 'Дополнительные требования',
            'title': _title(requirement),
            'requirement': requirement,
            'sourceLabel': 'Пользовательские требования',
            'sourceLine': idx,
            'layer': 'user',
            'mode': 'semantic',
            'scope': 'document',
            'severity': 'major',
            'weight': 3,
            'dedupKey': f'user:{idx}',
            'engineKind': 'semantic',
            'routing': {'strategy': 'llm', 'selectors': ['major_sections'], 'exhaustive': False},
            'keywords': tokenize(requirement),
        })
    return result


def rules_for_profile(profile: str, additional: str = '') -> list[dict[str, Any]]:
    registry = load_rule_registry()
    if profile not in PROFILE_LABELS:
        raise ValueError(f'Unknown rule profile: {profile}')
    if profile == 'vkrcheck':
        return list(registry['vkrcheck'])
    base = registry['all'] if profile == 'full' else registry[profile]
    return [*base, *parse_user_rules(additional)]
