from __future__ import annotations

import io
import json
import math
import zipfile
from pathlib import Path
from typing import Any

from PIL import Image

from .matting import align_and_normalize_frames


def build_spritesheet(
    images: list[Image.Image],
    cell_size: tuple[int, int],
    columns: int = 0,
) -> tuple[Image.Image, int, int, list[dict[str, int]]]:
    """Pack uniform-size RGBA images into a grid spritesheet.

    Returns (sheet_image, cols, rows, rects).
    """
    n = len(images)
    if n == 0:
        raise ValueError("没有可导出的选中帧")

    cw, ch = cell_size
    cols = columns if columns > 0 else min(n, max(1, math.ceil(math.sqrt(n))))
    rows = math.ceil(n / cols)

    sheet = Image.new("RGBA", (cols * cw, rows * ch), (0, 0, 0, 0))
    rects: list[dict[str, int]] = []
    for idx, img in enumerate(images):
        c = idx % cols
        r = idx // cols
        x = c * cw
        y = r * ch
        sheet.paste(img, (x, y), img)
        rects.append({"index": idx, "col": c, "row": r, "x": x, "y": y, "w": cw, "h": ch})

    return sheet, cols, rows, rects


def generate_godot_spriteframes_tres(
    action_name: str,
    sheet_res_path: str,
    rects: list[dict[str, int]],
    fps: float = 10.0,
    loop: bool = True,
) -> str:
    """Generate a valid Godot 4 SpriteFrames (.tres) resource using AtlasTexture slices."""
    load_steps = len(rects) + 2
    lines: list[str] = [
        f'[gd_resource type="SpriteFrames" load_steps={load_steps} format=3]',
        "",
        f'[ext_resource type="Texture2D" path="{sheet_res_path}" id="1_sheet"]',
        "",
    ]

    for i, rect in enumerate(rects):
        lines.extend(
            [
                f'[sub_resource type="AtlasTexture" id="AtlasTexture_{i:03d}"]',
                'atlas = ExtResource("1_sheet")',
                f'region = Rect2({rect["x"]}, {rect["y"]}, {rect["w"]}, {rect["h"]})',
                "",
            ]
        )

    frame_entries = []
    for i in range(len(rects)):
        frame_entries.append(
            "{\n"
            '"duration": 1.0,\n'
            f'"texture": SubResource("AtlasTexture_{i:03d}")\n'
            "}"
        )

    loop_str = "true" if loop else "false"
    lines.extend(
        [
            "[resource]",
            "animations = [{",
            '"frames": [' + ", ".join(frame_entries) + "],",
            f'"loop": {loop_str},',
            f'"name": &"{action_name}",',
            f'"speed": {float(fps):.1f}',
            "}]",
            "",
        ]
    )
    return "\n".join(lines)


def _sync_files_to_godot(
    godot_project_dir: str,
    godot_res_dir: str,
    files: dict[str, bytes],
) -> list[str]:
    """Write exported asset bytes directly into a local Godot 4 project directory."""
    proj_root_str = (godot_project_dir or "").strip()
    if not proj_root_str:
        return []
    proj_root = Path(proj_root_str).resolve()
    if not proj_root.exists() or not proj_root.is_dir():
        raise ValueError(f"本地 Godot 工程目录不存在: {proj_root}")

    rel_sub = godot_res_dir.strip()
    if rel_sub.startswith("res://"):
        rel_sub = rel_sub[6:]
    rel_sub = rel_sub.strip("/\\")
    dest_dir = (proj_root / rel_sub).resolve() if rel_sub else proj_root
    if proj_root not in dest_dir.parents and dest_dir != proj_root:
        raise ValueError("非法的 Godot 资源目录路径")
    dest_dir.mkdir(parents=True, exist_ok=True)

    written: list[str] = []
    for rel_name, content in files.items():
        target = (dest_dir / rel_name).resolve()
        if dest_dir not in target.parents:
            raise ValueError(f"非法导出子路径: {rel_name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        written.append(str(target))
    return written


def export_action_bundle(
    frame_paths: list[Path],
    out_zip_path: Path,
    action_name: str = "idle",
    fps: float = 10.0,
    loop: bool = True,
    align_mode: str = "bottom_center",
    padding: int = 16,
    columns: int = 0,
    godot_res_dir: str = "res://assets/sprites",
    godot_project_dir: str = "",
) -> dict[str, Any]:
    """Export PNG sequence + Sprite Sheet + Godot 4 .tres + Unity/UE metadata.json into a ZIP."""
    aligned_imgs, cell_size = align_and_normalize_frames(
        frame_paths,
        align_mode=align_mode,
        padding=padding,
    )
    sheet, cols, rows, rects = build_spritesheet(aligned_imgs, cell_size, columns=columns)

    safe_action = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in action_name.strip()) or "action"
    sheet_filename = f"{safe_action}_spritesheet.png"
    res_dir = godot_res_dir.rstrip("/")
    sheet_res_path = f"{res_dir}/{sheet_filename}"

    tres_text = generate_godot_spriteframes_tres(
        action_name=safe_action,
        sheet_res_path=sheet_res_path,
        rects=rects,
        fps=fps,
        loop=loop,
    )

    pivot_godot = [0.5, 1.0] if align_mode == "bottom_center" else [0.5, 0.5]
    pivot_unity = [0.5, 0.0] if align_mode == "bottom_center" else [0.5, 0.5]

    sheet_w, sheet_h = sheet.size
    unity_sprites = []
    for r in rects:
        # Unity TextureImporter rect uses bottom-left origin
        unity_y = sheet_h - (r["y"] + r["h"])
        unity_sprites.append(
            {
                "name": f"{safe_action}_{r['index']:03d}",
                "rect_top_left": {"x": r["x"], "y": r["y"], "w": r["w"], "h": r["h"]},
                "rect_unity_bottom_left": {"x": r["x"], "y": unity_y, "w": r["w"], "h": r["h"]},
                "pivot": {"x": pivot_unity[0], "y": pivot_unity[1]},
            }
        )

    metadata = {
        "action": safe_action,
        "fps": fps,
        "loop": loop,
        "frame_count": len(aligned_imgs),
        "cell_size": {"width": cell_size[0], "height": cell_size[1]},
        "spritesheet": {
            "file": sheet_filename,
            "width": sheet_w,
            "height": sheet_h,
            "columns": cols,
            "rows": rows,
        },
        "align_mode": align_mode,
        "godot": {
            "tres_file": f"{safe_action}.tres",
            "expected_sheet_res_path": sheet_res_path,
            "pivot_offset_hint": "AnimatedSprite2D -> centered=true, or offset=(0, -cell_height/2) for bottom-center feet",
            "pivot_normalized": pivot_godot,
        },
        "unity": {
            "sprite_mode": "Multiple",
            "grid_cell_size": {"x": cell_size[0], "y": cell_size[1]},
            "pivot_normalized": {"x": pivot_unity[0], "y": pivot_unity[1]},
            "sprites": unity_sprites,
        },
        "unreal_paper2d": {
            "tile_width": cell_size[0],
            "tile_height": cell_size[1],
            "columns": cols,
            "rows": rows,
            "fps": fps,
        },
        "frames": rects,
    }

    godot_readme = (
        f"Godot 4 导入说明 ({safe_action})\n"
        f"====================================\n"
        f"1. 将 `{sheet_filename}` 和 `{safe_action}.tres` 放入 Godot 项目的 `{res_dir}/` 目录。\n"
        f"   (如果你放到了别的目录，只需用文本编辑器打开 `{safe_action}.tres`，修改第 3 行的 `path=\"res://...\"` 即可。)\n"
        f"2. 在场景中添加 `AnimatedSprite2D` 节点，在右侧属性栏 `Sprite Frames` 中加载 `{safe_action}.tres`。\n"
        f"3. 若希望角色坐标原点在脚底（配合 align_mode=bottom_center），将 `AnimatedSprite2D` 的 `offset.y` 设为 `-{cell_size[1] / 2:.1f}`。\n"
        f"4. `frames/` 目录内同时提供了独立透明 PNG 序列，可直接拖入 Godot SpriteFrames 编辑器或 Unity / UE Paper2D。\n"
    )

    out_zip_path.parent.mkdir(parents=True, exist_ok=True)
    sheet_buf = io.BytesIO()
    sheet.save(sheet_buf, format="PNG")
    sheet_bytes = sheet_buf.getvalue()
    tres_bytes = tres_text.encode("utf-8")
    meta_bytes = json.dumps(metadata, ensure_ascii=False, indent=2).encode("utf-8")
    readme_bytes = godot_readme.encode("utf-8")

    with zipfile.ZipFile(out_zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(sheet_filename, sheet_bytes)
        zf.writestr(f"{safe_action}.tres", tres_bytes)
        zf.writestr("metadata.json", meta_bytes)
        zf.writestr("GODOT_IMPORT_README.txt", readme_bytes)
        for idx, img in enumerate(aligned_imgs):
            fbuf = io.BytesIO()
            img.save(fbuf, format="PNG")
            zf.writestr(f"frames/{safe_action}_{idx:03d}.png", fbuf.getvalue())

    written = _sync_files_to_godot(
        godot_project_dir,
        godot_res_dir,
        {
            sheet_filename: sheet_bytes,
            f"{safe_action}.tres": tres_bytes,
        },
    )
    metadata["written_to_godot"] = written
    return metadata


def export_multi_action_bundle(
    actions_spec: list[dict[str, Any]],
    out_zip_path: Path,
    character_name: str = "character",
    align_mode: str = "bottom_center",
    padding: int = 16,
    columns: int = 0,
    godot_res_dir: str = "res://assets/sprites",
    godot_project_dir: str = "",
) -> dict[str, Any]:
    """Pack multiple actions into one unified spritesheet + multi-animation .tres + MultiMesh JSON."""
    all_paths: list[Path] = []
    for item in actions_spec:
        all_paths.extend(item["frame_paths"])
    if not all_paths:
        raise ValueError("没有可合并导出的动作帧")

    # First compute uniform cell size across every frame of every action
    aligned_all, cell_size = align_and_normalize_frames(
        all_paths,
        align_mode=align_mode,
        padding=padding,
    )
    sheet, cols, rows, rects = build_spritesheet(aligned_all, cell_size, columns=columns)

    safe_char = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in character_name.strip()) or "character"
    sheet_filename = f"{safe_char}_atlas.png"
    res_dir = godot_res_dir.rstrip("/")
    sheet_res_path = f"{res_dir}/{sheet_filename}"

    load_steps = len(rects) + 2
    lines: list[str] = [
        f'[gd_resource type="SpriteFrames" load_steps={load_steps} format=3]',
        "",
        f'[ext_resource type="Texture2D" path="{sheet_res_path}" id="1_atlas"]',
        "",
    ]
    for i, rect in enumerate(rects):
        lines.extend(
            [
                f'[sub_resource type="AtlasTexture" id="AtlasTexture_{i:03d}"]',
                'atlas = ExtResource("1_atlas")',
                f'region = Rect2({rect["x"]}, {rect["y"]}, {rect["w"]}, {rect["h"]})',
                "",
            ]
        )

    anim_blocks: list[str] = []
    animations_meta: dict[str, Any] = {}
    cursor = 0
    for item in actions_spec:
        act_name = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in item["name"].strip()) or "anim"
        cnt = len(item["frame_paths"])
        fps = float(item.get("fps", 10.0))
        loop = bool(item.get("loop", True))
        frame_entries = []
        for idx in range(cursor, cursor + cnt):
            frame_entries.append(
                "{\n"
                '"duration": 1.0,\n'
                f'"texture": SubResource("AtlasTexture_{idx:03d}")\n'
                "}"
            )
        anim_blocks.append(
            "{\n"
            '"frames": [' + ", ".join(frame_entries) + "],\n"
            f'"loop": {"true" if loop else "false"},\n'
            f'"name": &"{act_name}",\n'
            f'"speed": {fps:.1f}\n'
            "}"
        )
        animations_meta[act_name] = {
            "start_frame": cursor,
            "end_frame": cursor + cnt - 1,
            "frame_count": cnt,
            "fps": fps,
            "loop": loop,
        }
        cursor += cnt

    lines.extend(["[resource]", "animations = [" + ", ".join(anim_blocks) + "]", ""])
    tres_text = "\n".join(lines)

    multimesh_atlas = {
        "character": safe_char,
        "atlas_file": sheet_filename,
        "atlas_res_path": sheet_res_path,
        "atlas_size": {"width": sheet.width, "height": sheet.height},
        "cell_size": {"width": cell_size[0], "height": cell_size[1]},
        "columns": cols,
        "rows": rows,
        "total_frames": len(rects),
        "align_mode": align_mode,
        "animations": animations_meta,
    }

    sheet_buf = io.BytesIO()
    sheet.save(sheet_buf, format="PNG")
    sheet_bytes = sheet_buf.getvalue()
    tres_bytes = tres_text.encode("utf-8")
    mm_bytes = json.dumps(multimesh_atlas, ensure_ascii=False, indent=2).encode("utf-8")

    out_zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(sheet_filename, sheet_bytes)
        zf.writestr(f"{safe_char}.tres", tres_bytes)
        zf.writestr(f"{safe_char}_multimesh_atlas.json", mm_bytes)

    written = _sync_files_to_godot(
        godot_project_dir,
        godot_res_dir,
        {
            sheet_filename: sheet_bytes,
            f"{safe_char}.tres": tres_bytes,
            f"{safe_char}_multimesh_atlas.json": mm_bytes,
        },
    )
    multimesh_atlas["written_to_godot"] = written
    return multimesh_atlas


