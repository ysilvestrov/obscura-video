"""Automated validation and smoke tests for obscura-video plugins, skills, and scripts."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import common  # noqa: E402
import colab_enhance  # noqa: E402
import interpolate_fps  # noqa: E402


EXPECTED_SKILLS = [
    "obscura-project-init",
    "obscura-episode-prep",
    "obscura-static-build",
    "obscura-video-render",
    "obscura-review-fixes",
    "obscura-finalize",
]


def run_py(script_name: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / script_name), *args],
        check=True,
        capture_output=True,
        text=True,
    )


class TestManifestsAndSkills(unittest.TestCase):
    def test_plugin_manifests_valid_json(self) -> None:
        for rel in ("plugin.json", ".claude-plugin/plugin.json", ".claude-plugin/marketplace.json"):
            p = REPO_ROOT / rel
            self.assertTrue(p.exists(), f"Missing manifest: {rel}")
            data = json.loads(p.read_text(encoding="utf-8"))
            self.assertEqual(data["name"], "obscura-video")

    def test_all_six_skills_have_frontmatter_and_valid_links(self) -> None:
        for skill in EXPECTED_SKILLS:
            skill_md = REPO_ROOT / "skills" / skill / "SKILL.md"
            self.assertTrue(skill_md.exists(), f"Missing {skill_md}")
            text = skill_md.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("---\n"), f"{skill} missing YAML frontmatter")
            fm_end = text.find("\n---", 4)
            self.assertGreater(fm_end, 4, f"{skill} unclosed YAML frontmatter")
            fm = text[4:fm_end]
            self.assertIn(f"name: {skill}", fm)
            self.assertIn("description:", fm)
            for match in re.finditer(r"\]\((\./[^)]+)\)", text):
                ref_rel = match.group(1)
                ref_path = (skill_md.parent / ref_rel).resolve()
                self.assertTrue(ref_path.exists(), f"{skill} broken reference link: {ref_rel}")


class TestPipelineEndToEnd(unittest.TestCase):
    def test_hardware_probe_json(self) -> None:
        res = run_py("hardware_probe.py", "--json")
        data = json.loads(res.stdout)
        self.assertIn("gpu", data)
        self.assertIn("recommendations", data)
        self.assertIn("local_interpolation", data["recommendations"])
        self.assertIn("colab_quality_pass", data["recommendations"])
        self.assertIn("colab_cli", data["tools"])
        self.assertIn("colab_authenticated", data["tools"])
        self.assertIn(data["recommendations"]["recommended_tier"], ("budget", "best-value", "best-quality"))

    def test_full_offline_smoke_pipeline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "demo_series"

            # 1. Stage 1: init project, shared SFX, endcard
            run_py("init_project.py", "--dir", str(proj), "--title", "Тест Серіал", "--language", "uk", "--tier", "best-value")
            self.assertTrue((proj / "project.json").exists())
            self.assertTrue((proj / "voices.json").exists())
            self.assertTrue((proj / "series_bible" / "style_guide.md").exists())
            proj_cfg = common.load_json(proj / "project.json")
            self.assertTrue(proj_cfg["delivery"]["instagram_30fps"]["enabled"])
            self.assertEqual(proj_cfg["delivery"]["instagram_30fps"]["target_fps"], 30)
            self.assertEqual(proj_cfg["delivery"]["instagram_30fps"]["provider"], "auto")

            run_py("generate_audio.py", "--project", str(proj), "--init-shared-sfx")
            for wav in ("sfx_silence_vacuum.wav", "sfx_tension_drone.wav", "sfx_sub_boom.wav"):
                self.assertTrue((proj / "audio" / "shared_sfx" / wav).exists())

            run_py("make_endcard.py", "--project", str(proj))
            ec = proj / "assets" / "brand" / "endcard.png"
            self.assertTrue(ec.exists())
            with Image.open(ec) as im:
                self.assertEqual(im.size, (1080, 1920))

            # 2. Seed a dummy 9:16 cover base & two keyframes + episode.json
            cover_base = proj / "assets" / "covers" / "cover_base.jpg"
            Image.new("RGB", (1080, 1920), (30, 35, 42)).save(cover_base, quality=92)

            ep_dir = proj / "episodes" / "ep01"
            kf_dir = ep_dir / "keyframes"
            kf_dir.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (1080, 1920), (45, 55, 70)).save(kf_dir / "S01_01_start.jpg", quality=90)
            Image.new("RGB", (1080, 1920), (70, 50, 55)).save(kf_dir / "S01_02_start.jpg", quality=90)
            Image.new("RGB", (1080, 1920), (50, 75, 65)).save(kf_dir / "S01_02_end.jpg", quality=90)

            # Create a dummy TTS wav (1.0s silence) so subtitles & assembly can probe it
            tts_dir = ep_dir / "audio" / "tts"
            tts_dir.mkdir(parents=True, exist_ok=True)
            common.run_ffmpeg(
                ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=0.8", "-af", "volume=-18dB", "-ac", "2", str(tts_dir / "S01_02_hero.wav")]
            )

            ep_data = {
                "episode": 1,
                "title": "Пілот",
                "format": {"aspect_ratio": "9:16", "resolution": "1080x1920", "fps": 24, "max_duration_sec": 59.0},
                "endcard": {
                    "enabled": True,
                    "duration_sec": 1.0,
                    "image": "assets/brand/endcard.png",
                    "sub_boom_sfx": "audio/shared_sfx/sfx_sub_boom.wav",
                    "sub_boom_db": -4.0,
                },
                "audio_beds": [
                    {
                        "file": "audio/shared_sfx/sfx_tension_drone.wav",
                        "from_shot": "S01_01",
                        "to_shot": "content_end",
                        "volume_db": -16.0,
                    }
                ],
                "sfx_library": [
                    {"id": "S01_01_synth", "provider": "ffmpeg-synth", "preset": "sub_boom", "duration_sec": 1.0}
                ],
                "shots": [
                    {
                        "id": "S01_01",
                        "duration_sec": 1.2,
                        "characters": [],
                        "keyframe_start": {"wave": 1, "prompt": "Test frame 1"},
                        "video": {"model": "google/veo-3.1-lite", "gen_duration": 4, "motion_prompt": "Slow push-in"},
                        "animatic": {"zoom_start": 1.0, "zoom_end": 1.04, "focus_y": 0.4},
                        "tts": [],
                        "sfx": [{"file": "S01_01_synth.wav", "offset_sec": 0.1, "gain_db": -6.0}],
                    },
                    {
                        "id": "S01_02",
                        "duration_sec": 1.6,
                        "characters": ["hero"],
                        "keyframe_start": {"wave": 1, "prompt": "Test frame 2 start"},
                        "keyframe_end": {"wave": 2, "animatic_split_sec": 0.8, "prompt": "Test frame 2 end"},
                        "video": {"model": "google/veo-3.1-fast", "gen_duration": 4, "motion_prompt": "Speaks calmly"},
                        "animatic": {"zoom_start": 1.0, "zoom_end": 1.05, "focus_y": 0.38},
                        "tts": [
                            {
                                "id": "S01_02_hero",
                                "speaker": "protagonist",
                                "text": "Все нормально.",
                                "offset_sec": 0.3,
                                "gain_db": 0.0,
                                "lipsync": {"enabled": True, "offset_ms": 300, "cheek_width": 80},
                            }
                        ],
                        "sfx": [],
                    },
                ],
            }
            common.save_json(ep_dir / "episode.json", ep_data)

            # 3. Stage 2: Budget estimator & tier comparison
            res_est = run_py("estimate_budget.py", "--project", str(proj), "--episode", "ep01", "--json")
            est = json.loads(res_est.stdout)
            self.assertEqual(est["shots_count"], 2)
            self.assertAlmostEqual(est["breakdown"]["video_i2v"]["cost_usd"], 4 * 0.03 + 4 * 0.08, places=2)
            run_py("estimate_budget.py", "--project", str(proj), "--episode", "ep01", "--compare-tiers")

            # 4. Stage 3: Dry-run images + contact sheet, run synth SFX + seed subtitles, assemble animatic
            run_py("generate_images.py", "--project", str(proj), "--episode", "ep01", "--target", "keyframes", "--contact-sheet")
            self.assertTrue((kf_dir / "ep01_keyframes_sheet.jpg").exists())

            run_py("generate_audio.py", "--project", str(proj), "--episode", "ep01", "--only-sfx", "--run", "--seed-subtitles")
            self.assertTrue((ep_dir / "audio" / "sfx" / "S01_01_synth.wav").exists())
            self.assertTrue((ep_dir / "subtitles.ass").exists())

            run_py("assemble.py", "--project", str(proj), "--episode", "ep01", "--animatic")
            animatic = ep_dir / "build" / "vertical_series_ep01_animatic.mp4"
            self.assertTrue(animatic.exists())
            dur, w, h = common.ffprobe_info(animatic)
            self.assertEqual((w, h), (1080, 1920))
            self.assertGreater(dur, 3.5)
            self.assertLess(dur, 4.2)

            # 5. Stage 4: Dry-run clips & lip-sync + final assembly (with clip_in_sec, flashback & retime)
            res_clips = run_py("generate_clips.py", "--project", str(proj), "--episode", "ep01", "--dry-run")
            self.assertIn("Total episode I2V cost (2 shots): $0.44", res_clips.stdout)
            res_ls = run_py("run_lipsync.py", "--project", str(proj), "--episode", "ep01", "--dry-run")
            self.assertIn("S01_02", res_ls.stdout)

            clips_dir = ep_dir / "clips"
            clips_dir.mkdir(parents=True, exist_ok=True)
            common.run_ffmpeg(
                ["-f", "lavfi", "-i", "color=c=0x1e2838:s=720x1280:r=24:d=2.0", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clips_dir / "S01_01.mp4")]
            )
            common.run_ffmpeg(
                ["-f", "lavfi", "-i", "color=c=0x38282c:s=720x1280:r=24:d=2.5", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clips_dir / "S01_02.mp4")]
            )
            ep_data["shots"][0]["video"]["clip_in_sec"] = 0.2
            ep_data["shots"][1]["video"]["effect_preset"] = "flashback"
            ep_data["shots"][1]["video"]["retime_segments"] = [
                {"start": 0.0, "end": 0.6, "speed": 1.0},
                {"start": 0.6, "end": 1.6, "speed": 1.5},
                {"start": 1.6, "end": 2.2, "speed": 1.0},
            ]
            common.save_json(ep_dir / "episode.json", ep_data)

            # 5a. Final assembly with --no-ig30 -> only 24 fps YouTube/TikTok master
            run_py("assemble.py", "--project", str(proj), "--episode", "ep01", "--final", "--no-ig30")
            final_mp4 = ep_dir / "build" / "vertical_series_ep01_final.mp4"
            ig_mp4 = ep_dir / "build" / "vertical_series_ep01_final_ig30.mp4"
            self.assertTrue(final_mp4.exists())
            self.assertFalse(ig_mp4.exists())
            fdur, fw, fh = common.ffprobe_info(final_mp4)
            self.assertEqual((fw, fh), (1080, 1920))
            self.assertGreater(fdur, 3.5)
            self.assertAlmostEqual(common.ffprobe_fps(final_mp4), 24.0, places=1)

            # 5b. Final assembly with IG 30fps enabled (offline ffmpeg-mci backend) -> BOTH 24 fps and 30 fps files
            run_py(
                "assemble.py",
                "--project",
                str(proj),
                "--episode",
                "ep01",
                "--final",
                "--ig30",
                "--interp-provider",
                "ffmpeg-mci",
            )
            self.assertTrue(final_mp4.exists())
            self.assertTrue(ig_mp4.exists())
            ig_dur, ig_w, ig_h = common.ffprobe_info(ig_mp4)
            self.assertEqual((ig_w, ig_h), (1080, 1920))
            self.assertAlmostEqual(ig_dur, fdur, delta=0.15)
            self.assertAlmostEqual(common.ffprobe_fps(ig_mp4), 30.0, places=1)

            # 6. Stage 6: Cover generation
            run_py("make_cover.py", "--project", str(proj), "--episode", "ep01")
            cov = proj / "assets" / "covers" / "cover_ep01.jpg"
            self.assertTrue(cov.exists())
            with Image.open(cov) as im:
                self.assertEqual(im.size, (1080, 1920))


class TestInterpolationRouting(unittest.TestCase):
    def test_auto_picks_local_rife_when_gpu_and_binary_available(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            bin_path = proj / "tools" / "rife-ncnn-vulkan" / "rife-ncnn-vulkan.exe"
            bin_path.parent.mkdir(parents=True)
            bin_path.write_bytes(b"stub")
            gpu = {"vendor": "nvidia", "cuda_capable": True, "max_vram_gb": 8.0, "gpus": [{"name": "RTX 5070", "vram_gb": 8.0}]}
            provider, reason = interpolate_fps.resolve_interpolation_provider("auto", project_root=proj, gpu_info=gpu)
            self.assertEqual(provider, "rife-ncnn-local")
            self.assertIn("$0", reason)

    def test_auto_falls_back_to_fal_cloud_on_cpu_only_machine(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            (proj / ".env").write_text("FAL_KEY=test-fal-key\n", encoding="utf-8")
            gpu = {"vendor": "none", "cuda_capable": False, "max_vram_gb": 0.0, "gpus": []}
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("FAL_KEY", None)
                provider, reason = interpolate_fps.resolve_interpolation_provider("auto", project_root=proj, gpu_info=gpu)
            self.assertEqual(provider, "fal-cloud")
            self.assertIn("cloud fal.ai fallback", reason)

    def test_auto_raises_actionable_error_without_local_or_fal_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp)
            gpu = {"vendor": "none", "cuda_capable": False, "max_vram_gb": 0.0, "gpus": []}
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("FAL_KEY", None)
                with self.assertRaises(RuntimeError) as ctx:
                    interpolate_fps.resolve_interpolation_provider("auto", project_root=proj, gpu_info=gpu)
            self.assertIn("FAL_KEY", str(ctx.exception))
            self.assertIn("--no-ig30", str(ctx.exception))

    def test_fal_cloud_rest_flow_mocked(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            src = td / "raw_24.mp4"
            out = td / "out_30.mp4"
            cloud_sample = td / "cloud_120.mp4"
            common.run_ffmpeg(["-f", "lavfi", "-i", "color=c=0x223344:s=360x640:r=24:d=1.0", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src)])
            common.run_ffmpeg(["-f", "lavfi", "-i", "color=c=0x223344:s=360x640:r=60:d=1.0", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(cloud_sample)])
            cloud_bytes = cloud_sample.read_bytes()

            class _FakeResp:
                def __init__(self, body: bytes, status: int = 200) -> None:
                    self._body = body
                    self.status = status

                def read(self) -> bytes:
                    return self._body

                def __enter__(self) -> "_FakeResp":
                    return self

                def __exit__(self, *args: object) -> None:
                    return None

            submitted_payloads: list[dict[str, object]] = []

            def fake_urlopen(req: object, timeout: int = 60) -> _FakeResp:
                if isinstance(req, str):
                    return _FakeResp(cloud_bytes)
                url = req.full_url
                if "storage/upload/initiate" in url:
                    return _FakeResp(json.dumps({"upload_url": "https://upload.example/put", "file_url": "https://cdn.example/raw.mp4"}).encode())
                if url == "https://upload.example/put":
                    return _FakeResp(b"", status=200)
                if url.endswith("/fal-ai/rife/video"):
                    submitted_payloads.append(json.loads(req.data.decode("utf-8")))
                    return _FakeResp(json.dumps({
                        "request_id": "req_123",
                        "status_url": "https://queue.fal.run/fal-ai/rife/video/requests/req_123/status",
                        "response_url": "https://queue.fal.run/fal-ai/rife/video/requests/req_123",
                    }).encode())
                if url.endswith("/status"):
                    return _FakeResp(json.dumps({"status": "COMPLETED"}).encode())
                if url.endswith("/requests/req_123"):
                    return _FakeResp(json.dumps({"video": {"url": "https://cdn.example/interp.mp4"}}).encode())
                raise AssertionError(f"Unexpected URL: {url}")

            with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
                interpolate_fps._interpolate_file_fal_cloud(
                    src_mp4=src,
                    out_mp4=out,
                    target_fps=30,
                    fal_key="test-key",
                    poll_interval_sec=0.01,
                    tmp_parent=td,
                )

            self.assertTrue(out.exists())
            self.assertAlmostEqual(common.ffprobe_fps(out), 30.0, places=1)
            self.assertEqual(len(submitted_payloads), 1)
            self.assertTrue(submitted_payloads[0]["use_scene_detection"])
            self.assertEqual(submitted_payloads[0]["video_url"], "https://cdn.example/raw.mp4")

    def test_init_project_no_ig30_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "no_ig_series"
            run_py("init_project.py", "--dir", str(proj), "--title", "Single Output", "--no-ig30")
            cfg = common.load_json(proj / "project.json")
            self.assertFalse(cfg["delivery"]["instagram_30fps"]["enabled"])
            self.assertFalse(cfg["colab"]["enabled"])

    def test_init_project_colab_flag_and_safe_tail_trim(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "colab_series"
            run_py("init_project.py", "--dir", str(proj), "--title", "Colab Series", "--colab")
            cfg = common.load_json(proj / "project.json")
            self.assertTrue(cfg["colab"]["enabled"])
            self.assertTrue(cfg["colab"]["trim_to_used_window"])

            # Normal clip: 4.0s raw, clip_in=0.2, duration=2.0, pad=0.45 -> 2.65s
            shot_normal = {"id": "S01_01", "duration_sec": 2.0, "video": {"clip_in_sec": 0.2}}
            self.assertAlmostEqual(colab_enhance.compute_safe_tail_duration(shot_normal, 4.0, 0.45), 2.65, places=2)

            # Reversed clip must NEVER be tail-trimmed
            shot_rev = {"id": "S01_02", "duration_sec": 1.5, "video": {"reverse": True, "speed": 1.3}}
            self.assertAlmostEqual(colab_enhance.compute_safe_tail_duration(shot_rev, 4.0, 0.45), 4.0, places=2)

            # Retime segments extend needed window
            shot_retime = {
                "id": "S01_03",
                "duration_sec": 2.0,
                "video": {"retime_segments": [{"start": 0.0, "end": 3.4, "speed": 1.5}]},
            }
            self.assertAlmostEqual(colab_enhance.compute_safe_tail_duration(shot_retime, 4.0, 0.45), 4.0, places=2)

            # Offline pack / apply / restore smoke check
            ep_dir = proj / "episodes" / "ep01"
            clips_dir = ep_dir / "clips"
            clips_dir.mkdir(parents=True, exist_ok=True)
            common.save_json(
                ep_dir / "episode.json",
                {
                    "episode": 1,
                    "title": "Test",
                    "shots": [{"id": "S01_01", "duration_sec": 1.2, "video": {"clip_in_sec": 0.1}, "tts": []}],
                },
            )
            common.run_ffmpeg(
                ["-f", "lavfi", "-i", "color=c=0x1e2838:s=720x1280:r=24:d=2.0", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clips_dir / "S01_01.mp4")]
            )
            run_py("colab_enhance.py", "--project", str(proj), "--episode", "ep01", "--status")
            run_py("colab_enhance.py", "--project", str(proj), "--episode", "ep01", "--pack")
            packed = ep_dir / "build" / "_tmp" / "colab" / "ep01_colab_in.zip"
            self.assertTrue(packed.exists())

            # Simulate an enhanced 1080x1920 clip returned from Colab
            enh_dir = Path(tmp) / "enh"
            enh_dir.mkdir()
            common.run_ffmpeg(
                ["-f", "lavfi", "-i", "color=c=0x1e2838:s=1080x1920:r=24:d=1.75", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(enh_dir / "S01_01.mp4")]
            )
            run_py("colab_enhance.py", "--project", str(proj), "--episode", "ep01", "--apply", str(enh_dir))
            _, w, h = common.ffprobe_info(clips_dir / "S01_01.mp4")
            self.assertEqual((w, h), (1080, 1920))
            self.assertTrue((clips_dir / "_backup_720p" / "S01_01.mp4").exists())

            # Restore back to 720p
            run_py("colab_enhance.py", "--project", str(proj), "--episode", "ep01", "--restore")
            _, rw, rh = common.ffprobe_info(clips_dir / "S01_01.mp4")
            self.assertEqual((rw, rh), (720, 1280))


if __name__ == "__main__":
    unittest.main()
