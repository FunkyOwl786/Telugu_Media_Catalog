"""Screenshot-style landscape and poster tile overlay renderer using Pillow."""

from __future__ import annotations

import math
import re
from io import BytesIO
from pathlib import Path
from typing import Literal

import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps

from metadata.logos import get_badge_logo, resolve_logo_key
from models.movie import MediaStatus
from utils.logger import get_logger
from utils.normalize import format_release_tag

logger = get_logger("metadata.poster_overlay")

# Bump whenever typography, layout spacing, or scrim geometry changes so /catalog ?v= refreshes.
OVERLAY_VERSION = "2"

_FONT_CANDIDATES: tuple[str, ...] = (
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\seguisb.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)

_PROVIDER_COLORS: dict[str, tuple[int, int, int, int]] = {
    "netflix": (229, 9, 20, 240),
    "prime video": (0, 168, 225, 235),
    "jiohotstar": (29, 78, 216, 235),
    "hotstar": (29, 78, 216, 235),
    "aha": (234, 88, 12, 240),
    "zee5": (126, 34, 206, 235),
    "sonyliv": (30, 41, 59, 238),
    "sun nxt": (217, 70, 239, 230),
    "etv win": (220, 38, 38, 235),
    "apple tv+": (30, 41, 59, 238),
    "jiocinema": (219, 39, 119, 235),
    "hoichoi": (225, 29, 72, 235),
}


