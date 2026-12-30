"""Generate or surgically edit assets and keyframes via Gemini API or OpenRouter (Stage 3 / Stage 5).

Features:
- Wave-based dependency execution (exact copies -> wave 1 -> wave 2 -> ...)
- Direct Google Gemini API (2K imageSize) and OpenRouter image models with automatic fallback
- Automatic FFmpeg Lanczos crop/scale normalization (1080x1920 for 9:16, 2000x1125 for 16:9)
- Automatic backup on --force overwrite
- Contact sheet generator (--contact-sheet) for quick visual QA before animatic/I2V

Usage:
  python scripts/generate_images.py --project . --episode ep01 --target assets --run
  python scripts/generate_images.py --project . --episode ep01 --target keyframes --run --contact-sheet
  python scripts/generate_images.py --project . --episode ep01 --target keyframes --only S01_03_start --force --run
  python scripts/generate_images.py --project . --edit --out episodes/ep01/keyframes/S01_03_start.jpg \
      --ref episodes/ep01/keyframes/S01_03_start.jpg --prompt "Remove duplicate prop on far left..."
"""
from __future__ import annotations

import argparse
import base64
import json
import math
import shutil
import subprocess
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from common import (
    find_system_font,
    load_env_key,
    load_episode,
    load_json,
    load_project,
    resolve_ref_path,
)

DEFAULT_GEMINI_MODELS = [
    "gemini-3-pro-image",
    "gemini-3-pro-image-preview",
    "gemini-3.1-flash-image",
]

DEFAULT_OPENROUTER_MODELS = [
    "google/gemini-3-pro-image",
    "google/gemini-3.1-flash-image",
    "google/gemini-2.5-flash-image",
]


def img_to_b64_mime(path: Path) -> tuple[str, str]:
    ext = path.suffix.lower().lstrip(".")
    mime = "image/png" if ext == "png" else "image/jpeg"
    return base64.b64encode(path.read_bytes()).decode("ascii"), mime


def call_gemini_direct(api_key: str, model: str, refs: list[Path], prompt: str, aspect_ratio: str) -> bytes:
    parts: list[dict[str, Any]] = []
    for ref in refs:
        b64, mime = img_to_b64_mime(ref)
        parts.append({"inlineData": {"mimeType": mime, "data": b64}})
    parts.append({"text": prompt})

    payload = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {
            "responseModalities": ["IMAGE", "TEXT"],
            "imageConfig": {
                "aspectRatio": aspect_ratio,
                "imageSize": "2K",
            },
        },
    }
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=150) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {e.code} from Gemini API ({model}): {body[:500]}") from e

    for cand in data.get("candidates", []):
        for part in cand.get("content", {}).get("parts", []):
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                return base64.b64decode(inline["data"])
    raise RuntimeError(f"No image returned by Gemini ({model}): {json.dumps(data)[:500]}")


def extract_openrouter_bytes(resp: dict[str, Any]) -> bytes:
    msg = resp["choices"][0]["message"]
    for item in msg.get("images") or []:
        url = (item.get("image_url") or {}).get("url") or item.get("url") or ""
        if url.startswith("data:"):
            _, b64 = url.split(",", 1)
            return base64.b64decode(b64)
    content = msg.get("content")
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict) and part.get("type") == "image_url":
                url = (part.get("image_url") or {}).get("url", "")
                if url.startswith("data:"):
                    _, b64 = url.split(",", 1)
                    return base64.b64decode(b64)
    raise RuntimeError(f"No image returned by OpenRouter: {json.dumps(resp)[:500]}")


def call_openrouter(api_key: str, model: str, refs: list[Path], prompt: str, aspect_ratio: str) -> bytes:
    content: list[dict[str, Any]] = []
    for ref in refs:
        b64, mime = img_to_b64_mime(ref)
        content.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
    content.append({"type": "text", "text": prompt})

    payload = {
        "model": model,
        "modalities": ["image", "text"],
        "image_config": {"aspect_ratio": aspect_ratio},
        "messages": [{"role": "user", "content": content}],
    }
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=150) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return extract_openrouter_bytes(data)


