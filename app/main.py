from __future__ import annotations

import asyncio
import copy
import io
import json
import re
import shutil
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import (
    ACTION_PRESETS,
    ART_STYLE_PRESETS,
    AVAILABLE_AI_MODELS,
    BACKDROP_PRESETS,
    BASE_DIR,
    CAMERA_VIEW_PRESETS,
    DEFAULT_AI_MODEL,
    EXPORTS_DIR,
    GEMINI_IMAGE_MODELS,
)
from .exporters import (
    _sync_files_to_godot,
    export_action_bundle,
    export_multi_action_bundle,
    export_rig_bundle,
)
from .matting import (
    extract_and_matte_video,
    extract_build_override_sprite,
    inspect_video,
    process_static_asset,
    reapply_mask_edit,
    reapply_rig_part_mask,
    slice_parts_sheet,
    split_turnaround_sheet,
)
from .preprocessor import build_character_image_prompt, build_prompt_bundle, preprocess_reference
from .providers import PROVIDER_REGISTRY, GeminiImageProvider, VideoGenRequest, list_providers
from .rig_mesh import build_skinned_mesh_rig, recompute_skinned_mesh_weights
from .storage import (
    create_project,
    delete_project,
    get_project,
    list_projects,
    load_settings,
    project_file_path,
    save_project,
    save_settings,
)

app = FastAPI(title="SpriteFlow Studio", version="0.1.0")


@app.middleware("http")
async def add_static_no_cache_headers(request, call_next):
    response = await call_next(request)
    if request.url.path in ("/", "/app.js", "/styles.css"):
        response.headers["Cache-Control"] = "no-cache"
    return response


class ProjectCreateBody(BaseModel):
    name: str


class PromptBuildBody(BaseModel):
    action_type: str = "idle"
    custom_desc: str = ""
    backdrop_key: str = "green"
    loop_mode: str = "auto"


class CharacterPromptBody(BaseModel):
    character_desc: str = ""
    art_style: str = "anime_cel"
    camera_view: str = "side_right"
    backdrop_key: str = "green"
    mode: str = "base_idle"
    pose_desc: str = ""
    rig_preset: str = "standard_8"
    use_reference: bool = False
    include_weapon: bool = False


class GenerateCharacterBody(BaseModel):
    prompt: str
    use_existing_ref: bool = False
    auto_preprocess: bool = True
    backdrop_key: str = "green"
    canvas_size: int = 1024
    max_char_size: int = 512
    top_ratio: float = 0.667
    model: str | None = None


class SettingsUpdateBody(BaseModel):
    default_provider: str | None = None
    gemini_api_key: str | None = None
    gemini_base_url: str | None = None
    gemini_image_model: str | None = None
    veo_model: str | None = None
    custom_http_url: str | None = None
    custom_http_key: str | None = None
    godot_res_dir: str | None = None
    godot_project_dir: str | None = None


class FrameSelectionBody(BaseModel):
    selected_indices: list[int]
    fps: float | None = None
    loop: bool | None = None


class RematteBody(BaseModel):
    target_fps: float = 12.0
    max_frames: int = 32
    start_sec: float = 0.0
    end_sec: float | None = None
    mode: str = "hybrid"
    ai_model: str = DEFAULT_AI_MODEL
    key_color: str = "auto"
    chroma_sensitivity: float = 0.45
    chroma_softness: float = 0.18
    despill_strength: float = 0.85
    erode_px: int = 0
    sampling_mode: str = "auto_loop"
    denoise_specks: bool = True


class GenerateVideoBody(BaseModel):
    provider_id: str = "gemini_veo"
    prompt: str
    use_end_frame_loop: bool = True
    aspect_ratio: str = "1:1"
    duration_seconds: int = 4
    model: str | None = None
    fps: float = 10.0
    loop: bool = True


class ExportBody(BaseModel):
    fps: float = 10.0
    loop: bool = True
    align_mode: str = "bottom_center"
    padding: int = 16
    columns: int = 0
    godot_res_dir: str = "res://assets/sprites"
    direct_write_godot: bool = False
    godot_project_dir: str = ""


class ExportAllBody(BaseModel):
    align_mode: str = "bottom_center"
    padding: int = 16
    columns: int = 0
    godot_res_dir: str = "res://assets/sprites"
    direct_write_godot: bool = False
    godot_project_dir: str = ""


class RigUpdateBody(BaseModel):
    parts: list[dict[str, Any]] = []
    slots: list[dict[str, Any]] = []
    rig_mode: str | None = None
    facing: str | None = None
    skinned_mesh: dict[str, Any] | None = None


class RigPresetSaveBody(BaseModel):
    name: str
    preset_id: str | None = None
    rig_mode: str | None = None
    facing: str | None = None
    parts: list[dict[str, Any]] | None = None
    slots: list[dict[str, Any]] | None = None
    bones: list[dict[str, Any]] | None = None


class RigPresetLoadBody(BaseModel):
    rig_mode: str | None = None


class RigRecomputeWeightsBody(BaseModel):
    bones: list[dict[str, Any]]
    falloff: float = 2.8
    max_influences: int = 3


class RigExportBody(BaseModel):
    godot_res_dir: str = "res://assets/rigs"
    direct_write_godot: bool = False
    godot_project_dir: str = ""
    export_mode: str = "auto"
    include_animations: bool = True


class RigSwitchViewBody(BaseModel):
    view: str
    parts: list[dict[str, Any]] | None = None
    slots: list[dict[str, Any]] | None = None
    facing: str | None = None


class RigBuildCreateBody(BaseModel):
    name: str
    build_id: str | None = None


class RigBuildTransformBody(BaseModel):
    view: str = "side"
    symbol: str = "swap_body"
    offset_x: float = 0.0
    offset_y: float = 0.0
    scale: float = 1.0
    rot_deg: float = 0.0
    remove: bool = False


class RigActiveBuildBody(BaseModel):
    build_id: str = ""


class GameAssetSelectBody(BaseModel):
    slot_id: str
    res_path: str
    project_dir: str = ""


class GameAssetResetBody(BaseModel):
    slot_id: str
    project_dir: str = ""


class GameAssetImportFromStudioBody(BaseModel):
    project_id: str
    rel_path: str
    slot_id: str
    apply_now: bool = True
    project_dir: str = ""


def _safe_action_name(action_name: str) -> str:
    cleaned = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in action_name.strip())
    if not cleaned:
        raise HTTPException(status_code=400, detail="动作名称不能为空")
    return cleaned


@app.get("/api/bootstrap")
def api_bootstrap() -> dict[str, Any]:
    return {
        "backdrop_presets": BACKDROP_PRESETS,
        "action_presets": ACTION_PRESETS,
        "art_style_presets": ART_STYLE_PRESETS,
        "camera_view_presets": CAMERA_VIEW_PRESETS,
        "ai_models": AVAILABLE_AI_MODELS,
        "gemini_image_models": GEMINI_IMAGE_MODELS,
        "providers": list_providers(),
        "settings": load_settings(),
        "projects": list_projects(),
    }


@app.post("/api/settings")
def api_save_settings(body: SettingsUpdateBody) -> dict[str, Any]:
    updated = save_settings(body.model_dump())
    return {"settings": updated}


@app.get("/api/projects")
def api_list_projects() -> dict[str, Any]:
    return {"projects": list_projects()}


@app.post("/api/projects")
def api_create_project(body: ProjectCreateBody) -> dict[str, Any]:
    proj = create_project(body.name)
    return {"project": proj}


@app.get("/api/projects/{project_id}")
def api_get_project(project_id: str) -> dict[str, Any]:
    try:
        return {"project": get_project(project_id)}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.delete("/api/projects/{project_id}")
def api_delete_project(project_id: str) -> dict[str, str]:
    delete_project(project_id)
    return {"status": "deleted"}


@app.post("/api/prompts")
def api_build_prompts(body: PromptBuildBody) -> dict[str, Any]:
    return build_prompt_bundle(
        action_type=body.action_type,
        custom_desc=body.custom_desc,
        backdrop_key=body.backdrop_key,
        loop_mode=body.loop_mode,
    )


@app.post("/api/prompts/character")
def api_build_character_prompt(body: CharacterPromptBody) -> dict[str, Any]:
    return build_character_image_prompt(
        character_desc=body.character_desc,
        art_style=body.art_style,
        camera_view=body.camera_view,
        backdrop_key=body.backdrop_key,
        mode=body.mode,
        pose_desc=body.pose_desc,
        rig_preset=body.rig_preset,
        use_reference=body.use_reference,
        include_weapon=body.include_weapon,
    )


