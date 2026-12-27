from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.video_analysis.audio_pipeline import (
    align_transcript_with_slides,
    build_initial_prompt,
    compute_rouge_l,
    compute_rouge_n,
    compute_slide_rouge_metrics,
    count_fillers_and_repeats,
    detect_asr_hallucinations,
    evaluate_criteria_signals,
    suggest_qa_start,
    tokenize_words,
)
from backend.app.video_analysis.pipeline import check_environment, run_video_analysis
from backend.app.video_analysis import report as report_mod
from backend.app.video_analysis.slide_extractor import (
    clean_ocr_line,
    compute_slides_summary,
    extract_slide_terms,
    is_video_file,
)


class TestAudioMetrics(unittest.TestCase):
    def test_tokenize_words(self):
        words = tokenize_words("Cross-validation -- is a method, - tested 5 times!")
        self.assertEqual(words, ["cross-validation", "is", "a", "method", "tested", "5", "times"])

    def test_fillers_and_repeats(self):
        res = count_fillers_and_repeats("Well, sort of -- uh, we we test the model.")
        self.assertEqual(res["filled_pauses_count"], 1)
        self.assertEqual(res["discourse_fillers_count"], 2)
        self.assertEqual(res["repeats_1gram"], 1)
        self.assertEqual(res["total_words"], 9)

    def test_detect_hallucinations(self):
        segs = [{"text": "Yes."}, {"text": "Yes."}, {"text": "Yes."}, {"text": "Yes."}, {"text": "Okay."}]
        self.assertEqual(detect_asr_hallucinations(segs), 2)

    def test_suggest_qa_start(self):
        segs = [
            {"start": 10.0, "end": 15.0, "text": "Hello everyone"},
            {"start": 380.0, "end": 385.0, "text": "Thank you for your attention, ready for any questions."},
        ]
        self.assertEqual(suggest_qa_start(segs, 600.0), (385.0, "auto_cue"))
        self.assertEqual(
            suggest_qa_start([{"start": 10.0, "end": 15.0, "text": "Plain text"}], 500.0),
            (300.0, "fallback_60pct"),
        )

    def test_build_initial_prompt_deduplicates(self):
        prompt = build_initial_prompt("Base.", ["TabPFN", "tabpfn", "Wasserstein", "  "])
        self.assertIn("TabPFN, Wasserstein", prompt)
        self.assertEqual(prompt.lower().count("tabpfn"), 1)

    def test_criteria_signals_levels(self):
        sig = evaluate_criteria_signals(
            audio_quality={"snr_db": 8.0, "rms_db": -20.0, "clipping_rate_pct": 0.0, "asr_avg_logprob": -0.2},
            speech_metrics={
                "speech_rate_wpm": 125.0,
                "fillers_percent": 2.1,
                "pauses_per_min": 1.2,
                "pause_ratio_pct": 4.5,
                "pitch_std_semitones": 1.5,
            },
            qa_metrics={"avg_answer_latency_sec": 6.2, "wpm_ratio_qa_vs_pres": 0.65},
        )
        self.assertTrue(sig["bad_audio_flag"])
        self.assertEqual(len(sig["tech_filter"]), 1)
        self.assertEqual(len(sig["core_signals"]), 3)
        self.assertEqual(len(sig["soft_tips"]), 3)
        self.assertTrue(all(tip["affects_grade"] is False for tip in sig["soft_tips"]))

    def test_align_transcript_with_slides(self):
        audio_result = {
            "pauses": [{"start": 132.5, "end": 135.0, "duration": 2.5, "section": "presentation"}],
            "presentation_transcript": [
                {"start": 125.0, "end": 132.5, "text": "Our approach outperforms the baseline."},
            ],
            "qa_dialogue": [
                {"start": 410.0, "end": 416.0, "role": "COMMITTEE", "text": "Which metrics did you use?"},
                {"start": 417.0, "end": 425.0, "role": "STUDENT", "text": "We evaluated with F1 and ROC-AUC."},
            ],
        }
        slides = [
            {"slide_number": 5, "start": 100.0, "end": 160.0, "slide_description": "Experimental results"},
            {"slide_number": 8, "start": 400.0, "end": 500.0, "slide_description": "Conclusions"},
        ]
        aligned = align_transcript_with_slides(audio_result, slides)
        self.assertEqual(len(aligned), 3)
        self.assertEqual(aligned[0]["slide_number"], 5)
        self.assertEqual(aligned[0]["speaker_id"], "student")
        self.assertEqual(aligned[0]["pauses_after_sec"], 2.5)
        self.assertEqual(aligned[1]["speaker_id"], "committee")
        self.assertEqual(aligned[2]["slide_number"], 8)


