from __future__ import annotations

import hashlib
from functools import wraps
from pathlib import Path
from threading import RLock

import pymupdf

from .config import Settings

_PDF_LOCK = RLock()


def _serialized_pdf(function):
    @wraps(function)
    def wrapped(*args, **kwargs):
        # PyMuPDF does not support concurrent threads. Network/model work can
        # run in parallel, while validation and rendering share this lock.
        with _PDF_LOCK:
            return function(*args, **kwargs)
    return wrapped


@_serialized_pdf
def validate_pdf(path: Path, maximum_pages: int):
    try:
        with pymupdf.open(path) as document:
            if not document.is_pdf or document.needs_pass:
                raise ValueError('Нужен PDF без пароля.')
            if not 1 <= len(document) <= maximum_pages:
                raise ValueError(f'PDF должен содержать от 1 до {maximum_pages} слайдов.')
            return len(document)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError('Не удалось открыть PDF.') from exc


@_serialized_pdf
def extract_snapshot(source: Path, output: Path, name: str, settings: Settings):
    validate_pdf(source, settings.max_pages)
    images = output / 'slides'
    images.mkdir(parents=True, exist_ok=True)
    slides, total_chars = [], 0
    with pymupdf.open(source) as document:
        for number, page in enumerate(document, 1):
            # Match text coordinates, raster and evidence even for rotated PDFs.
            page.remove_rotation()
            blocks = []
            for block in page.get_text('dict', sort=True, flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)['blocks']:
                if block.get('type') != 0:
                    continue
                spans = [span for line in block['lines'] for span in line['spans']]
                text = '\n'.join(''.join(span['text'] for span in line['spans']) for line in block['lines']).strip()
                if not text:
                    continue
                blocks.append({'id': f's{number}-b{len(blocks)+1}', 'text': text,
                    'bbox': list(block['bbox']), 'spans': [
                        {'text': span['text'], 'font': span['font'], 'size': span['size'], 'bbox': list(span['bbox'])}
                        for span in spans]})
            text = '\n\n'.join(block['text'] for block in blocks)
            total_chars += len(text)
            if total_chars > settings.max_text_chars:
                raise ValueError('Слишком много текста в презентации. Разделите PDF на части.')
            scale = settings.image_size / max(page.rect.width, page.rect.height)
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False, colorspace=pymupdf.csRGB)
            target = images / f'{number}.png'
            png = pixmap.tobytes('png')
            target.write_bytes(png)
            slides.append({'number': number, 'width': page.rect.width, 'height': page.rect.height,
                'text': text, 'textBlocks': blocks, 'image': {'path': f'slides/{number}.png',
                    'mimeType': 'image/png', 'width': pixmap.width, 'height': pixmap.height,
                    'sha256': hashlib.sha256(png).hexdigest()},
                'textExtraction': 'native' if text else 'image_only'})
    return {'schemaVersion': 1, 'source': {'name': name, 'sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
            'size': source.stat().st_size, 'format': 'pdf'}, 'slides': slides}
