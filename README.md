# obscura-video

A 6-stage skill suite and data-driven Python/FFmpeg toolkit for producing **vertical 9:16 AI mini-series** (YouTube Shorts, Instagram Reels, TikTok) — from initial concept and hardware tiering to static animatic review, I2V rendering, local FP32 lip-sync, surgical review fixes, and release packaging.

Compatible with both **Google Antigravity** (`plugin.json` + `rules/` + `skills/`) and **Claude Code** (`.claude-plugin/` + `skills/`).

---

## The 6-Stage Pipeline

| Stage | Skill | Purpose | Key Scripts |
| :--- | :--- | :--- | :--- |
| **1. Project Init** | `obscura-project-init` | Scaffold series directory tree & Series Bible, interview author (title, source, characters, locations, Google Colab availability), probe hardware, choose `budget` / `best-value` / `best-quality` tier | `hardware_probe.py`, `init_project.py`, `generate_audio.py --init-shared-sfx`, `make_endcard.py` |
| **2. Episode Prep** | `obscura-episode-prep` | Retention script pass (`< 60s`), canonical location floor plans & camera axes, strict episode wardrobe/footwear lock, wave-based assets/keyframes plan, budget estimate | `estimate_budget.py` |
| **3. Static Build** | `obscura-static-build` | Generate assets & 2K keyframes (waves + contact sheet), synthesize TTS & Foley SFX, seed ASS safe-zone subtitles, assemble static animatic for author review | `generate_images.py`, `generate_audio.py`, `assemble.py --animatic` |
| **4. Video Render** | `obscura-video-render` | Confirm `--dry-run` I2V cost, generate parallel 9:16 I2V clips, run speech-window FP32 lip-sync, optional automated Colab GPU quality pass (`LatentSync 1.6` + `SeedVR2` 1080p/1440p), assemble mastered final 24 fps (YouTube/TikTok) + optional RIFE 30 fps (Instagram Reels) videos | `generate_clips.py`, `run_lipsync.py`, `colab_enhance.py`, `interpolate_fps.py`, `assemble.py --final` |
| **5. Review Fixes** | `obscura-review-fixes` | Triage review feedback to the cheapest fix layer ($0 timing/subs -> lip-sync offset/ROI -> single audio -> surgical `--edit` keyframe -> single clip re-roll) | `generate_images.py --edit`, `generate_audio.py --only`, `generate_clips.py --shot`, `run_lipsync.py --shot`, `assemble.py` |
| **6. Finalize** | `obscura-finalize` | Render consistent series cover, verify endcard & final MP4 specs, author YouTube Shorts / Reels / TikTok release pack (titles, teaser, description, pinned comment, tags) | `make_cover.py`, `make_endcard.py` |

---

## Setup Tiers (Per ~60s Episode)

Run `python scripts/hardware_probe.py` in Stage 1 to inspect your local GPU/VRAM and pick one of three built-in tiers:

| Tier | Image Gen | Video I2V (9:16) | Lip-Sync | Est. Cost / Ep |
| :--- | :--- | :--- | :--- | :--- |
| **`budget`** | Gemini 3.1 Flash Image | 100% Veo 3.1 Lite (720p) | Local MuseTalk 1.5 FP32 ($0) or profile framing | `$3.00 – $5.50` |
| **`best-value`** *(Recommended)* | Gemini 3 Pro Image (2K) | Veo 3.1 Fast (hero) + Veo 3.1 Lite (inserts) | Local MuseTalk 1.5 FP32 speech-window ($0) | `$6.00 – $10.00` |
| **`best-quality`** | Gemini 3 Pro Image (2K) | Veo 3.1 Standard (1080p hero) + Fast (inserts) | Local MuseTalk 1.5 FP32 or Cloud Sync.so | `$14.00 – $22.00` |

---

## Installation

