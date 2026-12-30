# Vertical 9:16 Retention, Framing & AI Continuity Craft

Battle-tested rules distilled from live vertical AI mini-series production.

## 1. Vertical Shorts/Reels/TikTok Retention Engineering
- **Hard 60-second ceiling:** Keep total video length (content + endcard) at **54–59s** so YouTube Shorts stays strictly under the 60s threshold with zero dead padding.
- **0:00–0:02.5 Cold Physical Hook:** Open immediately on a kinetic physical action or striking visual mystery (e.g., heels slipping off onto a cold floor, a cane raised mid-swing, a steel collar snapping shut). Never open with a fade-in from black or slow room tour.
- **Verbal anchors every 8–15s:** Even in atmospheric dramas, place concise 1–6 word in-character dialogue lines every 8–15s so viewers immediately grasp relationships and plot mechanics on mobile without rewinding.
- **Zero dead gaps > 2.5s:** If a silent visual beat exceeds 2.5s, split it into a shot/reverse-shot or insert cut (`a`/`b`) with distinct audio texture (footsteps, glass clink, room tone drop).
- **Audio vacuum & sub-boom punctuation:** Dropping room tone cleanly to total silence on a key reveal—and hitting a subtle sub-bass boom (`sfx_sub_boom.wav`) right on the cut to the endcard—dramatically increases completion and replay rates.

## 2. 9:16 Mobile Safe Zones
- **Active visual zone:** Keep faces, eyes, hero props, and key gestures strictly inside the **upper and center 60%** of the `1080x1920` frame.
- **Avoid bottom 20% (`y > 1536`):** Covered by YouTube Shorts / Reels / TikTok channel handle, captions, and progress bar.
- **Avoid right 15% edge (`x > 918`):** Covered by Like / Comment / Share / Remix buttons.
- **Burned-in ASS subtitles:** Set `MarginV=420` (safely above the 384px bottom danger zone) and symmetric `MarginL=110, MarginR=110`.

## 3. Solving Classic AI Video Continuity Traps
1. **Mirror Desynchronization -> Mirror-POV Rule:**
   Never compose an over-the-shoulder mirror shot showing both the back of a character's head in the foreground AND their face in the mirror—I2V models routinely desync head turns and lip movement between the two. Instead, place the camera in the mirror plane (**Mirror-POV**: single face looking straight at the lens, optionally framing a blurred edge of the vanity/faucet at the border).
2. **Garbled Cyrillic / On-Screen Text -> 2K Keyframe Lock:**
   Video models mangle Cyrillic and small handwritten words during motion. Split the beat into two shots:
   - Shot A animates only a simple geometric stroke (e.g., drawing a straight vertical line).
   - Shot B uses a **verified 2K keyframe** (`prop_text.jpg` via `copy_from`) as `keyframe_end` (or `keyframe_start`) where the finished text is already crisp, while only a hand/pencil lifts away or underlines.
3. **Safety Filter & Uncanny Violence -> Hitchcock Impact Cuts + SFW Framing:**
   Never ask an I2V model to depict direct physical impact or skin exposure. Cut on the peak of the swing (exiting frame edge) directly to the recoil reaction with crisp Foley SFX (`snap`/`slap` on the exact frame of the cut). Keep wardrobe naturally SFW (e.g., knee-length dress showing calves/ankles without lifting fabric).
4. **Duplicate / Teleporting Props -> Single-Source Negative Rules:**
   When a character picks up a prop that was leaning in the background of an earlier shot, explicitly specify in the keyframe prompt that the background corner is now EMPTY so the model doesn't duplicate the prop in both the character's hand and the corner!
5. **Clip Duration Discipline (4s / 6s Only):**
   Prefer 4s and 6s Veo 3.1 clips (`google/veo-3.1-fast` / `veo-3.1-lite`) over 8–14s clips. Longer clips drift in identity, hallucinate internal cuts, or morph hands. Split multi-step actions into `a`/`b`/`c` beats.
6. **Consistent Facial Lighting for Lip-Sync:**
   Avoid sudden extreme chiaroscuro shadows across a speaking character's mouth. Even, soft lighting across the jaw yields dramatically cleaner MuseTalk 1.5 FP32 results.
