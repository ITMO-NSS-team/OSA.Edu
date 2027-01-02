"""Turn timestamped TXT transcripts into text-layer PDFs for the video MVP."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer


def font_path() -> Path:
    candidates = [
        os.getenv("OSA_PDF_FONT_REGULAR"),
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
        "C:/Windows/Fonts/arial.ttf",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    raise RuntimeError("Set OSA_PDF_FONT_REGULAR to a Unicode TTF font path.")


def convert(source: Path, output_dir: Path) -> Path:
    if source.suffix.lower() != ".txt":
        raise ValueError(f"Expected a .txt transcript: {source}")
    lines = [line.strip() for line in source.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    if not lines:
        raise ValueError(f"Empty transcript: {source}")
    output_dir.mkdir(parents=True, exist_ok=True)
    output = output_dir / f"{source.stem}.pdf"
    styles = {
        "title": ParagraphStyle("title", fontName="TranscriptFont", fontSize=14, leading=19, spaceAfter=10),
        "note": ParagraphStyle("note", fontName="TranscriptFont", fontSize=8, leading=11, textColor=colors.grey, spaceAfter=14),
        "cue": ParagraphStyle("cue", fontName="TranscriptFont", fontSize=9, leading=13, spaceAfter=5, alignment=TA_LEFT),
    }
    story = [
        Paragraph(escape(source.stem), styles["title"]),
        Paragraph("Transcript with source timestamps. Slides, audio and video are not included.", styles["note"]),
        Spacer(1, 5),
        *(Paragraph(escape(line), styles["cue"]) for line in lines),
    ]
    SimpleDocTemplate(str(output), pagesize=A4, leftMargin=42, rightMargin=42,
                      topMargin=42, bottomMargin=42, title=source.stem).build(story)
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transcripts", nargs="+", type=Path)
    parser.add_argument("--output-dir", type=Path,
                        default=Path(__file__).resolve().parent / "generated")
    args = parser.parse_args()
    pdfmetrics.registerFont(TTFont("TranscriptFont", str(font_path())))
    for source in args.transcripts:
        print(convert(source, args.output_dir))


if __name__ == "__main__":
    main()
