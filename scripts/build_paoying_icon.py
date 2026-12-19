#!/usr/bin/env python3
"""
Generate Paoying (泡影) app icon & vector SVG emblem evolved from COSMOS (虚空光影) VI:
- Brushed dark obsidian squircle
- Luminous orbital ring linking left optical lens aperture & right 5-spoke cinema reel
- Central geometric light-prism / acoustic wave core (no Chinese "泡" glyph)
Outputs:
- app/static/assets/logo-mark.svg
- app/static/assets/logo.png (256x256)
- logo-1024.png (1024x1024)
- macos/AppIcon.icns
"""

import math
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = ROOT / "app" / "static" / "assets"
MACOS_DIR = ROOT / "macos"


LOGO_MARK_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" fill="none">
  <defs>
    <linearGradient id="bgObsidian" x1="24" y1="16" x2="232" y2="240" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#171d29"/>
      <stop offset="52%" stop-color="#0d1119"/>
      <stop offset="100%" stop-color="#07090e"/>
    </linearGradient>
    <linearGradient id="rimMetallic" x1="24" y1="24" x2="232" y2="232" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#ffffff" stop-opacity="0.28"/>
      <stop offset="50%" stop-color="#38bdf8" stop-opacity="0.22"/>
      <stop offset="100%" stop-color="#fb923c" stop-opacity="0.26"/>
    </linearGradient>
    <linearGradient id="orbitRing" x1="56" y1="56" x2="200" y2="200" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#f1f5f9"/>
      <stop offset="50%" stop-color="#cbd5e1"/>
      <stop offset="100%" stop-color="#94a3b8"/>
    </linearGradient>
    <linearGradient id="prismCore" x1="108" y1="88" x2="148" y2="168" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#38bdf8"/>
      <stop offset="55%" stop-color="#f8fafc"/>
      <stop offset="100%" stop-color="#fb923c"/>
    </linearGradient>
    <radialGradient id="amberGlow" cx="0.5" cy="0.5" r="0.5">
      <stop offset="0%" stop-color="#fb923c" stop-opacity="0.45"/>
      <stop offset="100%" stop-color="#fb923c" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="cyanGlow" cx="0.5" cy="0.5" r="0.5">
      <stop offset="0%" stop-color="#38bdf8" stop-opacity="0.45"/>
      <stop offset="100%" stop-color="#38bdf8" stop-opacity="0"/>
    </radialGradient>
  </defs>

  <!-- Obsidian squircle base -->
  <rect x="12" y="12" width="232" height="232" rx="54" fill="url(#bgObsidian)"/>
  <rect x="13" y="13" width="230" height="230" rx="53" stroke="url(#rimMetallic)" stroke-width="2"/>

  <!-- Subtle optical & acoustic aura -->
  <circle cx="92" cy="128" r="56" fill="url(#cyanGlow)"/>
  <circle cx="164" cy="128" r="56" fill="url(#amberGlow)"/>

  <!-- COSMOS orbital arc -->
  <circle cx="128" cy="128" r="72" stroke="url(#orbitRing)" stroke-width="7.5" stroke-opacity="0.92"/>
  <circle cx="128" cy="128" r="84" stroke="#94a3b8" stroke-width="1.2" stroke-opacity="0.28" stroke-dasharray="6 8"/>

  <!-- Left optical lens aperture -->
  <g transform="translate(64 128)">
    <circle cx="0" cy="0" r="21" fill="#090c12" stroke="#e2e8f0" stroke-width="3.2"/>
    <circle cx="0" cy="0" r="12.5" fill="#0f172a" stroke="#38bdf8" stroke-width="1.8" stroke-opacity="0.85"/>
    <circle cx="-4" cy="-4" r="3.6" fill="#bae6fd" fill-opacity="0.85"/>
  </g>

  <!-- Right 5-spoke cinema film reel -->
  <g transform="translate(192 128)">
    <circle cx="0" cy="0" r="21" fill="#0d1118" stroke="#e2e8f0" stroke-width="3.2"/>
    <circle cx="0" cy="-10.5" r="3.4" fill="#fb923c" fill-opacity="0.9"/>
    <circle cx="10.0" cy="-3.2" r="3.4" fill="#cbd5e1"/>
    <circle cx="6.2" cy="8.5" r="3.4" fill="#cbd5e1"/>
    <circle cx="-6.2" cy="8.5" r="3.4" fill="#cbd5e1"/>
    <circle cx="-10.0" cy="-3.2" r="3.4" fill="#cbd5e1"/>
    <circle cx="0" cy="0" r="3.2" fill="#f8fafc"/>
  </g>

  <!-- Center light prism & waveform horizon -->
  <path d="M128 84 L152 128 L128 172 L104 128 Z" stroke="url(#prismCore)" stroke-width="3.5" fill="#0b101b" fill-opacity="0.72" stroke-linejoin="round"/>
  <path d="M128 96 L142 128 L128 160 L114 128 Z" fill="url(#prismCore)" fill-opacity="0.88"/>
  <line x1="90" y1="128" x2="166" y2="128" stroke="#f8fafc" stroke-width="2" stroke-opacity="0.75" stroke-linecap="round"/>
