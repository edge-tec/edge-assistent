"""Generates and caches crisp Edge Assistant Pro PWA app icons (192px, 512px, 180px Apple Touch)."""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw

PWA_DIR = Path("assets/pwa")


def _draw_edge_icon(size: int, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", (size, size), (14, 17, 23, 255))
    draw = ImageDraw.Draw(img)

    cx, cy = size // 2, size // 2

    # Outer ambient glow rings
    glow_layers = [
        (0.44, (66, 133, 244, 55)),
        (0.39, (155, 114, 203, 95)),
        (0.33, (66, 133, 244, 180)),
        (0.29, (98, 132, 255, 255)),
    ]
    for frac, color in glow_layers:
        r = int(size * frac)
        draw.ellipse([(cx - r, cy - r), (cx + r, cy + r)], fill=color)

    # Inner highlight sheen
    hl_r = int(size * 0.16)
    hl_cx, hl_cy = int(cx - size * 0.08), int(cy - size * 0.08)
    draw.ellipse(
        [(hl_cx - hl_r, hl_cy - hl_r), (hl_cx + hl_r, hl_cy + hl_r)],
        fill=(185, 212, 255, 110),
    )

    # Crisp 4-point Gemini/Edge sparkle star in center
    arm = int(size * 0.17)
    waist = int(size * 0.045)
    star_pts = [
        (cx, cy - arm),
        (cx + waist, cy - waist),
        (cx + arm, cy),
        (cx + waist, cy + waist),
        (cx, cy + arm),
        (cx - waist, cy + waist),
        (cx - arm, cy),
        (cx - waist, cy - waist),
    ]
    draw.polygon(star_pts, fill=(255, 255, 255, 255))

    img.convert("RGB").save(str(dest), "PNG", optimize=True)
    return dest


def ensure_pwa_icons() -> dict[str, Path]:
    """Ensure all required PWA PNG icons exist on disk and return their paths."""
    specs = {
        "icon-192.png": 192,
        "icon-512.png": 512,
        "apple-touch-icon.png": 180,
    }
    out: dict[str, Path] = {}
    for fname, sz in specs.items():
        p = PWA_DIR / fname
        if not p.exists():
            _draw_edge_icon(sz, p)
        out[fname] = p
    return out
