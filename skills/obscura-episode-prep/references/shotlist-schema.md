# Episode Manifest Schemas (`assets.json` & `episode.json`)

## 1. `episodes/epNN/assets.json`
Defines only **new** assets introduced in this episode (characters, locations, props). Reuse existing series assets directly via path references.

```json
{
  "episode": 1,
  "assets": [
    {
      "id": "char_hero",
      "wave": 1,
      "output": "assets/characters/char_hero_sheet.jpg",
      "aspect_ratio": "16:9",
      "refs": [],
      "prompt": "Photorealistic character turnaround sheet (front, 3/4, side profile)..."
    },
    {
      "id": "loc_kitchen_portal",
      "wave": 2,
      "output": "assets/locations/loc_kitchen_portal.jpg",
      "aspect_ratio": "9:16",
      "refs": [
        "assets/locations/loc_living.jpg",
        "assets/locations/loc_kitchen.jpg"
      ],
      "prompt": "Architectural interior photograph matching Image 1 and Image 2..."
    }
  ]
}
```

## 2. `episodes/epNN/episode.json`
Single source of truth consumed by `estimate_budget.py`, `generate_images.py`, `generate_audio.py`, `generate_clips.py`, `run_lipsync.py`, and `assemble.py`.

### Top-Level Fields
- `episode` (int): Episode number.
- `title` (string): Episode title in series language.
- `format` (object): `{aspect_ratio, resolution, fps, max_duration_sec}`.
- `wardrobe_lock` (object): Map of `character_id -> {outfit, footwear, hair_and_details}`.
- `locations_used` (string[]): Paths to canonical `floor_plan_*.md` files.
- `global_style` (object): `{lighting, camera_feel, safe_zones, style_presets: {name: prompt_suffix}}`.
- `endcard` (object): `{enabled, duration_sec, image, sub_boom_sfx, sub_boom_db}`.
- `audio_beds` (array): Background room tone / hum segments:
  ```json
  {
    "file": "audio/shared_sfx/sfx_room_tone.wav",
    "from_shot": "S01_01",
    "to_shot": "S01_05",
    "inclusive_end": false,
    "volume_db": -12.0,
    "fade_in": 0.25,
    "fade_out": 0.15,
    "loop_crossfade_sec": 0.6
  }
  ```
  `from_shot` / `to_shot` accept shot IDs, `"content_end"`, `"total_end"`, or numeric seconds. Beds longer than the source WAV automatically tile with smooth crossfades.
- `sfx_library` (array): Episode SFX to generate (`provider`: `"elevenlabs"` or `"ffmpeg-synth"`):
  ```json
  {
    "id": "S01_01_door",
    "provider": "elevenlabs",
    "duration_sec": 2.0,
    "prompt_influence": 0.45,
    "prompt": "Heavy modern door latch clicking shut softly in a quiet concrete hallway"
  }
  ```
- `shots` (array): Ordered timeline shots.

### Shot Object Schema
```json
{
  "id": "S01_03",
  "duration_sec": 3.3,
  "shot_type": "CU Dialogue",
  "camera_axis": "CAM_B",
  "characters": ["andriy"],
  "assets_required": ["char_andriy", "loc_living"],
  "keyframe_start": {
    "wave": 1,
    "refs": ["assets/characters/char_andriy_sheet.jpg", "assets/locations/loc_living.jpg"],
    "style_preset": "interior",
    "prompt": "..."
  },
  "keyframe_end": {
    "wave": 2,
    "animatic_split_sec": 1.4,
    "refs": ["keyframes/S01_03_start.jpg"],
    "style_preset": "interior",
    "prompt": "..."
  },
  "video": {
    "model": "google/veo-3.1-fast",
    "role": "hero",
    "gen_duration": 4,
    "resolution": "720p",
    "use_end_frame": true,
    "clip_in_sec": 0.0,
    "effect_preset": null,
    "retime_segments": null,
    "motion_prompt": "Single continuous shot, no cuts..."
  },
  "animatic": {
    "zoom_start": 1.00,
    "zoom_end": 1.04,
    "focus_y": 0.36
  },
  "tts": [
    {
      "id": "S01_03_andriy",
      "speaker": "andriy",
      "text": "Можеш іти.",
      "subtitle_text": "Можеш іти.",
      "offset_sec": 1.65,
      "gain_db": 2.5,
      "in_sec": 0.0,
      "trim_sec": null,
      "fade_in": 0.0,
      "fade_out": 0.0,
      "voice_overrides": {"stability": 0.82, "style": 0.06},
      "extra_af": null,
      "lipsync": {
        "enabled": true,
        "offset_ms": 1650,
        "bbox_shift": 0,
        "cheek_width": 78,
        "roi_frac": null,
        "audio_trim_sec": null
      }
    }
  ],
  "sfx": [
    {
      "file": "S01_03_sfx.wav",
      "offset_sec": 1.15,
      "gain_db": 2.0,
      "in_sec": 0.0,
      "trim_sec": 1.1,
      "fade_out": 0.15
    }
  ]
}
```

### Special Shorthands
- **Exact 1:1 asset copy as keyframe:** Set `"copy_from": "assets/props/prop_tag.jpg"` inside `keyframe_start` or `keyframe_end` (omits API call!).
- **Split+Pause TTS (`segments`):** Replace `text` with:
  ```json
  "segments": [
    {"text": "Ой.", "voice_overrides": {"speed": 0.92}, "pause_after_sec": 0.42},
    {"text": "Та лааадно...", "voice_overrides": {"speed": 0.76}, "atempo": 0.90}
  ]
  ```
- **Flashback grading & speed ramp:** Set `video.effect_preset: "flashback"` and optionally `video.retime_segments: [{"start": 0, "end": 0.85, "speed": 1.0}, {"start": 0.85, "end": 2.75, "speed": 1.845}, {"start": 2.75, "end": 3.98, "speed": 1.0}]`.
