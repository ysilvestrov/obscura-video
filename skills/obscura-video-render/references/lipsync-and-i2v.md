# I2V Motion Prompting & Speech-Window FP32 Lip-Sync Guide

## 1. I2V Motion Prompt Craft (Veo 3.1 Fast / Lite)
- **Start every prompt with shot stability:** Begin with `"Single continuous shot, no cuts."` (or `"Locked subtle handheld close-up, no cuts."`) to prevent the model from hallucinating internal cuts.
- **Explicit spatial trajectories:** Describe direction in **viewer coordinates** (`"whips right arm swiftly DOWNWARD AND TO THE LEFT toward the lower-left edge of the frame"`) and state negative constraints (`"no second swing, no victim in frame, no extra hands"`).
- **Use Start + End Keyframes (`first_frame` + `last_frame`) strategically:**
  - Ideal for: controlled arm movements that must freeze cleanly without contact, door slams, bottle alignment on a shelf, pencil underlines locked to 2K Cyrillic text.
  - Keep transitions short (4s) so the interpolation stays crisp and linear.
- **Avoid 8s+ monolithic clips:** Prefer 4s (and 6s for calm dialogue/tracking). Trim dead windup frames in `assemble.py` via `video.clip_in_sec` (e.g., `clip_in_sec: 0.30`).

## 2. MuseTalk 1.5 FP32 Speech-Window Lip-Sync
Running lip-sync across an entire 4–6s clip often degrades jaw sharpness during silent frames or causes mouth jitter when a character turns away. `run_lipsync.py` solves this with four built-in techniques:
1. **Full FP32 Precision:** Never passes `--use_float16`. Sets `TORCH_COMPILE_DISABLE=1` for stability on Windows / RTX 50-series GPUs.
2. **Speech-Window Compositing:** Extracts only `[speech_start - 0.22s, speech_start + speech_dur + 0.22s]`, runs MuseTalk on that sub-clip, and composites it back onto untouched `<shot_id>_raw.mp4` with a `0.12s` alpha fade-in/out. Non-speaking frames stay 100% original I2V quality!
3. **Speaker ROI Crop (`roi_frac: [x, y, w, h]`):** Essential when two characters are in frame or a face is small in a wide shot (e.g., `[0.34, 0.25, 0.30, 0.22]`). Crops around the speaking face, runs MuseTalk on the crop, and overlays cleanly back at `(x, y)`.
4. **Cutoff Audio Trim (`audio_trim_sec`):** If a character turns away mid-line or a door slams mid-sentence, set `audio_trim_sec` so MuseTalk stops animating lips right as the face leaves view while the full audio plays (or gets cut by SFX in `assemble.py`).

## 3. Coordinate Rule: `clip_in_sec` vs `lipsync.offset_ms`
**Critical alignment formula:**
- `assemble.py` trims `clips/<id>.mp4` starting at `video.clip_in_sec` and places TTS at `shot_timeline_start + tts.offset_sec`.
- `run_lipsync.py` operates on the **untrimmed** `clips/<id>_raw.mp4`.
- Therefore:
  $$\text{lipsync.offset\_ms} = \text{round}\big((\text{clip\_in\_sec} + \text{tts.offset\_sec}) \times 1000\big)$$
- Example: if `clip_in_sec = 0.30` and `tts.offset_sec = 3.60`, set `lipsync.offset_ms = 3900`.
- Remember: whenever you regenerate a clip with `generate_clips.py --force`, it automatically backs up `<id>_raw.mp4` -> `<id>_raw_bak.mp4` so `run_lipsync.py` won't accidentally reuse the old raw video!

## 4. 24 fps Master vs 30 fps Instagram Reels Interpolation
- **Native I2V FPS is 24 fps:** Veo 3.1 Fast/Lite and Wan 3.0 all generate native 24 fps frames. Never use simple frame-duplication (`ffmpeg -r 30`) — it introduces 4:1 cadence judder on motion.
- **Per-Shot Local RIFE v4.6 (`rife-ncnn-local`):** `assemble.py --final` interpolates each shot segment independently *before* concatenating and *before* burning ASS subtitles, using arbitrary timestep (`-n`) to hit exact 30 fps per shot. The static endcard is rendered natively at 30 fps, and ASS subtitles are burned at 30 fps so typography stays sharp and zero cross-cut ghosting occurs.
- **Automatic Cloud Fallback (`fal-cloud`):** If the local machine has no capable GPU (or local RIFE is not installed), `provider: "auto"` automatically routes the pre-subtitle assembled video to `fal-ai/rife/video` (`FAL_KEY`) with `use_scene_detection: true`, then normalizes to exact 30 fps and burns native 30 fps subtitles locally.
- **Standalone tool:** You can also interpolate any existing MP4 directly with `python scripts/interpolate_fps.py --project . --input in.mp4 --output out_ig30.mp4 --target-fps 30`.

## 5. Automated Colab Quality Pass (`LatentSync 1.6` + `SeedVR2`)
When `project.json -> colab.enabled` is `true`, `scripts/colab_enhance.py` connects headlessly to Google Colab GPUs (`A100` preferred, automatic `L4` fallback) via `google-colab-cli`:
1. **Hybrid Lip-Sync Order:** Always run local `run_lipsync.py` first. On Colab, `LatentSync 1.6` (512×512) reads pristine `<shot_id>_raw.mp4` + `episode.json` speech windows & `roi_frac`, upgrading frontal and 3/4 dialogue shots to razor-sharp 512×512 diffusion mouth synthesis. On pure 90° side-profile shots (where frontal face detectors decline), `colab_remote_worker.py` automatically falls back to the local MuseTalk clip.
2. **Neural Upscaling (`SeedVR2` after Lip-Sync):** Upscaling *after* lip-sync unifies skin pores, teeth, lip edges, and 35mm grain across the whole `1080×1920` frame using `--color_correction lab` so Veo's color grade and shot-to-shot continuity remain locked (and Cyrillic prop text stays crisp).
3. **Speed & Credit Optimizations:**
   - **Safe Tail-Trimming (`trim_to_used_window: true`):** Preserves `0.0s` start so `video.clip_in_sec` never shifts, trims unused frames beyond `clip_in_sec + used_dur + trim_pad_sec` (never trims `reverse: true` clips), saving ~25–40% GPU time.
   - **Single-Load Directory Batch + Tiled VAE:** Passes the episode clip folder to `inference_cli.py` with `--cache_dit --cache_vae --vae_encode_tiled --vae_decode_tiled`, loading weights once per episode and allowing larger `4n+1` temporal batch sizes.
   - **Zero Idle Burn:** `colab_enhance.py` always runs `colab stop` in a `finally:` block and backs up original `720p` clips into `episodes/epNN/clips/_backup_720p/`.
