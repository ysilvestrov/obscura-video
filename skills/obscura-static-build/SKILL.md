---
name: obscura-static-build
description: >-
  Use this skill to execute Stage 3 of vertical mini-series production: generate
  all new episode assets and keyframes (wave-by-wave), create visual contact
  sheets, generate TTS dialogue and Foley SFX, seed/polish ASS subtitles, and
  assemble the static animatic with audio and subtitles for author review.
---

# Stage 3: Static Animatic Build (`obscura-static-build`)

Produce a complete, watchable **static animatic** (2K keyframes with Ken Burns motion + full TTS dialogue + Foley SFX + acoustic beds + burned-in ASS subtitles + shot ID badges) and hand it to the author for review **before spending money on I2V video rendering**.

Read [audio-and-subtitles.md](./references/audio-and-subtitles.md) for ElevenLabs tips, acoustic bed design, and ASS safe-zone calibration.

## Workflow

### 1. Generate New Episode Assets (`assets.json`)
> **Quota rule:** Always generate assets and keyframes via `scripts/generate_images.py` using `GEMINI_API_KEY` or `OPENROUTER_API_KEY`. Never route 30–40 episode images through Antigravity's built-in `image-generator` tool—it will hit the per-user image quota on the first episode.

Preview first, then run wave-by-wave:

```bash
python <plugin_root>/scripts/generate_images.py --project <project_dir> --episode epNN --target assets
python <plugin_root>/scripts/generate_images.py --project <project_dir> --episode epNN --target assets --run --workers 3
```

**Visual QA pause:** Inspect the generated asset files (using `read_file` on images!) to confirm character resemblance, clothing/footwear lock, location continuity, and crisp text before generating keyframes that depend on them. Fix any bad asset immediately with `--only <asset_id> --force --run`.

### 2. Generate Episode Keyframes & Contact Sheet
Preview, run wave-by-wave (exact copies -> Wave 1 -> Wave 2), and build a labeled contact sheet:

```bash
python <plugin_root>/scripts/generate_images.py --project <project_dir> --episode epNN --target keyframes
python <plugin_root>/scripts/generate_images.py --project <project_dir> --episode epNN --target keyframes --run --workers 3 --contact-sheet
```

Inspect `episodes/epNN/keyframes/epNN_keyframes_sheet.jpg` using `read_file`! Check for:
- Wardrobe / footwear drift (e.g., sneakers instead of heels, missing collar/tag)
- Duplicate props (e.g., a cane in a character's hand AND still leaning in the background corner)
- Camera axis violations (wrong sofa side, missing doorway, wrong cheek)
- Safe-zone violations (eyes or hero props cut off in bottom 20% or right edge)

Repair any faulty keyframe right now via `generate_images.py --edit` or `--only <id> --force --run`.

### 3. Generate Audio (TTS + SFX) & Seed Subtitles
Preview the audio list, generate TTS and SFX, and seed starter ASS subtitles:

```bash
python <plugin_root>/scripts/generate_audio.py --project <project_dir> --episode epNN
python <plugin_root>/scripts/generate_audio.py --project <project_dir> --episode epNN --run --seed-subtitles
```

If shared procedural SFX (`audio/shared_sfx/`) haven't been initialized yet, run `--init-shared-sfx`.

### 4. Tune Subtitles & Assemble Static Animatic
Review `episodes/epNN/subtitles.ass` to confirm:
- Line timing matches shot starts + `tts[].offset_sec`
- Styling uses safe-zone margins (`MarginV=420`, `MarginL=110`, `MarginR=110`)
- Flashback lines use the italic `Flashback` style if applicable
- No awkward line wraps or missing punctuation

Assemble the static animatic (with shot ID badges enabled by default for easy review notes):

```bash
python <plugin_root>/scripts/assemble.py --project <project_dir> --episode epNN --animatic
```

### 5. Hand Off for Author Review
Deliver to the author (in `project.json -> language`):
1. Clickable links to the assembled animatic (`episodes/epNN/build/<slug>_epNN_animatic.mp4`) and keyframe contact sheet (`episodes/epNN/keyframes/epNN_keyframes_sheet.jpg`).
2. Total runtime check (`XX.XXs` vs `max_duration_sec`).
3. Ask the author to review:
   - Pacing, hook impact, and total length
   - Visual continuity (faces, outfits/footwear, room geometry, props)
   - Voice acting intonation, SFX placement, and subtitle readability

> **Hard Gate:** Do NOT proceed to Stage 4 (`obscura-video-render`) until the author approves the static animatic (or finishes any Stage 5 tweaks to keyframes/audio/timing).
