"""Unified LLM / Vision provider client (ARCH-03).

Consolidates provider resolution, payload building, HTTP transport,
error extraction, and resilient JSON parsing shared by vision_service,
item_bundle_service, and label_scan_service.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
import io
import json
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple
import httpx
from PIL import Image, ImageOps
from app.core.config import settings
from app.core.exceptions import BadRequestError
from app.core.logging_config import logger

GEMINI_MODEL_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._\-]{0,127}$")
GENERIC_MODEL_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:/\-]{0,127}$")


def validate_model_name(model: str, provider: str) -> str:
    cleaned = model.strip()
    if (
        not cleaned
        or len(cleaned) > 128
        or ".." in cleaned
        or any(ch in cleaned for ch in ("?", "#", "%", "@", "\\"))
        or any(ch.isspace() for ch in cleaned)
    ):
        raise BadRequestError("Invalid vision model identifier.")
    pattern = GEMINI_MODEL_RE if provider == "gemini" else GENERIC_MODEL_RE
    if not pattern.match(cleaned):
        raise BadRequestError("Invalid vision model identifier.")
    return cleaned


def effective_gemini_key(override: Optional[str] = None) -> Optional[str]:
    return (override or os.environ.get("GEMINI_API_KEY") or settings.GEMINI_API_KEY or "").strip() or None


def effective_openai_key(override: Optional[str] = None) -> Optional[str]:
    return (override or os.environ.get("OPENAI_API_KEY") or settings.OPENAI_API_KEY or "").strip() or None


def effective_ollama_url() -> str:
    return (os.environ.get("OLLAMA_BASE_URL") or settings.OLLAMA_BASE_URL or "http://localhost:11434").rstrip("/")


def effective_ollama_model(override: Optional[str] = None) -> str:
    return (
        override or os.environ.get("OLLAMA_VISION_MODEL") or settings.OLLAMA_VISION_MODEL or "qwen3-vl:8b-instruct"
    ).strip()


def effective_ollama_num_ctx() -> int:
    raw = os.environ.get("OLLAMA_NUM_CTX")
    value = settings.OLLAMA_NUM_CTX
    if raw is not None and raw.strip():
        try:
            value = int(raw.strip())
        except ValueError:
            value = settings.OLLAMA_NUM_CTX
    return max(2048, min(131072, int(value)))


def effective_ollama_think() -> bool:
    raw = os.environ.get("OLLAMA_THINK")
    if raw is not None and raw.strip():
        norm = raw.strip().lower()
        if norm in ("1", "true", "yes", "on"):
            return True
        if norm in ("0", "false", "no", "off"):
            return False
    return bool(settings.OLLAMA_THINK)


def effective_ollama_image_max_dim(image_count: int) -> int:
    if image_count > 1:
        raw = os.environ.get("OLLAMA_MULTI_IMAGE_MAX_DIM")
        default_val = settings.OLLAMA_MULTI_IMAGE_MAX_DIM
    else:
        raw = os.environ.get("OLLAMA_SINGLE_IMAGE_MAX_DIM")
        default_val = settings.OLLAMA_SINGLE_IMAGE_MAX_DIM
    value = default_val
    if raw is not None and raw.strip():
        try:
            value = int(raw.strip())
        except ValueError:
            value = default_val
    return max(512, min(4096, int(value)))


def resolve_provider(provider: Optional[str] = None) -> Tuple[str, Optional[str], Optional[str]]:
    selected = (provider or os.environ.get("VISION_PROVIDER") or settings.VISION_PROVIDER or "").strip().lower()
    gemini_key = effective_gemini_key()
    openai_key = effective_openai_key()
    if not selected or selected == "auto":
        selected = "gemini" if gemini_key else ("openai" if openai_key else "local")
    return selected, gemini_key, openai_key


def extract_provider_text(resp_data: Any, provider: str) -> str:
    if not isinstance(resp_data, dict):
        raise ValueError("Malformed AI provider response.")
    if provider == "gemini":
        candidates = resp_data.get("candidates")
        if not isinstance(candidates, list) or not candidates or not isinstance(candidates[0], dict):
            raise ValueError("Malformed Gemini response: missing candidates.")
        content = candidates[0].get("content")
        parts = content.get("parts") if isinstance(content, dict) else None
        if not isinstance(parts, list) or not parts or not isinstance(parts[0], dict):
            raise ValueError("Malformed Gemini response: missing content parts.")
        text = parts[0].get("text")
        if not isinstance(text, str):
            raise ValueError("Malformed Gemini response: missing text.")
        return text
    if provider == "openai":
        choices = resp_data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise ValueError("Malformed OpenAI response: missing choices.")
        message = choices[0].get("message")
        text = message.get("content") if isinstance(message, dict) else None
        if not isinstance(text, str):
            raise ValueError("Malformed OpenAI response: missing content.")
        return text
    message = resp_data.get("message")
    if message is not None and not isinstance(message, dict):
        raise ValueError("Malformed Ollama response: message must be an object.")
    raw = (message.get("content") if isinstance(message, dict) else None) or resp_data.get("response") or ""
    if not isinstance(raw, str):
        raise ValueError("Malformed Ollama response.")
    return raw


def extract_error_detail(resp: httpx.Response) -> str:
    try:
        err = resp.json().get("error", "")
        if err:
            return str(err)
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    return (resp.text or "")[:200].strip()


def _try_parse_json_dict(candidate: str) -> Optional[Dict[str, Any]]:
    cleaned = candidate.strip()
    if not cleaned:
        return None
    for variant in (cleaned, re.sub(r",\s*([}\]])", r"\1", cleaned)):
        try:
            parsed = json.loads(variant)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue
    return None


def _recover_items_from_partial_json(text: str) -> List[Dict[str, Any]]:
    decoder = json.JSONDecoder()
    recovered: List[Dict[str, Any]] = []
    idx = 0
    while idx < len(text):
        brace_pos = text.find("{", idx)
        if brace_pos == -1:
            break
        try:
            obj, end_pos = decoder.raw_decode(text, brace_pos)
            if isinstance(obj, dict) and str(obj.get("name", "")).strip():
                recovered.append(obj)
                idx = end_pos
                continue
        except json.JSONDecodeError:
            close_pos = text.find("}", brace_pos)
            if close_pos != -1:
                snippet = re.sub(r",\s*}$", "}", text[brace_pos : close_pos + 1])
                try:
                    obj = json.loads(snippet)
                    if isinstance(obj, dict) and str(obj.get("name", "")).strip():
                        recovered.append(obj)
                        idx = close_pos + 1
                        continue
                except json.JSONDecodeError:
                    pass
        idx = brace_pos + 1
    return recovered


def extract_json_object(raw_text: str) -> Dict[str, Any]:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)

    parsed = _try_parse_json_dict(text)
    if parsed is not None:
        return parsed

    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if match:
        parsed = _try_parse_json_dict(match.group(0))
        if parsed is not None:
            return parsed

    recovered_items = _recover_items_from_partial_json(text)
    if recovered_items:
        logger.info("Recovered %d item(s) from malformed/truncated vision JSON.", len(recovered_items))
        return {"items": recovered_items, "_recovered_partial": True}

    logger.warning("Vision model returned unparseable JSON (snippet): %s", text[:500])
    raise ValueError("Vision model did not return a valid JSON object.")


def normalize_image_inputs(
    images_or_b64: Any,
    default_mime: str = "image/jpeg",
) -> List[Tuple[str, str]]:
    if not images_or_b64:
        return []
    if isinstance(images_or_b64, str):
        return [(images_or_b64, default_mime)] if images_or_b64 else []
    out: List[Tuple[str, str]] = []
    for item in images_or_b64:
        if isinstance(item, tuple) and len(item) == 2 and item[0]:
            out.append((str(item[0]), str(item[1] or default_mime)))
        elif isinstance(item, str) and item:
            out.append((item, default_mime))
    return out


def build_ollama_chat_payload(
    *,
    model: str,
    prompt: str,
    images: Optional[Sequence[str]] = None,
    num_predict: int = 4096,
    num_ctx: Optional[int] = None,
    temperature: float = 0.1,
) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "user", "content": prompt}
    if images:
        message["images"] = list(images)
    resolved_ctx = (
        max(2048, min(131072, int(num_ctx)))
        if num_ctx is not None
        else effective_ollama_num_ctx()
    )
    return {
        "model": model,
        "messages": [message],
        "format": "json",
        "stream": False,
        "think": effective_ollama_think(),
        "options": {
            "num_ctx": resolved_ctx,
            "num_predict": int(num_predict),
            "temperature": float(temperature),
        },
    }


def build_gemini_payload(
    prompt: str,
    images_or_b64: Any = None,
    mime_type: str = "image/jpeg",
) -> dict[str, Any]:
    parts: List[dict[str, Any]] = [{"text": prompt}]
    for b64, mt in normalize_image_inputs(images_or_b64, mime_type):
        parts.append({"inline_data": {"mime_type": mt, "data": b64}})
    return {
        "contents": [{"parts": parts}],
        "generationConfig": {"response_mime_type": "application/json"},
    }


def build_openai_payload(
    prompt: str,
    model: str,
    images_or_b64: Any = None,
    mime_type: str = "image/jpeg",
) -> dict[str, Any]:
    img_list = normalize_image_inputs(images_or_b64, mime_type)
    if img_list:
        content: Any = [{"type": "text", "text": prompt}]
        for b64, mt in img_list:
            content.append({"type": "image_url", "image_url": {"url": f"data:{mt};base64,{b64}"}})
    else:
        content = prompt
    return {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "response_format": {"type": "json_object"},
    }


def encode_images_for_bundle(
    image_paths: Sequence[Path],
    *,
    selected_provider: str,
) -> List[Tuple[str, str]]:
    Image.MAX_IMAGE_PIXELS = settings.MAX_IMAGE_PIXELS
    encoded: List[Tuple[str, str]] = []
    max_imgs = 4 if selected_provider == "local" else 6
    selected_paths = list(image_paths)[:max_imgs]
    max_dim = (
        min(1280, effective_ollama_image_max_dim(len(selected_paths)))
        if selected_provider == "local"
        else 1280
    )
    for p in selected_paths:
        if not p or not p.exists():
            continue
        try:
            with Image.open(p) as opened_im:
                if opened_im.width * opened_im.height > settings.MAX_IMAGE_PIXELS:
                    logger.warning("Skipping oversized image %s for AI request.", p.name)
                    continue
                im: Image.Image = ImageOps.exif_transpose(opened_im)
                if im.mode not in ("RGB", "L"):
                    im = im.convert("RGB")
                if im.width > max_dim or im.height > max_dim:
                    im.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, format="JPEG", quality=82, optimize=True)
                encoded.append((base64.b64encode(buf.getvalue()).decode("utf-8"), "image/jpeg"))
        except Exception as exc:
            logger.warning("Skipping unreadable image %s for AI request: %s", p.name, exc)
    return encoded


async def post_json(
    url: str,
    payload: dict[str, Any],
    *,
    headers: Optional[dict[str, str]] = None,
    timeout: float = 45.0,
) -> httpx.Response:
    async with httpx.AsyncClient(timeout=timeout) as client:
        return await client.post(url, json=payload, headers=headers)


@dataclass(frozen=True)
class ProviderJsonResult:
    parsed: Dict[str, Any]
    provider: str
    model: str
    raw_text: str


async def invoke_provider_json(
    *,
    prompt: str,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    images: Optional[Sequence[Tuple[str, str]]] = None,
    num_predict: int = 4096,
    temperature: float = 0.1,
    cloud_timeout: float = 60.0,
    ollama_timeout: float = 120.0,
    allow_ollama_retry_single: bool = False,
    allow_ollama_retry_text_only: bool = False,
    post_fn: Any = None,
) -> ProviderJsonResult:
    selected, gemini_key, openai_key = resolve_provider(provider)
    img_list = list(images or ())
    sender = post_fn or post_json

    if selected == "gemini":
        if not gemini_key:
            raise ValueError("GEMINI_API_KEY is not configured.")
        safe_model = validate_model_name(model or settings.GEMINI_VISION_MODEL, "gemini")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{safe_model}:generateContent"
        payload = build_gemini_payload(prompt, img_list)
        resp = await sender(url, payload, headers={"x-goog-api-key": gemini_key}, timeout=cloud_timeout)
        if resp.status_code != 200:
            raise RuntimeError(f"Gemini returned HTTP {resp.status_code}.")
        raw_text = extract_provider_text(resp.json(), "gemini")
        return ProviderJsonResult(parsed=extract_json_object(raw_text), provider="gemini", model=safe_model, raw_text=raw_text)

    if selected == "openai":
        if not openai_key:
            raise ValueError("OPENAI_API_KEY is not configured.")
        safe_model = validate_model_name(model or settings.OPENAI_VISION_MODEL, "openai")
        payload = build_openai_payload(prompt, safe_model, img_list)
        headers = {"Authorization": f"Bearer {openai_key}", "Content-Type": "application/json"}
        resp = await sender("https://api.openai.com/v1/chat/completions", payload, headers=headers, timeout=cloud_timeout)
        if resp.status_code != 200:
            raise RuntimeError(f"OpenAI returned HTTP {resp.status_code}.")
        raw_text = extract_provider_text(resp.json(), "openai")
        return ProviderJsonResult(parsed=extract_json_object(raw_text), provider="openai", model=safe_model, raw_text=raw_text)

    if not settings.ALLOW_LOCAL_OLLAMA:
        raise BadRequestError("Local Ollama AI is disabled on this server.")
    safe_model = validate_model_name(effective_ollama_model(model), "local")
    ollama_url = effective_ollama_url()
    b64_imgs = [b64 for b64, _ in img_list] if img_list else None
    payload = build_ollama_chat_payload(
        model=safe_model,
        prompt=prompt,
        images=b64_imgs,
        num_predict=num_predict,
        temperature=temperature,
    )
    resp = await sender(f"{ollama_url}/api/chat", payload, timeout=ollama_timeout)
    if resp.status_code == 400 and allow_ollama_retry_single and b64_imgs and len(b64_imgs) > 1:
        logger.warning(
            "Local model (%s) returned HTTP 400 with %d image(s); retrying with primary image only.",
            safe_model,
            len(b64_imgs),
        )
        resp = await sender(
            f"{ollama_url}/api/chat",
            build_ollama_chat_payload(
                model=safe_model,
                prompt=prompt,
                images=[b64_imgs[0]],
                num_predict=num_predict,
                temperature=temperature,
            ),
            timeout=ollama_timeout,
        )
    if resp.status_code == 400 and allow_ollama_retry_text_only and b64_imgs:
        logger.warning("Local model (%s) returned HTTP 400 with image(s); retrying text-only.", safe_model)
        resp = await sender(
            f"{ollama_url}/api/chat",
            build_ollama_chat_payload(
                model=safe_model,
                prompt=prompt,
                images=None,
                num_predict=num_predict,
                temperature=temperature,
            ),
            timeout=ollama_timeout,
        )
    if resp.status_code != 200:
        err_detail = extract_error_detail(resp)
        suffix = f": {err_detail}" if err_detail else ""
        raise RuntimeError(f"Local model ({safe_model}) returned HTTP {resp.status_code}{suffix}")
    raw_text = extract_provider_text(resp.json(), "local")
    return ProviderJsonResult(parsed=extract_json_object(raw_text), provider="local", model=safe_model, raw_text=raw_text)
