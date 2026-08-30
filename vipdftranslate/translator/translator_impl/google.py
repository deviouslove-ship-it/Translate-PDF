import html
import logging
import re

import requests
from requests.exceptions import RequestException
from tenacity import before_sleep_log
from tenacity import retry
from tenacity import retry_if_exception_type
from tenacity import stop_after_attempt
from tenacity import wait_exponential
from vipdftranslate.config.model import SettingsModel
from vipdftranslate.textnorm import clean_vi_text
from vipdftranslate.translator.base_rate_limiter import BaseRateLimiter
from vipdftranslate.translator.base_translator import BaseTranslator

logger = logging.getLogger(__name__)

GOOGLE_MAX_TEXT_LENGTH = 5000
_PROTECTED_TOKEN = re.compile(r"\{[^{}\r\n]{1,200}\}|<[^>\r\n]{1,200}>")
_PROTECTED_RESPONSE_TOKEN = re.compile(
    r"\{[^{}\r\n]{1,200}\}|</?style\b[^>\r\n]{0,200}>",
    flags=re.IGNORECASE,
)


def _placeholder_signature(text: str) -> list[str]:
    """Return placeholder tokens in source order for integrity checks."""
    return _PROTECTED_TOKEN.findall(text or "")


def _strip_google_markup(content: str) -> str:
    """Remove response markup while retaining source placeholders."""
    content = html.unescape(content or "")
    protected: list[str] = []

    def _mask(match: re.Match[str]) -> str:
        protected.append(match.group(0))
        return f"__VIPDF_PLACEHOLDER_{len(protected) - 1}__"

    # Formula/style placeholders use angle brackets too. Mask those known
    # placeholders before stripping ordinary HTML tags.
    masked = _PROTECTED_RESPONSE_TOKEN.sub(_mask, content)
    masked = re.sub(r"<[^>]+>", "", masked)
    for index, token in enumerate(protected):
        masked = masked.replace(f"__VIPDF_PLACEHOLDER_{index}__", token)
    return masked


def extract_google_translation(response_text: str) -> str | None:
    """Extract translated text from Google Translate's mobile HTML."""
    match = re.search(
        r"<(?P<tag>[A-Za-z][\w:-]*)\b[^>]*\bclass=[\"\'][^\"\']*\b(?:t0|result-container)\b[^\"\']*[\"\'][^>]*>"
        r"(?P<body>.*?)</(?P=tag)\s*>",
        response_text or "",
        flags=re.IGNORECASE | re.DOTALL,
    )
    if match is None:
        match = re.search(
            r'class=["\'][^"\']*\b(?:t0|result-container)\b[^"\']*["\'][^>]*>(.*?)<',
            response_text or "",
            flags=re.IGNORECASE | re.DOTALL,
        )
    if match is None:
        return None
    content = match.groupdict().get("body") if match.groupdict() else None
    if content is None:
        content = match.group(1)
    result = _strip_google_markup(content).strip()
    return result or None


def _join_google_chunks(source_chunks: list[str], translated_chunks: list[str]) -> str:
    """Join independently translated chunks without dropping source spacing."""
    joined = ""
    for index, translated in enumerate(translated_chunks):
        if index:
            previous_source = source_chunks[index - 1]
            current_source = source_chunks[index]
            trailing = re.search(r"\s+$", previous_source)
            leading = re.match(r"^\s+", current_source)
            boundary = (
                trailing.group(0) if trailing else leading.group(0) if leading else ""
            )
            if boundary and not joined.endswith(boundary):
                joined += boundary
        joined += translated
    return joined


def split_google_text(text: str, max_length: int = GOOGLE_MAX_TEXT_LENGTH) -> list[str]:
    """Split long input without cutting markup/formula placeholders."""
    if max_length < 1:
        raise ValueError("Google Translate chunk size must be greater than 0")
    if len(text) <= max_length:
        return [text]

    spans = [match.span() for match in _PROTECTED_TOKEN.finditer(text)]
    chunks: list[str] = []
    start = 0
    while start < len(text):
        target = min(start + max_length, len(text))
        cut = target
        for pos in range(target, start, -1):
            if text[pos - 1].isspace() or text[pos - 1] in ".,;:!?)]}。！？；：、":
                cut = pos
                break

        for span_start, span_end in spans:
            if span_start < cut < span_end:
                if span_start == start and span_end <= target:
                    cut = span_end
                else:
                    cut = span_start
                break

        if cut <= start:
            raise ValueError(
                "Google Translate could not split text without breaking a placeholder"
            )
        chunks.append(text[start:cut])
        start = cut
    return chunks


class GoogleTranslator(BaseTranslator):
    name = "google"
    lang_map = {"zh": "zh-CN"}

    def __init__(
        self,
        settings: SettingsModel,
        rate_limiter: BaseRateLimiter,
    ):
        super().__init__(settings, rate_limiter)
        self.session = requests.Session()
        self.endpoint = "https://translate.google.com/m"
        self.headers = {
            "User-Agent": "Mozilla/4.0 (compatible;MSIE 6.0;Windows NT 5.1;SV1;.NET CLR 1.1.4322;.NET CLR 2.0.50727;.NET CLR 3.0.04506.30)"  # noqa: E501
        }

    @retry(
        retry=retry_if_exception_type(RequestException),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=15),
        before_sleep=before_sleep_log(logger, logging.WARNING),
    )
    def do_translate(self, text, rate_limit_params: dict = None):
        del rate_limit_params
        source_placeholders = _placeholder_signature(text)
        chunks = split_google_text(text)
        translated: list[str] = []
        for chunk in chunks:
            response = self.session.get(
                self.endpoint,
                params={"tl": self.lang_out, "sl": self.lang_in, "q": chunk},
                headers=self.headers,
                timeout=30,
            )
            if response.status_code == 429 or response.status_code >= 500:
                response.raise_for_status()
            if response.status_code >= 400:
                raise RuntimeError(
                    "Google Translate từ chối yêu cầu "
                    f"(HTTP {response.status_code}). Thử lại sau hoặc dùng DeepL/OpenAI."
                )
            result = extract_google_translation(response.text)
            if result is None:
                raise RuntimeError(
                    "Google Translate không trả về kết quả (trang đổi hoặc bị chặn). "
                    "Thử lại, đổi mạng, hoặc dùng DeepL / OpenAI-compatible."
                )
            if _placeholder_signature(chunk) != _placeholder_signature(result):
                raise RuntimeError(
                    "Google Translate làm mất hoặc làm hỏng placeholder trong kết quả."
                )
            translated.append(result)
        result = _join_google_chunks(chunks, translated)
        if _placeholder_signature(result) != source_placeholders:
            raise RuntimeError(
                "Google Translate làm mất hoặc làm hỏng placeholder trong kết quả."
            )
        return clean_vi_text(result)
