"""Stremio-compatible /stream endpoints with configurable single-best resolution selection."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from api.meta import parse_numeric_id
from database.episodes import EpisodeRepository
from database.movies import MovieRepository
from database.series import SeriesRepository
from database.streams import StreamRepository
from models.stream import RESOLUTION_DISPLAY_LABELS, Codec, MediaType, Stream
from utils.helpers import (
    format_byte_size,
    parse_magnet_infohash,
    parse_magnet_size,
    parse_magnet_trackers,
)
from utils.normalize import format_title_with_year

router = APIRouter(tags=["stream"])

_SOURCE_STAMPS: dict[str, str] = {
    "movierulz": "Hyderabad",
    "tamilmv": "Chennai",
}


def _format_source_stamp(source_name: str | None) -> str:
    """Map internal source identifier to clean display city stamp."""
    key = (source_name or "").strip().lower()
    return _SOURCE_STAMPS.get(key, "")


def _select_addon_streams(
    streams: list[Stream],
    preferred_resolutions: tuple[str, ...],
    max_streams: int,
) -> list[Stream]:
    """Return preferred resolutions ordered 1080p first (by seeders) then 720p (by seeders)."""
    rank = {res: idx for idx, res in enumerate(preferred_resolutions)}
    eligible = [s for s in streams if s.resolution.value in rank]
    eligible.sort(
        key=lambda s: (
            rank[s.resolution.value],
            -s.seeders,
            -(2 if s.codec == Codec.X265 else 1),
            s.source_priority,
            s.id,
        )
    )
    if max_streams > 0:
        return eligible[:max_streams]
    return eligible


def _stream_to_stremio(stream: Stream, display_title: str) -> dict[str, Any]:
    """Convert internal Stream record to clean Option-1 Stremio stream response object."""
    res_label = RESOLUTION_DISPLAY_LABELS.get(stream.resolution.value, stream.resolution.value)
    info_hash = parse_magnet_infohash(stream.magnet)
    size_label = (
        format_byte_size(stream.file_size)
        if getattr(stream, "file_size", 0) > 0
        else parse_magnet_size(stream.magnet)
    )
    res_line = (
        f"📺 {stream.resolution.value} ({stream.codec.value}) - 💾 {size_label}"
        if size_label
        else f"📺 {stream.resolution.value} ({stream.codec.value})"
    )
    title_lines = [
        f"🍿 {display_title}",
        "🌐 Telugu",
        res_line,
    ]
    stamp = _format_source_stamp(stream.source_name)
    footer_parts: list[str] = []
    if stamp:
        footer_parts.append(stamp)
    if stream.seeders > 0:
        footer_parts.append(f"👤 {stream.seeders}")
    if footer_parts:
        title_lines.append(" ".join(footer_parts))

    behavior_hints: dict[str, Any] = {
        "bingeGroup": f"telugu-{stream.resolution.value}-{stream.codec.value}"
    }
    if getattr(stream, "file_name", None):
        behavior_hints["filename"] = stream.file_name

    payload: dict[str, Any] = {
        "name": f"TeluguCatalog\n{res_label}",
        "title": "\n".join(title_lines),
        "behaviorHints": behavior_hints,
    }
    if info_hash:
        payload["infoHash"] = info_hash
        if getattr(stream, "file_idx", None) is not None:
            payload["fileIdx"] = stream.file_idx
        sources = parse_magnet_trackers(stream.magnet)
        sources.append(f"dht:{info_hash}")
        payload["sources"] = sources
    else:
        payload["externalUrl"] = stream.magnet
    return payload


def build_stream_payload(
    db_manager: Any,
    settings: Any,
    media_type: str,
    item_id: str,
) -> dict[str, Any]:
    """Build /stream/{type}/{id}.json payload for live API or static export."""
    preferred = getattr(settings, "addon_preferred_resolutions", ("1080p", "720p"))
    max_streams = getattr(settings, "addon_max_streams", 0)
    stream_repo = StreamRepository(db_manager)

    if media_type == "movie":
        movie_id = parse_numeric_id(item_id)
        movie = MovieRepository(db_manager).get_by_id(movie_id)
        if movie is None:
            raise HTTPException(status_code=404, detail=f"Movie not found: {item_id}")
        raw_streams = stream_repo.list_for_media(MediaType.MOVIE, movie.id)
        chosen = _select_addon_streams(raw_streams, preferred, max_streams)
        display_title = format_title_with_year(movie.title, movie.year)
        return {"streams": [_stream_to_stremio(s, display_title) for s in chosen]}

    if media_type == "series":
        parts = item_id.split(":")
        series_id = parse_numeric_id(parts[0])
        series = SeriesRepository(db_manager).get_by_id(series_id)
        if series is None:
            raise HTTPException(status_code=404, detail=f"Series not found: {item_id}")

        if len(parts) == 3:
            try:
                season = int(parts[1])
                episode_num = int(parts[2])
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"Invalid episode key: {item_id}") from exc

            episode = EpisodeRepository(db_manager).get_by_series_season_episode(
                series.id, season, episode_num
            )
            if episode is None:
                return {"streams": []}
            raw_streams = stream_repo.list_for_media(MediaType.EPISODE, episode.id)
            chosen = _select_addon_streams(raw_streams, preferred, max_streams)
            display_title = format_title_with_year(
                f"{series.title} S{season:02d}E{episode_num:02d}", series.year
            )
            return {"streams": [_stream_to_stremio(s, display_title) for s in chosen]}

        raw_streams = stream_repo.list_for_media(MediaType.SERIES, series.id)
        chosen = _select_addon_streams(raw_streams, preferred, max_streams)
        display_title = format_title_with_year(series.title, series.year)
        return {"streams": [_stream_to_stremio(s, display_title) for s in chosen]}

    raise HTTPException(status_code=404, detail=f"Unsupported media type: {media_type}")


@router.get("/stream/{media_type}/{item_id}.json")
def get_streams(media_type: str, item_id: str, request: Request) -> dict[str, Any]:
    """Return prioritized stream(s) — default single best (1080p if present, else 720p)."""
    return build_stream_payload(
        request.app.state.db_manager,
        request.app.state.settings,
        media_type,
        item_id,
    )
