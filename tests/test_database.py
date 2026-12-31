"""Tests for SQLite deduplication, incremental series episodes, stream preference, and topic tracking."""

from pathlib import Path

from database.db import DatabaseManager
from database.episodes import EpisodeRepository
from database.movies import MovieRepository
from database.series import SeriesRepository
from database.streams import StreamRepository
from models.episode import EpisodeCreate
from models.movie import MediaStatus, MovieCreate
from models.series import SeriesCreate
from models.stream import Codec, MediaType, Resolution, StreamCreate


def test_movie_deduplication_and_status_upgrade(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "test.db")
    movies = MovieRepository(db)

    m1, created1 = movies.upsert(
        MovieCreate(title="HIT 4", year=2026, status=MediaStatus.PRE_RELEASE)
    )
    m2, created2 = movies.upsert(
        MovieCreate(title="hit 4", year=2026, status=MediaStatus.RELEASED)
    )
    m3, created3 = movies.upsert(
        MovieCreate(title="HIT 4", year=2026, status=MediaStatus.PRE_RELEASE)
    )

    assert created1 is True
    assert created2 is False
    assert created3 is False
    assert m1.id == m2.id == m3.id
    # Upgraded to released, never downgraded back to pre-release
    assert m3.status == MediaStatus.RELEASED
    assert len(movies.list_all()) == 1


def test_series_incremental_episode_append_without_duplicate_series(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "test.db")
    series_repo = SeriesRepository(db)
    episode_repo = EpisodeRepository(db)

    s1, s1_created = series_repo.upsert(
        SeriesCreate(title="Family Man", year=2025, status=MediaStatus.RELEASED)
    )
    ep1, ep1_created = episode_repo.upsert(
        EpisodeCreate(series_id=s1.id, season=1, episode=1, title="Family Man S01E01")
    )

    # Week 2: new episode for same series
    s2, s2_created = series_repo.upsert(
        SeriesCreate(title="Family Man", year=2025, status=MediaStatus.RELEASED)
    )
    ep2, ep2_created = episode_repo.upsert(
        EpisodeCreate(series_id=s2.id, season=1, episode=2, title="Family Man S01E02")
    )

    assert s1_created is True
    assert s2_created is False
    assert s1.id == s2.id
    assert ep1_created is True
    assert ep2_created is True
    assert ep1.id != ep2.id
    assert len(series_repo.list_all()) == 1
    assert [ep.code for ep in episode_repo.list_by_series(s1.id)] == ["S01E01", "S01E02"]


def test_stream_prefers_x265_over_x264_and_never_downgrades(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "test.db")
    streams = StreamRepository(db)

    streams.upsert(
        StreamCreate(
            media_type=MediaType.MOVIE,
            media_id=1,
            resolution=Resolution.FHD_1080P,
            codec=Codec.X264,
            magnet="magnet:?xt=urn:btih:aaaa",
            source_url="https://example.com/1",
        )
    )
    streams.upsert(
        StreamCreate(
            media_type=MediaType.MOVIE,
            media_id=1,
            resolution=Resolution.FHD_1080P,
            codec=Codec.X265,
            magnet="magnet:?xt=urn:btih:bbbb",
            source_url="https://example.com/2",
        )
    )
    # Subsequent x264 for same resolution must NOT overwrite x265
    streams.upsert(
        StreamCreate(
            media_type=MediaType.MOVIE,
            media_id=1,
            resolution=Resolution.FHD_1080P,
            codec=Codec.X264,
            magnet="magnet:?xt=urn:btih:cccc",
            source_url="https://example.com/3",
        )
    )

    stored = streams.list_for_media(MediaType.MOVIE, 1)
    assert len(stored) == 1
    assert stored[0].codec == Codec.X265
    assert stored[0].magnet == "magnet:?xt=urn:btih:bbbb"


