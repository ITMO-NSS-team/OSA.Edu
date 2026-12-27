"""End-to-end video defense analysis pipeline (slides + audio + ROUGE + report)."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .audio_pipeline import (
    AudioPipelineConfig,
    align_transcript_with_slides,
    analyze_defense_audio,
    evaluate_criteria_signals,
)
from .report import generate_structured_report
from .slide_extractor import analyze_video_slides, compute_slides_summary, is_video_file

ProgressCallback = Callable[[int, str], None]

ALLOWED_TRACKS = ("Research", "Industry", "Startup", "Education")
ALLOWED_DIARIZERS = ("ecapa", "pyannote")
ALLOWED_PROVIDERS = ("auto", "offline", "openrouter", "gemini", "openai", "groq", "openai_compatible")
ALLOWED_EXTENSIONS = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4a", ".wav", ".mp3"}


def _has_module(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def check_environment() -> Dict[str, Any]:
    """Reports which external binaries and Python ML packages are available."""
    ffmpeg_ok = shutil.which("ffmpeg") is not None
    tesseract_ok = shutil.which("tesseract") is not None

    audio_deps = {
        "faster_whisper": _has_module("faster_whisper"),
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
        "tesseract": tesseract_ok,
        "device": device,
        "audioReady": audio_ready,
        "slidesReady": slides_ready,
        "ocrReady": ocr_ready,
        "llmConfigured": llm_configured,
        "missingAudioDeps": missing_audio,
        "missingSlideDeps": missing_slides,
        "tracks": list(ALLOWED_TRACKS),
    }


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
    progress_cb: Optional[ProgressCallback] = None,
) -> Dict[str, Any]:
    """Runs slide extraction (for video), audio analysis, ROUGE alignment, and report generation."""
    media_str = str(media_path)
    warnings: List[str] = []

    def notify(pct: int, msg: str) -> None:
        if progress_cb:
            progress_cb(pct, msg)

    notify(5, "Checking media input...")
    if not os.path.isfile(media_str):
        raise FileNotFoundError(f"Input file not found: {media_str}")

    slides_data: Optional[Dict[str, Any]] = None
    slide_terms: Optional[List[str]] = None
    slides_timeline: Optional[List[Dict[str, Any]]] = None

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
    args = parser.parse_args()

    result = run_video_analysis(
        args.media_path,
        track=args.track,
        asr_model=args.asr_model,
        diarizer=args.diarizer,
        analyze_slides=not args.no_slides,
        llm_provider=args.llm_provider,
        llm_model=args.llm_model,
        qa_start_sec=args.qa_start,
        progress_cb=lambda pct, msg: print(f"[{pct:3d}%] {msg}"),
    )

    out_path = Path(args.output)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path = Path(args.md) if args.md else out_path.with_suffix(".md")
    md_path.write_text(result["report"]["markdown"], encoding="utf-8")
    print(f"Saved {out_path} and {md_path}")


if __name__ == "__main__":
    main()
