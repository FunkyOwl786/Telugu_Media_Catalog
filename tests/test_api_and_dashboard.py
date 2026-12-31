"""Tests for FastAPI Stremio endpoints, unified catalog views, TMDB/TVDB enrichment, and overlays."""

from pathlib import Path
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from api.app import create_app
from config import Settings
from database.db import DatabaseManager
from database.episodes import EpisodeRepository
from database.movies import MovieRepository
from database.series import SeriesRepository
from database.streams import StreamRepository
from metadata.matcher import MetadataMatcher
from metadata.tmdb import TmdbClient
from metadata.tvdb import TvdbClient
from models.episode import EpisodeCreate
from models.movie import MediaStatus, MovieCreate
from models.series import SeriesCreate
from models.stream import Codec, MediaType, Resolution, StreamCreate
from reports.dashboard import CatalogView, render_dashboard


def _seed_sample_db(db_path: Path) -> DatabaseManager:
    db = DatabaseManager(db_path)
    movies = MovieRepository(db)
    series_repo = SeriesRepository(db)
    episodes_repo = EpisodeRepository(db)
    streams = StreamRepository(db)

    movie1, _ = movies.upsert(
        MovieCreate(
            title="Lucky Baskhar",
            year=2024,
            status=MediaStatus.RELEASED,
            genres="Thriller, Crime, Drama",
            streaming_provider="Netflix",
            tmdb_rating=8.4,
            tmdb_votes=520,
            tvdb_score=450.0,
            popularity=62.5,
            trending_rank=2,
            source_section="recently_added",
        )
    )
    movie2, _ = movies.upsert(
        MovieCreate(
            title="HIT 4",
            year=2026,
            status=MediaStatus.RELEASED,
            genres="Action, Thriller",
            tmdb_rating=9.1,
            tmdb_votes=1200,
            tvdb_score=900.0,
            popularity=120.0,
            trending_rank=1,
            source_section="top_releases",
        )
    )
    for m in (movie1, movie2):
        streams.upsert(
            StreamCreate(
                media_type=MediaType.MOVIE,
                media_id=m.id,
                resolution=Resolution.FHD_1080P,
                codec=Codec.X265,
                magnet="magnet:?xt=urn:btih:1234567890abcdef1234567890abcdef12345678",
                source_url="https://example.com/mov1",
            )
        )
    streams.upsert(
        StreamCreate(
            media_type=MediaType.MOVIE,
            media_id=movie1.id,
            resolution=Resolution.UHD_2160P,
            codec=Codec.X265,
            magnet="magnet:?xt=urn:btih:abcdef1234567890abcdef1234567890abcdef12",
            source_url="https://example.com/mov1",
        )
    )

    series, _ = series_repo.upsert(
        SeriesCreate(
            title="Family Man",
            year=2025,
            status=MediaStatus.RELEASED,
            genres="Action, Drama",
            streaming_provider="Prime Video",
            tmdb_rating=8.7,
            tmdb_votes=800,
            tvdb_score=700.0,
            popularity=95.0,
            trending_rank=1,
            source_section="top_releases",
        )
    )
    for ep_num in range(1, 7):
        ep, _ = episodes_repo.upsert(
            EpisodeCreate(
                series_id=series.id,
                season=3,
                episode=ep_num,
                title=f"Family Man S03E{ep_num:02d}",
            )
        )
        if ep_num == 5:
            streams.upsert(
                StreamCreate(
                    media_type=MediaType.EPISODE,
                    media_id=ep.id,
                    resolution=Resolution.HD_720P,
                    codec=Codec.X265,
                    magnet="magnet:?xt=urn:btih:aaaa0987654321fedcba0987654321fedcba09",
                    source_url="https://example.com/ser1",
                )
            )
        if ep_num == 6:
            streams.upsert(
                StreamCreate(
                    media_type=MediaType.EPISODE,
                    media_id=ep.id,
                    resolution=Resolution.FHD_1080P,
                    codec=Codec.X265,
                    magnet="magnet:?xt=urn:btih:fedcba0987654321fedcba0987654321fedcba09",
                    source_url="https://example.com/ser1",
                )
            )
            streams.upsert(
                StreamCreate(
                    media_type=MediaType.EPISODE,
                    media_id=ep.id,
                    resolution=Resolution.HD_720P,
                    codec=Codec.X265,
                    magnet="magnet:?xt=urn:btih:bbbb0987654321fedcba0987654321fedcba09",
                    source_url="https://example.com/ser1",
                )
            )
    return db


