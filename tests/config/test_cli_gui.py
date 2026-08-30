"""WebUI entry must not detach from the console / asyncio.run."""

from __future__ import annotations

import sys

import pytest

from vipdftranslate.main import _wants_gui
from vipdftranslate.main import cli


def test_wants_gui_flag_and_alias():
    assert _wants_gui(["prog", "--gui"]) is True
    assert _wants_gui(["prog", "--gui", "--disable-https"]) is True
    assert _wants_gui(["prog", "file.pdf"]) is False
    assert _wants_gui(["prog", "-i"]) is False


def test_cli_gui_does_not_call_asyncio_run(monkeypatch):
    from vipdftranslate import main as mainmod

    ran = {"asyncio": False, "gui": False}

    def fake_run(_coro):
        ran["asyncio"] = True
        return 0

    monkeypatch.setattr(mainmod.asyncio, "run", fake_run)
    monkeypatch.setattr(mainmod, "_run_gui", lambda: ran.__setitem__("gui", True) or 0)
    monkeypatch.setattr(sys, "argv", ["vipdftranslate", "--gui", "--disable-https"])
    with pytest.raises(SystemExit) as exc:
        cli()
    assert exc.value.code == 0
    assert ran["gui"] is True
    assert ran["asyncio"] is False


def test_cli_non_gui_uses_asyncio_run(monkeypatch):
    from vipdftranslate import main as mainmod

    ran = {"asyncio": False}

    async def fake_main():
        return 0

    def fake_run(coro):
        ran["asyncio"] = True
        coro.close()
        return 0

    monkeypatch.setattr(mainmod, "main", fake_main)
    monkeypatch.setattr(mainmod.asyncio, "run", fake_run)
    monkeypatch.setattr(sys, "argv", ["vipdftranslate", "--version"])
    with pytest.raises(SystemExit):
        cli()
    assert ran["asyncio"] is True
