import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pymupdf
from fastapi import FastAPI

from backend.app.llm.client import _openrouter
from backend.app.presentations.candidate_plan import metadata
from backend.app.presentations.candidate_visual import inspect_page
from backend.app.presentations.config import LUNA_MODEL, Settings
from backend.app.presentations.models import PresentationResult
from backend.app.presentations.pipeline import RC_REVISION, PresentationPipeline
from backend.app.presentations.queue import PresentationQueue
from backend.app.presentations.router import get_queue, router
from backend.tests.test_presentation_claim_first import ClaimModel


class CandidateTests(unittest.IsolatedAsyncioTestCase):
    def test_metadata_requires_corresponding_blank_page(self):
        page = {"number": 4, "text": "Спасибо за внимание!"}
        analysis = {
            "types": ["Благодарность"],
            "description": "Благодарность за внимание",
            "facts": [],
        }
        rows = [{"page": 4, "empty": "Самостоятельных проверяемых утверждений нет."}]
        self.assertTrue(metadata(page, analysis, rows, 4))
        self.assertFalse(metadata(page, analysis, [], 4))
        self.assertFalse(
            metadata(page, dict(analysis, description="График результатов"), rows, 4)
        )
        self.assertFalse(
            metadata(
                page, analysis, [*rows, {"page": 4, "claims": [{"rules": ["P11"]}]}], 4
            )
        )

    def test_ocr_failure_preserves_density(self):
        with (
            patch(
                "backend.app.presentations.candidate_visual.render",
                return_value=(
                    {"small": 950, "chars": 980, "sample": "test"},
                    [[0, 0, 1, 1]],
                    [b"png", b"png"],
                ),
            ),
            patch(
                "backend.app.presentations.candidate_visual.words",
                side_effect=FileNotFoundError,
            ),
        ):
            obs = inspect_page("test", {"number": 1}, None)
            self.assertEqual(obs["error"], "FileNotFoundError")
            self.assertEqual([x["rule"] for x in obs["proposals"]], ["P13"])

    async def test_no_operator_fallback_on_compat_retry(self):
        client = AsyncMock()
        client.post.side_effect = [
            httpx.Response(
                404,
                json={
                    "error": {
                        "message": "No endpoints found to handle the requested parameters"
                    }
                },
            ),
            httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]}),
        ]
        with (
            patch.dict("os.environ", {"OPENROUTER_API_KEY": "dummy"}),
            patch("backend.app.llm.client.httpx.AsyncClient") as factory,
        ):
            factory.return_value.__aenter__.return_value = client
            await _openrouter(
                LUNA_MODEL,
                "s",
                "u",
                "presentation_rc1_summary",
                False,
                {"requests": 1, "estimatedInputTokens": 0},
            )
        self.assertEqual(client.post.call_count, 2)
        for call in client.post.call_args_list:
            pref = call.kwargs["json"]["provider"]
            self.assertEqual(pref["only"], ["openai"])
            self.assertFalse(pref["allow_fallbacks"])

    async def test_upload_to_both_pdfs(self):
        with (
            tempfile.TemporaryDirectory() as root,
            patch.object(Settings, "readiness", return_value=(True, None)),
        ):
            model = ClaimModel()
            queue = PresentationQueue(
                Settings(root=Path(root), reviewer_mode="selective"),
                pipeline_factory=lambda settings: PresentationPipeline(
                    settings, ask=model
                ),
            )
            app = FastAPI()
            app.include_router(router)
            app.dependency_overrides[get_queue] = lambda: queue
            with pymupdf.open() as pdf:
                for i in range(2):
                    p = pdf.new_page(width=960, height=540)
                    p.insert_text((50, 50), "F1 0.84", fontsize=20)
                    if i == 0:
                        for j in range(20):
                            p.insert_text(
                                (50, 80 + 18 * j),
                                "Detailed technical description of measurement conditions.",
                                fontsize=11,
                            )
                files = {"file": ("rc.pdf", pdf.tobytes(), "application/pdf")}
            url = "/api/presentations/jobs"
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                try:
                    rejected = await client.post(
                        url, files=files, data={"candidate": "true", "language": "en"}
                    )
                    self.assertEqual(rejected.status_code, 422)
                    response = await client.post(url, files=files)
                    self.assertEqual(response.status_code, 201, response.text)
                    job = response.json()
                    self.assertTrue(job["candidate"])
                    self.assertEqual(job["reviewerMode"], "full")
                    for _ in range(500):
                        state = queue.store.get(job["id"])
                        if state["status"] not in ("running", "queued"):
                            break
                        await asyncio.sleep(0.01)
                    self.assertIn(
                        state["status"], ("completed", "partial"), state.get("error")
                    )
                    job_url = url + "/" + job["id"]
                    raw = (await client.get(job_url + "/report.json")).json()
                    PresentationResult.model_validate(raw)
                    plan = raw["revisionPlan"]
                    self.assertEqual(raw["run"]["pipelineRevision"], RC_REVISION)
                    self.assertEqual(raw["summaryStatus"], "generated")
                    self.assertIn("claim_inventory", raw["run"]["promptHashes"])
                    self.assertEqual(
                        (await client.get(job_url + "/result?with_plan=true")).json()[
                            "revisionPlan"
                        ],
                        plan,
                    )
                    item = next(
                        c["items"][0]
                        for c in plan["cards"]
                        if c["items"][0]["id"] == "visual:P13:1"
                    )
                    self.assertTrue(item["evidence"][0]["bbox"])
                    self.assertEqual(item["status"], "recommendation")
                    for suffix in ("", "?view=plan"):
                        response = await client.get(job_url + "/report.pdf" + suffix)
                        self.assertEqual(response.status_code, 200)
                        with pymupdf.open(
                            stream=response.content, filetype="pdf"
                        ) as pdf:
                            self.assertIn(
                                "мелкимшрифтом",
                                "".join("".join(p.get_text() for p in pdf).split()),
                            )
                finally:
                    await queue.stop()
