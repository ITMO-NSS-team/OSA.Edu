"""End-to-end video defense analysis pipeline (auto-segmentation + slides + audio + ROUGE + report)."""

from __future__ import annotations

import argparse
import gc
import importlib.util
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .audio_pipeline import (
    AudioPipelineConfig,
    align_transcript_with_slides,
    analyze_defense_audio,
    evaluate_criteria_signals,
)
from .report import generate_structured_report, render_report_markdown
from .segmenter import (
    SEGMENTATION_MODES,
    CancelCheck,
    SegmentationConfig,
    cut_defense_clip,
    extract_speaker_name_from_slide_ocr,
    format_hms,
    get_media_duration_sec,
    sanitize_speaker_slug,
    segment_long_recording,
)
from .slide_extractor import analyze_video_slides, compute_slides_summary, is_video_file

ProgressCallback = Callable[[int, str], None]

ALLOWED_TRACKS = ("Research", "Industry", "Startup", "Education")
ALLOWED_DIARIZERS = ("ecapa", "pyannote")
ALLOWED_PROVIDERS = ("auto", "offline", "openrouter", "gemini", "openai", "groq", "openai_compatible")
ALLOWED_SEGMENTATION_MODES = SEGMENTATION_MODES
ALLOWED_EXTENSIONS = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4a", ".wav", ".mp3"}


