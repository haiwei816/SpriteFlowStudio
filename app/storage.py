from __future__ import annotations

import json
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import PROJECTS_DIR, SETTINGS_FILE


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


DEFAULT_SETTINGS: dict[str, Any] = {
    "default_provider": "manual_flow",
    "gemini_api_key": "",
    "gemini_base_url": "https://generativelanguage.googleapis.com/v1beta",
    "gemini_image_model": "gemini-2.5-flash-image",
    "veo_model": "veo-3.0-generate-preview",
    "custom_http_url": "",
    "custom_http_key": "",
    "godot_res_dir": "res://assets/sprites",
    "godot_project_dir": "",
}


def load_settings() -> dict[str, Any]:
    if not SETTINGS_FILE.exists():
        return dict(DEFAULT_SETTINGS)
    saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    return {**DEFAULT_SETTINGS, **saved}


def save_settings(updates: dict[str, Any]) -> dict[str, Any]:
    cur = load_settings()
    for k, v in updates.items():
        if v is not None:
            cur[k] = v
    SETTINGS_FILE.write_text(json.dumps(cur, ensure_ascii=False, indent=2), encoding="utf-8")
    return cur


def _project_dir(project_id: str) -> Path:
    safe_id = "".join(ch for ch in project_id if ch.isalnum() or ch in ("_", "-"))
    if not safe_id:
        raise ValueError("无效的 project_id")
    return PROJECTS_DIR / safe_id


def _manifest_path(project_id: str) -> Path:
    return _project_dir(project_id) / "project.json"


def list_projects() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for p in sorted(PROJECTS_DIR.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        mf = p / "project.json"
        if mf.exists():
            try:
                items.append(json.loads(mf.read_text(encoding="utf-8")))
            except Exception:
                continue
    return items


def get_project(project_id: str) -> dict[str, Any]:
    mf = _manifest_path(project_id)
    if not mf.exists():
        raise FileNotFoundError(f"项目不存在: {project_id}")
    data = json.loads(mf.read_text(encoding="utf-8"))
    data.setdefault("actions", {})
    data.setdefault("rig", None)
    data.setdefault("static_assets", [])
    return data


def save_project(data: dict[str, Any]) -> dict[str, Any]:
    data["updated_at"] = _now_iso()
    mf = _manifest_path(data["id"])
    mf.parent.mkdir(parents=True, exist_ok=True)
    mf.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def create_project(name: str) -> dict[str, Any]:
    pid = f"proj_{uuid.uuid4().hex[:8]}"
    pdir = _project_dir(pid)
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "actions").mkdir(exist_ok=True)
    (pdir / "rig" / "parts").mkdir(parents=True, exist_ok=True)
    (pdir / "static_assets").mkdir(exist_ok=True)
    data = {
        "id": pid,
        "name": name.strip() or "未命名角色",
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
        "raw_reference": None,
        "preprocessed_reference": None,
        "preprocess_meta": None,
        "actions": {},
        "rig": None,
        "static_assets": [],
    }
    return save_project(data)


def delete_project(project_id: str) -> None:
    pdir = _project_dir(project_id)
    if pdir.exists():
        shutil.rmtree(pdir)


def project_file_path(project_id: str, rel_path: str) -> Path:
    pdir = _project_dir(project_id).resolve()
    target = (pdir / rel_path).resolve()
    if pdir not in target.parents and target != pdir:
        raise ValueError("非法文件路径")
    return target
