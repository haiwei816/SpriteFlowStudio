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


def generate_godot_skeleton2d_tscn(
    character_name: str,
    parts_meta: list[dict[str, Any]],
    slots_meta: list[dict[str, Any]],
    godot_res_dir: str = "res://assets/rigs",
) -> str:
    """Generate a valid Godot 4 Skeleton2D + Bone2D + Sprite2D + Marker2D slots .tscn file."""
    safe_char = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in character_name.strip()) or "Character"
    res_dir = godot_res_dir.rstrip("/")

    ext_lines: list[str] = []
    part_ext_id: dict[str, str] = {}
    for idx, part in enumerate(parts_meta, start=1):
        ext_id = f"{idx}_{part['id']}"
        part_ext_id[part["id"]] = ext_id
        ext_lines.append(f'[ext_resource type="Texture2D" path="{res_dir}/parts/{part["file"]}" id="{ext_id}"]')

    load_steps = len(parts_meta) + 1
    lines: list[str] = [
        f'[gd_scene load_steps={load_steps} format=3]',
        "",
        *ext_lines,
        "",
        f'[node name="{safe_char}Rig" type="Node2D"]',
        "",
        '[node name="Skeleton2D" type="Skeleton2D" parent="."]',
        "",
    ]

    by_id = {p["id"]: p for p in parts_meta}
    # Order parents before children cleanly
    children_map: dict[str, list[dict[str, Any]]] = {}
    roots: list[dict[str, Any]] = []
    for p in parts_meta:
        pid = p.get("parent_id") or ""
        if pid and pid in by_id and pid != p["id"]:
            children_map.setdefault(pid, []).append(p)
        else:
            roots.append(p)

    def _emit_bone(part: dict[str, Any], parent_node_path: str, parent_world: tuple[float, float]) -> None:
        safe_name = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in part["name"]) or part["id"]
        bone_name = f"Bone_{safe_name}"
        px = float(part.get("pos_x", 0.0))
        py = float(part.get("pos_y", 0.0))
        rel_x = px - parent_world[0]
        rel_y = py - parent_world[1]
        piv_x = float(part.get("pivot_x", float(part["width"]) / 2.0))
        piv_y = float(part.get("pivot_y", float(part["height"]) / 2.0))
        off_x = float(part["width"]) / 2.0 - piv_x
        off_y = float(part["height"]) / 2.0 - piv_y
        z_idx = int(part.get("z_index", 0))

        lines.extend(
            [
                f'[node name="{bone_name}" type="Bone2D" parent="{parent_node_path}"]',
                f'position = Vector2({rel_x:.1f}, {rel_y:.1f})',
                f'rest = Transform2D(1, 0, 0, 1, {rel_x:.1f}, {rel_y:.1f})',
                "",
                f'[node name="Sprite_{safe_name}" type="Sprite2D" parent="{parent_node_path}/{bone_name}"]',
                f'z_index = {z_idx}',
                f'texture = ExtResource("{part_ext_id[part["id"]]}")',
                f'offset = Vector2({off_x:.1f}, {off_y:.1f})',
                "",
            ]
        )

        # Attach Marker2D slots bound to this bone if any
        cur_bone_path = f"{parent_node_path}/{bone_name}"
        for sl in slots_meta:
            if sl.get("parent_id") == part["id"]:
                slot_name = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in sl["name"])
                sx = float(sl.get("pos_x", px)) - px
                sy = float(sl.get("pos_y", py)) - py
                lines.extend(
                    [
                        f'[node name="{slot_name}" type="Marker2D" parent="{cur_bone_path}"]',
                        f'position = Vector2({sx:.1f}, {sy:.1f})',
                        "",
                    ]
                )

        for ch in children_map.get(part["id"], []):
            _emit_bone(ch, cur_bone_path, (px, py))

    for r in roots:
        _emit_bone(r, "Skeleton2D", (0.0, 0.0))

    # Any orphan slots attach to root Skeleton2D
    for sl in slots_meta:
        if not sl.get("parent_id") or sl.get("parent_id") not in by_id:
            slot_name = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in sl["name"])
            lines.extend(
                [
                    f'[node name="{slot_name}" type="Marker2D" parent="Skeleton2D"]',
                    f'position = Vector2({float(sl.get("pos_x", 0.0)):.1f}, {float(sl.get("pos_y", 0.0)):.1f})',
                    "",
                ]
            )

    lines.extend(['[node name="AnimationPlayer" type="AnimationPlayer" parent="."]', ""])
    return "\n".join(lines)


def export_rig_bundle(
    parts_dir: Path,
    rig_data: dict[str, Any],
    out_zip_path: Path,
    character_name: str = "character",
    godot_res_dir: str = "res://assets/rigs",
    godot_project_dir: str = "",
) -> dict[str, Any]:
    """Export 2D skeletal parts + Godot 4 Skeleton2D .tscn + metadata into ZIP and optional Godot dir."""
    parts_meta = rig_data.get("parts", [])
    slots_meta = rig_data.get("slots", [])
    if not parts_meta:
        raise ValueError("当前项目还没有拆件骨骼数据")

    safe_char = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in character_name.strip()) or "character"
    tscn_text = generate_godot_skeleton2d_tscn(
        character_name=safe_char,
        parts_meta=parts_meta,
        slots_meta=slots_meta,
        godot_res_dir=godot_res_dir,
    )
    tscn_name = f"{safe_char}_rig.tscn"
    meta_out = {
        "character": safe_char,
        "tscn_file": tscn_name,
        "godot_res_dir": godot_res_dir.rstrip("/"),
        "parts": parts_meta,
        "slots": slots_meta,
    }
    tscn_bytes = tscn_text.encode("utf-8")
    meta_bytes = json.dumps(meta_out, ensure_ascii=False, indent=2).encode("utf-8")

    sync_files: dict[str, bytes] = {
        tscn_name: tscn_bytes,
        "rig_metadata.json": meta_bytes,
    }

    out_zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(tscn_name, tscn_bytes)
        zf.writestr("rig_metadata.json", meta_bytes)
        for part in parts_meta:
            pf = parts_dir / part["file"]
            if pf.exists():
                pbytes = pf.read_bytes()
                zf.writestr(f"parts/{part['file']}", pbytes)
                sync_files[f"parts/{part['file']}"] = pbytes

    written = _sync_files_to_godot(godot_project_dir, godot_res_dir, sync_files)
    meta_out["written_to_godot"] = written
    return meta_out
