"""Unit tests for Flow Mode renderer helpers (no PDF pipeline involved)."""

from types import SimpleNamespace

import pymupdf
import pytest
from vipdftranslate.render.flow_renderer import _FLOW_SKIP_STAGES
from vipdftranslate.render.flow_renderer import _classify_paragraph
from vipdftranslate.render.flow_renderer import _fallback_font
from vipdftranslate.render.flow_renderer import _flow_progress_stages
from vipdftranslate.render.flow_renderer import _formula_requires_image
from vipdftranslate.render.flow_renderer import _meaningful_atomic_clip
from vipdftranslate.render.flow_renderer import _meaningful_figure_clip
from vipdftranslate.render.flow_renderer import _ordered_page_entries
from vipdftranslate.render.flow_renderer import _ordered_page_paragraphs
from vipdftranslate.render.flow_renderer import _render_formula_text_block
from vipdftranslate.render.flow_renderer import _source_image_figures
from vipdftranslate.render.flow_renderer import _source_page_index
from vipdftranslate.render.flow_renderer import _wrap_text


class _FakeParagraph:
    def __init__(
        self,
        label=None,
        unicode_text="",
        vertical=False,
        compositions=(),
        layout_id=None,
        render_order=None,
    ):
        self.layout_label = label
        self.unicode = unicode_text
        self.vertical = vertical
        self.pdf_paragraph_composition = compositions
        self.layout_id = layout_id
        self.render_order = render_order


class _FakeComposition:
    def __init__(self, has_formula=False, text=""):
        self.pdf_formula = object() if has_formula else None
        self.pdf_same_style_unicode_characters = (
            SimpleNamespace(unicode=text) if text else None
        )


def test_wrap_text_respects_width():
    font = pymupdf.Font("helv")
    lines = _wrap_text("a " * 100, font, 11.0, 200.0)
    assert len(lines) > 1
    for line in lines:
        assert font.text_length(line, 11.0) <= 200.0 + 1e-6


def test_wrap_text_hard_splits_long_word():
    font = pymupdf.Font("helv")
    word = "x" * 200
    lines = _wrap_text(word, font, 11.0, 100.0)
    assert len(lines) > 1
    assert "".join(lines) == word


def test_classify_paragraph_roles():
    assert _classify_paragraph(_FakeParagraph("title", "Hello")) == "title"
    assert _classify_paragraph(_FakeParagraph("plain text", "Body")) == "text"
    assert _classify_paragraph(_FakeParagraph("figure_caption", "Fig. 1")) == "caption"
    assert _classify_paragraph(_FakeParagraph("table", "")) == "atomic"
    assert _classify_paragraph(_FakeParagraph("figure", "OCR noise")) == "skip"
    assert (
        _classify_paragraph(
            _FakeParagraph(
                "plain text", "E=mc2", compositions=(_FakeComposition(True),)
            )
        )
        == "atomic"
    )
    assert _classify_paragraph(_FakeParagraph("table", "Nội dung đã dịch")) == "text"
    assert (
        _classify_paragraph(
            _FakeParagraph(
                "plain text",
                "Năng lượng {v1}",
                compositions=(
                    _FakeComposition(text="Năng lượng "),
                    _FakeComposition(True),
                ),
            )
        )
        == "formula_text"
    )


def test_classify_paragraph_skips_running_elements():
    assert _classify_paragraph(_FakeParagraph("page_header", "Header")) == "skip"
    assert _classify_paragraph(_FakeParagraph("abandon", "junk")) == "skip"
    assert _classify_paragraph(_FakeParagraph(None, "   ")) == "skip"


def test_page_reading_order_uses_layout_provenance_not_content_stream_order():
    bottom = _FakeParagraph("plain text", "bottom", layout_id=3, render_order=1)
    top = _FakeParagraph("title", "top", layout_id=1, render_order=100)
    middle = _FakeParagraph("plain text", "middle", layout_id=2, render_order=50)
    page = SimpleNamespace(pdf_paragraph=[bottom, top, middle])
    assert _ordered_page_paragraphs(page) == [top, middle, bottom]


