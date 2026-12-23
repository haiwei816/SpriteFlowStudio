from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TEST_DATA_DIR = Path(tempfile.mkdtemp(prefix="spriteflow_test_"))
os.environ["SPRITEFLOW_DATA_DIR"] = str(TEST_DATA_DIR)

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from app.exporters import generate_godot_skeleton2d_tscn  # noqa: E402
from app.main import app  # noqa: E402


def _make_character_png_bytes(width: int = 700, height: int = 700) -> bytes:
    """Create a synthetic RGBA character image with transparent border."""
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    arr = np.array(img)
    # Body (red) + head (blue) inside [100:640, 200:500] => size 300x540 (longest > 512)
    arr[220:640, 220:480] = [210, 45, 50, 255]
    arr[100:220, 260:440] = [50, 90, 220, 255]
    out = Image.fromarray(arr, mode="RGBA")
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


def _make_green_screen_video(path: Path, num_frames: int = 12, size: int = 256) -> None:
    """Create a synthetic 12-frame green-screen (#00FF00) MP4 with an animated character."""
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(path), fourcc, 12.0, (size, size))
    assert writer.isOpened(), "cv2.VideoWriter failed to open mp4v output"
    try:
        for i in range(num_frames):
            # Pure green background in BGR: (0, 255, 0)
            frame = np.zeros((size, size, 3), dtype=np.uint8)
            frame[:, :] = (0, 255, 0)
            offset_y = int(12 * np.sin(i * np.pi / 6.0))
            # Draw character body (BGR red) and head (BGR blue)
            cv2.rectangle(frame, (88, 96 - offset_y), (168, 210 - offset_y), (40, 40, 220), -1)
            cv2.circle(frame, (128, 72 - offset_y), 24, (220, 90, 40), -1)
            writer.write(frame)
    finally:
        writer.release()


class SpriteFlowPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(TEST_DATA_DIR, ignore_errors=True)

    def test_full_pipeline_and_api_contracts(self) -> None:
        # 1. Bootstrap & settings
        boot = self.client.get("/api/bootstrap")
        self.assertEqual(boot.status_code, 200)
        boot_json = boot.json()
        self.assertIn("providers", boot_json)
        self.assertIn("backdrop_presets", boot_json)
        self.assertIn("art_style_presets", boot_json)
        self.assertIn("camera_view_presets", boot_json)

        save_set = self.client.post(
            "/api/settings",
            json={
                "godot_res_dir": "res://game/sprites",
                "gemini_api_key": "",
                "gemini_image_model": "gemini-3-pro-image-preview",
            },
        )
        self.assertEqual(save_set.status_code, 200)
        self.assertEqual(save_set.json()["settings"]["godot_res_dir"], "res://game/sprites")
        self.assertEqual(save_set.json()["settings"]["gemini_image_model"], "gemini-3-pro-image-preview")

        # 2. Project create / get / delete
        tmp_proj = self.client.post("/api/projects", json={"name": "TempHero"}).json()["project"]
        self.assertEqual(self.client.get(f"/api/projects/{tmp_proj['id']}").status_code, 200)
        self.assertEqual(self.client.delete(f"/api/projects/{tmp_proj['id']}").status_code, 200)
        self.assertEqual(self.client.get(f"/api/projects/{tmp_proj['id']}").status_code, 404)

        proj = self.client.post("/api/projects", json={"name": "Knight_01"}).json()["project"]
        pid = proj["id"]

        # 3. Preprocess character reference & prompt generation
        char_png = _make_character_png_bytes()
        prep_resp = self.client.post(
            f"/api/projects/{pid}/preprocess",
            files={"image": ("hero.png", char_png, "image/png")},
            data={
                "canvas_size": "1024",
                "max_char_size": "512",
                "top_ratio": "0.667",
                "backdrop_key": "green",
                "auto_remove_bg": "true",
                "matting_mode": "ai_only",
            },
        )
        self.assertEqual(prep_resp.status_code, 200, prep_resp.text)
        prep_data = prep_resp.json()
        meta = prep_data["meta"]
        self.assertEqual(meta["canvas_size"], 1024)
        self.assertLessEqual(max(meta["char_placed_size"]), 512)
        # Verify 2/3 top headroom placement
        remaining_y = 1024 - meta["char_placed_size"][1]
        self.assertAlmostEqual(meta["placement_xy"][1], int(round(remaining_y * 0.667)), delta=2)

        prep_file = self.client.get(f"/api/projects/{pid}/files/preprocessed_reference.png")
        self.assertEqual(prep_file.status_code, 200)
        prep_img = Image.open(io.BytesIO(prep_file.content))
        self.assertEqual(prep_img.size, (1024, 1024))
        self.assertEqual(prep_img.getpixel((5, 5))[:3], (0, 255, 0))

        prompt_resp = self.client.post(
            "/api/prompts",
            json={"action_type": "idle", "custom_desc": "", "backdrop_key": "green", "loop_mode": "auto"},
        )
        self.assertEqual(prompt_resp.status_code, 200)
        self.assertTrue(prompt_resp.json()["is_loop"])
        self.assertIn("green", prompt_resp.json()["flow_prompt"].lower())

        # 4. Upload green-screen video & extract frames (chroma mode + consecutive_fps)
        vid_path = TEST_DATA_DIR / "synthetic_idle.mp4"
        _make_green_screen_video(vid_path, num_frames=12, size=256)
        with vid_path.open("rb") as vf:
            up_resp = self.client.post(
                f"/api/projects/{pid}/actions/idle/upload-video",
                files={"video": ("idle.mp4", vf, "video/mp4")},
                data={
                    "target_fps": "12",
                    "max_frames": "12",
                    "mode": "chroma",
                    "key_color": "auto",
                    "despill_strength": "0.85",
                    "sampling_mode": "consecutive_fps",
                    "fps": "10",
                    "loop": "true",
                },
            )
        self.assertEqual(up_resp.status_code, 200, up_resp.text)
        action = up_resp.json()["action"]
        self.assertEqual(len(action["frames"]), 12)
        self.assertEqual(action["matting_mode_used"], "chroma")

        src0_bytes = self.client.get(f"/api/projects/{pid}/files/actions/idle/frames/source_000.png").content
        mask0_bytes = self.client.get(f"/api/projects/{pid}/files/actions/idle/frames/mask_000.png").content
        f0_resp = self.client.get(f"/api/projects/{pid}/files/actions/idle/frames/frame_000.png")
        self.assertEqual(f0_resp.status_code, 200)
        src0_img = Image.open(io.BytesIO(src0_bytes))
        mask0_img = Image.open(io.BytesIO(mask0_bytes))
        f0_img = Image.open(io.BytesIO(f0_resp.content)).convert("RGBA")
        # ROI auto-crop must keep source, mask, and frame aligned with identical dimensions
        self.assertEqual(src0_img.size, f0_img.size)
        self.assertEqual(mask0_img.size, f0_img.size)
        self.assertLess(f0_img.size[0], 256)

        f0 = np.array(f0_img)
        fh, fw = f0.shape[:2]
        self.assertEqual(int(f0[4, 4, 3]), 0)  # corner transparent
        self.assertGreater(int(f0[fh // 2, fw // 2, 3]), 240)  # character body opaque

        # 5. Rematte with hybrid mode (mocked ROI AI alpha) + uniform_span & fallback behavior
        def fake_ai_alpha(bgr: np.ndarray, model_name: str = "isnet-anime") -> np.ndarray:
            h, w = bgr.shape[:2]
            # Cover entire ROI including green corners to verify crisp chroma still keys out green corners
            return np.full((h, w), 255, dtype=np.uint8)

        with patch("app.matting.compute_ai_alpha", side_effect=fake_ai_alpha):
            hyb_resp = self.client.post(
                f"/api/projects/{pid}/actions/idle/rematte",
                json={
                    "target_fps": 12,
                    "max_frames": 6,
                    "mode": "hybrid",
                    "key_color": "green",
                    "sampling_mode": "uniform_span",
                },
            )
        self.assertEqual(hyb_resp.status_code, 200, hyb_resp.text)
        self.assertEqual(hyb_resp.json()["action"]["matting_mode_used"], "hybrid")
        self.assertEqual(len(hyb_resp.json()["action"]["frames"]), 6)

        f0_hyb = np.array(
            Image.open(
                io.BytesIO(self.client.get(f"/api/projects/{pid}/files/actions/idle/frames/frame_000.png").content)
            ).convert("RGBA")
        )
        hh, hw = f0_hyb.shape[:2]
        # Crisp hybrid must remove green corners even when AI mask returns 255 across the ROI
        self.assertEqual(int(f0_hyb[5, 5, 3]), 0)
        self.assertGreater(int(f0_hyb[hh // 2, hw // 2, 3]), 240)

        with patch("app.matting.compute_ai_alpha", side_effect=RuntimeError("offline")):
            fb_resp = self.client.post(
                f"/api/projects/{pid}/actions/idle/rematte",
                json={
                    "target_fps": 12,
                    "max_frames": 6,
                    "mode": "hybrid",
                    "key_color": "green",
                    "sampling_mode": "uniform_span",
                },
            )
        self.assertEqual(fb_resp.status_code, 200)
        self.assertEqual(fb_resp.json()["action"]["matting_mode_used"], "chroma_fallback")

        # 6. Manual mask edit preserves source RGB & updates alpha
        src0_bytes = self.client.get(f"/api/projects/{pid}/files/actions/idle/frames/source_000.png").content
        src0_rgb = np.array(Image.open(io.BytesIO(src0_bytes)).convert("RGB"))
        sh, sw = src0_rgb.shape[:2]
        custom_mask = np.full((sh, sw), 255, dtype=np.uint8)
        custom_mask[:, : sw // 2] = 0  # Erase left half
        mbuf = io.BytesIO()
        Image.fromarray(custom_mask, mode="L").save(mbuf, format="PNG")
        mask_resp = self.client.post(
            f"/api/projects/{pid}/actions/idle/frames/0/mask",
            files={"mask": ("mask.png", mbuf.getvalue(), "image/png")},
        )
        self.assertEqual(mask_resp.status_code, 200, mask_resp.text)
        edited_f0 = np.array(
            Image.open(
                io.BytesIO(self.client.get(f"/api/projects/{pid}/files/actions/idle/frames/frame_000.png").content)
            ).convert("RGBA")
        )
        self.assertEqual(int(edited_f0[sh // 2, sw // 4, 3]), 0)
        self.assertEqual(int(edited_f0[sh // 2, (3 * sw) // 4, 3]), 255)
        # Interior RGB pixel preserved
        self.assertTrue(np.array_equal(edited_f0[sh // 2, sw // 2 + 4, :3], src0_rgb[sh // 2, sw // 2 + 4, :3]))

        # 7. Select subset of frames & export ZIP for Godot / Unity / UE
        sel_resp = self.client.post(
            f"/api/projects/{pid}/actions/idle/frames/select",
            json={"selected_indices": [0, 1, 2, 3], "fps": 8, "loop": True},
        )
        self.assertEqual(sel_resp.status_code, 200)

        exp_resp = self.client.post(
            f"/api/projects/{pid}/actions/idle/export",
            json={
                "fps": 8,
                "loop": True,
                "align_mode": "bottom_center",
                "padding": 16,
                "columns": 2,
                "godot_res_dir": "res://game/sprites",
            },
        )
        self.assertEqual(exp_resp.status_code, 200, exp_resp.text)
        exp_data = exp_resp.json()
        dl_resp = self.client.get(exp_data["download_url"])
        self.assertEqual(dl_resp.status_code, 200)

        with zipfile.ZipFile(io.BytesIO(dl_resp.content)) as zf:
            names = set(zf.namelist())
            self.assertIn("idle_spritesheet.png", names)
            self.assertIn("idle.tres", names)
            self.assertIn("metadata.json", names)
            self.assertIn("GODOT_IMPORT_README.txt", names)
            for idx in range(4):
                self.assertIn(f"frames/idle_{idx:03d}.png", names)

            tres = zf.read("idle.tres").decode("utf-8")
            self.assertIn('[gd_resource type="SpriteFrames"', tres)
            self.assertIn("AtlasTexture", tres)
            self.assertIn("Rect2(", tres)
            self.assertIn("res://game/sprites/idle_spritesheet.png", tres)

            meta_json = json.loads(zf.read("metadata.json").decode("utf-8"))
            self.assertEqual(meta_json["frame_count"], 4)
            self.assertIn("godot", meta_json)
            self.assertIn("unity", meta_json)
            self.assertIn("unreal_paper2d", meta_json)

        # 8. Reserved Gemini Veo API without key returns helpful 400 error
        gen_resp = self.client.post(
            f"/api/projects/{pid}/actions/idle/generate-video",
            json={"provider_id": "gemini_veo", "prompt": "idle animation", "use_end_frame_loop": True},
        )
        self.assertEqual(gen_resp.status_code, 400)
        self.assertIn("Gemini API Key", gen_resp.json()["detail"])

        # 9. Banana 3 character prompt builder (base_idle & keyframe_pose)
        cp_base = self.client.post(
            "/api/prompts/character",
            json={
                "character_desc": "armored knight with cape",
                "art_style": "anime_cel",
                "camera_view": "side_right",
                "backdrop_key": "green",
                "mode": "base_idle",
            },
        )
        self.assertEqual(cp_base.status_code, 200)
        self.assertIn("armored knight with cape", cp_base.json()["banana_prompt"])
        self.assertIn("green", cp_base.json()["banana_prompt"].lower())

        cp_pose = self.client.post(
            "/api/prompts/character",
            json={
                "character_desc": "armored knight",
                "art_style": "dark_fantasy",
                "camera_view": "side_right",
                "backdrop_key": "magenta",
                "mode": "keyframe_pose",
                "pose_desc": "sword slash follow-through",
            },
        )
        self.assertEqual(cp_pose.status_code, 200)
        self.assertIn("sword slash follow-through", cp_pose.json()["banana_prompt"])
        self.assertIn("magenta", cp_pose.json()["banana_prompt"].lower())

        # 10. Reserved Gemini Image API without key returns 400; mocked success updates raw & preprocessed ref
        gen_char_no_key = self.client.post(
            f"/api/projects/{pid}/generate-character",
            json={"prompt": cp_base.json()["banana_prompt"], "auto_preprocess": True},
        )
        self.assertEqual(gen_char_no_key.status_code, 400)
        self.assertIn("Gemini API Key", gen_char_no_key.json()["detail"])

        async def fake_image_gen(*args, **kwargs) -> bytes:
            # Return a green-screen RGB PNG with a central character rectangle
            arr = np.zeros((256, 256, 3), dtype=np.uint8)
            arr[:, :] = [0, 255, 0]
            arr[60:220, 90:170] = [200, 50, 60]
            b = io.BytesIO()
            Image.fromarray(arr, mode="RGB").save(b, format="PNG")
            return b.getvalue()

        with patch("app.providers.GeminiImageProvider.generate", side_effect=fake_image_gen):
            gen_char_ok = self.client.post(
                f"/api/projects/{pid}/generate-character",
                json={
                    "prompt": cp_base.json()["banana_prompt"],
                    "auto_preprocess": True,
                    "backdrop_key": "green",
                },
            )
        self.assertEqual(gen_char_ok.status_code, 200, gen_char_ok.text)
        self.assertEqual(gen_char_ok.json()["project"]["raw_reference"], "raw_reference.png")
        self.assertEqual(gen_char_ok.json()["project"]["preprocessed_reference"], "preprocessed_reference.png")
        self.assertEqual(gen_char_ok.json()["meta"]["canvas_size"], 1024)

        # 11. Don't Starve paper-cutout & front-facing presets
        cp_ds = self.client.post(
            "/api/prompts/character",
            json={
                "character_desc": "tiny survivor with lantern",
                "art_style": "dont_starve_paper",
                "camera_view": "front_facing",
                "backdrop_key": "green",
                "mode": "base_idle",
            },
        )
        self.assertEqual(cp_ds.status_code, 200)
        self.assertIn("Don't Starve", cp_ds.json()["banana_prompt"])
        self.assertIn("front-facing", cp_ds.json()["banana_prompt"])

        act_pw = self.client.post(
            "/api/prompts",
            json={"action_type": "paper_walk", "custom_desc": "", "backdrop_key": "green", "loop_mode": "auto"},
        )
        self.assertEqual(act_pw.status_code, 200)
        self.assertTrue(act_pw.json()["is_loop"])
        self.assertEqual(act_pw.json()["recommended_fps"], 8)
        self.assertIn("paper-cutout", act_pw.json()["flow_prompt"])

        # 12. Global steady-state auto_loop skips static intro (frames 0..14) and finds clean 1.0s cycle
        intro_vid = TEST_DATA_DIR / "synthetic_intro_loop.mp4"
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        writer = cv2.VideoWriter(str(intro_vid), fourcc, 24.0, (256, 256))
        self.assertTrue(writer.isOpened())
        try:
            for i in range(64):
                frame = np.zeros((256, 256, 3), dtype=np.uint8)
                frame[:, :] = (0, 255, 0)
                if i < 15:
                    dx, dy = 0, 0  # static standing intro
                else:
                    phase = ((i - 15) % 24) / 24.0 * 2.0 * np.pi
                    dx = int(round(18 * np.sin(phase)))
                    dy = int(round(10 * abs(np.cos(phase))))
                cv2.rectangle(frame, (96 + dx, 90 - dy), (160 + dx, 210 - dy), (40, 40, 220), -1)
                cv2.circle(frame, (128 + dx, 66 - dy), 22, (220, 90, 40), -1)
                writer.write(frame)
        finally:
            writer.release()

        with intro_vid.open("rb") as vf:
            pw_resp = self.client.post(
                f"/api/projects/{pid}/actions/paper_walk/upload-video",
                files={"video": ("paper_walk.mp4", vf, "video/mp4")},
                data={
                    "target_fps": "12",
                    "max_frames": "16",
                    "mode": "chroma",
                    "key_color": "auto",
                    "sampling_mode": "auto_loop",
                    "fps": "8",
                    "loop": "true",
                },
            )
        self.assertEqual(pw_resp.status_code, 200, pw_resp.text)
        pw_act = pw_resp.json()["action"]
        self.assertGreaterEqual(pw_act["sampled_start_sec"], 0.5)
        self.assertIsNotNone(pw_act["detected_loop_sec"])
        self.assertAlmostEqual(pw_act["detected_loop_sec"], 1.0, delta=0.15)
        self.assertIsNotNone(pw_act["loop_seam_score"])
        self.assertLess(pw_act["loop_seam_score"], 5.0)

    def test_vfx_static_batch_rig_and_multimesh_export(self) -> None:
        proj = self.client.post("/api/projects", json={"name": "BrewMaster"}).json()["project"]
        pid = proj["id"]

        # 1. New prompts: parts_sheet, icon_or_prop, brewland_paper, vfx_fire_burst
        p_parts = self.client.post(
            "/api/prompts/character",
            json={
                "character_desc": "wandering brewmaster with apron",
                "art_style": "brewland_paper",
                "camera_view": "side_right",
                "backdrop_key": "green",
                "mode": "parts_sheet",
            },
        )
        self.assertEqual(p_parts.status_code, 200)
        self.assertIn("#3A2A1E", p_parts.json()["banana_prompt"])
        self.assertIn("modular body-parts", p_parts.json()["banana_prompt"])

        p_icon = self.client.post(
            "/api/prompts/character",
            json={
                "character_desc": "brass champagne bottle icon",
                "art_style": "brewland_paper",
                "backdrop_key": "white",
                "mode": "icon_or_prop",
            },
        )
        self.assertEqual(p_icon.status_code, 200)
        self.assertIn("UI icon", p_icon.json()["banana_prompt"])

        p_vfx = self.client.post(
            "/api/prompts",
            json={"action_type": "vfx_fire_burst", "backdrop_key": "black", "loop_mode": "auto"},
        )
        self.assertEqual(p_vfx.status_code, 200)
        self.assertFalse(p_vfx.json()["is_loop"])
        self.assertIn("VFX", p_vfx.json()["flow_prompt"])

        # 2. VFX black-background luma matting preserves soft semi-transparent glow
        vfx_vid = TEST_DATA_DIR / "vfx_fire.mp4"
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        writer = cv2.VideoWriter(str(vfx_vid), fourcc, 12.0, (128, 128))
        self.assertTrue(writer.isOpened())
        try:
            yy, xx = np.ogrid[:128, :128]
            dist = np.sqrt((xx - 64) ** 2 + (yy - 64) ** 2)
            for i in range(6):
                radius = 18.0 + i * 5.0
                falloff = np.clip(1.0 - dist / radius, 0.0, 1.0)
                frame = np.zeros((128, 128, 3), dtype=np.uint8)
                # BGR orange/amber glow fading softly into pure black
                frame[:, :, 2] = np.clip(falloff * 255.0, 0, 255).astype(np.uint8)
                frame[:, :, 1] = np.clip(falloff * 140.0, 0, 255).astype(np.uint8)
                frame[:, :, 0] = np.clip(falloff * 30.0, 0, 255).astype(np.uint8)
                writer.write(frame)
        finally:
            writer.release()

        with vfx_vid.open("rb") as vf:
            vfx_resp = self.client.post(
                f"/api/projects/{pid}/actions/fire_burst/upload-video",
                files={"video": ("fire.mp4", vf, "video/mp4")},
                data={
                    "target_fps": "12",
                    "max_frames": "6",
                    "mode": "vfx_luma",
                    "sampling_mode": "consecutive_fps",
                    "fps": "14",
                    "loop": "false",
                },
            )
        self.assertEqual(vfx_resp.status_code, 200, vfx_resp.text)
        self.assertEqual(vfx_resp.json()["action"]["matting_mode_used"], "vfx_luma")

        f0_vfx = np.array(
            Image.open(
                io.BytesIO(self.client.get(f"/api/projects/{pid}/files/actions/fire_burst/frames/frame_000.png").content)
            ).convert("RGBA")
        )
        self.assertEqual(int(f0_vfx[2, 2, 3]), 0)
        self.assertGreater(int(f0_vfx[f0_vfx.shape[0] // 2, f0_vfx.shape[1] // 2, 3]), 200)
        # Verify smooth gradient alpha pixels exist (not binary 0/255)
        alphas = f0_vfx[:, :, 3]
        self.assertTrue(np.any((alphas > 10) & (alphas < 200)))

        # 3. Multi-action export-all + direct write to mock Godot directory
        godot_dir = TEST_DATA_DIR / "MockGodotProject"
        godot_dir.mkdir(parents=True, exist_ok=True)
        # Add second action so export-all packs 2 animations
        with vfx_vid.open("rb") as vf:
            self.client.post(
                f"/api/projects/{pid}/actions/steam_puff/upload-video",
                files={"video": ("steam.mp4", vf, "video/mp4")},
                data={"mode": "vfx_luma", "max_frames": "4", "sampling_mode": "consecutive_fps"},
            )

        exp_all = self.client.post(
            f"/api/projects/{pid}/export-all",
            json={
                "align_mode": "center",
                "padding": 8,
                "godot_res_dir": "res://assets/vfx",
                "direct_write_godot": True,
                "godot_project_dir": str(godot_dir),
            },
        )
        self.assertEqual(exp_all.status_code, 200, exp_all.text)
        all_meta = exp_all.json()["metadata"]
        self.assertIn("fire_burst", all_meta["animations"])
        self.assertIn("steam_puff", all_meta["animations"])
        self.assertEqual(len(all_meta["written_to_godot"]), 3)
        self.assertTrue((godot_dir / "assets" / "vfx" / "BrewMaster_atlas.png").exists())
        self.assertTrue((godot_dir / "assets" / "vfx" / "BrewMaster.tres").exists())
        self.assertTrue((godot_dir / "assets" / "vfx" / "BrewMaster_multimesh_atlas.json").exists())

        # 4. Static batch icon matting + uniform outline + 128x128 + direct write
        icon_arr = np.zeros((200, 200, 3), dtype=np.uint8)
        icon_arr[:, :] = [0, 255, 0]
        icon_arr[40:160, 60:140] = [220, 140, 40]
        ibuf = io.BytesIO()
        Image.fromarray(icon_arr, mode="RGB").save(ibuf, format="PNG")

        batch_resp = self.client.post(
            f"/api/projects/{pid}/static-batch",
            files=[("files", ("rum_bottle.png", ibuf.getvalue(), "image/png"))],
            data={
                "mode": "chroma",
                "target_size": "128",
                "padding": "8",
                "outline_hex": "#3A2A1E",
                "outline_px": "2",
                "godot_res_dir": "res://assets/icons",
                "direct_write_godot": "true",
                "godot_project_dir": str(godot_dir),
            },
        )
        self.assertEqual(batch_resp.status_code, 200, batch_resp.text)
        bdata = batch_resp.json()
        self.assertEqual(len(bdata["items"]), 1)
        self.assertEqual(bdata["items"][0]["width"], 128)
        self.assertEqual(bdata["items"][0]["height"], 128)
        synced_icon = godot_dir / "assets" / "icons" / "rum_bottle.png"
        self.assertTrue(synced_icon.exists())
        out_icon = Image.open(synced_icon).convert("RGBA")
        self.assertEqual(out_icon.size, (128, 128))
        self.assertEqual(out_icon.getpixel((2, 2))[3], 0)

        # 5. 2D skeletal parts slicing -> update -> export Godot Skeleton2D .tscn
        sheet = np.zeros((256, 256, 3), dtype=np.uint8)
        sheet[:, :] = [0, 255, 0]
        # 3 clearly separated parts: head, torso, arm
        sheet[20:70, 90:150] = [200, 180, 140]
        sheet[95:185, 85:165] = [180, 60, 60]
        sheet[100:165, 190:230] = [60, 120, 220]
        sbuf = io.BytesIO()
        Image.fromarray(sheet, mode="RGB").save(sbuf, format="PNG")

        slice_resp = self.client.post(
            f"/api/projects/{pid}/rig/slice",
            files={"image": ("parts.png", sbuf.getvalue(), "image/png")},
            data={"mode": "chroma", "min_area": "200"},
        )
        self.assertEqual(slice_resp.status_code, 200, slice_resp.text)
        rig = slice_resp.json()["rig"]
        self.assertEqual(len(rig["parts"]), 3)
        self.assertEqual(len(rig["slots"]), 2)

        rig["parts"][0]["name"] = "head"
        upd_resp = self.client.post(
            f"/api/projects/{pid}/rig/update",
            json={"parts": rig["parts"], "slots": rig["slots"]},
        )
        self.assertEqual(upd_resp.status_code, 200)

        rig_exp = self.client.post(
            f"/api/projects/{pid}/rig/export",
            json={
                "godot_res_dir": "res://assets/rigs",
                "direct_write_godot": True,
                "godot_project_dir": str(godot_dir),
            },
        )
        self.assertEqual(rig_exp.status_code, 200, rig_exp.text)
        tscn_path = godot_dir / "assets" / "rigs" / "BrewMaster_rig.tscn"
        self.assertTrue(tscn_path.exists())
        tscn_content = tscn_path.read_text(encoding="utf-8")
        self.assertIn('type="Skeleton2D"', tscn_content)
        self.assertIn('type="Bone2D"', tscn_content)
        self.assertIn('type="Sprite2D"', tscn_content)
        self.assertIn('name="weapon_slot" type="Marker2D"', tscn_content)
        self.assertIn('name="flask_slot" type="Marker2D"', tscn_content)

    def test_game_assets_catalog_and_import(self) -> None:
        mock_godot = TEST_DATA_DIR / "mock_game_proj"
        (mock_godot / "config").mkdir(parents=True, exist_ok=True)
        (mock_godot / "assets" / "candidates" / "art_style_combat_scene").mkdir(parents=True, exist_ok=True)
        (mock_godot / "project.godot").write_text('config_version=5\n', encoding="utf-8")
        manifest = {
            "overrides_path": "res://config/asset_overrides.json",
            "candidates_root": "res://assets/candidates",
            "categories": [{"id": "art_style", "label": "画风定调"}],
            "slots": [
                {"id": "art_style_combat_scene", "category": "art_style", "kind": "ui", "label": "战斗画风", "spec": "16:9"}
            ],
        }
        (mock_godot / "config" / "asset_studio_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (mock_godot / "assets" / "candidates" / "art_style_combat_scene" / "concept_a.png").write_bytes(_make_character_png_bytes(64, 64))

        cat = self.client.get("/api/game-assets/catalog", params={"project_dir": str(mock_godot)})
        self.assertEqual(cat.status_code, 200, cat.text)
        cj = cat.json()
        self.assertEqual(len(cj["slots"]), 1)
        self.assertEqual(cj["slots"][0]["candidates"][0]["name"], "concept_a.png")

        fresp = self.client.get("/api/game-assets/file", params={
            "project_dir": str(mock_godot),
            "res_path": "res://assets/candidates/art_style_combat_scene/concept_a.png",
        })
        self.assertEqual(fresp.status_code, 200)

        sel = self.client.post("/api/game-assets/select", json={
            "project_dir": str(mock_godot),
            "slot_id": "art_style_combat_scene",
            "res_path": "res://assets/candidates/art_style_combat_scene/concept_a.png",
        })
        self.assertEqual(sel.status_code, 200)
        ov_data = json.loads((mock_godot / "config" / "asset_overrides.json").read_text(encoding="utf-8"))
        self.assertEqual(ov_data["art_style_combat_scene"], "res://assets/candidates/art_style_combat_scene/concept_a.png")

        up = self.client.post(
            "/api/game-assets/upload",
            data={"slot_id": "art_style_combat_scene", "apply_now": "true", "project_dir": str(mock_godot)},
            files={"file": ("uploaded_b.png", _make_character_png_bytes(64, 64), "image/png")},
        )
        self.assertEqual(up.status_code, 200, up.text)
        self.assertTrue((mock_godot / "assets" / "candidates" / "art_style_combat_scene" / "uploaded_b.png").is_file())

        rst = self.client.post("/api/game-assets/reset", json={
            "project_dir": str(mock_godot),
            "slot_id": "art_style_combat_scene",
        })
        self.assertEqual(rst.status_code, 200)
        ov_after = json.loads((mock_godot / "config" / "asset_overrides.json").read_text(encoding="utf-8"))
        self.assertNotIn("art_style_combat_scene", ov_after)

    def test_whole_body_rig_decomposition(self) -> None:
        # Build a single connected full-body silhouette on transparent/solid canvas (head + torso/arms + split legs)
        img = Image.new("RGBA", (300, 420), (0, 255, 0, 255))
        arr = np.array(img)
        arr[40:140, 100:200] = [220, 180, 150, 255]   # head
        arr[140:280, 70:230] = [60, 70, 90, 255]      # cloak + torso + front arm
        arr[280:390, 95:140] = [50, 40, 35, 255]      # leg L
        arr[280:390, 160:205] = [50, 40, 35, 255]     # leg R
        buf = io.BytesIO()
        Image.fromarray(arr, mode="RGBA").save(buf, format="PNG")

        proj = self.client.post("/api/projects", json={"name": "WholeBodyHero"}).json()["project"]
        pid = proj["id"]
        resp = self.client.post(
            f"/api/projects/{pid}/rig/slice",
            files={"image": ("hero_whole.png", buf.getvalue(), "image/png")},
            data={"mode": "chroma", "split_strategy": "auto", "neck_ratio": "0.30", "hip_ratio": "0.68"},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        rig = resp.json()["rig"]
        names = [p["name"] for p in rig["parts"]]
        self.assertGreaterEqual(len(names), 4)
        self.assertIn("torso", names)
        self.assertIn("head", names)
        self.assertTrue(any(s["name"] == "weapon_slot" for s in rig["slots"]))

    def test_rig_phase1_facing_mask_edit_and_godot_animations(self) -> None:
        import re

        img = Image.new("RGBA", (300, 420), (0, 255, 0, 255))
        arr = np.array(img)
        arr[40:140, 100:200] = [220, 180, 150, 255]   # head
        arr[140:280, 70:230] = [60, 70, 90, 255]      # torso + arms
        arr[280:390, 95:140] = [50, 40, 35, 255]      # leg L
        arr[280:390, 160:205] = [50, 40, 35, 255]     # leg R
        buf = io.BytesIO()
        Image.fromarray(arr, mode="RGBA").save(buf, format="PNG")

        proj = self.client.post("/api/projects", json={"name": "Phase1Hero"}).json()["project"]
        pid = proj["id"]

        # 1. Front facing decomposition + source/mask artifact generation
        resp_front = self.client.post(
            f"/api/projects/{pid}/rig/slice",
            files={"image": ("hero.png", buf.getvalue(), "image/png")},
            data={"mode": "chroma", "split_strategy": "whole_body", "facing": "front", "neck_ratio": "0.30", "hip_ratio": "0.66"},
        )
        self.assertEqual(resp_front.status_code, 200, resp_front.text)
        front_rig = resp_front.json()["rig"]
        self.assertEqual(front_rig["facing"], "front")
        front_names = [p["name"] for p in front_rig["parts"]]
        self.assertIn("arm_l", front_names)
        self.assertIn("arm_r", front_names)
        self.assertTrue(all(p.get("source_rel_path") and p.get("mask_rel_path") for p in front_rig["parts"]))

        # 2. Side-left facing decomposition
        resp_left = self.client.post(
            f"/api/projects/{pid}/rig/slice",
            data={"use_existing_image": "true", "mode": "chroma", "split_strategy": "whole_body", "facing": "side_left", "neck_ratio": "0.30", "hip_ratio": "0.66"},
        )
        self.assertEqual(resp_left.status_code, 200, resp_left.text)
        left_rig = resp_left.json()["rig"]
        self.assertEqual(left_rig["facing"], "side_left")
        left_names = [p["name"] for p in left_rig["parts"]]
        self.assertIn("arm_front", left_names)
        self.assertIn("cape_back", left_names)

        # 3. Per-part mask editing (erase top half of head part)
        head_part = next(p for p in left_rig["parts"] if p["name"] == "head")
        mw, mh = head_part["width"], head_part["height"]
        mask_arr = np.zeros((mh, mw), dtype=np.uint8)
        mask_arr[mh // 2 :, :] = 255
        mbuf = io.BytesIO()
        Image.fromarray(mask_arr, mode="L").save(mbuf, format="PNG")

        mask_resp = self.client.post(
            f"/api/projects/{pid}/rig/parts/{head_part['id']}/mask",
            files={"mask": ("head_mask.png", mbuf.getvalue(), "image/png")},
        )
        self.assertEqual(mask_resp.status_code, 200, mask_resp.text)
        head_png = self.client.get(f"/api/projects/{pid}/files/{head_part['rel_path']}")
        self.assertEqual(head_png.status_code, 200)
        head_rgba = np.array(Image.open(io.BytesIO(head_png.content)).convert("RGBA"))
        self.assertEqual(int(np.max(head_rgba[: mh // 2, :, 3])), 0)
        self.assertEqual(int(head_rgba[mh - 10, mw // 2, 3]), 255)

        # 4. Godot export with foot-bottom normalization, Bone2D length/angle, and AnimationLibrary
        godot_dir = TEST_DATA_DIR / "MockGodotPhase1"
        godot_dir.mkdir(parents=True, exist_ok=True)
        exp_resp = self.client.post(
            f"/api/projects/{pid}/rig/export",
            json={
                "godot_res_dir": "res://assets/rigs",
                "direct_write_godot": True,
                "godot_project_dir": str(godot_dir),
                "export_mode": "parts",
                "include_animations": True,
            },
        )
        self.assertEqual(exp_resp.status_code, 200, exp_resp.text)
        tscn_path = godot_dir / "assets" / "rigs" / "Phase1Hero_rig.tscn"
        self.assertTrue(tscn_path.exists())
        tscn = tscn_path.read_text(encoding="utf-8")

        m_steps = re.search(r"load_steps=(\d+)", tscn)
        self.assertIsNotNone(m_steps)
        expected_steps = tscn.count("[ext_resource ") + tscn.count("[sub_resource ") + 1
        self.assertEqual(int(m_steps.group(1)), expected_steps)

        m_torso_pos = re.search(r'\[node name="Bone_torso" type="Bone2D" parent="Skeleton2D"\]\nposition = Vector2\(([^,]+), ([^)]+)\)', tscn)
        self.assertIsNotNone(m_torso_pos)
        self.assertLess(abs(float(m_torso_pos.group(1))), 40.0)
        self.assertLess(float(m_torso_pos.group(2)), 0.0)

        self.assertIn("auto_calculate_length_and_angle = false", tscn)
        self.assertIn("length = ", tscn)
        self.assertIn("bone_angle = ", tscn)
        self.assertIn('id="Animation_RESET"', tscn)
        self.assertIn('id="Animation_idle"', tscn)
        self.assertIn('id="Animation_walk"', tscn)
        self.assertIn('id="Animation_attack"', tscn)
        self.assertIn('type="AnimationLibrary"', tscn)

    def test_rig_phase2_skinned_mesh_geodesic_weights_and_polygon2d_export(self) -> None:
        import re

        # Build two-legged silhouette with a clear empty gap (x=135..165, y=260..390) between legs
        img = Image.new("RGBA", (300, 420), (0, 255, 0, 255))
        arr = np.array(img)
        arr[40:130, 105:195] = [220, 180, 150, 255]   # head
        arr[130:260, 80:220] = [70, 80, 110, 255]     # torso + arms
        arr[260:390, 95:135] = [55, 45, 40, 255]      # left leg
        arr[260:390, 165:205] = [55, 45, 40, 255]     # right leg
        buf = io.BytesIO()
        Image.fromarray(arr, mode="RGBA").save(buf, format="PNG")

        proj = self.client.post("/api/projects", json={"name": "MeshHero"}).json()["project"]
        pid = proj["id"]

        resp = self.client.post(
            f"/api/projects/{pid}/rig/slice",
            files={"image": ("mesh_hero.png", buf.getvalue(), "image/png")},
            data={
                "mode": "chroma",
                "split_strategy": "skinned_mesh",
                "facing": "side_right",
                "neck_ratio": "0.30",
                "hip_ratio": "0.64",
                "mesh_density": "16",
            },
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        rig = resp.json()["rig"]
        self.assertEqual(rig["rig_mode"], "skinned_mesh")
        sm = rig["skinned_mesh"]
        verts = sm["vertices"]
        tris = sm["triangles"]
        bones = sm["bones"]
        bx0, by0, _, _ = sm["sheet_bbox"]

        self.assertGreater(len(verts), 16)
        self.assertGreater(sm["boundary_count"], 12)
        self.assertEqual(sm["internal_vertex_count"], len(verts) - sm["boundary_count"])
        self.assertGreater(len(tris), 10)

        # Ensure no triangle bridges across the empty gap between legs
        for a, b, c in tris:
            self.assertEqual(len({a, b, c}), 3)
            cx = (verts[a][0] + verts[b][0] + verts[c][0]) / 3.0 + bx0
            cy = (verts[a][1] + verts[b][1] + verts[c][1]) / 3.0 + by0
            in_leg_gap = (142.0 <= cx <= 158.0) and (290.0 <= cy <= 380.0)
            self.assertFalse(in_leg_gap, f"Unexpected triangle centroid inside leg gap at ({cx}, {cy})")

        # Verify normalized vertex weights (sum == 1.0) and geodesic isolation between legs
        for v_idx in range(len(verts)):
            w_sum = sum(b["weights"][v_idx] for b in bones)
            self.assertAlmostEqual(w_sum, 1.0, places=2)

        leg_l_bones = [b for b in bones if "leg_l" in b["name"]]
        leg_r_bones = [b for b in bones if "leg_r" in b["name"]]
        self.assertTrue(leg_l_bones and leg_r_bones)
        left_leg_verts = [
            v_idx for v_idx, (vx, vy) in enumerate(verts)
            if (vx + bx0) < 130.0 and (vy + by0) > 315.0
        ]
        self.assertTrue(left_leg_verts)
        for v_idx in left_leg_verts:
            wl = sum(b["weights"][v_idx] for b in leg_l_bones)
            wr = sum(b["weights"][v_idx] for b in leg_r_bones)
            self.assertGreater(wl, wr)

        # Test reuse of existing image + weight recomputation endpoint
        reuse_resp = self.client.post(
            f"/api/projects/{pid}/rig/slice",
            data={"use_existing_image": "true", "mode": "chroma", "split_strategy": "skinned_mesh", "mesh_density": "14"},
        )
        self.assertEqual(reuse_resp.status_code, 200, reuse_resp.text)

        edited_bones = reuse_resp.json()["rig"]["skinned_mesh"]["bones"]
        edited_bones[2]["tip_y"] += 12.0
        recomp = self.client.post(
            f"/api/projects/{pid}/rig/recompute-weights",
            json={"bones": edited_bones, "falloff": 2.6, "max_influences": 3},
        )
        self.assertEqual(recomp.status_code, 200, recomp.text)

        # Export Polygon2D + Skeleton2D .tscn
        godot_dir = TEST_DATA_DIR / "MockGodotPhase2"
        godot_dir.mkdir(parents=True, exist_ok=True)
        exp = self.client.post(
            f"/api/projects/{pid}/rig/export",
            json={
                "godot_res_dir": "res://assets/rigs",
                "direct_write_godot": True,
                "godot_project_dir": str(godot_dir),
                "export_mode": "skinned_mesh",
                "include_animations": True,
            },
        )
        self.assertEqual(exp.status_code, 200, exp.text)
        meta = exp.json()["metadata"]
        self.assertEqual(meta["export_mode"], "skinned_mesh")
        tscn_path = godot_dir / "assets" / "rigs" / "MeshHero_rig.tscn"
        self.assertTrue(tscn_path.exists())
        self.assertTrue((godot_dir / "assets" / "rigs" / "parts" / "character_matte.png").exists())

        tscn = tscn_path.read_text(encoding="utf-8")
        m_steps = re.search(r"load_steps=(\d+)", tscn)
        self.assertIsNotNone(m_steps)
        expected_steps = tscn.count("[ext_resource ") + tscn.count("[sub_resource ") + 1
        self.assertEqual(int(m_steps.group(1)), expected_steps)

        self.assertIn('type="Polygon2D"', tscn)
        self.assertIn('skeleton = NodePath("../Skeleton2D")', tscn)
        self.assertIn("internal_vertex_count = ", tscn)
        self.assertIn("polygons = [PackedInt32Array(", tscn)
        self.assertIn('bones = ["Bone_pelvis", PackedFloat32Array(', tscn)
        self.assertNotIn('bones = ["Skeleton2D/', tscn)
        self.assertIn('path = NodePath("Skeleton2D/Bone_pelvis', tscn)
        self.assertIn('type="Skeleton2D"', tscn)
        self.assertIn('type="Bone2D"', tscn)
        self.assertIn('type="AnimationLibrary"', tscn)

    def test_rig_parts_prompt_presets_and_connected_isolation(self) -> None:
        # 1. Tab 6 parts_sheet prompt with match_ref + use_reference + include_weapon
        p_resp = self.client.post(
            "/api/prompts/character",
            json={
                "character_desc": "witch hunter",
                "art_style": "match_ref",
                "camera_view": "side_right",
                "backdrop_key": "green",
                "mode": "parts_sheet",
                "rig_preset": "standard_8",
                "use_reference": True,
                "include_weapon": True,
            },
        )
        self.assertEqual(p_resp.status_code, 200, p_resp.text)
        prompt = p_resp.json()["banana_prompt"]
        self.assertIn("attached reference image", prompt)
        self.assertIn("unobstructed torso", prompt)
        self.assertIn("rounded closed joint caps", prompt)
        self.assertIn("weapon", prompt)
        self.assertIn("modular body-parts", prompt)

        # 2. Connected-component isolation: two diagonally adjacent parts whose bounding boxes overlap
        img = Image.new("RGBA", (220, 220), (0, 255, 0, 255))
        arr = np.array(img)
        # Part A (top-left L-shape reaching x=110, y=110)
        arr[20:55, 20:115] = [220, 80, 80, 255]
        arr[20:115, 20:55] = [220, 80, 80, 255]
        # Part B (bottom-right box at x=75..185, y=75..185 -> overlaps Part A bbox [20..115, 20..115]!)
        arr[75:185, 75:185] = [80, 120, 230, 255]
        buf = io.BytesIO()
        Image.fromarray(arr, mode="RGBA").save(buf, format="PNG")

        proj = self.client.post("/api/projects", json={"name": "IsolatedParts"}).json()["project"]
        pid = proj["id"]
        s_resp = self.client.post(
            f"/api/projects/{pid}/rig/slice",
            files={"image": ("sheet.png", buf.getvalue(), "image/png")},
            data={"mode": "chroma", "split_strategy": "connected", "min_area": "200", "padding": "4"},
        )
        self.assertEqual(s_resp.status_code, 200, s_resp.text)
        parts = s_resp.json()["rig"]["parts"]
        self.assertEqual(len(parts), 2)

        # Fetch Part 0 PNG and ensure no blue pixels from Part B leaked into Part 0's bottom-right corner
        p0_bytes = self.client.get(f"/api/projects/{pid}/files/{parts[0]['rel_path']}").content
        p0_rgba = np.array(Image.open(io.BytesIO(p0_bytes)).convert("RGBA"))
        # The bottom-right corner of Part 0's bounding box overlaps Part B in sheet coords, so its alpha must be 0!
        self.assertEqual(int(p0_rgba[-6, -6, 3]), 0)

    def test_rig_presets_save_load_preserve_and_walk_symmetry(self) -> None:
        import re

        # Build simple two-leg parts sheet (torso + leg_l_upper + leg_l_lower + leg_r_upper + leg_r_lower)
        img = Image.new("RGBA", (320, 320), (0, 255, 0, 255))
        arr = np.array(img)
        arr[20:110, 30:110] = [200, 120, 80, 255]    # block 0 (torso)
        arr[20:110, 140:190] = [80, 180, 120, 255]   # block 1 (leg_l_upper)
        arr[20:110, 220:270] = [80, 120, 200, 255]   # block 2 (leg_r_upper)
        arr[140:250, 40:90] = [180, 180, 80, 255]    # block 3 (leg_l_lower)
        arr[140:250, 140:190] = [180, 80, 180, 255]  # block 4 (leg_r_lower)
        buf = io.BytesIO()
        Image.fromarray(arr, mode="RGBA").save(buf, format="PNG")

        proj = self.client.post("/api/projects", json={"name": "PresetWalkHero"}).json()["project"]
        pid = proj["id"]

        s_resp = self.client.post(
            f"/api/projects/{pid}/rig/slice",
            files={"image": ("parts.png", buf.getvalue(), "image/png")},
            data={"mode": "chroma", "split_strategy": "connected", "facing": "side_right", "min_area": "200", "padding": "4"},
        )
        self.assertEqual(s_resp.status_code, 200, s_resp.text)
        parts = s_resp.json()["rig"]["parts"]
        self.assertEqual(len(parts), 5)

        role_names = ["torso", "leg_l_upper", "leg_r_upper", "leg_l_lower", "leg_r_lower"]
        for pt, nm in zip(parts, role_names):
            pt["name"] = nm
            pt["parent_id"] = "" if nm == "torso" else parts[0]["id"]
        parts[3]["parent_id"] = parts[1]["id"]
        parts[4]["parent_id"] = parts[2]["id"]
        parts[0]["pos_x"], parts[0]["pos_y"] = 160.0, 120.0
        parts[1]["pos_x"], parts[1]["pos_y"], parts[1]["rest_rot_deg"] = 140.0, 165.0, -9.0
        parts[2]["pos_x"], parts[2]["pos_y"] = 180.0, 165.0
        parts[3]["pos_x"], parts[3]["pos_y"], parts[3]["rest_rot_deg"] = 140.0, 225.0, -6.0
        parts[4]["pos_x"], parts[4]["pos_y"] = 180.0, 225.0

        # 1. Save named preset
        save_p = self.client.post(
            f"/api/projects/{pid}/rig/presets",
            json={
                "name": "Initial Balanced Rig",
                "rig_mode": "parts",
                "facing": "side_right",
                "parts": parts,
                "slots": [],
            },
        )
        self.assertEqual(save_p.status_code, 200, save_p.text)
        preset_id = save_p.json()["preset"]["id"]
        self.assertEqual(len(save_p.json()["presets"]), 1)

        # 2. Mutate active rig (simulate accidental reset) then load preset to restore exact state
        mutated = [dict(pt) for pt in parts]
        mutated[1]["pos_x"] = 999.0
        mutated[1]["rest_rot_deg"] = 45.0
        mutated[1]["name"] = "wrong_name"
        self.client.post(
            f"/api/projects/{pid}/rig/update",
            json={"parts": mutated, "slots": [], "rig_mode": "parts", "facing": "side_right"},
        )

        loaded = self.client.post(f"/api/projects/{pid}/rig/presets/{preset_id}/load")
        self.assertEqual(loaded.status_code, 200, loaded.text)
        restored_parts = loaded.json()["rig"]["parts"]
        self.assertEqual(restored_parts[1]["name"], "leg_l_upper")
        self.assertEqual(restored_parts[1]["pos_x"], 140.0)
        self.assertEqual(restored_parts[1]["rest_rot_deg"], -9.0)
        self.assertEqual(restored_parts[3]["rest_rot_deg"], -6.0)

        # 3. Re-slicing preserves existing saved presets
        reslice = self.client.post(
            f"/api/projects/{pid}/rig/slice",
            data={"use_existing_image": "true", "mode": "chroma", "split_strategy": "connected", "min_area": "200", "padding": "4"},
        )
        self.assertEqual(reslice.status_code, 200, reslice.text)
        self.assertEqual(len(reslice.json()["rig"]["presets"]), 1)
        self.assertEqual(reslice.json()["rig"]["presets"][0]["id"], preset_id)

        # Reload preset back before exporting
        self.client.post(f"/api/projects/{pid}/rig/presets/{preset_id}/load")

        # 4. Export .tscn and verify rest_rot_deg + symmetric walk tracks + upward passing root bounce
        godot_dir = TEST_DATA_DIR / "MockGodotPresetsWalk"
        godot_dir.mkdir(parents=True, exist_ok=True)
        exp = self.client.post(
            f"/api/projects/{pid}/rig/export",
            json={
                "godot_res_dir": "res://assets/rigs",
                "direct_write_godot": True,
                "godot_project_dir": str(godot_dir),
                "export_mode": "parts",
                "include_animations": True,
            },
        )
        self.assertEqual(exp.status_code, 200, exp.text)
        tscn = (godot_dir / "assets" / "rigs" / "PresetWalkHero_rig.tscn").read_text(encoding="utf-8")

        # Sprite_leg_l_upper gets rest rotation (-9 deg = -0.1571 rad), while Bone_leg_l_upper keeps identity rest transform
        self.assertIn('[node name="Sprite_leg_l_upper" type="Sprite2D" parent="Skeleton2D/Bone_torso/Bone_leg_l_upper"]\nrotation = -0.1571', tscn)
        self.assertIn('[node name="Sprite_leg_l_lower" type="Sprite2D" parent="Skeleton2D/Bone_torso/Bone_leg_l_upper/Bone_leg_l_lower"]\nrotation = -0.1047', tscn)
        self.assertIn('rest = Transform2D(1, 0, 0, 1, ', tscn)

        # Verify symmetric walk keyframes and root bounce direction (more negative Y at t=0.0 than at t=0.2)
        walk_section = tscn.split('id="Animation_walk"')[1].split('id="Animation_attack"')[0]
        m_root_vals = re.search(r'Bone_torso:position"[\s\S]*?"values": \[([^\]]+)\]', walk_section)
        self.assertIsNotNone(m_root_vals)
        vec_ys = [float(m.group(1)) for m in re.finditer(r"Vector2\([^,]+,\s*([^)]+)\)", m_root_vals.group(1))]
        self.assertEqual(len(vec_ys), 5)
        self.assertLess(vec_ys[0], vec_ys[1])  # t=0.0 passing is higher (smaller/more negative Y) than t=0.2 stride!

        m_ll_low = re.search(r'Bone_leg_l_lower:rotation"[\s\S]*?"values": \[([^\]]+)\]', walk_section)
        m_lr_low = re.search(r'Bone_leg_r_lower:rotation"[\s\S]*?"values": \[([^\]]+)\]', walk_section)
        self.assertIsNotNone(m_ll_low)
        self.assertIsNotNone(m_lr_low)
        ll_vals = [float(x.strip()) for x in m_ll_low.group(1).split(",")]
        lr_vals = [float(x.strip()) for x in m_lr_low.group(1).split(",")]
        # Half-cycle symmetry: leg_l[2] == leg_r[0], leg_l[3] == leg_r[1], leg_l[0] == leg_r[2], leg_l[1] == leg_r[3]
        self.assertAlmostEqual(ll_vals[2], lr_vals[0], places=3)
        self.assertAlmostEqual(ll_vals[3], lr_vals[1], places=3)
        self.assertAlmostEqual(ll_vals[0], lr_vals[2], places=3)
        self.assertAlmostEqual(ll_vals[1], lr_vals[3], places=3)

        # 5. Delete preset cleanly
        del_resp = self.client.delete(f"/api/projects/{pid}/rig/presets/{preset_id}")
        self.assertEqual(del_resp.status_code, 200, del_resp.text)
        self.assertEqual(len(del_resp.json()["presets"]), 0)

    def test_rig_attack_overhead_slash_and_grounded_lunge(self) -> None:
        import re

        base_parts = [
            {"id": "p0", "name": "torso", "file": "p0.png", "width": 100, "height": 180, "pos_x": 300, "pos_y": 250, "pivot_x": 50, "pivot_y": 90, "parent_id": "", "z_index": 2},
            {"id": "p1", "name": "head", "file": "p1.png", "width": 90, "height": 90, "pos_x": 300, "pos_y": 140, "pivot_x": 45, "pivot_y": 75, "parent_id": "p0", "z_index": 4},
            {"id": "p2", "name": "cape_back", "file": "p2.png", "width": 120, "height": 190, "pos_x": 270, "pos_y": 190, "pivot_x": 90, "pivot_y": 25, "parent_id": "p0", "z_index": 0},
            {"id": "p3", "name": "arm_front_upper", "file": "p3.png", "width": 48, "height": 85, "pos_x": 280, "pos_y": 190, "pivot_x": 24, "pivot_y": 16, "parent_id": "p0", "z_index": 5},
            {"id": "p4", "name": "arm_front_lower", "file": "p4.png", "width": 46, "height": 80, "pos_x": 280, "pos_y": 255, "pivot_x": 23, "pivot_y": 14, "parent_id": "p3", "z_index": 6},
            {"id": "p5", "name": "arm_back_upper", "file": "p5.png", "width": 48, "height": 85, "pos_x": 325, "pos_y": 190, "pivot_x": 24, "pivot_y": 16, "parent_id": "p0", "z_index": 1},
            {"id": "p6", "name": "arm_back_lower", "file": "p6.png", "width": 46, "height": 80, "pos_x": 325, "pos_y": 255, "pivot_x": 23, "pivot_y": 14, "parent_id": "p5", "z_index": 1},
            {"id": "p7", "name": "leg_l_upper", "file": "p7.png", "width": 52, "height": 95, "pos_x": 280, "pos_y": 325, "pivot_x": 26, "pivot_y": 16, "parent_id": "p0", "z_index": 1},
            {"id": "p8", "name": "leg_l_lower", "file": "p8.png", "width": 52, "height": 100, "pos_x": 280, "pos_y": 405, "pivot_x": 26, "pivot_y": 16, "parent_id": "p7", "z_index": 1},
            {"id": "p9", "name": "leg_r_upper", "file": "p9.png", "width": 52, "height": 95, "pos_x": 320, "pos_y": 325, "pivot_x": 26, "pivot_y": 16, "parent_id": "p0", "z_index": 3},
            {"id": "p10", "name": "leg_r_lower", "file": "p10.png", "width": 52, "height": 100, "pos_x": 320, "pos_y": 405, "pivot_x": 26, "pivot_y": 16, "parent_id": "p9", "z_index": 3},
        ]

        for facing in ("side_right", "side_left"):
            dir_s = -1.0 if facing == "side_left" else 1.0
            tscn = generate_godot_skeleton2d_tscn("SlashHero", base_parts, [], facing=facing, include_animations=True)
            walk_section = tscn.split('id="Animation_walk"')[1].split('id="Animation_attack"')[0]
            atk_section = tscn.split('id="Animation_attack"')[1].split('id="AnimationLibrary_main"')[0]
            self.assertIn("length = 0.64", atk_section)

            # All 4 leg bones and off-hand forearm must participate in the lunge
            for bone_path in (
                "Bone_torso/Bone_leg_l_upper:rotation",
                "Bone_torso/Bone_leg_l_upper/Bone_leg_l_lower:rotation",
                "Bone_torso/Bone_leg_r_upper:rotation",
                "Bone_torso/Bone_leg_r_upper/Bone_leg_r_lower:rotation",
                "Bone_torso/Bone_arm_back_upper/Bone_arm_back_lower:rotation",
            ):
                self.assertIn(bone_path, atk_section, f"Missing {bone_path} for {facing}")

            # Walk elbow flex must show dynamic bending across the stride
            m_walk_elbow = re.search(r'Bone_arm_front_lower:rotation"[\s\S]*?"values": \[([^\]]+)\]', walk_section)
            self.assertIsNotNone(m_walk_elbow)
            w_elb = [abs(float(x.strip())) for x in m_walk_elbow.group(1).split(",")]
            self.assertGreaterEqual(max(w_elb) - min(w_elb), 0.5)

            # Root drops down (larger / less negative Y) into grounded lunge at strike index 4
            m_root_pos = re.search(r'Bone_torso:position"[\s\S]*?"values": \[([^\]]+)\]', atk_section)
            self.assertIsNotNone(m_root_pos)
            vec_ys = [float(m.group(1)) for m in re.finditer(r"Vector2\([^,]+,\s*([^)]+)\)", m_root_pos.group(1))]
            self.assertEqual(len(vec_ys), 7)
            self.assertGreater(vec_ys[4], vec_ys[0])  # drops downward instead of floating up!

            # Sword shoulder lifts overhead at windup (index 2) and cleaves forward-downward through index 3 -> 4
            m_arm = re.search(r'Bone_arm_front_upper:rotation"[\s\S]*?"values": \[([^\]]+)\]', atk_section)
            self.assertIsNotNone(m_arm)
            arm_vals = [float(x.strip()) for x in m_arm.group(1).split(",")]
            self.assertEqual(len(arm_vals), 7)
            if dir_s > 0:
                self.assertLess(arm_vals[2], -2.5)
                self.assertGreater(arm_vals[3], arm_vals[2])
                self.assertGreater(arm_vals[4], arm_vals[3])
                self.assertLess(arm_vals[4], 0.0)
            else:
                self.assertGreater(arm_vals[2], 2.5)
                self.assertLess(arm_vals[3], arm_vals[2])
                self.assertLess(arm_vals[4], arm_vals[3])
                self.assertGreater(arm_vals[4], 0.0)

            # Sword elbow must overlap: tight fold on lift/windup -> lag bend -> snap straight on hit -> recoil
            m_fl = re.search(r'Bone_arm_front_lower:rotation"[\s\S]*?"values": \[([^\]]+)\]', atk_section)
            self.assertIsNotNone(m_fl)
            fl_vals = [float(x.strip()) for x in m_fl.group(1).split(",")]
            self.assertEqual(len(fl_vals), 7)
            self.assertGreaterEqual(abs(fl_vals[1]), 1.0)
            self.assertGreaterEqual(abs(fl_vals[2]), 1.0)
            self.assertGreaterEqual(abs(fl_vals[3]), 0.7)
            self.assertLessEqual(abs(fl_vals[4]), 0.1)
            self.assertGreaterEqual(abs(fl_vals[5]), 0.45)

            # Off-hand elbow guards bent during windup and opens on counter-swing strike
            m_bl = re.search(r'Bone_arm_back_lower:rotation"[\s\S]*?"values": \[([^\]]+)\]', atk_section)
            self.assertIsNotNone(m_bl)
            bl_vals = [float(x.strip()) for x in m_bl.group(1).split(",")]
            self.assertEqual(len(bl_vals), 7)
            self.assertGreaterEqual(abs(bl_vals[2]), 0.9)
            self.assertLessEqual(abs(bl_vals[4]), 0.3)

            # Verify facing-aware lead leg swaps properly between side_right (leg_r) and side_left (leg_l)
            lead_leg = "Bone_leg_l_upper" if facing == "side_left" else "Bone_leg_r_upper"
            m_lead = re.search(rf'{lead_leg}:rotation"[\s\S]*?"values": \[([^\]]+)\]', atk_section)
            self.assertIsNotNone(m_lead)
            lead_vals = [float(x.strip()) for x in m_lead.group(1).split(",")]
            self.assertAlmostEqual(lead_vals[4], -0.56 * dir_s, places=3)

    def test_rig_multiview_turnaround_builds_and_ranged_attack(self) -> None:
        import re

        # 1. Build a synthetic 3-view horizontal turnaround (FRONT | SIDE | BACK) on green backdrop
        sheet = Image.new("RGBA", (900, 420), (0, 255, 0, 255))
        arr = np.array(sheet)
        for panel_idx, x_off in enumerate((0, 300, 600)):
            arr[40:140, x_off + 100 : x_off + 200] = [210 - panel_idx * 10, 175, 145, 255]  # head
            arr[140:280, x_off + 70 : x_off + 230] = [90, 60 + panel_idx * 15, 50, 255]    # torso + arms
            arr[280:390, x_off + 95 : x_off + 140] = [60, 45, 40, 255]                      # leg L
            arr[280:390, x_off + 160 : x_off + 205] = [60, 45, 40, 255]                     # leg R
        tbuf = io.BytesIO()
        Image.fromarray(arr, mode="RGBA").save(tbuf, format="PNG")

        proj = self.client.post("/api/projects", json={"name": "RaccoonPaperDoll"}).json()["project"]
        pid = proj["id"]

        # 2. One-click split turnaround into front, side, back views
        resp_turn = self.client.post(
            f"/api/projects/{pid}/rig/slice-turnaround",
            files={"image": ("turnaround.png", tbuf.getvalue(), "image/png")},
            data={"mode": "chroma", "split_strategy": "whole_body", "neck_ratio": "0.30", "hip_ratio": "0.66"},
        )
        self.assertEqual(resp_turn.status_code, 200, resp_turn.text)
        rig = resp_turn.json()["rig"]
        self.assertEqual(rig["active_view"], "side")
        for vk in ("front", "side", "back"):
            self.assertIn(vk, rig["views"])
            self.assertGreaterEqual(len(rig["views"][vk]["parts"]), 5)

        # 3. Switch to 'front' view and tag torso with swap_body symbol
        front_parts = rig["views"]["front"]["parts"]
        for pt in front_parts:
            if pt["name"] == "torso":
                pt["symbol"] = "swap_body"
        sw_resp = self.client.post(
            f"/api/projects/{pid}/rig/switch-view",
            json={"view": "front", "parts": rig["parts"], "slots": rig["slots"], "facing": rig["facing"]},
        )
        self.assertEqual(sw_resp.status_code, 200, sw_resp.text)
        self.assertEqual(sw_resp.json()["rig"]["active_view"], "front")

        # Update side view torso symbol as well
        for pt in rig["views"]["side"]["parts"]:
            if pt["name"] == "torso":
                pt["symbol"] = "swap_body"
        self.client.post(
            f"/api/projects/{pid}/rig/switch-view",
            json={"view": "side", "parts": front_parts, "slots": sw_resp.json()["rig"]["slots"], "facing": "front"},
        )

        # 4. Create Build pack, upload swap_body override & adjust transform
        b_resp = self.client.post(f"/api/projects/{pid}/rig/builds", json={"name": "beer_armor"})
        self.assertEqual(b_resp.status_code, 200, b_resp.text)
        bid = b_resp.json()["build"]["id"]

        ov_img = Image.new("RGBA", (120, 140), (0, 255, 0, 255))
        ov_arr = np.array(ov_img)
        ov_arr[15:125, 20:100] = [180, 90, 40, 255]
        obuf = io.BytesIO()
        Image.fromarray(ov_arr, mode="RGBA").save(obuf, format="PNG")

        up_resp = self.client.post(
            f"/api/projects/{pid}/rig/builds/{bid}/override",
            files={"image": ("armor.png", obuf.getvalue(), "image/png")},
            data={"view": "side", "symbol": "swap_body", "mode": "chroma"},
        )
        self.assertEqual(up_resp.status_code, 200, up_resp.text)
        self.assertEqual(up_resp.json()["override"]["symbol"], "swap_body")

        tf_resp = self.client.post(
            f"/api/projects/{pid}/rig/builds/{bid}/transform",
            json={"view": "side", "symbol": "swap_body", "offset_x": 4.0, "offset_y": -6.0, "scale": 1.15, "rot_deg": 5.0},
        )
        self.assertEqual(tf_resp.status_code, 200, tf_resp.text)
        ov_saved = tf_resp.json()["build"]["overrides"]["side:swap_body"]
        self.assertAlmostEqual(float(ov_saved["offset_x"]), 4.0)
        self.assertAlmostEqual(float(ov_saved["scale"]), 1.15)

        # 5. Export multiview PaperDoll + Builds + PaperDoll controller script
        godot_dir = TEST_DATA_DIR / "MockGodotPaperDoll"
        godot_dir.mkdir(parents=True, exist_ok=True)
        exp_resp = self.client.post(
            f"/api/projects/{pid}/rig/export",
            json={
                "godot_res_dir": "res://assets/rigs",
                "direct_write_godot": True,
                "godot_project_dir": str(godot_dir),
                "export_mode": "multiview",
                "include_animations": True,
            },
        )
        self.assertEqual(exp_resp.status_code, 200, exp_resp.text)
        meta = exp_resp.json()["metadata"]
        self.assertEqual(meta["export_mode"], "multiview")
        self.assertEqual(set(meta["views"]), {"front", "side", "back"})
        self.assertIn("attack", meta["animations"])
        self.assertIn("attack_ranged", meta["animations"])

        tscn_path = godot_dir / "assets" / "rigs" / "RaccoonPaperDoll_rig.tscn"
        gd_path = godot_dir / "assets" / "rigs" / "RaccoonPaperDoll_paperdoll.gd"
        build_json = godot_dir / "assets" / "rigs" / "builds" / f"{bid}.json"
        self.assertTrue(tscn_path.exists())
        self.assertTrue(gd_path.exists())
        self.assertTrue(build_json.exists())

        tscn = tscn_path.read_text(encoding="utf-8")
        m_steps = re.search(r"load_steps=(\d+)", tscn)
        self.assertIsNotNone(m_steps)
        expected_steps = tscn.count("[ext_resource ") + tscn.count("[sub_resource ") + 1
        self.assertEqual(int(m_steps.group(1)), expected_steps)
        self.assertIn('[node name="Facing_front" type="Node2D" parent="."]', tscn)
        self.assertIn('[node name="Facing_side" type="Node2D" parent="."]', tscn)
        self.assertIn('[node name="Facing_back" type="Node2D" parent="."]', tscn)
        self.assertIn('resource_name = "attack_ranged"', tscn)
        self.assertIn('metadata/symbol = "swap_body"', tscn)

        gd = gd_path.read_text(encoding="utf-8")
        self.assertIn("func set_facing_vector(", gd)
        self.assertIn("func override_symbol(", gd)
        self.assertIn("func apply_build(", gd)

    def test_rig_squash_stretch_and_single_segment_limbs(self) -> None:
        import re

        # 7-part single-segment side-facing raccoon rig (no lower legs / lower arms)
        parts_7 = [
            {"id": "p0", "name": "head", "file": "p0.png", "width": 341, "height": 307, "pos_x": 520, "pos_y": 404, "pivot_x": 175.5, "pivot_y": 282, "parent_id": "p2", "z_index": 4},
            {"id": "p1", "name": "arm_r", "file": "p1.png", "width": 79, "height": 250, "pos_x": 482, "pos_y": 458, "pivot_x": 51, "pivot_y": 25, "parent_id": "p2", "z_index": 5},
            {"id": "p2", "name": "torso", "file": "p2.png", "width": 189, "height": 349, "pos_x": 520, "pos_y": 680, "pivot_x": 94.5, "pivot_y": 315, "parent_id": "", "z_index": 2},
            {"id": "p3", "name": "arm_l", "file": "p3.png", "width": 116, "height": 226, "pos_x": 572, "pos_y": 456, "pivot_x": 26, "pivot_y": 23, "parent_id": "p2", "z_index": 0},
            {"id": "p4", "name": "tail", "file": "p4.png", "width": 277, "height": 230, "pos_x": 462, "pos_y": 628, "pivot_x": 241, "pivot_y": 135, "parent_id": "p2", "z_index": -1},
            {"id": "p5", "name": "leg_l", "file": "p5.png", "width": 103, "height": 235, "pos_x": 500, "pos_y": 668, "pivot_x": 37, "pivot_y": 24, "parent_id": "p2", "z_index": 0},
            {"id": "p6", "name": "leg_r", "file": "p6.png", "width": 104, "height": 218, "pos_x": 548, "pos_y": 674, "pivot_x": 32, "pivot_y": 23, "parent_id": "p2", "z_index": 1},
        ]
        tscn = generate_godot_skeleton2d_tscn("Raccoon_7", parts_7, [], facing="side_right", include_animations=True)

        m_steps = re.search(r"load_steps=(\d+)", tscn)
        self.assertIsNotNone(m_steps)
        expected_steps = tscn.count("[ext_resource ") + tscn.count("[sub_resource ") + 1
        self.assertEqual(int(m_steps.group(1)), expected_steps)

        reset_sec = tscn.split('id="Animation_RESET"')[1].split('id="Animation_idle"')[0]
        idle_sec = tscn.split('id="Animation_idle"')[1].split('id="Animation_walk"')[0]
        walk_sec = tscn.split('id="Animation_walk"')[1].split('id="Animation_attack"')[0]
        atk_sec = tscn.split('id="Animation_attack"')[1].split('id="Animation_attack_ranged"')[0]
        rng_sec = tscn.split('id="Animation_attack_ranged"')[1].split('id="AnimationLibrary_main"')[0]

        for label, sec in (("RESET", reset_sec), ("idle", idle_sec), ("walk", walk_sec), ("attack", atk_sec), ("attack_ranged", rng_sec)):
            self.assertIn('NodePath("Skeleton2D:scale")', sec, f"Missing Skeleton2D:scale in {label}")

        # Verify non-linear easing transitions are emitted
        self.assertIn("PackedFloat32Array(0.45, -2, 2, 0.45, 1)", idle_sec)
        self.assertIn("0.25", atk_sec)

        # Verify secondary head bob tracks exist WITHOUT head scale deformation (keeps face crisp)
        for label, sec in (("RESET", reset_sec), ("idle", idle_sec), ("walk", walk_sec)):
            self.assertIn("Bone_head:position", sec, f"Missing Bone_head:position in {label}")
            self.assertNotIn("Bone_head:scale", sec, f"Unexpected Bone_head:scale warp in {label}")

        # Verify single-segment walk cycle is snappy 0.50s bouncy trot with apex higher than contact
        self.assertIn("length = 0.50", walk_sec)
        m_walk_pos = re.search(r'Bone_torso:position"[\s\S]*?"values": \[([^\]]+)\]', walk_sec)
        self.assertIsNotNone(m_walk_pos)
        walk_ys = [float(m.group(1)) for m in re.finditer(r"Vector2\([^,]+,\s*([^)]+)\)", m_walk_pos.group(1))]
        self.assertEqual(len(walk_ys), 5)
        self.assertLess(walk_ys[0], walk_ys[1])

        # Verify single-segment fake knee-lift position & scale tracks exist and are symmetric
        for prop in ("Bone_leg_l:position", "Bone_leg_r:position", "Bone_leg_l:scale", "Bone_leg_r:scale"):
            self.assertIn(prop, walk_sec, f"Missing {prop} in walk")

        # Verify non-face-clipping back-pull -> forward-whip curve on single-segment arm_r
        m_arm_r = re.search(r'Bone_arm_r:rotation"[\s\S]*?"values": \[([^\]]+)\]', atk_sec)
        self.assertIsNotNone(m_arm_r)
        arm_vals = [float(x.strip()) for x in m_arm_r.group(1).split(",")]
        self.assertEqual(len(arm_vals), 7)
        self.assertGreater(arm_vals[2], 0.0)
        self.assertLess(arm_vals[4], -1.0)


if __name__ == "__main__":
    unittest.main()
