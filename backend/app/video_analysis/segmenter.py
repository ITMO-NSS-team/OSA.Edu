"""Multi-speaker defense recording segmentation."""

from __future__ import annotations

import argparse
import gc
import inspect
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .audio_pipeline import (
    DEFAULT_INITIAL_PROMPT,
    QA_CUE_PATTERNS,
    AudioPipelineConfig,
    _load_tinyasr_model,
    _transcribe_wav_tinyasr,
    is_tinyasr_model,
    parse_tinyasr_pack,
    suggest_qa_start,
)
from .report import (
    _call_gemini_api,
    _call_openai_compatible,
    _resolve_provider,
    parse_llm_json_response,
)

ProgressCallback = Callable[[int, str], None]
CancelCheck = Callable[[], bool]

SEGMENTATION_MODES = ("auto", "multi", "single")

# Regex patterns for deterministic heuristic fallback and speaker name extraction
HANDOFF_PATTERNS = [
    r"переходим\s+(?:тогда\s+)?к\s+следующ(?:ему|ей)\s+(?:выступающ|докладчик|студент|участник)?",
    r"следующ(?:ий|ая|ему)\s+(?:выступающ(?:ий|ая|ему)|докладчик|студент|участник)",
    r"можем\s+переходить\s+к\s+следующ",
    r"переда[её]м\s+слово\s+следующ",
    r"(?:move\s+on|proceed|go)\s+to\s+the\s+next\s+(?:speaker|presenter|student|defense)",
    r"next\s+(?:speaker|presenter|student)\s+(?:is|please)",
]

SELF_INTRO_PATTERNS = [
    r"\bменя\s+зовут\b",
    r"\bmy\s+name\s+is\b",
    r"тема\s+(?:моей|моего|нашей|нашего)\s+(?:работы|исследования|проекта|вкр|нир|диплом|технологического|научно)",
    r"я\s+представляю\s+(?:свой|наш|вам)\s+(?:проект|работу|исследование|доклад)",
    r"сегодня\s+я\s+(?:хочу\s+рассказать|расскажу|представлю)\s+(?:о\s+проекте|о\s+работе|вам)",
    r"today\s+i(?:'m|\s+am|\s+will)\s+(?:present|presenting|talk\s+about)\s+(?:my|our|the)\s+(?:research|work|project|thesis|results)",
]

GREETING_PATTERNS = [
    r"\bздравствуйте\b",
    r"\bдобрый\s+(?:день|вечер)\b",
    r"\bдоброе\s+утро\b",
    r"\bвсем\s+(?:привет|добрый\s+день)\b",
    r"\bgood\s+(?:morning|afternoon|evening)\b",
    r"\bhello\s+everyone\b",
    r"(?:видно|слышно)\s+(?:ли\s+)?(?:мой\s+)?(?:экран|презентацию|меня)",
]

NAME_STOPWORDS = {
    "здравствуйте", "добрый", "день", "утро", "вечер", "всем", "привет", "коллеги",
    "уважаемые", "уважаемая", "комиссия", "члены", "комиссии", "тема", "моей", "моего",
    "работы", "исследования", "проекта", "сегодня", "спасибо", "пожалуйста", "давайте",
    "следующий", "следующая", "следующему", "выступающий", "выступающему", "докладчик",
    "студент", "презентацию", "презентация", "экран", "видно", "слышно", "вопросы",
    "внимание", "доклад", "выступление", "хорошо", "ладно", "секундочку", "микрофон",
    "так", "вот", "это", "все", "всё", "ещё", "еще", "раз", "можно", "начинать",
    "переходим", "тогда", "можем", "ну", "да", "нет", "при", "для", "или", "как",
    "hello", "everyone", "good", "morning", "afternoon", "evening", "today", "thank",
    "thanks", "please", "next", "speaker", "presenter", "student", "research", "project",
    "thesis", "presentation", "defense", "slide", "slides", "screen", "audio", "work",
    "results", "topic", "title", "author", "supervisor", "university", "itmo", "aist",
}


@dataclass
class SegmentationConfig:
    chunk_duration_sec: float = 600.0
    chunk_overlap_sec: float = 20.0
    llm_window_sec: float = 1800.0
    llm_window_overlap_sec: float = 300.0
    llm_window_max_chars: int = 16000
    min_defense_duration_sec: float = 180.0
    merge_boundary_tolerance_sec: float = 90.0
    auto_segment_threshold_sec: float = 1800.0
    clip_padding_before_sec: float = 2.0
    clip_padding_after_sec: float = 3.0
    asr_model: str = "large-v3-turbo"
    language_hint: Optional[str] = None
    initial_prompt: str = DEFAULT_INITIAL_PROMPT


