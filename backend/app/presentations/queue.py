from __future__ import annotations

import asyncio
import logging
from dataclasses import replace

from ..util import now_iso
from .config import Settings
from .pipeline import PresentationPipeline
from .store import JobStore

logger = logging.getLogger(__name__)


class PresentationQueue:
    """One job at a time; individual model calls use the shared OSA rate limiter."""

    def __init__(self, settings: Settings, *, pipeline_factory=PresentationPipeline):
        self.settings = settings
        self.store = JobStore(settings.root)
        self.pipeline_factory = pipeline_factory
        self.task = None

    def start(self):
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._loop(), name='osa-native-presentations')

    async def stop(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None

    async def _loop(self):
        while True:
            # Shield the claim so a shutdown cannot leave a committed claim
            # without a corresponding job cancellation update.
            claim = asyncio.create_task(asyncio.to_thread(self.store.claim, 1))
            try:
                job = await asyncio.shield(claim)
            except asyncio.CancelledError:
                job = await claim
                if job:
                    await self._interrupted(job)
                raise
            if job:
                await self._perform(job)
            else:
                await asyncio.sleep(0.5)

    async def _interrupted(self, job):
        await asyncio.to_thread(self.store.update, job['id'], {'status': 'failed',
            'finishedAt': now_iso(), 'error': 'Backend остановлен во время проверки. Доступен повтор.',
            'progressMessage': 'Проверка прервана.'})

    async def _perform(self, job):
        output = self.settings.root / job['id'] / 'attempts' / str(job['attempts'])
        output.mkdir(parents=True, exist_ok=True)
        async def progress(value, message):
            await asyncio.to_thread(self.store.update, job['id'], {'progress': min(99, value), 'progressMessage': message})
        try:
            # Jobs saved before RC3 have no candidate flag and keep the original mode.
            settings = replace(self.settings, provider=job['provider'],
                               reviewer_mode=job.get('reviewerMode') or self.settings.reviewer_mode)
            settings = settings.for_review(language=job['language'], model=job['model'],
                                           candidate=job.get('candidate', False))
            pipeline = self.pipeline_factory(settings)
            result, path = await asyncio.wait_for(pipeline.run(job, output, progress), timeout=self.settings.timeout)
            diagnostic = next((item['message'] for item in result.get('diagnostics', []) if item.get('message')), None)
            await asyncio.to_thread(self.store.update, job['id'], {'status': result['outcome'],
                'progress': 100, 'finishedAt': now_iso(), 'resultPath': str(path.resolve()),
                'error': None if result['outcome'] == 'completed' else diagnostic or 'Часть проверок не подтверждена или не выполнена. Откройте результаты.',
                'progressMessage': 'Проверка завершена.' if result['outcome'] == 'completed' else 'Сохранён частичный результат.'})
        except asyncio.CancelledError:
            await self._interrupted(job)
            raise
        except Exception as exc:
            logger.warning('Presentation job %s failed (%s)', job['id'], type(exc).__name__)
            message = (f'Превышен лимит проверки: {self.settings.timeout} с.' if isinstance(exc, TimeoutError)
                       else f'Не удалось завершить проверку ({type(exc).__name__}). Доступен повтор.')
            await asyncio.to_thread(self.store.update, job['id'], {'status': 'failed', 'error': message,
                'finishedAt': now_iso(), 'progressMessage': 'Проверка завершилась с ошибкой.'})