def _classify_bone_role(name: str, is_root: bool, facing: str = "side_right") -> str:
    n = name.lower().strip()
    if is_root or "torso" in n or "pelvis" in n or n == "root":
        return "root"
    if "chest" in n or "spine" in n:
        return "chest"
    if "head" in n:
        return "head"
    if "tail" in n:
        return "tail"
    if "hat" in n or "helmet" in n:
        return "hat"
    if "weapon" in n or "sword" in n or "gun" in n:
        return "weapon"
    if "cape" in n or "cloak" in n or "scabbard" in n:
        return "cape"
    if "leg_l" in n or "thigh_l" in n:
        return "leg_l_lower" if ("lower" in n or "calf" in n or "shin" in n) else "leg_l_upper"
    if "leg_r" in n or "thigh_r" in n:
        return "leg_r_lower" if ("lower" in n or "calf" in n or "shin" in n) else "leg_r_upper"
    if "arm_front" in n or "hand_front" in n:
        return "arm_front_lower" if ("lower" in n or "forearm" in n) else "arm_front_upper"
    if "arm_back" in n:
        return "arm_back_lower" if ("lower" in n or "forearm" in n) else "arm_back_upper"
    if "arm_l" in n:
        is_lower = ("lower" in n or "forearm" in n)
        if facing == "side_left":
            return "arm_front_lower" if is_lower else "arm_front_upper"
        return "arm_back_lower" if is_lower else "arm_back_upper"
    if "arm_r" in n:
        is_lower = ("lower" in n or "forearm" in n)
        return "arm_front_lower" if is_lower else "arm_front_upper"
    return "other"


def _compute_bone_length_and_angle(
    node_world: tuple[float, float],
    children_worlds: list[tuple[float, float]],
    role: str,
    part_dims: tuple[float, float, float, float] | None = None,
    explicit_tip: tuple[float, float] | None = None,
) -> tuple[float, float]:
    """Compute sensible Godot 4 Bone2D length and bone_angle (radians)."""
    if explicit_tip is not None:
        dx = float(explicit_tip[0]) - float(node_world[0])
        dy = float(explicit_tip[1]) - float(node_world[1])
        return max(8.0, math.hypot(dx, dy)), math.atan2(dy, dx)

    if len(children_worlds) == 1:
        dx = float(children_worlds[0][0]) - float(node_world[0])
        dy = float(children_worlds[0][1]) - float(node_world[1])
        dist = math.hypot(dx, dy)
        if dist >= 4.0:
            return dist, math.atan2(dy, dx)

    if part_dims is not None:
        pw, ph, piv_x, piv_y = part_dims
        if role in ("root", "chest"):
            return max(18.0, ph * 0.42), -math.pi / 2.0
        if role == "head":
            dx = pw * 0.5 - piv_x
            dy = -max(18.0, piv_y * 0.72)
            return max(16.0, math.hypot(dx, dy)), math.atan2(dy, dx)
        dx = pw * 0.5 - piv_x
        dy = max(16.0, ph - piv_y - 4.0)
        return max(14.0, math.hypot(dx, dy)), math.atan2(dy, dx)

    if role in ("root", "chest", "head"):
        return 32.0, -math.pi / 2.0
    return 28.0, math.pi / 2.0


def _format_transitions(times: list[float], transitions: list[float] | None) -> str:
    if transitions is None or len(transitions) != len(times):
        return ", ".join("1" for _ in times)
    out: list[str] = []
    for tr in transitions:
        s = f"{float(tr):.2f}".rstrip("0").rstrip(".")
        if s in ("", "-0"):
            s = "0"
        out.append(s)
    return ", ".join(out)


def _format_float_anim_track(
    track_idx: int,
    node_prop_path: str,
    times: list[float],
    values: list[float],
    transitions: list[float] | None = None,
) -> list[str]:
    t_str = ", ".join(f"{t:.3f}".rstrip("0").rstrip(".") if t != 0 else "0" for t in times)
    tr_str = _format_transitions(times, transitions)
    v_str = ", ".join(f"{v:.4f}" for v in values)
    return [
        f'tracks/{track_idx}/type = "value"',
        f'tracks/{track_idx}/imported = false',
        f'tracks/{track_idx}/enabled = true',
        f'tracks/{track_idx}/path = NodePath("{node_prop_path}")',
        f'tracks/{track_idx}/interp = 1',
        f'tracks/{track_idx}/loop_wrap = true',
        f'tracks/{track_idx}/keys = {{',
        f'"times": PackedFloat32Array({t_str}),',
        f'"transitions": PackedFloat32Array({tr_str}),',
        f'"update": 0,',
        f'"values": [{v_str}]',
        '}',
    ]


def _format_vec2_anim_track(
    track_idx: int,
    node_prop_path: str,
    times: list[float],
    values: list[tuple[float, float]],
    transitions: list[float] | None = None,
) -> list[str]:
    t_str = ", ".join(f"{t:.3f}".rstrip("0").rstrip(".") if t != 0 else "0" for t in times)
    tr_str = _format_transitions(times, transitions)
    v_str = ", ".join(f"Vector2({vx:.2f}, {vy:.2f})" for vx, vy in values)
    return [
        f'tracks/{track_idx}/type = "value"',
        f'tracks/{track_idx}/imported = false',
        f'tracks/{track_idx}/enabled = true',
        f'tracks/{track_idx}/path = NodePath("{node_prop_path}")',
        f'tracks/{track_idx}/interp = 1',
        f'tracks/{track_idx}/loop_wrap = true',
        f'tracks/{track_idx}/keys = {{',
        f'"times": PackedFloat32Array({t_str}),',
        f'"transitions": PackedFloat32Array({tr_str}),',
        f'"update": 0,',
        f'"values": [{v_str}]',
        '}',
    ]


