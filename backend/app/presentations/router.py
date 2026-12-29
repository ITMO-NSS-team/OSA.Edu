from __future__ import annotations

import asyncio
import json
import shutil
from functools import lru_cache
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response

from ..util import now_iso
from .config import LUNA_MODEL, Settings
from .criteria import PROFILE_ID, load_profile
from .extraction import validate_pdf
from .pipeline import CLAIM_REVISION, PIPELINE_REVISION, RC_REVISION, save_json
from .models import PresentationResult
from .queue import PresentationQueue
from .reporting import report_to_pdf
from .revision_plan import revision_plan
from .plan_pdf import plan_to_pdf

router = APIRouter(prefix='/api/presentations', tags=['presentations'])


@router.get('/schema')
async def result_schema():
    return PresentationResult.model_json_schema()


@lru_cache(maxsize=1)
def get_queue():
    return PresentationQueue(Settings.from_env())


def attempt_dir(queue, job):
    return queue.settings.root / job['id'] / 'attempts' / str(job['attempts'])


def job_view(job, queue):
    output = attempt_dir(queue, job)
    return {key: job[key] for key in ('id', 'originalName', 'size', 'pageCount', 'status', 'createdAt',
        'updatedAt', 'startedAt', 'finishedAt', 'attempts', 'progress', 'progressMessage', 'error',
        'provider', 'model', 'language')} | {'profile': {key: job['criteria'][key] for key in ('id', 'label', 'revision')},
        'candidate': job.get('candidate', False), 'reviewerMode': job.get('reviewerMode'),
        'resultAvailable': bool(job.get('resultPath') and Path(job['resultPath']).is_file()),
        'snapshotAvailable': (output / 'snapshot.json').is_file()}


async def require_job(job_id, queue):
    job = await asyncio.to_thread(queue.store.get, job_id.hex)
    if not job:
        raise HTTPException(404, 'Проверка презентации не найдена.')
    return job


@router.get('/status')
async def status(queue: PresentationQueue = Depends(get_queue)):
    ok, error = queue.settings.readiness()
    try:
        profile = await asyncio.to_thread(load_profile)
    except (ValueError, OSError):
        profile, ok, error = None, False, 'Не удалось прочитать файл критериев presentation_criteria.csv.'
    settings = queue.settings
    default = settings.for_review()
    revision = RC_REVISION if default.candidate else CLAIM_REVISION if default.claim_first else PIPELINE_REVISION
    return {'ok': ok, 'error': error, 'provider': settings.provider, 'model': settings.model,
        'candidateModel': LUNA_MODEL if settings.provider == 'openrouter' else None,
        'candidateOcr': bool(shutil.which('tesseract')),
        'models': settings.available_models(), 'reviewerMode': default.reviewer_mode,
        'legacyReviewerMode': settings.reviewer_mode, 'pipelineRevision': revision,
        'maxFileSizeMb': settings.max_bytes / (1024 * 1024), 'maxPages': settings.max_pages,
        'timeoutSeconds': settings.timeout, 'profiles': [profile] if profile else []}


@router.get('/jobs')
async def jobs(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
               queue: PresentationQueue = Depends(get_queue)):
    return [job_view(job, queue) for job in await asyncio.to_thread(queue.store.list, limit, offset)]


@router.post('/jobs', status_code=201)
async def create_job(file: UploadFile = File(...), profile: str = Form(PROFILE_ID),
                     language: Literal['ru', 'en'] = Form('ru'), model: str | None = Form(None), candidate: bool | None = Form(None),
                     queue: PresentationQueue = Depends(get_queue)):
    folder, persisted = None, False
    try:
        if profile != PROFILE_ID:
            raise HTTPException(422, 'Неизвестный профиль проверки.')
        ready = await status(queue)
        if not ready['ok']:
            raise HTTPException(503, ready['error'])
        try:
            review = queue.settings.for_review(language=language, model=model, candidate=candidate)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if review.model not in {option['id'] for option in ready['models']}:
            raise HTTPException(422, 'Модель недоступна для проверки презентаций у настроенного провайдера.')
        criteria = ready['profiles'][0]
        name = Path((file.filename or '').replace('\\', '/')).name
        if Path(name).suffix.lower() != '.pdf':
            raise HTTPException(422, 'Поддерживаются презентации PDF.')
        identifier = uuid4().hex
        folder = queue.settings.root / identifier
        folder.mkdir(parents=True)
        target = folder / 'input.pdf'
        size = 0
        with target.open('wb') as stream:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > queue.settings.max_bytes:
                    raise HTTPException(413, 'Презентация превышает лимит размера.')
                stream.write(chunk)
        try:
            pages = await asyncio.to_thread(validate_pdf, target, queue.settings.max_pages)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        now = now_iso()
        job = {'id': identifier, 'originalName': name, 'size': size, 'pageCount': pages,
            'filePath': str(target.resolve()), 'criteria': criteria, 'language': language,
            'provider': review.provider, 'model': review.model,
            'candidate': review.candidate, 'reviewerMode': review.reviewer_mode, 'status': 'queued',
            'createdAt': now, 'updatedAt': now, 'startedAt': None, 'finishedAt': None,
            'attempts': 1, 'progress': 0, 'progressMessage': 'Презентация добавлена в очередь.',
            'resultPath': None, 'reportPath': None, 'error': None}
        # Freeze exactly the bytes-derived criteria revision used by this job.
        save_json(folder / 'criteria.json', criteria)
        await asyncio.to_thread(queue.store.create_many, [job])
        persisted = True
        queue.start()
        return job_view(job, queue)
    finally:
        await file.close()
        if folder and not persisted:
            await asyncio.to_thread(shutil.rmtree, folder, True)