def format_hms(seconds: float) -> str:
    sec = max(0, int(round(float(seconds))))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def parse_timecode_to_sec(value: Any) -> Optional[float]:
    """Parses numeric seconds or HH:MM:SS / MM:SS strings into float seconds."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if value >= 0 else None
    text = str(value).strip()
    if not text:
        return None
    text = text.rstrip("sSсС").strip()
    try:
        val = float(text.replace(",", "."))
        return val if val >= 0 else None
    except ValueError:
        pass
    parts = text.split(":")
    if len(parts) in (2, 3):
        try:
            nums = [float(p.replace(",", ".")) for p in parts]
            if len(nums) == 2:
                return nums[0] * 60.0 + nums[1]
            return nums[0] * 3600.0 + nums[1] * 60.0 + nums[2]
        except ValueError:
            return None
    return None


def get_media_duration_sec(media_path: str | Path) -> float:
    """Returns media duration in seconds using ffprobe (with ffmpeg stderr fallback)."""
    path_str = str(media_path)
    if shutil.which("ffprobe"):
        cmd = [
            "ffprobe",
            "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            path_str,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode == 0 and proc.stdout.strip():
            try:
                dur = float(proc.stdout.strip())
                if dur > 0:
                    return round(dur, 2)
            except ValueError:
                pass

    if shutil.which("ffmpeg"):
        proc = subprocess.run(
            ["ffmpeg", "-i", path_str],
            capture_output=True,
            text=True,
            check=False,
        )
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr or "")
        if m:
            dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
            if dur > 0:
                return round(dur, 2)

    raise RuntimeError(f"Could not determine media duration via ffprobe/ffmpeg for {path_str}")


def extract_audio_chunk(
    media_path: str,
    out_wav: str,
    start_sec: float,
    duration_sec: float,
) -> str:
    """Extracts a bounded 16 kHz mono WAV slice with fast input seeking and O(1) RAM."""
    cmd = [
        "ffmpeg",
        "-y",
        "-ss", f"{max(0.0, float(start_sec)):.3f}",
        "-t", f"{max(0.5, float(duration_sec)):.3f}",
        "-i", media_path,
        "-vn",
        "-ar", "16000",
        "-ac", "1",
        "-c:a", "pcm_s16le",
        out_wav,
        "-loglevel", "error",
    ]
    subprocess.run(cmd, check=True)
    return out_wav


def plan_audio_chunks(
    total_duration_sec: float,
    chunk_duration_sec: float = 600.0,
    chunk_overlap_sec: float = 20.0,
) -> List[Dict[str, float]]:
    """Builds fixed-size overlapping chunk intervals covering [0, total_duration_sec]."""
    total = max(0.0, float(total_duration_sec))
    if total <= 0.0:
        return []
    step = max(60.0, float(chunk_duration_sec))
    overlap = max(0.0, min(float(chunk_overlap_sec), step * 0.25))
    half_ov = overlap / 2.0

    if total <= step + half_ov:
        return [{
            "index": 0,
            "extract_start": 0.0,
            "extract_end": round(total, 2),
            "core_start": 0.0,
            "core_end": round(total, 2),
        }]

    chunks: List[Dict[str, float]] = []
    idx = 0
    core_start = 0.0
    while core_start < total:
        core_end = min(total, core_start + step)
        # Avoid a tiny trailing stub (< 15s) by extending the final chunk slightly
        if 0.0 < (total - core_end) < 15.0:
            core_end = total
        extract_start = max(0.0, core_start - (half_ov if idx > 0 else 0.0))
        extract_end = min(total, core_end + (half_ov if core_end < total else 0.0))
        chunks.append({
            "index": idx,
            "extract_start": round(extract_start, 2),
            "extract_end": round(extract_end, 2),
            "core_start": round(core_start, 2),
            "core_end": round(core_end, 2),
        })
        if core_end >= total:
            break
        core_start = core_end
        idx += 1
    return chunks


def _norm_tokens(text: str) -> List[str]:
    return re.findall(r"[а-яёa-z0-9]+", str(text or "").lower().replace("ё", "е"))


def _text_similarity(a: str, b: str) -> float:
    ta, tb = set(_norm_tokens(a)), set(_norm_tokens(b))
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / max(1, min(len(ta), len(tb)))


def merge_chunk_transcripts(
    chunk_outputs: List[Tuple[Dict[str, float], List[Dict[str, Any]]]],
) -> List[Dict[str, Any]]:
    """Merges chunk-local transcripts into a single timeline without overlap duplicates."""
    merged: List[Dict[str, Any]] = []
    n_chunks = len(chunk_outputs)
    for pos, (chunk_meta, local_segs) in enumerate(chunk_outputs):
        offset = float(chunk_meta["extract_start"])
        core_start = float(chunk_meta["core_start"])
        core_end = float(chunk_meta["core_end"])
        is_last = pos == (n_chunks - 1)

        for seg in local_segs:
            text = str(seg.get("text", "")).strip()
            if not text:
                continue
            g_start = round(offset + float(seg.get("start", 0.0)), 2)
            g_end = round(offset + float(seg.get("end", g_start)), 2)
            if g_end < g_start:
                g_end = g_start
            mid = (g_start + g_end) / 2.0

            # Each segment is owned by the chunk whose non-overlapping core contains its midpoint
            if mid < core_start:
                continue
            if not is_last and mid >= core_end:
                continue

            # Guard against slight Whisper timestamp jitter right across the core boundary
            if merged:
                prev = merged[-1]
                time_close = g_start <= float(prev["end"]) + 1.5
                if time_close and _text_similarity(prev["text"], text) >= 0.72:
                    if len(text) > len(prev["text"]):
                        prev["text"] = text
                        prev["end"] = max(float(prev["end"]), g_end)
                    continue

            item: Dict[str, Any] = {
                "start": g_start,
                "end": g_end,
                "text": text,
            }
            for opt_key in ("avg_logprob", "no_speech_prob", "compression_ratio"):
                if opt_key in seg:
                    item[opt_key] = seg[opt_key]
            merged.append(item)

    merged.sort(key=lambda s: (s["start"], s["end"]))
    return merged


def transcribe_media_chunked(
    media_path: str,
    cfg: Optional[SegmentationConfig] = None,
    progress_cb: Optional[ProgressCallback] = None,
    cancel_check: Optional[CancelCheck] = None,
    progress_range: Tuple[int, int] = (6, 30),
) -> Dict[str, Any]:
    """Transcribes a long recording in bounded 10-min audio chunks with constant RAM."""
    config = cfg or SegmentationConfig()
    total_dur = get_media_duration_sec(media_path)
    chunks = plan_audio_chunks(
        total_dur,
        chunk_duration_sec=config.chunk_duration_sec,
        chunk_overlap_sec=config.chunk_overlap_sec,
    )
    if not chunks:
        return {
            "duration_sec": total_dur,
            "chunks_processed": 0,
            "detected_language": config.language_hint or "ru",
            "segments": [],
        }

    p_start, p_end = progress_range
    if progress_cb:
        progress_cb(
            p_start,
            f"Loading ASR model ({config.asr_model}) for {len(chunks)} audio chunk(s)...",
        )

    use_tinyasr = is_tinyasr_model(config.asr_model)
    torch_mod = None
    sig_params: Dict[str, Any] = {}
    tiny_cfg: Optional[AudioPipelineConfig] = None

    if use_tinyasr:
        model, _ = _load_tinyasr_model(parse_tinyasr_pack(config.asr_model))
        tiny_cfg = AudioPipelineConfig(
            asr_model=config.asr_model,
            language_hint=config.language_hint,
        )
    else:
        import torch as torch_mod
        from faster_whisper import WhisperModel

        device = "cuda" if torch_mod.cuda.is_available() else "cpu"
        compute_type = "float16" if device == "cuda" else "int8"
        model = WhisperModel(config.asr_model, device=device, compute_type=compute_type)
        sig_params = inspect.signature(model.transcribe).parameters

    lang_counts: Dict[str, int] = {}
    chunk_outputs: List[Tuple[Dict[str, float], List[Dict[str, Any]]]] = []
    tmp_dir = tempfile.mkdtemp(prefix="osa_seg_chunks_")

    try:
        for i, ch in enumerate(chunks):
            if cancel_check and cancel_check():
                raise InterruptedError("Cancelled during chunked ASR transcription.")

            pct = p_start + int((p_end - p_start) * (i / max(1, len(chunks))))
            if progress_cb:
                progress_cb(
                    pct,
                    f"Transcribing chunk {i + 1}/{len(chunks)} "
                    f"({format_hms(ch['core_start'])}-{format_hms(ch['core_end'])})...",
                )

            wav_path = os.path.join(tmp_dir, f"chunk_{i:04d}.wav")
            try:
                extract_audio_chunk(
                    media_path,
                    wav_path,
                    start_sec=ch["extract_start"],
                    duration_sec=ch["extract_end"] - ch["extract_start"],
                )
                if use_tinyasr:
                    tr = _transcribe_wav_tinyasr(wav_path, tiny_cfg, preloaded_model=model)  # type: ignore[arg-type]
                    det = tr.get("detected_language")
                    if det:
                        lang_counts[det] = lang_counts.get(det, 0) + 1
                    local_segs = [s for s in tr.get("segments", []) if str(s.get("text", "")).strip()]
                else:
                    kwargs: Dict[str, Any] = dict(
                        language=config.language_hint,
                        vad_filter=True,
                        vad_parameters={"min_silence_duration_ms": 500},
                        word_timestamps=False,
                        condition_on_previous_text=False,
                        no_speech_threshold=0.6,
                        compression_ratio_threshold=2.4,
                        log_prob_threshold=-1.0,
                        beam_size=1,
                        initial_prompt=config.initial_prompt,
                    )
                    if "hallucination_silence_threshold" in sig_params:
                        kwargs["hallucination_silence_threshold"] = 2.0
                    if config.language_hint is None and "multilingual" in sig_params:
                        kwargs["multilingual"] = True

                    segs_gen, info = model.transcribe(wav_path, **kwargs)
                    if getattr(info, "language", None):
                        lang_counts[info.language] = lang_counts.get(info.language, 0) + 1

                    local_segs = []
                    for s in segs_gen:
                        txt = (s.text or "").strip()
                        if not txt:
                            continue
                        local_segs.append({
                            "start": round(float(s.start), 2),
                            "end": round(float(s.end), 2),
                            "text": txt,
                            "avg_logprob": round(float(s.avg_logprob), 3),
                            "no_speech_prob": round(float(s.no_speech_prob), 3),
                        })
                chunk_outputs.append((ch, local_segs))
            finally:
                if os.path.exists(wav_path):
                    os.remove(wav_path)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        del model
        gc.collect()
        if torch_mod is not None and torch_mod.cuda.is_available():
            torch_mod.cuda.empty_cache()

    merged = merge_chunk_transcripts(chunk_outputs)
    detected_lang = max(lang_counts, key=lang_counts.get) if lang_counts else (config.language_hint or "ru")
    return {
        "duration_sec": total_dur,
        "chunks_processed": len(chunks),
        "detected_language": detected_lang,
        "segments": merged,
    }


def _clean_candidate_name(raw: Optional[str]) -> Optional[str]:
    """Cleans and validates a candidate student name (ФИО / First Last)."""
    if not raw:
        return None
    text = re.sub(r"[^А-ЯЁа-яёA-Za-z\-\s]", " ", str(raw))
    text = re.sub(r"\s+", " ", text).strip(" -")
    if not text:
        return None

    parts = []
    for tok in text.split():
        low = tok.lower().strip("-")
        if len(low) < 2 or low in NAME_STOPWORDS:
            continue
        # Reject tokens that look like acronyms/metrics (e.g. "ML", "F1", "LLM", "PDF")
        if tok.isupper() and len(tok) <= 4:
            continue
        parts.append(tok[0].upper() + tok[1:].lower() if tok.isupper() else tok)
        if len(parts) >= 3:
            break

    if not parts:
        return None
    cleaned = " ".join(parts)
    if len(cleaned) < 3:
        return None
    return cleaned


def extract_speaker_name_from_text(text: str, *, allow_single_name: bool = False) -> Optional[str]:
    """Extracts a student's name from Russian or English presentation/handoff speech."""
    if not text:
        return None

    # 1. Explicit self-introduction (RU/EN) — case-insensitive prefix, capitalized proper name
    intro_patterns = [
        r"(?i:меня\s+зовут)\s+([А-ЯЁ][а-яё-]+(?:\s+[А-ЯЁ][а-яё-]+){0,2})",
        r"(?i:my\s+name\s+is)\s+([A-Z][a-z-]+(?:\s+[A-Z][a-z-]+){0,2})",
        r"(?i:i(?:'m|\s+am))\s+([A-Z][a-z-]+\s+[A-Z][a-z-]+)",
    ]
    for pat in intro_patterns:
        m = re.search(pat, text)
        if m:
            cand = _clean_candidate_name(m.group(1))
            if cand and (allow_single_name or len(cand.split()) >= 2 or "зовут" in pat or "name" in pat):
                return cand

    # 2. Moderator calling next speaker
    mod_patterns = [
        r"(?i:следующ\w+\s+(?:выступающ\w+|докладчик\w*|студент\w*))[,:\s—-]+([А-ЯЁ][а-яё-]+(?:\s+(?:и\s+)?[А-ЯЁ][а-яё-]+){1,2})",
        r"(?i:переходим\s+(?:тогда\s+)?к\s+следующ\w+(?:\s+\w+)?)[.,:\s—-]+([А-ЯЁ][а-яё-]+(?:\s+[А-ЯЁ][а-яё-]+){1,2})",
        r"([А-ЯЁ][а-яё-]+\s+[А-ЯЁ][а-яё-]+),?\s+(?i:пожалуйста)",
        r"(?i:next\s+(?:speaker|presenter|student))\s*(?:is|:|-)?\s*([A-Z][a-z-]+(?:\s+[A-Z][a-z-]+){1,2})",
    ]
    for pat in mod_patterns:
        m = re.search(pat, text)
        if m:
            raw = re.sub(r"\s+и\s+", " ", m.group(1))
            cand = _clean_candidate_name(raw)
            if cand and len(cand.split()) >= 2:
                return cand

    # 3. Committee thank-you mentioning speaker's name (fallback)
    if allow_single_name:
        thanks_patterns = [
            r"(?i:спасибо\s+(?:большое\s+)?за\s+(?:презентацию|доклад|выступление)),?\s+([А-ЯЁ][а-яё-]+(?:\s+[А-ЯЁ][а-яё-]+)?)",
            r"(?i:thank\s+you\s+for\s+(?:your\s+)?(?:presentation|talk)),?\s+([A-Z][a-z-]+(?:\s+[A-Z][a-z-]+)?)",
        ]
        for pat in thanks_patterns:
            m = re.search(pat, text)
            if m:
                cand = _clean_candidate_name(m.group(1))
                if cand:
                    return cand

    return None


