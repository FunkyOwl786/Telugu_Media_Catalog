"""Tests for Phase 1 homepage block filtering and Phase 2 detail page extraction."""

from config import Settings
from main import CatalogPipeline
from scraper.detail_page import DetailPageData, RawMagnetLink, parse_detail_page_html
from scraper.homepage import parse_homepage_html
from scraper.sources.base import SourceItem
from scraper.sources.movierulz import (
    parse_movierulz_detail_html,
    parse_movierulz_listing_html,
)
from scraper.parser import parse_release_title


def test_homepage_extracts_only_top_releases_and_recently_added() -> None:
    sample_html = """
    <html>
      <body>
        <div class="banger-container">
          <div class="banger-header"><span>TOP RELEASES THIS WEEK</span></div>
          <div class="banger-row">
            <a href="/index.php?/forums/topic/1001-hit-4-2026-telugu-web-dl/">HIT 4 (2026) Telugu</a>
            <a href="https://lplaygo.com/e/external123">[W]</a>
          </div>
        </div>
        <div class="banger-container">
          <div class="banger-header"><span>FORUM ANNOUNCEMENTS</span></div>
          <div class="banger-row">
            <a href="/index.php?/forums/topic/9999-ignored-announcement/">Ignored Topic</a>
          </div>
        </div>
        <div class="banger-container">
          <div class="banger-header"><span>RECENTLY ADDED</span></div>
          <p>
            <a href="https://www.1tamilmv.money/index.php?/forums/topic/1002-family-man-s03e06-telugu/">Family Man S03E06</a>
            <a href="/index.php?/forums/topic/1001-hit-4-2026-telugu-web-dl/">Duplicate HIT 4</a>
          </p>
        </div>
        <div class="other-sidebar">
          <a href="/index.php?/forums/topic/8888-sidebar-noise/">Sidebar Noise</a>
        </div>
      </body>
    </html>
    """

    items = parse_homepage_html(sample_html, base_url="https://www.1tamilmv.money")
    assert [item.topic_id for item in items] == ["1001", "1002"]
    assert [item.section for item in items] == ["top_releases", "recently_added"]
    assert items[0].url == "https://www.1tamilmv.money/index.php?/forums/topic/1001-hit-4-2026-telugu-web-dl/"


def test_detail_page_extracts_title_poster_and_magnets() -> None:
    detail_html = """
    <html>
      <body>
        <h1 class="ipsType_pageTitle">Lucky Baskhar (2024) Telugu TRUE WEB-DL 1080p</h1>
        <div data-role="commentContent">
          <img src="https://image.tmdb.org/t/p/original/poster123.jpg" />
          <strong>Lucky Baskhar (2024) Telugu WEB-DL - 1080p - HEVC - x265</strong>
          <a href="magnet:?xt=urn:btih:abcdef1234567890abcdef1234567890abcdef12&dn=Lucky.Baskhar.2024.1080p.HEVC.mkv">MAGNET</a>
        </div>
      </body>
    </html>
    """
    data = parse_detail_page_html(detail_html, url="https://www.1tamilmv.money/index.php?/forums/topic/5001/")
    assert "Lucky Baskhar (2024)" in data.title
    assert data.poster_url == "https://image.tmdb.org/t/p/original/poster123.jpg"
    assert len(data.raw_magnets) == 1
    assert data.raw_magnets[0].dn == "Lucky.Baskhar.2024.1080p.HEVC.mkv"