def test_unified_catalog_views_and_pre_ott_tags(tmp_path: Path) -> None:
    db = _seed_sample_db(tmp_path / "dash.db")
    movies = MovieRepository(db)
    movies.upsert(MovieCreate(title="Pre Release Film", year=2026, status=MediaStatus.PRE_RELEASE))

    all_output = render_dashboard(db, view=CatalogView.ALL)
    assert "NEW RELEASES" not in all_output
    assert "CATALOG" in all_output
    assert "[MOV0001] Lucky Baskhar (2024) FHD [1080p][4K]" in all_output
    assert "[MOV0003] Pre Release Film (2026) PRE" in all_output
    assert "[SER0001] Family Man (2025) FHD" in all_output
    assert "  S03E01-E06" in all_output

    recent_output = render_dashboard(db, view=CatalogView.RECENT, recent_days=7)
    assert "CATALOG - RECENTLY ADDED (LAST 7 DAYS)" in recent_output
    assert "[MOV0001] Lucky Baskhar (2024) FHD [1080p][4K]" in recent_output

    top_rated_output = render_dashboard(db, view=CatalogView.TOP_RATED)
    assert "CATALOG - TOP RATED (TMDB / TVDB)" in top_rated_output
    assert top_rated_output.index("HIT 4") < top_rated_output.index("Lucky Baskhar")
    assert "[MOV0002] HIT 4 (2026) FHD [1080p][TMDB 9.1][TVDB 900]" in top_rated_output

    trending_output = render_dashboard(db, view=CatalogView.TRENDING)
    assert "CATALOG - TOP TRENDING" in trending_output
    assert "[#1]" in trending_output
    assert trending_output.index("HIT 4") < trending_output.index("Lucky Baskhar")


