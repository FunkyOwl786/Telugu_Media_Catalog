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


def test_parse_torrent_bytes_preserves_pad_indices_and_detail_torrent_urls() -> None:
    import hashlib

    from scraper.detail_page import parse_detail_page_html
    from utils.torrent_files import bencode_encode, match_episode_file, parse_torrent_bytes

    info = {
        "name": "Akka.2026.S01.1080p",
        "files": [
            {"length": 450_000_000, "path": ["Akka.S01E01.1080p.mkv"]},
            {"length": 16_384, "path": [".pad", "16384"]},
            {"length": 397_000_000, "path": ["Akka.S01E02.1080p.mkv"]},
            {"length": 16_384, "path": [".pad", "16384"]},
            {"length": 410_000_000, "path": ["Akka.S01E03.1080p.mkv"]},
            {"length": 20_000_000, "path": ["Sample.S01E02.mkv"]},
        ],
    }
    raw_info = bencode_encode(info)
    expected_ih = hashlib.sha1(raw_info).hexdigest().lower()
    raw_torrent = bencode_encode({"info": info})

    parsed = parse_torrent_bytes(raw_torrent)
    assert parsed is not None
    ih, entries = parsed
    assert ih == expected_ih
    # .pad and <100MB sample skipped, while raw file_idx (0, 2, 4) is preserved!
    assert [(e.file_idx, e.name, e.episodes) for e in entries] == [
        (0, "Akka.S01E01.1080p.mkv", ((1, 1),)),
        (2, "Akka.S01E02.1080p.mkv", ((1, 2),)),
        (4, "Akka.S01E03.1080p.mkv", ((1, 3),)),
    ]
    ep2 = match_episode_file(entries, 1, 2)
    assert ep2 is not None
    assert ep2.file_idx == 2
    assert ep2.size == 397_000_000

    html = """
    <article class="ipsComment">
      <div class="ipsType_normal">
        <h1>Akka (2026) S01 EP (01-03) 1080p</h1>
        <a href="applications/core/interface/file/attachment.php?id=991&key=abc">Pack.torrent</a>
        <a href="magnet:?xt=urn:btih:1111222233334444555566667777888899990000">MAGNET</a>
      </div>
    </article>
    """
    detail = parse_detail_page_html(html, url="https://www.1tamilmv.money/index.php?/forums/topic/1-akka/")
    assert detail.torrent_urls == [
        "https://www.1tamilmv.money/applications/core/interface/file/attachment.php?id=991&key=abc"
    ]
