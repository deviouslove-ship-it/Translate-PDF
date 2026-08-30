"""Provider/config tests for Gemini and the Google web adapter."""

from __future__ import annotations

import html

import pytest


class _Response:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code
        self.reason_phrase = "OK"
        self.text = ""

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


def test_gemini_settings_require_and_clean_key():
    from vipdftranslate.config.translate_engine_model import GeminiSettings

    settings = GeminiSettings(
        gemini_api_key="  secret  ", gemini_model="  models/gemini-test  "
    )
    settings.validate_settings()
    assert settings.gemini_api_key == "secret"
    assert settings.gemini_model == "models/gemini-test"
    with pytest.raises(ValueError, match="Gemini API key"):
        GeminiSettings(gemini_api_key=" ").validate_settings()
    with pytest.raises(ValueError, match="Gemini model"):
        GeminiSettings(gemini_api_key="secret", gemini_model=" ").validate_settings()


def test_gemini_model_listing_paginates_and_filters(monkeypatch):
    from vipdftranslate import http_api

    calls = []
    pages = [
        _Response(
            {
                "models": [
                    {
                        "name": "models/gemini-a",
                        "supportedGenerationMethods": ["generateContent"],
                    },
                    {
                        "name": "models/embed-a",
                        "supportedGenerationMethods": ["embedContent"],
                    },
                ],
                "nextPageToken": "page-2",
            }
        ),
        _Response(
            {
                "models": [
                    {
                        "name": "models/gemini-b",
                        "supportedGenerationMethods": ["generateContent"],
                    }
                ]
            }
        ),
    ]

    class Client:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def get(self, url, **kwargs):
            calls.append((url, kwargs))
            return pages.pop(0)

    monkeypatch.setattr(http_api.httpx, "Client", Client)
    result = http_api.list_gemini_models("secret", page_size=1)
    assert result["ok"] is True
    assert result["models"] == ["gemini-a", "gemini-b"]
    assert calls[0][0].endswith("/models")
    assert "secret" not in calls[0][0]
    assert calls[0][1]["headers"]["x-goog-api-key"] == "secret"
    assert calls[1][1]["params"]["pageToken"] == "page-2"


def test_gemini_model_listing_allows_empty_result_and_missing_key(monkeypatch):
    from vipdftranslate import http_api

    class Client:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def get(self, *_args, **_kwargs):
            return _Response({"models": []})

    monkeypatch.setattr(http_api.httpx, "Client", Client)
    assert http_api.list_gemini_models("secret")["models"] == []
    assert http_api.list_gemini_models(" ")["ok"] is False


def test_gemini_probe_uses_selected_model_and_header(monkeypatch):
    from vipdftranslate import http_api

    observed = {}

    class Client:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, url, **kwargs):
            observed.update(url=url, kwargs=kwargs)
            return _Response({"candidates": [{"content": {"parts": [{"text": "OK"}]}}]})

    monkeypatch.setattr(http_api.httpx, "Client", Client)
    result = http_api.probe_gemini("secret", "models/gemini-test")
    assert result["ok"] is True
    assert observed["url"].endswith("/models/gemini-test:generateContent")
    assert "secret" not in observed["url"]
    assert observed["kwargs"]["headers"]["x-goog-api-key"] == "secret"
    assert observed["kwargs"]["json"]["contents"][0]["parts"][0]["text"] == (
        "Reply with exactly OK."
    )


@pytest.mark.parametrize(
    ("status", "marker"),
    [
        (401, "key"),
        (403, "key"),
        (404, "model"),
        (429, "quota"),
    ],
)
def test_gemini_probe_distinguishes_api_errors(monkeypatch, status, marker):
    from vipdftranslate import http_api

    class Client:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, *_args, **_kwargs):
            return _Response({"error": {"message": "secret details"}}, status)

    monkeypatch.setattr(http_api.httpx, "Client", Client)
    result = http_api.probe_gemini("secret", "gemini-test")
    assert result["ok"] is False
    assert marker in result["error"].lower()
    assert "secret" not in result["error"]


def test_gemini_probe_timeout_is_safe(monkeypatch):
    from vipdftranslate import http_api

    class Client:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, *_args, **_kwargs):
            raise http_api.httpx.TimeoutException("timeout")

    monkeypatch.setattr(http_api.httpx, "Client", Client)
    result = http_api.probe_gemini("secret", "gemini-test")
    assert result["ok"] is False
    assert "timeout" in result["error"].lower()


