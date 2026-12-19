from __future__ import annotations

import io
from typing import Any

import cv2
import numpy as np
from PIL import Image

from .config import ACTION_PRESETS, ART_STYLE_PRESETS, BACKDROP_PRESETS, CAMERA_VIEW_PRESETS, DEFAULT_AI_MODEL
from .matting import matte_frame_bgr


def _has_meaningful_transparency(rgba: Image.Image) -> bool:
    alpha = np.array(rgba.getchannel("A"))
    transparent_ratio = float(np.mean(alpha < 240))
    opaque_ratio = float(np.mean(alpha > 20))
    return transparent_ratio > 0.08 and opaque_ratio > 0.02


def preprocess_reference(
    image_bytes: bytes,
    canvas_size: int = 1024,
    max_char_size: int = 512,
    top_ratio: float = 0.667,
    backdrop_key: str = "green",
    custom_bg_hex: str | None = None,
    auto_remove_bg: bool = True,
    matting_mode: str = "ai_only",
    ai_model: str = DEFAULT_AI_MODEL,
) -> tuple[bytes, dict[str, Any]]:
    """Prepare a character image for Flow / Veo I2V:
    1. Isolate character subject (respect existing alpha or run matting).
    2. Downscale only if larger than max_char_size (never upscale small sprites).
    3. Place horizontally centered, vertically biased (2/3 headroom above by default).
    4. Composite onto a flat high-contrast backdrop (green screen by default).
    """
    src = Image.open(io.BytesIO(image_bytes)).convert("RGBA")

    used_matting = "existing_alpha"
    if auto_remove_bg and not _has_meaningful_transparency(src):
        rgb = np.array(src.convert("RGB"))
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        rgba_matted, _, used_matting = matte_frame_bgr(
            bgr,
            mode=matting_mode,
            ai_model=ai_model,
            key_color="auto",
        )
        src = rgba_matted

    alpha = np.array(src.getchannel("A"))
    ys, xs = np.where(alpha > 15)
    if len(xs) == 0 or len(ys) == 0:
        # Fallback to full image if mask is empty
        crop = src
    else:
        crop = src.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))

    cw, ch = crop.size
    longest = max(cw, ch)
    scale = 1.0
    if longest > max_char_size and longest > 0:
        scale = max_char_size / float(longest)
        new_w = max(1, int(round(cw * scale)))
        new_h = max(1, int(round(ch * scale)))
        crop = crop.resize((new_w, new_h), Image.Resampling.LANCZOS)
    else:
        new_w, new_h = cw, ch

    if custom_bg_hex and custom_bg_hex.startswith("#") and len(custom_bg_hex) == 7:
        bg_hex = custom_bg_hex
    else:
        bg_hex = BACKDROP_PRESETS.get(backdrop_key, BACKDROP_PRESETS["green"])["hex"]

    canvas = Image.new("RGBA", (canvas_size, canvas_size), bg_hex)
    ox = (canvas_size - new_w) // 2
    remaining_y = max(0, canvas_size - new_h)
    oy = int(round(remaining_y * float(np.clip(top_ratio, 0.1, 0.9))))
    canvas.paste(crop, (ox, oy), crop)

    buf = io.BytesIO()
    canvas.convert("RGB").save(buf, format="PNG")

    meta = {
        "canvas_size": canvas_size,
        "char_original_size": [cw, ch],
        "char_placed_size": [new_w, new_h],
        "placement_xy": [ox, oy],
        "scale": round(scale, 4),
        "top_ratio": top_ratio,
        "backdrop_hex": bg_hex,
        "matting_used": used_matting,
    }
    return buf.getvalue(), meta


