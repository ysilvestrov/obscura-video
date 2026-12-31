# Canonical Series Project Structure

Every project initialized by `scripts/init_project.py` follows this exact layout so all stage scripts work without per-episode Python boilerplate:

```text
<project_root>/
├── project.json                        # Global series config, format, hardware, tier, brand, mastering
├── voices.json                         # Character speaker_id -> ElevenLabs voice_id & settings
├── .env                                # Secret API keys (git-ignored)
├── .env.example                        # Template of required keys
├── .gitignore
├── series_bible/
│   ├── story_source.md                 # Literary source, logline, adaptation notes
│   ├── episode_plan.md                 # Season outline (beats, cliffhangers, runtime targets)
│   ├── style_guide.md                  # Color temp, lens/grain DNA, safe zones, acoustic motifs
│   ├── characters/
│   │   └── <char_id>.md                # Physical invariants, base wardrobe, voice notes
│   └── locations/
│       └── floor_plan_<loc_id>.md      # Canonical floor plan + named camera axes (CAM A/B/C)
├── assets/
│   ├── characters/                     # 16:9 turnaround sheets (char_<id>_sheet.jpg)
│   ├── locations/                      # 9:16 canonical location plates & floor plan diagrams
│   ├── props/                          # 9:16 hero prop macro references (prop_<id>.jpg)
│   ├── brand/                          # endcard.png, optional logo.png
│   └── covers/                         # cover_base.jpg + generated cover_epNN.jpg
├── audio/
│   └── shared_sfx/                     # Reusable room tone, silence vacuum, tension drone, sub-boom
└── episodes/
    └── ep01/
        ├── brief.md                    # Stage 2 human-readable brief (hook, wardrobe lock, budget)
        ├── assets.json                 # New assets introduced in ep01 (Wave 1 / Wave 2)
        ├── episode.json                # Unified shotlist, keyframes, I2V prompts, TTS, SFX, lipsync, beds
        ├── subtitles.ass               # Burned-in 9:16 safe-zone subtitles
        ├── release_pack.md             # Stage 6 YouTube/Reels/TikTok titles, teaser, description, tags
        ├── keyframes/                  # Generated S01_XX_start.jpg, S01_XX_end.jpg, contact sheet
        ├── audio/
        │   ├── tts/                    # Generated 48kHz stereo dialogue WAVs
        │   └── sfx/                    # Generated 48kHz stereo Foley WAVs
        ├── clips/                      # Generated I2V MP4s (+ *_raw.mp4 backups before lip-sync)
        └── build/                      # <slug>_ep01_animatic.mp4, <slug>_ep01_final.mp4 (24fps), <slug>_ep01_final_ig30.mp4 (30fps Reels), _tmp/
```
