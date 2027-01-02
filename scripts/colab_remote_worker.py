"""Optimized remote GPU worker executed on Google Colab via `google-colab-cli` (`colab exec`).

Stage 1: LatentSync 1.6 (512x512 diffusion lip-sync) on dialogue shots from `episode.json`
         with speech-window compositing, `roi_frac` cropping, and automatic MuseTalk fallback
         for extreme side-profile shots.
Stage 2: SeedVR2 (7B FP16 on A100 / 3B FP16 on L4) neural video upscaler (720p -> 1080p / 1440p)
         with three major optimizations:
           1) Safe tail-trimming (keeps 0.0s start so `clip_in_sec` never shifts, trims unused
              frames past `clip_in_sec + used_dur + trim_pad_sec` — saves ~25-40% frames).
           2) Single-invocation directory batching + `--cache_dit` / `--cache_vae` so the 7-14 GB
              model loads ONCE per episode instead of once per clip.
           3) `--vae_encode_tiled` / `--vae_decode_tiled` enabling larger temporal `batch_size`
              (4n+1) without VRAM OOM on L4 (22 GB) and A100 (40/80 GB).

Configured via environment variables (passed by `scripts/colab_enhance.py`):
  OBSCURA_EPISODE           e.g. ep04
  OBSCURA_DRIVE_ROOT        e.g. /content/drive/MyDrive/obscura-colab
  OBSCURA_BUNDLE_ZIP        e.g. /content/ep04_colab_in.zip
  OBSCURA_OUT_ZIP           e.g. /content/ep04_colab_out.zip
  OBSCURA_RUN_LATENTSYNC    1 / 0 (default 1)
  OBSCURA_RUN_SEEDVR2       1 / 0 (default 1)
  OBSCURA_SEEDVR2_MODEL     auto | seedvr2_ema_7b_fp16.safetensors | seedvr2_ema_3b_fp16.safetensors
  OBSCURA_SEEDVR2_RES       1080 | 1440 (default 1080)
  OBSCURA_COLOR_CORRECTION  lab | wavelet | adain | none (default lab)
  OBSCURA_BATCH_SIZE        0 (auto 4n+1) or integer
  OBSCURA_LS_STEPS          default 25
  OBSCURA_LS_GUIDANCE       default 1.5
  OBSCURA_LS_SEED           default 1247
  OBSCURA_TRIM_USED         1 / 0 (default 1 — safe tail trim preserving 0.0s & clip_in_sec)
  OBSCURA_TRIM_PAD          tail safety margin in seconds (default 0.45)
  OBSCURA_ONLY_SHOTS        comma-separated shot IDs or empty
  OBSCURA_FORCE             1 / 0 (default 0)
"""
from __future__ import annotations

import gc
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import Any

import torch

EPISODE = os.environ.get("OBSCURA_EPISODE", "ep01").strip()
DRIVE_ROOT_STR = os.environ.get("OBSCURA_DRIVE_ROOT", "/content/drive/MyDrive/obscura-colab").strip()
BUNDLE_ZIP = Path(os.environ.get("OBSCURA_BUNDLE_ZIP", f"/content/{EPISODE}_colab_in.zip"))
OUT_ZIP = Path(os.environ.get("OBSCURA_OUT_ZIP", f"/content/{EPISODE}_colab_out.zip"))
RUN_LATENTSYNC = os.environ.get("OBSCURA_RUN_LATENTSYNC", "1") == "1"
RUN_SEEDVR2 = os.environ.get("OBSCURA_RUN_SEEDVR2", "1") == "1"
SEEDVR2_MODEL_REQ = os.environ.get("OBSCURA_SEEDVR2_MODEL", "auto").strip()
SEEDVR2_RES = int(os.environ.get("OBSCURA_SEEDVR2_RES", "1080"))
COLOR_CORRECTION = os.environ.get("OBSCURA_COLOR_CORRECTION", "lab").strip()
BATCH_SIZE_REQ = int(os.environ.get("OBSCURA_BATCH_SIZE", "0"))
LS_STEPS = int(os.environ.get("OBSCURA_LS_STEPS", "25"))
LS_GUIDANCE = float(os.environ.get("OBSCURA_LS_GUIDANCE", "1.5"))
LS_SEED = int(os.environ.get("OBSCURA_LS_SEED", "1247"))
TRIM_USED = os.environ.get("OBSCURA_TRIM_USED", "1") == "1"
TRIM_PAD_SEC = float(os.environ.get("OBSCURA_TRIM_PAD", "0.45"))
ONLY_RAW = os.environ.get("OBSCURA_ONLY_SHOTS", "").strip()
FORCE_OVERWRITE = os.environ.get("OBSCURA_FORCE", "0") == "1"

