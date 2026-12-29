"""Lossless repairs for the claim-first candidate. Never invent missing rows or quotes."""

import json
import re

from .evidence import neighboring_blocks, quote_form, quote_spans
from .models import Evidence


def completed_rows(raw):
    """Only decode complete top-level array members, stopping at the first broken one."""
    if not isinstance(raw, str):
        return raw
    match = re.match(r'\s*(?:```(?:json)?\s*)?\{\s*"results"\s*:\s*\[\s*', raw)
    rows = []
    if match:
        start = match.end()
        while start < len(raw):
            try:
                row, end = json.JSONDecoder().raw_decode(raw, start)
            except ValueError:
                break
            if not isinstance(row, dict):
                break
            rows.append(row)
            sep = re.match(r"\s*,\s*", raw[end:])
            if not sep:
                break
            start = end + sep.end()
    return {"results": rows}


def source_blocks(value, page):
    """Allow explicit lists of unique text blocks from a single known page."""
    ids = [part.strip() for part in value.split(",")]
    if len(set(ids)) != len(ids) or not all(i in page for i in ids):
        return []
    return ids


def column_quote(ref, slide):
    """A PDF may store a table row by row across columns. Match two lines of one cell."""
    needle = quote_form(ref.quote, unwrap=True)[0].strip()
    if not needle or not ref.blockId:
        return None
    blocks = slide["textBlocks"]
    matches = []
    for i, first in enumerate(blocks):
        left = first["text"].strip()
        if not left:
            continue
        for second in blocks[i + 1 :]:
            if not neighboring_blocks(first, second):
                continue
            x, _y, x1, bottom = first["bbox"]
            sx, sy, sx1, _ = second["bbox"]
            if sy < bottom:
                continue
            # A skipped block in the same column would change the quote.
            if any(
                bottom <= b["bbox"][1] < sy
                and b["bbox"][0] < min(x1, sx1)
                and b["bbox"][2] > max(x, sx)
                for b in blocks
            ):
                continue
            text = left + " " + second["text"].strip()
            for a, b in quote_spans(needle, text, unwrap=True):
                if a < len(left) and b > len(left) + 1:
                    matches.append(
                        [(first, left[a:]), (second, text[len(left) + 1 : b])]
                    )
    if len(matches) != 1 or ref.blockId not in {b["id"] for b, _ in matches[0]}:
        return None
    return [
        Evidence(source="text", slideNumber=ref.slideNumber, blockId=b["id"], quote=q)
        for b, q in matches[0]
    ]


def split_columns(refs, snapshot):
    pages = {s["number"]: s for s in snapshot["slides"]}
    result = []
    for ref in refs:
        slide = pages.get(ref.slideNumber)
        if ref.source == "text" and slide:
            parts = column_quote(ref, slide)
            if parts:
                result.extend(parts)
                continue
        result.append(ref)
    return result
