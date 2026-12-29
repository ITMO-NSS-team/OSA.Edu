"""RC3. Publication rules from stage 13, applied to this attempt only."""

import re

from .revision_plan import SECTIONS, TASKS, revision_plan
from .author_edits import compact, same_visual, warnings
from .edit_safety import values


def pages(items):
    return list(dict.fromkeys(n for x in items for n in x["targets"]))


def plain(text):
    return " ".join(text.lower().split())


def metadata(page, analysis, answers, count):
    """Only recognize a bounded title/closing template with corroborating analysis."""
    n = page["number"]
    if not analysis or not answers or any(x.get("page") != n for x in answers):
        return False
    if not any(
        re.search(
            r"проверяемых (?:исследовательских )?утверждений нет\b",
            plain(x.get("empty") or ""),
        )
        and not x.get("claims")
        for x in answers
    ):
        return False
    for x in answers:
        if not (x.get("claims") or x.get("empty")):
            return False
        for c in x.get("claims") or []:
            if (
                n != 1
                or c.get("rules")
                or not re.fullmatch(
                    "тема проекта|название работы", plain(c.get("kind", ""))
                )
            ):
                return False
            topic = re.sub(
                r"^(тема проекта|название работы)\s*[:—-]\s*",
                "",
                plain(c.get("text", "")),
            ).rstrip(".")
            if not topic or topic != plain(analysis["title"]):
                return False
    text = plain(page["text"])
    types = plain(" ".join(analysis["types"]))
    view = plain(
        analysis["description"]
        + " "
        + " ".join(x["value"] for x in analysis["facts"])
        + " "
        + " ".join(x.get("visual", "") + " " + x.get("empty", "") for x in answers)
    )
    if re.search(
        r"не удалось|нечитаб|не распознан|график|диаграм|таблиц|результат|метрик|вывод|процент|формул|сравнен|измерен|достиг|[%=<>]",
        view + " " + text,
    ):
        return False
    if n == count and "благодар" in types:
        return bool(
            re.fullmatch(r"спасибо( за внимание)?[!. ]*", text) and "благодар" in view
        )
    if n != 1 or "титульн" not in types or len(text) > 450:
        return False
    blocks = [plain(b["text"]) for b in page["textBlocks"]]
    if text != " ".join(blocks) or not any("руководител" in b for b in blocks):
        return False
    title = plain(analysis["title"])
    rest = text.replace(title, "", 1)
    return bool(
        title
        and title in text
        and re.fullmatch(
            r"[\d.]+\s+[^:]+студент:?\s+.{3,90}руководитель:?\s+.{3,110}", rest
        )
        and all(
            b in title or re.match(r"\d\d\.\d\d\.\d\d |студент|научный руководитель", b)
            for b in blocks
        )
        and all(
            re.match(
                r"тема |указано направление|студент |научный руководитель",
                plain(f["value"]),
            )
            for f in analysis["facts"]
        )
    )


def action(x):
    s = plain(x["text"])
    rule = x["rule"]
    if "балансиров" in s:
        return "balance"
    if rule == "P8":
        if re.search("разметк|меток|негативн", s):
            return "labels"
        if re.search("разделени|разбиени|обучен|обучающ", s):
            return "split"
        if re.search("услови|параметр|настройк|процедур", s) and re.search(
            "запуск|генераци|подсчёт", s
        ):
            return "protocol"
        if re.search("диаграмм|график", s) and re.search(
            "датасет|набор данных|данных и при", s
        ):
            return "chart"
    if re.search("статистическ|ухудшени|наблюдаем", s) and re.search(
        r"−\d|ниже|снизил", s
    ):
        return "neutrality"
    if re.search("времен|ускорени", s) and re.search("обучен", s):
        return "training_time"
    if re.search("несоглас|добавлен|расширени|согласуй|исходных", s) and re.search(
        "сценари|примеров|выборк|бенчмарк", s
    ):
        return "size"
    if re.search("расхожд|ранг", s) and re.search("важност|нелинейн|объяснител", s):
        return "importance"
    if re.search("услови|отбор|критери", s) and re.search("набор|кейсов", s):
        return "dataset"
    return ""


