"""Neural frame-rate interpolation (24 fps -> 30 fps) for Instagram Reels delivery.

Supports automatic local-GPU-first routing with seamless cloud fallback:
  - ``rife-ncnn-local``: Local Vulkan GPU RIFE v4.6 via ``rife-ncnn-vulkan`` ($0, works on NVIDIA/AMD/Intel/Apple Silicon)
  - ``rife-torch-local``: Local CUDA PyTorch Practical-RIFE ($0, NVIDIA CUDA)
  - ``fal-cloud``: Cloud RIFE via fal.ai REST API (``fal-ai/rife/video`` with scene-cut detection, ~$0.05/ep)
  - ``ffmpeg-mci``: Offline FFmpeg motion-compensated optical flow fallback (``minterpolate``)
  - ``auto`` (default): Uses local RIFE when a capable GPU and local binary/repo are present;
    automatically falls back to ``fal-cloud`` when local GPU is insufficient or local RIFE is absent.

Why interpolate BEFORE burning subtitles?
  - Per-shot local RIFE never blends frames across hard cuts (zero cross-cut ghosting).
  - Burning ASS subtitles AFTER interpolation keeps text razor-sharp at native 30 fps.
  - Exact per-shot durations are preserved so mastered audio and lip-sync stay 100% locked.

Usage:
  python scripts/interpolate_fps.py --project . --input video_raw.mp4 --output video_30fps.mp4 --target-fps 30
  python scripts/interpolate_fps.py --project . --input final_24.mp4 --output final_30.mp4 --provider auto
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from common import ffprobe_fps, ffprobe_info, load_env_key, load_project, run_ffmpeg
from hardware_probe import probe_gpu

VALID_PROVIDERS = ("auto", "rife-ncnn-local", "rife-torch-local", "fal-cloud", "ffmpeg-mci")
FAL_STORAGE_INITIATE_URL = "https://rest.alpha.fal.ai/storage/upload/initiate?storage_type=fal-cdn-v3"
FAL_QUEUE_BASE_URL = "https://queue.fal.run"


def is_local_gpu_interpolation_capable(gpu: dict[str, Any] | None = None) -> bool:
    """Return True if local GPU can run hardware-accelerated RIFE cleanly."""
    info = gpu if gpu is not None else probe_gpu()
    vendor = str(info.get("vendor") or "none").lower()
    vram = float(info.get("max_vram_gb") or 0.0)
    if vendor == "nvidia" and bool(info.get("cuda_capable")) and vram >= 4.0:
        return True
    if vendor == "apple":
        return True
    return False


def find_rife_ncnn_binary(project_root: Path | None, hw_cfg: dict[str, Any] | None = None) -> Path | None:
    """Locate rife-ncnn-vulkan executable from project config, tools/, or PATH."""
    hw = hw_cfg or {}
    candidates: list[Path] = []
    if hw.get("rife_bin"):
        p = Path(hw["rife_bin"])
        candidates.append(p if p.is_absolute() else (project_root / p if project_root else p))
    if project_root is not None:
        candidates.extend(
            [
                project_root / "tools" / "rife-ncnn-vulkan" / "rife-ncnn-vulkan.exe",
                project_root / "tools" / "rife-ncnn-vulkan" / "rife-ncnn-vulkan",
            ]
        )
    on_path = shutil.which("rife-ncnn-vulkan")
    if on_path:
        candidates.append(Path(on_path))
    for cand in candidates:
        if cand.exists() and cand.is_file():
            return cand.resolve()
    return None


def find_rife_ncnn_model_dir(rife_bin: Path, preferred: str = "rife-v4.6") -> Path | None:
    """Find an arbitrary-timestep-capable RIFE v4.x model folder next to rife-ncnn-vulkan."""
    base = rife_bin.parent
    for name in (preferred, "rife-v4.6", "rife-v4", "rife-v4.0"):
        cand = base / name
        if cand.exists() and cand.is_dir():
            return cand
    return None


def find_rife_torch_setup(
    project_root: Path | None, hw_cfg: dict[str, Any] | None = None
) -> tuple[Path, Path] | None:
    """Return (rife_dir, python_exe) if Practical-RIFE is configured/installed locally."""
    hw = hw_cfg or {}
    dir_candidates: list[Path] = []
    if hw.get("rife_dir"):
        p = Path(hw["rife_dir"])
        dir_candidates.append(p if p.is_absolute() else (project_root / p if project_root else p))
    if project_root is not None:
        dir_candidates.append(project_root / "tools" / "Practical-RIFE")

    rife_dir = next((d.resolve() for d in dir_candidates if (d / "inference_video.py").exists()), None)
    if not rife_dir:
        return None

    py_candidates: list[Path] = []
    for key in ("rife_python", "musetalk_python"):
        if hw.get(key):
            p = Path(hw[key])
            py_candidates.append(p if p.is_absolute() else (project_root / p if project_root else p))
    for p in py_candidates:
        if p.exists():
            return rife_dir, p.resolve()
    return None


def _has_env_key(project_root: Path | None, key_name: str) -> bool:
    if os.environ.get(key_name):
        return True
    if project_root is None:
        return False
    try:
        load_env_key(project_root, key_name)
        return True
    except RuntimeError:
        return False


def resolve_interpolation_provider(
    requested: str,
    project_root: Path | None = None,
    hw_cfg: dict[str, Any] | None = None,
    gpu_info: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """Resolve requested provider into a concrete engine and human-readable reason."""
    req = (requested or "auto").strip().lower()
    if req not in VALID_PROVIDERS:
        raise ValueError(f"Unknown interpolation provider '{requested}'. Valid: {', '.join(VALID_PROVIDERS)}")

    if req != "auto":
        return req, f"explicitly configured ({req})"

    gpu = gpu_info if gpu_info is not None else probe_gpu()
    gpu_ok = is_local_gpu_interpolation_capable(gpu)

    if gpu_ok:
        rife_bin = find_rife_ncnn_binary(project_root, hw_cfg)
        if rife_bin is not None:
            return "rife-ncnn-local", f"local GPU capable + found {rife_bin.name} ($0)"
        torch_setup = find_rife_torch_setup(project_root, hw_cfg)
        if torch_setup is not None:
            return "rife-torch-local", f"local GPU capable + found Practical-RIFE at {torch_setup[0]} ($0)"

    if _has_env_key(project_root, "FAL_KEY"):
        why = (
            "local GPU insufficient for local RIFE -> cloud fal.ai fallback"
            if not gpu_ok
            else "local RIFE binary not installed -> cloud fal.ai fallback"
        )
        return "fal-cloud", why

    gpu_desc = f"{gpu['gpus'][0]['name']} ({gpu['max_vram_gb']} GB)" if gpu.get("gpus") else "CPU-only"
    if gpu_ok:
        raise RuntimeError(
            f"Instagram 30fps interpolation is enabled (provider='auto', GPU: {gpu_desc}), "
            "but neither local RIFE nor FAL_KEY was found.\n"
            "Fix with ONE of:\n"
            "  1. Local $0 RIFE (recommended for your GPU): download nihui/rife-ncnn-vulkan into "
            "tools/rife-ncnn-vulkan/ (or set hardware.rife_bin in project.json).\n"
            "  2. Cloud RIFE (~$0.05/ep): set FAL_KEY in .env (from fal.ai).\n"
            "  3. Disable 30fps delivery: pass --no-ig30 or set delivery.instagram_30fps.enabled=false in project.json."
        )
    raise RuntimeError(
        f"Instagram 30fps interpolation is enabled (provider='auto', detected {gpu_desc} — not enough local GPU for RIFE), "
        "and cloud FAL_KEY is not set in .env.\n"
        "Fix with ONE of:\n"
        "  1. Cloud RIFE (~$0.05/ep, recommended): add FAL_KEY=<your_fal_key> to .env.\n"
        "  2. Offline CPU optical flow (slower, lower quality): set provider='ffmpeg-mci' or pass --interp-provider ffmpeg-mci.\n"
        "  3. Disable 30fps delivery: pass --no-ig30 or set delivery.instagram_30fps.enabled=false in project.json."
    )


def _interpolate_segment_rife_ncnn(
    src_mp4: Path,
    out_mp4: Path,
    target_fps: int,
    rife_bin: Path,
    model_name: str = "rife-v4.6",
    tmp_parent: Path | None = None,
) -> Path:
    """Interpolate a single cut-free video segment to target_fps using rife-ncnn-vulkan arbitrary timestep (-n)."""
    dur, width, height = ffprobe_info(src_mp4)
    src_fps = ffprobe_fps(src_mp4) or 24.0
    model_dir = find_rife_ncnn_model_dir(rife_bin, preferred=model_name)
    if model_dir is None:
        raise FileNotFoundError(
            f"Could not find arbitrary-timestep model folder (e.g. rife-v4.6) next to {rife_bin}. "
            "Extract the full rife-ncnn-vulkan release archive including the rife-v4.6 directory."
        )

    with tempfile.TemporaryDirectory(prefix="rife_seg_", dir=str(tmp_parent) if tmp_parent else None) as td:
        td_path = Path(td)
        in_dir = td_path / "in"
        out_dir = td_path / "out"
        in_dir.mkdir()
        out_dir.mkdir()

        run_ffmpeg(
            [
                "-i", str(src_mp4),
                "-fps_mode", "passthrough",
                str(in_dir / "%08d.png"),
            ]
        )
        in_frames = sorted(in_dir.glob("*.png"))
        if len(in_frames) < 2:
            # Degenerate 1-frame clip: just re-encode at target_fps
            run_ffmpeg(
                [
                    "-i", str(src_mp4),
                    "-vf", f"fps={target_fps}",
                    "-t", f"{dur:.4f}",
                    "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "15",
                    str(out_mp4),
                ]
            )
            return out_mp4

        # Exact target frame count matching segment duration at target_fps
        target_frames = max(len(in_frames) + 1, int(round(dur * target_fps)))
        cmd = [
            str(rife_bin),
            "-i", str(in_dir),
            "-o", str(out_dir),
            "-n", str(target_frames),
            "-m", str(model_dir),
            "-f", "%08d.png",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(
                f"rife-ncnn-vulkan failed (exit {res.returncode}) on {src_mp4.name}:\n{res.stderr or res.stdout}"
            )

        produced = sorted(out_dir.glob("*.png"))
        if not produced:
            raise RuntimeError(f"rife-ncnn-vulkan produced 0 frames for {src_mp4.name}")

        # Re-encode interpolated PNG sequence at exact target_fps and exact segment duration
        run_ffmpeg(
            [
                "-framerate", str(target_fps),
                "-i", str(out_dir / "%08d.png"),
                "-t", f"{dur:.4f}",
                "-vf", f"scale={width}:{height}:flags=lanczos,setsar=1",
                "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "15",
                str(out_mp4),
            ]
        )
    return out_mp4


def _interpolate_segment_ffmpeg_mci(
    src_mp4: Path,
    out_mp4: Path,
    target_fps: int,
) -> Path:
    """Offline FFmpeg motion-compensated interpolation (minterpolate)."""
    dur, _, _ = ffprobe_info(src_mp4)
    run_ffmpeg(
        [
            "-i", str(src_mp4),
            "-vf", f"minterpolate=fps={target_fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1:scd=fdiff",
            "-t", f"{dur:.4f}",
            "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "15",
            str(out_mp4),
        ]
    )
    return out_mp4


def _interpolate_file_rife_torch(
    src_mp4: Path,
    out_mp4: Path,
    target_fps: int,
    rife_dir: Path,
    rife_python: Path,
    tmp_parent: Path | None = None,
) -> Path:
    """Interpolate a video using local Practical-RIFE (PyTorch CUDA)."""
    dur, width, height = ffprobe_info(src_mp4)
    src_fps = ffprobe_fps(src_mp4) or 24.0
    # Use multi=5 for 24->120fps (exact 4:1 ratio to 30fps) or multi=2 otherwise
    multi = 5 if (round(src_fps) == 24 and target_fps == 30) else 2
    with tempfile.TemporaryDirectory(prefix="rife_torch_", dir=str(tmp_parent) if tmp_parent else None) as td:
        raw_out = Path(td) / "rife_torch_raw.mp4"
        env = dict(os.environ)
        env["TORCH_COMPILE_DISABLE"] = "1"
        subprocess.run(
            [
                str(rife_python),
                "inference_video.py",
                "--video", str(src_mp4.resolve()),
                "--output", str(raw_out.resolve()),
                "--multi", str(multi),
            ],
            cwd=str(rife_dir),
            env=env,
            check=True,
        )
        run_ffmpeg(
            [
                "-i", str(raw_out),
                "-vf", f"fps={target_fps},scale={width}:{height}:flags=lanczos,setsar=1",
                "-t", f"{dur:.4f}",
                "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "15",
                str(out_mp4),
            ]
        )
    return out_mp4


def _fal_json_request(url: str, fal_key: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Authorization": f"Key {fal_key}",
        "Content-Type": "application/json",
    }
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"fal.ai HTTP {e.code} from {url}: {body}") from e


def _fal_upload_file(local_path: Path, fal_key: str, content_type: str = "video/mp4") -> str:
    init_resp = _fal_json_request(
        FAL_STORAGE_INITIATE_URL,
        fal_key,
        {"file_name": local_path.name, "content_type": content_type},
    )
    upload_url = init_resp.get("upload_url")
    file_url = init_resp.get("file_url")
    if not upload_url or not file_url:
        raise RuntimeError(f"Unexpected fal.ai storage initiate response: {init_resp}")

    put_req = urllib.request.Request(
        upload_url,
        data=local_path.read_bytes(),
        headers={"Content-Type": content_type},
        method="PUT",
    )
    try:
        with urllib.request.urlopen(put_req, timeout=300) as resp:
            if resp.status not in (200, 201, 204):
                raise RuntimeError(f"fal.ai upload PUT returned HTTP {resp.status}")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"fal.ai upload PUT HTTP {e.code}: {body}") from e
    return str(file_url)


def _interpolate_file_fal_cloud(
    src_mp4: Path,
    out_mp4: Path,
    target_fps: int,
    fal_key: str,
    cloud_model: str = "fal-ai/rife/video",
    num_frames: int = 4,
    poll_interval_sec: float = 3.0,
    tmp_parent: Path | None = None,
) -> Path:
    """Interpolate a full video in the cloud via fal.ai RIFE (with scene-cut detection)."""
    dur, width, height = ffprobe_info(src_mp4)
    print(f"  [fal-cloud] Uploading {src_mp4.name} to fal.ai storage...", flush=True)
    video_url = _fal_upload_file(src_mp4, fal_key, content_type="video/mp4")

    submit_url = f"{FAL_QUEUE_BASE_URL}/{cloud_model.lstrip('/')}"
    payload = {
        "video_url": video_url,
        "num_frames": max(1, int(num_frames)),
        "use_scene_detection": True,
        "use_calculated_fps": True,
    }
    print(f"  [fal-cloud] Submitting {cloud_model} (num_frames={payload['num_frames']}, scene_detection=True)...", flush=True)
    job = _fal_json_request(submit_url, fal_key, payload)
    status_url = job.get("status_url")
    response_url = job.get("response_url")
    request_id = job.get("request_id")
    if not status_url and request_id:
        status_url = f"{submit_url}/requests/{request_id}/status"
    if not response_url and request_id:
        response_url = f"{submit_url}/requests/{request_id}"
    if not status_url or not response_url:
        raise RuntimeError(f"Unexpected fal.ai queue response: {job}")

    while True:
        time.sleep(poll_interval_sec)
        st = _fal_json_request(status_url, fal_key)
        state = str(st.get("status", "")).upper()
        print(f"  [fal-cloud] Status: {state}", flush=True)
        if state == "COMPLETED":
            break
        if state in ("FAILED", "CANCELLED", "ERROR"):
            raise RuntimeError(f"fal.ai interpolation job failed: {st}")

    result = _fal_json_request(response_url, fal_key)
    out_video_url = (result.get("video") or {}).get("url") or result.get("video_url")
    if not out_video_url:
        raise RuntimeError(f"fal.ai completed without video URL: {result}")

    with tempfile.TemporaryDirectory(prefix="fal_rife_", dir=str(tmp_parent) if tmp_parent else None) as td:
        cloud_mp4 = Path(td) / "fal_raw.mp4"
        print("  [fal-cloud] Downloading interpolated video...", flush=True)
        with urllib.request.urlopen(out_video_url, timeout=300) as resp:
            cloud_mp4.write_bytes(resp.read())

        # Normalize cleanly to exact target_fps, resolution, and original runtime
        run_ffmpeg(
            [
                "-i", str(cloud_mp4),
                "-vf", f"fps={target_fps},scale={width}:{height}:flags=lanczos,setsar=1",
                "-t", f"{dur:.4f}",
                "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "15",
                str(out_mp4),
            ]
        )
    return out_mp4


def interpolate_video_segments(
    shot_segments: list[Path],
    raw_video: Path,
    out_video: Path,
    target_fps: int,
    provider: str = "auto",
    project_root: Path | None = None,
    hw_cfg: dict[str, Any] | None = None,
    ig_cfg: dict[str, Any] | None = None,
    endcard_png: Path | None = None,
    endcard_dur: float = 0.0,
    resolution: tuple[int, int] = (1080, 1920),
    tmp_dir: Path | None = None,
) -> tuple[Path, str]:
    """Interpolate assembled shots cleanly to target_fps (before subtitles) and return (out_video, resolved_provider)."""
    cfg = ig_cfg or {}
    resolved, reason = resolve_interpolation_provider(provider, project_root=project_root, hw_cfg=hw_cfg)
    print(f"\n=== Frame Interpolation -> {target_fps} fps [{resolved}] ({reason}) ===", flush=True)

    work_dir = (tmp_dir or out_video.parent / "_interp_tmp").resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    width, height = resolution

    if resolved in ("rife-ncnn-local", "ffmpeg-mci"):
        rife_bin = find_rife_ncnn_binary(project_root, hw_cfg) if resolved == "rife-ncnn-local" else None
        if resolved == "rife-ncnn-local" and rife_bin is None:
            raise FileNotFoundError(
                "rife-ncnn-local selected, but rife-ncnn-vulkan binary not found. "
                "Place it in tools/rife-ncnn-vulkan/ or set hardware.rife_bin in project.json."
            )

        interp_segs: list[Path] = []
        for idx, seg in enumerate(shot_segments, start=1):
            out_seg = work_dir / f"{seg.stem}_{target_fps}fps.mp4"
            print(f"  [{idx}/{len(shot_segments)}] Interpolating {seg.name} -> {target_fps} fps...", flush=True)
            if resolved == "rife-ncnn-local":
                assert rife_bin is not None
                _interpolate_segment_rife_ncnn(
                    seg,
                    out_seg,
                    target_fps=target_fps,
                    rife_bin=rife_bin,
                    model_name=str(cfg.get("rife_model", "rife-v4.6")),
                    tmp_parent=work_dir,
                )
            else:
                _interpolate_segment_ffmpeg_mci(seg, out_seg, target_fps=target_fps)
            interp_segs.append(out_seg)

        # Render static endcard natively at target_fps so brand typography stays crisp
        if endcard_png and endcard_png.exists() and endcard_dur > 0:
            ec_out = work_dir / f"endcard_{target_fps}fps.mp4"
            run_ffmpeg(
                [
                    "-loop", "1", "-i", str(endcard_png),
                    "-t", f"{endcard_dur:.3f}",
                    "-vf", (
                        f"fps={target_fps},scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,"
                        f"crop={width}:{height},fade=t=in:st=0.20:d=0.25,setsar=1"
                    ),
                    "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "16",
                    str(ec_out),
                ]
            )
            interp_segs.append(ec_out)

        concat_list = work_dir / f"concat_{target_fps}fps.txt"
        concat_list.write_text("\n".join(f"file '{p.as_posix()}'" for p in interp_segs), encoding="utf-8")
        run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", str(out_video)])
        return out_video, resolved

    if resolved == "rife-torch-local":
        setup = find_rife_torch_setup(project_root, hw_cfg)
        if setup is None:
            raise FileNotFoundError(
                "rife-torch-local selected, but Practical-RIFE was not found. "
                "Set hardware.rife_dir and hardware.rife_python in project.json."
            )
        rife_dir, rife_py = setup
        _interpolate_file_rife_torch(raw_video, out_video, target_fps, rife_dir, rife_py, tmp_parent=work_dir)
        return out_video, resolved

    if resolved == "fal-cloud":
        fal_key = load_env_key(project_root or Path("."), "FAL_KEY")
        _interpolate_file_fal_cloud(
            src_mp4=raw_video,
            out_mp4=out_video,
            target_fps=target_fps,
            fal_key=fal_key,
            cloud_model=str(cfg.get("cloud_model", "fal-ai/rife/video")),
            num_frames=int(cfg.get("fal_num_frames", 4)),
            tmp_parent=work_dir,
        )
        return out_video, resolved

    raise ValueError(f"Unsupported interpolation provider: {resolved}")


def interpolate_standalone_video(
    src_mp4: Path,
    out_mp4: Path,
    target_fps: int,
    provider: str = "auto",
    project_root: Path | None = None,
) -> tuple[Path, str]:
    """Interpolate a standalone MP4 (preserving its audio track if present)."""
    proj = load_project(project_root) if (project_root and (project_root / "project.json").exists()) else {}
    hw_cfg = proj.get("hardware") or {}
    ig_cfg = ((proj.get("delivery") or {}).get("instagram_30fps")) or {}
    _, width, height = ffprobe_info(src_mp4)

    with tempfile.TemporaryDirectory(prefix="obscura_interp_") as td:
        td_path = Path(td)
        video_only = td_path / f"interp_{target_fps}fps.mp4"
        _, resolved = interpolate_video_segments(
            shot_segments=[src_mp4],
            raw_video=src_mp4,
            out_video=video_only,
            target_fps=target_fps,
            provider=provider,
            project_root=project_root,
            hw_cfg=hw_cfg,
            ig_cfg=ig_cfg,
            resolution=(width or 1080, height or 1920),
            tmp_dir=td_path / "work",
        )
        # Remux original audio if present
        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        run_ffmpeg(
            [
                "-i", str(video_only),
                "-i", str(src_mp4),
                "-map", "0:v:0",
                "-map", "1:a?",
                "-c:v", "copy",
                "-c:a", "copy",
                "-shortest",
                str(out_mp4),
            ]
        )
    return out_mp4, resolved


def main() -> None:
    parser = argparse.ArgumentParser(description="Interpolate a vertical episode video to 30 fps (local RIFE or cloud fal.ai).")
    parser.add_argument("--project", type=Path, default=Path("."), help="Series workspace root (reads project.json & .env)")
    parser.add_argument("--input", type=Path, required=True, help="Input MP4 file")
    parser.add_argument("--output", type=Path, required=True, help="Output interpolated MP4 file")
    parser.add_argument("--target-fps", type=int, default=30, help="Target FPS (default: 30)")
    parser.add_argument("--provider", choices=list(VALID_PROVIDERS), default="auto", help="Interpolation backend")
    args = parser.parse_args()

    out_path, resolved = interpolate_standalone_video(
        src_mp4=args.input.resolve(),
        out_mp4=args.output.resolve(),
        target_fps=args.target_fps,
        provider=args.provider,
        project_root=args.project.resolve(),
    )
    print(f"Interpolated ({resolved}) -> {out_path} ({ffprobe_fps(out_path)} fps)")


if __name__ == "__main__":
    main()
