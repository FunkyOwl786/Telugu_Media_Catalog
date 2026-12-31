"""Episode repository for SQLite persistence and incremental appending."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from models.episode import Episode, EpisodeCreate
from utils.helpers import utc_now_iso


def _row_to_episode(row: sqlite3.Row) -> Episode:
    """Convert a SQLite row into a validated Episode model."""
    return Episode(
        id=row["id"],
        series_id=row["series_id"],
        season=row["season"],
        episode=row["episode"],
        title=row["title"],
        thumbnail_url=row["thumbnail_url"] if "thumbnail_url" in row.keys() else None,
        overview=row["overview"] if "overview" in row.keys() else None,
        air_date=row["air_date"] if "air_date" in row.keys() else None,
        created_at=datetime.fromisoformat(row["created_at"]),
    )


class EpisodeRepository:
    """Handles incremental episode creation and retrieval for series."""

    def __init__(self, db_manager) -> None:
        self.db = db_manager

    def get_by_series_season_episode(
        self, series_id: int, season: int, episode: int
    ) -> Episode | None:
        """Look up a specific episode within a series."""
        with self.db.connection() as conn:
            row = conn.execute(
                """
                SELECT * FROM episodes
                WHERE series_id = ? AND season = ? AND episode = ?
                """,
                (series_id, season, episode),
            ).fetchone()
            return _row_to_episode(row) if row else None

    def list_by_series(self, series_id: int) -> list[Episode]:
        """List all episodes for a series ordered by season and episode number."""
        with self.db.connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM episodes
                WHERE series_id = ?
                ORDER BY season ASC, episode ASC
                """,
                (series_id,),
            ).fetchall()
            return [_row_to_episode(row) for row in rows]

    def update_enrichment(
        self,
        episode_id: int,
        *,
        title: str | None = None,
        thumbnail_url: str | None = None,
        overview: str | None = None,
        air_date: str | None = None,
    ) -> None:
        """Update TMDB episode title, thumbnail, overview, and air date."""
        with self.db.connection() as conn:
            conn.execute(
                """
                UPDATE episodes
                SET title = COALESCE(?, title),
                    thumbnail_url = COALESCE(?, thumbnail_url),
                    overview = COALESCE(?, overview),
                    air_date = COALESCE(?, air_date)
                WHERE id = ?
                """,
                (title, thumbnail_url, overview, air_date, episode_id),
            )

    def upsert(self, payload: EpisodeCreate) -> tuple[Episode, bool]:
        """Append a new episode to an existing series if not already stored.

        Returns (episode, created_flag).
        """
        existing = self.get_by_series_season_episode(
            payload.series_id, payload.season, payload.episode
        )
        if existing is not None:
            if any(
                v is not None
                for v in (payload.thumbnail_url, payload.overview, payload.air_date)
            ):
                self.update_enrichment(
                    existing.id,
                    title=payload.title if payload.title else None,
                    thumbnail_url=payload.thumbnail_url,
                    overview=payload.overview,
                    air_date=payload.air_date,
                )
                refreshed = self.get_by_series_season_episode(
                    payload.series_id, payload.season, payload.episode
                )
                return refreshed or existing, False
            return existing, False

        now = utc_now_iso()
        with self.db.connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO episodes (
                    series_id, season, episode, title, thumbnail_url, overview, air_date, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    payload.series_id,
                    payload.season,
                    payload.episode,
                    payload.title,
                    payload.thumbnail_url,
                    payload.overview,
                    payload.air_date,
                    now,
                ),
            )
            ep_id = int(cursor.lastrowid)
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM episodes WHERE id = ?", (ep_id,)).fetchone()
        assert row is not None
        return _row_to_episode(row), True