def _load_bold_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load a bold TrueType font if available, falling back to Pillow's built-in font."""
    for font_path in _FONT_CANDIDATES:
        if Path(font_path).exists():
            try:
                return ImageFont.truetype(font_path, size=size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _draw_star(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    outer_r: float,
    fill: tuple[int, int, int, int],
) -> None:
    """Draw a crisp 5-point vector star polygon centered at (cx, cy)."""
    inner_r = outer_r * 0.42
    points: list[tuple[float, float]] = []
    for idx in range(10):
        angle = math.radians(-90 + idx * 36)
        radius = outer_r if idx % 2 == 0 else inner_r
        points.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
    draw.polygon(points, fill=fill)


def _create_fallback_image(title: str, width: int, height: int) -> Image.Image:
    """Create a dark slate placeholder tile when remote artwork is unavailable."""
    img = Image.new("RGBA", (width, height), (18, 24, 38, 255))
    draw = ImageDraw.Draw(img)
    font = _load_bold_font(26 if width >= 700 else 24)
    words = title.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        bbox = draw.textbbox((0, 0), candidate, font=font)
        if bbox[2] - bbox[0] <= width - 80:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)

    line_height = 34
    start_y = max(24, (height - len(lines) * line_height) // 2)
    for idx, line in enumerate(lines[:5]):
        bbox = draw.textbbox((0, 0), line, font=font)
        text_w = bbox[2] - bbox[0]
        x = (width - text_w) * 0.62 if width >= 700 else (width - text_w) / 2
        draw.text((x, start_y + idx * line_height), line, fill=(203, 213, 225, 255), font=font)
    return img


def _apply_left_scrim(base: Image.Image, max_alpha: int = 215, reach_ratio: float = 0.56) -> Image.Image:
    """Composite a smooth horizontal dark gradient on the left side of landscape cards."""
    width, height = base.size
    scrim_w = max(1, int(width * reach_ratio))
    grad = Image.new("L", (width, 1), 0)
    for x in range(scrim_w):
        t = 1.0 - (x / scrim_w)
        alpha = int(max_alpha * (t ** 1.45))
        grad.putpixel((x, 0), alpha)
    alpha_mask = grad.resize((width, height))
    black_layer = Image.new("RGBA", (width, height), (8, 12, 20, 255))
    black_layer.putalpha(alpha_mask)
    return Image.alpha_composite(base, black_layer)


def _apply_bottom_scrim(base: Image.Image, max_alpha: int = 230, start_ratio: float = 0.42) -> Image.Image:
    """Composite a smooth vertical dark gradient on the lower half of vertical posters."""
    width, height = base.size
    start_y = int(height * start_ratio)
    grad = Image.new("L", (1, height), 0)
    span = max(1, height - start_y)
    for y in range(start_y, height):
        t = (y - start_y) / span
        alpha = int(max_alpha * (t ** 1.3))
        grad.putpixel((0, y), alpha)
    alpha_mask = grad.resize((width, height))
    black_layer = Image.new("RGBA", (width, height), (8, 12, 20, 255))
    black_layer.putalpha(alpha_mask)
    return Image.alpha_composite(base, black_layer)


def _resolve_badge(
    status: MediaStatus,
    quality_label: str,
    streaming_provider: str | None,
) -> tuple[str, tuple[int, int, int, int]]:
    """Choose bottom-left badge label and color: PRE -> streaming provider -> FHD/HD."""
    if status == MediaStatus.PRE_RELEASE:
        return "PRE", (217, 119, 6, 238)

    if streaming_provider:
        label = streaming_provider.strip()
        color = _PROVIDER_COLORS.get(label.lower(), (13, 148, 136, 235))
        return label.upper(), color

    if quality_label == "FHD":
        return "FHD", (13, 148, 136, 235)
    return "HD", (51, 65, 85, 235)


def _safe_cache_token(text: str) -> str:
    """Sanitize a string for safe Windows cache filenames."""
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", text).strip("_") or "none"


def render_poster_with_overlay(
    *,
    catalog_id: str,
    title: str,
    year: int | None,
    status: MediaStatus,
    quality_label: str,
    tmdb_rating: float | None,
    genres: str | None,
    streaming_provider: str | None,
    poster_url: str | None,
    backdrop_url: str | None = None,
    shape: Literal["poster", "landscape"] = "poster",
    rank: int | None = None,
    cache_dir: Path,
    logos_dir: Path | None = None,
    session: requests.Session | None = None,
    timeout: int = 10,
) -> bytes:
    """Render and cache a JPEG tile with genre, year, star rating, rank, and colorful badge logo."""
    badge_label, _badge_color = _resolve_badge(status, quality_label, streaming_provider)
    has_rating = tmdb_rating is not None and tmdb_rating > 0
    rating_str = f"{tmdb_rating:.1f}" if has_rating else "none"
    primary_genre = (
        genres.split(",")[0].strip().upper()
        if genres and genres.strip()
        else ""
    )
    year_str = str(year) if year is not None else "none"
    rank_key = str(rank) if rank is not None else "0"

    resolved_logos_dir = logos_dir or (cache_dir.parent.parent / "assets" / "logos")
    logo_asset_path = resolved_logos_dir / f"{resolve_logo_key(badge_label)}.png"

    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_name = (
        f"{catalog_id}_{shape}_r{rank_key}_{_safe_cache_token(badge_label)}"
        f"_{rating_str}_{year_str}_{_safe_cache_token(primary_genre)}.jpg"
    )
    cache_path = cache_dir / cache_name
    if cache_path.exists():
        # Re-render automatically if the matching badge PNG was updated more recently than the cached JPEG.
        if not logo_asset_path.exists() or cache_path.stat().st_mtime_ns >= logo_asset_path.stat().st_mtime_ns:
            return cache_path.read_bytes()

    target_w, target_h = (780, 439) if shape == "landscape" else (500, 750)
    image_candidates = (
        [backdrop_url, poster_url] if shape == "landscape" else [poster_url, backdrop_url]
    )

    base_img: Image.Image | None = None
    http = session or requests.Session()
    for url in image_candidates:
        if not url:
            continue
        try:
            resp = http.get(url, timeout=timeout)
            resp.raise_for_status()
            loaded = Image.open(BytesIO(resp.content)).convert("RGBA")
            base_img = ImageOps.fit(loaded, (target_w, target_h), method=Image.Resampling.LANCZOS)
            break
        except Exception as exc:
            logger.debug("Tile image fetch failed for %s (%s): %s", catalog_id, url, exc)

    if base_img is None:
        base_img = _create_fallback_image(title, target_w, target_h)

    if shape == "landscape":
        base_img = _apply_left_scrim(base_img)
    else:
        base_img = _apply_bottom_scrim(base_img)

    overlay = Image.new("RGBA", base_img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # Big translucent rank numeral at top-left on trending tiles (works on both poster & landscape).
    if rank is not None and rank > 0:
        if shape == "landscape":
            rank_font = _load_bold_font(128 if rank < 10 else 108)
            rank_pos = (22, 6)
        else:
            rank_font = _load_bold_font(118 if rank < 10 else 96)
            rank_pos = (18, 8)
        rank_text = str(rank)
        draw.text(
            rank_pos,
            rank_text,
            font=rank_font,
            fill=(255, 255, 255, 118),
            stroke_width=3,
            stroke_fill=(10, 14, 24, 130),
        )

    # Bottom-left stacked white bold metadata block.
    left_x = 22 if shape == "landscape" else 18
    bottom_y = target_h - (18 if shape == "landscape" else 18)

    genre_font = _load_bold_font(23 if shape == "landscape" else 24)
    meta_font = _load_bold_font(29 if shape == "landscape" else 30)

    # 1) Bottom logo badge (OTT brand logo or colorful FHD / HD / PRE logo).
    logo_img = get_badge_logo(badge_label, resolved_logos_dir, target_h=34 if shape == "landscape" else 36)
    badge_top = bottom_y - logo_img.height
    overlay.paste(logo_img, (left_x, badge_top), logo_img)

    cursor_y = badge_top - 10

    # 2) Rating line (star + value, only when rating > 0).
    if has_rating:
        r_bbox = draw.textbbox((0, 0), rating_str, font=meta_font)
        r_h = r_bbox[3] - r_bbox[1]
        row_top = cursor_y - r_h
        star_r = 11.0
        star_cx = left_x + star_r
        star_cy = row_top + r_h / 2 + 1
        _draw_star(draw, star_cx, star_cy, star_r, fill=(96, 165, 250, 255))
        draw.text(
            (left_x + star_r * 2 + 8 - r_bbox[0], row_top - r_bbox[1]),
            rating_str,
            fill=(255, 255, 255, 255),
            font=meta_font,
        )
        cursor_y = row_top - 7

    # 3) Year line.
    if year is not None:
        y_text = str(year)
        y_bbox = draw.textbbox((0, 0), y_text, font=meta_font)
        y_h = y_bbox[3] - y_bbox[1]
        row_top = cursor_y - y_h
        draw.text(
            (left_x - y_bbox[0], row_top - y_bbox[1]),
            y_text,
            fill=(255, 255, 255, 255),
            font=meta_font,
        )
        cursor_y = row_top - 6

    # 4) Genre line.
    if primary_genre:
        g_bbox = draw.textbbox((0, 0), primary_genre, font=genre_font)
        g_h = g_bbox[3] - g_bbox[1]
        row_top = cursor_y - g_h
        draw.text(
            (left_x - g_bbox[0], row_top - g_bbox[1]),
            primary_genre,
            fill=(226, 232, 240, 245),
            font=genre_font,
        )

    composed = Image.alpha_composite(base_img, overlay).convert("RGB")
    buf = BytesIO()
    composed.save(buf, format="JPEG", quality=90, optimize=True)
    jpeg_bytes = buf.getvalue()

    try:
        cache_path.write_bytes(jpeg_bytes)
    except OSError as exc:
        logger.debug("Failed caching poster overlay %s: %s", cache_path, exc)

    return jpeg_bytes
