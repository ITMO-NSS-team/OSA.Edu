from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from pathlib import Path

from ..config import CONFIG_DIR, RULES_DIR
from .models import Rule

CRITERIA_PATH = RULES_DIR / 'presentation_criteria.csv'
PROFILE_ID = 'project-presentation'
CONTRACTS_PATH = CONFIG_DIR / 'presentation-rule-contracts.json'


def load_profile(path: Path = CRITERIA_PATH):
    raw = path.read_bytes()
    policy = CONTRACTS_PATH.read_bytes()
    contracts = json.loads(policy)['rules'] if path.resolve() == CRITERIA_PATH.resolve() else {}
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
    required = {'Group', 'Number', 'Requirement', 'Correct', 'Incorrect'}
    if not required <= set(reader.fieldnames or []):
        raise ValueError('В CSV критериев отсутствуют обязательные столбцы.')
    rules, identifiers = [], set()
    for row in reader:
        if not any(str(value or '').strip() for value in row.values()):
            continue
        if any(not isinstance(row.get(key), str) for key in required) or None in row:
            raise ValueError('Некорректное число столбцов в строке CSV критериев.')
        identifier = row['Number'].strip()
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,49}', identifier) or identifier in identifiers:
            raise ValueError('Некорректный или повторяющийся номер критерия.')
        identifiers.add(identifier)
        if not row['Requirement'].strip():
            raise ValueError(f'Не задано требование {identifier}.')
        # The supplied CSV has no execution metadata. Optional columns let the
        # same loader accept future criteria without changing the pipeline.
        scope = (row.get('Scope') or '').strip() or ('slide' if identifier in {'P12', 'P13'} else 'deck')
        kind = (row.get('Kind') or '').strip() or ('recommendation' if identifier == 'P13' else 'requirement')
        rules.append(Rule(id=identifier, group=row['Group'].strip(), requirement=row['Requirement'].strip(),
            correct=row['Correct'].strip(), incorrect=row['Incorrect'].strip(), scope=scope, kind=kind,
            severity=(row.get('Severity') or '').strip() or ('minor' if kind == 'recommendation' else 'major'),
            weight=float((row.get('Weight') or '').strip() or 1),
            guidance=contracts.get(identifier, {}).get('guidance', []),
            verifyPass=contracts.get(identifier, {}).get('verifyPass', False)).model_dump())
    if not rules:
        raise ValueError('Файл критериев пуст.')
    return {'id': PROFILE_ID, 'label': 'Презентация проекта', 'source': path.name,
            'revision': hashlib.sha256(raw).hexdigest(),
            'policyRevision': hashlib.sha256(policy).hexdigest() if contracts else None, 'rules': rules}
