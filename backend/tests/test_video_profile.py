"""Offline checks for the transcript-only video MVP."""

from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from backend.app import queue
from backend.app.rules.registry import rules_for_profile


class VideoProfileTests(unittest.IsolatedAsyncioTestCase):
    def test_registry_keeps_all_criteria_and_marks_slide_rule_unavailable(self):
        rules = rules_for_profile("video")
        self.assertEqual([f"VIDEO-V{i}" for i in range(1, 16)], [rule["id"] for rule in rules])
        self.assertEqual("unavailable", rules[0]["routing"]["strategy"])
        self.assertTrue(all(rule["routing"]["selectors"] == ["whole_document"] for rule in rules[1:]))

    async def test_queue_skips_thesis_mapping_and_schedules_check(self):
        document = {
            "text": "[0.00 -> 10.00] " + "Speech about the experiment. " * 8,
            "blocks": [
                {"id": "p1-b1", "text": "[0.00 -> 10.00] Speech about the experiment.", "page": 1},
                {"id": "p2-b1", "text": "[10.00 -> 20.00] Here are the results.", "page": 2},
            ],
        }
        job = {"id": "video-test", "profile": "video", "model": "offline", "provider": "host"}
        updates = []

        async def update(_job_id, fields):
            updates.append(fields)

        with (
            patch.object(queue, "_obtain_document", new=AsyncMock(return_value=(document, "/tmp/extracted.json"))),
            patch.object(queue, "update_job", side_effect=update),
            patch.object(queue, "save_extracted"),
            patch.object(queue, "AUTO_DELETE_SOURCE", False),
            patch.object(queue, "build_document_map", new=AsyncMock()) as mapper,
        ):
            await queue._prepare_structure(job)

        mapper.assert_not_awaited()
        self.assertEqual("queued_check", updates[-1]["status"])
        video_map = updates[-1]["documentMap"]
        self.assertEqual(("p1-b1", "p2-b1"), (
            video_map["elements"][0]["startBlockId"],
            video_map["elements"][0]["endBlockId"],
        ))
        self.assertTrue(video_map["review"]["autoConfirmed"])


if __name__ == "__main__":
    unittest.main()