WINDOW_PAD_SEC = 0.22
FADE_SEC = 0.12


def log(msg: str) -> None:
    print(msg, flush=True)


def ffprobe_info(path: Path) -> dict[str, Any]:
    out = subprocess.check_output(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration:stream=codec_type,width,height,r_frame_rate,pix_fmt",
            "-of", "json", str(path),
        ],
        text=True,
    )
    d = json.loads(out)
    dur = float(d["format"]["duration"])
    vs = [st for st in d["streams"] if st.get("codec_type") == "video"]
    if not vs:
        return {"duration": dur, "width": 0, "height": 0, "fps": "24/1", "pix_fmt": ""}
    v = vs[0]
    return {
        "duration": dur,
        "width": int(v["width"]),
        "height": int(v["height"]),
        "fps": v.get("r_frame_rate", "24/1"),
        "pix_fmt": v.get("pix_fmt", ""),
    }


def parse_fps(fps_str: str) -> float:
    if "/" in str(fps_str):
        num, den = str(fps_str).split("/", 1)
        return float(num) / float(den)
    return float(fps_str)


def compute_safe_tail_duration(shot: dict[str, Any], src_dur: float, pad_sec: float) -> float:
    """Compute safe end timestamp from 0.0s so clip_in_sec, speed, and retime_segments stay valid."""
    vid = shot.get("video") or {}
    # Never trim reversed clips because reverse starts from the end of the source clip.
    if vid.get("reverse"):
        return src_dur

    clip_in = float(vid.get("clip_in_sec") or 0.0)
    dur = float(shot.get("duration_sec") or src_dur)
    speed = float(vid.get("speed") or 1.0)

    needed = clip_in + dur * max(speed, 1.0)
    retime = vid.get("retime_segments") or []
    if retime:
        max_seg_end = max(float(seg.get("end") or 0.0) for seg in retime)
        needed = max(needed, max_seg_end)

    # Also cover any enabled lipsync audio window if present
    for t in shot.get("tts") or []:
        ls = t.get("lipsync")
        if isinstance(ls, dict) and ls.get("enabled"):
            ls_start = float(ls.get("offset_ms") or 0.0) / 1000.0
            needed = max(needed, ls_start + dur)

    target = needed + pad_sec
    # Only trim if we actually save at least 0.35s (otherwise keep untouched)
    if target < src_dur - 0.35:
        return max(0.8, round(target, 3))
    return src_dur


def pip_install_filtered(req_path: Path, extra_pkgs: list[str] | None = None) -> None:
    skip = {"torch", "torchvision", "torchaudio", "triton", "xformers", "decord", "numpy", "opencv-python"}
    unpin = {
        "mediapipe", "av", "diffusers", "transformers", "accelerate", "huggingface-hub",
        "einops", "omegaconf", "kornia", "scenedetect", "insightface", "onnxruntime-gpu",
    }
    lines: list[str] = []
    if req_path.exists():
        for raw in req_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or line.startswith("--"):
                continue
            pkg = line.split("==")[0].split(">=")[0].split("<=")[0].split("~=")[0].split("[")[0].strip().lower()
            if pkg in skip:
                continue
            lines.append(pkg if ("==" in line and pkg in unpin) else line)
    if extra_pkgs:
        lines.extend(extra_pkgs)
    tmp_req = Path("/content/_filtered_reqs.txt")
    tmp_req.write_text("\n".join(lines) + "\n", encoding="utf-8")
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", str(tmp_req)], check=True)


def resolve_storage_root() -> tuple[Path, bool]:
    drive_my = Path("/content/drive/MyDrive")
    if drive_my.exists():
        req = Path(DRIVE_ROOT_STR)
        if req.exists():
            return req, True
        alt = drive_my / ("obscura_colab" if req.name == "obscura-colab" else "obscura-colab")
        if alt.exists():
            return alt, True
        req.mkdir(parents=True, exist_ok=True)
        return req, True
    local_root = Path("/content/obscura_cache")
    local_root.mkdir(parents=True, exist_ok=True)
    return local_root, False


