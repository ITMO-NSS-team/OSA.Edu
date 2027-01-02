"""Conservative publication of reviewed edits. Raw decisions remain in the audit trace."""

import re

from .revision_plan import related, signature
from .edit_groups import common_action, family, preserve, source_record
from .edit_safety import guard_replacements


def norm(s):
    return " ".join(s.casefold().replace("ё", "е").replace("−", "-").split())


def context(x):
    return set(x["targets"]) | {e["slideNumber"] for e in x["evidence"]}


def fractions(text):
    return set(re.findall(r"(?<![\d.,])(\d+)\s*(?:из|/)\s*(\d+)\b", text))


def reanchor(x):
    """Only move an edit on unique, explicit support. Keep the original links."""
    text = norm(x["text"])
    numbers = (
        fractions(text)
        if re.search("процент|числител|знаменател|дол[яию]|подсчет", text)
        else set()
    )
    params = set(re.findall(r"([a-z][a-z0-9_-]*)\s*=\s*\d+", text))
    compare = re.findall(r"\b\d+(?:[,.]\d+)?\b", text)
    choice = "выбор" in text and "критери" in text and len(set(compare)) >= 2
    quoted = re.findall(
        r"(?:исправьте|замените|уберите)(?: фразу| подпись| выражение)? «([^»]+)»(?! на слайде)",
        text,
    )
    direct = set(
        map(
            int,
            re.findall(
                r"(?:исправьте|замените|уточните|добавьте) на слайде (\d+)\b", text
            ),
        )
    )
    # For missing links between sample size and a reported percentage the
    # actionable anchor is the original fraction, not the methods overview.
    units = set(
        re.findall(r"\b(\d+)\s+(?:ответ|наблюдени|запуск|пример|случа|запрос)\w*", text)
    )
    percentages = set(re.findall(r"\b\d+(?:[.,]\d+)?%", text))
    support = set()
    for e in x["evidence"]:
        q = norm(e.get("quote") or e.get("observation") or "")
        page = e["slideNumber"]
        if (
            page in direct
            or (
                choice
                and "график" in q
                and params
                and any(k in q for k in params)
                and set(compare) <= set(re.findall(r"\b\d+(?:[,.]\d+)?\b", q))
            )
            or (numbers and fractions(q) & numbers)
            or (
                units
                and re.search("соотно|связ|знаменател", text)
                and any(denominator in units for _, denominator in fractions(q))
                and percentages & set(re.findall(r"\b\d+(?:[.,]\d+)?%", q))
            )
            or any(t in q for t in quoted)
        ):
            support.add(page)
    if len(support) == 1:
        n = next(iter(support))
        if x["targets"][:1] != [n]:
            x["targets"] = [n] + [p for p in x["targets"] if p != n]
            x["changes"].append("verified_location")
    x["evidence"] = sorted(
        x["evidence"], key=lambda e: e["slideNumber"] not in x["targets"][:1]
    )


# A recommendation cannot present an unmeasured improvement as a measured result.
MEASURES = (
    r"задержк\w*",
    r"время\b|времени\b",
    r"точност\w*",
    r"скорост\w*",
    r"расход\w*",
    r"памят\w*",
)
ASSERTION = re.compile(
    r"\b(?:увеличива|снижа|сокраща|улучша|повыша|уменьша|возраста|ускоря)\w+|\b(?:выше|ниже|быстрее|медленнее|растет|вырос\w*|снизил\w*)\b"
)
NEEDS_DATA = re.compile(
    r"(?:покажите|приведите|укажите|измерьте|добавьте|представьте|подтвердите).{0,85}(?:измерен|замер|данн|сравнен|результат)|не (?:показан|приведен|измерен|подтвержден)|нет (?:данн|измерен|замер)|без (?:данн|измерен|замер)"
)


