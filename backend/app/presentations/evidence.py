from __future__ import annotations

import math
import re
import unicodedata

from .models import Evidence

URL = re.compile(r'(?:https?://|ftp://|www\.)[^\s<>"«»“”]+', re.IGNORECASE)
TYPOGRAPHIC_QUOTES = str.maketrans('«»“”‘’', '""""\'\'')
LINE_WRAP = re.compile(r'(?<=[^\W\d_]-)[^\S\r\n]*\r?\n[^\S\r\n]*(?=[^\W\d_])')


def quote_form(text, *, unwrap=False):
    """Return comparable text and the source offsets for each character."""
    urls = {match.start(): match.end() for match in URL.finditer(text)}
    wraps = {match.start(): match.end() for match in LINE_WRAP.finditer(text)} if unwrap and not urls else {}
    chars, offsets = [], []
    start = 0
    while start < len(text):
        if start in wraps:
            start = wraps[start]
            continue
        if start in urls:
            end = urls[start]
            chars.extend(text[start:end])
            offsets.extend((i, i + 1) for i in range(start, end))
        else:
            end = start + 1
            if text[start].isspace():
                while end < len(text) and text[end].isspace():
                    end += 1
                chars.append(' ')
                offsets.append((start, end))
            else:
                while end < len(text) and unicodedata.combining(text[end]):
                    end += 1
                form = unicodedata.normalize('NFC', text[start:end]).translate(TYPOGRAPHIC_QUOTES).lower()
                chars.extend(form)
                offsets.extend([(start, end)] * len(form))
        start = end
    return ''.join(chars), offsets


def quote_spans(needle, text, *, unwrap=False):
    haystack, offsets = quote_form(text, unwrap=unwrap)
    if not needle:
        return
    # A URI must match as a whole. A prefix of a path or a query can identify
    # a different resource, even when it is a textual substring.
    urls = [match.span() for match in URL.finditer(haystack)]
    start = haystack.find(needle)
    while start != -1:
        end = start + len(needle)
        cuts_word = (start > 0 and haystack[start - 1].isalnum() and needle[0].isalnum()
                     or end < len(haystack) and haystack[end].isalnum() and needle[-1].isalnum())
        if not cuts_word and all(end <= left or start >= right or start <= left and end >= right for left, right in urls):
            yield offsets[start][0], offsets[end - 1][1]
        start = haystack.find(needle, start + 1)


def neighboring_blocks(left, right):
    lx0, ly0, lx1, ly1 = left['bbox']
    rx0, ry0, rx1, ry1 = right['bbox']
    height = min(ly1 - ly0, ry1 - ry0)
    same_line = min(ly1, ry1) - max(ly0, ry0) >= height / 2 and 0 <= rx0 - lx1 <= height
    shared_column = min(lx1, rx1) - max(lx0, rx0) >= min(lx1 - lx0, rx1 - rx0) / 2
    return height > 0 and (same_line or shared_column and 0 <= ry0 - ly1 <= height)


def recover_text(item, blocks):
    needle = quote_form(item.quote, unwrap=True)[0].strip()
    if not needle:
        return None
    matches = []
    for index, first in enumerate(blocks):
        group = [first]
        first_text = text = first['text'].strip()
        for start, end in quote_spans(needle, text, unwrap=True):
            matches.append(([first], text[start:end]))
        middle_length = 1  # Separating space, before adding whole intervening blocks.
        for following_index in range(index + 1, len(blocks)):
            following = blocks[following_index]
            if middle_length + 2 > len(needle) or not neighboring_blocks(group[-1], following):
                break
            group.append(following)
            last_start = len(text) + 1
            following_text = following['text'].strip()
            text += ' ' + following_text
            for start, end in quote_spans(needle, text, unwrap=True):
                if start < len(first_text) and end > last_start:
                    matches.append((list(group), text[start:end]))
            middle_length += len(quote_form(following_text, unwrap=True)[0]) + 1
        if len(matches) > 1:
            return None
    return matches[0] if matches else None


def image_context(slide):
    image = slide.get('image', {})
    if not image.get('sha256'):
        return None
    return {'imageId': f"s{slide['number']}-{image['sha256'][:16]}",
            'widthPx': image['width'], 'heightPx': image['height']}


