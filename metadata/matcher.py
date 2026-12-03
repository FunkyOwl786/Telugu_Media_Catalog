"""Title matching and multi-provider metadata enrichment (TMDB + TVDB)."""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher

from metadata.tmdb import TmdbClient
from metadata.tvdb import TvdbClient
from models.stream import MediaType
from utils.normalize import normalize_title_key


@dataclass(frozen=True, slots=True)
class EnrichedMetadata:
    """Resolved poster, backdrop, genres, provider, ratings, and popularity metadata."""

    poster_url: str | None = None
    backdrop_url: str | None = None
    genres: str | None = None
    director: str | None = None
    streaming_provider: str | None = None
    tmdb_id: int | None = None
    tmdb_rating: float | None = None
    tmdb_votes: int | None = None
    tvdb_id: int | None = None
    tvdb_score: float | None = None
    popularity: float | None = None
    overview: str | None = None


def titles_match(title_a: str, title_b: str, threshold: float = 0.94) -> bool:
    """Compare two titles using normalized key equality with high-confidence fuzzy fallback."""
    key_a = normalize_title_key(title_a)
    key_b = normalize_title_key(title_b)
    if not key_a or not key_b:
        return False
    if key_a == key_b:
        return True
    return SequenceMatcher(None, key_a, key_b).ratio() >= threshold


class MetadataMatcher:
    """Combines forum posters with optional TMDB ratings and TVDB scores."""

    def __init__(
        self,
        tmdb_client: TmdbClient | None = None,
        tvdb_client: TvdbClient | None = None,
    ) -> None:
        self.tmdb_client = tmdb_client
        self.tvdb_client = tvdb_client

    def enrich(
        self,
        title: str,
        year: int | None,
        media_type: MediaType,
        scraped_poster_url: str | None = None,
    ) -> EnrichedMetadata:
        """Resolve posters, TMDB ratings, and TVDB scores without failing when APIs are off."""
        tmdb_data = (
            self.tmdb_client.lookup(title=title, year=year, media_type=media_type)
            if self.tmdb_client is not None
            else None
        )
        tvdb_data = (
            self.tvdb_client.lookup(title=title, year=year, media_type=media_type)
            if self.tvdb_client is not None
            else None
        )

        return EnrichedMetadata(
            poster_url=(
                scraped_poster_url
                or (tmdb_data.poster_url if tmdb_data else None)
                or (tvdb_data.poster_url if tvdb_data else None)
            ),
            backdrop_url=tmdb_data.backdrop_url if tmdb_data else None,
            genres=tmdb_data.genres if tmdb_data else None,
            director=tmdb_data.director if tmdb_data else None,
            streaming_provider=tmdb_data.streaming_provider if tmdb_data else None,
            tmdb_id=tmdb_data.tmdb_id if tmdb_data else None,
            tmdb_rating=tmdb_data.tmdb_rating if tmdb_data else None,
            tmdb_votes=tmdb_data.tmdb_votes if tmdb_data else None,
            tvdb_id=tvdb_data.tvdb_id if tvdb_data else None,
            tvdb_score=tvdb_data.tvdb_score if tvdb_data else None,
            popularity=tmdb_data.popularity if tmdb_data else None,
            overview=(
                (tmdb_data.overview if tmdb_data else None)
                or (tvdb_data.overview if tvdb_data else None)
            ),
        )