def protect_advice(x, fixes):
    if x["section"] != "advice":
        return
    text = norm(x["text"])
    for f in fixes:
        if not context(x) & context(f):
            continue
        mandatory = norm(f["text"])
        if not NEEDS_DATA.search(mandatory):
            continue
        for metric in MEASURES:
            if not (re.search(metric, mandatory) and re.search(metric, text)):
                continue

            def names(s):
                return set(re.findall(r"[a-z][a-z0-9_-]+", s))

            a, b = names(mandatory), names(text)
            if a and b and not a & b:
                continue
            for phrase in re.findall("«([^»]+)»", text) or [text]:
                if not re.search(metric, phrase) or not ASSERTION.search(phrase):
                    continue
                if re.search(
                    r"\b(?:если|может|возможно|гипотеза|предположительно|не доказано|не следует)\b",
                    phrase,
                ):
                    continue
                # Preserve independent instructions before an unsafe example.
                cleaned = re.sub(
                    r"[,.:]?\s*например[:,]?\s*«[^»]+».*$",
                    "",
                    x["text"],
                    flags=re.IGNORECASE | re.DOTALL,
                )
                if cleaned and cleaned != x["text"] and len(cleaned.split()) >= 4:
                    x["text"] = (
                        cleaned.rstrip(". ")
                        + ". Подтвердите эффект измерениями, прежде чем включать его в вывод."
                    )
                    x["changes"].append("removed_example")
                    return
                x["changes"].append("unverified_effect")
                x["coveredBy"] = f["id"]
                return


def same_visual(kind, x):
    s = norm(x["text"])
    if kind == "raster":
        return bool(
            re.search(r"мелк|неразборчив|нечитаем|размыт", s)
            and re.search(
                r"вставк|скриншот|изображени|снимк|интерфейс|график|подпис", s
            )
        )
    if kind == "density":
        return bool(re.search("перегруж|плотн|много текст|объем текст", s))
    return kind == "comparison" and bool(
        re.search("панел|график|диаграмм", s)
        and re.search("масштаб|шкал|одинаков|совпада|дублир", s)
    )


def subjects(s):
    return set(re.findall(r"\b[a-z][a-z0-9]*(?:[_-][a-z0-9]+)+\b", norm(s)))


def chart_protocol(item):
    """Repeated requests for the same plotting protocol can list all panels once."""
    if item["rule"] != "P8" or item["section"] != "fix" or len(item["targets"]) != 1:
        return None
    text = item["text"]
    if not all(
        re.search(pattern, norm(text))
        for pattern in ("график|крив", "данн", "режим", "формир", "сравнив", "ссылк")
    ):
        return None
    names = re.findall(
        r"(?<![\w/])[A-Za-z][A-Za-z0-9/]{1,}(?=[-– ](?:график|крив))", text
    )
    if len(names) == 1 and not re.search(r"\d", re.sub(r"слайде? \d+", "", text)):
        return names[0]
    return None


def decimal_values(item):
    return set(re.findall(r"\d+[.,]\d+", item["text"]))


def axes(text):
    return set(
        re.findall(
            r"точност|интерпретируем|сложност|масштабируем|надежност|спектральн", text
        )
    )


def shared_effect(a, b, sa, sb):
    if not {a["rule"], b["rule"]} <= {"P9", "P11", "P15"}:
        return False
    if len(sa.stems & sb.stems) < 2:
        return False

    def mechanisms(item):
        text = norm(item["text"])
        if not (
            re.search("сопоставим|сравнен|до и после", text)
            and re.search("вклад|улучшени|рост|повышени|применен", text)
        ):
            return set()
        # Require a named process, not merely a common request to compare.
        return set(
            re.findall(r"\b[а-я]{4,}(?:аци|изаци|ировани|ирован)[а-я]*\b", text)
        ) - {"использования", "формирования", "сравниваемые"}

    return bool(mechanisms(a) & mechanisms(b))