</svg>
"""


def _draw_squircle_mask(size: int, radius: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(mask)
    d.rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    return mask


def _add_radial_glow(canvas: Image.Image, cx: int, cy: int, radius: int, rgb: tuple[int, int, int], alpha: int) -> None:
    glow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(glow)
    d.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=(*rgb, alpha))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=radius * 0.45))
    canvas.alpha_composite(glow)


def build_logo_png(out_1024: Path, out_small: Path) -> None:
    # Supersampled 2048x2048 -> LANCZOS downsample to 1024x1024
    S = 2048
    pad = int(S * 0.047)
    box_size = S - 2 * pad
    corner = int(box_size * 0.23)

    base = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    panel = Image.new("RGBA", (box_size, box_size), (0, 0, 0, 0))
    pdraw = ImageDraw.Draw(panel)

    # Diagonal dark obsidian metallic gradient
    for y in range(box_size):
        t = y / max(1, box_size - 1)
        r = int(24 * (1 - t) + 8 * t)
        g = int(30 * (1 - t) + 11 * t)
        b = int(42 * (1 - t) + 17 * t)
        pdraw.line([(0, y), (box_size, y)], fill=(r, g, b, 255))

    # Subtle horizontal brushed metal texture
    for y in range(0, box_size, 6):
        alpha = 10 if (y // 6) % 2 == 0 else 4
        pdraw.line([(0, y), (box_size, y)], fill=(255, 255, 255, alpha), width=2)

    # Clip panel to squircle
    mask = _draw_squircle_mask(box_size, corner)
    clipped = Image.new("RGBA", (box_size, box_size), (0, 0, 0, 0))
    clipped.paste(panel, (0, 0), mask)
    base.alpha_composite(clipped, (pad, pad))

    # Optical cyan & cinema amber aura
    _add_radial_glow(base, int(S * 0.36), int(S * 0.50), int(S * 0.24), (56, 189, 248), 90)
    _add_radial_glow(base, int(S * 0.64), int(S * 0.50), int(S * 0.24), (251, 146, 60), 90)

    draw = ImageDraw.Draw(base)
    cx = cy = S // 2

    # Crisp squircle metallic edge
    draw.rounded_rectangle(
        (pad + 4, pad + 4, S - pad - 5, S - pad - 5),
        radius=corner - 4,
        outline=(226, 232, 240, 72),
        width=8,
    )

    # Outer fine dashed orbital guide
    r_outer = int(S * 0.328)
    for deg in range(0, 360, 12):
        a0 = math.radians(deg)
        a1 = math.radians(deg + 6)
        p0 = (cx + math.cos(a0) * r_outer, cy + math.sin(a0) * r_outer)
        p1 = (cx + math.cos(a1) * r_outer, cy + math.sin(a1) * r_outer)
        draw.line([p0, p1], fill=(148, 163, 184, 75), width=6)

    # Main COSMOS luminous orbital ring
    r_orbit = int(S * 0.281)
    draw.ellipse(
        (cx - r_orbit, cy - r_orbit, cx + r_orbit, cy + r_orbit),
        outline=(226, 232, 240, 238),
        width=int(S * 0.029),
    )
    # Highlight upper-left & lower-right accents on ring
    draw.arc(
        (cx - r_orbit, cy - r_orbit, cx + r_orbit, cy + r_orbit),
        start=190,
        end=310,
        fill=(56, 189, 248, 195),
        width=int(S * 0.012),
    )
    draw.arc(
        (cx - r_orbit, cy - r_orbit, cx + r_orbit, cy + r_orbit),
        start=10,
        end=130,
        fill=(251, 146, 60, 195),
        width=int(S * 0.012),
    )

    # Left optical lens aperture (inherits COSMOS camera optics)
    lx, ly = int(cx - r_orbit * 0.90), cy
    lr = int(S * 0.084)
    draw.ellipse((lx - lr, ly - lr, lx + lr, ly + lr), fill=(9, 12, 18, 255), outline=(226, 232, 240, 245), width=int(S * 0.013))
    lr_in = int(lr * 0.60)
    draw.ellipse((lx - lr_in, ly - lr_in, lx + lr_in, ly + lr_in), fill=(15, 23, 42, 255), outline=(56, 189, 248, 225), width=int(S * 0.008))
    glint_r = int(lr * 0.18)
    draw.ellipse((lx - lr_in * 0.45 - glint_r, ly - lr_in * 0.45 - glint_r, lx - lr_in * 0.45 + glint_r, ly - lr_in * 0.45 + glint_r), fill=(186, 230, 253, 230))

    # Right 5-spoke cinema film reel (inherits COSMOS film reel)
    rx, ry = int(cx + r_orbit * 0.90), cy
    rr = int(S * 0.084)
    draw.ellipse((rx - rr, ry - rr, rx + rr, ry + rr), fill=(13, 17, 24, 255), outline=(226, 232, 240, 245), width=int(S * 0.013))
    spoke_dist = int(rr * 0.50)
    spoke_r = int(rr * 0.17)
    for k in range(5):
        ang = math.radians(-90 + k * 72)
        sx = rx + math.cos(ang) * spoke_dist
        sy = ry + math.sin(ang) * spoke_dist
        fill_col = (251, 146, 60, 240) if k == 0 else (203, 213, 225, 235)
        draw.ellipse((sx - spoke_r, sy - spoke_r, sx + spoke_r, sy + spoke_r), fill=fill_col)
    hub_r = int(rr * 0.15)
    draw.ellipse((rx - hub_r, ry - hub_r, rx + hub_r, ry + hub_r), fill=(248, 250, 252, 245))

    # Center light prism & horizon beam
    pw = int(S * 0.095)
    ph = int(S * 0.172)
    outer_prism = [(cx, cy - ph), (cx + pw, cy), (cx, cy + ph), (cx - pw, cy)]
    draw.polygon(outer_prism, fill=(11, 16, 27, 210), outline=(226, 232, 240, 240), width=int(S * 0.012))

    pw_in = int(S * 0.056)
    ph_in = int(S * 0.118)
    # Upper cyan half, lower amber half of central light core
    draw.polygon([(cx, cy - ph_in), (cx + pw_in, cy), (cx - pw_in, cy)], fill=(56, 189, 248, 225))
    draw.polygon([(cx + pw_in, cy), (cx, cy + ph_in), (cx - pw_in, cy)], fill=(251, 146, 60, 225))

    # Sharp horizontal light-horizon waveform slit across core
    beam_half = int(S * 0.148)
    draw.line([(cx - beam_half, cy), (cx + beam_half, cy)], fill=(248, 250, 252, 235), width=int(S * 0.008))

    final_1024 = base.resize((1024, 1024), Image.Resampling.LANCZOS)
    final_1024.save(out_1024)
    out_small.parent.mkdir(parents=True, exist_ok=True)
    final_1024.resize((256, 256), Image.Resampling.LANCZOS).save(out_small)


def build_icns(png_1024: Path, out_icns: Path) -> None:
    iconset = ROOT / "macos" / "AppIcon.iconset"
    if iconset.exists():
        shutil.rmtree(iconset)
    iconset.mkdir(parents=True, exist_ok=True)

    img = Image.open(png_1024)
    sizes = [
        (16, "icon_16x16.png"),
        (32, "icon_16x16@2x.png"),
        (32, "icon_32x32.png"),
        (64, "icon_32x32@2x.png"),
        (128, "icon_128x128.png"),
        (256, "icon_128x128@2x.png"),
        (256, "icon_256x256.png"),
        (512, "icon_256x256@2x.png"),
        (512, "icon_512x512.png"),
        (1024, "icon_512x512@2x.png"),
    ]
    for px, name in sizes:
        img.resize((px, px), Image.Resampling.LANCZOS).save(iconset / name)

    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(out_icns)], check=True)
    shutil.rmtree(iconset)


if __name__ == "__main__":
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    svg_path = ASSETS_DIR / "logo-mark.svg"
    svg_path.write_text(LOGO_MARK_SVG, encoding="utf-8")

    out_1024 = ROOT / "logo-1024.png"
    out_assets_1024 = ASSETS_DIR / "logo-1024.png"
    out_small = ASSETS_DIR / "logo.png"
    build_logo_png(out_1024, out_small)
    shutil.copy2(out_1024, out_assets_1024)
    build_icns(out_1024, MACOS_DIR / "AppIcon.icns")
    print(f"Generated {svg_path}, {out_small}, {out_assets_1024}, {out_1024}, {MACOS_DIR / 'AppIcon.icns'}")
