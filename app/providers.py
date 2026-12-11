from __future__ import annotations

import base64
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import httpx


@dataclass
class VideoGenRequest:
    prompt: str
    start_image_bytes: bytes
    end_image_bytes: bytes | None = None
    aspect_ratio: str = "1:1"
    duration_seconds: int = 4
    model: str = "veo-3.0-generate-preview"
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class VideoGenJob:
    provider_id: str
    job_id: str
    status: str  # "queued" | "running" | "succeeded" | "failed" | "manual"
    message: str = ""
    video_bytes: bytes | None = None
    raw: dict[str, Any] = field(default_factory=dict)


class VideoProvider(Protocol):
    provider_id: str
    display_name: str
    requires_api_key: bool
    supports_end_frame: bool

    def info(self) -> dict[str, Any]: ...
    async def submit(self, req: VideoGenRequest, api_key: str = "", base_url: str = "") -> VideoGenJob: ...
    async def poll(self, job_id: str, api_key: str = "", base_url: str = "") -> VideoGenJob: ...


class ManualFlowProvider:
    """Route B default: user runs Google Flow in browser and drops the downloaded MP4 back."""

    provider_id = "manual_flow"
    display_name = "Google Flow 网页端 (手动导入 MP4 · 零额外费用)"
    requires_api_key = False
    supports_end_frame = True

    def info(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "display_name": self.display_name,
            "requires_api_key": self.requires_api_key,
            "supports_end_frame": self.supports_end_frame,
            "description": "使用右侧生成的参考图和提示词，在 Google Flow 中生成视频后拖入工作台。",
        }

    async def submit(self, req: VideoGenRequest, api_key: str = "", base_url: str = "") -> VideoGenJob:
        return VideoGenJob(
            provider_id=self.provider_id,
            job_id="manual",
            status="manual",
            message="请使用生成的参考图与提示词在 Google Flow 网页端生成视频并上传 MP4。",
        )

    async def poll(self, job_id: str, api_key: str = "", base_url: str = "") -> VideoGenJob:
        return VideoGenJob(provider_id=self.provider_id, job_id=job_id, status="manual")


