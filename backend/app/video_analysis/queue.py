"""Background worker queue for defense video analysis jobs."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from ..config import (
    VIDEO_ANALYSIS_RUNS_DIR,
    VIDEO_AUTO_SEGMENT_THRESHOLD_SEC,
    VIDEO_SEGMENT_CHUNK_SEC,
)
from ..util import now_iso
from .pipeline import run_video_analysis
from .store import get_job, list_jobs, update_job

_task: asyncio.Task[None] | None = None
_lock = asyncio.Lock()
_cancelled: set[str] = set()


class _JobCancelled(Exception):
    pass


def start_video_analysis_queue() -> None:
    global _task
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    if _task is None or _task.done():
        _task = loop.create_task(_drain(), name="osa-video-analysis-queue")


async def cancel_video_job(job_id: str) -> dict[str, Any] | None:
    current = await get_job(job_id)
    if not current:
        return None
    if current["status"] == "queued":
        changed = await update_job(
            job_id,
            {
                "status": "cancelled",
                "finishedAt": now_iso(),
                "progressMessage": "Cancelled before start.",
            },
            expected_statuses={"queued"},
        )
        if changed:
            return changed

    _cancelled.add(job_id)
    updated = await update_job(
        job_id,
        {"status": "cancelling", "progressMessage": "Stopping analysis..."},
        expected_statuses={"running", "cancelling"},
    )
    return updated or await get_job(job_id)


async def _drain() -> None:
    async with _lock:
        while True:
            try:
                jobs = await list_jobs()
            except RuntimeError:
                return
            queued = [j for j in jobs if j["status"] == "queued"]
            if not queued:
                return
            oldest = min(queued, key=lambda item: item.get("createdAt", ""))
            await _run_one(oldest["id"])


def _build_summary(result: dict[str, Any]) -> dict[str, Any]:
    if result.get("mode") == "multi_defense":
        report = result.get("report") or {}
        seg = result.get("segmentation") or {}
        defenses = result.get("defenses") or []
        return {
            "isMultiDefense": True,
            "criticality": report.get("overall_criticality"),
            "readinessScore": report.get("readiness_score_0_10"),
            "verdict": report.get("overall_verdict"),
            "durationSec": result.get("total_duration_sec"),
            "segmentationMode": seg.get("mode"),
            "defensesCount": seg.get("defenses_detected", len(defenses)),
            "defensesSucceeded": seg.get("defenses_succeeded", 0),
            "defensesFailed": seg.get("defenses_failed", 0),
            "reportMode": (report.get("meta") or {}).get("mode"),
        }

    report = result.get("report") or {}
    speech = result.get("speech_metrics") or {}
    qa = result.get("qa_metrics") or {}
    slides = result.get("slide_metrics") or {}
    delivery = report.get("delivery_and_qa_summary") or {}
    return {
        "isMultiDefense": False,
        "criticality": report.get("overall_criticality"),
        "readinessScore": report.get("readiness_score_0_10"),
        "verdict": report.get("overall_verdict"),
        "durationSec": result.get("total_duration_sec"),
        "speechWpm": speech.get("speech_rate_wpm"),
        "pausesPerMin": speech.get("pauses_per_min"),
        "pitchStdSt": speech.get("pitch_std_semitones"),
        "qaWpm": qa.get("qa_student_wpm"),
        "uniqueSlides": slides.get("unique_slides"),
        "avgRougeL": slides.get("avg_rougeL_f1"),
        "readingProfile": delivery.get("reading_profile"),
        "reportMode": (report.get("meta") or {}).get("mode"),
    }


async def _run_one(job_id: str) -> None:
    current = await get_job(job_id, internal=True)
    if not current or current["status"] != "queued":
        return

    source = Path(current["filePath"])
    if not source.is_file():
        await update_job(
            job_id,
            {
                "status": "failed",
                "error": "Uploaded media file is missing on disk.",
                "progressMessage": "Source file not found.",
                "finishedAt": now_iso(),
            },
            expected_statuses={"queued"},
        )
        return

    claimed = await update_job(
        job_id,
        {
            "status": "running",
            "startedAt": now_iso(),
            "finishedAt": None,
            "error": None,
            "progress": 5,
            "progressMessage": "Starting video analysis...",
        },
        expected_statuses={"queued"},
    )
    if not claimed:
        return

    loop = asyncio.get_running_loop()
    _cancelled.discard(job_id)

    def progress_cb(pct: int, msg: str) -> None:
        if job_id in _cancelled:
            raise _JobCancelled()
        fut = asyncio.run_coroutine_threadsafe(
            update_job(
                job_id,
                {"progress": max(0, min(99, int(pct))), "progressMessage": msg},
                expected_statuses={"running"},
            ),
            loop,
        )
        try:
            fut.result(timeout=5)
        except Exception:
            pass

    def cancel_check() -> bool:
        return job_id in _cancelled

    run_dir = VIDEO_ANALYSIS_RUNS_DIR / job_id
    run_dir.mkdir(parents=True, exist_ok=True)
    chunk_min = current.get("chunkDurationMin")
    chunk_sec = float(chunk_min) * 60.0 if chunk_min else float(VIDEO_SEGMENT_CHUNK_SEC)

    try:
        result = await asyncio.to_thread(
            run_video_analysis,
            source,
            track=current.get("track", "Research"),
            asr_model=current.get("asrModel", "large-v3-turbo"),
            diarizer=current.get("diarizer", "ecapa"),
            analyze_slides=bool(current.get("analyzeSlides", True)),
            llm_provider=current.get("llmProvider", "auto"),
            segmentation_mode=str(current.get("segmentationMode") or "auto"),
            chunk_duration_sec=chunk_sec,
            auto_segment_threshold_sec=float(VIDEO_AUTO_SEGMENT_THRESHOLD_SEC),
            keep_clips=bool(current.get("keepClips", True)),
            output_dir=run_dir,
            progress_cb=progress_cb,
            cancel_check=cancel_check,
        )
        if job_id in _cancelled:
            raise _JobCancelled()

        result_path = run_dir / "result.json"
        markdown_path = run_dir / "report.md"

        result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        markdown_path.write_text((result.get("report") or {}).get("markdown", ""), encoding="utf-8")

        summary = _build_summary(result)
        done_msg = (
            f"Session analysis completed ({summary.get('defensesSucceeded', 0)}/"
            f"{summary.get('defensesCount', 0)} defenses)."
            if summary.get("isMultiDefense")
            else "Analysis completed. Report is ready for download."
        )

        await update_job(
            job_id,
            {
                "status": "completed",
                "progress": 100,
                "progressMessage": done_msg,
                "finishedAt": now_iso(),
                "resultPath": str(result_path.resolve()),
                "markdownPath": str(markdown_path.resolve()),
                "summary": summary,
                "warnings": result.get("warnings") or [],
            },
            expected_statuses={"running"},
        )
    except (_JobCancelled, InterruptedError):
        await update_job(
            job_id,
            {
                "status": "cancelled",
                "progressMessage": "Cancelled by user.",
                "finishedAt": now_iso(),
            },
            expected_statuses={"running", "cancelling"},
        )
    except Exception as exc:
        await update_job(
            job_id,
            {
                "status": "failed",
                "error": str(exc),
                "progressMessage": "Video analysis failed.",
                "finishedAt": now_iso(),
            },
            expected_statuses={"running", "cancelling"},
        )
    finally:
        _cancelled.discard(job_id)
