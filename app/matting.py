from __future__ import annotations

import io
import logging
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image

from .config import DEFAULT_AI_MODEL

logger = logging.getLogger(__name__)

_REMBG_SESSIONS: dict[str, Any] = {}


def get_rembg_session(model_name: str = DEFAULT_AI_MODEL) -> Any:
    """Create and cache a rembg ONNX session for fast CPU reuse across frames."""
    if model_name not in _REMBG_SESSIONS:
        from rembg import new_session

        _REMBG_SESSIONS[model_name] = new_session(model_name, providers=["CPUExecutionProvider"])
    return _REMBG_SESSIONS[model_name]


def _sample_border_bgr(bgr: np.ndarray, patch: int = 16) -> np.ndarray:
    """Estimate background color from the four corners of a frame."""
    h, w = bgr.shape[:2]
    p = max(2, min(patch, h // 8, w // 8))
    corners = np.concatenate(
        [
            bgr[:p, :p].reshape(-1, 3),
            bgr[:p, w - p :].reshape(-1, 3),
            bgr[h - p :, :p].reshape(-1, 3),
            bgr[h - p :, w - p :].reshape(-1, 3),
        ],
        axis=0,
    )
    return np.median(corners, axis=0).astype(np.uint8)


def _hex_to_bgr(hex_color: str) -> np.ndarray:
    hx = hex_color.lstrip("#")
    if len(hx) != 6:
        return np.array([0, 255, 0], dtype=np.uint8)
    r, g, b = int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)
    return np.array([b, g, r], dtype=np.uint8)


def _resolve_bg_bgr(bgr: np.ndarray, key_color: str = "auto") -> np.ndarray:
    """Resolve background BGR color from preset name, hex string, or frame border median."""
    if key_color == "auto":
        return _sample_border_bgr(bgr)
    if key_color == "green":
        return np.array([0, 255, 0], dtype=np.uint8)
    if key_color == "magenta":
        return np.array([255, 0, 255], dtype=np.uint8)
    if key_color == "blue":
        return np.array([255, 71, 0], dtype=np.uint8)
    if key_color.startswith("#"):
        return _hex_to_bgr(key_color)
    return _sample_border_bgr(bgr)


def compute_chroma_alpha(
    bgr: np.ndarray,
    key_color: str = "auto",
    sensitivity: float = 0.45,
    softness: float = 0.18,
    denoise_specks: bool = True,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute a soft foreground alpha mask (0..255) for chroma/solid backgrounds.

    Returns (alpha_uint8, estimated_bg_bgr).
    """
    bg_bgr = _resolve_bg_bgr(bgr, key_color=key_color)

    b_c, g_c, r_c = [float(x) for x in bg_bgr]
    is_green_screen = g_c > max(r_c, b_c) + 25
    is_blue_screen = b_c > max(r_c, g_c) + 25
    is_magenta_screen = min(r_c, b_c) > g_c + 25

    sens = float(np.clip(sensitivity, 0.05, 0.95))
    soft = float(np.clip(softness, 0.02, 0.5))

    if is_green_screen or is_blue_screen or is_magenta_screen:
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV).astype(np.float32)
        bg_hsv = cv2.cvtColor(bg_bgr.reshape(1, 1, 3), cv2.COLOR_BGR2HSV).astype(np.float32)[0, 0]

        # Circular hue distance on OpenCV 0..179 scale
        hue_diff = np.abs(hsv[:, :, 0] - bg_hsv[0])
        hue_dist = np.minimum(hue_diff, 180.0 - hue_diff) / 90.0  # 0..1

        b, g, r = bgr[:, :, 0].astype(np.float32), bgr[:, :, 1].astype(np.float32), bgr[:, :, 2].astype(np.float32)
        if is_green_screen:
            dom = (g - np.maximum(r, b)) / 255.0
        elif is_blue_screen:
            dom = (b - np.maximum(r, g)) / 255.0
        else:
            dom = (np.minimum(r, b) - g) / 255.0

        sat_ok = np.clip((hsv[:, :, 1] - 35.0) / 80.0, 0.0, 1.0)
        val_ok = np.clip((hsv[:, :, 2] - 25.0) / 60.0, 0.0, 1.0)
        hue_ok = np.clip(1.0 - hue_dist / (0.18 + 0.28 * sens), 0.0, 1.0)

        # Higher score => more likely background
        bg_score = dom * sat_ok * val_ok * hue_ok
        low = max(0.02, 0.24 * (1.0 - sens))
        high = low + soft * 0.45
        fg_alpha = 1.0 - np.clip((bg_score - low) / max(1e-4, high - low), 0.0, 1.0)
    else:
        # Fallback for white / neutral solid background using Lab color distance
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
        bg_lab = cv2.cvtColor(bg_bgr.reshape(1, 1, 3), cv2.COLOR_BGR2LAB).astype(np.float32)[0, 0]
        dist = np.linalg.norm(lab - bg_lab, axis=2) / 100.0
        low = 0.08 + 0.16 * (1.0 - sens)
        high = low + soft * 0.35
        fg_alpha = np.clip((dist - low) / max(1e-4, high - low), 0.0, 1.0)

    alpha = np.clip(fg_alpha * 255.0, 0, 255).astype(np.uint8)

    if denoise_specks:
        # Clean tiny isolated noise specks in background (optional for thin-line paper cutouts)
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        fg_bin = (alpha > 128).astype(np.uint8)
        fg_bin = cv2.morphologyEx(fg_bin, cv2.MORPH_OPEN, kernel, iterations=1)
        allowed = cv2.dilate(fg_bin, kernel, iterations=2)
        alpha = np.where(allowed > 0, alpha, 0).astype(np.uint8)
    return alpha, bg_bgr


def compute_vfx_luma_alpha(
    bgr: np.ndarray,
    sensitivity: float = 0.45,
    softness: float = 0.18,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute smooth semi-transparent alpha from black-background VFX frames (preserves fire/smoke glow)."""
    bgr_f = bgr.astype(np.float32) / 255.0
    luma_max = np.max(bgr_f, axis=2)
    luma_mean = np.mean(bgr_f, axis=2)
    # Combine peak channel and perceptual luma so bright saturated embers stay vivid
    signal = 0.7 * luma_max + 0.3 * luma_mean

    sens = float(np.clip(sensitivity, 0.05, 0.95))
    soft = float(np.clip(softness, 0.02, 0.5))
    # Higher sensitivity => slightly lower black cutoff threshold
    black_floor = max(0.015, 0.14 * (1.0 - sens))
    ramp = max(0.08, 0.25 + soft * 0.85)
    alpha_f = np.clip((signal - black_floor) / ramp, 0.0, 1.0)
    # Soft gamma lift for semi-transparent glows
    alpha_f = np.power(alpha_f, 0.82)
    alpha = np.clip(alpha_f * 255.0, 0, 255).astype(np.uint8)
    black_bg = np.array([0, 0, 0], dtype=np.uint8)
    return alpha, black_bg


def compute_ai_alpha(bgr: np.ndarray, model_name: str = DEFAULT_AI_MODEL) -> np.ndarray:
    """Run rembg ONNX model on CPU and return single-channel alpha mask (0..255)."""
    from rembg import remove

    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    pil_img = Image.fromarray(rgb)
    session = get_rembg_session(model_name)
    mask = remove(pil_img, session=session, only_mask=True)
    return np.array(mask.convert("L"), dtype=np.uint8)


def despill_bgr_edges(
    bgr: np.ndarray,
    alpha: np.ndarray,
    bg_bgr: np.ndarray,
    strength: float = 0.85,
) -> np.ndarray:
    """Suppress green/blue/magenta background color spill near sprite edges while preserving interior RGB."""
    if strength <= 0.0:
        return bgr

    b_c, g_c, r_c = [float(x) for x in bg_bgr]
    is_green = g_c > max(r_c, b_c) + 25
    is_blue = b_c > max(r_c, g_c) + 25
    is_magenta = min(r_c, b_c) > g_c + 25
    if not (is_green or is_blue or is_magenta):
        return bgr

    out = bgr.astype(np.float32).copy()
    # Target semi-transparent boundary pixels + thin 3px edge band
    edge_band = ((alpha > 0) & (alpha < 252)).astype(np.uint8)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    edge_band = cv2.dilate(edge_band, kernel, iterations=1)
    # Also softly cover anti-aliased fringe
    mask_f = np.clip(edge_band.astype(np.float32) * strength, 0.0, 1.0)

    b, g, r = out[:, :, 0], out[:, :, 1], out[:, :, 2]
    if is_green:
        limit = np.maximum(r, b)
        excess = np.maximum(0.0, g - limit)
        out[:, :, 1] = g - excess * mask_f
    elif is_blue:
        limit = np.maximum(r, g)
        excess = np.maximum(0.0, b - limit)
        out[:, :, 0] = b - excess * mask_f
    elif is_magenta:
        limit = g
        out[:, :, 2] = r - np.maximum(0.0, r - limit) * mask_f * 0.7
        out[:, :, 0] = b - np.maximum(0.0, b - limit) * mask_f * 0.7

    return np.clip(out, 0, 255).astype(np.uint8)


def _is_chroma_screen_bgr(bg_bgr: np.ndarray) -> bool:
    b_c, g_c, r_c = [float(x) for x in bg_bgr]
    return (g_c > max(r_c, b_c) + 25) or (b_c > max(r_c, g_c) + 25) or (min(r_c, b_c) > g_c + 25)


def composite_rgba(
    bgr: np.ndarray,
    alpha: np.ndarray,
    bg_bgr: np.ndarray | None = None,
    despill_strength: float = 0.85,
    preserve_soft_alpha: bool = False,
) -> Image.Image:
    """Unmix chroma or black-VFX fringe on semi-transparent edges, despill, and attach alpha mask."""
    alpha_clean = alpha.astype(np.uint8) if preserve_soft_alpha else np.where(alpha < 20, 0, alpha).astype(np.uint8)
    clean_bgr = bgr
    if preserve_soft_alpha:
        # Un-premultiply dark background on semi-transparent VFX glow pixels so edges don't look muddy
        a_f = alpha_clean.astype(np.float32) / 255.0
        glow = (alpha_clean > 0) & (alpha_clean < 250)
        if np.any(glow):
            bgr_f = clean_bgr.astype(np.float32)
            a_safe = np.maximum(a_f, 0.16)[:, :, None]
            unpremul = np.clip(bgr_f / a_safe, 0.0, 255.0)
            blend = float(np.clip(despill_strength, 0.0, 1.0))
            bgr_f[glow] = bgr_f[glow] * (1.0 - blend * 0.85) + unpremul[glow] * (blend * 0.85)
            clean_bgr = np.clip(bgr_f, 0, 255).astype(np.uint8)
    elif bg_bgr is not None and despill_strength > 0:
        a_f = alpha_clean.astype(np.float32) / 255.0
        edge = (alpha_clean >= 20) & (alpha_clean < 248)
        if np.any(edge):
            bgr_f = clean_bgr.astype(np.float32)
            bg_f = bg_bgr.astype(np.float32).reshape(1, 1, 3)
            a_safe = np.maximum(a_f, 0.28)[:, :, None]
            unmixed = np.clip((bgr_f - (1.0 - a_f[:, :, None]) * bg_f) / a_safe, 0.0, 255.0)
            blend = float(np.clip(despill_strength, 0.0, 1.0))
            bgr_f[edge] = bgr_f[edge] * (1.0 - blend) + unmixed[edge] * blend
            clean_bgr = np.clip(bgr_f, 0, 255).astype(np.uint8)
        clean_bgr = despill_bgr_edges(clean_bgr, alpha_clean, bg_bgr, strength=despill_strength)
    rgb = cv2.cvtColor(clean_bgr, cv2.COLOR_BGR2RGB)
    rgba = np.dstack([rgb, alpha_clean])
    return Image.fromarray(rgba, mode="RGBA")


def matte_frame_bgr(
    bgr: np.ndarray,
    mode: str = "hybrid",
    ai_model: str = DEFAULT_AI_MODEL,
    key_color: str = "auto",
    chroma_sensitivity: float = 0.45,
    chroma_softness: float = 0.18,
    despill_strength: float = 0.85,
    erode_px: int = 0,
    denoise_specks: bool = True,
) -> tuple[Image.Image, np.ndarray, str]:
    """Run matting on a single BGR frame.

    Modes:
      - hybrid: ROI-cropped AI (isnet-anime) support + crisp chroma edges for chroma screens
      - chroma: Fast pure OpenCV chroma keying (zero AI model download, instant on CPU)
      - ai_only: Pure rembg AI segmentation (best for non-solid backgrounds)
      - vfx_luma: Smooth black-background luma alpha for semi-transparent VFX (fire, smoke, bubbles)

    Returns (rgba_pil, alpha_uint8, actual_mode_used).
    """
    if mode == "vfx_luma":
        alpha, bg_bgr = compute_vfx_luma_alpha(
            bgr,
            sensitivity=chroma_sensitivity,
            softness=chroma_softness,
        )
        if erode_px > 0:
            k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (erode_px * 2 + 1, erode_px * 2 + 1))
            alpha = cv2.erode(alpha, k, iterations=1)
        elif erode_px < 0:
            k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (abs(erode_px) * 2 + 1, abs(erode_px) * 2 + 1))
            alpha = cv2.dilate(alpha, k, iterations=1)
        rgba_img = composite_rgba(
            bgr,
            alpha,
            bg_bgr=bg_bgr,
            despill_strength=despill_strength,
            preserve_soft_alpha=True,
        )
        return rgba_img, alpha, "vfx_luma"

    chroma_alpha, bg_bgr = compute_chroma_alpha(
        bgr,
        key_color=key_color,
        sensitivity=chroma_sensitivity,
        softness=chroma_softness,
        denoise_specks=denoise_specks,
    )

    actual_mode = mode
    if mode == "chroma":
        alpha = chroma_alpha
    elif mode == "ai_only":
        try:
            alpha = compute_ai_alpha(bgr, model_name=ai_model)
        except Exception as exc:
            logger.warning("AI matting failed (%s), falling back to chroma: %s", ai_model, exc)
            alpha = chroma_alpha
            actual_mode = "chroma_fallback"
    else:
        # hybrid
        try:
            h, w = bgr.shape[:2]
            ys, xs = np.where(chroma_alpha > 20)
            if len(xs) > 0 and len(ys) > 0:
                pad = 48
                x0 = max(0, int(xs.min()) - pad)
                x1 = min(w, int(xs.max()) + 1 + pad)
                y0 = max(0, int(ys.min()) - pad)
                y1 = min(h, int(ys.max()) + 1 + pad)
                roi_ai = compute_ai_alpha(bgr[y0:y1, x0:x1], model_name=ai_model)
                ai_alpha = np.zeros((h, w), dtype=np.uint8)
                ai_alpha[y0:y1, x0:x1] = roi_ai
            else:
                ai_alpha = compute_ai_alpha(bgr, model_name=ai_model)

            if _is_chroma_screen_bgr(bg_bgr):
                # Keep razor-sharp chroma edge while AI gates valid character region
                kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
                ai_support = cv2.dilate((ai_alpha > 80).astype(np.uint8), kernel, iterations=1)
                alpha = np.where(ai_support > 0, chroma_alpha, 0).astype(np.uint8)
            else:
                alpha = np.minimum(ai_alpha, chroma_alpha)
        except Exception as exc:
            logger.warning("AI matting failed in hybrid mode (%s), falling back to chroma: %s", ai_model, exc)
            alpha = chroma_alpha
            actual_mode = "chroma_fallback"

    if erode_px > 0:
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (erode_px * 2 + 1, erode_px * 2 + 1))
        alpha = cv2.erode(alpha, k, iterations=1)
    elif erode_px < 0:
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (abs(erode_px) * 2 + 1, abs(erode_px) * 2 + 1))
        alpha = cv2.dilate(alpha, k, iterations=1)

    alpha = np.where(alpha < 20, 0, alpha).astype(np.uint8)
    rgba_img = composite_rgba(bgr, alpha, bg_bgr=bg_bgr, despill_strength=despill_strength)
    return rgba_img, alpha, actual_mode