### Prerequisites
- **Python 3.10+** and `Pillow` (`pip install -r requirements.txt`)
- **FFmpeg & ffprobe** on `PATH`
- **Dedicated Image API key (`GEMINI_API_KEY` or `OPENROUTER_API_KEY`)** in `.env`
- *(Optional, for local $0 lip-sync)* NVIDIA CUDA GPU (8+ GB VRAM recommended) + [MuseTalk 1.5](https://github.com/TMElyralab/MuseTalk) in an isolated venv
- *(Optional, for local $0 30 fps Instagram Reels interpolation)* Vulkan/CUDA GPU + [rife-ncnn-vulkan](https://github.com/nihui/rife-ncnn-vulkan/releases) in `tools/rife-ncnn-vulkan/` — or set `FAL_KEY` in `.env` for automatic cloud RIFE (`fal-ai/rife/video`, ~$0.05/ep) when no local GPU is available
- *(Optional, for automated Colab GPU Quality Pass)* Google Colab Compute Units + `pip install google-colab-cli` (1-time `colab usage` OAuth login) for headless `LatentSync 1.6` (512×512) + `SeedVR2` (7B/3B FP16 `720p -> 1080×1920` / `1440p`) enhancement

> **Important (Antigravity image quota warning):** A single 60-second vertical episode typically requires **30–40 image generations** (character/location/prop assets + start/end keyframes + surgical review edits). If you use Antigravity's built-in `image-generator` tool instead of `scripts/generate_images.py` with your own `GEMINI_API_KEY` or `OPENROUTER_API_KEY`, you will hit the Antigravity image quota on the very first episode. Always run batch asset/keyframe generation through `scripts/generate_images.py` via direct Gemini API or OpenRouter.

### Install as an Antigravity Plugin
Clone or copy this repository into your workspace `.agents/plugins/obscura-video` or global `~/.gemini/config/plugins/obscura-video`, or register its path in `plugins.json`.

### Install as a Claude Code Plugin
```bash
/plugin marketplace add ysilvestrov/obscura-video
/plugin install obscura-video
```

---

## Quick CLI Usage

```bash
# 1. Probe hardware and initialize a new series project
python scripts/hardware_probe.py
python scripts/init_project.py --dir ../my-series --title "My Series" --language uk --tier best-value
python scripts/generate_audio.py --project ../my-series --init-shared-sfx
python scripts/make_endcard.py --project ../my-series

# 2. Estimate episode budget (after Stage 2 writes episodes/ep01/episode.json)
python scripts/estimate_budget.py --project ../my-series --episode ep01 --compare-tiers

# 3. Stage 3 — Static animatic build
python scripts/generate_images.py --project ../my-series --episode ep01 --target assets --run
python scripts/generate_images.py --project ../my-series --episode ep01 --target keyframes --run --contact-sheet
python scripts/generate_audio.py --project ../my-series --episode ep01 --run --seed-subtitles
python scripts/assemble.py --project ../my-series --episode ep01 --animatic

# 4. Stage 4 — Final video render, lip-sync, optional Colab Quality Pass & dual-platform delivery
python scripts/generate_clips.py --project ../my-series --episode ep01 --dry-run
python scripts/generate_clips.py --project ../my-series --episode ep01 --run --workers 4
python scripts/run_lipsync.py --project ../my-series --episode ep01 --all
# Optional (if project.json -> colab.enabled is true): LatentSync 1.6 + SeedVR2 1080p/1440p on Colab A100/L4
python scripts/colab_enhance.py --project ../my-series --episode ep01 --dry-run
python scripts/colab_enhance.py --project ../my-series --episode ep01 --run
python scripts/assemble.py --project ../my-series --episode ep01 --final
# Optional: toggle Instagram 30 fps output per run (--no-ig30 / --ig30) or in project.json -> delivery.instagram_30fps.enabled
# Optional: interpolate any standalone video directly
python scripts/interpolate_fps.py --project ../my-series --input in_24fps.mp4 --output out_ig30.mp4 --target-fps 30

# 5. Stage 5 — Surgical review fix example
python scripts/generate_images.py --project ../my-series --edit \
  --out ../my-series/episodes/ep01/keyframes/S01_02_start.jpg \
  --ref ../my-series/episodes/ep01/keyframes/S01_02_start.jpg \
  --prompt "Edit Image 1 pixel-faithfully: remove duplicate prop on the far left."
python scripts/generate_clips.py --project ../my-series --episode ep01 --run --shot S01_02 --force
python scripts/run_lipsync.py --project ../my-series --episode ep01 --shot S01_02
python scripts/assemble.py --project ../my-series --episode ep01 --final

# 6. Stage 6 — Episode cover
python scripts/make_cover.py --project ../my-series --episode ep01
```

---

## Language Design
All skill instructions, CLI scripts, and JSON schemas are authored in English for maximum portability across models. Every skill automatically conducts author interviews, writes Series Bible entries, scripts, subtitles, and YouTube release packs in the language configured in `project.json -> language` (e.g., `uk`, `en`).

## Running Tests
```bash
python -m unittest discover -s tests -v
```

## License
MIT
