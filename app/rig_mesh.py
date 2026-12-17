from __future__ import annotations

import heapq
import io
import math
from typing import Any

import cv2
import numpy as np
from PIL import Image

from .config import DEFAULT_AI_MODEL
from .matting import matte_frame_bgr


def _point_to_segment_dist(pts: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Vectorized Euclidean distance from Nx2 points `pts` to segment [a, b]."""
    ab = b - a
    len_sq = float(ab[0] * ab[0] + ab[1] * ab[1])
    if len_sq < 1e-8:
        return np.linalg.norm(pts - a[None, :], axis=1)
    t = np.clip(((pts[:, 0] - a[0]) * ab[0] + (pts[:, 1] - a[1]) * ab[1]) / len_sq, 0.0, 1.0)
    proj = a[None, :] + t[:, None] * ab[None, :]
    return np.linalg.norm(pts - proj, axis=1)


def _resample_closed_contour(contour_pts: np.ndarray, step: float, cw: int, ch: int) -> list[list[float]]:
    """Resample a closed contour polygon at roughly uniform arc-length intervals."""
    n = len(contour_pts)
    if n < 3:
        return []
    pts = contour_pts.astype(np.float64)
    out: list[list[float]] = []
    for i in range(n):
        p0 = pts[i]
        p1 = pts[(i + 1) % n]
        seg_len = float(math.hypot(p1[0] - p0[0], p1[1] - p0[1]))
        if seg_len < 1e-4:
            continue
        segs = max(1, int(round(seg_len / max(4.0, step))))
        for k in range(segs):
            t = k / float(segs)
            px = float(np.clip(p0[0] + t * (p1[0] - p0[0]), 0.0, max(0.0, cw - 1.0)))
            py = float(np.clip(p0[1] + t * (p1[1] - p0[1]), 0.0, max(0.0, ch - 1.0)))
            if not out or math.hypot(px - out[-1][0], py - out[-1][1]) >= max(2.0, step * 0.35):
                out.append([px, py])
    if len(out) >= 2 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) < max(2.0, step * 0.35):
        out.pop()
    return out


def _subdiv2d_triangles(pts_arr: np.ndarray, cw: int, ch: int) -> list[tuple[int, int, int]]:
    """Fallback Delaunay triangulation via OpenCV Subdiv2D when scipy is unavailable."""
    rect = (-10, -10, cw + 20, ch + 20)
    subdiv = cv2.Subdiv2D(rect)
    coord_to_idx: dict[tuple[int, int], int] = {}
    for idx, (px, py) in enumerate(pts_arr):
        rx = float(np.clip(px, 0.0, cw - 1.0))
        ry = float(np.clip(py, 0.0, ch - 1.0))
        subdiv.insert((rx, ry))
        coord_to_idx[(int(round(rx * 100.0)), int(round(ry * 100.0)))] = idx

    tris: list[tuple[int, int, int]] = []
    seen: set[tuple[int, int, int]] = set()
    for t in subdiv.getTriangleList():
        p0 = (int(round(t[0] * 100.0)), int(round(t[1] * 100.0)))
        p1 = (int(round(t[2] * 100.0)), int(round(t[3] * 100.0)))
        p2 = (int(round(t[4] * 100.0)), int(round(t[5] * 100.0)))
        i0 = coord_to_idx.get(p0)
        i1 = coord_to_idx.get(p1)
        i2 = coord_to_idx.get(p2)
        if i0 is None or i1 is None or i2 is None or len({i0, i1, i2}) < 3:
            continue
        key = tuple(sorted((i0, i1, i2)))
        if key not in seen:
            seen.add(key)
            tris.append((i0, i1, i2))
    return tris


def _triangulate_silhouette(alpha_crop: np.ndarray, mesh_density: int = 18) -> tuple[list[list[float]], list[list[int]], int]:
    """Build a constrained-like Delaunay mesh inside the dilated character silhouette.

    Returns (vertices, triangles, boundary_count) where boundary vertices occupy indices [0..boundary_count-1]
    and internal Steiner vertices occupy [boundary_count..len(vertices)-1] as required by Godot 4 Polygon2D.
    """
    ch, cw = alpha_crop.shape[:2]
    fg = (alpha_crop > 25).astype(np.uint8)
    close_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    fg_closed = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, close_k, iterations=1)
    dilate_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    dilated = cv2.dilate(fg_closed, dilate_k, iterations=1)

    contours, _ = cv2.findContours(dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contours:
        raise ValueError("未能从前景透明遮罩提取到有效的闭合轮廓")
    contour = max(contours, key=cv2.contourArea)
    if cv2.contourArea(contour) < 25.0:
        raise ValueError("前景轮廓面积过小，无法生成软蒙皮网格")

    approx = cv2.approxPolyDP(contour, 1.5, True).reshape(-1, 2)
    step = max(12.0, min(cw, ch) / float(np.clip(mesh_density, 8, 36)))
    boundary_pts = _resample_closed_contour(approx, step=step, cw=cw, ch=ch)
    if len(boundary_pts) < 6:
        boundary_pts = _resample_closed_contour(contour.reshape(-1, 2), step=max(6.0, step * 0.5), cw=cw, ch=ch)
    if len(boundary_pts) < 3:
        raise ValueError("轮廓采样点不足，无法进行三角剖分")

    boundary_count = len(boundary_pts)
    boundary_arr = np.array(boundary_pts, dtype=np.float64)

    # Generate staggered interior Steiner points well inside the contour
    internal_pts: list[list[float]] = []
    dy_step = step * 0.8660254
    min_b_dist = step * 0.42
    row = 0
    gy = dy_step * 0.6
    while gy < ch - 2.0:
        x_offset = (step * 0.5) if (row % 2 == 1) else 0.0
        gx = step * 0.6 + x_offset
        while gx < cw - 2.0:
            dist = cv2.pointPolygonTest(contour, (float(gx), float(gy)), True)
            if dist >= min_b_dist:
                d_to_b = float(np.min(np.hypot(boundary_arr[:, 0] - gx, boundary_arr[:, 1] - gy)))
                if d_to_b >= step * 0.32:
                    internal_pts.append([float(gx), float(gy)])
            gx += step
        gy += dy_step
        row += 1

    all_pts = boundary_pts + internal_pts
    pts_arr = np.array(all_pts, dtype=np.float64)

    try:
        from scipy.spatial import Delaunay

        tri = Delaunay(pts_arr)
        raw_simplices = [tuple(int(x) for x in s) for s in tri.simplices]
    except Exception:
        raw_simplices = _subdiv2d_triangles(pts_arr, cw=cw, ch=ch)

    consec_edges: set[tuple[int, int]] = set()
    for b_idx in range(boundary_count):
        nxt = (b_idx + 1) % boundary_count
        consec_edges.add((min(b_idx, nxt), max(b_idx, nxt)))

    def _pt_inside(px: float, py: float, tol: float) -> bool:
        ix = int(np.clip(round(px), 0, cw - 1))
        iy = int(np.clip(round(py), 0, ch - 1))
        if dilated[iy, ix] > 0:
            return True
        return cv2.pointPolygonTest(contour, (float(px), float(py)), True) >= tol

    kept_tris: list[tuple[int, int, int]] = []
    for i, j, k in raw_simplices:
        x0, y0 = pts_arr[i]
        x1, y1 = pts_arr[j]
        x2, y2 = pts_arr[k]
        area2 = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
        if abs(area2) <= 2.0:
            continue

        cx = (x0 + x1 + x2) / 3.0
        cy = (y0 + y1 + y2) / 3.0
        if not _pt_inside(cx, cy, -1.5):
            continue

        edge_ok = True
        for ea, eb in ((i, j), (j, k), (k, i)):
            edge_key = (min(ea, eb), max(ea, eb))
            if edge_key not in consec_edges:
                mx = 0.5 * (pts_arr[ea][0] + pts_arr[eb][0])
                my = 0.5 * (pts_arr[ea][1] + pts_arr[eb][1])
                if not _pt_inside(mx, my, -2.0):
                    edge_ok = False
                    break
        if not edge_ok:
            continue

        if area2 < 0:
            kept_tris.append((i, k, j))
        else:
            kept_tris.append((i, j, k))

    if not kept_tris:
        raise ValueError("三角网格裁剪后没有剩余有效三角形，请降低密度或检查图像前景")

    used = {idx for tri_idx in kept_tris for idx in tri_idx}
    kept_b = [idx for idx in range(boundary_count) if idx in used]
    kept_i = [idx for idx in range(boundary_count, len(all_pts)) if idx in used]
    ordered_old = kept_b + kept_i
    remap = {old_idx: new_idx for new_idx, old_idx in enumerate(ordered_old)}

    vertices = [[round(float(all_pts[old_idx][0]), 2), round(float(all_pts[old_idx][1]), 2)] for old_idx in ordered_old]
    triangles = [[remap[a], remap[b], remap[c]] for (a, b, c) in kept_tris]
    return vertices, triangles, len(kept_b)


def _snap_point_to_fg(fg: np.ndarray, x: float, y: float, search_r: int = 24) -> tuple[float, float]:
    """Clamp `(x, y)` inside image and snap to nearest foreground pixel if outside `fg`."""
    ch, cw = fg.shape[:2]
    fx = float(np.clip(x, 0.0, max(0.0, cw - 1.0)))
    fy = float(np.clip(y, 0.0, max(0.0, ch - 1.0)))
    ix, iy = int(round(fx)), int(round(fy))
    if fg[iy, ix] > 0:
        return fx, fy
    x_lo = max(0, ix - search_r)
    x_hi = min(cw, ix + search_r + 1)
    y_lo = max(0, iy - search_r)
    y_hi = min(ch, iy + search_r + 1)
    ys, xs = np.where(fg[y_lo:y_hi, x_lo:x_hi] > 0)
    if len(xs) == 0:
        return fx, fy
    gx = xs.astype(np.float64) + x_lo
    gy = ys.astype(np.float64) + y_lo
    best = int(np.argmin((gx - fx) ** 2 + (gy - fy) ** 2))
    return float(gx[best]), float(gy[best])


def _row_fg_centroid_x(fg: np.ndarray, y: int, x_lo: int, x_hi: int, fallback: float) -> float:
    ch, cw = fg.shape[:2]
    yy = int(np.clip(y, 0, ch - 1))
    xl = int(np.clip(x_lo, 0, cw))
    xh = int(np.clip(x_hi, xl + 1, cw))
    y0 = max(0, yy - 3)
    y1 = min(ch, yy + 4)
    _, xs = np.where(fg[y0:y1, xl:xh] > 0)
    if len(xs) == 0:
        return fallback
    return float(xl + np.mean(xs))


def build_default_skinned_bones(
    fg: np.ndarray,
    sheet_bbox: list[int],
    facing: str = "side_right",
    neck_ratio: float = 0.40,
    hip_ratio: float = 0.69,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Infer an anatomical 10-11 bone hierarchy and weapon/flask slots in sheet coordinates."""
    sx0, sy0, cw, ch = [int(v) for v in sheet_bbox]
    ys_all, xs_all = np.where(fg > 0)
    if len(xs_all) == 0 or len(ys_all) == 0:
        bx, by, bw, bh = 0, 0, cw, ch
    else:
        bx = int(xs_all.min())
        by = int(ys_all.min())
        bw = max(16, int(xs_all.max()) - bx + 1)
        bh = max(24, int(ys_all.max()) - by + 1)

    # 1. Refine neck row (narrowest span near neck_ratio)
    neck_guess = by + int(round(float(np.clip(neck_ratio, 0.22, 0.55)) * bh))
    ny_lo = max(by + int(0.24 * bh), neck_guess - int(0.08 * bh))
    ny_hi = min(by + int(0.54 * bh), neck_guess + int(0.08 * bh))
    best_neck_y = neck_guess
    best_span = 10**9
    for y in range(ny_lo, max(ny_lo + 1, ny_hi)):
        xs = np.where(fg[y, bx:bx + bw] > 0)[0]
        if len(xs) > 3:
            span = int(xs.max() - xs.min())
            if span < best_span:
                best_span = span
                best_neck_y = y
    neck_y = int(round(0.5 * neck_guess + 0.5 * best_neck_y))

    # 2. Refine hip row (where legs begin to separate)
    hip_guess = by + int(round(float(np.clip(hip_ratio, 0.56, 0.84)) * bh))
    hy_lo = max(neck_y + int(0.14 * bh), hip_guess - int(0.07 * bh))
    hy_hi = min(by + int(0.84 * bh), hip_guess + int(0.08 * bh))
    hip_y = hip_guess
    for y in range(hy_lo, max(hy_lo + 1, hy_hi)):
        row_seg = fg[y, bx:bx + bw]
        num_c, _ = cv2.connectedComponents(row_seg.reshape(1, -1), connectivity=8)
        if num_c >= 3:
            hip_y = y
            break
    hip_y = int(round(0.55 * hip_guess + 0.45 * hip_y))

    # 3. Torso median horizontal span
    row_lefts: list[int] = []
    row_rights: list[int] = []
    for y in range(neck_y, max(neck_y + 1, hip_y)):
        xs = np.where(fg[y, bx:bx + bw] > 0)[0]
        if len(xs) > 4:
            row_lefts.append(bx + int(xs.min()))
            row_rights.append(bx + int(xs.max()))
    torso_l = int(np.median(row_lefts)) if row_lefts else (bx + int(0.2 * bw))
    torso_r = int(np.median(row_rights)) if row_rights else (bx + int(0.8 * bw))
    body_w = max(24, torso_r - torso_l)
    torso_cx = float(torso_l + torso_r) * 0.5

    # Head center X
    head_cx = _row_fg_centroid_x(fg, int(by + 0.55 * (neck_y - by)), bx, bx + bw, torso_cx)

    # 4. Find leg separation X below hip_y
    sx_lo = max(bx, torso_l + int(0.18 * body_w))
    sx_hi = min(bx + bw, torso_r - int(0.18 * body_w))
    leg_split_x = int(round(torso_cx))
    if sx_hi > sx_lo + 4 and hip_y < by + bh - 4:
        col_sums = fg[hip_y:by + bh, sx_lo:sx_hi].sum(axis=0)
        leg_split_x = sx_lo + int(np.argmin(col_sums))

    # Compute leg centroids at hip, knee, ankle
    leg_h = max(12.0, float(by + bh - hip_y))
    knee_y = float(hip_y) + leg_h * 0.46
    ankle_y = float(by + bh) - max(4.0, leg_h * 0.08)

    leg_l_hip_x = _row_fg_centroid_x(fg, int(hip_y + leg_h * 0.12), bx, max(bx + 2, leg_split_x), torso_cx - 0.16 * body_w)
    leg_r_hip_x = _row_fg_centroid_x(fg, int(hip_y + leg_h * 0.12), min(cw - 2, leg_split_x), bx + bw, torso_cx + 0.16 * body_w)
    leg_l_knee_x = _row_fg_centroid_x(fg, int(knee_y), bx, max(bx + 2, leg_split_x), leg_l_hip_x)
    leg_r_knee_x = _row_fg_centroid_x(fg, int(knee_y), min(cw - 2, leg_split_x), bx + bw, leg_r_hip_x)
    leg_l_ankle_x = _row_fg_centroid_x(fg, int(ankle_y), bx, max(bx + 2, leg_split_x), leg_l_knee_x)
    leg_r_ankle_x = _row_fg_centroid_x(fg, int(ankle_y), min(cw - 2, leg_split_x), bx + bw, leg_r_knee_x)

    # Spine & shoulder coordinates
    pelvis_y = float(hip_y) - max(4.0, (hip_y - neck_y) * 0.08)
    mid_torso_y = float(neck_y) + (float(hip_y) - float(neck_y)) * 0.52
    shoulder_y = float(neck_y) + max(4.0, (float(hip_y) - float(neck_y)) * 0.14)
    elbow_y = float(neck_y) + (float(hip_y) - float(neck_y)) * 0.58
    hand_y = float(hip_y) + max(4.0, (float(hip_y) - float(neck_y)) * 0.10)

    if facing == "front":
        sh_l_x = float(torso_l) + 0.18 * body_w
        sh_r_x = float(torso_r) - 0.18 * body_w
        el_l_x = float(torso_l) + 0.12 * body_w
        el_r_x = float(torso_r) - 0.12 * body_w
        ha_l_x = float(torso_l) + 0.08 * body_w
        ha_r_x = float(torso_r) - 0.08 * body_w
    elif facing == "side_left":
        sh_l_x = float(torso_l) + 0.28 * body_w
        sh_r_x = float(torso_r) - 0.20 * body_w
        el_l_x = float(torso_l) + 0.18 * body_w
        el_r_x = float(torso_r) - 0.15 * body_w
        ha_l_x = float(torso_l) + 0.10 * body_w
        ha_r_x = float(torso_r) - 0.12 * body_w
    else:  # side_right
        sh_l_x = float(torso_l) + 0.20 * body_w
        sh_r_x = float(torso_r) - 0.28 * body_w
        el_l_x = float(torso_l) + 0.15 * body_w
        el_r_x = float(torso_r) - 0.18 * body_w
        ha_l_x = float(torso_l) + 0.12 * body_w
        ha_r_x = float(torso_r) - 0.10 * body_w

    # Snap limb joints to foreground pixels
    sh_l_x, sh_l_y = _snap_point_to_fg(fg, sh_l_x, shoulder_y)
    el_l_x, el_l_y = _snap_point_to_fg(fg, el_l_x, elbow_y)
    ha_l_x, ha_l_y = _snap_point_to_fg(fg, ha_l_x, hand_y)

    sh_r_x, sh_r_y = _snap_point_to_fg(fg, sh_r_x, shoulder_y)
    el_r_x, el_r_y = _snap_point_to_fg(fg, el_r_x, elbow_y)
    ha_r_x, ha_r_y = _snap_point_to_fg(fg, ha_r_x, hand_y)

    ll_hx, ll_hy = _snap_point_to_fg(fg, leg_l_hip_x, float(hip_y))
    ll_kx, ll_ky = _snap_point_to_fg(fg, leg_l_knee_x, knee_y)
    ll_ax, ll_ay = _snap_point_to_fg(fg, leg_l_ankle_x, ankle_y)

    lr_hx, lr_hy = _snap_point_to_fg(fg, leg_r_hip_x, float(hip_y))
    lr_kx, lr_ky = _snap_point_to_fg(fg, leg_r_knee_x, knee_y)
    lr_ax, lr_ay = _snap_point_to_fg(fg, leg_r_ankle_x, ankle_y)

    head_tip_x, head_tip_y = _snap_point_to_fg(fg, head_cx, float(by) + 0.14 * bh)

    def _mk_bone(bid: str, name: str, parent_id: str, lx0: float, ly0: float, lx1: float, ly1: float) -> dict[str, Any]:
        # Guard degenerate zero-length bones
        if math.hypot(lx1 - lx0, ly1 - ly0) < 6.0:
            ly1 = ly0 + 10.0
        return {
            "id": bid,
            "name": name,
            "parent_id": parent_id,
            "pos_x": round(sx0 + lx0, 1),
            "pos_y": round(sy0 + ly0, 1),
            "tip_x": round(sx0 + lx1, 1),
            "tip_y": round(sy0 + ly1, 1),
            "weights": [],
        }

    bones: list[dict[str, Any]] = [
        _mk_bone("bone_pelvis", "pelvis", "", torso_cx, pelvis_y, torso_cx, mid_torso_y),
        _mk_bone("bone_chest", "chest", "bone_pelvis", torso_cx, mid_torso_y, torso_cx, float(neck_y)),
        _mk_bone("bone_head", "head", "bone_chest", torso_cx, float(neck_y), head_tip_x, head_tip_y),
        _mk_bone("bone_arm_l_upper", "arm_l_upper", "bone_chest", sh_l_x, sh_l_y, el_l_x, el_l_y),
        _mk_bone("bone_arm_l_lower", "arm_l_lower", "bone_arm_l_upper", el_l_x, el_l_y, ha_l_x, ha_l_y),
        _mk_bone("bone_arm_r_upper", "arm_r_upper", "bone_chest", sh_r_x, sh_r_y, el_r_x, el_r_y),
        _mk_bone("bone_arm_r_lower", "arm_r_lower", "bone_arm_r_upper", el_r_x, el_r_y, ha_r_x, ha_r_y),
        _mk_bone("bone_leg_l_upper", "leg_l_upper", "bone_pelvis", ll_hx, ll_hy, ll_kx, ll_ky),
        _mk_bone("bone_leg_l_lower", "leg_l_lower", "bone_leg_l_upper", ll_kx, ll_ky, ll_ax, ll_ay),
        _mk_bone("bone_leg_r_upper", "leg_r_upper", "bone_pelvis", lr_hx, lr_hy, lr_kx, lr_ky),
        _mk_bone("bone_leg_r_lower", "leg_r_lower", "bone_leg_r_upper", lr_kx, lr_ky, lr_ax, lr_ay),
    ]

    # Add optional cape bone if significant silhouette overhangs behind the back leg
    if facing == "side_right":
        back_band = fg[int(hip_y):int(min(ch, hip_y + 0.16 * bh)), bx:max(bx + 1, int(leg_l_hip_x))]
        back_xs = np.where(back_band > 0)[1]
        if len(back_xs) > 0 and (leg_l_hip_x - (bx + int(back_xs.min()))) >= 0.22 * body_w:
            cape_tx, cape_ty = _snap_point_to_fg(fg, float(bx + int(back_xs.min()) + 6), min(float(by + bh - 8), float(hip_y) + 0.18 * bh))
            bones.append(_mk_bone("bone_cape", "cape_back", "bone_chest", float(torso_l) + 0.12 * body_w, shoulder_y, cape_tx, cape_ty))
    elif facing == "side_left":
        start_x = min(cw - 1, int(leg_r_hip_x))
        back_band = fg[int(hip_y):int(min(ch, hip_y + 0.16 * bh)), start_x:bx + bw]
        back_xs = np.where(back_band > 0)[1]
        if len(back_xs) > 0 and ((start_x + int(back_xs.max())) - leg_r_hip_x) >= 0.22 * body_w:
            cape_tx, cape_ty = _snap_point_to_fg(fg, float(start_x + int(back_xs.max()) - 6), min(float(by + bh - 8), float(hip_y) + 0.18 * bh))
            bones.append(_mk_bone("bone_cape", "cape_back", "bone_chest", float(torso_r) - 0.12 * body_w, shoulder_y, cape_tx, cape_ty))

    front_hand = next((b for b in bones if b["id"] == ("bone_arm_l_lower" if facing == "side_left" else "bone_arm_r_lower")), bones[0])
    pelvis_bone = bones[0]
    slots = [
        {
            "name": "weapon_slot",
            "parent_id": front_hand["id"],
            "pos_x": round(float(front_hand["tip_x"]), 1),
            "pos_y": round(float(front_hand["tip_y"]), 1),
        },
        {
            "name": "flask_slot",
            "parent_id": pelvis_bone["id"],
            "pos_x": round(float(pelvis_bone["pos_x"]) - 20.0, 1),
            "pos_y": round(float(pelvis_bone["pos_y"]) + 8.0, 1),
        },
    ]
    return bones, slots


def _dijkstra_fallback(adj: list[list[tuple[int, float]]], source: int, n_nodes: int) -> np.ndarray:
    """Pure-Python heapq Dijkstra fallback if scipy.sparse.csgraph is unavailable."""
    dist = [float("inf")] * n_nodes
    dist[source] = 0.0
    pq: list[tuple[float, int]] = [(0.0, source)]
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist[u]:
            continue
        for v, w in adj[u]:
            nd = d + w
            if nd < dist[v]:
                dist[v] = nd
                heapq.heappush(pq, (nd, v))
    return np.array(dist[: n_nodes - 1], dtype=np.float64)


def compute_mesh_bone_weights(
    vertices: list[list[float]],
    triangles: list[list[int]],
    bones: list[dict[str, Any]],
    sheet_bbox: list[int],
    falloff: float = 2.8,
    max_influences: int = 3,
) -> list[dict[str, Any]]:
    """Compute topology-aware geodesic bone skinning weights per vertex using Dijkstra on the mesh graph."""
    n_verts = len(vertices)
    if n_verts == 0 or not bones:
        return [dict(b, weights=[]) for b in bones]

    pts = np.array(vertices, dtype=np.float64)
    x0, y0, cw, ch = [float(v) for v in sheet_bbox]

    # Build symmetric mesh adjacency edges
    edge_weights: dict[tuple[int, int], float] = {}
    for tri in triangles:
        i, j, k = int(tri[0]), int(tri[1]), int(tri[2])
        for u, v in ((i, j), (j, k), (k, i)):
            if u == v:
                continue
            key = (u, v) if u < v else (v, u)
            if key not in edge_weights:
                d = float(math.hypot(pts[u, 0] - pts[v, 0], pts[u, 1] - pts[v, 1]))
                edge_weights[key] = max(1e-3, d)

    rows: list[int] = []
    cols: list[int] = []
    vals: list[float] = []
    adj_list: list[list[tuple[int, float]]] = [[] for _ in range(n_verts + 1)]
    for (u, v), d in edge_weights.items():
        rows.extend((u, v))
        cols.extend((v, u))
        vals.extend((d, d))
        adj_list[u].append((v, d))
        adj_list[v].append((u, d))

    try:
        from scipy.sparse import csr_matrix
        from scipy.sparse.csgraph import dijkstra as sp_dijkstra

        use_scipy = True
    except Exception:
        use_scipy = False

    seed_r = max(12.0, 0.05 * max(cw, ch))
    geo_dists = np.zeros((len(bones), n_verts), dtype=np.float64)

    for b_idx, bone in enumerate(bones):
        a = np.array([float(bone["pos_x"]) - x0, float(bone["pos_y"]) - y0], dtype=np.float64)
        b = np.array([float(bone.get("tip_x", bone["pos_x"])) - x0, float(bone.get("tip_y", bone["pos_y"])) - y0], dtype=np.float64)
        d_seg = _point_to_segment_dist(pts, a, b)

        seed_indices = np.where(d_seg <= seed_r)[0]
        if len(seed_indices) < 3:
            seed_indices = np.argsort(d_seg)[: min(3, n_verts)]

        if use_scipy:
            b_rows = list(rows)
            b_cols = list(cols)
            b_vals = list(vals)
            src = n_verts
            for v_idx in seed_indices:
                w = max(1e-4, float(d_seg[v_idx]))
                b_rows.append(src)
                b_cols.append(int(v_idx))
                b_vals.append(w)
            graph = csr_matrix((b_vals, (b_rows, b_cols)), shape=(n_verts + 1, n_verts + 1))
            dist_row = sp_dijkstra(graph, directed=True, indices=src)[:n_verts]
        else:
            adj_list[n_verts] = [(int(v_idx), max(1e-4, float(d_seg[v_idx]))) for v_idx in seed_indices]
            dist_row = _dijkstra_fallback(adj_list, n_verts, n_verts + 1)

        inf_mask = ~np.isfinite(dist_row)
        if np.any(inf_mask):
            dist_row[inf_mask] = 1e4 + d_seg[inf_mask]
        geo_dists[b_idx] = dist_row

    sigma = max(10.0, 0.035 * max(cw, ch))
    fall = float(np.clip(falloff, 1.0, 6.0))
    raw_w = 1.0 / np.power(geo_dists + sigma, fall)

    n_bones = len(bones)
    top_k = max(1, min(int(max_influences), n_bones))
    weight_cols = np.zeros((n_bones, n_verts), dtype=np.float64)

    for v in range(n_verts):
        col = raw_w[:, v]
        order = np.argsort(-col)[:top_k]
        max_val = float(col[order[0]])
        kept_vals: list[tuple[int, float]] = []
        for bi in order:
            val = float(col[bi])
            if val >= 0.02 * max_val or not kept_vals:
                kept_vals.append((int(bi), val))
        total = sum(val for _, val in kept_vals) or 1.0
        rounded: list[tuple[int, float]] = [(bi, round(val / total, 4)) for bi, val in kept_vals]
        # Adjust strongest weight so sum is exact 1.0
        if rounded:
            diff = round(1.0 - sum(w for _, w in rounded), 4)
            top_bi, top_w = rounded[0]
            rounded[0] = (top_bi, round(max(0.0, top_w + diff), 4))
        for bi, w in rounded:
            weight_cols[bi, v] = w

    out_bones: list[dict[str, Any]] = []
    for b_idx, bone in enumerate(bones):
        nb = dict(bone)
        nb["weights"] = [float(x) for x in weight_cols[b_idx]]
        out_bones.append(nb)
    return out_bones


def build_skinned_mesh_rig(
    image_bytes: bytes,
    mode: str = "hybrid",
    key_color: str = "auto",
    ai_model: str = DEFAULT_AI_MODEL,
    chroma_sensitivity: float = 0.45,
    chroma_softness: float = 0.18,
    despill_strength: float = 0.90,
    erode_px: int = 0,
    denoise_specks: bool = False,
    facing: str = "side_right",
    neck_ratio: float = 0.40,
    hip_ratio: float = 0.69,
    mesh_density: int = 18,
    weight_falloff: float = 2.8,
) -> tuple[Image.Image, dict[str, Any], list[dict[str, Any]], tuple[int, int]]:
    """Build a single-image Polygon2D Delaunay skinned mesh and geodesic bone weights."""
    pil_src = Image.open(io.BytesIO(image_bytes)).convert("RGBA")
    arr_rgba = np.array(pil_src)
    alpha_existing = arr_rgba[:, :, 3]
    has_alpha = float(np.mean(alpha_existing < 240)) > 0.08 and float(np.mean(alpha_existing > 20)) > 0.02

    if has_alpha:
        rgba_img = pil_src
        alpha = alpha_existing
    else:
        bgr = cv2.cvtColor(arr_rgba[:, :, :3], cv2.COLOR_RGB2BGR)
        rgba_img, alpha, _ = matte_frame_bgr(
            bgr,
            mode=mode,
            ai_model=ai_model,
            key_color=key_color,
            chroma_sensitivity=chroma_sensitivity,
            chroma_softness=chroma_softness,
            despill_strength=despill_strength,
            erode_px=erode_px,
            denoise_specks=denoise_specks,
        )

    sheet_w, sheet_h = rgba_img.size
    ys, xs = np.where(alpha > 20)
    if len(xs) == 0 or len(ys) == 0:
        raise ValueError("未检测到有效的前景角色像素，请调整抠图参数")

    pad = 6
    x0 = max(0, int(xs.min()) - pad)
    y0 = max(0, int(ys.min()) - pad)
    x1 = min(sheet_w, int(xs.max()) + 1 + pad)
    y1 = min(sheet_h, int(ys.max()) + 1 + pad)
    cw = x1 - x0
    ch = y1 - y0
    sheet_bbox = [x0, y0, cw, ch]

    char_img = rgba_img.crop((x0, y0, x1, y1))
    alpha_crop = alpha[y0:y1, x0:x1]
    fg_crop = (alpha_crop > 25).astype(np.uint8)

    vertices, triangles, boundary_count = _triangulate_silhouette(alpha_crop, mesh_density=mesh_density)
    bones, slots = build_default_skinned_bones(
        fg_crop,
        sheet_bbox=sheet_bbox,
        facing=facing,
        neck_ratio=neck_ratio,
        hip_ratio=hip_ratio,
    )
    bones_weighted = compute_mesh_bone_weights(
        vertices=vertices,
        triangles=triangles,
        bones=bones,
        sheet_bbox=sheet_bbox,
        falloff=weight_falloff,
        max_influences=3,
    )

    skinned_mesh = {
        "texture_file": "character_matte.png",
        "rel_path": "rig/character_matte.png",
        "width": cw,
        "height": ch,
        "sheet_bbox": sheet_bbox,
        "vertices": vertices,
        "boundary_count": boundary_count,
        "internal_vertex_count": len(vertices) - boundary_count,
        "triangles": triangles,
        "bones": bones_weighted,
        "mesh_density": int(mesh_density),
        "weight_falloff": float(weight_falloff),
    }
    return char_img, skinned_mesh, slots, (sheet_w, sheet_h)


def recompute_skinned_mesh_weights(
    skinned_mesh: dict[str, Any],
    bones: list[dict[str, Any]],
    falloff: float = 2.8,
    max_influences: int = 3,
) -> dict[str, Any]:
    """Recompute geodesic bone weights for edited bones against an existing triangulated mesh."""
    vertices = skinned_mesh.get("vertices", [])
    triangles = skinned_mesh.get("triangles", [])
    sheet_bbox = skinned_mesh.get("sheet_bbox", [0, 0, skinned_mesh.get("width", 1), skinned_mesh.get("height", 1)])
    updated_bones = compute_mesh_bone_weights(
        vertices=vertices,
        triangles=triangles,
        bones=bones,
        sheet_bbox=sheet_bbox,
        falloff=falloff,
        max_influences=max_influences,
    )
    skinned_mesh["bones"] = updated_bones
    skinned_mesh["weight_falloff"] = float(falloff)
    return skinned_mesh
