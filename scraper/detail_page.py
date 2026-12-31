"""Phase 2 scraper: fetch release detail page and extract title, poster, and magnet candidates."""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup, Tag

from utils.helpers import parse_magnet_dn
from utils.logger import get_logger
from utils.normalize import clean_text

logger = get_logger("scraper.detail_page")


@dataclass(frozen=True, slots=True)
class RawMagnetLink:
    """Raw magnet link paired with surrounding context label from the detail page."""

    magnet: str
    label: str
    dn: str


@dataclass(slots=True)
class DetailPageData:
    """Structured content extracted from a single topic detail page."""

    url: str
    title: str
    post_text: str
    poster_url: str | None = None
    raw_magnets: list[RawMagnetLink] = field(default_factory=list)
    torrent_urls: list[str] = field(default_factory=list)


def _extract_magnet_label(anchor: Tag) -> str:
    """Recover the release description associated with a magnet anchor tag."""
    # On 1TamilMV, each magnet button is typically preceded by a <strong> containing
    # the .torrent filename and/or a <strong> release header line.
    candidates: list[str] = []
    for prev in anchor.find_all_previous(["strong", "b", "p", "div"], limit=4):
        text = clean_text(prev.get_text(" ", strip=True))
        if not text:
            continue
        # Stop if we walked past into a huge container holding the whole post.
        if len(text) > 320:
            break
        if "telegram channel" in text.lower():
            break
        candidates.append(text)
        if any(tok in text.lower() for tok in ("1080p", "720p", "2160p", "4k", "x264", "x265", "hevc", "avc")):
            break

    return " | ".join(candidates)


def _extract_poster_url(soup: BeautifulSoup) -> str | None:
    """Extract TMDB poster image URL if embedded in the topic post."""
    for img in soup.select("div[data-role='commentContent'] img, article img"):
        src = (img.get("data-src") or img.get("src") or "").strip()
        if "image.tmdb.org" in src:
            return src
    return None


def parse_detail_page_html(html: str, url: str) -> DetailPageData:
    """Parse topic detail HTML into title, post text, poster URL, and magnet links."""
    soup = BeautifulSoup(html, "html.parser")

    h1 = soup.select_one("h1.ipsType_pageTitle") or soup.find("h1")
    title = clean_text(h1.get_text(" ", strip=True)) if h1 else ""
    if not title and soup.title:
        title = clean_text(soup.title.get_text(" ", strip=True))

    post_container = soup.select_one("div[data-role='commentContent']") or soup.find("article")
    post_text = clean_text(post_container.get_text(" ", strip=True)) if post_container else ""
    poster_url = _extract_poster_url(soup)

    raw_magnets: list[RawMagnetLink] = []
    seen_magnets: set[str] = set()
    torrent_urls: list[str] = []
    seen_torrents: set[str] = set()
    search_root = post_container if post_container is not None else soup

    for anchor in search_root.find_all("a", href=True):
        href = anchor["href"].strip()
        lower_href = href.lower()
        if lower_href.startswith("magnet:?"):
            if href in seen_magnets:
                continue
            seen_magnets.add(href)
            dn = clean_text(parse_magnet_dn(href))
            label = _extract_magnet_label(anchor)
            raw_magnets.append(RawMagnetLink(magnet=href, label=label, dn=dn))
            continue
        if "attachment.php" in lower_href or lower_href.endswith(".torrent"):
            abs_url = urljoin(url, href)
            if abs_url not in seen_torrents:
                seen_torrents.add(abs_url)
                torrent_urls.append(abs_url)

    return DetailPageData(
        url=url,
        title=title,
        post_text=post_text,
        poster_url=poster_url,
        raw_magnets=raw_magnets,
        torrent_urls=torrent_urls,
    )


def fetch_detail_page(
    session: requests.Session,
    url: str,
    timeout: int,
) -> DetailPageData:
    """Fetch a release topic page and extract structured metadata and magnets."""
    logger.debug("Phase 2: Fetching detail page %s", url)
    response = session.get(url, timeout=timeout)
    response.raise_for_status()
    return parse_detail_page_html(response.text, url=url)
