"""Video slide extraction (1 FPS + SSIM transitions + Tesseract OCR) and ROUGE alignment."""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .audio_pipeline import DEFAULT_THRESHOLDS, compute_slide_rouge_metrics, tokenize_rouge

ProgressCallback = Callable[[int, str], None]

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".webm", ".avi"}


def is_video_file(path: str | Path) -> bool:
    return Path(path).suffix.lower() in VIDEO_EXTENSIONS


def extract_frames(video_path: str, out_folder: str, fps: int = 1) -> List[str]:
    os.makedirs(out_folder, exist_ok=True)
    cmd = [
        "ffmpeg", "-y",
        "-i", video_path,
        "-vf", f"fps={fps},scale=960:-2",
        "-q:v", "4",
        os.path.join(out_folder, "frame_%05d.jpg"),
        "-loglevel", "error",
    ]
    subprocess.run(cmd, check=True)
    frames = sorted(glob.glob(os.path.join(out_folder, "frame_*.jpg")))
    if not frames:
        raise RuntimeError(f"ffmpeg extracted 0 frames from {video_path}")
    return frames


def crop_slide_area(gray_img: Any) -> Any:
    import cv2

    h, w = gray_img.shape
    # Drop top/bottom toolbars (6%) and right Zoom camera panel (18%)
    y1, y2 = int(h * 0.06), int(h * 0.94)
    x1, x2 = int(w * 0.02), int(w * 0.82)
    cropped = gray_img[y1:y2, x1:x2]
    new_h = max(1, int(320 * cropped.shape[0] / max(1, cropped.shape[1])))
    return cv2.resize(cropped, (320, new_h))


def is_black_screen(img: Any) -> bool:
    import numpy as np

    return float(np.mean(img)) < 12.0 and float(np.std(img)) < 10.0


def clean_ocr_line(line: str) -> str:
    tokens = []
    for tok in line.split():
        tok = tok.strip(".,:;!?()[]{}|/\\~`\"'«»—-_+=*<>")
        if len(tok) >= 2 and re.search(r"[а-яёА-ЯЁa-zA-Z0-9]", tok):
            tokens.append(tok)
    return " ".join(tokens)


def read_slide_text(image_path: str, ocr_lang: str = "rus+eng") -> Dict[str, Any]:
    import cv2
    import pytesseract

    img = cv2.imread(image_path)
    if img is None:
        return {"title": "", "ocr_text": "", "word_count": 0}

    h, w, _ = img.shape
    slide_only = img[int(h * 0.04):int(h * 0.96), int(w * 0.01):int(w * 0.82)]
    gray = cv2.cvtColor(slide_only, cv2.COLOR_BGR2GRAY)
    big = cv2.resize(gray, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)

    try:
        raw_text = pytesseract.image_to_string(big, lang=ocr_lang, config="--psm 6")
    except Exception:
        # Fall back to English if rus traineddata is not installed on host
        raw_text = pytesseract.image_to_string(big, lang="eng", config="--psm 6")

    clean_lines = []
    for line in raw_text.splitlines():
        cleaned = clean_ocr_line(line)
        real_words = re.findall(r"[а-яёА-ЯЁa-zA-Z]{3,}", cleaned)
        if real_words and any(len(word) >= 4 for word in real_words):
            clean_lines.append(cleaned)

    full_text = " ".join(clean_lines)
    words = re.findall(r"[а-яёА-ЯЁa-zA-Z]{3,}", full_text)
    title = clean_lines[0][:100] if clean_lines else ""
    return {
        "title": title,
        "ocr_text": full_text,
        "word_count": len(words),
    }


def extract_slide_terms(slides_ocr: Dict[int, Dict[str, Any]], max_terms: int = 40) -> List[str]:
    counts: Counter[str] = Counter()
    for info in slides_ocr.values():
        text = str(info.get("ocr_text", ""))
        for tok in re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}|[А-ЯЁа-яё]{5,}", text):
            counts[tok] += 1
    return [term for term, _ in counts.most_common(max_terms)]


