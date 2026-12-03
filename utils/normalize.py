"""Normalization helpers for titles, codecs, resolutions, and lookup keys."""

from __future__ import annotations

import re
import unicodedata

from models.movie import MediaStatus
from models.stream import Codec, Resolution

_WHITESPACE_RE = re.compile(r"\s+")
_PUNCT_KEY_RE = re.compile(r"[^a-z0-9\s]+")

_CODEC_PATTERNS: tuple[tuple[re.Pattern[str], Codec], ...] = (
    (re.compile(r"\b(?:x265|hevc|h\.?\s*265)\b", re.IGNORECASE), Codec.X265),
    (re.compile(r"\b(?:x264|avc|h\.?\s*264)\b", re.IGNORECASE), Codec.X264),
)

_RESOLUTION_PATTERNS: tuple[tuple[re.Pattern[str], Resolution], ...] = (
    (re.compile(r"\b(?:2160p|4k|uhd)\b", re.IGNORECASE), Resolution.UHD_2160P),
    (re.compile(r"\b1080p\b", re.IGNORECASE), Resolution.FHD_1080P),
    (re.compile(r"\b720p\b", re.IGNORECASE), Resolution.HD_720P),
)


def clean_text(text: str) -> str:
    """Normalize Unicode, replace non-breaking spaces, and collapse whitespace."""
    normalized = unicodedata.normalize("NFKC", text).replace("\xa0", " ")
    return _WHITESPACE_RE.sub(" ", normalized).strip()


def normalize_title_key(title: str) -> str:
    """Build a canonical lowercase alphanumeric key for title deduplication."""
    cleaned = clean_text(title).lower()
    cleaned = cleaned.replace("&", " and ")
    cleaned = _PUNCT_KEY_RE.sub(" ", cleaned)
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def directors_overlap(director_a: str | None, director_b: str | None) -> bool | None:
    """Compare two comma-separated director strings.

    Returns True if they share a director, False if both are populated and differ,
    or None if at least one side has no director information.
    """
    if not director_a or not director_b:
        return None
    set_a = {normalize_title_key(part) for part in director_a.split(",") if part.strip()}
    set_b = {normalize_title_key(part) for part in director_b.split(",") if part.strip()}
    set_a.discard("")
    set_b.discard("")
    if not set_a or not set_b:
        return None
    return bool(set_a & set_b)


def is_same_work(
    title_a: str,
    year_a: int | None,
    director_a: str | None,
    title_b: str,
    year_b: int | None,
    director_b: str | None,
) -> bool:
    """Determine if two catalog entries represent the same movie/series.

    Uses director overlap when available to distinguish remakes/same-name titles;
    falls back to exact year match only when directors cannot be compared. If
    uncertain (cannot decide), returns False so both titles remain visible.
    """
    if normalize_title_key(title_a) != normalize_title_key(title_b):
        return False

    dir_match = directors_overlap(director_a, director_b)
    if dir_match is True:
        return True
    if dir_match is False:
        return False

    return year_a is not None and year_b is not None and year_a == year_b


def normalize_codec(text: str) -> Codec | None:
    """Detect and normalize video codec (HEVC/H265 -> x265, AVC/H264 -> x264)."""
    cleaned = clean_text(text)
    for pattern, codec in _CODEC_PATTERNS:
        if pattern.search(cleaned):
            return codec
    return None


def detect_resolution(text: str) -> Resolution | None:
    """Detect supported resolution (2160p/4K, 1080p, 720p) from a release string."""
    cleaned = clean_text(text)
    for pattern, resolution in _RESOLUTION_PATTERNS:
        if pattern.search(cleaned):
            return resolution
    return None


def format_release_tag(status: MediaStatus, has_1080p: bool = True) -> str:
    """Map release status and quality to 'FHD'/'HD' (official) or 'PRE' (pre-release)."""
    if status == MediaStatus.PRE_RELEASE:
        return "PRE"
    return "FHD" if has_1080p else "HD"


def format_title_with_year(title: str, year: int | None) -> str:
    """Format title with optional release year (e.g. 'Hope (2026)')."""
    if year is not None:
        return f"{title} ({year})"
    return title


def format_display_title(
    title: str,
    year: int | None,
    status: MediaStatus,
    *,
    include_status: bool = True,
) -> str:
    """Format title as 'Title (Year)' or 'Title (Year) HDRip/PRE'."""
    base = format_title_with_year(title, year)
    if not include_status:
        return base
    return f"{base} {format_release_tag(status)}"
