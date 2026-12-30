# Review Triage Playbook (Symptom -> Cheapest Fix)

| Review Symptom | Root Cause | Cheapest Fix Layer | Exact Action |
| :--- | :--- | :--- | :--- |
| Action starts too late or glitches at the very end of a clip | Normal I2V windup/tail drift | **Layer 1 ($0)** | Adjust `video.clip_in_sec` and `duration_sec` in `episode.json` -> `assemble.py` |
| Door slam / beat happens 0.5s too late for SFX | Clip pacing slightly sluggish | **Layer 1 ($0)** | Add `video.retime_segments` speed ramp (e.g., `1.85x` during door swing) -> `assemble.py` |
| Dialogue sounds slightly early/late vs mouth | `offset_ms` mismatch after `clip_in_sec` change | **Layer 1–2 ($0)** | Recalculate `offset_ms = (clip_in_sec + tts.offset_sec) * 1000` -> `run_lipsync.py --shot ID` |
| Blurry mouth or wrong face lip-synced in 2-person shot | Full-frame detection hit wrong/small face | **Layer 2 ($0)** | Set `lipsync.roi_frac: [x, y, w, h]` + tighten `cheek_width` (62–78) -> `run_lipsync.py --shot ID` |
| Mouth keeps moving after character turns away / door shuts | Full audio synced past turn | **Layer 2 ($0)** | Set `lipsync.audio_trim_sec` to cutoff time -> `run_lipsync.py --shot ID` |
| Line sounds rushed or unnatural cadence | Single-string TTS phrasing | **Layer 3 (~$0.01)** | Convert `tts` line to `segments` with explicit `pause_after_sec` and per-segment `speed` -> `generate_audio.py --only ID --force --run` |
| SFX repeats rhythmically instead of one continuous sound | Missing negative cues in SFX prompt | **Layer 3 (~$0.02)** | Add `"one single continuous uninterrupted ..., zero rhythm, zero repetition"` -> `generate_audio.py --only ID --force --run` |
| Duplicate prop / wrong background object / wrong hand windup | Keyframe continuity error | **Layer 4 (~$0.04) + Layer 5** | `generate_images.py --edit --ref <existing_kf> --prompt "Edit Image 1 pixel-faithfully..."` -> inspect -> `generate_clips.py --run --shot ID --force` |
| Character overshoots motion (e.g., arm hits instead of freezing) | Unbounded I2V end state | **Layer 4 + Layer 5** | Create `keyframe_end` locked to exact freeze pose (`--edit` from start) -> `generate_clips.py --run --shot ID --force` |
| Subtitles overlap bottom UI or lag behind speech | ASS timing/margin drift | **Layer 1 ($0)** | Edit `episodes/epNN/subtitles.ass` (`MarginV=420`, exact timestamps) -> `assemble.py` |
