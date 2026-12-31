"""Stremio-compatible /meta endpoints."""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from database.episodes import EpisodeRepository
from database.movies import MovieRepository
from database.series import SeriesRepository
from database.streams import StreamRepository
from models.movie import MediaStatus
from utils.normalize import format_display_title, format_release_tag

router = APIRouter(tags=["meta"])

_CATALOG_ID_RE = re.compile(r"^(?:MOV|SER)?(\d+)$", re.IGNORECASE)


def parse_numeric_id(raw_id: str) -> int:
    """Parse catalog IDs such as MOV0124, SER0021, or plain integer strings."""
    match = _CATALOG_ID_RE.match(raw_id.strip())
    if not match:
        raise HTTPException(status_code=400, detail=f"Invalid media identifier: {raw_id}")
    return int(match.group(1))


def _format_meta_description(item: Any, quality_label: str, display_name: str) -> str:
    """Build detail description with quality/provider and rating summary line."""
    tag = format_release_tag(item.status, has_1080p=(quality_label == "FHD"))
    stats: list[str] = [tag]
    if item.status == MediaStatus.RELEASED and item.streaming_provider:
        stats.append(item.streaming_provider)
    if item.tmdb_rating is not None and item.tmdb_rating > 0:
        votes_part = f" ({item.tmdb_votes} votes)" if item.tmdb_votes else ""
        stats.append(f"★ {item.tmdb_rating:.1f}/10{votes_part}")
    if item.tvdb_score is not None and item.tvdb_score > 0:
        stats.append(f"TVDB {item.tvdb_score:.0f}")
    header = " • ".join(stats)
    body = item.overview or display_name
    return f"{header}\n\n{body}" if header else body


def build_meta_payload(
    db_manager: Any,
    settings: Any,
    media_type: str,
    item_id: str,
) -> dict[str, Any]:
    """Build detailed /meta/{type}/{id}.json payload for live API or static export."""
    poster_overlay = getattr(settings, "poster_overlay", True)
    numeric_id = parse_numeric_id(item_id)
    stream_repo = StreamRepository(db_manager)

    if media_type == "movie":
        movie = MovieRepository(db_manager).get_by_id(numeric_id)
        if movie is None:
            raise HTTPException(status_code=404, detail=f"Movie not found: {item_id}")
        quality_label = stream_repo.get_quality_label("movie", movie.id)
        display_name = (
            movie.title
            if poster_overlay
            else format_display_title(movie.title, movie.year, movie.status, include_status=True)
        )
        meta: dict[str, Any] = {
            "id": movie.catalog_id,
            "type": "movie",
            "name": display_name,
            "releaseInfo": str(movie.year) if movie.year else None,
            "poster": movie.poster_url,
            "background": movie.backdrop_url or movie.poster_url,
            "description": _format_meta_description(movie, quality_label, display_name),
        }
        if movie.genres:
            meta["genres"] = [g.strip() for g in movie.genres.split(",") if g.strip()]
        if movie.tmdb_rating is not None and movie.tmdb_rating > 0:
            meta["imdbRating"] = f"{movie.tmdb_rating:.1f}"
        return {"meta": meta}

    if media_type == "series":
        series = SeriesRepository(db_manager).get_by_id(numeric_id)
        if series is None:
            raise HTTPException(status_code=404, detail=f"Series not found: {item_id}")
        quality_label = stream_repo.get_quality_label("series", series.id)
        display_name = (
            series.title
            if poster_overlay
            else format_display_title(series.title, series.year, series.status, include_status=True)
        )
        episodes = EpisodeRepository(db_manager).list_by_series(series.id)
        videos = []
        for ep in episodes:
            video: dict[str, Any] = {
                "id": f"{series.catalog_id}:{ep.season}:{ep.episode}",
                "title": ep.title,
                "season": ep.season,
                "episode": ep.episode,
                "released": f"{ep.air_date}T00:00:00Z" if ep.air_date else ep.created_at.isoformat(),
            }
            if ep.thumbnail_url:
                video["thumbnail"] = ep.thumbnail_url
            if ep.overview:
                video["overview"] = ep.overview
            videos.append(video)
        meta = {
            "id": series.catalog_id,
            "type": "series",
            "name": display_name,
            "releaseInfo": str(series.year) if series.year else None,
            "poster": series.poster_url,
            "background": series.backdrop_url or series.poster_url,
            "description": _format_meta_description(series, quality_label, display_name),
            "videos": videos,
        }
        if series.genres:
            meta["genres"] = [g.strip() for g in series.genres.split(",") if g.strip()]
        if series.tmdb_rating is not None and series.tmdb_rating > 0:
            meta["imdbRating"] = f"{series.tmdb_rating:.1f}"
        return {"meta": meta}

    raise HTTPException(status_code=404, detail=f"Unsupported media type: {media_type}")


@router.get("/meta/{media_type}/{item_id}.json")
def get_meta(media_type: str, item_id: str, request: Request) -> dict[str, Any]:
    """Return detailed metadata (including episodes for series and backdrop background)."""
    return build_meta_payload(
        request.app.state.db_manager,
        request.app.state.settings,
        media_type,
        item_id,
    )