def test_tiny_atomic_clips_are_filtered_without_rejecting_real_figures():
    assert _meaningful_atomic_clip(8, 80) is False
    assert _meaningful_atomic_clip(40, 10) is False
    assert _meaningful_atomic_clip(80, 60) is True
    assert _meaningful_figure_clip(20, 200) is False
    assert _meaningful_figure_clip(420, 236) is True


def test_page_entries_interleave_figures_by_layout_and_deduplicate():
    def box(x, y, x2, y2):
        return SimpleNamespace(x=x, y=y, x2=x2, y2=y2)

    title = _FakeParagraph("title", "Title", layout_id=1)
    title.box = box(20, 700, 500, 730)
    body = _FakeParagraph("plain text", "Body", layout_id=3)
    body.box = box(20, 500, 500, 560)
    figure = SimpleNamespace(box=box(80, 580, 500, 690))
    duplicate = SimpleNamespace(box=box(80, 580, 500, 690))
    page = SimpleNamespace(
        page_layout=[SimpleNamespace(id=2, box=box(70, 570, 510, 700))],
        pdf_figure=[figure, duplicate],
    )

    entries = _ordered_page_entries(page, [[body, "text"], [title, "title"]])
    assert entries == [[title, "title"], [figure, "figure"], [body, "text"]]


def test_single_column_geometry_corrects_non_reading_order_layout_ids():
    def box(x, y, x2, y2):
        return SimpleNamespace(x=x, y=y, x2=x2, y2=y2)

    title = _FakeParagraph("title", "Title", layout_id=4)
    title.box = box(35, 767, 315, 797)
    text = _FakeParagraph("plain text", "Body", layout_id=2)
    text.box = box(35, 711, 515, 752)
    figure = SimpleNamespace(box=box(85, 462, 508, 703))
    page = SimpleNamespace(
        mediabox=SimpleNamespace(box=box(0, 0, 595, 842)),
        page_layout=[SimpleNamespace(id=1, box=figure.box)],
        pdf_figure=[figure],
    )
    entries = _ordered_page_entries(page, [[text, "text"], [title, "title"]])
    assert entries == [[title, "title"], [text, "text"], [figure, "figure"]]


def test_parallel_columns_keep_layout_provenance_order():
    def box(x, y, x2, y2):
        return SimpleNamespace(x=x, y=y, x2=x2, y2=y2)

    left = _FakeParagraph("plain text", "Left", layout_id=2)
    left.box = box(30, 500, 270, 700)
    right = _FakeParagraph("plain text", "Right", layout_id=1)
    right.box = box(320, 500, 560, 700)
    page = SimpleNamespace(
        mediabox=SimpleNamespace(box=box(0, 0, 595, 842)),
        page_layout=[],
        pdf_figure=[],
    )
    entries = _ordered_page_entries(page, [[left, "text"], [right, "text"]])
    assert entries == [[right, "text"], [left, "text"]]


def test_same_visual_line_fragments_merge_left_to_right_despite_y_noise():
    def box(x, y, x2, y2):
        return SimpleNamespace(x=x, y=y, x2=x2, y2=y2)

    left = _FakeParagraph("plain text", "Long V", layout_id=9)
    left.box = box(56, 410.0, 98, 424.1)
    right = _FakeParagraph(
        "plain text", "ietnamese expansion must reach the margi", layout_id=8
    )
    right.box = box(98, 410.2, 350, 424.8)
    suffix = _FakeParagraph("plain text", "n.", layout_id=10)
    suffix.box = box(350, 409.8, 430, 424.4)
    page = SimpleNamespace(
        mediabox=SimpleNamespace(box=box(0, 0, 595, 842)),
        page_layout=[],
        pdf_figure=[],
    )
    entries = _ordered_page_entries(
        page, [[right, "text"], [suffix, "text"], [left, "text"]]
    )
    assert len(entries) == 1
    assert entries[0][1] == "text"
    assert (
        entries[0][0].unicode
        == "Long Vietnamese expansion must reach the margin."
    )