@app.post("/api/projects/{project_id}/generate-character")
async def api_generate_character_image(project_id: str, body: GenerateCharacterBody) -> dict[str, Any]:
    try:
        proj = get_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    settings = load_settings()
    api_key = settings.get("gemini_api_key", "")
    base_url = settings.get("gemini_base_url", "")
    model = body.model or settings.get("gemini_image_model", GeminiImageProvider.DEFAULT_MODEL)

    ref_bytes: bytes | None = None
    if body.use_existing_ref:
        ref_rel = proj.get("raw_reference") or proj.get("preprocessed_reference")
        if ref_rel:
            ref_path = project_file_path(project_id, ref_rel)
            if ref_path.exists():
                ref_bytes = ref_path.read_bytes()

    provider = GeminiImageProvider()
    try:
        raw_bytes = await provider.generate(
            prompt=body.prompt,
            api_key=api_key,
            base_url=base_url,
            model=model,
            ref_image_bytes=ref_bytes,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    raw_path = project_file_path(project_id, "raw_reference.png")
    raw_path.write_bytes(raw_bytes)
    proj["raw_reference"] = "raw_reference.png"

    meta = None
    if body.auto_preprocess:
        out_bytes, meta = await asyncio.to_thread(
            preprocess_reference,
            raw_bytes,
            canvas_size=body.canvas_size,
            max_char_size=body.max_char_size,
            top_ratio=body.top_ratio,
            backdrop_key=body.backdrop_key,
            auto_remove_bg=True,
            matting_mode="chroma",
        )
        out_path = project_file_path(project_id, "preprocessed_reference.png")
        out_path.write_bytes(out_bytes)
        proj["preprocessed_reference"] = "preprocessed_reference.png"
        proj["preprocess_meta"] = meta

    save_project(proj)
    return {"project": proj, "meta": meta}


@app.post("/api/projects/{project_id}/preprocess")
async def api_preprocess_reference(
    project_id: str,
    image: UploadFile | None = File(default=None),
    canvas_size: int = Form(1024),
    max_char_size: int = Form(512),
    top_ratio: float = Form(0.667),
    backdrop_key: str = Form("green"),
    custom_bg_hex: str = Form(""),
    auto_remove_bg: bool = Form(True),
    matting_mode: str = Form("ai_only"),
    ai_model: str = Form(DEFAULT_AI_MODEL),
) -> dict[str, Any]:
    try:
        proj = get_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    raw_path = project_file_path(project_id, "raw_reference.png")
    if image is not None:
        raw_bytes = await image.read()
        raw_path.write_bytes(raw_bytes)
        proj["raw_reference"] = "raw_reference.png"
    elif raw_path.exists():
        raw_bytes = raw_path.read_bytes()
    else:
        raise HTTPException(status_code=400, detail="请先上传角色立绘图片")

    out_bytes, meta = await asyncio.to_thread(
        preprocess_reference,
        raw_bytes,
        canvas_size=canvas_size,
        max_char_size=max_char_size,
        top_ratio=top_ratio,
        backdrop_key=backdrop_key,
        custom_bg_hex=custom_bg_hex,
        auto_remove_bg=auto_remove_bg,
        matting_mode=matting_mode,
        ai_model=ai_model,
    )
    out_path = project_file_path(project_id, "preprocessed_reference.png")
    out_path.write_bytes(out_bytes)
    proj["preprocessed_reference"] = "preprocessed_reference.png"
    proj["preprocess_meta"] = meta
    save_project(proj)
    return {"project": proj, "meta": meta}


def _run_action_extraction(
    project_id: str,
    action_name: str,
    video_path: Path,
    params: RematteBody,
    fps_override: float | None = None,
    loop_override: bool | None = None,
) -> dict[str, Any]:
    proj = get_project(project_id)
    safe_action = _safe_action_name(action_name)
    action_rel = f"actions/{safe_action}"
    frames_dir = project_file_path(project_id, f"{action_rel}/frames")

    extraction = extract_and_matte_video(
        video_path=video_path,
        frames_dir=frames_dir,
        target_fps=params.target_fps,
        max_frames=params.max_frames,
        start_sec=params.start_sec,
        end_sec=params.end_sec,
        mode=params.mode,
        ai_model=params.ai_model,
        key_color=params.key_color,
        chroma_sensitivity=params.chroma_sensitivity,
        chroma_softness=params.chroma_softness,
        despill_strength=params.despill_strength,
        erode_px=params.erode_px,
        sampling_mode=params.sampling_mode,
        denoise_specks=params.denoise_specks,
    )

    existing_action = proj.get("actions", {}).get(safe_action, {})
    preset = ACTION_PRESETS.get(safe_action, {})
    action_record = {
        "name": safe_action,
        "video_file": f"{action_rel}/{video_path.name}",
        "video_info": inspect_video(video_path),
        "fps": fps_override if fps_override is not None else existing_action.get("fps", preset.get("default_fps", 10.0)),
        "loop": loop_override if loop_override is not None else existing_action.get("loop", preset.get("loop", True)),
        "matting_params": params.model_dump(),
        "matting_mode_used": extraction["matting_mode_used"],
        "sampling_mode": extraction.get("sampling_mode", params.sampling_mode),
        "sampled_start_sec": extraction.get("sampled_start_sec", 0.0),
        "sampled_end_sec": extraction.get("sampled_end_sec", 0.0),
        "actual_fps": extraction.get("actual_fps", params.target_fps),
        "detected_loop_sec": extraction.get("detected_loop_sec"),
        "loop_seam_score": extraction.get("loop_seam_score"),
        "frames": extraction["frames"],
    }
    proj.setdefault("actions", {})[safe_action] = action_record
    save_project(proj)
    return {"project": proj, "action": action_record}


@app.post("/api/projects/{project_id}/actions/{action_name}/upload-video")
async def api_upload_video(
    project_id: str,
    action_name: str,
    video: UploadFile = File(...),
    target_fps: float = Form(12.0),
    max_frames: int = Form(24),
    start_sec: float = Form(0.0),
    end_sec: float = Form(0.0),
    mode: str = Form("hybrid"),
    ai_model: str = Form(DEFAULT_AI_MODEL),
    key_color: str = Form("auto"),
    chroma_sensitivity: float = Form(0.45),
    chroma_softness: float = Form(0.18),
    despill_strength: float = Form(0.85),
    erode_px: int = Form(0),
    sampling_mode: str = Form("auto_loop"),
    denoise_specks: bool = Form(True),
    fps: float = Form(10.0),
    loop: bool = Form(True),
) -> dict[str, Any]:
    try:
        get_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    safe_action = _safe_action_name(action_name)
    ext = Path(video.filename or "input.mp4").suffix or ".mp4"
    video_path = project_file_path(project_id, f"actions/{safe_action}/video{ext}")
    video_path.parent.mkdir(parents=True, exist_ok=True)
    video_path.write_bytes(await video.read())

    params = RematteBody(
        target_fps=target_fps,
        max_frames=max_frames,
        start_sec=start_sec,
        end_sec=end_sec if end_sec > 0 else None,
        mode=mode,
        ai_model=ai_model,
        key_color=key_color,
        chroma_sensitivity=chroma_sensitivity,
        chroma_softness=chroma_softness,
        despill_strength=despill_strength,
        erode_px=erode_px,
        sampling_mode=sampling_mode,
        denoise_specks=denoise_specks,
    )
    try:
        return await asyncio.to_thread(
            _run_action_extraction,
            project_id,
            safe_action,
            video_path,
            params,
            fps_override=fps,
            loop_override=loop,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/projects/{project_id}/actions/{action_name}/rematte")
async def api_rematte_action(project_id: str, action_name: str, body: RematteBody) -> dict[str, Any]:
    try:
        proj = get_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    safe_action = _safe_action_name(action_name)
    action = proj.get("actions", {}).get(safe_action)
    if not action or not action.get("video_file"):
        raise HTTPException(status_code=400, detail="当前动作还没有上传视频")
    video_path = project_file_path(project_id, action["video_file"])
    if not video_path.exists():
        raise HTTPException(status_code=404, detail="找不到已上传的视频文件")

    return await asyncio.to_thread(_run_action_extraction, project_id, safe_action, video_path, body)


@app.post("/api/projects/{project_id}/actions/{action_name}/generate-video")
async def api_generate_video_via_provider(
    project_id: str,
    action_name: str,
    body: GenerateVideoBody,
) -> dict[str, Any]:
    try:
        proj = get_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    provider = PROVIDER_REGISTRY.get(body.provider_id)
    if not provider:
        raise HTTPException(status_code=400, detail=f"未知的视频提供方: {body.provider_id}")

    ref_rel = proj.get("preprocessed_reference") or proj.get("raw_reference")
    if not ref_rel:
        raise HTTPException(status_code=400, detail="请先上传并预处理角色参考图")
    ref_bytes = project_file_path(project_id, ref_rel).read_bytes()

    settings = load_settings()
    api_key = settings.get("gemini_api_key", "") if body.provider_id == "gemini_veo" else settings.get("custom_http_key", "")
    base_url = settings.get("gemini_base_url", "") if body.provider_id == "gemini_veo" else settings.get("custom_http_url", "")
    model = body.model or settings.get("veo_model", "veo-3.0-generate-preview")

    req = VideoGenRequest(
        prompt=body.prompt,
        start_image_bytes=ref_bytes,
        end_image_bytes=ref_bytes if body.use_end_frame_loop else None,
        aspect_ratio=body.aspect_ratio,
        duration_seconds=body.duration_seconds,
        model=model,
    )
    try:
        job = await provider.submit(req, api_key=api_key, base_url=base_url)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    safe_action = _safe_action_name(action_name)
    if job.status == "succeeded" and job.video_bytes:
        video_path = project_file_path(project_id, f"actions/{safe_action}/video.mp4")
        video_path.parent.mkdir(parents=True, exist_ok=True)
        video_path.write_bytes(job.video_bytes)
        extracted = await asyncio.to_thread(
            _run_action_extraction,
            project_id,
            safe_action,
            video_path,
            RematteBody(),
            fps_override=body.fps,
            loop_override=body.loop,
        )
        return {"job": {"status": "succeeded", "job_id": job.job_id, "message": job.message}, **extracted}

    return {
        "job": {
            "provider_id": job.provider_id,
            "job_id": job.job_id,
            "status": job.status,
            "message": job.message,
        }
    }


@app.get("/api/projects/{project_id}/actions/{action_name}/jobs/{provider_id}/{job_id:path}")
async def api_poll_video_job(
    project_id: str,
    action_name: str,
    provider_id: str,
    job_id: str,
) -> dict[str, Any]:
    provider = PROVIDER_REGISTRY.get(provider_id)
    if not provider:
        raise HTTPException(status_code=400, detail=f"未知的视频提供方: {provider_id}")
    settings = load_settings()
    api_key = settings.get("gemini_api_key", "") if provider_id == "gemini_veo" else settings.get("custom_http_key", "")
    base_url = settings.get("gemini_base_url", "") if provider_id == "gemini_veo" else settings.get("custom_http_url", "")

    try:
        job = await provider.poll(job_id, api_key=api_key, base_url=base_url)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    safe_action = _safe_action_name(action_name)
    if job.status == "succeeded" and job.video_bytes:
        video_path = project_file_path(project_id, f"actions/{safe_action}/video.mp4")
        video_path.parent.mkdir(parents=True, exist_ok=True)
        video_path.write_bytes(job.video_bytes)
        extracted = await asyncio.to_thread(_run_action_extraction, project_id, safe_action, video_path, RematteBody())
        return {"job": {"status": "succeeded", "job_id": job.job_id, "message": job.message}, **extracted}

    return {
        "job": {
            "provider_id": job.provider_id,
            "job_id": job.job_id,
            "status": job.status,
            "message": job.message,
        }
    }


@app.post("/api/projects/{project_id}/actions/{action_name}/frames/select")
def api_update_frame_selection(
    project_id: str,
    action_name: str,
    body: FrameSelectionBody,
) -> dict[str, Any]:
    proj = get_project(project_id)
    safe_action = _safe_action_name(action_name)
    action = proj.get("actions", {}).get(safe_action)
    if not action:
        raise HTTPException(status_code=404, detail="动作不存在")

    selected_set = set(body.selected_indices)
    for f in action.get("frames", []):
        f["selected"] = f["index"] in selected_set
    if body.fps is not None:
        action["fps"] = body.fps
    if body.loop is not None:
        action["loop"] = body.loop
    save_project(proj)
    return {"project": proj, "action": action}


@app.post("/api/projects/{project_id}/actions/{action_name}/frames/{seq_idx}/mask")
async def api_update_frame_mask(
    project_id: str,
    action_name: str,
    seq_idx: int,
    mask: UploadFile = File(...),
) -> dict[str, Any]:
    proj = get_project(project_id)
    safe_action = _safe_action_name(action_name)
    action = proj.get("actions", {}).get(safe_action)
    if not action:
        raise HTTPException(status_code=404, detail="动作不存在")

    target = next((f for f in action.get("frames", []) if f["index"] == seq_idx), None)
    if not target:
        raise HTTPException(status_code=404, detail="帧不存在")

    frames_dir = project_file_path(project_id, f"actions/{safe_action}/frames")
    matting_params = action.get("matting_params", {})
    res = reapply_mask_edit(
        frames_dir=frames_dir,
        source_file=target["source_file"],
        mask_file=target["mask_file"],
        output_file=target["output_file"],
        new_mask_bytes=await mask.read(),
        key_color=matting_params.get("key_color", "auto"),
        despill_strength=float(matting_params.get("despill_strength", 0.85)),
    )
    target["bbox"] = res["bbox"]
    save_project(proj)
    return {"frame": target, "project": proj}


@app.post("/api/projects/{project_id}/actions/{action_name}/export")
def api_export_action(project_id: str, action_name: str, body: ExportBody) -> dict[str, Any]:
    proj = get_project(project_id)
    safe_action = _safe_action_name(action_name)
    action = proj.get("actions", {}).get(safe_action)
    if not action:
        raise HTTPException(status_code=404, detail="动作不存在")

    frames_dir = project_file_path(project_id, f"actions/{safe_action}/frames")
    selected = [f for f in action.get("frames", []) if f.get("selected", True)]
    if not selected:
        raise HTTPException(status_code=400, detail="请至少保留 1 帧用于导出")

    frame_paths = [frames_dir / f["output_file"] for f in selected]
    zip_name = f"{project_id}_{safe_action}_export.zip"
    zip_path = EXPORTS_DIR / zip_name
    godot_proj = ""
    if body.direct_write_godot:
        settings = load_settings()
        godot_proj = (body.godot_project_dir or settings.get("godot_project_dir", "")).strip()
        if not godot_proj:
            raise HTTPException(status_code=400, detail="开启直写 Godot 前，请先在设置中配置本地 Godot 工程目录")

    try:
        metadata = export_action_bundle(
            frame_paths=frame_paths,
            out_zip_path=zip_path,
            action_name=safe_action,
            fps=body.fps,
            loop=body.loop,
            align_mode=body.align_mode,
            padding=body.padding,
            columns=body.columns,
            godot_res_dir=body.godot_res_dir,
            godot_project_dir=godot_proj,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "download_url": f"/api/exports/{zip_name}",
        "filename": zip_name,
        "metadata": metadata,
    }


@app.post("/api/projects/{project_id}/export-all")
def api_export_all_actions(project_id: str, body: ExportAllBody) -> dict[str, Any]:
    proj = get_project(project_id)
    actions_dict = proj.get("actions", {})
    actions_spec: list[dict[str, Any]] = []
    for act_name, act in actions_dict.items():
        frames_dir = project_file_path(project_id, f"actions/{act_name}/frames")
        selected = [f for f in act.get("frames", []) if f.get("selected", True)]
        if selected:
            actions_spec.append(
                {
                    "name": act_name,
                    "fps": act.get("fps", 10.0),
                    "loop": act.get("loop", True),
                    "frame_paths": [frames_dir / f["output_file"] for f in selected],
                }
            )
    if not actions_spec:
        raise HTTPException(status_code=400, detail="当前项目没有可合并导出的动作帧")

    godot_proj = ""
    if body.direct_write_godot:
        settings = load_settings()
        godot_proj = (body.godot_project_dir or settings.get("godot_project_dir", "")).strip()
        if not godot_proj:
            raise HTTPException(status_code=400, detail="开启直写 Godot 前，请先配置本地 Godot 工程目录")

    safe_char = _safe_action_name(proj.get("name", project_id))
    zip_name = f"{project_id}_{safe_char}_multimesh_export.zip"
    zip_path = EXPORTS_DIR / zip_name
    try:
        metadata = export_multi_action_bundle(
            actions_spec=actions_spec,
            out_zip_path=zip_path,
            character_name=safe_char,
            align_mode=body.align_mode,
            padding=body.padding,
            columns=body.columns,
            godot_res_dir=body.godot_res_dir,
            godot_project_dir=godot_proj,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "download_url": f"/api/exports/{zip_name}",
        "filename": zip_name,
        "metadata": metadata,
    }


@app.post("/api/projects/{project_id}/static-batch")
async def api_static_batch(
    project_id: str,
    files: list[UploadFile] = File(...),
    mode: str = Form("chroma"),
    key_color: str = Form("auto"),
    ai_model: str = Form(DEFAULT_AI_MODEL),
    chroma_sensitivity: float = Form(0.45),
    chroma_softness: float = Form(0.18),
    despill_strength: float = Form(0.85),
    denoise_specks: bool = Form(False),
    target_size: int = Form(128),
    padding: int = Form(8),
    outline_hex: str = Form("#3A2A1E"),
    outline_px: int = Form(2),
    godot_res_dir: str = Form("res://assets/icons"),
    direct_write_godot: bool = Form(False),
    godot_project_dir: str = Form(""),
) -> dict[str, Any]:
    try:
        proj = get_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if not files:
        raise HTTPException(status_code=400, detail="请至少上传 1 张图片")

    godot_proj = ""
    if direct_write_godot:
        settings = load_settings()
        godot_proj = (godot_project_dir or settings.get("godot_project_dir", "")).strip()
        if not godot_proj:
            raise HTTPException(status_code=400, detail="开启直写 Godot 前，请先配置本地 Godot 工程目录")

    static_dir = project_file_path(project_id, "static_assets")
    static_dir.mkdir(parents=True, exist_ok=True)

    raw_items: list[tuple[str, bytes]] = []
    for f in files:
        raw_items.append((f.filename or "asset.png", await f.read()))

    def _run_batch() -> tuple[list[dict[str, Any]], dict[str, bytes], str]:
        results: list[dict[str, Any]] = []
        out_files: dict[str, bytes] = {}
        for orig_name, raw_bytes in raw_items:
            stem = _safe_action_name(Path(orig_name).stem)
            out_name = f"{stem}.png"
            out_img, meta = process_static_asset(
                raw_bytes,
                mode=mode,
                key_color=key_color,
                ai_model=ai_model,
                chroma_sensitivity=chroma_sensitivity,
                chroma_softness=chroma_softness,
                despill_strength=despill_strength,
                denoise_specks=denoise_specks,
                target_size=target_size,
                padding=padding,
                outline_hex=outline_hex,
                outline_px=outline_px,
            )
            buf = io.BytesIO()
            out_img.save(buf, format="PNG")
            png_bytes = buf.getvalue()
            (static_dir / out_name).write_bytes(png_bytes)
            out_files[out_name] = png_bytes
            results.append(
                {
                    "filename": out_name,
                    "rel_path": f"static_assets/{out_name}",
                    **meta,
                }
            )

        zip_name = f"{project_id}_static_batch.zip"
        zip_path = EXPORTS_DIR / zip_name
        zip_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for fname, b in out_files.items():
                zf.writestr(fname, b)
            zf.writestr("manifest.json", json.dumps(results, ensure_ascii=False, indent=2).encode("utf-8"))
        return results, out_files, zip_name

    results, out_files, zip_name = await asyncio.to_thread(_run_batch)
    try:
        written = _sync_files_to_godot(godot_proj, godot_res_dir, out_files)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    proj["static_assets"] = results
    save_project(proj)
    return {
        "project": proj,
        "items": results,
        "download_url": f"/api/exports/{zip_name}",
        "filename": zip_name,
        "written_to_godot": written,
    }


def _facing_to_view_key(facing: str) -> str:
    f = (facing or "").strip().lower()
    if f == "front":
        return "front"
    if f == "back":
        return "back"
    return "side"


def _default_symbol_for_part_name(name: str) -> str:
    n = (name or "").strip().lower()
    if n in ("swap_hat", "swap_body", "swap_back", "swap_weapon", "swap_offhand", "swap_face"):
        return n
    if "face" in n or "eye" in n or "mouth" in n or "expr" in n:
        return "swap_face"
    if "offhand" in n or "shield" in n or "mug" in n or "cup" in n or "flask" in n:
        return "swap_offhand"
    if "hat" in n or "helmet" in n or "crown" in n:
        return "swap_hat"
    if "weapon" in n or "sword" in n or "gun" in n or "staff" in n:
        return "swap_weapon"
    if "cape" in n or "cloak" in n or "scabbard" in n or "backpack" in n or "barrel" in n:
        return "swap_back"
    return ""


def _ensure_rig_views(rig: dict[str, Any]) -> dict[str, Any]:
    rig.setdefault("builds", [])
    rig.setdefault("active_build_id", "")
    views = rig.setdefault("views", {})
    if not views and (rig.get("parts") or rig.get("slots")):
        vk = _facing_to_view_key(rig.get("facing", "side_right"))
        views[vk] = {
            "facing": rig.get("facing", "side_right"),
            "sheet_size": copy.deepcopy(rig.get("sheet_size", [1024, 1024])),
            "parts": copy.deepcopy(rig.get("parts", [])),
            "slots": copy.deepcopy(rig.get("slots", [])),
        }
        rig["active_view"] = vk
    if not rig.get("active_view"):
        rig["active_view"] = _facing_to_view_key(rig.get("facing", "side_right"))
    return rig


def _mirror_active_view(rig: dict[str, Any]) -> None:
    _ensure_rig_views(rig)
    av = rig.get("active_view") or "side"
    vd = (rig.get("views") or {}).get(av) or {}
    default_facing = "front" if av == "front" else ("back" if av == "back" else "side_right")
    rig["facing"] = vd.get("facing", default_facing)
    rig["sheet_size"] = copy.deepcopy(vd.get("sheet_size", rig.get("sheet_size", [1024, 1024])))
    rig["parts"] = copy.deepcopy(vd.get("parts", []))
    rig["slots"] = copy.deepcopy(vd.get("slots", []))


async def _slice_single_view_into_rig(
    project_id: str,
    proj: dict[str, Any],
    raw_bytes: bytes,
    *,
    mode: str,
    key_color: str,
    min_area: int,
    padding: int,
    denoise_specks: bool,
    erode_px: int,
    split_strategy: str,
    facing: str,
    neck_ratio: float,
    hip_ratio: float,
    mesh_density: int,
    weight_falloff: float,
    view_key_override: str | None = None,
) -> dict[str, Any]:
    view_key = view_key_override or _facing_to_view_key(facing)
    view_sheet_path = project_file_path(project_id, f"rig/parts_sheet_{view_key}.png")
    view_sheet_path.parent.mkdir(parents=True, exist_ok=True)
    view_sheet_path.write_bytes(raw_bytes)
    legacy_sheet_path = project_file_path(project_id, "rig/parts_sheet.png")
    legacy_sheet_path.write_bytes(raw_bytes)

    prev_rig = _ensure_rig_views(copy.deepcopy(proj.get("rig") or {}))

    if split_strategy == "skinned_mesh":
        char_img, skinned_mesh, slots, (sw, sh) = await asyncio.to_thread(
            build_skinned_mesh_rig,
            raw_bytes,
            mode=mode,
            key_color=key_color,
            despill_strength=0.90,
            erode_px=erode_px,
            denoise_specks=denoise_specks,
            facing=facing,
            neck_ratio=neck_ratio,
            hip_ratio=hip_ratio,
            mesh_density=mesh_density,
            weight_falloff=weight_falloff,
        )
        matte_path = project_file_path(project_id, "rig/character_matte.png")
        matte_path.parent.mkdir(parents=True, exist_ok=True)
        char_img.save(matte_path)

        rig_data = {
            "sheet_size": [sw, sh],
            "rig_mode": "skinned_mesh",
            "facing": facing,
            "active_view": view_key,
            "views": prev_rig.get("views", {}),
            "parts": prev_rig.get("parts", []),
            "slots": slots,
            "skinned_mesh": skinned_mesh,
            "presets": prev_rig.get("presets", []),
            "builds": prev_rig.get("builds", []),
            "active_build_id": prev_rig.get("active_build_id", ""),
        }
        proj["rig"] = rig_data
        return rig_data

    parts_dir = project_file_path(project_id, "rig/parts")
    parts_dir.mkdir(parents=True, exist_ok=True)
    for old in parts_dir.glob(f"{view_key}_*.png"):
        old.unlink()
    for old in parts_dir.glob("part_*.png"):
        old.unlink()

    parts_raw, (sw, sh) = await asyncio.to_thread(
        slice_parts_sheet,
        raw_bytes,
        mode=mode,
        key_color=key_color,
        min_area=min_area,
        padding=padding,
        denoise_specks=denoise_specks,
        split_strategy=split_strategy,
        neck_ratio=neck_ratio,
        hip_ratio=hip_ratio,
        facing=facing,
        erode_px=erode_px,
    )
    if not parts_raw:
        raise ValueError("未检测到有效的独立拆件，请检查背景抠图参数或 min_area 阈值")

    parts_meta: list[dict[str, Any]] = []
    for p in parts_raw:
        fname = f"{view_key}_{p['id']}_{p['name']}.png"
        src_fname = f"{view_key}_{p['id']}_src.png"
        mask_fname = f"{view_key}_{p['id']}_mask.png"
        p["image"].save(parts_dir / fname)
        if p.get("source_image") is not None:
            p["source_image"].save(parts_dir / src_fname)
        if p.get("mask_image") is not None:
            p["mask_image"].save(parts_dir / mask_fname)
        parts_meta.append(
            {
                "id": p["id"],
                "name": p["name"],
                "symbol": p.get("symbol") or _default_symbol_for_part_name(p["name"]),
                "file": fname,
                "rel_path": f"rig/parts/{fname}",
                "source_file": src_fname,
                "source_rel_path": f"rig/parts/{src_fname}",
                "mask_file": mask_fname,
                "mask_rel_path": f"rig/parts/{mask_fname}",
                "width": p["width"],
                "height": p["height"],
                "sheet_bbox": p["sheet_bbox"],
                "pos_x": p["pos_x"],
                "pos_y": p["pos_y"],
                "pivot_x": p["pivot_x"],
                "pivot_y": p["pivot_y"],
                "parent_id": p["parent_id"],
                "z_index": p["z_index"],
            }
        )

    root_part = next((p for p in parts_meta if p["parent_id"] == ""), parts_meta[0])
    root_id = root_part["id"]
    front_arm_key = "arm_l" if facing == "side_left" else "arm_r"
    hand_part = next((p for p in parts_meta if "arm_front" in p["name"] or front_arm_key in p["name"]), None)
    if hand_part is not None:
        hx0, hy0, hw, hh = hand_part["sheet_bbox"]
        wpn_slot = {"name": "weapon_slot", "parent_id": hand_part["id"], "pos_x": round(hx0 + hw * 0.72, 1), "pos_y": round(hy0 + hh * 0.72, 1)}
    else:
        wpn_slot = {"name": "weapon_slot", "parent_id": root_id, "pos_x": round(float(root_part["pos_x"]) + 48.0, 1), "pos_y": round(float(root_part["pos_y"]), 1)}
    fl_slot = {"name": "flask_slot", "parent_id": root_id, "pos_x": round(float(root_part["pos_x"]) - 28.0, 1), "pos_y": round(float(root_part["pos_y"]) + 16.0, 1)}

    views = prev_rig.get("views", {})
    views[view_key] = {
        "facing": facing,
        "sheet_size": [sw, sh],
        "parts": parts_meta,
        "slots": [wpn_slot, fl_slot],
    }

    rig_data = {
        "sheet_size": [sw, sh],
        "rig_mode": "parts",
        "facing": facing,
        "active_view": view_key,
        "views": views,
        "parts": parts_meta,
        "slots": [wpn_slot, fl_slot],
        "skinned_mesh": prev_rig.get("skinned_mesh"),
        "presets": prev_rig.get("presets", []),
        "builds": prev_rig.get("builds", []),
        "active_build_id": prev_rig.get("active_build_id", ""),
    }
    proj["rig"] = rig_data
    return rig_data


@app.post("/api/projects/{project_id}/rig/slice")
async def api_rig_slice(
    project_id: str,
    image: UploadFile | None = File(None),
    use_existing_image: bool = Form(False),
    mode: str = Form("chroma"),
    key_color: str = Form("auto"),
    min_area: int = Form(250),
    padding: int = Form(4),
    denoise_specks: bool = Form(False),
    erode_px: int = Form(0),
    split_strategy: str = Form("auto"),
    facing: str = Form("side_right"),
    neck_ratio: float = Form(0.40),
    hip_ratio: float = Form(0.69),
    mesh_density: int = Form(18),
    weight_falloff: float = Form(2.8),
) -> dict[str, Any]:
    try:
        proj = get_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    view_key = _facing_to_view_key(facing)
    view_sheet_path = project_file_path(project_id, f"rig/parts_sheet_{view_key}.png")
    sheet_path = project_file_path(project_id, "rig/parts_sheet.png")
    if image is not None:
        raw_bytes = await image.read()
    elif use_existing_image:
        candidates = [view_sheet_path, sheet_path]
        if proj.get("raw_reference"):
            candidates.append(project_file_path(project_id, proj["raw_reference"]))
        if proj.get("preprocessed_reference"):
            candidates.append(project_file_path(project_id, proj["preprocessed_reference"]))
        chosen = next((cp for cp in candidates if cp.exists() and cp.is_file()), None)
        if chosen is None:
            raise HTTPException(status_code=400, detail="当前项目还没有可用的立绘或拆件图，请先上传图片")
        raw_bytes = chosen.read_bytes()
    else:
        raise HTTPException(status_code=400, detail="请先上传角色立绘或拆件图")

    try:
        rig_data = await _slice_single_view_into_rig(
            project_id,
            proj,
            raw_bytes,
            mode=mode,
            key_color=key_color,
            min_area=min_area,
            padding=padding,
            denoise_specks=denoise_specks,
            erode_px=erode_px,
            split_strategy=split_strategy,
            facing=facing,
            neck_ratio=neck_ratio,
            hip_ratio=hip_ratio,
            mesh_density=mesh_density,
            weight_falloff=weight_falloff,
            view_key_override=view_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    save_project(proj)
    return {"project": proj, "rig": rig_data}


@app.post("/api/projects/{project_id}/rig/slice-turnaround")
async def api_rig_slice_turnaround(
    project_id: str,
    image: UploadFile = File(...),
    mode: str = Form("hybrid"),
    key_color: str = Form("auto"),
    min_area: int = Form(200),
    padding: int = Form(4),
    denoise_specks: bool = Form(True),
    erode_px: int = Form(0),
    split_strategy: str = Form("whole_body"),
    neck_ratio: float = Form(0.40),
    hip_ratio: float = Form(0.69),
) -> dict[str, Any]:
    """Split a 3-view horizontal turnaround (FRONT | SIDE | BACK) and slice all 3 facings into rig views."""
    try:
        proj = get_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    raw_bytes = await image.read()
    turnaround_path = project_file_path(project_id, "rig/turnaround_sheet.png")
    turnaround_path.parent.mkdir(parents=True, exist_ok=True)
    turnaround_path.write_bytes(raw_bytes)

    try:
        view_slices = await asyncio.to_thread(split_turnaround_sheet, raw_bytes)
        for vk, f_val in (("front", "front"), ("back", "back"), ("side", "side_right")):
            await _slice_single_view_into_rig(
                project_id,
                proj,
                view_slices[vk],
                mode=mode,
                key_color=key_color,
                min_area=min_area,
                padding=padding,
                denoise_specks=denoise_specks,
                erode_px=erode_px,
                split_strategy=split_strategy,
                facing=f_val,
                neck_ratio=neck_ratio,
                hip_ratio=hip_ratio,
                mesh_density=18,
                weight_falloff=2.8,
                view_key_override=vk,
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    rig_data = _ensure_rig_views(proj["rig"])
    rig_data["active_view"] = "side"
    _mirror_active_view(rig_data)
    proj["rig"] = rig_data
    save_project(proj)
    return {"project": proj, "rig": rig_data}


@app.post("/api/projects/{project_id}/rig/switch-view")
def api_rig_switch_view(project_id: str, body: RigSwitchViewBody) -> dict[str, Any]:
    """Switch active view between 'front', 'side', and 'back', saving current edits cleanly."""
    try:
        proj = get_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    target_view = (body.view or "").strip().lower()
    if target_view not in ("front", "side", "back"):
        raise HTTPException(status_code=400, detail=f"不支持的朝向视图: {body.view}")

    rig = _ensure_rig_views(proj.get("rig") or {"sheet_size": [1024, 1024], "rig_mode": "parts", "facing": "side_right", "parts": [], "slots": []})
    cur_view = rig.get("active_view") or _facing_to_view_key(rig.get("facing", "side_right"))
    if body.parts is not None or body.slots is not None:
        cur_entry = rig["views"].setdefault(cur_view, {
            "facing": body.facing or rig.get("facing", "side_right"),
            "sheet_size": copy.deepcopy(rig.get("sheet_size", [1024, 1024])),
            "parts": [],
            "slots": [],
        })
        if body.parts is not None:
            cur_entry["parts"] = copy.deepcopy(body.parts)
        if body.slots is not None:
            cur_entry["slots"] = copy.deepcopy(body.slots)
        if body.facing is not None:
            cur_entry["facing"] = body.facing

    rig["active_view"] = target_view
    rig["rig_mode"] = "parts"
    _mirror_active_view(rig)
    proj["rig"] = rig
    save_project(proj)
    return {"project": proj, "rig": rig}


@app.post("/api/projects/{project_id}/rig/builds")
def api_rig_create_build(project_id: str, body: RigBuildCreateBody) -> dict[str, Any]:
    """Create or rename an equipment/skin Build pack (Don't Starve OverrideSymbol style)."""
    try:
        proj = get_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    bname = body.name.strip()
    if not bname:
        raise HTTPException(status_code=400, detail="皮肤包名称不能为空")

    rig = _ensure_rig_views(proj.get("rig") or {"sheet_size": [1024, 1024], "parts": [], "slots": []})
    builds = rig.setdefault("builds", [])
    existing = next((b for b in builds if body.build_id and b.get("id") == body.build_id), None)
    if existing is not None:
        existing["name"] = bname
        entry = existing
    else:
        entry = {
            "id": f"build_{uuid.uuid4().hex[:8]}",
            "name": bname,
            "overrides": {},
        }
        builds.append(entry)
        rig["active_build_id"] = entry["id"]

    proj["rig"] = rig
    save_project(proj)
    return {"build": entry, "builds": builds, "rig": rig, "project": proj}


@app.delete("/api/projects/{project_id}/rig/builds/{build_id}")
def api_rig_delete_build(project_id: str, build_id: str) -> dict[str, Any]:
    try:
        proj = get_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    rig = _ensure_rig_views(proj.get("rig") or {})
    builds = rig.get("builds") or []
    idx = next((i for i, b in enumerate(builds) if b.get("id") == build_id), -1)
    if idx < 0:
        raise HTTPException(status_code=404, detail=f"找不到皮肤包: {build_id}")

    builds.pop(idx)
    if rig.get("active_build_id") == build_id:
        rig["active_build_id"] = builds[0]["id"] if builds else ""
    builds_dir = project_file_path(project_id, "rig/builds")
    if builds_dir.exists():
        for fp in builds_dir.glob(f"{build_id}_*.png"):
            fp.unlink()
    proj["rig"] = rig
    save_project(proj)
    return {"builds": builds, "rig": rig, "project": proj}


@app.post("/api/projects/{project_id}/rig/builds/{build_id}/override")
async def api_rig_upload_build_override(
    project_id: str,
    build_id: str,
    image: UploadFile = File(...),
    view: str = Form("side"),
    symbol: str = Form("swap_body"),
    mode: str = Form("hybrid"),
    key_color: str = Form("auto"),
) -> dict[str, Any]:
    """Upload and auto-matte an override sprite for a (view, symbol) slot in a Build pack."""
    try:
        proj = get_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    rig = _ensure_rig_views(proj.get("rig") or {})
    build = next((b for b in (rig.get("builds") or []) if b.get("id") == build_id), None)
    if build is None:
        raise HTTPException(status_code=404, detail=f"找不到皮肤包: {build_id}")

    vk = view.strip().lower()
    if vk not in ("front", "side", "back"):
        vk = "side"
    sym = "".join(ch if (ch.isalnum() or ch == "_") else "_" for ch in symbol.strip()) or "swap_body"
    raw_bytes = await image.read()
    png_bytes, pw, ph = await asyncio.to_thread(extract_build_override_sprite, raw_bytes, mode=mode, key_color=key_color)

    builds_dir = project_file_path(project_id, "rig/builds")
    builds_dir.mkdir(parents=True, exist_ok=True)
    fname = f"{build_id}_{vk}_{sym}.png"
    (builds_dir / fname).write_bytes(png_bytes)

    key = f"{vk}:{sym}"
    prev_ov = (build.get("overrides") or {}).get(key, {})
    ov_entry = {
        "view": vk,
        "symbol": sym,
        "file": fname,
        "rel_path": f"rig/builds/{fname}",
        "width": pw,
        "height": ph,
        "offset_x": float(prev_ov.get("offset_x", 0.0)),
        "offset_y": float(prev_ov.get("offset_y", 0.0)),
        "scale": float(prev_ov.get("scale", 1.0)),
        "rot_deg": float(prev_ov.get("rot_deg", 0.0)),
    }
    build.setdefault("overrides", {})[key] = ov_entry
    rig["active_build_id"] = build_id
    proj["rig"] = rig
    save_project(proj)
    return {"override": ov_entry, "build": build, "rig": rig, "project": proj}


@app.post("/api/projects/{project_id}/rig/builds/{build_id}/transform")
def api_rig_transform_build_override(project_id: str, build_id: str, body: RigBuildTransformBody) -> dict[str, Any]:
    try:
        proj = get_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    rig = _ensure_rig_views(proj.get("rig") or {})
    build = next((b for b in (rig.get("builds") or []) if b.get("id") == build_id), None)
    if build is None:
        raise HTTPException(status_code=404, detail=f"找不到皮肤包: {build_id}")

    key = f"{body.view.strip().lower()}:{body.symbol.strip()}"
    overrides = build.setdefault("overrides", {})
    if body.remove:
        ov = overrides.pop(key, None)
        if ov and ov.get("file"):
            fp = project_file_path(project_id, f"rig/builds/{ov['file']}")
            if fp.exists():
                fp.unlink()
    else:
        ov = overrides.get(key)
        if ov is None:
            raise HTTPException(status_code=404, detail=f"该皮肤包尚未上传 {key} 覆盖贴图")
        ov["offset_x"] = round(float(body.offset_x), 1)
        ov["offset_y"] = round(float(body.offset_y), 1)
        ov["scale"] = round(max(0.1, float(body.scale)), 3)
        ov["rot_deg"] = round(float(body.rot_deg), 1)

    proj["rig"] = rig
    save_project(proj)
    return {"build": build, "rig": rig, "project": proj}


@app.post("/api/projects/{project_id}/rig/active-build")
def api_rig_set_active_build(project_id: str, body: RigActiveBuildBody) -> dict[str, Any]:
    try:
        proj = get_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    rig = _ensure_rig_views(proj.get("rig") or {})
    bid = (body.build_id or "").strip()
    if bid and not any(b.get("id") == bid for b in (rig.get("builds") or [])):
        raise HTTPException(status_code=404, detail=f"找不到皮肤包: {bid}")
    rig["active_build_id"] = bid
    proj["rig"] = rig
    save_project(proj)
    return {"rig": rig, "project": proj}


@app.post("/api/projects/{project_id}/rig/update")
def api_rig_update(project_id: str, body: RigUpdateBody) -> dict[str, Any]:
    try:
        proj = get_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    rig = _ensure_rig_views(proj.get("rig") or {"sheet_size": [1024, 1024], "parts": [], "slots": []})
    rig["parts"] = body.parts
    rig["slots"] = body.slots
    if body.rig_mode is not None:
        rig["rig_mode"] = body.rig_mode
    if body.facing is not None:
        rig["facing"] = body.facing
    if body.skinned_mesh is not None:
        rig["skinned_mesh"] = body.skinned_mesh
    av = rig.get("active_view") or _facing_to_view_key(rig.get("facing", "side_right"))
    rig["active_view"] = av
    rig["views"][av] = {
        "facing": rig.get("facing", "side_right"),
        "sheet_size": copy.deepcopy(rig.get("sheet_size", [1024, 1024])),
        "parts": copy.deepcopy(body.parts),
        "slots": copy.deepcopy(body.slots),
    }
    proj["rig"] = rig
    save_project(proj)
    return {"project": proj, "rig": rig}


@app.post("/api/projects/{project_id}/rig/presets")
def api_rig_save_preset(project_id: str, body: RigPresetSaveBody) -> dict[str, Any]:
    """Save or overwrite a named rig layout preset snapshot (parts, slots, bones, facing, mode)."""
    try:
        proj = get_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    preset_name = body.name.strip()
    if not preset_name:
        raise HTTPException(status_code=400, detail="方案名称不能为空")

    rig = proj.get("rig") or {"sheet_size": [1024, 1024], "parts": [], "slots": [], "presets": []}
    if body.parts is not None:
        rig["parts"] = copy.deepcopy(body.parts)
    if body.slots is not None:
        rig["slots"] = copy.deepcopy(body.slots)
    if body.rig_mode is not None:
        rig["rig_mode"] = body.rig_mode
    if body.facing is not None:
        rig["facing"] = body.facing
    if body.bones is not None and isinstance(rig.get("skinned_mesh"), dict):
        rig["skinned_mesh"]["bones"] = copy.deepcopy(body.bones)

    presets = rig.setdefault("presets", [])
    now_iso = datetime.now(timezone.utc).isoformat()
    sm = rig.get("skinned_mesh") if isinstance(rig.get("skinned_mesh"), dict) else None
    snapshot = {
        "rig_mode": rig.get("rig_mode", "parts"),
        "facing": rig.get("facing", "side_right"),
        "parts": copy.deepcopy(rig.get("parts", [])),
        "slots": copy.deepcopy(rig.get("slots", [])),
        "bones": copy.deepcopy(sm.get("bones", [])) if sm else [],
    }

    target_entry = next((p for p in presets if body.preset_id and p.get("id") == body.preset_id), None)
    if target_entry is not None:
        target_entry["name"] = preset_name
        target_entry["updated_at"] = now_iso
        target_entry.update(snapshot)
    else:
        target_entry = {
            "id": f"preset_{uuid.uuid4().hex[:8]}",
            "name": preset_name,
            "created_at": now_iso,
            "updated_at": now_iso,
            **snapshot,
        }
        presets.append(target_entry)

    proj["rig"] = rig
    save_project(proj)
    return {"preset": target_entry, "presets": presets, "project": proj}


@app.post("/api/projects/{project_id}/rig/presets/{preset_id}/load")
def api_rig_load_preset(
    project_id: str,
    preset_id: str,
    body: RigPresetLoadBody | None = Body(default=None),
) -> dict[str, Any]:
    """Restore a saved rig preset onto the active rig configuration without losing image file links."""
    try:
        proj = get_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    rig = proj.get("rig") or {}
    presets = rig.get("presets") or []
    entry = next((p for p in presets if p.get("id") == preset_id), None)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"找不到保存方案: {preset_id}")

    req_mode = (body.rig_mode or "").strip() if body else ""
    if req_mode in ("parts", "skinned_mesh"):
        rig["rig_mode"] = req_mode
    else:
        rig["rig_mode"] = entry.get("rig_mode") or rig.get("rig_mode", "parts")
    rig["facing"] = entry.get("facing") or rig.get("facing", "side_right")
    rig["slots"] = copy.deepcopy(entry.get("slots", []))

    saved_parts = entry.get("parts") or []
    if saved_parts:
        live_by_id = {p.get("id"): p for p in (rig.get("parts") or [])}
        overlay_keys = ("name", "symbol", "parent_id", "z_index", "pivot_x", "pivot_y", "pos_x", "pos_y", "rest_rot_deg")
        restored_parts: list[dict[str, Any]] = []
        for sp in saved_parts:
            sid = sp.get("id")
            if sid and sid in live_by_id:
                merged = copy.deepcopy(live_by_id[sid])
                for k in overlay_keys:
                    if k in sp:
                        merged[k] = copy.deepcopy(sp[k])
                    elif k == "rest_rot_deg":
                        merged.pop("rest_rot_deg", None)
                restored_parts.append(merged)
            else:
                restored_parts.append(copy.deepcopy(sp))
        rig["parts"] = restored_parts
    else:
        rig["parts"] = []

    saved_bones = entry.get("bones") or []
    sm = rig.get("skinned_mesh")
    if saved_bones and isinstance(sm, dict) and sm.get("vertices"):
        rig["skinned_mesh"] = recompute_skinned_mesh_weights(
            sm,
            bones=copy.deepcopy(saved_bones),
            falloff=float(sm.get("weight_falloff", 2.8)),
            max_influences=3,
        )

    proj["rig"] = _ensure_rig_views(rig)
    av = proj["rig"].get("active_view") or _facing_to_view_key(proj["rig"].get("facing", "side_right"))
    proj["rig"]["views"][av] = {
        "facing": proj["rig"].get("facing", "side_right"),
        "sheet_size": copy.deepcopy(proj["rig"].get("sheet_size", [1024, 1024])),
        "parts": copy.deepcopy(proj["rig"].get("parts", [])),
        "slots": copy.deepcopy(proj["rig"].get("slots", [])),
    }
    save_project(proj)
    return {"project": proj, "rig": proj["rig"], "preset": entry}


@app.delete("/api/projects/{project_id}/rig/presets/{preset_id}")
def api_rig_delete_preset(project_id: str, preset_id: str) -> dict[str, Any]:
    """Delete a saved rig preset."""
    try:
        proj = get_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    rig = proj.get("rig") or {}
    presets = rig.get("presets") or []
    idx = next((i for i, p in enumerate(presets) if p.get("id") == preset_id), -1)
    if idx < 0:
        raise HTTPException(status_code=404, detail=f"找不到保存方案: {preset_id}")

    presets.pop(idx)
    rig["presets"] = presets
    proj["rig"] = rig
    save_project(proj)
    return {"presets": presets, "project": proj}


@app.post("/api/projects/{project_id}/rig/parts/{part_id}/mask")
async def api_update_rig_part_mask(
    project_id: str,
    part_id: str,
    mask: UploadFile = File(...),
) -> dict[str, Any]:
    try:
        proj = get_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    rig = _ensure_rig_views(proj.get("rig") or {})
    parts = rig.get("parts") or []
    target = next((p for p in parts if p.get("id") == part_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail=f"找不到部件: {part_id}")

    parts_dir = project_file_path(project_id, "rig/parts")
    av = rig.get("active_view") or _facing_to_view_key(rig.get("facing", "side_right"))
    sheet_path = project_file_path(project_id, f"rig/parts_sheet_{av}.png")
    if not sheet_path.exists():
        sheet_path = project_file_path(project_id, "rig/parts_sheet.png")
    try:
        res = reapply_rig_part_mask(
            parts_dir=parts_dir,
            part_meta=target,
            new_mask_bytes=await mask.read(),
            sheet_path=sheet_path,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    target.update(res)
    if av in (rig.get("views") or {}):
        for vp in rig["views"][av].get("parts", []):
            if vp.get("id") == part_id:
                vp.update(res)
    proj["rig"] = rig
    save_project(proj)
    return {"part": target, "project": proj}


@app.post("/api/projects/{project_id}/rig/recompute-weights")
def api_rig_recompute_weights(project_id: str, body: RigRecomputeWeightsBody) -> dict[str, Any]:
    try:
        proj = get_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    rig = proj.get("rig") or {}
    sm = rig.get("skinned_mesh")
    if not sm or not sm.get("vertices"):
        raise HTTPException(status_code=400, detail="当前项目尚未生成软蒙皮网格")

    rig["skinned_mesh"] = recompute_skinned_mesh_weights(
        sm,
        bones=body.bones,
        falloff=body.falloff,
        max_influences=body.max_influences,
    )
    proj["rig"] = rig
    save_project(proj)
    return {"project": proj, "rig": rig}


@app.post("/api/projects/{project_id}/rig/export")
def api_rig_export(project_id: str, body: RigExportBody) -> dict[str, Any]:
    try:
        proj = get_project(project_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    rig = proj.get("rig")
    if not rig or (not rig.get("parts") and not rig.get("skinned_mesh") and not rig.get("views")):
        raise HTTPException(status_code=400, detail="请先上传并生成 2D 骨骼拆件或软蒙皮网格")

    godot_proj = ""
    if body.direct_write_godot:
        settings = load_settings()
        godot_proj = (body.godot_project_dir or settings.get("godot_project_dir", "")).strip()
        if not godot_proj:
            raise HTTPException(status_code=400, detail="开启直写 Godot 前，请先配置本地 Godot 工程目录")

    safe_char = _safe_action_name(proj.get("name", project_id))
    zip_name = f"{project_id}_{safe_char}_rig.zip"
    zip_path = EXPORTS_DIR / zip_name
    parts_dir = project_file_path(project_id, "rig/parts")
    builds_dir = project_file_path(project_id, "rig/builds")
    try:
        meta = export_rig_bundle(
            parts_dir=parts_dir,
            rig_data=rig,
            out_zip_path=zip_path,
            character_name=safe_char,
            godot_res_dir=body.godot_res_dir,
            godot_project_dir=godot_proj,
            export_mode=body.export_mode,
            include_animations=body.include_animations,
            builds_dir=builds_dir,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "download_url": f"/api/exports/{zip_name}",
        "filename": zip_name,
        "metadata": meta,
    }


@app.get("/api/projects/{project_id}/files/{rel_path:path}")
def api_get_project_file(project_id: str, rel_path: str) -> FileResponse:
    try:
        fp = project_file_path(project_id, rel_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not fp.exists() or not fp.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(fp, headers={"Cache-Control": "no-store"})


@app.get("/api/exports/{filename}")
def api_download_export(filename: str) -> FileResponse:
    safe_name = Path(filename).name
    fp = EXPORTS_DIR / safe_name
    if not fp.exists():
        raise HTTPException(status_code=404, detail="导出包不存在")
    return FileResponse(fp, filename=safe_name, media_type="application/zip")


# ---- Game Asset Studio Screening & Direct Import ----

GAME_ASSET_ALLOWED_EXTS = {
    ".png", ".jpg", ".jpeg", ".webp", ".svg",
    ".wav", ".ogg", ".mp3",
    ".tscn", ".scn", ".glb", ".gltf", ".tres",
}
DEFAULT_BREWLAND_GODOT_CANDIDATES = (
    Path(r"D:\代号：酒世界\game"),
    Path(r"E:\代号：酒世界\game"),
)


def _resolve_godot_project_dir(override_dir: str = "") -> Path:
    raw = override_dir.strip()
    if not raw:
        raw = str(load_settings().get("godot_project_dir", "")).strip()
    if raw:
        p = Path(raw).expanduser().resolve()
        if (p / "project.godot").is_file():
            return p
        raise HTTPException(status_code=400, detail=f"未在目录中找到 project.godot：{p}")

    for cand in DEFAULT_BREWLAND_GODOT_CANDIDATES:
        if (cand / "project.godot").is_file():
            return cand.resolve()
    raise HTTPException(status_code=400, detail="请先填写本地 Godot 4 工程根目录（包含 project.godot）")


def _resolve_res_path(proj_dir: Path, res_path: str) -> Path:
    rp = res_path.strip().replace("\\", "/")
    if rp.startswith("res://"):
        rel = rp[6:].lstrip("/")
    else:
        rel = rp.lstrip("/")
    if not rel:
        raise HTTPException(status_code=400, detail="无效的 res:// 资源路径")
    base = proj_dir.resolve()
    target = (base / rel).resolve()
    if not target.is_relative_to(base):
        raise HTTPException(status_code=400, detail="路径越界，禁止访问工程外文件")
    return target


def _load_game_manifest_and_overrides(proj_dir: Path) -> tuple[dict[str, Any], Path, dict[str, str], str]:
    manifest_file = _resolve_res_path(proj_dir, "res://config/asset_studio_manifest.json")
    if not manifest_file.is_file():
        raise HTTPException(status_code=404, detail=f"未找到槽位清单：{manifest_file}")
    try:
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"解析 asset_studio_manifest.json 失败: {exc}") from exc

    overrides_res = str(manifest.get("overrides_path") or "res://config/asset_overrides.json")
    candidates_root = str(manifest.get("candidates_root") or "res://assets/candidates").rstrip("/")
    overrides_file = _resolve_res_path(proj_dir, overrides_res)

    overrides: dict[str, str] = {}
    if overrides_file.is_file():
        try:
            raw_ov = json.loads(overrides_file.read_text(encoding="utf-8"))
            if isinstance(raw_ov, dict):
                overrides = {str(k): str(v) for k, v in raw_ov.items() if str(v).strip()}
        except Exception:
            overrides = {}
    return manifest, overrides_file, overrides, candidates_root


def _save_game_overrides(overrides_file: Path, overrides: dict[str, str]) -> None:
    overrides_file.parent.mkdir(parents=True, exist_ok=True)
    overrides_file.write_text(
        json.dumps(overrides, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )


def _sanitize_asset_filename(orig_name: str, default_ext: str = ".png") -> str:
    p = Path(orig_name or "asset.png")
    ext = p.suffix.lower() or default_ext
    if ext not in GAME_ASSET_ALLOWED_EXTS:
        raise HTTPException(status_code=400, detail=f"不支持的资产格式: {ext}")
    stem = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in p.stem)
    stem = stem.strip("_") or "imported"
    return f"{stem}{ext}"


@app.get("/api/game-assets/catalog")
def api_game_assets_catalog(project_dir: str = "") -> dict[str, Any]:
    proj_dir = _resolve_godot_project_dir(project_dir)
    if project_dir.strip():
        save_settings({"godot_project_dir": str(proj_dir)})
    elif not str(load_settings().get("godot_project_dir", "")).strip():
        save_settings({"godot_project_dir": str(proj_dir)})

    manifest, _ov_file, overrides, candidates_root = _load_game_manifest_and_overrides(proj_dir)
    categories = [
        {"id": str(c.get("id", "")), "label": str(c.get("label", c.get("id", "")))}
        for c in (manifest.get("categories") or [])
        if isinstance(c, dict) and str(c.get("id", "")).strip()
    ]

    slots_out: list[dict[str, Any]] = []
    q_proj = quote(str(proj_dir), safe="")
    for raw_slot in (manifest.get("slots") or []):
        if not isinstance(raw_slot, dict):
            continue
        sid = str(raw_slot.get("id", "")).strip()
        if not sid:
            continue
        cdir_res = str(raw_slot.get("candidates_dir") or f"{candidates_root}/{sid}").rstrip("/")
        cdir_abs = _resolve_res_path(proj_dir, cdir_res)

        candidates: list[dict[str, Any]] = []
        if cdir_abs.is_dir():
            for fp in sorted(cdir_abs.iterdir(), key=lambda x: x.name.lower()):
                if not fp.is_file() or fp.name.startswith("."):
                    continue
                ext = fp.suffix.lower()
                if ext not in GAME_ASSET_ALLOWED_EXTS:
                    continue
                res_p = f"{cdir_res}/{fp.name}"
                candidates.append({
                    "name": fp.name,
                    "res_path": res_p,
                    "ext": ext.lstrip("."),
                    "size_bytes": fp.stat().st_size,
                    "preview_url": f"/api/game-assets/file?res_path={quote(res_p, safe='')}&project_dir={q_proj}",
                })

        slots_out.append({
            "id": sid,
            "category": str(raw_slot.get("category", "ui")),
            "kind": str(raw_slot.get("kind", "texture")),
            "label": str(raw_slot.get("label", sid)),
            "spec": str(raw_slot.get("spec", "")),
            "default_path": str(raw_slot.get("default_path", "")),
            "active_override": overrides.get(sid, ""),
            "candidates": candidates,
        })

    return {
        "project_dir": str(proj_dir),
        "categories": categories,
        "overrides": overrides,
        "slots": slots_out,
    }


_SVG_BARE_AMP_RE = re.compile(r"&(?!amp;|lt;|gt;|quot;|apos;|#[0-9]+;|#x[0-9a-fA-F]+;)")


@app.get("/api/game-assets/file")
def api_game_assets_file(res_path: str, project_dir: str = "") -> Response:
    proj_dir = _resolve_godot_project_dir(project_dir)
    fp = _resolve_res_path(proj_dir, res_path)
    if not fp.is_file():
        raise HTTPException(status_code=404, detail=f"资源文件不存在: {res_path}")
    if fp.suffix.lower() == ".svg":
        raw_svg = fp.read_text(encoding="utf-8", errors="replace")
        safe_svg = _SVG_BARE_AMP_RE.sub("&amp;", raw_svg)
        return Response(
            content=safe_svg.encode("utf-8"),
            media_type="image/svg+xml",
            headers={"Cache-Control": "no-store"},
        )
    return FileResponse(fp, headers={"Cache-Control": "no-store"})


@app.post("/api/game-assets/select")
def api_game_assets_select(body: GameAssetSelectBody) -> dict[str, Any]:
    proj_dir = _resolve_godot_project_dir(body.project_dir)
    _manifest, ov_file, overrides, _croot = _load_game_manifest_and_overrides(proj_dir)
    fp = _resolve_res_path(proj_dir, body.res_path)
    if not fp.is_file():
        raise HTTPException(status_code=404, detail=f"候选文件不存在: {body.res_path}")
    overrides[body.slot_id] = body.res_path
    _save_game_overrides(ov_file, overrides)
    return {"ok": True, "slot_id": body.slot_id, "res_path": body.res_path, "overrides": overrides}


@app.post("/api/game-assets/reset")
def api_game_assets_reset(body: GameAssetResetBody) -> dict[str, Any]:
    proj_dir = _resolve_godot_project_dir(body.project_dir)
    _manifest, ov_file, overrides, _croot = _load_game_manifest_and_overrides(proj_dir)
    overrides.pop(body.slot_id, None)
    _save_game_overrides(ov_file, overrides)
    return {"ok": True, "slot_id": body.slot_id, "overrides": overrides}


@app.post("/api/game-assets/upload")
async def api_game_assets_upload(
    slot_id: str = Form(...),
    file: UploadFile = File(...),
    apply_now: bool = Form(True),
    project_dir: str = Form(""),
) -> dict[str, Any]:
    proj_dir = _resolve_godot_project_dir(project_dir)
    _manifest, ov_file, overrides, candidates_root = _load_game_manifest_and_overrides(proj_dir)
    sid = _safe_action_name(slot_id)
    fname = _sanitize_asset_filename(file.filename or "asset.png")
    cdir_res = f"{candidates_root}/{sid}"
    cdir_abs = _resolve_res_path(proj_dir, cdir_res)
    cdir_abs.mkdir(parents=True, exist_ok=True)

    target = cdir_abs / fname
    if target.exists():
        stem = target.stem
        ext = target.suffix
        idx = 2
        while (cdir_abs / f"{stem}_{idx}{ext}").exists():
            idx += 1
        fname = f"{stem}_{idx}{ext}"
        target = cdir_abs / fname

    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="上传文件为空")
    target.write_bytes(raw)
    res_path = f"{cdir_res}/{fname}"
    if apply_now:
        overrides[sid] = res_path
        _save_game_overrides(ov_file, overrides)
    return {"ok": True, "slot_id": sid, "res_path": res_path, "filename": fname, "overrides": overrides}


@app.post("/api/game-assets/import-from-project")
def api_game_assets_import_from_project(body: GameAssetImportFromStudioBody) -> dict[str, Any]:
    proj_dir = _resolve_godot_project_dir(body.project_dir)
    _manifest, ov_file, overrides, candidates_root = _load_game_manifest_and_overrides(proj_dir)
    try:
        src = project_file_path(body.project_id, body.rel_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not src.is_file():
        raise HTTPException(status_code=404, detail="工作台源文件不存在")

    sid = _safe_action_name(body.slot_id)
    fname = _sanitize_asset_filename(src.name)
    cdir_res = f"{candidates_root}/{sid}"
    cdir_abs = _resolve_res_path(proj_dir, cdir_res)
    cdir_abs.mkdir(parents=True, exist_ok=True)

    target = cdir_abs / fname
    if target.exists():
        stem = target.stem
        ext = target.suffix
        idx = 2
        while (cdir_abs / f"{stem}_{idx}{ext}").exists():
            idx += 1
        fname = f"{stem}_{idx}{ext}"
        target = cdir_abs / fname

    shutil.copy2(src, target)
    res_path = f"{cdir_res}/{fname}"
    if body.apply_now:
        overrides[sid] = res_path
        _save_game_overrides(ov_file, overrides)
    return {"ok": True, "slot_id": sid, "res_path": res_path, "filename": fname, "overrides": overrides}


@app.exception_handler(Exception)
async def global_exception_handler(request, exc: Exception):
    return JSONResponse(status_code=500, content={"detail": str(exc)})


STATIC_DIR = BASE_DIR / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