def same_issue(a, b, action):
    if (
        a["section"] != b["section"]
        or a["note"] != b["note"]
        or a["note"] == "conflict"
    ):
        return False
    if any(change.startswith("unsafe_") for x in (a, b) for change in x["changes"]):
        return False
    if a["family"] == b["family"] and a["family"] in {"matrix", "test"}:
        return common_action(a, b)
    if common_action(a, b):
        return True
    if subjects(a["text"]) != subjects(b["text"]):
        return False
    if a["section"] == "fix" and set(a["targets"]) & set(b["targets"]):
        # Numeric labels on a figure can also be reported by the deck-level arithmetic check.
        if chart_protocol(a) and chart_protocol(b):
            return True
        if (
            len(decimal_values(a) & decimal_values(b)) >= 3
            and all(re.search(r"п\.\s*п\.|процентн", u["text"]) for u in (a, b))
            and all("подпис" in u["text"] for u in (a, b))
        ):
            return True
    if a["slideScoped"] or b["slideScoped"]:
        return (
            a["targets"] == b["targets"]
            and a["rule"] == b["rule"]
            and norm(a["text"]) == norm(b["text"])
        )
    if not context(a) & context(b):
        return False
    s, t = norm(a["text"]), norm(b["text"])
    if s == t:
        return bool(
            a["rule"] == b["rule"]
            and (
                a["claim"] == b["claim"] or signature(a).anchors & signature(b).anchors
            )
        )
    sa, sb = signature(a), signature(b)
    # Different variables or evaluation axes may share every value and reference.
    if a["section"] == "fix":
        if (
            a["rule"] == b["rule"] == "P8"
            and sa.names & sb.names
            and all(re.search("способ расчета|способ измерения", u) for u in (s, t))
            and set(a["targets"]) & set(b["targets"])
        ):
            return True
        if (
            subjects(s) & subjects(t)
            and len(sa.values & sb.values) >= 2
            and any(
                all(
                    re.search("измерени|данн", u) and re.search(metric, u)
                    for u in (s, t)
                )
                for metric in MEASURES
            )
        ):
            return True
        if shared_effect(a, b, sa, sb):
            return True
    if sa.names and sb.names and not sa.names & sb.names:
        return False
    if axes(s) != axes(t) and (
        axes(s) and axes(t) or "масштабируем" in axes(s) | axes(t)
    ):
        return False
    if (
        "P8" in (a["rule"], b["rule"])
        and any("формир" in u and "задач" in u for u in (s, t))
        and not all("формир" in u and "задач" in u for u in (s, t))
    ):
        return False
    if fractions(s) & fractions(t) and all(
        re.search("процент|числител|знаменател", u) for u in (s, t)
    ):
        return True
    if a["section"] != "fix":
        return False
    shared = sa.anchors & sb.anchors
    if sa.values and sb.values and not sa.values & sb.values:
        return False
    if action(a) and action(b) and action(a) != action(b):
        return False
    common = sa.stems & sb.stems
    # Compare numbers and their meaning together. The same table can contain many edits.
    if (
        len(sa.values & sb.values) >= 2
        and len(common) >= 3
        and (shared or sa.names & sb.names)
    ):
        return True
    if (
        a["rule"] == b["rule"] == "P8"
        and action(a) == action(b)
        and action(a) in ("labels", "split", "balance")
    ):
        return bool(shared and len(common) >= 2)
    if (
        action(a) == action(b)
        and action(a) in ("training_time", "neutrality")
        and len(common) >= 3
    ):
        return bool(shared or (sa.names & sb.names and sa.values & sb.values))
    if (
        a["claim"]
        and a["claim"] == b["claim"]
        and a["basis"] == b["basis"]
        and len(common) >= 4
        and related(sa, sb)
    ):
        return True
    return bool(
        related(sa, sb)
        and (shared or sa.names & sb.names)
        and len(common) >= 5
        and len(common) >= 0.48 * min(len(sa.stems), len(sb.stems))
    )


