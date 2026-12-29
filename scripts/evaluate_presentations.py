#!/usr/bin/env python3
"""Run real presentation-review experiments, preserving every round and source.

Only unchanged slide analysis and structure responses may be reused across
rounds. Criterion decisions, evidence review and summaries always run afresh.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import shutil
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app.llm.client import ask_structured_json
from backend.app.presentations.config import Settings
from backend.app.presentations.criteria import load_profile
from backend.app.presentations.pipeline import PresentationPipeline, save_json
from backend.app.presentations.models import SlideAnalysis, Structure
from backend.app.util import empty_usage, now_iso


class SourceCache:
    def __init__(self, root):
        self.root, self.hits = root, 0

    async def __call__(self, **kwargs):
        stage = kwargs['operation'].replace('presentation_rc1_', 'presentation_', 1)
        cached = stage in {'presentation_slide_analysis', 'presentation_structure'}
        schema = SlideAnalysis if stage == 'presentation_slide_analysis' else Structure
        digest = hashlib.sha256(json.dumps(kwargs, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        path = self.root / f'{digest}.json'
        if cached and path.is_file():
            try:
                value = json.loads(path.read_text())
                schema.model_validate(value)
            except (ValueError, OSError):
                pass
            else:
                self.hits += 1
                return {'value': value, 'usage': empty_usage()}
        response = await ask_structured_json(**kwargs)
        if cached:
            schema.model_validate(response['value'])
            save_json(path, response['value'])
        return response


async def run(args):
    settings = Settings.from_env().for_review(candidate=False if args.legacy else None)
    ok, error = settings.readiness()
    if not ok:
        raise ValueError(error)
    sources = sorted({path.resolve() for source in args.paths
                      for path in (list(source.glob('*.pdf')) if source.is_dir() else [source])})
    if not sources:
        raise ValueError('No PDF files found.')
    output = args.output.resolve()
    if (output / 'manifest.json').exists():
        raise ValueError('Output round already exists; choose a new --output.')
    profile = load_profile()
    cache = SourceCache(args.cache.resolve())
    manifest = {'schemaVersion': 1, 'createdAt': now_iso(), 'provider': settings.provider,
        'model': settings.model, 'candidate': settings.candidate, 'reviewerMode': settings.reviewer_mode,
        'criteria': profile, 'sourceCache': str(cache.root), 'runs': []}
    code = output / 'code'
    code.mkdir(parents=True, exist_ok=True)
    for source in sorted((ROOT / 'backend/app/presentations').glob('*.py')):
        shutil.copy2(source, code / source.name)
    manifest['codeRevision'] = hashlib.sha256(b''.join(path.read_bytes() for path in sorted(code.glob('*.py')))).hexdigest()
    save_json(output / 'manifest.json', manifest)
    slots = asyncio.Semaphore(args.jobs)
    abort = asyncio.Event()
    async def perform(index, source):
        async with slots:
            if abort.is_set():
                return
            identifier = hashlib.sha256(source.read_bytes()).hexdigest()[:16]
            folder = output / identifier
            folder.mkdir(parents=True, exist_ok=True)
            job = {'id': identifier, 'originalName': source.name, 'filePath': str(source),
                   'provider': settings.provider, 'model': settings.model, 'language': 'ru', 'criteria': profile}
            started = time.monotonic()
            row = {'file': str(source), 'id': identifier, 'startedAt': now_iso(), 'status': 'running'}
            manifest['runs'].append(row)
            save_json(output / 'manifest.json', manifest)
            print(json.dumps({'event': 'start', 'index': index, 'total': len(sources), 'file': source.name}, ensure_ascii=False), flush=True)
            last_progress = -10
            async def progress(value, message):
                nonlocal last_progress
                save_json(folder / 'progress.json', {'progress': value, 'message': message, 'at': now_iso()})
                if value != last_progress and (value >= last_progress + 5 or value in {5,15,30,40,70,88,93,100}):
                    print(json.dumps({'event': 'progress', 'file': source.name, 'value': value, 'message': message}, ensure_ascii=False), flush=True)
                    last_progress = value
            try:
                result, path = await asyncio.wait_for(PresentationPipeline(settings, ask=cache).run(job, folder, progress),
                                                      timeout=settings.timeout)
                row.update(status=result['outcome'], result=str(path), score=result['score'],
                           diagnostics=result['diagnostics'], requests=result['usage']['requests'])
            except Exception as exc:
                row.update(status='failed', errorType=type(exc).__name__)
            row.update(finishedAt=now_iso(), seconds=round(time.monotonic()-started, 1))
            manifest['cacheHits'] = cache.hits
            save_json(output / 'manifest.json', manifest)
            print(json.dumps({'event': 'finished', **row}, ensure_ascii=False), flush=True)
            # Authentication/billing problems should not turn into six failed runs.
            if any(item.get('httpStatus') in {401, 402, 403} for item in row.get('diagnostics', [])):
                abort.set()
    await asyncio.gather(*(perform(index, source) for index, source in enumerate(sources, 1)))
    manifest['finishedAt'] = now_iso()
    save_json(output / 'manifest.json', manifest)
    return 0 if all(row['status'] in {'completed', 'partial'} for row in manifest['runs']) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths', nargs='+', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--legacy', action='store_true', help='Use the previous review mode instead of RC3')
    parser.add_argument('--cache', type=Path, default=ROOT / 'data/presentation_evaluations/source-cache')
    parser.add_argument('--jobs', type=int, choices=[1,2], default=1, help='Documents in parallel; model calls share the OSA limiter')
    args = parser.parse_args()
    try:
        return asyncio.run(run(args))
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
