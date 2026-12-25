"""Tests for resolution detection, codec normalization, episode extraction, and magnet selection."""

import pytest

from models.stream import Codec, MediaType, Resolution
from scraper.detail_page import RawMagnetLink
from scraper.magnet_extractor import select_magnets
from scraper.parser import extract_episodes, parse_release_title
from utils.normalize import detect_resolution, normalize_codec


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Movie 2160p x265", Resolution.UHD_2160P),
        ("Movie 4K HEVC", Resolution.UHD_2160P),
        ("Movie 1080p AVC", Resolution.FHD_1080P),
        ("Movie 720p x264", Resolution.HD_720P),
        ("Movie 480p x264", None),
        ("Movie 360p", None),
    ],
)
def test_resolution_detection(text: str, expected: Resolution | None) -> None:
    assert detect_resolution(text) is expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1080p x265", Codec.X265),
        ("1080p HEVC", Codec.X265),
        ("1080p H265", Codec.X265),
        ("1080p H.265", Codec.X265),
        ("1080p x264", Codec.X264),
        ("1080p AVC", Codec.X264),
        ("1080p H264", Codec.X264),
        ("1080p H.264", Codec.X264),
        ("1080p XviD", None),
    ],
)
def test_codec_detection_and_normalization(text: str, expected: Codec | None) -> None:
    assert normalize_codec(text) is expected


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Family Man S01E01 Telugu 1080p WEB-DL", [(1, 1)]),
        ("Family Man S02E05 Telugu 1080p WEB-DL", [(2, 5)]),
        ("Show Name Season 1 Episode 4 Telugu WEB-DL", [(1, 4)]),
        ("Show Name EP10 Telugu 720p", [(1, 10)]),
        ("Mr & Mrs Office (2026) S01 EP (01-04) Telugu", [(1, 1), (1, 2), (1, 3), (1, 4)]),
        ("Series Name S03E01-E03 Telugu", [(3, 1), (3, 2), (3, 3)]),
        ("BIGG BOSS (2026) S10 EP01 & EP86 Telugu", [(10, 1), (10, 86)]),
    ],
)
def test_episode_extraction(title: str, expected: list[tuple[int, int]]) -> None:
    assert extract_episodes(title) == expected


def test_parse_release_title_movie_and_series() -> None:
    movie = parse_release_title("Lucky Baskhar (2024) Telugu TRUE WEB-DL 1080p HEVC")
    assert movie.is_valid is True
    assert movie.title == "Lucky Baskhar"
    assert movie.year == 2024
    assert movie.media_type == MediaType.MOVIE
    assert movie.has_telugu is True

    series = parse_release_title("Family Man (2025) S03E06 Telugu WEB-DL 1080p x265")
    assert series.is_valid is True
    assert series.title == "Family Man"
    assert series.year == 2025
    assert series.media_type == MediaType.SERIES
    assert series.episodes == [(3, 6)]


def test_parse_malformed_title() -> None:
    malformed = parse_release_title("(2026) Telugu WEB-DL 1080p")
    assert malformed.is_valid is False
    assert malformed.error_reason == "malformed_title"


def test_magnet_selection_prefers_x265_and_orders_resolutions() -> None:
    raw = [
        RawMagnetLink(
            magnet="magnet:?xt=urn:btih:1111111111111111111111111111111111111111",
            label="Movie (2026) 720p x264",
            dn="Movie.2026.720p.x264.mkv",
        ),
        RawMagnetLink(
            magnet="magnet:?xt=urn:btih:2222222222222222222222222222222222222222",
            label="Movie (2026) 1080p AVC",
            dn="Movie.2026.1080p.AVC.mkv",
        ),
        RawMagnetLink(
            magnet="magnet:?xt=urn:btih:3333333333333333333333333333333333333333",
            label="Movie (2026) 1080p HEVC",
            dn="Movie.2026.1080p.HEVC.mkv",
        ),
        RawMagnetLink(
            magnet="magnet:?xt=urn:btih:4444444444444444444444444444444444444444",
            label="Movie (2026) 2160p H265",
            dn="Movie.2026.2160p.H265.mkv",
        ),
        RawMagnetLink(
            magnet="magnet:?xt=urn:btih:5555555555555555555555555555555555555555",
            label="Movie (2026) 480p x264",
            dn="Movie.2026.480p.x264.mkv",
        ),
    ]

    selected = select_magnets(raw, source_url="https://example.com/topic/1", is_series=False)
    assert [(m.resolution, m.codec) for m in selected] == [
        (Resolution.FHD_1080P, Codec.X265),
        (Resolution.UHD_2160P, Codec.X265),
        (Resolution.HD_720P, Codec.X264),
    ]
    # Ensure 1080p x264 (AVC) was discarded in favor of HEVC (x265)
    assert selected[0].magnet.endswith("3333333333333333333333333333333333333333")

    all_versions = select_magnets(
        raw,
        source_url="https://example.com/topic/1",
        is_series=False,
        keep_all_versions=True,
    )
    assert [(m.resolution, m.codec) for m in all_versions] == [
        (Resolution.FHD_1080P, Codec.X265),
        (Resolution.FHD_1080P, Codec.X264),
        (Resolution.UHD_2160P, Codec.X265),
        (Resolution.HD_720P, Codec.X264),
    ]
