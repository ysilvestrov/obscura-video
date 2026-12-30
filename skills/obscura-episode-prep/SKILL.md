---
name: obscura-episode-prep
description: >-
  Use this skill when preparing a specific episode of a vertical mini-series:
  rewriting or tightening the script for audience retention (<60s), designing
  location floor plans and camera geometry, locking character wardrobe and
  footwear for the episode, planning new assets and keyframes, writing
  episode.json and assets.json, and estimating the episode budget.
---

# Stage 2: Episode Preparation (`obscura-episode-prep`)

Transform raw story beats into a continuity-locked, retention-engineered, budget-verified production package (`brief.md`, `assets.json`, `episode.json`) before spending money on generation.

Read [retention-and-framing.md](./references/retention-and-framing.md) and [shotlist-schema.md](./references/shotlist-schema.md) before drafting the shotlist.

## Workflow

### 1. Audit Continuity from Series Bible & Previous Episode
Before touching the script, read:
- `project.json` and `series_bible/style_guide.md`
- `series_bible/episode_plan.md` and relevant character sheets (`series_bible/characters/*.md`)
- Existing `series_bible/locations/floor_plan_*.md`
- Previous episode's `episode.json` (if `ep > 1`) to carry forward exact physical continuity: which cheek was struck, what was dropped/broken, barefoot vs shoes, prop placement, and lessons learned.

### 2. Retention Script Doctor Pass
Refine the episode script with the author (in `project.json -> language`) enforcing vertical retention rules:
- **Runtime target:** Strictly under `format.max_duration_sec` (default `59.0s` INCLUDING the `1.6s` endcard -> `<= 57.4s` content).
- **0:00–0:02.5 Cold Hook:** Start mid-action or on a sharp physical/visual question — zero slow establishing fades.
- **Verbal/emotional anchors every 8–15s:** Ensure concise in-character dialogue lines clarify relationships, stakes, and mechanics naturally.
- **Zero dead air > 2.5s:** Every beat advances plot, tension, or subtext; compress 80–90s drafts cleanly to ~52–57s.
- **Micro-cliffhanger:** End on an unforgettable image or realization cutting sharply into the endcard.

### 3. Location Floor Plans & Spatial Geometry Lock
For every new room/zone introduced in this episode:
1. Create `series_bible/locations/floor_plan_<zone>.md` (using `<plugin_root>/templates/floor_plan.template.md`).
2. Explicitly verify continuity with adjacent rooms already established in existing asset photos (e.g., if dark herringbone parquet extends through an open doorway in an existing location plate, keep it continuous — do not invent floor tiles!).
3. Define named camera axes (`CAM A`, `CAM B`, `CAM C`) stating **what is in frame AND what is behind the camera (MUST NOT appear)**.
4. Optionally plan a top-down visual floor plan diagram (`assets/locations/floor_plan_<zone>.png`) if the room has multi-character blocking.

### 4. Episode Wardrobe, Footwear & Prop Continuity Lock
Create an explicit **Wardrobe & Footwear Lock** table in `episodes/epNN/brief.md` AND in `episode.json -> wardrobe_lock`:
- For EVERY character appearing in the episode, specify exact top/dress/pants, **exact footwear** (e.g., "classic black high heels — NEVER sneakers", or "barefoot from S02_01 onward, carrying strapless black heels by back collars"), hair/neck visibility, injuries (exact left/right side), and held props.
- Audit every shot for AI hazards (see [retention-and-framing.md](./references/retention-and-framing.md)):
  - **Mirror shots:** Use Mirror-POV (single face looking into lens/mirror plane, no back-of-head foreground) to prevent AI mirror desynchronization.
  - **On-screen text / Cyrillic:** Split motion so text is NOT animated by I2V; lock the final state to a verified 2K keyframe.
  - **Violent / sensitive beats:** Use Hitchcock impact cuts (windup -> off-frame exit -> recoil reaction) and SFW framing to guarantee zero safety-filter blocks.
  - **Complex multi-action beats:** Split into clean 4s/6s sub-shots (`S03_02a`, `S03_02b`, `S03_02c`) rather than cramming into one 8s+ clip.

### 5. Design Assets, Keyframes, Audio & Shotlist Manifests
Write three files inside `episodes/epNN/`:
1. `episodes/epNN/assets.json` — only NEW characters, locations, or hero props not yet in `assets/`. Split into **Wave 1** (independent) and **Wave 2** (referencing Wave 1 outputs).
2. `episodes/epNN/episode.json` — full shotlist following [shotlist-schema.md](./references/shotlist-schema.md):
   - Assign `google/veo-3.1-fast` (or tier hero model) to characters/action and `google/veo-3.1-lite` (or tier insert model) to macro/object inserts.
   - Use `copy_from` on `keyframe_start` / `keyframe_end` whenever an exact 1:1 prop/location asset already matches the shot (saves image gen cost and guarantees 100% continuity!).
   - Assign Wave 1 to independent keyframes and Wave 2 to `keyframe_end` or continuity-dependent frames referencing Wave 1 keyframes.
   - Define `audio_beds`, `sfx_library`, per-shot `tts` (with `lipsync` config), and per-shot `sfx`.
3. `episodes/epNN/brief.md` — concise author-facing summary (using `<plugin_root>/templates/episode_brief.template.md`).

### 6. Run Budget Estimator & Present for Approval
Run the budget estimator and include the output in `brief.md` and your message to the author:

```bash
python <plugin_root>/scripts/estimate_budget.py --project <project_dir> --episode epNN
```

If the author wants to compare tiers before committing, also run `--compare-tiers`.

## Exit Checklist (Require Author Approval Before Stage 3)
- [ ] Total duration (shots + endcard) is strictly `< format.max_duration_sec`.
- [ ] Location floor plans and camera axes are documented with zero spatial contradictions.
- [ ] Wardrobe & footwear lock covers every character in the episode.
- [ ] `assets.json`, `episode.json`, and `brief.md` are saved and validated by `estimate_budget.py`.
- [ ] Author reviewed and approved the script, asset/keyframe plan, and estimated budget.
