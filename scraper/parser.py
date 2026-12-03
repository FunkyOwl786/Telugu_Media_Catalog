"""Title, year, and episode metadata parser."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from models.movie import MediaStatus
from models.stream import MediaType
from scraper.classifiers import classify_media_type, classify_release_status, contains_telugu
from utils.normalize import clean_text

# Episode extraction patterns ordered from most specific to most general.
_SEASON_EP_RANGE_RE = re.compile(
    r"\bS(?P<season>\d{1,2})\s*(?:EP|E)\s*\(?\s*(?P<start>\d{1,4})\s*[-–]\s*(?:E|EP)?\s*(?P<end>\d{1,4})\s*\)?",
    re.IGNORECASE,
)
_SEASON_EP_SINGLE_RE = re.compile(
    r"\bS(?P<season>\d{1,2})\s*(?:EP|E)\s*(?P<ep>\d{1,4})\b",
    re.IGNORECASE,
)
_SEASON_WORD_EP_RANGE_RE = re.compile(
    r"\bSeason\s*(?P<season>\d{1,2})\s*(?:Episode|EP)\s*\(?\s*(?P<start>\d{1,4})\s*[-–]\s*(?P<end>\d{1,4})\s*\)?",
    re.IGNORECASE,
)
_SEASON_WORD_EP_SINGLE_RE = re.compile(
    r"\bSeason\s*(?P<season>\d{1,2})\s*(?:Episode|EP)\s*(?P<ep>\d{1,4})\b",
    re.IGNORECASE,
)
_STANDALONE_EP_RANGE_RE = re.compile(
    r"\bEP\s*\(?\s*(?P<start>\d{1,4})\s*[-–]\s*(?:EP)?\s*(?P<end>\d{1,4})\s*\)?",
    re.IGNORECASE,
)
_STANDALONE_EP_SINGLE_RE = re.compile(
    r"\bEP\s*(?P<ep>\d{1,4})\b",
    re.IGNORECASE,
)

# Year pattern preferring parenthesized release years such as (2026).
_PAREN_YEAR_RE = re.compile(r"\((\d{4})\)")
_BARE_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2})\b")

# Tokens marking where the human title ends and release metadata begins.
_METADATA_BOUNDARY_RE = re.compile(
    r"(?:"
    r"\bS\d{1,2}\s*(?:EP|E)\b"
    r"|\bSeason\s*\d{1,2}\b"
    r"|\bEP\s*\(?\s*\d{1,4}\b"
    r"|\(\s*(?:HD|TRUE|ORG|ORIGINAL|UNTOUCHED|PRE)"
    r"|\[\s*(?:1080p|720p|2160p|4K|PRE|WEB|BluRay|HDTV|DVD|HDRip)"
    r"|\b(?:TRUE\s+)?(?:WEB-?DL|WEBRIP|BLURAY|BLU-RAY|BDRIP|BRRIP|HDRIP|DVDRIP|HDTV|DVDSCR|PRE-?DVD|PDVD|HDTS|HDCAM|CAMRIP|CAM|HQ\s+HDRIP|HQ\s+AUDIO)\b"
    r"|\b(?:1080p|720p|2160p|4K|x264|x265|HEVC|AVC|H\.?264|H\.?265)\b"
    r"|\b(?:Tamil|Telugu|Hindi|Malayalam|Kannada|English|Multi\s*Audio)\b"
    r")",
    re.IGNORECASE,
)


@dataclass(slots=True)
class ParsedRelease:
    """Structured fields parsed from a raw forum topic title."""

    raw_title: str
    title: str
    year: int | None
    media_type: MediaType
    episodes: list[tuple[int, int]] = field(default_factory=list)
    status: MediaStatus | None = None
    has_telugu: bool = False
    is_valid: bool = True
    error_reason: str | None = None


def _expand_range(season: int, start: int, end: int) -> list[tuple[int, int]]:
    """Expand an episode range safely, guarding against inverted or huge ranges."""
    if end < start or (end - start) > 200:
        return [(season, start)]
    return [(season, ep) for ep in range(start, end + 1)]


def extract_episodes(text: str, default_season: int = 1) -> list[tuple[int, int]]:
    """Extract sorted unique (season, episode) tuples from release text."""
    cleaned = clean_text(text)
    found: set[tuple[int, int]] = set()
    consumed_spans: list[tuple[int, int]] = []

    def _overlaps(span: tuple[int, int]) -> bool:
        return any(not (span[1] <= s or span[0] >= e) for s, e in consumed_spans)

    for pattern in (_SEASON_EP_RANGE_RE, _SEASON_WORD_EP_RANGE_RE):
        for match in pattern.finditer(cleaned):
            if _overlaps(match.span()):
                continue
            consumed_spans.append(match.span())
            season = int(match.group("season"))
            start = int(match.group("start"))
            end = int(match.group("end"))
            found.update(_expand_range(season, start, end))

    for pattern in (_SEASON_EP_SINGLE_RE, _SEASON_WORD_EP_SINGLE_RE):
        for match in pattern.finditer(cleaned):
            if _overlaps(match.span()):
                continue
            consumed_spans.append(match.span())
            found.add((int(match.group("season")), int(match.group("ep"))))

    # Inherit the explicit season from the text if standalone EP tokens also appear.
    inferred_season = default_season
    season_hint = re.search(r"\b(?:S(?P<s1>\d{1,2})|Season\s*(?P<s2>\d{1,2}))\b", cleaned, re.IGNORECASE)
    if season_hint:
        inferred_season = int(season_hint.group("s1") or season_hint.group("s2"))

    for match in _STANDALONE_EP_RANGE_RE.finditer(cleaned):
        if _overlaps(match.span()):
            continue
        consumed_spans.append(match.span())
        found.update(_expand_range(inferred_season, int(match.group("start")), int(match.group("end"))))

    for match in _STANDALONE_EP_SINGLE_RE.finditer(cleaned):
        if _overlaps(match.span()):
            continue
        consumed_spans.append(match.span())
        found.add((inferred_season, int(match.group("ep"))))

    return sorted(found)


def _extract_year(text: str) -> tuple[int | None, int | None]:
    """Return (year, start_index_of_year_match) if a plausible release year is found."""
    for match in _PAREN_YEAR_RE.finditer(text):
        year = int(match.group(1))
        if 1920 <= year <= 2050:
            return year, match.start()

    for match in _BARE_YEAR_RE.finditer(text):
        year = int(match.group(1))
        if 1920 <= year <= 2050 and match.start() > 0:
            return year, match.start()

    return None, None


def extract_clean_title(raw_title: str) -> tuple[str, int | None]:
    """Extract canonical title and release year from a raw forum topic title."""
    cleaned = clean_text(raw_title)
    # Strip common site prefix if present (e.g. "www.1TamilMV.money - Title (2026)...")
    cleaned = re.sub(r"^(?:www\.)?1tamilmv\.[a-z]+\s*[-–:]\s*", "", cleaned, flags=re.IGNORECASE)

    year, year_idx = _extract_year(cleaned)
    title_part = cleaned[:year_idx] if year_idx is not None else cleaned

    boundary_match = _METADATA_BOUNDARY_RE.search(title_part)
    if boundary_match:
        title_part = title_part[: boundary_match.start()]

    title_part = re.sub(r"[\s\-–:|/(\[]+$", "", title_part).strip()
    title_part = clean_text(title_part)
    return title_part, year


def parse_release_title(raw_title: str, fallback_text: str = "") -> ParsedRelease:
    """Parse raw topic title into structured metadata for movies or series."""
    cleaned_raw = clean_text(raw_title)
    combined_for_flags = f"{cleaned_raw} {clean_text(fallback_text)}".strip()

    has_telugu = contains_telugu(combined_for_flags)
    title, year = extract_clean_title(cleaned_raw)

    if not title or len(title) < 2:
        return ParsedRelease(
            raw_title=cleaned_raw,
            title="",
            year=year,
            media_type=MediaType.MOVIE,
            episodes=[],
            status=None,
            has_telugu=has_telugu,
            is_valid=False,
            error_reason="malformed_title",
        )

    media_type = classify_media_type(cleaned_raw)
    episodes = (
        (extract_episodes(cleaned_raw) or extract_episodes(fallback_text))
        if media_type == MediaType.SERIES
        else []
    )
    status = classify_release_status(cleaned_raw) or classify_release_status(fallback_text)

    if media_type == MediaType.SERIES and not episodes:
        return ParsedRelease(
            raw_title=cleaned_raw,
            title=title,
            year=year,
            media_type=media_type,
            episodes=[],
            status=status,
            has_telugu=has_telugu,
            is_valid=False,
            error_reason="missing_episode_numbers",
        )

    return ParsedRelease(
        raw_title=cleaned_raw,
        title=title,
        year=year,
        media_type=media_type,
        episodes=episodes,
        status=status,
        has_telugu=has_telugu,
        is_valid=True,
    )
