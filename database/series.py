"""Series repository for SQLite persistence, deduplication, and catalog queries."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

from models.movie import MediaStatus
from models.series import Series, SeriesCreate
from utils.helpers import utc_now_iso
from utils.normalize import directors_overlap, is_same_work, normalize_title_key


def _row_to_series(row: sqlite3.Row) -> Series:
    """Convert a SQLite row into a validated Series model."""
    return Series(
        id=row["id"],
        title=row["title"],
        year=row["year"],
        status=MediaStatus(row["status"]),
        poster_url=row["poster_url"],
        backdrop_url=row["backdrop_url"],
        genres=row["genres"],
        director=row["director"],
        streaming_provider=row["streaming_provider"],
        source_name=row["source_name"] or "tamilmv",
        source_priority=row["source_priority"] if row["source_priority"] is not None else 1,
        tmdb_id=row["tmdb_id"],
        tmdb_rating=row["tmdb_rating"],
        tmdb_votes=row["tmdb_votes"],
        tvdb_id=row["tvdb_id"],
        tvdb_score=row["tvdb_score"],
        popularity=row["popularity"],
        trending_rank=row["trending_rank"],
        source_section=row["source_section"],
        imdb_id=row["imdb_id"],
        overview=row["overview"],
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


class SeriesRepository:
    """Handles CRUD, enrichment updates, and filtered views for series."""

    def __init__(self, db_manager) -> None:
        self.db = db_manager

    def find_by_title_and_year(
        self, title: str, year: int | None, director: str | None = None
    ) -> Series | None:
        """Find a series by normalized title, matching director or compatible year."""
        target_key = normalize_title_key(title)
        with self.db.connection() as conn:
            rows = conn.execute("SELECT * FROM series ORDER BY id ASC").fetchall()
            for row in rows:
                if normalize_title_key(row["title"]) != target_key:
                    continue
                dir_match = directors_overlap(director, row["director"])
                if dir_match is False:
                    continue
                if dir_match is True:
                    return _row_to_series(row)
                row_year = row["year"]
                if year is None or row_year is None or row_year == year:
                    return _row_to_series(row)
        return None

    def get_by_id(self, series_id: int) -> Series | None:
        """Fetch a single series by integer ID."""
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM series WHERE id = ?", (series_id,)).fetchone()
            return _row_to_series(row) if row else None

    def list_all(self, status: MediaStatus | None = None) -> list[Series]:
        """List all series optionally filtered by release status."""
        with self.db.connection() as conn:
            if status is not None:
                rows = conn.execute(
                    "SELECT * FROM series WHERE status = ? ORDER BY id ASC",
                    (status.value,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM series ORDER BY id ASC").fetchall()
            return [_row_to_series(row) for row in rows]

    def list_catalog_recent(self, limit: int | None = None, offset: int = 0) -> list[Series]:
        """List the full series catalog ordered with most recently added/updated first."""
        with self.db.connection() as conn:
            if limit is not None:
                rows = conn.execute(
                    """
                    SELECT * FROM series
                    ORDER BY updated_at DESC, id DESC
                    LIMIT ? OFFSET ?
                    """,
                    (limit, offset),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM series ORDER BY updated_at DESC, id DESC"
                ).fetchall()
            return [_row_to_series(row) for row in rows]

    def list_recent(self, days: int = 7) -> list[Series]:
        """List series created or updated within the last N days, newest first."""
        cutoff = (datetime.now(UTC) - timedelta(days=days)).replace(microsecond=0).isoformat()
        with self.db.connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM series
                WHERE updated_at >= ? OR created_at >= ?
                ORDER BY updated_at DESC, id DESC
                """,
                (cutoff, cutoff),
            ).fetchall()
            return [_row_to_series(row) for row in rows]

    def list_top_rated(self, limit: int = 50) -> list[Series]:
        """List series ordered by TMDB rating, vote count, and TVDB score."""
        with self.db.connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM series
                WHERE tmdb_rating IS NOT NULL OR tvdb_score IS NOT NULL
                ORDER BY
                    COALESCE(tmdb_rating, -1) DESC,
                    COALESCE(tmdb_votes, 0) DESC,
                    COALESCE(tvdb_score, -1) DESC,
                    id ASC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [_row_to_series(row) for row in rows]

    def list_trending(self, limit: int = 50) -> list[Series]:
        """List trending series ordered by external trending rank, weekly top block, and popularity."""
        with self.db.connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM series
                WHERE trending_rank IS NOT NULL
                   OR source_section = 'top_releases'
                   OR popularity IS NOT NULL
                ORDER BY
                    CASE WHEN trending_rank IS NULL THEN 1 ELSE 0 END ASC,
                    trending_rank ASC,
                    CASE WHEN source_section = 'top_releases' THEN 0 ELSE 1 END ASC,
                    COALESCE(popularity, 0) DESC,
                    COALESCE(tvdb_score, 0) DESC,
                    id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [_row_to_series(row) for row in rows]

    def update_enrichment(
        self,
        series_id: int,
        *,
        poster_url: str | None = None,
        backdrop_url: str | None = None,
        genres: str | None = None,
        director: str | None = None,
        streaming_provider: str | None = None,
        tmdb_id: int | None = None,
        tmdb_rating: float | None = None,
        tmdb_votes: int | None = None,
        tvdb_id: int | None = None,
        tvdb_score: float | None = None,
        popularity: float | None = None,
        trending_rank: int | None = None,
        overview: str | None = None,
    ) -> None:
        """Update ratings, trending rank, and metadata without altering release updated_at."""
        with self.db.connection() as conn:
            conn.execute(
                """
                UPDATE series
                SET poster_url = COALESCE(?, poster_url),
                    backdrop_url = COALESCE(?, backdrop_url),
                    genres = COALESCE(?, genres),
                    director = COALESCE(?, director),
                    streaming_provider = COALESCE(?, streaming_provider),
                    tmdb_id = COALESCE(?, tmdb_id),
                    tmdb_rating = COALESCE(?, tmdb_rating),
                    tmdb_votes = COALESCE(?, tmdb_votes),
                    tvdb_id = COALESCE(?, tvdb_id),
                    tvdb_score = COALESCE(?, tvdb_score),
                    popularity = COALESCE(?, popularity),
                    trending_rank = COALESCE(?, trending_rank),
                    overview = COALESCE(?, overview)
                WHERE id = ?
                """,
                (
                    poster_url,
                    backdrop_url,
                    genres,
                    director,
                    streaming_provider,
                    tmdb_id,
                    tmdb_rating,
                    tmdb_votes,
                    tvdb_id,
                    tvdb_score,
                    popularity,
                    trending_rank,
                    overview,
                    series_id,
                ),
            )

    def clear_trending_ranks(self) -> None:
        """Reset external trending ranks before refreshing weekly trending."""
        with self.db.connection() as conn:
            conn.execute("UPDATE series SET trending_rank = NULL")

    def remove_superseded_pre_releases(self) -> int:
        """Remove PRE series rows superseded by an FHD/official match (checked with director/year)."""
        all_series = self.list_all()
        released_series = [s for s in all_series if s.status == MediaStatus.RELEASED]
        removed = 0
        with self.db.connection() as conn:
            for series in all_series:
                if series.status != MediaStatus.PRE_RELEASE:
                    continue
                if any(
                    is_same_work(
                        series.title,
                        series.year,
                        series.director,
                        rel.title,
                        rel.year,
                        rel.director,
                    )
                    for rel in released_series
                ):
                    conn.execute(
                        """
                        DELETE FROM streams
                        WHERE media_type = 'episode'
                          AND media_id IN (SELECT id FROM episodes WHERE series_id = ?)
                        """,
                        (series.id,),
                    )
                    conn.execute(
                        "DELETE FROM streams WHERE media_type = 'series' AND media_id = ?",
                        (series.id,),
                    )
                    conn.execute("DELETE FROM series WHERE id = ?", (series.id,))
                    removed += 1
        return removed

    def upsert(self, payload: SeriesCreate) -> tuple[Series, bool]:
        """Insert a new series or merge with an existing series respecting director and priority.

        Returns (series, created_flag). Clears superseded PRE episode streams when
        upgrading a series from 'pre-release' to 'released'.
        """
        existing = self.find_by_title_and_year(
            payload.title, payload.year, director=payload.director
        )
        now = utc_now_iso()

        if existing is not None:
            upgraded_to_ott = (
                existing.status == MediaStatus.PRE_RELEASE
                and payload.status == MediaStatus.RELEASED
            )
            new_status = (
                MediaStatus.RELEASED
                if existing.status == MediaStatus.RELEASED or payload.status == MediaStatus.RELEASED
                else MediaStatus.PRE_RELEASE
            )
            prefer_incoming = payload.source_priority <= existing.source_priority
            resolved_poster = (
                (payload.poster_url or existing.poster_url)
                if prefer_incoming
                else (existing.poster_url or payload.poster_url)
            )
            resolved_backdrop = (
                (payload.backdrop_url or existing.backdrop_url)
                if prefer_incoming
                else (existing.backdrop_url or payload.backdrop_url)
            )
            resolved_genres = (
                (payload.genres or existing.genres)
                if prefer_incoming
                else (existing.genres or payload.genres)
            )
            resolved_director = (
                (payload.director or existing.director)
                if prefer_incoming
                else (existing.director or payload.director)
            )
            resolved_provider = (
                (payload.streaming_provider or existing.streaming_provider)
                if prefer_incoming
                else (existing.streaming_provider or payload.streaming_provider)
            )
            resolved_overview = (
                (payload.overview or existing.overview)
                if prefer_incoming
                else (existing.overview or payload.overview)
            )
            resolved_source_name = (
                payload.source_name if prefer_incoming else existing.source_name
            )
            resolved_source_priority = min(existing.source_priority, payload.source_priority)

            with self.db.connection() as conn:
                if upgraded_to_ott:
                    conn.execute(
                        """
                        DELETE FROM streams
                        WHERE media_type = 'episode'
                          AND media_id IN (SELECT id FROM episodes WHERE series_id = ?)
                        """,
                        (existing.id,),
                    )
                    conn.execute(
                        "DELETE FROM streams WHERE media_type = 'series' AND media_id = ?",
                        (existing.id,),
                    )
                conn.execute(
                    """
                    UPDATE series
                    SET status = ?,
                        year = COALESCE(year, ?),
                        poster_url = ?,
                        backdrop_url = ?,
                        genres = ?,
                        director = ?,
                        streaming_provider = ?,
                        source_name = ?,
                        source_priority = ?,
                        tmdb_id = COALESCE(?, tmdb_id),
                        tmdb_rating = COALESCE(?, tmdb_rating),
                        tmdb_votes = COALESCE(?, tmdb_votes),
                        tvdb_id = COALESCE(?, tvdb_id),
                        tvdb_score = COALESCE(?, tvdb_score),
                        popularity = COALESCE(?, popularity),
                        trending_rank = COALESCE(?, trending_rank),
                        source_section = COALESCE(?, source_section),
                        imdb_id = COALESCE(?, imdb_id),
                        overview = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        new_status.value,
                        payload.year,
                        resolved_poster,
                        resolved_backdrop,
                        resolved_genres,
                        resolved_director,
                        resolved_provider,
                        resolved_source_name,
                        resolved_source_priority,
                        payload.tmdb_id,
                        payload.tmdb_rating,
                        payload.tmdb_votes,
                        payload.tvdb_id,
                        payload.tvdb_score,
                        payload.popularity,
                        payload.trending_rank,
                        payload.source_section,
                        payload.imdb_id,
                        resolved_overview,
                        now,
                        existing.id,
                    ),
                )
            updated = self.get_by_id(existing.id)
            assert updated is not None
            return updated, False

        with self.db.connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO series (
                    title, year, status, poster_url, backdrop_url, genres, director,
                    streaming_provider, source_name, source_priority, tmdb_id, tmdb_rating,
                    tmdb_votes, tvdb_id, tvdb_score, popularity, trending_rank,
                    source_section, imdb_id, overview, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    payload.title,
                    payload.year,
                    payload.status.value,
                    payload.poster_url,
                    payload.backdrop_url,
                    payload.genres,
                    payload.director,
                    payload.streaming_provider,
                    payload.source_name,
                    payload.source_priority,
                    payload.tmdb_id,
                    payload.tmdb_rating,
                    payload.tmdb_votes,
                    payload.tvdb_id,
                    payload.tvdb_score,
                    payload.popularity,
                    payload.trending_rank,
                    payload.source_section,
                    payload.imdb_id,
                    payload.overview,
                    now,
                    now,
                ),
            )
            new_id = int(cursor.lastrowid)
        created = self.get_by_id(new_id)
        assert created is not None
        return created, True
