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
    AudioPipelineConfig,
    align_transcript_with_slides,
    build_initial_prompt,
    compute_rouge_l,
    compute_rouge_n,
    compute_slide_rouge_metrics,
    count_fillers_and_repeats,
    detect_asr_hallucinations,
    evaluate_criteria_signals,
    group_words_into_segments,
    is_tinyasr_model,
    parse_tinyasr_pack,
    suggest_qa_start,
    tokenize_words,
)
from backend.app.video_analysis import audio_pipeline as audio_mod
from backend.app.video_analysis.pipeline import check_environment, run_video_analysis
from backend.app.video_analysis import report as report_mod
from backend.app.video_analysis import segmenter as seg_mod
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

    def test_criteria_config_loaded_from_repo_config_dir(self):
        self.assertTrue(report_mod.DEFAULT_CRITERIA_PATH.is_file())
        self.assertEqual(report_mod.DEFAULT_CRITERIA_PATH.parts[-3:], ("config", "video_analysis", "criteria_config.json"))
        cfg = report_mod.load_criteria_config()
        self.assertIn("Research", cfg["tracks_rubric_0_3"]["tracks"])
        self.assertGreaterEqual(len(cfg["admission_blockers"]), 4)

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
        for key in ("ok", "ffmpeg", "device", "audioReady", "fasterWhisperReady", "tinyasrReady", "slidesReady", "tracks"):
            self.assertIn(key, env)

    def test_tinyasr_helpers_and_routing(self):
        self.assertTrue(is_tinyasr_model("tinyasr"))
        self.assertTrue(is_tinyasr_model("tinyasr:en-ru-uk"))
        self.assertTrue(is_tinyasr_model("TinyASR/ru"))
        self.assertFalse(is_tinyasr_model("large-v3-turbo"))
        self.assertEqual(parse_tinyasr_pack("tinyasr"), "en-ru-uk")
        self.assertEqual(parse_tinyasr_pack("tinyasr:ru"), "ru")
        self.assertEqual(parse_tinyasr_pack("tinyasr/en-ru-uk"), "en-ru-uk")

        words = [
            {"start": 0.1, "end": 0.5, "text": "Здравствуйте."},
            {"start": 0.8, "end": 1.2, "text": "Меня"},
            {"start": 1.3, "end": 1.6, "text": "зовут"},
            {"start": 1.7, "end": 2.1, "text": "Анна."},
            {"start": 4.0, "end": 4.5, "text": "Спасибо"},
            {"start": 4.6, "end": 5.0, "text": "за"},
            {"start": 5.1, "end": 5.5, "text": "внимание!"},
        ]
        segs = group_words_into_segments(words, duration_sec=6.0)
        self.assertEqual(len(segs), 3)
        self.assertEqual(segs[0]["text"], "Здравствуйте.")
        self.assertEqual(segs[1]["text"], "Меня зовут Анна.")
        self.assertEqual(segs[2]["text"], "Спасибо за внимание!")
        self.assertIsNone(segs[0]["avg_logprob"])

        # Fallback when word timestamps are absent
        fb = group_words_into_segments([], fallback_text="Короткий доклад", duration_sec=12.5)
        self.assertEqual(len(fb), 1)
        self.assertEqual(fb[0]["end"], 12.5)

        # Missing avg_logprob (TinyASR) must not falsely trigger low_asr_confidence
        sig = evaluate_criteria_signals(
            audio_quality={"snr_db": 35.0, "rms_db": -20.0, "clipping_rate_pct": 0.0, "asr_avg_logprob": None},
            speech_metrics={"speech_rate_wpm": 105.0, "fillers_percent": 0.5, "pauses_per_min": 0.2, "pause_ratio_pct": 1.0, "pitch_std_semitones": 2.2},
            qa_metrics={},
        )
        self.assertFalse(sig["bad_audio_flag"])

        # Mocked _transcribe_wav routing to TinyASR
        class FakeWord:
            def __init__(self, start, end, text):
                self.start, self.end, self.text = start, end, text

        class FakeResult:
            text = "Здравствуйте. Тема работы — TabPFN."
            words = [
                FakeWord(0.0, 0.7, "Здравствуйте."),
                FakeWord(1.0, 1.4, "Тема"),
                FakeWord(1.5, 1.9, "работы"),
                FakeWord(2.0, 2.5, "TabPFN."),
            ]

        class FakeModel:
            def transcribe(self, wav_path, language=None):
                return FakeResult()

        import types
        fake_sf = types.SimpleNamespace(info=lambda _p: types.SimpleNamespace(duration=3.0))
        with patch.dict(sys.modules, {"soundfile": fake_sf}), \
             patch.object(audio_mod, "_load_tinyasr_model", return_value=(FakeModel(), "en-ru-uk")):
            tr = audio_mod._transcribe_wav("/tmp/fake.wav", AudioPipelineConfig(asr_model="tinyasr"))
        self.assertEqual(tr["model"], "tinyasr:en-ru-uk")
        self.assertEqual(tr["detected_language"], "ru")
        self.assertEqual(len(tr["segments"]), 2)
        self.assertEqual(tr["segments"][1]["text"], "Тема работы TabPFN.")

    def test_check_environment_ready_with_tinyasr_only(self):
        def fake_has(mod: str) -> bool:
            return mod != "faster_whisper"

        with patch("backend.app.video_analysis.pipeline._has_module", side_effect=fake_has), \
             patch("backend.app.video_analysis.pipeline.shutil.which", return_value="/usr/bin/tool"):
            env = check_environment()
        self.assertTrue(env["audioReady"])
        self.assertFalse(env["fasterWhisperReady"])
        self.assertTrue(env["tinyasrReady"])

    def test_chunked_transcription_with_tinyasr(self):
        calls = []

        def fake_transcribe(wav_path, cfg, preloaded_model=None):
            calls.append((cfg.asr_model, preloaded_model))
            return {
                "model": "tinyasr:en-ru-uk",
                "detected_language": "ru",
                "language_probability": None,
                "duration_sec": 600.0,
                "segments": [{"start": 20.0, "end": 27.0, "text": "Здравствуйте, меня зовут Иван."}],
            }

        sentinel_model = object()
        with patch.object(seg_mod, "get_media_duration_sec", return_value=1200.0), \
             patch.object(seg_mod, "extract_audio_chunk", side_effect=lambda _m, dst, **_k: dst), \
             patch.object(seg_mod, "_load_tinyasr_model", return_value=(sentinel_model, "en-ru-uk")) as mock_load, \
             patch.object(seg_mod, "_transcribe_wav_tinyasr", side_effect=fake_transcribe):
            out = seg_mod.transcribe_media_chunked(
                "/tmp/session.mp4",
                cfg=seg_mod.SegmentationConfig(asr_model="tinyasr", chunk_duration_sec=600.0, chunk_overlap_sec=20.0),
            )
        mock_load.assert_called_once_with("en-ru-uk")
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(m is sentinel_model for _, m in calls))
        self.assertEqual(out["chunks_processed"], 2)
        self.assertEqual(out["detected_language"], "ru")
        self.assertEqual(len(out["segments"]), 2)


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


