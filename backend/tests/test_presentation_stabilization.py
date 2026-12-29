"""Offline RC3 regressions. None of the examples depend on the benchmark."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from pydantic import ValidationError

from backend.app.presentations.author_edits import compact
from backend.app.presentations.candidate_plan import action, finish_plan
from backend.app.presentations.claim_first import ReviewedFinding
from backend.app.presentations.edit_safety import arithmetic, guard_replacements
from backend.app.presentations.independent_findings import (
    DecisionBatch,
    independent_decisions,
)
from backend.tests.test_presentation_mvp import edit


def finding(key="a", **kwargs):
    return dict(
        dict(
            findingId=key,
            verdict="violation",
            claimSupport="supported",
            reason="Есть прямая цитата.",
            defect="confirmed",
            refutedElsewhere=False,
        ),
        **kwargs,
    )


class ReviewerTests(unittest.IsolatedAsyncioTestCase):
    def test_requires_consistency(self):
        for data in (
            dict(defect="unproven"),
            dict(claimSupport="absent"),
            dict(refutedElsewhere=True, contextSlides=[2]),
            dict(verdict="recommendation", defect="unproven"),
        ):
            with self.assertRaises(ValidationError):
                ReviewedFinding(**finding(**data))

    async def test_only_downgrade_without_basis_is_retried(self):
        demoted = finding(
            "b",
            verdict="recommendation",
            defect="unproven",
            explanation="Уточните базу.",
        )
        pipe = SimpleNamespace(
            context=[],
            sections=[],
            facts=[],
            rules=[],
            numbers={1, 2},
            errors=[],
            fatal=False,
            call=AsyncMock(
                side_effect=[
                    DecisionBatch(results=[finding(), demoted]),
                    DecisionBatch(
                        results=[
                            dict(
                                demoted,
                                changeBasis="На втором слайде есть оговорка.",
                                refutedElsewhere=True,
                                contextSlides=[2],
                            )
                        ]
                    ),
                ]
            ),
        )
        ready = {
            k: dict(
                findingId=k,
                ruleId="P8",
                evidence=[],
                relatedSlides=[],
                anchorSlides=[1],
                initialStatus="violation",
            )
            for k in ("a", "b")
        }
        decisions, missing, attempts = await independent_decisions(
            pipe, ready, "finding_reviewer", "test", schema=ReviewedFinding
        )
        self.assertEqual(attempts[0]["unresolved"], {"b": "missing_change_basis"})
        self.assertEqual(attempts[1]["requested"], ["b"])
        self.assertEqual(decisions["b"].verdict, "recommendation")
        self.assertFalse(missing)
        self.assertFalse(pipe.errors)

    def test_anchor_is_not_another_slide(self):
        row = ReviewedFinding(
            **finding(
                verdict="rejected",
                defect="unproven",
                changeBasis="Уже есть",
                refutedElsewhere=True,
                contextSlides=[1],
            )
        )
        self.assertEqual(
            row.needs_revision({"anchorSlides": [1], "initialStatus": "violation"}),
            "missing_counter_source",
        )


class GuardTests(unittest.TestCase):
    def test_arithmetic(self):
        for sentence, reason in [
            ("Доля выросла с 20% до 30%, на 50%", ""),
            ("Доля выросла с 20% до 30%, на 10 п.п.", ""),
            ("Доля выросла с 20% до 30%, на 10%", "delta"),
            ("Доля выросла с 0,7 до 0,6", "direction"),
            ("Доля снизилась с 0,7 до 0,6 на 10 п.п.", ""),
            ("Успешность 33,3% (1 из 3)", ""),
            ("Успешность 30% (1 из 3)", "ratio"),
            ("Успешность 30% (1 из 0)", "ratio"),
            ("Доля выросла с 0 до 20%, на 20%", "units"),
        ]:
            with self.subTest(sentence=sentence):
                self.assertEqual(arithmetic(sentence), reason)

    def test_scope_and_conflicting_replacements(self):
        a, b, c = [
            edit(k, f"Запись: «Recall = {v}».", page=n)
            for k, v, n in [("a", "0,3", 1), ("b", "0,4", 1), ("c", "0,5", 4)]
        ]
        guard_replacements([a, b, c], {1: {0}, 4: {0.5}})
        self.assertEqual(a["changes"], ["unsafe_conflict"])
        self.assertNotIn("0,4", b["text"])
        self.assertEqual(c["changes"], [])

    def test_guard_does_not_change_direct_source(self):
        x = edit(
            "a",
            "Добавьте период. Замените на «Доля выросла с 30% до 10%». Опишите методику.",
        )
        x["evidence"][0]["quote"] = "Доля выросла с 30% до 10%"
        guard_replacements([x])
        self.assertNotIn("выросла", x["text"])
        self.assertIn("период", x["text"])
        self.assertIn("методику", x["text"])
        self.assertIn("выросла", x["evidence"][0]["quote"])

    def test_linked_source_for_measurements(self):
        x = edit("a", "Напишите: «Precision = 0,75».")
        x["reviewPages"] = [3]
        guard_replacements([x], {3: {0.75}})
        self.assertFalse(x["changes"])
        guard_replacements([x], {4: {0.75}})
        self.assertEqual(x["changes"], ["unsafe_source"])

    def test_different_units_in_related_advice(self):
        x = edit("a", "Напишите: «Recall вырос на 12%».")
        y = edit("b", "Приведите разницу Recall в п.п.", "advice")
        guard_replacements([x, y], {1: {12}})
        self.assertEqual(x["changes"], ["unsafe_units"])
        self.assertNotIn("12%", x["text"])


class PublicationTests(unittest.TestCase):
    def test_distinct_requirements_survive_two_merges(self):
        a = edit("a", "Поясните метод оценки.")
        b = edit("b", a["text"])
        b["aliases"] = [edit("c", "Опишите также критерий успеха.", page=2)]
        kept, merged = compact([a, b], action)
        self.assertEqual(len(kept), 1)
        self.assertEqual(merged["b"]["into"], "a")
        self.assertEqual([x["id"] for x in kept[0]["requirements"]], ["a", "b", "c"])
        self.assertEqual(kept[0]["supplements"][0]["id"], "c")
        self.assertIn(2, kept[0]["targets"])

    def test_same_test_several_series(self):
        rows = [
            edit(
                k,
                f"Добавьте к результату по {k} базу сравнения и статистический тест для +{n}%.",
                rule="P8",
            )
            for n, k in enumerate(["Alpha", "Beta"], 1)
        ]
        out, _ = compact(rows, action)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["text"].count("базу сравнения"), 1)
        self.assertIn("Alpha", out[0]["text"])
        self.assertIn("Beta", out[0]["text"])

    def test_distinct_action_on_same_graph(self):
        a = edit(
            "a", "Укажите базу сравнения и статистический тест для +8%.", rule="P8"
        )
        b = edit("b", "Укажите источник данных и период измерения.", rule="P8")
        out, _ = compact([a, b], action)
        self.assertEqual(len(out), 2)

    def test_no_unchecked_headline_or_visual_accusation(self):
        plan = dict(
            version="RC3",
            warnings=[],
            cards=[
                dict(
                    section="fix", items=[dict(id="visual:1", status="recommendation")]
                ),
                dict(
                    section="missing",
                    notes=[],
                    items=[dict(id="gap", status="not_checked")],
                ),
            ],
        )
        result = dict(summary="stale example")
        finish_plan(result, plan, [])
        self.assertNotIn("stale", result["summary"])
        self.assertEqual([c["section"] for c in plan["cards"]], ["review", "advice"])

    def test_explicit_anchor_for_fraction(self):
        item = edit(
            "a", "Поясните, как соотносятся 12 задач и 25 ответов при успешности 80%."
        )
        item["evidence"].append(dict(slideNumber=3, quote="Успешность 80% (20/25)"))
        kept, _ = compact([item], action)
        self.assertEqual(kept[0]["targets"], [3, 1])

    def test_false_conflict_across_series(self):
        x = edit("a", "Замените на «−10,0 п.п.».")
        y = edit("b", "Замените на «−20,0 п.п.».")
        guard_replacements([x, y], {1: {10, 20}})
        self.assertFalse(x["changes"] or y["changes"])

    def test_scope_and_units_are_independent(self):
        x = edit(
            "a", "Укажите ограничение по периоду. Напишите: «Recall вырос на 12%»."
        )
        y = edit("b", "Приведите разницу Recall в п.п.", "advice")
        guard_replacements([x, y], {1: {12}})
        self.assertIn("периоду", x["text"])
        self.assertNotIn("12%", x["text"])

    def test_unquoted_instruction(self):
        item = edit("x", "Исправьте на: доля выросла с 10% до 5%.")
        guard_replacements([item])
        self.assertIn("unsafe_direction", item["changes"])
        self.assertNotIn("выросла", item["text"])

    def test_same_test_separate_requirements(self):
        rows = [
            edit(
                k,
                f"Добавьте к результату по {k} базу сравнения и статистический тест для +{n}%.",
                rule="P8",
            )
            for n, k in enumerate(["Alpha", "Beta"], 1)
        ]
        rows[1]["text"] += " Укажите также период наблюдения."
        out, _ = compact(rows, action)
        self.assertIn(
            "период",
            " ".join(
                x["text"] for lead in out for x in [lead, *lead.get("supplements", [])]
            ),
        )

    def test_matrix_requires_same_axis_and_source(self):
        rows = []
        for i, (name, axis, label) in enumerate(
            [
                ("Alpha", "экспорт данных", "Да"),
                ("Beta", "экспорт данных", "Нет"),
                ("Gamma", "импорт данных", "Да"),
            ]
        ):
            row = edit(
                str(i),
                f"Обозначьте таблицу как качественное сравнение и поясните основание отметки «{label}». Укажите сопоставимые данные и условия.",
                rule="P10",
            )
            row["claim"] = (
                name + (" не" if label == "Нет" else "") + " поддерживает " + axis
            )
            rows.append(row)
        out, _ = compact(rows, action)
        self.assertEqual(len(out), 2)
        self.assertIn("Beta", out[0]["text"])
        self.assertNotIn("Gamma", out[0]["text"])
