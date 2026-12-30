"""Structured defense report builder (LLM + calibrated offline fallback)."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .audio_pipeline import DEFAULT_THRESHOLDS, evaluate_criteria_signals

DEFAULT_CRITERIA_PATH = Path(__file__).resolve().parents[3] / "config" / "video_analysis" / "criteria_config.json"

PROVIDERS = {
    "openai": ("https://api.openai.com/v1", "gpt-4o-mini", "OPENAI_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "google/gemini-2.5-flash", "OPENROUTER_API_KEY"),
    "groq": ("https://api.groq.com/openai/v1", "llama-3.3-70b-versatile", "GROQ_API_KEY"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta", "gemini-2.5-flash", "GEMINI_API_KEY"),
    "openai_compatible": ("http://localhost:11434/v1", "qwen2.5:14b", "OPENAI_API_KEY"),
}

SIGNAL_LABELS = {
    "low_snr": ("Background noise", "high", "Reduce ambient noise and enable noise suppression before defense."),
    "quiet_mic": ("Low microphone level", "high", "Increase microphone input gain (RMS < -35 dBFS)."),
    "audio_clipping": ("Audio clipping", "high", "Lower microphone gain to avoid distortion."),
    "low_asr_confidence": ("Low speech intelligibility", "high", "Check recording quality and articulation."),
    "long_black_screen": ("Missing screen share", "high", "Verify presentation screen sharing in Zoom before starting."),
    "possible_reading_from_notes": ("Monotone delivery / notes", "medium", "Switch from a full script to bullet cues and emphasize key results."),
    "verbatim_reading_from_slides": ("Reading from slides (ROUGE)", "high", "Keep figures and short bullets on slides; explain conclusions in your own words."),
    "high_qa_answer_latency": ("Slow Q&A response latency", "medium", "Rehearse answers to 5-7 core questions about method and results."),
    "qa_tempo_drop": ("Q&A speaking rate drop", "high", "Prepare deeper explanations of methodology and limitations for Q&A."),
    "slow_tempo": ("Slow speaking rate", "low", "Practice with a timer (target range 94-116 WPM)."),
    "fast_tempo": ("Fast speaking rate", "low", "Slow down slightly on key slides and pause after main points."),
    "frequent_pauses": ("Frequent pauses", "low", "Rehearse transitions between slides."),
    "high_fillers": ("Filler words", "low", "Replace discourse fillers with brief pauses (does not affect grade)."),
    "overloaded_slides": ("Text-dense slides", "low", "Shorten dense text blocks on slides (does not affect grade)."),
    "slow_slide_pacing": ("Long slide duration", "low", "Split slides shown for over 60 seconds into two slides."),
    "fast_slide_pacing": ("Rapid slide switching", "low", "Give the audience a few more seconds to read plots and tables."),
}

BLOCKER_LABELS = {
    "ai_central_contribution": "AI/ML is a central contribution",
    "personal_contribution_verified": "Personal contribution verified",
    "defense_propositions_stated": "Testable defense propositions stated",
    "ai_tools_disclosure_human_vs_ai": "AI tool usage disclosed",
}


def load_criteria_config(path: Optional[Path] = None) -> Dict[str, Any]:
    p = Path(path) if path else DEFAULT_CRITERIA_PATH
    if p.is_file():
        return json.loads(p.read_text(encoding="utf-8"))
    return {"version": "2.1", "admission_blockers": [], "tracks_rubric_0_3": {"tracks": {}}}


def _excerpts(d: Dict[str, Any], limit: int = 2800) -> Dict[str, str]:
    pres = [
        f"[{round(float(s.get('start', 0)), 1)}s] {s.get('text', '').strip()}"
        for s in (d.get("presentation_transcript") or [])
        if s.get("text")
    ]
    qa = [
        f"[{round(float(s.get('start', 0)), 1)}s {s.get('role', '')}] {s.get('text', '').strip()}"
        for s in (d.get("qa_dialogue") or [])
        if s.get("text")
    ]
    if not pres and d.get("speech_text"):
        pres.append(str(d["speech_text"]).strip())

    pt = "\n".join(pres)
    qt = "\n".join(qa)
    if len(pt) > limit:
        pt = pt[: limit // 2] + "\n...\n" + pt[-(limit // 2) :]

    slide_sample = str(d.get("slide_text", ""))
    if not slide_sample and d.get("slides_summary"):
        parts = [
            f"Slide {s.get('slide_number')}: {s.get('title') or s.get('ocr_text', '')[:120]}"
            for s in d["slides_summary"][:10]
        ]
        slide_sample = "\n".join(parts)

    return {
        "presentation_excerpt": pt,
        "qa_excerpt": qt[: limit // 2],
        "slide_text_sample": slide_sample[:800],
    }


def build_llm_input_payload(
    defense_json: Dict[str, Any],
    criteria_config: Optional[Dict[str, Any]] = None,
    track: str = "Research",
    role: str = "reviewer_coach",
) -> Dict[str, Any]:
    cfg = criteria_config or load_criteria_config()
    tracks = (cfg.get("tracks_rubric_0_3") or {}).get("tracks") or {}
    if track not in tracks and tracks:
        track = "Research" if "Research" in tracks else next(iter(tracks))

    aq = dict(defense_json.get("audio_quality") or {})
    sp = dict(defense_json.get("speech_metrics") or {})
    qa = dict(defense_json.get("qa_metrics") or {})
    sl = dict(defense_json.get("slide_metrics") or {})
    defense_id = str(defense_json.get("defense_id") or defense_json.get("source_file") or "defense")
    lang = str(defense_json.get("language") or "en")

    signals = defense_json.get("criteria_signals") or evaluate_criteria_signals(
        audio_quality=aq,
        speech_metrics=sp,
        qa_metrics=qa,
        thresholds=DEFAULT_THRESHOLDS,
        slide_metrics=sl if any(v is not None for v in sl.values()) else None,
    )

    return {
        "schema_version": "osa_edu_video_report_v2.1",
        "defense_id": defense_id,
        "language": lang,
        "track": track,
        "ai_role": role,
        "audio_quality": aq,
        "speech_metrics": sp,
        "qa_metrics": qa,
        "slide_metrics": sl,
        "criteria_signals": signals,
        "track_rubric_0_3": tracks.get(track, {}),
        "admission_blockers": cfg.get("admission_blockers", []),
        "excerpts": _excerpts(defense_json),
    }


def build_llm_messages(llm_input: Dict[str, Any]) -> Tuple[str, str]:
    sys_msg = (
        "You evaluate a student defense recording (OSA.Edu, ITMO) strictly from the provided metrics and criteria.\n"
        "Level 1 (tech_filter) = recording/screen-share issues, Level 2 (core_signals) = grade-relevant signals, "
        "Level 3 (soft_tips) = delivery tips (affects_grade: false, must not lower the grade).\n"
        "Return valid JSON in English with keys: defense_id, track, overall_criticality "
        "(critical|warning|ok), readiness_score_0_10, overall_verdict, tech_filter, blockers_check, "
        "criteria_assessment, delivery_and_qa_summary, recommendations, soft_tips, likely_committee_questions."
    )
    usr_msg = "Generate a structured defense evaluation report from this data:\n" + json.dumps(
        llm_input, ensure_ascii=False, indent=2
    )
    return sys_msg, usr_msg


def parse_llm_json_response(raw_text: str) -> Dict[str, Any]:
    text = (raw_text or "").strip()
    if not text:
        raise ValueError("Empty LLM response")
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, flags=re.DOTALL)
    if m:
        text = m.group(1).strip()
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        s, e = text.find("{"), text.rfind("}")
        if s == -1 or e <= s:
            raise
        obj = json.loads(text[s : e + 1])
    if not isinstance(obj, dict):
        raise ValueError("Expected JSON object")
    return obj


def _call_openai_compatible(
    sys_p: str, usr_p: str, key: str, base_url: str, model: str, timeout: int = 45
) -> Tuple[str, Dict[str, Any]]:
    url = base_url.rstrip("/") + "/chat/completions"
    body: Dict[str, Any] = {
        "model": model,
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": sys_p}, {"role": "user", "content": usr_p}],
    }
    hdr = {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=hdr, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            res = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 400:
            body.pop("response_format", None)
            req2 = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=hdr, method="POST")
            with urllib.request.urlopen(req2, timeout=timeout) as r2:
                res = json.loads(r2.read().decode("utf-8"))
        else:
            raise RuntimeError(f"LLM HTTP {exc.code}: {exc.read().decode('utf-8', errors='ignore')[:200]}") from exc
    return res["choices"][0]["message"]["content"], res.get("usage") or {}


def _call_gemini_api(
    sys_p: str, usr_p: str, key: str, base_url: str, model: str, timeout: int = 45
) -> Tuple[str, Dict[str, Any]]:
    url = f"{base_url.rstrip('/')}/models/{model}:generateContent?key={key}"
    body = {
        "systemInstruction": {"parts": [{"text": sys_p}]},
        "contents": [{"role": "user", "parts": [{"text": usr_p}]}],
        "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
    }
    req = urllib.request.Request(
        url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            res = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Gemini HTTP {exc.code}: {exc.read().decode('utf-8', errors='ignore')[:200]}") from exc
    text = "".join(p.get("text", "") for p in res["candidates"][0]["content"]["parts"])
    return text, res.get("usageMetadata") or {}


def classify_reading_profile(sp: Dict[str, Any], sl: Dict[str, Any]) -> str:
    pitch = sp.get("pitch_std_semitones", sp.get("pitch_std_st"))
    rl, r2 = sl.get("avg_rougeL_f1"), sl.get("avg_rouge2_f1")
    mono = pitch is not None and float(pitch) < DEFAULT_THRESHOLDS["pitch_std_st"]
    slide = (rl is not None and float(rl) >= DEFAULT_THRESHOLDS["avg_rougeL_f1_defense"]) or (
        r2 is not None and float(r2) >= DEFAULT_THRESHOLDS["avg_rouge2_f1_defense"]
    )
    if mono and slide:
        return "Both signals (slide ROUGE + monotone voice)"
    if slide:
        return "Reading from slides (ROUGE-L)"
    if mono:
        return "Reading from notes (low pitch variation)"
    return "Independent delivery"


def generate_deterministic_report(llm_input: Dict[str, Any]) -> Dict[str, Any]:
    """Builds a structured report from calibrated thresholds when no LLM key is configured."""
    did, track = llm_input["defense_id"], llm_input["track"]
    aq = llm_input["audio_quality"]
    sp = llm_input["speech_metrics"]
    qa = llm_input["qa_metrics"]
    sl = llm_input["slide_metrics"]
    sig = llm_input.get("criteria_signals") or {}
    tech = sig.get("tech_filter") or []
    core = sig.get("core_signals") or []
    soft = sig.get("soft_tips") or []

    tech_out = [
        {
            "status": "critical",
            "code": t.get("code", ""),
            "label": SIGNAL_LABELS.get(t.get("code", ""), ("Technical issue",))[0],
            "detail": t.get("message", ""),
        }
        for t in tech
    ] or [
        {
            "status": "ok",
            "code": "ok",
            "label": "Audio and video quality",
            "detail": f"SNR {aq.get('snr_db', 'n/a')} dB, RMS {aq.get('rms_db', 'n/a')} dB; no critical recording issues.",
        }
    ]

    core_codes = {s.get("code") for s in core}
    soft_codes = {s.get("code") for s in soft}
    high_core = [
        s for s in core
        if s.get("code") in ("verbatim_reading_from_slides", "qa_tempo_drop") or s.get("severity") == "high"
    ]

    crit = "critical" if (tech or len(high_core) >= 2 or len(core) >= 3) else ("warning" if core else "ok")
    score = round(
        max(2.5, min(9.8, 9.2 - (1.8 if tech else 0) - 1.4 * len(high_core) - 0.8 * max(0, len(core) - len(high_core)))),
        1,
    )

    pitch = sp.get("pitch_std_semitones", sp.get("pitch_std_st"))
    wpm, pauses, rl = sp.get("speech_rate_wpm"), sp.get("pauses_per_min"), sl.get("avg_rougeL_f1")
    qa_wpm, qa_ratio, qa_lat = qa.get("qa_student_wpm"), qa.get("wpm_ratio_qa_vs_pres"), qa.get("avg_answer_latency_sec")

    deliv_s = 3 - min(2, len(soft_codes & {"slow_tempo", "fast_tempo", "frequent_pauses"}))
    indep_s = (
        1 if {"verbatim_reading_from_slides", "possible_reading_from_notes"} <= core_codes
        else (2 if core_codes & {"verbatim_reading_from_slides", "possible_reading_from_notes"} else 3)
    )
    qa_s = (
        1 if "qa_tempo_drop" in core_codes
        else (2 if ("high_qa_answer_latency" in core_codes or (qa_wpm is not None and float(qa_wpm) < 95)) else 3)
    )

    profile = classify_reading_profile(sp, sl)
    criteria = [
        {
            "criterion": "Speech delivery",
            "score_0_3": deliv_s,
            "criticality": "ok" if deliv_s == 3 else "medium",
            "evidence": f"Rate {wpm} WPM, pauses {pauses}/min.",
        },
        {
            "criterion": "Independence (non-verbatim delivery)",
            "score_0_3": indep_s,
            "criticality": "ok" if indep_s == 3 else ("high" if indep_s == 1 else "medium"),
            "evidence": f"{profile} (pitch std {pitch}, ROUGE-L {rl}).",
        },
        {
            "criterion": "Q&A responses",
            "score_0_3": qa_s,
            "criticality": "ok" if qa_s == 3 else ("high" if qa_s == 1 else "medium"),
            "evidence": f"Q&A {qa_wpm} WPM, ratio {qa_ratio}, latency {qa_lat} s.",
        },
        {
            "criterion": f"ITMO Track ({track})",
            "score_0_3": 3 if crit == "ok" else 2,
            "criticality": "ok" if crit == "ok" else "medium",
            "evidence": "Audio/video signals checked; content depth requires expert review.",
        },
    ]

    ex = llm_input.get("excerpts") or {}
    txt = (ex.get("presentation_excerpt", "") + " " + ex.get("qa_excerpt", "")).lower()
    has_txt = len(txt.strip()) >= 30
    kw_map = {
        "ai_central_contribution": ["model", "neural", "llm", "ml", "train", "algorithm", "модел", "нейросет", "обучен", "алгоритм"],
        "personal_contribution_verified": ["i developed", "i implemented", "my contribution", "лично", "я разработал", "я реализовал", "мой вклад", "мною"],
        "defense_propositions_stated": ["hypothesis", "result", "metric", "f1", "auc", "гипотез", "положен", "результат", "метрик"],
        "ai_tools_disclosure_human_vs_ai": ["chatgpt", "copilot", "generative", "llm", "ии", "генератив"],
    }
    blockers = []
    for code, kws in kw_map.items():
        if not has_txt:
            st, ev = "warning", "Transcript required or manual expert check."
        else:
            hits = [k for k in kws if k in txt]
            st, ev = ("ok", f"Mentioned in transcript ({', '.join(hits[:2])}).") if hits else ("missing", "Not found in transcript excerpt.")
        blockers.append({"code": code, "label": BLOCKER_LABELS[code], "status": st, "evidence": ev})

    recs = []
    for idx, item in enumerate(tech + core, 1):
        area, lvl, act = SIGNAL_LABELS.get(item.get("code", ""), (item.get("code", ""), "medium", "Review before defense."))
        recs.append({
            "priority": idx,
            "criticality": lvl,
            "area": area,
            "issue": item.get("message", ""),
            "action": act,
            "affects_grade": True,
        })
    if not recs:
        recs.append({
            "priority": 1,
            "criticality": "low",
            "area": "General",
            "issue": "No critical signals detected.",
            "action": "Do one timed rehearsal run.",
            "affects_grade": False,
        })

    soft_out = []
    for s in soft:
        area, _, act = SIGNAL_LABELS.get(s.get("code", ""), (s.get("code", ""), "low", s.get("recommendation", "")))
        soft_out.append({"area": area, "tip": act, "affects_grade": False})

    track_q = {
        "Industry": "How is the pilot impact measured and what thresholds were agreed with the stakeholder?",
        "Research": "What is the main scientific novelty over SOTA and how was statistical significance checked?",
        "Startup": "How was market demand validated (interviews/LOIs) and do the unit economics hold?",
        "Education": "How was the before/after learning effect measured and how does it integrate with an LMS?",
    }.get(track, "What is the main verifiable contribution of this work?")

    questions = [
        {"question": "What was your personal contribution and where were AI tools used?", "target_area": "ITMO blocker", "why_asked": "Mandatory admission requirement."},
        {"question": "Which baselines did you compare against and why did you choose these metrics?", "target_area": "Results", "why_asked": "Most common Q&A topic."},
        {"question": "What are the main limitations and failure cases of your approach?", "target_area": "Limitations", "why_asked": "Tests depth of understanding."},
        {
            "question": (
                "Explain the key step of your method in your own words without looking at the slide."
                if core_codes & {"verbatim_reading_from_slides", "possible_reading_from_notes"}
                else "How will the system behave on out-of-distribution data?"
            ),
            "target_area": "Method / Q&A",
            "why_asked": "Checks independent mastery.",
        },
        {"question": track_q, "target_area": f"{track} track", "why_asked": f"Specific to {track} track rubric."},
    ]

    verdicts = {
        "ok": f"Defense {did}: no critical audio or delivery issues detected.",
        "warning": f"Defense {did}: {len(core)} core signal(s) flagged; minor adjustments recommended.",
        "critical": f"Defense {did}: critical signals detected ({len(tech)} technical, {len(core)} core); revision needed.",
    }

    return {
        "defense_id": did,
        "track": track,
        "overall_criticality": crit,
        "readiness_score_0_10": score,
        "overall_verdict": verdicts[crit],
        "tech_filter": tech_out,
        "blockers_check": blockers,
        "criteria_assessment": criteria,
        "delivery_and_qa_summary": {
            "reading_profile": profile,
            "speech_summary": f"Rate {wpm} WPM, pauses {pauses}/min, pitch std {pitch}, fillers {sp.get('fillers_percent', 'n/a')}%.",
            "qa_summary": f"Q&A {qa_wpm} WPM, ratio {qa_ratio}, latency {qa_lat} s.",
        },
        "recommendations": recs,
        "soft_tips": soft_out,
        "likely_committee_questions": questions,
    }


def _resolve_provider(
    provider: str,
    api_key: Optional[str],
    base_url: Optional[str],
    model: Optional[str],
) -> Tuple[str, Optional[str], str, str]:
    p = (provider or "auto").strip().lower()
    if p == "offline":
        return "offline", None, "", "calibrated-rule-engine"
    if p == "auto":
        if api_key:
            if base_url:
                return "openai_compatible", api_key, base_url, model or "gpt-4o-mini"
            if api_key.startswith("AIza"):
                p = "gemini"
            elif api_key.startswith("sk-or-"):
                p = "openrouter"
            elif api_key.startswith("gsk_"):
                p = "groq"
            else:
                p = "openai"
        else:
            env_candidates = (
                ("openrouter", "OPENROUTER_API_KEY"),
                ("gemini", "GEMINI_API_KEY"),
                ("gemini", "GOOGLE_API_KEY"),
                ("openai", "OPENAI_API_KEY"),
                ("groq", "GROQ_API_KEY"),
            )
            for cand, env_name in env_candidates:
                env_val = (os.environ.get(env_name) or "").strip()
                if env_val:
                    u, m, _ = PROVIDERS[cand]
                    return cand, env_val, base_url or u, model or m
            return "offline", None, "", "calibrated-rule-engine"

    u, m, env_k = PROVIDERS.get(p, PROVIDERS["openai_compatible"])
    resolved_key = api_key or (os.environ.get(env_k) or "").strip() or None
    if p == "gemini" and not resolved_key:
        resolved_key = (os.environ.get("GOOGLE_API_KEY") or "").strip() or None
    return p, resolved_key, base_url or u, model or m


def generate_structured_report(
    defense_json: Dict[str, Any],
    criteria_config: Optional[Dict[str, Any]] = None,
    track: str = "Research",
    role: str = "reviewer_coach",
    provider: str = "auto",
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    model: Optional[str] = None,
    timeout_sec: int = 45,
) -> Dict[str, Any]:
    llm_input = build_llm_input_payload(defense_json, criteria_config, track=track, role=role)
    prov, key, url, mdl = _resolve_provider(provider, api_key, base_url, model)
    report = generate_deterministic_report(llm_input)
    meta: Dict[str, Any] = {
        "mode": "offline_calibrated",
        "provider": prov,
        "model": mdl,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "llm_error": None,
        "usage": {},
    }

    if prov != "offline" and key:
        sys_p, usr_p = build_llm_messages(llm_input)
        try:
            raw, usage = (
                _call_gemini_api(sys_p, usr_p, key, url, mdl, timeout_sec)
                if prov == "gemini"
                else _call_openai_compatible(sys_p, usr_p, key, url, mdl, timeout_sec)
            )
            merged = {
                **report,
                **parse_llm_json_response(raw),
                "defense_id": llm_input["defense_id"],
                "track": llm_input["track"],
            }
            for st in merged.get("soft_tips") or []:
                if isinstance(st, dict):
                    st["affects_grade"] = False
            report = merged
            meta["mode"], meta["usage"] = "llm_live", usage
        except Exception as exc:
            meta["mode"], meta["llm_error"] = "offline_fallback_after_error", str(exc)

    report["meta"] = meta
    report["markdown"] = render_report_markdown(report)
    return report


def render_report_markdown(r: Dict[str, Any]) -> str:
    crit = str(r.get("overall_criticality", "warning")).upper()
    lines = [
        f"# Video Defense Analysis Report: `{r.get('defense_id')}`",
        (
            f"Track: **{r.get('track')}** | Status: **{crit}** | "
            f"Readiness: **{r.get('readiness_score_0_10')}/10** | "
            f"Mode: `{r.get('meta', {}).get('mode')}`"
        ),
        "",
        f"**Verdict:** {r.get('overall_verdict', '')}",
        "",
        "## Technical Filter",
    ]
    for t in r.get("tech_filter") or []:
        lines.append(f"- [{str(t.get('status', '')).upper()}] {t.get('label')}: {t.get('detail')}")

    lines += ["", "## Criteria Assessment (0-3)", "| Criterion | Score | Criticality | Evidence |", "|---|---:|---|---|"]
    for c in r.get("criteria_assessment") or []:
        lines.append(
            f"| {c.get('criterion')} | {c.get('score_0_3')} | {c.get('criticality', '')} | {c.get('evidence')} |"
        )

    lines += ["", "## Recommendations"]
    for rec in r.get("recommendations") or []:
        lines.append(
            f"{rec.get('priority')}. [{rec.get('criticality', '')} / {rec.get('area')}] "
            f"{rec.get('issue')} -- {rec.get('action')}"
        )

    if r.get("soft_tips"):
        lines += ["", "## Soft Delivery Tips (No Grade Penalty)"]
        for s in r["soft_tips"]:
            lines.append(f"- {s.get('area')}: {s.get('tip')}")

    lines += ["", "## Likely Committee Questions"]
    for i, q in enumerate(r.get("likely_committee_questions") or [], 1):
        lines.append(f"{i}. {q.get('question')} ({q.get('target_area')})")

    return "\n".join(lines).strip() + "\n"
