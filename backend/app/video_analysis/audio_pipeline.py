"""Audio analysis pipeline for student defense recordings."""

from __future__ import annotations

import gc
import inspect
import os
import re
import subprocess
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

ProgressCallback = Callable[[int, str], None]

# Thresholds calibrated on 23 ITMO NIR defenses (ROC-AUC + Youden's J)
DEFAULT_THRESHOLDS: Dict[str, float] = {
    "wpm_slow": 93.5,
    "wpm_fast": 115.8,
    "fillers_pct": 1.59,
    "pauses_per_min": 0.97,
    "pause_ratio_pct": 3.90,
    "pitch_std_st": 1.80,
    "snr_bad_db": 10.0,
    "rms_quiet_db": -35.0,
    "clipping_bad_pct": 0.50,
    "asr_logprob_bad": -0.75,
    "black_screen_warn_sec": 30.0,
    "rouge2_f1_slide": 0.15,
    "rougeL_f1_slide": 0.30,
    "rougeL_recall_slide": 0.35,
    "avg_rouge2_f1_defense": 0.12,
    "avg_rougeL_f1_defense": 0.20,
    "sec_per_slide_slow": 60.0,
    "sec_per_slide_fast": 12.0,
}

DEFAULT_INITIAL_PROMPT = (
    "Research and thesis defense on machine learning and AI. Terms: pipeline, dataset, features, "
    "cross-validation, baseline, pre-training, fine-tuning, embeddings, transformer, LLM, LoRA, "
    "TabPFN, SMOTE, CTGAN, TVAE, TabDDPM, Optuna, Wasserstein, PyTorch, ClearML, AutoML, RMSE, F1."
)

QA_CUE_PATTERNS = [
    r"спасибо за внимание",
    r"готов(а)? (ответить|выслушать|к вопросам)",
    r"жду ваших? вопросов",
    r"спасибо за (презентацию|доклад|выступление)",
    r"(можно|давайте) задавать вопросы",
    r"переходим к вопросам",
    r"есть ли (какие-то )?вопросы",
    r"у меня (на этом )?вс[её]",
    r"thank you for (your )?attention",
    r"(ready|open|happy) (for|to answer|to take) (any )?questions",
    r"any questions",
]

FILLED_PAUSES = {
    "ээ", "эээ", "аа", "ааа", "мм", "ммм", "эм", "эмм", "ам",
    "uh", "um", "umm", "er", "erm", "hmm",
}

SINGLE_FILLERS = {
    "ну", "типа", "короче", "собственно", "значит", "блин", "какбы",
    "like", "basically", "actually", "literally", "well",
}

MULTIWORD_FILLERS = [
    "как бы", "грубо говоря", "так сказать", "скажем так",
    "на самом деле", "в принципе", "в целом", "ну то есть",
    "то есть", "вот это вот", "в общем", "ну вот", "короче говоря",
    "собственно говоря", "you know", "i mean", "sort of", "kind of",
]

_RU_SUFFIXES = (
    "иями", "ями", "ами", "иях", "иям", "ием", "ого", "его", "ому", "ему",
    "ыми", "ими", "ова", "ева", "ала", "али", "ать", "ять", "ить", "еть",
    "ость", "ение", "ание", "ения", "ания", "ией", "ою", "ею",
    "ов", "ев", "ей", "ам", "ям", "ах", "ях", "ом", "ем", "ой",
    "ых", "их", "ым", "им", "ую", "юю", "ая", "яя", "ое", "ее", "ые", "ие",
    "ия", "ий", "ый", "ка", "ки", "ку", "ке",
    "а", "я", "о", "е", "ы", "и", "у", "ю", "ь",
)
_EN_SUFFIXES = ("ation", "ment", "ness", "ing", "ied", "ies", "ed", "es", "ly", "s")


@dataclass
class AudioPipelineConfig:
    asr_model: str = "large-v3-turbo"
    diarizer: str = "ecapa"  # "ecapa" or "pyannote"
    hf_token: Optional[str] = None
    vad_threshold: float = 0.50
    min_pause_sec: float = 1.50
    ecapa_similarity_threshold: float = 0.45
    initial_prompt: str = DEFAULT_INITIAL_PROMPT
    thresholds: Dict[str, float] = field(default_factory=lambda: dict(DEFAULT_THRESHOLDS))
    language_hint: Optional[str] = None


def tokenize_words(text: str) -> List[str]:
    clean = re.sub(r"[^\w\s-]", " ", text.lower())
    clean = re.sub(r"\s+", " ", clean).strip()
    return [w for w in clean.split() if re.search(r"[а-яёa-z0-9]", w)]


def count_fillers_and_repeats(text: str) -> Dict[str, Any]:
    words = tokenize_words(text)
    n_words = len(words)
    if n_words == 0:
        return {
            "total_words": 0,
            "filled_pauses_count": 0,
            "discourse_fillers_count": 0,
            "fillers_total": 0,
            "fillers_percent": 0.0,
            "repeats_1gram": 0,
            "repeats_2gram": 0,
            "repeats_total": 0,
        }

    masked = " " + " ".join(words) + " "
    multi_count = 0
    for phrase in MULTIWORD_FILLERS:
        pat = rf"(?<!\w){re.escape(phrase)}(?!\w)"
        matches = re.findall(pat, masked)
        multi_count += len(matches)
        if matches:
            masked = re.sub(pat, " __FILLER__ ", masked)

    rem_words = masked.split()
    filled_count = sum(1 for w in rem_words if w in FILLED_PAUSES)
    single_count = sum(1 for w in rem_words if w in SINGLE_FILLERS)
    discourse_count = single_count + multi_count
    total_fillers = filled_count + discourse_count

    rep_1 = sum(1 for i in range(n_words - 1) if words[i] == words[i + 1] and len(words[i]) > 1)
    rep_2 = sum(
        1 for i in range(n_words - 3)
        if words[i] == words[i + 2] and words[i + 1] == words[i + 3] and words[i] != words[i + 1]
    )

    return {
        "total_words": n_words,
        "filled_pauses_count": filled_count,
        "discourse_fillers_count": discourse_count,
        "fillers_total": total_fillers,
        "fillers_percent": round((total_fillers / n_words) * 100.0, 2),
        "repeats_1gram": rep_1,
        "repeats_2gram": rep_2,
        "repeats_total": rep_1 + rep_2,
    }


