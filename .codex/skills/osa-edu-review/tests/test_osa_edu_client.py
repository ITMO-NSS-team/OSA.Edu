from __future__ import annotations

import argparse
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    import pymupdf
except ImportError:
    pymupdf = None


SCRIPT = Path(__file__).parents[1] / "scripts" / "osa_edu_client.py"
SPEC = importlib.util.spec_from_file_location("osa_edu_client", SCRIPT)
assert SPEC and SPEC.loader
CLIENT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CLIENT)


@unittest.skipIf(pymupdf is None, "pymupdf is not installed")
class AppendixCutoffTests(unittest.TestCase):
    def test_trailing_appendix_is_removed_but_toc_entry_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.pdf"
            target = Path(directory) / "prepared" / "source.pdf"
            document = pymupdf.open()
            for index in range(10):
                page = document.new_page()
                text = f"Chapter page {index + 1}"
                if index == 0:
                    text = "Contents\nReferences ........ 7\nAppendix A. Publications ........ 8"
                elif index == 6:
                    text = "References\n1. Example reference."
                elif index == 7:
                    text = "Appendix A. Publications"
                elif index > 7:
                    text = "Embedded article text"
                page.insert_text((72, 72), text)
            document.save(source)
            document.close()

            result = CLIENT._prepare_pdf_without_appendices(source, target)

            self.assertEqual(10, result["original_page_count"])
            self.assertEqual(7, result["submitted_page_count"])
            self.assertEqual(8, result["cutoff_page"])
            prepared = pymupdf.open(target)
            try:
                self.assertEqual(7, len(prepared))
            finally:
                prepared.close()

    def test_missing_reliable_boundary_fails_closed(self) -> None:
        document = pymupdf.open()
        try:
            for _ in range(4):
                page = document.new_page()
                page.insert_text((72, 72), "Main text")
            with self.assertRaisesRegex(CLIENT.OsaEduError, "Не удалось надёжно"):
                CLIENT._appendix_cutoff(document)
        finally:
            document.close()


class VideoCheckClientTests(unittest.TestCase):
    def test_parse_checks_accepts_video(self) -> None:
        self.assertEqual(CLIENT._parse_checks("video"), ["video"])

    def test_run_video_auto_selects_tinyasr_on_cpu_and_downloads_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            media = root / "defense.mp4"
            media.write_bytes(b"fake-mp4")
            args = argparse.Namespace(
                file=media,
                base_url="http://127.0.0.1:8787",
                track="Research",
                asr_model="",
                no_slides=False,
                llm_provider="auto",
                segmentation_mode="auto",
                chunk_min=10,
                timeout_seconds=60,
                poll_seconds=0.01,
            )

            submitted_fields: dict[str, str] = {}

            def fake_json_req(_base, path, **_kw):
                if path == "/api/video-analysis/status":
                    return {"audioReady": True, "device": "cpu", "fasterWhisperReady": False, "tinyasrReady": True}
                if path == "/api/video-analysis/jobs/vid-1":
                    return {"id": "vid-1", "status": "completed", "progress": 100, "summary": {"isMultiDefense": True}}
                raise AssertionError(f"Unexpected path: {path}")

            def fake_submit(_base, path, _file, fields, **_kw):
                self.assertEqual(path, "/api/video-analysis/jobs")
                submitted_fields.update(fields)
                return {"id": "vid-1", "status": "queued"}

            def fake_download(_base, path, target):
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(path.encode("utf-8"))
                return str(target.resolve())

            with patch.object(CLIENT, "_json_request", side_effect=fake_json_req), \
                 patch.object(CLIENT, "_submit", side_effect=fake_submit), \
                 patch.object(CLIENT, "_download", side_effect=fake_download):
                out = CLIENT._run_video(args, root)

            self.assertEqual(submitted_fields["asrModel"], "tinyasr")
            self.assertEqual(out["status"], "completed")
            self.assertIn("report_json", out["artifacts"])
            self.assertIn("report_markdown", out["artifacts"])
            self.assertIn("reports_zip", out["artifacts"])
            self.assertEqual(out["artifact_errors"], [])


if __name__ == "__main__":
    unittest.main()
