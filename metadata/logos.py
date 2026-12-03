"""Crisp supersampled brand & quality logo generator and loader for tile overlays."""

from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

_FONT_CANDIDATES: tuple[str, ...] = (
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\seguisb.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)

_PROVIDER_FILE_KEYS: dict[str, str] = {
    "netflix": "netflix",
    "prime video": "prime_video",
    "amazon prime": "prime_video",
    "jiohotstar": "jiohotstar",
    "hotstar": "hotstar",
    "aha": "aha",
    "zee5": "zee5",
    "sonyliv": "sonyliv",
    "sun nxt": "sun_nxt",
    "etv win": "etv_win",
    "apple tv+": "apple_tv",
    "apple tv": "apple_tv",
    "jiocinema": "jiocinema",
    "hoichoi": "hoichoi",
    "crunchyroll": "crunchyroll",
    "crunchyroll amazon channel": "crunchyroll",
    "manoramamax": "manoramamax",
    "manoramamax amazon channel": "manoramamax",
    "vrott": "vrott",
    "vrott amazon channel": "vrott",
    "sony pictures": "sony_pictures",
    "sony pictures amazon channel": "sony_pictures",
    "hungama play": "hungama_play",
    "kableone": "kableone",
    "tencent video": "tencent_video",
    "youtube": "youtube",
    "tvn": "tvn",
}


def _load_bold_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in _FONT_CANDIDATES:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _lerp_color(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int, int]:
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
        255,
    )


def _rounded_gradient_pill(
    width: int,
    height: int,
    radius: int,
    color_left: tuple[int, int, int],
    color_right: tuple[int, int, int],
    *,
    gloss: bool = True,
    outline: tuple[int, int, int, int] = (255, 255, 255, 110),
) -> Image.Image:
    """Create a 3x-supersampled horizontal gradient pill with optional glass sheen."""
    grad = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    g_draw = ImageDraw.Draw(grad)
    for x in range(width):
        t = x / max(1, width - 1)
        g_draw.line((x, 0, x, height), fill=_lerp_color(color_left, color_right, t))

    mask = Image.new("L", (width, height), 0)
    m_draw = ImageDraw.Draw(mask)
    m_draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=radius, fill=255)
    pill = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    pill.paste(grad, (0, 0), mask)

    if gloss:
        sheen = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        s_draw = ImageDraw.Draw(sheen)
        s_draw.rounded_rectangle(
            (4, 3, width - 5, int(height * 0.52)),
            radius=max(6, radius - 4),
            fill=(255, 255, 255, 42),
        )
        pill = Image.alpha_composite(pill, sheen)

    b_draw = ImageDraw.Draw(pill)
    b_draw.rounded_rectangle((1, 1, width - 2, height - 2), radius=radius, outline=outline, width=3)
    return pill


def _draw_star(draw: ImageDraw.ImageDraw, cx: float, cy: float, outer_r: float, fill: tuple[int, int, int, int]) -> None:
    inner_r = outer_r * 0.42
    pts = []
    for i in range(10):
        ang = math.radians(-90 + i * 36)
        r = outer_r if i % 2 == 0 else inner_r
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    draw.polygon(pts, fill=fill)


def _render_netflix_logo(target_h: int = 42) -> Image.Image:
    h = target_h * 3
    w = h
    pill = _rounded_gradient_pill(w, h, radius=24, color_left=(14, 14, 18), color_right=(22, 22, 26), gloss=True, outline=(229, 9, 20, 220))
    draw = ImageDraw.Draw(pill)

    # Iconic 3-part Netflix 'N' ribbon icon (no full text)
    nw, nh = int(w * 0.44), int(h * 0.68)
    nx, ny = (w - nw) // 2, (h - nh) // 2
    leg_w = max(10, int(nw * 0.34))
    draw.rectangle((nx, ny, nx + leg_w, ny + nh), fill=(178, 7, 16, 255))
    draw.rectangle((nx + nw - leg_w, ny, nx + nw, ny + nh), fill=(178, 7, 16, 255))
    draw.polygon(
        [(nx, ny), (nx + leg_w, ny), (nx + nw, ny + nh), (nx + nw - leg_w, ny + nh)],
        fill=(229, 9, 20, 255),
    )
    return pill.resize((target_h, target_h), Image.Resampling.LANCZOS)


def _render_prime_logo(target_h: int = 42) -> Image.Image:
    h = target_h * 3
    w = h
    pill = _rounded_gradient_pill(w, h, radius=24, color_left=(0, 148, 214), color_right=(0, 178, 238), gloss=True)
    draw = ImageDraw.Draw(pill)
    arc_box = (int(w * 0.16), int(h * 0.24), int(w * 0.84), int(h * 0.72))
    draw.arc(arc_box, start=15, end=165, fill=(255, 255, 255, 255), width=9)
    ax, ay = int(w * 0.80), int(h * 0.56)
    draw.polygon([(ax, ay), (ax - 18, ay - 10), (ax - 10, ay + 12)], fill=(255, 255, 255, 255))
    return pill.resize((target_h, target_h), Image.Resampling.LANCZOS)


