"""Fail-closed PDF checks and user-facing (Vietnamese) error messages."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

MAX_PAGES = 300

MSG_EMPTY = (
    "File PDF rỗng (0 byte). Hãy chọn đúng file tài liệu rồi thử lại."
)
MSG_NOT_PDF = (
    "File không phải PDF hợp lệ (thiếu header %PDF). "
    "Chỉ hỗ trợ PDF có lớp văn bản, không nhận file đổi đuôi."
)
MSG_ENCRYPTED = (
    "PDF có mật khẩu. ViPDFTranslate v1 không hỗ trợ PDF mã hóa. "
    "Hãy gỡ mật khẩu (in ra PDF mới không khóa) rồi thử lại."
)
MSG_DAMAGED = (
    "Không mở được PDF — file có thể hỏng hoặc không đúng định dạng. "
    "Thử mở bằng trình đọc PDF, xuất lại, rồi dịch."
)
MSG_NO_PAGES = "PDF không có trang nào. Hãy kiểm tra lại file."
MSG_SCANNED = (
    "PDF này không có lớp chữ (scan/ảnh). ViPDFTranslate v1 chỉ dịch PDF "
    "có text layer. Hãy OCR trước (Adobe/ABBYY) rồi tải file đã OCR."
)
MSG_TOO_LARGE = (
    "File vượt giới hạn kích thước. Hãy giảm dung lượng hoặc dịch theo "
    "từng phần với phạm vi trang."
)
MSG_TOO_MANY_PAGES = (
    f"PDF vượt {MAX_PAGES} trang (giới hạn v1). "
    "Hãy tách file hoặc dùng phạm vi trang (ví dụ -p 1-50)."
)


@dataclass(frozen=True)
class PdfInfo:
    pages: int
    chars: int
    size: int


class PdfRejectedError(ValueError):
    """Rejected before translation; `str(self)` is safe to show the user."""


def public_error(exc: BaseException) -> str:
    """Map an internal exception to a short Vietnamese message (no traceback)."""
    if isinstance(exc, PdfRejectedError):
        return str(exc)
    text = str(exc).strip() or exc.__class__.__name__
    low = text.lower()
    if "unsupported source language" in low or "unsupported target language" in low:
        return text
    if "parsing pages" in low or "invalid page" in low or "phạm vi trang" in low:
        return "Phạm vi trang không hợp lệ. Dùng dạng 1,2,5-10 (để trống = toàn bộ)."
    if "chế độ trình bày" in low:
        return text
    if "cannot disable both" in low:
        return "Cần chọn ít nhất một định dạng xuất: Mono, Dual hoặc Word."
    if "xuất word" in low or ("docx" in low and "flow" in low):
        return "Xuất Word (.docx) cần chế độ Flow. Chọn Flow rồi bật định dạng Word."
    if "openai api key" in low:
        return "Thiếu OpenAI API key. Dán key vào form hoặc biến môi trường rồi thử lại."
    if "gemini api key" in low:
        return "Thiếu Gemini API key. Dán key vào form rồi thử lại."
    if "gemini model" in low:
        return "Gemini model không dùng được hoặc không tồn tại. Kiểm tra model và quota."
    if "deepl auth" in low:
        return "Thiếu DeepL Auth Key. Dán key vào form rồi thử lại."
    if "does not support glossary" in low or "không hỗ trợ glossary" in low:
        return (
            "Engine đang chọn không áp dụng glossary. "
            "Chọn OpenAI-compatible / Ollama, hoặc bỏ file glossary."
        )
    if "password" in low or "encrypted" in low or "needs_pass" in low:
        return MSG_ENCRYPTED
    if "scan" in low:
        return MSG_SCANNED
    if "not found" in low and "file" in low:
        return "Không tìm thấy file PDF. Kiểm tra đường dẫn rồi thử lại."
    if "rate limit" in low or "too many requests" in low or "429" in low:
        return "Dịch vụ dịch đang giới hạn tốc độ (HTTP 429). Đợi khoảng 1 phút rồi thử lại."
    if "http 403" in low or "forbidden" in low:
        return "Dịch vụ dịch từ chối truy cập (HTTP 403). Có thể bị chặn IP. Thử mạng khác hoặc đổi sang DeepL/OpenAI."
    if "http 502" in low or "http 503" in low or "http 504" in low:
        return "Dịch vụ dịch tạm thời lỗi (máy chủ Google/API). Thử lại sau ít phút."
    if "google translate" in low:
        first = text.splitlines()[0][:280]
        return first if first else "Google Translate không trả kết quả. Thử lại hoặc đổi dịch vụ."
    if "connection" in low or "timed out" in low or "timeout" in low:
        return "Không kết nối được dịch vụ dịch. Kiểm tra mạng / API rồi thử lại."
    if "bootstrapping phase" in low or "freeze_support" in low:
        return (
            "Không khởi chạy được tiến trình dịch (multiprocessing). "
            "Hãy mở WebUI bằng lệnh vipdftranslate --gui, không chạy file script lẻ."
        )
    # First line only, capped — never dump a traceback.
    first = text.splitlines()[0]
    if "Traceback" in first:
        return "Dịch thất bại do lỗi nội bộ. Thử file khác hoặc xem log máy chủ."
    return f"Dịch thất bại: {first[:280]}"


def validate_pdf_file(
    path: Path, *, max_bytes: int | None = None, max_pages: int = MAX_PAGES
) -> PdfInfo:
    """Reject empty, fake, encrypted, damaged, oversized, or scanned PDFs.

    Returns page/character counts for progress and cost notes.
    Raises PdfRejectedError with a Vietnamese message. Safe to call from CLI and WebUI.
    """
    path = Path(path)
    if not path.exists():
        raise PdfRejectedError(f"Không tìm thấy file: {path.name}")
    size = path.stat().st_size
    if size <= 0:
        raise PdfRejectedError(MSG_EMPTY)
    if max_bytes is not None and size > max_bytes:
        mb = max(1, max_bytes // (1024 * 1024))
        raise PdfRejectedError(f"File quá {mb}MB: {path.name}. {MSG_TOO_LARGE}")
    if path.suffix.lower() != ".pdf":
        raise PdfRejectedError(f"Chỉ hỗ trợ file PDF: {path.name}")
    head = b""
    with path.open("rb") as fh:
        head = fh.read(8)
    if not head.startswith(b"%PDF"):
        raise PdfRejectedError(MSG_NOT_PDF)

    try:
        import fitz
    except ImportError as e:
        raise PdfRejectedError(MSG_DAMAGED) from e

    try:
        doc = fitz.open(str(path))
    except Exception as e:
        raise PdfRejectedError(MSG_DAMAGED) from e

    try:
        if getattr(doc, "is_encrypted", False) or getattr(doc, "needs_pass", False):
            authenticated = False
            try:
                authenticated = bool(doc.authenticate(""))
            except Exception:
                authenticated = False
            if not authenticated:
                raise PdfRejectedError(MSG_ENCRYPTED)
        if doc.page_count <= 0:
            raise PdfRejectedError(MSG_NO_PAGES)
        if max_pages is not None and doc.page_count > max_pages:
            raise PdfRejectedError(
                f"{path.name}: {doc.page_count} trang. {MSG_TOO_MANY_PAGES}"
            )
        sample_idx = list(range(min(doc.page_count, 8)))
        if doc.page_count > 8:
            sample_idx.append(doc.page_count - 1)
        sample_len = 0
        for i in sample_idx:
            try:
                sample_len += len(doc[i].get_text("text").strip())
            except Exception:
                continue
        if sample_len < 20:
            raise PdfRejectedError(MSG_SCANNED)
        sample_n = max(len(sample_idx), 1)
        if doc.page_count <= 40:
            chars = 0
            for i in range(doc.page_count):
                try:
                    chars += len(doc[i].get_text("text") or "")
                except Exception:
                    continue
        else:
            chars = int(sample_len * doc.page_count / sample_n)
        return PdfInfo(pages=doc.page_count, chars=chars, size=size)
    finally:
        try:
            doc.close()
        except Exception:
            pass