def _generate_rig_animation_subresources(
    bone_records: list[dict[str, Any]],
    facing: str = "side_right",
    char_height: float = 400.0,
    is_skinned_mesh: bool = False,
    id_suffix: str = "",
) -> tuple[list[str], int]:
    """Generate Godot 4 Animation sub-resources (RESET, idle, walk, attack, attack_ranged) and AnimationLibrary."""
    dir_sign = -1.0 if facing == "side_left" else 1.0
    is_cardinal_fb = facing in ("front", "back")
    h_ref = max(60.0, float(char_height or 400.0))
    sfx = f"_{id_suffix}" if id_suffix else ""
    lib_id = f"AnimationLibrary_{id_suffix}" if id_suffix else "AnimationLibrary_main"
    has_lower_legs = any(br["role"] in ("leg_l_lower", "leg_r_lower") for br in bone_records)
    has_lower_arms = any(br["role"] in ("arm_front_lower", "arm_back_lower") for br in bone_records)
    scale_paths = ["Skeleton2D:scale", "Polygon2D:scale"] if is_skinned_mesh else ["Skeleton2D:scale"]
    lines: list[str] = []

    # 1. RESET
    lines.extend([
        f'[sub_resource type="Animation" id="Animation_RESET{sfx}"]',
        'length = 0.001',
    ])
    t_idx = 0
    for sp_path in scale_paths:
        lines.extend(_format_vec2_anim_track(t_idx, sp_path, [0.0], [(1.0, 1.0)]))
        t_idx += 1
    for br in bone_records:
        role = br["role"]
        if br["is_root"]:
            rx, ry = br["rel_pos"]
            lines.extend(_format_vec2_anim_track(t_idx, f'{br["scene_path"]}:position', [0.0], [(rx, ry)]))
            t_idx += 1
        elif role == "head":
            rx, ry = br["rel_pos"]
            lines.extend(_format_vec2_anim_track(t_idx, f'{br["scene_path"]}:position', [0.0], [(rx, ry)]))
            t_idx += 1
        elif role in ("leg_l_upper", "leg_r_upper") and not has_lower_legs and not is_skinned_mesh:
            rx, ry = br["rel_pos"]
            lines.extend(_format_vec2_anim_track(t_idx, f'{br["scene_path"]}:position', [0.0], [(rx, ry)]))
            t_idx += 1
            lines.extend(_format_vec2_anim_track(t_idx, f'{br["scene_path"]}:scale', [0.0], [(1.0, 1.0)]))
            t_idx += 1
        lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', [0.0], [0.0]))
        t_idx += 1
    lines.append("")

    # 2. idle (1.0s loop — asymmetric breathing squash-stretch + secondary head bob/squash)
    lines.extend([
        f'[sub_resource type="Animation" id="Animation_idle{sfx}"]',
        'resource_name = "idle"',
        'length = 1.0',
        'loop_mode = 1',
    ])
    t_idx = 0
    idle_t = [0.0, 0.24, 0.56, 0.80, 1.0]
    idle_tr = [0.45, -2.0, 2.0, 0.45, 1.0]
    idle_smooth_tr = [-2.0, -2.0, -2.0, -2.0, 1.0]
    idle_scale = [(0.985, 1.018), (1.005, 0.996), (1.030, 0.970), (1.005, 0.996), (0.985, 1.018)]
    for sp_path in scale_paths:
        lines.extend(_format_vec2_anim_track(t_idx, sp_path, idle_t, idle_scale, idle_tr))
        t_idx += 1
    for br in bone_records:
        role = br["role"]
        if br["is_root"]:
            rx, ry = br["rel_pos"]
            lines.extend(
                _format_vec2_anim_track(
                    t_idx,
                    f'{br["scene_path"]}:position',
                    idle_t,
                    [
                        (rx, ry - 0.008 * h_ref),
                        (rx, ry - 0.002 * h_ref),
                        (rx, ry + 0.006 * h_ref),
                        (rx, ry - 0.002 * h_ref),
                        (rx, ry - 0.008 * h_ref),
                    ],
                    idle_tr,
                )
            )
            t_idx += 1
            r_idle = (
                [-0.016, 0.0, 0.016, 0.0, -0.016]
                if is_cardinal_fb
                else [-0.012 * dir_sign, 0.006 * dir_sign, 0.020 * dir_sign, 0.006 * dir_sign, -0.012 * dir_sign]
            )
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', idle_t, r_idle, idle_tr))
            t_idx += 1
        elif role == "chest":
            c_idle = (
                [0.016, 0.0, -0.016, 0.0, 0.016]
                if is_cardinal_fb
                else [0.016 * dir_sign, -0.008 * dir_sign, -0.028 * dir_sign, -0.008 * dir_sign, 0.016 * dir_sign]
            )
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', idle_t, c_idle, idle_tr))
            t_idx += 1
        elif role == "head":
            rx, ry = br["rel_pos"]
            lines.extend(
                _format_vec2_anim_track(
                    t_idx,
                    f'{br["scene_path"]}:position',
                    idle_t,
                    [
                        (rx, ry - 0.006 * h_ref),
                        (rx, ry),
                        (rx, ry + 0.007 * h_ref),
                        (rx, ry),
                        (rx, ry - 0.006 * h_ref),
                    ],
                    idle_smooth_tr,
                )
            )
            t_idx += 1
            h_idle = (
                [-0.020, -0.026, 0.020, 0.026, -0.020]
                if is_cardinal_fb
                else [-0.022 * dir_sign, -0.028 * dir_sign, 0.028 * dir_sign, 0.036 * dir_sign, -0.022 * dir_sign]
            )
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', idle_t, h_idle, idle_smooth_tr))
            t_idx += 1
        elif role in ("arm_front_upper", "arm_back_upper"):
            if not has_lower_arms and not is_cardinal_fb:
                bias = (-0.08 if "front" in role else 0.06) * dir_sign
                sway = (0.06 if "front" in role else -0.05) * dir_sign
                vals = [bias - sway * 0.6, bias + sway * 0.2, bias + sway, bias + sway * 0.3, bias - sway * 0.6]
            else:
                s = 1.0 if "front" in role else (-1.0 if is_cardinal_fb else -0.8)
                vals = [-0.07 * s, 0.02 * s, 0.07 * s, 0.02 * s, -0.07 * s]
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', idle_t, vals, idle_smooth_tr))
            t_idx += 1
        elif role in ("arm_front_lower", "arm_back_lower"):
            if is_cardinal_fb:
                s = 1.0 if "front" in role else -1.0
                vals = [-0.04 * s, 0.04 * s, 0.09 * s, 0.04 * s, -0.04 * s]
            else:
                vals = (
                    [-0.06 * dir_sign, -0.12 * dir_sign, -0.16 * dir_sign, -0.10 * dir_sign, -0.06 * dir_sign]
                    if is_skinned_mesh
                    else [-0.10 * dir_sign, -0.16 * dir_sign, -0.22 * dir_sign, -0.14 * dir_sign, -0.10 * dir_sign]
                )
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', idle_t, vals, idle_smooth_tr))
            t_idx += 1
        elif role in ("cape", "tail"):
            amp = 0.20 if role == "tail" else 0.14
            vals = [-amp * 0.45 * dir_sign, -amp * 0.25 * dir_sign, amp * 0.75 * dir_sign, amp * 0.90 * dir_sign, -amp * 0.45 * dir_sign]
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', idle_t, vals, idle_smooth_tr))
            t_idx += 1
    lines.append("")

    # 3. walk (0.50s bouncy Cult of the Lamb trot + fake knee-lift on single-segment legs)
    lines.extend([
        f'[sub_resource type="Animation" id="Animation_walk{sfx}"]',
        'resource_name = "walk"',
        'length = 0.50',
        'loop_mode = 1',
    ])
    t_idx = 0
    walk_t = [0.0, 0.125, 0.25, 0.375, 0.50]
    bounce_tr = [2.2, 0.45, 2.2, 0.45, 1.0]
    smooth_tr = [-2.0, -2.0, -2.0, -2.0, 1.0]
    walk_scale = [(0.965, 1.038), (1.045, 0.955), (0.965, 1.038), (1.045, 0.955), (0.965, 1.038)]
    for sp_path in scale_paths:
        lines.extend(_format_vec2_anim_track(t_idx, sp_path, walk_t, walk_scale, bounce_tr))
        t_idx += 1
    bounce = (-0.038 if is_cardinal_fb else -0.032) * h_ref
    contact_dy = 0.003 * h_ref
    for br in bone_records:
        role = br["role"]
        if br["is_root"]:
            rx, ry = br["rel_pos"]
            lines.extend(
                _format_vec2_anim_track(
                    t_idx,
                    f'{br["scene_path"]}:position',
                    walk_t,
                    [(rx, ry + bounce), (rx, ry + contact_dy), (rx, ry + bounce), (rx, ry + contact_dy), (rx, ry + bounce)],
                    bounce_tr,
                )
            )
            t_idx += 1
            r_vals = (
                [-0.075, 0.0, 0.075, 0.0, -0.075]
                if is_cardinal_fb
                else [0.035 * dir_sign, 0.075 * dir_sign, 0.035 * dir_sign, 0.075 * dir_sign, 0.035 * dir_sign]
            )
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', walk_t, r_vals, smooth_tr))
            t_idx += 1
        elif role == "chest":
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', walk_t, [0.025 * dir_sign, -0.02 * dir_sign, 0.025 * dir_sign, -0.02 * dir_sign, 0.025 * dir_sign], smooth_tr))
            t_idx += 1
        elif role == "head":
            rx, ry = br["rel_pos"]
            lines.extend(
                _format_vec2_anim_track(
                    t_idx,
                    f'{br["scene_path"]}:position',
                    walk_t,
                    [
                        (rx, ry - 0.008 * h_ref),
                        (rx, ry + 0.009 * h_ref),
                        (rx, ry - 0.008 * h_ref),
                        (rx, ry + 0.009 * h_ref),
                        (rx, ry - 0.008 * h_ref),
                    ],
                    smooth_tr,
                )
            )
            t_idx += 1
            h_vals = [0.05, -0.015, -0.05, 0.015, 0.05] if is_cardinal_fb else [-0.045 * dir_sign, 0.025 * dir_sign, -0.045 * dir_sign, 0.025 * dir_sign, -0.045 * dir_sign]
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', walk_t, h_vals, smooth_tr))
            t_idx += 1
        elif role == "leg_l_upper":
            if is_cardinal_fb:
                vals = [-0.20, 0.0, 0.20, 0.0, -0.20]
            elif is_skinned_mesh:
                vals = [0.0, 0.20 * dir_sign, -0.04 * dir_sign, -0.22 * dir_sign, 0.0]
            elif not has_lower_legs:
                rx, ry = br["rel_pos"]
                lines.extend(
                    _format_vec2_anim_track(
                        t_idx,
                        f'{br["scene_path"]}:position',
                        walk_t,
                        [(rx, ry), (rx, ry - 0.006 * h_ref), (rx, ry - 0.022 * h_ref), (rx, ry), (rx, ry)],
                        smooth_tr,
                    )
                )
                t_idx += 1
                lines.extend(
                    _format_vec2_anim_track(
                        t_idx,
                        f'{br["scene_path"]}:scale',
                        walk_t,
                        [(1.0, 1.0), (1.01, 0.97), (1.02, 0.92), (1.0, 1.0), (1.0, 1.0)],
                        smooth_tr,
                    )
                )
                t_idx += 1
                vals = [0.03 * dir_sign, 0.36 * dir_sign, -0.07 * dir_sign, -0.38 * dir_sign, 0.03 * dir_sign]
            else:
                vals = [0.0, 0.28 * dir_sign, -0.06 * dir_sign, -0.30 * dir_sign, 0.0]
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', walk_t, vals, smooth_tr))
            t_idx += 1
        elif role == "leg_l_lower":
            vals = (
                [0.03 * dir_sign, 0.12 * dir_sign, 0.26 * dir_sign, 0.04 * dir_sign, 0.03 * dir_sign]
                if is_skinned_mesh
                else [0.04 * dir_sign, 0.18 * dir_sign, 0.46 * dir_sign, 0.06 * dir_sign, 0.04 * dir_sign]
            )
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', walk_t, vals, smooth_tr))
            t_idx += 1
        elif role == "leg_r_upper":
            if is_cardinal_fb:
                vals = [0.20, 0.0, -0.20, 0.0, 0.20]
            elif is_skinned_mesh:
                vals = [-0.04 * dir_sign, -0.22 * dir_sign, 0.0, 0.20 * dir_sign, -0.04 * dir_sign]
            elif not has_lower_legs:
                rx, ry = br["rel_pos"]
                lines.extend(
                    _format_vec2_anim_track(
                        t_idx,
                        f'{br["scene_path"]}:position',
                        walk_t,
                        [(rx, ry - 0.022 * h_ref), (rx, ry), (rx, ry), (rx, ry - 0.006 * h_ref), (rx, ry - 0.022 * h_ref)],
                        smooth_tr,
                    )
                )
                t_idx += 1
                lines.extend(
                    _format_vec2_anim_track(
                        t_idx,
                        f'{br["scene_path"]}:scale',
                        walk_t,
                        [(1.02, 0.92), (1.0, 1.0), (1.0, 1.0), (1.01, 0.97), (1.02, 0.92)],
                        smooth_tr,
                    )
                )
                t_idx += 1
                vals = [-0.07 * dir_sign, -0.38 * dir_sign, 0.03 * dir_sign, 0.36 * dir_sign, -0.07 * dir_sign]
            else:
                vals = [-0.06 * dir_sign, -0.30 * dir_sign, 0.0, 0.28 * dir_sign, -0.06 * dir_sign]
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', walk_t, vals, smooth_tr))
            t_idx += 1
        elif role == "leg_r_lower":
            vals = (
                [0.26 * dir_sign, 0.04 * dir_sign, 0.03 * dir_sign, 0.12 * dir_sign, 0.26 * dir_sign]
                if is_skinned_mesh
                else [0.46 * dir_sign, 0.06 * dir_sign, 0.04 * dir_sign, 0.18 * dir_sign, 0.46 * dir_sign]
            )
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', walk_t, vals, smooth_tr))
            t_idx += 1
        elif role == "arm_front_upper":
            if is_cardinal_fb:
                vals = [0.20, 0.0, -0.20, 0.0, 0.20]
            elif is_skinned_mesh:
                vals = [0.0, -0.20 * dir_sign, 0.0, 0.18 * dir_sign, 0.0]
            elif not has_lower_arms:
                vals = [-0.06 * dir_sign, -0.44 * dir_sign, -0.06 * dir_sign, 0.36 * dir_sign, -0.06 * dir_sign]
            else:
                vals = [0.0, -0.32 * dir_sign, 0.0, 0.30 * dir_sign, 0.0]
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', walk_t, vals, smooth_tr))
            t_idx += 1
        elif role == "arm_front_lower":
            vals = (
                [-0.22 * dir_sign, -0.40 * dir_sign, -0.14 * dir_sign, -0.06 * dir_sign, -0.22 * dir_sign]
                if is_skinned_mesh
                else [-0.36 * dir_sign, -0.68 * dir_sign, -0.24 * dir_sign, -0.10 * dir_sign, -0.36 * dir_sign]
            )
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', walk_t, vals, smooth_tr))
            t_idx += 1
        elif role == "arm_back_upper":
            if is_cardinal_fb:
                vals = [-0.20, 0.0, 0.20, 0.0, -0.20]
            elif is_skinned_mesh:
                vals = [0.0, 0.18 * dir_sign, 0.0, -0.20 * dir_sign, 0.0]
            elif not has_lower_arms:
                vals = [-0.06 * dir_sign, 0.36 * dir_sign, -0.06 * dir_sign, -0.44 * dir_sign, -0.06 * dir_sign]
            else:
                vals = [0.0, 0.30 * dir_sign, 0.0, -0.32 * dir_sign, 0.0]
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', walk_t, vals, smooth_tr))
            t_idx += 1
        elif role == "arm_back_lower":
            vals = (
                [-0.14 * dir_sign, -0.06 * dir_sign, -0.22 * dir_sign, -0.40 * dir_sign, -0.14 * dir_sign]
                if is_skinned_mesh
                else [-0.24 * dir_sign, -0.10 * dir_sign, -0.36 * dir_sign, -0.68 * dir_sign, -0.24 * dir_sign]
            )
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', walk_t, vals, smooth_tr))
            t_idx += 1
        elif role in ("cape", "tail"):
            vals = (
                [0.16 * dir_sign, -0.09 * dir_sign, 0.16 * dir_sign, -0.09 * dir_sign, 0.16 * dir_sign]
                if is_skinned_mesh
                else [0.22 * dir_sign, -0.12 * dir_sign, 0.22 * dir_sign, -0.12 * dir_sign, 0.22 * dir_sign]
            )
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', walk_t, vals, smooth_tr))
            t_idx += 1
    lines.append("")

    # 4. attack (0.64s one-shot melee: squash windup -> snap whip cleave -> hitstop squash -> grounded lunge)
    lines.extend([
        f'[sub_resource type="Animation" id="Animation_attack{sfx}"]',
        'resource_name = "attack"',
        'length = 0.64',
        'loop_mode = 0',
    ])
    t_idx = 0
    atk_t = [0.0, 0.10, 0.18, 0.23, 0.29, 0.40, 0.64]
    atk_tr = [0.5, 0.4, 0.25, 0.35, 0.45, 0.45, 1.0]
    atk_scale = [(1.0, 1.0), (1.055, 0.945), (1.08, 0.92), (0.94, 1.06), (1.09, 0.92), (1.04, 0.96), (1.0, 1.0)]
    for sp_path in scale_paths:
        lines.extend(_format_vec2_anim_track(t_idx, sp_path, atk_t, atk_scale, atk_tr))
        t_idx += 1
    front_leg_up = "leg_l_upper" if facing == "side_left" else "leg_r_upper"
    front_leg_low = "leg_l_lower" if facing == "side_left" else "leg_r_lower"
    back_leg_up = "leg_r_upper" if facing == "side_left" else "leg_l_upper"
    back_leg_low = "leg_r_lower" if facing == "side_left" else "leg_l_lower"
    for br in bone_records:
        role = br["role"]
        if br["is_root"]:
            rx, ry = br["rel_pos"]
            if is_cardinal_fb:
                # Front/back attack: centered wind-up rise -> heavy downward slam dip -> recover (no sideways lunge)
                dy_lift = -0.022 * h_ref if not is_skinned_mesh else -0.014 * h_ref
                dy_slam = 0.040 * h_ref if not is_skinned_mesh else 0.026 * h_ref
                pos_vals = [
                    (rx, ry),
                    (rx, ry + dy_lift * 0.6),
                    (rx, ry + dy_lift),
                    (rx, ry + dy_slam * 0.7),
                    (rx, ry + dy_slam),
                    (rx, ry + dy_slam * 0.75),
                    (rx, ry),
                ]
                rot_vals = [0.0, -0.05, -0.08, 0.06, 0.09, 0.05, 0.0]
            elif is_skinned_mesh:
                pos_vals = [
                    (rx, ry),
                    (rx - 0.010 * h_ref * dir_sign, ry + 0.008 * h_ref),
                    (rx - 0.020 * h_ref * dir_sign, ry + 0.016 * h_ref),
                    (rx + 0.018 * h_ref * dir_sign, ry + 0.022 * h_ref),
                    (rx + 0.042 * h_ref * dir_sign, ry + 0.028 * h_ref),
                    (rx + 0.036 * h_ref * dir_sign, ry + 0.024 * h_ref),
                    (rx, ry),
                ]
                rot_vals = [0.0, -0.05 * dir_sign, -0.09 * dir_sign, 0.05 * dir_sign, 0.13 * dir_sign, 0.10 * dir_sign, 0.0]
            else:
                pos_vals = [
                    (rx, ry),
                    (rx - 0.014 * h_ref * dir_sign, ry + 0.012 * h_ref),
                    (rx - 0.028 * h_ref * dir_sign, ry + 0.024 * h_ref),
                    (rx + 0.024 * h_ref * dir_sign, ry + 0.032 * h_ref),
                    (rx + 0.060 * h_ref * dir_sign, ry + 0.044 * h_ref),
                    (rx + 0.052 * h_ref * dir_sign, ry + 0.038 * h_ref),
                    (rx, ry),
                ]
                rot_vals = [0.0, -0.06 * dir_sign, -0.12 * dir_sign, 0.07 * dir_sign, 0.17 * dir_sign, 0.14 * dir_sign, 0.0]
            lines.extend(_format_vec2_anim_track(t_idx, f'{br["scene_path"]}:position', atk_t, pos_vals, atk_tr))
            t_idx += 1
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', atk_t, rot_vals, atk_tr))
            t_idx += 1
        elif role == "chest":
            if is_cardinal_fb:
                vals = [0.0, -0.06, -0.10, 0.08, 0.12, 0.08, 0.0]
            else:
                vals = (
                    [0.0, -0.05 * dir_sign, -0.10 * dir_sign, 0.07 * dir_sign, 0.15 * dir_sign, 0.12 * dir_sign, 0.0]
                    if is_skinned_mesh
                    else [0.0, -0.06 * dir_sign, -0.12 * dir_sign, 0.09 * dir_sign, 0.18 * dir_sign, 0.15 * dir_sign, 0.0]
                )
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', atk_t, vals, atk_tr))
            t_idx += 1
        elif role == "head":
            if is_cardinal_fb:
                vals = [0.0, 0.04, 0.07, -0.05, -0.09, -0.06, 0.0]
            else:
                vals = (
                    [0.0, 0.04 * dir_sign, 0.08 * dir_sign, -0.04 * dir_sign, -0.12 * dir_sign, -0.10 * dir_sign, 0.0]
                    if is_skinned_mesh
                    else [0.0, 0.05 * dir_sign, 0.10 * dir_sign, -0.05 * dir_sign, -0.15 * dir_sign, -0.12 * dir_sign, 0.0]
                )
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', atk_t, vals, atk_tr))
            t_idx += 1
        elif role == "arm_front_upper":
            if is_cardinal_fb:
                # Raise weapon arm overhead then sweep across torso
                vals = [0.0, -1.05, -2.25, -0.60, 0.65, 0.40, 0.0] if not is_skinned_mesh else [0.0, -0.60, -1.15, -0.35, 0.35, 0.20, 0.0]
            elif not has_lower_arms and not is_skinned_mesh:
                # Single-segment arm: pull back behind hip -> whip forward (no face clipping)
                vals = [0.0, 0.55 * dir_sign, 0.88 * dir_sign, -0.35 * dir_sign, -1.30 * dir_sign, -1.05 * dir_sign, 0.0]
            else:
                vals = (
                    [0.0, -0.60 * dir_sign, -1.25 * dir_sign, -0.78 * dir_sign, -0.28 * dir_sign, -0.18 * dir_sign, 0.0]
                    if is_skinned_mesh
                    else [0.0, -1.15 * dir_sign, -2.85 * dir_sign, -1.80 * dir_sign, -1.05 * dir_sign, -0.50 * dir_sign, 0.0]
                )
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', atk_t, vals, atk_tr))
            t_idx += 1
        elif role == "arm_front_lower":
            if is_cardinal_fb:
                vals = [0.0, -0.70, -0.95, -0.35, 0.20, -0.10, 0.0] if not is_skinned_mesh else [0.0, -0.45, -0.65, -0.25, 0.12, -0.08, 0.0]
            else:
                vals = (
                    [0.0, -0.62 * dir_sign, -0.78 * dir_sign, -0.48 * dir_sign, -0.04 * dir_sign, -0.32 * dir_sign, 0.0]
                    if is_skinned_mesh
                    else [0.0, -1.15 * dir_sign, -1.10 * dir_sign, -0.82 * dir_sign, -0.05 * dir_sign, -0.56 * dir_sign, 0.0]
                )
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', atk_t, vals, atk_tr))
            t_idx += 1
        elif role == "arm_back_upper":
            if is_cardinal_fb:
                vals = [0.0, 0.28, 0.45, 0.15, -0.20, -0.10, 0.0] if not is_skinned_mesh else [0.0, 0.16, 0.28, 0.10, -0.12, -0.06, 0.0]
            elif not has_lower_arms and not is_skinned_mesh:
                vals = [0.0, -0.45 * dir_sign, -0.65 * dir_sign, 0.25 * dir_sign, 0.65 * dir_sign, 0.50 * dir_sign, 0.0]
            else:
                vals = (
                    [0.0, -0.12 * dir_sign, -0.22 * dir_sign, 0.15 * dir_sign, 0.36 * dir_sign, 0.30 * dir_sign, 0.0]
                    if is_skinned_mesh
                    else [0.0, -0.25 * dir_sign, -0.45 * dir_sign, 0.25 * dir_sign, 0.68 * dir_sign, 0.56 * dir_sign, 0.0]
                )
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', atk_t, vals, atk_tr))
            t_idx += 1
        elif role == "arm_back_lower":
            if is_cardinal_fb:
                vals = [0.0, 0.22, 0.35, 0.10, -0.15, -0.08, 0.0]
            else:
                vals = (
                    [0.0, -0.36 * dir_sign, -0.58 * dir_sign, -0.24 * dir_sign, -0.10 * dir_sign, -0.30 * dir_sign, 0.0]
                    if is_skinned_mesh
                    else [0.0, -0.70 * dir_sign, -1.05 * dir_sign, -0.45 * dir_sign, -0.20 * dir_sign, -0.55 * dir_sign, 0.0]
                )
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', atk_t, vals, atk_tr))
            t_idx += 1
        elif role == front_leg_up:
            if is_cardinal_fb:
                # Symmetric braced stance instead of sideways scissor lunge
                vals = [0.0, 0.05, 0.08, -0.12, -0.16, -0.10, 0.0]
            elif not has_lower_legs and not is_skinned_mesh:
                vals = [0.0, -0.12 * dir_sign, -0.22 * dir_sign, -0.40 * dir_sign, -0.52 * dir_sign, -0.46 * dir_sign, 0.0]
            else:
                vals = (
                    [0.0, -0.08 * dir_sign, -0.14 * dir_sign, -0.26 * dir_sign, -0.34 * dir_sign, -0.30 * dir_sign, 0.0]
                    if is_skinned_mesh
                    else [0.0, -0.14 * dir_sign, -0.24 * dir_sign, -0.44 * dir_sign, -0.56 * dir_sign, -0.50 * dir_sign, 0.0]
                )
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', atk_t, vals, atk_tr))
            t_idx += 1
        elif role == front_leg_low:
            if is_cardinal_fb:
                vals = [0.0, -0.04, -0.06, 0.08, 0.12, 0.08, 0.0]
            else:
                vals = (
                    [0.0, 0.14 * dir_sign, 0.22 * dir_sign, 0.26 * dir_sign, 0.30 * dir_sign, 0.28 * dir_sign, 0.0]
                    if is_skinned_mesh
                    else [0.0, 0.22 * dir_sign, 0.36 * dir_sign, 0.42 * dir_sign, 0.48 * dir_sign, 0.44 * dir_sign, 0.0]
                )
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', atk_t, vals, atk_tr))
            t_idx += 1
        elif role == back_leg_up:
            if is_cardinal_fb:
                vals = [0.0, -0.05, -0.08, 0.12, 0.16, 0.10, 0.0]
            elif not has_lower_legs and not is_skinned_mesh:
                vals = [0.0, 0.12 * dir_sign, 0.20 * dir_sign, 0.32 * dir_sign, 0.40 * dir_sign, 0.34 * dir_sign, 0.0]
            else:
                vals = (
                    [0.0, 0.08 * dir_sign, 0.14 * dir_sign, 0.18 * dir_sign, 0.22 * dir_sign, 0.20 * dir_sign, 0.0]
                    if is_skinned_mesh
                    else [0.0, 0.12 * dir_sign, 0.20 * dir_sign, 0.25 * dir_sign, 0.30 * dir_sign, 0.28 * dir_sign, 0.0]
                )
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', atk_t, vals, atk_tr))
            t_idx += 1
        elif role == back_leg_low:
            if is_cardinal_fb:
                vals = [0.0, 0.04, 0.06, -0.08, -0.12, -0.08, 0.0]
            else:
                vals = (
                    [0.0, 0.10 * dir_sign, 0.16 * dir_sign, 0.10 * dir_sign, 0.08 * dir_sign, 0.10 * dir_sign, 0.0]
                    if is_skinned_mesh
                    else [0.0, 0.16 * dir_sign, 0.26 * dir_sign, 0.14 * dir_sign, 0.10 * dir_sign, 0.12 * dir_sign, 0.0]
                )
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', atk_t, vals, atk_tr))
            t_idx += 1
        elif role in ("cape", "tail"):
            vals = (
                [0.0, -0.08 * dir_sign, -0.16 * dir_sign, 0.26 * dir_sign, 0.44 * dir_sign, 0.36 * dir_sign, 0.0]
                if is_skinned_mesh
                else [0.0, -0.18 * dir_sign, -0.34 * dir_sign, 0.40 * dir_sign, 0.72 * dir_sign, 0.58 * dir_sign, 0.0]
            )
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', atk_t, vals, atk_tr))
            t_idx += 1
    lines.append("")

    # 5. attack_ranged (0.42s one-shot ranged recoil: raise weapon -> fire squash kickback -> recover)
    lines.extend([
        f'[sub_resource type="Animation" id="Animation_attack_ranged{sfx}"]',
        'resource_name = "attack_ranged"',
        'length = 0.42',
        'loop_mode = 0',
    ])
    t_idx = 0
    rng_t = [0.0, 0.07, 0.13, 0.24, 0.42]
    rng_tr = [0.45, 0.25, 0.45, 0.45, 1.0]
    rng_scale = [(1.0, 1.0), (0.975, 1.025), (1.065, 0.935), (0.99, 1.01), (1.0, 1.0)]
    for sp_path in scale_paths:
        lines.extend(_format_vec2_anim_track(t_idx, sp_path, rng_t, rng_scale, rng_tr))
        t_idx += 1
    for br in bone_records:
        role = br["role"]
        if br["is_root"]:
            rx, ry = br["rel_pos"]
            pos_vals = (
                [(rx, ry), (rx, ry - 0.006 * h_ref), (rx, ry + 0.016 * h_ref), (rx, ry + 0.006 * h_ref), (rx, ry)]
                if is_cardinal_fb else
                [(rx, ry), (rx + 0.010 * h_ref * dir_sign, ry + 0.004 * h_ref), (rx - 0.038 * h_ref * dir_sign, ry + 0.014 * h_ref), (rx - 0.016 * h_ref * dir_sign, ry + 0.006 * h_ref), (rx, ry)]
            )
            rot_vals = [0.0, -0.02, 0.04, 0.015, 0.0] if is_cardinal_fb else [0.0, 0.03 * dir_sign, -0.10 * dir_sign, -0.04 * dir_sign, 0.0]
            lines.extend(_format_vec2_anim_track(t_idx, f'{br["scene_path"]}:position', rng_t, pos_vals, rng_tr))
            t_idx += 1
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', rng_t, rot_vals, rng_tr))
            t_idx += 1
        elif role == "chest":
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', rng_t, [0.0, 0.04 * dir_sign, -0.10 * dir_sign, -0.04 * dir_sign, 0.0], rng_tr))
            t_idx += 1
        elif role == "head":
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', rng_t, [0.0, -0.03 * dir_sign, 0.08 * dir_sign, 0.03 * dir_sign, 0.0], rng_tr))
            t_idx += 1
        elif role == "arm_front_upper":
            aim_a = -0.65 if is_cardinal_fb else -1.22
            kick_a = -0.98 if is_cardinal_fb else -1.58
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', rng_t, [0.0, aim_a * dir_sign, kick_a * dir_sign, (aim_a - 0.12) * dir_sign, 0.0], rng_tr))
            t_idx += 1
        elif role == "arm_front_lower":
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', rng_t, [0.0, -0.18 * dir_sign, -0.45 * dir_sign, -0.22 * dir_sign, 0.0], rng_tr))
            t_idx += 1
        elif role == "arm_back_upper":
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', rng_t, [0.0, -0.55 * dir_sign, -0.78 * dir_sign, -0.48 * dir_sign, 0.0], rng_tr))
            t_idx += 1
        elif role == "arm_back_lower":
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', rng_t, [0.0, -0.42 * dir_sign, -0.60 * dir_sign, -0.35 * dir_sign, 0.0], rng_tr))
            t_idx += 1
        elif role == front_leg_up:
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', rng_t, [0.0, -0.08 * dir_sign, -0.18 * dir_sign, -0.10 * dir_sign, 0.0], rng_tr))
            t_idx += 1
        elif role == back_leg_up:
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', rng_t, [0.0, 0.10 * dir_sign, 0.24 * dir_sign, 0.14 * dir_sign, 0.0], rng_tr))
            t_idx += 1
        elif role in ("cape", "tail"):
            lines.extend(_format_float_anim_track(t_idx, f'{br["scene_path"]}:rotation', rng_t, [0.0, 0.08 * dir_sign, -0.38 * dir_sign, -0.16 * dir_sign, 0.0], rng_tr))
            t_idx += 1
    lines.append("")

    # 6. AnimationLibrary
    lines.extend([
        f'[sub_resource type="AnimationLibrary" id="{lib_id}"]',
        '_data = {',
        f'&"RESET": SubResource("Animation_RESET{sfx}"),',
        f'&"attack": SubResource("Animation_attack{sfx}"),',
        f'&"attack_ranged": SubResource("Animation_attack_ranged{sfx}"),',
        f'&"idle": SubResource("Animation_idle{sfx}"),',
        f'&"walk": SubResource("Animation_walk{sfx}")',
        '}',
        "",
    ])
    return lines, 6


