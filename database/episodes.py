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

    def upsert(self, payload: EpisodeCreate) -> tuple[Episode, bool]:
        """Append a new episode to an existing series if not already stored.

        Returns (episode, created_flag).
        """
        existing = self.get_by_series_season_episode(
            payload.series_id, payload.season, payload.episode
        )
        if existing is not None:
            return existing, False

        now = utc_now_iso()
        with self.db.connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO episodes (series_id, season, episode, title, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (payload.series_id, payload.season, payload.episode, payload.title, now),
            )
            ep_id = int(cursor.lastrowid)
        with self.db.connection() as conn:
            row = conn.execute("SELECT * FROM episodes WHERE id = ?", (ep_id,)).fetchone()
        assert row is not None
        return _row_to_episode(row), True