def find_slides_from_frames(
    frame_paths: List[str],
    change_thr: float = 0.92,
    revisit_thr: float = 0.93,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], float]:
    import cv2
    from skimage.metrics import structural_similarity as ssim

    # Stream frames one by one so RAM stays O(unique_slides) instead of O(total_frames)
    valid_paths: List[str] = []
    raw_segments: List[Tuple[int, int, bool]] = []
    seg_start = 0
    prev_img: Any = None
    prev_black = False
    black_count = 0

    for fp in frame_paths:
        gray = cv2.imread(fp, cv2.IMREAD_GRAYSCALE)
        if gray is None:
            continue
        small = crop_slide_area(gray)
        curr_black = is_black_screen(small)
        idx = len(valid_paths)
        valid_paths.append(fp)
        if curr_black:
            black_count += 1

        if idx == 0:
            prev_img = small
            prev_black = curr_black
            continue

        if curr_black != prev_black:
            raw_segments.append((seg_start, idx, prev_black))
            seg_start = idx
        elif not curr_black:
            score = ssim(prev_img, small, data_range=255)
            if score < change_thr:
                raw_segments.append((seg_start, idx, False))
                seg_start = idx

        prev_img = small
        prev_black = curr_black

    if not valid_paths:
        return [], [], 0.0

    raw_segments.append((seg_start, len(valid_paths), prev_black))
    prev_img = None

    # Merge short transitions (< 3s) into previous segment
    clean_segments = []
    for s0, s1, blk in raw_segments:
        if (s1 - s0) < 3 and clean_segments:
            prev_s0, _, prev_blk = clean_segments[-1]
            clean_segments[-1] = (prev_s0, s1, prev_blk)
        else:
            clean_segments.append((s0, s1, blk))

    unique_slides: List[Dict[str, Any]] = []
    timeline: List[Dict[str, Any]] = []

    for s0, s1, blk in clean_segments:
        if blk:
            timeline.append({
                "slide_number": None,
                "frame_type": "black_screen",
                "start": float(s0),
                "end": float(s1),
                "duration_sec": float(s1 - s0),
                "keyframe_path": None,
            })
            continue

        mid = (s0 + s1) // 2
        mid_fp = valid_paths[mid]
        mid_gray = cv2.imread(mid_fp, cv2.IMREAD_GRAYSCALE)
        if mid_gray is None:
            continue
        mid_img = crop_slide_area(mid_gray)

        found_num = None
        found_fp = None
        best_sim = 0.0
        for us in unique_slides:
            sim = ssim(mid_img, us["img"], data_range=255)
            if sim >= revisit_thr and sim > best_sim:
                best_sim = sim
                found_num = us["slide_number"]
                found_fp = us["keyframe_path"]

        if found_num is None:
            found_num = len(unique_slides) + 1
            found_fp = mid_fp
            unique_slides.append({
                "slide_number": found_num,
                "img": mid_img,
                "keyframe_path": found_fp,
            })

        if timeline and timeline[-1]["slide_number"] == found_num:
            timeline[-1]["end"] = float(s1)
            timeline[-1]["duration_sec"] = round(timeline[-1]["end"] - timeline[-1]["start"], 1)
        else:
            timeline.append({
                "slide_number": found_num,
                "frame_type": "slide",
                "start": float(s0),
                "end": float(s1),
                "duration_sec": float(s1 - s0),
                "keyframe_path": found_fp,
            })

    black_sec = float(black_count)
    return timeline, unique_slides, black_sec