def terms(s):
    return {w[:6] for w in re.findall(r"[а-яёa-z]{5,}", plain(s))} - {
        "добавь",
        "укажит",
        "слайде",
        "слайд",
        "предст",
        "данных",
        "уточни",
        "резуль",
        "оставь",
        "только",
    }


def nums(s):
    return {
        x.replace(",", ".")
        for x in re.findall(r"(?<!\w)[−-]?\d+(?:[.,]\d+)?%?(?!\w)", s)
    }


def compatible(a, b, same):
    if (
        a["section"] != b["section"]
        or a["note"] == "conflict"
        or b["note"] == "conflict"
    ):
        return False
    if {action(a), action(b)} == {"split", "balance"}:
        return False
    if (
        a["claim"]
        and b["claim"]
        and not terms(a["claim"]) & terms(b["claim"])
        and all("практическ" in x["text"].lower() for x in (a, b))
    ):
        return False
    if a["origin"] != b["origin"] and (
        a["slideScoped"] or b["slideScoped"] or a["section"] == "missing"
    ):
        return False
    if a["origin"] == b["origin"]:
        return True
    if (a["id"], b["id"]) in same and a["rule"] == b["rule"]:
        return True
    shared = set(a["targets"]) & set(b["targets"])
    ev = lambda x: {e["slideNumber"] for e in x["evidence"]}
    context = shared or ev(a) & ev(b)
    if not context:
        return False
    common = terms(a["text"]) & terms(b["text"])
    qa, qb = nums(a["text"]), nums(b["text"])
    if action(a) == action(b) == "size" and len(ev(a) & ev(b)) >= 2:
        return bool(
            nums(a["text"] + " " + a["claim"]) & nums(b["text"] + " " + b["claim"])
        )
    if qa and qb and not qa & qb:
        return False
    if (
        action(a)
        and action(a) == action(b)
        and (len(common) >= 2 or (shared and a["rule"] == b["rule"]))
    ):
        return True
    if (
        shared
        and a["rule"] == b["rule"]
        and len(common) >= 5
        and (qa & qb or len(common) >= 8)
    ):
        return True
    return bool(
        len(common) >= 3 and qa & qb and len(qa & qb) >= 2 and a["rule"] == b["rule"]
    )


def group(items, t):
    same = set()
    for g in t.get("deduplication", {}).get("groups", []):
        ids = [g["canonicalId"], *g["duplicateIds"]]
        same.update((a, b) for a in ids for b in ids)
    result = []
    for x in items:
        bucket = next(
            (b for b in result if all(compatible(x, y, same) for y in b)), None
        )
        if bucket is None:
            bucket = []
            result.append(bucket)
        bucket.append(x)
    return result


