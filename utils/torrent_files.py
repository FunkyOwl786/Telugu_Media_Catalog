"""Pure-Python .torrent bencode parser and BEP-9 ut_metadata resolver for episode fileIdx mapping."""

from __future__ import annotations

import hashlib
import math
import os
import posixpath
import socket
import struct
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

import requests

from scraper.parser import extract_episodes
from utils.helpers import parse_magnet_infohash, read_json_file, write_json_file
from utils.logger import get_logger
from utils.torrent_health import _decode_infohash_bytes, fetch_udp_peers

logger = get_logger("utils.torrent_files")

_VIDEO_EXTENSIONS: tuple[str, ...] = (
    ".mkv",
    ".mp4",
    ".avi",
    ".mov",
    ".m4v",
    ".webm",
    ".ts",
    ".flv",
    ".wmv",
)
_BT_HANDSHAKE_RESERVED = b"\x00\x00\x00\x00\x00\x10\x00\x00"  # BEP-10 extension bit
_PIECE_SIZE = 16384
_MAX_METADATA_SIZE = 10 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class TorrentFileEntry:
    """Single video file entry inside a multi-file or single-file torrent."""

    file_idx: int
    path: str
    name: str
    size: int
    episodes: tuple[tuple[int, int], ...]


def bencode_encode(value: Any) -> bytes:
    """Minimal canonical bencode encoder for BEP-10/BEP-9 extension messages."""
    if isinstance(value, int):
        return f"i{value}e".encode("ascii")
    if isinstance(value, bytes):
        return f"{len(value)}:".encode("ascii") + value
    if isinstance(value, str):
        raw = value.encode("utf-8")
        return f"{len(raw)}:".encode("ascii") + raw
    if isinstance(value, (list, tuple)):
        return b"l" + b"".join(bencode_encode(v) for v in value) + b"e"
    if isinstance(value, dict):
        items: list[tuple[bytes, Any]] = []
        for k, v in value.items():
            bk = k if isinstance(k, bytes) else str(k).encode("utf-8")
            items.append((bk, v))
        items.sort(key=lambda pair: pair[0])
        return b"d" + b"".join(bencode_encode(k) + bencode_encode(v) for k, v in items) + b"e"
    raise TypeError(f"Unsupported bencode type: {type(value)!r}")


def _bdecode_next(
    data: bytes,
    idx: int = 0,
    capture_info: list[bytes] | None = None,
) -> tuple[Any, int]:
    """Decode one bencoded value starting at idx, optionally capturing top-level b'info' bytes."""
    if idx >= len(data):
        raise ValueError("Unexpected end of bencoded data")
    marker = data[idx : idx + 1]
    if marker == b"i":
        end = data.index(b"e", idx + 1)
        return int(data[idx + 1 : end]), end + 1
    if marker == b"l":
        items: list[Any] = []
        cur = idx + 1
        while data[cur : cur + 1] != b"e":
            val, cur = _bdecode_next(data, cur, capture_info=None)
            items.append(val)
        return items, cur + 1
    if marker == b"d":
        out: dict[bytes, Any] = {}
        cur = idx + 1
        while data[cur : cur + 1] != b"e":
            key, cur = _bdecode_next(data, cur, capture_info=None)
            val_start = cur
            val, cur = _bdecode_next(data, cur, capture_info=None)
            if capture_info is not None and key == b"info" and not capture_info:
                capture_info.append(data[val_start:cur])
            out[key] = val
        return out, cur + 1
    colon = data.index(b":", idx)
    length = int(data[idx:colon])
    start = colon + 1
    end = start + length
    if end > len(data):
        raise ValueError("Truncated bencoded byte string")
    return data[start:end], end


def bdecode_with_info_bytes(data: bytes) -> tuple[Any, bytes | None]:
    """Decode a bencoded payload and return (obj, raw_info_dict_bytes_if_present)."""
    captured: list[bytes] = []
    obj, _ = _bdecode_next(data, 0, capture_info=captured)
    return obj, (captured[0] if captured else None)


def _is_video_entry(path: str, size: int) -> bool:
    """Return True if a torrent path represents a real episode video (not .pad/sample)."""
    normalized = path.replace("\\", "/").strip()
    lower = normalized.lower()
    if "/.pad/" in f"/{lower}" or lower.startswith(".pad/"):
        return False
    base = posixpath.basename(lower)
    if not any(base.endswith(ext) for ext in _VIDEO_EXTENSIONS):
        return False
    if "sample" in base and size < 100 * 1024 * 1024:
        return False
    return True


