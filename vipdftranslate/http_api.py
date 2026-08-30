"""FastAPI-based WebUI for ViPDFTranslate.

Replaces the former Gradio UI (gui.py) with a lightweight custom frontend
served from vipdftranslate/web/ and a JSON/SSE API. A single translation
job = one or more uploaded PDFs processed sequentially in a background
asyncio task; progress is streamed to the browser via SSE; results can be
cancelled or downloaded as zip archives.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import FastAPI
from fastapi import File
from fastapi import Form
from fastapi import HTTPException
from fastapi import Request
from fastapi import UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse
from fastapi.responses import JSONResponse
from fastapi.responses import Response
from pydantic import BaseModel
from pydantic import Field
from sse_starlette.sse import EventSourceResponse

from vipdftranslate.config.model import BasicSettings
from vipdftranslate.config.model import PDFSettings
from vipdftranslate.config.model import SettingsModel
from vipdftranslate.config.model import TranslationSettings
from vipdftranslate.config.model import normalize_source_lang
from vipdftranslate.config.translate_engine_model import BingSettings
from vipdftranslate.config.translate_engine_model import DeepLSettings
from vipdftranslate.config.translate_engine_model import GeminiSettings
from vipdftranslate.config.translate_engine_model import GoogleSettings
from vipdftranslate.config.translate_engine_model import OllamaSettings
from vipdftranslate.config.translate_engine_model import OpenAISettings
from vipdftranslate.config.translate_engine_model import TranslateEngineSettingError
from vipdftranslate.guard import MAX_PAGES
from vipdftranslate.guard import PdfRejectedError
from vipdftranslate.guard import public_error
from vipdftranslate.guard import validate_pdf_file
from vipdftranslate.high_level import do_translate_async_stream
from vipdftranslate.translator.translator_impl.gemini import extract_gemini_text
from vipdftranslate.translator.translator_impl.google import extract_google_translation

logger = logging.getLogger(__name__)

WEB_DIR = Path(__file__).resolve().parent / "web"

MAX_UPLOAD_MB = 50
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
MAX_GLOSSARY_BYTES = 1 * 1024 * 1024
MAX_FILES_PER_JOB = 10
MAX_CONCURRENT_JOBS = 2
MAX_JOBS_KEPT = 20
JOB_TTL_SEC = 3600
ALLOWED_EXTENSIONS = {".pdf"}


class NativePickerError(RuntimeError):
    """A native picker failure that is distinct from a user cancellation."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _jobs_root() -> Path:
    """Job scratch dir: VIPDF_JOBS_DIR, else ./ .vipdftranslate-jobs (never a hardcoded user path)."""
    override = os.environ.get("VIPDF_JOBS_DIR")
    if override:
        return Path(override)
    return Path.cwd() / ".vipdftranslate-jobs"


def _glossary_term_count(path: Path | None) -> int:
    if path is None or not path.exists():
        return 0
    import csv

    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        text = path.read_text(encoding="utf-8", errors="replace")
    rows = list(csv.reader(text.splitlines()))
    if not rows:
        return 0
    start = 1 if rows and rows[0] and "source" in rows[0][0].lower() else 0
    return sum(
        1 for row in rows[start:] if len(row) >= 2 and row[0].strip() and row[1].strip()
    )


ENGINES: dict[str, type] = {
    "google": GoogleSettings,
    "bing": BingSettings,
    "deepl": DeepLSettings,
    "gemini": GeminiSettings,
    "openai": OpenAISettings,
    "ollama": OllamaSettings,
}

ENGINE_META: list[dict[str, Any]] = [
    {
        "key": "google",
        "name": "Google Translate web",
        "description": "Dịch qua Google Translate web, không có model selector",
        "needs_key": False,
        "glossary": False,
        "testable": True,
        "model_selector": False,
    },
    {
        "key": "bing",
        "name": "Bing",
        "description": "Miễn phí, không cần API key",
        "needs_key": False,
        "glossary": False,
        "testable": True,
    },
    {
        "key": "deepl",
        "name": "DeepL",
        "description": "Chất lượng câu gần bản giao khách hơn Google, cần API key",
        "needs_key": True,
        "glossary": False,
        "testable": True,
        "fields": [
            {"key": "deepl_auth_key", "label": "DeepL Auth Key", "secret": True}
        ],
    },
    {
        "key": "gemini",
        "name": "Gemini API",
        "description": "Google Gemini API; cần API key và model đã chọn",
        "needs_key": True,
        "glossary": True,
        "testable": True,
        "model_selector": True,
        "model_listing": True,
        "fields": [
            {"key": "gemini_api_key", "label": "Gemini API Key", "secret": True},
            {
                "key": "gemini_model",
                "label": "Model",
                "secret": False,
                "placeholder": "Nhập model ID hoặc bấm Làm mới",
            },
        ],
    },
    {
        "key": "openai",
        "name": "OpenAI-compatible",
        "description": "GPT / bất kỳ endpoint OpenAI-compatible",
        "needs_key": True,
        "glossary": True,
        "testable": True,
        "fields": [
            {"key": "openai_api_key", "label": "API Key", "secret": True},
            {
                "key": "openai_model",
                "label": "Model",
                "secret": False,
                "placeholder": "gpt-4o-mini",
            },
            {
                "key": "openai_base_url",
                "label": "Base URL (tuỳ chọn)",
                "secret": False,
                "placeholder": "https://api.openai.com/v1",
            },
        ],
    },
    {
        "key": "ollama",
        "name": "Ollama (local)",
        "description": "Chạy local, không cần API key",
        "needs_key": False,
        "glossary": True,
        "testable": True,
        "fields": [
            {
                "key": "ollama_host",
                "label": "Host",
                "secret": False,
                "placeholder": "http://localhost:11434",
            },
            {
                "key": "ollama_model",
                "label": "Model",
                "secret": False,
                "placeholder": "gemma2",
            },
            {
                "key": "ollama_path",
                "label": "PATH Ollama",
                "kind": "path",
                "secret": False,
                "placeholder": "Bấm để chọn ollama.exe hoặc thư mục cài đặt",
            },
        ],
    },
]

ENGINE_SUPPORTS_GLOSSARY: dict[str, bool] = {
    meta["key"]: meta.get("glossary", False) for meta in ENGINE_META
}


def _json_safe(obj: Any) -> Any:
    """Best-effort conversion so SSE json.dumps never raises."""
    if obj is None or isinstance(obj, (str, bool)):
        return obj
    if isinstance(obj, int):
        return int(obj)
    if isinstance(obj, float):
        return float(obj)
    item = getattr(obj, "item", None)
    if callable(item) and not isinstance(obj, (bytes, bytearray, memoryview)):
        try:
            return _json_safe(item())
        except Exception:
            pass
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    try:
        json.dumps(obj)
        return obj
    except TypeError:
        return str(obj)