def guard(x, corrections):
    text = x["text"]
    changes = []
    # Distinguish no evidence in the presentation from a claim about what the team did.
    text, n = re.subn(
        r"; ([^;«».,]+?) отдельно не (?:проверял|оценивал)(ся|ась|ось)\b",
        lambda m: (
            "; "
            + m[1]
            + " в презентации отдельно не подтвержден"
            + {"ся": "", "ась": "а", "ось": "о"}[m[2]]
        ),
        text,
    )
    text, m = re.subn(
        r"(\bчто [^,;]+?) не оценивалось,",
        r"\1 в презентации не подтверждено измерениями,",
        text,
    )
    if n or m:
        changes.append("scope")
    # Remove only the unmeasured inference in an example. Retain the measured comparison.
    if re.search("только.*измерени", text, re.IGNORECASE):
        text, n = re.subn(r"(«[^»]+), но увеличивает задержку[^»]*»", r"\1»", text)
        if n:
            changes.append("unsupported_example")
    metrics = lambda s: set(re.findall(r"\b[A-Z][A-Za-z]+(?:@\d+)?\b", s))
    verified = set().union(*(metrics(c) for c in corrections if "п.п." in c))

    def units(match):
        if not metrics(match[0]) & verified:
            return match[0]
        changes.append("units")
        return ". Уточните единицы и базу сравнения."

    text = re.sub(
        r":\s*например[,:]\s*«[^»]*\d+%[^»]*»(?: или «[^»]+»)?[^.]*\.",
        units,
        text,
        flags=re.IGNORECASE,
    )
    if re.search(r"процент и дроб|процент.*числ", text, re.IGNORECASE):
        for e in x["evidence"]:
            match = re.search(
                r"(\d+(?:[.,]\d+)?)\s*%\s*\((\d+)\s+из\s+(\d+)", e.get("quote", "")
            )
            if match:
                shown, a, b = match.groups()
                if (
                    0 < int(a) <= int(b)
                    and abs(float(shown.replace(",", ".")) - 100 * int(a) / int(b))
                    > 0.5
                ):
                    value = f"{100 * int(a) / int(b):.1f}".replace(".", ",")
                    text += (
                        f" Если верны исходные количества, {a} из {b} дают {value}%."
                    )
                    changes.append("ratio")
                    break
    targets = x["targets"]
    denominator = re.search(r"знаменател\w* (\d+)", text, re.IGNORECASE)
    if denominator and len(targets) > 1:
        locations = {
            e["slideNumber"]
            for e in x["evidence"]
            if e["slideNumber"] in targets
            and re.search(r"/\s*" + denominator[1] + r"\b", e.get("quote", ""))
        }
        if len(locations) == 1:
            targets = sorted(targets, key=lambda n: n not in locations)
            if targets != x["targets"]:
                changes.append("anchor")
    replacement = re.search("замените «([^»]+)»", text, re.IGNORECASE)
    if replacement:
        matches = {
            e["slideNumber"]
            for e in x["evidence"]
            if plain(replacement[1]) in plain(e.get("quote", ""))
        }
        phrase = replacement[1]
        if not matches and nums(phrase) and len(terms(phrase)) >= 2:
            matches = {
                e["slideNumber"]
                for e in x["evidence"]
                if nums(phrase) <= nums(e.get("quote", ""))
                and terms(phrase) <= terms(e.get("quote", ""))
            }
        if len(matches) == 1 and not matches.intersection(targets):
            targets = [*matches, *targets]
            changes.append("anchor")
    # The author must not receive instructions addressed to the Reviewer.
    text = re.sub(
        r"^Замените исходную формулировку замечания на: «([^»]+)»[.]?",
        lambda m: m[1].rstrip(".") + ".",
        text,
    )
    return dict(x, text=text, changes=changes, targets=targets)


def priority(x):
    s = x["text"].lower()
    arithmetic = bool(
        re.search(
            r"арифмет|расхожд|процент и дроб|несогласов|согласуй|согласова|п\.п\.|ранг|противореч",
            s,
        )
    )
    concrete = bool(x["evidence"] and (nums(s) or "«" in s))
    return (
        not arithmetic,
        not concrete,
        x["basis"] == "absence",
        -len(nums(s)),
        len(s),
    )


