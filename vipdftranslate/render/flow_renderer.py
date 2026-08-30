"""Flow Mode renderer (Implementation Plan v1.2, section 2.5).

Reuses BabelDOC's PDF parsing -> IR -> layout analysis -> translation stages
unchanged, then replaces the Typesetting + PDFCreater stages with a dedicated
flow layout:

- one fixed body font size for the whole document body (no scale-to-fit,
  no overlapping text);
- natural line wrapping and page breaks; pages extend as needed;
- running page numbers recomputed for the new page count (never copied
  from the source);
- non-text blocks keep their source appearance as atomic images; blocks that
  contain translatable text are reflowed instead of silently pasting source
  language into the monolingual output;
- dual output appends the flowed translation after the original pages
  (side-by-side columns make no sense once page geometry is no longer fixed).

Known trade-offs (plan section 2.6): internal page references in the source
may point to the wrong page after reflow; TOC/running page numbers are
recomputed by this renderer instead of being copied.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pymupdf
from babeldoc.assets.assets import get_font_and_metadata
from babeldoc.format.pdf.high_level import SAVE_PDF_STAGE_NAME
from babeldoc.format.pdf.high_level import AutomaticTermExtractor
from babeldoc.format.pdf.high_level import CancelledError
from babeldoc.format.pdf.high_level import DetectScannedFile
from babeldoc.format.pdf.high_level import ExtractTextError
from babeldoc.format.pdf.high_level import ILTranslator
from babeldoc.format.pdf.high_level import ILTranslatorLLMOnly
from babeldoc.format.pdf.high_level import InputFileGeneratedByBabelDOCError
from babeldoc.format.pdf.high_level import LayoutParser
from babeldoc.format.pdf.high_level import MemoryMonitor
from babeldoc.format.pdf.high_level import ParagraphFinder
from babeldoc.format.pdf.high_level import ProgressMonitor
from babeldoc.format.pdf.high_level import StylesAndFormulas
from babeldoc.format.pdf.high_level import TableParser
from babeldoc.format.pdf.high_level import TranslateResult
from babeldoc.format.pdf.high_level import Typesetting
from babeldoc.format.pdf.high_level import add_metadata
from babeldoc.format.pdf.high_level import asynchronize
from babeldoc.format.pdf.high_level import check_cid_char
from babeldoc.format.pdf.high_level import check_metadata
from babeldoc.format.pdf.high_level import close_process_pool
from babeldoc.format.pdf.high_level import fix_cmap
from babeldoc.format.pdf.high_level import fix_filter
from babeldoc.format.pdf.high_level import fix_media_box
from babeldoc.format.pdf.high_level import fix_null_page_content
from babeldoc.format.pdf.high_level import fix_null_xref
from babeldoc.format.pdf.high_level import get_translation_stage
from babeldoc.format.pdf.high_level import safe_save
from babeldoc.format.pdf.high_level import translator_supports_llm

try:
    # BabelDOC <= 0.5 exposed the legacy parser through high_level.  The
    # 0.6 parser rewrite keeps that parser for compatibility, but moves its
    # implementation out of the high_level module.
    from babeldoc.format.pdf.high_level import ILCreater
    from babeldoc.format.pdf.high_level import start_parse_il
except ImportError:  # BabelDOC >= 0.6
    from babeldoc.format.pdf.document_il.frontend.il_creater import ILCreater
    from babeldoc.format.pdf.legacy_parse import start_parse_il

try:
    # BabelDOC 0.6 uses the active parser for the normal pipeline.  Flow
    # should consume the same legacy IR as Strict Mode so layout and graphic
    # preservation stay aligned across modes.
    from babeldoc.format.pdf.high_level import open_pdf_with_save_fallback
    from babeldoc.format.pdf.high_level import save_pdf_with_same_path_fallback
    from babeldoc.format.pdf.new_parser.native_parse import (
        parse_prepared_pdf_with_new_parser_to_legacy_ir,
    )
except ImportError:  # BabelDOC <= 0.5 has no active parser helpers.
    parse_prepared_pdf_with_new_parser_to_legacy_ir = None
    open_pdf_with_save_fallback = None
    save_pdf_with_same_path_fallback = None

from vipdftranslate.guard import MAX_PAGES
from vipdftranslate.guard import PdfRejectedError
from vipdftranslate.textnorm import clean_vi_text
from vipdftranslate.textnorm import split_list_marker

logger = logging.getLogger(__name__)

_FLOW_SKIP_STAGES = {
    "Add Fonts",
    "Generate drawing instructions",
    "Subset font",
}

# ---------------------------------------------------------------------------
# Page geometry & typography (fixed for the whole document — Flow Mode core)
# ---------------------------------------------------------------------------
PAGE_WIDTH = 595.0  # A4 portrait, points
PAGE_HEIGHT = 842.0
MARGIN = 56.0
FOOTER_HEIGHT = 28.0
BODY_SIZE = 11.0
BODY_LEADING = 1.5
TITLE_SIZE = 16.0
TITLE_LEADING = 1.3
CAPTION_SIZE = 9.5
CAPTION_LEADING = 1.4
PARA_SPACE = 8.0
IMAGE_GAP = 10.0
LIST_HANG = 18.0
MIN_ATOMIC_WIDTH = 24.0
MIN_ATOMIC_HEIGHT = 12.0
MIN_ATOMIC_AREA = 800.0
MIN_FIGURE_WIDTH = 48.0
MIN_FIGURE_HEIGHT = 36.0
MIN_FIGURE_AREA = 2500.0
INLINE_FRAGMENT_GAP = 4.0

FONT_REGULAR = "vipdfflow"
FONT_BOLD = "vipdfflowb"

_TITLE_LABELS = {
    "title",
    "title_hybrid",
    "doc_title",
    "paragraph_title",
}
_CAPTION_LABELS = {
    "caption",
    "caption_hybrid",
    "figure_caption",
    "table_caption",
    "table_footnote",
    "figure_title",
    "chart_title",
    "table_title",
    "formula_caption",
    "footnote",
    "footnote_hybrid",
}
_SKIP_LABELS = {
    # Running headers/footers/page numbers are recomputed by this renderer,
    # never copied from the source (plan section 2.6).
    "abandon",
    "header",
    "footer",
    "page_header",
    "page_footer",
    "page_number_hybrid",
    "line_number_hybrid",
    "seal",
    "number",
}
_ATOMIC_LABELS = {
    "figure",
    "image",
    "table",
    "formula",
    "isolate_formula",
    "formula_hybrid",
    "algorithm",
    "code_algo_hybrid",
    "form_or_table_hybrid",
    "webpage_screenshot_hybrid",
    "presentation_slide_hybrid",
    "manga_or_comic_hybrid",
    "advertisement_hybrid",
    "magazine_or_newspaper_hybrid",
    "table_text",
    "table_cell",
    "table_cell_hybrid",
    "wired_table_cell",
    "wireless_table_cell",
    "figure_text",
    "figure_text_hybrid",
}

_FIGURE_LABELS = {
    "figure",
    "image",
    "figure_text",
    "figure_text_hybrid",
    "webpage_screenshot_hybrid",
    "presentation_slide_hybrid",
    "manga_or_comic_hybrid",
    "advertisement_hybrid",
    "magazine_or_newspaper_hybrid",
}

_TABLE_CELL_LABELS = {
    "table_cell",
    "table_cell_hybrid",
    "wired_table_cell",
    "wireless_table_cell",
}

_fonts_lock = threading.Lock()
_fonts_cache: dict[str, object] = {}


def _fallback_font() -> str | None:
    """Best-effort system font with Vietnamese coverage.

    Directories come from the environment (WINDIR, LOCALAPPDATA, well-known
    Unix font trees) — no machine-specific hardcoded path.
    """
    names = (
        "segoeui.ttf",
        "arial.ttf",
        "times.ttf",
        "DejaVuSans.ttf",
        "NotoSans-Regular.ttf",
    )
    dirs: list[Path] = []
    windir = os.environ.get("WINDIR") or os.environ.get("SystemRoot")
    if windir:
        dirs.append(Path(windir) / "Fonts")
    local = os.environ.get("LOCALAPPDATA")
    if local:
        dirs.append(Path(local) / "Microsoft" / "Windows" / "Fonts")
    dirs.extend(
        [
            Path("/usr/share/fonts/truetype/dejavu"),
            Path("/usr/share/fonts/truetype/noto"),
            Path("/usr/share/fonts/truetype/liberation"),
        ]
    )
    for folder in dirs:
        for name in names:
            candidate = folder / name
            if candidate.is_file():
                return str(candidate)
    return None


def _flow_progress_stages(translation_config) -> list[tuple[str, float]]:
    """Stages Flow actually runs — omit unused BabelDOC typesetting/font stages."""
    return [
        (name, weight)
        for name, weight in get_translation_stage(translation_config)
        if name not in _FLOW_SKIP_STAGES
    ]


def _max_pages_per_part(translation_config) -> int | None:
    strat = getattr(translation_config, "split_strategy", None)
    if not strat:
        return None
    for obj in (strat, getattr(strat, "config", None), translation_config):
        if obj is None:
            continue
        for attr in ("max_pages_per_part", "max_pages", "max_page_per_part"):
            val = getattr(obj, attr, None)
            if isinstance(val, int) and val > 0:
                return val
    return 50


def _split_pdf_parts(source: Path, pages_per_part: int, dest_dir: Path) -> list[Path]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open(str(source))
    parts: list[Path] = []
    try:
        n = doc.page_count
        for i, start in enumerate(range(0, n, pages_per_part)):
            end = min(start + pages_per_part, n)
            part = pymupdf.open()
            try:
                part.insert_pdf(doc, from_page=start, to_page=end - 1)
                out = dest_dir / f"part-{i:03d}.pdf"
                part.save(str(out))
                parts.append(out)
            finally:
                part.close()
        return parts
    finally:
        doc.close()


def _merge_pdfs(paths: list[Path], dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    out = pymupdf.open()
    try:
        for path in paths:
            src = pymupdf.open(str(path))
            try:
                out.insert_pdf(src)
            finally:
                src.close()
        out.save(str(dest), garbage=3, deflate=True)
    finally:
        out.close()


def _babeldoc_font_path(font_name: str) -> str | None:
    """Resolve a BabelDOC asset font path; cache-first, download as fallback."""
    try:
        from babeldoc.const import CACHE_FOLDER

        cached = Path(CACHE_FOLDER) / "fonts" / font_name
        if cached.exists():
            return str(cached)
    except Exception:  # noqa: BLE001
        pass
    try:
        path, _meta = get_font_and_metadata(font_name)
        return str(path)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Could not load BabelDOC font {font_name}: {e}")
        return None


def _get_flow_fonts() -> dict[str, object]:
    """Resolve Regular/Bold TTF paths + measuring Font objects.

    Prefers BabelDOC's cached Noto Sans (full Vietnamese coverage); falls
    back to common system fonts; last resort PyMuPDF built-in Helvetica
    (some Vietnamese diacritics may be missing).
    """
    with _fonts_lock:
        if _fonts_cache:
            return _fonts_cache
        regular_path = _babeldoc_font_path("NotoSans-Regular.ttf")
        bold_path = _babeldoc_font_path("NotoSans-Bold.ttf")
        if not regular_path or not Path(regular_path).exists():
            regular_path = _fallback_font()
        if not bold_path or not Path(bold_path).exists():
            bold_path = regular_path
        try:
            measure = (
                pymupdf.Font(fontfile=regular_path)
                if regular_path
                else pymupdf.Font("helv")
            )
            measure_bold = (
                pymupdf.Font(fontfile=bold_path) if bold_path else pymupdf.Font("hebo")
            )
        except Exception:  # noqa: BLE001
            regular_path = bold_path = None
            measure = pymupdf.Font("helv")
            measure_bold = pymupdf.Font("hebo")
        _fonts_cache["regular_path"] = regular_path
        _fonts_cache["bold_path"] = bold_path
        _fonts_cache["measure"] = measure
        _fonts_cache["measure_bold"] = measure_bold
        return _fonts_cache


def _composition_text(composition) -> str:
    """Extract text from one translated IL paragraph composition."""
    unicode_chars = getattr(composition, "pdf_same_style_unicode_characters", None)
    if unicode_chars is not None:
        return str(getattr(unicode_chars, "unicode", "") or "")

    line = getattr(composition, "pdf_line", None)
    if line is not None:
        return "".join(
            str(getattr(char, "char_unicode", "") or "")
            for char in getattr(line, "pdf_character", ())
        )

    styled = getattr(composition, "pdf_same_style_characters", None)
    if styled is not None:
        return "".join(
            str(getattr(char, "char_unicode", "") or "")
            for char in getattr(styled, "pdf_character", ())
        )

    char = getattr(composition, "pdf_character", None)
    if char is not None:
        return str(getattr(char, "char_unicode", "") or "")
    return ""


def _formula_text(formula) -> str:
    return "".join(
        str(getattr(char, "char_unicode", "") or "")
        for char in getattr(formula, "pdf_character", ())
    )


def _formula_requires_image(formula) -> bool:
    """Clip complex Unicode maths; keep ordinary ASCII equations inline."""
    text = _formula_text(formula).strip()
    if not text:
        return True
    complex_math = "−×÷≤≥≈≠∑√∫∏∞∂∆∇±∓→←↔∈∉⊂⊃∪∩"
    return any(
        ord(char) > 127 and (char.isalnum() or char in complex_math) for char in text
    )


def _classify_paragraph(paragraph) -> str:
    """Return one of: skip / atomic / formula_text / title / caption / text."""
    label = (paragraph.layout_label or "").strip().lower()
    if label in _SKIP_LABELS:
        return "skip"
    # Text detected inside a screenshot/figure is OCR noise for Flow Mode.
    # Rendering it as ordinary text both duplicates the figure and creates
    # isolated glyph fragments. Figures are added once from page.pdf_figure.
    if label in _FIGURE_LABELS:
        return "skip"
    text = (paragraph.unicode or "").strip()
    compositions = tuple(paragraph.pdf_paragraph_composition or ())
    has_formula = any(getattr(c, "pdf_formula", None) is not None for c in compositions)
    has_composition_text = any(_composition_text(c).strip() for c in compositions)
    if has_formula:
        # A formula-only block is safe to clip.  A mixed text/formula block
        # must use the translated IL text and clip only the formula itself;
        # clipping the whole source paragraph leaks English into mono output.
        return "formula_text" if has_composition_text else "atomic"
    if label in _ATOMIC_LABELS:
        return "text" if text else "atomic"
    if bool(paragraph.vertical):
        return "text" if text else "skip"
    if not text:
        return "skip"
    if label in _TITLE_LABELS:
        return "title"
    if label in _CAPTION_LABELS:
        return "caption"
    return "text"


def _ordered_page_paragraphs(il_page) -> list:
    """Use BabelDOC layout provenance for page-local reading order.

    Layout ids are assigned by the layout parser in reading order.  Keeping
    this page-local avoids the unsafe global top-to-bottom sort that breaks
    multi-column documents, while fixing PDFs whose content stream is stored
    bottom-to-top.
    """
    indexed = list(enumerate(il_page.pdf_paragraph or ()))

    def key(item) -> tuple[int, int, int, int]:
        index, paragraph = item
        layout_id = getattr(paragraph, "layout_id", None)
        render_order = getattr(paragraph, "render_order", None)
        if isinstance(layout_id, int):
            return (
                0,
                layout_id,
                render_order if isinstance(render_order, int) else index,
                index,
            )
        return (
            1,
            index,
            render_order if isinstance(render_order, int) else index,
            index,
        )

    return [paragraph for _, paragraph in sorted(indexed, key=key)]


def _meaningful_atomic_clip(width: float, height: float) -> bool:
    """Reject tiny source fragments that become visual noise in Flow."""
    return (
        width >= MIN_ATOMIC_WIDTH
        and height >= MIN_ATOMIC_HEIGHT
        and width * height >= MIN_ATOMIC_AREA
    )


def _meaningful_figure_clip(width: float, height: float) -> bool:
    """Keep document figures while rejecting tiny image-mask fragments."""
    return (
        width >= MIN_FIGURE_WIDTH
        and height >= MIN_FIGURE_HEIGHT
        and width * height >= MIN_FIGURE_AREA
    )


def _box_values(box) -> tuple[float, float, float, float] | None:
    if box is None:
        return None
    try:
        x0_value = getattr(box, "x", None)
        x1_value = getattr(box, "x2", None)
        y0_value = getattr(box, "y", None)
        y1_value = getattr(box, "y2", None)
        x0, x1 = sorted(
            (
                float(x0_value if x0_value is not None else getattr(box, "x0")),
                float(x1_value if x1_value is not None else getattr(box, "x1")),
            )
        )
        y0, y1 = sorted(
            (
                float(y0_value if y0_value is not None else getattr(box, "y0")),
                float(y1_value if y1_value is not None else getattr(box, "y1")),
            )
        )
    except (AttributeError, TypeError, ValueError):
        return None
    if x1 <= x0 or y1 <= y0:
        return None
    return x0, y0, x1, y1


def _merge_inline_text_fragments(indexed: list[tuple[int, list]]) -> list[tuple[int, list]]:
    """Join plain-text fragments split from one source line by BabelDOC.

    Formula detection can split an ordinary word into adjacent paragraphs
    (for example ``"Long V"``, ``"ietnamese ... margi"``, ``"n."``).  Flow
    renders paragraphs independently, so keeping those fragments separate
    both breaks the word and changes its reading order.  Merge only plain-text
    boxes that overlap vertically and touch horizontally; table cells and
    columns have a materially larger gap and remain independent.
    """
    boxes = [
        _box_values(getattr(entry[0], "box", None)) if entry[1] == "text" else None
        for _, entry in indexed
    ]
    parents = list(range(len(indexed)))

    def find(position: int) -> int:
        while parents[position] != position:
            parents[position] = parents[parents[position]]
            position = parents[position]
        return position

    def union(first: int, second: int) -> None:
        first_root = find(first)
        second_root = find(second)
        if first_root != second_root:
            parents[second_root] = first_root

    for first, first_box in enumerate(boxes):
        if first_box is None:
            continue
        ax0, ay0, ax1, ay1 = first_box
        for second in range(first + 1, len(boxes)):
            second_box = boxes[second]
            if second_box is None:
                continue
            bx0, by0, bx1, by1 = second_box
            overlap = max(0.0, min(ay1, by1) - max(ay0, by0))
            if overlap < min(ay1 - ay0, by1 - by0) * 0.5:
                continue
            left, right = (
                (first_box, second_box) if ax0 <= bx0 else (second_box, first_box)
            )
            gap = right[0] - left[2]
            if -1.5 <= gap <= INLINE_FRAGMENT_GAP:
                union(first, second)

    groups: dict[int, list[int]] = {}
    for position in range(len(indexed)):
        groups.setdefault(find(position), []).append(position)

    merged: list[tuple[int, list]] = []
    for positions in groups.values():
        if len(positions) == 1:
            merged.append(indexed[positions[0]])
            continue
        positions.sort(key=lambda position: boxes[position][0])
        pieces: list[str] = []
        previous_box = None
        for position in positions:
            paragraph = indexed[position][1][0]
            text = str(getattr(paragraph, "unicode", "") or "")
            current_box = boxes[position]
            if pieces and previous_box is not None:
                gap = current_box[0] - previous_box[2]
                previous_text = pieces[-1].rstrip()
                current_text = text.lstrip()
                previous_word = previous_text.rsplit(maxsplit=1)[-1]
                current_word = current_text.split(maxsplit=1)[0].strip(".,;:!?)]}")
                split_word = (
                    bool(previous_word and current_word)
                    and current_text[0].islower()
                    and (len(previous_word) == 1 or len(current_word) == 1)
                )
                if (
                    gap > 1.5
                    and not split_word
                    and not pieces[-1].endswith((" ", "\n"))
                ):
                    pieces.append(" ")
            pieces.append(text)
            previous_box = current_box
        x0 = min(boxes[position][0] for position in positions)
        y0 = min(boxes[position][1] for position in positions)
        x1 = max(boxes[position][2] for position in positions)
        y1 = max(boxes[position][3] for position in positions)
        first_paragraph = indexed[positions[0]][1][0]
        paragraph = SimpleNamespace(
            unicode="".join(pieces),
            box=SimpleNamespace(x=x0, y=y0, x2=x1, y2=y1),
            layout_label=getattr(first_paragraph, "layout_label", None),
            layout_id=getattr(first_paragraph, "layout_id", None),
            render_order=getattr(first_paragraph, "render_order", None),
            vertical=False,
            pdf_paragraph_composition=(),
        )
        merged.append((min(indexed[position][0] for position in positions), [paragraph, "text"]))
    return merged


def _matching_layout_id(il_page, box) -> int | None:
    """Find the layout region containing a figure for stable reading order."""
    figure = _box_values(box)
    if figure is None:
        return None
    fx0, fy0, fx1, fy1 = figure
    figure_area = (fx1 - fx0) * (fy1 - fy0)
    best: tuple[float, int] | None = None
    for layout in getattr(il_page, "page_layout", ()) or ():
        layout_id = getattr(layout, "id", None)
        region = _box_values(getattr(layout, "box", None))
        if not isinstance(layout_id, int) or region is None:
            continue
        lx0, ly0, lx1, ly1 = region
        overlap = max(0.0, min(fx1, lx1) - max(fx0, lx0)) * max(
            0.0, min(fy1, ly1) - max(fy0, ly0)
        )
        coverage = overlap / figure_area
        if best is None or coverage > best[0]:
            best = coverage, layout_id
    return best[1] if best is not None and best[0] >= 0.5 else None


def _source_image_figures(orig_page, il_page) -> list[pymupdf.Rect]:
    """Return meaningful displayed raster images in IL bottom-left coordinates."""
    height, y_offset = _page_geometry(il_page)
    figures: list[pymupdf.Rect] = []
    seen: set[tuple[float, float, float, float]] = set()
    try:
        image_info = orig_page.get_image_info()
    except Exception as error:  # noqa: BLE001
        logger.warning("Flow renderer: cannot inspect source images: %s", error)
        return figures
    for info in image_info:
        try:
            rect = pymupdf.Rect(info["bbox"])
        except (KeyError, TypeError, ValueError):
            continue
        signature = tuple(
            round(value, 4) for value in (rect.x0, rect.y0, rect.x1, rect.y1)
        )
        if signature in seen or not _meaningful_figure_clip(rect.width, rect.height):
            continue
        seen.add(signature)
        figures.append(
            pymupdf.Rect(
                rect.x0,
                height - rect.y1 + y_offset,
                rect.x1,
                height - rect.y0 + y_offset,
            )
        )
    return figures


def _is_single_column(entries: list[tuple[int, list]], page_width: float) -> bool:
    """Use geometry only when layout regions prove there is one reading column."""
    boxes = [
        (
            values,
            str(getattr(element, "layout_label", "") or "").strip().lower(),
        )
        for _, (element, kind) in entries
        if (
            values := _box_values(
                getattr(element, "box", element)
                if kind == "figure"
                else getattr(element, "box", None)
            )
        )
        is not None
    ]
    for index, (first, first_label) in enumerate(boxes):
        ax0, ay0, ax1, ay1 = first
        if ax1 - ax0 >= page_width * 0.75:
            continue
        for second, second_label in boxes[index + 1 :]:
            bx0, by0, bx1, by1 = second
            table_cells = (
                first_label in _TABLE_CELL_LABELS
                and second_label in _TABLE_CELL_LABELS
            )
            narrow_fallback_cells = (
                first_label == second_label == "fallback_line"
                and ax1 - ax0 < page_width * 0.35
                and bx1 - bx0 < page_width * 0.35
            )
            if table_cells or narrow_fallback_cells:
                continue
            if bx1 - bx0 >= page_width * 0.75:
                continue
            vertical_overlap = max(0.0, min(ay1, by1) - max(ay0, by0))
            min_height = min(ay1 - ay0, by1 - by0)
            horizontally_separate = ax1 + 12.0 < bx0 or bx1 + 12.0 < ax0
            if horizontally_separate and vertical_overlap >= min_height * 0.25:
                return False
    return True


def _single_column_spatial_order(indexed: list[tuple[int, list]]) -> list[list]:
    """Order visual rows top-to-bottom and fragments in each row left-to-right."""
    rows: list[dict] = []
    ordered = sorted(
        indexed,
        key=lambda item: (
            -(_box_values(getattr(item[1][0], "box", item[1][0])) or (0, 0, 0, 0))[3],
            item[0],
        ),
    )
    for item in ordered:
        _, (element, kind) = item
        values = _box_values(
            getattr(element, "box", element)
            if kind == "figure"
            else getattr(element, "box", None)
        )
        is_textual = kind in {"text", "title", "caption", "formula_text"}
        target = None
        if values is not None and is_textual:
            _, y0, _, y1 = values
            for row in rows:
                if not row["textual"]:
                    continue
                overlap = max(0.0, min(y1, row["y1"]) - max(y0, row["y0"]))
                if overlap >= min(y1 - y0, row["y1"] - row["y0"]) * 0.5:
                    target = row
                    break
        if target is None:
            target = {
                "items": [],
                "y0": values[1] if values is not None else 0.0,
                "y1": values[3] if values is not None else 0.0,
                "textual": is_textual,
            }
            rows.append(target)
        target["items"].append(item)
        if values is not None:
            target["y0"] = min(target["y0"], values[1])
            target["y1"] = max(target["y1"], values[3])

    rows.sort(key=lambda row: -row["y1"])
    result: list[list] = []
    for row in rows:
        row["items"].sort(
            key=lambda item: (
                (_box_values(getattr(item[1][0], "box", item[1][0])) or (0, 0, 0, 0))[0],
                item[0],
            )
        )
        result.extend(entry for _, entry in row["items"])
    return result


def _ordered_page_entries(
    il_page, paragraph_entries: list[list], orig_page=None
) -> list[list]:
    """Interleave translated paragraphs and source figures by layout order."""
    indexed: list[tuple[int, list]] = list(enumerate(paragraph_entries))
    seen_figures: set[tuple[float, float, float, float]] = set()
    for figure in getattr(il_page, "pdf_figure", ()) or ():
        values = _box_values(getattr(figure, "box", None))
        if values is None or values in seen_figures:
            continue
        seen_figures.add(values)
        width = values[2] - values[0]
        height = values[3] - values[1]
        if _meaningful_figure_clip(width, height):
            indexed.append((len(indexed), [figure, "figure"]))
    if orig_page is not None:
        for figure in _source_image_figures(orig_page, il_page):
            values = _box_values(figure)
            if values is None or values in seen_figures:
                continue
            seen_figures.add(values)
            indexed.append((len(indexed), [figure, "figure"]))

    indexed = _merge_inline_text_fragments(indexed)

    try:
        page_width = float(il_page.mediabox.box.x2) - float(il_page.mediabox.box.x)
    except (AttributeError, TypeError, ValueError):
        page_width = PAGE_WIDTH
    if _is_single_column(indexed, page_width):
        return _single_column_spatial_order(indexed)

    def key(item) -> tuple[int, float, float, float, int]:
        index, (element, kind) = item
        element_box = getattr(element, "box", element) if kind == "figure" else None
        layout_id = (
            getattr(element, "layout_id", None)
            if kind != "figure"
            else _matching_layout_id(il_page, element_box)
        )
        values = _box_values(
            element_box if kind == "figure" else getattr(element, "box", None)
        )
        # IL uses a bottom-left origin, so larger y2 values appear first.
        top = -values[3] if values is not None else 0.0
        left = values[0] if values is not None else 0.0
        if isinstance(layout_id, int):
            return 0, float(layout_id), top, left, index
        return 1, top, left, 0.0, index

    return [entry for _, entry in sorted(indexed, key=key)]


def _wrap_text(
    text: str, font: pymupdf.Font, size: float, max_width: float
) -> list[str]:
    """Word-wrap text into lines that fit max_width; hard-split overlong words."""
    lines: list[str] = []
    for raw in text.splitlines() or [""]:
        words = raw.split()
        if not words:
            lines.append("")
            continue
        current = ""
        for word in words:
            candidate = word if not current else f"{current} {word}"
            width = font.text_length(candidate, size)
            if width <= max_width:
                current = candidate
                continue
            if current:
                lines.append(current)
                current = ""
            # Hard-split a single word longer than the line.
            chunk = ""
            for ch in word:
                trial = chunk + ch
                if font.text_length(trial, size) <= max_width or not chunk:
                    chunk = trial
                else:
                    lines.append(chunk)
                    chunk = ch
            current = chunk
        if current:
            lines.append(current)
    return lines


class _FlowBuilder:
    """Accumulates flowables into A4 pages with a fixed y-cursor."""

    def __init__(self, fonts: dict[str, object]):
        self.fonts = fonts
        self.doc = pymupdf.open()
        self.page: pymupdf.Page | None = None
        self.y = MARGIN
        self.content_width = PAGE_WIDTH - 2 * MARGIN
        self.bottom = PAGE_HEIGHT - MARGIN - FOOTER_HEIGHT

    def new_page(self) -> None:
        self.page = self.doc.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
        if self.fonts["regular_path"]:
            self.page.insert_font(
                fontname=FONT_REGULAR, fontfile=self.fonts["regular_path"]
            )
        if self.fonts["bold_path"]:
            self.page.insert_font(fontname=FONT_BOLD, fontfile=self.fonts["bold_path"])
        self.y = MARGIN

    def ensure_space(self, height: float) -> None:
        if self.page is None or self.y + height > self.bottom:
            self.new_page()

    def _draw_line(
        self,
        x: float,
        y: float,
        text: str,
        *,
        fontname: str,
        fontsize: float,
        font: pymupdf.Font,
        max_width: float,
        justify: bool,
    ) -> None:
        if not text:
            return
        if not justify:
            self.page.insert_text((x, y), text, fontname=fontname, fontsize=fontsize)
            return
        words = text.split()
        if len(words) < 2:
            self.page.insert_text((x, y), text, fontname=fontname, fontsize=fontsize)
            return
        natural = font.text_length(text, fontsize)
        extra = max_width - natural
        if extra <= 0.5 or extra > max_width * 0.35:
            self.page.insert_text((x, y), text, fontname=fontname, fontsize=fontsize)
            return
        space_w = font.text_length(" ", fontsize)
        gap = space_w + extra / (len(words) - 1)
        xcur = x
        for word in words:
            self.page.insert_text((xcur, y), word, fontname=fontname, fontsize=fontsize)
            xcur += font.text_length(word, fontsize) + gap

    def add_paragraph(
        self,
        text: str,
        *,
        size: float = BODY_SIZE,
        leading: float = BODY_LEADING,
        bold: bool = False,
        space_before: float = PARA_SPACE,
        justify: bool = False,
        marker: str | None = None,
        hanging: float = 0.0,
    ) -> int:
        text = clean_vi_text(text)
        if not text and not marker:
            return 0
        font = self.fonts["measure_bold"] if bold else self.fonts["measure"]
        fontname = FONT_BOLD if bold else FONT_REGULAR
        if marker:
            mark = clean_vi_text(marker) + " "
            hanging = max(hanging, font.text_length(mark, size) + 4.0)
        inner_width = max(40.0, self.content_width - hanging)
        lines = _wrap_text(text, font, size, inner_width)
        if not lines:
            return 0
        line_height = size * leading
        self.ensure_space(space_before + line_height)
        if self.y > MARGIN:
            self.y += space_before
        drawn = 0
        last = len(lines) - 1
        for i, line in enumerate(lines):
            if self.y + line_height > self.bottom:
                self.new_page()
            baseline = self.y + size
            text_x = MARGIN + hanging
            if marker and i == 0:
                self.page.insert_text(
                    (MARGIN, baseline),
                    clean_vi_text(marker) + " ",
                    fontname=fontname,
                    fontsize=size,
                )
            self._draw_line(
                text_x,
                baseline,
                line,
                fontname=fontname,
                fontsize=size,
                font=font,
                max_width=inner_width,
                justify=justify and i < last,
            )
            self.y += line_height
            drawn += 1
        return drawn

    def add_image(
        self,
        pixmap: pymupdf.Pixmap,
        native_w: float,
        native_h: float,
        *,
        allow_upscale: bool = True,
    ) -> bool:
        if native_w <= 0 or native_h <= 0:
            return False
        max_full = self.bottom - MARGIN
        width = (
            self.content_width if allow_upscale else min(native_w, self.content_width)
        )
        height = native_h * width / native_w
        if height > max_full:
            height = max_full
            width = native_w * height / native_h
        if self.page is None or self.y + height > self.bottom:
            self.new_page()
        x = MARGIN + max(0.0, (self.content_width - width) / 2)
        rect = pymupdf.Rect(x, self.y, x + width, self.y + height)
        self.page.insert_image(rect, pixmap=pixmap)
        self.y += height + IMAGE_GAP
        return True

    def stamp_page_numbers(self) -> None:
        font = self.fonts["measure"]
        for number, page in enumerate(self.doc, start=1):
            label = str(number)
            width = font.text_length(label, 9)
            x = (PAGE_WIDTH - width) / 2
            page.insert_text(
                (x, PAGE_HEIGHT - MARGIN / 2),
                label,
                fontname=FONT_REGULAR if self.fonts["regular_path"] else "helv",
                fontsize=9,
            )


def _clip_original_region(
    orig_doc: pymupdf.Document,
    page_index: int,
    box,
    mediabox_height: float,
    y_offset: float,
) -> tuple[pymupdf.Pixmap, float, float] | None:
    """Render a region of the original page as a high-res pixmap (atomic block)."""
    if page_index < 0 or page_index >= orig_doc.page_count or box is None:
        return None
    try:
        values = _box_values(box)
        if values is None:
            return None
        x0, y0, x1, y1 = values
        y0 -= y_offset
        y1 -= y_offset
        # IL boxes are PDF coordinates (origin bottom-left); convert to
        # PyMuPDF's top-left origin.
        rect = pymupdf.Rect(
            min(x0, x1),
            mediabox_height - max(y0, y1),
            max(x0, x1),
            mediabox_height - min(y0, y1),
        )
        rect &= orig_doc[page_index].rect
        if rect.is_empty or rect.width <= 1 or rect.height <= 1:
            return None
        pix = orig_doc[page_index].get_pixmap(matrix=pymupdf.Matrix(2, 2), clip=rect)
        return pix, rect.width, rect.height
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Flow renderer: failed to clip original region: {e}")
        return None


def _page_geometry(il_page) -> tuple[float, float]:
    """Return (mediabox_height, mediabox_y_offset) for coordinate conversion."""
    try:
        box = il_page.mediabox.box
        y_off = float(box.y or 0.0)
        height = float(box.y2 or 0.0) - y_off
        if height > 0:
            return height, y_off
    except Exception:  # noqa: BLE001
        pass
    return PAGE_HEIGHT, 0.0


def _source_page_index(il_page, fallback: int, page_count: int) -> int:
    """Map a filtered IL page back to its zero-based page in the source PDF."""
    page_number = getattr(il_page, "page_number", None)
    if isinstance(page_number, int) and 0 <= page_number < page_count:
        return page_number
    return fallback


def _parse_translated_il(translation_config):
    """Run BabelDOC stages unchanged up to (and including) translation.

    Mirrors babeldoc.format.pdf.high_level._do_translate_single up to the
    ILTranslator stage; typesetting/rendering are intentionally NOT run —
    Flow Mode consumes the translated IR directly (plan section 2.5).
    """
    temp_pdf_path = translation_config.get_working_file_path("input.pdf")

    if (
        parse_prepared_pdf_with_new_parser_to_legacy_ir is not None
        and open_pdf_with_save_fallback is not None
        and save_pdf_with_same_path_fallback is not None
    ):
        # Keep Flow on BabelDOC 0.6's active parser.  The parser returns the
        # same legacy IL shape consumed by the existing layout/translation
        # stages, while preserving graphics, Type3 fonts, and CJK metrics that
        # the old pdfminer parser could lose.
        doc = open_pdf_with_save_fallback(translation_config.input_file, temp_pdf_path)
        try:
            fix_null_page_content(doc)
            fix_filter(doc)
            fix_null_xref(doc)
        except Exception:  # noqa: BLE001
            logger.exception("auto fix failed, please check the pdf file")
        mediabox_data = fix_media_box(doc)
        doc = save_pdf_with_same_path_fallback(doc, temp_pdf_path)
        docs = parse_prepared_pdf_with_new_parser_to_legacy_ir(
            temp_pdf_path,
            config=translation_config,
            doc_pdf=doc,
        )
    else:
        # BabelDOC 0.5 compatibility path (kept for downstream embedders that
        # have not upgraded their runtime yet).
        doc = pymupdf.open(translation_config.input_file)
        safe_save(doc, temp_pdf_path)

        try:
            fix_null_page_content(doc)
            fix_filter(doc)
            fix_null_xref(doc)
        except Exception:  # noqa: BLE001
            logger.exception("auto fix failed, please check the pdf file")

        mediabox_data = fix_media_box(doc)
        safe_save(doc, temp_pdf_path)

        il_creater = ILCreater(translation_config)
        il_creater.mupdf = doc
        with Path(temp_pdf_path).open("rb") as f:
            start_parse_il(
                f,
                doc_zh=doc,
                resfont=None,
                il_creater=il_creater,
                translation_config=translation_config,
            )
        docs = il_creater.create_il()
        del il_creater

    translation_config.raise_if_cancelled()
    if check_cid_char(docs):
        raise ExtractTextError("The document contains too many CID chars.")

    if not docs.page:
        raise ExtractTextError("No pages could be parsed from the document.")

    if not translation_config.skip_scanned_detection:
        translation_config.raise_if_cancelled()
        DetectScannedFile(translation_config).process(
            docs, temp_pdf_path, mediabox_data
        )

    translation_config.raise_if_cancelled()
    docs = LayoutParser(translation_config).process(docs, doc)
    close_process_pool()

    if translation_config.table_model:
        translation_config.raise_if_cancelled()
        docs = TableParser(translation_config).process(docs, doc)

    translation_config.raise_if_cancelled()
    ParagraphFinder(translation_config).process(docs)
    StylesAndFormulas(translation_config).process(docs)

    translate_engine = translation_config.translator
    term_extraction_engine = translation_config.get_term_extraction_translator()

    if (
        translator_supports_llm(term_extraction_engine)
        and translation_config.auto_extract_glossary
    ):
        translation_config.raise_if_cancelled()
        AutomaticTermExtractor(term_extraction_engine, translation_config).procress(
            docs
        )

    if not translation_config.skip_translation:
        translation_config.raise_if_cancelled()
        if translator_supports_llm(translate_engine):
            il_translator = ILTranslatorLLMOnly(translate_engine, translation_config)
        else:
            il_translator = ILTranslator(translate_engine, translation_config)
        il_translator.translate(docs)
        del il_translator

    return docs, doc


def _render_formula_text_block(
    builder: _FlowBuilder,
    orig_doc: pymupdf.Document,
    page_index: int,
    paragraph,
    mediabox_height: float,
    y_offset: float,
    docx_items: list[dict],
) -> bool:
    """Render translated text plus formula-only clips in composition order."""
    compositions = tuple(paragraph.pdf_paragraph_composition or ())
    formulas = [
        formula
        for composition in compositions
        if (formula := getattr(composition, "pdf_formula", None)) is not None
    ]
    if formulas and all(not _formula_requires_image(formula) for formula in formulas):
        # BabelDOC may split an ASCII equation into multiple compositions whose
        # internal order differs from the final translated paragraph.  The
        # paragraph unicode is authoritative and keeps the equation inline.
        text = clean_vi_text(paragraph.unicode or "")
        if text:
            builder.add_paragraph(text, justify=True)
            docx_items.append({"kind": "text", "text": text})
            return True

    rendered = False
    pending_text: list[str] = []

    def flush_text() -> None:
        nonlocal rendered
        text = clean_vi_text("".join(pending_text))
        pending_text.clear()
        if not text:
            return
        builder.add_paragraph(text, justify=True)
        docx_items.append({"kind": "text", "text": text})
        rendered = True

    for composition in compositions:
        formula = getattr(composition, "pdf_formula", None)
        if formula is None:
            pending_text.append(_composition_text(composition))
            continue

        formula_text = _formula_text(formula)
        if formula_text and not _formula_requires_image(formula):
            pending_text.append(formula_text)
            continue

        flush_text()
        clip = _clip_original_region(
            orig_doc,
            page_index,
            getattr(formula, "box", None),
            mediabox_height,
            y_offset,
        )
        if clip is not None:
            pix, width, height = clip
            builder.add_image(pix, width, height, allow_upscale=False)
            try:
                docx_items.append(
                    {
                        "kind": "image",
                        "png": pix.tobytes("png"),
                        "w": width,
                        "h": height,
                    }
                )
            except Exception:  # noqa: BLE001
                pass
            rendered = True
            continue

        # Preserve formula content even when its source rectangle cannot be
        # clipped.  Text formulas are preferable to silently dropping them.
        formula_text = formula_text.strip()
        if formula_text:
            builder.add_paragraph(formula_text, justify=False)
            docx_items.append({"kind": "text", "text": formula_text})
            rendered = True

    flush_text()
    return rendered


def _render_flow_outputs(
    translation_config,
    pm: ProgressMonitor,
    docs,
    orig_doc: pymupdf.Document,
    *,
    write_dual: bool = True,
    force_mono: bool = False,
) -> TranslateResult:
    """Lay out the translated IR into flowed mono/dual PDFs."""
    fonts = _get_flow_fonts()
    builder = _FlowBuilder(fonts)

    page_blocks: list[list[list]] = []
    for il_page in docs.page:
        entries: list[list] = []
        for paragraph in _ordered_page_paragraphs(il_page):
            entries.append([paragraph, _classify_paragraph(paragraph)])
        page_blocks.append(entries)

    paragraph_blocks = [entry for entries in page_blocks for entry in entries]

    if paragraph_blocks and all(kind == "skip" for _, kind in paragraph_blocks):
        # Degenerate layout labeling (e.g. short documents where every
        # paragraph is marked "abandon"): keep the text rather than
        # silently producing an empty file.
        for entry in paragraph_blocks:
            if (entry[0].layout_label or "").strip().lower() == "abandon":
                entry[1] = "text"

    blocks: list[list] = []
    for fallback_index, (il_page, entries) in enumerate(zip(docs.page, page_blocks)):
        source_index = _source_page_index(il_page, fallback_index, orig_doc.page_count)
        for element, kind in _ordered_page_entries(
            il_page, entries, orig_doc[source_index]
        ):
            if kind != "skip":
                blocks.append([source_index, il_page, element, kind])
    if not blocks:
        raise ExtractTextError(
            "No translatable text or figures could be extracted for Flow Mode."
        )

    stage_names = {name for name, _ in get_translation_stage(translation_config)}
    render_stage_name = (
        Typesetting.stage_name
        if Typesetting.stage_name in stage_names
        else SAVE_PDF_STAGE_NAME
    )

    docx_items: list[dict] = []
    with pm.stage_start(render_stage_name, len(blocks)) as stage:
        for source_index, il_page, paragraph, kind in blocks:
            translation_config.raise_if_cancelled()
            if kind in ("atomic", "figure"):
                height, y_off = _page_geometry(il_page)
                clip = _clip_original_region(
                    orig_doc,
                    source_index,
                    getattr(paragraph, "box", paragraph),
                    height,
                    y_off,
                )
                if clip is not None:
                    pix, w, h = clip
                    meaningful = (
                        _meaningful_figure_clip(w, h)
                        if kind == "figure"
                        else _meaningful_atomic_clip(w, h)
                    )
                    if not meaningful:
                        stage.advance(1)
                        continue
                    # Do not enlarge small source regions to full page width;
                    # that caused oversized text and formulas in Flow output.
                    builder.add_image(pix, w, h, allow_upscale=False)
                    try:
                        docx_items.append(
                            {"kind": "image", "png": pix.tobytes("png"), "w": w, "h": h}
                        )
                    except Exception:  # noqa: BLE001
                        pass
            elif kind == "formula_text":
                height, y_off = _page_geometry(il_page)
                if not _render_formula_text_block(
                    builder,
                    orig_doc,
                    source_index,
                    paragraph,
                    height,
                    y_off,
                    docx_items,
                ):
                    fallback = clean_vi_text(paragraph.unicode or "")
                    if fallback:
                        builder.add_paragraph(fallback, justify=True)
                        docx_items.append({"kind": "text", "text": fallback})
            else:
                text = clean_vi_text(paragraph.unicode or "")
                if text:
                    if kind == "title":
                        builder.add_paragraph(
                            text, size=TITLE_SIZE, leading=TITLE_LEADING, bold=True
                        )
                    elif kind == "caption":
                        builder.add_paragraph(
                            text, size=CAPTION_SIZE, leading=CAPTION_LEADING
                        )
                    else:
                        marker, body = split_list_marker(text)
                        if marker:
                            builder.add_paragraph(
                                body, marker=marker, hanging=LIST_HANG
                            )
                        else:
                            builder.add_paragraph(text, justify=True)
                    docx_items.append({"kind": kind, "text": text})
            stage.advance(1)

    character_count = sum(
        len(p.unicode or "")
        for _, _, p, kind in blocks
        if kind in ("text", "title", "caption", "formula_text")
    )
    basename = Path(translation_config.input_file).stem
    result = TranslateResult(mono_pdf_path=None, dual_pdf_path=None)

    with pm.stage_start(SAVE_PDF_STAGE_NAME, 1) as stage:
        if not translation_config.no_mono or force_mono:
            mono_out_path = translation_config.get_output_file_path(
                f"{basename}.{translation_config.lang_out}.mono.pdf"
            )
            builder.stamp_page_numbers()
            builder.doc.save(mono_out_path, garbage=3, deflate=True)
            result.mono_pdf_path = Path(mono_out_path)
            result.no_watermark_mono_pdf_path = result.mono_pdf_path

        if getattr(translation_config, "vipdf_export_docx", False) and docx_items:
            try:
                from vipdftranslate.render.docx_exporter import write_flow_docx

                docx_path = Path(
                    translation_config.get_output_file_path(
                        f"{basename}.{translation_config.lang_out}.docx"
                    )
                )
                write_flow_docx(
                    docx_path,
                    docx_items,
                    source_name=Path(translation_config.input_file).name,
                )
                result.docx_path = docx_path
            except Exception as e:  # noqa: BLE001
                logger.warning("Flow renderer: DOCX export failed: %s", e)

        if write_dual and not translation_config.no_dual:
            dual_out_path = translation_config.get_output_file_path(
                f"{basename}.{translation_config.lang_out}.dual.pdf"
            )
            dual_doc = pymupdf.open()
            try:
                dual_doc.insert_pdf(orig_doc)
                dual_doc.insert_pdf(builder.doc)
                dual_doc.save(dual_out_path, garbage=3, deflate=True)
            finally:
                dual_doc.close()
            result.dual_pdf_path = Path(dual_out_path)
            result.no_watermark_dual_pdf_path = result.dual_pdf_path
        stage.advance(1)

    builder.doc.close()

    if translation_config.save_auto_extracted_glossary and getattr(
        translation_config.shared_context_cross_split_part,
        "auto_extracted_glossary",
        None,
    ):
        glossary_path = translation_config.get_output_file_path(
            f"{basename}.auto_glossary.csv"
        )
        with glossary_path.open("w", encoding="utf-8-sig") as f:
            f.write(
                translation_config.shared_context_cross_split_part.auto_extracted_glossary.to_csv()
            )
        result.auto_extracted_glossary_path = Path(glossary_path)

    result.total_valid_character_count = character_count
    return result


def _translate_flow_single(pm: ProgressMonitor, translation_config) -> TranslateResult:
    docs, orig_doc = _parse_translated_il(translation_config)
    try:
        return _render_flow_outputs(translation_config, pm, docs, orig_doc)
    finally:
        try:
            orig_doc.close()
        except Exception:  # noqa: BLE001
            pass


def _translate_flow_split(
    pm: ProgressMonitor, translation_config, max_part: int
) -> TranslateResult:
    original_input = Path(translation_config.input_file)
    work = Path(translation_config.get_working_file_path("flow_parts"))
    parts = _split_pdf_parts(original_input, max_part, work)
    flow_parts: list[Path] = []
    saved_strategy = translation_config.split_strategy
    translation_config.split_strategy = None
    try:
        for part_path in parts:
            translation_config.raise_if_cancelled()
            translation_config.input_file = part_path
            docs, orig_doc = _parse_translated_il(translation_config)
            try:
                part_result = _render_flow_outputs(
                    translation_config,
                    pm,
                    docs,
                    orig_doc,
                    write_dual=False,
                    force_mono=True,
                )
            finally:
                try:
                    orig_doc.close()
                except Exception:  # noqa: BLE001
                    pass
            if part_result.mono_pdf_path:
                flow_parts.append(Path(part_result.mono_pdf_path))
    finally:
        translation_config.input_file = original_input
        translation_config.split_strategy = saved_strategy

    basename = original_input.stem
    lang = translation_config.lang_out
    result = TranslateResult(mono_pdf_path=None, dual_pdf_path=None)
    if not flow_parts:
        raise ExtractTextError("Flow Mode split produced no pages.")

    merged_flow = Path(
        translation_config.get_working_file_path(f"{basename}.{lang}.flow_merged.pdf")
    )
    _merge_pdfs(flow_parts, merged_flow)

    if not translation_config.no_mono:
        mono_out = Path(
            translation_config.get_output_file_path(f"{basename}.{lang}.mono.pdf")
        )
        _merge_pdfs(flow_parts, mono_out)
        result.mono_pdf_path = mono_out
        result.no_watermark_mono_pdf_path = result.mono_pdf_path

    if not translation_config.no_dual:
        dual_out = Path(
            translation_config.get_output_file_path(f"{basename}.{lang}.dual.pdf")
        )
        dual_doc = pymupdf.open()
        try:
            orig = pymupdf.open(str(original_input))
            try:
                dual_doc.insert_pdf(orig)
            finally:
                orig.close()
            flow_doc = pymupdf.open(str(merged_flow))
            try:
                dual_doc.insert_pdf(flow_doc)
            finally:
                flow_doc.close()
            dual_doc.save(str(dual_out), garbage=3, deflate=True)
        finally:
            dual_doc.close()
        result.dual_pdf_path = dual_out
        result.no_watermark_dual_pdf_path = result.dual_pdf_path
    return result


def do_translate_flow(pm: ProgressMonitor, translation_config) -> TranslateResult:
    """Flow Mode equivalent of babeldoc's do_translate (same event protocol)."""
    try:
        translation_config.progress_monitor = pm
        start_time = time.time()
        try:
            check_metadata(pymupdf.open(translation_config.input_file))
        except InputFileGeneratedByBabelDOCError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Error in check metadata, continue: {e}")

        src = pymupdf.open(translation_config.input_file)
        try:
            page_count = src.page_count
        finally:
            src.close()
        if page_count > MAX_PAGES:
            raise PdfRejectedError(
                f"{Path(translation_config.input_file).name}: "
                f"{page_count} trang. PDF vượt {MAX_PAGES} trang."
            )

        with MemoryMonitor() as memory_monitor:
            max_part = _max_pages_per_part(translation_config)
            if max_part and page_count > max_part:
                logger.info(
                    "Flow mode splitting %s pages into parts of %s",
                    page_count,
                    max_part,
                )
                result = _translate_flow_split(pm, translation_config, max_part)
            else:
                result = _translate_flow_single(pm, translation_config)
            peak_memory_usage = memory_monitor.peak_memory_usage

        result.total_seconds = time.time() - start_time
        result.original_pdf_path = translation_config.input_file
        result.peak_memory_usage = peak_memory_usage

        sc = translation_config.shared_context_cross_split_part
        token_total = getattr(sc, "total_valid_text_token_count", None)
        result.total_valid_text_token_count = (
            token_total if isinstance(token_total, int) else 0
        )

        fix_cmap(result, translation_config)
        add_metadata(result, translation_config)
        pm.translate_done(result)
        return result
    except Exception as e:  # noqa: BLE001
        if translation_config.debug:
            logger.exception("flow translate error:")
        else:
            logger.error(f"flow translate error: {e}")
        pm.disable = False
        pm.translate_error(e)
        raise
    finally:
        pm.on_finish()
        translation_config.cleanup_temp_files()