def test_processed_topics_tracking(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "test.db")
    assert db.is_topic_processed("201465") is False
    db.mark_topic_processed(
        topic_id="201465",
        url="https://www.1tamilmv.money/index.php?/forums/topic/201465/",
        outcome="stored",
        title="Hope (2026)",
        section="recently_added",
    )
    assert db.is_topic_processed("201465") is True
    assert db.get_processed_topic_ids() == ["201465"]


def test_ott_upgrade_removes_pre_streams_and_superseded_pre_entries(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "pre_ott.db")
    movies = MovieRepository(db)
    streams = StreamRepository(db)

    # First a yearless PRE release arrives with 720p and 1080p x265 CAM magnets.
    pre_movie, _ = movies.upsert(
        MovieCreate(title="Pushpa 3", year=None, status=MediaStatus.PRE_RELEASE)
    )
    streams.upsert(
        StreamCreate(
            media_type=MediaType.MOVIE,
            media_id=pre_movie.id,
            resolution=Resolution.FHD_1080P,
            codec=Codec.X265,
            magnet="magnet:?xt=urn:btih:pre1080",
            source_url="https://example.com/pre",
        )
    )
    streams.upsert(
        StreamCreate(
            media_type=MediaType.MOVIE,
            media_id=pre_movie.id,
            resolution=Resolution.HD_720P,
            codec=Codec.X264,
            magnet="magnet:?xt=urn:btih:pre720",
            source_url="https://example.com/pre",
        )
    )

    # Later the official OTT release arrives with year=2026 and 1080p x264.
    ott_movie, _ = movies.upsert(
        MovieCreate(title="Pushpa 3", year=2026, status=MediaStatus.RELEASED)
    )
    streams.upsert(
        StreamCreate(
            media_type=MediaType.MOVIE,
            media_id=ott_movie.id,
            resolution=Resolution.FHD_1080P,
            codec=Codec.X264,
            magnet="magnet:?xt=urn:btih:ott1080",
            source_url="https://example.com/ott",
        )
    )

    assert ott_movie.id == pre_movie.id
    assert ott_movie.status == MediaStatus.RELEASED
    remaining_streams = streams.list_for_media(MediaType.MOVIE, ott_movie.id)
    assert len(remaining_streams) == 1
    assert remaining_streams[0].magnet == "magnet:?xt=urn:btih:ott1080"
    assert remaining_streams[0].codec == Codec.X264
    assert len(movies.list_all()) == 1


def test_director_distinguishes_same_title_movies_and_supersedes_matching_pre(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "director.db")
    movies = MovieRepository(db)

    # Same title, same year, DIFFERENT directors -> keep both (distinct works).
    m1, c1 = movies.upsert(
        MovieCreate(title="Kingdom", year=2025, status=MediaStatus.PRE_RELEASE, director="Gowtam Tinnanuri")
    )
    m2, c2 = movies.upsert(
        MovieCreate(title="Kingdom", year=2025, status=MediaStatus.RELEASED, director="Another Director")
    )
    assert c1 is True and c2 is True
    assert m1.id != m2.id
    assert movies.remove_superseded_pre_releases() == 0
    assert len(movies.list_all()) == 2

    # Same title, SAME director -> FHD replaces PRE.
    m3, c3 = movies.upsert(
        MovieCreate(title="Kingdom", year=2025, status=MediaStatus.RELEASED, director="Gowtam Tinnanuri")
    )
    assert c3 is False
    assert m3.id == m1.id
    assert m3.status == MediaStatus.RELEASED


def test_stream_prefers_healthier_magnet_when_seeders_higher(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "health.db")
    streams = StreamRepository(db)

    streams.upsert(
        StreamCreate(
            media_type=MediaType.MOVIE,
            media_id=1,
            resolution=Resolution.FHD_1080P,
            codec=Codec.X265,
            magnet="magnet:?xt=urn:btih:lowseed",
            source_url="https://site1.example/1",
            source_name="tamilmv",
            source_priority=1,
            seeders=12,
        ),
        priority_mode="health",
    )
    streams.upsert(
        StreamCreate(
            media_type=MediaType.MOVIE,
            media_id=1,
            resolution=Resolution.FHD_1080P,
            codec=Codec.X264,
            magnet="magnet:?xt=urn:btih:highseed",
            source_url="https://site2.example/2",
            source_name="site2",
            source_priority=2,
            seeders=240,
        ),
        priority_mode="health",
    )

    stored = streams.list_for_media(MediaType.MOVIE, 1)
    assert len(stored) == 1
    assert stored[0].magnet == "magnet:?xt=urn:btih:highseed"
    assert stored[0].seeders == 240


