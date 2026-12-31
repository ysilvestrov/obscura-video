"""Shared utilities, schemas, cost catalog, and FFmpeg helpers for obscura-video."""
from __future__ import annotations

import json
import os
import platform
import re
import subprocess
from pathlib import Path
from typing import Any

# Reference USD cost rates (can be overridden per-project in project.json -> pricing)
DEFAULT_PRICING: dict[str, Any] = {
    "image_per_gen": {
        "gemini-3-pro-image": 0.04,
        "gemini-3-pro-image-preview": 0.04,
        "gemini-3.1-flash-image": 0.02,
        "google/gemini-3-pro-image": 0.045,
        "google/gemini-3.1-flash-image": 0.025,
        "google/gemini-2.5-flash-image": 0.02,
        "local/flux": 0.0,
    },
    "video_per_sec": {
        "google/veo-3.1-lite": 0.03,
        "google/veo-3.1-fast": 0.08,
        "google/veo-3.1": 0.20,
        "alibaba/wan-3.0": 0.10,
        "kwaivgi/kling-v2.1": 0.09,
        "minimax/hailuo-02": 0.07,
        "local/wan-2.2": 0.0,
        "local/ltx-video": 0.0,
    },
    "tts_per_1k_chars": {
        "elevenlabs": 0.22,
        "edge-tts": 0.0,
        "local/f5-tts": 0.0,
    },
    "sfx_per_clip": {
        "elevenlabs": 0.02,
        "ffmpeg-synth": 0.0,
    },
    "lipsync_per_sec": {
        "musetalk-local": 0.0,
        "sync-cloud": 0.05,
        "none": 0.0,
    },
    "interpolation_per_episode": {
        "rife-ncnn-local": 0.0,
        "rife-torch-local": 0.0,
        "fal-cloud": 0.05,
        "ffmpeg-mci": 0.0,
        "none": 0.0,
    },
}

SETUP_TIERS: dict[str, dict[str, Any]] = {
    "budget": {
        "label": "Budget",
        "summary": "Minimum cloud spend; leans on Veo 3.1 Lite, Flash image gen, procedural SFX, and local lip-sync when GPU is available.",
        "image_provider": "gemini",
        "image_model": "gemini-3.1-flash-image",
        "video_provider": "openrouter",
        "video_hero_model": "google/veo-3.1-lite",
        "video_insert_model": "google/veo-3.1-lite",
        "video_resolution": "720p",
        "tts_provider": "elevenlabs",
        "sfx_provider": "elevenlabs",
        "lipsync_provider": "musetalk-local",
        "est_per_60s_episode_usd": "3.00 - 5.50",
    },
    "best-value": {
        "label": "Best Value (Recommended)",
        "summary": "Battle-tested mix: Gemini 3 Pro 2K keyframes, Veo 3.1 Fast for characters/action + Veo 3.1 Lite for inserts, ElevenLabs TTS+SFX, local MuseTalk 1.5 FP32 lip-sync.",
        "image_provider": "gemini",
        "image_model": "gemini-3-pro-image",
        "video_provider": "openrouter",
        "video_hero_model": "google/veo-3.1-fast",
        "video_insert_model": "google/veo-3.1-lite",
        "video_resolution": "720p",
        "tts_provider": "elevenlabs",
        "sfx_provider": "elevenlabs",
        "lipsync_provider": "musetalk-local",
        "est_per_60s_episode_usd": "6.00 - 10.00",
    },
    "best-quality": {
        "label": "Best Quality",
        "summary": "Maximum cinematic fidelity: Gemini 3 Pro 2K refs, Veo 3.1 Standard/Fast 1080p hero clips, ElevenLabs v2/v3 custom voices, FP32 MuseTalk or cloud Sync.so.",
        "image_provider": "gemini",
        "image_model": "gemini-3-pro-image",
        "video_provider": "openrouter",
        "video_hero_model": "google/veo-3.1",
        "video_insert_model": "google/veo-3.1-fast",
        "video_resolution": "1080p",
        "tts_provider": "elevenlabs",
        "sfx_provider": "elevenlabs",
        "lipsync_provider": "musetalk-local",
        "est_per_60s_episode_usd": "14.00 - 22.00",
    },
}


def normalize_episode_id(raw: str | int) -> str:
    """Convert '1', 'ep1', 'EP01', '01' -> 'ep01'."""
    s = str(raw).strip().lower()
    m = re.fullmatch(r"(?:ep)?(\d+)", s)
    if m:
        return f"ep{int(m.group(1)):02d}"
    return s


def episode_number(ep_id: str) -> int | None:
    m = re.search(r"(\d+)", ep_id)
    return int(m.group(1)) if m else None


