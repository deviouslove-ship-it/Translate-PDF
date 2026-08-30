"""PDF fail-closed checks and user-facing error mapping."""

from pathlib import Path

import pytest
from vipdftranslate.guard import MSG_EMPTY
from vipdftranslate.guard import MSG_NOT_PDF
from vipdftranslate.guard import MSG_SCANNED
from vipdftranslate.guard import PdfRejectedError
from vipdftranslate.guard import public_error
from vipdftranslate.guard import validate_pdf_file


def _text_pdf(path: Path, text: str = "Hello contract clause one two.") -> Path:
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text, fontname="helv", fontsize=12)
    doc.save(str(path))
    doc.close()
    return path


class TestValidatePdfFile:
    def test_empty_file(self, tmp_path: Path):
        p = tmp_path / "empty.pdf"
        p.write_bytes(b"")
        with pytest.raises(PdfRejectedError, match="rỗng"):
            validate_pdf_file(p)

    def test_not_pdf(self, tmp_path: Path):
        p = tmp_path / "fake.pdf"
        p.write_bytes(b"not a pdf at all")
        with pytest.raises(PdfRejectedError, match="không phải PDF"):
            validate_pdf_file(p)

    def test_size_limit(self, tmp_path: Path):
        p = _text_pdf(tmp_path / "ok.pdf")
        with pytest.raises(PdfRejectedError, match="quá"):
            validate_pdf_file(p, max_bytes=10)

    def test_text_pdf_accepted(self, tmp_path: Path):
        p = _text_pdf(tmp_path / "ok.pdf")
        info = validate_pdf_file(p)
        assert info.pages == 1
        assert info.chars > 0
        assert info.size > 0

    def test_too_many_pages(self, tmp_path: Path):
        import fitz

        p = tmp_path / "long.pdf"
        doc = fitz.open()
        for _ in range(3):
            page = doc.new_page()
            page.insert_text((72, 72), "Hello contract clause one two.", fontname="helv")
        doc.save(str(p))
        doc.close()
        with pytest.raises(PdfRejectedError, match="trang"):
            validate_pdf_file(p, max_pages=2)

    def test_scanned_blank_rejected(self, tmp_path: Path):
        import fitz

        p = tmp_path / "scan.pdf"
        doc = fitz.open()
        doc.new_page()
        doc.save(str(p))
        doc.close()
        with pytest.raises(PdfRejectedError, match="scan"):
            validate_pdf_file(p)


class TestPublicError:
    def test_pdf_rejected_passthrough(self):
        assert public_error(PdfRejectedError(MSG_EMPTY)) == MSG_EMPTY

    def test_pages_parse_error(self):
        msg = public_error(ValueError("Error parsing pages parameter: abc"))
        assert msg.startswith("Phạm vi trang")
        assert "Dịch thất bại" not in msg

    def test_pages_already_vietnamese(self):
        msg = public_error(
            ValueError("Phạm vi trang không hợp lệ. Dùng dạng 1,2,5-10.")
        )
        assert msg.startswith("Phạm vi trang")
        assert "Dịch thất bại" not in msg

    def test_both_outputs_disabled(self):
        assert "Mono" in public_error(
            ValueError("Cannot disable both dual and mono output modes")
        )

    def test_strips_traceback_line(self):
        msg = public_error(RuntimeError("Traceback (most recent call last):"))
        assert "Traceback" not in msg or "nội bộ" in msg

    def test_language_message_kept(self):
        err = ValueError("Unsupported source language: 'fr'. ViPDFTranslate only supports")
        assert "Unsupported source language" in public_error(err)

    def test_scan_mapped(self):
        assert public_error(RuntimeError("document is scanned")) == MSG_SCANNED

    def test_multiprocessing_bootstrap(self):
        msg = public_error(
            RuntimeError("An attempt has been made to start a new process before the current process has finished its bootstrapping phase.")
        )
        assert "tiến trình" in msg.lower() or "multiprocessing" in msg.lower()
        assert "bootstrapping" not in msg.lower()

    def test_google_http_mapped(self):
        msg = public_error(RuntimeError("Google Translate từ chối yêu cầu (HTTP 403)."))
        assert "403" in msg

    def test_rate_limit_mapped(self):
        msg = public_error(RuntimeError("429 Too Many Requests"))
        assert "429" in msg

    def test_not_pdf_constant(self):
        assert "%PDF" in MSG_NOT_PDF
