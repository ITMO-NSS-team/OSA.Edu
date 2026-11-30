from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from ..config import DATA_DIR, MAX_FILE_SIZE_MB, env_int


@dataclass(frozen=True)
class Settings:
    # A different namespace preserves artifacts from the earlier SlideGuard prototype.
    root: Path = DATA_DIR / 'presentation_checks'
    provider: str = 'openrouter'
    model: str = 'openai/gpt-6-luna'
    concurrency: int = 2
    timeout: int = 3600
    max_bytes: int = 35 * 1024 * 1024
    max_pages: int = 60
    image_size: int = 1600
    max_text_chars: int = 400_000

    @classmethod
    def from_env(cls):
        provider = os.getenv('PRESENTATIONS_PROVIDER', 'openrouter').strip()
        return cls(
            provider=provider,
            model=os.getenv('PRESENTATIONS_MODEL', '').strip() or (
                'gemini-2.5-flash' if provider == 'gemini' else 'openai/gpt-6-luna'),
            concurrency=min(8, env_int('PRESENTATIONS_CONCURRENCY', 2)),
            timeout=env_int('PRESENTATIONS_TIMEOUT_SECONDS', 3600),
            max_bytes=env_int('PRESENTATIONS_MAX_FILE_SIZE_MB', MAX_FILE_SIZE_MB) * 1024 * 1024,
            max_pages=min(200, env_int('PRESENTATIONS_MAX_PAGES', 60)),
            image_size=min(2400, env_int('PRESENTATIONS_IMAGE_SIZE', 1600)),
        )

    def readiness(self):
        if self.provider not in {'openrouter', 'gemini'}:
            return False, 'Для презентаций выберите провайдер openrouter или gemini с поддержкой изображений.'
        key = (os.getenv('OPENROUTER_API_KEY', '') if self.provider == 'openrouter' else
               os.getenv('GOOGLE_API_KEY', '') or os.getenv('GEMINI_API_KEY', ''))
        return (True, None) if key.strip() else (False, 'Не задан API-ключ выбранного провайдера.')