def extract_video_files_from_info(info: dict[bytes, Any]) -> list[TorrentFileEntry]:
    """Extract video files with exact 0-based file_idx from a decoded torrent info dict."""
    entries: list[TorrentFileEntry] = []
    raw_files = info.get(b"files")

    if isinstance(raw_files, list):
        for file_idx, entry in enumerate(raw_files):
            if not isinstance(entry, dict):
                continue
            parts = entry.get(b"path") or entry.get(b"path.utf-8") or []
            if not isinstance(parts, list) or not parts:
                continue
            rel_path = "/".join(
                p.decode("utf-8", "replace") if isinstance(p, bytes) else str(p)
                for p in parts
            )
            size = int(entry.get(b"length") or 0)
            if not _is_video_entry(rel_path, size):
                continue
            name = posixpath.basename(rel_path)
            eps = tuple(extract_episodes(name) or extract_episodes(rel_path))
            entries.append(
                TorrentFileEntry(
                    file_idx=file_idx,
                    path=rel_path,
                    name=name,
                    size=size,
                    episodes=eps,
                )
            )
        return entries

    raw_name = info.get(b"name") or info.get(b"name.utf-8")
    if raw_name:
        name = raw_name.decode("utf-8", "replace") if isinstance(raw_name, bytes) else str(raw_name)
        size = int(info.get(b"length") or 0)
        if _is_video_entry(name, size):
            eps = tuple(extract_episodes(name))
            entries.append(
                TorrentFileEntry(
                    file_idx=0,
                    path=name,
                    name=posixpath.basename(name),
                    size=size,
                    episodes=eps,
                )
            )
    return entries


def parse_torrent_bytes(raw_bytes: bytes) -> tuple[str, list[TorrentFileEntry]] | None:
    """Parse raw .torrent bytes into (lowercase_v1_infohash, video_file_entries)."""
    try:
        meta, raw_info = bdecode_with_info_bytes(raw_bytes)
    except Exception:
        return None
    if not isinstance(meta, dict) or raw_info is None:
        return None
    info = meta.get(b"info")
    if not isinstance(info, dict):
        return None
    infohash = hashlib.sha1(raw_info).hexdigest().lower()
    return infohash, extract_video_files_from_info(info)


def _recv_exact(sock: socket.socket, nbytes: int) -> bytes:
    """Read exactly nbytes from TCP socket or raise EOFError."""
    buf = bytearray()
    while len(buf) < nbytes:
        chunk = sock.recv(nbytes - len(buf))
        if not chunk:
            raise EOFError("Peer closed connection")
        buf.extend(chunk)
    return bytes(buf)


