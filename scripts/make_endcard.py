"""Render a 1080x1920 2x-supersampled vertical series/brand endcard PNG via Pillow (Stage 1 / Stage 6).

Usage:
  python scripts/make_endcard.py --project .
  python scripts/make_endcard.py --project . --logo assets/brand/logo.png --out assets/brand/endcard.png
"""
from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from common import find_system_font, load_project, resolve_ref_path


def draw_tracked_centered_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
    center_x: int,
    y: int,
    fill: tuple[int, int, int, int],
    tracking: int = 0,
) -> None:
    if not text:
        return
    if tracking == 0:
        bbox = draw.textbbox((0, 0), text, font=font)
        tw = bbox[2] - bbox[0]
        draw.text((center_x - tw / 2 - bbox[0], y), text, font=font, fill=fill)
        return
    widths = [draw.textlength(ch, font=font) for ch in text]
    total_w = sum(widths) + tracking * max(0, len(text) - 1)
    x = center_x - total_w / 2.0
    for ch, cw in zip(text, widths):
        draw.text((x, y), ch, font=font, fill=fill)
        x += cw + tracking


def draw_default_obscura_emblem(canvas: Image.Image, center_x: int, top_y: int, size_px: int) -> None:
    """Render minimalist pen-nib/keyhole brand emblem (viewBox 64x64) at supersampled scale."""
    scale = size_px / 64.0
    x0 = center_x - size_px / 2.0
    y0 = float(top_y)

    def pt(vx: float, vy: float) -> tuple[float, float]:
        return (x0 + vx * scale, y0 + vy * scale)

    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)

    wine = (0x6B, 0x1D, 0x2F, 255)
    ivory = (0xF7, 0xF4, 0xEF, 255)
    ivory_15 = (0xF7, 0xF4, 0xEF, int(round(255 * 0.15)))
    amber = (0xD9, 0x77, 0x06, 255)

    d.rounded_rectangle([pt(0, 0), pt(64, 64)], radius=14 * scale, fill=wine)
    border_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    bd = ImageDraw.Draw(border_layer)
    bd.rounded_rectangle([pt(3, 3), pt(61, 61)], radius=11 * scale, outline=ivory_15, width=max(1, int(round(1.5 * scale))))
    overlay.alpha_composite(border_layer)
    d = ImageDraw.Draw(overlay)

    d.polygon([pt(32, 8), pt(46, 28), pt(40, 52), pt(24, 52), pt(18, 28)], fill=ivory)
    slit_w = max(1, int(round(2.5 * scale)))
    d.line([pt(32, 8), pt(32, 27)], fill=wine, width=slit_w)
    r_cap = (2.5 * scale) / 2.0
    for cx, cy in [(32, 8), (32, 27)]:
        px, py = pt(cx, cy)
        d.ellipse([px - r_cap, py - r_cap, px + r_cap, py + r_cap], fill=wine)
    kx, ky = pt(32, 29)
    kr = 4.5 * scale
    d.ellipse([kx - kr, ky - kr, kx + kr, ky + kr], fill=wine)
    d.polygon([pt(29.5, 31), pt(34.5, 31), pt(36, 42), pt(28, 42)], fill=wine)
    d.rounded_rectangle([pt(22, 54), pt(42, 57)], radius=1.5 * scale, fill=amber)
    canvas.alpha_composite(overlay)


def make_endcard(
    out_path: Path,
    label_above: str,
    brand_name: str,
    outro_line: str,
    logo_path: Path | None = None,
    width: int = 1080,
    height: int = 1920,
) -> Path:
    S = 2
    W, H = width * S, height * S
    img = Image.new("RGBA", (W, H), (0, 0, 0, 255))
    draw = ImageDraw.Draw(img)

    f_label_p = find_system_font(["segoeuil.ttf", "segoeui.ttf", "DejaVuSans.ttf"])
    f_brand_p = find_system_font(["georgiab.ttf", "Georgia-Bold.ttf", "DejaVuSerif-Bold.ttf", "arialbd.ttf"])
    f_outro_p = find_system_font(["georgiai.ttf", "Georgia-Italic.ttf", "DejaVuSerif-Italic.ttf", "arial.ttf"])

    font_label = ImageFont.truetype(str(f_label_p), 42 * S) if f_label_p else ImageFont.load_default()
    font_brand = ImageFont.truetype(str(f_brand_p), 92 * S) if f_brand_p else ImageFont.load_default()
    font_outro = ImageFont.truetype(str(f_outro_p), 46 * S) if f_outro_p else ImageFont.load_default()

    cx = W // 2
    draw_tracked_centered_text(draw, label_above, font_label, cx, int(H * 0.349), (0xB5, 0xB0, 0xA8, 255), tracking=3 * S)
    draw_tracked_centered_text(draw, brand_name, font_brand, cx, int(H * 0.383), (0xF7, 0xF4, 0xEF, 255), tracking=2 * S)

    icon_size = 208 * S
    icon_top = int(H * 0.466)
    if logo_path and logo_path.exists():
        logo = Image.open(logo_path).convert("RGBA")
        logo.thumbnail((icon_size, icon_size), Image.Resampling.LANCZOS)
        img.alpha_composite(logo, (cx - logo.width // 2, icon_top + (icon_size - logo.height) // 2))
    else:
        draw_default_obscura_emblem(img, cx, icon_top, icon_size)

    draw_tracked_centered_text(draw, outro_line, font_outro, cx, int(H * 0.612), (0xCF, 0xCB, 0xC4, 255), tracking=2 * S)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").resize((width, height), Image.Resampling.LANCZOS).save(out_path, "PNG")
    print(f"Saved endcard ({width}x{height}) -> {out_path}")
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Render 1080x1920 vertical series endcard PNG.")
    parser.add_argument("--project", type=Path, default=Path("."), help="Series workspace root")
    parser.add_argument("--logo", type=Path, default=None, help="Optional custom logo PNG (uses built-in emblem if omitted)")
    parser.add_argument("--out", type=Path, default=None, help="Output PNG path")
    args = parser.parse_args()

    root = args.project.resolve()
    proj = load_project(root)
    brand = proj.get("brand") or {}
    out_path = args.out or resolve_ref_path(root, None, brand.get("endcard_image", "assets/brand/endcard.png"))
    logo = args.logo or (resolve_ref_path(root, None, brand["logo_image"]) if brand.get("logo_image") else None)

    make_endcard(
        out_path=out_path,
        label_above=brand.get("label_above", "Created with"),
        brand_name=brand.get("name", proj.get("series_title", "Obscura.")),
        outro_line=brand.get("outro_line", "To be continued..."),
        logo_path=logo,
    )


if __name__ == "__main__":
    main()
