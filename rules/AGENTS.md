# obscura-video Production Rules

This plugin provides a 6-stage workflow for creating vertical 9:16 AI mini-series (YouTube Shorts / Reels / TikTok).

## Language Rule
- Skill instructions, scripts, and JSON keys are in English.
- Always conduct author interviews, reviews, creative briefs, floor plans, scripts, subtitles, and release copy in the language configured in `project.json` (`language`, e.g., `uk`, `en`). If `project.json` does not exist yet, match the user's message language.
- Image and video generation prompts (`prompt`, `motion_prompt`, ElevenLabs SFX `prompt`) should be written in clear English for maximum model fidelity, while spoken dialogue (`tts[].text`) and subtitles (`subtitles.ass`) stay in the series language.

## Stage Routing
Load the matching skill before executing any stage:
1. **New series / workspace setup / hardware tier selection** -> `obscura-project-init`
2. **Episode script polish, retention pass, location floor plans, wardrobe/footwear lock, keyframes/assets plan, budget** -> `obscura-episode-prep`
3. **Generate assets, keyframes, TTS, SFX, and assemble static animatic for review** -> `obscura-static-build`
4. **Dry-run cost approval, I2V clip render, lip-sync, and final video assembly for review** -> `obscura-video-render`
5. **Apply targeted review changes without unnecessary regeneration** -> `obscura-review-fixes`
6. **Generate series cover, endcard check, YouTube/Shorts teaser, title, description, and release pack** -> `obscura-finalize`

## Non-Negotiable Production Guardrails
- **Review gates save money:** Never run paid I2V video generation (`generate_clips.py --run`) before the author has approved the static animatic (Stage 3) and confirmed the `--dry-run` cost table (Stage 4).
- **Spatial & wardrobe lock:** Never generate keyframes without first locking character outfits/footwear for the episode and canonical location geometry (`floor_plan_*.md` with named camera axes).
- **Shorts duration discipline:** Keep total runtime (including endcard) strictly under `format.max_duration_sec` (default `59.0s` for YouTube Shorts < 60s threshold).
- **Safe zones:** Keep eyes, hero props, and burned-in ASS subtitles inside the upper/center 60% of the 9:16 frame (avoid bottom 20% and right UI column).
- **Dual-platform FPS delivery:** Keep native `24 fps` for YouTube Shorts / TikTok (`*_final.mp4`) and, when `delivery.instagram_30fps.enabled` is `true`, generate the `30 fps` Instagram Reels build (`*_final_ig30.mp4`) via neural RIFE interpolation (local GPU first, automatic cloud `fal.ai` fallback) *before* burning subtitles.
- **Optional Google Colab Quality Pass:** During Stage 1 (`obscura-project-init`), always ask the author whether they have Google Colab Compute Units and offer enabling `colab.enabled: true`. When enabled, run `colab_enhance.py --dry-run` and `--run` (via official `google-colab-cli`) after local lip-sync and before final assembly to upgrade frontal/3/4 dialogue to `LatentSync 1.6` (512×512) and upscale `720p -> 1080×1920` via `SeedVR2` while auto-terminating the remote VM on exit.
- **Surgical fixes only:** In Stage 5, diagnose the cheapest layer (timing/subtitle -> audio -> lip-sync offset -> single keyframe edit -> single clip re-roll) and always use `--only` / `--shot` rather than re-running the whole episode (including `colab_enhance.py --only <ID>` when `colab.enabled` is `true`).
