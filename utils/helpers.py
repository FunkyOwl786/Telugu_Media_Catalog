"""Shared HTTP, JSON state, magnet parsing, and URL helpers."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

_TOPIC_ID_RE = re.compile(r"/topic/(\d+)(?:-[^/?#]*)?", re.IGNORECASE)
_BTIH_RE = re.compile(r"urn:btih:([a-zA-Z0-9]+)", re.IGNORECASE)


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def extract_topic_id(url: str) -> str | None:
    """Extract numeric forum topic ID from a 1TamilMV topic URL."""
    match = _TOPIC_ID_RE.search(url)
    if match:
        return match.group(1)
    return None


def create_http_session(user_agent: str, max_retries: int = 3) -> requests.Session:
    """Create a configured requests.Session with retry/backoff policy."""
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }
    )
    retry = Retry(
        total=max_retries,
        connect=max_retries,
        read=max_retries,
        status=max_retries,
        backoff_factor=0.8,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET", "HEAD"}),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


def read_json_file(path: Path, default: Any) -> Any:
    """Read JSON from disk, returning a copy of default if missing or corrupted."""
    if not path.exists():
        return default
    try:
        content = path.read_text(encoding="utf-8").strip()
        if not content:
            return default
        return json.loads(content)
    except (OSError, json.JSONDecodeError):
        return default


def write_json_file(path: Path, data: Any) -> None:
    """Atomically write JSON data to disk using UTF-8 encoding."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f"{path.suffix}.tmp")
    tmp_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp_path.replace(path)


def append_unresolved_entry(path: Path, entry: dict[str, Any]) -> None:
    """Append an unresolved/error item to data/unresolved.json without duplicates by topic+reason."""
    items = read_json_file(path, default=[])
    if not isinstance(items, list):
        items = []
    entry_with_ts = {"timestamp": utc_now_iso(), **entry}
    # Replace prior unresolved entry with identical topic_id and reason to avoid unbounded growth.
    topic_id = entry_with_ts.get("topic_id")
    reason = entry_with_ts.get("reason")
    if topic_id is not None:
        items = [
            existing
            for existing in items
            if not (existing.get("topic_id") == topic_id and existing.get("reason") == reason)
        ]
    items.append(entry_with_ts)
    write_json_file(path, items)


def parse_magnet_dn(magnet_uri: str) -> str:
    """Extract the URL-decoded display name (dn) from a magnet URI."""
    parsed = urlparse(magnet_uri)
    params = parse_qs(parsed.query)
    dn_values = params.get("dn")
    if not dn_values:
        return ""
    return unquote(dn_values[0])


def format_byte_size(total_bytes: int) -> str | None:
    """Format a positive byte count into human-readable MB or GB text."""
    if total_bytes <= 0:
        return None
    gb = total_bytes / (1024**3)
    if gb >= 1.0:
        return f"{gb:.1f} GB"
    mb = total_bytes / (1024**2)
    return f"{mb:.0f} MB"


def parse_magnet_size(magnet_uri: str) -> str | None:
    """Extract human-readable file size from magnet 'xl' parameter when available."""
    parsed = urlparse(magnet_uri)
    xl_values = parse_qs(parsed.query).get("xl")
    if not xl_values:
        return None
    try:
        total_bytes = int(xl_values[0])
    except ValueError:
        return None
    return format_byte_size(total_bytes)


def parse_magnet_infohash(magnet_uri: str) -> str | None:
    """Extract lowercase BitTorrent infohash (btih) from a magnet URI."""
    match = _BTIH_RE.search(magnet_uri)
    if not match:
        return None
    return match.group(1).lower()


def parse_magnet_trackers(magnet_uri: str) -> list[str]:
    """Extract tracker announce URLs from a magnet URI as Stremio 'tracker:' sources."""
    parsed = urlparse(magnet_uri)
    params = parse_qs(parsed.query)
    trackers = [unquote(tr).strip() for tr in params.get("tr", []) if tr.strip()]
    return [f"tracker:{tr}" for tr in dict.fromkeys(trackers)]