def _build_skeleton_view_block(
    parent_node: str,
    skel_parent_rel: str,
    parts_meta: list[dict[str, Any]],
    slots_meta: list[dict[str, Any]],
    part_ext_id: dict[str, str],
    *,
    facing: str = "side_right",
    include_animations: bool = True,
    id_suffix: str = "",
) -> tuple[list[str], list[str], int]:
    """Build Skeleton2D + Bone2D + Sprite2D + Marker2D + AnimationPlayer node/subresource lines for one view."""
    if parts_meta:
        lefts = [float(p.get("pos_x", 0.0)) - float(p.get("pivot_x", float(p["width"]) / 2.0)) for p in parts_meta]
        tops = [float(p.get("pos_y", 0.0)) - float(p.get("pivot_y", float(p["height"]) / 2.0)) for p in parts_meta]
        rights = [l + float(p["width"]) for l, p in zip(lefts, parts_meta)]
        bottoms = [t + float(p["height"]) for t, p in zip(tops, parts_meta)]
        origin_x = (min(lefts) + max(rights)) * 0.5
        origin_y = max(bottoms)
        char_height = max(60.0, max(bottoms) - min(tops))
    else:
        origin_x, origin_y = 0.0, 0.0
        char_height = 400.0

    by_id = {p["id"]: p for p in parts_meta}
    children_map: dict[str, list[dict[str, Any]]] = {}
    roots: list[dict[str, Any]] = []
    for p in parts_meta:
        pid = p.get("parent_id") or ""
        if pid and pid in by_id and pid != p["id"]:
            children_map.setdefault(pid, []).append(p)
        else:
            roots.append(p)

    skel_name = "Skeleton2D"
    skel_node_path = f"{skel_parent_rel}/{skel_name}" if skel_parent_rel != "." else skel_name
    node_lines: list[str] = [
        f'[node name="{skel_name}" type="Skeleton2D" parent="{parent_node}"]',
        "",
    ]

    bone_records: list[dict[str, Any]] = []
    visited: set[str] = set()

    def _emit_bone(part: dict[str, Any], parent_node_path: str, anim_parent_path: str, parent_world: tuple[float, float], is_root_node: bool) -> None:
        pid = part["id"]
        if pid in visited:
            return
        visited.add(pid)

        safe_name = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in part["name"]) or pid
        bone_name = f"Bone_{safe_name}"
        wx = float(part.get("pos_x", 0.0)) - origin_x
        wy = float(part.get("pos_y", 0.0)) - origin_y
        rel_x = wx - parent_world[0]
        rel_y = wy - parent_world[1]
        pw = float(part["width"])
        ph = float(part["height"])
        piv_x = float(part.get("pivot_x", pw / 2.0))
        piv_y = float(part.get("pivot_y", ph / 2.0))
        off_x = pw / 2.0 - piv_x
        off_y = ph / 2.0 - piv_y
        z_idx = int(part.get("z_index", 0))
        rest_rad = math.radians(float(part.get("rest_rot_deg", 0.0) or 0.0))
        sym = str(part.get("symbol") or "").strip()

        children = [ch for ch in children_map.get(pid, []) if ch["id"] not in visited]
        child_worlds = [(float(ch.get("pos_x", 0.0)) - origin_x, float(ch.get("pos_y", 0.0)) - origin_y) for ch in children]
        role = _classify_bone_role(part["name"], is_root_node, facing=facing)
        b_len, b_ang = _compute_bone_length_and_angle(
            (wx, wy),
            child_worlds,
            role,
            part_dims=(pw, ph, piv_x, piv_y),
        )

        cur_bone_path = f"{parent_node_path}/{bone_name}"
        cur_anim_path = f"{anim_parent_path}/{bone_name}"
        bone_records.append(
            {
                "scene_path": cur_anim_path,
                "name": part["name"],
                "role": role,
                "is_root": is_root_node,
                "rel_pos": (rel_x, rel_y),
            }
        )

        sprite_lines = [
            f'[node name="Sprite_{safe_name}" type="Sprite2D" parent="{cur_bone_path}"]',
        ]
        if abs(rest_rad) > 1e-5:
            sprite_lines.append(f'rotation = {rest_rad:.4f}')
        sprite_lines.extend(
            [
                f'z_index = {z_idx}',
                f'texture = ExtResource("{part_ext_id[pid]}")',
                f'offset = Vector2({off_x:.1f}, {off_y:.1f})',
            ]
        )
        if sym:
            sprite_lines.append(f'metadata/symbol = "{sym}"')
        sprite_lines.append("")

        node_lines.extend(
            [
                f'[node name="{bone_name}" type="Bone2D" parent="{parent_node_path}"]',
                f'position = Vector2({rel_x:.1f}, {rel_y:.1f})',
                f'rest = Transform2D(1, 0, 0, 1, {rel_x:.1f}, {rel_y:.1f})',
                'auto_calculate_length_and_angle = false',
                f'length = {b_len:.1f}',
                f'bone_angle = {b_ang:.4f}',
                "",
                *sprite_lines,
            ]
        )

        for sl in slots_meta:
            if sl.get("parent_id") == pid:
                slot_name = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in sl["name"])
                sx = (float(sl.get("pos_x", part.get("pos_x", 0.0))) - origin_x) - wx
                sy = (float(sl.get("pos_y", part.get("pos_y", 0.0))) - origin_y) - wy
                node_lines.extend(
                    [
                        f'[node name="{slot_name}" type="Marker2D" parent="{cur_bone_path}"]',
                        f'position = Vector2({sx:.1f}, {sy:.1f})',
                        "",
                    ]
                )

        for ch in children:
            _emit_bone(ch, cur_bone_path, cur_anim_path, (wx, wy), False)

    for r in roots:
        _emit_bone(r, skel_node_path, "Skeleton2D", (0.0, 0.0), True)

    for p in parts_meta:
        if p["id"] not in visited:
            _emit_bone(p, skel_node_path, "Skeleton2D", (0.0, 0.0), True)

    for sl in slots_meta:
        if not sl.get("parent_id") or sl.get("parent_id") not in by_id:
            slot_name = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in sl["name"])
            sx = float(sl.get("pos_x", 0.0)) - origin_x
            sy = float(sl.get("pos_y", 0.0)) - origin_y
            node_lines.extend(
                [
                    f'[node name="{slot_name}" type="Marker2D" parent="{skel_node_path}"]',
                    f'position = Vector2({sx:.1f}, {sy:.1f})',
                    "",
                ]
            )

    sub_lines: list[str] = []
    num_sub_resources = 0
    lib_id = f"AnimationLibrary_{id_suffix}" if id_suffix else "AnimationLibrary_main"
    if include_animations and bone_records:
        sub_lines, num_sub_resources = _generate_rig_animation_subresources(
            bone_records,
            facing=facing,
            char_height=char_height,
            is_skinned_mesh=False,
            id_suffix=id_suffix,
        )
        node_lines.extend(
            [
                f'[node name="AnimationPlayer" type="AnimationPlayer" parent="{parent_node}"]',
                'libraries = {',
                f'&"": SubResource("{lib_id}")',
                '}',
                'autoplay = "idle"',
                "",
            ]
        )
    else:
        node_lines.extend([f'[node name="AnimationPlayer" type="AnimationPlayer" parent="{parent_node}"]', ""])

    return node_lines, sub_lines, num_sub_resources


