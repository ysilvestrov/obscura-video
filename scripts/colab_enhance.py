"""Automated Google Colab GPU quality pass for obscura-video (Stage 4 / Stage 5).

Runs LatentSync 1.6 (512x512 diffusion lip-sync) + SeedVR2 (7B/3B FP16 neural upscale
720p -> 1080x1920 or 1440p supersampling) on a remote Colab GPU via official `google-colab-cli`.

Features:
  - Auto-skips shots already >= 1080x1920 locally (unless --force-all or --only).
  - Safe tail-trimming (preserves 0.0s start so `clip_in_sec` stays locked; trims unused tail
    frames past `clip_in_sec + duration_sec + pad`, saving ~25-40% GPU time & credits).
  - Single-load SeedVR2 directory batching (`--cache_dit` / `--cache_vae`) + tiled VAE.
  - Auto-provisions A100 with automatic L4 fallback, and ALWAYS stops the Colab VM in a
    `finally:` block so zero Compute Units are wasted.
  - Safely backs up original 720p clips into `episodes/epNN/clips/_backup_720p/`.

Usage:
  python scripts/colab_enhance.py --project <dir> --episode ep04 --status
  python scripts/colab_enhance.py --project <dir> --episode ep04 --dry-run
  python scripts/colab_enhance.py --project <dir> --episode ep04 --run
  python scripts/colab_enhance.py --project <dir> --episode ep04 --run --gpu L4 --only S04_08,S04_09
  python scripts/colab_enhance.py --project <dir> --episode ep04 --pack
  python scripts/colab_enhance.py --project <dir> --episode ep04 --apply path/to/ep04_colab_out.zip
  python scripts/colab_enhance.py --project <dir> --episode ep04 --restore
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

from common import ffprobe_fps, ffprobe_info, load_episode, load_project, normalize_episode_id

REMOTE_WORKER = Path(__file__).resolve().parent / "colab_remote_worker.py"


def compute_safe_tail_duration(shot: dict[str, Any], src_dur: float, pad_sec: float) -> float:
    vid = shot.get("video") or {}
    if vid.get("reverse"):
        return src_dur
    clip_in = float(vid.get("clip_in_sec") or 0.0)
    dur = float(shot.get("duration_sec") or src_dur)
    speed = float(vid.get("speed") or 1.0)
    needed = clip_in + dur * max(speed, 1.0)
    retime = vid.get("retime_segments") or []
    if retime:
        needed = max(needed, max(float(seg.get("end") or 0.0) for seg in retime))
    for t in shot.get("tts") or []:
        ls = t.get("lipsync")
        if isinstance(ls, dict) and ls.get("enabled"):
            ls_start = float(ls.get("offset_ms") or 0.0) / 1000.0
            needed = max(needed, ls_start + dur)
    target = needed + pad_sec
    if target < src_dur - 0.35:
        return max(0.8, round(target, 3))
    return src_dur


def get_colab_cfg(project_cfg: dict[str, Any]) -> dict[str, Any]:
    defaults: dict[str, Any] = {
        "enabled": False,
        "gpu": "auto",
        "lipsync_enabled": True,
        "lipsync_steps": 25,
        "lipsync_guidance": 1.5,
        "upscale_enabled": True,
        "upscale_model": "auto",
        "upscale_resolution": 1080,
        "color_correction": "lab",
        "trim_to_used_window": True,
        "trim_pad_sec": 0.45,
    }
    raw = project_cfg.get("colab")
    if isinstance(raw, dict):
        defaults.update(raw)
    return defaults


def check_colab_auth() -> tuple[bool, str]:
    colab_bin = shutil.which("colab")
    if not colab_bin:
        return False, "google-colab-cli is not installed (run: pip install google-colab-cli)"
    try:
        res = subprocess.run(
            [colab_bin, "whoami"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=6,
        )
    except subprocess.TimeoutExpired:
        return False, "colab whoami timed out — run `colab usage` once to complete OAuth login"
    if res.returncode != 0:
        return False, "google-colab-cli is not authenticated yet — run `colab usage` once to sign in"
    return True, res.stdout.strip()


def cmd_status(project_root: Path, ep_id: str) -> None:
    ep_path, ep_data = load_episode(project_root, ep_id)
    clips_dir = ep_path / "clips"
    backup_dir = clips_dir / "_backup_720p"
    shots = ep_data.get("shots") or []

    print(f"Episode: {ep_path.name} ({ep_path})")
    print(f"720p backup: {'YES -> ' + str(backup_dir) if backup_dir.exists() else 'no'}")
    print("-" * 86)
    print(f"{'Shot':<10} {'Resolution':<12} {'FPS':<7} {'Dur(s)':<8} {'Raw?':<6} {'LipSync?':<10} {'Size(MB)'}")
    print("-" * 86)

    total_dur = 0.0
    total_bytes = 0
    for s in shots:
        sid = s["id"]
        clip = clips_dir / f"{sid}.mp4"
        raw = clips_dir / f"{sid}_raw.mp4"
        has_ls = any(isinstance(t.get("lipsync"), dict) and t["lipsync"].get("enabled") for t in (s.get("tts") or []))
        if not clip.exists():
            print(f"{sid:<10} {'MISSING':<12} {'-':<7} {'-':<8} {'yes' if raw.exists() else 'no':<6} {'YES' if has_ls else 'no':<10} -")
            continue
        dur, w, h = ffprobe_info(clip)
        fps = ffprobe_fps(clip)
        sz = clip.stat().st_size
        total_dur += dur
        total_bytes += sz
        print(
            f"{sid:<10} {f'{w}x{h}':<12} {fps:<7.1f} {dur:<8.2f} "
            f"{'yes' if raw.exists() else 'no':<6} {'YES' if has_ls else 'no':<10} {sz / (1024*1024):.2f}"
        )

    print("-" * 86)
    print(f"Total clips: {len(shots)} | Total duration: {total_dur:.1f}s | Total size: {total_bytes / (1024*1024):.1f} MB")


def select_pending_shots(
    ep_path: Path,
    shots: list[dict[str, Any]],
    only: set[str] | None,
    force_all: bool,
) -> tuple[list[dict[str, Any]], list[str]]:
    clips_dir = ep_path / "clips"
    pending: list[dict[str, Any]] = []
    skipped_1080: list[str] = []
    for s in shots:
        sid = s["id"]
        if only is not None and sid not in only:
            continue
        clip = clips_dir / f"{sid}.mp4"
        if not clip.exists():
            continue
        if not force_all:
            try:
                _, w, h = ffprobe_info(clip)
                if w >= 1080 and h >= 1920:
                    skipped_1080.append(sid)
                    continue
            except Exception:
                pass
        pending.append(s)
    return pending, skipped_1080


def pack_bundle(
    ep_path: Path,
    ep_data: dict[str, Any],
    shots_subset: list[dict[str, Any]],
    out_zip: Path,
) -> Path:
    clips_dir = ep_path / "clips"
    tts_dir = ep_path / "audio" / "tts"
    ep_json = ep_path / "episode.json"

    files_to_pack: list[tuple[Path, str]] = [(ep_json, "episode.json")]
    for s in shots_subset:
        sid = s["id"]
        clip = clips_dir / f"{sid}.mp4"
        raw = clips_dir / f"{sid}_raw.mp4"
        if clip.exists():
            files_to_pack.append((clip, f"clips/{clip.name}"))
        if raw.exists():
            files_to_pack.append((raw, f"clips/{raw.name}"))
        for t in s.get("tts") or []:
            tid = t.get("id")
            if tid:
                wav = tts_dir / f"{tid}.wav"
                if wav.exists():
                    files_to_pack.append((wav, f"audio/tts/{wav.name}"))

    seen: set[str] = set()
    unique: list[tuple[Path, str]] = []
    for src, arc in files_to_pack:
        if arc not in seen:
            seen.add(arc)
            unique.append((src, arc))

    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_STORED) as zf:
        for src, arc in unique:
            zf.write(src, arcname=arc)
    return out_zip


def cmd_apply(project_root: Path, ep_id: str, src_path: Path, dry_run: bool = False) -> None:
    ep_path, ep_data = load_episode(project_root, ep_id)
    clips_dir = ep_path / "clips"
    backup_dir = clips_dir / "_backup_720p"
    valid_ids = {s["id"] for s in (ep_data.get("shots") or [])}

    tmp: tempfile.TemporaryDirectory[str] | None = None
    try:
        if src_path.is_file() and src_path.suffix.lower() == ".zip":
            tmp = tempfile.TemporaryDirectory(prefix="obscura_colab_apply_")
            with zipfile.ZipFile(src_path, "r") as zf:
                zf.extractall(tmp.name)
            mp4s = sorted(Path(tmp.name).rglob("*.mp4"))
        elif src_path.is_dir():
            mp4s = sorted(src_path.rglob("*.mp4"))
        else:
            raise FileNotFoundError(f"Source not found or unsupported: {src_path}")

        candidates: dict[str, Path] = {}
        for p in mp4s:
            stem = p.stem
            if stem.endswith("_raw") or stem.endswith("_compare") or stem.startswith("._"):
                continue
            if stem in valid_ids:
                candidates[stem] = p

        if not candidates:
            raise RuntimeError(f"No matching shot MP4s found in {src_path}")

        verified: list[tuple[str, Path]] = []
        print(f"Verified {len(candidates)}/{len(valid_ids)} enhanced clips for {ep_path.name}:")
        for sid in sorted(candidates):
            p = candidates[sid]
            dur, w, h = ffprobe_info(p)
            fps = ffprobe_fps(p)
            if w < 720 or h < 1280 or dur <= 0.5:
                raise RuntimeError(f"Clip {p.name} failed sanity check: {w}x{h}, {dur:.2f}s")
            verified.append((sid, p))
            print(f"  [OK] {sid}.mp4 -> {w}x{h} @ {fps:.1f} fps, {dur:.2f}s")

        if dry_run:
            print("Dry run complete — no files modified.")
            return

        backup_dir.mkdir(parents=True, exist_ok=True)
        for sid, src_mp4 in verified:
            dst = clips_dir / f"{sid}.mp4"
            bak = backup_dir / f"{sid}.mp4"
            if dst.exists() and not bak.exists():
                shutil.copy2(dst, bak)
            shutil.copy2(src_mp4, dst)

        print(f"\nApplied {len(verified)} enhanced clips -> {clips_dir}")
        print(f"Original 720p clips backed up -> {backup_dir}")
    finally:
        if tmp is not None:
            tmp.cleanup()


def cmd_restore(project_root: Path, ep_id: str) -> None:
    ep_path, _ = load_episode(project_root, ep_id)
    clips_dir = ep_path / "clips"
    backup_dir = clips_dir / "_backup_720p"
    if not backup_dir.exists():
        raise FileNotFoundError(f"No backup directory found at {backup_dir}")
    restored = 0
    for bak in sorted(backup_dir.glob("*.mp4")):
        shutil.copy2(bak, clips_dir / bak.name)
        restored += 1
    print(f"Restored {restored} original 720p clips from {backup_dir} -> {clips_dir}")


def provision_gpu(session: str, gpu_pref: str) -> str:
    candidates = ["A100", "L4"] if gpu_pref.lower() == "auto" else [gpu_pref.upper()]
    last_err = ""
    for gpu in candidates:
        print(f"\n[colab] Provisioning {gpu} session '{session}'...", flush=True)
        res = subprocess.run(["colab", "new", "--gpu", gpu, "-s", session], capture_output=True, text=True)
        if res.returncode == 0:
            if res.stdout.strip():
                print(res.stdout.strip(), flush=True)
            return gpu
        last_err = (res.stderr or res.stdout or "").strip()
        print(f"[colab] {gpu} unavailable: {last_err}", flush=True)
    raise RuntimeError(f"Could not provision any GPU from {candidates}. Last error:\n{last_err}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Colab GPU quality pass (LatentSync 1.6 + SeedVR2) for obscura-video.")
    parser.add_argument("--project", type=Path, required=True, help="Path to series project root")
    parser.add_argument("--episode", type=str, required=True, help="Episode id, e.g. ep04 or 4")

    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--status", action="store_true", help="Inspect clip resolutions and backup status")
    mode.add_argument("--dry-run", action="store_true", help="Preview pending shots, trim savings, and Colab auth/balance")
    mode.add_argument("--run", action="store_true", help="Execute full automated Colab GPU enhancement pass")
    mode.add_argument("--pack", action="store_true", help="Pack zip bundle locally for manual Colab notebook run")
    mode.add_argument("--apply", type=Path, metavar="ZIP_OR_DIR", help="Apply enhanced clips from zip or directory")
    mode.add_argument("--restore", action="store_true", help="Restore backed-up 720p clips")

    parser.add_argument("--gpu", default=None, choices=["auto", "A100", "L4", "H100", "T4"], help="Override GPU preference")
    parser.add_argument("--res", type=int, default=None, choices=[1080, 1440], help="Override SeedVR2 target short-edge resolution")
    parser.add_argument("--model", default=None, help="Override SeedVR2 model filename or 'auto'")
    parser.add_argument("--color", default=None, choices=["lab", "wavelet", "adain", "none"], help="Override color correction")
    parser.add_argument("--no-lipsync", action="store_true", help="Skip Stage 1 LatentSync 1.6")
    parser.add_argument("--no-upscale", action="store_true", help="Skip Stage 2 SeedVR2 upscale")
    parser.add_argument("--no-trim", action="store_true", help="Disable safe tail-trimming (upscale full raw clip durations)")
    parser.add_argument("--only", type=str, default=None, help="Comma-separated shot IDs to process")
    parser.add_argument("--force-all", action="store_true", help="Re-process shots even if already >= 1080x1920 locally")
    parser.add_argument("--no-apply", action="store_true", help="Download enhanced zip without replacing local clips")
    parser.add_argument("--keep-session", action="store_true", help="Keep Colab VM running after exit (debugging only)")
    args = parser.parse_args()

    project_root = args.project.resolve()
    ep_name = normalize_episode_id(args.episode)

    if args.status:
        cmd_status(project_root, ep_name)
        return
    if args.apply is not None:
        cmd_apply(project_root, ep_name, args.apply.resolve(), dry_run=False)
        return
    if args.restore:
        cmd_restore(project_root, ep_name)
        return

    project_cfg = load_project(project_root)
    colab_cfg = get_colab_cfg(project_cfg)
    ep_path, ep_data = load_episode(project_root, ep_name)
    shots = ep_data.get("shots") or []

    only_set = {s.strip() for s in args.only.split(",") if s.strip()} if args.only else None
    force_all = bool(args.force_all or only_set is not None)
    pending, skipped_1080 = select_pending_shots(ep_path, shots, only_set, force_all=force_all)

    gpu_pref = args.gpu or colab_cfg["gpu"]
    target_res = args.res or int(colab_cfg["upscale_resolution"])
    model_name = args.model or colab_cfg["upscale_model"]
    color_corr = args.color or colab_cfg["color_correction"]
    run_ls = False if args.no_lipsync else bool(colab_cfg["lipsync_enabled"])
    run_up = False if args.no_upscale else bool(colab_cfg["upscale_enabled"])
    trim_used = False if args.no_trim else bool(colab_cfg["trim_to_used_window"])
    trim_pad = float(colab_cfg["trim_pad_sec"])

    outbox_dir = ep_path / "build" / "_tmp" / "colab"
    in_zip = outbox_dir / f"{ep_name}_colab_in.zip"
    out_zip = outbox_dir / f"{ep_name}_colab_out.zip"

    if args.pack:
        if not pending:
            print(f"No pending clips to pack for {ep_name} (use --force-all to include 1080p clips).")
            return
        pack_bundle(ep_path, ep_data, pending, in_zip)
        print(f"Packed {len(pending)} shots -> {in_zip} ({in_zip.stat().st_size / (1024*1024):.1f} MB)")
        return

    # Compute duration / trim preview
    raw_sec = 0.0
    eff_sec = 0.0
    ls_shots: list[str] = []
    for s in pending:
        dur, _, _ = ffprobe_info(ep_path / "clips" / f"{s['id']}.mp4")
        raw_sec += dur
        eff_sec += compute_safe_tail_duration(s, dur, trim_pad) if trim_used else dur
        if any(isinstance(t.get("lipsync"), dict) and t["lipsync"].get("enabled") for t in (s.get("tts") or [])):
            ls_shots.append(s["id"])

    saved_pct = (1.0 - eff_sec / raw_sec) * 100.0 if raw_sec > 0 else 0.0

    if args.dry_run:
        auth_ok, auth_msg = check_colab_auth()
        print(f"=== Colab Quality Pass Dry-Run | {ep_name} ===")
        print(f"Colab enabled in project.json: {colab_cfg['enabled']}")
        print(f"CLI Auth: {'OK' if auth_ok else 'NOT READY'} ({auth_msg.splitlines()[0] if auth_msg else ''})")
        print(f"GPU preference: {gpu_pref} | SeedVR2: {model_name} @ {target_res}p (color={color_corr})")
        print(f"Stage 1 LatentSync 1.6: {'ON' if run_ls else 'OFF'} ({len(ls_shots)} dialogue shots: {', '.join(ls_shots) or 'none'})")
        print(f"Stage 2 SeedVR2 upscale: {'ON' if run_up else 'OFF'} | Safe tail-trim: {'ON' if trim_used else 'OFF'}")
        if skipped_1080:
            print(f"Skipping {len(skipped_1080)} shots already >= 1080x1920: {', '.join(skipped_1080)}")
        print(f"Pending shots ({len(pending)}): {', '.join(s['id'] for s in pending) or 'none'}")
        print(f"Video duration to upscale: {raw_sec:.1f}s raw -> {eff_sec:.1f}s effective (saved {saved_pct:.1f}%)")
        if auth_ok:
            subprocess.run(["colab", "usage"], check=False)
        return

    # --run: full automated flow
    auth_ok, auth_msg = check_colab_auth()
    if not auth_ok:
        raise RuntimeError(auth_msg)
    if not pending:
        print(f"All shots for {ep_name} are already >= 1080x1920! Use --force-all to re-run.")
        return

    if skipped_1080:
        print(f"[local] Skipping {len(skipped_1080)} shots already >=1080x1920: {', '.join(skipped_1080)}", flush=True)
    print(f"[local] Packing {len(pending)} shots ({raw_sec:.1f}s raw -> {eff_sec:.1f}s trimmed)...", flush=True)
    pack_bundle(ep_path, ep_data, pending, in_zip)
    if out_zip.exists():
        out_zip.unlink()

    session = f"obscura-{ep_name}"
    subprocess.run(["colab", "stop", "-s", session], capture_output=True, text=True)

    t0 = time.time()
    provisioned = False
    try:
        gpu_used = provision_gpu(session, gpu_pref)
        provisioned = True

        remote_in = f"/content/{ep_name}_colab_in.zip"
        remote_out = f"/content/{ep_name}_colab_out.zip"
        print(f"[colab] Uploading {in_zip.name} ({in_zip.stat().st_size / (1024*1024):.1f} MB)...", flush=True)
        subprocess.run(["colab", "upload", "-s", session, str(in_zip), remote_in], check=True)

        env_pairs = [
            f"OBSCURA_EPISODE={ep_name}",
            f"OBSCURA_BUNDLE_ZIP={remote_in}",
            f"OBSCURA_OUT_ZIP={remote_out}",
            f"OBSCURA_RUN_LATENTSYNC={'1' if run_ls else '0'}",
            f"OBSCURA_RUN_SEEDVR2={'1' if run_up else '0'}",
            f"OBSCURA_SEEDVR2_MODEL={model_name}",
            f"OBSCURA_SEEDVR2_RES={target_res}",
            f"OBSCURA_COLOR_CORRECTION={color_corr}",
            f"OBSCURA_LS_STEPS={int(colab_cfg['lipsync_steps'])}",
            f"OBSCURA_LS_GUIDANCE={float(colab_cfg['lipsync_guidance'])}",
            f"OBSCURA_TRIM_USED={'1' if trim_used else '0'}",
            f"OBSCURA_TRIM_PAD={trim_pad}",
            f"OBSCURA_ONLY_SHOTS={','.join(s['id'] for s in pending)}",
            "OBSCURA_FORCE=1",
        ]
        exec_cmd = ["colab", "exec", "-s", session, "-f", str(REMOTE_WORKER), "--timeout", "0"]
        for kv in env_pairs:
            exec_cmd.extend(["--env", kv])

        print(f"[colab] Running optimized enhancement on {gpu_used} ({len(pending)} shots)...", flush=True)
        subprocess.run(exec_cmd, check=True)

        print(f"[colab] Downloading {remote_out} -> {out_zip}...", flush=True)
        subprocess.run(["colab", "download", "-s", session, remote_out, str(out_zip)], check=True)
    finally:
        if provisioned and not args.keep_session:
            print(f"[colab] Stopping session '{session}' to protect Compute Units...", flush=True)
            subprocess.run(["colab", "stop", "-s", session], check=False)

    print(f"\n[colab] Completed in {(time.time() - t0) / 60:.1f} min -> {out_zip}", flush=True)
    subprocess.run(["colab", "usage"], check=False)

    if not args.no_apply:
        cmd_apply(project_root, ep_name, out_zip, dry_run=False)


if __name__ == "__main__":
    main()