def episode_dir(project_root: Path, ep_id: str | int) -> Path:
    norm = normalize_episode_id(ep_id)
    direct = project_root / "episodes" / norm
    if direct.exists():
        return direct
    raw_dir = project_root / "episodes" / str(ep_id)
    if raw_dir.exists():
        return raw_dir
    return direct


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_project(project_root: Path) -> dict[str, Any]:
    cfg_path = project_root / "project.json"
    if not cfg_path.exists():
        raise FileNotFoundError(f"Missing project.json in {project_root}")
    return load_json(cfg_path)


def load_episode(project_root: Path, ep_id: str | int) -> tuple[Path, dict[str, Any]]:
    ep_path = episode_dir(project_root, ep_id)
    ep_json = ep_path / "episode.json"
    if not ep_json.exists():
        raise FileNotFoundError(f"Missing episode.json at {ep_json}")
    return ep_path, load_json(ep_json)


def load_env_key(project_root: Path, name: str) -> str:
    if os.environ.get(name):
        return os.environ[name]
    env_path = project_root / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                if k.strip() == name:
                    val = v.strip().strip('"').strip("'")
                    if val:
                        return val
    raise RuntimeError(f"Missing environment variable {name} (checked env and {env_path})")


def resolve_ref_path(project_root: Path, ep_path: Path | None, ref: str) -> Path:
    """Resolve a path relative to ep_path first (if exists), then project_root."""
    p = Path(ref)
    if p.is_absolute():
        return p
    if ep_path is not None:
        cand = ep_path / p
        if cand.exists():
            return cand
    return project_root / p


def run_ffmpeg(args: list[str], capture_stderr: bool = False) -> str:
    res = subprocess.run(
        ["ffmpeg", "-y", "-hide_banner", "-loglevel", "info" if capture_stderr else "warning", *args],
        check=True,
        capture_output=capture_stderr,
        text=True,
    )
    return res.stderr if capture_stderr else ""


def ffprobe_info(path: Path) -> tuple[float, int, int]:
    """Return (duration_sec, width, height) for a media file."""
    out = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,width,height",
            "-of",
            "json",
            str(path),
        ],
        text=True,
    )
    d = json.loads(out)
    dur = float(d["format"]["duration"])
    vs = [s for s in d.get("streams", []) if s.get("codec_type") == "video"]
    if vs:
        return dur, int(vs[0]["width"]), int(vs[0]["height"])
    return dur, 0, 0


def ffprobe_fps(path: Path) -> float:
    """Return video frame rate (fps) for a media file, or 0.0 if unavailable."""
    out = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=avg_frame_rate,r_frame_rate",
            "-of",
            "json",
            str(path),
        ],
        text=True,
    )
    d = json.loads(out)
    streams = d.get("streams") or []
    if not streams:
        return 0.0
    for key in ("avg_frame_rate", "r_frame_rate"):
        raw = str(streams[0].get(key) or "")
        if "/" in raw:
            num, den = raw.split("/", 1)
            if float(den) > 0 and float(num) > 0:
                return round(float(num) / float(den), 3)
        elif raw:
            try:
                val = float(raw)
                if val > 0:
                    return round(val, 3)
            except ValueError:
                pass
    return 0.0


def escape_ffmpeg_filter_path(path: Path) -> str:
    """Escape a file path for FFmpeg filter arguments (drawtext fontfile, ass, etc.)."""
    s = path.resolve().as_posix()
    s = s.replace("\\", "/")
    s = s.replace(":", r"\:")
    s = s.replace("'", r"\'")
    return s


def find_fonts_dir() -> Path | None:
    system = platform.system().lower()
    candidates: list[Path] = []
    if system == "windows":
        candidates.append(Path(r"C:\Windows\Fonts"))
    elif system == "darwin":
        candidates.extend([Path("/System/Library/Fonts"), Path("/Library/Fonts")])
    else:
        candidates.extend([Path("/usr/share/fonts"), Path("/usr/local/share/fonts")])
    for c in candidates:
        if c.exists():
            return c
    return None


def find_system_font(preferred_filenames: list[str]) -> Path | None:
    """Locate a TrueType/OpenType font across Windows, macOS, and Linux."""
    fonts_dir = find_fonts_dir()
    if fonts_dir is None:
        return None
    for name in preferred_filenames:
        direct = fonts_dir / name
        if direct.exists():
            return direct
    lowered = {n.lower() for n in preferred_filenames}
    for p in fonts_dir.rglob("*.ttf"):
        if p.name.lower() in lowered:
            return p
    for p in fonts_dir.rglob("*.otf"):
        if p.name.lower() in lowered:
            return p
    # Fallback to any available sans-serif font
    for fallback in ("DejaVuSans-Bold.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf", "Arial.ttf"):
        for p in fonts_dir.rglob(fallback):
            return p
    return None


def merge_pricing(project_cfg: dict[str, Any]) -> dict[str, Any]:
    merged = json.loads(json.dumps(DEFAULT_PRICING))
    overrides = project_cfg.get("pricing") or {}
    for section, values in overrides.items():
        if isinstance(values, dict) and isinstance(merged.get(section), dict):
            merged[section].update(values)
        else:
            merged[section] = values
    return merged
