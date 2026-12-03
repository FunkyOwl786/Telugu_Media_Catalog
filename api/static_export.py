"""Static Stremio/Nuvio addon exporter for GitHub Pages and static CDN hosting."""

from __future__ import annotations

import html
import json
import os
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from api.app import build_manifest_payload
from api.catalog import _is_trending_catalog, _load_filtered_catalog_items, build_catalog_payload
from api.meta import build_meta_payload
from api.stream import build_stream_payload
from config import Settings
from database.db import DatabaseManager
from database.episodes import EpisodeRepository
from database.movies import MovieRepository
from database.series import SeriesRepository
from database.streams import StreamRepository
from metadata.poster_overlay import render_poster_with_overlay
from utils.logger import get_logger

logger = get_logger("api.static_export")


@dataclass(slots=True)
class StaticExportStats:
    """Summary counters produced by a static addon export run."""

    movies: int = 0
    series: int = 0
    catalog_pages: int = 0
    meta_files: int = 0
    stream_files: int = 0
    posters: int = 0
    skipped_episode_streams: int = 0


def _write_json(path: Path, payload: Any) -> None:
    """Write deterministic minified UTF-8 JSON to disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def _build_index_html(manifest: dict[str, object], base_url: str, stats: StaticExportStats) -> str:
    """Render a minimal static status landing page with Stremio install link."""
    clean_base = base_url.rstrip("/")
    manifest_url = f"{clean_base}/manifest.json" if clean_base else "manifest.json"
    stremio_url = (
        manifest_url.replace("https://", "stremio://").replace("http://", "stremio://")
        if manifest_url.startswith(("https://", "http://"))
        else manifest_url
    )
    updated_at = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    title = html.escape(str(manifest.get("name", "Telugu Media Catalog")))
    safe_manifest = html.escape(manifest_url)
    safe_stremio = html.escape(stremio_url)
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title}</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; background: #0b1020; color: #e2e8f0; margin: 0; padding: 32px 16px; }}
    .card {{ max-width: 680px; margin: 0 auto; background: #141c33; border: 1px solid #26314f; border-radius: 14px; padding: 28px; }}
    h1 {{ margin-top: 0; font-size: 1.6rem; color: #fff; }}
    code {{ display: block; background: #090e1a; padding: 12px 14px; border-radius: 8px; word-break: break-all; margin: 12px 0; color: #93c5fd; }}
    a.btn {{ display: inline-block; background: #2563eb; color: #fff; text-decoration: none; font-weight: 600; padding: 10px 18px; border-radius: 8px; margin-right: 10px; margin-top: 6px; }}
    a.sec {{ background: #1e293b; border: 1px solid #334155; }}
    .meta {{ color: #94a3b8; font-size: 0.9rem; margin-top: 18px; }}
  </style>
</head>
<body>
  <div class="card">
    <h1>{title}</h1>
    <p>Static Stremio / Nuvio addon manifest published automatically via GitHub Actions &amp; GitHub Pages.</p>
    <code>{safe_manifest}</code>
    <a class="btn" href="{safe_stremio}">Install in Stremio</a>
    <a class="btn sec" href="manifest.json">View manifest.json</a>
    <p class="meta">
      Last built: {updated_at} &bull; Movies: {stats.movies} &bull; Series: {stats.series} &bull; Posters: {stats.posters} &bull; Streams: {stats.stream_files}
    </p>
  </div>
</body>
</html>
"""


