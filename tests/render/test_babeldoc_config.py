"""Focused tests for BabelDOC 0.6 PDF preservation options."""

from pathlib import Path

from vipdftranslate.config.model import BasicSettings
from vipdftranslate.config.model import PDFSettings
from vipdftranslate.config.model import SettingsModel
from vipdftranslate.config.model import TranslationSettings
from vipdftranslate.config.translate_engine_model import OpenAISettings


def _settings(pdf: PDFSettings) -> SettingsModel:
    return SettingsModel(
        basic=BasicSettings(),
        translation=TranslationSettings(output="/tmp"),
        pdf=pdf,
        translate_engine_settings=OpenAISettings(openai_api_key="test-key"),
    )


def test_create_babeldoc_config_forwards_preservation_options(monkeypatch, tmp_path):
    from vipdftranslate import high_level

    captured = {}

    class FakeConfig:
        @staticmethod
        def create_max_pages_per_part_split_strategy(value):
            return ("max-pages", value)

        def __init__(self, **kwargs):
            captured.update(kwargs)

    translator = object()
    monkeypatch.setattr(high_level, "BabelDOCConfig", FakeConfig)
    monkeypatch.setattr(high_level, "get_translator", lambda settings: translator)
    monkeypatch.setattr(high_level, "get_term_translator", lambda settings: translator)

    settings = _settings(
        PDFSettings(
            translate_table_text=True,
            add_formula_placehold_hint=True,
            enable_graphic_element_process=False,
            skip_form_render=True,
            skip_curve_render=True,
            remove_non_formula_lines=True,
            no_remove_non_formula_lines=False,
        )
    )

    high_level.create_babeldoc_config(settings, Path(tmp_path / "source.pdf"))

    assert captured["table_model"] is None
    assert captured["add_formula_placehold_hint"] is True
    assert captured["enable_graphic_element_process"] is False
    assert captured["skip_form_render"] is True
    assert captured["skip_curve_render"] is True
    assert captured["remove_non_formula_lines"] is True


def test_line_removal_is_disabled_by_default_and_legacy_guard_wins(monkeypatch):
    from vipdftranslate import high_level

    captured = {}

    class FakeConfig:
        @staticmethod
        def create_max_pages_per_part_split_strategy(value):
            return ("max-pages", value)

        def __init__(self, **kwargs):
            captured.update(kwargs)

    translator = object()
    monkeypatch.setattr(high_level, "BabelDOCConfig", FakeConfig)
    monkeypatch.setattr(high_level, "get_translator", lambda settings: translator)
    monkeypatch.setattr(high_level, "get_term_translator", lambda settings: translator)

    settings = _settings(
        PDFSettings(remove_non_formula_lines=True, no_remove_non_formula_lines=True)
    )
    high_level.create_babeldoc_config(settings, Path("source.pdf"))

    assert captured["remove_non_formula_lines"] is False