def test_fastapi_stremio_endpoints_and_catalog_views(tmp_path: Path) -> None:
    db_path = tmp_path / "api.db"
    _seed_sample_db(db_path)

    settings = Settings(
        db_path=db_path,
        log_dir=tmp_path / "logs",
        state_file=tmp_path / "state.json",
        unresolved_file=tmp_path / "unresolved.json",
        cache_file=tmp_path / "cache.json",
        poster_cache_dir=tmp_path / "posters_cache",
        logos_dir=tmp_path / "logos_assets",
        catalog_page_size=1,
        poster_overlay=True,
    )
    app = create_app(settings)
    client = TestClient(app)

    manifest = client.get("/manifest.json")
    assert manifest.status_code == 200
    manifest_json = manifest.json()
    assert manifest_json["id"] == "org.telugu.catalog"
    assert [(c["type"], c["id"], c["name"], c["posterShape"]) for c in manifest_json["catalogs"]] == [
        ("movie", "telugu_recent", "Recently Added (Telugu)", "poster"),
        ("series", "telugu_recent", "Recently Added (Telugu)", "poster"),
        ("movie", "telugu_trending", "Trending Now (Telugu)", "poster"),
        ("series", "telugu_trending", "Trending Now (Telugu)", "poster"),
    ]

    # Recently Added -> vertical poster shape, clean title without year/tag
    cat_recent_p1 = client.get("/catalog/movie/telugu_recent.json")
    assert cat_recent_p1.status_code == 200
    meta_p1 = cat_recent_p1.json()["metas"][0]
    assert meta_p1["posterShape"] == "poster"
    assert "/poster/movie/" in meta_p1["poster"]
    assert "shape=poster" in meta_p1["poster"]
    assert meta_p1["name"] in {"Lucky Baskhar", "HIT 4"}
    assert meta_p1["releaseInfo"] in {"2024", "2026"}

    # Trending Now -> also vertical poster shape with rank=1
    cat_trend_mov = client.get("/catalog/movie/telugu_trending.json")
    assert cat_trend_mov.status_code == 200
    trend_meta = cat_trend_mov.json()["metas"][0]
    assert trend_meta["posterShape"] == "poster"
    assert "shape=poster&rank=1" in trend_meta["poster"]

    # Poster endpoint generates and caches both unranked and ranked vertical posters
    poster_resp = client.get("/poster/movie/MOV0001.jpg?shape=poster")
    assert poster_resp.status_code == 200
    assert poster_resp.headers["content-type"] == "image/jpeg"
    assert poster_resp.content[:2] == b"\xff\xd8"
    assert (tmp_path / "posters_cache" / "MOV0001_poster_r0_NETFLIX_8.4_2024_THRILLER.jpg").exists()
    assert (tmp_path / "logos_assets" / "netflix.png").exists()

    ranked_poster_resp = client.get("/poster/movie/MOV0002.jpg?shape=poster&rank=1")
    assert ranked_poster_resp.status_code == 200
    assert (tmp_path / "posters_cache" / "MOV0002_poster_r1_FHD_9.1_2026_ACTION.jpg").exists()
    assert (tmp_path / "logos_assets" / "fhd.png").exists()

    # Toggle poster_overlay off -> falls back to original URLs and appends FHD/PRE
    settings_no_overlay = Settings(
        db_path=db_path,
        log_dir=tmp_path / "logs",
        state_file=tmp_path / "state.json",
        unresolved_file=tmp_path / "unresolved.json",
        cache_file=tmp_path / "cache.json",
        poster_cache_dir=tmp_path / "posters_cache",
        poster_overlay=False,
    )
    client_plain = TestClient(create_app(settings_no_overlay))
    plain_metas = client_plain.get("/catalog/movie/telugu_recent.json").json()["metas"]
    assert plain_metas[0]["poster"] is None
    assert plain_metas[0]["name"].endswith(" FHD")

    cat_recent_p2 = client.get("/catalog/movie/telugu_recent/skip=1.json")
    assert cat_recent_p2.status_code == 200
    assert len(cat_recent_p2.json()["metas"]) == 1
    assert meta_p1["id"] != cat_recent_p2.json()["metas"][0]["id"]

    cat_trending = client.get("/catalog/series/telugu_trending.json")
    assert cat_trending.status_code == 200
    assert cat_trending.json()["metas"][0]["name"] == "Family Man"
    assert cat_trending.json()["metas"][0]["releaseInfo"] == "2025"

    meta_ser = client.get("/meta/series/SER0001.json")
    assert meta_ser.status_code == 200
    assert meta_ser.json()["meta"]["name"] == "Family Man"
    assert meta_ser.json()["meta"]["description"].startswith("FHD • Prime Video •")
    assert meta_ser.json()["meta"]["genres"] == ["Action", "Drama"]
    assert len(meta_ser.json()["meta"]["videos"]) == 6

    # Movie has both 1080p and 2160p stored -> addon returns ONLY single 1080p stream
    stream_mov = client.get("/stream/movie/MOV0001.json")
    assert stream_mov.status_code == 200
    assert len(stream_mov.json()["streams"]) == 1
    assert stream_mov.json()["streams"][0]["name"] == "TeluguCatalog\n1080p"
    assert stream_mov.json()["streams"][0]["sources"] == [
        "dht:1234567890abcdef1234567890abcdef12345678"
    ]

    # Zero/unrated TMDB scores must not emit imdbRating: "0.0"
    MovieRepository(DatabaseManager(db_path)).upsert(
        MovieCreate(title="Unrated Film", year=2026, status=MediaStatus.PRE_RELEASE, tmdb_rating=0.0)
    )
    unrated_meta = client.get("/meta/movie/MOV0003.json").json()["meta"]
    assert "imdbRating" not in unrated_meta

    # Episode 6 has 1080p + 720p -> returns BOTH streams by default (addon_max_streams=0)
    stream_ep6 = client.get("/stream/series/SER0001:3:6.json")
    assert stream_ep6.status_code == 200
    assert [s["name"] for s in stream_ep6.json()["streams"]] == [
        "TeluguCatalog\n1080p",
        "TeluguCatalog\n720p",
    ]
    assert stream_ep6.json()["streams"][0]["infoHash"] == "fedcba0987654321fedcba0987654321fedcba09"

    # Episode 5 has only 720p -> falls back to single 720p stream
    stream_ep5 = client.get("/stream/series/SER0001:3:5.json")
    assert stream_ep5.status_code == 200
    assert len(stream_ep5.json()["streams"]) == 1
    assert stream_ep5.json()["streams"][0]["name"] == "TeluguCatalog\n720p"