def normalize_output_clip(src_mp4: Path, dst_mp4: Path, fps_num: float) -> None:
    subprocess.run(
        [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(src_mp4),
            "-vf", f"fps={fps_num:.6f},scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:1920,setsar=1",
            "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "14", "-preset", "slow",
            str(dst_mp4),
        ],
        check=True,
    )


def build_seedvr2_cmd(
    svr_repo: Path,
    help_text: str,
    input_path: Path,
    output_path: Path,
    seedvr2_model: str,
    svr_models: Path,
    batch_size: int,
    use_cache: bool,
) -> list[str]:
    cmd = [
        sys.executable, str(svr_repo / "inference_cli.py"),
        str(input_path),
        "--output", str(output_path),
        "--resolution", str(SEEDVR2_RES),
        "--batch_size", str(batch_size),
    ]
    if "--dit_model" in help_text:
        cmd += ["--dit_model", seedvr2_model]
    elif "--model" in help_text:
        cmd += ["--model", seedvr2_model]
    if "--model_dir" in help_text:
        cmd += ["--model_dir", str(svr_models)]
    if "--color_correction" in help_text:
        cmd += ["--color_correction", COLOR_CORRECTION]
    if "--output_format" in help_text:
        cmd += ["--output_format", "mp4"]
    if use_cache:
        if "--cache_dit" in help_text:
            cmd.append("--cache_dit")
        if "--cache_vae" in help_text:
            cmd.append("--cache_vae")
    if "--vae_encode_tiled" in help_text:
        cmd.append("--vae_encode_tiled")
    if "--vae_decode_tiled" in help_text:
        cmd.append("--vae_decode_tiled")
    return cmd


