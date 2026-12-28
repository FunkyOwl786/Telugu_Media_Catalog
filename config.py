"""Application configuration loaded from environment variables and .env."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator

BASE_DIR: Path = Path(__file__).resolve().parent


class Settings(BaseModel):
    """Typed application settings validated via Pydantic."""

    base_url: str = Field(default="https://www.1tamilmv.money")
    request_timeout: int = Field(default=20, ge=1, le=120)
    user_agent: str = Field(
        default=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        )
    )
    db_path: Path = Field(default=BASE_DIR / "data" / "catalog.db")
    scan_interval_seconds: int = Field(default=300, ge=10)
    request_delay_seconds: float = Field(default=0.5, ge=0.0)
    max_retries: int = Field(default=3, ge=0, le=10)
    log_level: str = Field(default="INFO")
    log_dir: Path = Field(default=BASE_DIR / "logs")
    state_file: Path = Field(default=BASE_DIR / "data" / "state.json")
    unresolved_file: Path = Field(default=BASE_DIR / "data" / "unresolved.json")
    cache_file: Path = Field(default=BASE_DIR / "data" / "cache.json")
    recent_days: int = Field(default=7, ge=1, le=365)
    catalog_page_size: int = Field(default=100, ge=1, le=500)
    addon_preferred_resolutions: tuple[str, ...] = Field(default=("1080p", "720p"))
    addon_max_streams: int = Field(default=0, ge=0)
    poster_overlay: bool = Field(default=True)
    poster_cache_dir: Path = Field(default=BASE_DIR / "data" / "posters_cache")
    logos_dir: Path = Field(default=BASE_DIR / "assets" / "logos")
    sources: tuple[str, ...] = Field(default=("tamilmv", "movierulz"))
    tamilmv_url: str = Field(default="")
    movierulz_url: str = Field(
        default="https://www.5movierulz.diamonds/category/telugu-featured"
    )
    movierulz_max_pages: int = Field(default=5, ge=1, le=50)
    preferred_pre_sources: tuple[str, ...] = Field(default=("tamilmv", "movierulz"))
    stream_priority_mode: str = Field(default="health")
    check_magnet_health: bool = Field(default=True)
    tracker_scrape_timeout: float = Field(default=2.5, ge=0.5, le=15.0)
    tmdb_api_key: str = Field(default="")
    tvdb_api_key: str = Field(default="")
    tvdb_pin: str = Field(default="")

    @field_validator("base_url")
    @classmethod
    def strip_trailing_slash(cls, value: str) -> str:
        """Ensure BASE_URL has no trailing slash for consistent URL joining."""
        return value.strip().rstrip("/")

    @field_validator("db_path", "log_dir", "state_file", "unresolved_file", "cache_file", "poster_cache_dir", "logos_dir", mode="before")
    @classmethod
    def resolve_relative_path(cls, value: str | Path) -> Path:
        """Resolve relative paths against the project root directory."""
        path = Path(value)
        return path if path.is_absolute() else (BASE_DIR / path).resolve()

    @field_validator("log_level")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        """Normalize logging level string."""
        return value.strip().upper()

    @field_validator("addon_preferred_resolutions", "sources", "preferred_pre_sources", mode="before")
    @classmethod
    def parse_csv_list(cls, value: str | tuple[str, ...] | list[str]) -> tuple[str, ...]:
        """Parse comma-separated list values from environment configuration."""
        if isinstance(value, str):
            return tuple(part.strip().lower() for part in value.split(",") if part.strip())
        return tuple(str(item).strip().lower() for item in value if str(item).strip())

    @field_validator("stream_priority_mode")
    @classmethod
    def validate_priority_mode(cls, value: str) -> str:
        """Validate stream priority mode ('health', 'codec', or 'source')."""
        cleaned = value.strip().lower()
        return cleaned if cleaned in {"health", "codec", "source"} else "health"

    def ensure_directories(self) -> None:
        """Create required data and log directories if they do not exist."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.unresolved_file.parent.mkdir(parents=True, exist_ok=True)
        self.cache_file.parent.mkdir(parents=True, exist_ok=True)
        self.poster_cache_dir.mkdir(parents=True, exist_ok=True)
        self.logos_dir.mkdir(parents=True, exist_ok=True)

    def resolve_source_urls(self, template: str, now_year: int | None = None) -> list[str]:
        """Expand {year}/{prev_year} placeholders and split comma-separated source URLs."""
        year = now_year or datetime.now(UTC).year
        urls: list[str] = []
        for raw in template.split(","):
            cleaned = raw.strip().rstrip("/")
            if not cleaned:
                continue
            resolved = cleaned.format(year=year, prev_year=year - 1)
            urls.append(resolved)
        return urls