def normalize_image(raw_bytes: bytes, out_path: Path, aspect_ratio: str) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_raw = out_path.with_suffix(".tmp_img")
    tmp_raw.write_bytes(raw_bytes)
    try:
        if aspect_ratio == "16:9":
            vf = "scale=2000:1125:force_original_aspect_ratio=increase:flags=lanczos,crop=2000:1125"
        elif aspect_ratio == "1:1":
            vf = "scale=1536:1536:force_original_aspect_ratio=increase:flags=lanczos,crop=1536:1536"
        else:
            vf = "scale=1080:1920:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:1920"
        subprocess.run(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(tmp_raw), "-vf", vf, "-q:v", "2", str(out_path)],
            check=True,
        )
    finally:
        tmp_raw.unlink(missing_ok=True)


def backup_if_exists(path: Path) -> None:
    if path.exists():
        bak_dir = path.parent / "_backup"
        bak_dir.mkdir(parents=True, exist_ok=True)
        idx = 1
        while (bak_dir / f"{path.stem}_v{idx}{path.suffix}").exists():
            idx += 1
        shutil.copy2(path, bak_dir / f"{path.stem}_v{idx}{path.suffix}")


def generate_single_image(
    project_root: Path,
    out_path: Path,
    refs: list[Path],
    prompt: str,
    aspect_ratio: str,
    provider: str,
    models: list[str],
    force: bool,
) -> Path:
    if out_path.exists() and not force:
        print(f"[{out_path.name}] Exists, skipping (use --force to overwrite)", flush=True)
        return out_path

    missing = [str(r) for r in refs if not r.exists()]
    if missing:
        raise FileNotFoundError(f"[{out_path.name}] Missing reference files: {missing}")

    if out_path.exists() and force:
        backup_if_exists(out_path)

    if provider == "gemini":
        api_key = load_env_key(project_root, "GEMINI_API_KEY")
        caller = call_gemini_direct
    elif provider == "openrouter":
        api_key = load_env_key(project_root, "OPENROUTER_API_KEY")
        caller = call_openrouter
    else:
        raise ValueError(f"Unsupported image provider '{provider}'. Supported: gemini, openrouter")

    img_bytes = None
    last_err: Exception | None = None
    for model in models:
        print(f"[{out_path.name}] Generating via {provider}:{model} ({aspect_ratio}, refs={len(refs)})...", flush=True)
        try:
            img_bytes = caller(api_key, model, refs, prompt, aspect_ratio)
            print(f"[{out_path.name}] OK ({len(img_bytes)} bytes)", flush=True)
            break
        except Exception as e:
            print(f"[{out_path.name}] Failed ({model}): {e}", flush=True)
            last_err = e

    if img_bytes is None:
        raise RuntimeError(f"[{out_path.name}] All models failed: {last_err}")

    normalize_image(img_bytes, out_path, aspect_ratio)
    print(f"[{out_path.name}] Saved -> {out_path}", flush=True)
    return out_path


def build_contact_sheet(image_paths: list[Path], out_path: Path, cols: int = 5) -> Path | None:
    existing = [p for p in image_paths if p.exists()]
    if not existing:
        return None
    from PIL import Image, ImageDraw, ImageFont

    tw, th = 270, 480
    pad = 16
    label_h = 34
    rows = math.ceil(len(existing) / cols)
    sheet = Image.new("RGB", (cols * (tw + pad) + pad, rows * (th + label_h + pad) + pad), (20, 22, 26))
    draw = ImageDraw.Draw(sheet)

    font_path = find_system_font(["segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"])
    font = ImageFont.truetype(str(font_path), 18) if font_path else ImageFont.load_default()

    for i, p in enumerate(existing):
        r, c = divmod(i, cols)
        x = pad + c * (tw + pad)
        y = pad + r * (th + label_h + pad)
        with Image.open(p) as im:
            thumb = im.convert("RGB").resize((tw, th), Image.Resampling.LANCZOS)
        sheet.paste(thumb, (x, y))
        draw.text((x + 6, y + th + 6), p.stem, fill=(235, 238, 242), font=font)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, quality=90)
    print(f"Saved contact sheet ({len(existing)} frames) -> {out_path}")
    return out_path


