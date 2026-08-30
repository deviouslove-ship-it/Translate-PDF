"""Google Gemini REST API translator.

The project intentionally uses the REST API directly instead of adding the
Gemini SDK.  This keeps the adapter aligned with the existing requests-based
Google web adapter and makes the request shape explicit for tests and users.
"""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

import requests
from tenacity import before_sleep_log
from tenacity import retry
from tenacity import retry_if_exception_type
from tenacity import stop_after_attempt
from tenacity import wait_exponential
from vipdftranslate.config.model import SettingsModel
from vipdftranslate.translator.base_rate_limiter import BaseRateLimiter
from vipdftranslate.translator.base_translator import BaseTranslator

logger = logging.getLogger(__name__)

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"


class GeminiAPIError(RuntimeError):
    """An error returned by the Gemini API.

    ``status_code`` is kept for callers that need to distinguish invalid
    credentials, unavailable models, and quota/rate-limit responses.  Error
    messages never include the API key.
    """

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class GeminiRetryableError(GeminiAPIError):
    """A bounded-retry Gemini failure (network, 408, 429, or 5xx)."""


def _model_id(model: str) -> str:
    """Return the REST path model id for either accepted spelling."""
    cleaned = (model or "").strip()
    if cleaned.startswith("models/"):
        cleaned = cleaned[len("models/") :]
    return cleaned.strip("/")


def _response_error(response: requests.Response) -> str:
    """Read a short server error without echoing request credentials."""
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        detail = payload.get("error")
        if isinstance(detail, dict):
            message = detail.get("message")
            if isinstance(message, str) and message.strip():
                return message.strip()[:240]
    reason = getattr(response, "reason", "request failed") or "request failed"
    return str(reason).strip()[:240]


def extract_gemini_text(payload: dict[str, Any]) -> str:
    """Extract text from a Gemini ``generateContent`` response.

    Gemini can return several parts (and occasionally a candidate without a
    text part).  Joining all text parts avoids silently dropping translated
    content.  A response with no usable text is an error, not an empty
    translation that could be cached.
    """
    candidates = payload.get("candidates") if isinstance(payload, dict) else None
    finish_reasons: list[str] = []
    if isinstance(candidates, list):
        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            content = candidate.get("content")
            parts = content.get("parts") if isinstance(content, dict) else None
            if not isinstance(parts, list):
                continue
            text_parts = [
                part.get("text")
                for part in parts
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            ]
            text = "".join(text_parts).strip()
            if text:
                return text
            finish_reason = candidate.get("finishReason")
            if finish_reason:
                finish_reasons.append(str(finish_reason))

    if finish_reasons:
        raise GeminiAPIError(
            "Gemini returned no text (finish reason: "
            + ", ".join(finish_reasons)
            + ")."
        )

    feedback = payload.get("promptFeedback") if isinstance(payload, dict) else None
    if isinstance(feedback, dict) and feedback.get("blockReason"):
        raise GeminiAPIError(f"Gemini blocked the request ({feedback['blockReason']}).")
    raise GeminiAPIError("Gemini returned no text content.")


class GeminiTranslator(BaseTranslator):
    """Translate text through Google's Gemini ``generateContent`` endpoint."""

    name = "gemini"

    def __init__(self, settings: SettingsModel, rate_limiter: BaseRateLimiter):
        super().__init__(settings, rate_limiter)
        config = settings.translate_engine_settings
        self.api_key = (config.gemini_api_key or "").strip()
        self.model = _model_id(config.gemini_model)
        if not self.api_key:
            raise ValueError("Gemini API key is required")
        if not self.model:
            raise ValueError("Gemini model is required")
        try:
            self.timeout = (
                float(config.gemini_timeout) if config.gemini_timeout else 30.0
            )
        except (TypeError, ValueError):
            self.timeout = 30.0
        self.endpoint = GEMINI_API_BASE
        self.session = requests.Session()
        self.generation_config = {"temperature": 0}

        # Provider name already separates Gemini from Google Translate web;
        # model and prompt separate Gemini models/prompts within its cache.
        self.add_cache_impact_parameters("model", self.model)
        self.add_cache_impact_parameters("temperature", 0)
        self.add_cache_impact_parameters("prompt", self.prompt(""))

    def _payload(self, text: str, *, with_translation_prompt: bool) -> dict[str, Any]:
        content = self.prompt(text)[0]["content"] if with_translation_prompt else text
        return {
            "contents": [{"role": "user", "parts": [{"text": content}]}],
            "generationConfig": self.generation_config.copy(),
        }

    @retry(
        retry=retry_if_exception_type(GeminiRetryableError),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.5, min=0.2, max=3),
        before_sleep=before_sleep_log(logger, logging.WARNING),
        reraise=True,
    )
    def _generate(self, payload: dict[str, Any]) -> dict[str, Any]:
        model = quote(self.model, safe=".-_")
        url = f"{self.endpoint}/models/{model}:generateContent"
        try:
            response = self.session.post(
                url,
                headers={
                    "Content-Type": "application/json",
                    # Use a header instead of ?key=... so credentials never
                    # appear in browser/server URL logs.
                    "x-goog-api-key": self.api_key,
                },
                json=payload,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise GeminiRetryableError(
                "Gemini request failed (network/timeout)."
            ) from exc

        status = int(getattr(response, "status_code", 0) or 0)
        if status in (401, 403):
            raise GeminiAPIError(
                f"Gemini API key is invalid or not permitted (HTTP {status}).",
                status,
            )
        if status == 404:
            raise GeminiAPIError(
                f"Gemini model '{self.model}' was not found or cannot be used (HTTP 404).",
                status,
            )
        if status == 429:
            raise GeminiRetryableError(
                "Gemini bị giới hạn tần suất hoặc hết quota (HTTP 429).",
                status,
            )
        if status == 408 or status >= 500:
            raise GeminiRetryableError(
                f"Gemini request is temporarily unavailable (HTTP {status}).",
                status,
            )
        if status >= 400:
            detail = _response_error(response).replace(self.api_key, "[redacted]")
            detail_lower = detail.lower()
            if status == 400 and any(
                marker in detail_lower
                for marker in ("model", "not found", "unsupported")
            ):
                raise GeminiAPIError(
                    f"Gemini model '{self.model}' cannot be used (HTTP 400): {detail}",
                    status,
                )
            raise GeminiAPIError(
                f"Gemini API request failed (HTTP {status}): {detail}", status
            )
        try:
            payload_out = response.json()
        except ValueError as exc:
            raise GeminiAPIError("Gemini returned invalid JSON.", status) from exc
        if not isinstance(payload_out, dict):
            raise GeminiAPIError("Gemini returned an invalid response.", status)
        return payload_out

    def do_translate(self, text: str, rate_limit_params: dict | None = None) -> str:
        del rate_limit_params
        return self._remove_cot_content(
            extract_gemini_text(
                self._generate(self._payload(text, with_translation_prompt=True))
            )
        )

    def do_llm_translate(
        self, text: str, rate_limit_params: dict | None = None
    ) -> str | None:
        del rate_limit_params
        if text is None:
            return None
        return self._remove_cot_content(
            extract_gemini_text(
                self._generate(self._payload(text, with_translation_prompt=False))
            )
        )
