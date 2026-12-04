"""1TamilMV source adapter and configured source registry."""

from __future__ import annotations

import requests

from config import Settings
from scraper.detail_page import DetailPageData, fetch_detail_page
from scraper.homepage import fetch_homepage_releases
from scraper.sources.base import BaseSource, SourceItem
from scraper.sources.movierulz import MovieRulzSource
from utils.logger import get_logger

logger = get_logger("scraper.sources")


class TamilMVSource:
    """Source adapter for 1tamilmv.* forum layout."""

    def __init__(self, base_url: str, priority: int = 1) -> None:
        self.name = "tamilmv"
        self.base_url = base_url
        self.priority = priority

    def fetch_listing(self, session: requests.Session, timeout: int) -> list[SourceItem]:
        """Fetch TOP RELEASES THIS WEEK and RECENTLY ADDED items from 1TamilMV."""
        raw_items = fetch_homepage_releases(session=session, base_url=self.base_url, timeout=timeout)
        return [
            SourceItem(
                source_name=self.name,
                source_priority=self.priority,
                topic_id=item.topic_id,
                # Keep original numeric topic_id for primary 'tamilmv' so existing
                # processed_topics rows in catalog.db remain backward-compatible.
                scoped_topic_id=item.topic_id,
                url=item.url,
                section=item.section,
                preview_title=item.preview_title,
            )
            for item in raw_items
        ]

    def fetch_detail(self, session: requests.Session, url: str, timeout: int) -> DetailPageData:
        """Fetch and parse a 1TamilMV release topic page."""
        return fetch_detail_page(session=session, url=url, timeout=timeout)


def build_sources(settings: Settings) -> list[BaseSource]:
    """Instantiate configured source adapters in priority order (1 = highest)."""
    registry: list[BaseSource] = []
    for priority_idx, source_key in enumerate(settings.sources, start=1):
        key = source_key.strip().lower()
        if key == "tamilmv":
            urls = settings.resolve_source_urls(settings.tamilmv_url or settings.base_url)
            if urls:
                registry.append(TamilMVSource(base_url=urls[0], priority=priority_idx))
        elif key == "movierulz":
            urls = settings.resolve_source_urls(settings.movierulz_url)
            if urls:
                registry.append(
                    MovieRulzSource(
                        urls=urls,
                        priority=priority_idx,
                        max_pages=getattr(settings, "movierulz_max_pages", 5),
                    )
                )
        else:
            logger.warning("Unknown source '%s' in SOURCES config; skipping.", source_key)

    if not registry:
        registry.append(TamilMVSource(base_url=settings.base_url, priority=1))
    return registry
