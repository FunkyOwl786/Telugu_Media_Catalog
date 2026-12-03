"""Base source adapter protocol for multi-website scraping."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import requests

from scraper.detail_page import DetailPageData


@dataclass(frozen=True, slots=True)
class SourceItem:
    """Normalized Phase 1 release pointer returned by any source adapter."""

    source_name: str
    source_priority: int
    topic_id: str
    scoped_topic_id: str
    url: str
    section: str
    preview_title: str


class BaseSource(Protocol):
    """Interface that any torrent/forum source website must implement."""

    name: str
    priority: int

    def fetch_listing(self, session: requests.Session, timeout: int) -> list[SourceItem]:
        """Phase 1: Return candidate release URLs from the source website."""

    def fetch_detail(self, session: requests.Session, url: str, timeout: int) -> DetailPageData:
        """Phase 2: Fetch and parse a single release detail page."""