def refined_plan(result, trace):
    plan = revision_plan(result, trace=trace)
    items = []
    original = plan["cards"]
    for i, card in enumerate(original):
        for x in card["items"]:
            f = trace.get("findings", {}).get(x["id"], {})
            items.append(
                dict(
                    x,
                    origin=i,
                    claim=f.get("sourceClaim", ""),
                    rationale=f.get("reason", ""),
                    reviewPages=(f.get("reviewer") or {}).get("contextSlides", []),
                    basis=f.get("initial", {}).get("basis", ""),
                )
            )
    fixes = [x["text"] for x in items if x["section"] == "fix"]
    prepared = {x["id"]: guard(x, fixes) for x in items}
    for card in original:
        for detail in card.get("details", []):
            record = trace["findings"][detail["id"]]
            parent = prepared.get(record["duplicateOf"]["findingId"])
            if not parent or (detail["status"], detail["rule"]) != (
                parent["status"],
                parent["rule"],
            ):
                continue
            alias = dict(
                parent,
                **detail,
                claim=record.get("sourceClaim", ""),
                basis=record.get("initial", {}).get("basis", ""),
            )
            alias["rationale"] = record.get("reason", "")
            alias["reviewPages"] = (record.get("reviewer") or {}).get(
                "contextSlides", []
            )
            alias["text"] = re.sub(r"^Слайды? [0-9, ]+\. ", "", alias["text"])
            alias.pop("aliases", None)
            parent.setdefault("aliases", []).append(guard(alias, fixes))
    numeric = {
        s["number"]: values(s.get("text", "")) for s in result["snapshot"]["slides"]
    }
    for slide in result.get("slides", []):
        for fact in (slide.get("analysis") or {}).get("facts", []):
            numeric[slide["number"]].update(values(fact["value"]))
    for row in trace.get("findings", {}).values():
        for e in row.get("validatedEvidence", []):
            if e["slideNumber"] in numeric:
                numeric[e["slideNumber"]].update(
                    values(e.get("quote") or e.get("observation", ""))
                )
    items, merged = compact(list(prepared.values()), action, numeric)
    # Independent fixes must be equally visible in the short PDF.
    buckets = [[x] for x in items if x["section"] == "fix"]
    buckets.extend(group([x for x in items if x["section"] != "fix"], trace))
    buckets.sort(
        key=lambda b: (list(SECTIONS).index(b[0]["section"]), min(map(priority, b)))
    )
    cards = []
    for b in buckets:
        lead = b[0]
        sources = sorted({e["slideNumber"] for x in b for e in x["evidence"]})
        notes = list(
            dict.fromkeys(note for x in b for note in original[x["origin"]]["notes"])
        )
        repeats = list({e["slideNumber"]: e for x in b for e in x["repeats"]}.values())
        cards.append(
            {
                "section": lead["section"],
                "title": original[lead["origin"]]["title"],
                "rules": list(
                    dict.fromkeys(
                        r for x in b for r in [x["rule"], *x.get("alsoRules", [])]
                    )
                ),
                "targets": pages(b),
                "sources": sources,
                "notes": notes,
                "repeats": repeats,
                "items": b,
            }
        )
    notices = list(dict.fromkeys(warnings(result, trace)))
    return dict(
        plan,
        cards=cards,
        version="RC3",
        warnings=notices,
        merged=merged,
        incomplete=bool(notices) or plan["incomplete"],
    )


def add_visual(plan, observation, analysis, slide):
    n = observation["page"]
    for proposal in observation["proposals"]:
        rule = proposal["rule"]
        proposal.pop("suppressed", None)
        proposal.pop("coveredBy", None)
        ev = {
            "slideNumber": n,
            "source": "image",
            "observation": (analysis or {}).get("title") or f"Слайд {n}",
            "quote": "",
        }
        if rule == "P13":
            boxes = observation["typography"]["boxes"]
        else:
            boxes = [
                [
                    a * slide["width"],
                    b * slide["height"],
                    c * slide["width"],
                    d * slide["height"],
                ]
                for a, b, c, d in observation["regions"]
            ]

        # Only suppress a local hint when the existing edit covers the same
        # defect and the affected regions. A legend and a small screenshot may overlap.
        def overlaps(box, ref):
            left, top = max(box[0], ref[0]), max(box[1], ref[1])
            right, bottom = min(box[2], ref[2]), min(box[3], ref[3])
            area = (box[2] - box[0]) * (box[3] - box[1])
            return (
                area > 0 and max(0, right - left) * max(0, bottom - top) >= 0.5 * area
            )

        for card in plan["cards"]:
            if card["section"] != "fix":
                continue
            for other in card["items"]:
                if (
                    other["rule"] != rule
                    or n not in other["targets"]
                    or not same_visual(proposal["kind"], other)
                ):
                    continue
                regions = [
                    ref["bbox"]
                    for ref in other["evidence"]
                    if ref["slideNumber"] == n and ref.get("bbox")
                ]
                if boxes and all(
                    any(overlaps(b, ref) for ref in regions) for b in boxes
                ):
                    proposal["suppressed"] = True
                    proposal["coveredBy"] = other["id"]
                    break
            if proposal.get("suppressed"):
                break
        if proposal.get("suppressed"):
            continue
        if boxes:
            ev["bbox"] = [
                max(0, min(box[0] for box in boxes)),
                max(0, min(box[1] for box in boxes)),
                min(slide["width"], max(box[2] for box in boxes)),
                min(slide["height"], max(box[3] for box in boxes)),
            ]
        item = {
            "id": f"visual:{rule}:{n}",
            "status": "recommendation",
            "section": "fix",
            "rule": rule,
            "targets": [n],
            "text": proposal["message"],
            "evidence": [ev],
            "task": rule,
            "repeats": [],
            "note": "",
            "slideScoped": True,
            "language": "ru",
        }
        index = sum(c["section"] == "fix" for c in plan["cards"])
        plan["cards"].insert(
            index,
            {
                "section": "fix",
                "title": TASKS[rule][0],
                "rules": [rule],
                "targets": [n],
                "sources": [n],
                "notes": [
                    "Рекомендация по результатам локального анализа. Проверьте при показе. На балл не влияет."
                ],
                "repeats": [],
                "items": [item],
            },
        )


