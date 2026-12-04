"""MovieRulz source adapter supporting dynamic {year} category URLs."""

from __future__ import annotations

import hashlib
import re
from urllib.parse import urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup

from scraper.detail_page import DetailPageData, RawMagnetLink
from scraper.sources.base import SourceItem
from utils.helpers import parse_magnet_dn
from utils.logger import get_logger
from utils.normalize import clean_text

logger = get_logger("scraper.sources.movierulz")

_MOVIERULZ_ID_RE = re.compile(r"-(\d+)\.html(?:[?#].*)?$", re.IGNORECASE)
_PAGE_SUFFIX_RE = re.compile(r"/page/\d+/?$", re.IGNORECASE)


def _strip_page_suffix(url: str) -> str:
    """Remove any trailing /page/N segment from a category URL."""
    parsed = urlparse(url.strip())
    clean_path = _PAGE_SUFFIX_RE.sub("", parsed.path.rstrip("/"))
    return urlunparse(parsed._replace(path=clean_path, query="", fragment=""))


def normalize_movierulz_entry_url(url: str) -> str:
    """Normalize root mirror URLs to /category/telugu-featured and strip /page/N."""
    stripped = _strip_page_suffix(url)
    parsed = urlparse(stripped)
    if not parsed.path or parsed.path == "/":
        return urlunparse(parsed._replace(path="/category/telugu-featured"))
    return stripped


def _extract_next_page_url(
    html: str,
    current_url: str,
    base_category_url: str,
    next_page_num: int,
) -> str:
    """Resolve the next pagination page URL dynamically across mirror domains."""
    soup = BeautifulSoup(html, "html.parser")
    current_parsed = urlparse(current_url)
    target_suffix = f"/page/{next_page_num}"

    def _same_origin_url(raw_href: str) -> str:
        joined = urljoin(f"{current_url.rstrip('/')}/", raw_href.strip())
        parsed = urlparse(joined)
        if parsed.netloc and current_parsed.netloc and parsed.netloc != current_parsed.netloc:
            # Keep mirror domain consistent if page links still point at an older mirror host.
            parsed = parsed._replace(scheme=current_parsed.scheme, netloc=current_parsed.netloc)
        return urlunparse(parsed)

    for selector in ("a.next[href]", "a[rel='next'][href]", ".nav-previous a[href]"):
        anchor = soup.select_one(selector)
        if anchor and anchor.get("href"):
            candidate = _same_origin_url(str(anchor["href"]))
            if candidate.rstrip("/") != current_url.rstrip("/"):
                return candidate

    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"]).strip()
        label = clean_text(anchor.get_text(" ", strip=True)).lower()
        if href.rstrip("/").lower().endswith(target_suffix) or any(
            tok in label for tok in ("next", "older posts", "older entries")
        ):
            candidate = _same_origin_url(href)
            if target_suffix in candidate.lower() and candidate.rstrip("/") != current_url.rstrip("/"):
                return candidate

    clean_base = _strip_page_suffix(base_category_url).rstrip("/")
    return f"{clean_base}/page/{next_page_num}"


def extract_movierulz_id(url: str) -> str:
    """Extract numeric post ID from a MovieRulz URL, falling back to a stable URL hash."""
    match = _MOVIERULZ_ID_RE.search(url)
    if match:
        return match.group(1)
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]


def parse_movierulz_listing_html(
    html: str,
    category_url: str,
    priority: int = 2,
) -> list[SourceItem]:
    """Parse MovieRulz category page HTML into SourceItems from div.cont_display cards."""
    soup = BeautifulSoup(html, "html.parser")
    results: list[SourceItem] = []
    seen_ids: set[str] = set()

    for card in soup.select("div.cont_display"):
        anchor = card.find("a", href=True)
        if anchor is None:
            continue
        href = anchor["href"].strip()
        if not href or "/category/" in href.lower() or "/language/" in href.lower():
            continue

        full_url = urljoin(f"{category_url}/", href)
        post_id = extract_movierulz_id(full_url)
        if post_id in seen_ids:
            continue
        seen_ids.add(post_id)

        title_attr = clean_text(str(anchor.get("title") or ""))
        text_fallback = clean_text(card.get_text(" ", strip=True))
        preview_title = title_attr or text_fallback
        if not preview_title:
            continue

        results.append(
            SourceItem(
                source_name="movierulz",
                source_priority=priority,
                topic_id=post_id,
                scoped_topic_id=f"movierulz:{post_id}",
                url=full_url,
                section="recently_added",
                preview_title=preview_title,
            )
        )

    logger.info("MovieRulz extracted %d unique release URLs from %s", len(results), category_url)
    return results


