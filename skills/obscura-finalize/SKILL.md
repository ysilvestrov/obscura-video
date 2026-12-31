---
name: obscura-finalize
description: >-
  Use this skill to execute Stage 6 of vertical mini-series production once the
  final episode video is approved: generate the consistent 9:16 episode cover,
  verify endcard and deliverables, and write the complete YouTube Shorts / Reels
  / TikTok release pack (titles, teaser copy, video description, pinned comment,
  and hashtags).
---

# Stage 6: Release Finalization (`obscura-finalize`)

Package an approved episode into a ready-to-publish release kit (cover image + teaser + YouTube/Shorts description + pinned comment + tags) written in `project.json -> language`.

Read [release-pack-template.md](./references/release-pack-template.md) for platform copy rules.

## Workflow

### 1. Verify Final Video Deliverables & Endcard
Confirm the final deliverable(s) exist and check specs (`1080x1920`, `< max_duration_sec`, audio present, expected FPS — `24 fps` for YouTube Shorts / TikTok master and `30 fps` for `_ig30.mp4` if `delivery.instagram_30fps.enabled` is `true`):

```bash
ffprobe -v error -show_entries format=duration:stream=codec_type,width,height,avg_frame_rate -of json <final_mp4>
```

If `assets/brand/endcard.png` needs to be created or refreshed, run:
```bash
python <plugin_root>/scripts/make_endcard.py --project <project_dir>
```

### 2. Generate Consistent Series Episode Cover
Check whether `project.json -> brand.cover_base_image` exists (e.g., `assets/covers/cover_base.jpg`).
- If the author wants a brand-new episode-specific cover image first, generate or pick the best 9:16 hero frame and save it as the base image.
- Render the series-consistent cover with typography and drop shadow:

```bash
python <plugin_root>/scripts/make_cover.py --project <project_dir> --episode epNN
```

Inspect the generated `assets/covers/cover_epNN.jpg` using `read_file` to verify:
- Series title and `СЕРІЯ N · <TITLE>` / `EPISODE N · <TITLE>` are crisp, centered, readable, and do not cover the protagonist's face/eyes.

### 3. Write Release Pack (`episodes/epNN/release_pack.md`)
Draft `episodes/epNN/release_pack.md` in `project.json -> language` based on `<plugin_root>/templates/release_pack.template.md`, including:
1. **YouTube Shorts Titles (2–3 A/B options, <= 70 chars):** Curiosity/hook-first, no spoilers, consistent series numbering (e.g., `Усе нормально. Серія 3 — Дзеркало | Міні-серіал`).
2. **Teaser Copy (Telegram / Instagram Stories / YouTube Community):** 2–4 atmospheric lines pulling the reader straight into the episode's central question + CTA link placeholder.
3. **YouTube Video Description:**
   - 1–2 punchy opening lines (visible before "Show more")
   - Brief episode premise without giving away the twist
   - Links block (`Previous episode`, `Next episode / Full playlist`, `Literary source / Obscura`)
   - 3–5 focused hashtags (`#shorts`, series tag, genre tag)
4. **Pinned Comment:** One sharp open-ended question or Easter-egg detail from the episode to spark comments and replays (huge Shorts algorithm signal!).
5. **Search Keywords / Tags:** Comma-separated natural phrases in the series language.

### 4. Final Delivery Summary
Present clickable links to:
- Final video (YouTube Shorts / TikTok, 24 fps): `episodes/epNN/build/<slug>_epNN_final.mp4`
- Final video (Instagram Reels, 30 fps interpolated — if enabled): `episodes/epNN/build/<slug>_epNN_final_ig30.mp4`
- Episode cover (`assets/covers/cover_epNN.jpg`)
- Release pack (`episodes/epNN/release_pack.md`)

And highlight the top recommended title + teaser so the author can publish immediately.
