"""Tests for language, release status, and movie/series classifiers."""

import pytest

from models.movie import MediaStatus
from models.stream import MediaType
from scraper.classifiers import classify_media_type, classify_release_status, contains_telugu


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Lucky Baskhar (2024) Telugu WEB-DL 1080p", True),
        ("Pushpa 2 (2024) TELUGU HQ HDRip 720p", True),
        ("HIT 4 (2026) Multi Audio Telugu 2160p x265", True),
        ("Hope (2026) [Tamil + Telugu + Hindi] 1080p", True),
        ("Animal (2023) Hindi + Telugu WEB-DL", True),
        ("Scene (2026) Tamil HD WEB-DL 1080p", False),
        ("The Mosquito Bowl (2026) English + Hindi WEB-DL", False),
        ("", False),
    ],
)
def test_language_detection(title: str, expected: bool) -> None:
    assert contains_telugu(title) is expected


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Movie (2026) [PRE] Telugu 1080p", MediaStatus.PRE_RELEASE),
        ("Movie (2026) CAM Rip Telugu", MediaStatus.PRE_RELEASE),
        ("Movie (2026) HDTS Telugu", MediaStatus.PRE_RELEASE),
        ("Movie (2026) TC Telugu", MediaStatus.PRE_RELEASE),
        ("Movie (2026) DVDScr Telugu", MediaStatus.PRE_RELEASE),
        ("Movie (2026) Pre-DVD Telugu", MediaStatus.PRE_RELEASE),
        ("Movie (2026) PDVD Telugu", MediaStatus.PRE_RELEASE),
        ("Movie (2026) HQ Audio Telugu", MediaStatus.PRE_RELEASE),
        # PRE priority must override WEB-DL when both appear
        ("Movie (2026) [PRE] WEB-DL Telugu 1080p", MediaStatus.PRE_RELEASE),
        ("Movie (2026) HDTS WEB-DL Telugu 1080p", MediaStatus.PRE_RELEASE),
        ("Movie (2026) HQ Audio + WEB-DL Telugu", MediaStatus.PRE_RELEASE),
        # Released keywords
        ("Movie (2026) [WEB] Telugu 1080p", MediaStatus.RELEASED),
        ("Movie (2026) TRUE WEB-DL Telugu 1080p", MediaStatus.RELEASED),
        ("Movie (2026) WEBRip Telugu 720p", MediaStatus.RELEASED),
        ("Movie (2026) [BluRay] Telugu 1080p", MediaStatus.RELEASED),
        ("Movie (2026) Blu-Ray Telugu 2160p", MediaStatus.RELEASED),
        ("Movie (2026) BDRip Telugu 720p", MediaStatus.RELEASED),
        ("Movie (2026) BRRip Telugu 1080p", MediaStatus.RELEASED),
        ("Movie (2026) [HDTV] Telugu 720p", MediaStatus.RELEASED),
        ("Movie (2026) HDTV Telugu 1080p", MediaStatus.RELEASED),
        ("Movie (2026) [DVD] Telugu", MediaStatus.RELEASED),
        ("Movie (2026) DVDRip Telugu", MediaStatus.RELEASED),
        ("Movie (2026) [HDRip] Telugu", MediaStatus.RELEASED),
        ("Movie (2026) HQ HDRip Telugu 1080p", MediaStatus.RELEASED),
        # Unknown keyword
        ("Watch Movie (2026) Telugu 1080p", None),
    ],
)
def test_release_status_classification(title: str, expected: MediaStatus | None) -> None:
    assert classify_release_status(title) is expected


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Lucky Baskhar (2024) Telugu WEB-DL 1080p", MediaType.MOVIE),
        ("HIT 4 (2026) Telugu 2160p Blu-Ray", MediaType.MOVIE),
        ("Family Man (2025) S03E06 Telugu WEB-DL 1080p", MediaType.SERIES),
        ("Mr & Mrs Office (2026) S01 EP (01-12) Telugu WEB-DL", MediaType.SERIES),
        ("Vikramarkudu Season 1 Episode 4 Telugu WEB-DL", MediaType.SERIES),
        ("Show Name EP10 Telugu 720p WEB-DL", MediaType.SERIES),
    ],
)
def test_movie_vs_series_classification(title: str, expected: MediaType) -> None:
    assert classify_media_type(title) is expected