def image_box(item, slide, *, from_model):
    image = image_context(slide)
    if from_model:
        if item.coordinateSpace != 'raster_px':
            raise ValueError('Координаты изображения должны иметь coordinateSpace=raster_px.')
        if not image or item.imageId != image['imageId']:
            raise ValueError('Идентификатор изображения не соответствует слайду.')
        width, height = image['widthPx'], image['heightPx']
    else:
        # Schema-1 archives used unmarked PDF points. This path is for already
        # stored evidence; live responses always use the explicit PNG contract.
        if image and (item.coordinateSpace != 'pdf_points' or item.imageId != image['imageId']):
            raise ValueError('Сохранённая область не соответствует изображению слайда.')
        if not image and (item.coordinateSpace not in {None, 'pdf_points'} or item.imageId):
            raise ValueError('Сохранённая область не соответствует формату старого снимка.')
        width, height = slide['width'], slide['height']
    bbox = item.bbox
    if (not bbox or not item.observation.strip() or not all(math.isfinite(value) for value in bbox)
            or not 0 <= bbox[0] < bbox[2] <= width or not 0 <= bbox[1] < bbox[3] <= height):
        raise ValueError('Некорректная область изображения или отсутствует описание наблюдения.')
    if from_model:
        return [bbox[0] / width * slide['width'], bbox[1] / height * slide['height'],
                bbox[2] / width * slide['width'], bbox[3] / height * slide['height']]
    return bbox


def validate_evidence(items: list[Evidence], snapshot: dict, allowed: set[int], *, from_model=False):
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
            blocks = [block for block in slide['textBlocks'] if block['text'].strip()]
            block = next((block for block in blocks if block['id'] == item.blockId), None)
            needle = quote_form(item.quote)[0].strip()
            exact = block and item.quote.strip() in block['text'] and next(quote_spans(needle, block['text']), None)
            evidence.pop('blockIds', None)
            evidence.pop('recovery', None)
            if exact:
                evidence['bbox'] = block['bbox']
                if not from_model and item.recovery == 'normalized_text' and item.blockIds == [block['id']]:
                    evidence.update(blockIds=item.blockIds, recovery=item.recovery)
            else:
                found = recover_text(item, blocks)
                if not found:
                    errors.append('Цитата отсутствует в источнике или её привязка неоднозначна.')
                    continue
                sources, quote = found
                boxes = [block['bbox'] for block in sources]
                evidence.update(blockId=sources[0]['id'], blockIds=[block['id'] for block in sources], quote=quote,
                                bbox=[min(b[0] for b in boxes), min(b[1] for b in boxes),
                                      max(b[2] for b in boxes), max(b[3] for b in boxes)],
                                recovery='adjacent_text_blocks' if len(sources) > 1 else 'normalized_text')
            evidence.pop('coordinateSpace', None)
            evidence.pop('imageId', None)
        else:
            evidence.pop('blockIds', None)
            evidence.pop('recovery', None)
            try:
                evidence['bbox'] = image_box(item, slide, from_model=from_model)
            except ValueError as exc:
                errors.append(str(exc))
                continue
            if from_model:
                evidence['coordinateSpace'] = 'pdf_points'
        key = (item.slideNumber, item.source, evidence.get('blockId'), quote_form(evidence.get('quote', ''))[0],
               tuple(evidence.get('bbox', [])), item.observation)
        if key not in seen:
            valid.append(evidence)
            seen.add(key)
    return valid, errors


def source_slide(slide):
    return {'number': slide['number'], 'width': slide['width'], 'height': slide['height'],
            'image': image_context(slide),
            'textBlocks': [{key: block[key] for key in ('id', 'text', 'bbox')} for block in slide['textBlocks']]}


def source_context(snapshot, analyses):
    """Keep all native text; never truncate the domain used for absence checks."""
    return [{**source_slide(slide),
             'analysis': ({key: analyses[slide['number']][key] for key in ('title', 'types', 'description')}
                          if analyses.get(slide['number']) else None)}
            for slide in snapshot['slides']]


def evidence_for_model(payload, snapshot):
    """Present validated image references for reuse in the same model wire units."""
    slides = {slide['number']: slide for slide in snapshot['slides']}

    def convert(value):
        if isinstance(value, list):
            return [convert(item) for item in value]
        if not isinstance(value, dict):
            return value
        if value.get('source') == 'image' and value.get('coordinateSpace') == 'pdf_points':
            slide = slides[value['slideNumber']]
            image = image_context(slide)
            x0, y0, x1, y1 = value['bbox']
            return {**value, 'coordinateSpace': 'raster_px',
                    'bbox': [x0 / slide['width'] * image['widthPx'], y0 / slide['height'] * image['heightPx'],
                             x1 / slide['width'] * image['widthPx'], y1 / slide['height'] * image['heightPx']]}
        return {key: convert(item) for key, item in value.items()
                if value.get('source') != 'text' or key not in {'blockIds', 'recovery'}}

    return convert(payload)


def layout_metrics(slide):
    sizes = sorted(span['size'] for block in slide['textBlocks'] for span in block['spans'] if span['text'].strip())
    return {'characters': len(slide['text']), 'textBlocks': len(slide['textBlocks']),
            'minFontSizePt': sizes[0] if sizes else None,
            'medianFontSizePt': sizes[len(sizes)//2] if sizes else None}