class TestSlideMetricsAndRouge(unittest.TestCase):
    def test_rouge_verbatim_vs_paraphrase(self):
        slide = "Baseline transformer model improves classification accuracy across all five benchmark datasets"
        verbatim = "Baseline transformer model improves classification accuracy across all five benchmark datasets."
        m_verb = compute_slide_rouge_metrics(slide, verbatim)
        self.assertEqual(m_verb["rouge1_f1"], 1.0)
        self.assertEqual(m_verb["rouge2_f1"], 1.0)
        self.assertEqual(m_verb["rougeL_f1"], 1.0)
        self.assertTrue(m_verb["is_text_slide"])

        paraphrase = "On every benchmark we tested, the accuracy went up after switching architectures."
        m_para = compute_slide_rouge_metrics(slide, paraphrase)
        self.assertLess(m_para["rouge2_f1"], 0.2)
        self.assertLess(m_para["rougeL_f1"], m_verb["rougeL_f1"])

    def test_short_slide_guard(self):
        self.assertEqual(compute_rouge_n("Title slide", "Title slide", n=1)["f1"], 0.0)
        self.assertEqual(compute_rouge_l("Title slide", "Title slide")["f1"], 0.0)

    def test_ocr_line_cleanup_and_terms(self):
        self.assertEqual(clean_ocr_line("  -- TabPFN: 92.4% (baseline)! "), "TabPFN 92.4% baseline")
        terms = extract_slide_terms({1: {"ocr_text": "TabPFN Wasserstein TabPFN Optuna"}})
        self.assertEqual(terms[0], "TabPFN")
        self.assertTrue(is_video_file("defense.MP4"))
        self.assertFalse(is_video_file("defense.wav"))

    def test_compute_slides_summary(self):
        slides_timeline = [
            {"slide_number": 1, "frame_type": "slide", "start": 0.0, "end": 40.0, "duration_sec": 40.0},
            {"slide_number": 2, "frame_type": "slide", "start": 40.0, "end": 120.0, "duration_sec": 80.0},
            {"slide_number": 1, "frame_type": "slide", "start": 130.0, "end": 160.0, "duration_sec": 30.0},
        ]
        slide_text = (
            "Our method combines voice activity detection with structural similarity "
            "to align slides and speech segments automatically."
        )
        slides_ocr = {
            1: {"title": "Overview", "ocr_text": slide_text, "word_count": 17},
            2: {"title": "Dense slide", "ocr_text": " ".join(["metric"] * 120), "word_count": 120},
        }
        unified = [
            {"start": 5.0, "end": 35.0, "text": slide_text, "slide_number": 1, "section": "presentation"},
            {"start": 50.0, "end": 100.0, "text": "Here we show experimental numbers.", "slide_number": 2, "section": "presentation"},
        ]
        summary, metrics = compute_slides_summary(
            slides_timeline=slides_timeline,
            slides_ocr=slides_ocr,
            unified_timeline=unified,
            qa_start_sec=125.0,
            black_screen_sec=5.0,
        )
        self.assertEqual(len(summary), 2)
        self.assertEqual(metrics["unique_slides"], 2)
        self.assertEqual(metrics["revisits"], 1)
        self.assertEqual(metrics["qa_slide_switches"], 1)
        self.assertEqual(metrics["overloaded_slides"], 1)
        self.assertGreaterEqual(metrics["high_rouge_read_slides"], 1)
        self.assertEqual(metrics["black_screen_sec"], 5.0)