def extract_speaker_name_from_segments(
    segments: List[Dict[str, Any]],
    start_sec: float,
    end_sec: float,
    handoff_text: str = "",
) -> Optional[str]:
    """Finds the best speaker name around defense start, handoff, or Q&A thanks."""
    # Check opening 90s + preceding moderator handoff first (highest precision)
    opening_parts = []
    if handoff_text:
        opening_parts.append(handoff_text)
    for seg in segments:
        if (start_sec - 45.0) <= float(seg["start"]) <= min(end_sec, start_sec + 90.0):
            opening_parts.append(str(seg.get("text", "")))
    opening_text = " ".join(opening_parts)

    name = extract_speaker_name_from_text(opening_text, allow_single_name=False)
    if name:
        return name

    # Fallback: check whole defense for thank-you addressing the student by name
    full_parts = [
        str(seg.get("text", ""))
        for seg in segments
        if start_sec <= float(seg["start"]) <= end_sec
    ]
    return extract_speaker_name_from_text(" ".join(full_parts), allow_single_name=True)


def extract_speaker_name_from_slide_ocr(slides_ocr: Dict[Any, Dict[str, Any]]) -> Optional[str]:
    """Attempts to read speaker ФИО from the title slide (Slide 1/2) OCR text."""
    if not slides_ocr:
        return None
    for key in (1, "1", 2, "2"):
        info = slides_ocr.get(key)
        if not isinstance(info, dict):
            continue
        text = str(info.get("ocr_text") or "")
        if not text:
            continue
        labeled_patterns = [
            r"(?i:выполнил(?:а)?|студент(?:ка)?|автор|докладчик|выступающий|магистрант)[:\s—-]+([А-ЯЁ][а-яё-]+(?:\s+[А-ЯЁ][а-яё-]+){1,2})",
            r"(?i:author|presenter|student|by)[:\s—-]+([A-Z][a-z-]+(?:\s+[A-Z][a-z-]+){1,2})",
        ]
        for pat in labeled_patterns:
            m = re.search(pat, text)
            if m:
                cand = _clean_candidate_name(m.group(1))
                if cand and len(cand.split()) >= 2:
                    return cand
    return None


