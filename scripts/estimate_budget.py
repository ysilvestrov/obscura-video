"""Estimate production budget for an episode from episode.json and assets.json (Stage 2 / Stage 4).

Usage:
  python scripts/estimate_budget.py --project . --episode ep01
  python scripts/estimate_budget.py --project . --episode ep01 --compare-tiers
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from common import SETUP_TIERS, load_episode, load_json, load_project, merge_pricing


def estimate_episode(
    project_root: Path,
    ep_id: str,
    override_tier: str | None = None,
    reroll_buffer: float = 0.20,
) -> dict[str, Any]:
    proj = load_project(project_root)
    ep_path, ep = load_episode(project_root, ep_id)
    pricing = merge_pricing(proj)
    pipeline = dict(proj.get("pipeline") or {})

    if override_tier:
        t = SETUP_TIERS[override_tier]
        pipeline.update(t)

    img_model = pipeline.get("image_model", "gemini-3-pro-image")
    img_rate = float(pricing["image_per_gen"].get(img_model, 0.04))

    # 1. New assets (assets.json)
    assets_path = ep_path / "assets.json"
    asset_gens = 0
    if assets_path.exists():
        adata = load_json(assets_path)
        for item in adata.get("assets", []):
            if not item.get("copy_from"):
                asset_gens += 1

    # 2. Keyframes
    kf_gens = 0
    shots = ep.get("shots", [])
    for s in shots:
        ks = s.get("keyframe_start")
        if isinstance(ks, dict) and not ks.get("copy_from"):
            kf_gens += 1
        ke = s.get("keyframe_end")
        if isinstance(ke, dict) and not ke.get("copy_from"):
            kf_gens += 1

    # 3. TTS lines
    tts_chars = 0
    tts_lines = 0
    lipsync_sec = 0.0
    for s in shots:
        for line in s.get("tts", []):
            tts_lines += 1
            if line.get("segments"):
                for seg in line["segments"]:
                    tts_chars += len(str(seg.get("text", "")))
            else:
                tts_chars += len(str(line.get("text", "")))
            ls = line.get("lipsync") or {}
            if ls.get("enabled"):
                est_speech = float(ls.get("audio_trim_sec") or min(float(s.get("duration_sec", 2.0)), max(1.0, len(str(line.get("text", ""))) / 14.0)))
                lipsync_sec += est_speech

    tts_provider = pipeline.get("tts_provider", "elevenlabs")
    tts_rate = float(pricing["tts_per_1k_chars"].get(tts_provider, 0.22))
    tts_cost = (tts_chars / 1000.0) * tts_rate

    # 4. SFX clips
    sfx_cloud_count = 0
    for item in ep.get("sfx_library", []):
        if item.get("provider", pipeline.get("sfx_provider", "elevenlabs")) != "ffmpeg-synth":
            sfx_cloud_count += 1
    sfx_rate = float(pricing["sfx_per_clip"].get(pipeline.get("sfx_provider", "elevenlabs"), 0.02))
    sfx_cost = sfx_cloud_count * sfx_rate

    # 5. I2V Video clips
    video_cost = 0.0
    video_sec_total = 0
    shot_rows = []
    for s in shots:
        v = s.get("video") or {}
        model = v.get("model") or pipeline.get("video_hero_model", "google/veo-3.1-fast")
        if override_tier:
            # Map inserts vs hero when comparing tiers
            is_insert = (v.get("role") == "insert") or ("lite" in str(v.get("model", ""))) or (not s.get("characters"))
            model = pipeline["video_insert_model"] if is_insert else pipeline["video_hero_model"]
        gen_dur = int(v.get("gen_duration", 4))
        rate = float(pricing["video_per_sec"].get(model, 0.08))
        scost = gen_dur * rate
        video_cost += scost
        video_sec_total += gen_dur
        shot_rows.append({"id": s["id"], "model": model, "gen_duration": gen_dur, "cost": round(scost, 4)})

    # 6. Lip-sync
    ls_provider = pipeline.get("lipsync_provider", "musetalk-local")
    ls_rate = float(pricing["lipsync_per_sec"].get(ls_provider, 0.0))
    ls_cost = lipsync_sec * ls_rate

    # 7. Optional 30fps Instagram Reels interpolation
    ig_cfg = {
        **(((proj.get("delivery") or {}).get("instagram_30fps")) or {}),
        **(((ep.get("delivery") or {}).get("instagram_30fps")) or {}),
    }
    ig_enabled = bool(ig_cfg.get("enabled", False))
    ig_provider = str(ig_cfg.get("provider", "auto")) if ig_enabled else "none"
    if not ig_enabled:
        interp_cost = 0.0
    elif ig_provider == "auto":
        # Estimate $0 if local RIFE configured or capable NVIDIA/Apple GPU; cloud rate otherwise
        hw = proj.get("hardware") or {}
        local_likely = bool(hw.get("rife_bin") or hw.get("rife_dir") or float(hw.get("vram_gb") or 0.0) >= 4.0)
        interp_cost = 0.0 if local_likely else float(pricing["interpolation_per_episode"].get("fal-cloud", 0.05))
    else:
        interp_cost = float(pricing["interpolation_per_episode"].get(ig_provider, 0.0))

    img_cost = (asset_gens + kf_gens) * img_rate
    subtotal = img_cost + tts_cost + sfx_cost + video_cost + ls_cost + interp_cost
    with_buffer = subtotal * (1.0 + reroll_buffer)
    content_dur = sum(float(s.get("duration_sec", 0.0)) for s in shots)
    endcard_dur = float((ep.get("endcard") or {}).get("duration_sec", 0.0)) if (ep.get("endcard") or {}).get("enabled", True) else 0.0

    return {
        "episode": ep.get("episode", ep_id),
        "title": ep.get("title", ""),
        "tier": override_tier or pipeline.get("tier", "custom"),
        "shots_count": len(shots),
        "content_duration_sec": round(content_dur, 2),
        "total_with_endcard_sec": round(content_dur + endcard_dur, 2),
        "breakdown": {
            "assets": {"count": asset_gens, "model": img_model, "cost_usd": round(asset_gens * img_rate, 2)},
            "keyframes": {"count": kf_gens, "model": img_model, "cost_usd": round(kf_gens * img_rate, 2)},
            "tts": {"lines": tts_lines, "chars": tts_chars, "provider": tts_provider, "cost_usd": round(tts_cost, 2)},
            "sfx": {"cloud_clips": sfx_cloud_count, "cost_usd": round(sfx_cost, 2)},
            "video_i2v": {"gen_seconds": video_sec_total, "cost_usd": round(video_cost, 2), "shots": shot_rows},
            "lipsync": {"provider": ls_provider, "est_seconds": round(lipsync_sec, 1), "cost_usd": round(ls_cost, 2)},
            "interpolation": {
                "enabled": ig_enabled,
                "provider": ig_provider,
                "target_fps": int(ig_cfg.get("target_fps", 30)) if ig_enabled else None,
                "cost_usd": round(interp_cost, 2),
            },
        },
        "subtotal_usd": round(subtotal, 2),
        "reroll_buffer_pct": int(reroll_buffer * 100),
        "recommended_budget_usd": round(with_buffer, 2),
    }


def print_estimate(est: dict[str, Any]) -> None:
    b = est["breakdown"]
    print(f"\n=== Budget Estimate: Episode {est['episode']} '{est['title']}' [{est['tier']}] ===")
    print(f"Runtime: {est['content_duration_sec']:.2f}s content | {est['total_with_endcard_sec']:.2f}s with endcard ({est['shots_count']} shots)")
    print("-" * 64)
    print(f"  Assets ({b['assets']['count']} imgs @ {b['assets']['model']}):          ${b['assets']['cost_usd']:6.2f}")
    print(f"  Keyframes ({b['keyframes']['count']} imgs @ {b['keyframes']['model']}):       ${b['keyframes']['cost_usd']:6.2f}")
    print(f"  TTS ({b['tts']['lines']} lines, {b['tts']['chars']} chars, {b['tts']['provider']}):     ${b['tts']['cost_usd']:6.2f}")
    print(f"  SFX ({b['sfx']['cloud_clips']} cloud clips):                         ${b['sfx']['cost_usd']:6.2f}")
    print(f"  Video I2V ({b['video_i2v']['gen_seconds']} gen-sec):                        ${b['video_i2v']['cost_usd']:6.2f}")
    print(f"  Lip-Sync ({b['lipsync']['est_seconds']}s via {b['lipsync']['provider']}):         ${b['lipsync']['cost_usd']:6.2f}")
    if b["interpolation"]["enabled"]:
        print(
            f"  IG {b['interpolation']['target_fps']}fps Interp ({b['interpolation']['provider']}):             "
            f"${b['interpolation']['cost_usd']:6.2f}"
        )
    print("-" * 64)
    print(f"  Base subtotal:                                     ${est['subtotal_usd']:6.2f}")
    print(f"  Recommended budget (+{est['reroll_buffer_pct']}% re-roll buffer):          ${est['recommended_budget_usd']:6.2f}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Estimate episode generation budget.")
    parser.add_argument("--project", type=Path, default=Path("."), help="Path to series workspace root")
    parser.add_argument("--episode", type=str, required=True, help="Episode id (e.g., ep01 or 1)")
    parser.add_argument("--compare-tiers", action="store_true", help="Compare budget / best-value / best-quality")
    parser.add_argument("--buffer", type=float, default=0.20, help="Re-roll buffer fraction (default 0.20)")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    root = args.project.resolve()
    if args.compare_tiers:
        results = [estimate_episode(root, args.episode, tier, args.buffer) for tier in SETUP_TIERS]
        if args.json:
            print(json.dumps(results, ensure_ascii=False, indent=2))
            return
        print(f"\n=== Tier Comparison: Episode {args.episode} ===")
        print(f"{'Tier':<14} {'Images':>8} {'Audio':>8} {'I2V':>8} {'LipSync':>8} {'Base':>8} {'+Buf':>8}")
        print("-" * 68)
        for r in results:
            b = r["breakdown"]
            imgs = b["assets"]["cost_usd"] + b["keyframes"]["cost_usd"]
            aud = b["tts"]["cost_usd"] + b["sfx"]["cost_usd"]
            print(
                f"{r['tier']:<14} ${imgs:7.2f} ${aud:7.2f} ${b['video_i2v']['cost_usd']:7.2f} "
                f"${b['lipsync']['cost_usd']:7.2f} ${r['subtotal_usd']:7.2f} ${r['recommended_budget_usd']:7.2f}"
            )
        return

    est = estimate_episode(root, args.episode, None, args.buffer)
    if args.json:
        print(json.dumps(est, ensure_ascii=False, indent=2))
    else:
        print_estimate(est)


if __name__ == "__main__":
    main()
