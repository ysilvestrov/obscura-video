# Canonical Location Floor Plan — <Location Name>

Visual diagram: `assets/locations/floor_plan_<location_slug>.png`

## 1. Architecture & Dimensions (`<W> m x <D> m`)
- **North wall:** (windows / doors / light sources / key backdrop)
- **South wall:** (connecting portals, open doorway vs door leaf, left/right alignment)
- **East wall:**
- **West wall:**
- **Floor material:** (MUST stay continuous across connecting rooms unless explicitly separated by a threshold)
- **Lighting temperature & direction:** (e.g., `5600K–6000K` recessed LED ceiling vs `6500K` windowless clinical white)

## 2. Fixed Furniture, Surfaces & Hero Props (LOCKED)
- Furniture positions & orientations (which wall the sofa faces, where rugs end relative to floor material)
- Fixed seating/standing hierarchy (who is ALWAYS on viewer-left vs viewer-right)
- Resting spots for hero props (so props never duplicate or teleport between shots!)

## 3. Character Marks & Camera Axes
- **`CAM A`** (shots: `SXX_01`, `SXX_02`): camera position + looking direction -> explicitly state what is IN frame and what MUST NOT appear in frame (behind camera).
- **`CAM B`** (shots: `SXX_03`, `SXX_05`): reverse angle -> verify 180-degree rule and background continuity with `CAM A`.
- **`CAM C`** (shots: `SXX_07`): mirror/macro/special axis -> note Mirror-POV or SFW framing safeguards.