def build_prompt_bundle(
    action_type: str = "idle",
    custom_desc: str = "",
    backdrop_key: str = "green",
    loop_mode: str = "auto",
) -> dict[str, Any]:
    """Generate copy-ready Google Flow / Veo prompts tuned for 2D sprite extraction."""
    preset = ACTION_PRESETS.get(action_type, ACTION_PRESETS["idle"])
    backdrop_desc = BACKDROP_PRESETS.get(backdrop_key, BACKDROP_PRESETS["green"])["prompt_desc"]
    is_loop = preset["loop"] if loop_mode == "auto" else (loop_mode == "loop")

    is_vfx = bool(preset.get("is_vfx", False))
    action_text = custom_desc.strip() if custom_desc.strip() else preset["en"]
    loop_clause = (
        "Seamless looping animation returning smoothly to the exact starting state at the end."
        if is_loop
        else "Single complete action arc starting and ending cleanly inside the frame."
    )

    if is_vfx:
        flow_prompt = (
            f"2D stylized game VFX explosion and particle animation, {action_text}. "
            f"{loop_clause} "
            f"Centered inside the frame with generous empty margin on all four sides, never clipped by borders. "
            f"Locked static orthographic camera, zero camera shake, zero pan, no characters, no floor plane. "
            f"Placed against a {backdrop_desc}, flat 2D hand-drawn paper-cutout VFX style, bold crisp shapes."
        )
        flow_tips = [
            "在 Google Flow 中选择「Text to Video / Frames to Video」模式。",
            "特效建议使用「纯黑底 (#000000)」配合工作台步骤 2 的「特效黑底提 Alpha (vfx_luma)」，可保留火焰与烟雾半透明渐隐。",
            "导出时步骤 4 对齐方式建议选「角色/视觉中心居中 (center)」。",
        ]
    else:
        flow_prompt = (
            f"2D game character sprite animation, {action_text}. "
            f"{loop_clause} "
            f"Locked static orthographic camera, zero camera pan, zero zoom, zero shake. "
            f"Keep the entire full-body character strictly inside the frame with consistent proportions, line art, and colors from the reference image. "
            f"Place the character against a {backdrop_desc}, completely flat lighting with no floor shadows, no ground plane, no particles, and no motion blur."
        )
        flow_tips = [
            "在 Google Flow 中选择「Frames to Video / 帧生视频」模式。",
            f"首帧上传右侧预处理好的 1024×1024 {'绿幕' if backdrop_key == 'green' else '纯色'}参考图。",
        ]
        if is_loop:
            flow_tips.append("循环动作（待机/行走/奔跑）强烈建议把【同一张预处理参考图】同时设为「尾帧」，首尾会天然闭合！")
        else:
            flow_tips.append("单次动作（跳跃/攻击/受击）可仅传首帧，或首尾帧同图以保证收招回到站姿。")
        flow_tips.append("生成完成后下载 .mp4，拖入本工具「2. 拆帧与绿幕抠图」即可一键导出 Godot 序列帧与 .tres！")

    return {
        "action_type": action_type,
        "action_label": preset["label"],
        "is_loop": is_loop,
        "recommended_fps": preset["default_fps"],
        "flow_prompt": flow_prompt,
        "tips": flow_tips,
    }


