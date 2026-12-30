"""Generate episode TTS dialogue, Foley SFX (ElevenLabs), procedural FFmpeg SFX, and starter ASS subtitles.

Usage:
  python scripts/generate_audio.py --project . --episode ep01 --dry-run
  python scripts/generate_audio.py --project . --episode ep01 --run
  python scripts/generate_audio.py --project . --episode ep01 --run --only S01_03_hero --force
  python scripts/generate_audio.py --project . --init-shared-sfx
  python scripts/generate_audio.py --project . --episode ep01 --seed-subtitles
"""
from __future__ import annotations

import argparse
import json
import subprocess
import urllib.request
from pathlib import Path
from typing import Any

from common import (
    ffprobe_info,
    load_env_key,
    load_episode,
    load_json,
    load_project,
    run_ffmpeg,
)


def call_elevenlabs_tts(
    api_key: str,
    voice_id: str,
    text: str,
    voice_settings: dict[str, Any],
    out_mp3: Path,
    model_id: str = "eleven_multilingual_v2",
) -> None:
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
    payload = {
        "text": text,
        "model_id": model_id,
        "voice_settings": voice_settings,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"xi-api-key": api_key, "Content-Type": "application/json", "Accept": "audio/mpeg"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        out_mp3.write_bytes(resp.read())


def build_voice_settings(cfg: dict[str, Any], model_id: str) -> dict[str, Any]:
    if model_id == "eleven_v3":
        # eleven_v3 accepts discrete stability in {0.0, 0.5, 1.0} and omits style/speaker_boost
        raw_stab = float(cfg.get("stability", 0.5))
        snapped = min((0.0, 0.5, 1.0), key=lambda x: abs(x - raw_stab))
        return {"stability": snapped}
    vs: dict[str, Any] = {
        "stability": float(cfg.get("stability", 0.70)),
        "similarity_boost": float(cfg.get("similarity_boost", 0.75)),
        "style": float(cfg.get("style", 0.10)),
        "use_speaker_boost": bool(cfg.get("use_speaker_boost", True)),
    }
    if "speed" in cfg and cfg["speed"] is not None:
        vs["speed"] = float(cfg["speed"])
    return vs


def synthesize_tts_line(
    api_key: str,
    tts_dir: Path,
    voices: dict[str, Any],
    line: dict[str, Any],
    force: bool,
) -> Path:
    line_id = line["id"]
    out_wav = tts_dir / (line_id if line_id.endswith(".wav") else f"{line_id}.wav")
    if out_wav.exists() and not force:
        print(f"[TTS] Exists, skipping: {out_wav.name}", flush=True)
        return out_wav

    speaker = line["speaker"]
    if speaker not in voices:
        raise KeyError(f"Speaker '{speaker}' not found in voices.json")
    base_cfg = dict(voices[speaker])
    overrides = line.get("voice_overrides") or {}
    cfg = {**base_cfg, **overrides}
    voice_id = cfg["voice_id"]
    tts_dir.mkdir(parents=True, exist_ok=True)

    # Multi-segment split+pause synthesis (e.g., crisp exclamation + natural silence + drawled follow-up)
    segments = line.get("segments")
    if segments:
        tmp_files: list[Path] = []
        ff_inputs: list[str] = []
        filters: list[str] = []
        concat_labels: list[str] = []
        idx = 0
        try:
            for seg_i, seg in enumerate(segments):
                seg_cfg = {**cfg, **(seg.get("voice_overrides") or {})}
                seg_model = seg_cfg.get("model_id", "eleven_multilingual_v2")
                seg_vs = build_voice_settings(seg_cfg, seg_model)
                tmp_mp3 = tts_dir / f"_tmp_{out_wav.stem}_{seg_i}.mp3"
                call_elevenlabs_tts(api_key, voice_id, seg["text"], seg_vs, tmp_mp3, model_id=seg_model)
                tmp_files.append(tmp_mp3)

                ff_inputs.extend(["-i", str(tmp_mp3)])
                chain = ["aresample=48000", "aformat=channel_layouts=stereo"]
                if seg.get("atempo"):
                    chain.append(f"atempo={float(seg['atempo']):.3f}")
                if seg_i == 0:
                    chain.append("silenceremove=stop_periods=-1:stop_duration=0.05:stop_threshold=-42dB")
                else:
                    chain.append("silenceremove=start_periods=1:start_threshold=-42dB")
                if seg.get("extra_af"):
                    chain.append(seg["extra_af"])
                filters.append(f"[{idx}:a]{','.join(chain)}[s{idx}]")
                concat_labels.append(f"[s{idx}]")
                idx += 1

                pause_sec = float(seg.get("pause_after_sec", 0.0))
                if pause_sec > 0:
                    ff_inputs.extend(["-f", "lavfi", "-t", f"{pause_sec:.3f}", "-i", "anullsrc=r=48000:cl=stereo"])
                    concat_labels.append(f"[{idx}:a]")
                    idx += 1

            fc = ";".join(filters) + (";" if filters else "") + f"{''.join(concat_labels)}concat=n={len(concat_labels)}:v=0:a=1[aout]"
            if line.get("extra_af"):
                fc = fc.replace("[aout]", "[ac]") + f";[ac]{line['extra_af']}[aout]"
            run_ffmpeg([*ff_inputs, "-filter_complex", fc, "-map", "[aout]", "-ar", "48000", "-ac", "2", str(out_wav)])
        finally:
            for p in tmp_files:
                p.unlink(missing_ok=True)
        print(f"[TTS] Saved (segmented): {out_wav.name}", flush=True)
        return out_wav

    model_id = cfg.get("model_id", "eleven_multilingual_v2")
    vs = build_voice_settings(cfg, model_id)
    tmp_mp3 = out_wav.with_suffix(".mp3")
    try:
        call_elevenlabs_tts(api_key, voice_id, line["text"], vs, tmp_mp3, model_id=model_id)
        cmd = ["-i", str(tmp_mp3)]
        if line.get("extra_af"):
            cmd.extend(["-af", line["extra_af"]])
        cmd.extend(["-ar", "48000", "-ac", "2", str(out_wav)])
        run_ffmpeg(cmd)
    finally:
        tmp_mp3.unlink(missing_ok=True)
    print(f"[TTS] Saved: {out_wav.name}", flush=True)
    return out_wav


def generate_synth_sfx(out_wav: Path, preset: str, duration_sec: float, lavfi: str | None = None, force: bool = False) -> Path:
    if out_wav.exists() and not force:
        print(f"[SYNTH] Exists, skipping: {out_wav.name}", flush=True)
        return out_wav
    out_wav.parent.mkdir(parents=True, exist_ok=True)

    if preset == "silence":
        run_ffmpeg(["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", f"{duration_sec:.3f}", str(out_wav)])
    elif preset == "tension_drone":
        fade_in = min(duration_sec * 0.8, max(1.0, duration_sec - 2.0))
        fade_out_st = max(0.0, duration_sec - 0.25)
        run_ffmpeg(
            [
                "-f", "lavfi", "-i", f"sine=frequency=48:sample_rate=48000:duration={duration_sec:.3f}",
                "-f", "lavfi", "-i", f"sine=frequency=49.5:sample_rate=48000:duration={duration_sec:.3f}",
                "-filter_complex",
                f"[0:a][1:a]amix=inputs=2:normalize=0,volume=0.35,"
                f"afade=t=in:st=0:d={fade_in:.2f}:curve=exp,afade=t=out:st={fade_out_st:.2f}:d=0.20",
                "-ac", "2", str(out_wav),
            ]
        )
    elif preset == "sub_boom":
        run_ffmpeg(
            [
                "-f", "lavfi", "-i",
                f"aevalsrc='0.9*sin(2*PI*(95*exp(-3.5*t)+28)*t)*exp(-4.2*t)':s=48000:d={duration_sec:.3f}",
                "-ac", "2", str(out_wav),
            ]
        )
    elif preset == "custom_lavfi" and lavfi:
        run_ffmpeg(["-f", "lavfi", "-i", lavfi, "-t", f"{duration_sec:.3f}", "-ar", "48000", "-ac", "2", str(out_wav)])
    else:
        raise ValueError(f"Unknown synth preset '{preset}'")

    print(f"[SYNTH] Saved: {out_wav.name}", flush=True)
    return out_wav


def generate_elevenlabs_sfx(
    api_key: str,
    out_wav: Path,
    prompt: str,
    duration_sec: float,
    prompt_influence: float,
    force: bool,
) -> Path:
    if out_wav.exists() and not force:
        print(f"[SFX] Exists, skipping: {out_wav.name}", flush=True)
        return out_wav
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "text": prompt,
        "duration_seconds": duration_sec,
        "prompt_influence": prompt_influence,
    }
    req = urllib.request.Request(
        "https://api.elevenlabs.io/v1/sound-generation",
        data=json.dumps(payload).encode("utf-8"),
        headers={"xi-api-key": api_key, "Content-Type": "application/json", "Accept": "audio/mpeg"},
        method="POST",
    )
    tmp_mp3 = out_wav.with_suffix(".mp3")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            tmp_mp3.write_bytes(resp.read())
        run_ffmpeg(["-i", str(tmp_mp3), "-ar", "48000", "-ac", "2", str(out_wav)])
    finally:
        tmp_mp3.unlink(missing_ok=True)
    print(f"[SFX] Saved: {out_wav.name}", flush=True)
    return out_wav