def test_gemini_probe_retries_transient_failure_once(monkeypatch):
    from vipdftranslate import http_api

    calls = 0

    class Client:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, *_args, **_kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                return _Response({}, 429)
            return _Response({"candidates": [{"content": {"parts": [{"text": "OK"}]}}]})

    monkeypatch.setattr(http_api.httpx, "Client", Client)
    result = http_api.probe_gemini("secret", "gemini-test")
    assert result["ok"] is True
    assert calls == 2


def test_gemini_adapter_sends_selected_model(monkeypatch):
    from vipdftranslate.config.model import SettingsModel
    from vipdftranslate.config.translate_engine_model import GeminiSettings
    from vipdftranslate.translator.translator_impl import gemini

    observed = {}

    class Session:
        def post(self, url, **kwargs):
            observed.update(url=url, kwargs=kwargs)
            return _Response(
                {"candidates": [{"content": {"parts": [{"text": "Xin chào"}]}}]}
            )

    monkeypatch.setattr(gemini.requests, "Session", lambda: Session())
    settings = SettingsModel(
        translate_engine_settings=GeminiSettings(
            gemini_api_key="secret", gemini_model="gemini-test"
        )
    )
    translator = gemini.GeminiTranslator(settings, None)
    assert translator.do_translate("Hello") == "Xin chào"
    assert observed["url"].endswith("/models/gemini-test:generateContent")
    assert observed["kwargs"]["headers"]["x-goog-api-key"] == "secret"
    assert observed["kwargs"]["json"]["contents"][0]["parts"][0]["text"].endswith(
        "Input:\n\nHello"
    )
    assert translator.cache.params["model"] == "gemini-test"


def test_google_long_text_split_preserves_placeholder():
    from vipdftranslate.translator.translator_impl.google import split_google_text

    text = "a" * 4999 + "{v1}" + "b" * 100
    chunks = split_google_text(text)
    assert "".join(chunks) == text
    assert "{v1}" in chunks[1]
    assert all(len(chunk) <= 5000 for chunk in chunks)


def test_google_adapter_translates_all_chunks_and_keeps_boundaries(monkeypatch):
    from vipdftranslate.config.model import SettingsModel
    from vipdftranslate.config.translate_engine_model import GoogleSettings
    from vipdftranslate.translator.translator_impl import google
    from vipdftranslate.translator.translator_impl.google import split_google_text

    text = ("word " * 1100) + "{v1} tail"
    source_chunks = split_google_text(text)
    seen: list[str] = []

    class Session:
        def get(self, _url, **kwargs):
            chunk = kwargs["params"]["q"]
            seen.append(chunk)
            response = _Response({})
            response.text = (
                '<div class="result-container">' + html.escape(chunk) + "</div>"
            )
            return response

    monkeypatch.setattr(google.requests, "Session", lambda: Session())
    settings = SettingsModel(translate_engine_settings=GoogleSettings())
    translator = google.GoogleTranslator(settings, None)
    assert translator.do_translate(text) == text.strip()
    assert seen == source_chunks


def test_google_adapter_rejects_lost_placeholder(monkeypatch):
    from vipdftranslate.config.model import SettingsModel
    from vipdftranslate.config.translate_engine_model import GoogleSettings
    from vipdftranslate.translator.translator_impl import google

    class Session:
        def get(self, *_args, **_kwargs):
            response = _Response({})
            response.text = '<div class="result-container">translated</div>'
            return response

    monkeypatch.setattr(google.requests, "Session", lambda: Session())
    translator = google.GoogleTranslator(
        SettingsModel(translate_engine_settings=GoogleSettings()), None
    )
    with pytest.raises(RuntimeError, match="placeholder"):
        translator.do_translate("keep {v1}")


def test_google_probe_requires_parseable_result(monkeypatch):
    from vipdftranslate import http_api

    class Client:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def get(self, *_args, **_kwargs):
            response = _Response({})
            response.text = "<html>blocked</html>"
            return response

    monkeypatch.setattr(http_api.httpx, "Client", Client)
    result = http_api.probe_google()
    assert result["ok"] is False
    assert "parse" in result["error"]