class Job:
    """One translation job: uploaded files + running task + event log."""

    def __init__(self, job_id: str, root: Path):
        self.id = job_id
        self.root = root
        self.uploads_dir = root / "uploads"
        self.output_dir = root / "output"
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.files: list[Path] = []
        self.file_infos: dict[str, Any] = {}
        self.results: dict[str, dict[str, Path]] = {}
        self.events: list[tuple[str, Any]] = []
        self._cv = asyncio.Condition()
        self.task: asyncio.Task | None = None
        self.done = False
        self.error: str | None = None
        self.cancelled = False
        self.progress = 0
        self.progress_detail: dict[str, Any] | None = None
        self.current_file: str | None = None
        self.applied_terms = 0
        self.created = time.time()
        self.last_event_at = self.created
        self.service: str | None = None

    async def emit(self, kind: str, payload: Any) -> None:
        safe = _json_safe(payload)
        self.last_event_at = time.time()
        if kind == "event" and isinstance(safe, dict):
            progress = safe.get("overall_progress")
            if isinstance(progress, (int, float)):
                self.progress = int(progress)
            if safe.get("type") in (
                "progress_start",
                "progress_update",
                "progress_end",
                "stage_summary",
            ):
                self.progress_detail = safe
        elif kind == "file_start" and isinstance(safe, dict):
            self.current_file = safe.get("name")
        async with self._cv:
            self.events.append((kind, safe))
            if kind == "done":
                self.done = True
                if isinstance(safe, dict):
                    if safe.get("error"):
                        self.error = str(safe["error"])
                    if safe.get("cancelled"):
                        self.cancelled = True
            self._cv.notify_all()

    def collect_results(self) -> None:
        """Fallback: map output *.vi.mono.pdf / *.vi.dual.pdf files to sources.

        Primary result capture happens in run_job() from the finish event's
        translate_result; this is only a safety net when that fails.
        BabelDOC may emit `{stem}.vi.mono.pdf` or `{stem}.no_watermark.vi.mono.pdf`.
        """
        for src in self.files:
            if src.name in self.results and self.results[src.name]:
                continue
            entry: dict[str, Path] = {}
            stem = src.stem
            for path in list(self.output_dir.glob("*.pdf")) + list(
                self.output_dir.glob("*.docx")
            ):
                if not path.name.startswith(stem):
                    continue
                low = path.name.lower()
                if ".vi.mono.pdf" in low:
                    entry["mono"] = path
                elif ".vi.dual.pdf" in low:
                    entry["dual"] = path
                elif low.endswith(".docx"):
                    entry["docx"] = path
            if entry:
                self.results[src.name] = entry


def _finish_event_safe(event: dict) -> dict:
    """Replace the non-JSON-serializable translate_result with plain fields."""
    res = event.get("translate_result")
    if res is None:
        return event

    def _p(path) -> str | None:
        return str(path) if path else None

    safe = {
        "mono_pdf_path": _p(getattr(res, "mono_pdf_path", None)),
        "dual_pdf_path": _p(getattr(res, "dual_pdf_path", None)),
        "no_watermark_mono_pdf_path": _p(
            getattr(res, "no_watermark_mono_pdf_path", None)
        ),
        "no_watermark_dual_pdf_path": _p(
            getattr(res, "no_watermark_dual_pdf_path", None)
        ),
        "auto_extracted_glossary_path": _p(
            getattr(res, "auto_extracted_glossary_path", None)
        ),
        "docx_path": _p(getattr(res, "docx_path", None)),
        "total_seconds": getattr(res, "total_seconds", None),
        "peak_memory_usage": getattr(res, "peak_memory_usage", None),
        "total_valid_character_count": getattr(
            res, "total_valid_character_count", None
        ),
        "total_valid_text_token_count": getattr(
            res, "total_valid_text_token_count", None
        ),
    }
    out = dict(event)
    out["translate_result"] = safe
    return out


def _results_safe(results: dict[str, dict[str, Path]]) -> dict[str, dict[str, str]]:
    """Convert Path values to strings for JSON-serializable done events."""
    return {
        name: {variant: str(path) for variant, path in entry.items()}
        for name, entry in results.items()
    }


def _unique_dest(directory: Path, name: str) -> Path:
    dest = directory / name
    if not dest.exists():
        return dest
    stem, suffix = dest.stem, dest.suffix
    i = 2
    while True:
        cand = directory / f"{stem}_{i}{suffix}"
        if not cand.exists():
            return cand
        i += 1


def suggested_save_name(src_name: str, variant: str) -> str:
    stem = Path(src_name).stem.strip() or "translated"
    if variant == "mono":
        return f"{stem}.vi.pdf"
    if variant == "dual":
        return f"{stem}.vi.dual.pdf"
    if variant == "docx":
        return f"{stem}.vi.docx"
    raise ValueError(f"Unknown variant: {variant}")


