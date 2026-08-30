from pathlib import Path

from vipdftranslate.render.docx_exporter import write_flow_docx


def test_write_flow_docx_creates_paragraphs(tmp_path: Path):
    dest = tmp_path / "out.vi.docx"
    write_flow_docx(
        dest,
        [
            {"kind": "title", "text": "Hướng dẫn sử dụng"},
            {"kind": "text", "text": "1. Bật máy tính và nhấn nút nguồn."},
            {"kind": "text", "text": "Khi màn hình sáng lên, vào giao diện thiết lập."},
            {"kind": "caption", "text": "Hình 1. Nút nguồn"},
        ],
        source_name="1.Windows OS.pdf",
    )
    assert dest.exists()
    assert dest.stat().st_size > 1000
    from docx import Document

    doc = Document(str(dest))
    texts = [p.text for p in doc.paragraphs if p.text.strip()]
    assert any("Hướng dẫn" in t for t in texts)
    assert any("Bật máy tính" in t for t in texts)
