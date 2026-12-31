"""Pydantic models for Stream / Magnet records."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class MediaType(StrEnum):
    """Supported media targets for streams."""

    MOVIE = "movie"
    SERIES = "series"
    EPISODE = "episode"


class Resolution(StrEnum):
    """Supported video resolutions."""

    UHD_2160P = "2160p"
    FHD_1080P = "1080p"
    HD_720P = "720p"


# Preferred display order mandated by project specification.
RESOLUTION_DISPLAY_ORDER: tuple[Resolution, ...] = (
    Resolution.FHD_1080P,
    Resolution.UHD_2160P,
    Resolution.HD_720P,
)

RESOLUTION_DISPLAY_LABELS: dict[str, str] = {
    Resolution.FHD_1080P.value: "1080p",
    Resolution.UHD_2160P.value: "4K",
    Resolution.HD_720P.value: "720p",
}


class Codec(StrEnum):
    """Normalized video codecs."""

    X265 = "x265"
    X264 = "x264"


class StreamCreate(BaseModel):
    """Input payload for storing a selected magnet stream."""

    media_type: MediaType
    media_id: int = Field(..., ge=1)
    resolution: Resolution
    codec: Codec
    magnet: str = Field(..., min_length=10)
    source_url: str = Field(..., min_length=1)
    source_name: str = Field(default="tamilmv")
    source_priority: int = Field(default=1, ge=1)
    seeders: int = Field(default=0, ge=0)
    leechers: int = Field(default=0, ge=0)
    file_idx: int | None = Field(default=None, ge=0)
    file_name: str | None = None
    file_size: int = Field(default=0, ge=0)

    @field_validator("magnet")
    @classmethod
    def validate_magnet(cls, value: str) -> str:
        """Ensure magnet link starts with magnet:?."""
        cleaned = value.strip()
        if not cleaned.lower().startswith("magnet:?"):
            raise ValueError("Invalid magnet URI; must begin with 'magnet:?'")
        return cleaned


class Stream(StreamCreate):
    """Persisted stream record."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    updated_at: datetime
