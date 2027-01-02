"""RC1. Local visual suggestions, never used in scoring or LLM prompts."""

import re
import statistics
import subprocess
from itertools import combinations

import pymupdf as fitz

from .extraction import _serialized_pdf


def rasters(page):
    areas = []
    for im in page.get_image_info():
        box = fitz.Rect(im["bbox"]) & page.rect
        if 0.06 <= box.get_area() / page.rect.get_area() < 0.96:
            areas.append(
                [
                    round(v / (page.rect.width if j % 2 == 0 else page.rect.height), 5)
                    for j, v in enumerate(box)
                ]
            )
    return areas


def words(image, height, regions):
    output = subprocess.run(
        ["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "11", "tsv"],
        input=image,
        capture_output=True,
        check=True,
        timeout=12,
    )
    lines = output.stdout.decode("utf-8").splitlines()
    width, actual = map(int, lines[1].split("\t")[8:10])
    if width <= 0 or abs(actual - height) > 1:
        raise ValueError("OCR dimensions")
    result = []
    for line in lines[2:]:
        data = line.split("\t", 11)
        if data[0] != "5":
            continue
        x, y, w, h = map(int, data[6:10])
        u, v = (x + w / 2) / width, (y + h / 2) / actual
        if any(a <= u <= c and b <= v <= d for a, b, c, d in regions):
            result.append((data[11], u, v, h * 540 / actual, float(data[10])))
    return result


def typography(page):
    spans = [
        (s["text"].strip(), s["size"] * 720 / page.rect.height, s["bbox"])
        for b in page.get_text("dict", flags=0)["blocks"]
        for l in b["lines"]
        for s in l["spans"]
        if s["text"].strip()
    ]
    sizes = [f for t, f, _ in spans for c in t]
    small = [(s, box) for s, f, box in spans if f <= 18]
    return {
        "chars": len(sizes),
        "median_em": round(statistics.median(sizes or [0]), 1),
        "small": sum(len(t) for t, _ in small),
        "sample": " ".join(s for s, _ in small)[:95],
        "boxes": [[round(x, 1) for x in box] for _, box in small],
    }


def raster_stats(tokens):
    return [
        h
        for text, x, y, h, c in tokens
        if len(re.sub(r"\W", "", text)) >= 3 and 2 < h < 38
    ]


def label(text):
    return re.sub(r"[^a-z0-9+]", "", text.lower())


def axes(tokens):
    """Locate units beside axis labels and match the nearest row of numeric ticks above."""
    axes = []
    for raw, x, y, h, c in tokens:
        unit = label(raw)
        if (
            unit
            not in {
                "hz",
                "khz",
                "mhz",
                "ghz",
                "sec",
                "ms",
                "db",
                "km",
                "min",
                "mm",
                "cm",
                "kg",
                "nm",
                "ns",
                "mb",
                "gb",
            }
            or c < 50
        ):
            continue
        row = [
            (u, int(w.strip("-−—")))
            for w, u, v, _, _ in tokens
            if re.fullmatch("[−—-]?[0-9]{1,5}", w)
            and 0.003 < y - v < 0.065
            and abs(x - u) < 0.28
        ]
        # Separate side-by-side axes at a wide gap.
        groups = []
        for u, num in sorted(row):
            if not groups or u - groups[-1][-1][0] > 0.105:
                groups.append([])
            groups[-1].append((u, num))
        for ticks in groups:
            if len(ticks) < 4 or ticks[0][0] > x or ticks[-1][0] < x:
                continue
            if len({num for _, num in ticks}) < 3:
                continue
            axes.append(
                {
                    "unit": raw.strip("(),."),
                    "x": round((ticks[0][0] + ticks[-1][0]) / 2, 3),
                    "y": round(y, 3),
                    "extent": max(num for _, num in ticks),
                    "ticks": ticks,
                }
            )
    return axes


def comparison(tokens, text):
    if re.search(
        r"слева|справа|сверху|снизу|верхн\w* график|нижн\w* график|left panel|right panel",
        text,
        re.IGNORECASE,
    ):
        return
    for a, b in combinations(axes(tokens), 2):
        if label(a["unit"]) != label(b["unit"]):
            continue
        dx, dy = abs(a["x"] - b["x"]), abs(a["y"] - b["y"])
        if dx < 0.08 and dy > 0.20:
            direction = "верхнего и нижнего"
            side = (
                "справа" if a["x"] > 0.62 else "слева" if a["x"] < 0.38 else "в центре"
            )
        elif dy < 0.08 and dx > 0.2:
            direction = "левого и правого"
            side = ""
        else:
            continue

        def content(axis, dx=dx, a=a, b=b, dy=dy):
            return [
                (w, x, y)
                for w, x, y, h, c in tokens
                if abs(axis["x"] - x) < 0.225
                and (
                    dx < 0.08
                    or abs(axis["x"] - x)
                    < min(abs(a["x"] - x), abs(b["x"] - x)) + 0.00001
                )
                and 0.045 < axis["y"] - y < (min(0.52, dy) if dy > 0.20 else 0.5)
                and len(label(w)) >= 3
                and re.search("[a-z]", label(w))
            ]

        left, right = content(a), content(b)
        shared = {label(w) for w, _, _ in left} & {label(w) for w, _, _ in right}

        def abbreviations(block):
            found = set()
            for word, x, y in block:
                row = sorted(
                    (u, label(t))
                    for t, u, v in block
                    if abs(v - y) < 0.008 and abs(u - x) < 0.18
                )
                for j in range(len(row) - 2):
                    for length in (3, 4, 5):
                        if j + length <= len(row):
                            found.add("".join(t[0] for _, t in row[j : j + length]))
            return found

        def acronyms(block):
            return {w.lower() for w, _, _ in block if re.fullmatch("[A-Z]{3,5}", w)}

        same_metric = acronyms(left) & abbreviations(right) | acronyms(
            right
        ) & abbreviations(left)
        if not same_metric and not (any("+" in t for t in shared) and len(shared) >= 2):
            continue
        if a["extent"] == b["extent"]:
            span = (
                f"На обеих горизонтальных осях видна отметка {a['extent']} {a['unit']}."
            )
        else:
            span = f"На горизонтальных осях видны отметки до {a['extent']} и {b['extent']} {a['unit']}."
        if a["extent"] != b["extent"]:
            fix = "Подпишите у каждой панели, какому методу и условиям она соответствует. Для прямого сравнения согласуйте шкалы или поясните различие диапазонов и нормировки."
        else:
            fix = "Укажите над каждой панелью, чем различаются условия или режимы. Если сравнение повторяется, оставьте один график."
        return (
            f"У {direction} графиков{(' ' + side) if side else ''} совпадают единицы по горизонтали. {span} По обозначениям серий трудно понять, что меняется между панелями. {fix}",
            [a, b],
        )


def dense(t):
    return t["small"] >= 800 and t["small"] >= 0.75 * t["chars"]


def tiny(t):
    return t["words"] >= 25 and t["glyph"] <= 7 and t["preview"] < 0.60 * t["words"]


def candidate(t, a, boxes, stats, charts):
    desc = " ".join(a["types"]) + " " + a["description"]
    if dense(t):
        if re.search("таблиц|столбц|колонк", desc, re.IGNORECASE):
            step = "Оставьте в таблице только сравниваемые признаки и краткие различия. Увеличьте текст ячеек и вынесите развёрнутые описания в приложение."
        elif boxes:
            step = "Разделите схему или иллюстрацию и пояснения. Рядом с изображением оставьте несколько коротких шагов, подробный список перенесите на следующий слайд."
        else:
            step = "Оставьте два-три ключевых пункта и увеличьте шрифт. Развёрнутые примеры вынесите на отдельный слайд."
        yield (
            "B",
            "P13",
            "density",
            f"В блоке «{t['sample'].strip()}…» и соседних фрагментах {t['small']} знаков мелким шрифтом. При высоте показа 720 пикселей его расчётный кегль не превышает 18 пикселей. Столь плотный текст трудно прочитать во время выступления. {step}",
        )
    if charts:
        yield ("D", "P12", "comparison", charts[0])
    elif (
        stats
        and tiny(stats)
        and re.search(
            "график|диаграм|таблиц|ответ|интерфейс|дашборд", desc, re.IGNORECASE
        )
    ):
        if re.search("интерфейс|скриншот|ответ|дашборд", desc, re.IGNORECASE):
            step = "Вынесите ключевую визуализацию из интерфейса крупным планом. Под ней оставьте одну читаемую строку с результатом, полный снимок перенесите в приложение."
        else:
            step = "Увеличьте подписи осей и легенду. Разнесите графики по слайдам или оставьте один крупный фрагмент с ключевым результатом."
        place = "В растровой вставке"
        if len(boxes) > 1:
            place = "На слайде с несколькими вставками"
        if re.search("интерфейс|скриншот", desc, re.IGNORECASE):
            place = "На снимке интерфейса мелкие строки текста и подписи"
        else:
            place += " мелкие подписи"
        yield (
            "C",
            "P12",
            "raster",
            f"{place} затрудняют чтение деталей. При показе высотой 540 пикселей типичная высота распознанных фрагментов составляет около {round(stats['glyph'])} пикселей. {step}",
        )


@_serialized_pdf
def render(source, number):
    # Release the process-wide PyMuPDF lock before waiting on Tesseract.
    with fitz.open(source) as doc:
        page = doc[number - 1]
        page.remove_rotation()
        areas = rasters(page)
        images = []
        if areas:
            for height in (1620, 540):
                scale = height / page.rect.height
                if page.rect.width * scale * height > 8_000_000:
                    raise ValueError("Slide aspect ratio exceeds OCR limit")
                images.append(
                    page.get_pixmap(matrix=fitz.Matrix(scale, scale)).tobytes("png")
                )
        return typography(page), areas, images


def inspect_page(source, slide, analysis):
    n = slide["number"]
    text, areas, images = render(source, n)
    stats = pair = None
    issue = None
    if images:
        try:
            tokens = words(images[0], 1620, areas)
            fine = raster_stats(tokens)
            coarse = raster_stats(words(images[1], 540, areas))
            stats = {
                "words": len(fine),
                "preview": len(coarse),
                "glyph": round(statistics.median(fine or [0]), 1),
            }
            pair = comparison(tokens, slide["text"])
        except (OSError, subprocess.SubprocessError, ValueError, IndexError) as exc:
            issue = type(exc).__name__
    context = analysis or {"description": "", "types": []}
    items = []
    for _, rule, kind, message in candidate(text, context, areas, stats, pair):
        items.append({"rule": rule, "kind": kind, "message": message})
    return {
        "page": n,
        "typography": text,
        "regions": areas,
        "raster": stats,
        "axes": pair[1] if pair else [],
        "proposals": items,
        "error": issue,
    }
