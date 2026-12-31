"""Assemble static animatic (--animatic) or final video (--final) from episode.json (Stage 3 / 4 / 5).

Features:
- Animatic mode: Ken Burns zoompan, start->end keyframe split, optional top-left shot ID review badges
- Final mode: I2V clips with clip_in_sec trims, optional retime_segments, flashback visual grading preset
- Dual-platform final delivery:
  1. Native 24 fps master (<slug>_<ep>_final.mp4) for YouTube Shorts / TikTok
  2. Optional RIFE-interpolated 30 fps Instagram Reels build (<slug>_<ep>_final_ig30.mp4),
     toggled via project.json -> delivery.instagram_30fps.enabled (or --ig30 / --no-ig30),
     using local GPU RIFE when available or cloud fal.ai RIFE automatically when local GPU cannot run it.
- Multi-zone acoustic beds (looping/crossfading room tone & hums), TTS highpass & trims, Foley SFX, endcard
- 2-pass linear EBU R128 loudness normalization (-16 LUFS default)
- Burned-in ASS subtitles in 9:16 safe zones (burned natively AFTER interpolation for sharp 30 fps text)

Usage:
  python scripts/assemble.py --project . --episode ep01 --animatic
  python scripts/assemble.py --project . --episode ep01 --animatic --no-badges
  python scripts/assemble.py --project . --episode ep01 --final
  python scripts/assemble.py --project . --episode ep01 --final --no-ig30
  python scripts/assemble.py --project . --episode ep01 --final --ig30 --interp-provider auto
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from common import (
    escape_ffmpeg_filter_path,
    ffprobe_fps,
    ffprobe_info,
    find_fonts_dir,
    find_system_font,
    load_episode,
    load_project,
    resolve_ref_path,
    run_ffmpeg,
)
from interpolate_fps import VALID_PROVIDERS, interpolate_video_segments


def parse_resolution(res: str) -> tuple[int, int]:
    w, h = res.lower().split("x")
    return int(w), int(h)


def resolve_kf_file(kf_dir: Path, shot: dict[str, Any], which: str) -> Path | None:
    spec = shot.get(f"keyframe_{which}")
    if not spec:
        return None
    if isinstance(spec, dict) and spec.get("file"):
        return kf_dir / spec["file"]
    return kf_dir / f"{shot['id']}_{which}.jpg"


def render_static_motion(
    img_path: Path,
    out_mp4: Path,
    dur: float,
    width: int,
    height: int,
    fps: int,
    z0: float,
    z1: float,
    focus_y: float,
    badge_text: str | None = None,
) -> Path:
    n_frames = max(1, int(round(dur * fps)))
    dz = z1 - z0
    up_w, up_h = width * 2, height * 2
    vf_parts = [
        f"scale={up_w}:{up_h}:force_original_aspect_ratio=increase:flags=lanczos",
        f"crop={up_w}:{up_h}",
        (
            f"zoompan=z='{z0:.4f}+{dz:.4f}*on/{n_frames}':d={n_frames}:"
            f"x='iw/2-(iw/zoom/2)':"
            f"y='ih*{focus_y:.3f}-(ih/zoom*{focus_y:.3f})':"
            f"s={width}x{height}:fps={fps}"
        ),
        "setsar=1",
    ]
    if badge_text:
        safe = badge_text.replace(":", r"\:").replace("'", r"\'")
        badge_font = find_system_font(["segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"])
        font_opt = f"fontfile='{escape_ffmpeg_filter_path(badge_font)}':" if badge_font else ""
        vf_parts.append(
            f"drawtext={font_opt}text='{safe}':"
            f"fontcolor=white@0.88:fontsize=30:box=1:boxcolor=black@0.55:boxborderw=10:x=36:y=56"
        )
    run_ffmpeg(
        [
            "-i", str(img_path),
            "-vf", ",".join(vf_parts),
            "-t", f"{dur:.4f}",
            "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "17",
            str(out_mp4),
        ]
    )
    return out_mp4


def build_effect_chain(preset: str | None, dur: float) -> str:
    if preset == "flashback":
        return (
            "hue=s=0.14,"
            "colorbalance=rs=-0.03:gs=0.01:bs=0.05,"
            "eq=contrast=1.18:brightness=-0.02,"
            "noise=alls=14:allf=t+u,"
            "vignette=PI/3.0,"
            "fade=t=in:st=0:d=0.14:color=white,"
            f"fade=t=out:st={max(0.1, dur - 0.14):.3f}:d=0.14:color=white"
        )
    if preset == "noir":
        return "hue=s=0.0,eq=contrast=1.22:brightness=-0.03,noise=alls=10:allf=t+u,vignette=PI/3.2"
    return ""


def build_shot_video(
    shot: dict[str, Any],
    kf_dir: Path,
    clips_dir: Path,
    tmp_dir: Path,
    width: int,
    height: int,
    fps: int,
    is_animatic: bool,
    allow_mixed: bool,
    show_badges: bool,
) -> Path:
    sid = shot["id"]
    dur = float(shot["duration_sec"])
    video_cfg = shot.get("video") or {}
    anim_cfg = shot.get("animatic") or {}
    clip_path = clips_dir / f"{sid}.mp4"
    out_seg = tmp_dir / f"{sid}_v.mp4"

    if not is_animatic:
        if not clip_path.exists():
            if not allow_mixed:
                raise FileNotFoundError(
                    f"[{sid}] Missing video clip: {clip_path} (run generate_clips.py first, or pass --allow-mixed)"
                )
        else:
            vf_norm = f"fps={fps},scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,crop={width}:{height},setsar=1"
            fx = build_effect_chain(video_cfg.get("effect_preset"), dur)
            retime = video_cfg.get("retime_segments")
            if retime:
                seg_filters = []
                labels = []
                for i, seg in enumerate(retime):
                    st = float(seg["start"])
                    en = float(seg["end"])
                    spd = float(seg.get("speed", 1.0))
                    pts = f"(PTS-STARTPTS)/{spd:.4f}" if spd != 1.0 else "PTS-STARTPTS"
                    seg_filters.append(f"[0:v]trim={st:.4f}:{en:.4f},setpts={pts}[v{i}]")
                    labels.append(f"[v{i}]")
                tail = f"{vf_norm},{fx}" if fx else vf_norm
                fc = ";".join(seg_filters) + f";{''.join(labels)}concat=n={len(labels)}:v=1:a=0,{tail}[vout]"
                run_ffmpeg(
                    [
                        "-i", str(clip_path),
                        "-filter_complex", fc,
                        "-map", "[vout]",
                        "-t", f"{dur:.4f}",
                        "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "16",
                        str(out_seg),
                    ]
                )
                return out_seg

            clip_in = float(video_cfg.get("clip_in_sec", 0.0))
            vf_full = f"setpts=PTS-STARTPTS,{vf_norm}" + (f",{fx}" if fx else "")
            run_ffmpeg(
                [
                    "-ss", f"{clip_in:.4f}",
                    "-i", str(clip_path),
                    "-t", f"{dur:.4f}",
                    "-vf", vf_full,
                    "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "16",
                    str(out_seg),
                ]
            )
            return out_seg

    # Animatic / fallback keyframe path
    kf_start = resolve_kf_file(kf_dir, shot, "start") or (kf_dir / f"{sid}_start.jpg")
    if not kf_start.exists():
        raise FileNotFoundError(f"[{sid}] Missing start keyframe: {kf_start}")

    z0 = float(anim_cfg.get("zoom_start", 1.00))
    z1 = float(anim_cfg.get("zoom_end", 1.04))
    focus_y = float(anim_cfg.get("focus_y", 0.42))

    kf_end = resolve_kf_file(kf_dir, shot, "end")
    split_sec = None
    if isinstance(shot.get("keyframe_end"), dict):
        split_sec = shot["keyframe_end"].get("animatic_split_sec")
    if kf_end and kf_end.exists():
        split_sec = float(split_sec) if split_sec else round(dur * 0.5, 3)
        dur_a = max(0.2, min(dur - 0.2, split_sec))
        dur_b = max(0.2, dur - dur_a)
        seg_a = tmp_dir / f"{sid}_a.mp4"
        seg_b = tmp_dir / f"{sid}_b.mp4"
        z_mid = (z0 + z1) / 2.0
        render_static_motion(
            kf_start, seg_a, dur_a, width, height, fps, z0, z_mid, focus_y,
            badge_text=f"{sid} (start)" if show_badges else None,
        )
        render_static_motion(
            kf_end, seg_b, dur_b, width, height, fps, z_mid, z1, focus_y,
            badge_text=f"{sid} (end)" if show_badges else None,
        )
        lst = tmp_dir / f"{sid}_pair.txt"
        lst.write_text(f"file '{seg_a.as_posix()}'\nfile '{seg_b.as_posix()}'\n", encoding="utf-8")
        run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(out_seg)])
        return out_seg

    return render_static_motion(
        kf_start, out_seg, dur, width, height, fps, z0, z1, focus_y,
        badge_text=sid if show_badges else None,
    )


def apply_linear_loudnorm(
    raw_mix: Path, out_wav: Path, target_i: float = -16.0, target_tp: float = -1.5, target_lra: float = 11.0
) -> None:
    stderr = run_ffmpeg(
        [
            "-i", str(raw_mix),
            "-af", f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}:print_format=json",
            "-f", "null", "-",
        ],
        capture_stderr=True,
    )
    match = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", stderr, re.DOTALL)
    if not match:
        # Fallback for completely silent test mixes
        run_ffmpeg(["-i", str(raw_mix), "-ar", "48000", "-ac", "2", str(out_wav)])
        return
    stats = json.loads(match.group(0))
    if stats.get("input_i") in ("-inf", "inf", None):
        run_ffmpeg(["-i", str(raw_mix), "-ar", "48000", "-ac", "2", str(out_wav)])
        return
    ln_filter = (
        f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}:"
        f"measured_I={stats['input_i']}:measured_TP={stats['input_tp']}:"
        f"measured_LRA={stats['input_lra']}:measured_thresh={stats['input_thresh']}:"
        f"offset={stats['target_offset']}:linear=true"
    )
    run_ffmpeg(["-i", str(raw_mix), "-af", ln_filter, "-ar", "48000", "-ac", "2", str(out_wav)])


def resolve_audio_file(project_root: Path, ep_path: Path, raw: str, default_sub: str) -> Path:
    p = Path(raw)
    if p.is_absolute():
        return p
    for cand in (
        ep_path / "audio" / default_sub / p,
        ep_path / p,
        project_root / "audio" / "shared_sfx" / p,
        project_root / p,
    ):
        if cand.exists():
            return cand
    return ep_path / "audio" / default_sub / p


def mux_with_subtitles(
    video_in: Path,
    audio_in: Path,
    ass_path: Path,
    burn_subtitles: bool,
    fps: int,
    out_mp4: Path,
) -> Path:
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    mux_cmd = ["-i", str(video_in), "-i", str(audio_in)]
    if burn_subtitles and ass_path.exists():
        fonts_dir = find_fonts_dir()
        ass_esc = escape_ffmpeg_filter_path(ass_path)
        if fonts_dir:
            vf_sub = f"ass='{ass_esc}':fontsdir='{escape_ffmpeg_filter_path(fonts_dir)}'"
        else:
            vf_sub = f"ass='{ass_esc}'"
        mux_cmd.extend(["-vf", vf_sub])

    mux_cmd.extend(
        [
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "17", "-r", str(fps),
            "-c:a", "aac", "-b:a", "192k",
            "-shortest",
            str(out_mp4),
        ]
    )
    run_ffmpeg(mux_cmd)
    return out_mp4


def resolve_ig30_config(
    proj: dict[str, Any],
    ep_data: dict[str, Any],
    ig30_override: bool | None = None,
    ig_fps_override: int | None = None,
    provider_override: str | None = None,
) -> dict[str, Any]:
    proj_ig = ((proj.get("delivery") or {}).get("instagram_30fps")) or {}
    ep_ig = ((ep_data.get("delivery") or {}).get("instagram_30fps")) or {}
    cfg = {
        "enabled": False,
        "target_fps": 30,
        "provider": "auto",
        "suffix": "_ig30",
        "cloud_model": "fal-ai/rife/video",
        "fal_num_frames": 4,
        "rife_model": "rife-v4.6",
        **proj_ig,
        **ep_ig,
    }
    if ig30_override is not None:
        cfg["enabled"] = ig30_override
    if ig_fps_override is not None:
        cfg["target_fps"] = int(ig_fps_override)
    if provider_override is not None:
        cfg["provider"] = provider_override
    return cfg


def assemble_episode(
    project_root: Path,
    ep_id: str,
    is_animatic: bool,
    allow_mixed: bool,
    show_badges: bool,
    burn_subtitles: bool,
    out_override: Path | None,
    ig30_override: bool | None = None,
    ig_fps_override: int | None = None,
    interp_provider_override: str | None = None,
) -> Path:
    proj = load_project(project_root)
    ep_path, ep_data = load_episode(project_root, ep_id)
    fmt = {**(proj.get("format") or {}), **(ep_data.get("format") or {})}
    width, height = parse_resolution(fmt.get("resolution", "1080x1920"))
    fps = int(fmt.get("fps", 24))

    kf_dir = ep_path / "keyframes"
    clips_dir = ep_path / "clips"
    build_dir = ep_path / "build"
    tmp_dir = build_dir / "_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    shots = ep_data.get("shots", [])
    if not shots:
        raise ValueError(f"No shots defined in {ep_path / 'episode.json'}")

    shot_video_files: list[Path] = []
    video_files: list[Path] = []
    timeline_starts: dict[str, float] = {}
    timeline_ends: dict[str, float] = {}
    cursor = 0.0
    mode_label = "Animatic" if is_animatic else "Final"
    print(f"\n=== Building {ep_path.name} ('{ep_data.get('title', '')}') [{mode_label}] ===")
    for s in shots:
        sid = s["id"]
        dur = float(s["duration_sec"])
        timeline_starts[sid] = cursor
        vf_path = build_shot_video(s, kf_dir, clips_dir, tmp_dir, width, height, fps, is_animatic, allow_mixed, show_badges)
        shot_video_files.append(vf_path)
        video_files.append(vf_path)
        end_t = round(cursor + dur, 3)
        timeline_ends[sid] = end_t
        print(f"  {sid:<10} {cursor:6.2f}s -> {end_t:6.2f}s  ({dur:4.2f}s)")
        cursor = end_t

    content_end = cursor
    endcard_cfg = {**(proj.get("brand") or {}), **(ep_data.get("endcard") or {})}
    endcard_enabled = bool(endcard_cfg.get("enabled", True))
    endcard_img_raw = endcard_cfg.get("image") or endcard_cfg.get("endcard_image")
    endcard_dur = float(endcard_cfg.get("duration_sec", endcard_cfg.get("endcard_duration_sec", 1.6)))
    total_dur = content_end
    resolved_endcard_png: Path | None = None

    if endcard_enabled and endcard_img_raw:
        ec_path = resolve_ref_path(project_root, ep_path, endcard_img_raw)
        if ec_path.exists():
            resolved_endcard_png = ec_path
            ec_mp4 = tmp_dir / "endcard.mp4"
            run_ffmpeg(
                [
                    "-loop", "1", "-i", str(ec_path),
                    "-t", f"{endcard_dur:.3f}",
                    "-vf", f"fps={fps},scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,crop={width}:{height},fade=t=in:st=0.20:d=0.25,setsar=1",
                    "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "17",
                    str(ec_mp4),
                ]
            )
            video_files.append(ec_mp4)
            total_dur = round(content_end + endcard_dur, 3)
            print(f"  {'endcard':<10} {content_end:6.2f}s -> {total_dur:6.2f}s  ({endcard_dur:4.2f}s)")
        else:
            print(f"  [WARN] Endcard image not found ({ec_path}); skipping endcard.")

    max_dur = float(fmt.get("max_duration_sec", 59.5))
    if total_dur > max_dur:
        print(f"  [WARN] Total runtime {total_dur:.2f}s exceeds max_duration_sec={max_dur:.2f}s!")

    concat_list = tmp_dir / "concat.txt"
    concat_list.write_text("\n".join(f"file '{p.as_posix()}'" for p in video_files), encoding="utf-8")
    raw_video = tmp_dir / "video_raw.mp4"
    run_ffmpeg(["-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", str(raw_video)])

    # 2. Mix audio tracks
    inputs: list[str] = ["-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={total_dur:.3f}"]
    filters: list[str] = []
    mix_labels: list[str] = ["[0:a]"]
    idx = 1

    def add_track(path: Path, delay_sec: float, chain: list[str]) -> None:
        nonlocal idx
        if not path.exists():
            print(f"  [WARN] Missing audio file: {path}")
            return
        inputs.extend(["-i", str(path)])
        d_ms = max(0, int(round(delay_sec * 1000.0)))
        ops = ["aresample=48000", "aformat=channel_layouts=stereo", *chain, f"adelay={d_ms}|{d_ms}"]
        filters.append(f"[{idx}:a]{','.join(ops)}[a{idx}]")
        mix_labels.append(f"[a{idx}]")
        idx += 1

    def resolve_time_marker(val: Any, default_val: float, use_end: bool = False) -> float:
        if val is None:
            return default_val
        if isinstance(val, (int, float)):
            return float(val)
        if str(val) == "content_end":
            return content_end
        if str(val) == "total_end":
            return total_dur
        if use_end and str(val) in timeline_ends:
            return timeline_ends[str(val)]
        if str(val) in timeline_starts:
            return timeline_starts[str(val)]
        return default_val

    # Acoustic beds (supports auto-tiling/crossfading if bed spans longer than source audio!)
    for bed in ep_data.get("audio_beds", []):
        bed_path = resolve_audio_file(project_root, ep_path, bed["file"], "sfx")
        if not bed_path.exists():
            print(f"  [WARN] Missing audio bed: {bed_path}")
            continue
        b_start = resolve_time_marker(bed.get("from_shot", bed.get("start_sec")), 0.0, use_end=False)
        b_start += float(bed.get("start_offset_sec", 0.0))
        b_end = resolve_time_marker(bed.get("to_shot", bed.get("end_sec")), content_end, use_end=bool(bed.get("inclusive_end", False)))
        span = max(0.2, b_end - b_start)
        vol_db = float(bed.get("volume_db", -14.0))
        fade_in = float(bed.get("fade_in", 0.25))
        fade_out = float(bed.get("fade_out", 0.15))
        xfade = float(bed.get("loop_crossfade_sec", 0.60))

        src_dur, _, _ = ffprobe_info(bed_path)
        usable = max(0.5, src_dur - 0.15)
        if span <= usable:
            chain = [
                f"atrim=0:{span:.3f}",
                f"volume={vol_db:+.1f}dB",
                f"afade=t=in:st=0:d={min(fade_in, span * 0.4):.3f}",
                f"afade=t=out:st={max(0.0, span - fade_out):.3f}:d={min(fade_out, span * 0.4):.3f}",
            ]
            add_track(bed_path, b_start, chain)
        else:
            pos = 0.0
            step = max(0.5, usable - xfade)
            while pos < span - 0.05:
                seg_dur = min(usable, span - pos)
                fi = fade_in if pos == 0.0 else min(xfade, seg_dur * 0.4)
                fo = fade_out if (pos + seg_dur >= span - 0.05) else min(xfade, seg_dur * 0.4)
                chain = [
                    f"atrim=0:{seg_dur:.3f}",
                    f"volume={vol_db:+.1f}dB",
                    f"afade=t=in:st=0:d={fi:.3f}",
                    f"afade=t=out:st={max(0.0, seg_dur - fo):.3f}:d={fo:.3f}",
                ]
                add_track(bed_path, b_start + pos, chain)
                pos += step

    # Per-shot TTS and SFX cues
    for s in shots:
        s_start = timeline_starts[s["id"]]
        for cue in s.get("tts", []):
            wav_name = cue["id"] if str(cue["id"]).endswith(".wav") else f"{cue['id']}.wav"
            c_path = resolve_audio_file(project_root, ep_path, wav_name, "tts")
            chain = ["highpass=f=85", f"volume={float(cue.get('gain_db', 0.0)):+.1f}dB"]
            in_sec = float(cue.get("in_sec", 0.0))
            trim_sec = cue.get("trim_sec")
            if in_sec > 0 or trim_sec is not None:
                if trim_sec is not None:
                    chain.append(f"atrim=start={in_sec:.3f}:duration={float(trim_sec):.3f}")
                else:
                    chain.append(f"atrim=start={in_sec:.3f}")
                chain.append("asetpts=PTS-STARTPTS")
            if cue.get("extra_af"):
                chain.append(cue["extra_af"])
            if float(cue.get("fade_in", 0.0)) > 0:
                chain.append(f"afade=t=in:st=0:d={float(cue['fade_in']):.3f}")
            if float(cue.get("fade_out", 0.0)) > 0 and trim_sec is not None:
                fo = float(cue["fade_out"])
                chain.append(f"afade=t=out:st={max(0.0, float(trim_sec) - fo):.3f}:d={fo:.3f}")
            add_track(c_path, s_start + float(cue.get("offset_sec", 0.0)), chain)

        for cue in s.get("sfx", []):
            c_path = resolve_audio_file(project_root, ep_path, cue["file"], "sfx")
            chain = [f"volume={float(cue.get('gain_db', 0.0)):+.1f}dB"]
            in_sec = float(cue.get("in_sec", 0.0))
            trim_sec = cue.get("trim_sec")
            if in_sec > 0 or trim_sec is not None:
                if trim_sec is not None:
                    chain.append(f"atrim=start={in_sec:.3f}:duration={float(trim_sec):.3f}")
                else:
                    chain.append(f"atrim=start={in_sec:.3f}")
                chain.append("asetpts=PTS-STARTPTS")
            if cue.get("extra_af"):
                chain.append(cue["extra_af"])
            if float(cue.get("fade_in", 0.0)) > 0:
                chain.append(f"afade=t=in:st=0:d={float(cue['fade_in']):.3f}")
            if float(cue.get("fade_out", 0.0)) > 0 and trim_sec is not None:
                fo = float(cue["fade_out"])
                chain.append(f"afade=t=out:st={max(0.0, float(trim_sec) - fo):.3f}:d={fo:.3f}")
            add_track(c_path, s_start + float(cue.get("offset_sec", 0.0)), chain)

    # Optional endcard hit (e.g., sfx_sub_boom.wav on cut to endcard)
    if endcard_cfg.get("sub_boom_sfx"):
        boom_path = resolve_audio_file(project_root, ep_path, endcard_cfg["sub_boom_sfx"], "sfx")
        add_track(boom_path, max(0.0, content_end - 0.04), [f"volume={float(endcard_cfg.get('sub_boom_db', -3.5)):+.1f}dB"])

    raw_mix = tmp_dir / "audio_raw.wav"
    if len(mix_labels) == 1:
        run_ffmpeg(["-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={total_dur:.3f}", "-ar", "48000", "-ac", "2", str(raw_mix)])
    else:
        filters.append(f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:normalize=0[aout]")
        run_ffmpeg(
            [
                *inputs,
                "-filter_complex", ";".join(filters),
                "-map", "[aout]",
                "-t", f"{total_dur:.3f}",
                "-ar", "48000", "-ac", "2",
                str(raw_mix),
            ]
        )

    mastering = proj.get("audio_mastering") or {}
    mixed_audio = tmp_dir / "audio_mixed.wav"
    apply_linear_loudnorm(
        raw_mix,
        mixed_audio,
        target_i=float(mastering.get("target_lufs", -16.0)),
        target_tp=float(mastering.get("target_tp", -1.5)),
        target_lra=float(mastering.get("target_lra", 11.0)),
    )

    # 3. Burn ASS subtitles (if present) and mux primary master MP4 (24 fps YouTube Shorts / TikTok)
    slug = proj.get("project_slug", "series")
    default_out = build_dir / f"{slug}_{ep_path.name}_{'animatic' if is_animatic else 'final'}.mp4"
    final_mp4 = out_override.resolve() if out_override else default_out
    ass_path = ep_path / "subtitles.ass"

    mux_with_subtitles(raw_video, mixed_audio, ass_path, burn_subtitles, fps, final_mp4)
    print(f"Built {mode_label} ({total_dur:.2f}s @ {fps} fps, YouTube/TikTok) -> {final_mp4}")

    # 4. Optional interpolated 30 fps delivery for Instagram Reels (final mode only)
    ig_cfg = resolve_ig30_config(proj, ep_data, ig30_override, ig_fps_override, interp_provider_override)
    if (not is_animatic) and bool(ig_cfg.get("enabled")):
        ig_fps = int(ig_cfg.get("target_fps", 30))
        if ig_fps != fps:
            suffix = str(ig_cfg.get("suffix", "_ig30"))
            ig_mp4 = final_mp4.with_name(f"{final_mp4.stem}{suffix}{final_mp4.suffix}")
            raw_ig_video = tmp_dir / f"video_raw_{ig_fps}fps.mp4"
            _, resolved_provider = interpolate_video_segments(
                shot_segments=shot_video_files,
                raw_video=raw_video,
                out_video=raw_ig_video,
                target_fps=ig_fps,
                provider=str(ig_cfg.get("provider", "auto")),
                project_root=project_root,
                hw_cfg=proj.get("hardware") or {},
                ig_cfg=ig_cfg,
                endcard_png=resolved_endcard_png,
                endcard_dur=endcard_dur if resolved_endcard_png else 0.0,
                resolution=(width, height),
                tmp_dir=tmp_dir / f"interp_{ig_fps}fps",
            )
            mux_with_subtitles(raw_ig_video, mixed_audio, ass_path, burn_subtitles, ig_fps, ig_mp4)
            actual_fps = ffprobe_fps(ig_mp4)
            print(
                f"Built Instagram Reels ({total_dur:.2f}s @ {actual_fps:.0f} fps via {resolved_provider}) -> {ig_mp4}"
            )
        else:
            print(f"Skipping Instagram delivery: target_fps ({ig_fps}) matches master fps ({fps}).")

    return final_mp4


def main() -> None:
    parser = argparse.ArgumentParser(description="Assemble static animatic or final vertical episode video.")
    parser.add_argument("--project", type=Path, default=Path("."), help="Series workspace root")
    parser.add_argument("--episode", type=str, required=True, help="Episode id (e.g., ep01)")
    parser.add_argument("--animatic", action="store_true", help="Build static keyframe animatic (default)")
    parser.add_argument("--final", action="store_true", help="Build final video from clips/")
    parser.add_argument("--allow-mixed", action="store_true", help="In --final mode, fall back to keyframes for missing clips")
    parser.add_argument("--no-badges", action="store_true", help="Hide shot ID review badges in animatic mode")
    parser.add_argument("--no-subtitles", action="store_true", help="Skip burning subtitles.ass")
    parser.add_argument("--out", type=Path, default=None, help="Override output MP4 path")
    ig_group = parser.add_mutually_exclusive_group()
    ig_group.add_argument("--ig30", action="store_true", help="Force-enable 30 fps interpolated Instagram Reels output in --final mode")
    ig_group.add_argument("--no-ig30", action="store_true", help="Disable 30 fps Instagram Reels output even if enabled in project.json")
    parser.add_argument("--ig-fps", type=int, default=None, help="Override Instagram target FPS (default: 30)")
    parser.add_argument(
        "--interp-provider",
        choices=list(VALID_PROVIDERS),
        default=None,
        help="Override interpolation provider (auto, rife-ncnn-local, rife-torch-local, fal-cloud, ffmpeg-mci)",
    )
    args = parser.parse_args()

    is_animatic = args.animatic or (not args.final)
    show_badges = is_animatic and (not args.no_badges)
    ig30_override = True if args.ig30 else (False if args.no_ig30 else None)
    assemble_episode(
        project_root=args.project.resolve(),
        ep_id=args.episode,
        is_animatic=is_animatic,
        allow_mixed=args.allow_mixed,
        show_badges=show_badges,
        burn_subtitles=not args.no_subtitles,
        out_override=args.out,
        ig30_override=ig30_override,
        ig_fps_override=args.ig_fps,
        interp_provider_override=args.interp_provider,
    )


if __name__ == "__main__":
    main()