def _has_module(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def check_environment() -> Dict[str, Any]:
    """Reports which external binaries and Python ML packages are available."""
    ffmpeg_ok = shutil.which("ffmpeg") is not None
    ffprobe_ok = shutil.which("ffprobe") is not None
    tesseract_ok = shutil.which("tesseract") is not None

    faster_whisper_ok = _has_module("faster_whisper")
    tinyasr_ok = _has_module("tinyasr")
    audio_deps = {
        "silero_vad": _has_module("silero_vad"),
        "speechbrain": _has_module("speechbrain"),
        "librosa": _has_module("librosa"),
        "soundfile": _has_module("soundfile"),
        "torch": _has_module("torch"),
    }
    slide_deps = {
        "cv2": _has_module("cv2"),
        "skimage": _has_module("skimage"),
        "pytesseract": _has_module("pytesseract"),
    }

    device = "cpu"
    if audio_deps["torch"]:
        try:
            import torch

            if torch.cuda.is_available():
                device = "cuda"
        except Exception:
            device = "cpu"

    missing_audio = [name for name, ok in audio_deps.items() if not ok]
    if not faster_whisper_ok and not tinyasr_ok:
        missing_audio.insert(0, "faster_whisper (or tinyasr)")
    if not ffmpeg_ok:
        missing_audio.insert(0, "ffmpeg")

    missing_slides = [name for name, ok in slide_deps.items() if not ok]
    if not tesseract_ok:
        missing_slides.append("tesseract")

    audio_ready = len(missing_audio) == 0
    slides_ready = ffmpeg_ok and slide_deps["cv2"] and slide_deps["skimage"]
    ocr_ready = slides_ready and slide_deps["pytesseract"] and tesseract_ok

    llm_configured = any(
        (os.getenv(k) or "").strip()
        for k in ("OPENROUTER_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "GROQ_API_KEY")
    )

    return {
        "ok": audio_ready,
        "ffmpeg": ffmpeg_ok,
        "ffprobe": ffprobe_ok,
        "tesseract": tesseract_ok,
        "device": device,
        "audioReady": audio_ready,
        "fasterWhisperReady": faster_whisper_ok,
        "tinyasrReady": tinyasr_ok,
        "slidesReady": slides_ready,
        "ocrReady": ocr_ready,
        "llmConfigured": llm_configured,
        "missingAudioDeps": missing_audio,
        "missingSlideDeps": missing_slides,
        "tracks": list(ALLOWED_TRACKS),
        "segmentationModes": list(ALLOWED_SEGMENTATION_MODES),
    }


def _run_single_defense_analysis(
    media_str: str,
    *,
    track: str = "Research",
    asr_model: str = "large-v3-turbo",
    diarizer: str = "ecapa",
    analyze_slides: bool = True,
    llm_provider: str = "auto",
    llm_model: Optional[str] = None,
    qa_start_sec: Optional[float] = None,
    defense_id: Optional[str] = None,
    speaker_name: Optional[str] = None,
    progress_cb: Optional[ProgressCallback] = None,
) -> Dict[str, Any]:
    """Runs slide extraction, audio analysis, ROUGE alignment, and report generation for one defense."""
    warnings: List[str] = []

    def notify(pct: int, msg: str) -> None:
        if progress_cb:
            progress_cb(pct, msg)

    slides_data: Optional[Dict[str, Any]] = None
    slide_terms: Optional[List[str]] = None
    slides_timeline: Optional[List[Dict[str, Any]]] = None
    ocr_speaker_name: Optional[str] = None

    if analyze_slides and is_video_file(media_str):
        env = check_environment()
        if env["slidesReady"]:
            try:
                slides_data = analyze_video_slides(
                    media_str,
                    run_ocr=env["ocrReady"],
                    progress_cb=progress_cb,
                )
                slides_timeline = slides_data["slides_timeline"]
                slide_terms = slides_data["slide_terms"]
                warnings.extend(slides_data.get("warnings") or [])
                if not speaker_name:
                    ocr_speaker_name = extract_speaker_name_from_slide_ocr(slides_data.get("slides_ocr") or {})
            except Exception as exc:
                warnings.append(f"Slide extraction failed; continuing with audio only: {exc}")
        else:
            warnings.append(
                "Slide extraction dependencies not installed (missing: "
                + ", ".join(env["missingSlideDeps"])
                + "); running audio-only analysis."
            )

    cfg = AudioPipelineConfig(asr_model=asr_model, diarizer=diarizer)
    audio_result = analyze_defense_audio(
        media_str,
        qa_start_sec=qa_start_sec,
        config=cfg,
        slide_terms=slide_terms,
        slides_timeline=slides_timeline,
        progress_cb=progress_cb,
    )

    resolved_speaker = speaker_name or ocr_speaker_name
    if defense_id:
        audio_result["defense_id"] = defense_id
    if resolved_speaker:
        audio_result["speaker_name"] = resolved_speaker

    slides_summary: List[Dict[str, Any]] = []
    slide_metrics: Optional[Dict[str, Any]] = None
    if slides_data and slides_timeline is not None:
        notify(84, "Aligning transcript with slides and computing ROUGE metrics...")
        unified = audio_result.get("unified_timeline") or align_transcript_with_slides(
            audio_result, slides_timeline
        )
        audio_result["unified_timeline"] = unified
        slides_summary, slide_metrics = compute_slides_summary(
            slides_timeline=slides_timeline,
            slides_ocr=slides_data["slides_ocr"],
            unified_timeline=unified,
            qa_start_sec=float(audio_result["qa_start_sec"]),
            black_screen_sec=float(slides_data["black_screen_sec"]),
            thresholds=cfg.thresholds,
        )
        audio_result["slides_timeline"] = slides_timeline
        audio_result["slides_summary"] = slides_summary
        audio_result["slide_metrics"] = slide_metrics
        audio_result["criteria_signals"] = evaluate_criteria_signals(
            audio_quality=audio_result["audio_quality"],
            speech_metrics=audio_result["speech_metrics"],
            qa_metrics=audio_result["qa_metrics"],
            thresholds=cfg.thresholds,
            slide_metrics=slide_metrics,
        )

    notify(92, "Generating structured feedback report...")
    report = generate_structured_report(
        defense_json=audio_result,
        track=track,
        provider=llm_provider,
        model=llm_model,
    )

    output: Dict[str, Any] = {
        **audio_result,
        "track": track,
        "warnings": warnings,
        "report": report,
    }
    notify(100, "Video analysis completed.")
    return output


def _build_defense_summary(result: Dict[str, Any]) -> Dict[str, Any]:
    report = result.get("report") or {}
    speech = result.get("speech_metrics") or {}
    qa = result.get("qa_metrics") or {}
    slides = result.get("slide_metrics") or {}
    delivery = report.get("delivery_and_qa_summary") or {}
    return {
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


def render_session_markdown(session: Dict[str, Any]) -> str:
    """Renders a consolidated Markdown report for a multi-defense recording."""
    seg = session.get("segmentation") or {}
    defenses = session.get("defenses") or []
    lines = [
        f"# Session Defense Analysis Report: `{session.get('source_file', 'session')}`",
        (
            f"Track: **{session.get('track', 'Research')}** | "
            f"Duration: **{format_hms(float(session.get('total_duration_sec') or 0.0))}** | "
            f"Defenses: **{seg.get('defenses_succeeded', 0)}/{seg.get('defenses_detected', len(defenses))}** | "
            f"Segmentation: `{seg.get('mode', 'auto')}`"
        ),
        "",
        "## Summary by Speaker",
        "| # | Speaker | Timecode | Duration | Readiness | Status | Speech WPM | ROUGE-L | Verdict |",
        "|---:|---|---|---|---:|---|---:|---:|---|",
    ]

    for item in defenses:
        idx = item.get("index")
        speaker = item.get("speaker_name") or item.get("defense_id") or f"Speaker {idx}"
        tc = f"{item.get('start_hms', format_hms(item.get('start_sec', 0)))}-{item.get('end_hms', format_hms(item.get('end_sec', 0)))}"
        dur = format_hms(float(item.get("duration_sec") or 0.0))
        if item.get("status") != "completed":
            err = str(item.get("error") or "Failed").replace("|", "/")[:100]
            lines.append(f"| {idx} | {speaker} | {tc} | {dur} | n/a | FAILED | n/a | n/a | {err} |")
            continue
        summ = item.get("summary") or {}
        score = f"{summ.get('readinessScore')}/10" if summ.get("readinessScore") is not None else "n/a"
        crit = str(summ.get("criticality") or "n/a").upper()
        wpm = summ.get("speechWpm") if summ.get("speechWpm") is not None else "n/a"
        rl = summ.get("avgRougeL") if summ.get("avgRougeL") is not None else "n/a"
        verdict = str(summ.get("verdict") or "").replace("|", "/").replace("\n", " ")[:120]
        lines.append(f"| {idx} | {speaker} | {tc} | {dur} | {score} | {crit} | {wpm} | {rl} | {verdict} |")

    lines += ["", "---", "", "## Individual Defense Reports"]
    for item in defenses:
        speaker = item.get("speaker_name") or item.get("defense_id")
        tc = f"{item.get('start_hms', '')}-{item.get('end_hms', '')}"
        lines.append("")
        lines.append(f"## {item.get('index')}. {speaker} ({tc})")
        if item.get("topic"):
            lines.append(f"**Topic:** {item['topic']}")
        if item.get("status") != "completed":
            lines.append(f"**Status:** Failed — {item.get('error', 'unknown error')}")
            continue
        res = item.get("result") or {}
        md = (res.get("report") or {}).get("markdown") or ""
        if md:
            lines.append("")
            lines.append(md.strip())

    return "\n".join(lines).strip() + "\n"


def run_session_video_analysis(
    media_path: str | Path,
    *,
    track: str = "Research",
    asr_model: str = "large-v3-turbo",
    diarizer: str = "ecapa",
    analyze_slides: bool = True,
    llm_provider: str = "auto",
    llm_model: Optional[str] = None,
    chunk_duration_sec: float = 600.0,
    keep_clips: bool = True,
    output_dir: Optional[str | Path] = None,
    progress_cb: Optional[ProgressCallback] = None,
    cancel_check: Optional[CancelCheck] = None,
) -> Dict[str, Any]:
    """Segments a long recording into per-speaker clips and analyzes each defense sequentially."""
    media_str = str(media_path)
    if not os.path.isfile(media_str):
        raise FileNotFoundError(f"Input file not found: {media_str}")

    def notify(pct: int, msg: str) -> None:
        if progress_cb:
            progress_cb(pct, msg)

    seg_cfg = SegmentationConfig(
        chunk_duration_sec=max(60.0, float(chunk_duration_sec)),
        asr_model=asr_model,
    )
    notify(5, "Starting auto-segmentation (chunked ASR + boundary detection)...")
    plan = segment_long_recording(
        media_str,
        llm_provider=llm_provider,
        llm_model=llm_model,
        config=seg_cfg,
        progress_cb=progress_cb,
        cancel_check=cancel_check,
    )

    warnings: List[str] = list(plan.get("warnings") or [])
    planned_defenses: List[Dict[str, Any]] = list(plan.get("defenses") or [])
    total_duration = float(plan.get("total_duration_sec") or 0.0)

    out_root = Path(output_dir) if output_dir else None
    ephemeral_tmp: Optional[str] = None
    if out_root is not None:
        clips_dir = out_root / "clips"
        defenses_dir = out_root / "defenses"
        clips_dir.mkdir(parents=True, exist_ok=True)
        defenses_dir.mkdir(parents=True, exist_ok=True)
    else:
        ephemeral_tmp = tempfile.mkdtemp(prefix="osa_session_clips_")
        clips_dir = Path(ephemeral_tmp)
        defenses_dir = None

    ext = Path(media_str).suffix.lower() or ".mp4"
    analyzed_defenses: List[Dict[str, Any]] = []
    n_def = max(1, len(planned_defenses))
    slot_span = 56.0 / n_def  # Maps per-defense work across 40%..96%

    try:
        for i, seg_item in enumerate(planned_defenses):
            if cancel_check and cancel_check():
                raise InterruptedError("Cancelled during per-defense processing.")

            idx = int(seg_item.get("index", i + 1))
            speaker_name = seg_item.get("speaker_name")
            defense_id = str(seg_item.get("defense_id") or sanitize_speaker_slug(speaker_name, idx))
            start_sec = float(seg_item["start_sec"])
            end_sec = float(seg_item["end_sec"])
            slot_start = 40.0 + i * slot_span
            slot_end = 40.0 + (i + 1) * slot_span
            display_label = speaker_name or defense_id

            def make_sub_progress(
                s0: float = slot_start,
                s1: float = slot_end,
                label: str = display_label,
                cur_idx: int = idx,
                total_cnt: int = len(planned_defenses),
            ) -> ProgressCallback:
                def _cb(sub_pct: int, sub_msg: str) -> None:
                    if cancel_check and cancel_check():
                        raise InterruptedError("Cancelled during defense analysis.")
                    mapped = int(round(s0 + (s1 - s0) * (max(0, min(100, sub_pct)) / 100.0)))
                    notify(mapped, f"[{cur_idx}/{total_cnt} {label}] {sub_msg}")
                return _cb

            clip_path = clips_dir / f"{defense_id}{ext}"
            clip_start = max(0.0, start_sec - seg_cfg.clip_padding_before_sec)
            rel_qa: Optional[float] = None
            if seg_item.get("qa_start_sec") is not None:
                cand_qa = float(seg_item["qa_start_sec"]) - clip_start
                if 45.0 <= cand_qa <= max(60.0, (end_sec - clip_start) - 10.0):
                    rel_qa = round(cand_qa, 2)

            notify(
                int(round(slot_start)),
                f"[{idx}/{len(planned_defenses)} {display_label}] Cutting clip "
                f"({format_hms(start_sec)}-{format_hms(end_sec)})...",
            )

            defense_record: Dict[str, Any] = {
                "index": idx,
                "defense_id": defense_id,
                "speaker_name": speaker_name,
                "topic": seg_item.get("topic"),
                "language": seg_item.get("language"),
                "start_sec": start_sec,
                "end_sec": end_sec,
                "duration_sec": round(end_sec - start_sec, 2),
                "start_hms": format_hms(start_sec),
                "end_hms": format_hms(end_sec),
                "qa_start_sec": seg_item.get("qa_start_sec"),
                "evidence": seg_item.get("evidence", ""),
                "confidence": seg_item.get("confidence"),
                "clip_filename": None,
                "status": "failed",
                "summary": None,
                "result": None,
                "error": None,
            }

            try:
                cut_defense_clip(
                    media_str,
                    clip_path,
                    start_sec,
                    end_sec,
                    padding_before_sec=seg_cfg.clip_padding_before_sec,
                    padding_after_sec=seg_cfg.clip_padding_after_sec,
                    total_duration_sec=total_duration if total_duration > 0 else None,
                )

                single_result = _run_single_defense_analysis(
                    str(clip_path),
                    track=track,
                    asr_model=asr_model,
                    diarizer=diarizer,
                    analyze_slides=analyze_slides,
                    llm_provider=llm_provider,
                    llm_model=llm_model,
                    qa_start_sec=rel_qa,
                    defense_id=defense_id,
                    speaker_name=speaker_name,
                    progress_cb=make_sub_progress(),
                )

                # Enrich speaker name if discovered on Slide 1 OCR when audio didn't mention it
                discovered_speaker = single_result.get("speaker_name")
                if not speaker_name and discovered_speaker:
                    speaker_name = str(discovered_speaker)
                    new_defense_id = sanitize_speaker_slug(speaker_name, idx)
                    if new_defense_id != defense_id:
                        new_clip_path = clips_dir / f"{new_defense_id}{ext}"
                        if clip_path.is_file() and not new_clip_path.exists():
                            clip_path.rename(new_clip_path)
                            clip_path = new_clip_path
                        defense_id = new_defense_id
                        single_result["defense_id"] = defense_id
                        if isinstance(single_result.get("report"), dict):
                            single_result["report"]["defense_id"] = defense_id
                            single_result["report"]["markdown"] = render_report_markdown(single_result["report"])

                single_result["session_start_sec"] = start_sec
                single_result["session_end_sec"] = end_sec

                if defenses_dir is not None:
                    d_dir = defenses_dir / defense_id
                    d_dir.mkdir(parents=True, exist_ok=True)
                    (d_dir / "result.json").write_text(
                        json.dumps(single_result, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    (d_dir / "report.md").write_text(
                        (single_result.get("report") or {}).get("markdown", ""),
                        encoding="utf-8",
                    )

                defense_record.update({
                    "defense_id": defense_id,
                    "speaker_name": speaker_name,
                    "language": single_result.get("language") or defense_record["language"],
                    "clip_filename": clip_path.name if (keep_clips and out_root is not None and clip_path.is_file()) else None,
                    "status": "completed",
                    "summary": _build_defense_summary(single_result),
                    "result": single_result,
                    "error": None,
                })
                for w in single_result.get("warnings") or []:
                    warnings.append(f"[{defense_id}] {w}")
            except InterruptedError:
                raise
            except Exception as exc:
                defense_record["status"] = "failed"
                defense_record["error"] = str(exc)
                warnings.append(f"[{defense_id}] Analysis failed: {exc}")
            finally:
                if (not keep_clips or out_root is None) and clip_path.exists():
                    clip_path.unlink(missing_ok=True)
                gc.collect()

            analyzed_defenses.append(defense_record)
    finally:
        if ephemeral_tmp:
            shutil.rmtree(ephemeral_tmp, ignore_errors=True)

    notify(97, "Building consolidated multi-speaker session report...")
    succeeded = [d for d in analyzed_defenses if d["status"] == "completed"]
    failed = [d for d in analyzed_defenses if d["status"] != "completed"]

    scores = [
        float(d["summary"]["readinessScore"])
        for d in succeeded
        if isinstance(d.get("summary"), dict) and d["summary"].get("readinessScore") is not None
    ]
    avg_score = round(sum(scores) / len(scores), 1) if scores else None

    crits = {
        (d.get("summary") or {}).get("criticality")
        for d in succeeded
    }
    if failed or "critical" in crits:
        overall_crit = "critical"
    elif "warning" in crits:
        overall_crit = "warning"
    else:
        overall_crit = "ok"

    session_output: Dict[str, Any] = {
        "mode": "multi_defense",
        "source_file": os.path.basename(media_str),
        "language": plan.get("detected_language"),
        "total_duration_sec": total_duration,
        "track": track,
        "segmentation": {
            "mode": plan.get("mode"),
            "provider": plan.get("provider"),
            "model": plan.get("model"),
            "chunk_duration_sec": plan.get("chunk_duration_sec"),
            "chunks_processed": plan.get("chunks_processed"),
            "windows_processed": plan.get("windows_processed"),
            "transcript_segments_count": plan.get("transcript_segments_count"),
            "defenses_detected": len(analyzed_defenses),
            "defenses_succeeded": len(succeeded),
            "defenses_failed": len(failed),
            "llm_error": plan.get("llm_error"),
        },
        "defenses": analyzed_defenses,
        "warnings": warnings,
    }

    session_md = render_session_markdown(session_output)
    session_output["report"] = {
        "defense_id": os.path.basename(media_str),
        "track": track,
        "overall_criticality": overall_crit,
        "readiness_score_0_10": avg_score,
        "overall_verdict": (
            f"Processed {len(succeeded)}/{len(analyzed_defenses)} student defense(s) "
            f"from {format_hms(total_duration)} recording"
            + (f" (avg readiness {avg_score}/10)." if avg_score is not None else ".")
        ),
        "meta": {
            "mode": plan.get("mode"),
            "provider": plan.get("provider"),
            "model": plan.get("model"),
        },
        "markdown": session_md,
    }

    notify(100, f"Session analysis completed ({len(succeeded)}/{len(analyzed_defenses)} defenses).")
    return session_output


def run_video_analysis(
    media_path: str | Path,
    *,
    track: str = "Research",
    asr_model: str = "large-v3-turbo",
    diarizer: str = "ecapa",
    analyze_slides: bool = True,
    llm_provider: str = "auto",
    llm_model: Optional[str] = None,
    qa_start_sec: Optional[float] = None,
    segmentation_mode: str = "auto",
    chunk_duration_sec: float = 600.0,
    auto_segment_threshold_sec: float = 1800.0,
    keep_clips: bool = True,
    output_dir: Optional[str | Path] = None,
    defense_id: Optional[str] = None,
    speaker_name: Optional[str] = None,
    progress_cb: Optional[ProgressCallback] = None,
    cancel_check: Optional[CancelCheck] = None,
) -> Dict[str, Any]:
    """Runs either single-defense analysis or multi-defense auto-segmentation + per-speaker analysis."""
    media_str = str(media_path)
    if progress_cb:
        progress_cb(5, "Checking media input...")
    if not os.path.isfile(media_str):
        raise FileNotFoundError(f"Input file not found: {media_str}")

    seg_mode = (segmentation_mode or "auto").strip().lower()
    if seg_mode not in ALLOWED_SEGMENTATION_MODES:
        raise ValueError(f"Unknown segmentation_mode: {segmentation_mode}")

    should_segment = False
    if seg_mode == "multi":
        should_segment = True
    elif seg_mode == "auto":
        try:
            dur = get_media_duration_sec(media_str)
            if dur > float(auto_segment_threshold_sec):
                should_segment = True
        except Exception:
            # Fall back to single defense when duration cannot be probed (e.g. mocked/minimal env)
            should_segment = False

    if should_segment:
        return run_session_video_analysis(
            media_str,
            track=track,
            asr_model=asr_model,
            diarizer=diarizer,
            analyze_slides=analyze_slides,
            llm_provider=llm_provider,
            llm_model=llm_model,
            chunk_duration_sec=chunk_duration_sec,
            keep_clips=keep_clips,
            output_dir=output_dir,
            progress_cb=progress_cb,
            cancel_check=cancel_check,
        )

    return _run_single_defense_analysis(
        media_str,
        track=track,
        asr_model=asr_model,
        diarizer=diarizer,
        analyze_slides=analyze_slides,
        llm_provider=llm_provider,
        llm_model=llm_model,
        qa_start_sec=qa_start_sec,
        defense_id=defense_id,
        speaker_name=speaker_name,
        progress_cb=progress_cb,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run OSA.Edu defense video analysis pipeline")
    parser.add_argument("media_path", help="Path to defense video or audio file")
    parser.add_argument("-o", "--output", default="video_analysis_result.json", help="Output JSON path")
    parser.add_argument("--md", default=None, help="Optional Markdown report path")
    parser.add_argument("--track", choices=ALLOWED_TRACKS, default="Research")
    parser.add_argument("--asr-model", default="large-v3-turbo")
    parser.add_argument("--diarizer", choices=ALLOWED_DIARIZERS, default="ecapa")
    parser.add_argument("--no-slides", action="store_true", help="Skip video slide extraction")
    parser.add_argument("--llm-provider", choices=ALLOWED_PROVIDERS, default="auto")
    parser.add_argument("--llm-model", default=None)
    parser.add_argument("--qa-start", type=float, default=None)
    parser.add_argument(
        "--segment",
        choices=ALLOWED_SEGMENTATION_MODES,
        default="auto",
        help="Auto-segmentation mode: auto (>30 min), multi (always), single (off)",
    )
    parser.add_argument(
        "--chunk-min",
        type=float,
        default=10.0,
        help="Audio chunk length in minutes for multi-speaker segmentation (default: 10)",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Directory to save per-speaker clips and individual reports in multi-defense mode",
    )
    parser.add_argument("--no-keep-clips", action="store_true", help="Delete cut clips after per-speaker analysis")
    args = parser.parse_args()

    out_path = Path(args.output)
    out_dir = Path(args.output_dir) if args.output_dir else (out_path.parent / f"{out_path.stem}_session" if args.segment != "single" else None)

    result = run_video_analysis(
        args.media_path,
        track=args.track,
        asr_model=args.asr_model,
        diarizer=args.diarizer,
        analyze_slides=not args.no_slides,
        llm_provider=args.llm_provider,
        llm_model=args.llm_model,
        qa_start_sec=args.qa_start,
        segmentation_mode=args.segment,
        chunk_duration_sec=max(60.0, args.chunk_min * 60.0),
        keep_clips=not args.no_keep_clips,
        output_dir=out_dir,
        progress_cb=lambda pct, msg: print(f"[{pct:3d}%] {msg}"),
    )

    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path = Path(args.md) if args.md else out_path.with_suffix(".md")
    md_path.write_text(result["report"]["markdown"], encoding="utf-8")
    print(f"Saved {out_path} and {md_path}")


if __name__ == "__main__":
    main()
