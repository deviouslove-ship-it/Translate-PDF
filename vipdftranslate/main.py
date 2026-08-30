#!/usr/bin/env python3
"""A command line tool for extracting text and images from PDF and
output it to plain text, html, xml or tags.
"""

from __future__ import annotations

import asyncio
import logging
import sys

import babeldoc.assets.assets

from vipdftranslate.config import ConfigManager
from vipdftranslate.high_level import do_translate_file_async

__version__ = "0.1.0"

logger = logging.getLogger(__name__)


def _alias_gui_flag() -> None:
    # Friendly alias from the spec: `vipdftranslate -i` launches the WebUI.
    sys.argv = ["--gui" if arg == "-i" else arg for arg in sys.argv]


def _wants_gui(argv: list[str] | None = None) -> bool:
    args = sys.argv if argv is None else argv
    return any(arg == "--gui" or arg.startswith("--gui=") for arg in args)


def _prepare_settings():
    from rich.logging import RichHandler

    _alias_gui_flag()
    logging.basicConfig(level=logging.INFO, handlers=[RichHandler()])

    try:
        settings = ConfigManager().initialize_config()
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        return None
    if settings.basic.debug:
        logging.getLogger().setLevel(logging.DEBUG)

    logging.getLogger("httpx").setLevel("CRITICAL")
    logging.getLogger("httpx").propagate = False
    logging.getLogger("openai").setLevel("CRITICAL")
    logging.getLogger("openai").propagate = False
    logging.getLogger("httpcore").setLevel("CRITICAL")
    logging.getLogger("httpcore").propagate = False
    logging.getLogger("http11").setLevel("CRITICAL")
    logging.getLogger("http11").propagate = False

    for v in logging.Logger.manager.loggerDict.values():
        if getattr(v, "name", None) is None:
            continue
        if (
            v.name.startswith("pdfminer")
            or v.name.startswith("peewee")
            or v.name.startswith("httpx")
            or "http11" in v.name
            or "openai" in v.name
            or "pdfminer" in v.name
        ):
            v.disabled = True
            v.propagate = False

    logger.debug(
        "config ready engine=%s lang=%s->%s",
        getattr(settings.translate_engine_settings, "translate_engine_type", None),
        settings.translation.lang_in,
        settings.translation.lang_out,
    )
    return settings


def _run_gui() -> int:
    """Start WebUI on the main thread so closing the console frees the port."""
    settings = _prepare_settings()
    if settings is None:
        return 1
    if settings.basic.version:
        print(f"vipdftranslate version: {__version__}")
        return 0
    logger.info("Warmup babeldoc assets...")
    babeldoc.assets.assets.warmup()
    if settings.basic.warmup:
        return 0
    from vipdftranslate.http_api import serve

    serve(
        host=settings.gui_settings.server_host,
        port=settings.gui_settings.server_port,
        auth_file=settings.gui_settings.auth_file,
        welcome_page=settings.gui_settings.welcome_page,
        use_https=not settings.gui_settings.disable_https,
    )
    return 0


async def main() -> int:
    settings = _prepare_settings()
    if settings is None:
        return 1

    if settings.basic.version:
        print(f"vipdftranslate version: {__version__}")
        return 0

    logger.info("Warmup babeldoc assets...")
    babeldoc.assets.assets.warmup()
    if settings.basic.warmup:
        return 0

    if settings.basic.gui:
        from vipdftranslate.http_api import serve

        serve(
            host=settings.gui_settings.server_host,
            port=settings.gui_settings.server_port,
            auth_file=settings.gui_settings.auth_file,
            welcome_page=settings.gui_settings.welcome_page,
            use_https=not settings.gui_settings.disable_https,
        )
        return 0

    if not settings.basic.input_files:
        print(
            "Error: Cần ít nhất một file PDF. Ví dụ: vipdftranslate tai-lieu.pdf",
            file=sys.stderr,
        )
        return 1
    error_count = await do_translate_file_async(settings, ignore_error=True)
    return 1 if error_count else 0


def cli():
    _alias_gui_flag()
    if _wants_gui():
        sys.exit(_run_gui())
    sys.exit(asyncio.run(main()))


if __name__ == "__main__":
    cli()