def main() -> None:
    if not torch.cuda.is_available():
        raise RuntimeError("No CUDA GPU available on Colab runtime!")

    gpu_name = torch.cuda.get_device_name(0)
    vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)
    log(f"=== Obscura Colab Worker (Optimized) | {EPISODE} ===")
    log(f"GPU: {gpu_name} ({vram_gb:.1f} GB VRAM) | Python {sys.version.split()[0]}")

    if SEEDVR2_MODEL_REQ == "auto":
        seedvr2_model = "seedvr2_ema_7b_fp16.safetensors" if vram_gb >= 36.0 else "seedvr2_ema_3b_fp16.safetensors"
    else:
        seedvr2_model = SEEDVR2_MODEL_REQ

    # Larger 4n+1 batch sizes enabled by tiled VAE encode/decode
    if BATCH_SIZE_REQ <= 0:
        if vram_gb >= 70.0:
            batch_size = 33 if SEEDVR2_RES <= 1080 else 17
        elif vram_gb >= 36.0:
            batch_size = 21 if SEEDVR2_RES <= 1080 else 13
        else:
            batch_size = 9 if SEEDVR2_RES <= 1080 else 5
    else:
        batch_size = max(5, ((BATCH_SIZE_REQ - 1) // 4) * 4 + 1)

    log(
        f"SeedVR2: {seedvr2_model} | res={SEEDVR2_RES} | batch_size={batch_size} | "
        f"color={COLOR_CORRECTION} | tail_trim={'ON (+' + str(TRIM_PAD_SEC) + 's)' if TRIM_USED else 'OFF'}"
    )

    storage_root, using_drive = resolve_storage_root()
    log(f"Storage root: {storage_root} (Google Drive={'YES' if using_drive else 'no, local NVMe'})")

    models_dir = storage_root / "models"
    persisted_ep = storage_root / "work" / EPISODE
    stage1_dir = persisted_ep / "stage1_lipsync"
    stage2_dir = persisted_ep / "stage2_upscaled"
    for d in (models_dir, stage1_dir, stage2_dir):
        d.mkdir(parents=True, exist_ok=True)

    bundle = BUNDLE_ZIP
    if not bundle.exists() and using_drive:
        cand = storage_root / "inbox" / f"{EPISODE}_colab_in.zip"
        if cand.exists():
            bundle = cand
    if not bundle.exists():
        raise FileNotFoundError(f"Input bundle not found at {BUNDLE_ZIP}")

    work_dir = Path(f"/content/work/{EPISODE}")
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(bundle, "r") as zf:
        zf.extractall(work_dir)

    ep_data = json.loads((work_dir / "episode.json").read_text(encoding="utf-8"))
    only_set = {s.strip() for s in ONLY_RAW.split(",") if s.strip()} if ONLY_RAW else None
    shots = [s for s in ep_data.get("shots", []) if (only_set is None or s["id"] in only_set)]
    log(f"Loaded {len(shots)} shots from {bundle.name}")

    # ------------------------------------------------------------------
    # STAGE 1: LatentSync 1.6 (512x512)
    # ------------------------------------------------------------------
    dialogue_jobs = []
    for s in shots:
        for t in s.get("tts") or []:
            ls = t.get("lipsync")
            if isinstance(ls, dict) and ls.get("enabled"):
                dialogue_jobs.append((s, t, ls))

    if RUN_LATENTSYNC and dialogue_jobs:
        pending_ls = [
            (s, t, ls) for (s, t, ls) in dialogue_jobs
            if FORCE_OVERWRITE or not (stage1_dir / f"{s['id']}.mp4").exists()
        ]
        log(f"\n--- Stage 1: LatentSync 1.6 ({len(pending_ls)}/{len(dialogue_jobs)} pending) ---")
        if pending_ls:
            ls_repo = Path("/content/LatentSync")
            if ls_repo.exists() and not (ls_repo / "scripts" / "inference.py").exists():
                shutil.rmtree(ls_repo)
            if not ls_repo.exists():
                subprocess.run(
                    ["git", "clone", "--depth", "1", "https://github.com/bytedance/LatentSync.git", str(ls_repo)],
                    check=True,
                )
            subprocess.run(
                [
                    sys.executable, "-m", "pip", "install", "-q",
                    "eva-decord", "huggingface_hub", "onnxruntime-gpu", "insightface",
                    "mediapipe", "av", "scenedetect", "kornia", "face-alignment",
                    "omegaconf", "einops", "DeepCache", "ffmpeg-python", "diffusers", "accelerate",
                ],
                check=True,
            )

            ls_cache = models_dir / "latentsync_1.6"
            ls_cache.mkdir(parents=True, exist_ok=True)
            if not (ls_cache / "latentsync_unet.pt").exists() or not (ls_cache / "whisper" / "tiny.pt").exists():
                log("Downloading ByteDance/LatentSync-1.6 weights...")
                from huggingface_hub import hf_hub_download
                for fname in ("latentsync_unet.pt", "whisper/tiny.pt"):
                    hf_hub_download(repo_id="ByteDance/LatentSync-1.6", filename=fname, local_dir=str(ls_cache))
            else:
                log(f"Using cached LatentSync 1.6 weights: {ls_cache}")

            ckpt_link = ls_repo / "checkpoints"
            if ckpt_link.is_symlink():
                ckpt_link.unlink()
            elif ckpt_link.exists():
                shutil.rmtree(ckpt_link)
            ckpt_link.symlink_to(ls_cache)

            ls_tmp = Path(f"/content/tmp_ls_{EPISODE}")
            ls_tmp.mkdir(parents=True, exist_ok=True)

            for shot, tts_item, ls_cfg in pending_ls:
                sid = shot["id"]
                tid = tts_item["id"]
                out_persisted = stage1_dir / f"{sid}.mp4"
                raw_clip = work_dir / "clips" / f"{sid}_raw.mp4"
                src_clip = raw_clip if raw_clip.exists() else (work_dir / "clips" / f"{sid}.mp4")
                tts_wav = work_dir / "audio" / "tts" / f"{tid}.wav"
                if not src_clip.exists() or not tts_wav.exists():
                    log(f"[{sid}] Missing {src_clip.name} or {tts_wav.name}, skipping.")
                    continue

                vinfo = ffprobe_info(src_clip)
                ainfo = ffprobe_info(tts_wav)
                vid_dur, vid_w, vid_h = vinfo["duration"], vinfo["width"], vinfo["height"]
                fps_num = parse_fps(vinfo["fps"])

                offset_sec = float(ls_cfg.get("offset_ms", 0)) / 1000.0
                audio_trim = ls_cfg.get("audio_trim_sec")
                eff_audio_dur = min(ainfo["duration"], float(audio_trim)) if audio_trim is not None else ainfo["duration"]
                win_start = max(0.0, offset_sec - WINDOW_PAD_SEC)
                win_end = min(vid_dur, offset_sec + eff_audio_dur + WINDOW_PAD_SEC)
                win_dur = max(0.4, win_end - win_start)
                lead_pad_ms = max(0, int(round((offset_sec - win_start) * 1000)))

                crop_rect = None
                roi_frac = ls_cfg.get("roi_frac")
                if roi_frac and len(roi_frac) == 4:
                    xf, yf, wf, hf = roi_frac
                    cx = int(round(xf * vid_w)) & ~1
                    cy = int(round(yf * vid_h)) & ~1
                    cw = max(128, int(round(wf * vid_w))) & ~1
                    ch = max(128, int(round(hf * vid_h))) & ~1
                    cw = min(cw, (vid_w - cx) & ~1)
                    ch = min(ch, (vid_h - cy) & ~1)
                    crop_rect = (cx, cy, cw, ch)

                log(f"[{sid}] Running LatentSync 1.6 (win={win_start:.2f}..{win_end:.2f}s, crop={crop_rect})...")
                win_mp4 = ls_tmp / f"{sid}_win.mp4"
                win_wav = ls_tmp / f"{sid}_win.wav"
                ls_raw_out = ls_tmp / f"{sid}_ls25.mp4"
                ls_norm_out = ls_tmp / f"{sid}_ls_norm.mp4"
                final_local = ls_tmp / f"{sid}.mp4"

                vf = [f"crop={crop_rect[2]}:{crop_rect[3]}:{crop_rect[0]}:{crop_rect[1]}"] if crop_rect else []
                cmd_v = [
                    "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                    "-ss", f"{win_start:.4f}", "-i", str(src_clip), "-t", f"{win_dur:.4f}",
                ]
                if vf:
                    cmd_v += ["-vf", ",".join(vf)]
                cmd_v += ["-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "14", str(win_mp4)]
                subprocess.run(cmd_v, check=True)

                af = []
                if audio_trim is not None:
                    af += [f"atrim=0:{float(audio_trim):.4f}", "asetpts=PTS-STARTPTS"]
                af += [f"adelay={lead_pad_ms}|{lead_pad_ms}", "apad"]
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                        "-i", str(tts_wav), "-af", ",".join(af),
                        "-t", f"{win_dur:.4f}", "-ar", "16000", "-ac", "1", str(win_wav),
                    ],
                    check=True,
                )

                cmd_ls = [
                    sys.executable, "-m", "scripts.inference",
                    "--unet_config_path", "configs/unet/stage2_512.yaml",
                    "--inference_ckpt_path", "checkpoints/latentsync_unet.pt",
                    "--inference_steps", str(LS_STEPS),
                    "--guidance_scale", str(LS_GUIDANCE),
                    "--seed", str(LS_SEED),
                    "--enable_deepcache",
                    "--video_path", str(win_mp4),
                    "--audio_path", str(win_wav),
                    "--video_out_path", str(ls_raw_out),
                ]
                res = subprocess.run(cmd_ls, cwd=str(ls_repo), capture_output=True, text=True)
                if res.returncode != 0 or not ls_raw_out.exists():
                    tail = (res.stderr or res.stdout).splitlines()[-1] if (res.stderr or res.stdout) else "unknown"
                    log(f"[{sid}] LatentSync fallback -> keeping local MuseTalk clip ({tail})")
                    continue

                tw = crop_rect[2] if crop_rect else vid_w
                th = crop_rect[3] if crop_rect else vid_h
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                        "-i", str(ls_raw_out),
                        "-vf", f"fps={fps_num:.6f},scale={tw}:{th}:flags=lanczos,setsar=1",
                        "-t", f"{win_dur:.4f}", "-an",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "14",
                        str(ls_norm_out),
                    ],
                    check=True,
                )

                fade_out_st = max(0.0, win_dur - FADE_SEC)
                ox, oy = (crop_rect[0], crop_rect[1]) if crop_rect else (0, 0)
                fc = (
                    f"[1:v]format=yuva420p,"
                    f"fade=t=in:st=0:d={FADE_SEC:.3f}:alpha=1,"
                    f"fade=t=out:st={fade_out_st:.3f}:d={FADE_SEC:.3f}:alpha=1,"
                    f"setpts=PTS-STARTPTS+{win_start:.4f}/TB[ov];"
                    f"[0:v][ov]overlay=x={ox}:y={oy}:enable='between(t,{win_start:.4f},{win_end:.4f})':shortest=0,format=yuv420p[out]"
                )
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                        "-i", str(src_clip), "-i", str(ls_norm_out),
                        "-filter_complex", fc, "-map", "[out]", "-an",
                        "-r", f"{fps_num:.6f}", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "14",
                        str(final_local),
                    ],
                    check=True,
                )
                shutil.copy2(final_local, out_persisted)
                log(f"[{sid}] Stage 1 DONE -> {out_persisted.name}")

    # ------------------------------------------------------------------
    # STAGE 2: SeedVR2 Neural Video Upscale (Optimized Single-Load Batch)
    # ------------------------------------------------------------------
    gc.collect()
    torch.cuda.empty_cache()

    if RUN_SEEDVR2:
        pending_s2 = [
            s for s in shots
            if FORCE_OVERWRITE or not (stage2_dir / f"{s['id']}.mp4").exists()
        ]
        log(f"\n--- Stage 2: SeedVR2 ({len(pending_s2)}/{len(shots)} pending) ---")
        if pending_s2:
            svr_repo = Path("/content/ComfyUI-SeedVR2_VideoUpscaler")
            if svr_repo.exists() and not (svr_repo / "inference_cli.py").exists():
                shutil.rmtree(svr_repo)
            if not svr_repo.exists():
                subprocess.run(
                    ["git", "clone", "--depth", "1", "https://github.com/numz/ComfyUI-SeedVR2_VideoUpscaler.git", str(svr_repo)],
                    check=True,
                )
            pip_install_filtered(
                svr_repo / "requirements.txt",
                extra_pkgs=["huggingface_hub", "safetensors", "einops", "omegaconf", "opencv-python-headless", "av"],
            )

            svr_models = models_dir / "seedvr2"
            svr_models.mkdir(parents=True, exist_ok=True)
            help_text = subprocess.check_output(
                [sys.executable, str(svr_repo / "inference_cli.py"), "--help"],
                cwd=str(svr_repo), text=True, stderr=subprocess.STDOUT,
            )

            svr_tmp = Path(f"/content/tmp_svr_{EPISODE}")
            batch_in_dir = svr_tmp / "batch_in"
            batch_out_dir = svr_tmp / "batch_out"
            for d in (batch_in_dir, batch_out_dir):
                if d.exists():
                    shutil.rmtree(d)
                d.mkdir(parents=True, exist_ok=True)

            # Prepare inputs (with safe tail-trimming to skip unused frames)
            shot_meta: dict[str, dict[str, Any]] = {}
            raw_sec_total = 0.0
            trimmed_sec_total = 0.0
            for shot in pending_s2:
                sid = shot["id"]
                s1_clip = stage1_dir / f"{sid}.mp4"
                in_clip = s1_clip if (RUN_LATENTSYNC and s1_clip.exists()) else (work_dir / "clips" / f"{sid}.mp4")
                if not in_clip.exists():
                    log(f"[{sid}] Missing input clip, skipping.")
                    continue
                src_info = ffprobe_info(in_clip)
                src_dur = src_info["duration"]
                raw_sec_total += src_dur
                target_dur = compute_safe_tail_duration(shot, src_dur, TRIM_PAD_SEC) if TRIM_USED else src_dur
                trimmed_sec_total += target_dur

                staged_in = batch_in_dir / f"{sid}.mp4"
                if target_dur < src_dur - 0.05:
                    subprocess.run(
                        [
                            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                            "-i", str(in_clip), "-t", f"{target_dur:.4f}",
                            "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "12",
                            str(staged_in),
                        ],
                        check=True,
                    )
                else:
                    shutil.copy2(in_clip, staged_in)
                shot_meta[sid] = {
                    "fps_num": parse_fps(src_info["fps"]),
                    "src_dur": src_dur,
                    "trimmed_dur": target_dur,
                    "staged_in": staged_in,
                }

            saved_pct = (1.0 - trimmed_sec_total / raw_sec_total) * 100.0 if raw_sec_total > 0 else 0.0
            log(
                f"Prepared {len(shot_meta)} clips for single-load SeedVR2 batch: "
                f"{raw_sec_total:.1f}s -> {trimmed_sec_total:.1f}s (saved {saved_pct:.1f}% frames)"
            )

            t_all = time.time()
            # Try single-process directory batch first (loads DiT + VAE weights ONCE!)
            batch_cmd = build_seedvr2_cmd(
                svr_repo=svr_repo,
                help_text=help_text,
                input_path=batch_in_dir,
                output_path=batch_out_dir,
                seedvr2_model=seedvr2_model,
                svr_models=svr_models,
                batch_size=batch_size,
                use_cache=True,
            )
            log(f"Running SeedVR2 directory batch ({len(shot_meta)} clips, model loaded once)...")
            batch_res = subprocess.run(batch_cmd, cwd=str(svr_repo))
            if batch_res.returncode != 0:
                log("Directory batch exited non-zero — falling back to per-clip execution for any missing shots.")

            # Collect outputs from directory batch & fallback per-clip for any missing ones
            produced_map: dict[str, Path] = {}
            for mp4 in sorted(batch_out_dir.rglob("*.mp4")):
                for sid in shot_meta:
                    if mp4.stem == sid or mp4.stem.startswith(f"{sid}_"):
                        produced_map[sid] = mp4
                        break

            for idx, (sid, meta) in enumerate(shot_meta.items(), 1):
                out_persisted = stage2_dir / f"{sid}.mp4"
                produced = produced_map.get(sid)
                if produced is None or not produced.exists():
                    log(f"[{idx}/{len(shot_meta)}] {sid}: running single-clip fallback (batch_size={batch_size})...")
                    t0 = time.time()
                    raw_out = svr_tmp / f"{sid}_svr_raw.mp4"
                    cmd = build_seedvr2_cmd(
                        svr_repo=svr_repo,
                        help_text=help_text,
                        input_path=meta["staged_in"],
                        output_path=raw_out,
                        seedvr2_model=seedvr2_model,
                        svr_models=svr_models,
                        batch_size=batch_size,
                        use_cache=False,
                    )
                    res = subprocess.run(cmd, cwd=str(svr_repo))
                    if res.returncode != 0 and batch_size > 5:
                        log(f"[{sid}] Retrying with conservative batch_size=5...")
                        cmd = build_seedvr2_cmd(
                            svr_repo=svr_repo,
                            help_text=help_text,
                            input_path=meta["staged_in"],
                            output_path=raw_out,
                            seedvr2_model=seedvr2_model,
                            svr_models=svr_models,
                            batch_size=5,
                            use_cache=False,
                        )
                        subprocess.run(cmd, cwd=str(svr_repo), check=True)
                    elif res.returncode != 0:
                        raise RuntimeError(f"SeedVR2 failed on {sid} (exit {res.returncode})")

                    produced = raw_out
                    if not produced.exists():
                        matches = sorted(svr_tmp.glob(f"{sid}_svr_raw*.mp4")) or sorted(svr_tmp.glob(f"*{sid}*.mp4"))
                        if not matches:
                            raise RuntimeError(f"SeedVR2 produced no output for {sid}")
                        produced = matches[-1]
                    log(f"  -> {sid} fallback done in {time.time() - t0:.1f}s")

                norm_out = svr_tmp / f"{sid}_norm.mp4"
                normalize_output_clip(produced, norm_out, meta["fps_num"])
                shutil.copy2(norm_out, out_persisted)
                log(f"  [{idx}/{len(shot_meta)}] {sid}: normalized 1080x1920 ({meta['trimmed_dur']:.2f}s) -> OK")

            log(f"Stage 2 finished in {(time.time() - t_all) / 60:.1f} min")

    # ------------------------------------------------------------------
    # EXPORT BUNDLE
    # ------------------------------------------------------------------
    exported = 0
    OUT_ZIP.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(OUT_ZIP, "w", compression=zipfile.ZIP_STORED) as zf:
        for shot in shots:
            sid = shot["id"]
            s2 = stage2_dir / f"{sid}.mp4"
            s1 = stage1_dir / f"{sid}.mp4"
            chosen = s2 if (RUN_SEEDVR2 and s2.exists()) else (s1 if (RUN_LATENTSYNC and s1.exists()) else None)
            if chosen and chosen.exists():
                zf.write(chosen, arcname=f"clips/{sid}.mp4")
                exported += 1

    size_mb = OUT_ZIP.stat().st_size / (1024 * 1024)
    log(f"\n=== EXPORTED {exported}/{len(shots)} clips -> {OUT_ZIP} ({size_mb:.1f} MB) ===")
    if using_drive:
        outbox = storage_root / "outbox"
        outbox.mkdir(parents=True, exist_ok=True)
        shutil.copy2(OUT_ZIP, outbox / f"{EPISODE}_colab_out.zip")
        log(f"Also saved backup to Drive -> {outbox / f'{EPISODE}_colab_out.zip'}")


if __name__ == "__main__":
    main()