def _render_hotstar_logo(label: str, target_h: int = 42) -> Image.Image:
    h = target_h * 3
    w = h
    pill = _rounded_gradient_pill(w, h, radius=24, color_left=(15, 58, 178), color_right=(124, 58, 237), gloss=True)
    draw = ImageDraw.Draw(pill)
    _draw_star(draw, w / 2, h / 2, h * 0.30, fill=(255, 255, 255, 255))
    return pill.resize((target_h, target_h), Image.Resampling.LANCZOS)


def _render_aha_logo(target_h: int = 36) -> Image.Image:
    h = target_h * 3
    w = int(h * 2.1)
    pill = _rounded_gradient_pill(w, h, radius=24, color_left=(255, 102, 0), color_right=(239, 54, 15), gloss=True)
    draw = ImageDraw.Draw(pill)
    font = _load_bold_font(71)
    txt = "aha"
    tb = draw.textbbox((0, 0), txt, font=font)
    tx = (w - (tb[2] - tb[0])) / 2 - tb[0]
    ty = (h - (tb[3] - tb[1])) / 2 - tb[1] - 2
    draw.text((tx, ty), txt, fill=(255, 255, 255, 255), font=font)
    return pill.resize((int(w / 3), target_h), Image.Resampling.LANCZOS)


def _render_zee5_logo(target_h: int = 36) -> Image.Image:
    h = target_h * 3
    w = int(h * 2.3)
    pill = _rounded_gradient_pill(w, h, radius=24, color_left=(109, 40, 217), color_right=(219, 39, 119), gloss=True)
    draw = ImageDraw.Draw(pill)
    draw.ellipse((20, 18, 90, 88), outline=(250, 204, 21, 230), width=5)
    font = _load_bold_font(63)
    txt = "ZEE5"
    tb = draw.textbbox((0, 0), txt, font=font)
    tx = (w - (tb[2] - tb[0])) / 2 - tb[0]
    ty = (h - (tb[3] - tb[1])) / 2 - tb[1]
    draw.text((tx, ty), txt, fill=(255, 255, 255, 255), font=font)
    return pill.resize((int(w / 3), target_h), Image.Resampling.LANCZOS)


def _render_sonyliv_logo(target_h: int = 36) -> Image.Image:
    h = target_h * 3
    w = int(h * 2.95)
    pill = _rounded_gradient_pill(w, h, radius=24, color_left=(20, 30, 56), color_right=(44, 58, 102), gloss=True, outline=(56, 189, 248, 220))
    draw = ImageDraw.Draw(pill)
    # Colorful LIV ribbon accents
    draw.rounded_rectangle((18, h - 18, w - 18, h - 10), radius=4, fill=(245, 158, 11, 255))
    draw.rounded_rectangle((int(w * 0.45), h - 18, w - 18, h - 10), radius=4, fill=(236, 72, 153, 255))
    font = _load_bold_font(59)
    txt = "SonyLIV"
    tb = draw.textbbox((0, 0), txt, font=font)
    tx = (w - (tb[2] - tb[0])) / 2 - tb[0]
    ty = (h - (tb[3] - tb[1])) / 2 - tb[1] - 4
    draw.text((tx, ty), txt, fill=(255, 255, 255, 255), font=font)
    return pill.resize((int(w / 3), target_h), Image.Resampling.LANCZOS)


def _render_quality_logo(
    label: str,
    c1: tuple[int, int, int],
    c2: tuple[int, int, int],
    accent_color: tuple[int, int, int, int],
    target_h: int = 36,
) -> Image.Image:
    """Create a vibrant, colorful gradient quality logo (FHD, HD, PRE)."""
    h = target_h * 3
    font = _load_bold_font(65)
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    tb = probe.textbbox((0, 0), label, font=font)
    tw = tb[2] - tb[0]
    w = max(int(h * 2.15), tw + 88)

    pill = _rounded_gradient_pill(w, h, radius=24, color_left=c1, color_right=c2, gloss=True, outline=(255, 255, 255, 160))
    draw = ImageDraw.Draw(pill)

    # Colorful diamond / spark emblem on the left
    cx, cy = 40, h / 2
    r = 16
    draw.polygon([(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)], fill=accent_color)

    tx = 70 - tb[0]
    ty = (h - (tb[3] - tb[1])) / 2 - tb[1]
    draw.text((tx + 2, ty + 3), label, fill=(0, 0, 0, 95), font=font)
    draw.text((tx, ty), label, fill=(255, 255, 255, 255), font=font)
    return pill.resize((int(w / 3), target_h), Image.Resampling.LANCZOS)


