import os
from pathlib import Path


def _redirect_babeldoc_cache() -> None:
    """Keep BabelDOC models/fonts inside VIPDF_CACHE_DIR (portable bundle)."""
    override = os.environ.get("VIPDF_CACHE_DIR")
    if not override:
        return
    cache = Path(override) / "babeldoc"
    tik = cache / "tiktoken"
    cache.mkdir(parents=True, exist_ok=True)
    tik.mkdir(parents=True, exist_ok=True)
    import babeldoc.const as babeldoc_const

    babeldoc_const.CACHE_FOLDER = cache
    babeldoc_const.TIKTOKEN_CACHE_FOLDER = tik
    os.environ["TIKTOKEN_CACHE_DIR"] = str(tik)


_redirect_babeldoc_cache()

from vipdftranslate.config import BingSettings
from vipdftranslate.config import DeepLSettings
from vipdftranslate.config import GeminiSettings
from vipdftranslate.config import GoogleSettings
from vipdftranslate.config import OllamaSettings
from vipdftranslate.config import OpenAICompatibleSettings
from vipdftranslate.config import OpenAISettings
from vipdftranslate.config.main import ConfigManager
from vipdftranslate.config.model import BasicSettings
from vipdftranslate.config.model import PDFSettings
from vipdftranslate.config.model import SettingsModel
from vipdftranslate.config.model import TranslationSettings
from vipdftranslate.config.model import WatermarkOutputMode
from vipdftranslate.high_level import create_babeldoc_config
from vipdftranslate.high_level import do_translate_async_stream
from vipdftranslate.high_level import do_translate_file
from vipdftranslate.high_level import do_translate_file_async

# from vipdftranslate.high_level import translate, translate_stream

__version__ = "0.1.0"
__author__ = "ViPDFTranslate Maintainer"
__license__ = "AGPL-3.0"
__maintainer__ = "ViPDFTranslate Maintainer"

__all__ = [
    "SettingsModel",
    "BasicSettings",
    "OpenAISettings",
    "BingSettings",
    "GoogleSettings",
    "GeminiSettings",
    "DeepLSettings",
    "OllamaSettings",
    "OpenAICompatibleSettings",
    "PDFSettings",
    "TranslationSettings",
    "WatermarkOutputMode",
    "do_translate_file_async",
    "do_translate_file",
    "do_translate_async_stream",
    "create_babeldoc_config",
    "ConfigManager",
]
