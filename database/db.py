"""SQLite connection management, schema initialization, migrations, and topic tracking."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from utils.helpers import utc_now_iso

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS movies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL COLLATE NOCASE,
    year INTEGER,
    status TEXT NOT NULL CHECK (status IN ('pre-release', 'released')),
    poster_url TEXT,
    backdrop_url TEXT,
    genres TEXT,
    director TEXT,
    streaming_provider TEXT,
    source_name TEXT DEFAULT 'tamilmv',
    source_priority INTEGER DEFAULT 1,
    tmdb_id INTEGER,
    tmdb_rating REAL,
    tmdb_votes INTEGER,
    tvdb_id INTEGER,
    tvdb_score REAL,
    popularity REAL,
    trending_rank INTEGER,
    source_section TEXT,
    imdb_id TEXT,
    overview TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (title, year, director)
);

CREATE TABLE IF NOT EXISTS series (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL COLLATE NOCASE,
    year INTEGER,
    status TEXT NOT NULL CHECK (status IN ('pre-release', 'released')),
    poster_url TEXT,
    backdrop_url TEXT,
    genres TEXT,
    director TEXT,
    streaming_provider TEXT,
    source_name TEXT DEFAULT 'tamilmv',
    source_priority INTEGER DEFAULT 1,
    tmdb_id INTEGER,
    tmdb_rating REAL,
    tmdb_votes INTEGER,
    tvdb_id INTEGER,
    tvdb_score REAL,
    popularity REAL,
    trending_rank INTEGER,
    source_section TEXT,
    imdb_id TEXT,
    overview TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (title, year, director)
);

CREATE TABLE IF NOT EXISTS episodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    series_id INTEGER NOT NULL,
    season INTEGER NOT NULL,
    episode INTEGER NOT NULL,
    title TEXT NOT NULL,
    thumbnail_url TEXT,
    overview TEXT,
    air_date TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (series_id) REFERENCES series(id) ON DELETE CASCADE,
    UNIQUE (series_id, season, episode)
);

CREATE TABLE IF NOT EXISTS streams (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    media_type TEXT NOT NULL CHECK (media_type IN ('movie', 'series', 'episode')),
    media_id INTEGER NOT NULL,
    resolution TEXT NOT NULL CHECK (resolution IN ('2160p', '1080p', '720p')),
    codec TEXT NOT NULL CHECK (codec IN ('x265', 'x264')),
    magnet TEXT NOT NULL,
    source_url TEXT NOT NULL,
    source_name TEXT DEFAULT 'tamilmv',
    source_priority INTEGER DEFAULT 1,
    seeders INTEGER DEFAULT 0,
    leechers INTEGER DEFAULT 0,
    file_idx INTEGER,
    file_name TEXT,
    file_size INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (media_type, media_id, magnet)
);

CREATE TABLE IF NOT EXISTS processed_topics (
    topic_id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    title TEXT,
    section TEXT,
    outcome TEXT NOT NULL,
    processed_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_movies_status_title ON movies (status, title);
CREATE INDEX IF NOT EXISTS idx_series_status_title ON series (status, title);
CREATE INDEX IF NOT EXISTS idx_episodes_series_season_ep ON episodes (series_id, season, episode);
CREATE INDEX IF NOT EXISTS idx_streams_lookup ON streams (media_type, media_id, resolution);
"""

_ENRICHMENT_COLUMNS: tuple[tuple[str, str], ...] = (
    ("backdrop_url", "TEXT"),
    ("genres", "TEXT"),
    ("director", "TEXT"),
    ("streaming_provider", "TEXT"),
    ("source_name", "TEXT DEFAULT 'tamilmv'"),
    ("source_priority", "INTEGER DEFAULT 1"),
    ("tmdb_rating", "REAL"),
    ("tmdb_votes", "INTEGER"),
    ("tvdb_id", "INTEGER"),
    ("tvdb_score", "REAL"),
    ("popularity", "REAL"),
    ("trending_rank", "INTEGER"),
    ("source_section", "TEXT"),
)