def sanitize_speaker_slug(speaker_name: Optional[str], index: int) -> str:
    """Creates a safe, human-readable filename slug including index and speaker ФИО."""
    cleaned = _clean_candidate_name(speaker_name)
    if cleaned:
        slug = re.sub(r"[^\w\-]+", "_", cleaned, flags=re.UNICODE).strip("_")
        slug = re.sub(r"_+", "_", slug)[:48].strip("_")
        if slug:
            return f"{index:02d}_{slug}"
    return f"{index:02d}_Speaker_{index:02d}"


def build_transcript_windows(
    segments: List[Dict[str, Any]],
    window_sec: float = 1800.0,
    overlap_sec: float = 300.0,
    max_chars: int = 16000,
) -> List[Dict[str, Any]]:
    """Splits a full transcript into overlapping time+char bounded windows for LLM calls."""
    if not segments:
        return []

    windows: List[Dict[str, Any]] = []
    n = len(segments)
    start_idx = 0
    safe_overlap = max(30.0, min(float(overlap_sec), float(window_sec) * 0.4))

    while start_idx < n:
        win_start = float(segments[start_idx]["start"])
        lines: List[str] = []
        chars = 0
        end_idx = start_idx

        while end_idx < n:
            seg = segments[end_idx]
            s_t = float(seg["start"])
            txt = str(seg.get("text", "")).strip()
            line = f"[{format_hms(s_t)} | {int(round(s_t))}s] {txt}"
            exceeds_time = (end_idx > start_idx) and ((s_t - win_start) >= window_sec)
            exceeds_chars = (end_idx > start_idx) and ((chars + len(line) + 1) > max_chars)
            if exceeds_time or exceeds_chars:
                break
            lines.append(line)
            chars += len(line) + 1
            end_idx += 1

        win_end = float(segments[end_idx - 1]["end"])
        windows.append({
            "window_index": len(windows),
            "start_sec": round(win_start, 2),
            "end_sec": round(win_end, 2),
            "segment_count": end_idx - start_idx,
            "text": "\n".join(lines),
        })

        if end_idx >= n:
            break

        # Step backwards by overlap_sec while guaranteeing strict forward progress
        target_next_time = max(win_start + 60.0, win_end - safe_overlap)
        next_idx = end_idx
        while next_idx > start_idx + 1 and float(segments[next_idx - 1]["start"]) >= target_next_time:
            next_idx -= 1
        if next_idx <= start_idx:
            next_idx = max(start_idx + 1, end_idx - max(1, (end_idx - start_idx) // 4))
        start_idx = next_idx

    return windows


def _build_segmentation_llm_messages(
    window: Dict[str, Any],
    total_duration_sec: float,
    total_windows: int,
) -> Tuple[str, str]:
    sys_msg = (
        "You segment a multi-student university thesis/NIR defense Zoom recording into individual student defenses.\n"
        "Each defense has: (1) optional moderator handoff calling the student, (2) student presentation (usually 3-15 min), "
        "and (3) committee Q&A (usually 3-20 min), ending when the moderator thanks the student or calls the next speaker.\n"
        "Rules:\n"
        "- NEVER split a single defense when a committee member says 'Здравствуйте' or 'У меня всё, передаю слово коллегам' during Q&A.\n"
        "- NEVER split on brief mic/screen checks ('видно экран?', 'меня слышно?') right before the same student starts presenting.\n"
        "- Extract speaker_name (student's Full Name / ФИО, e.g. 'Белоногов Алексей' or 'Anna Nikiferova') ONLY if spoken by the moderator, "
        "the student themselves, or committee thank-you. Never invent a name and never put a committee member's name; use null if unknown.\n"
        "- Use exact integer seconds from the [HH:MM:SS | <sec>s] markers.\n"
        "- If a defense started BEFORE this transcript window, set continues_from_prev=true and start_sec to the window start.\n"
        "- If a defense is still ongoing at the END of this window, set continues_into_next=true and end_sec to the window end.\n"
        "Return strict JSON:\n"
        '{"defenses": [{"start_sec": 12, "qa_start_sec": 416, "end_sec": 780, "speaker_name": "Легоньков Алексей", '
        '"topic": "short topic or null", "language": "ru", "continues_from_prev": false, "continues_into_next": false, '
        '"confidence": 0.95, "evidence": "short quote from start"}]}'
    )
    usr_msg = (
        f"Window {window['window_index'] + 1}/{total_windows} "
        f"(covers {format_hms(window['start_sec'])} - {format_hms(window['end_sec'])}, "
        f"total recording duration {int(round(total_duration_sec))}s / {format_hms(total_duration_sec)}).\n"
        "Identify all student defenses in this window:\n\n"
        f"{window['text']}"
    )
    return sys_msg, usr_msg


def _prefer_richer_name(name_a: Optional[str], name_b: Optional[str]) -> Optional[str]:
    ca = _clean_candidate_name(name_a)
    cb = _clean_candidate_name(name_b)
    if not ca:
        return cb
    if not cb:
        return ca
    if len(cb.split()) > len(ca.split()):
        return cb
    if len(ca.split()) > len(cb.split()):
        return ca
    return cb if len(cb) > len(ca) else ca


def reconcile_window_defenses(
    window_detections: List[Tuple[Dict[str, Any], List[Dict[str, Any]]]],
    total_duration_sec: float,
    segments: Optional[List[Dict[str, Any]]] = None,
    cfg: Optional[SegmentationConfig] = None,
) -> List[Dict[str, Any]]:
    """Merges and normalizes defense detections produced across overlapping LLM windows."""
    config = cfg or SegmentationConfig()
    merged: List[Dict[str, Any]] = []

    for window, raw_items in window_detections:
        win_start = float(window["start_sec"])
        win_end = float(window["end_sec"])

        parsed_items: List[Dict[str, Any]] = []
        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            s_sec = parse_timecode_to_sec(raw.get("start_sec", raw.get("start")))
            e_sec = parse_timecode_to_sec(raw.get("end_sec", raw.get("end")))
            qa_sec = parse_timecode_to_sec(raw.get("qa_start_sec", raw.get("qa_start")))
            if s_sec is None:
                continue
            s_sec = max(0.0, min(total_duration_sec, s_sec))
            if e_sec is None or e_sec <= s_sec:
                e_sec = min(total_duration_sec, win_end)
            else:
                e_sec = max(s_sec, min(total_duration_sec, e_sec))

            parsed_items.append({
                "start_sec": round(s_sec, 2),
                "end_sec": round(e_sec, 2),
                "qa_start_sec": round(qa_sec, 2) if qa_sec is not None else None,
                "speaker_name": _clean_candidate_name(raw.get("speaker_name")),
                "topic": str(raw.get("topic") or "").strip()[:160] or None,
                "language": str(raw.get("language") or "").strip().lower()[:5] or None,
                "continues_from_prev": bool(raw.get("continues_from_prev", False)),
                "continues_into_next": bool(raw.get("continues_into_next", False)),
                "confidence": float(raw.get("confidence", 0.8) or 0.8),
                "evidence": str(raw.get("evidence") or "").strip()[:220],
            })

        parsed_items.sort(key=lambda d: d["start_sec"])

        for item in parsed_items:
            matched: Optional[Dict[str, Any]] = None

            # Case 1: continuation from previous window
            if merged and (
                item["continues_from_prev"]
                or (abs(item["start_sec"] - win_start) <= 45.0 and item["start_sec"] < merged[-1]["end_sec"])
            ):
                prev = merged[-1]
                if item["start_sec"] <= prev["end_sec"] + 90.0:
                    matched = prev

            # Case 2: same start boundary detected in overlap region of two adjacent windows
            if matched is None:
                for existing in reversed(merged):
                    if abs(existing["start_sec"] - item["start_sec"]) <= config.merge_boundary_tolerance_sec:
                        matched = existing
                        break

            if matched is not None:
                if not item["continues_from_prev"] and item["confidence"] > matched["confidence"]:
                    matched["start_sec"] = item["start_sec"]
                matched["end_sec"] = max(matched["end_sec"], item["end_sec"])
                if matched["qa_start_sec"] is None and item["qa_start_sec"] is not None:
                    matched["qa_start_sec"] = item["qa_start_sec"]
                matched["speaker_name"] = _prefer_richer_name(matched["speaker_name"], item["speaker_name"])
                if not matched["topic"] and item["topic"]:
                    matched["topic"] = item["topic"]
                if not matched["language"] and item["language"]:
                    matched["language"] = item["language"]
                if not matched["evidence"] and item["evidence"]:
                    matched["evidence"] = item["evidence"]
                matched["confidence"] = round(max(matched["confidence"], item["confidence"]), 3)
            else:
                merged.append(dict(item))

    if not merged:
        return []

    merged.sort(key=lambda d: d["start_sec"])

    # Resolve overlaps and clamp boundaries cleanly
    cleaned: List[Dict[str, Any]] = []
    min_dur = min(config.min_defense_duration_sec, max(30.0, total_duration_sec * 0.4))
    for i, item in enumerate(merged):
        start = max(0.0, float(item["start_sec"]))
        end = min(total_duration_sec, float(item["end_sec"]))
        if i + 1 < len(merged):
            next_start = float(merged[i + 1]["start_sec"])
            if end > next_start or (next_start - end) < 20.0:
                end = max(start, next_start)
        elif (total_duration_sec - end) < 30.0:
            end = total_duration_sec

        dur = end - start
        if dur < min_dur and len(merged) > 1:
            continue

        qa_abs = item.get("qa_start_sec")
        if qa_abs is not None and not ((start + 45.0) <= qa_abs <= (end - 10.0)):
            qa_abs = None

        speaker_name = item.get("speaker_name")
        if not speaker_name and segments:
            speaker_name = extract_speaker_name_from_segments(segments, start, end)

        cleaned.append({
            "start_sec": round(start, 2),
            "end_sec": round(end, 2),
            "duration_sec": round(end - start, 2),
            "qa_start_sec": round(qa_abs, 2) if qa_abs is not None else None,
            "speaker_name": speaker_name,
            "topic": item.get("topic"),
            "language": item.get("language"),
            "confidence": round(float(item.get("confidence", 0.8)), 3),
            "evidence": item.get("evidence", ""),
        })

    for idx, rec in enumerate(cleaned, 1):
        rec["index"] = idx
        rec["defense_id"] = sanitize_speaker_slug(rec.get("speaker_name"), idx)
        rec["start_hms"] = format_hms(rec["start_sec"])
        rec["end_hms"] = format_hms(rec["end_sec"])

    return cleaned


def _matches_any(text: str, patterns: List[str]) -> bool:
    low = text.lower()
    return any(re.search(pat, low) for pat in patterns)


def segment_transcript_heuristic(
    segments: List[Dict[str, Any]],
    total_duration_sec: float,
    cfg: Optional[SegmentationConfig] = None,
) -> List[Dict[str, Any]]:
    """Deterministic multi-defense segmenter using handoff, self-intro, QA, and pause cues."""
    config = cfg or SegmentationConfig()
    if not segments or total_duration_sec <= 0:
        if total_duration_sec > 0:
            return [{
                "index": 1,
                "defense_id": sanitize_speaker_slug(None, 1),
                "speaker_name": None,
                "topic": None,
                "language": None,
                "start_sec": 0.0,
                "end_sec": round(total_duration_sec, 2),
                "duration_sec": round(total_duration_sec, 2),
                "start_hms": format_hms(0.0),
                "end_hms": format_hms(total_duration_sec),
                "qa_start_sec": None,
                "confidence": 0.5,
                "evidence": "Single segment fallback (empty transcript).",
            }]
        return []

    min_dur = min(config.min_defense_duration_sec, max(60.0, total_duration_sec * 0.3))
    first_start = float(segments[0]["start"])

    # Each boundary record tracks start_sec, optional handoff_sec (where previous ended), and evidence
    boundaries: List[Dict[str, Any]] = [{
        "start_sec": first_start,
        "prev_end_sec": first_start,
        "handoff_text": "",
        "evidence": str(segments[0].get("text", ""))[:200],
        "confidence": 0.8,
    }]

    qa_seen_at: Optional[float] = None
    pending_handoff: Optional[Dict[str, Any]] = None

    for i, seg in enumerate(segments):
        t0 = float(seg["start"])
        t1 = float(seg["end"])
        txt = str(seg.get("text", "")).strip()
        if not txt:
            continue

        cur_start = boundaries[-1]["start_sec"]
        elapsed = t0 - cur_start
        gap = (t0 - float(segments[i - 1]["end"])) if i > 0 else 0.0

        is_handoff = _matches_any(txt, HANDOFF_PATTERNS)
        is_self_intro = _matches_any(txt, SELF_INTRO_PATTERNS)
        is_greeting = _matches_any(txt, GREETING_PATTERNS)
        is_qa = _matches_any(txt, QA_CUE_PATTERNS)
        is_committee_q = bool(re.search(r"\b(вопрос|замечани|question|comment)\b", txt.lower()))

        # Snap defense start to the student's greeting after a moderator handoff
        if pending_handoff is not None:
            wait = t0 - pending_handoff["handoff_end"]
            if is_self_intro or is_greeting:
                boundaries.append({
                    "start_sec": t0,
                    "prev_end_sec": pending_handoff["handoff_start"],
                    "handoff_text": pending_handoff["handoff_text"],
                    "evidence": txt[:200],
                    "confidence": 0.9,
                })
                pending_handoff = None
                qa_seen_at = None
                continue
            if wait >= 75.0:
                boundaries.append({
                    "start_sec": pending_handoff["handoff_end"],
                    "prev_end_sec": pending_handoff["handoff_start"],
                    "handoff_text": pending_handoff["handoff_text"],
                    "evidence": pending_handoff["handoff_text"][:200],
                    "confidence": 0.8,
                })
                pending_handoff = None
                qa_seen_at = None
                # Re-evaluate current segment against the newly started defense
                cur_start = boundaries[-1]["start_sec"]
                elapsed = t0 - cur_start
            else:
                # Accumulate moderator lines (e.g., calling student name right after "Переходим к следующему")
                pending_handoff["handoff_text"] = (pending_handoff["handoff_text"] + " " + txt).strip()
                continue

        if elapsed >= 90.0 and is_qa and qa_seen_at is None:
            qa_seen_at = t1

        if elapsed < min_dur:
            continue

        # Moderator handoff to next speaker
        if is_handoff:
            pending_handoff = {
                "handoff_start": t0,
                "handoff_end": t1,
                "handoff_text": txt,
            }
            continue

        # Student self-introduction
        if is_self_intro:
            boundaries.append({
                "start_sec": t0,
                "prev_end_sec": float(segments[i - 1]["end"]) if i > 0 else t0,
                "handoff_text": "",
                "evidence": txt[:200],
                "confidence": 0.88,
            })
            qa_seen_at = None
            continue

        # Silence gap + greeting late in Q&A
        if (
            qa_seen_at is not None
            and (t0 - qa_seen_at) >= 180.0
            and gap >= 20.0
            and is_greeting
            and not is_committee_q
        ):
            boundaries.append({
                "start_sec": t0,
                "prev_end_sec": float(segments[i - 1]["end"]),
                "handoff_text": "",
                "evidence": txt[:200],
                "confidence": 0.72,
            })
            qa_seen_at = None

    if pending_handoff is not None and (total_duration_sec - pending_handoff["handoff_end"]) >= min_dur:
        boundaries.append({
            "start_sec": pending_handoff["handoff_end"],
            "prev_end_sec": pending_handoff["handoff_start"],
            "handoff_text": pending_handoff["handoff_text"],
            "evidence": pending_handoff["handoff_text"][:200],
            "confidence": 0.75,
        })

    # Convert boundaries into clean defense slices
    results: List[Dict[str, Any]] = []
    for idx, b in enumerate(boundaries):
        start_sec = max(0.0, float(b["start_sec"]))
        if idx + 1 < len(boundaries):
            end_sec = max(start_sec, float(boundaries[idx + 1]["prev_end_sec"]))
        else:
            end_sec = total_duration_sec

        dur = end_sec - start_sec
        if dur < min_dur and len(boundaries) > 1:
            continue

        # Estimate Q&A start inside this defense slice
        local_segs = [
            {
                "start": round(float(s["start"]) - start_sec, 2),
                "end": round(float(s["end"]) - start_sec, 2),
                "text": s["text"],
            }
            for s in segments
            if start_sec <= float(s["start"]) < end_sec
        ]
        qa_rel, qa_src = suggest_qa_start(local_segs, dur) if local_segs else (None, "none")
        qa_abs = round(start_sec + qa_rel, 2) if (qa_rel is not None and qa_src == "auto_cue") else None

        speaker_name = extract_speaker_name_from_segments(
            segments,
            start_sec,
            end_sec,
            handoff_text=b.get("handoff_text", ""),
        )
        results.append({
            "start_sec": round(start_sec, 2),
            "end_sec": round(end_sec, 2),
            "duration_sec": round(dur, 2),
            "qa_start_sec": qa_abs,
            "speaker_name": speaker_name,
            "topic": None,
            "language": None,
            "confidence": round(float(b.get("confidence", 0.75)), 3),
            "evidence": b.get("evidence", ""),
        })

    if not results:
        results.append({
            "start_sec": 0.0,
            "end_sec": round(total_duration_sec, 2),
            "duration_sec": round(total_duration_sec, 2),
            "qa_start_sec": None,
            "speaker_name": extract_speaker_name_from_segments(segments, 0.0, total_duration_sec),
            "topic": None,
            "language": None,
            "confidence": 0.6,
            "evidence": str(segments[0].get("text", ""))[:200],
        })

    for idx, rec in enumerate(results, 1):
        rec["index"] = idx
        rec["defense_id"] = sanitize_speaker_slug(rec.get("speaker_name"), idx)
        rec["start_hms"] = format_hms(rec["start_sec"])
        rec["end_hms"] = format_hms(rec["end_sec"])

    return results


def segment_transcript_with_llm(
    segments: List[Dict[str, Any]],
    total_duration_sec: float,
    *,
    provider: str = "auto",
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    model: Optional[str] = None,
    cfg: Optional[SegmentationConfig] = None,
    timeout_sec: int = 60,
    progress_cb: Optional[ProgressCallback] = None,
    cancel_check: Optional[CancelCheck] = None,
    progress_range: Tuple[int, int] = (30, 38),
) -> Dict[str, Any]:
    """Segments a full transcript into defenses using windowed LLM calls with heuristic fallback."""
    config = cfg or SegmentationConfig()
    prov, key, url, mdl = _resolve_provider(provider, api_key, base_url, model)
    warnings: List[str] = []

    if not segments:
        fallback = segment_transcript_heuristic(segments, total_duration_sec, config)
        return {
            "mode": "heuristic_empty_transcript",
            "provider": prov,
            "model": mdl,
            "windows_processed": 0,
            "llm_error": None,
            "warnings": ["Transcript was empty; kept recording as a single segment."],
            "segments": fallback,
        }

    if prov == "offline" or not key:
        if progress_cb:
            progress_cb(progress_range[1], "Segmenting defenses with heuristic boundary detector (offline)...")
        heuristic = segment_transcript_heuristic(segments, total_duration_sec, config)
        return {
            "mode": "heuristic_offline",
            "provider": prov,
            "model": mdl,
            "windows_processed": 0,
            "llm_error": None,
            "warnings": warnings,
            "segments": heuristic,
        }

    windows = build_transcript_windows(
        segments,
        window_sec=config.llm_window_sec,
        overlap_sec=config.llm_window_overlap_sec,
        max_chars=config.llm_window_max_chars,
    )
    window_detections: List[Tuple[Dict[str, Any], List[Dict[str, Any]]]] = []
    llm_errors: List[str] = []
    p_start, p_end = progress_range

    for idx, win in enumerate(windows):
        if cancel_check and cancel_check():
            raise InterruptedError("Cancelled during LLM defense segmentation.")
        pct = p_start + int((p_end - p_start) * (idx / max(1, len(windows))))
        if progress_cb:
            progress_cb(
                pct,
                f"Identifying speaker boundaries with LLM (window {idx + 1}/{len(windows)})...",
            )
        sys_p, usr_p = _build_segmentation_llm_messages(win, total_duration_sec, len(windows))
        try:
            raw_text, _usage = (
                _call_gemini_api(sys_p, usr_p, key, url, mdl, timeout_sec)
                if prov == "gemini"
                else _call_openai_compatible(sys_p, usr_p, key, url, mdl, timeout_sec)
            )
            parsed = parse_llm_json_response(raw_text)
            items = parsed.get("defenses")
            if not isinstance(items, list):
                raise ValueError("LLM segmentation JSON missing 'defenses' list")
            window_detections.append((win, items))
        except Exception as exc:
            llm_errors.append(f"window {idx + 1}: {exc}")

    if window_detections:
        reconciled = reconcile_window_defenses(
            window_detections,
            total_duration_sec=total_duration_sec,
            segments=segments,
            cfg=config,
        )
        if reconciled:
            if llm_errors:
                warnings.append(
                    f"LLM segmentation failed on {len(llm_errors)}/{len(windows)} window(s): "
                    + "; ".join(llm_errors[:3])
                )
            return {
                "mode": "llm_live",
                "provider": prov,
                "model": mdl,
                "windows_processed": len(window_detections),
                "llm_error": "; ".join(llm_errors) if llm_errors else None,
                "warnings": warnings,
                "segments": reconciled,
            }

    err_msg = "; ".join(llm_errors) if llm_errors else "LLM returned 0 valid defense segments"
    warnings.append(f"LLM segmentation fallback to heuristic detector: {err_msg}")
    fallback = segment_transcript_heuristic(segments, total_duration_sec, config)
    return {
        "mode": "heuristic_fallback_after_error",
        "provider": prov,
        "model": mdl,
        "windows_processed": len(window_detections),
        "llm_error": err_msg,
        "warnings": warnings,
        "segments": fallback,
    }


def cut_defense_clip(
    media_path: str | Path,
    out_path: str | Path,
    start_sec: float,
    end_sec: float,
    *,
    padding_before_sec: float = 0.0,
    padding_after_sec: float = 0.0,
    total_duration_sec: Optional[float] = None,
) -> Path:
    """Cuts [start_sec, end_sec] into a standalone clip using fast lossless ffmpeg stream copy."""
    src = str(media_path)
    dst = Path(out_path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    clip_start = max(0.0, float(start_sec) - max(0.0, float(padding_before_sec)))
    clip_end = float(end_sec) + max(0.0, float(padding_after_sec))
    if total_duration_sec is not None:
        clip_end = min(float(total_duration_sec), clip_end)
    clip_dur = max(1.0, clip_end - clip_start)

    ext = dst.suffix.lower()
    faststart = ["-movflags", "+faststart"] if ext in {".mp4", ".mov", ".m4a"} else []

    cmd_copy = [
        "ffmpeg",
        "-y",
        "-ss", f"{clip_start:.3f}",
        "-t", f"{clip_dur:.3f}",
        "-i", src,
        "-c", "copy",
        "-avoid_negative_ts", "make_zero",
        *faststart,
        str(dst),
        "-loglevel", "error",
    ]
    proc = subprocess.run(cmd_copy, capture_output=True, text=True, check=False)
    if proc.returncode == 0 and dst.is_file() and dst.stat().st_size > 0:
        return dst

    # Fallback: re-encode if container/codec refuses stream copy
    is_audio_only = ext in {".wav", ".mp3", ".m4a"}
    cmd_reencode = [
        "ffmpeg",
        "-y",
        "-ss", f"{clip_start:.3f}",
        "-t", f"{clip_dur:.3f}",
        "-i", src,
    ]
    if is_audio_only:
        cmd_reencode += ["-vn"]
    else:
        cmd_reencode += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-c:a", "aac"]
    cmd_reencode += [*faststart, str(dst), "-loglevel", "error"]
    subprocess.run(cmd_reencode, check=True)
    return dst


def segment_long_recording(
    media_path: str | Path,
    *,
    llm_provider: str = "auto",
    llm_model: Optional[str] = None,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    config: Optional[SegmentationConfig] = None,
    progress_cb: Optional[ProgressCallback] = None,
    cancel_check: Optional[CancelCheck] = None,
) -> Dict[str, Any]:
    """Runs chunked ASR and detects speaker boundaries."""
    cfg = config or SegmentationConfig()
    media_str = str(media_path)

    tr = transcribe_media_chunked(
        media_str,
        cfg=cfg,
        progress_cb=progress_cb,
        cancel_check=cancel_check,
        progress_range=(6, 30),
    )
    seg_out = segment_transcript_with_llm(
        tr["segments"],
        total_duration_sec=float(tr["duration_sec"]),
        provider=llm_provider,
        api_key=api_key,
        base_url=base_url,
        model=llm_model,
        cfg=cfg,
        progress_cb=progress_cb,
        cancel_check=cancel_check,
        progress_range=(30, 38),
    )
    return {
        "source_file": os.path.basename(media_str),
        "total_duration_sec": float(tr["duration_sec"]),
        "detected_language": tr["detected_language"],
        "chunk_duration_sec": cfg.chunk_duration_sec,
        "chunk_overlap_sec": cfg.chunk_overlap_sec,
        "chunks_processed": tr["chunks_processed"],
        "transcript_segments_count": len(tr["segments"]),
        "mode": seg_out["mode"],
        "provider": seg_out["provider"],
        "model": seg_out["model"],
        "windows_processed": seg_out["windows_processed"],
        "llm_error": seg_out["llm_error"],
        "warnings": seg_out["warnings"],
        "defenses": seg_out["segments"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Auto-segment a long multi-speaker defense recording into individual speaker clips."
    )
    parser.add_argument("media_path", help="Path to long video/audio recording")
    parser.add_argument("-o", "--output", default="segmentation_plan.json", help="Output JSON manifest path")
    parser.add_argument("--cut-dir", default=None, help="Optional directory to cut individual speaker clips into")
    parser.add_argument("--chunk-min", type=float, default=10.0, help="Audio chunk size in minutes (default: 10)")
    parser.add_argument("--asr-model", default="large-v3-turbo", help="Whisper ASR model for chunked scan")
    parser.add_argument("--llm-provider", default="auto", help="LLM provider (auto|offline|openrouter|gemini|openai|groq)")
    parser.add_argument("--llm-model", default=None, help="Optional LLM model override")
    args = parser.parse_args()

    cfg = SegmentationConfig(
        chunk_duration_sec=max(60.0, args.chunk_min * 60.0),
        asr_model=args.asr_model,
    )
    plan = segment_long_recording(
        args.media_path,
        llm_provider=args.llm_provider,
        llm_model=args.llm_model,
        config=cfg,
        progress_cb=lambda pct, msg: print(f"[{pct:3d}%] {msg}"),
    )

    if args.cut_dir:
        cut_root = Path(args.cut_dir)
        cut_root.mkdir(parents=True, exist_ok=True)
        ext = Path(args.media_path).suffix or ".mp4"
        for item in plan["defenses"]:
            clip_path = cut_root / f"{item['defense_id']}{ext}"
            cut_defense_clip(
                args.media_path,
                clip_path,
                item["start_sec"],
                item["end_sec"],
                padding_before_sec=cfg.clip_padding_before_sec,
                padding_after_sec=cfg.clip_padding_after_sec,
                total_duration_sec=plan["total_duration_sec"],
            )
            item["clip_path"] = str(clip_path.resolve())
            print(f"Cut {clip_path.name} ({item['start_hms']} - {item['end_hms']})")

    out_path = Path(args.output)
    out_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved segmentation plan ({len(plan['defenses'])} defenses) to {out_path}")


if __name__ == "__main__":
    main()