def test_preferred_pre_sources_allows_fhd_anywhere_but_restricts_pre(tmp_path) -> None:
    class FakeSecondarySource:
        name = "secondary_site"
        priority = 2

        def fetch_listing(self, session, timeout):
            return [
                SourceItem(
                    source_name="secondary_site",
                    source_priority=2,
                    topic_id="10",
                    scoped_topic_id="secondary_site:10",
                    url="https://site2.example/pre",
                    section="recently_added",
                    preview_title="Alpha (2026) PRE Telugu 1080p",
                ),
                SourceItem(
                    source_name="secondary_site",
                    source_priority=2,
                    topic_id="11",
                    scoped_topic_id="secondary_site:11",
                    url="https://site2.example/fhd",
                    section="recently_added",
                    preview_title="Beta (2026) Telugu WEB-DL 1080p",
                ),
            ]

        def fetch_detail(self, session, url, timeout):
            if url.endswith("/pre"):
                return DetailPageData(
                    url=url,
                    title="Alpha (2026) [PRE] Telugu 1080p",
                    post_text="Alpha PRE",
                    raw_magnets=[
                        RawMagnetLink(
                            magnet="magnet:?xt=urn:btih:1111111111111111111111111111111111111111",
                            label="Alpha 1080p x265",
                            dn="Alpha.2026.1080p.x265.mkv",
                        )
                    ],
                )
            return DetailPageData(
                url=url,
                title="Beta (2026) Telugu WEB-DL 1080p",
                post_text="Beta WEB-DL",
                raw_magnets=[
                    RawMagnetLink(
                        magnet="magnet:?xt=urn:btih:2222222222222222222222222222222222222222",
                        label="Beta 1080p x265",
                        dn="Beta.2026.1080p.x265.mkv",
                    )
                ],
            )

    settings = Settings(
        db_path=tmp_path / "multi.db",
        log_dir=tmp_path / "logs",
        state_file=tmp_path / "state.json",
        unresolved_file=tmp_path / "unresolved.json",
        cache_file=tmp_path / "cache.json",
        poster_cache_dir=tmp_path / "posters",
        preferred_pre_sources=("tamilmv",),
        check_magnet_health=False,
        request_delay_seconds=0.0,
    )
    pipeline = CatalogPipeline(settings, sources=[FakeSecondarySource()])
    pipeline.run_once()

    stored_titles = [m.title for m in pipeline.movies.list_all()]
    # Alpha PRE from non-preferred secondary_site is skipped; Beta FHD is accepted.
    assert stored_titles == ["Beta"]


def test_movierulz_listing_detail_and_dynamic_year_url(tmp_path) -> None:
    listing_html = """
    <div class="cont_display">
      <a href="https://www.5movierulz.diamonds/secret-soldier-2026-hdrip-telugu-7849.html" title="Secret Soldier (2026) HDRip [Telugu]"></a>
    </div>
    <div class="cont_display">
      <a href="https://www.5movierulz.diamonds/melbourne-mates-season-1-2026-hdrip-telugu-7838.html" title="Melbourne Mates Season 1 (2026) HDRip [Telugu]"></a>
    </div>
    """
    items = parse_movierulz_listing_html(
        listing_html,
        category_url="https://www.5movierulz.diamonds/category/telugu-movies-2026",
    )
    assert [i.scoped_topic_id for i in items] == ["movierulz:7849", "movierulz:7838"]

    detail_html = """
    <html>
      <body>
        <h1 class="logo">MovieRulz</h1>
        <h2 class="entry-title">Melbourne Mates Season 1 (2026) HDRip [Telugu]</h2>
        <div class="entry-content">
          <img src="https://www.5movierulz.diamonds/uploads/melbourne.jpg" />
          <a href="magnet:?xt=urn:btih:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa&dn=Melbourne%20Mates%20%282026%29%201080p%20S01%20EP%20%2801-06%29%20TRUE%20WEB-DL%20-%20AVC">1080p</a>
        </div>
      </body>
    </html>
    """
    detail = parse_movierulz_detail_html(
        detail_html, url="https://www.5movierulz.diamonds/melbourne-mates-season-1-2026-hdrip-telugu-7838.html"
    )
    parsed = parse_release_title(detail.title, fallback_text=detail.post_text)
    assert parsed.title == "Melbourne Mates"
    assert parsed.year == 2026
    assert parsed.episodes == [(1, 1), (1, 2), (1, 3), (1, 4), (1, 5), (1, 6)]

    cfg = Settings(db_path=tmp_path / "x.db")
    assert cfg.movierulz_max_pages == 5
    assert cfg.resolve_source_urls(
        "https://www.5movierulz.diamonds/category/telugu-movies-{year}", now_year=2027
    ) == ["https://www.5movierulz.diamonds/category/telugu-movies-2027"]