def export_static_site(
    db_manager: DatabaseManager,
    settings: Settings,
    output_dir: Path,
    public_base_url: str = "",
    *,
    workers: int = 8,
) -> StaticExportStats:
    """Export /manifest.json, /catalog, /meta, /stream, and /poster tiles to output_dir."""
    settings.ensure_directories()
    clean_base = public_base_url.strip().rstrip("/")
    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / ".nojekyll").write_text("", encoding="utf-8")

    stats = StaticExportStats()
    manifest = build_manifest_payload()
    _write_json(output_dir / "manifest.json", manifest)

    movie_repo = MovieRepository(db_manager)
    series_repo = SeriesRepository(db_manager)
    episode_repo = EpisodeRepository(db_manager)
    stream_repo = StreamRepository(db_manager)

    movies = movie_repo.list_all()
    series_list = series_repo.list_all()
    stats.movies = len(movies)
    stats.series = len(series_list)

    page_size = max(1, int(getattr(settings, "catalog_page_size", 100)))
    poster_overlay = bool(getattr(settings, "poster_overlay", True))
    poster_tasks: dict[Path, tuple[Any, str, int | None]] = {}

    # 1) Export all manifest catalogs (+ skip=N pagination) and collect poster targets.
    catalog_specs = manifest.get("catalogs") or []
    for spec in catalog_specs:
        media_type = str(spec["type"])  # type: ignore[index]
        catalog_id = str(spec["id"])  # type: ignore[index]
        repo = movie_repo if media_type == "movie" else series_repo
        filtered = _load_filtered_catalog_items(repo, catalog_id)
        is_trending = _is_trending_catalog(catalog_id)

        total = len(filtered)
        skips = list(range(0, total, page_size)) or [0]
        for skip in skips:
            payload = build_catalog_payload(
                db_manager,
                settings,
                media_type,
                catalog_id,
                skip=skip,
                base_url=clean_base,
                static_poster_paths=True,
                filtered_items=filtered,
            )
            if skip == 0:
                out_path = output_dir / "catalog" / media_type / f"{catalog_id}.json"
            else:
                out_path = output_dir / "catalog" / media_type / catalog_id / f"skip={skip}.json"
            _write_json(out_path, payload)
            stats.catalog_pages += 1

            if poster_overlay:
                page_items = filtered[skip : skip + page_size]
                for idx, item in enumerate(page_items):
                    rank = (skip + idx + 1) if is_trending else None
                    rank_suffix = f"_r{rank}" if rank is not None else ""
                    poster_rel = (
                        output_dir / "poster" / media_type / f"{item.catalog_id}{rank_suffix}.jpg"
                    )
                    poster_tasks.setdefault(poster_rel, (item, media_type, rank))

    # 2) Export /meta and /stream files for every movie, series, and episode.
    for movie in movies:
        meta_payload = build_meta_payload(db_manager, settings, "movie", movie.catalog_id)
        _write_json(output_dir / "meta" / "movie" / f"{movie.catalog_id}.json", meta_payload)
        stats.meta_files += 1

        stream_payload = build_stream_payload(db_manager, settings, "movie", movie.catalog_id)
        _write_json(output_dir / "stream" / "movie" / f"{movie.catalog_id}.json", stream_payload)
        stats.stream_files += 1

    windows_colon_warned = False
    for series in series_list:
        meta_payload = build_meta_payload(db_manager, settings, "series", series.catalog_id)
        _write_json(output_dir / "meta" / "series" / f"{series.catalog_id}.json", meta_payload)
        stats.meta_files += 1

        series_stream = build_stream_payload(db_manager, settings, "series", series.catalog_id)
        _write_json(output_dir / "stream" / "series" / f"{series.catalog_id}.json", series_stream)
        stats.stream_files += 1

        for ep in episode_repo.list_by_series(series.id):
            ep_key = f"{series.catalog_id}:{ep.season}:{ep.episode}"
            ep_stream = build_stream_payload(db_manager, settings, "series", ep_key)
            ep_path = output_dir / "stream" / "series" / f"{ep_key}.json"
            if os.name == "nt":
                # Windows NTFS reserves ':' for alternate data streams; Linux Pages runners write it cleanly.
                stats.skipped_episode_streams += 1
                if not windows_colon_warned:
                    logger.info(
                        "Skipping colon-delimited episode stream files on Windows NTFS (Linux CI exports them cleanly)."
                    )
                    windows_colon_warned = True
                continue
            _write_json(ep_path, ep_stream)
            stats.stream_files += 1

    # 3) Render & copy overlay posters referenced in the catalog.
    if poster_tasks:
        quality_cache: dict[tuple[str, int], str] = {}
        resolved_tasks: list[tuple[Path, Any, str, int | None, str]] = []
        for dest_path, (item, mtype, rank) in poster_tasks.items():
            qkey = (mtype, item.id)
            if qkey not in quality_cache:
                quality_cache[qkey] = stream_repo.get_quality_label(mtype, item.id)
            resolved_tasks.append((dest_path, item, mtype, rank, quality_cache[qkey]))

        def _render_one(entry: tuple[Path, Any, str, int | None, str]) -> Path:
            dest_path, item, _mtype, rank, qlabel = entry
            jpeg_bytes = render_poster_with_overlay(
                catalog_id=item.catalog_id,
                title=item.title,
                year=item.year,
                status=item.status,
                quality_label=qlabel,
                tmdb_rating=item.tmdb_rating,
                genres=item.genres,
                streaming_provider=item.streaming_provider,
                poster_url=item.poster_url,
                backdrop_url=item.backdrop_url,
                shape="poster",
                rank=rank,
                cache_dir=settings.poster_cache_dir,
                logos_dir=settings.logos_dir,
                timeout=settings.request_timeout,
            )
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            dest_path.write_bytes(jpeg_bytes)
            return dest_path

        max_workers = max(1, workers)
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [pool.submit(_render_one, task) for task in resolved_tasks]
            for fut in as_completed(futures):
                fut.result()
                stats.posters += 1

    (output_dir / "index.html").write_text(
        _build_index_html(manifest, clean_base, stats), encoding="utf-8"
    )
    logger.info(
        "Static export complete | dir=%s movies=%d series=%d pages=%d meta=%d streams=%d posters=%d",
        output_dir,
        stats.movies,
        stats.series,
        stats.catalog_pages,
        stats.meta_files,
        stats.stream_files,
        stats.posters,
    )
    return stats