def inspect_video(video_path: Path) -> dict[str, Any]:
    """Read video stream metadata via OpenCV."""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise ValueError(f"无法打开视频文件: {video_path.name}")
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        duration = total_frames / fps if fps > 0 and total_frames > 0 else 0.0
        return {
            "fps": round(fps, 3),
            "total_frames": total_frames,
            "width": width,
            "height": height,
            "duration": round(duration, 3),
        }
    finally:
        cap.release()


def _find_best_loop_segment(
    cap: cv2.VideoCapture,
    raw_frames: list[np.ndarray],
    start_idx: int,
    end_idx: int,
    src_fps: float,
    key_color: str = "auto",
    allow_shift_start: bool = True,
) -> tuple[int, int, float] | None:
    """Find the cleanest steady-state loop [loop_start, loop_end) via pose+velocity continuity."""
    total_span = end_idx - start_idx + 1
    min_cycle = max(10, int(round(src_fps * 0.5)))
    max_cycle = min(total_span - 2, max(min_cycle + 4, int(round(src_fps * 2.5))))
    if total_span <= min_cycle + 3:
        return None

    frames_bgr: list[np.ndarray] = []
    if raw_frames:
        frames_bgr = raw_frames[start_idx : end_idx + 1]
    else:
        cap.set(cv2.CAP_PROP_POS_FRAMES, start_idx)
        for _ in range(total_span):
            ok, frm = cap.read()
            if not ok or frm is None:
                break
            frames_bgr.append(frm)

    n = len(frames_bgr)
    if n <= min_cycle + 3:
        return None

    # Estimate coarse character ROI across a few frames so green screen doesn't dilute pose MAD
    fh, fw = frames_bgr[0].shape[:2]
    roi_boxes: list[list[int]] = []
    sample_positions = sorted(set(int(round(x)) for x in np.linspace(0, n - 1, min(6, n))))
    for sp in sample_positions:
        ca, _ = compute_chroma_alpha(frames_bgr[sp], key_color=key_color, sensitivity=0.45, softness=0.18)
        b = _alpha_bbox(ca)
        if b is not None:
            roi_boxes.append(b)

    if roi_boxes:
        pad = 24
        rx0 = max(0, min(b[0] for b in roi_boxes) - pad)
        ry0 = max(0, min(b[1] for b in roi_boxes) - pad)
        rx1 = min(fw, max(b[0] + b[2] for b in roi_boxes) + pad)
        ry1 = min(fh, max(b[1] + b[3] for b in roi_boxes) + pad)
    else:
        rx0, ry0, rx1, ry1 = 0, 0, fw, fh

    thumbs = [cv2.resize(frm[ry0:ry1, rx0:rx1], (64, 80)).astype(np.float32) for frm in frames_bgr]

    if allow_shift_start and n > int(round(src_fps * 2.2)):
        search_start = min(int(round(src_fps * 0.6)), n // 4)
        start_candidates = list(range(search_start, max(search_start + 1, n - min_cycle - 2), 2))
    else:
        start_candidates = [0]

    best_score = float("inf")
    best_pair: tuple[int, int] | None = None

    for i in start_candidates:
        j_hi = min(n - 2, i + max_cycle)
        for j in range(i + min_cycle, j_hi + 1):
            m = (i + j) // 2
            q = (i + m) // 2
            motion = max(
                float(np.mean(np.abs(thumbs[i] - thumbs[m]))),
                float(np.mean(np.abs(thumbs[i] - thumbs[q]))),
            )
            if motion <= 2.5:
                continue
            d0 = float(np.mean(np.abs(thumbs[i] - thumbs[j])))
            d1 = float(np.mean(np.abs(thumbs[i + 1] - thumbs[j + 1])))
            score = d0 + d1
            if score < best_score:
                best_score = score
                best_pair = (i, j)

    if best_pair is None:
        return None
    return start_idx + best_pair[0], start_idx + best_pair[1], round(best_score, 2)


def extract_and_matte_video(
    video_path: Path,
    frames_dir: Path,
    target_fps: float = 12.0,
    max_frames: int = 32,
    start_sec: float = 0.0,
    end_sec: float | None = None,
    mode: str = "hybrid",
    ai_model: str = DEFAULT_AI_MODEL,
    key_color: str = "auto",
    chroma_sensitivity: float = 0.45,
    chroma_softness: float = 0.18,
    despill_strength: float = 0.85,
    erode_px: int = 0,
    sampling_mode: str = "auto_loop",
    denoise_specks: bool = True,
) -> dict[str, Any]:
    """Extract sampled frames from a video, apply matting, and union-crop around the character."""
    frames_dir.mkdir(parents=True, exist_ok=True)
    for old in frames_dir.glob("*.png"):
        old.unlink()

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise ValueError(f"无法读取视频: {video_path.name}")

    try:
        src_fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)

        if total_frames <= 0:
            raw_frames: list[np.ndarray] = []
            while True:
                ok, frm = cap.read()
                if not ok:
                    break
                raw_frames.append(frm)
            total_frames = len(raw_frames)
            if total_frames == 0:
                raise ValueError("视频中未检测到有效画面帧")
        else:
            raw_frames = []

        start_idx = max(0, int(round(start_sec * src_fps)))
        end_idx = (
            total_frames - 1
            if end_sec is None or end_sec <= 0
            else min(total_frames - 1, int(round(end_sec * src_fps)))
        )
        if end_idx < start_idx:
            end_idx = start_idx

        detected_loop_sec: float | None = None
        loop_seam_score: float | None = None
        if sampling_mode == "auto_loop" and (end_sec is None or end_sec <= 0):
            loop_seg = _find_best_loop_segment(
                cap,
                raw_frames,
                start_idx,
                end_idx,
                src_fps,
                key_color=key_color,
                allow_shift_start=(start_sec <= 0),
            )
            if loop_seg is not None:
                loop_start, loop_end, loop_seam_score = loop_seg
                detected_loop_sec = round((loop_end - loop_start) / src_fps, 3) if src_fps > 0 else None
                cycle_end = loop_end - 1
                cycle_span = cycle_end - loop_start + 1
                desired_count = max(2, min(int(max_frames), cycle_span))
                if target_fps > 0 and src_fps > 0:
                    by_fps = max(2, int(round((cycle_span / src_fps) * target_fps)))
                    desired_count = min(desired_count, by_fps)
                indices = sorted(set(int(round(x)) for x in np.linspace(loop_start, cycle_end, desired_count)))
            else:
                step = max(1.0, src_fps / target_fps) if (target_fps > 0 and src_fps > 0) else 1.0
                indices = []
                pos = float(start_idx)
                while int(round(pos)) <= end_idx and len(indices) < int(max_frames):
                    idx = int(round(pos))
                    if not indices or idx > indices[-1]:
                        indices.append(idx)
                    pos += step
        elif sampling_mode == "consecutive_fps":
            step = max(1.0, src_fps / target_fps) if (target_fps > 0 and src_fps > 0) else 1.0
            indices = []
            pos = float(start_idx)
            while int(round(pos)) <= end_idx and len(indices) < int(max_frames):
                idx = int(round(pos))
                if not indices or idx > indices[-1]:
                    indices.append(idx)
                pos += step
        else:
            span = end_idx - start_idx + 1
            desired_count = max(1, min(int(max_frames), span))
            if target_fps > 0 and src_fps > 0:
                by_fps = max(1, int(round((span / src_fps) * target_fps)))
                desired_count = min(desired_count, by_fps)
            if desired_count == 1:
                indices = [start_idx]
            else:
                indices = sorted(set(int(round(x)) for x in np.linspace(start_idx, end_idx, desired_count)))

        buffered: list[tuple[int, np.ndarray, Image.Image, np.ndarray]] = []
        actual_modes: set[str] = set()
        bboxes: list[list[int]] = []

        for frame_idx in indices:
            if raw_frames:
                bgr = raw_frames[frame_idx]
            else:
                cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
                ok, bgr = cap.read()
                if not ok or bgr is None:
                    continue

            rgba_img, alpha, used_mode = matte_frame_bgr(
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
            actual_modes.add(used_mode)
            bbox = _alpha_bbox(alpha)
            if bbox is not None:
                bboxes.append(bbox)
            buffered.append((frame_idx, bgr, rgba_img, alpha))

        # Union character ROI auto-crop so character fills previews & mask editor cleanly
        crop_box: tuple[int, int, int, int] | None = None
        if bboxes and buffered:
            fh, fw = buffered[0][1].shape[:2]
            pad = 40
            ux0 = max(0, min(b[0] for b in bboxes) - pad)
            uy0 = max(0, min(b[1] for b in bboxes) - pad)
            ux1 = min(fw, max(b[0] + b[2] for b in bboxes) + pad)
            uy1 = min(fh, max(b[1] + b[3] for b in bboxes) + pad)
            if (ux1 - ux0) < fw or (uy1 - uy0) < fh:
                crop_box = (ux0, uy0, ux1, uy1)
                width, height = ux1 - ux0, uy1 - uy0

        extracted_meta: list[dict[str, Any]] = []
        for seq_idx, (frame_idx, bgr, rgba_img, alpha) in enumerate(buffered):
            if crop_box is not None:
                ux0, uy0, ux1, uy1 = crop_box
                bgr = bgr[uy0:uy1, ux0:ux1]
                alpha = alpha[uy0:uy1, ux0:ux1]
                rgba_img = rgba_img.crop((ux0, uy0, ux1, uy1))

            src_name = f"source_{seq_idx:03d}.png"
            mask_name = f"mask_{seq_idx:03d}.png"
            out_name = f"frame_{seq_idx:03d}.png"

            cv2.imwrite(str(frames_dir / src_name), bgr)
            Image.fromarray(alpha, mode="L").save(frames_dir / mask_name)
            rgba_img.save(frames_dir / out_name)

            extracted_meta.append(
                {
                    "index": seq_idx,
                    "source_frame_index": frame_idx,
                    "timestamp": round(frame_idx / src_fps, 3) if src_fps > 0 else 0.0,
                    "source_file": src_name,
                    "mask_file": mask_name,
                    "output_file": out_name,
                    "selected": True,
                    "bbox": _alpha_bbox(alpha),
                }
            )

        sampled_start_sec = round(indices[0] / src_fps, 3) if indices and src_fps > 0 else 0.0
        sampled_end_sec = round(indices[-1] / src_fps, 3) if indices and src_fps > 0 else 0.0
        span_sec = sampled_end_sec - sampled_start_sec
        actual_fps = round((len(indices) - 1) / span_sec, 2) if len(indices) > 1 and span_sec > 0 else round(target_fps, 2)

        return {
            "source_fps": round(src_fps, 3),
            "source_total_frames": total_frames,
            "width": width,
            "height": height,
            "extracted_count": len(extracted_meta),
            "matting_mode_used": ", ".join(sorted(actual_modes)),
            "sampling_mode": sampling_mode,
            "sampled_start_sec": sampled_start_sec,
            "sampled_end_sec": sampled_end_sec,
            "actual_fps": actual_fps,
            "detected_loop_sec": detected_loop_sec,
            "loop_seam_score": loop_seam_score,
            "frames": extracted_meta,
        }
    finally:
        cap.release()


def reapply_mask_edit(
    frames_dir: Path,
    source_file: str,
    mask_file: str,
    output_file: str,
    new_mask_bytes: bytes,
    key_color: str = "auto",
    despill_strength: float = 0.85,
) -> dict[str, Any]:
    """Update a frame's alpha mask from manual brush edits while preserving original RGB."""
    bgr = cv2.imread(str(frames_dir / source_file), cv2.IMREAD_COLOR)
    if bgr is None:
        raise FileNotFoundError(f"找不到源帧: {source_file}")

    mask_img = Image.open(io.BytesIO(new_mask_bytes)).convert("L")
    if mask_img.size != (bgr.shape[1], bgr.shape[0]):
        mask_img = mask_img.resize((bgr.shape[1], bgr.shape[0]), Image.Resampling.BILINEAR)
    alpha = np.array(mask_img, dtype=np.uint8)

    bg_bgr = _resolve_bg_bgr(bgr, key_color=key_color)
    rgba_img = composite_rgba(bgr, alpha, bg_bgr=bg_bgr, despill_strength=despill_strength)
    mask_img.save(frames_dir / mask_file)
    rgba_img.save(frames_dir / output_file)
    return {"bbox": _alpha_bbox(alpha)}


def _alpha_bbox(alpha: np.ndarray, threshold: int = 16) -> list[int] | None:
    ys, xs = np.where(alpha > threshold)
    if len(xs) == 0 or len(ys) == 0:
        return None
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    return [x0, y0, x1 - x0, y1 - y0]


def align_and_normalize_frames(
    frame_paths: list[Path],
    align_mode: str = "bottom_center",
    padding: int = 16,
    target_cell_size: tuple[int, int] | None = None,
) -> tuple[list[Image.Image], tuple[int, int]]:
    """Align selected transparent frames into uniform cell dimensions.

    align_mode:
      - bottom_center: aligns each frame's character foot-bottom center (prevents sliding)
      - center: centers character bounding box in cell
      - original: keeps original frame coordinates cropped to union bounding box
    """
    images: list[Image.Image] = []
    bboxes: list[tuple[int, int, int, int] | None] = []
    for p in frame_paths:
        img = Image.open(p).convert("RGBA")
        images.append(img)
        alpha = np.array(img.getchannel("A"))
        bbox = _alpha_bbox(alpha)
        bboxes.append(tuple(bbox) if bbox else None)

    valid = [b for b in bboxes if b is not None]
    if not valid:
        w, h = images[0].size
        return images, (w, h)

    if align_mode == "original":
        ux0 = min(b[0] for b in valid)
        uy0 = min(b[1] for b in valid)
        ux1 = max(b[0] + b[2] for b in valid)
        uy1 = max(b[1] + b[3] for b in valid)
        cw = (ux1 - ux0) + padding * 2
        ch = (uy1 - uy0) + padding * 2
        if target_cell_size:
            cw, ch = target_cell_size
        aligned: list[Image.Image] = []
        for img in images:
            cropped = img.crop((ux0, uy0, ux1, uy1))
            cell = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
            ox = (cw - cropped.width) // 2
            oy = (ch - cropped.height) // 2
            cell.paste(cropped, (ox, oy), cropped)
            aligned.append(cell)
        return aligned, (cw, ch)

    max_w = max(b[2] for b in valid)
    max_h = max(b[3] for b in valid)
    cw = target_cell_size[0] if target_cell_size else max_w + padding * 2
    ch = target_cell_size[1] if target_cell_size else max_h + padding * 2

    aligned = []
    for img, b in zip(images, bboxes):
        cell = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        if b is None:
            aligned.append(cell)
            continue
        x, y, w, h = b
        crop = img.crop((x, y, x + w, y + h))
        if align_mode == "bottom_center":
            ox = (cw - w) // 2
            oy = ch - padding - h
        else:
            ox = (cw - w) // 2
            oy = (ch - h) // 2
        cell.paste(crop, (ox, oy), crop)
        aligned.append(cell)
    return aligned, (cw, ch)


def _apply_uniform_outline(rgba: Image.Image, outline_hex: str, outline_px: int) -> Image.Image:
    """Add an exterior solid ink outline around opaque pixels without covering interior art."""
    if outline_px <= 0 or not outline_hex:
        return rgba
    hx = outline_hex.lstrip("#")
    if len(hx) != 6:
        return rgba
    r, g, b = int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)

    arr = np.array(rgba.convert("RGBA"))
    pad = outline_px + 2
    padded = np.pad(arr, ((pad, pad), (pad, pad), (0, 0)), mode="constant", constant_values=0)
    alpha = padded[:, :, 3]
    fg_mask = (alpha > 100).astype(np.uint8) * 255
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (outline_px * 2 + 1, outline_px * 2 + 1))
    dilated = cv2.dilate(fg_mask, k, iterations=1)
    ring = np.maximum(0, dilated.astype(np.int16) - alpha.astype(np.int16)).astype(np.uint8)

    out = padded.copy()
    ring_idx = ring > 0
    out[ring_idx, 0] = r
    out[ring_idx, 1] = g
    out[ring_idx, 2] = b
    out[ring_idx, 3] = np.maximum(out[ring_idx, 3], ring[ring_idx])
    return Image.fromarray(out, mode="RGBA")


