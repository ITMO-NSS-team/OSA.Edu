"""Common author actions for related findings. Keep an audit trail per reviewed source."""

import re

from .revision_plan import signature


def text(item):
    return item["text"].casefold().replace("ё", "е")


def matrix_axis(x):
    """Characteristic shared by positive and negative entries of a comparison table."""
    claim = x["claim"].rstrip(". ")
    match = re.search(
        r"\b(?:учитывает|поддерживает|обеспечивает|предусматривает|использует)\s+([а-яё -]{4,80})$",
        claim,
        re.IGNORECASE,
    )
    return match[1].casefold() if match else None


def family(item):
    s = text(item)
    if item["section"] != "fix" or item["note"] or item["slideScoped"]:
        return ""
    if (
        item["rule"] == "P10"
        and "качественное сравнение" in s
        and matrix_axis(item)
        and re.search("критери|основан", s)
        and re.search("«да»|«нет»", s)
    ):
        return "matrix"
    if re.search(r"\bниже|выше|разниц|разност|нейтральн", s) and re.search(
        r"\d+[.,]\d+", s
    ):
        if re.search(
            "не ухудш|отсутстви. ухудш|нейтральн|не вредит|отсутстви. вред", s
        ):
            return "neutrality"
        if re.search("не обобщ|не распространя|ограничьте вывод", s):
            return "scope"
    if re.search("числ|чисел|количеств", s) and re.search(
        "соглас|расхожд|исправ|сверь", s
    ):
        return "count"
    if (
        re.search("метрик|показател", s)
        and re.search("график|диаграмм", s)
        and re.search("утвержден|вывод|заявля", s)
    ):
        return "indicator"
    if re.search("баз. сравнен|без него|числ. применен", s) and re.search(
        "механизм|применени", s
    ):
        return "effect"
    if item["rule"] == "P8":
        if (
            re.search("баз[ауые] сравнен", s)
            and re.search("тест|критери", s)
            and re.search("статистич|значимост|коррекц", s)
        ):
            return "test"
        if (
            re.search("данн", s)
            and re.search("график|крив", s)
            and re.search("услов|режим", s)
            and not re.search("метрик|интерпретац", s)
        ):
            return "curves"
        if (
            re.search("данн|выборк", s)
            and re.search("обуч|трениров", s)
            and re.search("оценоч|оценк|отложен|оценивал", s)
            and not re.search("утечк|подбор|балансир", s)
        ):
            return "split"
    if (
        re.search(r"врем\w* обучения", s)
        and re.search("услови", s)
        and re.search("сравнен|обоих", s)
    ):
        return "training"
    return ""


def common_action(a, b):
    if not (a["family"] and a["family"] == b["family"]):
        return False
    family = a["family"]
    sa, sb = signature(a), signature(b)
    if family in ("scope", "neutrality"):

        def deltas(x):
            return {v.replace(",", ".") for v in re.findall(r"\d+[.,]\d+", text(x))}

        return bool(
            deltas(a) & deltas(b)
            and (
                len(sa.names & sb.names) >= 2
                or sa.anchors & sb.anchors
                and sa.names & sb.names
            )
            and (sa.pages | set(a.get("reviewPages", [])))
            & (sb.pages | set(b.get("reviewPages", [])))
        )
    if family == "count":
        # Two independent source blocks are needed to identify the same discrepancy.
        anchors = sa.anchors & sb.anchors
        topics = [
            signature(dict(x, text=x["claim"] + " " + x["text"])).stems for x in (a, b)
        ]
        return (
            len({page for page, _ in anchors}) >= 2 and len(topics[0] & topics[1]) >= 2
        )
    if family == "effect":

        def mechanisms(x):
            return {
                t[:8]
                for t in re.findall(r"\b[а-я]{4,}(?:аци|ировани)[а-я]*\b", text(x))
            }

        return bool(sa.anchors & sb.anchors and mechanisms(a) & mechanisms(b))
    if family == "training":
        return bool(
            sa.anchors & sb.anchors
            or a["claim"]
            and a["claim"] == b["claim"]
            or sa.names & sb.names
            and sa.pages & sb.pages
        )
    if not set(a["targets"]) & set(b["targets"]):
        return False
    if family == "matrix":
        return bool(sa.anchors & sb.anchors and matrix_axis(a) == matrix_axis(b))
    if family == "indicator":
        return bool(sa.anchors & sb.anchors and len(sa.stems & sb.stems) >= 4)

    if family == "test":
        # The same chart or the same named correction on the same slide.
        def correction(x):
            return set(re.findall(r"\b[a-zа-я]+(?=[- ]коррекц)", text(x)))

        def images(x):
            return {e["imageId"] for e in x["evidence"] if e.get("imageId")}

        ca, cb = correction(a), correction(b)
        if ca and cb and ca != cb:
            return False
        return bool((sa.anchors & sb.anchors) or (ca & cb and images(a) & images(b)))
    if family in ("split", "curves"):
        if sa.values and sb.values and not sa.values & sb.values:
            return False
        return bool(
            sa.stems & sb.stems
            and (
                sa.anchors & sb.anchors
                or sa.values & sb.values
                or family == "curves"
                and all(re.search("общ|те же", text(x)) for x in (a, b))
            )
        )
    return False


