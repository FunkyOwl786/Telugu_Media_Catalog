"""Pydantic models for Episode records."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class EpisodeCreate(BaseModel):
    """Input payload for creating or looking up a series episode."""

    series_id: int = Field(..., ge=1)
    season: int = Field(..., ge=1, le=99)
    episode: int = Field(..., ge=1, le=9999)
    title: str = Field(..., min_length=1)
    thumbnail_url: str | None = None
    overview: str | None = None
    air_date: str | None = None


class Episode(EpisodeCreate):
    """Persisted episode record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime

    @property
    def code(self) -> str:
        """Return canonical episode code such as S03E06."""
        return f"S{self.season:02d}E{self.episode:02d}"