def generate_godot_skeleton2d_tscn(
    character_name: str,
    parts_meta: list[dict[str, Any]],
    slots_meta: list[dict[str, Any]],
    godot_res_dir: str = "res://assets/rigs",
    facing: str = "side_right",
    include_animations: bool = True,
) -> str:
    """Generate a valid Godot 4 Skeleton2D + Bone2D + Sprite2D + Marker2D + AnimationPlayer .tscn file."""
    safe_char = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in character_name.strip()) or "Character"
    res_dir = godot_res_dir.rstrip("/")

    ext_lines: list[str] = []
    part_ext_id: dict[str, str] = {}
    for idx, part in enumerate(parts_meta, start=1):
        ext_id = f"{idx}_{part['id']}"
        part_ext_id[part["id"]] = ext_id
        ext_lines.append(f'[ext_resource type="Texture2D" path="{res_dir}/parts/{part["file"]}" id="{ext_id}"]')

    view_nodes, sub_lines, num_sub_resources = _build_skeleton_view_block(
        ".",
        ".",
        parts_meta,
        slots_meta,
        part_ext_id,
        facing=facing,
        include_animations=include_animations,
        id_suffix="",
    )
    node_lines = [f'[node name="{safe_char}Rig" type="Node2D"]', "", *view_nodes]
    load_steps = len(ext_lines) + num_sub_resources + 1
    return "\n".join([f'[gd_scene load_steps={load_steps} format=3]', "", *ext_lines, "", *sub_lines, *node_lines])