def test_table_cells_on_same_visual_row_are_ordered_left_to_right():
    def box(x, y, x2, y2):
        return SimpleNamespace(x=x, y=y, x2=x2, y2=y2)

    quantity = _FakeParagraph("fallback_line", "Quantity", layout_id=4)
    quantity.box = box(64, 561.0, 102, 574.8)
    expression = _FakeParagraph("fallback_line", "Expression", layout_id=3)
    expression.box = box(308, 565.6, 353, 578.0)
    page = SimpleNamespace(
        mediabox=SimpleNamespace(box=box(0, 0, 595, 842)),
        page_layout=[],
        pdf_figure=[],
    )
    entries = _ordered_page_entries(
        page, [[expression, "text"], [quantity, "text"]]
    )
    assert entries == [[quantity, "text"], [expression, "text"]]


def test_filtered_il_page_maps_back_to_original_source_page():
    assert _source_page_index(SimpleNamespace(page_number=18), 0, 28) == 18
    assert _source_page_index(SimpleNamespace(page_number=None), 2, 28) == 2


def test_source_images_are_converted_to_il_coordinates_and_tiny_masks_removed():
    source_page = SimpleNamespace(
        get_image_info=lambda: [
            {"bbox": (80, 100, 500, 340)},
            {"bbox": (10, 10, 20, 20)},
        ]
    )
    il_page = SimpleNamespace(
        mediabox=SimpleNamespace(box=SimpleNamespace(x=0, y=0, x2=595, y2=842))
    )
    figures = _source_image_figures(source_page, il_page)
    assert figures == [pymupdf.Rect(80, 502, 500, 742)]


def test_bracket_only_formula_false_positive_is_rendered_as_text():
    formula = SimpleNamespace(
        pdf_character=[
            SimpleNamespace(char_unicode="["),
            SimpleNamespace(char_unicode="]"),
        ]
    )
    equation = SimpleNamespace(
        pdf_character=[
            SimpleNamespace(char_unicode="E"),
            SimpleNamespace(char_unicode="="),
            SimpleNamespace(char_unicode="m"),
        ]
    )
    assert _formula_requires_image(formula) is False
    complex_equation = SimpleNamespace(
        pdf_character=[
            SimpleNamespace(char_unicode="∫"),
            SimpleNamespace(char_unicode="x"),
        ]
    )
    assert _formula_requires_image(equation) is False
    assert _formula_requires_image(complex_equation) is True


def test_ascii_formula_block_uses_authoritative_paragraph_unicode():
    formula = SimpleNamespace(
        pdf_character=[
            SimpleNamespace(char_unicode="E"),
            SimpleNamespace(char_unicode="="),
            SimpleNamespace(char_unicode="m"),
        ]
    )
    paragraph = SimpleNamespace(
        unicode="Energy E = mc^2 remains inline.",
        pdf_paragraph_composition=[SimpleNamespace(pdf_formula=formula)],
    )

    class Builder:
        def __init__(self):
            self.items = []

        def add_paragraph(self, text, **kwargs):
            self.items.append((text, kwargs))

    builder = Builder()
    docx_items = []
    assert _render_formula_text_block(builder, None, 0, paragraph, 842, 0, docx_items)
    assert builder.items[0][0] == paragraph.unicode
    assert docx_items == [{"kind": "text", "text": paragraph.unicode}]


@pytest.mark.parametrize("label", ["header", "footer", "seal"])
def test_skip_labels_parametrized(label):
    assert _classify_paragraph(_FakeParagraph(label, "text")) == "skip"


def test_flow_skips_unused_babeldoc_stages():
    class Cfg:
        only_parse_generate_pdf = False
        table_model = None
        skip_scanned_detection = False
        auto_extract_glossary = True
        skip_translation = False

    names = {n for n, _ in _flow_progress_stages(Cfg())}
    assert "Save PDF" in names
    assert "Typesetting" in names
    assert not (names & _FLOW_SKIP_STAGES)


def test_fallback_font_uses_env_not_hardcoded(monkeypatch, tmp_path):
    fonts_dir = tmp_path / "Fonts"
    fonts_dir.mkdir()
    font = fonts_dir / "segoeui.ttf"
    font.write_bytes(b"not-a-real-font")
    monkeypatch.setenv("WINDIR", str(tmp_path))
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.delenv("SystemRoot", raising=False)
    found = _fallback_font()
    assert found is not None
    assert found == str(font)
    assert "C:\\Windows\\Fonts" not in found
    assert "C:/Windows/Fonts" not in found
