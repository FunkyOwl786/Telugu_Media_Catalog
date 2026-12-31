"""Optional TMDB metadata, ratings, backdrops, genres, watch providers, and trending client."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

from models.stream import MediaType
from utils.helpers import read_json_file, write_json_file
from utils.logger import get_logger
from utils.normalize import normalize_title_key, score_title_match

logger = get_logger("metadata.tmdb")

TMDB_API_BASE = "https://api.themoviedb.org/3"
TMDB_POSTER_BASE = "https://image.tmdb.org/t/p/w500"
TMDB_BACKDROP_BASE = "https://image.tmdb.org/t/p/w780"

# Normalized short display names and priority order for India OTT platforms.
_PROVIDER_PRIORITY: tuple[tuple[str, str], ...] = (
    ("netflix", "Netflix"),
    ("amazon prime", "Prime Video"),
    ("prime video", "Prime Video"),
    ("jiohotstar", "JioHotstar"),
    ("disney+ hotstar", "Hotstar"),
    ("hotstar", "Hotstar"),
    ("aha", "Aha"),
    ("zee5", "Zee5"),
    ("sonyliv", "SonyLIV"),
    ("sony liv", "SonyLIV"),
    ("sun nxt", "Sun NXT"),
    ("etv win", "ETV Win"),
    ("apple tv", "Apple TV+"),
    ("jiocinema", "JioCinema"),
    ("mx player", "MX Player"),
    ("hoichoi", "Hoichoi"),
    ("crunchyroll", "Crunchyroll"),
    ("manoramamax", "ManoramaMAX"),
    ("vrott", "VROTT"),
    ("sony pictures", "Sony Pictures"),
    ("hungama play", "Hungama Play"),
    ("kableone", "KableOne"),
    ("tencent video", "Tencent Video"),
    ("youtube", "YouTube"),
)


def _normalize_provider_name(raw_name: str) -> str:
    """Normalize TMDB watch-provider / network names into concise tile labels."""
    lower = raw_name.strip().lower()
    for needle, label in _PROVIDER_PRIORITY:
        if needle in lower:
            return label
    cleaned = raw_name.strip()
    for suffix in (" Amazon Channel", " Apple TV Channel"):
        if cleaned.lower().endswith(suffix.lower()):
            cleaned = cleaned[: -len(suffix)].strip()
    return cleaned


def _pick_streaming_provider(payload: dict[str, Any], kind: str) -> str | None:
    """Select the primary India (IN) OTT streaming platform or series network."""
    in_block = (payload.get("watch/providers") or {}).get("results", {}).get("IN") or {}
    candidates: list[str] = []
    for bucket in ("flatrate", "free", "ads"):
        for item in in_block.get(bucket) or []:
            name = str(item.get("provider_name") or "").strip()
            if name:
                candidates.append(name)

    if not candidates and kind == "tv":
        for net in payload.get("networks") or []:
            name = str(net.get("name") or "").strip()
            if name:
                candidates.append(name)

    if not candidates:
        return None

    normalized = [_normalize_provider_name(c) for c in candidates]
    for _, label in _PROVIDER_PRIORITY:
        if label in normalized:
            return label
    return normalized[0]


def _extract_director(payload: dict[str, Any], kind: str) -> str | None:
    """Extract primary director(s) for movies or creator/director(s) for TV series."""
    names: list[str] = []
    if kind == "tv":
        for creator in payload.get("created_by") or []:
            name = str(creator.get("name") or "").strip()
            if name and name not in names:
                names.append(name)

    crew = (payload.get("credits") or {}).get("crew") or []
    for member in crew:
        if str(member.get("job") or "").strip().lower() == "director":
            name = str(member.get("name") or "").strip()
            if name and name not in names:
                names.append(name)

    return ", ".join(names[:2]) if names else None


@dataclass(frozen=True, slots=True)
class TmdbMetadata:
    """Enriched metadata, ratings, backdrop, genres, director, and streaming provider from TMDB."""

    tmdb_id: int
    tmdb_rating: float | None = None
    tmdb_votes: int | None = None
    popularity: float | None = None
    poster_url: str | None = None
    backdrop_url: str | None = None
    genres: str | None = None
    director: str | None = None
    streaming_provider: str | None = None
    overview: str | None = None


@dataclass(frozen=True, slots=True)
class TrendingEntry:
    """Trending title entry returned by TMDB trending/discover endpoints."""

    rank: int
    tmdb_id: int
    title: str
    popularity: float


def _pick_best_tmdb_result(
    results: list[dict[str, Any]],
    query_title: str,
    year: int | None,
    kind: str,
) -> dict[str, Any] | None:
    """Select the highest-scoring TMDB candidate that validly matches query_title."""
    best: tuple[tuple[int, float, int, float, int], dict[str, Any]] | None = None
    date_field = "first_air_date" if kind == "tv" else "release_date"

    for idx, item in enumerate(results):
        cand_titles = [
            str(item.get(field)).strip()
            for field in ("title", "original_title", "name", "original_name")
            if item.get(field)
        ]
        is_telugu = 1 if str(item.get("original_language") or "").lower() == "te" else 0
        matched, score = score_title_match(query_title, cand_titles)
        if not matched and is_telugu:
            # Handle regional TMDB titles like "Bigg Boss Telugu" when catalog title is "BIGG BOSS".
            matched, score = score_title_match(f"{query_title} telugu", cand_titles, min_ratio=0.90)
        if not matched:
            continue

        raw_date = str(item.get(date_field) or "")
        year_match = 1 if (year is not None and raw_date.startswith(str(year))) else 0
        popularity = float(item.get("popularity") or 0.0)
        # Prefer Telugu originals above other-language homonyms (e.g. Tamil Bigg Boss).
        rank_key = (is_telugu, round(score, 4), year_match, popularity, -idx)
        if best is None or rank_key > best[0]:
            best = (rank_key, item)

    return best[1] if best is not None else None


class TmdbClient:
    """Queries TMDB when TMDB_API_KEY is configured and caches responses in data/cache.json."""

    def __init__(
        self,
        api_key: str | None = None,
        cache_file: Path | None = None,
        session: requests.Session | None = None,
        timeout: int = 10,
    ) -> None:
        raw_key = api_key if api_key is not None else os.getenv("TMDB_API_KEY", "")
        self.api_key = raw_key.strip()
        self.cache_file = cache_file or Path("data/cache.json")
        self.session = session or requests.Session()
        self.timeout = timeout

    def _auth_kwargs(
        self, params: dict[str, str | int] | None = None
    ) -> tuple[dict[str, str | int], dict[str, str]]:
        """Support both TMDB v3 API keys and v4 Bearer read-access tokens."""
        merged_params = dict(params or {})
        if self.api_key.startswith("eyJ"):
            return merged_params, {"Authorization": f"Bearer {self.api_key}"}
        merged_params["api_key"] = self.api_key
        return merged_params, {}

    @property
    def enabled(self) -> bool:
        """Return True if a TMDB API key is configured."""
        return bool(self.api_key)

    def lookup_details(self, tmdb_id: int, media_type: MediaType) -> dict[str, Any] | None:
        """Fetch and cache backdrop_url, genres, and India watch provider for a TMDB ID."""
        if not self.enabled:
            return None

        kind = "tv" if media_type == MediaType.SERIES else "movie"
        detail_key = f"{kind}:{tmdb_id}"
        cache = read_json_file(self.cache_file, default={"tmdb": {}, "tvdb": {}, "tmdb_details": {}})
        details_cache = cache.setdefault("tmdb_details", {})
        if detail_key in details_cache and "director" in details_cache[detail_key]:
            return details_cache[detail_key]

        req_params, req_headers = self._auth_kwargs(
            {"append_to_response": "watch/providers,credits"}
        )
        try:
            resp = self.session.get(
                f"{TMDB_API_BASE}/{kind}/{tmdb_id}",
                params=req_params,
                headers=req_headers,
                timeout=self.timeout,
            )
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            logger.debug("TMDB details lookup failed for %s/%s: %s", kind, tmdb_id, exc)
            return None

        backdrop_path = data.get("backdrop_path")
        genres_list = [str(g.get("name")).strip() for g in data.get("genres") or [] if g.get("name")]
        detail_payload = {
            "backdrop_url": f"{TMDB_BACKDROP_BASE}{backdrop_path}" if backdrop_path else None,
            "genres": ", ".join(genres_list) if genres_list else None,
            "director": _extract_director(data, kind),
            "streaming_provider": _pick_streaming_provider(data, kind),
        }
        details_cache[detail_key] = detail_payload
        write_json_file(self.cache_file, cache)
        return detail_payload

    def fetch_season_episodes(
        self,
        tmdb_id: int,
        season: int,
    ) -> dict[int, dict[str, str | None]]:
        """Fetch per-episode title, still thumbnail, overview, and air_date for a TMDB season."""
        if not self.enabled or tmdb_id <= 0 or season < 0:
            return {}

        cache = read_json_file(
            self.cache_file,
            default={"tmdb": {}, "tvdb": {}, "tmdb_details": {}, "tmdb_seasons": {}},
        )
        seasons_cache = cache.setdefault("tmdb_seasons", {})
        season_key = f"{tmdb_id}:{season}"
        if season_key in seasons_cache:
            cached = seasons_cache[season_key]
            if isinstance(cached, dict):
                return {int(k): v for k, v in cached.items() if isinstance(v, dict)}
            return {}

        req_params, req_headers = self._auth_kwargs({})
        try:
            resp = self.session.get(
                f"{TMDB_API_BASE}/tv/{tmdb_id}/season/{season}",
                params=req_params,
                headers=req_headers,
                timeout=self.timeout,
            )
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            logger.debug("TMDB season lookup failed for tv/%s/season/%s: %s", tmdb_id, season, exc)
            return {}

        episodes_map: dict[int, dict[str, str | None]] = {}
        for item in data.get("episodes") or []:
            ep_num = item.get("episode_number")
            if not isinstance(ep_num, int) or ep_num <= 0:
                continue
            still_path = item.get("still_path")
            ep_name = str(item.get("name") or "").strip() or None
            overview = str(item.get("overview") or "").strip() or None
            air_date = str(item.get("air_date") or "").strip() or None
            episodes_map[ep_num] = {
                "title": ep_name,
                "thumbnail_url": f"{TMDB_POSTER_BASE}{still_path}" if still_path else None,
                "overview": overview,
                "air_date": air_date,
            }

        seasons_cache[season_key] = {str(k): v for k, v in episodes_map.items()}
        write_json_file(self.cache_file, cache)
        return episodes_map

    def lookup(
        self,
        title: str,
        year: int | None,
        media_type: MediaType,
    ) -> TmdbMetadata | None:
        """Search TMDB for a movie or TV series, enriching with details and caching locally."""
        if not self.enabled:
            return None

        kind = "tv" if media_type == MediaType.SERIES else "movie"
        cache_key = f"{kind}:{normalize_title_key(title)}:{year or 'any'}"
        cache = read_json_file(self.cache_file, default={"tmdb": {}, "tvdb": {}, "tmdb_details": {}})
        tmdb_cache = cache.setdefault("tmdb", {})

        if cache_key in tmdb_cache:
            cached = tmdb_cache[cache_key]
            if cached is None:
                return None
            tmdb_id = int(cached["tmdb_id"])
            details = (
                {
                    "backdrop_url": cached.get("backdrop_url"),
                    "genres": cached.get("genres"),
                    "director": cached.get("director"),
                    "streaming_provider": cached.get("streaming_provider"),
                }
                if "genres" in cached and "backdrop_url" in cached and "director" in cached
                else (self.lookup_details(tmdb_id, media_type) or {})
            )
            return TmdbMetadata(
                tmdb_id=tmdb_id,
                tmdb_rating=cached.get("tmdb_rating"),
                tmdb_votes=cached.get("tmdb_votes"),
                popularity=cached.get("popularity"),
                poster_url=cached.get("poster_url"),
                backdrop_url=details.get("backdrop_url"),
                genres=details.get("genres"),
                director=details.get("director"),
                streaming_provider=details.get("streaming_provider"),
                overview=cached.get("overview"),
            )

        params: dict[str, str | int] = {"query": title}
        if year is not None:
            params["year" if kind == "movie" else "first_air_date_year"] = year
        req_params, req_headers = self._auth_kwargs(params)

        try:
            response = self.session.get(
                f"{TMDB_API_BASE}/search/{kind}",
                params=req_params,
                headers=req_headers,
                timeout=self.timeout,
            )
            response.raise_for_status()
            results = response.json().get("results") or []
        except Exception as exc:
            logger.debug("TMDB lookup failed for %r (%s): %s", title, year, exc)
            return None

        if media_type == MediaType.SERIES and year is not None:
            initial_pick = _pick_best_tmdb_result(results, title, year, kind)
            has_labeled_non_telugu = (
                initial_pick is None
                or (
                    initial_pick.get("original_language") is not None
                    and str(initial_pick.get("original_language")).lower() != "te"
                )
            )
            if has_labeled_non_telugu:
                # Ongoing multi-season shows (e.g. Bigg Boss Telugu 2017, Gullak 2019) fail first_air_date_year=2026.
                fallback_params, fallback_headers = self._auth_kwargs({"query": title})
                try:
                    fb_resp = self.session.get(
                        f"{TMDB_API_BASE}/search/{kind}",
                        params=fallback_params,
                        headers=fallback_headers,
                        timeout=self.timeout,
                    )
                    fb_resp.raise_for_status()
                    fb_results = fb_resp.json().get("results") or []
                    if fb_results:
                        seen_ids = {r.get("id") for r in results}
                        results = results + [r for r in fb_results if r.get("id") not in seen_ids]
                except Exception as exc:
                    logger.debug("TMDB series un-filtered fallback failed for %r: %s", title, exc)

        if not results:
            tmdb_cache[cache_key] = None
            write_json_file(self.cache_file, cache)
            return None

        top = _pick_best_tmdb_result(results, title, year, kind)
        if top is None:
            logger.debug("TMDB search rejected mismatched candidates for %r (%s)", title, year)
            tmdb_cache[cache_key] = None
            write_json_file(self.cache_file, cache)
            return None
        tmdb_id = int(top["id"])
        poster_path = top.get("poster_path")
        backdrop_path = top.get("backdrop_path")
        raw_vote = top.get("vote_average")
        raw_count = top.get("vote_count")
        raw_pop = top.get("popularity")

        details = self.lookup_details(tmdb_id, media_type) or {}
        resolved_backdrop = details.get("backdrop_url") or (
            f"{TMDB_BACKDROP_BASE}{backdrop_path}" if backdrop_path else None
        )

        metadata = TmdbMetadata(
            tmdb_id=tmdb_id,
            tmdb_rating=round(float(raw_vote), 1) if raw_vote is not None else None,
            tmdb_votes=int(raw_count) if raw_count is not None else None,
            popularity=float(raw_pop) if raw_pop is not None else None,
            poster_url=f"{TMDB_POSTER_BASE}{poster_path}" if poster_path else None,
            backdrop_url=resolved_backdrop,
            genres=details.get("genres"),
            director=details.get("director"),
            streaming_provider=details.get("streaming_provider"),
            overview=top.get("overview") or None,
        )
        # Re-read cache in case lookup_details wrote to it, then store search entry.
        cache = read_json_file(self.cache_file, default={"tmdb": {}, "tvdb": {}, "tmdb_details": {}})
        cache.setdefault("tmdb", {})[cache_key] = {
            "tmdb_id": metadata.tmdb_id,
            "tmdb_rating": metadata.tmdb_rating,
            "tmdb_votes": metadata.tmdb_votes,
            "popularity": metadata.popularity,
            "poster_url": metadata.poster_url,
            "backdrop_url": metadata.backdrop_url,
            "genres": metadata.genres,
            "director": metadata.director,
            "streaming_provider": metadata.streaming_provider,
            "overview": metadata.overview,
        }
        write_json_file(self.cache_file, cache)
        return metadata

    def fetch_trending(self, media_type: MediaType) -> list[TrendingEntry]:
        """Fetch weekly trending and popular Telugu releases from TMDB."""
        if not self.enabled:
            return []

        kind = "tv" if media_type == MediaType.SERIES else "movie"
        title_field = "name" if kind == "tv" else "title"
        entries: list[TrendingEntry] = []
        seen_ids: set[int] = set()

        requests_plan = [
            (f"{TMDB_API_BASE}/trending/{kind}/week", {}),
            (
                f"{TMDB_API_BASE}/discover/{kind}",
                {
                    "with_original_language": "te",
                    "sort_by": "popularity.desc",
                },
            ),
        ]

        rank = 1
        for endpoint, params in requests_plan:
            req_params, req_headers = self._auth_kwargs(params)
            try:
                response = self.session.get(
                    endpoint,
                    params=req_params,
                    headers=req_headers,
                    timeout=self.timeout,
                )
                response.raise_for_status()
                results = response.json().get("results") or []
            except Exception as exc:
                logger.debug("TMDB trending fetch failed (%s): %s", endpoint, exc)
                continue

            for item in results:
                tmdb_id = int(item["id"])
                if tmdb_id in seen_ids:
                    continue
                seen_ids.add(tmdb_id)
                entries.append(
                    TrendingEntry(
                        rank=rank,
                        tmdb_id=tmdb_id,
                        title=str(item.get(title_field) or ""),
                        popularity=float(item.get("popularity") or 0.0),
                    )
                )
                rank += 1

        return entries
