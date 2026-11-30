from __future__ import annotations

import math

from ..util import normalized_quote
from .models import Evidence


def validate_evidence(items: list[Evidence], snapshot: dict, allowed: set[int]):
    """Validate source references locally; semantic support is checked separately."""
    slides = {slide['number']: slide for slide in snapshot['slides']}
    valid, errors, seen = [], [], set()
    for item in items:
        slide = slides.get(item.slideNumber)
        if slide is None or item.slideNumber not in allowed:
            errors.append('Ссылка на слайд вне области проверки.')
            continue
        evidence = item.model_dump(exclude_none=True)
        if item.source == 'text':
            block = next((block for block in slide['textBlocks'] if block['id'] == item.blockId), None)
            if not block or not item.quote.strip() or normalized_quote(item.quote) not in normalized_quote(block['text']):
                errors.append('Цитата не найдена в указанном исходном блоке.')
                continue
            evidence['bbox'] = block['bbox']
        else:
            bbox = item.bbox
            if (not bbox or not item.observation.strip() or not all(math.isfinite(value) for value in bbox)
                    or not 0 <= bbox[0] < bbox[2] <= slide['width']
                    or not 0 <= bbox[1] < bbox[3] <= slide['height']):
                errors.append('Некорректная область изображения или отсутствует описание наблюдения.')
                continue
        key = (item.slideNumber, item.source, item.blockId, normalized_quote(item.quote),
               tuple(evidence.get('bbox', [])), item.observation)
        if key not in seen:
            valid.append(evidence)
            seen.add(key)
    return valid, errors


def source_context(snapshot, analyses):
    """Keep all native text; never truncate the domain used for absence checks."""
    return [{'number': slide['number'], 'width': slide['width'], 'height': slide['height'],
             'textBlocks': [{key: block[key] for key in ('id', 'text', 'bbox')} for block in slide['textBlocks']],
             'analysis': ({key: analyses[slide['number']][key] for key in ('title', 'types', 'description')}
                          if analyses.get(slide['number']) else None)}
            for slide in snapshot['slides']]


def layout_metrics(slide):
    sizes = sorted(span['size'] for block in slide['textBlocks'] for span in block['spans'] if span['text'].strip())
    return {'characters': len(slide['text']), 'textBlocks': len(slide['textBlocks']),
            'minFontSizePt': sizes[0] if sizes else None,
            'medianFontSizePt': sizes[len(sizes)//2] if sizes else None}