def _render_generic_provider_logo(label: str, c1: tuple[int, int, int], c2: tuple[int, int, int], target_h: int = 36) -> Image.Image:
    h = target_h * 3
    font = _load_bold_font(57)
    probe = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    tb = probe.textbbox((0, 0), label, font=font)
    tw = tb[2] - tb[0]
    w = max(int(h * 2.1), tw + 56)
    pill = _rounded_gradient_pill(w, h, radius=24, color_left=c1, color_right=c2, gloss=True)
    draw = ImageDraw.Draw(pill)
    tx = (w - tw) / 2 - tb[0]
    ty = (h - (tb[3] - tb[1])) / 2 - tb[1]
    draw.text((tx, ty), label, fill=(255, 255, 255, 255), font=font)
    return pill.resize((int(w / 3), target_h), Image.Resampling.LANCZOS)


def _build_default_logo(key: str, display_label: str, target_h: int = 36) -> Image.Image:
    if key == "netflix":
        return _render_netflix_logo(target_h)
    if key == "prime_video":
        return _render_prime_logo(target_h)
    if key == "jiohotstar":
        return _render_hotstar_logo("JioHotstar", target_h)
    if key == "hotstar":
        return _render_hotstar_logo("Hotstar", target_h)
    if key == "aha":
        return _render_aha_logo(target_h)
    if key == "zee5":
        return _render_zee5_logo(target_h)
    if key == "sonyliv":
        return _render_sonyliv_logo(target_h)
    if key == "sun_nxt":
        return _render_generic_provider_logo("SUN NXT", (245, 158, 11), (219, 39, 119), target_h)
    if key == "etv_win":
        return _render_generic_provider_logo("ETV Win", (220, 38, 38), (245, 158, 11), target_h)
    if key == "apple_tv":
        return _render_generic_provider_logo("tv+", (30, 41, 59), (71, 85, 105), target_h)
    if key == "jiocinema":
        return _render_generic_provider_logo("JioCinema", (219, 39, 119), (147, 51, 234), target_h)
    if key == "hoichoi":
        return _render_generic_provider_logo("hoichoi", (225, 29, 72), (249, 115, 22), target_h)
    if key == "fhd":
        return _render_quality_logo("FHD", (16, 185, 129), (37, 99, 235), (250, 204, 21, 255), target_h)
    if key == "hd":
        return _render_quality_logo("HD", (14, 165, 233), (99, 102, 241), (56, 189, 248, 255), target_h)
    if key == "pre":
        return _render_quality_logo("PRE", (245, 158, 11), (220, 38, 38), (254, 240, 138, 255), target_h)
    return _render_generic_provider_logo(display_label.upper(), (13, 148, 136), (37, 99, 235), target_h)


def resolve_logo_key(label: str) -> str:
    """Map provider or quality label to a safe logo file key."""
    lower = label.strip().lower()
    if lower in _PROVIDER_FILE_KEYS:
        return _PROVIDER_FILE_KEYS[lower]
    cleaned = re.sub(r"\s+(?:amazon|apple tv)\s+channel$", "", lower).strip()
    if cleaned in _PROVIDER_FILE_KEYS:
        return _PROVIDER_FILE_KEYS[cleaned]
    return re.sub(r"[^a-z0-9]+", "_", cleaned).strip("_") or "fhd"


def get_logos_fingerprint(logos_dir: Path) -> str:
    """Return a short hash of all PNG assets in logos_dir for cache invalidation."""
    if not logos_dir.exists():
        return "default"
    hasher = hashlib.sha1()
    found = False
    for path in sorted(logos_dir.glob("*.png"), key=lambda p: p.name):
        try:
            stat = path.stat()
            hasher.update(f"{path.name}:{stat.st_mtime_ns}:{stat.st_size};".encode("utf-8"))
            found = True
        except OSError:
            continue
    return hasher.hexdigest()[:8] if found else "default"


def get_badge_logo(label: str, logos_dir: Path, target_h: int = 36) -> Image.Image:
    """Load custom PNG logo from assets/logos/<key>.png or generate & save a default."""
    logos_dir.mkdir(parents=True, exist_ok=True)
    key = resolve_logo_key(label)
    logo_path = logos_dir / f"{key}.png"

    if logo_path.exists():
        try:
            img = Image.open(logo_path).convert("RGBA")
            aspect = img.width / max(1, img.height)
            # Square icons and compact emblems (HD/PRE) render at >=44px height; wide badges (FHD) stay at target_h (~36px).
            desired_h = max(target_h, 44) if aspect < 1.85 else target_h
            new_w = max(1, int(img.width * (desired_h / max(1, img.height))))
            if new_w > 110:
                desired_h = max(1, int(desired_h * (110 / new_w)))
                new_w = 110
            return img.resize((new_w, desired_h), Image.Resampling.LANCZOS)
        except OSError:
            pass

    generated = _build_default_logo(key, label, target_h=target_h)
    try:
        generated.save(logo_path, format="PNG")
    except OSError:
        pass
    return generated
