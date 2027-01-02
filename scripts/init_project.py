"""Initialize a vertical mini-series workspace for obscura-video (Stage 1).

Usage:
  python scripts/init_project.py --dir ./my-series --title "My Series" --language uk --tier best-value
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

from common import SETUP_TIERS, save_json


def slugify(value: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", value.strip().lower()).strip("_")
    return s or "vertical_series"


ENV_TEMPLATE = """# Required depending on your chosen setup tier in project.json:
GEMINI_API_KEY=
OPENROUTER_API_KEY=
ELEVENLABS_API_KEY=

# Optional (only if using cloud lip-sync instead of local MuseTalk):
SYNC_API_KEY=

# Optional (only if using cloud RIFE 30fps interpolation for Instagram Reels when local GPU is unavailable):
FAL_KEY=
"""

GITIGNORE_TEMPLATE = """# Secrets & environments
.env
.venv*/
__pycache__/

# Heavy intermediate/generated artifacts (keep configs, prompts, scripts, and small refs in git)
episodes/*/build/_tmp/
episodes/*/clips/*_bak.mp4
episodes/*/clips/*_raw.mp4
episodes/*/clips/*_raw_bak.mp4
*.tmp_img
"""

STORY_SOURCE_TEMPLATE = """# Literary Source & Premise

> Language: `{language}` — fill out this document in the series language.

## Logline
(1-2 sentences capturing the central hook and dramatic tension.)

## Source Material / Adaptation Notes
- Source (book / short story / original concept):
- Tone & pacing references:
- Target audience & emotional hook:
"""

EPISODE_PLAN_TEMPLATE = """# Season / Mini-Series Episode Plan

| Episode | Working Title | Core Beat / Conflict | Cliffhanger / Hook | Target Duration |
| :--- | :--- | :--- | :--- | :--- |
| `ep01` | TBD | | | < 58s |
| `ep02` | TBD | | | < 58s |
| `ep03` | TBD | | | < 58s |
"""

STYLE_GUIDE_TEMPLATE = """# Visual & Acoustic Style Guide (Series Bible)

## Format & Safe Zones
- Aspect ratio: `{aspect_ratio}` ({resolution} @ {fps} fps)
- Max duration (Shorts threshold): `< {max_duration_sec}s` including endcard
- Safe zones: Keep eyes, key props, and subtitles strictly inside upper/center 60%; avoid bottom 20% and right edge UI buttons.

## Visual DNA
- Color temperature & lighting:
- Lens & camera feel (e.g., 35mm film grain, handheld realism vs locked-off clinical stillness):
- Recurring visual motifs:

## Acoustic DNA
- Room tone / ambiance beds:
- Musical / sub-bass motifs (e.g., silence vacuum, rising drone, final sub-boom):
- Voice direction notes:
"""


def init_project(
    target_dir: Path,
    title: str,
    slug: str | None,
    language: str,
    tier: str,
    aspect_ratio: str,
    resolution: str,
    fps: int,
    max_duration_sec: float,
    brand_name: str,
    force: bool,
    instagram_30fps: bool = True,
    colab_enabled: bool = False,
) -> Path:
    if tier not in SETUP_TIERS:
        raise ValueError(f"Unknown tier '{tier}'. Choose from: {', '.join(SETUP_TIERS)}")

    tier_cfg = SETUP_TIERS[tier]
    target_dir.mkdir(parents=True, exist_ok=True)
    proj_slug = slug or slugify(title)

    dirs = [
        "series_bible/characters",
        "series_bible/locations",
        "assets/characters",
        "assets/locations",
        "assets/props",
        "assets/brand",
        "assets/covers",
        "audio/shared_sfx",
        "episodes",
    ]
    for rel in dirs:
        (target_dir / rel).mkdir(parents=True, exist_ok=True)

    project_json = target_dir / "project.json"
    if not project_json.exists() or force:
        save_json(
            project_json,
            {
                "project_slug": proj_slug,
                "series_title": title,
                "language": language,
                "brand": {
                    "label_above": "Created with",
                    "name": brand_name,
                    "outro_line": "To be continued...",
                    "endcard_image": "assets/brand/endcard.png",
                    "endcard_duration_sec": 1.6,
                    "cover_base_image": "assets/covers/cover_base.jpg",
                },
                "format": {
                    "aspect_ratio": aspect_ratio,
                    "resolution": resolution,
                    "fps": fps,
                    "max_duration_sec": max_duration_sec,
                    "safe_zones": "Keep eyes, hero props, and subtitles in upper/center 60%; avoid bottom 20% and right edge.",
                },
                "hardware": {
                    "gpu": "TBD",
                    "vram_gb": 0,
                    "musetalk_dir": "",
                    "musetalk_python": "",
                    "rife_bin": "",
                    "rife_dir": "",
                    "rife_python": "",
                },
                "delivery": {
                    "instagram_30fps": {
                        "enabled": bool(instagram_30fps),
                        "target_fps": 30,
                        "provider": "auto",
                        "suffix": "_ig30",
                        "cloud_model": "fal-ai/rife/video",
                        "fal_num_frames": 4,
                        "rife_model": "rife-v4.6",
                    }
                },
                "colab": {
                    "enabled": bool(colab_enabled),
                    "gpu": "auto",
                    "lipsync_enabled": True,
                    "lipsync_steps": 25,
                    "lipsync_guidance": 1.5,
                    "upscale_enabled": True,
                    "upscale_model": "auto",
                    "upscale_resolution": 1080,
                    "color_correction": "lab",
                    "trim_to_used_window": True,
                    "trim_pad_sec": 0.45,
                },
                "pipeline": {
                    "tier": tier,
                    "image_provider": tier_cfg["image_provider"],
                    "image_model": tier_cfg["image_model"],
                    "image_fallback_models": [
                        "gemini-3-pro-image",
                        "gemini-3-pro-image-preview",
                        "gemini-3.1-flash-image",
                    ],
                    "video_provider": tier_cfg["video_provider"],
                    "video_hero_model": tier_cfg["video_hero_model"],
                    "video_insert_model": tier_cfg["video_insert_model"],
                    "video_resolution": tier_cfg["video_resolution"],
                    "tts_provider": tier_cfg["tts_provider"],
                    "sfx_provider": tier_cfg["sfx_provider"],
                    "lipsync_provider": tier_cfg["lipsync_provider"],
                },
                "audio_mastering": {
                    "target_lufs": -16.0,
                    "target_tp": -1.5,
                    "target_lra": 11.0,
                },
                "pricing": {},
            },
        )

    voices_json = target_dir / "voices.json"
    if not voices_json.exists() or force:
        save_json(
            voices_json,
            {
                "_comment": "Map character_id -> ElevenLabs (or alternative TTS) voice settings for cross-episode vocal continuity.",
                "voices": {
                    "protagonist": {
                        "display_name": "Protagonist",
                        "voice_id": "REPLACE_WITH_ELEVENLABS_VOICE_ID",
                        "model_id": "eleven_multilingual_v2",
                        "stability": 0.78,
                        "similarity_boost": 0.75,
                        "style": 0.08,
                        "speed": 1.0,
                    }
                },
            },
        )

    files_to_seed = {
        ".env.example": ENV_TEMPLATE,
        ".gitignore": GITIGNORE_TEMPLATE,
        "series_bible/story_source.md": STORY_SOURCE_TEMPLATE.format(language=language),
        "series_bible/episode_plan.md": EPISODE_PLAN_TEMPLATE,
        "series_bible/style_guide.md": STYLE_GUIDE_TEMPLATE.format(
            aspect_ratio=aspect_ratio,
            resolution=resolution,
            fps=fps,
            max_duration_sec=max_duration_sec,
        ),
    }
    for rel, content in files_to_seed.items():
        dst = target_dir / rel
        if not dst.exists() or force:
            dst.write_text(content, encoding="utf-8")

    return target_dir


def main() -> None:
    parser = argparse.ArgumentParser(description="Scaffold a new obscura-video vertical mini-series workspace.")
    parser.add_argument("--dir", type=Path, required=True, help="Target project directory")
    parser.add_argument("--title", type=str, required=True, help="Series title")
    parser.add_argument("--slug", type=str, default=None, help="Short ASCII project slug")
    parser.add_argument("--language", type=str, default="uk", help="Primary series/author language (e.g., uk, en)")
    parser.add_argument("--tier", choices=list(SETUP_TIERS.keys()), default="best-value", help="Generation tier")
    parser.add_argument("--aspect-ratio", type=str, default="9:16")
    parser.add_argument("--resolution", type=str, default="1080x1920")
    parser.add_argument("--fps", type=int, default=24)
    parser.add_argument("--max-duration", type=float, default=59.0, help="Target max duration in seconds (incl. endcard)")
    parser.add_argument("--brand-name", type=str, default="Obscura.", help="Brand name for endcard")
    parser.add_argument("--no-ig30", action="store_true", help="Disable dual 30fps Instagram Reels delivery in project.json")
    parser.add_argument("--colab", action="store_true", help="Enable automated Google Colab quality pass (LatentSync 1.6 + SeedVR2) in project.json")
    parser.add_argument("--force", action="store_true", help="Overwrite existing config/template files")
    args = parser.parse_args()

    root = init_project(
        target_dir=args.dir.resolve(),
        title=args.title,
        slug=args.slug,
        language=args.language,
        tier=args.tier,
        aspect_ratio=args.aspect_ratio,
        resolution=args.resolution,
        fps=args.fps,
        max_duration_sec=args.max_duration,
        brand_name=args.brand_name,
        force=args.force,
        instagram_30fps=not args.no_ig30,
        colab_enabled=args.colab,
    )
    print(f"Initialized obscura-video project '{args.title}' ({args.tier}) at: {root}")


if __name__ == "__main__":
    main()