class TestVideoAutoSegmentation(unittest.TestCase):
    def test_plan_audio_chunks_three_hours(self):
        chunks = seg_mod.plan_audio_chunks(10800.0, chunk_duration_sec=600.0, chunk_overlap_sec=20.0)
        self.assertEqual(len(chunks), 18)
        self.assertEqual(chunks[0]["extract_start"], 0.0)
        self.assertEqual(chunks[0]["core_start"], 0.0)
        self.assertEqual(chunks[0]["core_end"], 600.0)
        self.assertEqual(chunks[0]["extract_end"], 610.0)
        self.assertEqual(chunks[1]["extract_start"], 590.0)
        self.assertEqual(chunks[1]["core_start"], 600.0)
        self.assertEqual(chunks[-1]["core_end"], 10800.0)
        self.assertEqual(chunks[-1]["extract_end"], 10800.0)

        # Short video stays a single chunk
        single = seg_mod.plan_audio_chunks(480.0, chunk_duration_sec=600.0, chunk_overlap_sec=20.0)
        self.assertEqual(len(single), 1)
        self.assertEqual(single[0]["extract_end"], 480.0)

    def test_merge_chunk_transcripts_deduplicates_overlap(self):
        chunks = seg_mod.plan_audio_chunks(1200.0, chunk_duration_sec=600.0, chunk_overlap_sec=20.0)
        c0_segs = [
            {"start": 10.0, "end": 15.0, "text": "Здравствуйте, меня зовут Иванов Иван."},
            {"start": 592.0, "end": 598.0, "text": "Эта фраза до границы."},
            {"start": 599.0, "end": 603.0, "text": "Пограничное предложение на стыке."},
            {"start": 604.0, "end": 609.0, "text": "Уже после границы."},
        ]
        # Chunk 1 starts at 590.0s, so local 9.0..13.0 == global 599.0..603.0
        c1_segs = [
            {"start": 2.0, "end": 8.0, "text": "Эта фраза до границы."},
            {"start": 9.0, "end": 13.0, "text": "Пограничное предложение на стыке."},
            {"start": 14.0, "end": 19.0, "text": "Уже после границы."},
            {"start": 120.0, "end": 126.0, "text": "Переходим к следующему выступающему."},
        ]
        merged = seg_mod.merge_chunk_transcripts([(chunks[0], c0_segs), (chunks[1], c1_segs)])
        texts = [s["text"] for s in merged]
        self.assertEqual(texts.count("Эта фраза до границы."), 1)
        self.assertEqual(texts.count("Пограничное предложение на стыке."), 1)
        self.assertEqual(texts.count("Уже после границы."), 1)
        self.assertEqual(merged[-1]["start"], 710.0)

    def test_build_transcript_windows_respects_budget(self):
        # Synthetic 3-hour transcript (~1800 segments)
        segs = [
            {"start": float(i * 6), "end": float(i * 6 + 5), "text": f"Segment number {i} discussing machine learning metrics."}
            for i in range(1800)
        ]
        windows = seg_mod.build_transcript_windows(segs, window_sec=1800.0, overlap_sec=300.0, max_chars=12000)
        self.assertGreaterEqual(len(windows), 6)
        self.assertEqual(windows[0]["start_sec"], 0.0)
        self.assertGreaterEqual(windows[-1]["end_sec"], 10790.0)
        for idx, win in enumerate(windows):
            self.assertLessEqual(len(win["text"]), 12200)
            if idx > 0:
                self.assertGreater(win["start_sec"], windows[idx - 1]["start_sec"])
                self.assertLess(win["start_sec"], windows[idx - 1]["end_sec"])

    def test_speaker_name_extraction_and_slug(self):
        self.assertEqual(
            seg_mod.extract_speaker_name_from_text("Здравствуйте, меня зовут Легоньков Алексей. Тема моего исследования..."),
            "Легоньков Алексей",
        )
        self.assertEqual(
            seg_mod.extract_speaker_name_from_text("Good morning everyone. My name is Anna Nikiferova and today I will present"),
            "Anna Nikiferova",
        )
        self.assertEqual(
            seg_mod.extract_speaker_name_from_text("Переходим тогда к следующему выступающему, Геннадий и Филатов, пожалуйста."),
            "Геннадий Филатов",
        )
        self.assertEqual(
            seg_mod.extract_speaker_name_from_slide_ocr({
                1: {"ocr_text": "Исследование методов слияния моделей Выполнила: Шарушкина Елизавета ИТМО 2026"}
            }),
            "Шарушкина Елизавета",
        )
        self.assertEqual(seg_mod.sanitize_speaker_slug("Легоньков Алексей", 1), "01_Легоньков_Алексей")
        self.assertEqual(seg_mod.sanitize_speaker_slug(None, 3), "03_Speaker_03")
        self.assertEqual(seg_mod.parse_timecode_to_sec("01:13:11"), 4391.0)
        self.assertEqual(seg_mod.parse_timecode_to_sec("13:24"), 804.0)

    def test_heuristic_segmentation_on_multi_speaker_transcript(self):
        segs = [
            # Speaker 1 (0..780s)
            {"start": 12.0, "end": 18.0, "text": "Здравствуйте, меня зовут Легоньков Алексей."},
            {"start": 19.0, "end": 26.0, "text": "Тема моего исследования — синтетические данные."},
            {"start": 410.0, "end": 416.0, "text": "Спасибо за внимание, готов выслушать ваши вопросы."},
            # Committee member mid-Q&A trap (must NOT trigger a split)
            {"start": 500.0, "end": 506.0, "text": "Здравствуйте, Алексей! У меня короткий вопрос по таблице."},
            {"start": 620.0, "end": 625.0, "text": "Спасибо большое, у меня все на этом."},
            # Moderator handoff -> Speaker 2 (804..2155s)
            {"start": 784.0, "end": 790.0, "text": "Спасибо. Тогда можем переходить к следующему выступающему."},
            {"start": 804.0, "end": 814.0, "text": "Good morning everyone. My name is Anna Nikiferova and today I will present my results."},
            {"start": 1200.0, "end": 1208.0, "text": "Thank you for your attention. I welcome any questions."},
            {"start": 1500.0, "end": 1510.0, "text": "Our baseline was evaluated on three domains."},
            # Moderator calls Speaker 3 by name before mic check -> Speaker 3 (2190..3100s)
            {"start": 2158.0, "end": 2166.0, "text": "Переходим к следующему выступающему. Добровская Полина, пожалуйста."},
            {"start": 2190.0, "end": 2196.0, "text": "Добрый день. Тема моей работы — отказоустойчивость систем."},
            {"start": 2600.0, "end": 2607.0, "text": "На этом у меня все. Спасибо за внимание."},
            {"start": 3080.0, "end": 3095.0, "text": "Спасибо за ответы, комиссия завершила вопросы."},
        ]
        defenses = seg_mod.segment_transcript_heuristic(segs, total_duration_sec=3100.0)
        self.assertEqual(len(defenses), 3)
        self.assertEqual(defenses[0]["speaker_name"], "Легоньков Алексей")
        self.assertEqual(defenses[0]["defense_id"], "01_Легоньков_Алексей")
        self.assertAlmostEqual(defenses[0]["qa_start_sec"], 416.0, delta=2.0)

        self.assertEqual(defenses[1]["speaker_name"], "Anna Nikiferova")
        self.assertEqual(defenses[1]["defense_id"], "02_Anna_Nikiferova")
        self.assertAlmostEqual(defenses[1]["start_sec"], 804.0, delta=2.0)

        self.assertEqual(defenses[2]["speaker_name"], "Добровская Полина")
        self.assertEqual(defenses[2]["defense_id"], "03_Добровская_Полина")
        self.assertAlmostEqual(defenses[2]["start_sec"], 2190.0, delta=2.0)

    def test_llm_window_segmentation_reconciliation_and_fallback(self):
        segs = [
            {"start": 10.0, "end": 20.0, "text": "Меня зовут Белоногов Алексей."},
            {"start": 620.0, "end": 628.0, "text": "Спасибо за внимание."},
            {"start": 1520.0, "end": 1530.0, "text": "Переходим к следующему выступающему."},
            {"start": 1540.0, "end": 1550.0, "text": "Меня зовут Михалева Софья."},
            {"start": 2100.0, "end": 2110.0, "text": "На этом у меня все."},
            {"start": 2900.0, "end": 2910.0, "text": "Спасибо за выступление."},
        ]
        cfg = seg_mod.SegmentationConfig(llm_window_sec=1700.0, llm_window_overlap_sec=300.0)
        win1_json = json.dumps({
            "defenses": [
                {
                    "start_sec": 10,
                    "qa_start_sec": 628,
                    "end_sec": 1520,
                    "speaker_name": "Белоногов Алексей",
                    "topic": "Synthetic tabular generation",
                    "language": "ru",
                    "continues_from_prev": False,
                    "continues_into_next": False,
                    "confidence": 0.95,
                    "evidence": "Меня зовут Белоногов Алексей",
                },
                {
                    "start_sec": 1540,
                    "qa_start_sec": None,
                    "end_sec": 1700,
                    "speaker_name": "Михалева Софья",
                    "topic": None,
                    "language": "ru",
                    "continues_from_prev": False,
                    "continues_into_next": True,
                    "confidence": 0.9,
                    "evidence": "Меня зовут Михалева Софья",
                },
            ]
        })
        win2_json = json.dumps({
            "defenses": [
                {
                    "start_sec": 1540,
                    "qa_start_sec": 2110,
                    "end_sec": 2910,
                    "speaker_name": "Михалева Софья",
                    "topic": "Heuristic generation library",
                    "language": "ru",
                    "continues_from_prev": True,
                    "continues_into_next": False,
                    "confidence": 0.92,
                    "evidence": "Меня зовут Михалева Софья",
                }
            ]
        })
        with patch.object(seg_mod, "_call_openai_compatible", side_effect=[(win1_json, {}), (win2_json, {})]):
            out = seg_mod.segment_transcript_with_llm(
                segs,
                total_duration_sec=2920.0,
                provider="openai",
                api_key="sk-test",
                cfg=cfg,
            )
        self.assertEqual(out["mode"], "llm_live")
        self.assertEqual(len(out["segments"]), 2)
        self.assertEqual(out["segments"][0]["speaker_name"], "Белоногов Алексей")
        self.assertEqual(out["segments"][1]["speaker_name"], "Михалева Софья")
        self.assertEqual(out["segments"][1]["qa_start_sec"], 2110.0)
        self.assertEqual(out["segments"][1]["topic"], "Heuristic generation library")

        # Fallback to heuristic on LLM failure
        with patch.object(seg_mod, "_call_openai_compatible", side_effect=RuntimeError("API timeout")):
            fb = seg_mod.segment_transcript_with_llm(
                segs,
                total_duration_sec=2920.0,
                provider="openai",
                api_key="sk-test",
                cfg=cfg,
            )
        self.assertEqual(fb["mode"], "heuristic_fallback_after_error")
        self.assertEqual(len(fb["segments"]), 2)

    def test_multi_defense_session_orchestration_and_partial_failure(self):
        fake_plan = {
            "source_file": "day_recording.mp4",
            "total_duration_sec": 5400.0,
            "detected_language": "ru",
            "chunk_duration_sec": 600.0,
            "chunk_overlap_sec": 20.0,
            "chunks_processed": 9,
            "transcript_segments_count": 900,
            "mode": "llm_live",
            "provider": "openai",
            "model": "gpt-4o-mini",
            "windows_processed": 3,
            "llm_error": None,
            "warnings": [],
            "defenses": [
                {
                    "index": 1,
                    "defense_id": "01_Иванов_Иван",
                    "speaker_name": "Иванов Иван",
                    "topic": "ML pipeline",
                    "language": "ru",
                    "start_sec": 10.0,
                    "end_sec": 1800.0,
                    "duration_sec": 1790.0,
                    "start_hms": "00:00:10",
                    "end_hms": "00:30:00",
                    "qa_start_sec": 600.0,
                    "confidence": 0.95,
                    "evidence": "Меня зовут Иванов Иван",
                },
                {
                    "index": 2,
                    "defense_id": "02_Speaker_02",
                    "speaker_name": None,
                    "topic": "Bad clip",
                    "language": "ru",
                    "start_sec": 1820.0,
                    "end_sec": 3500.0,
                    "duration_sec": 1680.0,
                    "start_hms": "00:30:20",
                    "end_hms": "00:58:20",
                    "qa_start_sec": 2400.0,
                    "confidence": 0.85,
                    "evidence": "Добрый день",
                },
                {
                    "index": 3,
                    "defense_id": "03_Speaker_03",
                    "speaker_name": None,
                    "topic": "OCR named speaker",
                    "language": "ru",
                    "start_sec": 3520.0,
                    "end_sec": 5380.0,
                    "duration_sec": 1860.0,
                    "start_hms": "00:58:40",
                    "end_hms": "01:29:40",
                    "qa_start_sec": 4200.0,
                    "confidence": 0.9,
                    "evidence": "Здравствуйте",
                },
            ],
        }

        def fake_cut(_src, dst, *_a, **_kw):
            p = Path(dst)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"fake-mp4-clip")
            return p

        def fake_single(clip_path, **kwargs):
            did = kwargs.get("defense_id", "")
            if did == "02_Speaker_02":
                raise RuntimeError("Corrupted audio stream")
            discovered_name = kwargs.get("speaker_name") or (
                "Петрова Мария" if did == "03_Speaker_03" else None
            )
            return {
                "source_file": Path(clip_path).name,
                "defense_id": did,
                "speaker_name": discovered_name,
                "language": "ru",
                "total_duration_sec": 1700.0,
                "qa_start_sec": 600.0,
                "speech_metrics": {"speech_rate_wpm": 104.0, "pauses_per_min": 0.5, "pitch_std_semitones": 2.1},
                "qa_metrics": {"qa_student_wpm": 99.0},
                "slide_metrics": {"unique_slides": 10, "avg_rougeL_f1": 0.14},
                "warnings": [],
                "report": {
                    "defense_id": did,
                    "track": kwargs.get("track", "Research"),
                    "overall_criticality": "ok",
                    "readiness_score_0_10": 8.6,
                    "overall_verdict": f"Defense {did}: strong delivery.",
                    "delivery_and_qa_summary": {"reading_profile": "Independent delivery"},
                    "meta": {"mode": "offline_calibrated"},
                    "markdown": f"# Video Defense Analysis Report: `{did}`\n",
                },
            }

        with tempfile.TemporaryDirectory() as tmp:
            src_video = Path(tmp) / "day_recording.mp4"
            src_video.write_bytes(b"fake-long-video")
            out_dir = Path(tmp) / "run_out"

            with patch("backend.app.video_analysis.pipeline.get_media_duration_sec", return_value=5400.0), \
                 patch("backend.app.video_analysis.pipeline.segment_long_recording", return_value=fake_plan), \
                 patch("backend.app.video_analysis.pipeline.cut_defense_clip", side_effect=fake_cut), \
                 patch("backend.app.video_analysis.pipeline._run_single_defense_analysis", side_effect=fake_single):
                session = run_video_analysis(
                    src_video,
                    track="Research",
                    llm_provider="offline",
                    segmentation_mode="auto",
                    output_dir=out_dir,
                    keep_clips=True,
                )

            self.assertEqual(session["mode"], "multi_defense")
            self.assertEqual(session["segmentation"]["defenses_detected"], 3)
            self.assertEqual(session["segmentation"]["defenses_succeeded"], 2)
            self.assertEqual(session["segmentation"]["defenses_failed"], 1)
            self.assertEqual(session["defenses"][0]["status"], "completed")
            self.assertEqual(session["defenses"][0]["clip_filename"], "01_Иванов_Иван.mp4")
            self.assertEqual(session["defenses"][1]["status"], "failed")
            # Speaker 3 discovered via Slide 1 OCR should rename defense_id & clip!
            self.assertEqual(session["defenses"][2]["speaker_name"], "Петрова Мария")
            self.assertEqual(session["defenses"][2]["defense_id"], "03_Петрова_Мария")
            self.assertEqual(session["defenses"][2]["clip_filename"], "03_Петрова_Мария.mp4")
            self.assertTrue((out_dir / "clips" / "03_Петрова_Мария.mp4").is_file())
            self.assertTrue((out_dir / "defenses" / "03_Петрова_Мария" / "report.md").is_file())
            self.assertIn("Петрова Мария", session["report"]["markdown"])
            self.assertIn("Иванов Иван", session["report"]["markdown"])


if __name__ == "__main__":
    unittest.main()
