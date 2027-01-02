"""FastAPI endpoints for uploading defense videos and downloading analysis reports."""

from __future__ import annotations

import io
import json
import mimetypes
import re
import shutil
import uuid
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response

from ..config import (
    VIDEO_ANALYSIS_RUNS_DIR,
    VIDEO_ANALYSIS_UPLOADS_DIR,
    VIDEO_AUTO_SEGMENT_THRESHOLD_SEC,
    VIDEO_MAX_FILE_SIZE_MB,
    VIDEO_SEGMENT_CHUNK_SEC,
)
from ..util import now_iso
from .pipeline import (
    ALLOWED_DIARIZERS,
    ALLOWED_EXTENSIONS,
    ALLOWED_PROVIDERS,
    ALLOWED_SEGMENTATION_MODES,
    ALLOWED_TRACKS,
    check_environment,
)
from .queue import cancel_video_job, start_video_analysis_queue
from .store import ACTIVE_STATUSES, create_job, delete_job, get_job, list_jobs, update_job

router = APIRouter(prefix="/api/video-analysis", tags=["video-analysis"])


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": message})


def _sanitize_name(filename: str) -> str:
    clean = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", Path(filename or "defense.mp4").name)
    return clean[:180] or "defense.mp4"


def _load_job_result(current: dict[str, Any]) -> dict[str, Any] | None:
    result_path = Path(current.get("resultPath") or "")
    if not result_path.is_file():
        return None
    return json.loads(result_path.read_text(encoding="utf-8"))


def _find_defense_item(result: dict[str, Any], defense_index: int) -> dict[str, Any] | None:
    if result.get("mode") != "multi_defense":
        return None
    for item in result.get("defenses") or []:
        if int(item.get("index", -1)) == defense_index:
            return item
    return None


@router.get("/status")
async def status():
    env = check_environment()
    return {
        **env,
        "maxFileSizeMb": VIDEO_MAX_FILE_SIZE_MB,
        "autoSegmentThresholdSec": VIDEO_AUTO_SEGMENT_THRESHOLD_SEC,
        "defaultChunkDurationMin": max(1, round(VIDEO_SEGMENT_CHUNK_SEC / 60)),
        "allowedExtensions": sorted(ALLOWED_EXTENSIONS),
    }


@router.get("/jobs")
async def jobs():
    try:
        return await list_jobs()
    except RuntimeError as exc:
        return _error(503, str(exc))


@router.get("/jobs/{job_id}")
async def job(job_id: str):
    item = await get_job(job_id)
    return item if item else _error(404, "Video analysis job not found.")


