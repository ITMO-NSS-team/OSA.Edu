"""Conservative checks on proposed copy. Never alter source quotations or decisions."""

import re
from decimal import Decimal

NUMBER = r"[+−-]?\d+(?:[.,]\d+)?"
POINTS = r"(?:п\.\s*п\.|процентн\w*\s+пункт\w*)"
PAIR = re.compile(rf"\bс\s+({NUMBER})\s*(%?)\s+до\s+({NUMBER})\s*(%?)", re.IGNORECASE)
DELTA = re.compile(rf"({NUMBER})\s*({POINTS}|%)", re.IGNORECASE)
RATIO = re.compile(rf"({NUMBER})\s*%\s*\((\d+)\s*(?:из|/)\s*(\d+)")
PROPOSAL = re.compile(
    r"(?:\bна|например|напишите|уточните|запись|замен[уа]|показателями|данными|значениями|результатами|формулировк[ау]|исправьте|так|вместо «[^»]+»)\s*[:,]?\s*"
    r'[«“"](?P<copy>[^»”"]+)[»”"]',
    re.IGNORECASE,
)
METRIC = re.compile(
    r"\b[A-Za-z][A-Za-z0-9_-]+(?:@\d+)?\b|\b(?:точност|полнот|скорост|дол[яию]|задержк)\w*"
)
MEASUREMENT = re.compile(r"(?<![\w@])(\d+[.,]\d+|\d+(?=\s*%))")


def decimal(s):
    return Decimal(s.replace(",", ".").replace("−", "-"))


def close(actual, written):
    return abs(actual - decimal(written)) <= Decimal("0.5").scaleb(
        decimal(written).as_tuple().exponent
    )


def arithmetic(text):
    """Only parse explicitly paired operands, never infer a baseline from nearby scores."""
    for shown, a, b in RATIO.findall(text):
        if (
            not int(b)
            or int(a) > int(b)
            or not close(100 * Decimal(a) / Decimal(b), shown)
        ):
            return "ratio"
    for m in PAIR.finditer(text):
        a, b = decimal(m[1]), decimal(m[3])
        before = re.split(r"[;!?]|\.\s+", text[: m.start()])[-1].lower()
        down = re.search("снизил|уменьшил|сократил|упал", before)
        up = re.search("вырос|возрос|увеличил|повысил", before)
        if bool(up) != bool(down) and ((up and a >= b) or (down and a <= b)):
            return "direction"
        tail = re.split(r"[;!?]|\.\s+(?=[А-ЯA-Z])|\bс\s+\d", text[m.end() :], 1)[0][:80]
        delta = DELTA.search(tail)
        if not delta or not re.search(
            r"изменен|разн|прирост|рост|снижени|на\s|^[\s,:()—]*[+−-]",
            tail,
            re.IGNORECASE,
        ):
            continue
        if delta[2] == "%":
            if a == 0 or "абсолют" in tail.lower():
                return "units"
            expected = 100 * (b - a) / a
        else:
            expected = (b - a) if m[2] or m[4] else 100 * (b - a)
        if down and delta[1][0].isdigit():
            expected = abs(expected)
        if not close(expected, delta[1]):
            return "delta"
    return ""


def metrics(s):
    return {v.lower() for v in METRIC.findall(s)}


def values(s):
    return {decimal(v) for v in re.findall(r"(?<![\w@])\d+(?:[.,]\d+)?", s)}


def scope(x):
    return (
        set(x["targets"])
        | set(x.get("reviewPages", []))
        | {e["slideNumber"] for e in x["evidence"]}
    )


def risks(items):
    # Compare like-for-like replacement claims only. E.g. "A = 0.3" vs "A = 0.4".
    proposed = {}
    conflicts = set()
    for x in items:
        for m in PROPOSAL.finditer(x["text"]):
            copy = m["copy"]
            if not MEASUREMENT.search(copy) or not metrics(copy):
                continue
            key = re.sub(NUMBER, "#", copy.casefold())
            vector = [decimal(n) for n in re.findall(NUMBER, copy)]
            for other, prev in proposed.setdefault(key, []):
                if set(x["targets"]) & set(other["targets"]) and vector != prev:
                    conflicts.update((x["id"], other["id"]))
            proposed[key].append((x, vector))
    return conflicts