def detect_asr_hallucinations(segments: List[Dict[str, Any]]) -> int:
    hallucinations = 0
    streak = 1
    for i in range(1, len(segments)):
        prev_t = re.sub(r"[^\w]", "", segments[i - 1]["text"].lower())
        curr_t = re.sub(r"[^\w]", "", segments[i]["text"].lower())
        if curr_t and curr_t == prev_t:
            streak += 1
            if streak >= 3:
                hallucinations += 1
        else:
            streak = 1
    return hallucinations


def suggest_qa_start(segments: List[Dict[str, Any]], duration_sec: float) -> Tuple[float, str]:
    for seg in segments:
        if seg["start"] < 90.0 or seg["start"] > duration_sec - 15.0:
            continue
        txt = seg["text"].lower()
        for pat in QA_CUE_PATTERNS:
            if re.search(pat, txt):
                return round(float(seg["end"]), 2), "auto_cue"
    return round(duration_sec * 0.60, 2), "fallback_60pct"


def build_initial_prompt(base_prompt: str, slide_terms: Optional[List[str]] = None) -> str:
    if not slide_terms:
        return base_prompt
    uniq: List[str] = []
    seen = set()
    for term in slide_terms:
        clean_t = str(term).strip()
        if clean_t and clean_t.lower() not in seen:
            seen.add(clean_t.lower())
            uniq.append(clean_t)
    if not uniq:
        return base_prompt
    return f"{base_prompt} Presentation terms: {', '.join(uniq[:40])}."


def stem_token_ru_en(tok: str) -> str:
    if len(tok) <= 4 or tok.isdigit():
        return tok
    if "а" <= tok[0] <= "я":
        for suf in _RU_SUFFIXES:
            if tok.endswith(suf) and len(tok) - len(suf) >= 4:
                return tok[:-len(suf)]
    elif "a" <= tok[0] <= "z":
        for suf in _EN_SUFFIXES:
            if tok.endswith(suf) and len(tok) - len(suf) >= 4:
                return tok[:-len(suf)]
    return tok


def tokenize_rouge(text: str, stem: bool = False) -> List[str]:
    norm = str(text or "").lower().replace("ё", "е")
    tokens = re.findall(r"[а-яa-z0-9]+", norm)
    if stem:
        return [stem_token_ru_en(t) for t in tokens]
    return tokens


def compute_rouge_n(
    reference_text: str,
    hypothesis_text: str,
    n: int = 1,
    min_ref_tokens: int = 5,
    stem: bool = False,
) -> Dict[str, float]:
    ref_tokens = tokenize_rouge(reference_text, stem=stem)
    hyp_tokens = tokenize_rouge(hypothesis_text, stem=stem)
    if n < 1 or len(ref_tokens) < max(min_ref_tokens, n) or len(hyp_tokens) < n:
        return {"precision": 0.0, "recall": 0.0, "f1": 0.0}

    ref_ngrams = Counter(tuple(ref_tokens[i:i + n]) for i in range(len(ref_tokens) - n + 1))
    hyp_ngrams = Counter(tuple(hyp_tokens[i:i + n]) for i in range(len(hyp_tokens) - n + 1))

    overlap = sum((ref_ngrams & hyp_ngrams).values())
    ref_total = sum(ref_ngrams.values())
    hyp_total = sum(hyp_ngrams.values())

    recall = overlap / ref_total if ref_total > 0 else 0.0
    precision = overlap / hyp_total if hyp_total > 0 else 0.0
    f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
    }


def _lcs_length(seq_a: List[str], seq_b: List[str]) -> int:
    if len(seq_a) < len(seq_b):
        seq_a, seq_b = seq_b, seq_a
    prev = [0] * (len(seq_b) + 1)
    for tok_a in seq_a:
        curr = [0] * (len(seq_b) + 1)
        for j, tok_b in enumerate(seq_b, 1):
            if tok_a == tok_b:
                curr[j] = prev[j - 1] + 1
            else:
                curr[j] = curr[j - 1] if curr[j - 1] >= prev[j] else prev[j]
        prev = curr
    return prev[-1]


def compute_rouge_l(
    reference_text: str,
    hypothesis_text: str,
    min_ref_tokens: int = 5,
    max_tokens: int = 1500,
    stem: bool = False,
) -> Dict[str, float]:
    ref_tokens = tokenize_rouge(reference_text, stem=stem)[:max_tokens]
    hyp_tokens = tokenize_rouge(hypothesis_text, stem=stem)[:max_tokens]
    if len(ref_tokens) < min_ref_tokens or len(hyp_tokens) == 0:
        return {"precision": 0.0, "recall": 0.0, "f1": 0.0}

    lcs = _lcs_length(ref_tokens, hyp_tokens)
    recall = lcs / len(ref_tokens)
    precision = lcs / len(hyp_tokens)
    f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
    }


