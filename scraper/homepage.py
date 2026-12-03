"""Phase 1 scraper: extract release URLs exclusively from TOP RELEASES THIS WEEK and RECENTLY ADDED."""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup, Tag

from utils.helpers import extract_topic_id
from utils.logger import get_logger
from utils.normalize import clean_text

logger = get_logger("scraper.homepage")

TARGET_SECTIONS: dict[str, str] = {
    "TOP RELEASES THIS WEEK": "top_releases",
    "RECENTLY ADDED": "recently_added",
}


@dataclass(frozen=True, slots=True)
class HomepageReleaseItem:
    """Release link discovered during Phase 1 homepage scan."""

    topic_id: str
    url: str
    section: str
    preview_title: str


def _match_target_section(header_text: str) -> str | None:
    """Return canonical section key if header matches one of the two allowed blocks."""
    upper_text = clean_text(header_text).upper()
    for heading, section_key in TARGET_SECTIONS.items():
        if heading in upper_text:
            return section_key
    return None


def _find_target_containers(soup: BeautifulSoup) -> list[tuple[str, Tag]]:
    """Locate only TOP RELEASES THIS WEEK and RECENTLY ADDED block containers."""
    matched: list[tuple[str, Tag]] = []
    seen_containers: set[int] = set()

    # Primary selector matching 1TamilMV IPS widget blocks.
    for container in soup.select("div.banger-container"):
        header = container.select_one("div.banger-header")
        if header is None:
            continue
        section_key = _match_target_section(header.get_text(" ", strip=True))
        if section_key is not None and id(container) not in seen_containers:
            seen_containers.add(id(container))
            matched.append((section_key, container))

    if matched:
        return matched

    # Defensive fallback if container class names change while headings stay intact.
    for header_tag in soup.find_all(["div", "h1", "h2", "h3", "h4", "span", "strong"]):
        section_key = _match_target_section(header_tag.get_text(" ", strip=True))
        if section_key is None:
            continue
        parent = header_tag.find_parent("div", class_="ipsWidget_inner") or header_tag.parent
        if parent is not None and id(parent) not in seen_containers:
            seen_containers.add(id(parent))
            matched.append((section_key, parent))

    return matched


def parse_homepage_html(html: str, base_url: str) -> list[HomepageReleaseItem]:
    """Parse homepage HTML and collect unique topic URLs from target blocks only."""
    soup = BeautifulSoup(html, "html.parser")
    containers = _find_target_containers(soup)

    if not containers:
        logger.warning("No target homepage blocks found (TOP RELEASES THIS WEEK / RECENTLY ADDED).")
        return []

    results: list[HomepageReleaseItem] = []
    seen_topic_ids: set[str] = set()

    for section_key, container in containers:
        for anchor in container.find_all("a", href=True):
            href = anchor["href"].strip()
            if "/forums/topic/" not in href.lower():
                continue

            full_url = urljoin(f"{base_url}/", href)
            topic_id = extract_topic_id(full_url)
            if not topic_id or topic_id in seen_topic_ids:
                continue

            seen_topic_ids.add(topic_id)
            anchor_text = clean_text(anchor.get_text(" ", strip=True))
            # Capture preceding inline <strong> prefix on the same row when anchor only holds specs.
            prefix_text = ""
            parent_strong = anchor.find_parent("strong")
            if parent_strong is not None:
                prev_sib = parent_strong.find_previous_sibling()
                if prev_sib is not None and prev_sib.name == "strong" and not prev_sib.find("a"):
                    prefix_text = clean_text(prev_sib.get_text(" ", strip=True))
            preview_title = clean_text(f"{prefix_text} {anchor_text}") if prefix_text else anchor_text
            results.append(
                HomepageReleaseItem(
                    topic_id=topic_id,
                    url=full_url,
                    section=section_key,
                    preview_title=preview_title,
                )
            )

    logger.info("Phase 1 extracted %d unique release URLs from homepage.", len(results))
    return results


def fetch_homepage_releases(
    session: requests.Session,
    base_url: str,
    timeout: int,
) -> list[HomepageReleaseItem]:
    """Fetch homepage and extract release URLs from allowed blocks."""
    logger.info("Phase 1: Fetching homepage %s", base_url)
    response = session.get(base_url, timeout=timeout)
    response.raise_for_status()
    return parse_homepage_html(response.text, base_url=base_url)
