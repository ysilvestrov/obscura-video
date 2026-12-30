"""Generate I2V video clips via OpenRouter Video API (/api/v1/videos) with dry-run cost estimation (Stage 4 / Stage 5).

Usage:
  python scripts/generate_clips.py --project . --episode ep01 --dry-run
  python scripts/generate_clips.py --project . --episode ep01 --run --workers 4
  python scripts/generate_clips.py --project . --episode ep01 --run --shot S01_05 --force
"""
from __future__ import annotations

import argparse
import base64
import json
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from common import load_env_key, load_episode, load_project, merge_pricing


def img_to_data_url(path: Path) -> str:
    ext = path.suffix.lower().lstrip(".")
    mime = "image/png" if ext == "png" else "image/jpeg"
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def api_request(url: str, api_key: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {e.code} from {url}: {err_body}") from e


def resolve_kf_path(kf_dir: Path, shot: dict[str, Any], which: str) -> Path | None:
    spec = shot.get(f"keyframe_{which}")
    if not spec:
        return None
    if isinstance(spec, dict) and spec.get("file"):
        return kf_dir / spec["file"]
    return kf_dir / f"{shot['id']}_{which}.jpg"


def generate_shot(
    shot: dict[str, Any],
    kf_dir: Path,
    clips_dir: Path,
    pipeline: dict[str, Any],
    aspect_ratio: str,
    api_key: str,
    force: bool,
    poll_interval_sec: int,
) -> Path:
    sid = shot["id"]
    out_path = clips_dir / f"{sid}.mp4"
    if out_path.exists():
        if not force:
            print(f"[{sid}] Exists, skipping (use --force to regenerate)", flush=True)
            return out_path
        bak = clips_dir / f"{sid}_bak.mp4"
        if bak.exists():
            bak.unlink()
        out_path.rename(bak)
        print(f"[{sid}] Backed up previous clip -> {bak.name}", flush=True)
        raw_old = clips_dir / f"{sid}_raw.mp4"
        if raw_old.exists():
            raw_bak = clips_dir / f"{sid}_raw_bak.mp4"
            if raw_bak.exists():
                raw_bak.unlink()
            raw_old.rename(raw_bak)
            print(f"[{sid}] Backed up stale raw clip -> {raw_bak.name}", flush=True)

    video_cfg = shot.get("video") or {}
    model = video_cfg.get("model") or pipeline.get("video_hero_model", "google/veo-3.1-fast")
    gen_dur = int(video_cfg.get("gen_duration", 4))
    resolution = video_cfg.get("resolution") or pipeline.get("video_resolution", "720p")
    motion_prompt = video_cfg.get("motion_prompt") or shot.get("motion_prompt")
    if not motion_prompt:
        raise ValueError(f"[{sid}] Missing video.motion_prompt in episode.json")

    start_kf = resolve_kf_path(kf_dir, shot, "start") or (kf_dir / f"{sid}_start.jpg")
    end_kf = resolve_kf_path(kf_dir, shot, "end")
    if not start_kf.exists():
        raise FileNotFoundError(f"[{sid}] Missing start keyframe: {start_kf}")

    frame_images = [
        {"type": "image_url", "image_url": {"url": img_to_data_url(start_kf)}, "frame_type": "first_frame"}
    ]
    if end_kf and end_kf.exists() and video_cfg.get("use_end_frame", True):
        frame_images.append(
            {"type": "image_url", "image_url": {"url": img_to_data_url(end_kf)}, "frame_type": "last_frame"}
        )

    payload = {
        "model": model,
        "prompt": motion_prompt,
        "aspect_ratio": aspect_ratio,
        "resolution": resolution,
        "duration": gen_dur,
        "generate_audio": bool(video_cfg.get("generate_audio", False)),
        "frame_images": frame_images,
    }
    print(f"[{sid}] Submitting to {model} ({resolution}, {gen_dur}s, frames={len(frame_images)})...", flush=True)
    job = api_request("https://openrouter.ai/api/v1/videos", api_key, payload)
    job_id = job.get("id") or job.get("job_id")
    poll_url = job.get("polling_url") or f"https://openrouter.ai/api/v1/videos/{job_id}"

    while True:
        time.sleep(poll_interval_sec)
        status_resp = api_request(poll_url, api_key)
        status = str(status_resp.get("status", "")).lower()
        print(f"[{sid}] Status: {status}", flush=True)
        if status in ("completed", "succeeded"):
            video_url = (
                status_resp.get("video_url")
                or (status_resp.get("output") or [{}])[0].get("url")
                or f"https://openrouter.ai/api/v1/videos/{job_id}/content"
            )
            req = urllib.request.Request(video_url, headers={"Authorization": f"Bearer {api_key}"})
            with urllib.request.urlopen(req, timeout=180) as r:
                out_path.write_bytes(r.read())
            print(f"[{sid}] Saved -> {out_path}", flush=True)
            return out_path
        if status in ("failed", "error", "cancelled"):
            raise RuntimeError(f"[{sid}] Generation failed: {status_resp}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate I2V video clips via OpenRouter Video API.")
    parser.add_argument("--project", type=Path, default=Path("."), help="Series workspace root")
    parser.add_argument("--episode", type=str, required=True, help="Episode id (e.g., ep01)")
    parser.add_argument("--dry-run", action="store_true", help="Print routing & cost estimate only (default)")
    parser.add_argument("--run", action="store_true", help="Execute paid I2V API calls")
    parser.add_argument("--shot", type=str, default=None, help="Comma-separated shot IDs")
    parser.add_argument("--force", action="store_true", help="Overwrite existing clips (backs up old & raw)")
    parser.add_argument("--workers", type=int, default=4, help="Parallel API workers")
    parser.add_argument("--poll-interval", type=int, default=15, help="Polling interval in seconds")
    args = parser.parse_args()

    root = args.project.resolve()
    proj = load_project(root)
    ep_path, ep_data = load_episode(root, args.episode)
    pipeline = proj.get("pipeline") or {}
    pricing = merge_pricing(proj)["video_per_sec"]
    aspect_ratio = (ep_data.get("format") or proj.get("format") or {}).get("aspect_ratio", "9:16")

    kf_dir = ep_path / "keyframes"
    clips_dir = ep_path / "clips"
    only = {s.strip() for s in args.shot.split(",") if s.strip()} if args.shot else None
    shots = [s for s in ep_data.get("shots", []) if not only or s["id"] in only]

    total_cost = 0.0
    pending_cost = 0.0
    print(f"{'Shot':<10} {'Model':<24} {'Dur':<5} {'EndKF':<6} {'KF OK':<7} {'Exists':<7} {'Est.Cost'}")
    print("-" * 76)
    for s in shots:
        sid = s["id"]
        v = s.get("video") or {}
        model = v.get("model") or pipeline.get("video_hero_model", "google/veo-3.1-fast")
        gen_dur = int(v.get("gen_duration", 4))
        rate = float(pricing.get(model, 0.08))
        cost = gen_dur * rate
        total_cost += cost
        start_kf = resolve_kf_path(kf_dir, s, "start") or (kf_dir / f"{sid}_start.jpg")
        end_kf = resolve_kf_path(kf_dir, s, "end")
        use_end = bool(end_kf and v.get("use_end_frame", True))
        kf_ok = start_kf.exists() and (end_kf.exists() if use_end else True)
        exists = (clips_dir / f"{sid}.mp4").exists()
        if args.force or not exists:
            pending_cost += cost
        print(f"{sid:<10} {model:<24} {gen_dur:<5} {str(use_end):<6} {str(kf_ok):<7} {str(exists):<7} ${cost:.2f}")
    print("-" * 76)
    print(f"Total episode I2V cost ({len(shots)} shots): ${total_cost:.2f} | Pending run cost: ${pending_cost:.2f}")

    if not args.run:
        return

    clips_dir.mkdir(parents=True, exist_ok=True)
    api_key = load_env_key(root, "OPENROUTER_API_KEY")
    errors = []
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {
            ex.submit(generate_shot, s, kf_dir, clips_dir, pipeline, aspect_ratio, api_key, args.force, args.poll_interval): s["id"]
            for s in shots
        }
        for fut in as_completed(futs):
            sid = futs[fut]
            try:
                fut.result()
            except Exception as e:
                print(f"[ERROR] {sid}: {e}", flush=True)
                errors.append((sid, e))
    if errors:
        raise RuntimeError(f"Failed {len(errors)} shot(s): {[sid for sid, _ in errors]}")
    print(f"Episode {args.episode}: all requested clips generated!")


if __name__ == "__main__":
    main()