def choose(x):
    """Prefer a direct quotation at the edit site, then a concrete replacement."""
    refs = [e for e in x["evidence"] if e["slideNumber"] in x["targets"][:1]]
    s = norm(x["text"])
    direct = any(fractions(s) & fractions(e.get("quote", "")) for e in refs)
    return (
        -int(
            x.get("family") == "effect"
            and bool(
                re.search("повысил|увеличил|улучшил|снизил|сократил", norm(x["claim"]))
            )
        ),
        not direct,
        not refs,
        -int("verified_location" in x["changes"] and "выбор" in s),
        len(x["evidence"]) if x["rule"] == "P8" else 0,
        -int(bool(re.search("критери|статистическ|доверительн", s))),
        -int(bool(re.search(r"\d+[,.]\d+", s))),
        len(x["targets"]),
        len(x["evidence"]) if direct else 0,
    )


def compact(items, action, numeric=None):
    guard_replacements([r for x in items for r in [x, *x.get("aliases", [])]], numeric)
    fixes = [x for x in items if x["section"] == "fix"]
    buckets = []
    for x in items:
        reanchor(x)
        protect_advice(x, fixes)
        if "coveredBy" in x:
            continue
        x["family"] = family(x)
        x["requirements"] = [source_record(x)]
        for alias in x.pop("aliases", []):
            protect_advice(alias, fixes)
            if "coveredBy" not in alias:
                x["requirements"].append(source_record(alias))
        # Complete linkage prevents unrelated edits being joined via one compound sentence.
        bucket = next(
            (b for b in buckets if all(same_issue(x, y, action) for y in b)), None
        )
        if bucket is None:
            buckets.append([x])
        else:
            bucket.append(x)
    merged = {}
    output = []
    for group in buckets:
        lead = min(group, key=choose)
        panels = [chart_protocol(x) for x in group]
        if len(panels) > 1 and all(panels):
            lead["text"] = (
                "Для графиков "
                + ", ".join(dict.fromkeys(panels))
                + " укажите источник данных, режим получения результатов и способ формирования сравниваемых кривых. "
                "Если условия уже описаны, дайте точную ссылку на соответствующий раздел."
            )
            lead["changes"].append("shared_chart_protocol")
        preserve(lead, [lead, *(x for x in group if x is not lead)])
        for part in lead["requirements"]:
            for key in ("targets", "evidence"):
                lead[key].extend(v for v in part[key] if v not in lead[key])
        output.append(lead)
        for x in group:
            if x is lead:
                continue
            merged[x["id"]] = {"into": lead["id"], "reason": "same_edit"}
            if x["rule"] != lead["rule"]:
                lead.setdefault("alsoRules", []).append(x["rule"])
            lead["repeats"].extend(v for v in x["repeats"] if v not in lead["repeats"])
    for x in items:
        if x.get("coveredBy"):
            to = x["coveredBy"]
            merged[x["id"]] = {
                "into": merged.get(to, {}).get("into", to),
                "reason": "unverified_effect",
            }
    return output, merged


def warnings(result, trace):
    pages = set(trace.get("missingPages", []))
    pages.update(
        s["number"] for s in result.get("slides", []) if s.get("analysis") is None
    )
    if pages:
        yield (
            "Неполный разбор слайдов — "
            + ", ".join(map(str, sorted(pages)))
            + ". Выводы об отсутствии данных требуют ручной проверки."
        )
    for entry in trace.get("units", {}).values():
        if entry.get("reviewState") not in ("missing", "incomplete"):
            continue
        u = entry["unit"]
        where = f"Слайд {u['page']}" if u.get("page") else "Вся работа"
        yield f"{where} · {', '.join(u['rules'])}. Не удалось завершить проверку. Сверьте вручную — {u['text'][:200]}"
    if (
        (result.get("completion") or {}).get("technicalComplete") is False
        and not pages
        and not trace.get("missingRules")
    ):
        yield "Проверка завершена частично. См. сведения о непроверенных этапах в полном отчёте."
