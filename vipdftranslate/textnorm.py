"""Normalize Vietnamese translation text for PDF, DOCX, and copy-paste."""

from __future__ import annotations

import re
import unicodedata

_KEEP_CONTROLS = {"\n", "\t"}
_SPACE_RUN = re.compile(r"[ \t]+")
_BLANK_LINES = re.compile(r"\n{3,}")
_LIST_RE = re.compile(
    r"^(?P<mark>(?:\d{1,3}[\.\)]|[A-Za-z][\.\)]|[-–—•●])\s+)(?P<body>.+)$",
    re.S,
)


def clean_vi_text(text: str | None) -> str:
    """NFC-normalize, turn control chars into spaces, collapse whitespace.

    BabelDOC Strict typesetting and some MT backends inject Cc characters
    (e.g. U+0003) between glyphs; those break copy/search and Word export.
    """
    if not text:
        return ""
    text = unicodedata.normalize("NFC", str(text))
    out: list[str] = []
    for ch in text:
        if ch in _KEEP_CONTROLS:
            out.append(ch)
            continue
        cat = unicodedata.category(ch)
        if cat[0] == "C":
            out.append(" ")
            continue
        out.append(ch)
    text = "".join(out).replace("\u00a0", " ")
    text = _SPACE_RUN.sub(" ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = _BLANK_LINES.sub("\n\n", text)
    return text.strip()


def split_list_marker(text: str) -> tuple[str | None, str]:
    """Return (marker, body) for numbered/bulleted lines; else (None, text)."""
    cleaned = clean_vi_text(text)
    match = _LIST_RE.match(cleaned)
    if not match:
        return None, cleaned
    return match.group("mark").strip(), match.group("body").strip()
