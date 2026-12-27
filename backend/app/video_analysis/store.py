"""Persisted job store for defense video analysis runs."""

from __future__ import annotations

import asyncio
import copy
import json
import os
from pathlib import Path
from typing import Any

from ..config import VIDEO_ANALYSIS_JOBS_FILE
from ..util import now_iso

ACTIVE_STATUSES = {"queued", "running", "cancelling"}
_lock = asyncio.Lock()


def _read() -> list[dict[str, Any]]:
    try:
        value = json.loads(VIDEO_ANALYSIS_JOBS_FILE.read_text("utf-8"))
        if not isinstance(value, list):
            raise ValueError("Invalid video jobs schema")
        return value
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        raise RuntimeError("Video analysis job history is unreadable or corrupted.") from exc


def _write(jobs: list[dict[str, Any]]) -> None:
    VIDEO_ANALYSIS_JOBS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = VIDEO_ANALYSIS_JOBS_FILE.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as stream:
        json.dump(jobs, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, VIDEO_ANALYSIS_JOBS_FILE)


def public_job(job: dict[str, Any] | None) -> dict[str, Any] | None:
    if not job:
        return None
    hidden = {"filePath", "resultPath", "markdownPath"}
    data = copy.deepcopy({k: v for k, v in job.items() if k not in hidden})
    data["resultAvailable"] = bool(job.get("resultPath") and Path(job["resultPath"]).is_file())
    data["markdownAvailable"] = bool(job.get("markdownPath") and Path(job["markdownPath"]).is_file())
    return data


async def list_jobs() -> list[dict[str, Any]]:
    async with _lock:
        return [public_job(j) for j in _read()]


async def get_job(job_id: str, *, internal: bool = False) -> dict[str, Any] | None:
    async with _lock:
        job = next((j for j in _read() if j.get("id") == job_id), None)
        return copy.deepcopy(job) if internal else public_job(job)


async def create_job(job: dict[str, Any]) -> dict[str, Any]:
    async with _lock:
        jobs = _read()
        _write([job, *jobs])
    return public_job(job)


async def update_job(
    job_id: str,
    patch: dict[str, Any],
    *,
    expected_statuses: set[str] | None = None,
) -> dict[str, Any] | None:
    async with _lock:
        jobs = _read()
        for idx, job in enumerate(jobs):
            if job.get("id") == job_id:
                if expected_statuses is not None and job.get("status") not in expected_statuses:
                    return None
                jobs[idx] = {**job, **patch, "updatedAt": now_iso()}
                _write(jobs)
                return public_job(jobs[idx])
    return None


async def delete_job(job_id: str) -> dict[str, Any] | None:
    async with _lock:
        jobs = _read()
        removed = next((j for j in jobs if j.get("id") == job_id), None)
        if not removed or removed.get("status") in {"running", "cancelling"}:
            return None
        _write([j for j in jobs if j.get("id") != job_id])
        return removed


async def recover_video_analysis_jobs() -> None:
    async with _lock:
        try:
            jobs = _read()
        except RuntimeError:
            return
        changed = False
        for job in jobs:
            if job.get("status") in {"running", "cancelling"}:
                job.update(
                    status="failed",
                    error="Job interrupted by server restart. Use Retry to run it again.",
                    progressMessage="Interrupted by server restart.",
                    finishedAt=now_iso(),
                )
                changed = True
        if changed:
            _write(jobs)
