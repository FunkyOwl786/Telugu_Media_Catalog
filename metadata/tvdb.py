"""Optional TVDB v4 metadata and popularity score client with local JSON caching."""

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

logger = get_logger("metadata.tvdb")

TVDB_API_BASE = "https://api4.thetvdb.com/v4"


@dataclass(frozen=True, slots=True)
class TvdbMetadata:
    """Metadata and popularity score fetched from TheTVDB v4."""

    tvdb_id: int
    tvdb_score: float | None = None
    poster_url: str | None = None
    overview: str | None = None


def _extract_tvdb_candidate_titles(item: dict[str, Any]) -> list[str]:
    """Collect primary name, translations, and aliases from a TVDB search entry."""
    titles: list[str] = []
    if item.get("name"):
        titles.append(str(item["name"]).strip())
    translations = item.get("translations")
    if isinstance(translations, dict):
        for val in translations.values():
            if val:
                titles.append(str(val).strip())
    aliases = item.get("aliases")
    if isinstance(aliases, list):
        for alias in aliases:
            if isinstance(alias, str) and alias.strip():
                titles.append(alias.strip())
            elif isinstance(alias, dict) and alias.get("name"):
                titles.append(str(alias["name"]).strip())
    return titles


def _pick_best_tvdb_result(
    results: list[dict[str, Any]],
    query_title: str,
    year: int | None,
) -> dict[str, Any] | None:
    """Select the best TVDB search candidate whose title matches query_title."""
    best: tuple[tuple[float, int, int, int], dict[str, Any]] | None = None
    for idx, item in enumerate(results):
        cand_titles = _extract_tvdb_candidate_titles(item)
        matched, score = score_title_match(query_title, cand_titles)
        if not matched:
            continue

        raw_year = str(item.get("year") or "").strip()
        year_match = 1 if (year is not None and raw_year == str(year)) else 0
        is_telugu = 1 if str(item.get("primary_language") or "").lower() == "tel" else 0
        rank_key = (round(score, 4), year_match, is_telugu, -idx)
        if best is None or rank_key > best[0]:
            best = (rank_key, item)

    return best[1] if best is not None else None


class TvdbClient:
    """Queries TheTVDB API v4 when TVDB_API_KEY is configured."""

    def __init__(
        self,
        api_key: str | None = None,
        cache_file: Path | None = None,
        pin: str | None = None,
        session: requests.Session | None = None,
        timeout: int = 10,
    ) -> None:
        raw_key = api_key if api_key is not None else os.getenv("TVDB_API_KEY", "")
        raw_pin = pin if pin is not None else os.getenv("TVDB_PIN", "")
        self.api_key = raw_key.strip()
        self.pin = raw_pin.strip()
        self.cache_file = cache_file or Path("data/cache.json")
        self.session = session or requests.Session()
        self.timeout = timeout
        self._token: str | None = None

    @property
    def enabled(self) -> bool:
        """Return True if a TVDB API key is configured."""
        return bool(self.api_key)

    def _authenticate(self) -> str | None:
        """Authenticate via POST /login and cache the JWT token for this session."""
        if self._token:
            return self._token
        if not self.enabled:
            return None

        payload: dict[str, str] = {"apikey": self.api_key}
        if self.pin:
            payload["pin"] = self.pin

        try:
            response = self.session.post(
                f"{TVDB_API_BASE}/login",
                json=payload,
                timeout=self.timeout,
            )
            response.raise_for_status()
            token = (response.json().get("data") or {}).get("token")
            if token:
                self._token = str(token)
            return self._token
        except Exception as exc:
            logger.debug("TVDB authentication failed: %s", exc)
            return None

    def lookup(
        self,
        title: str,
        year: int | None,
        media_type: MediaType,
    ) -> TvdbMetadata | None:
        """Search TVDB v4 for a movie or series, using data/cache.json when cached."""
        if not self.enabled:
            return None

        kind = "series" if media_type == MediaType.SERIES else "movie"
        cache_key = f"{kind}:{normalize_title_key(title)}:{year or 'any'}"
        cache = read_json_file(self.cache_file, default={"tmdb": {}, "tvdb": {}})
        tvdb_cache = cache.setdefault("tvdb", {})

        if cache_key in tvdb_cache:
            cached = tvdb_cache[cache_key]
            if cached is None:
                return None
            return TvdbMetadata(
                tvdb_id=int(cached["tvdb_id"]),
                tvdb_score=cached.get("tvdb_score"),
                poster_url=cached.get("poster_url"),
                overview=cached.get("overview"),
            )

        token = self._authenticate()
        if not token:
            return None

        params: dict[str, Any] = {"query": title, "type": kind}
        if year is not None:
            params["year"] = year

        try:
            response = self.session.get(
                f"{TVDB_API_BASE}/search",
                params=params,
                headers={"Authorization": f"Bearer {token}"},
                timeout=self.timeout,
            )
            response.raise_for_status()
            results = response.json().get("data") or []
        except Exception as exc:
            logger.debug("TVDB lookup failed for %r (%s): %s", title, year, exc)
            return None

        if not results:
            tvdb_cache[cache_key] = None
            write_json_file(self.cache_file, cache)
            return None

        top = _pick_best_tvdb_result(results, title, year)
        if top is None:
            logger.debug("TVDB search rejected mismatched candidates for %r (%s)", title, year)
            tvdb_cache[cache_key] = None
            write_json_file(self.cache_file, cache)
            return None

        raw_id = top.get("tvdb_id") or top.get("id")
        if raw_id is None:
            return None
        # TVDB search ids sometimes look like "series-12345" or "movie-12345".
        numeric_id = int(str(raw_id).split("-")[-1])
        raw_score = top.get("score")
        if raw_score is None:
            detail_path = "series" if kind == "series" else "movies"
            try:
                detail_resp = self.session.get(
                    f"{TVDB_API_BASE}/{detail_path}/{numeric_id}",
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=self.timeout,
                )
                detail_resp.raise_for_status()
                raw_score = (detail_resp.json().get("data") or {}).get("score")
            except Exception as exc:
                logger.debug("TVDB detail score fetch failed for %s/%s: %s", detail_path, numeric_id, exc)
        score = float(raw_score) if raw_score is not None else None

        raw_image = top.get("image_url") or None
        poster_url = (
            raw_image if raw_image and "/missing/" not in str(raw_image).lower() else None
        )
        metadata = TvdbMetadata(
            tvdb_id=numeric_id,
            tvdb_score=score,
            poster_url=poster_url,
            overview=top.get("overview") or None,
        )
        tvdb_cache[cache_key] = {
            "tvdb_id": metadata.tvdb_id,
            "tvdb_score": metadata.tvdb_score,
            "poster_url": metadata.poster_url,
            "overview": metadata.overview,
        }
        write_json_file(self.cache_file, cache)
        return metadata