def analyze_video_slides(
    video_path: str,
    change_thr: float = 0.92,
    revisit_thr: float = 0.93,
    run_ocr: bool = True,
    progress_cb: Optional[ProgressCallback] = None,
) -> Dict[str, Any]:
    """Extracts slide timeline and OCR text from a defense video."""
    tmp_dir = tempfile.mkdtemp(prefix="osa_slides_")
    warnings: List[str] = []
    try:
        if progress_cb:
            progress_cb(10, "Extracting 1 FPS video frames for slide detection...")
        frame_paths = extract_frames(video_path, tmp_dir, fps=1)

        if progress_cb:
            progress_cb(16, "Detecting slide transitions and revisits (SSIM)...")
        timeline, unique_slides, black_sec = find_slides_from_frames(
            frame_paths, change_thr=change_thr, revisit_thr=revisit_thr
        )

        slides_ocr: Dict[int, Dict[str, Any]] = {}
        ocr_available = run_ocr
        if run_ocr:
            if shutil.which("tesseract") is None:
                ocr_available = False
                warnings.append("tesseract binary not found; skipped slide OCR.")
            else:
                try:
                    import pytesseract  # noqa: F401
                except ImportError:
                    ocr_available = False
                    warnings.append("pytesseract package not installed; skipped slide OCR.")

        if ocr_available and unique_slides:
            if progress_cb:
                progress_cb(20, f"Running OCR on {len(unique_slides)} unique slides...")
            for us in unique_slides:
                snum = int(us["slide_number"])
                try:
                    slides_ocr[snum] = read_slide_text(us["keyframe_path"])
                except Exception as exc:
                    slides_ocr[snum] = {"title": "", "ocr_text": "", "word_count": 0}
                    warnings.append(f"OCR failed on slide {snum}: {exc}")
        else:
            for us in unique_slides:
                slides_ocr[int(us["slide_number"])] = {"title": "", "ocr_text": "", "word_count": 0}

        # Attach slide titles/descriptions and drop ephemeral temp paths
        clean_timeline = []
        for seg in timeline:
            snum = seg.get("slide_number")
            info = slides_ocr.get(snum, {}) if snum is not None else {}
            clean_timeline.append({
                "slide_number": snum,
                "frame_type": seg["frame_type"],
                "start": seg["start"],
                "end": seg["end"],
                "duration_sec": seg["duration_sec"],
                "slide_description": info.get("title") or info.get("ocr_text", "")[:120],
            })

        slide_terms = extract_slide_terms(slides_ocr)
        return {
            "slides_timeline": clean_timeline,
            "slides_ocr": slides_ocr,
            "unique_slides_count": len(unique_slides),
            "black_screen_sec": round(black_sec, 1),
            "slide_terms": slide_terms,
            "ocr_used": ocr_available,
            "warnings": warnings,
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def is_high_reading_slide(
    slide_rec: Dict[str, Any],
    thresholds: Optional[Dict[str, float]] = None,
) -> bool:
    thr = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    if not slide_rec.get("is_text_slide"):
        return False
    return bool(
        slide_rec.get("rouge2_f1", 0.0) >= thr["rouge2_f1_slide"]
        or slide_rec.get("rougeL_f1", 0.0) >= thr["rougeL_f1_slide"]
        or slide_rec.get("rougeL_recall", 0.0) >= thr["rougeL_recall_slide"]
    )


def compute_slides_summary(
    slides_timeline: List[Dict[str, Any]],
    slides_ocr: Dict[int, Dict[str, Any]],
    unified_timeline: List[Dict[str, Any]],
    qa_start_sec: float,
    black_screen_sec: float = 0.0,
    thresholds: Optional[Dict[str, float]] = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Computes per-slide ROUGE metrics and defense-level slide summary."""
    thr = {**DEFAULT_THRESHOLDS, **(thresholds or {})}

    speech_by_slide: Dict[int, List[str]] = {}
    for seg in unified_timeline:
        snum = seg.get("slide_number")
        if snum is not None and seg.get("section") == "presentation":
            speech_by_slide.setdefault(int(snum), []).append(str(seg.get("text", "")))

    slide_nums = sorted({
        int(seg["slide_number"]) for seg in slides_timeline if seg.get("slide_number") is not None
    })

    slides_summary: List[Dict[str, Any]] = []
    for snum in slide_nums:
        segs = [t for t in slides_timeline if t.get("slide_number") == snum]
        total_sec = sum(float(t.get("duration_sec", 0.0)) for t in segs)
        visits = len(segs)
        ocr_info = slides_ocr.get(snum) or slides_ocr.get(str(snum)) or {}
        ocr_text = str(ocr_info.get("ocr_text", ""))
        word_count = int(ocr_info.get("word_count", len(tokenize_rouge(ocr_text))))
        speech_text = " ".join(speech_by_slide.get(snum, []))

        rouge_m = compute_slide_rouge_metrics(ocr_text, speech_text)
        slide_toks = set(tokenize_rouge(ocr_text, stem=False))
        speech_toks = set(tokenize_rouge(speech_text, stem=False))
        overlap_pct = (
            round(100.0 * len(slide_toks & speech_toks) / len(slide_toks), 1)
            if len(slide_toks) >= 5
            else 0.0
        )
        overloaded = bool(word_count >= 110 or (word_count >= 80 and total_sec < 35.0))

        rec: Dict[str, Any] = {
            "slide_number": snum,
            "title": str(ocr_info.get("title", "")),
            "total_duration_sec": round(total_sec, 1),
            "visits": visits,
            "ocr_words": word_count,
            "overloaded_slide": overloaded,
            "speech_slide_overlap_pct": overlap_pct,
            **rouge_m,
            "ocr_text": ocr_text,
        }
        rec["high_rouge_reading"] = is_high_reading_slide(rec, thr)
        slides_summary.append(rec)

    pres_slides = [t for t in slides_timeline if t.get("slide_number") is not None and float(t.get("start", 0.0)) < qa_start_sec]
    qa_segments = [t for t in slides_timeline if t.get("slide_number") is not None and float(t.get("start", 0.0)) >= qa_start_sec]
    total_slide_segments = sum(1 for t in slides_timeline if t.get("slide_number") is not None)
    revisits = max(0, total_slide_segments - len(slides_summary))
    overloaded_cnt = sum(1 for s in slides_summary if s.get("overloaded_slide"))

    txt_slides = [s for s in slides_summary if s.get("is_text_slide")]
    avg = lambda vals, nd=4: round(sum(vals) / len(vals), nd) if vals else 0.0

    r1_vals = [s["rouge1_f1"] for s in txt_slides]
    r2_vals = [s["rouge2_f1"] for s in txt_slides]
    rl_vals = [s["rougeL_f1"] for s in txt_slides]
    rls_vals = [s["rougeL_stem_f1"] for s in txt_slides]
    rl_rec_vals = [s["rougeL_recall"] for s in txt_slides]
    elab_vals = [s["elaboration_ratio"] for s in txt_slides if s.get("elaboration_ratio", 0.0) > 0]

    pres_sec = sum(float(t.get("duration_sec", 0.0)) for t in pres_slides)
    sec_per_slide = round(pres_sec / max(1, len(slides_summary)), 1) if slides_summary else None

    slide_metrics = {
        "unique_slides": len(slides_summary),
        "text_slides": len(txt_slides),
        "visual_slides": len(slides_summary) - len(txt_slides),
        "segments": len(slides_timeline),
        "revisits": revisits,
        "qa_slide_switches": len(qa_segments),
        "sec_per_slide": sec_per_slide,
        "black_screen_sec": round(black_screen_sec, 1),
        "overloaded_slides": overloaded_cnt,
        "avg_elaboration_ratio": avg(elab_vals, 2),
        "avg_rouge1_f1": avg(r1_vals, 4),
        "avg_rouge2_f1": avg(r2_vals, 4),
        "avg_rougeL_f1": avg(rl_vals, 4),
        "avg_rougeL_stem_f1": avg(rls_vals, 4),
        "max_rougeL_f1": round(max(rl_vals), 4) if rl_vals else 0.0,
        "avg_rougeL_recall": avg(rl_rec_vals, 4),
        "high_rouge_read_slides": sum(1 for s in slides_summary if s.get("high_rouge_reading")),
    }
    return slides_summary, slide_metrics
