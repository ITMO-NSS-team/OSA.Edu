"""Conservative numeric evidence for the opt-in claim review experiment."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
import re
from typing import Literal

from pydantic import Field

from .evidence import validate_evidence
from .models import Evidence, Model

Aggregate = Literal['cell', 'median_over_seeds', 'mean', 'median', 'maximum']
Trust = Literal['native_pdf', 'human_transcription', 'deterministic_aggregate']
DECIMAL = re.compile(r'[+\-−]?(?:\d+(?:[.,]\d+)?|[.,]\d+)', re.ASCII)
MEASUREMENT = re.compile(r'(?<![\w.,])[+\-−]?\d+(?:[.,]\d+%?|%)(?![\w]|[.,]\d)', re.ASCII)


class NumberReference(Model):
    cellId: str = Field(min_length=1, max_length=120)
    value: Decimal
    literal: str = Field(min_length=1, max_length=32)
    unit: str = Field(min_length=1, max_length=50)
    aggregate: Aggregate


class NumericCell(Model):
    cellId: str
    documentSha256: str
    source: Evidence
    series: str
    row: str
    column: str
    unit: str
    aggregate: Aggregate
    literal: str
    trust: Trust
    supportingSources: list[Evidence] = Field(default_factory=list)
    # Raw PDF text plus line index allows the anchored table layout to be
    # rechecked. Image cells instead require an independent PNG annotation.
    textLine: int | None = Field(default=None, ge=0)

    def locator(self):
        return {key: getattr(self, key) for key in ('cellId', 'series', 'row', 'column', 'unit', 'aggregate')} | {
            'slideNumber': self.source.slideNumber, 'source': self.source.source,
            'blockId': self.source.blockId, 'imageId': self.source.imageId,
        }


def decimal_text(text):
    value = text.strip().lstrip('≈~').strip().removesuffix('%').strip().replace('−', '-')
    if not DECIMAL.fullmatch(value):
        return None
    return Decimal(value.replace(',', '.'))


def covers(outer, inner):
    if (outer['slideNumber'], outer['source']) != (inner['slideNumber'], inner['source']):
        return False
    if inner['source'] == 'text':
        return inner.get('blockId') in (outer.get('blockIds') or [outer.get('blockId')])
    return outer.get('imageId') == inner.get('imageId') and all(
        a <= b for a, b in zip(
            (outer['bbox'][0], outer['bbox'][1], inner['bbox'][2], inner['bbox'][3]),
            (inner['bbox'][0], inner['bbox'][1], outer['bbox'][2], outer['bbox'][3]), strict=True))


def source_number(cell, snapshot, scope, evidence):
    if cell.documentSha256 != snapshot.get('source', {}).get('sha256'):
        return None, 'different_document'
    sources, errors = validate_evidence([cell.source, *cell.supportingSources], snapshot, scope, from_model=True)
    if errors or not sources or any(not any(covers(ref, source) for ref in evidence) for source in sources):
        return None, 'cell_not_covered_by_evidence'
    if cell.trust == 'native_pdf':
        if cell.source.source != 'text' or cell.textLine is None:
            return None, 'missing_text_layout'
        slide = next(s for s in snapshot['slides'] if s['number'] == cell.source.slideNumber)
        blocks = [b for b in slide['textBlocks'] if b['id'] == cell.source.blockId]
        if len(blocks) != 1:
            return None, 'ambiguous_text_block'
        lines = blocks[0]['text'].splitlines()
        if cell.textLine >= len(lines) or cell.literal not in lines[cell.textLine]:
            return None, 'missing_text_value'
        # Require a full numeric token, so 0.96 cannot prove 0.965.
        tokens = re.findall(r'(?<![\w.,])[+\-−]?\d+(?:[.,]\d+)?%?(?![\w.,])', lines[cell.textLine])
        if tokens.count(cell.literal) != 1:
            return None, 'ambiguous_text_value'
    elif cell.trust == 'human_transcription' and cell.source.source != 'image':
        return None, 'untrusted_visual_source'
    return decimal_text(cell.literal), None


def audit_numbers(numbers, reason, cells, snapshot, scope, evidence, *, required):
    catalog = defaultdict(list)
    for cell in cells:
        catalog[cell.cellId].append(cell)
    checks = []
    for ref in numbers:
        item = {'reference': ref.model_dump(mode='json')}
        choices = catalog[ref.cellId]
        if len(choices) != 1:
            checks.append(item | {'status': 'unverifiable', 'reason': 'unknown_cell' if not choices else 'ambiguous_cell'})
            continue
        cell = choices[0]
        item['locator'] = cell.locator()
        item['trust'] = cell.trust
        expected, unavailable = source_number(cell, snapshot, scope, evidence)
        if expected is None:
            checks.append(item | {'status': 'unverifiable', 'reason': unavailable or 'unreadable_value'})
            continue
        item['sourceLiteral'] = cell.literal
        measured = decimal_text(ref.literal)
        if ref.unit != cell.unit or (ref.literal.strip().endswith('%') and ref.unit != '%'):
            mismatch = 'unit_mismatch'
        elif ref.aggregate != cell.aggregate:
            mismatch = 'aggregate_mismatch'
        elif measured != ref.value:
            mismatch = 'literal_value_mismatch'
        elif ref.value != expected:
            mismatch = 'value_mismatch'
        else:
            mismatch = None
        checks.append(item | {'status': 'mismatch', 'reason': mismatch} if mismatch else item | {'status': 'verified'})

    referenced = {ref.value for ref in numbers}
    unlinked = sorted({decimal_text(token) for token in MEASUREMENT.findall(reason)} - referenced)
    checks.extend({'status': 'unverifiable', 'reason': 'unlinked_measurement', 'literal': str(value)}
                  for value in unlinked)
    if required and not numbers:
        checks.append({'status': 'unverifiable', 'reason': 'required_numeric_reference_missing'})
    return checks