@router.get('/jobs/{job_id}')
async def get_job(job_id: UUID, queue: PresentationQueue = Depends(get_queue)):
    return job_view(await require_job(job_id, queue), queue)


@router.post('/jobs/{job_id}/retry')
async def retry(job_id: UUID, queue: PresentationQueue = Depends(get_queue)):
    ready, error = queue.settings.readiness()
    if not ready:
        raise HTTPException(503, error)
    try:
        job = await asyncio.to_thread(queue.store.retry, job_id.hex)
    except KeyError as exc:
        raise HTTPException(404, 'Проверка не найдена.') from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    queue.start()
    return job_view(job, queue)


def artifact(queue, job, filename):
    path = attempt_dir(queue, job) / filename
    if not path.is_file():
        raise HTTPException(409, 'Результат ещё не сформирован.')
    return path


@router.get('/jobs/{job_id}/result')
async def result(job_id: UUID, queue: PresentationQueue = Depends(get_queue), with_plan: bool = False):
    job = await require_job(job_id, queue)
    path = artifact(queue, job, 'result.json')
    def read():
        saved = json.loads(path.read_text(encoding='utf-8'))
        if with_plan and not saved.get('revisionPlan'):
            sidecar = path.with_name('independent_findings.json')
            trace = None
            if sidecar.is_file():
                try:
                    trace = json.loads(sidecar.read_text(encoding='utf-8'))
                except (OSError, ValueError):
                    pass  # An optional diagnostic file must not block opening the review.
            saved['revisionPlan'] = revision_plan(saved, trace=trace)
        return saved

    return await asyncio.to_thread(read)


@router.get('/jobs/{job_id}/report.json')
async def download(job_id: UUID, queue: PresentationQueue = Depends(get_queue)):
    job = await require_job(job_id, queue)
    return FileResponse(artifact(queue, job, 'result.json'), media_type='application/json',
                        filename=f'{Path(job["originalName"]).stem}-presentation.json')


@router.get('/jobs/{job_id}/report.pdf')
async def download_pdf(job_id: UUID, queue: PresentationQueue = Depends(get_queue),
                       view: Literal['full', 'plan'] = 'full'):
    job = await require_job(job_id, queue)
    path = artifact(queue, job, 'result.json')

    def render():
        saved = json.loads(path.read_text(encoding='utf-8'))
        renderer = plan_to_pdf if view == 'plan' else report_to_pdf
        return renderer(job['originalName'], saved)

    try:
        content = await asyncio.to_thread(render)
    except Exception as exc:
        raise HTTPException(500, 'Не удалось сформировать PDF-отчёт.') from exc
    suffix = 'presentation-plan.pdf' if view == 'plan' else 'presentation-report.pdf'
    filename = quote(f'{Path(job["originalName"]).stem}-{suffix}', safe='')
    return Response(content, media_type='application/pdf', headers={
        'Content-Disposition': f'attachment; filename="{suffix}"; filename*=UTF-8\'\'{filename}'})


@router.get('/jobs/{job_id}/snapshot')
async def snapshot(job_id: UUID, queue: PresentationQueue = Depends(get_queue)):
    job = await require_job(job_id, queue)
    return FileResponse(artifact(queue, job, 'snapshot.json'), media_type='application/json')


@router.get('/jobs/{job_id}/slides/{number}/image')
async def slide_image(job_id: UUID, number: int, queue: PresentationQueue = Depends(get_queue)):
    job = await require_job(job_id, queue)
    if not 1 <= number <= job['pageCount']:
        raise HTTPException(404, 'Слайд не найден.')
    return FileResponse(artifact(queue, job, f'slides/{number}.png'), media_type='image/png')