def process_static_asset(
    image_bytes: bytes,
    mode: str = "chroma",
    key_color: str = "auto",
    ai_model: str = DEFAULT_AI_MODEL,
    chroma_sensitivity: float = 0.45,
    chroma_softness: float = 0.18,
    despill_strength: float = 0.85,
    denoise_specks: bool = False,
    target_size: int = 128,
    padding: int = 8,
    outline_hex: str = "",
    outline_px: int = 0,
) -> tuple[Image.Image, dict[str, Any]]:
    """Matte, optionally outline, tightly crop, and fit a static prop/icon into target_size."""
    pil_src = Image.open(io.BytesIO(image_bytes)).convert("RGBA")
    arr_rgba = np.array(pil_src)
    alpha_existing = arr_rgba[:, :, 3]
    has_alpha = float(np.mean(alpha_existing < 240)) > 0.08 and float(np.mean(alpha_existing > 20)) > 0.02

    if mode == "keep_alpha" or (has_alpha and mode != "vfx_luma"):
        rgba_img = pil_src
        used_mode = "existing_alpha"
    else:
        bgr = cv2.cvtColor(arr_rgba[:, :, :3], cv2.COLOR_RGB2BGR)
        rgba_img, _, used_mode = matte_frame_bgr(
            bgr,
            mode=mode if mode != "keep_alpha" else "chroma",
            ai_model=ai_model,
            key_color=key_color,
            chroma_sensitivity=chroma_sensitivity,
            chroma_softness=chroma_softness,
            despill_strength=despill_strength,
            denoise_specks=denoise_specks,
        )

    if outline_px > 0 and outline_hex:
        rgba_img = _apply_uniform_outline(rgba_img, outline_hex=outline_hex, outline_px=outline_px)

    alpha = np.array(rgba_img.getchannel("A"))
    bbox = _alpha_bbox(alpha, threshold=10)
    if bbox is not None:
        x, y, w, h = bbox
        rgba_img = rgba_img.crop((x, y, x + w, y + h))

    cw, ch = rgba_img.size
    if target_size > 0:
        inner = max(8, target_size - padding * 2)
        longest = max(cw, ch, 1)
        scale = min(float(inner) / float(longest), float(inner) / 1.0)
        nw = max(1, int(round(cw * scale)))
        nh = max(1, int(round(ch * scale)))
        resized = rgba_img.resize((nw, nh), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (target_size, target_size), (0, 0, 0, 0))
        canvas.paste(resized, ((target_size - nw) // 2, (target_size - nh) // 2), resized)
        final_img = canvas
    else:
        final_img = rgba_img

    return final_img, {
        "mode_used": used_mode,
        "width": final_img.width,
        "height": final_img.height,
        "cropped_size": [cw, ch],
    }


def _tight_crop_part(
    rgba_img: Image.Image,
    mask_u8: np.ndarray,
    padding: int = 4,
) -> tuple[Image.Image, Image.Image, Image.Image, list[int], int] | None:
    ys, xs = np.where(mask_u8 > 25)
    area = int(len(xs))
    if area < 80:
        return None
    w_img, h_img = rgba_img.size
    x0 = max(0, int(xs.min()) - padding)
    y0 = max(0, int(ys.min()) - padding)
    x1 = min(w_img, int(xs.max()) + 1 + padding)
    y1 = min(h_img, int(ys.max()) + 1 + padding)

    arr = np.array(rgba_img).copy()
    sub_rgba = arr[y0:y1, x0:x1].copy()
    sub_mask = mask_u8[y0:y1, x0:x1]
    sub_alpha = np.minimum(sub_rgba[:, :, 3], sub_mask).astype(np.uint8)
    sub_rgba[:, :, 3] = sub_alpha

    part_img = Image.fromarray(sub_rgba, mode="RGBA")
    source_img = Image.fromarray(arr[y0:y1, x0:x1, :3], mode="RGB")
    mask_img = Image.fromarray(sub_alpha, mode="L")
    return part_img, source_img, mask_img, [x0, y0, x1 - x0, y1 - y0], area


def decompose_whole_character(
    rgba_img: Image.Image,
    alpha: np.ndarray,
    bbox: tuple[int, int, int, int],
    neck_ratio: float = 0.40,
    hip_ratio: float = 0.69,
    overlap_px: int = 8,
    padding: int = 4,
    facing: str = "side_right",
) -> list[dict[str, Any]]:
    """Auto-decompose a single full-body character sprite into modular skeletal parts with rounded joint caps."""
    bx, by, bw, bh = bbox
    fg = (alpha > 25).astype(np.uint8)
    sheet_h, sheet_w = fg.shape

    # 1. Refine neck cut row (narrowest horizontal span near configured neck_ratio)
    neck_guess = by + int(round(float(np.clip(neck_ratio, 0.22, 0.55)) * bh))
    ny_lo = max(by + int(0.28 * bh), neck_guess - int(0.08 * bh))
    ny_hi = min(by + int(0.52 * bh), neck_guess + int(0.08 * bh))
    best_neck_y = neck_guess
    best_span = 10**9
    for y in range(ny_lo, max(ny_lo + 1, ny_hi)):
        xs = np.where(fg[y, bx:bx + bw] > 0)[0]
        if len(xs) > 4:
            span = int(xs.max() - xs.min())
            if span < best_span:
                best_span = span
                best_neck_y = y
    neck_y = int(round(0.5 * neck_guess + 0.5 * best_neck_y))

    # 2. Refine hip cut row (where legs begin to separate)
    hip_guess = by + int(round(float(np.clip(hip_ratio, 0.56, 0.84)) * bh))
    hy_lo = max(neck_y + int(0.15 * bh), hip_guess - int(0.06 * bh))
    hy_hi = min(by + int(0.84 * bh), hip_guess + int(0.08 * bh))
    hip_y = hip_guess
    for y in range(hy_lo, max(hy_lo + 1, hy_hi)):
        row_seg = fg[y, bx:bx + bw]
        num_c, _ = cv2.connectedComponents(row_seg.reshape(1, -1), connectivity=8)
        if num_c >= 3:  # background + >=2 leg components
            hip_y = y
            break
    hip_y = int(round(0.55 * hip_guess + 0.45 * hip_y))

    # 3. Torso median bounds inside [neck_y .. hip_y] (ignores wide hat brims!)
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
    torso_cx = int(round((torso_l + torso_r) * 0.5))
    core_l = int(round(torso_l + 0.28 * body_w))
    core_r = int(round(torso_r - 0.24 * body_w))
    if core_r - core_l < 16:
        core_l = torso_cx - 12
        core_r = torso_cx + 12

    # 4. Find leg separation X below hip_y
    sx_lo = max(bx, torso_l + int(0.20 * body_w))
    sx_hi = min(bx + bw, torso_r - int(0.15 * body_w))
    leg_split_x = torso_cx
    if sx_hi > sx_lo + 4 and hip_y < by + bh - 4:
        col_sums = fg[hip_y:by + bh, sx_lo:sx_hi].sum(axis=0)
        leg_split_x = sx_lo + int(np.argmin(col_sums))

    ov = max(4, overlap_px)
    ov_h = max(2, ov // 2)

    def _capsule_mask(
        x_a: int,
        y_a: int,
        x_b: int,
        y_b: int,
        caps: list[tuple[int, int, int, int]] | None = None,
    ) -> np.ndarray:
        """Create a soft-joint part alpha mask combining a core region with optional elliptical joint caps."""
        region = np.zeros((sheet_h, sheet_w), dtype=np.uint8)
        xa = max(0, x_a)
        ya = max(0, y_a)
        xb = min(sheet_w, x_b)
        yb = min(sheet_h, y_b)
        if xb > xa and yb > ya:
            region[ya:yb, xa:xb] = 255
        if caps:
            for cx_p, cy_p, rx_p, ry_p in caps:
                cv2.ellipse(
                    region,
                    (int(cx_p), int(cy_p)),
                    (max(2, int(rx_p)), max(2, int(ry_p))),
                    0.0,
                    0.0,
                    360.0,
                    255,
                    -1,
                )
        return np.where(region > 0, alpha, 0).astype(np.uint8)

    cap_r = max(10, int(round(0.14 * body_w)))
    leg_l_cx = int(round((max(bx, core_l) + leg_split_x) * 0.5))
    leg_r_cx = int(round((leg_split_x + min(bx + bw, core_r)) * 0.5))
    shoulder_y = neck_y + max(6, int(0.12 * (hip_y - neck_y)))

    if facing in ("front", "back"):
        specs = [
            {
                "name": "torso",
                "mask": _capsule_mask(
                    core_l - ov_h,
                    neck_y - ov_h,
                    core_r + ov_h,
                    hip_y + ov_h,
                    caps=[(torso_cx, neck_y, max(10, (core_r - core_l) // 2), cap_r), (torso_cx, hip_y, max(10, (core_r - core_l) // 2), cap_r)],
                ),
                "z_index": 2,
                "is_root": True,
                "pivot_mode": "center",
            },
            {
                "name": "head",
                "mask": _capsule_mask(bx, by, bx + bw, neck_y + ov, caps=[(torso_cx, neck_y + ov, max(12, int(0.22 * body_w)), cap_r)]),
                "z_index": 4,
                "is_root": False,
                "pivot_mode": "neck",
            },
            {
                "name": "arm_l",
                "mask": _capsule_mask(bx, neck_y - ov_h, core_l + ov_h, hip_y + ov, caps=[(core_l, shoulder_y, cap_r, cap_r)]),
                "z_index": 5,
                "is_root": False,
                "pivot_mode": "shoulder_r",
            },
            {
                "name": "arm_r",
                "mask": _capsule_mask(core_r - ov_h, neck_y - ov_h, bx + bw, hip_y + ov, caps=[(core_r, shoulder_y, cap_r, cap_r)]),
                "z_index": 5,
                "is_root": False,
                "pivot_mode": "shoulder_l",
            },
            {
                "name": "leg_l",
                "mask": _capsule_mask(bx, hip_y - ov_h, leg_split_x + ov_h, by + bh, caps=[(leg_l_cx, hip_y, cap_r, cap_r)]),
                "z_index": 1,
                "is_root": False,
                "pivot_mode": "hip",
            },
            {
                "name": "leg_r",
                "mask": _capsule_mask(leg_split_x - ov_h, hip_y - ov_h, bx + bw, by + bh, caps=[(leg_r_cx, hip_y, cap_r, cap_r)]),
                "z_index": 1,
                "is_root": False,
                "pivot_mode": "hip",
            },
        ]
    elif facing == "side_left":
        specs = [
            {
                "name": "torso",
                "mask": _capsule_mask(
                    core_l - ov_h,
                    neck_y - ov_h,
                    core_r + ov_h,
                    hip_y + ov_h,
                    caps=[(torso_cx, neck_y, max(10, (core_r - core_l) // 2), cap_r), (torso_cx, hip_y, max(10, (core_r - core_l) // 2), cap_r)],
                ),
                "z_index": 2,
                "is_root": True,
                "pivot_mode": "center",
            },
            {
                "name": "head",
                "mask": _capsule_mask(bx, by, bx + bw, neck_y + ov, caps=[(torso_cx, neck_y + ov, max(12, int(0.22 * body_w)), cap_r)]),
                "z_index": 4,
                "is_root": False,
                "pivot_mode": "neck",
            },
            {
                "name": "cape_back",
                "mask": _capsule_mask(core_r - ov_h, neck_y - ov_h, bx + bw, hip_y + int(0.14 * bh), caps=[(core_r, shoulder_y, cap_r, cap_r)]),
                "z_index": 0,
                "is_root": False,
                "pivot_mode": "shoulder_l",
            },
            {
                "name": "arm_front",
                "mask": _capsule_mask(bx, neck_y - ov_h, core_l + ov_h, hip_y + ov, caps=[(core_l, shoulder_y, cap_r, cap_r)]),
                "z_index": 5,
                "is_root": False,
                "pivot_mode": "shoulder_r",
            },
            {
                "name": "leg_l",
                "mask": _capsule_mask(bx, hip_y - ov_h, leg_split_x + ov_h, by + bh, caps=[(leg_l_cx, hip_y, cap_r, cap_r)]),
                "z_index": 3,
                "is_root": False,
                "pivot_mode": "hip",
            },
            {
                "name": "leg_r",
                "mask": _capsule_mask(leg_split_x - ov_h, hip_y - ov_h, bx + bw, by + bh, caps=[(leg_r_cx, hip_y, cap_r, cap_r)]),
                "z_index": 1,
                "is_root": False,
                "pivot_mode": "hip",
            },
        ]
    else:  # side_right
        specs = [
            {
                "name": "torso",
                "mask": _capsule_mask(
                    core_l - ov_h,
                    neck_y - ov_h,
                    core_r + ov_h,
                    hip_y + ov_h,
                    caps=[(torso_cx, neck_y, max(10, (core_r - core_l) // 2), cap_r), (torso_cx, hip_y, max(10, (core_r - core_l) // 2), cap_r)],
                ),
                "z_index": 2,
                "is_root": True,
                "pivot_mode": "center",
            },
            {
                "name": "head",
                "mask": _capsule_mask(bx, by, bx + bw, neck_y + ov, caps=[(torso_cx, neck_y + ov, max(12, int(0.22 * body_w)), cap_r)]),
                "z_index": 4,
                "is_root": False,
                "pivot_mode": "neck",
            },
            {
                "name": "cape_back",
                "mask": _capsule_mask(bx, neck_y - ov_h, core_l + ov_h, hip_y + int(0.14 * bh), caps=[(core_l, shoulder_y, cap_r, cap_r)]),
                "z_index": 0,
                "is_root": False,
                "pivot_mode": "shoulder_r",
            },
            {
                "name": "arm_front",
                "mask": _capsule_mask(core_r - ov_h, neck_y - ov_h, bx + bw, hip_y + ov, caps=[(core_r, shoulder_y, cap_r, cap_r)]),
                "z_index": 5,
                "is_root": False,
                "pivot_mode": "shoulder_l",
            },
            {
                "name": "leg_l",
                "mask": _capsule_mask(bx, hip_y - ov_h, leg_split_x + ov_h, by + bh, caps=[(leg_l_cx, hip_y, cap_r, cap_r)]),
                "z_index": 1,
                "is_root": False,
                "pivot_mode": "hip",
            },
            {
                "name": "leg_r",
                "mask": _capsule_mask(leg_split_x - ov_h, hip_y - ov_h, bx + bw, by + bh, caps=[(leg_r_cx, hip_y, cap_r, cap_r)]),
                "z_index": 3,
                "is_root": False,
                "pivot_mode": "hip",
            },
        ]

    parts: list[dict[str, Any]] = []
    root_id = "part_00"
    for sp in specs:
        cropped = _tight_crop_part(rgba_img, sp["mask"], padding=padding)
        if cropped is None:
            continue
        part_img, source_img, mask_img, [x0, y0, pw, ph], area = cropped
        idx = len(parts)
        pid = f"part_{idx:02d}"
        if sp["is_root"]:
            root_id = pid

        pm = sp["pivot_mode"]
        if pm == "neck":
            piv_x = round(min(max(6.0, float(torso_cx - x0)), pw - 6.0), 1)
            piv_y = round(max(6.0, float(neck_y - y0)), 1)
        elif pm == "shoulder_r":
            piv_x = round(max(6.0, pw - 10.0), 1)
            piv_y = round(min(ph * 0.35, 16.0), 1)
        elif pm == "shoulder_l":
            piv_x = round(min(10.0, pw * 0.25), 1)
            piv_y = round(min(ph * 0.25, 16.0), 1)
        elif pm == "hip":
            piv_x = round(pw * 0.5, 1)
            piv_y = round(min(10.0, ph * 0.2), 1)
        else:
            piv_x = round(pw * 0.5, 1)
            piv_y = round(ph * 0.5, 1)

        parts.append(
            {
                "id": pid,
                "name": sp["name"],
                "image": part_img,
                "source_image": source_img,
                "mask_image": mask_img,
                "width": pw,
                "height": ph,
                "area": area,
                "sheet_bbox": [x0, y0, pw, ph],
                "pos_x": round(x0 + piv_x, 1),
                "pos_y": round(y0 + piv_y, 1),
                "pivot_x": piv_x,
                "pivot_y": piv_y,
                "parent_id": "" if sp["is_root"] else root_id,
                "z_index": sp["z_index"],
            }
        )
    return parts


def slice_parts_sheet(
    image_bytes: bytes,
    mode: str = "chroma",
    key_color: str = "auto",
    ai_model: str = DEFAULT_AI_MODEL,
    chroma_sensitivity: float = 0.45,
    chroma_softness: float = 0.18,
    despill_strength: float = 0.85,
    min_area: int = 250,
    padding: int = 4,
    denoise_specks: bool = False,
    split_strategy: str = "auto",
    neck_ratio: float = 0.40,
    hip_ratio: float = 0.69,
    facing: str = "side_right",
    erode_px: int = 0,
) -> tuple[list[dict[str, Any]], tuple[int, int]]:
    """Extract separated 2D skeletal body parts from either a modular sheet or a single whole-body sprite."""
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
    fg_bin = (alpha > 25).astype(np.uint8)
    # Dilate slightly so tiny disconnected ink dots stay attached to their main part
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    grouped = cv2.dilate(fg_bin, k, iterations=1)
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(grouped, connectivity=8)

    raw_boxes: list[tuple[int, int, int, int, int, int]] = []
    for lbl in range(1, num_labels):
        x = int(stats[lbl, cv2.CC_STAT_LEFT])
        y = int(stats[lbl, cv2.CC_STAT_TOP])
        w = int(stats[lbl, cv2.CC_STAT_WIDTH])
        h = int(stats[lbl, cv2.CC_STAT_HEIGHT])
        area = int(stats[lbl, cv2.CC_STAT_AREA])
        if area < min_area or w < 8 or h < 8:
            continue
        raw_boxes.append((x, y, w, h, area, lbl))

    if split_strategy == "whole_body" or (split_strategy == "auto" and len(raw_boxes) == 1):
        ys_all, xs_all = np.where(fg_bin > 0)
        if len(xs_all) > 0 and len(ys_all) > 0:
            bx = int(xs_all.min())
            by = int(ys_all.min())
            bw = int(xs_all.max() - bx + 1)
            bh = int(ys_all.max() - by + 1)
            whole_parts = decompose_whole_character(
                rgba_img,
                alpha,
                (bx, by, bw, bh),
                neck_ratio=neck_ratio,
                hip_ratio=hip_ratio,
                padding=padding,
                facing=facing,
            )
            if whole_parts:
                return whole_parts, (sheet_w, sheet_h)

    row_band = max(48, sheet_h // 8)
    raw_boxes.sort(key=lambda b: (b[1] // row_band, b[0]))
    if len(raw_boxes) >= 8 and facing != "front":
        default_names = [
            "head",
            "torso",
            "cape_back",
            "arm_front_upper",
            "arm_front_lower",
            "arm_back_upper",
            "arm_back_lower",
            "leg_l",
            "leg_r",
            "weapon",
            "flask",
        ]
    else:
        default_names = ["head", "torso", "arm_l", "arm_r", "leg_l", "leg_r", "weapon", "flask"]

    rgba_arr = np.array(rgba_img)
    parts: list[dict[str, Any]] = []
    name_to_id: dict[str, str] = {}
    for idx, (x, y, w, h, area, lbl) in enumerate(raw_boxes):
        x0 = max(0, x - padding)
        y0 = max(0, y - padding)
        x1 = min(sheet_w, x + w + padding)
        y1 = min(sheet_h, y + h + padding)
        sub_rgba = rgba_arr[y0:y1, x0:x1].copy()
        comp_mask = labels[y0:y1, x0:x1] == lbl
        sub_alpha = np.where(comp_mask, sub_rgba[:, :, 3], 0).astype(np.uint8)
        sub_rgba[:, :, 3] = sub_alpha
        part_img = Image.fromarray(sub_rgba, mode="RGBA")
        source_img = Image.fromarray(rgba_arr[y0:y1, x0:x1, :3], mode="RGB")
        mask_img = Image.fromarray(sub_alpha, mode="L")
        pw, ph = part_img.size
        part_name = default_names[idx] if idx < len(default_names) else f"part_{idx}"
        pid = f"part_{idx:02d}"
        name_to_id[part_name] = pid
        if part_name == "head":
            piv_y = round(ph * 0.85, 1)
        elif "arm" in part_name or "leg" in part_name or "cape" in part_name:
            piv_y = round(min(18.0, ph * 0.22), 1)
        else:
            piv_y = round(ph / 2.0, 1)
        parts.append(
            {
                "id": pid,
                "name": part_name,
                "image": part_img,
                "source_image": source_img,
                "mask_image": mask_img,
                "width": pw,
                "height": ph,
                "area": area,
                "sheet_bbox": [x0, y0, pw, ph],
                "pos_x": round(x0 + pw / 2.0, 1),
                "pos_y": round(y0 + ph / 2.0, 1),
                "pivot_x": round(pw / 2.0, 1),
                "pivot_y": piv_y,
                "parent_id": "",
                "z_index": idx,
            }
        )

    torso_id = name_to_id.get("torso") or (parts[1]["id"] if len(parts) > 1 else (parts[0]["id"] if parts else ""))
    for pt in parts:
        pname = pt["name"]
        if pt["id"] == torso_id:
            pt["parent_id"] = ""
        elif pname.endswith("_lower"):
            upper_id = name_to_id.get(pname[:-6] + "_upper")
            pt["parent_id"] = upper_id or torso_id
        else:
            pt["parent_id"] = torso_id

    return parts, (sheet_w, sheet_h)


def reapply_rig_part_mask(
    parts_dir: Path,
    part_meta: dict[str, Any],
    new_mask_bytes: bytes,
    sheet_path: Path | None = None,
) -> dict[str, Any]:
    """Update a rig part's alpha mask from manual brush edits while preserving original RGB pixels."""
    part_path = parts_dir / part_meta["file"]
    if not part_path.exists():
        raise FileNotFoundError(f"找不到部件文件: {part_meta['file']}")

    pid = part_meta["id"]
    source_file = part_meta.get("source_file") or f"{pid}_src.png"
    mask_file = part_meta.get("mask_file") or f"{pid}_mask.png"
    src_path = parts_dir / source_file

    if src_path.exists():
        src_rgb = Image.open(src_path).convert("RGB")
    elif sheet_path is not None and sheet_path.exists() and part_meta.get("sheet_bbox"):
        x0, y0, pw, ph = [int(v) for v in part_meta["sheet_bbox"]]
        sheet_img = Image.open(sheet_path).convert("RGB")
        src_rgb = sheet_img.crop((x0, y0, x0 + pw, y0 + ph))
        src_rgb.save(src_path)
    else:
        src_rgb = Image.open(part_path).convert("RGB")
        src_rgb.save(src_path)

    w, h = src_rgb.size
    mask_img = Image.open(io.BytesIO(new_mask_bytes)).convert("L")
    if mask_img.size != (w, h):
        mask_img = mask_img.resize((w, h), Image.Resampling.BILINEAR)

    rgb_arr = np.array(src_rgb, dtype=np.uint8)
    alpha_arr = np.array(mask_img, dtype=np.uint8)
    rgba_arr = np.dstack([rgb_arr, alpha_arr])

    Image.fromarray(rgba_arr, mode="RGBA").save(part_path)
    mask_img.save(parts_dir / mask_file)

    return {
        "source_file": source_file,
        "source_rel_path": f"rig/parts/{source_file}",
        "mask_file": mask_file,
        "mask_rel_path": f"rig/parts/{mask_file}",
        "width": w,
        "height": h,
    }


def split_turnaround_sheet(image_bytes: bytes) -> dict[str, bytes]:
    """Split a horizontal 3-view turnaround sheet (FRONT | SIDE | BACK) into 3 equal-height PNG byte payloads."""
    pil_src = Image.open(io.BytesIO(image_bytes)).convert("RGBA")
    w, h = pil_src.size
    if w < 12 or h < 4:
        raise ValueError("三视图尺寸过小，无法拆分为前/侧/背三个朝向")

    x1 = w // 3
    x2 = (w * 2) // 3
    slices = {
        "front": pil_src.crop((0, 0, x1, h)),
        "side": pil_src.crop((x1, 0, x2, h)),
        "back": pil_src.crop((x2, 0, w, h)),
    }
    out: dict[str, bytes] = {}
    for key, crop_img in slices.items():
        buf = io.BytesIO()
        crop_img.save(buf, format="PNG")
        out[key] = buf.getvalue()
    return out


def extract_build_override_sprite(
    image_bytes: bytes,
    mode: str = "hybrid",
    key_color: str = "auto",
    padding: int = 4,
) -> tuple[bytes, int, int]:
    """Matte (if opaque) and tight-crop an uploaded equipment/skin override sprite to PNG bytes."""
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
            ai_model=DEFAULT_AI_MODEL,
            key_color=key_color,
            chroma_sensitivity=0.45,
            chroma_softness=0.18,
            despill_strength=0.85,
            erode_px=0,
            denoise_specks=True,
        )

    cropped = _tight_crop_part(rgba_img, alpha, padding=padding)
    final_img = cropped[0] if cropped is not None else rgba_img
    buf = io.BytesIO()
    final_img.save(buf, format="PNG")
    return buf.getvalue(), final_img.width, final_img.height