def test_tmdb_and_tvdb_enrichment_clients(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("TMDB_API_KEY", "tmdb-env-key")
    monkeypatch.setenv("TVDB_API_KEY", "tvdb-env-key")

    cache_file = tmp_path / "cache.json"
    mock_session = MagicMock()

    tmdb_search_resp = MagicMock()
    tmdb_search_resp.json.return_value = {
        "results": [
            {
                "id": 999,
                "vote_average": 8.6,
                "vote_count": 340,
                "popularity": 55.2,
                "poster_path": "/abc.jpg",
                "backdrop_path": "/back.jpg",
                "overview": "TMDB overview",
            }
        ]
    }
    tmdb_details_resp = MagicMock()
    tmdb_details_resp.json.return_value = {
        "backdrop_path": "/back780.jpg",
        "genres": [{"name": "Action"}, {"name": "Drama"}],
        "created_by": [{"name": "Raj & DK"}],
        "watch/providers": {"results": {"IN": {"flatrate": [{"provider_name": "Amazon Prime Video"}]}}},
        "networks": [{"name": "Amazon"}],
    }
    tvdb_login_resp = MagicMock()
    tvdb_login_resp.json.return_value = {"data": {"token": "jwt-token"}}
    tvdb_search_resp = MagicMock()
    tvdb_search_resp.json.return_value = {
        "data": [
            {
                "tvdb_id": "series-4242",
                "image_url": "https://artworks.thetvdb.com/poster.jpg",
                "overview": "TVDB overview",
            }
        ]
    }
    tvdb_detail_resp = MagicMock()
    tvdb_detail_resp.json.return_value = {"data": {"id": 4242, "score": 815}}

    mock_session.get.side_effect = [
        tmdb_search_resp,
        tmdb_details_resp,
        tvdb_search_resp,
        tvdb_detail_resp,
    ]
    mock_session.post.return_value = tvdb_login_resp

    tmdb = TmdbClient(cache_file=cache_file, session=mock_session)
    tvdb = TvdbClient(cache_file=cache_file, session=mock_session)
    matcher = MetadataMatcher(tmdb_client=tmdb, tvdb_client=tvdb)

    enriched = matcher.enrich(title="Family Man", year=2025, media_type=MediaType.SERIES)
    assert tmdb.api_key == "tmdb-env-key"
    assert tvdb.api_key == "tvdb-env-key"
    assert enriched.tmdb_id == 999
    assert enriched.tmdb_rating == 8.6
    assert enriched.tmdb_votes == 340
    assert enriched.tvdb_id == 4242
    assert enriched.tvdb_score == 815.0
    assert enriched.popularity == 55.2
    assert enriched.poster_url == "https://image.tmdb.org/t/p/w500/abc.jpg"
    assert enriched.backdrop_url == "https://image.tmdb.org/t/p/w780/back780.jpg"
    assert enriched.genres == "Action, Drama"
    assert enriched.director == "Raj & DK"
    assert enriched.streaming_provider == "Prime Video"


def test_poster_url_versioning_and_logo_invalidation(tmp_path: Path) -> None:
    import os
    from PIL import Image
    from metadata.logos import resolve_logo_key

    assert resolve_logo_key("Crunchyroll Amazon Channel") == "crunchyroll"
    assert resolve_logo_key("Vrott Amazon Channel") == "vrott"
    assert resolve_logo_key("ManoramaMAX Amazon Channel") == "manoramamax"

    db_path = tmp_path / "ver.db"
    _seed_sample_db(db_path)
    logos_dir = tmp_path / "logos_assets"
    posters_dir = tmp_path / "posters_cache"
    settings = Settings(
        db_path=db_path,
        log_dir=tmp_path / "logs",
        state_file=tmp_path / "state.json",
        unresolved_file=tmp_path / "unresolved.json",
        cache_file=tmp_path / "cache.json",
        poster_cache_dir=posters_dir,
        logos_dir=logos_dir,
        poster_overlay=True,
    )
    client = TestClient(create_app(settings))

    mov_recent_1 = client.get("/catalog/movie/telugu_recent.json").json()["metas"][0]["poster"]
    ser_recent_1 = client.get("/catalog/series/telugu_recent.json").json()["metas"][0]["poster"]
    assert "&v=" in mov_recent_1
    assert "&v=" in ser_recent_1

    # Fetch once so JPEG overlay + netflix.png exist on disk.
    first_img = client.get("/poster/movie/MOV0001.jpg?shape=poster").content
    cached_jpg = posters_dir / "MOV0001_poster_r0_NETFLIX_8.4_2024_THRILLER.jpg"
    assert cached_jpg.exists()

    # Replace netflix.png with a newer file -> both catalog ?v= token and cached JPEG refresh.
    netflix_png = logos_dir / "netflix.png"
    old_mtime = cached_jpg.stat().st_mtime_ns
    Image.new("RGBA", (64, 64), (255, 0, 0, 255)).save(netflix_png, format="PNG")
    os.utime(netflix_png, ns=(old_mtime + 2_000_000_000, old_mtime + 2_000_000_000))

    mov_recent_2 = client.get("/catalog/movie/telugu_recent.json").json()["metas"][0]["poster"]
    ser_recent_2 = client.get("/catalog/series/telugu_recent.json").json()["metas"][0]["poster"]
    assert mov_recent_2 != mov_recent_1
    assert ser_recent_2 != ser_recent_1

    second_img = client.get("/poster/movie/MOV0001.jpg?shape=poster").content
    assert second_img != first_img


def test_export_static_site_and_cli(tmp_path: Path, monkeypatch) -> None:
    import json
    import os
    from api.static_export import export_static_site
    from main import main as cli_main

    db_path = tmp_path / "static.db"
    db = _seed_sample_db(db_path)
    out_dir = tmp_path / "dist"
    settings = Settings(
        db_path=db_path,
        log_dir=tmp_path / "logs",
        state_file=tmp_path / "state.json",
        unresolved_file=tmp_path / "unresolved.json",
        cache_file=tmp_path / "cache.json",
        poster_cache_dir=tmp_path / "posters_cache",
        logos_dir=tmp_path / "logos_assets",
        catalog_page_size=1,
        poster_overlay=True,
    )
    base_url = "https://example.github.io/telugu_catalog"
    stats = export_static_site(db, settings, out_dir, public_base_url=base_url, workers=2)

    assert stats.movies == 2
    assert stats.series == 1
    assert (out_dir / ".nojekyll").exists()
    assert (out_dir / "index.html").exists()

    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["id"] == "org.telugu.catalog"

    recent_p1 = json.loads((out_dir / "catalog" / "movie" / "telugu_recent.json").read_text(encoding="utf-8"))
    recent_p2 = json.loads((out_dir / "catalog" / "movie" / "telugu_recent" / "skip=1.json").read_text(encoding="utf-8"))
    assert len(recent_p1["metas"]) == 1
    assert len(recent_p2["metas"]) == 1
    assert recent_p1["metas"][0]["poster"].startswith(f"{base_url}/poster/movie/")
    assert "?v=" in recent_p1["metas"][0]["poster"]

    trending_mov = json.loads((out_dir / "catalog" / "movie" / "telugu_trending.json").read_text(encoding="utf-8"))
    assert "_r1.jpg?v=" in trending_mov["metas"][0]["poster"]

    assert (out_dir / "poster" / "movie" / "MOV0001.jpg").read_bytes()[:2] == b"\xff\xd8"
    assert (out_dir / "poster" / "movie" / "MOV0002_r1.jpg").read_bytes()[:2] == b"\xff\xd8"

    mov_meta = json.loads((out_dir / "meta" / "movie" / "MOV0001.json").read_text(encoding="utf-8"))
    assert mov_meta["meta"]["name"] == "Lucky Baskhar"
    mov_stream = json.loads((out_dir / "stream" / "movie" / "MOV0001.json").read_text(encoding="utf-8"))
    assert mov_stream["streams"][0]["name"] == "TeluguCatalog\n1080p"

    if os.name != "nt":
        ep_stream = json.loads((out_dir / "stream" / "series" / "SER0001:3:6.json").read_text(encoding="utf-8"))
        assert ep_stream["streams"][0]["name"] == "TeluguCatalog\n1080p"

    # CLI entry point test (--export-static)
    cli_out = tmp_path / "cli_dist"
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("POSTER_CACHE_DIR", str(tmp_path / "posters_cache"))
    monkeypatch.setenv("LOGOS_DIR", str(tmp_path / "logos_assets"))
    assert cli_main(["--export-static", "--out-dir", str(cli_out), "--public-base-url", base_url]) == 0
    assert (cli_out / "manifest.json").exists()


def test_metadata_rejects_mismatched_title_like_mahasakthi_vs_parasakthi(
    tmp_path: Path, monkeypatch
) -> None:
    from utils.normalize import score_title_match

    monkeypatch.setenv("TMDB_API_KEY", "tmdb-test")
    monkeypatch.setenv("TVDB_API_KEY", "tvdb-test")

    assert score_title_match("Mahasakthi", ["பராசக்தி", "Parasakthi"])[0] is False
    assert score_title_match("HIT 4", ["HIT 3"])[0] is False
    assert score_title_match("Spider-Man: Brand New Day", ["Spider Man: Brand New Day"]) == (True, 1.0)

    cache_file = tmp_path / "cache.json"
    mock_session = MagicMock()

    # TVDB returns Parasakthi (363998) for Mahasakthi query -> must reject and return None.
    tvdb_login = MagicMock()
    tvdb_login.json.return_value = {"data": {"token": "jwt"}}
    tvdb_search = MagicMock()
    tvdb_search.json.return_value = {
        "data": [
            {
                "tvdb_id": "movie-363998",
                "name": "பராசக்தி",
                "year": "2026",
                "primary_language": "tam",
                "translations": {"eng": "Parasakthi", "tam": "பராசக்தி"},
                "image_url": "https://artworks.thetvdb.com/banners/v4/movie/363998/posters/679a12bc9a9ba.jpg",
            }
        ]
    }
    # TMDB has wrong result at index 0 and matching Telugu result at index 1 -> picks index 1.
    tmdb_search = MagicMock()
    tmdb_search.json.return_value = {
        "results": [
            {
                "id": 111,
                "title": "Parasakthi",
                "original_title": "Parasakthi",
                "original_language": "ta",
                "release_date": "2026-01-10",
                "popularity": 99.0,
                "poster_path": "/wrong.jpg",
            },
            {
                "id": 222,
                "title": "Mahasakthi",
                "original_title": "Mahasakthi",
                "original_language": "te",
                "release_date": "2026-11-06",
                "popularity": 12.0,
                "poster_path": "/right.jpg",
            },
        ]
    }
    tmdb_details = MagicMock()
    tmdb_details.json.return_value = {
        "backdrop_path": "/bg.jpg",
        "genres": [{"name": "Fantasy"}],
        "credits": {"crew": []},
        "watch/providers": {"results": {}},
    }

    mock_session.post.return_value = tvdb_login
    mock_session.get.side_effect = [tvdb_search, tmdb_search, tmdb_details]

    tvdb = TvdbClient(cache_file=cache_file, session=mock_session)
    assert tvdb.lookup("Mahasakthi", 2026, MediaType.MOVIE) is None

    tmdb = TmdbClient(cache_file=cache_file, session=mock_session)
    tmdb_res = tmdb.lookup("Mahasakthi", 2026, MediaType.MOVIE)
    assert tmdb_res is not None
    assert tmdb_res.tmdb_id == 222
    assert tmdb_res.poster_url == "https://image.tmdb.org/t/p/w500/right.jpg"


def test_tmdb_series_prefers_bigg_boss_telugu_over_tamil_2026(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("TMDB_API_KEY", "tmdb-test")
    cache_file = tmp_path / "cache.json"
    mock_session = MagicMock()

    # Year-filtered search (first_air_date_year=2026) only finds Tamil 2026 Bigg Boss.
    filtered_search = MagicMock()
    filtered_search.json.return_value = {
        "results": [
            {
                "id": 331758,
                "name": "Bigg Boss The Common Man",
                "original_name": "Bigg Boss",
                "original_language": "ta",
                "first_air_date": "2026-08-16",
                "popularity": 1.6,
                "poster_path": "/tamil_bb.jpg",
            }
        ]
    }
    # Un-filtered fallback finds original Telugu series (2017).
    unfiltered_search = MagicMock()
    unfiltered_search.json.return_value = {
        "results": [
            {
                "id": 11436,
                "name": "Bigg Boss",
                "original_name": "Bigg Boss",
                "original_language": "hi",
                "first_air_date": "2006-11-03",
                "popularity": 8.0,
                "poster_path": "/hindi_bb.jpg",
            },
            {
                "id": 73085,
                "name": "Bigg Boss Telugu",
                "original_name": "బిగ్ బాస్",
                "original_language": "te",
                "first_air_date": "2017-07-16",
                "popularity": 4.8,
                "poster_path": "/telugu_bb.jpg",
            },
        ]
    }
    details_resp = MagicMock()
    details_resp.json.return_value = {
        "backdrop_path": "/bb_bg.jpg",
        "genres": [{"name": "Reality"}],
        "credits": {"crew": []},
        "watch/providers": {"results": {"IN": {"flatrate": [{"provider_name": "JioHotstar"}]}}},
    }

    mock_session.get.side_effect = [filtered_search, unfiltered_search, details_resp]
    tmdb = TmdbClient(cache_file=cache_file, session=mock_session)
    res = tmdb.lookup("BIGG BOSS", 2026, MediaType.SERIES)
    assert res is not None
    assert res.tmdb_id == 73085
    assert res.poster_url == "https://image.tmdb.org/t/p/w500/telugu_bb.jpg"
    assert res.streaming_provider == "JioHotstar"


def test_showcases_all_1080p_and_720p_versions_on_screen(tmp_path: Path) -> None:
    db_path = tmp_path / "multi_streams.db"
    db = DatabaseManager(db_path)
    movies = MovieRepository(db)
    streams = StreamRepository(db)

    movie, _ = movies.upsert(MovieCreate(title="MultiRip Film", year=2026, status=MediaStatus.RELEASED))
    streams.upsert(
        StreamCreate(
            media_type=MediaType.MOVIE,
            media_id=movie.id,
            resolution=Resolution.FHD_1080P,
            codec=Codec.X264,
            magnet="magnet:?xt=urn:btih:aaaa1111aaaa1111aaaa1111aaaa1111aaaa1111&dn=MultiRip.1080p.AVC.mkv&xl=3221225472",
            source_url="https://site1.example/1",
            source_name="tamilmv",
            seeders=40,
        ),
        keep_all_versions=True,
    )
    streams.upsert(
        StreamCreate(
            media_type=MediaType.MOVIE,
            media_id=movie.id,
            resolution=Resolution.FHD_1080P,
            codec=Codec.X265,
            magnet="magnet:?xt=urn:btih:bbbb2222bbbb2222bbbb2222bbbb2222bbbb2222&dn=MultiRip.1080p.HEVC.mkv&xl=2147483648",
            source_url="https://site2.example/2",
            source_name="movierulz",
            seeders=250,
        ),
        keep_all_versions=True,
    )
    streams.upsert(
        StreamCreate(
            media_type=MediaType.MOVIE,
            media_id=movie.id,
            resolution=Resolution.HD_720P,
            codec=Codec.X264,
            magnet="magnet:?xt=urn:btih:cccc3333cccc3333cccc3333cccc3333cccc3333&dn=MultiRip.720p.mkv&xl=1073741824",
            source_url="https://site1.example/1",
            source_name="tamilmv",
            seeders=90,
        ),
        keep_all_versions=True,
    )
    streams.upsert(
        StreamCreate(
            media_type=MediaType.MOVIE,
            media_id=movie.id,
            resolution=Resolution.HD_720P,
            codec=Codec.X265,
            magnet="magnet:?xt=urn:btih:dddd4444dddd4444dddd4444dddd4444dddd4444&dn=MultiRip.720p.HEVC.mkv&xl=838860800",
            source_url="https://site2.example/2",
            source_name="movierulz",
            seeders=500,
        ),
        keep_all_versions=True,
    )

    settings = Settings(db_path=db_path, log_dir=tmp_path / "logs", addon_max_streams=0)
    client = TestClient(create_app(settings))
    resp = client.get(f"/stream/movie/{movie.catalog_id}.json")
    assert resp.status_code == 200
    items = resp.json()["streams"]
    assert len(items) == 4
    # 1080p first (sorted desc by seeders), then 720p (sorted desc by seeders)
    assert [s["name"] for s in items] == [
        "TeluguCatalog\n1080p",
        "TeluguCatalog\n1080p",
        "TeluguCatalog\n720p",
        "TeluguCatalog\n720p",
    ]
    assert items[0]["title"] == "🍿 MultiRip Film (2026)\n🌐 Telugu\n📺 1080p (x265) - 💾 2.0 GB\nHyderabad 👤 250"
    assert items[1]["title"] == "🍿 MultiRip Film (2026)\n🌐 Telugu\n📺 1080p (x264) - 💾 3.0 GB\nChennai 👤 40"
    assert items[2]["title"] == "🍿 MultiRip Film (2026)\n🌐 Telugu\n📺 720p (x265) - 💾 800 MB\nHyderabad 👤 500"
    assert items[3]["title"] == "🍿 MultiRip Film (2026)\n🌐 Telugu\n📺 720p (x264) - 💾 1.0 GB\nChennai 👤 90"
    for item in items:
        assert "movierulz" not in item["title"]
        assert "tamilmv" not in item["title"]
        assert ".mkv" not in item["title"]


def test_series_meta_episode_thumbnails_and_stream_file_idx(tmp_path: Path) -> None:
    db_path = tmp_path / "series_fix.db"
    db = DatabaseManager(db_path)
    series_repo = SeriesRepository(db)
    ep_repo = EpisodeRepository(db)
    stream_repo = StreamRepository(db)

    series, _ = series_repo.upsert(
        SeriesCreate(
            title="Akka",
            year=2026,
            status=MediaStatus.RELEASED,
            tmdb_id=259099,
            poster_url="https://image.tmdb.org/t/p/w500/akka_poster.jpg",
        )
    )
    ep1, _ = ep_repo.upsert(
        EpisodeCreate(
            series_id=series.id,
            season=1,
            episode=1,
            title="Arrival",
            thumbnail_url="https://image.tmdb.org/t/p/w500/still_ep1.jpg",
            overview="First episode overview.",
            air_date="2026-06-12",
        )
    )
    ep2, _ = ep_repo.upsert(
        EpisodeCreate(
            series_id=series.id,
            season=1,
            episode=2,
            title="Reckoning",
            thumbnail_url="https://image.tmdb.org/t/p/w500/still_ep2.jpg",
            overview="Second episode overview.",
            air_date="2026-06-12",
        )
    )

    pack_magnet = (
        "magnet:?xt=urn:btih:abababababababababababababababababababab"
        "&dn=Akka.2026.S01.1080p.NF.WEB-DL.mkv&xl=3221225472"
    )
    stream_repo.upsert(
        StreamCreate(
            media_type=MediaType.EPISODE,
            media_id=ep1.id,
            resolution=Resolution.FHD_1080P,
            codec=Codec.X264,
            magnet=pack_magnet,
            source_url="https://example.com/topic/1",
            source_name="tamilmv",
            seeders=120,
            file_idx=0,
            file_name="Akka.S01E01.1080p.mkv",
            file_size=450 * 1024 * 1024,
        ),
        keep_all_versions=True,
    )
    stream_repo.upsert(
        StreamCreate(
            media_type=MediaType.EPISODE,
            media_id=ep2.id,
            resolution=Resolution.FHD_1080P,
            codec=Codec.X264,
            magnet=pack_magnet,
            source_url="https://example.com/topic/1",
            source_name="tamilmv",
            seeders=120,
            file_idx=2,
            file_name="Akka.S01E02.1080p.mkv",
            file_size=397 * 1024 * 1024,
        ),
        keep_all_versions=True,
    )

    settings = Settings(db_path=db_path, log_dir=tmp_path / "logs", addon_max_streams=0)
    client = TestClient(create_app(settings))

    meta_resp = client.get(f"/meta/series/{series.catalog_id}.json")
    assert meta_resp.status_code == 200
    videos = meta_resp.json()["meta"]["videos"]
    assert len(videos) == 2
    assert videos[0]["thumbnail"] == "https://image.tmdb.org/t/p/w500/still_ep1.jpg"
    assert videos[1]["thumbnail"] == "https://image.tmdb.org/t/p/w500/still_ep2.jpg"
    assert videos[0]["thumbnail"] != videos[1]["thumbnail"]
    assert videos[1]["overview"] == "Second episode overview."
    assert videos[1]["released"] == "2026-06-12T00:00:00Z"

    st_resp = client.get(f"/stream/series/{series.catalog_id}:1:2.json")
    assert st_resp.status_code == 200
    st_items = st_resp.json()["streams"]
    assert len(st_items) == 1
    assert st_items[0]["fileIdx"] == 2
    assert st_items[0]["behaviorHints"]["filename"] == "Akka.S01E02.1080p.mkv"
    assert "397 MB" in st_items[0]["title"]


def test_tmdb_fetch_season_episodes_caches_stills(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("TMDB_API_KEY", "tmdb-env-key")
    cache_file = tmp_path / "cache.json"
    mock_session = MagicMock()
    season_resp = MagicMock()
    season_resp.json.return_value = {
        "episodes": [
            {
                "episode_number": 1,
                "name": "Pilot",
                "still_path": "/still1.jpg",
                "overview": "Ep 1 desc",
                "air_date": "2026-05-01",
            },
            {
                "episode_number": 2,
                "name": "Twist",
                "still_path": "/still2.jpg",
                "overview": "Ep 2 desc",
                "air_date": "2026-05-08",
            },
        ]
    }
    mock_session.get.return_value = season_resp

    tmdb = TmdbClient(cache_file=cache_file, session=mock_session)
    eps = tmdb.fetch_season_episodes(12345, 1)
    assert eps[1]["thumbnail_url"] == "https://image.tmdb.org/t/p/w500/still1.jpg"
    assert eps[2]["thumbnail_url"] == "https://image.tmdb.org/t/p/w500/still2.jpg"
    assert eps[2]["title"] == "Twist"
    assert eps[2]["air_date"] == "2026-05-08"

    # Second call reads from cache without extra HTTP GET.
    eps_cached = tmdb.fetch_season_episodes(12345, 1)
    assert eps_cached == eps
    assert mock_session.get.call_count == 1
