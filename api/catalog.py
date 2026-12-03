"""Stremio-compatible /catalog endpoints using vertical posters and director-aware PRE filtering."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from database.movies import MovieRepository
from database.series import SeriesRepository
from database.streams import StreamRepository
from metadata.logos import get_logos_fingerprint
from metadata.poster_overlay import OVERLAY_VERSION
from models.movie import MediaStatus, Movie
from models.series import Series
from utils.normalize import format_display_title, is_same_work

router = APIRouter(tags=["catalog"])


def _is_trending_catalog(catalog_id: str) -> bool:
    return "trending" in catalog_id.lower()


def _filter_suppressed_pre(items: list[Any]) -> list[Any]:
    """Suppress PRE entries when a matching RELEASED work (by title/year/director) exists."""
    released_items = [item for item in items if item.status == MediaStatus.RELEASED]
    return [
        item
        for item in items
        if item.status == MediaStatus.RELEASED
        or not any(
            is_same_work(
                item.title, item.year, item.director, rel.title, rel.year, rel.director
            )
            for rel in released_items
        )
    ]


def _load_filtered_catalog_items(
    repo: MovieRepository | SeriesRepository,
    catalog_id: str,
) -> list[Any]:
    """Load and deduplicate all items belonging to a catalog id."""
    cid = catalog_id.lower()
    if cid in {"telugu_recent", "telugu_movies_recent", "telugu_series_recent"}:
        items = repo.list_catalog_recent()
    elif cid in {"telugu_trending", "telugu_movies_trending", "telugu_series_trending"}:
        items = repo.list_trending(limit=500)
    elif cid in {"telugu_movies_top_rated", "telugu_series_top_rated"}:
        items = repo.list_top_rated(limit=500)
    elif cid in {"telugu_movies", "telugu_series", "all"}:
        items = repo.list_all()
    else:
        raise HTTPException(status_code=404, detail=f"Unknown catalog id: {catalog_id}")
    return _filter_suppressed_pre(items)


def _select_items(
    repo: MovieRepository | SeriesRepository,
    catalog_id: str,
    skip: int,
    page_size: int,
) -> list[Any]:
    """Select items from the unified catalog with pagination and director-aware PRE suppression."""
    filtered = _load_filtered_catalog_items(repo, catalog_id)
    start = max(0, skip)
    return filtered[start : start + page_size]


def _poster_version_token(
    logos_fingerprint: str,
    item: Movie | Series,
    quality_label: str,
) -> str:
    """Compute a short cache-busting token for /poster URLs when badges or metadata change."""
    payload = "|".join(
        [
            OVERLAY_VERSION,
            logos_fingerprint,
            item.status.value,
            quality_label,
            item.streaming_provider or "",
            f"{item.tmdb_rating:.1f}" if item.tmdb_rating is not None else "",
            str(item.year or ""),
            item.genres or "",
        ]
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:8]


def _to_meta_summary(
    item: Movie | Series,
    media_type: str,
    *,
    rank: int | None,
    poster_overlay: bool,
    base_url: str,
    has_1080p: bool,
    poster_version: str = "",
    static_poster_paths: bool = False,
) -> dict[str, Any]:
    """Serialize a Movie or Series into a vertical-poster Stremio grid meta entry."""
    if poster_overlay:
        display_name = item.title
        if static_poster_paths:
            rank_suffix = f"_r{rank}" if rank is not None else ""
            ver_qs = f"?v={poster_version}" if poster_version else ""
            poster_path = f"/poster/{media_type}/{item.catalog_id}{rank_suffix}.jpg{ver_qs}"
            poster: str | None = f"{base_url}{poster_path}" if base_url else poster_path
        else:
            rank_qs = f"&rank={rank}" if rank is not None else ""
            ver_qs = f"&v={poster_version}" if poster_version else ""
            poster = f"{base_url}/poster/{media_type}/{item.catalog_id}.jpg?shape=poster{rank_qs}{ver_qs}"
    else:
        display_name = format_display_title(
            item.title,
            item.year,
            item.status,
            include_status=True,
        )
        if not has_1080p and item.status == MediaStatus.RELEASED:
            display_name = display_name.rsplit(" ", 1)[0] + " HD"
        poster = item.poster_url or item.backdrop_url

    meta: dict[str, Any] = {
        "id": item.catalog_id,
        "type": media_type,
        "name": display_name,
        "posterShape": "poster",
        "releaseInfo": str(item.year) if item.year else None,
        "poster": poster,
        "description": item.overview or display_name,
    }
    if item.genres:
        meta["genres"] = [g.strip() for g in item.genres.split(",") if g.strip()]
    if item.tmdb_rating is not None and item.tmdb_rating > 0:
        meta["imdbRating"] = f"{item.tmdb_rating:.1f}"
    return meta


def build_catalog_payload(
    db_manager: Any,
    settings: Any,
    media_type: str,
    catalog_id: str,
    *,
    skip: int = 0,
    base_url: str = "",
    static_poster_paths: bool = False,
    filtered_items: list[Any] | None = None,
) -> dict[str, Any]:
    """Build a Stremio catalog response dict for either live API or static Pages export."""
    page_size = getattr(settings, "catalog_page_size", 100)
    poster_overlay = getattr(settings, "poster_overlay", True)
    logos_dir = Path(getattr(settings, "logos_dir", Path("assets/logos")))
    logos_fp = get_logos_fingerprint(logos_dir) if poster_overlay else ""
    clean_base_url = base_url.rstrip("/")
    is_trending = _is_trending_catalog(catalog_id)
    stream_repo = StreamRepository(db_manager)

    if filtered_items is None:
        if media_type == "movie":
            filtered_items = _load_filtered_catalog_items(MovieRepository(db_manager), catalog_id)
        elif media_type == "series":
            filtered_items = _load_filtered_catalog_items(SeriesRepository(db_manager), catalog_id)
        else:
            raise HTTPException(status_code=404, detail=f"Unsupported catalog type: {media_type}")

    start = max(0, skip)
    items = filtered_items[start : start + page_size]

    metas = []
    for idx, item in enumerate(items):
        rank = (start + idx + 1) if is_trending else None
        needs_quality = (not poster_overlay) or (
            item.status == MediaStatus.RELEASED and not item.streaming_provider
        )
        quality_label = (
            stream_repo.get_quality_label(media_type, item.id) if needs_quality else "FHD"
        )
        has_1080p = True if poster_overlay else (quality_label == "FHD")
        poster_version = (
            _poster_version_token(logos_fp, item, quality_label) if poster_overlay else ""
        )
        metas.append(
            _to_meta_summary(
                item,
                media_type,
                rank=rank,
                poster_overlay=poster_overlay,
                base_url=clean_base_url,
                has_1080p=has_1080p,
                poster_version=poster_version,
                static_poster_paths=static_poster_paths,
            )
        )
    return {"metas": metas}


def _build_catalog_response(
    media_type: str,
    catalog_id: str,
    skip: int,
    request: Request,
) -> dict[str, Any]:
    """Shared handler for paginated and unpaginated Stremio catalog routes."""
    return build_catalog_payload(
        request.app.state.db_manager,
        request.app.state.settings,
        media_type,
        catalog_id,
        skip=skip,
        base_url=str(request.base_url),
        static_poster_paths=False,
    )


@router.get("/catalog/{media_type}/{catalog_id}.json")
def get_catalog(
    media_type: str,
    catalog_id: str,
    request: Request,
    skip: int = 0,
) -> dict[str, Any]:
    """Return catalog metas for movies or series (supports optional ?skip= query param)."""
    return _build_catalog_response(media_type, catalog_id, skip=skip, request=request)


@router.get("/catalog/{media_type}/{catalog_id}/skip={skip}.json")
def get_catalog_paginated(
    media_type: str,
    catalog_id: str,
    skip: int,
    request: Request,
) -> dict[str, Any]:
    """Return paginated catalog metas using Stremio's /skip={N}.json path convention."""
    return _build_catalog_response(media_type, catalog_id, skip=skip, request=request)