def test_row(x):
    match = re.search(
        r"(?:результат\w* по |категори\w* )(.+?)(?: баз[ау]|\s+[—–]|\s+состав|\s+измен)",
        x["text"] + " " + x["claim"],
        re.IGNORECASE,
    )
    values = re.findall(r"[+−-]?\d+(?:[.,]\d+)?\s*%", x["text"])
    if len(set(values)) != 1 or not match or len(match[1]) > 95:
        return None
    return match[1].strip() + " (" + values[0] + ")"


def shared_instructions(rows):
    if (
        len(rows) < 2
        or not rows[0]["family"]
        or not all(x["family"] == rows[0]["family"] for x in rows)
    ):
        return None
    if any(
        re.search(
            "отдельно укаж|кроме того|дополнительно|знаменател|числител|период|доверительн|разбиени|состав выборк",
            text(x),
        )
        for x in rows
    ):
        return None
    if (
        rows[0]["family"] == "matrix"
        and {v for x in rows for v in re.findall("«(да|нет)»", text(x))}
        == {"да", "нет"}
        and all(
            matrix_axis(x) == matrix_axis(rows[0])
            and "сопоставим" in text(x)
            and "услови" in text(x)
            and not re.search(
                r"\d|ссылк|источник|метрик|измерен|добавьте|также|отдельно", text(x)
            )
            and len(x["claim"]) < 160
            for x in rows
        )
    ):
        entries = ", ".join(
            dict.fromkeys("«" + x["claim"].rstrip(". ") + "»" for x in rows)
        )
        return (
            "Поясните критерий, по которому в таблице поставлены отметки «Да» и «Нет». "
            "Одних отметок недостаточно для проверки сравнения. Обозначьте сравнение как качественное. "
            "Если оно основано на эксперименте, приведите сопоставимые данные и условия. "
            "Проверьте формулировки " + entries + "."
        )
    if rows[0]["family"] == "split":
        # Repeated requests for the provenance of the same score on one slide.
        scores = [
            re.findall(r"\b[A-Z][\w@-]*\s*[≈=]\s*\d+(?:[.,]\d+)?", x["text"])
            for x in rows
        ]
        if all(len(v) == 1 and v == scores[0] for v in scores) and all(
            re.search("отдельн|отложен", text(x))
            and "услови" in text(x)
            and not re.search(
                "утечк|хронолог|размер|период|критери|источник|пропорц|разбиен|дол[ияю]|объем|настройк",
                text(x),
            )
            for x in rows
        ):
            return f"Для каждого результата {scores[0][0]} укажите, какие данные использовались для обучения и на каких данных и в каких условиях получена оценка. Если отдельной проверочной выборки не было, уточните это. Иначе результат на обучающих данных можно принять за независимую оценку."
    if rows[0]["family"] == "test":
        labels = [test_row(x) for x in rows]
        if not all(labels):
            return None
        corrections = {
            v for x in rows for v in re.findall(r"\b[A-Z]+(?=[- ]коррекц)", x["text"])
        }
        if any(
            set(re.findall(r"\b[а-я]+(?:йте|ите|ьте)\b", text(x)))
            - {
                "добавьте",
                "назовите",
                "укажите",
                "поясните",
                "уточните",
                "подставляйте",
            }
            for x in rows
        ):
            return None
        if len(corrections) > 1 or any(
            re.search(
                r"интервал|величин\w* эффект|размер выборк|уровень|порог(?! значимости уже)|гипотез|распределен",
                text(x),
            )
            for x in rows
        ):
            return None
        correction = next(iter(corrections), "")
        fields = ["базу сравнения"]
        if any("единиц" in text(x) for x in rows):
            fields.append("единицу наблюдения")
        if any("расчет" in text(x) for x in rows):
            fields.append("способ расчёта изменения")
        body = "Укажите " + ", ".join(fields) + " и применённый статистический тест."
        if correction:
            body += f" Поясните, для каких проверок применена {correction}-коррекция."
        return (
            body
            + " Без этих условий трудно оценить значимость изменений. Затронутые категории — "
            + ", ".join(dict.fromkeys(labels))
            + "."
        )
    return None