class GeminiVeoProvider:
    """Reserved official Gemini API Veo adapter (plug in API key when ready for 1-click automation)."""

    provider_id = "gemini_veo"
    display_name = "Google Gemini Veo API (预留自动接口)"
    requires_api_key = True
    supports_end_frame = True

    DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"

    def info(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "display_name": self.display_name,
            "requires_api_key": self.requires_api_key,
            "supports_end_frame": self.supports_end_frame,
            "default_model": "veo-3.0-generate-preview",
            "description": "填写 Gemini API Key 后可直接通过官方 Veo 接口图生视频（支持首尾帧）。",
        }

    async def submit(self, req: VideoGenRequest, api_key: str = "", base_url: str = "") -> VideoGenJob:
        if not api_key.strip():
            raise ValueError("尚未配置 Gemini API Key。请在右上角「API 设置」中填写 Key，或先使用 Google Flow 手动导入。")

        root = (base_url or self.DEFAULT_BASE_URL).rstrip("/")
        url = f"{root}/models/{req.model}:predictLongRunning"

        instance: dict[str, Any] = {
            "prompt": req.prompt,
            "image": {
                "bytesBase64Encoded": base64.b64encode(req.start_image_bytes).decode("ascii"),
                "mimeType": "image/png",
            },
        }
        if req.end_image_bytes:
            instance["lastFrame"] = {
                "bytesBase64Encoded": base64.b64encode(req.end_image_bytes).decode("ascii"),
                "mimeType": "image/png",
            }

        payload = {
            "instances": [instance],
            "parameters": {
                "aspectRatio": req.aspect_ratio,
                "durationSeconds": req.duration_seconds,
            },
        }

        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                url,
                headers={"x-goog-api-key": api_key.strip(), "Content-Type": "application/json"},
                json=payload,
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"Veo API 提交失败 ({resp.status_code}): {resp.text[:500]}")
            data = resp.json()

        op_name = data.get("name") or data.get("id") or ""
        if not op_name:
            raise RuntimeError(f"Veo API 未返回任务 ID: {data}")
        return VideoGenJob(
            provider_id=self.provider_id,
            job_id=op_name,
            status="running",
            message="Veo 生成任务已提交，正在等待渲染完成…",
            raw=data,
        )

    async def poll(self, job_id: str, api_key: str = "", base_url: str = "") -> VideoGenJob:
        if not api_key.strip():
            raise ValueError("缺少 Gemini API Key")
        root = (base_url or self.DEFAULT_BASE_URL).rstrip("/")
        op_path = job_id.lstrip("/")
        url = f"{root}/{op_path}" if not job_id.startswith("http") else job_id

        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.get(url, headers={"x-goog-api-key": api_key.strip()})
            if resp.status_code >= 400:
                raise RuntimeError(f"Veo 状态查询失败 ({resp.status_code}): {resp.text[:400]}")
            data = resp.json()

            if not data.get("done"):
                return VideoGenJob(
                    provider_id=self.provider_id,
                    job_id=job_id,
                    status="running",
                    message="Veo 正在生成视频中…",
                    raw=data,
                )

            if "error" in data:
                return VideoGenJob(
                    provider_id=self.provider_id,
                    job_id=job_id,
                    status="failed",
                    message=str(data["error"]),
                    raw=data,
                )

            # Extract video bytes or download URI from Veo response structure
            response_obj = data.get("response", {})
            samples = (
                response_obj.get("generateVideoResponse", {}).get("generatedSamples")
                or response_obj.get("generatedVideos")
                or []
            )
            video_bytes: bytes | None = None
            if samples:
                video_obj = samples[0].get("video", samples[0])
                if video_obj.get("bytesBase64Encoded"):
                    video_bytes = base64.b64decode(video_obj["bytesBase64Encoded"])
                elif video_obj.get("uri"):
                    dl = await client.get(video_obj["uri"], headers={"x-goog-api-key": api_key.strip()}, follow_redirects=True)
                    dl.raise_for_status()
                    video_bytes = dl.content

            if not video_bytes:
                return VideoGenJob(
                    provider_id=self.provider_id,
                    job_id=job_id,
                    status="failed",
                    message=f"任务已完成但未解析到视频数据: {str(data)[:400]}",
                    raw=data,
                )

            return VideoGenJob(
                provider_id=self.provider_id,
                job_id=job_id,
                status="succeeded",
                message="Veo 视频生成成功",
                video_bytes=video_bytes,
                raw=data,
            )


class CustomHttpVideoProvider:
    """Reserved generic HTTP adapter (e.g., local ComfyUI bridge, Colab ngrok tunnel, or Fal/Replicate proxy)."""

    provider_id = "custom_http"
    display_name = "自定义 HTTP 视频接口 (ComfyUI / Colab 桥接)"
    requires_api_key = False
    supports_end_frame = True

    def info(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "display_name": self.display_name,
            "requires_api_key": False,
            "supports_end_frame": True,
            "description": "向自定义 HTTP 服务发送 POST JSON {prompt, start_image_b64, end_image_b64}，接收 mp4 或 job_id。",
        }

    async def submit(self, req: VideoGenRequest, api_key: str = "", base_url: str = "") -> VideoGenJob:
        if not base_url.strip():
            raise ValueError("请先在「API 设置」中配置自定义服务的 URL。")
        payload = {
            "prompt": req.prompt,
            "start_image_b64": base64.b64encode(req.start_image_bytes).decode("ascii"),
            "end_image_b64": base64.b64encode(req.end_image_bytes).decode("ascii") if req.end_image_bytes else None,
            "aspect_ratio": req.aspect_ratio,
            "duration_seconds": req.duration_seconds,
            "model": req.model,
        }
        headers = {"Content-Type": "application/json"}
        if api_key.strip():
            headers["Authorization"] = f"Bearer {api_key.strip()}"

        async with httpx.AsyncClient(timeout=180.0) as client:
            resp = await client.post(base_url.strip(), json=payload, headers=headers)
            if resp.status_code >= 400:
                raise RuntimeError(f"自定义接口错误 ({resp.status_code}): {resp.text[:400]}")
            ctype = resp.headers.get("content-type", "")
            if "video/" in ctype or "application/octet-stream" in ctype:
                return VideoGenJob(
                    provider_id=self.provider_id,
                    job_id="direct",
                    status="succeeded",
                    message="自定义接口已直接返回视频",
                    video_bytes=resp.content,
                )
            data = resp.json()
            if data.get("video_b64"):
                return VideoGenJob(
                    provider_id=self.provider_id,
                    job_id=data.get("job_id", "direct"),
                    status="succeeded",
                    message="自定义接口返回视频成功",
                    video_bytes=base64.b64decode(data["video_b64"]),
                    raw=data,
                )
            return VideoGenJob(
                provider_id=self.provider_id,
                job_id=str(data.get("job_id") or data.get("id") or ""),
                status=str(data.get("status") or "running"),
                message=str(data.get("message") or "已提交至自定义视频服务"),
                raw=data,
            )

    async def poll(self, job_id: str, api_key: str = "", base_url: str = "") -> VideoGenJob:
        if not base_url.strip():
            raise ValueError("缺少自定义服务 URL")
        url = f"{base_url.rstrip('/')}/{job_id}"
        headers = {}
        if api_key.strip():
            headers["Authorization"] = f"Bearer {api_key.strip()}"
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.get(url, headers=headers)
            resp.raise_for_status()
            ctype = resp.headers.get("content-type", "")
            if "video/" in ctype or "application/octet-stream" in ctype:
                return VideoGenJob(provider_id=self.provider_id, job_id=job_id, status="succeeded", video_bytes=resp.content)
            data = resp.json()
            vbytes = base64.b64decode(data["video_b64"]) if data.get("video_b64") else None
            return VideoGenJob(
                provider_id=self.provider_id,
                job_id=job_id,
                status="succeeded" if vbytes else str(data.get("status", "running")),
                message=str(data.get("message", "")),
                video_bytes=vbytes,
                raw=data,
            )