@router.post("/jobs")
async def create_video_job(
    file: UploadFile = File(...),
    track: str = Form("Research"),
    asrModel: str = Form("large-v3-turbo"),
    diarizer: str = Form("ecapa"),
    analyzeSlides: bool = Form(True),
    llmProvider: str = Form("auto"),
    segmentationMode: str = Form("auto"),
    chunkDurationMin: int = Form(10),
    keepClips: bool = Form(True),
):
    original_name = _sanitize_name(file.filename or "defense.mp4")
    suffix = Path(original_name).suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        await file.close()
        allowed = ", ".join(sorted(ALLOWED_EXTENSIONS))
        return _error(400, f"Unsupported media format. Allowed: {allowed}")

    if track not in ALLOWED_TRACKS:
        await file.close()
        return _error(400, f"Unknown track. Choose one of: {', '.join(ALLOWED_TRACKS)}")
    if diarizer not in ALLOWED_DIARIZERS:
        await file.close()
        return _error(400, f"Unknown diarizer. Choose one of: {', '.join(ALLOWED_DIARIZERS)}")
    if llmProvider not in ALLOWED_PROVIDERS:
        await file.close()
        return _error(400, f"Unknown report provider: {llmProvider}")
    seg_mode = (segmentationMode or "auto").strip().lower()
    if seg_mode not in ALLOWED_SEGMENTATION_MODES:
        await file.close()
        return _error(
            400,
            f"Unknown segmentation mode. Choose one of: {', '.join(ALLOWED_SEGMENTATION_MODES)}",
        )
    safe_chunk_min = max(2, min(30, int(chunkDurationMin or 10)))

    job_id = str(uuid.uuid4())
    VIDEO_ANALYSIS_UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    target = VIDEO_ANALYSIS_UPLOADS_DIR / f"{job_id}{suffix}"
    max_bytes = VIDEO_MAX_FILE_SIZE_MB * 1024 * 1024
    size = 0
    saved = False

    try:
        with target.open("wb") as out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    return _error(413, f"File exceeds the {VIDEO_MAX_FILE_SIZE_MB} MB limit.")
                out.write(chunk)
        if size == 0:
            return _error(400, "Uploaded file is empty.")

        now = now_iso()
        record = {
            "id": job_id,
            "originalName": original_name,
            "filePath": str(target.resolve()),
            "size": size,
            "track": track,
            "asrModel": asrModel.strip() or "large-v3-turbo",
            "diarizer": diarizer,
            "analyzeSlides": bool(analyzeSlides),
            "llmProvider": llmProvider,
            "segmentationMode": seg_mode,
            "chunkDurationMin": safe_chunk_min,
            "keepClips": bool(keepClips),
            "createdAt": now,
            "updatedAt": now,
            "startedAt": None,
            "finishedAt": None,
            "status": "queued",
            "progress": 0,
            "progressMessage": "Video uploaded. Waiting in queue...",
            "summary": None,
            "warnings": [],
            "error": None,
        }
        created = await create_job(record)
        saved = True
        start_video_analysis_queue()
        return JSONResponse(status_code=201, content=created)
    except RuntimeError as exc:
        return _error(503, str(exc))
    except Exception as exc:
        return _error(500, f"Failed to save uploaded video: {exc}")
    finally:
        await file.close()
        if not saved:
            target.unlink(missing_ok=True)


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: str):
    item = await cancel_video_job(job_id)
    return item if item else _error(404, "Video analysis job not found.")


@router.post("/jobs/{job_id}/retry")
async def retry_job(job_id: str):
    current = await get_job(job_id, internal=True)
    if not current:
        return _error(404, "Video analysis job not found.")
    if current["status"] in ACTIVE_STATUSES:
        return _error(409, "Job is already running.")
    if not Path(current["filePath"]).is_file():
        return _error(409, "Original media file is no longer available. Upload it again.")

    updated = await update_job(
        job_id,
        {
            "status": "queued",
            "progress": 0,
            "progressMessage": "Queued for retry...",
            "error": None,
            "finishedAt": None,
        },
        expected_statuses={"failed", "cancelled", "completed"},
    )
    if not updated:
        return _error(409, "Job state changed before retry.")
    start_video_analysis_queue()
    return updated


@router.delete("/jobs/{job_id}")
async def remove_job(job_id: str):
    current = await get_job(job_id)
    if not current:
        return _error(404, "Video analysis job not found.")
    if current["status"] in {"running", "cancelling"}:
        return _error(409, "Stop the running job before deleting it.")

    removed = await delete_job(job_id)
    if not removed:
        return _error(409, "Job state changed; delete aborted.")

    if removed.get("filePath"):
        Path(removed["filePath"]).unlink(missing_ok=True)
    run_dir = VIDEO_ANALYSIS_RUNS_DIR / job_id
    shutil.rmtree(run_dir, ignore_errors=True)
    return Response(status_code=204)


@router.get("/jobs/{job_id}/result")
async def get_result(job_id: str):
    current = await get_job(job_id, internal=True)
    if not current:
        return _error(404, "Video analysis job not found.")
    result = _load_job_result(current)
    if result is None:
        return _error(404, "Result is not ready yet.")
    return JSONResponse(result)


