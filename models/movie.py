"""Pydantic models for Movie records."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class MediaStatus(StrEnum):
    """Release lifecycle classification."""

    PRE_RELEASE = "pre-release"
    RELEASED = "released"


class MovieCreate(BaseModel):
    """Input payload for creating or updating a movie."""

    title: str = Field(..., min_length=1)
    year: int | None = Field(default=None, ge=1900, le=2050)
    status: MediaStatus
    poster_url: str | None = None
    backdrop_url: str | None = None
    genres: str | None = None
    director: str | None = None
    streaming_provider: str | None = None
    source_name: str = Field(default="tamilmv")
    source_priority: int = Field(default=1, ge=1)
    tmdb_id: int | None = None
    tmdb_rating: float | None = Field(default=None, ge=0.0, le=10.0)
    tmdb_votes: int | None = Field(default=None, ge=0)
    tvdb_id: int | None = None
    tvdb_score: float | None = Field(default=None, ge=0.0)
    popularity: float | None = Field(default=None, ge=0.0)
    trending_rank: int | None = Field(default=None, ge=1)
    source_section: str | None = None
    imdb_id: str | None = None
    overview: str | None = None


class Movie(MovieCreate):
    """Persisted movie record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    updated_at: datetime

    @property
    def catalog_id(self) -> str:
        """Return Stremio/dashboard formatted identifier (e.g., MOV0124)."""
        return f"MOV{self.id:04d}"
