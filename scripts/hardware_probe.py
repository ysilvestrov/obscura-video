"""Probe local hardware and software prerequisites for obscura-video setup recommendations.

Usage:
  python scripts/hardware_probe.py
  python scripts/hardware_probe.py --json
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from common import SETUP_TIERS


def probe_gpu() -> dict[str, Any]:
    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi:
        try:
            out = subprocess.check_output(
                [nvidia_smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=5,
            ).strip()
            gpus = []
            for line in out.splitlines():
                parts = [p.strip() for p in line.split(",")]
                if len(parts) >= 2:
                    gpus.append({"name": parts[0], "vram_gb": round(float(parts[1]) / 1024.0, 1)})
            if gpus:
                max_vram = max(g["vram_gb"] for g in gpus)
                return {"vendor": "nvidia", "cuda_capable": True, "gpus": gpus, "max_vram_gb": max_vram}
        except Exception:
            pass

    if platform.system().lower() == "darwin" and platform.machine().lower() in ("arm64", "aarch64"):
        return {"vendor": "apple", "cuda_capable": False, "gpus": [{"name": "Apple Silicon Unified", "vram_gb": None}], "max_vram_gb": 0.0}

    return {"vendor": "none", "cuda_capable": False, "gpus": [], "max_vram_gb": 0.0}


def probe_ram_gb() -> float | None:
    system = platform.system().lower()
    try:
        if system == "windows":
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return round(stat.ullTotalPhys / (1024**3), 1)
        if system == "darwin":
            out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True, timeout=5).strip()
            return round(int(out) / (1024**3), 1)
        meminfo = Path("/proc/meminfo")
        if meminfo.exists():
            for line in meminfo.read_text(encoding="utf-8").splitlines():
                if line.startswith("MemTotal:"):
                    kb = int(line.split()[1])
                    return round(kb / (1024**2), 1)
    except Exception:
        return None
    return None


def probe_ffmpeg() -> dict[str, Any]:
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    version = None
    if ffmpeg:
        try:
            first = subprocess.check_output([ffmpeg, "-version"], text=True, timeout=5).splitlines()[0]
            version = first
        except Exception:
            pass
    return {"ffmpeg": bool(ffmpeg), "ffprobe": bool(ffprobe), "version": version}


def probe_rife(project_root: Path | None = None) -> dict[str, Any]:
    """Detect local RIFE frame-interpolation binaries/repos."""
    candidates: list[Path] = []
    if project_root is not None:
        cfg_path = project_root / "project.json"
        if cfg_path.exists():
            try:
                hw = json.loads(cfg_path.read_text(encoding="utf-8")).get("hardware") or {}
                if hw.get("rife_bin"):
                    p = Path(hw["rife_bin"])
                    candidates.append(p if p.is_absolute() else project_root / p)
            except Exception:
                pass
        candidates.extend(
            [
                project_root / "tools" / "rife-ncnn-vulkan" / "rife-ncnn-vulkan.exe",
                project_root / "tools" / "rife-ncnn-vulkan" / "rife-ncnn-vulkan",
            ]
        )

    on_path = shutil.which("rife-ncnn-vulkan")
    if on_path:
        candidates.append(Path(on_path))

    rife_ncnn_bin = next((str(p) for p in candidates if p.exists()), None)

    torch_candidates: list[Path] = []
    if project_root is not None:
        torch_candidates.append(project_root / "tools" / "Practical-RIFE")
    rife_torch_dir = next((str(p) for p in torch_candidates if (p / "inference_video.py").exists()), None)

    return {
        "rife_ncnn_bin": rife_ncnn_bin,
        "rife_torch_dir": rife_torch_dir,
    }


def probe_colab() -> dict[str, Any]:
    """Detect official `google-colab-cli` installation and non-interactive auth status."""
    colab_bin = shutil.which("colab")
    if not colab_bin:
        return {
            "cli_installed": False,
            "authenticated": False,
            "email": None,
        }
    try:
        res = subprocess.run(
            [colab_bin, "whoami"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if res.returncode == 0:
            email = None
            for line in res.stdout.splitlines():
                if line.lower().startswith("email:"):
                    email = line.split(":", 1)[1].strip()
                    break
            return {
                "cli_installed": True,
                "authenticated": True,
                "email": email,
            }
    except Exception:
        pass
    return {
        "cli_installed": True,
        "authenticated": False,
        "email": None,
    }


def recommend_hardware_capabilities(gpu: dict[str, Any], colab: dict[str, Any] | None = None) -> dict[str, Any]:
    vram = float(gpu.get("max_vram_gb") or 0.0)
    cuda = bool(gpu.get("cuda_capable"))
    vendor = str(gpu.get("vendor") or "none")

    if cuda and vram >= 20:
        local_video = "Capable (Wan 2.1/2.2 14B quantized or LTX-Video locally)"
        local_images = "Capable (Flux.1 Dev / SDXL locally in ComfyUI)"
        local_lipsync = "Recommended (MuseTalk 1.5 FP32 locally — $0/clip)"
        local_interpolation = "Recommended (Local RIFE v4.6 via rife-ncnn-vulkan — $0/ep; cloud fal.ai fallback)"
        recommended_tier = "best-value"
    elif cuda and vram >= 7.5:
        local_video = "Cloud recommended (Veo 3.1 Fast/Lite via OpenRouter); local 1.3B/LTX possible for tests"
        local_images = "Optional (Flux Schnell / quantized locally, or Gemini 3 Pro API for higher multi-ref consistency)"
        local_lipsync = "Recommended (MuseTalk 1.5 FP32 locally — $0/clip)"
        local_interpolation = "Recommended (Local RIFE v4.6 via rife-ncnn-vulkan — $0/ep; cloud fal.ai fallback)"
        recommended_tier = "best-value"
    elif cuda and vram >= 4.0:
        local_video = "Cloud required (OpenRouter Veo 3.1 Lite/Fast)"
        local_images = "Cloud recommended (Gemini API / OpenRouter)"
        local_lipsync = "Possible (MuseTalk 1.5 FP16 locally if >= 6 GB VRAM; cloud Sync.so fallback)"
        local_interpolation = "Recommended (Local RIFE v4.6 via rife-ncnn-vulkan — $0/ep; cloud fal.ai fallback)"
        recommended_tier = "budget"
    elif vendor == "apple":
        local_video = "Cloud required (OpenRouter Veo 3.1 Lite/Fast)"
        local_images = "Cloud required (Gemini API / OpenRouter)"
        local_lipsync = "Cloud required (Sync.so / LatentSync API) or disable lip-sync for non-dialogue cuts"
        local_interpolation = "Recommended (Local RIFE v4.6 via rife-ncnn-vulkan/MoltenVK — $0/ep; cloud fal.ai fallback)"
        recommended_tier = "best-value"
    else:
        local_video = "Cloud required (OpenRouter Veo 3.1 Lite/Fast)"
        local_images = "Cloud required (Gemini API / OpenRouter)"
        local_lipsync = "Cloud required (Sync.so / LatentSync API) or disable lip-sync for non-dialogue cuts"
        local_interpolation = "Cloud recommended (fal.ai RIFE via FAL_KEY — ~$0.05/ep)"
        recommended_tier = "best-value"

    if colab and colab.get("authenticated"):
        colab_rec = (
            f"Ready (authenticated as {colab.get('email') or 'Colab user'}) — recommended for automated "
            "LatentSync 1.6 (512x512) + SeedVR2 neural upscale (720p -> 1080p/1440p)"
        )
    elif colab and colab.get("cli_installed"):
        colab_rec = (
            "CLI installed, not logged in (run `colab usage` once) — ask author if they have Colab Compute Units "
            "for automated LatentSync 1.6 + SeedVR2 1080p/1440p quality pass"
        )
    else:
        colab_rec = (
            "Optional (ask author if they have Google Colab Pro/Pro+ credits) — install `google-colab-cli` for "
            "automated LatentSync 1.6 (512x512) + SeedVR2 1080p/1440p quality pass"
        )

    return {
        "local_images": local_images,
        "local_video": local_video,
        "local_lipsync": local_lipsync,
        "local_interpolation": local_interpolation,
        "colab_quality_pass": colab_rec,
        "recommended_tier": recommended_tier,
        "tiers": SETUP_TIERS,
    }


def collect_probe(project_root: Path | None = None) -> dict[str, Any]:
    gpu = probe_gpu()
    ffmpeg = probe_ffmpeg()
    rife = probe_rife(project_root)
    colab = probe_colab()
    pillow_ok = importlib.util.find_spec("PIL") is not None
    return {
        "os": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "python": sys.version.split()[0],
        "cpu_cores": os.cpu_count(),
        "ram_gb": probe_ram_gb(),
        "gpu": gpu,
        "tools": {
            "ffmpeg": ffmpeg["ffmpeg"],
            "ffprobe": ffmpeg["ffprobe"],
            "ffmpeg_version": ffmpeg["version"],
            "pillow": pillow_ok,
            "rife_ncnn_bin": rife["rife_ncnn_bin"],
            "rife_torch_dir": rife["rife_torch_dir"],
            "colab_cli": colab["cli_installed"],
            "colab_authenticated": colab["authenticated"],
            "colab_email": colab["email"],
        },
        "recommendations": recommend_hardware_capabilities(gpu, colab),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Probe local hardware and prerequisites for obscura-video.")
    parser.add_argument("--json", action="store_true", help="Output machine-readable JSON")
    args = parser.parse_args()

    info = collect_probe()
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return

    print("=== obscura-video Hardware & Environment Probe ===")
    print(f"OS:       {info['os']}")
    print(f"Python:   {info['python']} (Pillow: {'OK' if info['tools']['pillow'] else 'MISSING'})")
    print(f"CPU/RAM:  {info['cpu_cores']} cores / {info['ram_gb'] or 'unknown'} GB RAM")
    gpus = info["gpu"]["gpus"]
    if gpus:
        for g in gpus:
            vram = f"{g['vram_gb']} GB VRAM" if g.get("vram_gb") else "Unified memory"
            print(f"GPU:      {g['name']} ({vram})")
    else:
        print("GPU:      No NVIDIA CUDA / Apple Silicon detected (CPU-only)")
    print(f"FFmpeg:   {'OK' if info['tools']['ffmpeg'] else 'MISSING'} | ffprobe: {'OK' if info['tools']['ffprobe'] else 'MISSING'}")
    print(f"RIFE:     {info['tools']['rife_ncnn_bin'] or info['tools']['rife_torch_dir'] or 'Not installed (will use cloud fal.ai if FAL_KEY set)'}")
    colab_status = (
        f"Authenticated ({info['tools']['colab_email']})"
        if info["tools"]["colab_authenticated"]
        else ("CLI installed, not logged in" if info["tools"]["colab_cli"] else "Not installed")
    )
    print(f"Colab:    {colab_status}")
    print("\n--- Local Capability Assessment ---")
    rec = info["recommendations"]
    print(f"Images:   {rec['local_images']}")
    print(f"Video:    {rec['local_video']}")
    print(f"Lip-Sync: {rec['local_lipsync']}")
    print(f"Interp.:  {rec['local_interpolation']}")
    print(f"Colab QA: {rec['colab_quality_pass']}")
    print("\n--- Recommended Setup Tiers (per ~60s episode) ---")
    for key, tier in SETUP_TIERS.items():
        marker = " *RECOMMENDED*" if key == rec["recommended_tier"] else ""
        print(f"  [{key}] {tier['label']}{marker} — Est. ${tier['est_per_60s_episode_usd']}/ep")
        print(f"      {tier['summary']}")


if __name__ == "__main__":
    main()