PROVIDER_REGISTRY: dict[str, VideoProvider] = {
    ManualFlowProvider.provider_id: ManualFlowProvider(),
    GeminiVeoProvider.provider_id: GeminiVeoProvider(),
    CustomHttpVideoProvider.provider_id: CustomHttpVideoProvider(),
}


def list_providers() -> list[dict[str, Any]]:
    return [p.info() for p in PROVIDER_REGISTRY.values()]


class GeminiImageProvider:
    """Reserved Gemini Image API adapter (reuses Gemini API Key for 1-click character generation)."""

    DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
    DEFAULT_MODEL = "gemini-2.5-flash-image"

    async def generate(
        self,
        prompt: str,
        api_key: str = "",
        base_url: str = "",
        model: str = "",
        ref_image_bytes: bytes | None = None,
        ref_images_bytes: list[bytes] | None = None,
    ) -> bytes:
        if not api_key.strip():
            raise ValueError("尚未配置 Gemini API Key。请在右上角「API / 引擎设置」中填写 Key，或使用 Google Flow Banana 3 网页端出图。")

        root = (base_url or self.DEFAULT_BASE_URL).rstrip("/")
        target_model = (model or self.DEFAULT_MODEL).strip()
        url = f"{root}/models/{target_model}:generateContent"

        parts: list[dict[str, Any]] = []
        refs: list[bytes] = []
        if ref_images_bytes:
            refs.extend(r for r in ref_images_bytes if r)
        elif ref_image_bytes:
            refs.append(ref_image_bytes)
        for rb in refs:
            parts.append(
                {
                    "inlineData": {
                        "mimeType": "image/png",
                        "data": base64.b64encode(rb).decode("ascii"),
                    }
                }
            )
        parts.append({"text": prompt})

        payload = {
            "contents": [{"parts": parts}],
            "generationConfig": {"responseModalities": ["IMAGE"]},
        }

        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                url,
                headers={"x-goog-api-key": api_key.strip(), "Content-Type": "application/json"},
                json=payload,
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"Gemini 图像生成失败 ({resp.status_code}): {resp.text[:500]}")
            data = resp.json()

        for cand in data.get("candidates", []):
            for part in cand.get("content", {}).get("parts", []):
                inline = part.get("inlineData") or part.get("inline_data")
                if inline and inline.get("data"):
                    return base64.b64decode(inline["data"])

        raise RuntimeError(f"Gemini 图像接口未返回图片数据: {str(data)[:400]}")