def generate_paperdoll_controller_gd(
    character_name: str,
    res_dir: str = "res://assets/rigs",
) -> str:
    """Generate a Godot 4 Don't-Starve-style PaperDoll controller script (OverrideSymbol + 3-View Facing + Z-Order + Face Expressions + Counter-Flip + Aim)."""
    clean_res = res_dir.rstrip("/")
    return f'''extends Node2D
## {character_name} - Don't Starve style 3-View PaperDoll + OverrideSymbol controller (auto-generated by SpriteFlow Studio)

@export var builds_dir: String = "{clean_res}/builds"
@export var paper_flip_enabled: bool = true
@export var paper_flip_duration: float = 0.08
## 朝向 -> symbol -> z_index，按需在 Inspector 里覆盖（如酒桶 back、尾巴 tail、主手武器 weapon）
@export var z_order_table: Dictionary = {{
\t"front": {{
\t\t"tail": -3,
\t\t"swap_back": -2,
\t\t"torso": 0,
\t\t"swap_body": 1,
\t\t"head": 2,
\t\t"swap_face": 3,
\t\t"face": 3,
\t\t"swap_hat": 4,
\t\t"swap_weapon": 5,
\t\t"swap_offhand": 2,
\t}},
\t"side": {{
\t\t"tail": -2,
\t\t"swap_back": -1,
\t\t"torso": 0,
\t\t"swap_body": 1,
\t\t"head": 2,
\t\t"swap_face": 3,
\t\t"face": 3,
\t\t"swap_hat": 4,
\t\t"swap_weapon": 5,
\t\t"swap_offhand": -1,
\t}},
\t"back": {{
\t\t"swap_weapon": -2,
\t\t"swap_offhand": -2,
\t\t"swap_face": -3,
\t\t"face": -3,
\t\t"torso": 0,
\t\t"swap_body": 1,
\t\t"head": 2,
\t\t"swap_hat": 3,
\t\t"swap_back": 4,
\t\t"tail": 5,
\t}},
}}
## 水平翻转时保持不镜像的 symbol（如带文字/徽章的盾牌、酒壶或单边装饰）
@export var counter_flip_symbols: PackedStringArray = PackedStringArray()
## 独立表情贴图映射：表情名 -> Texture2D（作用于 symbol == "face" 的节点）
@export var face_expressions: Dictionary = {{}}

var current_view: String = "side"
var current_flip_h: bool = false
var current_action: String = "idle"
var active_build_id: String = ""

var _view_nodes: Dictionary = {{}}
var _view_anims: Dictionary = {{}}
var _view_face_anims: Dictionary = {{}}
var _symbol_sprites: Dictionary = {{}} # key: "view:symbol" -> Array[Sprite2D]
var _default_sprite_state: Dictionary = {{}} # sprite_id -> {{texture, offset, scale, rotation, visible, z_index}}
var _aim_bones: Dictionary = {{}} # view -> Array[Bone2D]
var _flip_tween: Tween = null


func _ready() -> void:
\t_index_hierarchy()
\t_apply_initial_view()


func _index_hierarchy() -> void:
\t_view_nodes.clear()
\t_view_anims.clear()
\t_view_face_anims.clear()
\t_symbol_sprites.clear()
\t_default_sprite_state.clear()
\t_aim_bones.clear()

\tfor v_key in ["front", "side", "back"]:
\t\tvar vn := get_node_or_null("Facing_" + v_key) as Node2D
\t\tif vn != null:
\t\t\t_view_nodes[v_key] = vn
\t\t\tvar ap := vn.get_node_or_null("AnimationPlayer") as AnimationPlayer
\t\t\tif ap != null:
\t\t\t\t_view_anims[v_key] = ap
\t\t\tvar fap := vn.get_node_or_null("FaceAnimPlayer") as AnimationPlayer
\t\t\tif fap != null:
\t\t\t\t_view_face_anims[v_key] = fap
\t\t\t_scan_view_node(v_key, vn)

\t# Fallback for single-view Skeleton2D scenes
\tif _view_nodes.is_empty():
\t\tvar ap_single := get_node_or_null("AnimationPlayer") as AnimationPlayer
\t\tif ap_single != null:
\t\t\t_view_anims["side"] = ap_single
\t\tvar fap_single := get_node_or_null("FaceAnimPlayer") as AnimationPlayer
\t\tif fap_single != null:
\t\t\t_view_face_anims["side"] = fap_single
\t\t_view_nodes["side"] = self
\t\t_scan_view_node("side", self)


func _scan_view_node(view_key: String, root_node: Node) -> void:
\tvar stack: Array[Node] = [root_node]
\twhile not stack.is_empty():
\t\tvar n: Node = stack.pop_back()
\t\tif n is Sprite2D:
\t\t\tvar sp := n as Sprite2D
\t\t\t_default_sprite_state[sp.get_instance_id()] = {{
\t\t\t\t"texture": sp.texture,
\t\t\t\t"offset": sp.offset,
\t\t\t\t"scale": sp.scale,
\t\t\t\t"rotation": sp.rotation,
\t\t\t\t"visible": sp.visible,
\t\t\t\t"z_index": sp.z_index,
\t\t\t}}
\t\t\tif sp.has_meta("symbol"):
\t\t\t\tvar sym := str(sp.get_meta("symbol")).strip_edges()
\t\t\t\tif not sym.is_empty():
\t\t\t\t\tvar k := "%s:%s" % [view_key, sym]
\t\t\t\t\tvar arr: Array = _symbol_sprites.get(k, [])
\t\t\t\t\tarr.append(sp)
\t\t\t\t\t_symbol_sprites[k] = arr
\t\telif n is Bone2D:
\t\t\tvar bname := n.name.to_lower()
\t\t\tif "arm_front" in bname or "arm_r" in bname:
\t\t\t\tvar barr: Array = _aim_bones.get(view_key, [])
\t\t\t\tbarr.append(n)
\t\t\t\t_aim_bones[view_key] = barr
\t\tfor ch in n.get_children():
\t\t\tstack.append(ch)


func _apply_initial_view() -> void:
\tfor k in _view_nodes:
\t\tvar vn := _view_nodes[k] as Node2D
\t\tif vn != null and vn.visible:
\t\t\tcurrent_view = k
\t\t\tbreak
\tif not _view_nodes.has(current_view) and not _view_nodes.is_empty():
\t\tcurrent_view = str(_view_nodes.keys()[0])
\tset_facing_name(current_view, false)


func set_facing_vector(dir: Vector2) -> void:
\tif dir.length_squared() < 0.0001:
\t\treturn
\tvar target_view := current_view
\tvar target_flip := current_flip_h
\tif absf(dir.y) > absf(dir.x) * 1.15:
\t\tif dir.y < 0.0 and _view_nodes.has("back"):
\t\t\ttarget_view = "back"
\t\t\ttarget_flip = false
\t\telif dir.y >= 0.0 and _view_nodes.has("front"):
\t\t\ttarget_view = "front"
\t\t\ttarget_flip = false
\t\telif _view_nodes.has("side"):
\t\t\ttarget_view = "side"
\t\t\ttarget_flip = dir.x < 0.0
\telse:
\t\tif _view_nodes.has("side"):
\t\t\ttarget_view = "side"
\t\ttarget_flip = dir.x < 0.0
\tset_facing_name(target_view, target_flip)


func set_facing_name(view_name: String, flip_h: bool = false) -> void:
\tvar resolved := view_name if _view_nodes.has(view_name) else current_view
\tvar view_changed := resolved != current_view
\tvar flip_changed := flip_h != current_flip_h
\tcurrent_view = resolved
\tcurrent_flip_h = flip_h

\tfor k in _view_nodes:
\t\tvar vn := _view_nodes[k] as Node2D
\t\tif vn != self:
\t\t\tvn.visible = (k == current_view)

\tvar active_node := _view_nodes.get(current_view, self) as Node2D
\tif active_node != null:
\t\tvar target_sx := -1.0 if flip_h else 1.0
\t\tif paper_flip_enabled and (view_changed or flip_changed):
\t\t\tif _flip_tween != null and _flip_tween.is_valid():
\t\t\t\t_flip_tween.kill()
\t\t\tactive_node.scale.x = 0.25 * target_sx
\t\t\t_flip_tween = create_tween()
\t\t\t_flip_tween.tween_property(active_node, "scale:x", target_sx, paper_flip_duration)
\t\telse:
\t\t\tactive_node.scale.x = target_sx

\t_update_z_order(current_view)
\t_apply_counter_flip(current_view, current_flip_h)

\tif view_changed and not current_action.is_empty():
\t\tplay_action(current_action)


func _update_z_order(view_name: String) -> void:
\tvar zmap: Dictionary = z_order_table.get(view_name, {{}})
\tif zmap.is_empty():
\t\treturn
\tfor sym_key in zmap:
\t\tvar k := "%s:%s" % [view_name, str(sym_key)]
\t\tif not _symbol_sprites.has(k):
\t\t\tcontinue
\t\tvar target_z := int(zmap[sym_key])
\t\tfor sp in _symbol_sprites[k]:
\t\t\tif sp is Sprite2D:
\t\t\t\t(sp as Sprite2D).z_as_relative = true
\t\t\t\t(sp as Sprite2D).z_index = target_z


func _apply_counter_flip(view_name: String, flip_h: bool) -> void:
\tif counter_flip_symbols.is_empty():
\t\treturn
\tfor sym in counter_flip_symbols:
\t\tvar k := "%s:%s" % [view_name, sym]
\t\tif not _symbol_sprites.has(k):
\t\t\tcontinue
\t\tfor sp in _symbol_sprites[k]:
\t\t\tif sp is Sprite2D:
\t\t\t\t(sp as Sprite2D).flip_h = flip_h


func play_action(action_name: String) -> void:
\tcurrent_action = action_name
\tvar ap := _view_anims.get(current_view) as AnimationPlayer
\tif ap == null:
\t\treturn
\tif ap.has_animation(action_name) and ap.current_animation != action_name:
\t\tap.play(action_name)


func set_face_expression(expr_name: String) -> void:
\tvar fap := _view_face_anims.get(current_view) as AnimationPlayer
\tif fap != null and fap.has_animation(expr_name):
\t\tfap.play(expr_name)
\tif face_expressions.has(expr_name):
\t\tvar tex := face_expressions[expr_name] as Texture2D
\t\tif tex != null:
\t\t\toverride_symbol("swap_face", tex)
\t\t\toverride_symbol("face", tex)


func reset_face_expression() -> void:
\tclear_override_symbol("swap_face")
\tclear_override_symbol("face")


func set_aim_angle(local_rad: float) -> void:
\tvar clamped := clampf(local_rad, -0.45, 0.45)
\tfor b in _aim_bones.get(current_view, []):
\t\tif b is Bone2D:
\t\t\t(b as Bone2D).rotation = clamped * (-1.0 if current_flip_h else 1.0)
\t\t\tbreak


func override_symbol(symbol: String, tex: Texture2D, offset_delta: Vector2 = Vector2.ZERO, scale_mul: float = 1.0, rot_deg: float = 0.0, view_filter: String = "") -> void:
\tfor k in _symbol_sprites:
\t\tvar parts: PackedStringArray = str(k).split(":")
\t\tif parts.size() != 2 or parts[1] != symbol:
\t\t\tcontinue
\t\tif not view_filter.is_empty() and parts[0] != view_filter:
\t\t\tcontinue
\t\tfor sp in _symbol_sprites[k]:
\t\t\tvar s := sp as Sprite2D
\t\t\tvar st: Dictionary = _default_sprite_state.get(s.get_instance_id(), {{}})
\t\t\ts.texture = tex
\t\t\ts.visible = (tex != null)
\t\t\ts.offset = Vector2(st.get("offset", Vector2.ZERO)) + offset_delta
\t\t\ts.scale = Vector2(st.get("scale", Vector2.ONE)) * maxf(0.1, scale_mul)
\t\t\ts.rotation = float(st.get("rotation", 0.0)) + deg_to_rad(rot_deg)


func hide_symbol(symbol: String, view_filter: String = "") -> void:
\tfor k in _symbol_sprites:
\t\tvar parts: PackedStringArray = str(k).split(":")
\t\tif parts.size() != 2 or parts[1] != symbol:
\t\t\tcontinue
\t\tif not view_filter.is_empty() and parts[0] != view_filter:
\t\t\tcontinue
\t\tfor sp in _symbol_sprites[k]:
\t\t\tif sp is Sprite2D:
\t\t\t\t(sp as Sprite2D).visible = false


func clear_override_symbol(symbol: String) -> void:
\tfor k in _symbol_sprites:
\t\tvar parts: PackedStringArray = str(k).split(":")
\t\tif parts.size() != 2 or parts[1] != symbol:
\t\t\tcontinue
\t\tfor sp in _symbol_sprites[k]:
\t\t\tvar s := sp as Sprite2D
\t\t\tvar st: Dictionary = _default_sprite_state.get(s.get_instance_id(), {{}})
\t\t\tif st.is_empty():
\t\t\t\tcontinue
\t\t\ts.texture = st["texture"]
\t\t\ts.offset = st["offset"]
\t\t\ts.scale = st["scale"]
\t\t\ts.rotation = st["rotation"]
\t\t\ts.visible = bool(st.get("visible", true))
\t\t\ts.z_index = int(st.get("z_index", 0))


func clear_build() -> void:
\tactive_build_id = ""
\tfor k in _symbol_sprites:
\t\tvar parts: PackedStringArray = str(k).split(":")
\t\tif parts.size() == 2:
\t\t\tclear_override_symbol(parts[1])


func apply_build(build_id: String) -> bool:
\tif build_id.is_empty():
\t\tclear_build()
\t\treturn true
\tvar json_path := builds_dir.path_join(build_id + ".json")
\tif not FileAccess.file_exists(json_path):
\t\treturn false
\tvar parsed = JSON.parse_string(FileAccess.get_file_as_string(json_path))
\tif not (parsed is Dictionary):
\t\treturn false
\tclear_build()
\tactive_build_id = build_id
\tvar overrides: Dictionary = parsed.get("overrides", {{}})
\tfor ok in overrides:
\t\tvar ov: Dictionary = overrides[ok]
\t\tvar file_name := str(ov.get("file", "")).strip_edges()
\t\tif file_name.is_empty():
\t\t\thide_symbol(str(ov.get("symbol", "")), str(ov.get("view", "")))
\t\t\tcontinue
\t\tvar tex_res := builds_dir.path_join(file_name)
\t\tvar tex := load(tex_res) as Texture2D
\t\tif tex != null:
\t\t\toverride_symbol(
\t\t\t\tstr(ov.get("symbol", "")),
\t\t\t\ttex,
\t\t\t\tVector2(float(ov.get("offset_x", 0.0)), float(ov.get("offset_y", 0.0))),
\t\t\t\tfloat(ov.get("scale", 1.0)),
\t\t\t\tfloat(ov.get("rot_deg", 0.0)),
\t\t\t\tstr(ov.get("view", ""))
\t\t\t)
\treturn true
'''


