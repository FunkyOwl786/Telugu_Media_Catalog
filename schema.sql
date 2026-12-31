-- Telugu Media Catalog SQLite Schema
-- Unified catalog supporting recent, top-rated (TMDB/TVDB), trending, and Stremio/Nuvio FastAPI views.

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
