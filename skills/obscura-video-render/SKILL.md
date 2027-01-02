---
name: obscura-video-render
description: >-
  Use this skill to execute Stage 4 of vertical mini-series production: run a
  dry-run I2V cost check, render all video clips, run speech-window FP32
  lip-sync on dialogue shots, assemble the final 9:16 video with audio
  mastering and subtitles, and deliver it for author review.
---

# Stage 4: Final Video Render & Lip-Sync (`obscura-video-render`)

Convert the approved static animatic into a fully animated, lip-synced, color-matched vertical episode ready for author review.

Read [lipsync-and-i2v.md](./references/lipsync-and-i2v.md) before running I2V or MuseTalk.

## Workflow

### 1. Mandatory Cost Dry-Run & Confirmation
Never run paid I2V rendering blindly. First run:

```bash
python <plugin_root>/scripts/generate_clips.py --project <project_dir> --episode epNN --dry-run
```

Verify every shot shows `KF OK = True` and present the pending USD cost to the author for a quick go-ahead before running `--run`.

### 2. Render I2V Video Clips
Run parallel I2V clip generation:

```bash
python <plugin_root>/scripts/generate_clips.py --project <project_dir> --episode epNN --run --workers 4
```

**Clip Sanity Check:** After generation completes, quickly inspect any failed or borderline shots (check duration, unexpected cuts, safety rejections, or motion drift). If a clip needs a quick trim (`video.clip_in_sec`) to cut past slow windup frames, update `episode.json` rather than immediately paying for a re-roll!

### 3. Run Lip-Sync on Dialogue Shots
First inspect the lip-sync plan:

```bash
python <plugin_root>/scripts/run_lipsync.py --project <project_dir> --episode epNN --dry-run
```

Verify that each dialogue shot's `lipsync.offset_ms` equals `(clip_in_sec + tts.offset_sec) * 1000` (in raw clip coordinates!), and check if any multi-character or small-face shot needs `roi_frac` or `audio_trim_sec`.

Then execute lip-sync:

```bash
python <plugin_root>/scripts/run_lipsync.py --project <project_dir> --episode epNN --all
```

> `run_lipsync.py` automatically preserves the original raw clip at `clips/<shot_id>_raw.mp4`, runs MuseTalk 1.5 in full **FP32** strictly inside the speech window, and alpha-crossfades back to untouched raw video outside speech.

### 3b. Optional Automated Colab Quality Pass (`LatentSync 1.6` + `SeedVR2` 1080p/1440p)
When `project.json -> colab.enabled` is `true`, run the automated Colab GPU quality pass **after** local `run_lipsync.py` (so `_raw.mp4` exists for `LatentSync 1.6` and local MuseTalk stays ready as a seamless 90°-profile fallback) and **before** `assemble.py --final`:

1. Inspect pending shots, safe tail-trim savings, and Compute Units balance:
   ```bash
   python <plugin_root>/scripts/colab_enhance.py --project <project_dir> --episode epNN --dry-run
   ```
2. Run the full automated pass (packs pending `<1080p` clips -> provisions A100/L4 -> runs `LatentSync 1.6` + single-load `SeedVR2` -> downloads -> terminates VM -> backs up `720p` originals to `clips/_backup_720p/` and applies `1080×1920` clips):
   ```bash
   python <plugin_root>/scripts/colab_enhance.py --project <project_dir> --episode epNN --run
   ```
   > Original `720p` clips can be restored anytime via `--restore`. Shots already `>= 1080×1920` are automatically skipped unless `--force-all` or `--only <ID1,ID2>` is passed.

### 4. Assemble Final Episode Video (Dual-Platform Delivery)
Build the final mastered MP4(s) with burned-in ASS subtitles, flashback grading/retime, acoustic beds, 2-pass linear `-16 LUFS` loudnorm, and endcard:

```bash
python <plugin_root>/scripts/assemble.py --project <project_dir> --episode epNN --final
```

When `project.json -> delivery.instagram_30fps.enabled` is `true` (default), `--final` automatically generates **two files**:
1. `episodes/epNN/build/<slug>_epNN_final.mp4` — native **24 fps** master (YouTube Shorts & TikTok).
2. `episodes/epNN/build/<slug>_epNN_final_ig30.mp4` — **30 fps** RIFE-interpolated build for Instagram Reels (local GPU RIFE v4.6 per-shot when available, or automatic cloud `fal-ai/rife/video` fallback when local GPU cannot run it; subtitles burned natively at 30 fps after interpolation).

> During fast review iterations you can skip the 30 fps build with `--no-ig30`, and re-enable it (or force it via `--ig30`) on the final sign-off render.

### 5. Deliver for Author Review
Present to the author (in `project.json -> language`):
1. Clickable links to `episodes/epNN/build/<slug>_epNN_final.mp4` (24 fps YouTube/TikTok) and, if enabled, `episodes/epNN/build/<slug>_epNN_final_ig30.mp4` (30 fps Instagram Reels).
2. Summary of final runtime, clips rendered, lip-synced shots, Colab quality pass status & remaining CU (if enabled), interpolation backend used (local RIFE vs cloud `fal.ai`), and actual spend.
3. Ask the author to log review notes with shot IDs or timestamps (e.g., `S03_02a`, `0:19`) so Stage 5 (`obscura-review-fixes`) can apply surgical fixes cleanly.