def test_stream_keep_all_versions_stores_multiple_1080p_and_720p(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "all_versions.db")
    streams = StreamRepository(db)

    for codec, magnet_hash, src, seeders in (
        (Codec.X264, "aaaa", "tamilmv", 30),
        (Codec.X265, "bbbb", "movierulz", 150),
    ):
        streams.upsert(
            StreamCreate(
                media_type=MediaType.MOVIE,
                media_id=1,
                resolution=Resolution.FHD_1080P,
                codec=codec,
                magnet=f"magnet:?xt=urn:btih:{magnet_hash}",
                source_url=f"https://{src}.example/1",
                source_name=src,
                seeders=seeders,
            ),
            keep_all_versions=True,
        )

    # Updating same infohash updates seeders rather than duplicating rows.
    streams.upsert(
        StreamCreate(
            media_type=MediaType.MOVIE,
            media_id=1,
            resolution=Resolution.FHD_1080P,
            codec=Codec.X264,
            magnet="magnet:?xt=urn:btih:aaaa",
            source_url="https://tamilmv.example/1",
            source_name="tamilmv",
            seeders=80,
        ),
        keep_all_versions=True,
    )

    stored = streams.list_for_media(MediaType.MOVIE, 1)
    assert len(stored) == 2
    assert [(s.codec, s.seeders) for s in stored] == [(Codec.X265, 150), (Codec.X264, 80)]


def test_episode_enrichment_and_stream_file_mapping(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "ep_map.db")
    series_repo = SeriesRepository(db)
    ep_repo = EpisodeRepository(db)
    stream_repo = StreamRepository(db)

    series, _ = series_repo.upsert(
        SeriesCreate(title="Test Series", year=2026, status=MediaStatus.RELEASED)
    )
    ep, _ = ep_repo.upsert(
        EpisodeCreate(series_id=series.id, season=1, episode=2, title="Test Series S01E02")
    )
    ep_repo.update_enrichment(
        ep.id,
        title="Second Chapter",
        thumbnail_url="https://image.tmdb.org/t/p/w500/ep2.jpg",
        overview="Chapter two plot.",
        air_date="2026-07-01",
    )
    refreshed_ep = ep_repo.get_by_series_season_episode(series.id, 1, 2)
    assert refreshed_ep is not None
    assert refreshed_ep.title == "Second Chapter"
    assert refreshed_ep.thumbnail_url == "https://image.tmdb.org/t/p/w500/ep2.jpg"
    assert refreshed_ep.overview == "Chapter two plot."
    assert refreshed_ep.air_date == "2026-07-01"

    st = stream_repo.upsert(
        StreamCreate(
            media_type=MediaType.EPISODE,
            media_id=ep.id,
            resolution=Resolution.FHD_1080P,
            codec=Codec.X264,
            magnet="magnet:?xt=urn:btih:cccc",
            source_url="https://example.com/topic/99",
            source_name="tamilmv",
        ),
        keep_all_versions=True,
    )
    assert st.file_idx is None
    stream_repo.update_file_mapping(
        st.id,
        file_idx=2,
        file_name="Test.Series.S01E02.1080p.mkv",
        file_size=412_000_000,
    )
    mapped = stream_repo.list_for_media(MediaType.EPISODE, ep.id)[0]
    assert mapped.file_idx == 2
    assert mapped.file_name == "Test.Series.S01E02.1080p.mkv"
    assert mapped.file_size == 412_000_000