def parse_movierulz_detail_html(html: str, url: str) -> DetailPageData:
    """Parse a MovieRulz release page into title, post text, poster URL, and magnets."""
    soup = BeautifulSoup(html, "html.parser")

    title_el = soup.select_one("h2.entry-title, h1.entry-title")
    title = clean_text(title_el.get_text(" ", strip=True)) if title_el else ""
    if not title and soup.title:
        title = clean_text(re.sub(r"\s*\|\s*MovieRulz.*$", "", soup.title.get_text(" ", strip=True), flags=re.IGNORECASE))

    content_el = soup.select_one("div.entry-content") or soup.find("article")
    content_text = clean_text(content_el.get_text(" ", strip=True)) if content_el else ""

    poster_url: str | None = None
    if content_el is not None:
        for img in content_el.find_all("img"):
            src = (img.get("data-src") or img.get("src") or "").strip()
            if src and not src.lower().endswith(".gif"):
                poster_url = urljoin(url, src)
                break

    raw_magnets: list[RawMagnetLink] = []
    seen_magnets: set[str] = set()
    search_root = content_el if content_el is not None else soup

    dn_parts: list[str] = []
    for anchor in search_root.find_all("a", href=True):
        href = anchor["href"].strip()
        if not href.lower().startswith("magnet:?"):
            continue
        if href in seen_magnets:
            continue
        seen_magnets.add(href)
        dn = clean_text(parse_magnet_dn(href))
        if dn:
            dn_parts.append(dn)
        anchor_label = clean_text(anchor.get_text(" ", strip=True))
        raw_magnets.append(RawMagnetLink(magnet=href, label=anchor_label, dn=dn))

    # Append magnet dn strings to post_text so Season-level titles inherit S01 EP (01-06) ranges.
    combined_post_text = clean_text(f"{content_text} {' '.join(dn_parts[:2])}")
    return DetailPageData(
        url=url,
        title=title,
        post_text=combined_post_text,
        poster_url=poster_url,
        raw_magnets=raw_magnets,
    )


class MovieRulzSource:
    """Source adapter for 5movierulz.* category listings with multi-page crawling."""

    def __init__(self, urls: list[str], priority: int = 2, max_pages: int = 5) -> None:
        self.name = "movierulz"
        self.urls = [normalize_movierulz_entry_url(u) for u in urls if u and u.strip()]
        self.priority = priority
        self.max_pages = max(1, max_pages)

    def fetch_listing(self, session: requests.Session, timeout: int) -> list[SourceItem]:
        """Fetch release links across up to max_pages pagination levels per category URL."""
        all_items: list[SourceItem] = []
        seen_ids: set[str] = set()

        for root_url in self.urls:
            page_url = root_url
            effective_base = root_url
            for page_num in range(1, self.max_pages + 1):
                logger.info("Phase 1 (movierulz p%d/%d): Fetching %s", page_num, self.max_pages, page_url)
                try:
                    response = session.get(page_url, timeout=timeout)
                    response.raise_for_status()
                except Exception as exc:
                    if page_num == 1:
                        raise
                    logger.info("MovieRulz pagination stopped on page %d (%s): %s", page_num, page_url, exc)
                    break

                effective_url = str(getattr(response, "url", "") or page_url)
                if page_num == 1:
                    effective_base = _strip_page_suffix(effective_url)

                page_items = parse_movierulz_listing_html(
                    response.text, category_url=effective_url, priority=self.priority
                )
                added_on_page = 0
                for item in page_items:
                    if item.scoped_topic_id not in seen_ids:
                        seen_ids.add(item.scoped_topic_id)
                        all_items.append(item)
                        added_on_page += 1

                if not page_items or added_on_page == 0 or page_num >= self.max_pages:
                    break

                next_url = _extract_next_page_url(
                    response.text,
                    current_url=effective_url,
                    base_category_url=effective_base,
                    next_page_num=page_num + 1,
                )
                if not next_url or next_url.rstrip("/") == effective_url.rstrip("/"):
                    break
                page_url = next_url

        return all_items

    def fetch_detail(self, session: requests.Session, url: str, timeout: int) -> DetailPageData:
        """Fetch and parse a MovieRulz release detail page."""
        response = session.get(url, timeout=timeout)
        response.raise_for_status()
        return parse_movierulz_detail_html(response.text, url=url)
