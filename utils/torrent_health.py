"""Lightweight BEP-15 UDP tracker scrape for magnet seeders/leechers health checks."""

from __future__ import annotations

import base64
import os
import random
import socket
import struct
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlparse

from utils.helpers import parse_magnet_infohash
from utils.logger import get_logger

logger = get_logger("utils.torrent_health")

_UDP_PROTOCOL_ID = 0x41727101980


@dataclass(frozen=True, slots=True)
class TorrentHealth:
    """Live swarm seeders and leechers count for a magnet link."""

    seeders: int = 0
    leechers: int = 0


def _decode_infohash_bytes(btih: str) -> bytes | None:
    """Decode a 40-char hex or 32-char base32 BitTorrent infohash into 20 raw bytes."""
    cleaned = btih.strip()
    if len(cleaned) == 40:
        try:
            return bytes.fromhex(cleaned)
        except ValueError:
            return None
    if len(cleaned) == 32:
        try:
            return base64.b32decode(cleaned.upper())
        except Exception:
            return None
    return None


def _scrape_udp_tracker(tracker_url: str, info_hash: bytes, timeout: float) -> TorrentHealth:
    """Query a single UDP tracker via BEP-15 connect + scrape."""
    parsed = urlparse(tracker_url)
    host = parsed.hostname
    port = parsed.port or 80
    if not host:
        return TorrentHealth()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        tx_connect = random.randint(0, 0xFFFFFFFF)
        connect_req = struct.pack(">QII", _UDP_PROTOCOL_ID, 0, tx_connect)
        sock.sendto(connect_req, (host, port))
        conn_resp, _ = sock.recvfrom(16)
        if len(conn_resp) < 16:
            return TorrentHealth()
        action, r_tx, conn_id = struct.unpack(">IIQ", conn_resp[:16])
        if action != 0 or r_tx != tx_connect:
            return TorrentHealth()

        tx_scrape = random.randint(0, 0xFFFFFFFF)
        scrape_req = struct.pack(">QII20s", conn_id, 2, tx_scrape, info_hash)
        sock.sendto(scrape_req, (host, port))
        scrape_resp, _ = sock.recvfrom(1024)
        if len(scrape_resp) < 20:
            return TorrentHealth()
        s_action, s_tx, seeders, _completed, leechers = struct.unpack(">IIIII", scrape_resp[:20])
        if s_action != 2 or s_tx != tx_scrape:
            return TorrentHealth()
        return TorrentHealth(seeders=max(0, int(seeders)), leechers=max(0, int(leechers)))
    except Exception:
        return TorrentHealth()
    finally:
        sock.close()


def check_magnet_health(magnet_uri: str, timeout: float = 2.5, max_trackers: int = 4) -> TorrentHealth:
    """Query UDP trackers in parallel and return the best seeders/leechers count."""
    btih = parse_magnet_infohash(magnet_uri)
    if not btih:
        return TorrentHealth()
    info_hash = _decode_infohash_bytes(btih)
    if info_hash is None:
        return TorrentHealth()

    parsed = urlparse(magnet_uri)
    params = parse_qs(parsed.query)
    udp_trackers = [
        unquote(tr).strip()
        for tr in params.get("tr", [])
        if unquote(tr).strip().lower().startswith("udp://")
    ][:max_trackers]

    if not udp_trackers:
        return TorrentHealth()

    best_seeders = 0
    best_leechers = 0
    with ThreadPoolExecutor(max_workers=len(udp_trackers)) as pool:
        futures = [
            pool.submit(_scrape_udp_tracker, tracker_url, info_hash, timeout)
            for tracker_url in udp_trackers
        ]
        for future in as_completed(futures):
            try:
                res = future.result()
                if res.seeders > best_seeders:
                    best_seeders = res.seeders
                if res.leechers > best_leechers:
                    best_leechers = res.leechers
            except Exception:
                continue

    return TorrentHealth(seeders=best_seeders, leechers=best_leechers)


def _announce_udp_tracker(
    tracker_url: str,
    info_hash: bytes,
    timeout: float,
    num_want: int = 25,
) -> list[tuple[str, int]]:
    """Query a single UDP tracker via BEP-15 connect + announce to obtain compact peers."""
    parsed = urlparse(tracker_url)
    host = parsed.hostname
    port = parsed.port or 80
    if not host:
        return []

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        tx_connect = random.randint(0, 0xFFFFFFFF)
        sock.sendto(struct.pack(">QII", _UDP_PROTOCOL_ID, 0, tx_connect), (host, port))
        conn_resp, _ = sock.recvfrom(16)
        if len(conn_resp) < 16:
            return []
        action, r_tx, conn_id = struct.unpack(">IIQ", conn_resp[:16])
        if action != 0 or r_tx != tx_connect:
            return []

        tx_ann = random.randint(0, 0xFFFFFFFF)
        peer_id = b"-TC0001-" + os.urandom(12)
        key = random.randint(0, 0xFFFFFFFF)
        ann_req = struct.pack(
            ">QII20s20sQQQIIIiH",
            conn_id,
            1,
            tx_ann,
            info_hash,
            peer_id,
            0,
            0,
            0,
            0,
            0,
            key,
            num_want,
            6881,
        )
        sock.sendto(ann_req, (host, port))
        ann_resp, _ = sock.recvfrom(4096)
        if len(ann_resp) < 20:
            return []
        a_action, a_tx = struct.unpack(">II", ann_resp[:8])
        if a_action != 1 or a_tx != tx_ann:
            return []

        peers: list[tuple[str, int]] = []
        raw_peers = ann_resp[20:]
        for offset in range(0, len(raw_peers) - (len(raw_peers) % 6), 6):
            ip_str = socket.inet_ntoa(raw_peers[offset : offset + 4])
            peer_port = struct.unpack(">H", raw_peers[offset + 4 : offset + 6])[0]
            if peer_port > 0:
                peers.append((ip_str, peer_port))
        return peers
    except Exception:
        return []
    finally:
        sock.close()


def fetch_udp_peers(
    magnet_uri: str,
    timeout: float = 2.5,
    max_trackers: int = 4,
) -> list[tuple[str, int]]:
    """Return unique (ip, port) swarm peers queried from UDP trackers in magnet_uri."""
    btih = parse_magnet_infohash(magnet_uri)
    if not btih:
        return []
    info_hash = _decode_infohash_bytes(btih)
    if info_hash is None:
        return []

    parsed = urlparse(magnet_uri)
    params = parse_qs(parsed.query)
    udp_trackers = [
        unquote(tr).strip()
        for tr in params.get("tr", [])
        if unquote(tr).strip().lower().startswith("udp://")
    ][:max_trackers]
    if not udp_trackers:
        return []

    seen: set[tuple[str, int]] = set()
    peers: list[tuple[str, int]] = []
    with ThreadPoolExecutor(max_workers=len(udp_trackers)) as pool:
        futures = [
            pool.submit(_announce_udp_tracker, tr_url, info_hash, timeout)
            for tr_url in udp_trackers
        ]
        for fut in as_completed(futures):
            try:
                for peer in fut.result():
                    if peer not in seen:
                        seen.add(peer)
                        peers.append(peer)
            except Exception:
                continue
    return peers
