# Audio Production, Foley SFX & Safe-Zone Subtitles

## 1. ElevenLabs TTS Best Practices
- **Voice Continuity (`voices.json`):** Lock each recurring character's `voice_id`, `stability`, `similarity_boost`, and `style` in `voices.json` so episodes sound like one cohesive show.
- **Model Selection:**
  - `eleven_multilingual_v2`: Best default for crisp, stable dialogue across Ukrainian, English, and European languages.
  - `eleven_v3`: Best for non-speech expressive reactions with tags like `[gasps]`, `[nervous]`, `[whispers]`. Remember `eleven_v3` only accepts `stability` in `{0.0, 0.5, 1.0}` (`generate_audio.py` snaps this automatically).
- **Split+Pause Delivery Trick (`segments`):**
  When a character needs a dramatic hesitation (e.g., `"Ой."` + `0.42s` pause + drawled `"Та лааадно..."`), ElevenLabs often rushes a single string. Use `segments` in `episode.json` so `generate_audio.py` generates each phrase with tailored `speed`/`stability`, trims silence cleanly, and concatenates an exact `pause_after_sec`.
- **Acoustic Environment Matching (`extra_af`):**
  For flashbacks or large institutional corridors, add subtle reverb via `extra_af`, e.g., `"aecho=0.8:0.5:26:0.16"`, so the voice acoustically detaches from the main room.

## 2. Foley SFX & Acoustic Beds
- **Continuous Room Tone (`audio_beds`):** Never leave dead digital silence between shots unless intentionally creating a dramatic "audio vacuum" reveal. Place low-level room tone (`-11 dB` to `-18 dB`) per location zone (living room, silent kitchen, sterile bathroom fluorescent hum).
- **Flashback Acoustic Break:** Cut the main room tone bed cleanly at the flashback shot boundary so the shift hits instantly in the ears.
- **Single-Gesture SFX Prompting:** When prompting ElevenLabs `/v1/sound-generation` for continuous sounds (like drawing a single pencil line), explicitly add negative cues (`"one single continuous uninterrupted stroke, zero rhythm, zero repetition, zero tapping"`) so it doesn't loop rhythmically.
- **Procedural FFmpeg SFX (`ffmpeg-synth`):** Zero-cost, mathematically clean punctuation:
  - `sfx_silence_vacuum.wav`: pure silence bed
  - `sfx_tension_drone.wav`: beating 48Hz + 49.5Hz sub-bass with exponential fade-in
  - `sfx_sub_boom.wav`: 95Hz -> 28Hz decaying pitch drop right on the endcard cut

## 3. Mixing & Loudness Mastering
- `assemble.py` applies `highpass=f=85` to all TTS tracks to eliminate sub-bass rumble and runs **2-pass linear EBU R128 `loudnorm`** (`I=-16.0 LUFS`, `TP=-1.5 dBTP`, `LRA=11.0`) — optimal for mobile playback on YouTube Shorts, Instagram Reels, and TikTok.

## 4. Burned-In ASS Subtitles (9:16 Safe Zones)
- Resolution header: `PlayResX: 1080`, `PlayResY: 1920`.
- `MarginV=420` keeps bottom-centered subtitles safely above the bottom 20% (`384px`) mobile caption/handle overlay.
- `MarginL=110`, `MarginR=110` keeps lines clear of the right-hand Like/Share button column.
- Keep each dialogue line concise (1–2 short lines max) and sync exact start/end to `shot_start + tts.offset_sec`.