def init_shared_sfx(project_root: Path, force: bool) -> None:
    shared_dir = project_root / "audio" / "shared_sfx"
    generate_synth_sfx(shared_dir / "sfx_silence_vacuum.wav", "silence", 12.0, force=force)
    generate_synth_sfx(shared_dir / "sfx_tension_drone.wav", "tension_drone", 13.0, force=force)
    generate_synth_sfx(shared_dir / "sfx_sub_boom.wav", "sub_boom", 1.2, force=force)


def format_ass_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def seed_subtitles_ass(project_root: Path, ep_path: Path, ep_data: dict[str, Any], force: bool) -> Path:
    ass_path = ep_path / "subtitles.ass"
    if ass_path.exists() and not force:
        print(f"[SUB] Exists, skipping: {ass_path} (use --force to overwrite)")
        return ass_path

    proj = load_project(project_root)
    title = f"{proj.get('series_title', 'Series')} — Ep {ep_data.get('episode', '')} {ep_data.get('title', '')}".strip()
    tts_dir = ep_path / "audio" / "tts"

    lines = [
        "[Script Info]",
        f"Title: {title}",
        "ScriptType: v4.00+",
        "PlayResX: 1080",
        "PlayResY: 1920",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "; Safe Zones: MarginV=420 keeps subtitles above bottom 20% (384px); symmetric MarginL/R=110 keeps text clear of right UI buttons.",
        "Style: Default,Segoe UI,64,&H00FFFFFF,&H000000FF,&H00101010,&H80000000,-1,0,0,0,100,100,0.5,0,1,4,2,2,110,110,420,1",
        "Style: Flashback,Segoe UI,62,&H00DCE8EE,&H000000FF,&H00101010,&H80000000,-1,1,0,0,100,100,0.5,0,1,4,2,2,110,110,420,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    cursor = 0.0
    for shot in ep_data.get("shots", []):
        style = "Flashback" if (shot.get("video") or {}).get("effect_preset") == "flashback" else "Default"
        for tts in shot.get("tts", []):
            sub_text = tts.get("subtitle_text")
            if sub_text is None:
                if tts.get("segments"):
                    sub_text = " ".join(s.get("text", "") for s in tts["segments"])
                else:
                    sub_text = tts.get("text", "")
            if not sub_text or tts.get("hide_subtitle"):
                continue
            start_t = cursor + float(tts.get("offset_sec", 0.0))
            wav_name = tts["id"] if tts["id"].endswith(".wav") else f"{tts['id']}.wav"
            wav_path = tts_dir / wav_name
            if tts.get("trim_sec"):
                dur = float(tts["trim_sec"])
            elif wav_path.exists():
                dur, _, _ = ffprobe_info(wav_path)
            else:
                dur = max(1.2, len(sub_text) / 14.0)
            end_t = start_t + dur
            speaker = tts.get("speaker", "Speaker").capitalize()
            lines.append(
                f"Dialogue: 0,{format_ass_time(start_t)},{format_ass_time(end_t)},{style},{speaker},0,0,0,,{sub_text}"
            )
        cursor += float(shot.get("duration_sec", 0.0))

    ass_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[SUB] Seeded starter subtitles -> {ass_path}")
    return ass_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate episode TTS, SFX, shared procedural SFX, and starter subtitles.")
    parser.add_argument("--project", type=Path, default=Path("."), help="Series workspace root")
    parser.add_argument("--episode", type=str, default=None, help="Episode id (e.g., ep01)")
    parser.add_argument("--init-shared-sfx", action="store_true", help="Generate shared procedural SFX (silence, drone, sub-boom)")
    parser.add_argument("--seed-subtitles", action="store_true", help="Seed episodes/<ep>/subtitles.ass from episode.json TTS")
    parser.add_argument("--run", action="store_true", help="Execute ElevenLabs/FFmpeg generation (default dry-run)")
    parser.add_argument("--only-tts", action="store_true")
    parser.add_argument("--only-sfx", action="store_true")
    parser.add_argument("--only", type=str, default=None, help="Comma-separated TTS/SFX IDs")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    root = args.project.resolve()
    if args.init_shared_sfx:
        init_shared_sfx(root, args.force)
        if not args.episode:
            return

    if not args.episode:
        parser.error("--episode is required unless using --init-shared-sfx")

    ep_path, ep_data = load_episode(root, args.episode)
    tts_dir = ep_path / "audio" / "tts"
    sfx_dir = ep_path / "audio" / "sfx"
    only = {s.strip() for s in args.only.split(",") if s.strip()} if args.only else None

    tts_jobs: list[dict[str, Any]] = []
    seen_tts: set[str] = set()
    for shot in ep_data.get("shots", []):
        for line in shot.get("tts", []):
            lid = line["id"]
            if lid in seen_tts:
                continue
            seen_tts.add(lid)
            if only and lid not in only and Path(lid).stem not in only:
                continue
            tts_jobs.append(line)

    sfx_jobs: list[dict[str, Any]] = []
    for item in ep_data.get("sfx_library", []):
        sid = item["id"]
        if only and sid not in only and Path(sid).stem not in only:
            continue
        sfx_jobs.append(item)

    if not args.run:
        print(f"=== Audio Dry Run: {ep_path.name} ===")
        print(f"TTS lines ({len(tts_jobs)}):")
        for l in tts_jobs:
            txt = l.get("text") or " | ".join(s.get("text", "") for s in l.get("segments", []))
            print(f"  - {l['id']:<24} [{l['speaker']}] {txt}")
        print(f"SFX items ({len(sfx_jobs)}):")
        for s in sfx_jobs:
            print(f"  - {s['id']:<24} [{s.get('provider', 'elevenlabs')}, {s.get('duration_sec', 2.0)}s]")
        if args.seed_subtitles:
            seed_subtitles_ass(root, ep_path, ep_data, args.force)
        return

    voices_file = root / "voices.json"
    voices = (load_json(voices_file).get("voices") or {}) if voices_file.exists() else {}
    needs_eleven = (not args.only_sfx and bool(tts_jobs)) or (
        not args.only_tts and any(s.get("provider", "elevenlabs") == "elevenlabs" for s in sfx_jobs)
    )
    api_key = load_env_key(root, "ELEVENLABS_API_KEY") if needs_eleven else ""

    if not args.only_sfx:
        for line in tts_jobs:
            synthesize_tts_line(api_key, tts_dir, voices, line, args.force)

    if not args.only_tts:
        for item in sfx_jobs:
            fname = item["id"] if item["id"].endswith(".wav") else f"{item['id']}.wav"
            out_wav = sfx_dir / fname
            prov = item.get("provider", "elevenlabs")
            dur = float(item.get("duration_sec", 2.0))
            if prov == "ffmpeg-synth":
                generate_synth_sfx(out_wav, item.get("preset", "silence"), dur, item.get("lavfi"), args.force)
            else:
                generate_elevenlabs_sfx(
                    api_key,
                    out_wav,
                    item["prompt"],
                    dur,
                    float(item.get("prompt_influence", 0.45)),
                    args.force,
                )

    if args.seed_subtitles:
        seed_subtitles_ass(root, ep_path, ep_data, args.force)


if __name__ == "__main__":
    main()
