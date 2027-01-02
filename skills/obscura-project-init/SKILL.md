---
name: obscura-project-init
description: >-
  Use this skill when starting a new vertical 9:16 mini-series project, setting up
  its directory structure and Series Bible, collecting author creative inputs
  (title, episode plan, literary source, characters, locations), profiling local
  hardware, and recommending a Budget / Best Value / Best Quality generation setup.
---

# Stage 1: Project Initialization (`obscura-project-init`)

Set up a clean, reproducible vertical mini-series workspace and lock the creative + hardware foundation before any episode production begins.

Conduct the entire conversation and write all Series Bible files in the author's language (stored in `project.json` -> `language`).

## Workflow

### 1. Probe Hardware & Local Environment
Run the hardware probe first so recommendations are grounded in actual specs (or ask the author if they plan to run on a different machine):

```bash
python <plugin_root>/scripts/hardware_probe.py
```

Check:
- GPU vendor & VRAM (determines whether local MuseTalk 1.5 FP32 lip-sync, local RIFE 30 fps interpolation, or local image/video models are viable)
- `ffmpeg`, `ffprobe`, Python, Pillow, `rife-ncnn-vulkan`, and `google-colab-cli` (`colab`) availability & auth status

### 2. Author Creative Intake (Structured Interview)
Ask the author cleanly (grouped, not one question at a time) for:
1. **Series identity:** Working title, primary language (`uk`, `en`, etc.), genre/tone, target platforms (YouTube Shorts / TikTok 24 fps master + optional Instagram Reels 30 fps RIFE-interpolated output), and max runtime (default `< 59s` for YouTube Shorts).
2. **Literary source & episode plan:** Existing novel/story/text (path or pasted excerpt) and season/episode outline if available.
3. **Characters:** Names, ages, builds, distinguishing physical traits, signature style/wardrobe, voice personality, and relationships.
4. **Key locations:** Main recurring spaces, mood, lighting temperature, and architectural feel.
5. **Branding (optional):** Brand name for endcard, outro line (e.g., `"Далі буде..."`), and whether they already have a base cover photo/logo.
6. **Hardware confirmation & budget preference:** Confirm the probed machine (or ask their GPU/RAM/OS if running elsewhere) and present the 3 setup tiers from [hardware-tiers.md](./references/hardware-tiers.md):
   - **Budget** (~$3–5.50 / 60s episode)
   - **Best Value** (~$6–10 / 60s episode — recommended default)
   - **Best Quality** (~$14–22 / 60s episode)
7. **Google Colab availability & Quality Pass (always ask!):** Ask whether the author has a **Google Colab Pro / Pro+ / Compute Units** subscription (or unused Colab credits) and propose enabling the **automated Colab Quality Pass** (`LatentSync 1.6` 512×512 diffusion lip-sync on frontal/3/4 shots + `SeedVR2` 7B/3B FP16 neural video upscaling `720p -> 1080×1920` or `1440p` supersampling via `google-colab-cli`, ~2–6 CU/episode, zero browser uploads, auto-stops VM).
   - Explain the benefit clearly: even on the `best-value` 720p Veo tier, Colab upgrades final sharpness and close-up mouth fidelity to near-cinema 1080p/2K at zero extra OpenRouter cost.
   - If the author opts in, install `pip install google-colab-cli` (if `hardware_probe.py` reported `colab_cli: false`), walk them through the 1-time Google OAuth login (`colab usage` / `colab whoami`), and pass `--colab` to `init_project.py`.

### 3. Scaffold Workspace
Once the author confirms the details and chosen tier, initialize the directory tree:

```bash
python <plugin_root>/scripts/init_project.py \
  --dir <project_dir> \
  --title "<Series Title>" \
  --language <lang> \
  --tier <budget|best-value|best-quality> \
  --brand-name "<Brand>" \
  [--colab]
```

Then populate:
- `project.json` — fill in `hardware` (`gpu`, `vram_gb`, `musetalk_dir`, `musetalk_python`, `rife_bin`), `delivery.instagram_30fps` (`enabled`: `true`/`false`, `provider`: `"auto"` for local-GPU-first with automatic cloud `fal.ai` fallback), `colab` (`enabled`: `true`/`false`, `gpu`: `"auto"`, `upscale_resolution`: `1080` or `1440`), `brand` localized strings, and any custom `pricing`.
- `series_bible/story_source.md` — premise, logline, literary source links/notes.
- `series_bible/episode_plan.md` — episode table with beats & cliffhangers.
- `series_bible/style_guide.md` — lighting Kelvin range, camera feel, 9:16 safe zones, acoustic motifs.
- `series_bible/characters/<char_id>.md` — one canonical sheet per main character (physical invariants + base wardrobe + voice notes).
- `series_bible/locations/<loc_id>.md` — initial location notes (detailed floor plans with camera axes are locked in Stage 2).
- `voices.json` — character speaker entries (prompt the author to supply ElevenLabs `voice_id`s or help pick voices via ElevenLabs MCP if connected).

### 4. Seed Shared Brand & Procedural Audio Assets
1. Generate the reusable procedural SFX (`sfx_silence_vacuum.wav`, `sfx_tension_drone.wav`, `sfx_sub_boom.wav`):
   ```bash
   python <plugin_root>/scripts/generate_audio.py --project <project_dir> --init-shared-sfx
   ```
2. Render the series endcard (`assets/brand/endcard.png`):
   ```bash
   python <plugin_root>/scripts/make_endcard.py --project <project_dir>
   ```
3. Remind the author to copy `.env.example` -> `.env` and populate only the API keys required by their selected tier (`GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `ELEVENLABS_API_KEY`, plus optional `FAL_KEY` if using cloud RIFE 30 fps interpolation without a local GPU).

## Exit Checklist (Verify Before Stage 2)
- [ ] Workspace layout matches [project-structure.md](./references/project-structure.md).
- [ ] `project.json` has verified `language`, `format`, `hardware`, `delivery.instagram_30fps`, `colab`, and `pipeline.tier`.
- [ ] If `colab.enabled` is `true`, `google-colab-cli` is installed and authenticated (`colab whoami` / `colab usage` verified).
- [ ] Series Bible captures source material, characters, locations, and style guide.
- [ ] Shared procedural SFX and `assets/brand/endcard.png` exist on disk.
- [ ] Author confirmed the setup tier and knows which API keys to place in `.env`.
