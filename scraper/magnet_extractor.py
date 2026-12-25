"""Magnet selection applying resolution support and x265-over-x264 codec preference."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from models.stream import RESOLUTION_DISPLAY_ORDER, Codec, Resolution
from scraper.detail_page import RawMagnetLink
from scraper.parser import extract_episodes
from utils.helpers import parse_magnet_infohash
from utils.normalize import detect_resolution, normalize_codec


@dataclass(frozen=True, slots=True)
class SelectedMagnet:
    """A magnet selected after resolution filtering and x265 codec preference."""

    resolution: Resolution
    codec: Codec
    magnet: str
    source_url: str
    episodes: tuple[tuple[int, int], ...] = field(default_factory=tuple)


def _codec_priority(codec: Codec) -> int:
    """Higher score wins when multiple codecs exist for the same resolution."""
    return 2 if codec == Codec.X265 else 1


def select_magnets(
    raw_magnets: list[RawMagnetLink],
    source_url: str,
    is_series: bool = False,
    *,
    keep_all_versions: bool = False,
) -> list[SelectedMagnet]:
    """Filter supported resolutions and return selected magnets.

    When keep_all_versions is True, preserves all distinct torrent versions per
    resolution (deduplicated by infohash/magnet) and sorts x265 before x264.
    When False, keeps at most one magnet per bucket preferring x265 over x264.
    """
    best_by_bucket: dict[tuple[Any, ...], SelectedMagnet] = {}
    order_index = {res: idx for idx, res in enumerate(RESOLUTION_DISPLAY_ORDER)}

    for raw in raw_magnets:
        combined_desc = f"{raw.dn} {raw.label}".strip()
        resolution = detect_resolution(combined_desc)
        if resolution is None:
            continue

        codec = normalize_codec(combined_desc)
        if codec is None:
            continue

        ep_scope: tuple[tuple[int, int], ...] = ()
        if is_series:
            # Prefer dn first because label may contain adjacent post text.
            eps = extract_episodes(raw.dn) or extract_episodes(raw.label)
            ep_scope = tuple(eps)

        candidate = SelectedMagnet(
            resolution=resolution,
            codec=codec,
            magnet=raw.magnet,
            source_url=source_url,
            episodes=ep_scope,
        )

        if keep_all_versions:
            unique_token = parse_magnet_infohash(raw.magnet) or raw.magnet
            bucket_key: tuple[Any, ...] = (ep_scope, resolution, unique_token)
            if bucket_key not in best_by_bucket:
                best_by_bucket[bucket_key] = candidate
        else:
            bucket_key = (ep_scope, resolution)
            existing = best_by_bucket.get(bucket_key)
            if existing is None or _codec_priority(candidate.codec) > _codec_priority(existing.codec):
                best_by_bucket[bucket_key] = candidate

    selected = list(best_by_bucket.values())
    selected.sort(
        key=lambda item: (
            item.episodes,
            order_index.get(item.resolution, 999),
            -_codec_priority(item.codec),
        )
    )
    return selected