def build_character_image_prompt(
    character_desc: str = "",
    art_style: str = "anime_cel",
    camera_view: str = "side_right",
    backdrop_key: str = "green",
    mode: str = "base_idle",
    pose_desc: str = "",
    rig_preset: str = "standard_8",
    use_reference: bool = False,
    include_weapon: bool = False,
) -> dict[str, Any]:
    """Generate copy-ready Google Flow Banana 3 prompts for 2D game character sprites."""
    if art_style == "match_ref":
        style_en = "strictly preserve the exact art style, line weight, shading, brush texture, and color palette of the attached reference image"
    else:
        style_en = ART_STYLE_PRESETS.get(art_style, ART_STYLE_PRESETS["anime_cel"])["en"]
    view_cfg = CAMERA_VIEW_PRESETS.get(camera_view, CAMERA_VIEW_PRESETS["side_right"])
    backdrop_desc = BACKDROP_PRESETS.get(backdrop_key, BACKDROP_PRESETS["green"])["prompt_desc"]
    char_text = character_desc.strip() or "a stylized fantasy adventurer knight with light armor and cape"

    if mode == "parts_sheet":
        if rig_preset == "simple_6":
            if camera_view == "front_facing":
                parts_list = (
                    "Row 1: (1) head with intact neck and collar base, "
                    "(2) complete unobstructed front torso without arms overlapping chest, "
                    "(3) complete left arm with hand, (4) complete right arm with hand; "
                    "Row 2: (5) left leg with boot, (6) right leg with boot"
                )
            else:
                parts_list = (
                    "Row 1: (1) head with hat/hair and intact collar base, "
                    "(2) complete unobstructed torso with chest straps and belt fully visible (no arms covering torso), "
                    "(3) detached back cape/cloak, (4) near-side whole arm with hand; "
                    "Row 2: (5) far-side whole arm with hand, (6) near-side leg with boot, (7) far-side leg with boot"
                )
        elif rig_preset == "detailed_10":
            if camera_view == "front_facing":
                parts_list = (
                    "Row 1: (1) head with intact neck/collar base, (2) complete unobstructed torso without arms covering chest, "
                    "(3) left upper arm, (4) left forearm with hand, (5) right upper arm, (6) right forearm with hand; "
                    "Row 2: (7) left thigh, (8) left shin/boot, (9) right thigh, (10) right shin/boot, (11) optional detached back cape"
                )
            else:
                parts_list = (
                    "Row 1: (1) head with hat/hair and intact collar base, "
                    "(2) complete unobstructed torso with chest, straps, and belt fully visible (no arms covering chest/waist), "
                    "(3) detached back cape/cloak, (4) near-side upper arm, (5) near-side forearm with hand; "
                    "Row 2: (6) far-side upper arm, (7) far-side forearm with hand, "
                    "(8) near-side thigh, (9) near-side shin/boot, (10) far-side thigh, (11) far-side shin/boot"
                )
        elif rig_preset == "dont_starve_swap":
            parts_list = (
                "Row 1: (1) bare character head without hat (head), (2) detached hat/helmet (swap_hat), "
                "(3) unobstructed base torso (torso), (4) detached armor/outfit front-piece (swap_body), "
                "(5) detached back accessory/scabbard (swap_back); "
                "Row 2: (6) fluffy tail (tail), (7) near-side arm, (8) far-side arm, "
                "(9) near-side leg with boot, (10) far-side leg with boot"
            )
        else:  # standard_8 (default)
            if camera_view == "front_facing":
                parts_list = (
                    "Row 1: (1) head with intact neck/collar base, "
                    "(2) complete unobstructed front torso without arms overlapping chest, "
                    "(3) left upper arm, (4) left forearm with hand, (5) right upper arm, (6) right forearm with hand; "
                    "Row 2: (7) left leg with boot, (8) right leg with boot, (9) optional detached back cape"
                )
            else:
                parts_list = (
                    "Row 1: (1) head with hat/hair and intact collar base, "
                    "(2) complete unobstructed torso with chest, straps, and belt fully visible (strictly NO arms covering chest or waist), "
                    "(3) detached back cape/cloak, (4) near-side upper arm, (5) near-side forearm with hand; "
                    "Row 2: (6) far-side upper arm, (7) far-side forearm with hand, "
                    "(8) near-side leg with boot, (9) far-side leg with boot"
                )

        if include_weapon:
            parts_list += ", and a detached handheld weapon placed separately with wide margin"

        if use_reference:
            desc_clause = f" ({character_desc.strip()})" if character_desc.strip() else ""
            lead = (
                f"Keep the exact same character design, proportions, face, hat, outfit, colors, shading, and ink outlines from the attached reference image{desc_clause}. "
                f"Deconstruct and disassemble this exact character into a 2D skeletal animation modular body-parts sprite sheet, Don't Starve / Spine 2D paper-cutout modular rig layout. "
            )
        else:
            lead = (
                f"2D skeletal animation modular body-parts sprite sheet of {char_text}, Don't Starve / Spine 2D paper-cutout modular rig layout. "
            )

        banana_prompt = (
            f"{lead}"
            f"{style_en}, {view_cfg['en']}. "
            f"Arrange each isolated piece neatly in two horizontal rows with wide empty background margins between every part: "
            f"{parts_list}. "
            f"Strictly identical pixel scale across all pieces so they reassemble into the original character cleanly. "
            f"Strictly zero overlapping or touching between any parts; paint rounded closed joint caps at neck base, shoulders, elbows, wrists, and hips so rotating joints never expose flat cut lines; "
            f"crisp closed dark outlines around every single piece, placed on a {backdrop_desc}. "
            f"Flat even studio lighting, strictly NO text, NO numbers, NO labels, NO arrows, NO grid lines, NO boxes, NO cast shadows."
        )
        tips = [
            "在 Google Flow / Gemini 中上传你的角色基准立绘作为参考图，再粘贴上方提示词即可直接生成互不遮挡的拆件平铺图。",
            "提示词已要求无手臂遮挡的完整躯干、相同像素比例、两排大间距排布及圆弧关节包边（Joint Cap），挥手时不再带动胸口衣摆。",
            "拿到图后回到第 6 页签，点「已拿到拆件图 → 切到平铺切片」（AI+纯色切片 + 仅平铺图连通域切片），切片后点「自动拼装站姿」即可。",
        ]
    elif mode == "icon_or_prop":
        banana_prompt = (
            f"Single isolated 2D game asset / UI icon of {char_text}. "
            f"{style_en}. "
            f"Centered neatly in the frame with generous empty margin around all edges, crisp closed dark outlines suitable for clean cutout. "
            f"Placed on a {backdrop_desc}, flat even lighting, strictly no floor shadow, no background scenery, no text, no letters, no watermark."
        )
        tips = [
            "适用于批量生成采集点立牌、组件/原料 128×128 图标、酒杯套件或武器侧视图。",
            "下载多张图片后可在步骤 5「立牌 / 图标批处理」中一键去背、统一 #3A2A1E 外描边并规范尺寸。",
        ]
    elif mode == "scene_concept":
        banana_prompt = (
            f"16:9 widescreen 40-degree top-down 2.5D gameplay scene concept art featuring {char_text}. "
            f"{style_en}. "
            f"Atmospheric moody enchanted forest or cozy dark-fairytale tavern workshop environment, glowing amber and frost-cyan brew puddles, dramatic warm lantern rim lighting, high combat readability, "
            f"strictly NO text, NO letters, NO UI words, NO watermark."
        )
        tips = [
            "适用于在 Google Flow (Banana 3) 直接生成 16:9 场景定调概念图（记得在 Flow 画幅选择 16:9）。",
            "出图后可切到第 7 页签「游戏槽位筛选 & 一键导入」，上传到「画风与场景定调」槽位与其他稿件大图对比。",
        ]
    elif mode == "keyframe_pose":
        pose_text = pose_desc.strip() or "mid-air upward jump pose with knees bent and arms raised"
        banana_prompt = (
            f"Keep the exact same character design, proportions, face, outfit, weapon, line art, and colors from the reference image. "
            f"Redraw the character in a new pose: {pose_text}. "
            f"Maintain {view_cfg['en']}, {style_en}. "
            f"Entire full body from head to shoes completely visible inside the frame with generous empty margin above and around, "
            f"placed against a {backdrop_desc}, flat even lighting, strictly no floor shadow, no ground plane, no aura, no particles, no text."
        )
        tips = [
            "在 Google Flow 中选择「Image / Banana 3」，上传你的基准角色立绘作为参考图。",
            "粘贴上方提示词即可生成动作关键帧（如起跳顶点、重击收招帧），保持人物画风一致。",
            "生成的图片可导入本工具下方进行「1024×1024 绿幕留白对齐」，再作为 Veo 首尾帧生视频。",
        ]
    else:
        banana_prompt = (
            f"Single 2D game character sprite concept art of {char_text}. "
            f"{style_en}, {view_cfg['en']}, balanced standing idle combat-ready pose. "
            f"Entire full body visible from head to feet with generous empty margin above the head and around the body, never cropped. "
            f"Crisp closed silhouette edges suitable for chroma-key cutout, placed on a {backdrop_desc}. "
            f"Flat even studio lighting, strictly no ground shadow, no floor reflection, no glowing aura, no particles, no text or UI."
        )
        tips = [
            "在 Google Flow 中选择「Image / Banana 3」，直接粘贴上方提示词生成基准角色立绘。",
            "如果角色本身包含大量绿色元素（绿发/绿衣），建议将右侧幕布颜色切换为「品红幕 (#FF00FF)」。",
            "出图后保存 PNG，直接上传到下方「角色立绘预处理」完成 2/3 上方留白，即可进 Veo 生动作视频。",
        ]

    return {
        "mode": mode,
        "art_style": art_style,
        "camera_view": camera_view,
        "backdrop_key": backdrop_key,
        "banana_prompt": banana_prompt,
        "tips": tips,
    }