def guard_replacements(items, pages=None):
    points = [
        (scope(x), metrics(x["text"]))
        for x in items
        if re.search(POINTS, x["text"], re.IGNORECASE)
    ]
    conflicts = risks(items)
    for x in items:
        if x["section"] not in ("fix", "advice") or x["slideScoped"]:
            continue
        refs = scope(x)
        sources = " ".join(
            e.get("quote") or e.get("observation", "") for e in x["evidence"]
        )
        supported = values(sources)
        for n in refs:
            supported.update((pages or {}).get(n, ()))
        original = x["text"]
        proposals = list(PROPOSAL.finditer(original))
        # Also check explicit, unquoted replacements. Leave the disputed source
        # and ordinary diagnostic descriptions outside the arithmetic parser.
        if not proposals:
            bare = re.search(
                r"(?:напишите|замените на|исправьте на)\s*:\s*(?P<copy>[^«»\n]+)",
                original,
                re.IGNORECASE,
            )
            if bare and arithmetic(bare["copy"]):
                proposals = [bare]
        for m in reversed(proposals):
            copy = m["copy"]
            reason = arithmetic(copy)
            if x["id"] in conflicts and MEASUREMENT.search(copy):
                reason = "conflict"
            if (
                "%" in copy
                and re.search(
                    r"вырос|улучш|снизи|прирост|возрос|увелич|[+−-]\d",
                    copy,
                    re.IGNORECASE,
                )
                and not re.search("относительн", copy, re.IGNORECASE)
            ):
                if re.search(r"абсолют", copy, re.IGNORECASE) or (
                    not PAIR.search(copy)
                    and any(
                        metrics(copy) & names and refs & pageset
                        for pageset, names in points
                    )
                ):
                    reason = "units"
            if not reason:
                # A calculated change can be absent verbatim when both operands are given.
                measurements = {decimal(v) for v in MEASUREMENT.findall(copy)}
                if PAIR.search(copy):
                    measurements = {
                        abs(decimal(m[k])) for m in PAIR.finditer(copy) for k in (1, 3)
                    }
                if RATIO.search(copy):
                    measurements.update(
                        decimal(n) for _, a, b in RATIO.findall(copy) for n in (a, b)
                    )
                    measurements.difference_update(
                        decimal(p) for p, _, _ in RATIO.findall(copy)
                    )
                # Percentage points can be recorded as a fraction or computed from two levels.
                missing = measurements - supported
                if missing and re.search(POINTS, copy, re.IGNORECASE):
                    endpoints = re.findall(
                        rf"({NUMBER})\s*[–—-]\s*{NUMBER}\s*{POINTS}",
                        copy,
                        re.IGNORECASE,
                    )
                    for raw, unit in DELTA.findall(copy) + [
                        (v, "pp") for v in endpoints
                    ]:
                        if unit == "%":
                            continue
                        value = abs(decimal(raw))
                        if value / 100 in supported or any(
                            a + value in supported or a + value / 100 in supported
                            for a in supported
                        ):
                            missing.discard(value)
                if missing:
                    reason = "source"
            if not reason:
                continue
            x["changes"].append("unsafe_" + reason)
            start = m.start()
            prefix = original[:start].rstrip(" ,:")
            # Keep independent instructions, discard the incomplete introduction to a quote.
            if not m[0].lower().startswith("например") and not prefix.endswith(
                (".", "!", "?")
            ):
                start = (
                    max(prefix.rfind(". "), prefix.rfind("? "), prefix.rfind("! ")) + 1
                )
                # Retain independent clauses and the topic when an example is unsafe.
                start = max(start, prefix.rfind("; ") + 1)
                prefix = prefix[:start].rstrip(" ;")
            names = ", ".join(dict.fromkeys(METRIC.findall(copy)))
            hint = (
                "Сверьте значения"
                + (" для " + names if names else "")
                + " с исходными данными и укажите базу сравнения"
            )
            if reason == "units":
                if "обобщ" in original.lower():
                    hint = (
                        "Ограничьте обобщение результатами по каждой метрике. " + hint
                    )
                hint += ". Разницу долей укажите в процентных пунктах, относительное изменение — в процентах"
            elif reason == "direction":
                hint += ". Исправьте направление изменения показателя"
            elif reason == "conflict":
                hint += ". Варианты правки расходятся, поэтому пересчитайте значение перед заменой"
            else:
                hint += ". Пересчитайте результат и укажите единицы"
            suffix = x["text"][m.end() :]
            # Do not keep a claim that the removed example is correct.
            suffix = re.sub(r"^\. Это согласуется [^.]+\.", ".", suffix)
            if not suffix or re.match(r"^\s+[А-ЯA-Z]", suffix):
                hint += "."
            x["text"] = (
                (prefix.rstrip(" .") + ". " if prefix else "") + hint + suffix
            ).rstrip()
