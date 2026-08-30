import importlib
import logging
import os
from pathlib import Path

from vipdftranslate.config.model import SettingsModel
from vipdftranslate.config.translate_engine_model import (
    NOT_SUPPORTED_TRANSLATION_ENGINE_SETTING_TYPE,
)
from vipdftranslate.config.translate_engine_model import TRANSLATION_ENGINE_METADATA
from vipdftranslate.config.translate_engine_model import TranslateEngineSettingError
from vipdftranslate.translator.base_rate_limiter import BaseRateLimiter
from vipdftranslate.translator.base_translator import BaseTranslator
from vipdftranslate.translator.rate_limiter.qps_rate_limiter import QPSRateLimiter

logger = logging.getLogger(__name__)


def prepend_dir_to_path(directory: str | Path) -> None:
    """Prepend a user-supplied directory to PATH for this process.

    Never hardcodes a machine path; only uses the directory the caller gave.
    """
    dir_s = str(Path(directory).expanduser().resolve())
    current = os.environ.get("PATH", "")
    parts = current.split(os.pathsep) if current else []
    if dir_s not in parts:
        os.environ["PATH"] = dir_s + os.pathsep + current if current else dir_s


def apply_engine_bin_dir(settings: SettingsModel) -> None:
    """If the engine has an optional binary path (e.g. ollama_path), put its folder on PATH."""
    engine = getattr(settings, "translate_engine_settings", None)
    raw = getattr(engine, "ollama_path", None)
    if not raw:
        return
    path = Path(str(raw).strip()).expanduser()
    if not path.exists():
        return
    prepend_dir_to_path(path if path.is_dir() else path.parent)


def get_rate_limiter(qps: int | None) -> BaseRateLimiter | None:
    """Create rate limiter based on qps value."""
    if qps and qps > 0:
        return QPSRateLimiter(qps)
    return None


def _create_translator_instance(
    settings: SettingsModel,
    translator_config,
    rate_limiter: BaseRateLimiter | None,
    enforce_glossary_support: bool = True,
) -> (BaseTranslator, int | None, int | None):
    """Create translator instance from translator_config.

    Args:
        settings: Global settings model.
        translator_config: Concrete translation engine settings instance.
        rate_limiter: Rate limiter for this translator.
        enforce_glossary_support: Whether to enforce glossary + LLM support check.
    """
    if isinstance(translator_config, NOT_SUPPORTED_TRANSLATION_ENGINE_SETTING_TYPE):
        raise TranslateEngineSettingError(
            f"{translator_config.translate_engine_type} is not supported, Please use other translator!"
        )

    for metadata in TRANSLATION_ENGINE_METADATA:
        if isinstance(translator_config, metadata.setting_model_type):
            translate_engine_type = metadata.translate_engine_type
            logger.info(f"Using {translate_engine_type} translator")
            model_name = f"vipdftranslate.translator.translator_impl.{translate_engine_type.lower()}"
            module = importlib.import_module(model_name)

            if (
                enforce_glossary_support
                and settings.translation.glossaries
                and not metadata.support_llm
            ):
                raise TranslateEngineSettingError(
                    f"{translate_engine_type} does not support glossary. Please choose a different translator or remove the glossary."
                )
            temp_settings = settings.model_copy()
            temp_settings.translate_engine_settings = translator_config
            translator = getattr(module, f"{translate_engine_type}Translator")(
                temp_settings, rate_limiter
            )
            recommended_qps = None
            recommended_pool_max_workers = None
            if getattr(translator, "vipdftranslate_recommended_qps", None):
                recommended_qps = translator.vipdftranslate_recommended_qps
            if getattr(translator, "vipdftranslate_recommended_pool_max_workers", None):
                recommended_pool_max_workers = (
                    translator.vipdftranslate_recommended_pool_max_workers
                )

            return translator, recommended_qps, recommended_pool_max_workers

    raise ValueError("No translator found")


def get_translator(settings: SettingsModel) -> BaseTranslator:
    """Get main translator instance according to translate_engine_settings."""
    apply_engine_bin_dir(settings)
    translator_config = settings.translate_engine_settings
    rate_limiter = get_rate_limiter(settings.translation.qps)
    translator, recommended_qps, recommended_pool_max_workers = (
        _create_translator_instance(
            settings=settings,
            translator_config=translator_config,
            rate_limiter=rate_limiter,
            enforce_glossary_support=True,
        )
    )
    if recommended_qps:
        settings.translation.qps = recommended_qps
        logger.info(f"Updated qps to {recommended_qps}")
    if recommended_pool_max_workers:
        settings.translation.pool_max_workers = recommended_pool_max_workers
        logger.info(f"Updated pool max workers to {recommended_pool_max_workers}")
    return translator


def get_term_translator(settings: SettingsModel) -> BaseTranslator | None:
    """Get term-extraction translator instance if configured.

    This translator uses a potentially different engine and separate rate limit
    from the main translation engine.
    """
    translator_config = settings.term_extraction_engine_settings
    if translator_config is None:
        return None

    # Prefer dedicated term_qps, fallback to main qps when not set
    term_qps = settings.translation.term_qps or settings.translation.qps
    rate_limiter = get_rate_limiter(term_qps)

    translator, recommended_qps, recommended_pool_max_workers = (
        _create_translator_instance(
            settings=settings,
            translator_config=translator_config,
            rate_limiter=rate_limiter,
            enforce_glossary_support=False,
        )
    )
    if recommended_qps:
        settings.translation.term_qps = recommended_qps
        logger.info(f"Updated term qps to {recommended_qps}")
    if recommended_pool_max_workers:
        settings.translation.term_pool_max_workers = recommended_pool_max_workers
        logger.info(f"Updated term pool max workers to {recommended_pool_max_workers}")
    return translator
