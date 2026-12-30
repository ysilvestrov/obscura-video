"""Generate consistent 9:16 series episode covers from a base cover image (Stage 6).

Scales typography proportionally to the base image resolution and applies subtle drop shadow
for crisp legibility over dark or textured vertical frames.

Usage:
  python scripts/make_cover.py --project . --episode ep01
  python scripts/make_cover.py --project . --episode 2 --title "Блок" --label-prefix "СЕРІЯ"
"""
from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from common import (
    episode_number,
    find_system_font,
    load_episode,
    load_project,
    resolve_ref_path,
)


def draw_tracked_centered(
    layer: Image.Image,
    text: str,
    cy_top: float,
    font: ImageFont.FreeTypeFont,
    tracking: float,
    fill: tuple[int, int, int, int],
) -> None:
    dr = ImageDraw.Draw(layer)
    widths = [dr.textlength(ch, font=font) for ch in text]
    total_w = sum(widths) + tracking * max(0, len(text) - 1)
    x = (layer.width - total_w) / 2.0
    for ch, cw in zip(text, widths):
        dr.text((x, cy_top), ch, font=font, fill=fill)
        x += cw + tracking


def make_cover(
    base_image: Path,
    series_title: str,
    subtitle_line: str,
    out_path: Path,
    main_y_ratio: float = 0.736,
    sub_y_ratio: float = 0.812,
) -> Path:
    if not base_image.exists():
        raise FileNotFoundError(f"Base cover image not found: {base_image}")

    base = Image.open(base_image).convert("RGBA")
    W, H = base.size
    scale = H / 2688.0  # Calibrated against 1512x2688 reference covers

    bold_path = find_system_font(["arialbd.ttf", "segoeuib.ttf", "DejaVuSans-Bold.ttf"])
    reg_path = find_system_font(["arial.ttf", "segoeui.ttf", "DejaVuSans.ttf"])
    f_main = ImageFont.truetype(str(bold_path), max(24, int(round(150 * scale)))) if bold_path else ImageFont.load_default()
    f_sub = ImageFont.truetype(str(reg_path), max(16, int(round(68 * scale)))) if reg_path else ImageFont.load_default()

    main_y = int(round(H * main_y_ratio))
    sub_y = int(round(H * sub_y_ratio))

    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw_tracked_centered(shadow, series_title, main_y + 4 * scale, f_main, tracking=-1.5 * scale, fill=(0, 0, 0, 128))
    if subtitle_line:
        draw_tracked_centered(shadow, subtitle_line, sub_y + 3 * scale, f_sub, tracking=14.0 * scale, fill=(0, 0, 0, 122))
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=max(2, int(round(8 * scale)))))

    fg = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw_tracked_centered(fg, series_title, main_y, f_main, tracking=-1.5 * scale, fill=(246, 247, 249, 255))
    if subtitle_line:
        draw_tracked_centered(fg, subtitle_line, sub_y, f_sub, tracking=14.0 * scale, fill=(236, 238, 242, 245))

    out = Image.alpha_composite(Image.alpha_composite(base, shadow), fg).convert("RGB")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out.save(out_path, quality=95, subsampling=0)
    print(f"Saved cover ({W}x{H}) -> {out_path}")
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a consistent 9:16 episode cover image.")
    parser.add_argument("--project", type=Path, default=Path("."), help="Series workspace root")
    parser.add_argument("--episode", type=str, required=True, help="Episode id or number (e.g., ep01 or 1)")
    parser.add_argument("--title", type=str, default=None, help="Override episode title")
    parser.add_argument("--series-title", type=str, default=None, help="Override main series title")
    parser.add_argument("--label-prefix", type=str, default=None, help="Episode prefix (auto: СЕРІЯ for uk, EPISODE for en)")
    parser.add_argument("--base", type=Path, default=None, help="Override base cover image")
    parser.add_argument("--out", type=Path, default=None, help="Override output cover path")
    args = parser.parse_args()

    root = args.project.resolve()
    proj = load_project(root)
    ep_path = None
    ep_data = {}
    try:
        ep_path, ep_data = load_episode(root, args.episode)
    except FileNotFoundError:
        pass

    ep_num = ep_data.get("episode") or episode_number(args.episode) or args.episode
    ep_title = args.title if args.title is not None else ep_data.get("title", "")
    series_title = args.series_title or proj.get("series_title", "Untitled Series")
    lang = proj.get("language", "en").lower()
    prefix = args.label_prefix or ("СЕРІЯ" if lang.startswith("uk") else "EPISODE")
    sub_line = f"{prefix} {ep_num}" + (f"  ·  {ep_title.upper()}" if ep_title else "")

    brand = proj.get("brand") or {}
    base_img = args.base or resolve_ref_path(root, ep_path, brand.get("cover_base_image", "assets/covers/cover_base.jpg"))
    out_path = args.out or (root / "assets" / "covers" / f"cover_ep{int(ep_num):02d}.jpg" if str(ep_num).isdigit() else root / "assets" / "covers" / f"cover_{ep_num}.jpg")

    make_cover(base_img, series_title, sub_line, out_path)


if __name__ == "__main__":
    main()