def _fetch_info_from_peer(
    peer: tuple[str, int],
    info_hash: bytes,
    timeout: float = 3.5,
) -> bytes | None:
    """Fetch raw bencoded info dictionary from one BitTorrent peer via BEP-10 + BEP-9."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(peer)
        peer_id = b"-TC0001-" + os.urandom(12)
        handshake = b"\x13BitTorrent protocol" + _BT_HANDSHAKE_RESERVED + info_hash + peer_id
        sock.sendall(handshake)

        resp_hs = _recv_exact(sock, 68)
        if resp_hs[:20] != b"\x13BitTorrent protocol" or resp_hs[28:48] != info_hash:
            return None
        if not (resp_hs[25] & 0x10):
            return None

        ext_hs_payload = bencode_encode({"m": {"ut_metadata": 1}})
        ext_hs_msg = struct.pack(">IBB", 2 + len(ext_hs_payload), 20, 0) + ext_hs_payload
        sock.sendall(ext_hs_msg)

        ut_metadata_id: int | None = None
        metadata_size: int | None = None
        pieces: dict[int, bytes] = {}
        expected_pieces: int | None = None
        requests_sent = False

        for _ in range(64):
            raw_len = _recv_exact(sock, 4)
            msg_len = struct.unpack(">I", raw_len)[0]
            if msg_len == 0:
                continue
            if msg_len > 256 * 1024:
                return None
            body = _recv_exact(sock, msg_len)
            msg_id = body[0]
            if msg_id != 20 or len(body) < 2:
                continue
            ext_id = body[1]
            ext_body = body[2:]

            if ext_id == 0:
                hs_dict, _ = bdecode_with_info_bytes(ext_body)
                if not isinstance(hs_dict, dict):
                    return None
                m_dict = hs_dict.get(b"m") or {}
                ut_id = m_dict.get(b"ut_metadata")
                raw_size = hs_dict.get(b"metadata_size")
                if not isinstance(ut_id, int) or not isinstance(raw_size, int):
                    return None
                if raw_size <= 0 or raw_size > _MAX_METADATA_SIZE:
                    return None
                ut_metadata_id = ut_id
                metadata_size = raw_size
                expected_pieces = math.ceil(metadata_size / _PIECE_SIZE)
                if not requests_sent:
                    for piece_idx in range(expected_pieces):
                        req_payload = bencode_encode({"msg_type": 0, "piece": piece_idx})
                        req_msg = struct.pack(">IBB", 2 + len(req_payload), 20, ut_metadata_id) + req_payload
                        sock.sendall(req_msg)
                    requests_sent = True

            elif ext_id == 1 and ut_metadata_id is not None:
                # Decode prefix header dictionary and extract trailing piece payload.
                hdr, offset = _bdecode_next(ext_body, 0)
                if not isinstance(hdr, dict):
                    continue
                msg_type = hdr.get(b"msg_type")
                piece_idx = hdr.get(b"piece")
                if msg_type == 2:  # reject
                    return None
                if msg_type == 1 and isinstance(piece_idx, int):
                    pieces[piece_idx] = ext_body[offset:]
                    if expected_pieces is not None and len(pieces) >= expected_pieces:
                        full = b"".join(pieces[i] for i in range(expected_pieces) if i in pieces)
                        if metadata_size is not None and len(full) == metadata_size:
                            if hashlib.sha1(full).digest() == info_hash:
                                return full
                        return None
        return None
    except Exception:
        return None
    finally:
        sock.close()


def fetch_metadata_via_bep9(
    magnet_uri: str,
    timeout: float = 3.5,
    max_peers: int = 8,
) -> list[TorrentFileEntry]:
    """Fetch torrent video file list directly from swarm peers using BEP-15 + BEP-9."""
    btih = parse_magnet_infohash(magnet_uri)
    if not btih:
        return []
    info_hash = _decode_infohash_bytes(btih)
    if info_hash is None:
        return []

    peers = fetch_udp_peers(magnet_uri, timeout=min(timeout, 2.5))[:max_peers]
    if not peers:
        return []

    with ThreadPoolExecutor(max_workers=min(len(peers), 6)) as pool:
        futures = [pool.submit(_fetch_info_from_peer, p, info_hash, timeout) for p in peers]
        for fut in as_completed(futures):
            try:
                raw_info = fut.result()
            except Exception:
                continue
            if raw_info is None:
                continue
            try:
                info, _ = bdecode_with_info_bytes(raw_info)
            except Exception:
                continue
            if isinstance(info, dict):
                return extract_video_files_from_info(info)
    return []


def _fetch_one_torrent_attachment(
    raw_url: str,
    src_scheme: str,
    src_netloc: str,
    session: requests.Session,
    timeout: int,
) -> tuple[str, list[TorrentFileEntry]] | None:
    """Download and decode a single .torrent attachment URL, rewriting retired mirror hosts."""
    candidates = [raw_url]
    t_parsed = urlparse(raw_url)
    # Prefer the active mirror host if the forum link hardcodes a retired domain (e.g. .ch -> .money).
    if src_netloc and t_parsed.netloc and t_parsed.netloc != src_netloc:
        rewritten = urlunparse(t_parsed._replace(scheme=src_scheme, netloc=src_netloc))
        candidates = [rewritten, raw_url]

    for candidate_url in candidates:
        try:
            resp = session.get(candidate_url, timeout=timeout)
            if resp.status_code != 200 or not resp.content.startswith(b"d"):
                continue
            parsed = parse_torrent_bytes(resp.content)
            if parsed is not None:
                return parsed
        except Exception as exc:
            logger.debug("Attachment .torrent fetch failed (%s): %s", candidate_url, exc)
    return None


def serialize_torrent_entries(entries: list[TorrentFileEntry]) -> list[dict[str, Any]]:
    """Serialize TorrentFileEntry list for JSON caching."""
    return [
        {
            "file_idx": e.file_idx,
            "path": e.path,
            "name": e.name,
            "size": e.size,
            "episodes": [list(ep) for ep in e.episodes],
        }
        for e in entries
    ]


def deserialize_torrent_entries(raw_items: list[dict[str, Any]]) -> list[TorrentFileEntry]:
    """Restore TorrentFileEntry list from JSON cache."""
    entries: list[TorrentFileEntry] = []
    for item in raw_items:
        eps = tuple((int(pair[0]), int(pair[1])) for pair in item.get("episodes") or () if len(pair) == 2)
        entries.append(
            TorrentFileEntry(
                file_idx=int(item["file_idx"]),
                path=str(item["path"]),
                name=str(item["name"]),
                size=int(item.get("size") or 0),
                episodes=eps,
            )
        )
    return entries


def fetch_torrent_attachments_map(
    torrent_urls: list[str],
    source_url: str,
    session: requests.Session,
    timeout: int = 15,
    target_hashes: set[str] | None = None,
) -> dict[str, list[TorrentFileEntry]]:
    """Download .torrent attachments concurrently and index by lowercase v1 infoHash."""
    result: dict[str, list[TorrentFileEntry]] = {}
    if not torrent_urls:
        return result

    src_parsed = urlparse(source_url)
    remaining_targets = set(target_hashes) if target_hashes else None

    with ThreadPoolExecutor(max_workers=min(6, len(torrent_urls))) as pool:
        futures = [
            pool.submit(
                _fetch_one_torrent_attachment,
                raw_url,
                src_parsed.scheme or "https",
                src_parsed.netloc,
                session,
                timeout,
            )
            for raw_url in torrent_urls
        ]
        for fut in as_completed(futures):
            try:
                parsed = fut.result()
            except Exception:
                continue
            if parsed is None:
                continue
            ih, entries = parsed
            result[ih] = entries
            if remaining_targets is not None:
                remaining_targets.discard(ih)
                if not remaining_targets:
                    for pending in futures:
                        pending.cancel()
                    break
    return result


def resolve_series_files_for_magnets(
    magnets: list[str],
    source_url: str,
    torrent_urls: list[str],
    session: requests.Session | None = None,
    timeout: int = 15,
    enable_bep9_fallback: bool = True,
    cache_file: Path | None = None,
) -> dict[str, list[TorrentFileEntry]]:
    """Resolve infoHash -> TorrentFileEntry list via cache, .torrent attachments, then BEP-9 peers."""
    resolved: dict[str, list[TorrentFileEntry]] = {}
    magnet_hashes: dict[str, str] = {}
    for magnet_uri in magnets:
        ih = parse_magnet_infohash(magnet_uri)
        if ih:
            magnet_hashes[magnet_uri] = ih

    cache_payload: dict[str, Any] = {}
    tf_cache: dict[str, Any] = {}
    if cache_file is not None:
        cache_payload = read_json_file(
            cache_file,
            default={"tmdb": {}, "tvdb": {}, "tmdb_details": {}, "tmdb_seasons": {}, "torrent_files": {}},
        )
        tf_cache = cache_payload.setdefault("torrent_files", {})
        for ih in set(magnet_hashes.values()):
            cached_list = tf_cache.get(ih)
            if isinstance(cached_list, list) and cached_list:
                resolved[ih] = deserialize_torrent_entries(cached_list)

    needed_hashes = {ih for ih in magnet_hashes.values() if ih not in resolved}
    if not needed_hashes:
        return resolved

    cache_dirty = False
    if session is not None and torrent_urls:
        fetched = fetch_torrent_attachments_map(
            torrent_urls=torrent_urls,
            source_url=source_url,
            session=session,
            timeout=timeout,
            target_hashes=needed_hashes,
        )
        for ih, entries in fetched.items():
            resolved[ih] = entries
            if cache_file is not None and entries:
                tf_cache[ih] = serialize_torrent_entries(entries)
                cache_dirty = True

    if enable_bep9_fallback:
        unresolved_magnets = [
            m for m, ih in magnet_hashes.items() if ih not in resolved
        ]
        if unresolved_magnets:
            bep9_timeout = min(float(timeout), 3.5)
            with ThreadPoolExecutor(max_workers=min(4, len(unresolved_magnets))) as pool:
                future_map = {
                    pool.submit(fetch_metadata_via_bep9, m, bep9_timeout): ih
                    for m, ih in ((m, magnet_hashes[m]) for m in unresolved_magnets)
                }
                for fut in as_completed(future_map):
                    ih = future_map[fut]
                    try:
                        entries = fut.result()
                    except Exception:
                        continue
                    if entries:
                        resolved[ih] = entries
                        if cache_file is not None:
                            tf_cache[ih] = serialize_torrent_entries(entries)
                            cache_dirty = True

    if cache_file is not None and cache_dirty:
        write_json_file(cache_file, cache_payload)
    return resolved


def match_episode_file(
    entries: list[TorrentFileEntry],
    season: int,
    episode: int,
) -> TorrentFileEntry | None:
    """Find the best matching video file entry inside a torrent for (season, episode)."""
    exact_matches = [e for e in entries if (season, episode) in e.episodes]
    if exact_matches:
        return max(exact_matches, key=lambda e: e.size)

    # Single-file torrent fallback when filename lacks explicit SxxEyy token.
    if len(entries) == 1 and not entries[0].episodes:
        return entries[0]

    return None