def collect_asset_jobs(project_root: Path, ep_path: Path) -> list[dict[str, Any]]:
    assets_file = ep_path / "assets.json"
    if not assets_file.exists():
        return []
    data = load_json(assets_file)
    jobs = []
    for item in data.get("assets", []):
        out = resolve_ref_path(project_root, ep_path, item["output"])
        jobs.append(
            {
                "id": item["id"],
                "wave": int(item.get("wave", 1)),
                "out": out,
                "copy_from": resolve_ref_path(project_root, ep_path, item["copy_from"]) if item.get("copy_from") else None,
                "refs": [resolve_ref_path(project_root, ep_path, r) for r in item.get("refs", [])],
                "prompt": item.get("prompt", ""),
                "aspect_ratio": item.get("aspect_ratio", "9:16"),
            }
        )
    return jobs


def collect_keyframe_jobs(project_root: Path, ep_path: Path, ep_data: dict[str, Any]) -> list[dict[str, Any]]:
    kf_dir = ep_path / "keyframes"
    style_presets = (ep_data.get("global_style") or {}).get("style_presets") or {}
    default_ar = (ep_data.get("format") or {}).get("aspect_ratio", "9:16")
    jobs = []
    for shot in ep_data.get("shots", []):
        sid = shot["id"]
        for suffix, key in (("start", "keyframe_start"), ("end", "keyframe_end")):
            spec = shot.get(key)
            if not spec:
                continue
            if isinstance(spec, str):
                spec = {"prompt": spec}
            fname = spec.get("file") or f"{sid}_{suffix}.jpg"
            out = kf_dir / fname
            prompt = spec.get("prompt", "")
            preset_name = spec.get("style_preset")
            if preset_name and preset_name in style_presets:
                prompt = f"{prompt.rstrip()} {style_presets[preset_name]}".strip()
            jobs.append(
                {
                    "id": f"{sid}_{suffix}",
                    "wave": int(spec.get("wave", 2 if suffix == "end" else 1)),
                    "out": out,
                    "copy_from": resolve_ref_path(project_root, ep_path, spec["copy_from"]) if spec.get("copy_from") else None,
                    "refs": [resolve_ref_path(project_root, ep_path, r) for r in spec.get("refs", [])],
                    "prompt": prompt,
                    "aspect_ratio": spec.get("aspect_ratio", default_ar),
                }
            )
    return jobs