def generate_godot_multiview_paperdoll_tscn(
    character_name: str,
    views_dict: dict[str, dict[str, Any]],
    godot_res_dir: str = "res://assets/rigs",
    script_filename: str = "character_paperdoll.gd",
    include_animations: bool = True,
) -> str:
    """Generate a single Godot 4 PaperDoll .tscn containing Facing_front / Facing_side / Facing_back skeletons."""
    safe_char = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in character_name.strip()) or "Character"
    res_dir = godot_res_dir.rstrip("/")

    ext_lines: list[str] = [
        f'[ext_resource type="Script" path="{res_dir}/{script_filename}" id="1_paperdoll"]',
    ]
    sub_lines: list[str] = []
    total_subs = 0

    populated_order = [vk for vk in ("front", "side", "back") if (views_dict.get(vk) or {}).get("parts")]
    default_view = "side" if "side" in populated_order else (populated_order[0] if populated_order else "side")

    node_lines: list[str] = [
        f'[node name="{safe_char}PaperDoll" type="Node2D"]',
        'script = ExtResource("1_paperdoll")',
        "",
    ]

    tex_counter = 2
    for vk in populated_order:
        vd = views_dict[vk]
        v_parts = vd.get("parts", [])
        v_slots = vd.get("slots", [])
        v_facing = vd.get("facing", "front" if vk == "front" else ("back" if vk == "back" else "side_right"))

        part_ext_id: dict[str, str] = {}
        for part in v_parts:
            ext_id = f"{tex_counter}_{vk}_{part['id']}"
            tex_counter += 1
            part_ext_id[part["id"]] = ext_id
            ext_lines.append(f'[ext_resource type="Texture2D" path="{res_dir}/parts/{part["file"]}" id="{ext_id}"]')

        node_name = f"Facing_{vk}"
        node_lines.append(f'[node name="{node_name}" type="Node2D" parent="."]')
        if vk != default_view:
            node_lines.append("visible = false")
        node_lines.append("")

        v_nodes, v_subs, v_num_subs = _build_skeleton_view_block(
            node_name,
            node_name,
            v_parts,
            v_slots,
            part_ext_id,
            facing=v_facing,
            include_animations=include_animations,
            id_suffix=vk,
        )
        node_lines.extend(v_nodes)
        sub_lines.extend(v_subs)
        total_subs += v_num_subs

    load_steps = len(ext_lines) + total_subs + 1
    return "\n".join([f'[gd_scene load_steps={load_steps} format=3]', "", *ext_lines, "", *sub_lines, *node_lines])


