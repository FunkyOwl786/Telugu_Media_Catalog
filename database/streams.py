"""Stream repository for storing one selected magnet per resolution."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from models.stream import (
    RESOLUTION_DISPLAY_ORDER,
    Codec,
    MediaType,
    Resolution,
    Stream,
    StreamCreate,
)
from utils.helpers import parse_magnet_infohash, utc_now_iso


def _row_to_stream(row: sqlite3.Row) -> Stream:
    """Convert a SQLite row into a validated Stream model."""
    return Stream(
        id=row["id"],
        media_type=MediaType(row["media_type"]),
        media_id=row["media_id"],
        resolution=Resolution(row["resolution"]),
        codec=Codec(row["codec"]),
        magnet=row["magnet"],
        source_url=row["source_url"],
        source_name=row["source_name"] or "tamilmv",
        source_priority=row["source_priority"] if row["source_priority"] is not None else 1,
        seeders=row["seeders"] if row["seeders"] is not None else 0,
        leechers=row["leechers"] if row["leechers"] is not None else 0,
        file_idx=row["file_idx"] if "file_idx" in row.keys() else None,
        file_name=row["file_name"] if "file_name" in row.keys() else None,
        file_size=(
            row["file_size"]
            if ("file_size" in row.keys() and row["file_size"] is not None)
            else 0
        ),
        created_at=datetime.fromisoformat(row["created_at"]),
        updated_at=datetime.fromisoformat(row["updated_at"]),
    )


def _codec_rank(codec: Codec) -> int:
    return 2 if codec == Codec.X265 else 1


def _should_replace_stream(
    existing_codec: Codec,
    existing_seeders: int,
    existing_priority: int,
    incoming: StreamCreate,
    priority_mode: str,
) -> bool:
    """Compare existing vs incoming stream using configured priority mode."""
    if priority_mode == "source":
        new_key = (-incoming.source_priority, incoming.seeders, _codec_rank(incoming.codec))
        old_key = (-existing_priority, existing_seeders, _codec_rank(existing_codec))
    elif priority_mode == "codec":
        new_key = (_codec_rank(incoming.codec), incoming.seeders, -incoming.source_priority)
        old_key = (_codec_rank(existing_codec), existing_seeders, -existing_priority)
    else:  # "health" (default)
        new_key = (incoming.seeders, _codec_rank(incoming.codec), -incoming.source_priority)
        old_key = (existing_seeders, _codec_rank(existing_codec), -existing_priority)
    return new_key >= old_key


class StreamRepository:
    """Persists selected magnet streams per (media_type, media_id, resolution)."""

    def __init__(self, db_manager) -> None:
        self.db = db_manager

    def list_for_media(self, media_type: MediaType, media_id: int) -> list[Stream]:
        """Return streams for a media target sorted in preferred display order (1080p, 2160p, 720p)."""
        order_index = {res.value: idx for idx, res in enumerate(RESOLUTION_DISPLAY_ORDER)}
        with self.db.connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM streams
                WHERE media_type = ? AND media_id = ?
                """,
                (media_type.value, media_id),
            ).fetchall()
        streams = [_row_to_stream(row) for row in rows]
        streams.sort(
            key=lambda s: (
                order_index.get(s.resolution.value, 999),
                -s.seeders,
                -_codec_rank(s.codec),
                s.source_priority,
                s.id,
            )
        )
        return streams

    def delete_for_media(self, media_type: MediaType, media_id: int) -> int:
        """Delete all stored streams for a media record (used when OTT replaces PRE)."""
        with self.db.connection() as conn:
            cursor = conn.execute(
                "DELETE FROM streams WHERE media_type = ? AND media_id = ?",
                (media_type.value, media_id),
            )
            return cursor.rowcount

    def get_quality_label(self, media_type: str, media_id: int) -> str:
        """Return 'FHD' if a 1080p stream exists for this movie/series, else 'HD'."""
        with self.db.connection() as conn:
            if media_type == "movie":
                row = conn.execute(
                    """
                    SELECT 1 FROM streams
                    WHERE media_type = 'movie' AND media_id = ? AND resolution = '1080p'
                    LIMIT 1
                    """,
                    (media_id,),
                ).fetchone()
                return "FHD" if row is not None else "HD"

            if media_type == "series":
                row = conn.execute(
                    """
                    SELECT 1 FROM streams s
                    JOIN episodes e ON s.media_type = 'episode' AND s.media_id = e.id
                    WHERE e.series_id = ? AND s.resolution = '1080p'
                    LIMIT 1
                    """,
                    (media_id,),
                ).fetchone()
                if row is not None:
                    return "FHD"
                direct = conn.execute(
                    """
                    SELECT 1 FROM streams
                    WHERE media_type = 'series' AND media_id = ? AND resolution = '1080p'
                    LIMIT 1
                    """,
                    (media_id,),
                ).fetchone()
                return "FHD" if direct is not None else "HD"

        return "FHD"

    def upsert(
        self,
        payload: StreamCreate,
        priority_mode: str = "health",
        *,
        keep_all_versions: bool = False,
    ) -> Stream:
        """Insert or update stream(s).

        When keep_all_versions is True, stores every distinct torrent (by infohash/magnet)
        per resolution; when False, keeps one winning stream per resolution bucket.
        """
        now = utc_now_iso()
        with self.db.connection() as conn:
            if keep_all_versions:
                incoming_hash = parse_magnet_infohash(payload.magnet)
                candidates = conn.execute(
                    """
                    SELECT * FROM streams
                    WHERE media_type = ? AND media_id = ?
                    """,
                    (payload.media_type.value, payload.media_id),
                ).fetchall()
                existing = None
                for row in candidates:
                    if row["magnet"] == payload.magnet:
                        existing = row
                        break
                    if incoming_hash and parse_magnet_infohash(row["magnet"]) == incoming_hash:
                        existing = row
                        break
            else:
                existing = conn.execute(
                    """
                    SELECT * FROM streams
                    WHERE media_type = ? AND media_id = ? AND resolution = ?
                    """,
                    (payload.media_type.value, payload.media_id, payload.resolution.value),
                ).fetchone()

            if existing is not None:
                if not keep_all_versions:
                    existing_codec = Codec(existing["codec"])
                    existing_seeders = existing["seeders"] if existing["seeders"] is not None else 0
                    existing_priority = (
                        existing["source_priority"] if existing["source_priority"] is not None else 1
                    )
                    if not _should_replace_stream(
                        existing_codec,
                        existing_seeders,
                        existing_priority,
                        payload,
                        priority_mode=priority_mode,
                    ):
                        return _row_to_stream(existing)

                conn.execute(
                    """
                    UPDATE streams
                    SET codec = ?,
                        magnet = ?,
                        source_url = ?,
                        source_name = ?,
                        source_priority = ?,
                        seeders = ?,
                        leechers = ?,
                        file_idx = COALESCE(?, file_idx),
                        file_name = COALESCE(?, file_name),
                        file_size = CASE WHEN ? > 0 THEN ? ELSE file_size END,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        payload.codec.value,
                        payload.magnet,
                        payload.source_url,
                        payload.source_name,
                        payload.source_priority,
                        payload.seeders,
                        payload.leechers,
                        payload.file_idx,
                        payload.file_name,
                        payload.file_size,
                        payload.file_size,
                        now,
                        existing["id"],
                    ),
                )
                updated = conn.execute(
                    "SELECT * FROM streams WHERE id = ?", (existing["id"],)
                ).fetchone()
                assert updated is not None
                return _row_to_stream(updated)

            cursor = conn.execute(
                """
                INSERT INTO streams (
                    media_type, media_id, resolution, codec, magnet, source_url,
                    source_name, source_priority, seeders, leechers,
                    file_idx, file_name, file_size, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    payload.media_type.value,
                    payload.media_id,
                    payload.resolution.value,
                    payload.codec.value,
                    payload.magnet,
                    payload.source_url,
                    payload.source_name,
                    payload.source_priority,
                    payload.seeders,
                    payload.leechers,
                    payload.file_idx,
                    payload.file_name,
                    payload.file_size,
                    now,
                    now,
                ),
            )
            new_row = conn.execute(
                "SELECT * FROM streams WHERE id = ?", (int(cursor.lastrowid),)
            ).fetchone()
            assert new_row is not None
            return _row_to_stream(new_row)

    def update_file_mapping(
        self,
        stream_id: int,
        *,
        file_idx: int | None,
        file_name: str | None,
        file_size: int = 0,
    ) -> None:
        """Persist resolved torrent file index, filename, and byte size on a stored stream."""
        now = utc_now_iso()
        with self.db.connection() as conn:
            conn.execute(
                """
                UPDATE streams
                SET file_idx = ?,
                    file_name = ?,
                    file_size = CASE WHEN ? > 0 THEN ? ELSE file_size END,
                    updated_at = ?
                WHERE id = ?
                """,
                (file_idx, file_name, file_size, file_size, now, stream_id),
            )
