"""Item name normalization for matching history, carryover, and recipes."""

from __future__ import annotations

import re
import unicodedata


_SIZE = re.compile(
    r"\b\d+(\.\d+)?\s*(oz|lb|lbs|g|kg|ml|l|ct|pk|pack|count|gallon|gal)\b",
    re.I,
)
_NON_ALNUM = re.compile(r"[^a-z0-9\s]")
_SPACE = re.compile(r"\s+")


def normalize_name(name: str) -> str:
    """Lowercase, strip size noise, collapse whitespace for matching keys."""
    if not name:
        return ""
    text = unicodedata.normalize("NFKD", name)
    text = text.encode("ascii", "ignore").decode("ascii")
    text = text.lower().strip()
    text = _SIZE.sub(" ", text)
    text = _NON_ALNUM.sub(" ", text)
    text = _SPACE.sub(" ", text).strip()
    return text


def display_name(name: str) -> str:
    """Title-ish clean display name."""
    cleaned = re.sub(r"\s+", " ", (name or "").strip())
    if not cleaned:
        return ""
    return cleaned[:1].upper() + cleaned[1:] if len(cleaned) > 1 else cleaned.upper()
