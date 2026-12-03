"""FastAPI application factory for future Stremio/Nuvio addon integration."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.catalog import router as catalog_router
from api.meta import router as meta_router
from api.poster import router as poster_router
from api.stream import router as stream_router
from config import Settings, get_settings
from database.db import DatabaseManager


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI Stremio-compatible addon service."""
    cfg = settings or get_settings()
    cfg.ensure_directories()

    application = FastAPI(
        title="Telugu Media Catalog Addon",
        version="1.0.0",
        description="Structured Telugu movie and series catalog API compatible with Stremio/Nuvio.",
    )
    application.state.settings = cfg
    application.state.db_manager = DatabaseManager(cfg.db_path)

    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["GET"],
        allow_headers=["*"],
    )

    @application.get("/health")
    def health_check() -> dict[str, str]:
        return {"status": "ok"}

    @application.get("/manifest.json")
    def addon_manifest() -> dict[str, object]:
        return {
            "id": "org.telugu.catalog",
            "version": "1.0.0",
            "name": "Telugu Media Catalog",
            "description": "Curated Telugu movies and series catalog with preferred x265 streams.",
            "resources": ["catalog", "meta", "stream"],
            "types": ["movie", "series"],
            "idPrefixes": ["MOV", "SER"],
            "catalogs": [
                {
                    "type": "movie",
                    "id": "telugu_recent",
                    "name": "Recently Added (Telugu)",
                    "posterShape": "poster",
                    "extra": [{"name": "skip"}],
                },
                {
                    "type": "series",
                    "id": "telugu_recent",
                    "name": "Recently Added (Telugu)",
                    "posterShape": "poster",
                    "extra": [{"name": "skip"}],
                },
                {
                    "type": "movie",
                    "id": "telugu_trending",
                    "name": "Trending Now (Telugu)",
                    "posterShape": "poster",
                    "extra": [{"name": "skip"}],
                },
                {
                    "type": "series",
                    "id": "telugu_trending",
                    "name": "Trending Now (Telugu)",
                    "posterShape": "poster",
                    "extra": [{"name": "skip"}],
                },
            ],
        }

    application.include_router(catalog_router)
    application.include_router(meta_router)
    application.include_router(poster_router)
    application.include_router(stream_router)
    return application


app = create_app()
