from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from ..config import DATA_DIR, MAX_FILE_SIZE_MB, env_int
from ..defaults import model_definition

LUNA_MODEL = 'openai/gpt-6-luna'


@dataclass(frozen=True)
class Settings:
    # A different namespace preserves artifacts from the earlier SlideGuard prototype.
    root: Path = DATA_DIR / 'presentation_checks'
    provider: str = 'openrouter'
    model: str = LUNA_MODEL
    concurrency: int = 2
    timeout: int = 3600
    max_bytes: int = 35 * 1024 * 1024
    max_pages: int = 60
    image_size: int = 1600
    max_text_chars: int = 400_000
    reviewer_mode: Literal['full', 'selective'] = 'full'
    local_scientific_checks: bool = False
    independent_findings: bool = False
    claim_first: bool = False
    candidate: bool = False

    def __post_init__(self):
        if self.reviewer_mode not in {'full', 'selective'}:
            raise ValueError('PRESENTATIONS_REVIEWER_MODE must be full or selective.')

    @classmethod
    def from_env(cls):
        provider = os.getenv('PRESENTATIONS_PROVIDER', 'openrouter').strip()
        return cls(
            provider=provider,
            model=os.getenv('PRESENTATIONS_MODEL', '').strip() or (
                'gemini-2.5-flash' if provider == 'gemini' else LUNA_MODEL),
            concurrency=min(8, env_int('PRESENTATIONS_CONCURRENCY', 2)),
            timeout=env_int('PRESENTATIONS_TIMEOUT_SECONDS', 3600),
            max_bytes=env_int('PRESENTATIONS_MAX_FILE_SIZE_MB', MAX_FILE_SIZE_MB) * 1024 * 1024,
            max_pages=min(200, env_int('PRESENTATIONS_MAX_PAGES', 60)),
            image_size=min(2400, env_int('PRESENTATIONS_IMAGE_SIZE', 1600)),
            reviewer_mode=os.getenv('PRESENTATIONS_REVIEWER_MODE', '').strip().lower() or 'full',
            claim_first=os.getenv('PRESENTATIONS_CLAIM_FIRST', '').strip().lower() in {'1', 'true'},
            local_scientific_checks=os.getenv('PRESENTATIONS_LOCAL_SCIENTIFIC_CHECKS', '').strip().lower() in {'1', 'true'},
            independent_findings=os.getenv('PRESENTATIONS_INDEPENDENT_FINDINGS', '').strip().lower() in {'1', 'true'},
        )

    def readiness(self):
        if self.provider not in {'openrouter', 'gemini'}:
            return False, 'Для презентаций выберите провайдер openrouter или gemini с поддержкой изображений.'
        key = (os.getenv('OPENROUTER_API_KEY', '') if self.provider == 'openrouter' else
               os.getenv('GOOGLE_API_KEY', '') or os.getenv('GEMINI_API_KEY', ''))
        return (True, None) if key.strip() else (False, 'Не задан API-ключ выбранного провайдера.')

    def for_review(self, *, language='ru', model=None, candidate: bool | None = None):
        """Resolve the mode once for a new upload or restore the saved choice on retry."""
        selected = model if model is not None else (LUNA_MODEL if candidate else self.model)
        supported = self.provider == 'openrouter' and selected == LUNA_MODEL and language == 'ru'
        if candidate and not supported:
            raise ValueError('RC3 поддерживает русский язык и GPT-6 Luna через OpenRouter.')
        if supported and candidate is not False:
            return replace(self, model=selected, candidate=True, claim_first=True, reviewer_mode='full',
                           local_scientific_checks=False, independent_findings=False)
        return replace(self, model=selected, candidate=False)

    def available_models(self):
        ids = [self.model]
        if self.provider == 'openrouter' and self.model != LUNA_MODEL:
            ids.append(LUNA_MODEL)
        return [{'id': identifier, 'label': (model_definition(identifier) or {}).get('label', identifier)}
                for identifier in ids]