def _safe_filename(name: str) -> str:
    raw = str(name or "").strip()
    if not raw or raw in {".", ".."} or "/" in raw or "\\" in raw:
        raise ValueError("Tên file không hợp lệ")
    if raw.rstrip(" .") != raw:
        raise ValueError("Tên file không được kết thúc bằng dấu chấm hoặc khoảng trắng")
    base = Path(raw).name
    if base != raw:
        raise ValueError("Tên file không hợp lệ")
    if any(c in '<>:"|?*' or ord(c) < 32 for c in base):
        raise ValueError("Tên file chứa ký tự không hợp lệ")
    reserved = {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
    if base.split(".", 1)[0].upper() in reserved:
        raise ValueError("Tên file dành riêng cho hệ thống Windows")
    return base


def save_job_files(
    job: Job,
    dest_dir: Path,
    names: dict[str, dict[str, str]] | None = None,
    overwrite: bool = False,
) -> list[dict[str, str]]:
    """Copy finished job outputs into dest_dir with user-chosen names."""
    dest_dir = Path(dest_dir).expanduser()
    try:
        dest_dir = dest_dir.resolve()
    except OSError as exc:
        raise ValueError(f"Không đọc được thư mục lưu: {exc}") from exc
    if not dest_dir.is_dir():
        raise ValueError("Thư mục lưu không tồn tại")
    if not job.done or not job.results:
        raise ValueError("Job chưa hoàn tất")

    selected_names = names
    names = names or {}
    saved: list[dict[str, str]] = []
    for src_name, variants in job.results.items():
        if selected_names is not None and src_name not in names:
            continue
        per = names.get(src_name) or {}
        for variant, src_path in variants.items():
            if variant not in ("mono", "dual", "docx"):
                continue
            if selected_names is not None and variant not in per:
                continue
            path = Path(src_path)
            if not path.is_file():
                continue
            raw = per.get(variant) or suggested_save_name(src_name, variant)
            try:
                dest_name = _safe_filename(raw)
            except ValueError as exc:
                raise ValueError(f"{src_name} ({variant}): {exc}") from exc
            expected_suffix = ".docx" if variant == "docx" else ".pdf"
            if Path(dest_name).suffix.lower() != expected_suffix:
                raise ValueError(
                    f"{src_name} ({variant}): tên file phải có đuôi {expected_suffix}"
                )
            dest = dest_dir / dest_name
            action = "saved"
            if dest.exists():
                if overwrite:
                    action = "overwritten"
                else:
                    dest = _unique_dest(dest_dir, dest_name)
                    action = "renamed"
            try:
                shutil.copy2(path, dest)
            except OSError as exc:
                raise ValueError(
                    f"Không ghi được {dest.name} vào thư mục đã chọn: {exc}"
                ) from exc
            saved.append(
                {
                    "src": src_name,
                    "variant": variant,
                    "name": dest.name,
                    "path": str(dest),
                    "action": action,
                }
            )
    if not saved:
        raise ValueError("Không có file để lưu")
    return saved


def native_open_path(path: str) -> bool:
    """Open a file or folder in the OS file manager. Returns False if missing."""
    target = Path(path).expanduser()
    try:
        target = target.resolve()
    except OSError:
        return False
    if not target.exists():
        return False
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return True
    try:
        if sys.platform == "win32":
            if target.is_file():
                subprocess.Popen(["explorer", "/select,", str(target)])
            else:
                subprocess.Popen(["explorer", str(target)])
            return True
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
            return True
        subprocess.Popen(["xdg-open", str(target)])
        return True
    except OSError:
        return False


async def _save_upload(upload: UploadFile, dest: Path, max_bytes: int) -> int:
    size = 0
    try:
        with dest.open("wb") as out:
            while True:
                chunk = await upload.read(64 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise HTTPException(
                        status_code=400,
                        detail=f"File quá {max_bytes // (1024 * 1024)}MB: {dest.name}",
                    )
                out.write(chunk)
    except HTTPException:
        dest.unlink(missing_ok=True)
        raise
    if size == 0:
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=f"File rỗng: {dest.name}")
    return size


def build_settings(
    job: Job,
    lang_in: str,
    service: str,
    engine_fields: dict[str, str],
    glossary_path: Path | None,
    pages: str | None,
    no_mono: bool,
    no_dual: bool,
    layout_mode: str = "strict",
    export_docx: bool = False,
    preserve_graphics: bool = True,
    preserve_table_lines: bool = True,
    formula_hints: bool = False,
    primary_font_family: str = "",
) -> SettingsModel:
    """Construct a validated SettingsModel from WebUI form values."""
    service = (service or "").strip().lower()
    if service not in ENGINES:
        raise ValueError(
            f"Engine không hỗ trợ: {service}. "
            f"Chọn một trong: {', '.join(sorted(ENGINES))}."
        )
    engine_cls = ENGINES[service]
    known = set(engine_cls.model_fields)
    engine = engine_cls(**{k: v for k, v in engine_fields.items() if v and k in known})

    if layout_mode not in ("strict", "flow"):
        raise ValueError(
            f"Chế độ trình bày không hợp lệ: {layout_mode!r}. "
            "Chỉ nhận 'strict' hoặc 'flow'."
        )

    translation = TranslationSettings(
        lang_in=normalize_source_lang(lang_in),
        lang_out="vi",
        glossaries=str(glossary_path) if glossary_path else None,
        output=str(job.output_dir),
        layout_mode=layout_mode,
        primary_font_family=(primary_font_family or "").strip().lower() or None,
    )
    pdf = PDFSettings(
        pages=pages or None,
        no_mono=no_mono,
        no_dual=no_dual,
        export_docx=export_docx,
        add_formula_placehold_hint=formula_hints,
        enable_graphic_element_process=preserve_graphics,
        remove_non_formula_lines=not preserve_table_lines,
        no_remove_non_formula_lines=preserve_table_lines,
    )
    settings = SettingsModel(
        basic=BasicSettings(),
        translation=translation,
        pdf=pdf,
        translate_engine_settings=engine,
    )
    settings.validate_settings()
    try:
        settings.parse_pages()
    except ValueError as e:
        raise ValueError(
            "Phạm vi trang không hợp lệ. Dùng dạng 1,2,5-10 (để trống = toàn bộ)."
        ) from e
    return settings


class TestConnectionIn(BaseModel):
    service: str
    fields: dict[str, str] = Field(default_factory=dict)


class ListModelsIn(BaseModel):
    service: str
    fields: dict[str, str] = Field(default_factory=dict)
    page_token: str = ""
    page_size: int = 100


class PickPathIn(BaseModel):
    kind: str = "file"
    title: str = ""


class SaveJobIn(BaseModel):
    dest_dir: str
    names: dict[str, dict[str, str]] | None = None
    overwrite: bool = False


class OpenPathIn(BaseModel):
    path: str


def _http_url(raw: str, default: str) -> str:
    url = (raw or default).strip()
    if not url:
        url = default
    if not url.startswith(("http://", "https://")):
        url = "http://" + url
    return url.rstrip("/")


def _find_ollama_exe(folder: Path) -> Path | None:
    names = ("ollama.exe", "ollama")
    for name in names:
        cand = folder / name
        if cand.is_file():
            return cand
    for sub in ("bin", "app"):
        for name in names:
            cand = folder / sub / name
            if cand.is_file():
                return cand
    return None


def _inspect_ollama_path(path: str) -> tuple[list[str], str | None]:
    """Return (notes, error). error is set when the path is given but missing."""
    notes: list[str] = []
    raw = (path or "").strip()
    if not raw:
        return notes, None
    p = Path(raw)
    if not p.exists():
        return notes, f"PATH không tồn tại: {raw}"
    if p.is_dir():
        exe = _find_ollama_exe(p)
        if exe:
            notes.append(f"Tìm thấy {exe.name} trong thư mục đã chọn")
        else:
            notes.append(
                "Thư mục không chứa ollama.exe — vẫn có thể dùng host nếu Ollama đang chạy"
            )
        return notes, None
    suffix = p.suffix.lower()
    if suffix == ".gguf":
        notes.append(
            "File GGUF không dùng trực tiếp. Chọn ollama.exe, hoặc pull model rồi điền tên model."
        )
        return notes, None
    notes.append(f"Đã chọn {p.name}")
    return notes, None


def probe_service(service: str, fields: dict[str, str] | None = None) -> dict[str, Any]:
    """Ping a translation backend. Always returns {ok, message|error, ...}."""
    service = (service or "").strip().lower()
    fields = fields or {}
    if service == "ollama":
        return probe_ollama(
            fields.get("ollama_host", ""),
            fields.get("ollama_model", ""),
            fields.get("ollama_path", ""),
        )
    if service == "openai":
        return probe_openai(
            fields.get("openai_base_url", ""),
            fields.get("openai_api_key", ""),
            fields.get("openai_model", ""),
        )
    if service == "deepl":
        return probe_deepl(fields.get("deepl_auth_key", ""))
    if service == "gemini":
        return probe_gemini(
            fields.get("gemini_api_key", ""),
            fields.get("gemini_model", ""),
        )
    if service == "google":
        return probe_google()
    if service == "bing":
        return probe_bing()
    return {"ok": False, "error": f"Không hỗ trợ test kết nối cho '{service}'"}


def probe_ollama(host: str, model: str = "", path: str = "") -> dict[str, Any]:
    notes, path_error = _inspect_ollama_path(path)
    if path_error:
        return {"ok": False, "error": path_error, "notes": notes}
    host_url = _http_url(host, "http://localhost:11434")
    model = (model or "").strip()
    try:
        with httpx.Client(timeout=8.0) as client:
            response = client.get(f"{host_url}/api/tags")
        response.raise_for_status()
        payload = response.json() if response.content else {}
        models = [
            str(m.get("name") or m.get("model") or "").strip()
            for m in (payload.get("models") or [])
            if isinstance(m, dict)
        ]
        models = [m for m in models if m]
        if model and not any(
            m == model or m.startswith(model + ":") or model.startswith(m + ":")
            for m in models
        ):
            return {
                "ok": False,
                "error": (
                    f"Kết nối được {host_url} nhưng không thấy model '{model}'. "
                    "Bấm một model bên dưới hoặc sửa tên."
                ),
                "models": models,
                "host": host_url,
                "notes": notes,
            }
        message = f"Kết nối Ollama OK · {len(models)} model"
        if model:
            message += f" · đang dùng {model}"
        return {
            "ok": True,
            "message": message,
            "models": models,
            "host": host_url,
            "notes": notes,
        }
    except httpx.ConnectError:
        extra = ""
        if (path or "").strip() and Path(path.strip()).exists():
            extra = " PATH đã chọn tồn tại — hãy mở Ollama rồi bấm Test lại."
        return {
            "ok": False,
            "error": f"Không kết nối được {host_url}.{extra}",
            "host": host_url,
            "notes": notes,
        }
    except httpx.HTTPStatusError as exc:
        return {
            "ok": False,
            "error": f"{host_url} trả HTTP {exc.response.status_code}",
            "host": host_url,
            "notes": notes,
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "error": f"Lỗi khi test Ollama: {exc}",
            "host": host_url,
            "notes": notes,
        }


def probe_openai(base_url: str, api_key: str, model: str = "") -> dict[str, Any]:
    if not (api_key or "").strip():
        return {"ok": False, "error": "Chưa nhập API key"}
    base = _http_url(base_url, "https://api.openai.com/v1")
    model = (model or "").strip()
    try:
        with httpx.Client(timeout=12.0) as client:
            response = client.get(
                f"{base}/models",
                headers={"Authorization": f"Bearer {api_key.strip()}"},
            )
        if response.status_code in (401, 403):
            return {"ok": False, "error": "API key không hợp lệ hoặc không đủ quyền"}
        response.raise_for_status()
        payload = response.json() if response.content else {}
        models = [
            str(m.get("id") or "").strip()
            for m in (payload.get("data") or [])
            if isinstance(m, dict)
        ]
        models = [m for m in models if m][:80]
        if model and models and model not in models:
            return {
                "ok": False,
                "error": f"Kết nối được nhưng không thấy model '{model}'.",
                "models": models,
                "base_url": base,
            }
        message = f"Kết nối OpenAI-compatible OK · {len(models)} model"
        if model:
            message += f" · đang dùng {model}"
        return {"ok": True, "message": message, "models": models, "base_url": base}
    except httpx.ConnectError:
        return {"ok": False, "error": f"Không kết nối được {base}"}
    except httpx.HTTPStatusError as exc:
        return {"ok": False, "error": f"{base} trả HTTP {exc.response.status_code}"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"Lỗi khi test OpenAI-compatible: {exc}"}


GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"


def _gemini_model_id(value: str) -> str:
    model = (value or "").strip()
    if model.startswith("models/"):
        model = model[len("models/") :]
    return model.strip("/")


def _gemini_models_from_payload(payload: Any) -> list[str]:
    """Return only models that advertise the generateContent capability."""
    if not isinstance(payload, dict):
        return []
    result: list[str] = []
    for item in payload.get("models") or []:
        if not isinstance(item, dict):
            continue
        methods = item.get("supportedGenerationMethods") or []
        if isinstance(methods, str):
            methods = [methods]
        if not any(
            str(method).strip().lower() == "generatecontent" for method in methods
        ):
            continue
        model = _gemini_model_id(str(item.get("name") or item.get("displayName") or ""))
        if model and model not in result:
            result.append(model)
    return result


def _gemini_response_detail(response: Any, secret: str = "") -> str:
    def _safe(text: str) -> str:
        return text.replace(secret, "[redacted]") if secret else text

    try:
        payload = response.json()
    except Exception:  # noqa: BLE001
        payload = None
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict) and isinstance(error.get("message"), str):
            return _safe(error["message"].strip())[:240]
    return _safe(str(getattr(response, "reason_phrase", "request failed")))[:240]


def list_gemini_models(
    api_key: str,
    *,
    page_token: str = "",
    page_size: int = 100,
    max_pages: int = 20,
) -> dict[str, Any]:
    """List Gemini models across pages, filtering to ``generateContent``."""
    key = (api_key or "").strip()
    if not key:
        return {"ok": False, "error": "Chưa nhập Gemini API key", "models": []}
    page_size = max(1, min(int(page_size or 100), 1000))
    token = (page_token or "").strip()
    seen_tokens: set[str] = set()
    models: list[str] = []
    try:
        with httpx.Client(timeout=12.0) as client:
            for _ in range(max(1, min(max_pages, 20))):
                params: dict[str, Any] = {"pageSize": page_size}
                if token:
                    params["pageToken"] = token
                response = client.get(
                    f"{GEMINI_API_BASE}/models",
                    params=params,
                    headers={"x-goog-api-key": key},
                )
                status = int(getattr(response, "status_code", 0) or 0)
                if status in (401, 403):
                    return {
                        "ok": False,
                        "error": f"Gemini API key không hợp lệ hoặc không có quyền (HTTP {status})",
                        "models": [],
                        "status_code": status,
                    }
                if status == 429:
                    return {
                        "ok": False,
                        "error": "Gemini model listing bị giới hạn tần suất/quota (HTTP 429)",
                        "models": models,
                        "status_code": status,
                    }
                if status >= 400:
                    return {
                        "ok": False,
                        "error": f"Gemini model listing trả HTTP {status}: {_gemini_response_detail(response, key)}",
                        "models": models,
                        "status_code": status,
                    }
                try:
                    payload = response.json()
                except Exception:  # noqa: BLE001
                    return {
                        "ok": False,
                        "error": "Gemini model listing trả JSON không hợp lệ",
                        "models": models,
                        "status_code": status,
                    }
                if not isinstance(payload, dict):
                    return {
                        "ok": False,
                        "error": "Gemini model listing trả JSON không hợp lệ",
                        "models": models,
                        "status_code": status,
                    }
                for model in _gemini_models_from_payload(payload):
                    if model not in models:
                        models.append(model)
                next_token = str(payload.get("nextPageToken") or "").strip()
                if not next_token or next_token in seen_tokens:
                    return {"ok": True, "models": models, "has_more": False}
                seen_tokens.add(next_token)
                token = next_token
    except httpx.TimeoutException:
        return {"ok": False, "error": "Gemini model listing timeout", "models": models}
    except httpx.RequestError:
        return {
            "ok": False,
            "error": "Không kết nối được Gemini để lấy model",
            "models": models,
        }
    return {
        "ok": True,
        "models": models,
        "has_more": bool(token),
        "next_page_token": token or None,
    }


def _post_gemini_probe(
    client: httpx.Client,
    url: str,
    api_key: str,
    payload: dict[str, Any],
) -> Any:
    """Issue a bounded probe retry for transient API/network failures."""
    last_response = None
    for attempt in range(3):
        try:
            response = client.post(
                url,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json=payload,
            )
        except httpx.RequestError:
            if attempt >= 2:
                raise
            time.sleep(min(0.2 * (2**attempt), 0.8))
            continue
        last_response = response
        status = int(getattr(response, "status_code", 0) or 0)
        if status not in (408, 429) and status < 500:
            return response
        if attempt < 2:
            time.sleep(min(0.2 * (2**attempt), 0.8))
    return last_response


def probe_gemini(api_key: str, model: str = "") -> dict[str, Any]:
    """Perform a small explicit ``generateContent`` probe for one model."""
    key = (api_key or "").strip()
    selected = _gemini_model_id(model)
    if not key:
        return {"ok": False, "error": "Chưa nhập Gemini API key"}
    if not selected:
        return {"ok": False, "error": "Chưa chọn Gemini model"}
    url = f"{GEMINI_API_BASE}/models/{quote(selected, safe='.-_')}:generateContent"
    payload = {
        "contents": [{"role": "user", "parts": [{"text": "Reply with exactly OK."}]}],
        "generationConfig": {"temperature": 0, "maxOutputTokens": 4},
    }
    try:
        with httpx.Client(timeout=15.0) as client:
            response = _post_gemini_probe(client, url, key, payload)
        status = int(getattr(response, "status_code", 0) or 0)
        if status in (401, 403):
            return {
                "ok": False,
                "error": f"Gemini API key không hợp lệ hoặc không có quyền (HTTP {status})",
                "model": selected,
                "status_code": status,
            }
        if status == 404:
            return {
                "ok": False,
                "error": f"Gemini model '{selected}' không tồn tại hoặc không dùng được (HTTP 404)",
                "model": selected,
                "status_code": status,
            }
        if status == 429:
            return {
                "ok": False,
                "error": "Gemini bị giới hạn tần suất hoặc hết quota (HTTP 429)",
                "model": selected,
                "status_code": status,
            }
        if status == 408 or status >= 500:
            return {
                "ok": False,
                "error": f"Gemini probe tạm thời chưa sẵn sàng (HTTP {status})",
                "model": selected,
                "status_code": status,
            }
        if status >= 400:
            return {
                "ok": False,
                "error": f"Gemini probe trả HTTP {status}: {_gemini_response_detail(response, key)}",
                "model": selected,
                "status_code": status,
            }
        try:
            text = extract_gemini_text(response.json())
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "error": f"Gemini probe không trả nội dung text: {exc}",
                "model": selected,
                "status_code": status,
            }
        if not text:
            return {
                "ok": False,
                "error": "Gemini probe không trả nội dung text",
                "model": selected,
                "status_code": status,
            }
        return {
            "ok": True,
            "message": f"Gemini API OK · đang dùng {selected}",
            "model": selected,
        }
    except httpx.TimeoutException:
        return {"ok": False, "error": "Gemini probe timeout", "model": selected}
    except httpx.RequestError:
        return {"ok": False, "error": "Không kết nối được Gemini", "model": selected}


def probe_deepl(auth_key: str) -> dict[str, Any]:
    if not (auth_key or "").strip():
        return {"ok": False, "error": "Chưa nhập DeepL Auth Key"}
    headers = {"Authorization": f"DeepL-Auth-Key {auth_key.strip()}"}
    last_error = "Không kết nối được DeepL"
    for url in (
        "https://api-free.deepl.com/v2/usage",
        "https://api.deepl.com/v2/usage",
    ):
        try:
            with httpx.Client(timeout=10.0) as client:
                response = client.get(url, headers=headers)
            if response.status_code == 200:
                return {"ok": True, "message": "Kết nối DeepL OK"}
            if response.status_code in (401, 403):
                last_error = "Auth key không hợp lệ"
                continue
            last_error = f"DeepL trả HTTP {response.status_code}"
        except httpx.ConnectError:
            last_error = f"Không kết nối được {url}"
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc)
    return {"ok": False, "error": last_error}


def probe_google() -> dict[str, Any]:
    try:
        with httpx.Client(timeout=8.0, follow_redirects=True) as client:
            response = client.get(
                "https://translate.google.com/m",
                params={"tl": "vi", "sl": "en", "q": "hi"},
            )
        if response.status_code == 200:
            if extract_google_translation(response.text) is None:
                return {
                    "ok": False,
                    "error": "Google Translate trả HTTP 200 nhưng không parse được kết quả",
                }
            return {"ok": True, "message": "Kết nối Google Translate web OK"}
        return {
            "ok": False,
            "error": f"Google Translate trả HTTP {response.status_code}",
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"Không kết nối được Google Translate: {exc}"}


def probe_bing() -> dict[str, Any]:
    try:
        with httpx.Client(timeout=8.0, follow_redirects=True) as client:
            response = client.get("https://www.bing.com/translator")
        if response.status_code == 200:
            return {"ok": True, "message": "Kết nối Bing Translator OK"}
        return {
            "ok": False,
            "error": f"Bing Translator trả HTTP {response.status_code}",
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"Không kết nối được Bing Translator: {exc}"}


def native_pick_path(kind: str = "file", title: str = "") -> str | None:
    """Open a native dialog; return None only when the user cancels it."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None
    kind = "folder" if kind == "folder" else "file"
    title = title or ("Chọn thư mục" if kind == "folder" else "Chọn file")
    if sys.platform == "win32":
        return _pick_path_windows(kind, title)
    return _pick_path_tk(kind, title)


def _pick_path_windows(kind: str, title: str) -> str | None:
    safe_title = title.replace("'", "''")
    common = (
        "$ErrorActionPreference = 'Stop'; "
        "[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false); "
        "Add-Type -AssemblyName System.Windows.Forms; "
    )
    if kind == "folder":
        dialog = (
            "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
            f"$d.Description = '{safe_title}'; "
            "$d.ShowNewFolderButton = $true; "
        )
        selected_path = "$d.SelectedPath"
    else:
        dialog = (
            "$d = New-Object System.Windows.Forms.OpenFileDialog; "
            f"$d.Title = '{safe_title}'; "
            "$d.Filter = 'Ollama (ollama.exe)|ollama.exe|Executable (*.exe)|*.exe|"
            "GGUF (*.gguf)|*.gguf|All files (*.*)|*.*'; "
            "$d.CheckFileExists = $true; $d.Multiselect = $false; "
        )
        selected_path = "$d.FileName"
    script = (
        common
        + dialog
        + (
            "$f = New-Object System.Windows.Forms.Form; "
            "$f.TopMost = $true; $f.ShowInTaskbar = $false; "
            "$f.WindowState = 'Minimized'; $f.Show(); $f.Activate(); $f.BringToFront(); "
            "try { $r = $d.ShowDialog($f); "
            f"if ($r -eq [System.Windows.Forms.DialogResult]::OK) {{ $picked = {selected_path} }} "
            "} finally { $f.Dispose(); $d.Dispose() }; "
            "if ($r -eq [System.Windows.Forms.DialogResult]::OK) { "
            "@{ status = 'selected'; path = $picked } | ConvertTo-Json -Compress "
            "} else { @{ status = 'cancelled' } | ConvertTo-Json -Compress }"
        )
    )
    creationflags = 0
    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        creationflags = subprocess.CREATE_NO_WINDOW
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        raise NativePickerError(
            "unavailable", "PowerShell không khả dụng để mở hộp thoại chọn đường dẫn"
        )
    picker_env = os.environ.copy()
    # Portable launchers redirect USERPROFILE into .\data so BabelDOC can use
    # bundled offline assets.  Windows shell dialogs still need the real user
    # profile to resolve Desktop/This PC; restore it for this child only.
    original_profile = picker_env.get("VIPDF_OLD_PROFILE", "").strip()
    if original_profile:
        picker_env["USERPROFILE"] = original_profile
    try:
        proc = subprocess.run(
            [powershell, "-NoProfile", "-STA", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
            creationflags=creationflags,
            env=picker_env,
        )
    except subprocess.TimeoutExpired as exc:
        raise NativePickerError(
            "timeout", "Hộp thoại chọn đường dẫn đã hết thời gian chờ"
        ) from exc
    except OSError as exc:
        raise NativePickerError(
            "unavailable", "PowerShell không khả dụng để mở hộp thoại chọn đường dẫn"
        ) from exc
    if proc.returncode != 0:
        stderr = (proc.stderr or "").strip()
        logger.warning("Native picker failed (%s): %s", proc.returncode, stderr)
        raise NativePickerError(
            "picker_failed", "PowerShell không mở được hộp thoại chọn đường dẫn"
        )
    lines = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
    if not lines:
        raise NativePickerError(
            "invalid_response", "Hộp thoại chọn đường dẫn không trả về kết quả hợp lệ"
        )
    try:
        result = json.loads(lines[-1])
    except (TypeError, json.JSONDecodeError) as exc:
        raise NativePickerError(
            "invalid_response", "Hộp thoại chọn đường dẫn trả về dữ liệu không hợp lệ"
        ) from exc
    if result.get("status") == "cancelled":
        return None
    path = str(result.get("path") or "").strip()
    if result.get("status") != "selected" or not path:
        raise NativePickerError(
            "invalid_response", "Hộp thoại chọn đường dẫn không trả về đường dẫn"
        )
    return path


def _pick_path_tk(kind: str, title: str) -> str | None:
    try:
        import tkinter as tk
        from tkinter import filedialog
    except Exception as exc:  # noqa: BLE001
        raise NativePickerError(
            "unsupported", "Máy này không có trình chọn đường dẫn được hỗ trợ"
        ) from exc
    try:
        root = tk.Tk()
    except Exception as exc:  # noqa: BLE001
        raise NativePickerError(
            "picker_failed", "Không khởi tạo được hộp thoại chọn đường dẫn"
        ) from exc
    root.withdraw()
    try:
        root.attributes("-topmost", True)
    except tk.TclError:
        pass
    root.update()
    try:
        if kind == "folder":
            picked = filedialog.askdirectory(parent=root, title=title)
        else:
            picked = filedialog.askopenfilename(
                parent=root,
                title=title,
                filetypes=[
                    ("Ollama", "ollama.exe"),
                    ("Executable", "*.exe"),
                    ("GGUF model", "*.gguf"),
                    ("All files", "*.*"),
                ],
            )
    finally:
        root.destroy()
    return picked or None


def create_app(
    auth_tokens: set[str] | None = None, welcome_page: str | None = None
) -> FastAPI:
    app = FastAPI(title="ViPDFTranslate", docs_url=None, redoc_url=None)
    jobs: dict[str, Job] = {}
    app.state.jobs = jobs

    def check_auth(request: Request) -> None:
        if not auth_tokens:
            return
        token = request.headers.get("x-auth-token") or request.query_params.get(
            "access_token"
        )
        if token not in auth_tokens:
            raise HTTPException(status_code=401, detail="Unauthorized")

    def _running_count() -> int:
        return sum(1 for j in jobs.values() if j.task and not j.task.done())

    def _cleanup_jobs() -> None:
        now = time.time()
        drop: list[str] = []
        for jid, job in jobs.items():
            age = now - job.created
            finished = job.done or (job.task is not None and job.task.done())
            if finished and age > JOB_TTL_SEC:
                drop.append(jid)
            elif age > JOB_TTL_SEC * 3:
                drop.append(jid)
        if len(jobs) - len(drop) >= MAX_JOBS_KEPT:
            finished_ids = [
                jid
                for jid, job in jobs.items()
                if jid not in drop and (job.done or (job.task and job.task.done()))
            ]
            finished_ids.sort(key=lambda jid: jobs[jid].created)
            drop.extend(
                finished_ids[: max(0, len(jobs) - len(drop) - MAX_JOBS_KEPT + 1)]
            )
        for jid in drop:
            job = jobs.pop(jid, None)
            if job is not None:
                shutil.rmtree(job.root, ignore_errors=True)

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(_request: Request, _exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={
                "detail": "Dữ liệu gửi lên không hợp lệ. Kiểm tra file PDF và các trường bắt buộc."
            },
        )

    @app.exception_handler(Exception)
    async def _unhandled(_request: Request, exc: Exception):
        if isinstance(exc, HTTPException):
            return JSONResponse(
                status_code=exc.status_code, content={"detail": exc.detail}
            )
        logger.exception("Unhandled WebUI error")
        return JSONResponse(
            status_code=500,
            content={"detail": "Lỗi máy chủ nội bộ. Thử lại hoặc xem log."},
        )

    @app.get("/")
    def index():
        if welcome_page and Path(welcome_page).exists():
            return FileResponse(welcome_page)
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/api/meta")
    def meta(request: Request):
        check_auth(request)
        return {
            "version": "0.1.0",
            "langs_in": ["en", "zh"],
            "lang_out": "vi",
            "lang_out_label": "Tiếng Việt",
            "engines": ENGINE_META,
            "default_service": "google",
            "layout_modes": [
                {
                    "key": "strict",
                    "name": "Strict",
                    "description": "Giữ đúng vị trí gốc — cho tài liệu nhiều bảng/cột/hình",
                },
                {
                    "key": "flow",
                    "name": "Flow",
                    "description": "Cỡ chữ đồng nhất, không đè chữ — cho tài liệu chủ yếu là văn bản (hợp đồng, tài liệu kỹ thuật). File có thể dài hơn; số trang tham chiếu trong văn bản có thể sai.",
                },
            ],
            "max_upload_mb": MAX_UPLOAD_MB,
            "max_files": MAX_FILES_PER_JOB,
            "max_pages": MAX_PAGES,
            "native_save": sys.platform == "win32",
        }

    @app.post("/api/models")
    async def list_models(request: Request, body: ListModelsIn):
        check_auth(request)
        service = (body.service or "").strip().lower()
        if service != "gemini":
            raise HTTPException(
                status_code=400,
                detail="Chỉ hỗ trợ lấy model động cho Gemini API",
            )
        return await asyncio.to_thread(
            list_gemini_models,
            body.fields.get("gemini_api_key", ""),
            page_token=body.page_token,
            page_size=body.page_size,
        )

    @app.post("/api/test-connection")
    async def test_connection(request: Request, body: TestConnectionIn):
        check_auth(request)
        service = (body.service or "").strip().lower()
        if service not in ENGINES:
            raise HTTPException(
                status_code=400,
                detail=f"Engine không hỗ trợ: {service}",
            )
        return await asyncio.to_thread(probe_service, service, body.fields or {})

    @app.post("/api/inspect")
    async def inspect(request: Request, files: list[UploadFile] = File(...)):
        check_auth(request)
        import tempfile

        results: list[dict[str, Any]] = []
        real_files = [f for f in files if (f.filename or "").strip()]
        if len(real_files) > MAX_FILES_PER_JOB:
            raise HTTPException(
                status_code=400,
                detail=f"Tối đa {MAX_FILES_PER_JOB} file mỗi lần tải lên",
            )
        for upload in real_files:
            name = Path(upload.filename or "upload.pdf").name
            suffix = Path(name).suffix.lower() or ".pdf"
            tmp_path: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                    tmp_path = Path(tmp.name)
                    size = 0
                    while True:
                        chunk = await upload.read(64 * 1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > MAX_UPLOAD_BYTES:
                            raise HTTPException(
                                status_code=400,
                                detail=f"File quá {MAX_UPLOAD_MB}MB: {name}",
                            )
                        tmp.write(chunk)
                info = validate_pdf_file(tmp_path, max_bytes=MAX_UPLOAD_BYTES)
                results.append(
                    {
                        "name": name,
                        "pages": info.pages,
                        "chars": info.chars,
                        "size": info.size,
                    }
                )
            except HTTPException:
                results.append(
                    {
                        "name": name,
                        "error": f"File quá {MAX_UPLOAD_MB}MB: {name}",
                    }
                )
            except PdfRejectedError as e:
                results.append({"name": name, "error": str(e)})
            except Exception as e:  # noqa: BLE001
                results.append({"name": name, "error": public_error(e)})
            finally:
                if tmp_path is not None:
                    tmp_path.unlink(missing_ok=True)
        return {
            "files": results,
            "max_pages": MAX_PAGES,
            "max_upload_mb": MAX_UPLOAD_MB,
        }

    @app.post("/api/pick-path")
    async def pick_path(request: Request, body: PickPathIn):
        check_auth(request)
        kind = "folder" if body.kind == "folder" else "file"
        title = (body.title or "").strip()
        try:
            path = await asyncio.to_thread(native_pick_path, kind, title)
        except NativePickerError as exc:
            status_code = (
                504
                if exc.code == "timeout"
                else 501
                if exc.code == "unsupported"
                else 500
            )
            raise HTTPException(
                status_code=status_code,
                detail={"code": exc.code, "message": str(exc)},
            ) from exc
        if not path:
            return {"cancelled": True, "path": None}
        return {"cancelled": False, "path": path}

    @app.post("/api/translate")
    async def translate(
        request: Request,
        files: list[UploadFile] = File(...),
        lang_in: str = Form("en"),
        service: str = Form("google"),
        pages: str = Form(""),
        no_mono: bool = Form(False),
        no_dual: bool = Form(False),
        layout_mode: str = Form("strict"),
        export_docx: bool = Form(False),
        preserve_graphics: bool = Form(True),
        preserve_table_lines: bool = Form(True),
        formula_hints: bool = Form(False),
        primary_font_family: str = Form(""),
        glossary: UploadFile | None = File(None),
        deepl_auth_key: str = Form(""),
        gemini_api_key: str = Form(""),
        gemini_model: str = Form(""),
        openai_api_key: str = Form(""),
        openai_model: str = Form(""),
        openai_base_url: str = Form(""),
        ollama_model: str = Form(""),
        ollama_host: str = Form(""),
        ollama_path: str = Form(""),
    ):
        check_auth(request)
        service = (service or "").strip().lower()
        _cleanup_jobs()
        real_files = [f for f in files if (f.filename or "").strip()]
        if not real_files:
            raise HTTPException(status_code=400, detail="Chưa có file PDF")
        if len(real_files) > MAX_FILES_PER_JOB:
            raise HTTPException(
                status_code=400,
                detail=f"Tối đa {MAX_FILES_PER_JOB} file mỗi lần tải lên",
            )
        if _running_count() >= MAX_CONCURRENT_JOBS:
            raise HTTPException(
                status_code=429,
                detail="Đang có job khác chạy. Đợi hoàn tất rồi thử lại (tối đa 2 job đồng thời).",
            )

        job_id = uuid.uuid4().hex
        job = Job(job_id, _jobs_root() / job_id)
        job.service = service

        engine_fields: dict[str, str] = {
            "deepl_auth_key": deepl_auth_key,
            "gemini_api_key": gemini_api_key,
            "gemini_model": gemini_model,
            "openai_api_key": openai_api_key,
            "openai_model": openai_model,
            "openai_base_url": openai_base_url,
            "ollama_model": ollama_model,
            "ollama_host": ollama_host,
            "ollama_path": ollama_path,
        }

        glossary_path: Path | None = None
        try:
            if glossary and glossary.filename:
                if not ENGINE_SUPPORTS_GLOSSARY.get(service, False):
                    raise HTTPException(
                        status_code=400,
                        detail=(
                            f"Engine '{service}' không hỗ trợ glossary. "
                            "Chọn OpenAI-compatible hoặc Ollama, hoặc bỏ file glossary."
                        ),
                    )
                glossary_path = job.uploads_dir / Path(glossary.filename).name
                await _save_upload(glossary, glossary_path, MAX_GLOSSARY_BYTES)

            saved_files: list[Path] = []
            for f in real_files:
                name = Path(f.filename or "upload.pdf").name
                if Path(name).suffix.lower() not in ALLOWED_EXTENSIONS:
                    raise HTTPException(
                        status_code=400, detail=f"Chỉ hỗ trợ file PDF: {name}"
                    )
                dest = _unique_dest(job.uploads_dir, name)
                await _save_upload(f, dest, MAX_UPLOAD_BYTES)
                try:
                    info = validate_pdf_file(dest, max_bytes=MAX_UPLOAD_BYTES)
                except PdfRejectedError as e:
                    raise HTTPException(status_code=400, detail=str(e)) from e
                saved_files.append(dest)
                job.file_infos[dest.name] = info
            job.files = saved_files
            job.applied_terms = _glossary_term_count(glossary_path)

            try:
                settings = build_settings(
                    job,
                    lang_in,
                    service,
                    engine_fields,
                    glossary_path,
                    pages,
                    no_mono,
                    no_dual,
                    layout_mode,
                    export_docx,
                    preserve_graphics,
                    preserve_table_lines,
                    formula_hints,
                    primary_font_family,
                )
            except (ValueError, TranslateEngineSettingError) as e:
                raise HTTPException(status_code=400, detail=public_error(e)) from e
        except Exception:
            shutil.rmtree(job.root, ignore_errors=True)
            raise

        async def run_job() -> None:
            try:
                for file in job.files:
                    info = job.file_infos.get(file.name)
                    await job.emit(
                        "file_start",
                        {
                            "name": file.name,
                            "pages": getattr(info, "pages", None),
                            "chars": getattr(info, "chars", None),
                            "glossary_terms": job.applied_terms,
                        },
                    )
                    entry: dict[str, Path] = {}
                    async for event in do_translate_async_stream(settings, file):
                        event_type = event.get("type")
                        if event_type == "finish":
                            result = event.get("translate_result")
                            if result is not None:
                                mono = getattr(result, "mono_pdf_path", None)
                                dual = getattr(result, "dual_pdf_path", None)
                                if mono and Path(mono).exists():
                                    entry["mono"] = Path(mono)
                                if dual and Path(dual).exists():
                                    entry["dual"] = Path(dual)
                                docx = getattr(result, "docx_path", None)
                                if docx and Path(docx).exists():
                                    entry["docx"] = Path(docx)
                            event = _finish_event_safe(event)
                        if event_type == "error":
                            msg = public_error(
                                Exception(str(event.get("error", "Unknown error")))
                            )
                            job.error = msg
                            await job.emit("event", {"type": "error", "error": msg})
                            await job.emit("done", {"error": msg})
                            return
                        await job.emit("event", event)
                        if event_type == "finish":
                            break
                    if entry:
                        job.results[file.name] = entry
                    await job.emit("file_done", {"name": file.name})
                job.collect_results()
                await job.emit("done", {"results": _results_safe(job.results)})
            except asyncio.CancelledError:
                await job.emit("done", {"cancelled": True})
                raise
            except PdfRejectedError as e:
                job.error = str(e)
                await job.emit("done", {"error": str(e)})
            except Exception as e:  # noqa: BLE001
                logger.exception("Job %s failed", job.id)
                msg = public_error(e)
                job.error = msg
                await job.emit("done", {"error": msg})

        job.task = asyncio.create_task(run_job())
        jobs[job_id] = job

        return {
            "job_id": job_id,
            "files": [f.name for f in saved_files],
            "lang_in": settings.translation.lang_in,
            "lang_out": settings.translation.lang_out,
            "service": service,
            "layout_mode": settings.translation.layout_mode,
            "pdf_options": {
                "preserve_graphics": settings.pdf.enable_graphic_element_process,
                "preserve_table_lines": not settings.pdf.remove_non_formula_lines,
                "formula_hints": settings.pdf.add_formula_placehold_hint,
                "primary_font_family": settings.translation.primary_font_family,
            },
        }

    @app.get("/api/jobs")
    async def list_jobs(request: Request):
        check_auth(request)
        items = []
        for job in sorted(jobs.values(), key=lambda j: j.created, reverse=True):
            items.append(
                {
                    "job_id": job.id,
                    "files": [f.name for f in job.files],
                    "done": job.done,
                    "error": job.error,
                    "cancelled": job.cancelled,
                    "created": job.created,
                    "service": job.service,
                    "progress": job.progress,
                    "has_results": bool(job.results),
                }
            )
        return {"jobs": items}

    @app.get("/api/jobs/{job_id}")
    async def job_status(job_id: str, request: Request):
        check_auth(request)
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy job")
        running = bool(job.task and not job.task.done() and not job.done)
        now = time.time()
        suggested: dict[str, dict[str, str]] = {}
        for src_name, variants in job.results.items():
            suggested[src_name] = {
                variant: suggested_save_name(src_name, variant)
                for variant in variants
                if variant in ("mono", "dual", "docx")
            }
        return {
            "job_id": job.id,
            "done": job.done,
            "error": job.error,
            "cancelled": job.cancelled,
            "running": running,
            "progress": job.progress,
            "progress_detail": job.progress_detail,
            "current_file": job.current_file,
            "service": job.service,
            "last_event_at": job.last_event_at,
            "silent_for": max(0, round(now - job.last_event_at, 1)),
            "results": _results_safe(job.results) if job.results else {},
            "files": [f.name for f in job.files],
            "suggested_names": suggested,
        }

    @app.get("/api/jobs/{job_id}/events")
    async def events(job_id: str, request: Request):
        check_auth(request)
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy job")

        async def event_gen():
            idx = 0
            while True:
                ping = False
                batch: list[tuple[str, Any]] = []
                async with job._cv:
                    if idx < len(job.events):
                        batch = job.events[idx:]
                        idx = len(job.events)
                    else:
                        try:
                            await asyncio.wait_for(job._cv.wait(), timeout=15)
                        except asyncio.TimeoutError:
                            ping = True
                if ping:
                    yield {"event": "ping", "data": "{}"}
                    continue
                if not batch:
                    continue
                for kind, payload in batch:
                    try:
                        data = json.dumps(payload, ensure_ascii=False)
                    except TypeError:
                        data = json.dumps(_json_safe(payload), ensure_ascii=False)
                    yield {"event": kind, "data": data}
                    if kind == "done":
                        return

        return EventSourceResponse(event_gen())

    @app.post("/api/jobs/{job_id}/cancel")
    async def cancel(job_id: str, request: Request):
        check_auth(request)
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy job")
        if job.done:
            return {"cancelled": False, "already_done": True}
        if job.task and not job.task.done():
            job.task.cancel()
        else:
            await job.emit("done", {"cancelled": True})
        return {"cancelled": True}

    @app.get("/api/jobs/{job_id}/download")
    async def download(
        job_id: str, request: Request, variant: str = "all", inline: bool = False
    ):
        check_auth(request)
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy job")
        if not job.done or not job.results:
            raise HTTPException(status_code=409, detail="Job chưa hoàn tất")

        import io
        import zipfile

        disposition = "inline" if inline else "attachment"
        if variant in ("mono", "dual", "docx"):
            for src_name, variants in job.results.items():
                path = variants.get(variant)
                if path and path.exists():
                    if variant == "docx":
                        return FileResponse(
                            path,
                            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                            filename=f"{Path(src_name).stem}.vi.docx",
                            content_disposition_type=disposition,
                        )
                    return FileResponse(
                        path,
                        media_type="application/pdf",
                        filename=suggested_save_name(src_name, variant),
                        content_disposition_type=disposition,
                    )
            raise HTTPException(status_code=404, detail=f"Không tìm thấy bản {variant}")

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
            for src_name, variants in job.results.items():
                for kind, path in variants.items():
                    try:
                        zip_name = suggested_save_name(src_name, kind)
                    except ValueError:
                        zip_name = f"{Path(src_name).stem}-{kind}{path.suffix}"
                    zf.write(path, zip_name)
        buffer.seek(0)
        return Response(
            content=buffer.getvalue(),
            media_type="application/zip",
            headers={
                "Content-Disposition": f"attachment; filename=vipdftranslate-{job_id}.zip"
            },
        )

    @app.post("/api/jobs/{job_id}/save")
    async def save_job(job_id: str, request: Request, body: SaveJobIn):
        check_auth(request)
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy job")
        try:
            saved = save_job_files(job, Path(body.dest_dir), body.names, body.overwrite)
        except ValueError as exc:
            detail = str(exc)
            code = 409 if "chưa hoàn tất" in detail.lower() else 400
            raise HTTPException(status_code=code, detail=detail) from exc
        dest = Path(body.dest_dir).expanduser()
        try:
            dest = dest.resolve()
        except OSError:
            pass
        return {"saved": saved, "dest_dir": str(dest)}

    @app.post("/api/open-path")
    async def open_path(request: Request, body: OpenPathIn):
        check_auth(request)
        if not native_open_path(body.path):
            raise HTTPException(status_code=400, detail="Không mở được đường dẫn")
        return {"opened": True, "path": body.path}

    @app.get("/api/jobs/{job_id}/glossary")
    async def job_glossary(job_id: str, request: Request):
        check_auth(request)
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy job")
        return {"applied_terms": job.applied_terms}

    return app


def _ensure_self_signed_cert(cert_dir: Path) -> tuple[Path, Path]:
    """Create (or reuse) a self-signed cert for localhost/127.0.0.1.

    Stored under VIPDF_CONFIG_DIR/certs so portable bundles keep it local.
    Does not install the cert into the OS trust store.
    """
    import ipaddress
    from datetime import datetime
    from datetime import timedelta
    from datetime import timezone

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    cert_dir.mkdir(parents=True, exist_ok=True)
    cert_file = cert_dir / "webui.crt"
    key_file = cert_dir / "webui.key"
    if cert_file.exists() and key_file.exists():
        return cert_file, key_file

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=365))
        .add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                    x509.IPAddress(ipaddress.ip_address("::1")),
                    x509.DNSName("localhost"),
                ]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    return cert_file, key_file


def _quiet_connection_reset_handler(
    loop: asyncio.AbstractEventLoop, context: dict
) -> None:
    """Silence benign ProactorEventLoop noise when clients disconnect abruptly.

    Browsers and the launcher's readiness poller routinely abort local
    connections; Windows' proactor then logs ConnectionResetError
    [WinError 10054] from _ProactorBasePipeTransport._call_connection_lost.
    Harmless for a localhost server — anything else keeps the default
    (loud) handling so real bugs stay visible.
    """
    if isinstance(
        context.get("exception"), (ConnectionResetError, ConnectionAbortedError)
    ):
        return
    loop.default_exception_handler(context)


def _install_console_stop(server) -> None:
    """Stop the server when the console is closed (Windows CTRL_CLOSE_EVENT)."""
    if sys.platform != "win32":
        return
    import ctypes

    kernel32 = ctypes.windll.kernel32
    HandlerRoutine = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)
    ctrl_close, ctrl_logoff, ctrl_shutdown = 2, 5, 6

    def _handler(ctrl_type: int) -> int:
        server.should_exit = True
        if ctrl_type in (ctrl_close, ctrl_logoff, ctrl_shutdown):
            os._exit(0)
        return 0

    cb = HandlerRoutine(_handler)
    kernel32.SetConsoleCtrlHandler(cb, True)
    server._console_ctrl_handler = cb


def serve(
    host: str = "127.0.0.1",
    port: int = 7860,
    auth_file: str | None = None,
    welcome_page: str | None = None,
    use_https: bool = False,
) -> None:
    """Launch the WebUI server (called from main.py --gui)."""
    import uvicorn

    tokens: set[str] | None = None
    if auth_file and Path(auth_file).exists():
        tokens = set()
        for line in Path(auth_file).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and ":" in line:
                tokens.add(line.split(":", 1)[1].strip())
            elif line:
                tokens.add(line)

    if host in ("0.0.0.0", "::") and not tokens:  # noqa: S104
        print(
            "WARNING: WebUI đang lắng nghe mọi giao diện mà không có --auth-file. "
            "Đừng mở ra mạng công cộng."
        )

    app = create_app(auth_tokens=tokens, welcome_page=welcome_page)
    scheme = "http"
    ssl_kwargs: dict[str, str] = {}
    if use_https:
        from vipdftranslate.const import DEFAULT_CONFIG_DIR

        cert_file, key_file = _ensure_self_signed_cert(DEFAULT_CONFIG_DIR / "certs")
        ssl_kwargs = {"ssl_certfile": str(cert_file), "ssl_keyfile": str(key_file)}
        scheme = "https"
    print(f"ViPDFTranslate WebUI running at {scheme}://{host}:{port}")
    print("Dong cua so nay de tat server va giai phong cong.")
    logging.getLogger("asyncio").setLevel(logging.WARNING)
    server = uvicorn.Server(
        uvicorn.Config(app, host=host, port=port, log_level="error", **ssl_kwargs)
    )
    _install_console_stop(server)

    def _run() -> None:
        loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
            loop.set_exception_handler(_quiet_connection_reset_handler)
            loop.run_until_complete(server.serve())
        finally:
            asyncio.set_event_loop(None)
            loop.close()

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        try:
            _run()
        except KeyboardInterrupt:
            server.should_exit = True
        return

    # Called from inside asyncio.run(main()): cannot nest loops on this thread.
    import threading

    thread = threading.Thread(target=_run, name="vipdf-uvicorn", daemon=False)
    thread.start()
    try:
        thread.join()
    except KeyboardInterrupt:
        server.should_exit = True
        thread.join(timeout=5)
