"""Application entry point for Telugu Media Catalog."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import signal
import sys
import time
from pathlib import Path
from typing import Any

import uvicorn

from api.static_export import export_static_site

from config import Settings, get_settings
from database.db import DatabaseManager
from database.episodes import EpisodeRepository
from database.movies import MovieRepository
from database.series import SeriesRepository
from database.streams import StreamRepository
from metadata.matcher import MetadataMatcher, titles_match
from metadata.tmdb import TmdbClient
from metadata.tvdb import TvdbClient
from models.episode import Episode, EpisodeCreate
from models.movie import MediaStatus, MovieCreate
from models.series import SeriesCreate
from models.stream import MediaType, StreamCreate
from reports.dashboard import CatalogView, ScanReport, render_dashboard
from scraper.classifiers import contains_telugu
from scraper.detail_page import RawMagnetLink, parse_detail_page_html
from scraper.magnet_extractor import SelectedMagnet, select_magnets
from scraper.parser import parse_release_title
from scraper.sources import BaseSource, SourceItem, build_sources
from utils.helpers import (
    append_unresolved_entry,
    create_http_session,
    parse_magnet_infohash,
    read_json_file,
    utc_now_iso,
    write_json_file,
)
from utils.logger import get_logger, setup_logging
from utils.torrent_files import (
    TorrentFileEntry,
    deserialize_torrent_entries,
    match_episode_file,
    resolve_series_files_for_magnets,
    serialize_torrent_entries,
)
from utils.torrent_health import check_magnet_health

_NON_TELUGU_LANG_TOKENS = ("tamil", "hindi", "malayalam", "kannada", "english")


def _filter_magnets_for_telugu(raw_magnets: list[RawMagnetLink]) -> list[RawMagnetLink]:
    """If some magnets explicitly tag Telugu on a multi-post page, skip non-Telugu-only magnets."""
    has_explicit_telugu = any(contains_telugu(f"{m.dn} {m.label}") for m in raw_magnets)
    if not has_explicit_telugu:
        return raw_magnets

    filtered: list[RawMagnetLink] = []
    for magnet in raw_magnets:
        desc = f"{magnet.dn} {magnet.label}".lower()
        if contains_telugu(desc):
            filtered.append(magnet)
            continue
        if not any(lang in desc for lang in _NON_TELUGU_LANG_TOKENS):
            filtered.append(magnet)
    return filtered


def _is_obviously_non_telugu_preview(item: SourceItem) -> bool:
    """Return True when homepage preview + URL explicitly specify non-Telugu audio without Telugu."""
    combined = f"{item.preview_title} {item.url}".lower()
    if contains_telugu(combined):
        return False
    return any(lang in combined for lang in _NON_TELUGU_LANG_TOKENS)


class CatalogPipeline:
    """Orchestrates multi-source scraping, TMDB/TVDB enrichment, magnet health, and reporting."""

    def __init__(
        self,
        settings: Settings,
        session: Any = None,
        sources: list[BaseSource] | None = None,
    ) -> None:
        self.settings = settings
        self.logger = get_logger("pipeline")
        self.db = DatabaseManager(settings.db_path)
        self.movies = MovieRepository(self.db)
        self.series = SeriesRepository(self.db)
        self.episodes = EpisodeRepository(self.db)
        self.streams = StreamRepository(self.db)
        self.sources = sources or build_sources(settings)
        self.session = session or create_http_session(
            user_agent=settings.user_agent,
            max_retries=settings.max_retries,
        )
        self.tmdb = TmdbClient(
            api_key=settings.tmdb_api_key,
            cache_file=settings.cache_file,
            session=self.session,
            timeout=settings.request_timeout,
        )
        self.tvdb = TvdbClient(
            api_key=settings.tvdb_api_key,
            pin=settings.tvdb_pin,
            cache_file=settings.cache_file,
            session=self.session,
            timeout=settings.request_timeout,
        )
        self.matcher = MetadataMatcher(tmdb_client=self.tmdb, tvdb_client=self.tvdb)

    def _sync_state_file(self) -> None:
        """Persist a lightweight state snapshot in data/state.json."""
        processed_ids = self.db.get_processed_topic_ids()
        state_payload = {
            "last_run_at": utc_now_iso(),
            "processed_topic_ids": processed_ids,
            "stats": {
                "total_processed": len(processed_ids),
                "movies_count": len(self.movies.list_all()),
                "series_count": len(self.series.list_all()),
            },
        }
        write_json_file(self.settings.state_file, state_payload)

    def _record_unresolved(
        self,
        item: SourceItem,
        raw_title: str,
        reason: str,
        details: str = "",
    ) -> None:
        """Store unresolved release metadata in data/unresolved.json."""
        append_unresolved_entry(
            self.settings.unresolved_file,
            {
                "topic_id": item.scoped_topic_id,
                "source": item.source_name,
                "url": item.url,
                "section": item.section,
                "raw_title": raw_title,
                "reason": reason,
                "details": details,
            },
        )

    def _is_pre_allowed_for_source(self, source_name: str) -> bool:
        """Return True if PRE releases are allowed from this source."""
        allowed = self.settings.preferred_pre_sources
        return not allowed or source_name.lower() in allowed

    def _process_topic(
        self,
        source: BaseSource,
        item: SourceItem,
        report: ScanReport,
    ) -> None:
        """Execute Phase 2 on a single previously unseen release topic."""
        try:
            detail = source.fetch_detail(
                session=self.session,
                url=item.url,
                timeout=self.settings.request_timeout,
            )
        except Exception as exc:
            self.logger.error("Failed fetching %s (%s): %s", item.scoped_topic_id, item.url, exc)
            self._record_unresolved(
                item=item,
                raw_title=item.preview_title,
                reason="fetch_error",
                details=str(exc),
            )
            report.topics_unresolved += 1
            return

        raw_title = detail.title or item.preview_title
        if not contains_telugu(raw_title):
            self.logger.debug("Rejected non-Telugu topic %s: %s", item.scoped_topic_id, raw_title)
            self.db.mark_topic_processed(
                topic_id=item.scoped_topic_id,
                url=item.url,
                outcome="rejected_language",
                title=raw_title,
                section=item.section,
            )
            report.topics_rejected_language += 1
            return

        parsed = parse_release_title(raw_title, fallback_text=detail.post_text)
        if not parsed.is_valid:
            reason = parsed.error_reason or "malformed_title"
            self.logger.warning("Malformed release %s (%s): %s", item.scoped_topic_id, reason, raw_title)
            self._record_unresolved(item=item, raw_title=raw_title, reason=reason)
            self.db.mark_topic_processed(
                topic_id=item.scoped_topic_id,
                url=item.url,
                outcome="unresolved",
                title=raw_title,
                section=item.section,
            )
            report.topics_unresolved += 1
            return

        if parsed.status is None:
            self.logger.warning("Unknown release status keywords for %s: %s", item.scoped_topic_id, raw_title)
            self._record_unresolved(
                item=item,
                raw_title=raw_title,
                reason="unknown_release_keywords",
            )
            self.db.mark_topic_processed(
                topic_id=item.scoped_topic_id,
                url=item.url,
                outcome="unresolved",
                title=raw_title,
                section=item.section,
            )
            report.topics_unresolved += 1
            return

        if parsed.status == MediaStatus.PRE_RELEASE and not self._is_pre_allowed_for_source(item.source_name):
            self.logger.info(
                "Skipping PRE release from non-preferred source '%s': %s",
                item.source_name,
                raw_title,
            )
            self.db.mark_topic_processed(
                topic_id=item.scoped_topic_id,
                url=item.url,
                outcome="skipped_pre_source",
                title=raw_title,
                section=item.section,
            )
            report.topics_skipped += 1
            return

        telugu_magnets = _filter_magnets_for_telugu(detail.raw_magnets)
        selected_magnets = select_magnets(
            raw_magnets=telugu_magnets,
            source_url=item.url,
            is_series=(parsed.media_type == MediaType.SERIES),
            keep_all_versions=(self.settings.addon_max_streams == 0),
        )
        if not selected_magnets:
            self.logger.warning("No valid magnets found for %s: %s", item.scoped_topic_id, raw_title)
            self._record_unresolved(
                item=item,
                raw_title=raw_title,
                reason="missing_magnets",
                details=f"raw_magnet_count={len(detail.raw_magnets)}",
            )
            self.db.mark_topic_processed(
                topic_id=item.scoped_topic_id,
                url=item.url,
                outcome="unresolved",
                title=raw_title,
                section=item.section,
            )
            report.topics_unresolved += 1
            return

        enriched = self.matcher.enrich(
            title=parsed.title,
            year=parsed.year,
            media_type=parsed.media_type,
            scraped_poster_url=detail.poster_url,
        )

        if parsed.media_type == MediaType.MOVIE:
            self._store_movie(parsed, enriched, item, selected_magnets, report)
        else:
            self._store_series(
                parsed,
                enriched,
                item,
                selected_magnets,
                report,
                torrent_urls=detail.torrent_urls,
            )

        self.db.mark_topic_processed(
            topic_id=item.scoped_topic_id,
            url=item.url,
            outcome="stored",
            title=raw_title,
            section=item.section,
        )
        report.topics_processed += 1

    def _measure_health(self, magnet_uri: str) -> tuple[int, int]:
        """Return (seeders, leechers) via BEP-15 UDP scrape when enabled."""
        if not self.settings.check_magnet_health:
            return 0, 0
        health = check_magnet_health(magnet_uri, timeout=self.settings.tracker_scrape_timeout)
        return health.seeders, health.leechers

    def _store_movie(
        self,
        parsed: Any,
        enriched: Any,
        item: SourceItem,
        selected_magnets: list[SelectedMagnet],
        report: ScanReport,
    ) -> None:
        """Persist movie record and selected resolution streams with health/source priority."""
        movie, _ = self.movies.upsert(
            MovieCreate(
                title=parsed.title,
                year=parsed.year,
                status=parsed.status,
                poster_url=enriched.poster_url,
                backdrop_url=enriched.backdrop_url,
                genres=enriched.genres,
                director=enriched.director,
                streaming_provider=enriched.streaming_provider,
                source_name=item.source_name,
                source_priority=item.source_priority,
                tmdb_id=enriched.tmdb_id,
                tmdb_rating=enriched.tmdb_rating,
                tmdb_votes=enriched.tmdb_votes,
                tvdb_id=enriched.tvdb_id,
                tvdb_score=enriched.tvdb_score,
                popularity=enriched.popularity,
                source_section=item.section,
                overview=enriched.overview,
            )
        )
        if movie.status == MediaStatus.RELEASED and parsed.status == MediaStatus.PRE_RELEASE:
            self.logger.info("Skipping PRE streams for %s; FHD release already exists.", movie.title)
            return

        for mag in selected_magnets:
            seeders, leechers = self._measure_health(mag.magnet)
            self.streams.upsert(
                StreamCreate(
                    media_type=MediaType.MOVIE,
                    media_id=movie.id,
                    resolution=mag.resolution,
                    codec=mag.codec,
                    magnet=mag.magnet,
                    source_url=mag.source_url,
                    source_name=item.source_name,
                    source_priority=item.source_priority,
                    seeders=seeders,
                    leechers=leechers,
                ),
                priority_mode=self.settings.stream_priority_mode,
                keep_all_versions=(self.settings.addon_max_streams == 0),
            )
        report.movies_updated.append(movie.id)

    def _fetch_tmdb_episode_map(
        self,
        tmdb_id: int | None,
        seasons: set[int],
    ) -> dict[tuple[int, int], dict[str, str | None]]:
        """Fetch TMDB season episode details keyed by (season, episode)."""
        if not tmdb_id or not self.tmdb.enabled or not seasons:
            return {}
        episode_map: dict[tuple[int, int], dict[str, str | None]] = {}
        for season in sorted(seasons):
            try:
                season_eps = self.tmdb.fetch_season_episodes(tmdb_id, season)
            except Exception as exc:
                self.logger.debug("TMDB season lookup error (tv=%s s=%s): %s", tmdb_id, season, exc)
                continue
            for ep_num, meta in season_eps.items():
                episode_map[(season, ep_num)] = meta
        return episode_map

    def _store_series(
        self,
        parsed: Any,
        enriched: Any,
        item: SourceItem,
        selected_magnets: list[SelectedMagnet],
        report: ScanReport,
        *,
        torrent_urls: list[str] | None = None,
    ) -> None:
        """Persist series, append episodes incrementally, and store episode streams with fileIdx."""
        series, _ = self.series.upsert(
            SeriesCreate(
                title=parsed.title,
                year=parsed.year,
                status=parsed.status,
                poster_url=enriched.poster_url,
                backdrop_url=enriched.backdrop_url,
                genres=enriched.genres,
                director=enriched.director,
                streaming_provider=enriched.streaming_provider,
                source_name=item.source_name,
                source_priority=item.source_priority,
                tmdb_id=enriched.tmdb_id,
                tmdb_rating=enriched.tmdb_rating,
                tmdb_votes=enriched.tmdb_votes,
                tvdb_id=enriched.tvdb_id,
                tvdb_score=enriched.tvdb_score,
                popularity=enriched.popularity,
                source_section=item.section,
                overview=enriched.overview,
            )
        )
        if series.status == MediaStatus.RELEASED and parsed.status == MediaStatus.PRE_RELEASE:
            self.logger.info("Skipping PRE streams for %s; FHD release already exists.", series.title)
            return

        resolved_files: dict[str, list[TorrentFileEntry]] = {}
        if selected_magnets:
            try:
                resolved_files = resolve_series_files_for_magnets(
                    magnets=[m.magnet for m in selected_magnets],
                    source_url=item.url,
                    torrent_urls=list(torrent_urls or ()),
                    session=self.session,
                    timeout=self.settings.request_timeout,
                    enable_bep9_fallback=True,
                    cache_file=self.settings.cache_file,
                )
            except Exception as exc:
                self.logger.debug("Series torrent file resolution failed for %s: %s", series.title, exc)

        all_ep_tuples = set(parsed.episodes)
        for mag in selected_magnets:
            all_ep_tuples.update(mag.episodes)
        if not all_ep_tuples:
            for entries in resolved_files.values():
                for entry in entries:
                    all_ep_tuples.update(entry.episodes)

        tmdb_ep_map = self._fetch_tmdb_episode_map(
            series.tmdb_id,
            {season for season, _ in all_ep_tuples},
        )

        episode_records: dict[tuple[int, int], Episode] = {}
        for season, ep_num in sorted(all_ep_tuples):
            ep_meta = tmdb_ep_map.get((season, ep_num), {})
            ep_title = ep_meta.get("title") or f"{series.title} S{season:02d}E{ep_num:02d}"
            ep_record, _ = self.episodes.upsert(
                EpisodeCreate(
                    series_id=series.id,
                    season=season,
                    episode=ep_num,
                    title=ep_title,
                    thumbnail_url=ep_meta.get("thumbnail_url"),
                    overview=ep_meta.get("overview"),
                    air_date=ep_meta.get("air_date"),
                )
            )
            episode_records[(season, ep_num)] = ep_record

        for mag in selected_magnets:
            seeders, leechers = self._measure_health(mag.magnet)
            targets = list(mag.episodes) if mag.episodes else sorted(all_ep_tuples)
            info_hash = parse_magnet_infohash(mag.magnet) or ""
            torrent_entries = resolved_files.get(info_hash, [])
            for ep_key in targets:
                ep_record = episode_records.get(ep_key)
                if ep_record is None:
                    continue
                matched_file = (
                    match_episode_file(torrent_entries, ep_key[0], ep_key[1])
                    if torrent_entries
                    else None
                )
                if matched_file is None and len(torrent_entries) == 1 and len(targets) == 1:
                    matched_file = torrent_entries[0]

                self.streams.upsert(
                    StreamCreate(
                        media_type=MediaType.EPISODE,
                        media_id=ep_record.id,
                        resolution=mag.resolution,
                        codec=mag.codec,
                        magnet=mag.magnet,
                        source_url=mag.source_url,
                        source_name=item.source_name,
                        source_priority=item.source_priority,
                        seeders=seeders,
                        leechers=leechers,
                        file_idx=matched_file.file_idx if matched_file else None,
                        file_name=matched_file.name if matched_file else None,
                        file_size=matched_file.size if matched_file else 0,
                    ),
                    priority_mode=self.settings.stream_priority_mode,
                    keep_all_versions=(self.settings.addon_max_streams == 0),
                )
        report.series_updated.append(series.id)

    def _backfill_series_details(self, *, only_missing: bool = True) -> tuple[int, int]:
        """Backfill per-episode TMDB metadata/thumbnails and torrent fileIdx mappings."""
        episodes_updated = 0
        streams_mapped = 0

        cache_payload = read_json_file(
            self.settings.cache_file,
            default={"tmdb": {}, "tvdb": {}, "tmdb_details": {}, "tmdb_seasons": {}, "torrent_files": {}},
        )
        tf_cache: dict[str, Any] = cache_payload.setdefault("torrent_files", {})
        missed_hashes: set[str] = set(cache_payload.get("torrent_files_missed") or [])
        cache_dirty = False

        # Pass 1: TMDB episode metadata/thumbnails + collect unresolved streams.
        pending_by_source: dict[str, list[tuple[Episode, Any]]] = {}
        hash_episode_counts: dict[str, int] = {}

        for series in self.series.list_all():
            episodes = self.episodes.list_by_series(series.id)
            if not episodes:
                continue

            if series.tmdb_id and self.tmdb.enabled:
                seasons_needed = {
                    ep.season
                    for ep in episodes
                    if not only_missing or not ep.thumbnail_url
                }
                if seasons_needed:
                    tmdb_ep_map = self._fetch_tmdb_episode_map(series.tmdb_id, seasons_needed)
                    for ep in episodes:
                        meta = tmdb_ep_map.get((ep.season, ep.episode))
                        if not meta:
                            continue
                        if (
                            only_missing
                            and ep.thumbnail_url
                            and ep.overview
                            and ep.air_date
                        ):
                            continue
                        self.episodes.update_enrichment(
                            ep.id,
                            title=meta.get("title"),
                            thumbnail_url=meta.get("thumbnail_url"),
                            overview=meta.get("overview"),
                            air_date=meta.get("air_date"),
                        )
                        episodes_updated += 1

            for ep in episodes:
                ep_streams = self.streams.list_for_media(MediaType.EPISODE, ep.id)
                for st in ep_streams:
                    ih = parse_magnet_infohash(st.magnet) or ""
                    if ih:
                        hash_episode_counts[ih] = hash_episode_counts.get(ih, 0) + 1
                    if st.file_idx is not None and only_missing:
                        continue
                    cached_entries = tf_cache.get(ih) if ih else None
                    if isinstance(cached_entries, list) and cached_entries:
                        entries = deserialize_torrent_entries(cached_entries)
                        matched = match_episode_file(entries, ep.season, ep.episode)
                        if matched is None and len(entries) == 1:
                            matched = entries[0]
                        if matched is not None:
                            self.streams.update_file_mapping(
                                st.id,
                                file_idx=matched.file_idx,
                                file_name=matched.name,
                                file_size=matched.size,
                            )
                            streams_mapped += 1
                            continue
                    if only_missing and ih and ih in missed_hashes:
                        continue
                    src_key = (st.source_url or "").strip()
                    pending_by_source.setdefault(src_key, []).append((ep, st))

        # Pass 2: Concurrently fetch topic .torrent attachments & BEP-9 for remaining sources.
        def _resolve_source_group(
            source_url: str,
            unique_magnets: list[str],
            needs_bep9: bool,
        ) -> dict[str, list[TorrentFileEntry]]:
            torrent_urls: list[str] = []
            if source_url.startswith("http"):
                try:
                    resp = self.session.get(
                        source_url,
                        timeout=min(self.settings.request_timeout, 8),
                    )
                    if resp.ok:
                        torrent_urls = parse_detail_page_html(resp.text, url=source_url).torrent_urls
                except Exception as exc:
                    self.logger.debug("Backfill detail fetch failed (%s): %s", source_url, exc)
            return resolve_series_files_for_magnets(
                magnets=unique_magnets,
                source_url=source_url,
                torrent_urls=torrent_urls,
                session=self.session,
                timeout=min(self.settings.request_timeout, 8),
                enable_bep9_fallback=needs_bep9,
                cache_file=None,
            )

        if pending_by_source:
            source_jobs: list[tuple[str, list[str], bool]] = []
            for source_url, pairs in pending_by_source.items():
                unique_magnets = list(dict.fromkeys(st.magnet for _, st in pairs))
                needs_bep9 = any(
                    hash_episode_counts.get(parse_magnet_infohash(m) or "", 0) > 1
                    for m in unique_magnets
                ) or not only_missing
                source_jobs.append((source_url, unique_magnets, needs_bep9))

            resolved_by_source: dict[str, dict[str, list[TorrentFileEntry]]] = {}
            with ThreadPoolExecutor(max_workers=min(6, len(source_jobs))) as pool:
                future_map = {
                    pool.submit(_resolve_source_group, src_url, mags, bep9): (src_url, mags, bep9)
                    for src_url, mags, bep9 in source_jobs
                }
                for fut in as_completed(future_map):
                    src_url, mags, bep9 = future_map[fut]
                    try:
                        resolved_files = fut.result()
                    except Exception as exc:
                        self.logger.debug("Backfill source resolve failed (%s): %s", src_url, exc)
                        continue
                    resolved_by_source[src_url] = resolved_files
                    for ih, entries in resolved_files.items():
                        if entries:
                            tf_cache[ih] = serialize_torrent_entries(entries)
                            cache_dirty = True
                    for m in mags:
                        ih = parse_magnet_infohash(m) or ""
                        if ih and ih not in resolved_files and bep9:
                            missed_hashes.add(ih)
                            cache_dirty = True

            for source_url, pairs in pending_by_source.items():
                resolved_files = resolved_by_source.get(source_url, {})
                if not resolved_files:
                    continue
                for ep, st in pairs:
                    ih = parse_magnet_infohash(st.magnet) or ""
                    entries = resolved_files.get(ih, [])
                    if not entries:
                        continue
                    matched = match_episode_file(entries, ep.season, ep.episode)
                    if matched is None and len(entries) == 1 and hash_episode_counts.get(ih, 0) <= 1:
                        matched = entries[0]
                    if matched is None:
                        continue
                    self.streams.update_file_mapping(
                        st.id,
                        file_idx=matched.file_idx,
                        file_name=matched.name,
                        file_size=matched.size,
                    )
                    streams_mapped += 1

        if cache_dirty:
            latest_cache = read_json_file(
                self.settings.cache_file,
                default={"tmdb": {}, "tvdb": {}, "tmdb_details": {}, "tmdb_seasons": {}, "torrent_files": {}},
            )
            merged_tf = latest_cache.setdefault("torrent_files", {})
            merged_tf.update(tf_cache)
            latest_cache["torrent_files_missed"] = sorted(missed_hashes)
            write_json_file(self.settings.cache_file, latest_cache)

        return episodes_updated, streams_mapped

    def enrich_catalog(self) -> tuple[int, int]:
        """Backfill TMDB ratings, TVDB scores, and weekly trending ranks for existing items."""
        if not self.tmdb.enabled and not self.tvdb.enabled:
            self.logger.warning(
                "Skipping enrichment: set TMDB_API_KEY and/or TVDB_API_KEY in .env first."
            )
            return 0, 0

        all_movies = self.movies.list_all()
        movies_enriched = 0
        for idx, movie in enumerate(all_movies, start=1):
            if idx == 1 or idx % 20 == 0 or idx == len(all_movies):
                self.logger.info("Enriching movies: %d/%d (%s)", idx, len(all_movies), movie.title)
            meta = self.matcher.enrich(
                title=movie.title,
                year=movie.year,
                media_type=MediaType.MOVIE,
                scraped_poster_url=movie.poster_url,
            )
            self.movies.update_enrichment(
                movie.id,
                poster_url=meta.poster_url,
                backdrop_url=meta.backdrop_url,
                genres=meta.genres,
                director=meta.director,
                streaming_provider=meta.streaming_provider,
                tmdb_id=meta.tmdb_id,
                tmdb_rating=meta.tmdb_rating,
                tmdb_votes=meta.tmdb_votes,
                tvdb_id=meta.tvdb_id,
                tvdb_score=meta.tvdb_score,
                popularity=meta.popularity,
                overview=meta.overview,
            )
            movies_enriched += 1

        all_series = self.series.list_all()
        series_enriched = 0
        for idx, series in enumerate(all_series, start=1):
            if idx == 1 or idx % 20 == 0 or idx == len(all_series):
                self.logger.info("Enriching series: %d/%d (%s)", idx, len(all_series), series.title)
            meta = self.matcher.enrich(
                title=series.title,
                year=series.year,
                media_type=MediaType.SERIES,
                scraped_poster_url=series.poster_url,
            )
            self.series.update_enrichment(
                series.id,
                poster_url=meta.poster_url,
                backdrop_url=meta.backdrop_url,
                genres=meta.genres,
                director=meta.director,
                streaming_provider=meta.streaming_provider,
                tmdb_id=meta.tmdb_id,
                tmdb_rating=meta.tmdb_rating,
                tmdb_votes=meta.tmdb_votes,
                tvdb_id=meta.tvdb_id,
                tvdb_score=meta.tvdb_score,
                popularity=meta.popularity,
                overview=meta.overview,
            )
            series_enriched += 1

        ep_updated, streams_mapped = self._backfill_series_details(only_missing=False)
        self.refresh_trending()
        self.logger.info(
            "Enrichment complete | movies=%d series=%d episodes=%d streams_mapped=%d",
            movies_enriched,
            series_enriched,
            ep_updated,
            streams_mapped,
        )
        return movies_enriched, series_enriched

    def refresh_trending(self) -> int:
        """Match TMDB weekly trending/popular entries against the local catalog."""
        if not self.tmdb.enabled:
            return 0

        matched = 0
        self.movies.clear_trending_ranks()
        movie_trending = self.tmdb.fetch_trending(MediaType.MOVIE)
        all_movies = self.movies.list_all()
        for entry in movie_trending:
            for movie in all_movies:
                if (movie.tmdb_id and movie.tmdb_id == entry.tmdb_id) or titles_match(
                    movie.title, entry.title
                ):
                    self.movies.update_enrichment(
                        movie.id,
                        tmdb_id=entry.tmdb_id,
                        popularity=entry.popularity,
                        trending_rank=entry.rank,
                    )
                    matched += 1
                    break

        self.series.clear_trending_ranks()
        series_trending = self.tmdb.fetch_trending(MediaType.SERIES)
        all_series = self.series.list_all()
        for entry in series_trending:
            for series in all_series:
                if (series.tmdb_id and series.tmdb_id == entry.tmdb_id) or titles_match(
                    series.title, entry.title
                ):
                    self.series.update_enrichment(
                        series.id,
                        tmdb_id=entry.tmdb_id,
                        popularity=entry.popularity,
                        trending_rank=entry.rank,
                    )
                    matched += 1
                    break

        return matched

    def run_once(self, limit: int = 0) -> ScanReport:
        """Run a single incremental multi-source two-phase scan and return ScanReport."""
        report = ScanReport()
        self.db.clear_skipped_pre_topics(self.settings.preferred_pre_sources)
        pending_pairs: list[tuple[BaseSource, SourceItem]] = []

        for source in self.sources:
            try:
                source_items = source.fetch_listing(
                    session=self.session,
                    timeout=self.settings.request_timeout,
                )
            except Exception as exc:
                self.logger.error("Phase 1 failed for source '%s': %s", source.name, exc)
                continue

            report.topics_discovered += len(source_items)
            for item in source_items:
                if self.db.is_topic_processed(item.scoped_topic_id):
                    report.topics_skipped += 1
                    continue
                if _is_obviously_non_telugu_preview(item):
                    self.db.mark_topic_processed(
                        topic_id=item.scoped_topic_id,
                        url=item.url,
                        outcome="rejected_language",
                        title=item.preview_title,
                        section=item.section,
                    )
                    report.topics_rejected_language += 1
                    continue
                pending_pairs.append((source, item))

        if limit > 0:
            pending_pairs = pending_pairs[:limit]

        total_pending = len(pending_pairs)
        self.logger.info(
            "Phase 2: %d candidate Telugu topics to process across %d source(s) (skipped=%d, pre_rejected=%d).",
            total_pending,
            len(self.sources),
            report.topics_skipped,
            report.topics_rejected_language,
        )

        for index, (source, item) in enumerate(pending_pairs, start=1):
            if index == 1 or index % 10 == 0 or index == total_pending:
                self.logger.info(
                    "Phase 2 progress: %d/%d (%s:%s)",
                    index,
                    total_pending,
                    source.name,
                    item.topic_id,
                )

            if index > 1 and self.settings.request_delay_seconds > 0:
                time.sleep(self.settings.request_delay_seconds)

            self._process_topic(source, item, report)

        self.movies.remove_superseded_pre_releases()
        self.series.remove_superseded_pre_releases()
        self._backfill_series_details(only_missing=True)

        if self.tmdb.enabled:
            self.refresh_trending()

        self._sync_state_file()
        self.logger.info(
            "Scan complete | discovered=%d skipped=%d stored=%d rejected_non_telugu=%d unresolved=%d",
            report.topics_discovered,
            report.topics_skipped,
            report.topics_processed,
            report.topics_rejected_language,
            report.topics_unresolved,
        )
        return report


def _resolve_view(args: argparse.Namespace) -> CatalogView:
    """Resolve requested catalog view from shorthand flags or --view."""
    if args.recent:
        return CatalogView.RECENT
    if args.top_rated:
        return CatalogView.TOP_RATED
    if args.trending:
        return CatalogView.TRENDING
    return CatalogView(args.view)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line flags."""
    parser = argparse.ArgumentParser(description="Telugu Media Catalog scraper, query views, and API")
    parser.add_argument(
        "--view",
        choices=[v.value for v in CatalogView],
        default=CatalogView.ALL.value,
        help="Catalog view to display: all, recent, top-rated, or trending.",
    )
    parser.add_argument(
        "--recent",
        action="store_true",
        help="Shortcut for --view recent (items added/updated within --days).",
    )
    parser.add_argument(
        "--top-rated",
        action="store_true",
        help="Shortcut for --view top-rated (sorted by TMDB rating and TVDB score).",
    )
    parser.add_argument(
        "--trending",
        action="store_true",
        help="Shortcut for --view trending (TMDB trending + TOP RELEASES THIS WEEK).",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=None,
        help="Lookback window in days for --recent (default: RECENT_DAYS from .env).",
    )
    parser.add_argument(
        "--enrich",
        action="store_true",
        help="Refresh TMDB/TVDB ratings and trending ranks for existing catalog records.",
    )
    parser.add_argument(
        "--continuous",
        "--watch",
        action="store_true",
        help="Continuously poll homepage on SCAN_INTERVAL_SECONDS.",
    )
    parser.add_argument(
        "--api",
        action="store_true",
        help="Start FastAPI server for Stremio/Nuvio endpoints.",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Host for FastAPI server when --api is used (default: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Port for FastAPI server when --api is used (default: 8000).",
    )
    parser.add_argument(
        "--export-static",
        action="store_true",
        help="Export static manifest.json, catalog, meta, stream, and poster files for GitHub Pages.",
    )
    parser.add_argument(
        "--out-dir",
        default="dist",
        help="Output directory for --export-static (default: dist).",
    )
    parser.add_argument(
        "--public-base-url",
        default="",
        help="Public HTTPS base URL embedded in exported poster links (e.g. https://user.github.io/repo).",
    )
    parser.add_argument(
        "--report-only",
        "--no-scrape",
        action="store_true",
        help="Display the requested catalog view from SQLite without scraping.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Maximum number of new candidate topics to fetch in Phase 2 (0 = unlimited).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Application entry point."""
    args = parse_args(argv)
    settings = get_settings()
    setup_logging(settings.log_dir, level=settings.log_level)
    logger = get_logger("main")

    if args.api:
        logger.info("Starting FastAPI server on http://%s:%d", args.host, args.port)
        uvicorn.run("api.app:app", host=args.host, port=args.port, reload=False)
        return 0

    if args.export_static:
        out_path = Path(args.out_dir)
        db = DatabaseManager(settings.db_path)
        stats = export_static_site(
            db,
            settings,
            out_path,
            public_base_url=args.public_base_url,
        )
        print(
            f"Exported static Stremio addon to {out_path} "
            f"(movies={stats.movies}, series={stats.series}, "
            f"pages={stats.catalog_pages}, posters={stats.posters}, streams={stats.stream_files})"
        )
        return 0

    pipeline = CatalogPipeline(settings)
    view = _resolve_view(args)
    recent_days = args.days if args.days is not None else settings.recent_days

    if args.enrich:
        pipeline.enrich_catalog()

    if args.report_only:
        print(render_dashboard(pipeline.db, view=view, recent_days=recent_days))
        return 0

    stop_requested = False

    def _handle_signal(signum: int, _frame: Any) -> None:
        nonlocal stop_requested
        logger.info("Received signal %s; shutting down cleanly...", signum)
        stop_requested = True

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    while True:
        try:
            pipeline.run_once(limit=args.limit)
            print(render_dashboard(pipeline.db, view=view, recent_days=recent_days))
        except Exception as exc:
            logger.exception("Scan cycle failed: %s", exc)
            if not args.continuous:
                return 1

        if not args.continuous or stop_requested:
            break

        logger.info("Sleeping %d seconds before next scan...", settings.scan_interval_seconds)
        for _ in range(settings.scan_interval_seconds):
            if stop_requested:
                break
            time.sleep(1)

    return 0


if __name__ == "__main__":
    sys.exit(main())