async def async_translate_flow(translation_config):
    """Async generator mirroring babeldoc's async_translate for Flow Mode.

    Yields the same progress event protocol (progress_start/update/end,
    finish, error) so CLI and WebUI consumers work unchanged.
    """
    loop = asyncio.get_running_loop()
    callback = asynchronize.AsyncCallback()

    finish_event = asyncio.Event()
    cancel_event = threading.Event()
    with ProgressMonitor(
        _flow_progress_stages(translation_config),
        progress_change_callback=callback.step_callback,
        finish_callback=callback.finished_callback,
        finish_event=finish_event,
        cancel_event=cancel_event,
        loop=loop,
        report_interval=translation_config.report_interval,
    ) as pm:
        future = loop.run_in_executor(None, do_translate_flow, pm, translation_config)
        try:
            async for event in callback:
                event = event.kwargs
                yield event
                if event["type"] == "error":
                    break
        except CancelledError:
            cancel_event.set()
            try:
                translation_config.cancel_translation()
            except Exception:  # noqa: BLE001
                pass
            future.cancel()
            try:
                await asyncio.wait_for(finish_event.wait(), timeout=2.0)
            except (asyncio.TimeoutError, TimeoutError):
                logger.warning("Flow translation did not stop within 2s after cancel")
            raise
        except KeyboardInterrupt:
            logger.info("Translation cancelled by user through keyboard interrupt")
            cancel_event.set()
            try:
                translation_config.cancel_translation()
            except Exception:  # noqa: BLE001
                pass
            raise
    if not cancel_event.is_set():
        logger.info("Waiting for flow translation to finish...")
        await finish_event.wait()
