"""Dynamic tile endpoint serving landscape/poster JPEG overlays for Stremio/Nuvio."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response

from api.meta import parse_numeric_id
from database.movies import MovieRepository
from database.series import SeriesRepository
from database.streams import StreamRepository
from metadata.poster_overlay import render_poster_with_overlay

router = APIRouter(tags=["poster"])


@router.get("/poster/{media_type}/{item_id}.jpg")
def get_poster_overlay(
    media_type: str,
    item_id: str,
    request: Request,
    shape: Literal["poster", "landscape"] = Query(default="poster"),
    rank: int | None = Query(default=None, ge=1, le=500),
    v: str | None = Query(default=None),
) -> Response:
    """Render and serve a cached JPEG tile with genre, year, rating, rank, and provider/FHD/HD/PRE."""
    db_manager = request.app.state.db_manager
    settings = request.app.state.settings
    numeric_id = parse_numeric_id(item_id)

    if media_type == "movie":
        item = MovieRepository(db_manager).get_by_id(numeric_id)
    elif media_type == "series":
        item = SeriesRepository(db_manager).get_by_id(numeric_id)
    else:
        raise HTTPException(status_code=404, detail=f"Unsupported media type: {media_type}")

    if item is None:
        raise HTTPException(status_code=404, detail=f"Media not found: {item_id}")

    quality_label = StreamRepository(db_manager).get_quality_label(media_type, item.id)
    jpeg_bytes = render_poster_with_overlay(
        catalog_id=item.catalog_id,
        title=item.title,
        year=item.year,
        status=item.status,
        quality_label=quality_label,
        tmdb_rating=item.tmdb_rating,
        genres=item.genres,
        streaming_provider=item.streaming_provider,
        poster_url=item.poster_url,
        backdrop_url=item.backdrop_url,
        shape=shape,
        rank=rank,
        cache_dir=settings.poster_cache_dir,
        logos_dir=settings.logos_dir,
        timeout=settings.request_timeout,
    )
    return Response(
        content=jpeg_bytes,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=3600"},
    )