def run_jobs(
    project_root: Path,
    jobs: list[dict[str, Any]],
    provider: str,
    models: list[str],
    wave_filter: int | None,
    only_ids: set[str] | None,
    workers: int,
    force: bool,
    dry_run: bool,
) -> None:
    selected = [
        j for j in jobs
        if (wave_filter is None or j["wave"] == wave_filter)
        and (only_ids is None or j["id"] in only_ids or j["out"].stem in only_ids)
    ]

    print(f"{'ID':<24} {'Wave':<6} {'Mode':<8} {'AR':<6} {'Refs':<5} {'Exists':<7} {'Output'}")
    print("-" * 88)
    for j in selected:
        mode = "copy" if j["copy_from"] else "gen"
        print(
            f"{j['id']:<24} {j['wave']:<6} {mode:<8} {j['aspect_ratio']:<6} "
            f"{len(j['refs']):<5} {str(j['out'].exists()):<7} {j['out'].name}"
        )
    if dry_run:
        print(f"\nDry run complete ({len(selected)} items). Pass --run to execute.")
        return

    # Step 1: exact copies first
    for j in selected:
        if j["copy_from"]:
            if j["out"].exists() and not force:
                print(f"[{j['id']}] Copy exists, skipping")
                continue
            if not j["copy_from"].exists():
                raise FileNotFoundError(f"[{j['id']}] Missing copy_from source: {j['copy_from']}")
            j["out"].parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(j["copy_from"], j["out"])
            print(f"[{j['id']}] Copied {j['copy_from'].name} -> {j['out']}")

    # Step 2: wave-by-wave parallel generation
    gen_jobs = [j for j in selected if not j["copy_from"]]
    waves = sorted({j["wave"] for j in gen_jobs})
    for w in waves:
        batch = [j for j in gen_jobs if j["wave"] == w]
        print(f"\n--- Running Wave {w} ({len(batch)} images) ---", flush=True)
        errors = []
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {
                ex.submit(
                    generate_single_image,
                    project_root,
                    j["out"],
                    j["refs"],
                    j["prompt"],
                    j["aspect_ratio"],
                    provider,
                    models,
                    force,
                ): j["id"]
                for j in batch
            }
            for fut in as_completed(futs):
                jid = futs[fut]
                try:
                    fut.result()
                except Exception as e:
                    print(f"[ERROR] {jid}: {e}", flush=True)
                    errors.append((jid, e))
        if errors:
            raise RuntimeError(f"Wave {w} failed on {len(errors)} item(s): {[i for i, _ in errors]}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate assets/keyframes or surgically edit an image.")
    parser.add_argument("--project", type=Path, default=Path("."), help="Series workspace root")
    parser.add_argument("--episode", type=str, help="Episode id (e.g., ep01)")
    parser.add_argument("--target", choices=["assets", "keyframes", "all"], default="keyframes")
    parser.add_argument("--wave", type=int, default=None, help="Only run specific wave number")
    parser.add_argument("--only", type=str, default=None, help="Comma-separated item IDs")
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--force", action="store_true", help="Overwrite existing images (auto-backs up)")
    parser.add_argument("--run", action="store_true", help="Execute API calls (default is dry-run)")
    parser.add_argument("--contact-sheet", action="store_true", help="Generate keyframes contact sheet JPG")
    parser.add_argument("--provider", choices=["gemini", "openrouter"], default=None)
    parser.add_argument("--model", type=str, default=None)

    # Surgical edit mode (Stage 5)
    parser.add_argument("--edit", action="store_true", help="Surgical single-image edit mode")
    parser.add_argument("--out", type=Path, default=None, help="Output path for --edit")
    parser.add_argument("--ref", action="append", default=[], help="Reference image(s) for --edit")
    parser.add_argument("--prompt", type=str, default=None, help="Prompt for --edit")
    parser.add_argument("--aspect-ratio", type=str, default="9:16", help="Aspect ratio for --edit")
    args = parser.parse_args()

    root = args.project.resolve()
    proj = load_project(root)
    pipeline = proj.get("pipeline") or {}
    provider = args.provider or pipeline.get("image_provider", "gemini")
    if args.model:
        models = [args.model]
    elif provider == "gemini":
        primary = pipeline.get("image_model")
        fallbacks = pipeline.get("image_fallback_models") or DEFAULT_GEMINI_MODELS
        models = ([primary] if primary else []) + [m for m in fallbacks if m != primary]
    else:
        primary = pipeline.get("image_model")
        models = ([primary] if primary and "/" in primary else []) + DEFAULT_OPENROUTER_MODELS

    if args.edit:
        if not args.out or not args.prompt:
            parser.error("--edit requires --out and --prompt")
        refs = [resolve_ref_path(root, None, r) for r in args.ref]
        generate_single_image(root, args.out.resolve(), refs, args.prompt, args.aspect_ratio, provider, models, force=True)
        return

    if not args.episode:
        parser.error("--episode is required unless using --edit")

    ep_path, ep_data = load_episode(root, args.episode)
    only_ids = {s.strip() for s in args.only.split(",") if s.strip()} if args.only else None
    dry_run = not args.run

    if args.target in ("assets", "all"):
        a_jobs = collect_asset_jobs(root, ep_path)
        if a_jobs:
            print(f"\n=== Episode {args.episode}: Assets ===")
            run_jobs(root, a_jobs, provider, models, args.wave, only_ids, args.workers, args.force, dry_run)

    if args.target in ("keyframes", "all"):
        k_jobs = collect_keyframe_jobs(root, ep_path, ep_data)
        print(f"\n=== Episode {args.episode}: Keyframes ===")
        run_jobs(root, k_jobs, provider, models, args.wave, only_ids, args.workers, args.force, dry_run)
        if args.contact_sheet:
            build_contact_sheet([j["out"] for j in k_jobs], ep_path / "keyframes" / f"{ep_path.name}_keyframes_sheet.jpg")


if __name__ == "__main__":
    main()