def compute_slide_rouge_metrics(slide_text: str, speech_text: str) -> Dict[str, Any]:
    slide_toks = tokenize_rouge(slide_text, stem=False)
    speech_toks = tokenize_rouge(speech_text, stem=False)
    r1 = compute_rouge_n(slide_text, speech_text, n=1, stem=False)
    r2 = compute_rouge_n(slide_text, speech_text, n=2, stem=False)
    rl = compute_rouge_l(slide_text, speech_text, stem=False)
    r2_s = compute_rouge_n(slide_text, speech_text, n=2, stem=True)
    rl_s = compute_rouge_l(slide_text, speech_text, stem=True)
    elab = round(len(speech_toks) / len(slide_toks), 2) if len(slide_toks) >= 5 else 0.0
    return {
        "is_text_slide": len(slide_toks) >= 10,
        "speech_tokens": len(speech_toks),
        "elaboration_ratio": elab,
        "rouge1_f1": r1["f1"],
        "rouge1_recall": r1["recall"],
        "rouge1_precision": r1["precision"],
        "rouge2_f1": r2["f1"],
        "rouge2_recall": r2["recall"],
        "rouge2_precision": r2["precision"],
        "rougeL_f1": rl["f1"],
        "rougeL_recall": rl["recall"],
        "rougeL_precision": rl["precision"],
        "rouge2_stem_f1": r2_s["f1"],
        "rougeL_stem_f1": rl_s["f1"],
        "rougeL_stem_recall": rl_s["recall"],
    }