class TestReportAndOrchestration(unittest.TestCase):
    def test_parse_llm_json_fenced(self):
        raw = 'Output:\n```json\n{"overall_criticality": "warning", "readiness_score_0_10": 7.4}\n```'
        parsed = report_mod.parse_llm_json_response(raw)
        self.assertEqual(parsed["overall_criticality"], "warning")
        self.assertEqual(parsed["readiness_score_0_10"], 7.4)

    def test_offline_report_generation(self):
        defense = {
            "source_file": "student_01.mp4",
            "language": "en",
            "audio_quality": {"snr_db": 48.0, "rms_db": -20.0, "clipping_rate_pct": 0.0, "asr_avg_logprob": -0.2},
            "speech_metrics": {
                "speech_rate_wpm": 105.0,
                "fillers_percent": 2.2,
                "pauses_per_min": 0.5,
                "pause_ratio_pct": 2.0,
                "pitch_std_semitones": 2.1,
            },
            "qa_metrics": {"qa_student_wpm": 100.0, "wpm_ratio_qa_vs_pres": 0.95, "avg_answer_latency_sec": 1.4},
            "slide_metrics": {"unique_slides": 12, "avg_rougeL_f1": 0.26, "avg_rouge2_f1": 0.14, "high_rouge_read_slides": 2},
            "presentation_transcript": [
                {"start": 0.0, "end": 12.0, "text": "I developed this ML model and achieved F1 gain over baseline."}
            ],
        }
        rep = report_mod.generate_structured_report(defense, track="Research", provider="offline")
        self.assertEqual(rep["meta"]["mode"], "offline_calibrated")
        self.assertEqual(rep["track"], "Research")
        self.assertTrue(all(t["affects_grade"] is False for t in rep["soft_tips"]))
        self.assertIn("# Video Defense Analysis Report", rep["markdown"])

    def test_live_report_enforces_soft_tip_flag(self):
        mock_json = json.dumps({
            "overall_criticality": "ok",
            "readiness_score_0_10": 8.9,
            "overall_verdict": "Strong defense.",
            "soft_tips": [{"area": "Fillers", "tip": "Pause instead of saying um.", "affects_grade": True}],
        })
        with patch.object(report_mod, "_call_openai_compatible", return_value=(mock_json, {"total_tokens": 120})):
            rep = report_mod.generate_structured_report(
                {"source_file": "live.mp4"},
                track="Industry",
                provider="openai",
                api_key="sk-test",
            )
        self.assertEqual(rep["meta"]["mode"], "llm_live")
        self.assertFalse(rep["soft_tips"][0]["affects_grade"])

    def test_run_video_analysis_orchestration_mocked(self):
        fake_slides = {
            "slides_timeline": [
                {"slide_number": 1, "frame_type": "slide", "start": 0.0, "end": 60.0, "duration_sec": 60.0, "slide_description": "Intro"}
            ],
            "slides_ocr": {
                1: {"title": "Intro", "ocr_text": "Machine learning pipeline for defense video analysis and metrics", "word_count": 9}
            },
            "unique_slides_count": 1,
            "black_screen_sec": 0.0,
            "slide_terms": ["Machine", "pipeline"],
            "ocr_used": True,
            "warnings": [],
        }
        fake_audio = {
            "source_file": "sample.mp4",
            "language": "en",
            "total_duration_sec": 120.0,
            "qa_start_sec": 70.0,
            "qa_start_source": "auto_cue",
            "audio_quality": {"snr_db": 42.0, "rms_db": -19.0, "clipping_rate_pct": 0.0, "asr_avg_logprob": -0.2},
            "speech_metrics": {
                "speech_rate_wpm": 106.0,
                "fillers_percent": 0.5,
                "pauses_per_min": 0.4,
                "pause_ratio_pct": 1.5,
                "pitch_std_semitones": 2.2,
            },
            "qa_metrics": {"qa_student_wpm": 98.0, "wpm_ratio_qa_vs_pres": 0.92, "avg_answer_latency_sec": 1.6},
            "criteria_signals": {"bad_audio_flag": False, "tech_filter": [], "core_signals": [], "soft_tips": []},
            "pauses": [],
            "presentation_transcript": [{"start": 2.0, "end": 20.0, "text": "Today I present my ML pipeline."}],
            "qa_dialogue": [{"start": 75.0, "end": 85.0, "role": "STUDENT", "text": "We compared against three baselines."}],
        }
        fake_env = {"slidesReady": True, "ocrReady": True, "missingSlideDeps": []}

        with tempfile.NamedTemporaryFile(suffix=".mp4") as tf:
            with patch("backend.app.video_analysis.pipeline.check_environment", return_value=fake_env), \
                 patch("backend.app.video_analysis.pipeline.analyze_video_slides", return_value=fake_slides), \
                 patch("backend.app.video_analysis.pipeline.analyze_defense_audio", return_value=fake_audio):
                res = run_video_analysis(tf.name, track="Research", llm_provider="offline")

        self.assertEqual(res["track"], "Research")
        self.assertEqual(res["slide_metrics"]["unique_slides"], 1)
        self.assertIn("report", res)
        self.assertIn("markdown", res["report"])

    def test_check_environment_keys(self):
        env = check_environment()
        for key in ("ok", "ffmpeg", "device", "audioReady", "slidesReady", "tracks"):
            self.assertIn(key, env)


class TestJobStore(unittest.TestCase):
    def test_store_crud_and_recovery(self):
        import types

        # Allow running store unit test even when python-dotenv is not installed in a minimal test env
        inserted_stub = False
        if "dotenv" not in sys.modules:
            try:
                import dotenv  # noqa: F401
            except ImportError:
                stub = types.ModuleType("dotenv")
                stub.load_dotenv = lambda *a, **kw: False
                sys.modules["dotenv"] = stub
                inserted_stub = True

        try:
            from backend.app.video_analysis import store

            with tempfile.TemporaryDirectory() as tmp:
                jobs_file = Path(tmp) / "jobs.json"
                with patch.object(store, "VIDEO_ANALYSIS_JOBS_FILE", jobs_file):
                    async def flow():
                        created = await store.create_job({
                            "id": "job-1",
                            "originalName": "defense.mp4",
                            "filePath": "/tmp/defense.mp4",
                            "status": "running",
                            "progress": 40,
                            "progressMessage": "Transcribing...",
                        })
                        self.assertEqual(created["id"], "job-1")
                        self.assertNotIn("filePath", created)

                        await store.recover_video_analysis_jobs()
                        recovered = await store.get_job("job-1")
                        self.assertEqual(recovered["status"], "failed")

                        removed = await store.delete_job("job-1")
                        self.assertIsNotNone(removed)
                        self.assertEqual(await store.list_jobs(), [])

                    asyncio.run(flow())
        finally:
            if inserted_stub:
                sys.modules.pop("dotenv", None)


if __name__ == "__main__":
    unittest.main()
