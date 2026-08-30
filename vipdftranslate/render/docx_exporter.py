"""Export translated Flow IR blocks to a clean Vietnamese .docx."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from vipdftranslate.textnorm import clean_vi_text
from vipdftranslate.textnorm import split_list_marker

_FONT = "Times New Roman"


def write_flow_docx(
    dest: Path,
    items: list[dict[str, Any]],
    *,
    source_name: str = "",
) -> Path:
    """Write a flowing Vietnamese Word document from classified IR items.

    Each item is one of:
      {"kind": "title"|"caption"|"text", "text": str}
      {"kind": "image", "png": bytes, "w": float, "h": float}
    """
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Cm
    from docx.shared import Pt

    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)

    doc = Document()
    section = doc.sections[0]
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.left_margin = Cm(2.0)
    section.right_margin = Cm(2.0)
    section.top_margin = Cm(2.0)
    section.bottom_margin = Cm(2.0)

    header = section.header.paragraphs[0]
    header.text = (source_name or "Bản dịch tiếng Việt").strip()
    header.runs[0].font.size = Pt(9) if header.runs else None
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer.text = ""

    def _run(paragraph, text: str, *, size: float, bold: bool = False, italic: bool = False):
        run = paragraph.add_run(text)
        run.bold = bold
        run.italic = italic
        run.font.size = Pt(size)
        run.font.name = _FONT
        rpr = run._element.get_or_add_rPr()
        rfonts = rpr.get_or_add_rFonts()
        rfonts.set(qn("w:ascii"), _FONT)
        rfonts.set(qn("w:hAnsi"), _FONT)
        rfonts.set(qn("w:eastAsia"), _FONT)
        return run

    for item in items:
        kind = item.get("kind")
        if kind == "image":
            png = item.get("png") or b""
            if not png:
                continue
            width_pt = float(item.get("w") or 400)
            # ~1 CSS px ≈ 0.75 pt; IL boxes are PDF points already.
            width_cm = min(16.5, max(3.0, width_pt * 0.0352778))
            paragraph = doc.add_paragraph()
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = paragraph.add_run()
            run.add_picture(io.BytesIO(png), width=Cm(width_cm))
            continue

        text = clean_vi_text(item.get("text") or "")
        if not text:
            continue
        if kind == "title":
            paragraph = doc.add_paragraph()
            paragraph.paragraph_format.space_before = Pt(14)
            paragraph.paragraph_format.space_after = Pt(8)
            paragraph.paragraph_format.line_spacing = 1.3
            _run(paragraph, text, size=16, bold=True)
        elif kind == "caption":
            paragraph = doc.add_paragraph()
            paragraph.paragraph_format.space_before = Pt(4)
            paragraph.paragraph_format.space_after = Pt(8)
            paragraph.paragraph_format.line_spacing = 1.3
            _run(paragraph, text, size=10, italic=True)
        else:
            marker, body = split_list_marker(text)
            paragraph = doc.add_paragraph()
            paragraph.paragraph_format.space_after = Pt(8)
            paragraph.paragraph_format.line_spacing = 1.5
            paragraph.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            if marker:
                paragraph.paragraph_format.left_indent = Cm(0.75)
                paragraph.paragraph_format.first_line_indent = Cm(-0.5)
                _run(paragraph, f"{marker} {body}", size=11)
            else:
                _run(paragraph, text, size=11)

    doc.save(str(dest))
    return dest