def evaluate_criteria_signals(
    audio_quality: Dict[str, Any],
    speech_metrics: Dict[str, Any],
    qa_metrics: Dict[str, Any],
    thresholds: Optional[Dict[str, float]] = None,
    slide_metrics: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Splits audio and slide signals into tech_filter, core_signals, and soft_tips."""
    thr = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    tech_filter: List[Dict[str, Any]] = []
    core_signals: List[Dict[str, Any]] = []
    soft_tips: List[Dict[str, Any]] = []

    snr = audio_quality.get("snr_db")
    if snr is not None and snr < thr["snr_bad_db"]:
        tech_filter.append({
            "code": "low_snr",
            "message": f"High background noise (SNR {snr} dB < {thr['snr_bad_db']} dB)",
        })
    if audio_quality.get("rms_db", 0.0) < thr["rms_quiet_db"]:
        tech_filter.append({
            "code": "quiet_mic",
            "message": f"Microphone volume is too low ({audio_quality['rms_db']} dBFS)",
        })
    if audio_quality.get("clipping_rate_pct", 0.0) > thr["clipping_bad_pct"]:
        tech_filter.append({
            "code": "audio_clipping",
            "message": f"Audio clipping detected ({audio_quality['clipping_rate_pct']}%)",
        })
    asr_lp = audio_quality.get("asr_avg_logprob")
    if asr_lp is not None and asr_lp < thr["asr_logprob_bad"]:
        tech_filter.append({
            "code": "low_asr_confidence",
            "message": "Low speech intelligibility; transcript may contain errors",
        })

    if slide_metrics:
        black_sec = slide_metrics.get("black_screen_sec") or 0.0
        if black_sec > thr["black_screen_warn_sec"]:
            tech_filter.append({
                "code": "long_black_screen",
                "message": f"Screen share missing or black screen for {round(black_sec, 1)} s",
            })

    pitch = speech_metrics.get("pitch_std_semitones")
    wpm_ratio = qa_metrics.get("wpm_ratio_qa_vs_pres")
    if pitch is not None and pitch < thr["pitch_std_st"]:
        core_signals.append({
            "code": "possible_reading_from_notes",
            "severity": "medium",
            "message": f"Low pitch variation ({pitch} semitones); possible monotone reading from notes",
        })
    if slide_metrics:
        avg_r2 = slide_metrics.get("avg_rouge2_f1")
        avg_rl = slide_metrics.get("avg_rougeL_f1")
        high_read_cnt = slide_metrics.get("high_rouge_read_slides") or 0
        if (
            (avg_r2 is not None and avg_r2 >= thr["avg_rouge2_f1_defense"])
            or (avg_rl is not None and avg_rl >= thr["avg_rougeL_f1_defense"])
            or high_read_cnt >= 2
        ):
            core_signals.append({
                "code": "verbatim_reading_from_slides",
                "severity": "medium",
                "message": (
                    f"High speech-slide similarity (ROUGE-2 F1={avg_r2}, ROUGE-L F1={avg_rl}, "
                    f"flagged slides={high_read_cnt}); possible reading from slides"
                ),
            })
    if qa_metrics.get("avg_answer_latency_sec") is not None and qa_metrics["avg_answer_latency_sec"] > 5.0:
        core_signals.append({
            "code": "high_qa_answer_latency",
            "severity": "medium",
            "message": f"Long average pause before Q&A answers ({qa_metrics['avg_answer_latency_sec']} s)",
        })
    if wpm_ratio is not None and wpm_ratio < 0.70:
        core_signals.append({
            "code": "qa_tempo_drop",
            "severity": "low",
            "message": f"Speaking rate drops noticeably in Q&A compared to presentation (ratio {wpm_ratio})",
        })

    wpm = speech_metrics.get("speech_rate_wpm", 0.0)
    if 0 < wpm < thr["wpm_slow"]:
        soft_tips.append({
            "code": "slow_tempo",
            "affects_grade": False,
            "message": f"Speaking rate below comfort zone ({wpm} WPM < {thr['wpm_slow']})",
            "recommendation": "Try speaking slightly faster to keep the presentation engaging.",
        })
    elif wpm > thr["wpm_fast"]:
        soft_tips.append({
            "code": "fast_tempo",
            "affects_grade": False,
            "message": f"Fast speaking rate ({wpm} WPM > {thr['wpm_fast']})",
            "recommendation": "Add short pauses around key takeaways so the committee can follow the slides.",
        })

    fillers_pct = speech_metrics.get("fillers_percent", 0.0)
    if fillers_pct > thr["fillers_pct"]:
        soft_tips.append({
            "code": "high_fillers",
            "affects_grade": False,
            "message": f"Noticeable filler word rate ({fillers_pct}% > {thr['fillers_pct']}%)",
            "recommendation": "Replace repeated discourse fillers with brief pauses.",
        })

    ppm = speech_metrics.get("pauses_per_min", 0.0)
    pratio = speech_metrics.get("pause_ratio_pct", 0.0)
    if ppm > thr["pauses_per_min"] or pratio > thr["pause_ratio_pct"]:
        soft_tips.append({
            "code": "frequent_pauses",
            "affects_grade": False,
            "message": f"Frequent or long pauses >= 1.5s ({ppm}/min, {pratio}% of presentation)",
            "recommendation": "Rehearsing transitions between slides helps avoid long pauses.",
        })

    if slide_metrics:
        overloaded = slide_metrics.get("overloaded_slides") or 0
        if overloaded > 0:
            soft_tips.append({
                "code": "overloaded_slides",
                "affects_grade": False,
                "message": f"{overloaded} text-dense slide(s) detected (>=110 words or >=80 words shown <35s)",
                "recommendation": "Condense dense text blocks into concise bullet points or diagrams.",
            })
        sps = slide_metrics.get("sec_per_slide")
        if sps is not None and sps > thr["sec_per_slide_slow"]:
            soft_tips.append({
                "code": "slow_slide_pacing",
                "affects_grade": False,
                "message": f"Long average time per slide ({sps} s > {thr['sec_per_slide_slow']} s)",
                "recommendation": "Split long explanations across two slides.",
            })
        elif sps is not None and 0 < sps < thr["sec_per_slide_fast"]:
            soft_tips.append({
                "code": "fast_slide_pacing",
                "affects_grade": False,
                "message": f"Rapid slide switching ({sps} s/slide < {thr['sec_per_slide_fast']} s)",
                "recommendation": "Leave figures and tables on screen a bit longer.",
            })

    return {
        "bad_audio_flag": any(
            item["code"] in {"low_snr", "quiet_mic", "audio_clipping", "low_asr_confidence"}
            for item in tech_filter
        ),
        "tech_filter": tech_filter,
        "core_signals": core_signals,
        "soft_tips": soft_tips,
    }


def align_transcript_with_slides(
    audio_result: Dict[str, Any],
    slides_timeline: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    pauses = audio_result.get("pauses", [])

    def match_slide(seg_start: float, seg_end: float) -> Tuple[Optional[int], str]:
        best_slide = None
        best_ov = 0.0
        for sl in slides_timeline:
            s0 = float(sl.get("start", 0.0))
            s1 = float(sl.get("end", s0))
            ov = min(seg_end, s1) - max(seg_start, s0)
            if ov > best_ov:
                best_ov = ov
                best_slide = sl
        if best_slide is None:
            return None, ""
        return best_slide.get("slide_number"), str(best_slide.get("slide_description", ""))

    def pause_after(seg_end: float) -> float:
        for p in pauses:
            if abs(float(p["start"]) - seg_end) <= 1.0:
                return round(float(p["duration"]), 2)
        return 0.0

    unified: List[Dict[str, Any]] = []

    for seg in audio_result.get("presentation_transcript", []):
        s0, s1 = float(seg["start"]), float(seg["end"])
        slide_num, slide_desc = match_slide(s0, s1)
        unified.append({
            "start": round(s0, 2),
            "end": round(s1, 2),
            "text": seg["text"],
            "slide_number": slide_num,
            "slide_description": slide_desc,
            "speaker_id": "student",
            "section": "presentation",
            "pauses_after_sec": pause_after(s1),
        })

    for seg in audio_result.get("qa_dialogue", []):
        s0, s1 = float(seg["start"]), float(seg["end"])
        slide_num, slide_desc = match_slide(s0, s1)
        role = str(seg.get("role", "unknown")).lower()
        unified.append({
            "start": round(s0, 2),
            "end": round(s1, 2),
            "text": seg["text"],
            "slide_number": slide_num,
            "slide_description": slide_desc,
            "speaker_id": role,
            "section": "qa",
            "pauses_after_sec": pause_after(s1),
        })

    unified.sort(key=lambda item: item["start"])
    return unified


def extract_wav(
    media_path: str,
    out_wav: str,
    start_time: Optional[str] = None,
    end_time: Optional[str] = None,
) -> str:
    cmd = ["ffmpeg", "-y", "-i", media_path]
    if start_time:
        cmd += ["-ss", str(start_time)]
    if end_time:
        cmd += ["-to", str(end_time)]
    cmd += ["-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", out_wav, "-loglevel", "error"]
    subprocess.run(cmd, check=True)
    return out_wav


def is_tinyasr_model(asr_model: Optional[str]) -> bool:
    name = (asr_model or "").strip().lower()
    return name == "tinyasr" or name.startswith(("tinyasr:", "tinyasr/"))


def parse_tinyasr_pack(asr_model: Optional[str]) -> str:
    name = (asr_model or "").strip()
    low = name.lower()
    if low.startswith("tinyasr:"):
        pack = name.split(":", 1)[1].strip()
        return pack or "en-ru-uk"
    if low.startswith("tinyasr/"):
        pack = name.split("/", 1)[1].strip()
        return pack or "en-ru-uk"
    return "en-ru-uk"


def _detect_language_from_text(text: str, hint: Optional[str] = None) -> str:
    if hint:
        return hint
    cyr = len(re.findall(r"[а-яё]", text.lower()))
    lat = len(re.findall(r"[a-z]", text.lower()))
    if lat > cyr and lat > 0:
        return "en"
    return "ru"


def group_words_into_segments(
    words: List[Any],
    *,
    fallback_text: str = "",
    duration_sec: float = 0.0,
    max_gap_sec: float = 1.2,
    max_seg_sec: float = 12.0,
    max_words: int = 28,
) -> List[Dict[str, Any]]:
    """Groups word-level timestamps from TinyASR into sentence-like segments."""
    norm_words: List[Tuple[float, float, str]] = []
    for w in words or []:
        if isinstance(w, dict):
            tok = str(w.get("text", "")).strip()
            st = float(w.get("start", 0.0))
            en = float(w.get("end", st))
        else:
            tok = str(getattr(w, "text", "")).strip()
            st = float(getattr(w, "start", 0.0))
            en = float(getattr(w, "end", st))
        if tok:
            norm_words.append((st, max(st, en), tok))

    if not norm_words:
        txt = (fallback_text or "").strip()
        if not txt:
            return []
        return [{
            "start": 0.0,
            "end": round(max(0.0, float(duration_sec)), 2),
            "text": txt,
            "avg_logprob": None,
            "no_speech_prob": None,
            "compression_ratio": None,
        }]

    segments: List[Dict[str, Any]] = []
    buf: List[Tuple[float, float, str]] = []

    def flush() -> None:
        if not buf:
            return
        text = re.sub(r"\s+([,.;:!?])", r"\1", " ".join(w[2] for w in buf)).strip()
        if text:
            segments.append({
                "start": round(buf[0][0], 2),
                "end": round(buf[-1][1], 2),
                "text": text,
                "avg_logprob": None,
                "no_speech_prob": None,
                "compression_ratio": None,
            })
        buf.clear()

    for st, en, tok in norm_words:
        if buf:
            gap = st - buf[-1][1]
            span = en - buf[0][0]
            if gap >= max_gap_sec or span >= max_seg_sec or len(buf) >= max_words:
                flush()
        buf.append((st, en, tok))
        if tok[-1] in ".!?":
            flush()
    flush()
    return segments


def _load_tinyasr_model(pack: str):
    try:
        from tinyasr import Model
    except ImportError as exc:
        raise RuntimeError(
            "TinyASR is not installed. Install with: pip install --only-binary=:all: tinyasr "
            "(CPU-only, ~34 MB, requires Python 3.12+)."
        ) from exc

    threads = max(1, os.cpu_count() or 2)
    candidates = [pack] if pack != "en-ru-uk" else ["en-ru-uk", "ru"]
    last_err: Optional[Exception] = None
    for cand in candidates:
        try:
            return Model(cand, threads=threads), cand
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"Failed to load TinyASR pack '{pack}': {last_err}") from last_err


def _transcribe_wav_tinyasr(
    wav_path: str,
    cfg: AudioPipelineConfig,
    preloaded_model: Any = None,
) -> Dict[str, Any]:
    import soundfile as sf

    pack = parse_tinyasr_pack(cfg.asr_model)
    owns_model = preloaded_model is None
    model = preloaded_model
    loaded_pack = pack
    if owns_model:
        model, loaded_pack = _load_tinyasr_model(pack)

    try:
        duration = float(sf.info(wav_path).duration)
        if cfg.language_hint:
            res = model.transcribe(wav_path, language=cfg.language_hint)
        else:
            try:
                res = model.transcribe(wav_path)
            except TypeError:
                res = model.transcribe(wav_path, language="ru")

        full_text = (getattr(res, "text", "") or "").strip()
        words = getattr(res, "words", None) or []
        segments = group_words_into_segments(
            words,
            fallback_text=full_text,
            duration_sec=duration,
        )
        detected_lang = getattr(res, "language", None) or _detect_language_from_text(
            full_text, hint=cfg.language_hint
        )
        return {
            "model": f"tinyasr:{loaded_pack}",
            "detected_language": str(detected_lang),
            "language_probability": None,
            "duration_sec": round(duration, 2),
            "segments": segments,
        }
    finally:
        if owns_model and model is not None:
            del model
            gc.collect()


def _transcribe_wav(
    wav_path: str,
    cfg: AudioPipelineConfig,
    slide_terms: Optional[List[str]] = None,
) -> Dict[str, Any]:
    if is_tinyasr_model(cfg.asr_model):
        return _transcribe_wav_tinyasr(wav_path, cfg)

    import torch
    from faster_whisper import WhisperModel

    device = "cuda" if torch.cuda.is_available() else "cpu"
    compute_type = "float16" if device == "cuda" else "int8"
    model = WhisperModel(cfg.asr_model, device=device, compute_type=compute_type)
    try:
        sig_params = inspect.signature(model.transcribe).parameters

        prompt = build_initial_prompt(cfg.initial_prompt, slide_terms)
        kwargs: Dict[str, Any] = dict(
            language=cfg.language_hint,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 500},
            word_timestamps=True,
            condition_on_previous_text=False,
            no_speech_threshold=0.6,
            compression_ratio_threshold=2.4,
            log_prob_threshold=-1.0,
            beam_size=5,
            initial_prompt=prompt,
        )
        if "hallucination_silence_threshold" in sig_params:
            kwargs["hallucination_silence_threshold"] = 2.0
        if cfg.language_hint is None and "multilingual" in sig_params:
            kwargs["multilingual"] = True

        segs_gen, info = model.transcribe(wav_path, **kwargs)
        segments = []
        for s in segs_gen:
            segments.append({
                "start": round(float(s.start), 2),
                "end": round(float(s.end), 2),
                "text": s.text.strip(),
                "avg_logprob": round(float(s.avg_logprob), 3),
                "no_speech_prob": round(float(s.no_speech_prob), 3),
                "compression_ratio": round(float(s.compression_ratio), 3),
            })

        return {
            "model": cfg.asr_model,
            "detected_language": info.language,
            "language_probability": round(float(info.language_probability), 3),
            "duration_sec": round(float(info.duration), 2),
            "segments": segments,
        }
    finally:
        del model
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()


def _analyze_acoustics(
    wav_path: str,
    qa_start_sec: float,
    cfg: AudioPipelineConfig,
    sr: int = 16000,
) -> Dict[str, Any]:
    import librosa
    import numpy as np
    import soundfile as sf
    from silero_vad import get_speech_timestamps, load_silero_vad, read_audio

    audio, file_sr = sf.read(wav_path)
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    if file_sr != sr:
        audio = librosa.resample(audio.astype(np.float32), orig_sr=file_sr, target_sr=sr)
    audio = audio.astype(np.float32)
    total_dur = len(audio) / sr

    vad_model = load_silero_vad()
    wav_tensor = read_audio(wav_path, sampling_rate=sr)
    speech_ts = get_speech_timestamps(
        wav_tensor, vad_model, return_seconds=True, threshold=cfg.vad_threshold
    )

    pres_end_sample = int(min(qa_start_sec, total_dur) * sr)
    pres_audio = audio[:pres_end_sample] if pres_end_sample > sr else audio

    speech_mask = np.zeros(len(pres_audio), dtype=bool)
    pres_speech_segs = []
    qa_speech_segs = []
    for seg in speech_ts:
        if seg["start"] < qa_start_sec:
            s0 = max(0, int(seg["start"] * sr))
            s1 = min(len(pres_audio), int(min(seg["end"], qa_start_sec) * sr))
            if s1 > s0:
                speech_mask[s0:s1] = True
                pres_speech_segs.append({"start": seg["start"], "end": min(seg["end"], qa_start_sec)})
        else:
            qa_speech_segs.append({"start": seg["start"], "end": seg["end"]})

    speech_samples = pres_audio[speech_mask] if speech_mask.any() else pres_audio
    noise_samples = pres_audio[~speech_mask] if (~speech_mask).sum() > sr // 2 else np.array([])
    speech_rms = float(np.sqrt(np.mean(speech_samples ** 2) + 1e-12))
    rms_db = round(20.0 * np.log10(speech_rms + 1e-12), 2)

    snr_db = None
    if len(noise_samples) > sr // 2:
        frame_len = int(0.1 * sr)
        n_frames = len(noise_samples) // frame_len
        if n_frames >= 5:
            frames = noise_samples[:n_frames * frame_len].reshape(n_frames, frame_len)
            frame_rms = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12)
            noise_rms = float(np.percentile(frame_rms, 20))
        else:
            noise_rms = float(np.sqrt(np.mean(noise_samples ** 2) + 1e-12))
        snr_db = round(20.0 * np.log10(speech_rms / (noise_rms + 1e-12)), 2)

    clipping_rate_pct = round(float(np.mean(np.abs(pres_audio) >= 0.99)) * 100.0, 4)

    all_pauses = []
    for i in range(len(speech_ts) - 1):
        p_start = round(speech_ts[i]["end"], 2)
        p_end = round(speech_ts[i + 1]["start"], 2)
        p_dur = round(p_end - p_start, 2)
        if p_dur >= cfg.min_pause_sec:
            all_pauses.append({
                "start": p_start,
                "end": p_end,
                "duration": p_dur,
                "section": "presentation" if p_end <= qa_start_sec else "qa",
            })

    pres_pauses = [p for p in all_pauses if p["section"] == "presentation"]
    pure_speech_sec = round(sum(s["end"] - s["start"] for s in pres_speech_segs), 2)
    active_start = pres_speech_segs[0]["start"] if pres_speech_segs else 0.0
    active_end = pres_speech_segs[-1]["end"] if pres_speech_segs else qa_start_sec
    active_dur = max(1.0, round(active_end - active_start, 2))

    # Sample up to 60s from the middle of the presentation for pitch/loudness stats
    sample_chunks, acc = [], 0.0
    mid_segs = pres_speech_segs[len(pres_speech_segs) // 6 : max(1, 5 * len(pres_speech_segs) // 6)]
    for seg in (mid_segs or pres_speech_segs):
        s0, s1 = int(seg["start"] * sr), int(seg["end"] * sr)
        sample_chunks.append(pres_audio[s0:s1])
        acc += (s1 - s0) / sr
        if acc >= 60.0:
            break

    pitch_std_st, loudness_std_db = None, None
    if sample_chunks:
        voiced = np.concatenate(sample_chunks)
        if len(voiced) > sr * 3:
            f0, _, _ = librosa.pyin(voiced, fmin=70, fmax=400, sr=sr, frame_length=1024, hop_length=256)
            valid_f0 = f0[~np.isnan(f0)]
            if len(valid_f0) > 20:
                semitones = 12.0 * np.log2(valid_f0 / np.median(valid_f0))
                lo, hi = np.percentile(semitones, [5, 95])
                trimmed = semitones[(semitones >= lo) & (semitones <= hi)]
                pitch_std_st = round(float(np.std(trimmed)), 2)
            rms_frames = librosa.feature.rms(y=voiced, frame_length=1024, hop_length=256)[0]
            loudness_std_db = round(float(np.std(20.0 * np.log10(rms_frames + 1e-9))), 2)

    return {
        "audio": audio,
        "sr": sr,
        "total_duration_sec": round(total_dur, 2),
        "active_pres_start_sec": round(active_start, 2),
        "active_pres_duration_sec": active_dur,
        "pure_speech_sec": pure_speech_sec,
        "pres_speech_segs": pres_speech_segs,
        "qa_speech_segs": qa_speech_segs,
        "audio_quality": {
            "snr_db": snr_db,
            "rms_db": rms_db,
            "clipping_rate_pct": clipping_rate_pct,
        },
        "prosody": {
            "pitch_std_semitones": pitch_std_st,
            "loudness_std_db": loudness_std_db,
        },
        "pauses": all_pauses,
        "pres_pauses": pres_pauses,
    }


def _diarize_qa(
    ac: Dict[str, Any],
    qa_start_sec: float,
    cfg: AudioPipelineConfig,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    import numpy as np
    import soundfile as sf
    import torch
    import torch.nn.functional as F

    audio, sr = ac["audio"], ac["sr"]
    qa_sample = int(qa_start_sec * sr)
    if qa_sample >= len(audio) - sr * 3:
        return [], {}

    # 45s student voice anchor from the presentation
    pres_segs = ac["pres_speech_segs"]
    anchor_chunks, acc = [], 0.0
    mid = pres_segs[len(pres_segs) // 5 : max(1, 4 * len(pres_segs) // 5)]
    for seg in (mid or pres_segs):
        s0, s1 = int(seg["start"] * sr), int(seg["end"] * sr)
        anchor_chunks.append(audio[s0:s1])
        acc += (s1 - s0) / sr
        if acc >= 45.0:
            break
    anchor_audio = np.concatenate(anchor_chunks) if anchor_chunks else audio[:min(qa_sample, 45 * sr)]

    device = "cuda" if torch.cuda.is_available() else "cpu"
    qa_turns: List[Dict[str, Any]] = []

    if cfg.diarizer == "pyannote":
        from pyannote.audio import Pipeline

        token = cfg.hf_token or os.environ.get("HF_TOKEN")
        diar = Pipeline.from_pretrained("pyannote/speaker-diarization-3.1", token=token)
        if device == "cuda":
            diar.to(torch.device("cuda"))

        anchor_len = len(anchor_audio) / sr
        gap_sec = 2.0
        combined = np.concatenate([anchor_audio, np.zeros(int(gap_sec * sr), dtype=np.float32), audio[qa_sample:]])
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            tmp_path = tf.name
        try:
            sf.write(tmp_path, combined, sr)
            out = diar(tmp_path)
            ann = getattr(out, "speaker_diarization", out)
            anchor_durs: Dict[str, float] = {}
            raw = []
            for turn, _, spk in ann.itertracks(yield_label=True):
                raw.append((turn.start, turn.end, spk))
                if turn.start < anchor_len:
                    ov = min(turn.end, anchor_len) - max(turn.start, 0.0)
                    if ov > 0:
                        anchor_durs[spk] = anchor_durs.get(spk, 0.0) + ov
            st_id = max(anchor_durs, key=anchor_durs.get) if anchor_durs else None
            role_map: Dict[str, str] = {}
            comm_i = 1
            offset = anchor_len + gap_sec
            for t0_s, t1_s, spk in raw:
                if t1_s <= offset:
                    continue
                if spk not in role_map:
                    if spk == st_id:
                        role_map[spk] = "STUDENT"
                    else:
                        role_map[spk] = f"COMMITTEE_{comm_i}"
                        comm_i += 1
                rs = round(max(0.0, t0_s - offset) + qa_start_sec, 2)
                re_ = round(max(0.0, t1_s - offset) + qa_start_sec, 2)
                if re_ > rs:
                    qa_turns.append({"start": rs, "end": re_, "role": role_map[spk]})
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            del diar
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
    else:
        from speechbrain.inference.speaker import EncoderClassifier

        ecapa = EncoderClassifier.from_hparams(
            source="speechbrain/spkrec-ecapa-voxceleb",
            run_opts={"device": device},
        )
        try:
            with torch.no_grad():
                anc_t = torch.tensor(anchor_audio, dtype=torch.float32).unsqueeze(0).to(device)
                anc_emb = F.normalize(ecapa.encode_batch(anc_t).squeeze(), dim=-1)
                for seg in ac["qa_speech_segs"]:
                    s0, s1 = int(seg["start"] * sr), int(seg["end"] * sr)
                    chunk = audio[s0:s1]
                    if len(chunk) < int(0.4 * sr):
                        continue
                    seg_t = torch.tensor(chunk, dtype=torch.float32).unsqueeze(0).to(device)
                    seg_emb = F.normalize(ecapa.encode_batch(seg_t).squeeze(), dim=-1)
                    sim = float(torch.dot(anc_emb, seg_emb).item())
                    qa_turns.append({
                        "start": round(float(seg["start"]), 2),
                        "end": round(float(seg["end"]), 2),
                        "role": "STUDENT" if sim >= cfg.ecapa_similarity_threshold else "COMMITTEE",
                        "cosine_sim": round(sim, 3),
                    })
        finally:
            del ecapa
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()

    st_sec = round(sum(t["end"] - t["start"] for t in qa_turns if t["role"] == "STUDENT"), 2)
    tot_sec = sum(t["end"] - t["start"] for t in qa_turns)
    latencies = []
    for i in range(len(qa_turns) - 1):
        cur_t, nxt_t = qa_turns[i], qa_turns[i + 1]
        if cur_t["role"].startswith("COMMITTEE") and nxt_t["role"] == "STUDENT":
            if (cur_t["end"] - cur_t["start"]) >= 1.5:
                gap = nxt_t["start"] - cur_t["end"]
                if -0.2 <= gap <= 15.0:
                    latencies.append(max(0.0, round(gap, 2)))

    qa_stats = {
        "diarizer_used": cfg.diarizer,
        "qa_turns_count": len(qa_turns),
        "student_qa_speech_sec": st_sec,
        "student_qa_share_pct": round(100.0 * st_sec / tot_sec, 1) if tot_sec > 0 else 0.0,
        "avg_answer_latency_sec": round(float(np.mean(latencies)), 2) if latencies else None,
        "max_answer_latency_sec": round(float(np.max(latencies)), 2) if latencies else None,
        "answered_questions_est": len(latencies),
    }
    return qa_turns, qa_stats


def analyze_defense_audio(
    media_path: str,
    qa_start_sec: Optional[float] = None,
    config: Optional[AudioPipelineConfig] = None,
    slide_terms: Optional[List[str]] = None,
    slides_timeline: Optional[List[Dict[str, Any]]] = None,
    progress_cb: Optional[ProgressCallback] = None,
) -> Dict[str, Any]:
    """Processes one defense recording and returns audio/speech/Q&A metrics."""
    import numpy as np

    cfg = config or AudioPipelineConfig()
    tmp_wav = None

    def notify(pct: int, msg: str) -> None:
        if progress_cb:
            progress_cb(pct, msg)

    try:
        notify(25, "Extracting 16 kHz mono audio track...")
        if media_path.lower().endswith(".wav"):
            wav_path = media_path
        else:
            tf = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
            tmp_wav = tf.name
            tf.close()
            wav_path = extract_wav(media_path, tmp_wav)

        notify(35, f"Running speech transcription ({cfg.asr_model})...")
        tr = _transcribe_wav(wav_path, cfg, slide_terms=slide_terms)
        if qa_start_sec is None:
            qa_start_sec, qa_source = suggest_qa_start(tr["segments"], tr["duration_sec"])
        else:
            qa_source = "manual"

        notify(58, "Computing VAD pauses, SNR, and prosody...")
        ac = _analyze_acoustics(wav_path, qa_start_sec, cfg)
        pres_segs = [s for s in tr["segments"] if s["start"] < qa_start_sec]
        qa_segs = [s for s in tr["segments"] if s["start"] >= qa_start_sec]

        notify(72, f"Running Q&A speaker diarization ({cfg.diarizer})...")
        qa_turns, qa_stats = _diarize_qa(ac, qa_start_sec, cfg)
        ac.pop("audio", None)
        gc.collect()

        qa_dialogue = []
        student_qa_parts = []
        for seg in qa_segs:
            best_role, max_ov = "UNKNOWN", 0.0
            for t in qa_turns:
                ov = min(seg["end"], t["end"]) - max(seg["start"], t["start"])
                if ov > max_ov:
                    max_ov = ov
                    best_role = t["role"]
            if best_role == "UNKNOWN" and qa_dialogue:
                best_role = qa_dialogue[-1]["role"]
            qa_dialogue.append({
                "start": seg["start"],
                "end": seg["end"],
                "role": best_role,
                "text": seg["text"],
            })
            if best_role == "STUDENT":
                student_qa_parts.append(seg["text"])

        lex = count_fillers_and_repeats(" ".join(s["text"] for s in pres_segs))
        active_min = ac["active_pres_duration_sec"] / 60.0
        pure_min = ac["pure_speech_sec"] / 60.0
        speech_rate_wpm = round(lex["total_words"] / active_min, 1) if active_min > 0 else 0.0
        artic_rate_wpm = round(lex["total_words"] / pure_min, 1) if pure_min > 0 else 0.0

        pres_pauses = ac["pres_pauses"]
        pauses_per_min = round(len(pres_pauses) / active_min, 2) if active_min > 0 else 0.0
        total_pause_sec = round(sum(p["duration"] for p in pres_pauses), 2)
        pause_ratio_pct = round(100.0 * total_pause_sec / ac["active_pres_duration_sec"], 1)

        qa_lex = count_fillers_and_repeats(" ".join(student_qa_parts))
        qa_st_sec = qa_stats.get("student_qa_speech_sec", 0.0) or 0.0
        qa_st_wpm = round(qa_lex["total_words"] / (qa_st_sec / 60.0), 1) if qa_st_sec >= 10.0 else None
        wpm_ratio = round(qa_st_wpm / artic_rate_wpm, 2) if (qa_st_wpm and artic_rate_wpm > 0) else None

        logprobs = [s["avg_logprob"] for s in pres_segs if s.get("avg_logprob") is not None]
        avg_logprob = round(float(np.mean(logprobs)), 3) if logprobs else None
        audio_quality = {
            **ac["audio_quality"],
            "asr_avg_logprob": avg_logprob,
            "asr_hallucinations_count": detect_asr_hallucinations(tr["segments"]),
        }
        speech_metrics = {
            **lex,
            "active_pres_duration_sec": ac["active_pres_duration_sec"],
            "pure_speech_sec": ac["pure_speech_sec"],
            "speech_rate_wpm": speech_rate_wpm,
            "articulation_rate_wpm": artic_rate_wpm,
            "pres_pauses_count": len(pres_pauses),
            "pauses_per_min": pauses_per_min,
            "pause_ratio_pct": pause_ratio_pct,
            "max_pause_sec": max((p["duration"] for p in pres_pauses), default=0.0),
            **ac["prosody"],
        }
        qa_metrics = {
            **qa_stats,
            "qa_student_words": qa_lex["total_words"],
            "qa_student_wpm": qa_st_wpm,
            "wpm_ratio_qa_vs_pres": wpm_ratio,
            "qa_student_fillers_pct": qa_lex["fillers_percent"],
        }

        signals = evaluate_criteria_signals(audio_quality, speech_metrics, qa_metrics, cfg.thresholds)

        result: Dict[str, Any] = {
            "source_file": os.path.basename(media_path),
            "language": tr["detected_language"],
            "total_duration_sec": ac["total_duration_sec"],
            "qa_start_sec": qa_start_sec,
            "qa_start_source": qa_source,
            "audio_quality": audio_quality,
            "speech_metrics": speech_metrics,
            "qa_metrics": qa_metrics,
            "criteria_signals": signals,
            "thresholds_used": cfg.thresholds,
            "pauses": ac["pauses"],
            "presentation_transcript": pres_segs,
            "qa_dialogue": qa_dialogue,
        }

        if slides_timeline is not None:
            result["unified_timeline"] = align_transcript_with_slides(result, slides_timeline)

        return result
    finally:
        if tmp_wav and os.path.exists(tmp_wav):
            os.remove(tmp_wav)