async def build_candidate(result, trace, source, progress):
    import asyncio
    import logging

    from .candidate_visual import inspect_page

    plan = refined_plan(result, trace)
    records = []
    slides = result["snapshot"]["slides"]
    for slide, processed in zip(slides, result["slides"], strict=True):
        n = slide["number"]
        await progress(
            94 + int(5 * n / len(slides)),
            f"Проверяем читаемость слайдов локально · {n}/{len(slides)}",
        )
        try:
            record = await asyncio.to_thread(
                inspect_page, source, slide, processed["analysis"]
            )
            add_visual(plan, record, processed["analysis"], slide)
        except Exception as exc:
            logging.getLogger(__name__).exception(
                "RC3 visual inspection failed for slide %s", n
            )
            record = {"page": n, "error": type(exc).__name__}
        records.append(record)
    finish_plan(result, plan, records)
    return plan, records


def finish_plan(result, plan, records):
    if plan.get("version") == "RC3":
        # Visual suggestions are not criterion violations. Technical gaps stay explicit.
        for card in plan["cards"]:
            if card["section"] == "missing":
                card["section"] = "review"
                card["notes"] = list(
                    dict.fromkeys(
                        ["Проверка не завершена. Сверьте вручную.", *card["notes"]]
                    )
                )
                for item in card["items"]:
                    item["section"] = "review"
            if card["items"][0]["id"].startswith("visual:"):
                card["section"] = card["items"][0]["section"] = "advice"
        plan["cards"].sort(
            key=lambda c: ("fix", "review", "missing", "advice").index(c["section"])
        )
        # Build navigation only from the final publication, after guards and deduplication.
        focus = []
        for card in plan["cards"]:
            if card["section"] != "fix":
                continue
            where = f"Слайд {card['targets'][0]}" if card["targets"] else "Вся работа"
            line = f"{where} · {card['title']}"
            if line not in focus:
                focus.append(line)
            if len(focus) == 3:
                break
        result["summary"] = "\n".join(focus) or (
            "Сначала уточните открытые вопросы."
            if any(c["section"] in ("review", "missing") for c in plan["cards"])
            else "В проверенных материалах обязательных правок не выявлено."
        )
        result["summaryStatus"] = "generated"
    skipped = [str(r["page"]) for r in records if r.get("error")]
    if skipped:
        plan["warnings"].append(
            "Локальная проверка читаемости выполнена частично. Проверьте слайды вручную — "
            + ", ".join(skipped)
            + "."
        )
        plan["incomplete"] = True
    plan["visualPages"] = len(records) - len(skipped)
    if plan["warnings"]:
        plan["incomplete"] = True
        if not any(
            x["status"] == "violation"
            for c in plan["cards"]
            if c["section"] == "fix"
            for x in c["items"]
        ):
            result["summaryStatus"] = "fallback"
            result["summary"] = (
                "Проверка неполная. До уточнения пропущенных пунктов нельзя исключить нарушения."
            )
