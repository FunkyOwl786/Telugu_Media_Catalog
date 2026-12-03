"""Unified console catalog report with [OTT]/[PRE] tags and argument-driven views."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from database.db import DatabaseManager
from database.episodes import EpisodeRepository
from database.movies import MovieRepository
from database.series import SeriesRepository
from database.streams import StreamRepository
from models.episode import Episode
from models.movie import MediaStatus, Movie
from models.series import Series
from models.stream import RESOLUTION_DISPLAY_LABELS, RESOLUTION_DISPLAY_ORDER, MediaType, Resolution
from utils.normalize import format_display_title, is_same_work


class CatalogView(StrEnum):
    """Supported catalog query views."""

    ALL = "all"
    RECENT = "recent"
    TOP_RATED = "top-rated"
    TRENDING = "trending"


@dataclass(slots=True)
class ScanReport:
    """Summary counters from a single scraper pass."""

    topics_discovered: int = 0
    topics_processed: int = 0
    topics_skipped: int = 0
    topics_rejected_language: int = 0
    topics_unresolved: int = 0
    movies_updated: list[int] = field(default_factory=list)
    series_updated: list[int] = field(default_factory=list)


def format_status_tag(status: MediaStatus) -> str:
    """Return explicit [FHD] or [PRE] release tag."""
    return "[FHD]" if status == MediaStatus.RELEASED else "[PRE]"


def format_resolution_badges(resolutions: list[Resolution]) -> str:
    """Format resolution list in preferred order (1080p, 4K, 720p)."""
    order = {res: idx for idx, res in enumerate(RESOLUTION_DISPLAY_ORDER)}
    unique_sorted = sorted(set(resolutions), key=lambda r: order.get(r, 999))
    return "".join(f"[{RESOLUTION_DISPLAY_LABELS[r.value]}]" for r in unique_sorted)


def format_episode_ranges(episodes: list[Episode]) -> str:
    """Format sorted episodes into compact season/range notation (e.g. S03E01-E06)."""
    if not episodes:
        return "No episodes"

    by_season: dict[int, list[int]] = {}
    for ep in episodes:
        by_season.setdefault(ep.season, []).append(ep.episode)

    parts: list[str] = []
    for season in sorted(by_season):
        nums = sorted(set(by_season[season]))
        start = nums[0]
        prev = nums[0]
        for num in nums[1:]:
            if num == prev + 1:
                prev = num
            else:
                parts.append(
                    f"S{season:02d}E{start:02d}"
                    if start == prev
                    else f"S{season:02d}E{start:02d}-E{prev:02d}"
                )
                start = num
                prev = num
        parts.append(
            f"S{season:02d}E{start:02d}"
            if start == prev
            else f"S{season:02d}E{start:02d}-E{prev:02d}"
        )

    return ", ".join(parts)


def _filter_superseded_pre(items: list[Movie] | list[Series]) -> list[Any]:
    """Exclude a PRE item only when an FHD/official entry matches title + director/year."""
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


def _format_metadata_badges(item: Movie | Series, view: CatalogView) -> str:
    """Format rating and trending indicators relevant to the selected view."""
    badges: list[str] = []
    if item.tmdb_rating is not None:
        badges.append(f"[TMDB {item.tmdb_rating:.1f}]")
    if item.tvdb_score is not None:
        badges.append(f"[TVDB {item.tvdb_score:.0f}]")
    if view == CatalogView.TRENDING:
        if item.trending_rank is not None:
            badges.append(f"[#{item.trending_rank}]")
        elif item.source_section == "top_releases":
            badges.append("[Top This Week]")
    return "".join(badges)


def _view_heading(view: CatalogView, recent_days: int) -> str:
    """Return human-readable banner title for the requested catalog view."""
    if view == CatalogView.RECENT:
        return f"CATALOG - RECENTLY ADDED (LAST {recent_days} DAYS)"
    if view == CatalogView.TOP_RATED:
        return "CATALOG - TOP RATED (TMDB / TVDB)"
    if view == CatalogView.TRENDING:
        return "CATALOG - TOP TRENDING"
    return "CATALOG"


def render_dashboard(
    db_manager: DatabaseManager,
    view: CatalogView = CatalogView.ALL,
    recent_days: int = 7,
    limit: int = 50,
) -> str:
    """Render a single unified catalog report filtered/sorted by the requested view."""
    movie_repo = MovieRepository(db_manager)
    series_repo = SeriesRepository(db_manager)
    episode_repo = EpisodeRepository(db_manager)
    stream_repo = StreamRepository(db_manager)

    if view == CatalogView.RECENT:
        movies = movie_repo.list_recent(days=recent_days)
        series_list = series_repo.list_recent(days=recent_days)
    elif view == CatalogView.TOP_RATED:
        movies = movie_repo.list_top_rated(limit=limit)
        series_list = series_repo.list_top_rated(limit=limit)
    elif view == CatalogView.TRENDING:
        movies = movie_repo.list_trending(limit=limit)
        series_list = series_repo.list_trending(limit=limit)
    else:
        movies = movie_repo.list_all()
        series_list = series_repo.list_all()

    movies = _filter_superseded_pre(movies)
    series_list = _filter_superseded_pre(series_list)

    divider = "=" * 50
    lines: list[str] = [divider, _view_heading(view, recent_days), divider, ""]

    lines.extend(["MOVIES", ""])
    if movies:
        for movie in movies:
            streams = stream_repo.list_for_media(MediaType.MOVIE, movie.id)
            display_title = format_display_title(movie.title, movie.year, movie.status)
            res_badges = format_resolution_badges([s.resolution for s in streams])
            meta_badges = _format_metadata_badges(movie, view)
            suffix = f" {res_badges}{meta_badges}".rstrip()
            lines.extend([f"[{movie.catalog_id}] {display_title}{suffix}", ""])
    else:
        lines.extend(["(none)", ""])

    lines.extend(["SERIES", ""])
    if series_list:
        for series in series_list:
            episodes = episode_repo.list_by_series(series.id)
            display_title = format_display_title(series.title, series.year, series.status)
            meta_badges = _format_metadata_badges(series, view)
            suffix = f" {meta_badges}" if meta_badges else ""
            lines.append(f"[{series.catalog_id}] {display_title}{suffix}")
            lines.extend([f"  {format_episode_ranges(episodes)}", ""])
    else:
        lines.extend(["(none)", ""])

    return "\n".join(lines).rstrip()