def source_record(x):
    return dict(
        id=x["id"],
        family=family(x),
        rule=x["rule"],
        status=x.get("status"),
        claim=x["claim"],
        basis=x["basis"],
        rationale=x.get("rationale", ""),
        targets=list(x["targets"]),
        evidence=list(x["evidence"]),
        text=x["text"],
        changes=list(x["changes"]),
    )


def distinct_part(lead, r):
    """Shorten only repeated actions. The original, with all anchors, stays in requirements."""
    family = lead["family"]
    s, t = text(lead), text(r)
    if not family or family != r["family"]:
        return r

    def numbers(value):
        return {v.replace(",", ".") for v in re.findall(r"\b\d+(?:[.,]\d+)?", value)}

    if family == "indicator" and "метрик" in s and "значени" in s:
        # Keep the observation and label for each row. Omit a repeated conditional
        # only when the lead already requests that metric and its value.
        head, sep, tail = r["text"].partition(". Если вы хотите сохранить вывод")
        if sep and re.fullmatch(
            r" [^,]+, отдельно укажите соответствующий показатель и его результат\.",
            tail,
        ):
            return dict(r, text=head + ".")
        head, sep, tail = r["text"].partition(". Если доступны только")
        if (
            sep
            and "определение и базу сравнения" in head
            and "ограничьте формулировку" in tail
            and numbers(tail) <= numbers(s)
        ):
            return dict(
                r,
                text="Для указанной метрики приведите определение и базу сравнения. Если данных нет, ограничьте вывод тем, что показано на графике.",
            )
    # Do not let shortening discard an extra, self-contained instruction.
    if re.search(
        r"вдобавок|отдельно (?:добав|укаж|поясн)|также (?:добав|укаж|поясн)|кроме того|критери|знаменател|период|протокол",
        t,
    ):
        return r
    if family in ("scope", "neutrality") and numbers(t) <= numbers(s):
        if re.search(
            "интервал|величин|порог|размер|уровень|протокол|доверительн|статистическ.. тест",
            t,
        ):
            return r
        if family == "neutrality" and "статистическ" in t and "проверк" in t:
            return dict(
                r,
                text="Если сохраняете вывод о статистической нейтральности, приведите результаты соответствующей проверки.",
            )
        if family == "scope" and all(
            re.search("не обобщ|не распространя", v) for v in (s, t)
        ):
            return None
        if family == "neutrality" and all(
            re.search("отсутстви. (вред|ухудш)", v) for v in (s, t)
        ):
            return None
    if family == "curves" and "общ" in s:
        first = re.split(
            r"\. Если (?:применены те же условия|эти условия общие)",
            r["text"],
            maxsplit=1,
        )
        if len(first) == 2 and not re.search(r"\d|измерен|метрик|единиц", first[1]):
            return dict(r, text=first[0] + ".")
    return r


def preserve(lead, rows):
    """Deduplicate identical actions. Keep distinct instructions under their original anchors."""
    sources = [r for x in rows for r in x["requirements"]]
    lead["requirements"] = sources
    shared = shared_instructions(sources)
    if shared:
        lead["text"] = shared
        lead["changes"].append("shared_" + rows[0]["family"])
    seen = {text(lead)}
    for r in sources:
        if text(r) in seen:
            continue
        seen.add(text(r))
        if shared or (
            "shared_chart_protocol" in lead["changes"]
            and any(x["id"] == r["id"] for x in rows)
        ):
            continue
        part = distinct_part(lead, r)
        if part and all(text(part) != text(p) for p in lead.get("supplements", [])):
            lead.setdefault("supplements", []).append(part)
