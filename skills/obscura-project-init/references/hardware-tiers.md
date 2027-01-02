# Hardware Profiling & Generation Setup Tiers

Use this matrix in Stage 1 (`obscura-project-init`) after running `hardware_probe.py` to propose clear choices to the author.

## 1. Hardware Capability Matrix

| Local Machine Profile | Images (Refs & Keyframes) | Video (I2V 9:16 Clips) | Lip-Sync | 24->30 fps Reels Interpolation | FFmpeg Assembly |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **No CUDA GPU / CPU-only Laptop** | Cloud API (Gemini / OpenRouter) | Cloud API (OpenRouter Veo 3.1) | Cloud API (Sync.so) or avoid tight front-mouth shots | **Cloud RIFE (`fal-ai/rife/video` via `FAL_KEY`, ~$0.05/ep)** | Local CPU (fast) |
| **Apple Silicon (M1–M4)** | Cloud API (Gemini / OpenRouter) | Cloud API (OpenRouter Veo 3.1) | Cloud API (Sync.so) or profile framing | **Local RIFE v4.6 (`rife-ncnn-vulkan` MoltenVK, $0)** or Cloud `fal.ai` | Local CPU/VideoToolbox |
| **NVIDIA 4–6 GB VRAM** (RTX 3050/3060) | Cloud API recommended | Cloud API (OpenRouter Veo 3.1) | Local MuseTalk 1.5 FP16 (6 GB+) or Cloud fallback | **Local RIFE v4.6 (`rife-ncnn-vulkan`, $0)** | Local CPU/NVENC |
| **NVIDIA 8–16 GB VRAM** (RTX 4060/4070/5070) | Cloud API (Gemini 3 Pro 2K for multi-ref consistency) | Cloud API (OpenRouter Veo 3.1 Fast/Lite) | **Local MuseTalk 1.5 FP32 ($0/clip — optimal!)** | **Local RIFE v4.6 (`rife-ncnn-vulkan`, $0 — per-shot!)** | Local CPU/NVENC |
| **NVIDIA 24+ GB VRAM** (RTX 3090/4090/5090) | Local Flux.1 Dev / ComfyUI OR Gemini 3 Pro 2K | Local Wan 2.1/2.2 14B (slow) OR Cloud Veo 3.1 (fast, reliable) | **Local MuseTalk 1.5 FP32 ($0/clip)** | **Local RIFE v4.6 (`rife-ncnn-vulkan` or Practical-RIFE, $0)** | Local CPU/NVENC |

> **Field lesson:** Even with an 8–12 GB GPU (e.g., RTX 5070 Laptop), running **MuseTalk 1.5 in FP32 locally** saves $2–$5 per episode with sharper mouth boundaries than cloud defaults, while **Gemini 3 Pro Image (2K)** + **Veo 3.1 Fast/Lite** via API wins decisively on character/location continuity and turnaround speed.
>
> **Antigravity image quota warning:** One episode requires **30–40 image generations** (new assets + start/end keyframes + review edits). Do **not** rely on Antigravity's built-in `image-generator` tool for episode production—users will exhaust their quota on the very first episode. Always configure a direct `GEMINI_API_KEY` or `OPENROUTER_API_KEY` in `.env` and run `scripts/generate_images.py`.

## 2. Three Setup Tiers (Per ~55–60s Episode, ~16–20 Shots)

### Tier 1: `budget` (~$3.00–$5.50 / episode)
- **Images:** `gemini-3.1-flash-image` (~$0.02/img)
- **Video I2V:** 100% `google/veo-3.1-lite` ($0.03/sec, 720p, 4s clips)
- **TTS & SFX:** ElevenLabs Starter/Creator for key dialogue + heavy use of free FFmpeg procedural SFX (`ffmpeg-synth`)
- **Lip-Sync:** Local MuseTalk 1.5 FP32 ($0) if NVIDIA >= 10 GB VRAM, otherwise frame dialogue over-the-shoulder / profile to minimize lip-sync shots
- **Best for:** Rapid prototyping, testing hooks/retention on a new channel, high-volume output.

### Tier 2: `best-value` (~$6.00–$10.00 / episode) — **Recommended**
- **Images:** `gemini-3-pro-image` (direct Gemini API, 2K resolution, multi-reference continuity, ~$0.04/img)
- **Video I2V:** Hybrid routing via OpenRouter Video API:
  - `google/veo-3.1-fast` ($0.08/sec, 720p, 4s/6s) for hero character performance, action beats, and start+end frame transitions
  - `google/veo-3.1-lite` ($0.03/sec, 720p, 4s) for macro inserts, object close-ups, and still reactions
- **TTS & SFX:** ElevenLabs (`eleven_multilingual_v2` + `eleven_v3` for expressive gasps/whispers + `/v1/sound-generation` Foley) + shared FFmpeg synth beds
- **Lip-Sync:** Local MuseTalk 1.5 FP32 with speech-window compositing ($0/clip)
- **Best for:** Consistent cinematic drama / thriller vertical series ready for YouTube Shorts, Reels, and TikTok.