def test_movierulz_crawls_5_pages_across_domain_redirects() -> None:
    from unittest.mock import MagicMock
    from scraper.sources.movierulz import MovieRulzSource

    visited_urls: list[str] = []

    def _fake_get(url: str, timeout: int = 10):
        visited_urls.append(url)
        page_num = 1
        if "/page/" in url:
            page_num = int(url.rstrip("/").split("/page/")[-1])

        resp = MagicMock()
        # Simulate domain redirect on page 1 from old.example -> newmirror.example
        resp.url = (
            "https://www.5movierulz.newmirror/category/telugu-movies-2026"
            if page_num == 1
            else url
        )
        resp.raise_for_status.return_value = None
        next_num = page_num + 1
        # Even if HTML next link points to an old domain, _extract_next_page_url keeps newmirror.example
        resp.text = f"""
        <div class="cont_display">
          <a href="/movie-{page_num}-2026-hdrip-telugu-{9000 + page_num}.html"
             title="Movie {page_num} (2026) HDRip [Telugu]"></a>
        </div>
        <a class="next" href="https://old.example/category/telugu-movies-2026/page/{next_num}">Next</a>
        """
        return resp

    session = MagicMock()
    session.get.side_effect = _fake_get

    src = MovieRulzSource(
        urls=["https://old.example/category/telugu-movies-2026"],
        max_pages=5,
    )
    items = src.fetch_listing(session, timeout=10)

    # Bare mirror domains and /page/1 URLs also normalize cleanly to /category/telugu-featured.
    from scraper.sources.movierulz import normalize_movierulz_entry_url

    assert (
        normalize_movierulz_entry_url("https://www.5movierulz.newmirror")
        == "https://www.5movierulz.newmirror/category/telugu-featured"
    )
    assert (
        normalize_movierulz_entry_url("https://www.5movierulz.diamonds/category/telugu-featured/page/1")
        == "https://www.5movierulz.diamonds/category/telugu-featured"
    )

    assert len(items) == 5
    assert [i.scoped_topic_id for i in items] == [
        "movierulz:9001",
        "movierulz:9002",
        "movierulz:9003",
        "movierulz:9004",
        "movierulz:9005",
    ]
    assert visited_urls == [
        "https://old.example/category/telugu-movies-2026",
        "https://www.5movierulz.newmirror/category/telugu-movies-2026/page/2",
        "https://www.5movierulz.newmirror/category/telugu-movies-2026/page/3",
        "https://www.5movierulz.newmirror/category/telugu-movies-2026/page/4",
        "https://www.5movierulz.newmirror/category/telugu-movies-2026/page/5",
    ]


def test_dual_source_preserves_both_tamilmv_and_movierulz_links(tmp_path) -> None:
    from config import Settings
    from main import CatalogPipeline
    from models.stream import MediaType
    from scraper.detail_page import DetailPageData, RawMagnetLink
    from scraper.sources.base import SourceItem

    class FakeSource:
        def __init__(self, name: str, priority: int, magnet_hash: str) -> None:
            self.name = name
            self.priority = priority
            self.magnet_hash = magnet_hash

        def fetch_listing(self, session, timeout):
            return [
                SourceItem(
                    source_name=self.name,
                    source_priority=self.priority,
                    topic_id=f"{self.name}-1",
                    scoped_topic_id=f"{self.name}:1",
                    url=f"https://{self.name}.example/vrushakarma",
                    section="recently_added",
                    preview_title="Vrushakarma (2026) Telugu WEB-DL 1080p",
                )
            ]

        def fetch_detail(self, session, url, timeout):
            return DetailPageData(
                url=url,
                title="Vrushakarma (2026) Telugu WEB-DL 1080p",
                post_text="Vrushakarma WEB-DL",
                raw_magnets=[
                    RawMagnetLink(
                        magnet=f"magnet:?xt=urn:btih:{self.magnet_hash}&dn=Vrushakarma.1080p.x265.mkv",
                        label="Vrushakarma 1080p x265",
                        dn="Vrushakarma.1080p.x265.mkv",
                    )
                ],
            )

    settings = Settings(
        db_path=tmp_path / "dual.db",
        log_dir=tmp_path / "logs",
        state_file=tmp_path / "state.json",
        unresolved_file=tmp_path / "unresolved.json",
        cache_file=tmp_path / "cache.json",
        poster_cache_dir=tmp_path / "posters",
        addon_max_streams=0,
        check_magnet_health=False,
        request_delay_seconds=0.0,
    )
    pipeline = CatalogPipeline(
        settings,
        sources=[
            FakeSource("tamilmv", 1, "1111111111111111111111111111111111111111"),
            FakeSource("movierulz", 2, "2222222222222222222222222222222222222222"),
        ],
    )
    pipeline.run_once()

    movies = pipeline.movies.list_all()
    assert len(movies) == 1
    stored_streams = pipeline.streams.list_for_media(MediaType.MOVIE, movies[0].id)
    assert sorted(s.source_name for s in stored_streams) == ["movierulz", "tamilmv"]