def generate_godot_skinned_mesh_tscn(
    character_name: str,
    skinned_mesh: dict[str, Any],
    slots_meta: list[dict[str, Any]],
    godot_res_dir: str = "res://assets/rigs",
    facing: str = "side_right",
    include_animations: bool = True,
) -> str:
    """Generate a valid Godot 4 Polygon2D + Skeleton2D + Bone2D soft-skinned character .tscn file."""
    safe_char = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in character_name.strip()) or "Character"
    res_dir = godot_res_dir.rstrip("/")

    bbox = skinned_mesh.get("sheet_bbox", [0, 0, skinned_mesh.get("width", 1), skinned_mesh.get("height", 1)])
    x0, y0, cw, ch = [float(v) for v in bbox]
    origin_x = x0 + cw * 0.5
    origin_y = y0 + ch

    tex_file = skinned_mesh.get("texture_file", "character_matte.png")
    ext_lines = [f'[ext_resource type="Texture2D" path="{res_dir}/parts/{tex_file}" id="1_mesh_tex"]']

    bones = skinned_mesh.get("bones", [])
    vertices = skinned_mesh.get("vertices", [])
    triangles = skinned_mesh.get("triangles", [])
    internal_cnt = int(skinned_mesh.get("internal_vertex_count", 0))

    by_id = {b["id"]: b for b in bones}
    children_map: dict[str, list[dict[str, Any]]] = {}
    roots: list[dict[str, Any]] = []
    for b in bones:
        pid = b.get("parent_id") or ""
        if pid and pid in by_id and pid != b["id"]:
            children_map.setdefault(pid, []).append(b)
        else:
            roots.append(b)

    node_lines: list[str] = [
        f'[node name="{safe_char}Rig" type="Node2D"]',
        "",
        '[node name="Skeleton2D" type="Skeleton2D" parent="."]',
        "",
    ]

    bone_records: list[dict[str, Any]] = []
    polygon_bone_entries: list[str] = []
    visited: set[str] = set()
    n_verts = len(vertices)

    def _emit_bone(bone: dict[str, Any], parent_scene_path: str, skel_rel_prefix: str, parent_world: tuple[float, float], is_root_node: bool) -> None:
        bid = bone["id"]
        if bid in visited:
            return
        visited.add(bid)

        safe_name = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in bone["name"]) or bid
        bone_name = f"Bone_{safe_name}"
        wx = float(bone.get("pos_x", 0.0)) - origin_x
        wy = float(bone.get("pos_y", 0.0)) - origin_y
        rel_x = wx - parent_world[0]
        rel_y = wy - parent_world[1]

        tip_x = float(bone.get("tip_x", bone.get("pos_x", 0.0))) - origin_x
        tip_y = float(bone.get("tip_y", bone.get("pos_y", 0.0) + 20.0)) - origin_y
        children = [ch for ch in children_map.get(bid, []) if ch["id"] not in visited]
        role = _classify_bone_role(bone["name"], is_root_node, facing=facing)
        b_len, b_ang = _compute_bone_length_and_angle(
            (wx, wy),
            [],
            role,
            explicit_tip=(tip_x, tip_y),
        )

        cur_scene_path = f"{parent_scene_path}/{bone_name}"
        cur_skel_rel = f"{skel_rel_prefix}/{bone_name}" if skel_rel_prefix else bone_name
        bone_records.append(
            {
                "scene_path": cur_scene_path,
                "name": bone["name"],
                "role": role,
                "is_root": is_root_node,
                "rel_pos": (rel_x, rel_y),
            }
        )

        raw_w = bone.get("weights") or []
        if len(raw_w) < n_verts:
            w_list = [float(v) for v in raw_w] + [0.0] * (n_verts - len(raw_w))
        else:
            w_list = [float(v) for v in raw_w[:n_verts]]
        w_str = ", ".join(f"{w:.4f}" for w in w_list)
        polygon_bone_entries.append(f'"{cur_skel_rel}", PackedFloat32Array({w_str})')

        node_lines.extend(
            [
                f'[node name="{bone_name}" type="Bone2D" parent="{parent_scene_path}"]',
                f'position = Vector2({rel_x:.1f}, {rel_y:.1f})',
                f'rest = Transform2D(1, 0, 0, 1, {rel_x:.1f}, {rel_y:.1f})',
                'auto_calculate_length_and_angle = false',
                f'length = {b_len:.1f}',
                f'bone_angle = {b_ang:.4f}',
                "",
            ]
        )

        for sl in slots_meta:
            if sl.get("parent_id") == bid:
                slot_name = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in sl["name"])
                sx = (float(sl.get("pos_x", bone.get("pos_x", 0.0))) - origin_x) - wx
                sy = (float(sl.get("pos_y", bone.get("pos_y", 0.0))) - origin_y) - wy
                node_lines.extend(
                    [
                        f'[node name="{slot_name}" type="Marker2D" parent="{cur_scene_path}"]',
                        f'position = Vector2({sx:.1f}, {sy:.1f})',
                        "",
                    ]
                )

        for ch_bone in children:
            _emit_bone(ch_bone, cur_scene_path, cur_skel_rel, (wx, wy), False)

    for r in roots:
        _emit_bone(r, "Skeleton2D", "", (0.0, 0.0), True)
    for b in bones:
        if b["id"] not in visited:
            _emit_bone(b, "Skeleton2D", "", (0.0, 0.0), True)

    for sl in slots_meta:
        if not sl.get("parent_id") or sl.get("parent_id") not in by_id:
            slot_name = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in sl["name"])
            sx = float(sl.get("pos_x", 0.0)) - origin_x
            sy = float(sl.get("pos_y", 0.0)) - origin_y
            node_lines.extend(
                [
                    f'[node name="{slot_name}" type="Marker2D" parent="Skeleton2D"]',
                    f'position = Vector2({sx:.1f}, {sy:.1f})',
                    "",
                ]
            )

    poly_coords = ", ".join(f"{float(vx) - cw * 0.5:.2f}, {float(vy) - ch:.2f}" for vx, vy in vertices)
    uv_coords = ", ".join(f"{float(vx):.2f}, {float(vy):.2f}" for vx, vy in vertices)
    tri_arrays = ", ".join(f"PackedInt32Array({int(a)}, {int(b)}, {int(c)})" for a, b, c in triangles)
    bones_str = ", ".join(polygon_bone_entries)

    node_lines.extend(
        [
            '[node name="Polygon2D" type="Polygon2D" parent="."]',
            'texture = ExtResource("1_mesh_tex")',
            'skeleton = NodePath("../Skeleton2D")',
            f'polygon = PackedVector2Array({poly_coords})',
            f'uv = PackedVector2Array({uv_coords})',
            f'internal_vertex_count = {internal_cnt}',
            f'polygons = [{tri_arrays}]',
            f'bones = [{bones_str}]',
            "",
        ]
    )

    sub_lines: list[str] = []
    num_sub_resources = 0
    if include_animations and bone_records:
        sub_lines, num_sub_resources = _generate_rig_animation_subresources(
            bone_records,
            facing=facing,
            char_height=max(60.0, ch),
            is_skinned_mesh=True,
        )
        node_lines.extend(
            [
                '[node name="AnimationPlayer" type="AnimationPlayer" parent="."]',
                'libraries = {',
                '&"": SubResource("AnimationLibrary_main")',
                '}',
                'autoplay = "idle"',
                "",
            ]
        )
    else:
        node_lines.extend(['[node name="AnimationPlayer" type="AnimationPlayer" parent="."]', ""])

    load_steps = len(ext_lines) + num_sub_resources + 1
    lines: list[str] = [
        f'[gd_scene load_steps={load_steps} format=3]',
        "",
        *ext_lines,
        "",
        *sub_lines,
        *node_lines,
    ]
    return "\n".join(lines)


def export_rig_bundle(
    parts_dir: Path,
    rig_data: dict[str, Any],
    out_zip_path: Path,
    character_name: str = "character",
    godot_res_dir: str = "res://assets/rigs",
    godot_project_dir: str = "",
    export_mode: str = "auto",
    include_animations: bool = True,
    builds_dir: Path | None = None,
) -> dict[str, Any]:
    """Export 2D skeletal parts, Polygon2D skinned mesh, or 3-View PaperDoll + Builds + Godot 4 .tscn."""
    parts_meta = rig_data.get("parts", [])
    slots_meta = rig_data.get("slots", [])
    skinned_mesh = rig_data.get("skinned_mesh")
    facing = rig_data.get("facing", "side_right")
    views_raw = rig_data.get("views") or {}
    builds_meta = rig_data.get("builds") or []

    if export_mode == "auto":
        resolved_mode = rig_data.get("rig_mode") or ("skinned_mesh" if (not parts_meta and skinned_mesh) else "parts")
    else:
        resolved_mode = export_mode

    safe_char = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in character_name.strip()) or "character"
    tscn_name = f"{safe_char}_rig.tscn"
    script_name = f"{safe_char}_paperdoll.gd"
    anim_list = ["RESET", "idle", "walk", "attack", "attack_ranged"] if include_animations else []
    sync_files: dict[str, bytes] = {}
    out_zip_path.parent.mkdir(parents=True, exist_ok=True)

    def _collect_build_files() -> tuple[dict[str, bytes], list[dict[str, Any]]]:
        out_files: dict[str, bytes] = {}
        exported_builds: list[dict[str, Any]] = []
        for b in builds_meta:
            bid = str(b.get("id") or "").strip()
            if not bid:
                continue
            b_copy = {"id": bid, "name": b.get("name", bid), "overrides": b.get("overrides", {})}
            exported_builds.append(b_copy)
            out_files[f"builds/{bid}.json"] = json.dumps(b_copy, ensure_ascii=False, indent=2).encode("utf-8")
            if builds_dir is not None:
                for ov in (b.get("overrides") or {}).values():
                    fname = ov.get("file")
                    if fname and (builds_dir / fname).exists():
                        out_files[f"builds/{fname}"] = (builds_dir / fname).read_bytes()
        return out_files, exported_builds

    if resolved_mode == "skinned_mesh":
        if not skinned_mesh or not skinned_mesh.get("vertices") or not skinned_mesh.get("bones"):
            raise ValueError("当前项目还没有软蒙皮网格数据，请先在步骤 6 使用「单图软蒙皮网格」生成")
        tex_file = skinned_mesh.get("texture_file", "character_matte.png")
        tex_path = parts_dir.parent / tex_file
        if not tex_path.exists():
            tex_path = parts_dir / tex_file
        if not tex_path.exists():
            raise ValueError(f"找不到软蒙皮网格贴图文件: {tex_file}")

        tscn_text = generate_godot_skinned_mesh_tscn(
            character_name=safe_char,
            skinned_mesh=skinned_mesh,
            slots_meta=slots_meta,
            godot_res_dir=godot_res_dir,
            facing=facing,
            include_animations=include_animations,
        )
        meta_out: dict[str, Any] = {
            "character": safe_char,
            "export_mode": "skinned_mesh",
            "facing": facing,
            "tscn_file": tscn_name,
            "godot_res_dir": godot_res_dir.rstrip("/"),
            "animations": anim_list,
            "vertex_count": len(skinned_mesh.get("vertices", [])),
            "triangle_count": len(skinned_mesh.get("triangles", [])),
            "bone_count": len(skinned_mesh.get("bones", [])),
            "skinned_mesh": skinned_mesh,
            "slots": slots_meta,
        }
        tscn_bytes = tscn_text.encode("utf-8")
        meta_bytes = json.dumps(meta_out, ensure_ascii=False, indent=2).encode("utf-8")
        tex_bytes = tex_path.read_bytes()

        sync_files = {
            tscn_name: tscn_bytes,
            "rig_metadata.json": meta_bytes,
            f"parts/{tex_file}": tex_bytes,
        }
        with zipfile.ZipFile(out_zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for k, v in sync_files.items():
                zf.writestr(k, v)
    elif resolved_mode == "multiview":
        views_export: dict[str, dict[str, Any]] = {}
        for vk in ("front", "side", "back"):
            vd = views_raw.get(vk)
            if vd and vd.get("parts"):
                views_export[vk] = vd
        if not views_export and parts_meta:
            fallback_vk = "front" if facing == "front" else ("back" if facing == "back" else "side")
            views_export[fallback_vk] = {"facing": facing, "parts": parts_meta, "slots": slots_meta}
        if not views_export:
            raise ValueError("当前项目还没有可用的朝向拆件数据")

        tscn_text = generate_godot_multiview_paperdoll_tscn(
            character_name=safe_char,
            views_dict=views_export,
            godot_res_dir=godot_res_dir,
            script_filename=script_name,
            include_animations=include_animations,
        )
        script_text = generate_paperdoll_controller_gd(safe_char, godot_res_dir)
        build_files, exported_builds = _collect_build_files()

        meta_out = {
            "character": safe_char,
            "export_mode": "multiview",
            "views": list(views_export.keys()),
            "tscn_file": tscn_name,
            "script_file": script_name,
            "godot_res_dir": godot_res_dir.rstrip("/"),
            "animations": anim_list,
            "builds": exported_builds,
            "bone_count": sum(len(vd.get("parts", [])) for vd in views_export.values()),
        }
        sync_files = {
            tscn_name: tscn_text.encode("utf-8"),
            script_name: script_text.encode("utf-8"),
            "rig_metadata.json": json.dumps(meta_out, ensure_ascii=False, indent=2).encode("utf-8"),
            **build_files,
        }
        for vd in views_export.values():
            for part in vd.get("parts", []):
                pf = parts_dir / part["file"]
                if pf.exists():
                    sync_files[f"parts/{part['file']}"] = pf.read_bytes()

        with zipfile.ZipFile(out_zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for k, v in sync_files.items():
                zf.writestr(k, v)
    else:
        if not parts_meta:
            raise ValueError("当前项目还没有拆件骨骼数据")
        tscn_text = generate_godot_skeleton2d_tscn(
            character_name=safe_char,
            parts_meta=parts_meta,
            slots_meta=slots_meta,
            godot_res_dir=godot_res_dir,
            facing=facing,
            include_animations=include_animations,
        )
        script_text = generate_paperdoll_controller_gd(safe_char, godot_res_dir)
        build_files, exported_builds = _collect_build_files()
        meta_out = {
            "character": safe_char,
            "export_mode": "parts",
            "facing": facing,
            "tscn_file": tscn_name,
            "script_file": script_name,
            "godot_res_dir": godot_res_dir.rstrip("/"),
            "animations": anim_list,
            "bone_count": len(parts_meta),
            "parts": parts_meta,
            "slots": slots_meta,
            "builds": exported_builds,
        }
        sync_files = {
            tscn_name: tscn_text.encode("utf-8"),
            script_name: script_text.encode("utf-8"),
            "rig_metadata.json": json.dumps(meta_out, ensure_ascii=False, indent=2).encode("utf-8"),
            **build_files,
        }
        for part in parts_meta:
            pf = parts_dir / part["file"]
            if pf.exists():
                sync_files[f"parts/{part['file']}"] = pf.read_bytes()

        with zipfile.ZipFile(out_zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for k, v in sync_files.items():
                zf.writestr(k, v)

    written = _sync_files_to_godot(godot_project_dir, godot_res_dir, sync_files)
    meta_out["written_to_godot"] = written
    return meta_out