### Tier 3: `best-quality` (~$14.00–$22.00 / episode)
- **Images:** `gemini-3-pro-image` (2K) with dedicated Wave 1 / Wave 2 continuity passes
- **Video I2V:** `google/veo-3.1` ($0.20/sec, 1080p) for hero shots + `google/veo-3.1-fast` ($0.08/sec) for inserts
- **TTS & SFX:** ElevenLabs custom cloned/designed voices + bespoke per-shot Foley layers
- **Lip-Sync:** Local MuseTalk 1.5 FP32 (or Cloud Sync.so Pro if no GPU)
- **Best for:** Flagship pilot episodes, trailers, sponsor showcases.

## 3. Local MuseTalk 1.5 Quick Setup Notes (NVIDIA CUDA)
When the author chooses local lip-sync:
1. Clone MuseTalk into `<project>/tools/MuseTalk` (or a shared folder referenced by `project.json -> hardware.musetalk_dir`).
2. Create an isolated venv (`<project>/.venv_lipsync`) with PyTorch CUDA and MuseTalk requirements, and download `models/musetalkV15/unet.pth` + `musetalk.json`.
3. Record both paths in `project.json`:
   ```json
   "hardware": {
     "gpu": "NVIDIA RTX 5070",
     "vram_gb": 12,
     "musetalk_dir": "tools/MuseTalk",
     "musetalk_python": ".venv_lipsync/Scripts/python.exe"
   }
   ```
4. Always run FP32 (never `--use_float16`) and set `TORCH_COMPILE_DISABLE=1` on Windows/Blackwell GPUs (`run_lipsync.py` sets this automatically).

## 4. Instagram Reels 30 fps Frame Interpolation (Local RIFE vs Cloud fal.ai)
I2V generators (Veo 3.1, Wan 3.0) output natively at **24 fps**, which is ideal for YouTube Shorts and TikTok, while Instagram Reels recommends **30 fps**.
When `project.json -> delivery.instagram_30fps.enabled` is `true`, `assemble.py --final` outputs **two files**:
1. `<slug>_epNN_final.mp4` — native **24 fps** master (YouTube Shorts / TikTok).
2. `<slug>_epNN_final_ig30.mp4` — **30 fps** RIFE-interpolated build for Instagram Reels (interpolated *before* burning ASS subtitles so text stays razor-sharp at 30 fps).

With `provider: "auto"` (default):
- **Local GPU capable (NVIDIA >= 4 GB VRAM or Apple Silicon) + `rife-ncnn-vulkan` installed:** runs **local RIFE v4.6** (`$0`) per shot with arbitrary timestep (`-n`), preventing any cross-cut frame blending. Download the portable `nihui/rife-ncnn-vulkan` release into `<project>/tools/rife-ncnn-vulkan/` and record `hardware.rife_bin` in `project.json`.
- **No capable local GPU (or local RIFE not installed) + `FAL_KEY` in `.env`:** automatically falls back to **cloud RIFE (`fal-ai/rife/video`)** with `use_scene_detection: true` (~`$0.05`/episode).
- **Toggle on/off anytime:** set `delivery.instagram_30fps.enabled` in `project.json` (or per-episode in `episode.json`), or override on CLI via `--ig30` / `--no-ig30`.

## 5. Optional Automated Google Colab Quality Pass (`LatentSync 1.6` + `SeedVR2`)
If the author has a **Google Colab Pro / Pro+ / Compute Units** subscription (or unused Colab credits), always offer enabling `project.json -> colab.enabled: true` during Stage 1.

- **What it upgrades (especially valuable on `budget` and `best-value` 720p tiers):**
  1. **Stage 1 — `LatentSync 1.6` (512×512 diffusion lip-sync):** replaces softer 256×256 local MuseTalk mouth regions on frontal and 3/4 dialogue shots while automatically falling back to local MuseTalk on extreme 90° side profiles (where frontal detectors decline).
  2. **Stage 2 — `SeedVR2` (`7B FP16` on A100 / `3B FP16` on L4):** neural video upscaler converting `720×1280` I2V clips into true crisp `1080×1920` (or `1440×2560` supersampling) with perceptual `lab` color lock, restoring skin/fabric texture and unifying lip-sync edges across the frame.
- **Efficiency & Credit Cost:** `scripts/colab_enhance.py` uses official `google-colab-cli` (no browser needed after 1-time OAuth), safe tail-trimming (keeps `0.0s` start so `clip_in_sec` never shifts, trims unused tail frames past `duration_sec + 0.45s`), single-load directory batching (`--cache_dit` / `--cache_vae`), tiled VAE, and guaranteed `colab stop` on exit. Typical spend: **~2–6 CU per ~60s episode** (A100 preferred with automatic L4 fallback).
- **One-time setup:**
  ```bash
  pip install google-colab-cli
  colab usage   # opens 1-time Google OAuth consent, cached in OS keyring
  ```