@router.get("/jobs/{job_id}/report.json")
async def download_report_json(job_id: str):
    current = await get_job(job_id, internal=True)
    if not current:
        return _error(404, "Video analysis job not found.")
    result_path = Path(current.get("resultPath") or "")
    if not result_path.is_file():
        return _error(404, "JSON report is not ready yet.")
    stem = Path(current["originalName"]).stem
    filename = quote(f"{stem}-video-analysis.json")
    return FileResponse(
        result_path,
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


@router.get("/jobs/{job_id}/report.md")
async def download_report_markdown(job_id: str):
    current = await get_job(job_id, internal=True)
    if not current:
        return _error(404, "Video analysis job not found.")
    md_path = Path(current.get("markdownPath") or "")
    if not md_path.is_file():
        return _error(404, "Markdown report is not ready yet.")
    stem = Path(current["originalName"]).stem
    filename = quote(f"{stem}-video-report.md")
    return FileResponse(
        md_path,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


@router.get("/jobs/{job_id}/reports.zip")
async def download_session_reports_zip(job_id: str):
    """Packages session summary and all individual speaker reports (.md + .json) as a ZIP."""
    current = await get_job(job_id, internal=True)
    if not current:
        return _error(404, "Video analysis job not found.")
    result = _load_job_result(current)
    if result is None:
        return _error(404, "Session result is not ready yet.")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        session_md = (result.get("report") or {}).get("markdown", "")
        if session_md:
            zf.writestr("00_session_summary.md", session_md.encode("utf-8"))
        zf.writestr("00_session_result.json", json.dumps(result, ensure_ascii=False, indent=2).encode("utf-8"))

        for item in result.get("defenses") or []:
            did = str(item.get("defense_id") or f"defense_{item.get('index', 0):02d}")
            sub_res = item.get("result")
            if not isinstance(sub_res, dict):
                continue
            sub_md = (sub_res.get("report") or {}).get("markdown", "")
            if sub_md:
                zf.writestr(f"reports/{did}-report.md", sub_md.encode("utf-8"))
            zf.writestr(
                f"reports/{did}-analysis.json",
                json.dumps(sub_res, ensure_ascii=False, indent=2).encode("utf-8"),
            )

    stem = Path(current["originalName"]).stem
    filename = quote(f"{stem}-all-reports.zip")
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


@router.get("/jobs/{job_id}/defenses/{defense_index}/report.md")
async def download_defense_markdown(job_id: str, defense_index: int):
    current = await get_job(job_id, internal=True)
    if not current:
        return _error(404, "Video analysis job not found.")
    result = _load_job_result(current)
    if result is None:
        return _error(404, "Result is not ready yet.")
    item = _find_defense_item(result, defense_index)
    if not item or not isinstance(item.get("result"), dict):
        return _error(404, "Defense report not found.")
    md = (item["result"].get("report") or {}).get("markdown", "")
    did = str(item.get("defense_id") or f"defense_{defense_index:02d}")
    filename = quote(f"{did}-report.md")
    return Response(
        content=md.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


@router.get("/jobs/{job_id}/defenses/{defense_index}/report.json")
async def download_defense_json(job_id: str, defense_index: int):
    current = await get_job(job_id, internal=True)
    if not current:
        return _error(404, "Video analysis job not found.")
    result = _load_job_result(current)
    if result is None:
        return _error(404, "Result is not ready yet.")
    item = _find_defense_item(result, defense_index)
    if not item or not isinstance(item.get("result"), dict):
        return _error(404, "Defense result not found.")
    did = str(item.get("defense_id") or f"defense_{defense_index:02d}")
    filename = quote(f"{did}-analysis.json")
    return Response(
        content=json.dumps(item["result"], ensure_ascii=False, indent=2).encode("utf-8"),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


@router.get("/jobs/{job_id}/defenses/{defense_index}/clip")
async def download_defense_clip(job_id: str, defense_index: int):
    current = await get_job(job_id, internal=True)
    if not current:
        return _error(404, "Video analysis job not found.")
    result = _load_job_result(current)
    if result is None:
        return _error(404, "Result is not ready yet.")
    item = _find_defense_item(result, defense_index)
    clip_name = item.get("clip_filename") if item else None
    if not clip_name:
        return _error(404, "Cut clip is not available for this defense.")

    clips_root = (VIDEO_ANALYSIS_RUNS_DIR / job_id / "clips").resolve()
    clip_path = (clips_root / Path(str(clip_name)).name).resolve()
    if clips_root not in clip_path.parents or not clip_path.is_file():
        return _error(404, "Cut clip file not found on disk.")

    media_type, _ = mimetypes.guess_type(str(clip_path))
    filename = quote(clip_path.name)
    return FileResponse(
        clip_path,
        media_type=media_type or "application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )
