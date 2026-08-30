from __future__ import annotations

import enum
import logging
import re
from pathlib import Path

from pydantic import BaseModel
from pydantic import Field

from vipdftranslate.config.translate_engine_model import (
    TERM_EXTRACTION_ENGINE_SETTING_TYPE,
)
from vipdftranslate.config.translate_engine_model import TRANSLATION_ENGINE_METADATA_MAP
from vipdftranslate.config.translate_engine_model import TRANSLATION_ENGINE_SETTING_TYPE

log = logging.getLogger(__name__)

# Very Important!
# Only the following fields can be used for Field:
# default
# description
# default_factory
# alias
# discriminator
#
# If you want to use other fields, please go to `vipdftranslate/config/cli_env_model.py`
# and add the corresponding forwarding statement at `__cli_env_settings_model_fields`!

# ---------------------------------------------------------------------------
# ViPDFTranslate strict language-pair restriction.
# Only English / Chinese -> Vietnamese is supported. This is enforced in
# SettingsModel.validate_settings() (the single gate used by CLI, env, config
# files and the WebUI) and must never be relaxed.
# ---------------------------------------------------------------------------
ALLOWED_SOURCE_LANGS = {"en", "zh", "zh-cn", "zh-tw", "zh-CN", "zh-TW"}
ALLOWED_TARGET_LANGS = {"vi"}

_SOURCE_LANG_CANONICAL = {
    "en": "en",
    "zh": "zh",
    "zh-cn": "zh",
    "zh-tw": "zh",
    "zh-CN": "zh",
    "zh-TW": "zh",
}

SOURCE_LANG_DISPLAY = {"en": "English", "zh": "Chinese"}
TARGET_LANG_DISPLAY = {"vi": "Vietnamese"}

_VIETNAMESE_PROMPT = (
    "You are a professional translator specializing in technical documents and "
    "legal contracts. Translate from {source} to Vietnamese. Maintain consistent "
    "terminology throughout the document. Do not translate proper nouns, numbers, "
    "units, or code. Prefer formal and precise language suitable for contracts and "
    "technical manuals. Use the provided glossary terms with highest priority."
)


def normalize_source_lang(lang: str) -> str:
    """Normalize and validate a source language code.

    Accepts en / zh / zh-cn / zh-tw (any casing) and returns the canonical
    internal code ("en" or "zh"). Raises ValueError for anything else.
    """
    key = lang.strip().lower()
    if key not in _SOURCE_LANG_CANONICAL:
        raise ValueError(
            f"Unsupported source language: {lang!r}. "
            "ViPDFTranslate only supports English (en) or Chinese (zh) as source. "
            "Chỉ hỗ trợ ngôn ngữ nguồn Tiếng Anh (en) hoặc Tiếng Trung (zh)."
        )
    return _SOURCE_LANG_CANONICAL[key]


class WatermarkOutputMode(enum.Enum):
    """Watermark output mode for PDF files"""

    Watermarked = "watermarked"  # Add watermark to translated PDF
    NoWatermark = "no_watermark"  # Don't add watermark
    Both = "both"  # Output both watermarked and non-watermarked versions


class BasicSettings(BaseModel):
    """Basic application settings"""

    input_files: set[str] = Field(
        default=set(), description="Input PDF files to process"
    )
    debug: bool = Field(default=False, description="Enable debug mode")
    gui: bool = Field(default=False, description="Enable GUI mode")
    warmup: bool = Field(
        default=False, description="Only download and verify required assets then exit"
    )
    generate_offline_assets: str | None = Field(
        default=None,
        description="Generate offline assets package in the specified directory",
    )
    restore_offline_assets: str | None = Field(
        default=None,
        description="Restore offline assets package from the specified file",
    )
    version: bool = Field(default=False, description="Show version then exit")


class GUISettings(BaseModel):
    """GUI related settings"""

    share: bool = Field(default=False, description="Enable sharing mode")
    auth_file: str | None = Field(
        default=None, description="Path to the authentication file"
    )
    welcome_page: str | None = Field(
        default=None, description="Path to the welcome page html file"
    )
    enabled_services: str | None = Field(default=None, description="Enabled services")
    disable_gui_sensitive_input: bool = Field(
        default=False, description="Disable GUI sensitive input"
    )
    disable_config_auto_save: bool = Field(
        default=False, description="Disable automatic saving of configuration"
    )
    server_port: int = Field(default=7860, description="WebUI port")
    server_host: str = Field(default="127.0.0.1", description="WebUI host")
    disable_https: bool = Field(
        default=False,
        description="Serve WebUI over plain HTTP instead of HTTPS (not recommended)",
    )
    ui_lang: str | None = Field(default="en", description="UI language")


class TranslationSettings(BaseModel):
    """Translation related settings"""

    min_text_length: int = Field(
        default=5, description="Minimum text length to translate"
    )
    rpc_doclayout: str | None = Field(
        default=None,
        description="RPC service host address for document layout analysis",
    )
    lang_in: str = Field(default="en", description="Source language code (en or zh)")
    lang_out: str = Field(default="vi", description="Target language code (fixed: vi)")
    output: str | None = Field(
        default=None, description="Output directory for translated files"
    )
    qps: int = Field(default=4, description="QPS limit for translation service")
    ignore_cache: bool = Field(default=False, description="Ignore translation cache")
    custom_system_prompt: str | None = Field(
        default=None,
        description='Custom system prompt for translation. It is mainly used to add the `/no_think` instruction of Qwen 3 in the prompt. e.g. --custom-system-prompt "/no_think You are a professional, authentic machine translation engine."',
    )
    glossaries: str | None = Field(
        default=None,
        description="Glossary file list.",
    )
    save_auto_extracted_glossary: bool = Field(
        default=False, description="save automatically extracted glossary"
    )
    pool_max_workers: int | None = Field(
        default=None,
        description="Maximum number of workers for translation pool. If not set, will use qps as the number of workers",
    )
    term_qps: int | None = Field(
        default=None,
        description="QPS limit for term extraction translation service. If not set, will follow qps.",
    )
    term_pool_max_workers: int | None = Field(
        default=None,
        description="Maximum number of workers for term extraction translation pool. If not set or 0, will follow pool_max_workers.",
    )
    no_auto_extract_glossary: bool = Field(
        default=False,
        description="Disable auto extract glossary",
    )
    primary_font_family: str | None = Field(
        default=None,
        description="Override primary font family for translated text. Choices: 'serif' for serif fonts, 'sans-serif' for sans-serif fonts, 'script' for script/italic fonts. If not specified, uses automatic font selection based on original text properties.",
    )
    layout_mode: str = Field(
        default="strict",
        description="Rendering strategy: 'strict' keeps exact positions (BabelDOC typesetting); 'flow' re-lays out text blocks with one fixed body font size, natural reflow and recomputed page numbers (recommended for text-heavy documents like contracts).",
    )


class PDFSettings(BaseModel):
    """PDF processing settings"""

    pages: str | None = Field(
        default=None, description="Pages to translate (e.g. '1,2,1-,-3,3-5')"
    )
    no_dual: bool = Field(
        default=False, description="Do not output bilingual PDF files"
    )
    no_mono: bool = Field(
        default=False, description="Do not output monolingual PDF files"
    )
    export_docx: bool = Field(
        default=False,
        description="Also export a Vietnamese .docx (Flow Mode only). "
        "Word is a flowing document, not a pixel copy of the PDF.",
    )
    formular_font_pattern: str | None = Field(
        default=None, description="Font pattern to identify formula text"
    )
    formular_char_pattern: str | None = Field(
        default=None, description="Character pattern to identify formula text"
    )
    split_short_lines: bool = Field(
        default=False, description="Force split short lines into different paragraphs"
    )
    short_line_split_factor: float = Field(
        default=0.8, description="Split threshold factor for short lines"
    )
    skip_clean: bool = Field(default=False, description="Skip PDF cleaning step")
    dual_translate_first: bool = Field(
        default=False, description="Put translated pages first in dual PDF mode"
    )
    disable_rich_text_translate: bool = Field(
        default=False, description="Disable rich text translation"
    )
    enhance_compatibility: bool = Field(
        default=False, description="Enable all compatibility enhancement options"
    )
    use_alternating_pages_dual: bool = Field(
        default=False, description="Use alternating pages mode for dual PDF"
    )
    watermark_output_mode: str = Field(
        default="no_watermark",
        description="Watermark output mode for PDF files (watermarked, no_watermark, or both). Default no_watermark so output is a clean professional PDF.",
    )
    max_pages_per_part: int | None = Field(
        default=50,
        description="Maximum pages per part for split translation (avoids OOM on large PDFs)",
    )
    translate_table_text: bool = Field(
        default=False,
        description=(
            "Deprecated BabelDOC table OCR switch. BabelDOC 0.6.4 uses its "
            "native graphic/IR path and ignores the legacy table model."
        ),
    )
    skip_scanned_detection: bool = Field(
        default=False, description="Skip scanned detection"
    )
    ocr_workaround: bool = Field(
        default=False,
        description="Force translated text to be black and add white background",
    )
    auto_enable_ocr_workaround: bool = Field(
        default=False,
        description="Enable automatic OCR workaround. If a document is detected as heavily scanned, this will attempt to enable OCR processing and skip further scan detection. See documentation for details. (default: False)",
    )
    only_include_translated_page: bool = Field(
        default=False,
        description="Only include translated pages in the output PDF. Effective only when --pages is used.",
    )
    no_merge_alternating_line_numbers: bool = Field(
        default=False,
        description="Handle alternating line numbers and text paragraphs in documents with line numbers",
    )
    add_formula_placehold_hint: bool = Field(
        default=False,
        description=(
            "Add formula placeholder hints while translating formula-adjacent "
            "text (BabelDOC experimental option)"
        ),
    )
    enable_graphic_element_process: bool = Field(
        default=True,
        description=(
            "Keep BabelDOC graphic/path processing enabled so table rules, "
            "figures, and inline graphics are preserved"
        ),
    )
    skip_form_render: bool = Field(
        default=False,
        description="Skip form rendering only when source forms must be preserved as-is",
    )
    skip_curve_render: bool = Field(
        default=False,
        description="Skip curve rendering only when source curves must be preserved as-is",
    )
    remove_non_formula_lines: bool = Field(
        default=False,
        description=(
            "Remove non-formula lines inside paragraph areas. Disabled by "
            "default to preserve table rules and other drawing elements."
        ),
    )
    no_remove_non_formula_lines: bool = Field(
        default=False,
        description=(
            "Legacy guard that forces non-formula line removal off. Prefer "
            "remove_non_formula_lines=False."
        ),
    )
    non_formula_line_iou_threshold: float = Field(
        default=0.9,
        description="IoU threshold for identifying non-formula lines",
    )
    figure_table_protection_threshold: float = Field(
        default=0.9,
        description="Protection threshold for figures and tables (lines within figures/tables will not be processed)",
    )
    skip_formula_offset_calculation: bool = Field(
        default=False,
        description="Skip formula offset calculation during processing",
    )


class SettingsModel(BaseModel):
    """Main settings class that combines all sub-settings"""

    config_file: str | None = Field(
        default=None, description="Path to the configuration file"
    )
    report_interval: float = Field(
        default=0.1, description="Progress report interval in seconds"
    )
    basic: BasicSettings = Field(default_factory=BasicSettings)
    translation: TranslationSettings = Field(default_factory=TranslationSettings)
    pdf: PDFSettings = Field(default_factory=PDFSettings)
    gui_settings: GUISettings = Field(default_factory=GUISettings)
    translate_engine_settings: TRANSLATION_ENGINE_SETTING_TYPE | None = Field(
        description="Translation engine settings", discriminator="translate_engine_type"
    )
    term_extraction_engine_settings: TERM_EXTRACTION_ENGINE_SETTING_TYPE | None = Field(
        default=None,
        description="Term extraction translation engine settings",
        discriminator="translate_engine_type",
    )

    def clone(self) -> SettingsModel:
        return self.model_copy(deep=True)

    def get_output_dir(self) -> Path:
        """Get output directory, create if not exists"""
        if self.translation.output:
            output_dir = Path(self.translation.output)
        else:
            output_dir = Path.cwd()

        output_dir.mkdir(parents=True, exist_ok=True)
        return output_dir

    def validate_settings(self) -> None:
        """Validate settings"""
        # Validate translation service selection

        if self.basic.warmup:
            # warmup mode only download and verify assets
            # so no need to validate other settings
            return

        if self.basic.generate_offline_assets and self.basic.restore_offline_assets:
            raise ValueError(
                "generate_offline_assets and restore_offline_assets cannot both be set"
            )

        if self.basic.generate_offline_assets:
            # only generate offline assets
            # so no need to validate other settings
            return

        # Strict language-pair restriction (ViPDFTranslate core constraint)
        self.translation.lang_in = normalize_source_lang(self.translation.lang_in)
        lang_out = self.translation.lang_out.strip().lower()
        if lang_out not in ALLOWED_TARGET_LANGS:
            raise ValueError(
                f"Unsupported target language: {self.translation.lang_out!r}. "
                "ViPDFTranslate only translates to Vietnamese (vi). "
                "Chỉ hỗ trợ ngôn ngữ đích Tiếng Việt (vi)."
            )
        self.translation.lang_out = "vi"

        # Layout mode: strict (default) or flow. Never auto-switch silently.
        layout_mode = (self.translation.layout_mode or "strict").strip().lower()
        if layout_mode not in ("strict", "flow"):
            raise ValueError(
                f"Invalid layout mode: {self.translation.layout_mode!r}. "
                "Valid modes: strict, flow. "
                "Chế độ trình bày không hợp lệ — chỉ nhận 'strict' hoặc 'flow'."
            )
        self.translation.layout_mode = layout_mode

        if not self.translate_engine_settings:
            raise ValueError("Must provide a translation service")

        # Log the current translation engine being used
        engine_name = self.translate_engine_settings.translate_engine_type
        log.info(f"Using translation engine: {engine_name}")

        self.translate_engine_settings.validate_settings()
        if hasattr(self.translate_engine_settings, "transform"):
            from_type = self.translate_engine_settings.translate_engine_type
            self.translate_engine_settings = self.translate_engine_settings.transform()
            to_type = self.translate_engine_settings.translate_engine_type
            log.info(f"Transformed translate_engine_settings: {from_type} -> {to_type}")
            self.translate_engine_settings.validate_settings()

        # Validate and normalize term extraction engine settings
        main_engine_type = self.translate_engine_settings.translate_engine_type
        main_metadata = TRANSLATION_ENGINE_METADATA_MAP.get(main_engine_type)

        if self.term_extraction_engine_settings is not None:
            term_engine_type = (
                self.term_extraction_engine_settings.translate_engine_type
            )
            term_metadata = TRANSLATION_ENGINE_METADATA_MAP.get(term_engine_type)
            if not term_metadata or not term_metadata.support_llm:
                raise ValueError(
                    f"Term extraction engine {term_engine_type} must support LLM"
                )
            # Validate and transform term extraction engine if necessary
            if hasattr(self.term_extraction_engine_settings, "validate_settings"):
                self.term_extraction_engine_settings.validate_settings()
            if hasattr(self.term_extraction_engine_settings, "transform"):
                from_type = self.term_extraction_engine_settings.translate_engine_type
                self.term_extraction_engine_settings = (
                    self.term_extraction_engine_settings.transform()
                )
                to_type = self.term_extraction_engine_settings.translate_engine_type
                log.info(
                    f"Transformed term_extraction_engine_settings: {from_type} -> {to_type}"
                )
                if hasattr(self.term_extraction_engine_settings, "validate_settings"):
                    self.term_extraction_engine_settings.validate_settings()
        else:
            # Default behavior: follow main engine if it supports LLM, otherwise disable auto term extraction
            if main_metadata and main_metadata.support_llm:
                self.term_extraction_engine_settings = self.translate_engine_settings
            else:
                self.term_extraction_engine_settings = None
                if not self.translation.no_auto_extract_glossary:
                    self.translation.no_auto_extract_glossary = True
                    log.info(
                        "Current translation engine does not support LLM, "
                        "automatic term extraction will be disabled."
                    )

        # Validate files. A directory is expanded to the PDFs it contains
        # (CLI batch: `vipdftranslate ./contracts/`).
        expanded: set[str] = set()
        for file in self.basic.input_files:
            file_path = Path(file.strip("\"'"))
            if not file_path.exists():
                raise ValueError(f"File does not exist: {file}")
            if file_path.is_dir():
                pdfs = sorted(
                    p
                    for p in file_path.rglob("*")
                    if p.is_file() and p.suffix.lower() == ".pdf"
                )
                if not pdfs:
                    raise ValueError(f"Thư mục không có file PDF: {file}")
                expanded.update(str(p) for p in pdfs)
                continue
            if file_path.suffix.lower() != ".pdf":
                raise ValueError(f"File is not a PDF file: {file}")
            expanded.add(str(file_path))
        self.basic.input_files = expanded

        # Validate PDF output mode
        if self.pdf.no_dual and self.pdf.no_mono and not self.pdf.export_docx:
            raise ValueError("Cannot disable both dual and mono output modes")
        if (
            self.pdf.export_docx
            and getattr(self.translation, "layout_mode", "strict") != "flow"
        ):
            raise ValueError(
                "Xuất Word (.docx) cần chế độ Flow. "
                "Chọn --layout-mode flow hoặc bỏ --export-docx."
            )

        # Validate regex patterns
        if self.pdf.formular_font_pattern:
            try:
                re.compile(self.pdf.formular_font_pattern)
            except re.error as e:
                raise ValueError(f"Invalid formular_font_pattern: {e}") from e

        if self.pdf.formular_char_pattern:
            try:
                re.compile(self.pdf.formular_char_pattern)
            except re.error as e:
                raise ValueError(f"Invalid formular_char_pattern: {e}") from e

        if self.pdf.enhance_compatibility:
            self.pdf.skip_clean = True
            self.pdf.disable_rich_text_translate = True

        if self.pdf.max_pages_per_part and self.pdf.max_pages_per_part < 0:
            raise ValueError("max_pages_per_part must be greater than 0")

        # Validate and store watermark mode
        watermark_output_mode_maps = {
            "nowatermark": "no_watermark",
            "no_watermark": "no_watermark",
            "watermarked": "watermarked",
            "both": "both",
        }

        watermark_output_mode = self.pdf.watermark_output_mode.lower()
        if watermark_output_mode not in watermark_output_mode_maps:
            raise ValueError(
                f"Invalid watermark output mode: {watermark_output_mode}. "
                f"Valid modes: {', '.join(watermark_output_mode_maps.keys())}"
            )

        self.pdf.watermark_output_mode = watermark_output_mode_maps[
            watermark_output_mode
        ]

        if self.translation.qps < 1:
            raise ValueError("qps must be greater than 0")

        if self.translation.term_qps is not None and self.translation.term_qps < 1:
            raise ValueError("term_qps must be greater than 0")

        if (
            self.translation.term_pool_max_workers is not None
            and self.translation.term_pool_max_workers < 0
        ):
            raise ValueError("term_pool_max_workers must be greater than or equal to 0")

        if self.translation.min_text_length < 0:
            raise ValueError("min_text_length must be greater than or equal to 0")

        if self.report_interval < 0.05:
            raise ValueError("report_interval must be greater than or equal to 0.05")

        if self.pdf.split_short_lines and self.pdf.short_line_split_factor < 0.1:
            raise ValueError(
                "short_line_split_factor must be greater than or equal to 0.1"
            )

        if self.pdf.max_pages_per_part and self.pdf.max_pages_per_part < 50:
            raise ValueError("max_pages_per_part must be greater than or equal to 50")

        if (
            self.translation.primary_font_family
            and self.translation.primary_font_family
            not in ["serif", "sans-serif", "script"]
        ):
            raise ValueError(
                f"Invalid primary font family: {self.translation.primary_font_family}"
            )

        if not (0.0 <= self.pdf.non_formula_line_iou_threshold <= 1.0):
            raise ValueError(
                "non_formula_line_iou_threshold must be between 0.0 and 1.0"
            )

        if not (0.0 <= self.pdf.figure_table_protection_threshold <= 1.0):
            raise ValueError(
                "figure_table_protection_threshold must be between 0.0 and 1.0"
            )

        if self.pdf.auto_enable_ocr_workaround and self.pdf.ocr_workaround:
            self.pdf.ocr_workaround = False
            log.warning(
                "The system detection results will override the manually set OCR workaround."
            )

        if self.pdf.auto_enable_ocr_workaround and self.pdf.skip_scanned_detection:
            self.pdf.skip_scanned_detection = False
            log.warning(
                "After enabling automatic OCR Workaround, scan version detection will be forcibly enabled."
            )

    def parse_pages(self) -> list[tuple[int, int]] | None:
        """Parse pages string into list of page ranges"""
        if not self.pdf.pages:
            return None

        ranges: list[tuple[int, int]] = []
        try:
            for part in self.pdf.pages.split(","):
                part = part.strip()
                if "-" in part:
                    start, end = part.split("-")
                    try:
                        start_as_int = int(start) if start else 1
                        end_as_int = int(end) if end else -1
                        if start_as_int < 1 and start:
                            raise ValueError(f"Invalid start page number: {start}")
                        if end_as_int < -1:
                            raise ValueError(f"Invalid end page number: {end}")
                        if end_as_int != -1 and start_as_int > end_as_int:
                            raise ValueError(
                                f"Start page {start} is greater than end page {end}"
                            )
                        ranges.append((start_as_int, end_as_int))
                    except ValueError as e:
                        if "invalid literal for int()" in str(e):
                            raise ValueError(
                                f"Invalid page number format in range: {part}"
                            ) from e
                        raise
                else:
                    try:
                        page = int(part)
                        if page < 1:
                            raise ValueError(f"Invalid page number: {page}")
                        ranges.append((page, page))
                    except ValueError as e:
                        raise ValueError(f"Invalid page number format: {part}") from e
        except ValueError as e:
            raise ValueError(f"Error parsing pages parameter: {e}") from e

        return ranges


if __name__ == "__main__":
    import json

    print(json.dumps(SettingsModel.model_json_schema(), ensure_ascii=False))
