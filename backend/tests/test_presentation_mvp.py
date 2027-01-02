"""Regression cases for the candidate, using synthetic data independent of benchmark PDFs."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from backend.app.presentations.author_edits import compact, reanchor, warnings
from backend.app.presentations.candidate_plan import action, add_visual, finish_plan
from backend.app.presentations.claim_first import ClaimFirst, Decision, Inventory
from backend.app.presentations.claim_recovery import (
    column_quote,
    completed_rows,
    source_blocks,
)
from backend.app.presentations.config import Settings
from backend.app.presentations.models import Evidence


def block(i, text, x=1, y=1):
    return {"id": f"s1-b{i}", "text": text, "bbox": [x, y, x + 40, y + 10]}


def engine(candidate=True):
    pipe = SimpleNamespace(
        settings=Settings(candidate=candidate),
        numbers={1},
        fatal=False,
        sections=[],
        analyses={1: None},
        rules=[dict(id="P9", scope="deck", requirement="Compare")],
        snapshot=dict(
            source={"sha256": "a"},
            slides=[
                dict(number=1, textBlocks=[block(1, "Data"), block(2, "Test", y=11)])
            ],
        ),
    )
    return ClaimFirst(pipe)


def edit(key, text, section="fix", rule="P11", page=1):
    return dict(
        id=key,
        section=section,
        rule=rule,
        targets=[page],
        changes=[],
        task=rule,
        note="",
        basis="observed",
        language="ru",
        claim="",
        slideScoped=False,
        text=text,
        repeats=[],
        evidence=[
            dict(slideNumber=page, source="text", quote="source", blockId=f"s{page}-b1")
        ],
    )


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    def test_only_complete_rows(self):
        raw = '{"results":[{"id":"a","text":"}"} , {"id":"b","nested":{"id":"c"}'
        self.assertEqual(completed_rows(raw)["results"], [{"id": "a", "text": "}"}])
        self.assertEqual(completed_rows('{"other":[{"id":"bad"}]}')["results"], [])

    async def test_preserve_multiblock(self):
        cf = engine()
        cf.pipe.call = AsyncMock(
            return_value=Inventory.model_validate(
                dict(
                    results=[
                        dict(
                            page=1,
                            claims=[
                                dict(
                                    text="Data Test",
                                    kind="method",
                                    rules=["P9"],
                                    block="s1-b1, s1-b2",
                                )
                            ],
                        )
                    ]
                )
            )
        )
        units, _ = cf.register(await cf.inventory([1]))
        self.assertEqual(units[0]["blockIds"], ["s1-b1", "s1-b2"])
        self.assertEqual(cf.trace["missingPages"], [])
        self.assertEqual(cf.trace["recoveredSpans"], [1])
        self.assertEqual(cf.pipe.call.await_count, 2)
        self.assertEqual(source_blocks("s1-b1,s2-b1", cf.pages[1]), [])
        self.assertEqual(source_blocks("s1-b1,s1-b1", cf.pages[1]), [])

    def test_column_evidence_requires_unique_continuation(self):
        ref = Evidence(
            source="text", slideNumber=1, blockId="s1-b3", quote="new measurement"
        )
        blocks = [
            block(1, "A new"),
            block(2, "another column", x=70),
            block(3, "measurement result", y=17),
        ]
        self.assertEqual(
            [x.blockId for x in column_quote(ref, {"textBlocks": blocks})],
            ["s1-b1", "s1-b3"],
        )
        blocks.append(block(4, "measurement result", y=17))
        self.assertIsNone(column_quote(ref, {"textBlocks": blocks}))
        blocks[3] = block(4, "missing words", y=12)
        self.assertIsNone(column_quote(ref, {"textBlocks": blocks}))

    def test_mixed_status_does_not_upgrade_uncertainty(self):
        unit = {"rules": ["P9"], "page": 1}
        d = Decision(
            id="c1.1",
            checks={"P9": "violation"},
            reason="2 observations",
            problems=[
                dict(
                    rule="P9",
                    target=1,
                    status=s,
                    text=s,
                    evidence=["s1-b1"],
                    basis="observed",
                )
                for s in ["violation", "uncertain"]
            ],
        )
        self.assertEqual(len(engine().accept(unit, d, [1])), 2)
        self.assertEqual(d.problems[1].status, "uncertain")
        self.assertIsNone(engine(False).accept(unit, d, [1]))
        d.checks["P9"] = "uncertain"
        self.assertIsNone(engine().accept(unit, d, [1]))
        d.checks["P9"] = "violation"
        d.problems[1].evidence = ["s9-b3"]
        self.assertIsNone(engine().accept(unit, d, [1]))

    def test_gap_cannot_produce_clean_summary(self):
        result = {"summary": "Подтверждённых нарушений не выявлено."}
        trace = {
            "missingPages": [3],
            "units": {
                "a": {
                    "reviewState": "missing",
                    "unit": dict(page=4, rules=["P9"], text="gap"),
                }
            },
        }
        plan = {"warnings": list(warnings(result, trace)), "cards": []}
        finish_plan(result, plan, [{"page": 5, "error": "timeout"}])
        self.assertTrue(plan["incomplete"])
        self.assertIn("неполная", result["summary"])
        self.assertIn("P9", plan["warnings"][1])
        self.assertEqual(len(plan["warnings"]), 3)


class PublicationTests(unittest.TestCase):
    def test_same_proof_different_features(self):
        msg = "Уточните место признака {} по таблице рангов. Замените значение 8 на 4 согласно измерению."
        a, b, c = [
            edit(str(i), msg.format(v))
            for i, v in enumerate(["sample_x", "sample_y", "sample_x"])
        ]
        c["evidence"].append(dict(slideNumber=3, quote="Extra"))
        kept, merged = compact([a, b, c], action)
        self.assertEqual([x["id"] for x in kept], ["0", "1"])
        self.assertEqual(merged["2"]["into"], "0")
        self.assertEqual(kept[0]["evidence"][-1]["quote"], "Extra")

    def test_anchor_must_be_unambiguous_and_relevant(self):
        x = edit("a", "Исправьте процент для 8 из 20 примеров.")
        x["evidence"].append(dict(slideNumber=4, quote="8 из 20"))
        reanchor(x)
        self.assertEqual(x["targets"], [4, 1])
        x["targets"] = [1]
        x["evidence"].append(dict(slideNumber=8, quote="8 из 20"))
        reanchor(x)
        self.assertEqual(x["targets"], [1])
        x["text"] = "Уберите вывод об эффекте. Наблюдалось 8 из 20."
        x["evidence"].pop()
        reanchor(x)
        self.assertEqual(x["targets"], [1])

    def test_guard_example_only_in_matching_context(self):
        fix = edit("a", "Покажите измерения скорости в режиме Alpha.")
        msg = "Поясните выбор режима Alpha, например: «Alpha повышает скорость»."
        advice = edit("b", msg, "advice")
        separate = edit("c", msg, "advice", page=4)
        kept, _ = compact([fix, advice, separate], action)
        self.assertEqual(len(kept), 3)
        self.assertNotIn("повышает", advice["text"])
        self.assertIn("Поясните выбор", advice["text"])
        self.assertEqual(separate["text"], msg)

    def test_visual_duplicate_requires_same_issue_and_region(self):
        for text, region, expected in [
            ("Расшифруйте цвета графика", [5, 5, 50, 50], 2),
            ("Слишком мелкие подписи на графике", [60, 60, 90, 90], 2),
            ("Слишком мелкие подписи на графике", [5, 5, 50, 50], 1),
        ]:
            x = edit("a", text, rule="P12")
            x["evidence"] = [dict(slideNumber=1, bbox=region)]
            plan = {"cards": [dict(section="fix", items=[x])]}
            obs = dict(
                page=1,
                regions=[[0.05, 0.05, 0.5, 0.5]],
                proposals=[dict(rule="P12", kind="raster", message="Increase size")],
            )
            add_visual(plan, obs, None, dict(width=100, height=100))
            self.assertEqual(len(plan["cards"]), expected)
