"""Run speech-window FP32 Lip-Sync (local MuseTalk 1.5) for episode dialogue shots (Stage 4 / Stage 5).

Key production safeguards:
- Full FP32 precision (no --use_float16) for crisp mouth boundaries.
- Speech-window compositing: runs lip-sync ONLY during [offset - pad, offset + speech_dur + pad]
  and alpha-crossfades back onto the untouched *_raw.mp4 outside speech.
- Optional speaker ROI crop (x_frac, y_frac, w_frac, h_frac) so multi-character or small-face shots
  isolate the speaking character without corrupting other faces.
- Optional audio_trim_sec so interrupted/door-slam lines stop lip movement cleanly before the cutoff.

Usage:
  python scripts/run_lipsync.py --project . --episode ep01 --dry-run
  python scripts/run_lipsync.py --project . --episode ep01 --all
  python scripts/run_lipsync.py --project . --episode ep01 --shot S01_07
"""
from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path
from typing import Any

from common import ffprobe_info, load_episode, load_project, run_ffmpeg

WINDOW_PAD_SEC = 0.22
FADE_SEC = 0.12


def prepare_window_clip(
    video_in: Path,
    out_mp4: Path,
    start_sec: float,
    dur_sec: float,
    crop_rect: tuple[int, int, int, int] | None = None,
) -> Path:
    cmd = ["-ss", f"{start_sec:.4f}", "-i", str(video_in), "-t", f"{dur_sec:.4f}"]
    if crop_rect:
        cx, cy, cw, ch = crop_rect
        cmd.extend(["-vf", f"crop={cw}:{ch}:{cx}:{cy}"])
    cmd.extend(["-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "14", str(out_mp4)])
    run_ffmpeg(cmd)
    return out_mp4


def prepare_window_audio(
    audio_in: Path,
    out_wav: Path,
    lead_pad_ms: int,
    dur_sec: float,
    audio_in_sec: float = 0.0,
    audio_trim_sec: float | None = None,
) -> Path:
    af_parts: list[str] = []
    if audio_in_sec > 0 or audio_trim_sec is not None:
        if audio_trim_sec is not None:
            af_parts.append(f"atrim=start={audio_in_sec:.4f}:duration={audio_trim_sec:.4f}")
        else:
            af_parts.append(f"atrim=start={audio_in_sec:.4f}")
        af_parts.append("asetpts=PTS-STARTPTS")
    af_parts.extend([f"adelay={lead_pad_ms}|{lead_pad_ms}", "apad"])
    run_ffmpeg(
        [
            "-i", str(audio_in),
            "-af", ",".join(af_parts),
            "-t", f"{dur_sec:.4f}",
            "-ar", "48000", "-ac", "2",
            str(out_wav),
        ]
    )
    return out_wav


def composite_window_onto_raw(
    raw_video: Path,
    synced_window: Path,
    out_video: Path,
    win_start: float,
    win_dur: float,
    crop_rect: tuple[int, int, int, int] | None = None,
) -> None:
    fade_out_start = max(0.0, win_dur - FADE_SEC)
    win_end = win_start + win_dur
    ox, oy = (crop_rect[0], crop_rect[1]) if crop_rect else (0, 0)
    fc = (
        f"[1:v]format=yuva420p,"
        f"fade=t=in:st=0:d={FADE_SEC:.3f}:alpha=1,"
        f"fade=t=out:st={fade_out_start:.3f}:d={FADE_SEC:.3f}:alpha=1,"
        f"setpts=PTS+{win_start:.4f}/TB[ov];"
        f"[0:v][ov]overlay={ox}:{oy}:enable='between(t,{win_start:.4f},{win_end:.4f})':eof_action=pass[vout]"
    )
    run_ffmpeg(
        [
            "-i", str(raw_video),
            "-i", str(synced_window),
            "-filter_complex", fc,
            "-map", "[vout]",
            "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "16",
            str(out_video),
        ]
    )


def collect_lipsync_tasks(ep_data: dict[str, Any]) -> list[dict[str, Any]]:
    tasks: list[dict[str, Any]] = []
    for shot in ep_data.get("shots", []):
        sid = shot["id"]
        clip_in_sec = float((shot.get("video") or {}).get("clip_in_sec", 0.0))
        for tts in shot.get("tts", []):
            ls = tts.get("lipsync") or {}
            if not ls.get("enabled"):
                continue
            tts_id = tts["id"]
            audio_name = tts_id if tts_id.endswith(".wav") else f"{tts_id}.wav"
            # Default offset in raw clip coordinates = (clip_in_sec + tts.offset_sec) * 1000
            default_offset_ms = int(round((clip_in_sec + float(tts.get("offset_sec", 0.0))) * 1000.0))
            tasks.append(
                {
                    "shot_id": sid,
                    "audio_name": audio_name,
                    "offset_ms": int(ls.get("offset_ms", default_offset_ms)),
                    "bbox_shift": int(ls.get("bbox_shift", 0)),
                    "cheek_width": int(ls.get("cheek_width", 80)),
                    "roi_frac": tuple(ls["roi_frac"]) if ls.get("roi_frac") else None,
                    "audio_in_sec": float(ls.get("audio_in_sec", tts.get("in_sec", 0.0))),
                    "audio_trim_sec": float(ls["audio_trim_sec"]) if ls.get("audio_trim_sec") is not None else None,
                }
            )
    return tasks


def run_musetalk_task(
    task: dict[str, Any],
    clips_dir: Path,
    tts_dir: Path,
    tmp_dir: Path,
    musetalk_dir: Path,
    venv_py: Path,
) -> None:
    sid = task["shot_id"]
    raw_backup = clips_dir / f"{sid}_raw.mp4"
    target = clips_dir / f"{sid}.mp4"
    if not raw_backup.exists() and target.exists():
        target.rename(raw_backup)
    video_in = raw_backup
    audio_in = tts_dir / task["audio_name"]
    if not video_in.exists():
        print(f"[{sid}] Skipping: missing video {video_in}", flush=True)
        return
    if not audio_in.exists():
        print(f"[{sid}] Skipping: missing audio {audio_in}", flush=True)
        return

    tmp_dir.mkdir(parents=True, exist_ok=True)
    total_dur, vw, vh = ffprobe_info(video_in)
    speech_dur_full, _, _ = ffprobe_info(audio_in)
    speech_dur = min(speech_dur_full, task["audio_trim_sec"]) if task["audio_trim_sec"] else speech_dur_full

    crop_rect = None
    if task["roi_frac"]:
        rx, ry, rw, rh = task["roi_frac"]
        cx = max(0, int(round(vw * rx)) // 2 * 2)
        cy = max(0, int(round(vh * ry)) // 2 * 2)
        cw = min(vw - cx, int(round(vw * rw)) // 2 * 2)
        ch = min(vh - cy, int(round(vh * rh)) // 2 * 2)
        crop_rect = (cx, cy, cw, ch)

    speech_start = task["offset_ms"] / 1000.0
    win_start = max(0.0, speech_start - WINDOW_PAD_SEC)
    win_end = min(total_dur, speech_start + speech_dur + WINDOW_PAD_SEC)
    win_dur = max(0.5, win_end - win_start)
    lead_pad_ms = int(round((speech_start - win_start) * 1000.0))

    win_video = prepare_window_clip(video_in, tmp_dir / f"{sid}_win_raw.mp4", win_start, win_dur, crop_rect)
    win_audio = prepare_window_audio(
        audio_in, tmp_dir / f"{sid}_win_audio.wav", lead_pad_ms, win_dur, task["audio_in_sec"], task["audio_trim_sec"]
    )

    cfg = tmp_dir / f"{sid}.yaml"
    cfg.write_text(
        f'task_0:\n  video_path: "{win_video.as_posix()}"\n  audio_path: "{win_audio.as_posix()}"\n',
        encoding="utf-8",
    )

    out_dir = tmp_dir / f"{sid}_fp32"
    if out_dir.exists():
        for p in out_dir.rglob("*.mp4"):
            p.unlink(missing_ok=True)

    env = dict(os.environ)
    env["TORCH_COMPILE_DISABLE"] = "1"

    print(
        f"[{sid}] MuseTalk 1.5 FP32 [{win_start:.2f}s..{win_end:.2f}s] "
        f"(speech={speech_dur:.2f}s, cheek={task['cheek_width']}, roi={crop_rect})...",
        flush=True,
    )
    subprocess.run(
        [
            str(venv_py), "-m", "scripts.inference",
            "--inference_config", str(cfg),
            "--result_dir", str(out_dir),
            "--unet_model_path", "models/musetalkV15/unet.pth",
            "--unet_config", "models/musetalkV15/musetalk.json",
            "--version", "v15",
            "--bbox_shift", str(task["bbox_shift"]),
            "--extra_margin", "12",
            "--audio_padding_length_left", "3",
            "--audio_padding_length_right", "3",
            "--left_cheek_width", str(task["cheek_width"]),
            "--right_cheek_width", str(task["cheek_width"]),
            "--parsing_mode", "jaw",
        ],
        cwd=str(musetalk_dir),
        env=env,
        check=True,
    )

    produced = [p for p in (out_dir / "v15").glob("*.mp4") if not p.name.startswith("temp_")]
    if not produced:
        raise RuntimeError(f"[{sid}] MuseTalk produced no output in {out_dir / 'v15'}")

    composite_window_onto_raw(video_in, produced[0], target, win_start, win_dur, crop_rect)
    print(f"[{sid}] Lip-synced -> {target}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run local MuseTalk 1.5 FP32 lip-sync on episode dialogue shots.")
    parser.add_argument("--project", type=Path, default=Path("."), help="Series workspace root")
    parser.add_argument("--episode", type=str, required=True, help="Episode id (e.g., ep01)")
    parser.add_argument("--shot", type=str, default=None, help="Comma-separated shot IDs")
    parser.add_argument("--all", action="store_true", help="Run all lip-sync shots")
    parser.add_argument("--dry-run", action="store_true", help="List lip-sync tasks without running")
    parser.add_argument("--musetalk-dir", type=Path, default=None, help="Override path to MuseTalk repository")
    parser.add_argument("--musetalk-python", type=Path, default=None, help="Override path to MuseTalk venv python")
    args = parser.parse_args()

    root = args.project.resolve()
    proj = load_project(root)
    ep_path, ep_data = load_episode(root, args.episode)
    tasks = collect_lipsync_tasks(ep_data)
    only = {s.strip() for s in args.shot.split(",") if s.strip()} if args.shot else None
    tasks = [t for t in tasks if not only or t["shot_id"] in only]

    print(f"{'Shot':<10} {'Audio':<24} {'OffsetMs':<9} {'Cheek':<6} {'Trim':<6} {'ROI'}")
    print("-" * 74)
    for t in tasks:
        print(
            f"{t['shot_id']:<10} {t['audio_name']:<24} {t['offset_ms']:<9} "
            f"{t['cheek_width']:<6} {str(t['audio_trim_sec'] or '-'):<6} {t['roi_frac'] or '-'}"
        )

    if args.dry_run or (not args.all and not only):
        print(f"\nFound {len(tasks)} lip-sync task(s). Pass --all or --shot <ID> to execute.")
        return

    provider = (proj.get("pipeline") or {}).get("lipsync_provider", "musetalk-local")
    if provider == "none":
        print("Lip-sync provider is 'none' in project.json; skipping.")
        return
    if provider != "musetalk-local":
        raise NotImplementedError(
            f"lipsync_provider='{provider}' is configured. For cloud lip-sync (e.g. Sync.so), "
            f"upload the windowed clip/audio or switch to local MuseTalk 1.5 FP32."
        )

    hw = proj.get("hardware") or {}
    musetalk_dir = args.musetalk_dir or (Path(hw["musetalk_dir"]) if hw.get("musetalk_dir") else root / "tools" / "MuseTalk")
    venv_py = args.musetalk_python or (
        Path(hw["musetalk_python"]) if hw.get("musetalk_python") else root / ".venv_lipsync" / "Scripts" / "python.exe"
    )
    if not musetalk_dir.exists() or not venv_py.exists():
        raise FileNotFoundError(
            f"MuseTalk not found (musetalk_dir={musetalk_dir}, python={venv_py}). "
            f"Set hardware.musetalk_dir and hardware.musetalk_python in project.json or pass --musetalk-dir / --musetalk-python."
        )

    clips_dir = ep_path / "clips"
    tts_dir = ep_path / "audio" / "tts"
    tmp_dir = ep_path / "build" / "_tmp" / "lipsync"
    for t in tasks:
        run_musetalk_task(t, clips_dir, tts_dir, tmp_dir, musetalk_dir, venv_py)


if __name__ == "__main__":
    main()