def load_settings(env_file: Path | None = None) -> Settings:
    """Load settings from .env and process environment variables."""
    dotenv_path = env_file or (BASE_DIR / ".env")
    if dotenv_path.exists():
        load_dotenv(dotenv_path=dotenv_path, override=False)

    return Settings(
        base_url=os.getenv("BASE_URL", "https://www.1tamilmv.money"),
        request_timeout=int(os.getenv("REQUEST_TIMEOUT", "20")),
        user_agent=os.getenv(
            "USER_AGENT",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        ),
        db_path=os.getenv("DB_PATH", "data/catalog.db"),
        scan_interval_seconds=int(os.getenv("SCAN_INTERVAL_SECONDS", "300")),
        request_delay_seconds=float(os.getenv("REQUEST_DELAY_SECONDS", "0.5")),
        max_retries=int(os.getenv("MAX_RETRIES", "3")),
        log_level=os.getenv("LOG_LEVEL", "INFO"),
        log_dir=os.getenv("LOG_DIR", "logs"),
        state_file=os.getenv("STATE_FILE", "data/state.json"),
        unresolved_file=os.getenv("UNRESOLVED_FILE", "data/unresolved.json"),
        cache_file=os.getenv("CACHE_FILE", "data/cache.json"),
        recent_days=int(os.getenv("RECENT_DAYS", "7")),
        catalog_page_size=int(os.getenv("CATALOG_PAGE_SIZE", "100")),
        addon_preferred_resolutions=os.getenv("ADDON_PREFERRED_RESOLUTIONS", "1080p,720p"),
        addon_max_streams=int(os.getenv("ADDON_MAX_STREAMS", "0")),
        poster_overlay=os.getenv("POSTER_OVERLAY", "true").strip().lower() in {"1", "true", "yes", "on"},
        poster_cache_dir=os.getenv("POSTER_CACHE_DIR", "data/posters_cache"),
        logos_dir=os.getenv("LOGOS_DIR", "assets/logos"),
        sources=os.getenv("SOURCES", "tamilmv,movierulz"),
        tamilmv_url=os.getenv("TAMILMV_URL", ""),
        movierulz_url=os.getenv(
            "MOVIERULZ_URL",
            "https://www.5movierulz.diamonds/category/telugu-featured",
        ),
        movierulz_max_pages=int(os.getenv("MOVIERULZ_MAX_PAGES", "5")),
        preferred_pre_sources=os.getenv("PREFERRED_PRE_SOURCES", "tamilmv,movierulz"),
        stream_priority_mode=os.getenv("STREAM_PRIORITY_MODE", "health"),
        check_magnet_health=os.getenv("CHECK_MAGNET_HEALTH", "true").strip().lower() in {"1", "true", "yes", "on"},
        tracker_scrape_timeout=float(os.getenv("TRACKER_SCRAPE_TIMEOUT", "2.5")),
        tmdb_api_key=os.getenv("TMDB_API_KEY", ""),
        tvdb_api_key=os.getenv("TVDB_API_KEY", ""),
        tvdb_pin=os.getenv("TVDB_PIN", ""),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached singleton Settings instance."""
    settings = load_settings()
    settings.ensure_directories()
    return settings
