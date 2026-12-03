"""Classification rules for language, release status, and media type."""

from __future__ import annotations

import re

from models.movie import MediaStatus
from models.stream import MediaType
from utils.normalize import clean_text

_TELUGU_RE = re.compile(r"\btelugu\b", re.IGNORECASE)

# PRE-RELEASE keywords take strict precedence over RELEASED keywords.
_PRE_RELEASE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\[\s*PRE\s*\]", re.IGNORECASE),
    re.compile(r"\bPRE[-\s]?DVD\b", re.IGNORECASE),
    re.compile(r"\bPDVD\b", re.IGNORECASE),
    re.compile(r"\bDVDSCR\b", re.IGNORECASE),
    re.compile(r"\bHDTS\b", re.IGNORECASE),
    re.compile(r"\b(?:HD)?CAM(?:RIP)?\b", re.IGNORECASE),
    re.compile(r"\bTC\b", re.IGNORECASE),
    re.compile(r"\bHQ[\s-]+AUDIO\b", re.IGNORECASE),
)

_RELEASED_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\[\s*WEB\s*\]", re.IGNORECASE),
    re.compile(r"\bWEB[-\s]?DL\b", re.IGNORECASE),
    re.compile(r"\bWEBRIP\b", re.IGNORECASE),
    re.compile(r"\[\s*BLU[-\s]?RAY\s*\]|\bBLU[-\s]?RAY\b", re.IGNORECASE),
    re.compile(r"\bBDRIP\b", re.IGNORECASE),
    re.compile(r"\bBRRIP\b", re.IGNORECASE),
    re.compile(r"\[\s*HDTV\s*\]|\bHDTV\b", re.IGNORECASE),
    re.compile(r"\[\s*DVD\s*\]|\bDVDRIP\b", re.IGNORECASE),
    re.compile(r"\[\s*HDRIP\s*\]|\bHDRIP\b", re.IGNORECASE),
    re.compile(r"\[\s*OTT\s*\]|\bOTT\b", re.IGNORECASE),
)

_SERIES_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bS\d{1,2}\s*E\d{1,4}\b", re.IGNORECASE),
    re.compile(r"\bS\d{1,2}\s*EP\s*\(?\s*\d{1,4}", re.IGNORECASE),
    re.compile(r"\bSEASON\s*\d{1,2}\b", re.IGNORECASE),
    re.compile(r"\bEP\s*\(?\s*\d{1,4}(?:\s*[-–]\s*\d{1,4})?\s*\)?\b", re.IGNORECASE),
)


def contains_telugu(text: str) -> bool:
    """Return True only when the title/text explicitly includes Telugu."""
    if not text:
        return False
    return bool(_TELUGU_RE.search(clean_text(text)))


def classify_release_status(text: str) -> MediaStatus | None:
    """Classify release status as 'pre-release' or 'released'.

    PRE-RELEASE always wins if any PRE keyword is present, even if WEB-DL
    or other released keywords also appear. Returns None if no known keyword matches.
    """
    cleaned = clean_text(text)
    if not cleaned:
        return None

    for pattern in _PRE_RELEASE_PATTERNS:
        if pattern.search(cleaned):
            return MediaStatus.PRE_RELEASE

    for pattern in _RELEASED_PATTERNS:
        if pattern.search(cleaned):
            return MediaStatus.RELEASED

    return None


def is_series_title(text: str) -> bool:
    """Return True if the title matches any TV series / episode pattern."""
    cleaned = clean_text(text)
    return any(pattern.search(cleaned) for pattern in _SERIES_PATTERNS)


def classify_media_type(text: str) -> MediaType:
    """Classify a release title as series or movie."""
    return MediaType.SERIES if is_series_title(text) else MediaType.MOVIE