_STREAM_MIGRATION_COLUMNS: tuple[tuple[str, str], ...] = (
    ("source_name", "TEXT DEFAULT 'tamilmv'"),
    ("source_priority", "INTEGER DEFAULT 1"),
    ("seeders", "INTEGER DEFAULT 0"),
    ("leechers", "INTEGER DEFAULT 0"),
    ("file_idx", "INTEGER"),
    ("file_name", "TEXT"),
    ("file_size", "INTEGER DEFAULT 0"),
)

_EPISODE_MIGRATION_COLUMNS: tuple[tuple[str, str], ...] = (
    ("thumbnail_url", "TEXT"),
    ("overview", "TEXT"),
    ("air_date", "TEXT"),
)


class DatabaseManager:
    """Manages SQLite connections, transactions, and processed topic tracking."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """Yield a SQLite connection configured with row factory and foreign keys."""
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def initialize(self) -> None:
        """Create tables/indexes and apply additive column migrations for existing DBs."""
        with self.connection() as conn:
            conn.executescript(SCHEMA_SQL)
            for table in ("movies", "series"):
                existing_cols = {
                    row["name"]
                    for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
                }
                for col_name, col_type in _ENRICHMENT_COLUMNS:
                    if col_name not in existing_cols:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_type}")
            stream_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(streams)").fetchall()
            }
            for col_name, col_type in _STREAM_MIGRATION_COLUMNS:
                if col_name not in stream_cols:
                    conn.execute(f"ALTER TABLE streams ADD COLUMN {col_name} {col_type}")
            ep_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(episodes)").fetchall()
            }
            for col_name, col_type in _EPISODE_MIGRATION_COLUMNS:
                if col_name not in ep_cols:
                    conn.execute(f"ALTER TABLE episodes ADD COLUMN {col_name} {col_type}")

            self._migrate_unique_director_constraint(conn)
            self._migrate_streams_unique_magnet(conn)

    def _migrate_streams_unique_magnet(self, conn: sqlite3.Connection) -> None:
        """Upgrade legacy streams UNIQUE(media_type, media_id, resolution) to allow multiple versions."""
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'streams'"
        ).fetchone()
        ddl = (row["sql"] or "") if row else ""
        if (
            "UNIQUE (media_type, media_id, resolution)" not in ddl
            and "UNIQUE(media_type, media_id, resolution)" not in ddl
        ):
            return

        cols = [
            "id", "media_type", "media_id", "resolution", "codec", "magnet", "source_url",
            "source_name", "source_priority", "seeders", "leechers", "created_at", "updated_at",
        ]
        col_list = ", ".join(cols)
        conn.execute("PRAGMA foreign_keys = OFF;")
        conn.execute(
            """
            CREATE TABLE streams_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                media_type TEXT NOT NULL CHECK (media_type IN ('movie', 'series', 'episode')),
                media_id INTEGER NOT NULL,
                resolution TEXT NOT NULL CHECK (resolution IN ('2160p', '1080p', '720p')),
                codec TEXT NOT NULL CHECK (codec IN ('x265', 'x264')),
                magnet TEXT NOT NULL,
                source_url TEXT NOT NULL,
                source_name TEXT DEFAULT 'tamilmv',
                source_priority INTEGER DEFAULT 1,
                seeders INTEGER DEFAULT 0,
                leechers INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (media_type, media_id, magnet)
            )
            """
        )
        conn.execute(f"INSERT OR IGNORE INTO streams_new ({col_list}) SELECT {col_list} FROM streams")
        conn.execute("DROP TABLE streams")
        conn.execute("ALTER TABLE streams_new RENAME TO streams")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_streams_lookup ON streams (media_type, media_id, resolution)"
        )
        conn.execute("PRAGMA foreign_keys = ON;")

    def _migrate_unique_director_constraint(self, conn: sqlite3.Connection) -> None:
        """Upgrade legacy UNIQUE(title, year) tables to UNIQUE(title, year, director)."""
        for table in ("movies", "series"):
            row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table,),
            ).fetchone()
            ddl = (row["sql"] or "") if row else ""
            if "UNIQUE (title, year)" not in ddl and "UNIQUE(title, year)" not in ddl:
                continue

            cols = [
                "id", "title", "year", "status", "poster_url", "backdrop_url", "genres",
                "director", "streaming_provider", "source_name", "source_priority",
                "tmdb_id", "tmdb_rating", "tmdb_votes", "tvdb_id", "tvdb_score",
                "popularity", "trending_rank", "source_section", "imdb_id", "overview",
                "created_at", "updated_at",
            ]
            col_list = ", ".join(cols)
            conn.execute("PRAGMA foreign_keys = OFF;")
            conn.execute(
                f"""
                CREATE TABLE {table}_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL COLLATE NOCASE,
                    year INTEGER,
                    status TEXT NOT NULL CHECK (status IN ('pre-release', 'released')),
                    poster_url TEXT,
                    backdrop_url TEXT,
                    genres TEXT,
                    director TEXT,
                    streaming_provider TEXT,
                    source_name TEXT DEFAULT 'tamilmv',
                    source_priority INTEGER DEFAULT 1,
                    tmdb_id INTEGER,
                    tmdb_rating REAL,
                    tmdb_votes INTEGER,
                    tvdb_id INTEGER,
                    tvdb_score REAL,
                    popularity REAL,
                    trending_rank INTEGER,
                    source_section TEXT,
                    imdb_id TEXT,
                    overview TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE (title, year, director)
                )
                """
            )
            conn.execute(f"INSERT INTO {table}_new ({col_list}) SELECT {col_list} FROM {table}")
            conn.execute(f"DROP TABLE {table}")
            conn.execute(f"ALTER TABLE {table}_new RENAME TO {table}")
            conn.execute(f"CREATE INDEX IF NOT EXISTS idx_{table}_status_title ON {table} (status, title)")
            conn.execute("PRAGMA foreign_keys = ON;")

    def is_topic_processed(self, topic_id: str) -> bool:
        """Return True if a topic_id has already been processed."""
        with self.connection() as conn:
            row = conn.execute(
                "SELECT 1 FROM processed_topics WHERE topic_id = ? LIMIT 1",
                (topic_id,),
            ).fetchone()
            return row is not None

    def mark_topic_processed(
        self,
        topic_id: str,
        url: str,
        outcome: str,
        title: str | None = None,
        section: str | None = None,
    ) -> None:
        """Record a topic_id as processed so subsequent runs skip it."""
        now = utc_now_iso()
        with self.connection() as conn:
            conn.execute(
                """
                INSERT INTO processed_topics (topic_id, url, title, section, outcome, processed_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(topic_id) DO UPDATE SET
                    url = excluded.url,
                    title = COALESCE(excluded.title, processed_topics.title),
                    section = COALESCE(excluded.section, processed_topics.section),
                    outcome = excluded.outcome,
                    processed_at = excluded.processed_at
                """,
                (topic_id, url, title, section, outcome, now),
            )

    def get_processed_topic_ids(self) -> list[str]:
        """Return all processed topic identifiers ordered by processed timestamp."""
        with self.connection() as conn:
            rows = conn.execute(
                "SELECT topic_id FROM processed_topics ORDER BY processed_at ASC"
            ).fetchall()
            return [str(row["topic_id"]) for row in rows]

    def clear_skipped_pre_topics(self, allowed_sources: tuple[str, ...]) -> int:
        """Delete stale 'skipped_pre_source' markers for sources now allowed to ingest PRE."""
        with self.connection() as conn:
            if not allowed_sources:
                cursor = conn.execute(
                    "DELETE FROM processed_topics WHERE outcome = 'skipped_pre_source'"
                )
                return cursor.rowcount
            removed = 0
            for src in allowed_sources:
                key = src.strip().lower()
                if not key:
                    continue
                if key == "tamilmv":
                    cursor = conn.execute(
                        "DELETE FROM processed_topics WHERE outcome = 'skipped_pre_source' AND (topic_id LIKE 'tamilmv:%' OR instr(topic_id, ':') = 0)"
                    )
                else:
                    cursor = conn.execute(
                        "DELETE FROM processed_topics WHERE outcome = 'skipped_pre_source' AND topic_id LIKE ?",
                        (f"{key}:%",),
                    )
                removed += cursor.rowcount
            return removed
