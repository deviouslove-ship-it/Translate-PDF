from vipdftranslate.textnorm import clean_vi_text
from vipdftranslate.textnorm import split_list_marker


def test_nfc_and_control_chars_become_spaces():
    raw = "Hướng\x03dẫn\x03sử\x03dụng"
    assert clean_vi_text(raw) == "Hướng dẫn sử dụng"


def test_strips_and_collapses():
    assert clean_vi_text("  A \n\n\n  B  ") == "A\n\nB"


def test_empty():
    assert clean_vi_text(None) == ""
    assert clean_vi_text("") == ""


def test_list_marker_number():
    mark, body = split_list_marker("1. Bật máy tính")
    assert mark == "1."
    assert body == "Bật máy tính"


def test_list_marker_bullet():
    mark, body = split_list_marker("- Kết nối nguồn")
    assert mark == "-"
    assert "Kết nối" in body


def test_not_a_list():
    mark, body = split_list_marker("Hướng dẫn sử dụng máy")
    assert mark is None
    assert body.startswith("Hướng")
