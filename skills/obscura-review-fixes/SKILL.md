---
name: obscura-review-fixes
description: >-
  Use this skill to execute Stage 5 of vertical mini-series production: triage
  author review feedback from either the static animatic or final render, apply
  the cheapest surgical fixes (timing, subtitles, audio/TTS/SFX, lip-sync
  offset/ROI, single keyframe edit, or single clip re-roll), and rebuild quickly
  without unnecessary full regeneration.
---

# Stage 5: Targeted Review Fixes (`obscura-review-fixes`)

Apply author review notes surgically, touching only the lowest-cost layer required to resolve each note, while preserving backups of previous takes.

Consult [triage-playbook.md](./references/triage-playbook.md) to map each symptom to its cheapest fix layer.

## Workflow

### 1. Triage Every Review Note into Fix Layers
List each piece of author feedback and classify it from **cheapest ($0)** to **most expensive**:
1. **Layer 1 ($0 — Assembly / Timing / Subtitles):** Shot duration trim, `clip_in_sec` shift (cuts past bad start/end frames!), `retime_segments` speed ramp, `effect_preset`, audio gain/offset/trim, ASS subtitle text/timing.
2. **Layer 2 ($0 — Lip-Sync Re-Run):** Adjust `lipsync.offset_ms`, `cheek_width`, `bbox_shift`, `roi_frac`, or `audio_trim_sec` on `<shot_id>_raw.mp4` — zero I2V spend!
3. **Layer 3 (~$0.01–$0.05 — Audio Re-Gen):** Rewrite TTS intonation/speed/split+pause `segments` or refine an ElevenLabs SFX prompt; run `generate_audio.py --only <id> --force --run`.
4. **Layer 4 (~$0.04 — Surgical Keyframe Edit):** Fix a background continuity artifact, prop duplicate, pose windup, or add a `keyframe_end` using `generate_images.py --edit` referencing the existing keyframe pixel-faithfully.
5. **Layer 5 (~$0.12–$0.48 — Single Clip Re-Roll):** Only when motion itself failed or after Layer 4 changed a keyframe — run `generate_clips.py --run --shot <ID> --force` (then re-run `run_lipsync.py --shot <ID>` if it has dialogue!).

Present the short triage table to the author if any Layer 4–5 paid re-rolls are required.

### 2. Execute Surgical Fixes in Dependency Order
Always run fixes in strict order so downstream steps pick up updated files:
1. **Keyframes (if any):**
   ```bash
   python <plugin_root>/scripts/generate_images.py --project <project_dir> \
     --edit --out episodes/epNN/keyframes/S01_02_start.jpg \
     --ref episodes/epNN/keyframes/S01_02_start.jpg \
     --prompt "Edit Image 1 pixel-faithfully: keep ... identical. Change ONLY ..."
   ```
   Inspect the edited keyframe with `read_file` before spending money on I2V!
2. **Audio (if any):**
   Update `episodes/epNN/episode.json` and run:
   ```bash
   python <plugin_root>/scripts/generate_audio.py --project <project_dir> --episode epNN --run --only <ID1,ID2> --force
   ```
3. **I2V Clips (only changed shots):**
   Update `motion_prompt` / `use_end_frame` in `episode.json`, then run:
   ```bash
   python <plugin_root>/scripts/generate_clips.py --project <project_dir> --episode epNN --run --shot <ID1,ID2> --force
   ```
4. **Lip-Sync (only affected dialogue shots):**
   Verify `offset_ms = (clip_in_sec + tts.offset_sec) * 1000`, then run:
   ```bash
   python <plugin_root>/scripts/run_lipsync.py --project <project_dir> --episode epNN --shot <ID1,ID2>
   ```
   If `project.json -> colab.enabled` is `true`, also refresh ONLY the re-rolled shot(s) through Colab so they match the episode's `1080×1920` SeedVR2 sharpness & `LatentSync 1.6` lip-sync:
   ```bash
   python <plugin_root>/scripts/colab_enhance.py --project <project_dir> --episode epNN --run --only <ID1,ID2>
   ```
5. **Subtitles & Re-Assembly:**
   Update `episodes/epNN/subtitles.ass` and `episode.json` trims/gains, then rebuild:
   ```bash
   python <plugin_root>/scripts/assemble.py --project <project_dir> --episode epNN --final
   ```
   (Use `--no-ig30` during quick intermediate fix passes, then run without `--no-ig30` to refresh both the 24 fps YouTube/TikTok master and 30 fps Instagram Reels build; or `--animatic` if still in Stage 3 review!)

### 3. Verify & Log Lessons Learned
- Re-check total duration `< format.max_duration_sec`.
- Report back to the author with a concise changelog of what changed per shot and clickable link to the updated MP4.
- If a fix uncovered a general continuity or prompting lesson (e.g., wardrobe rule, room geometry detail, voice parameter), record it in `series_bible/` so future episodes don't repeat the bug.
