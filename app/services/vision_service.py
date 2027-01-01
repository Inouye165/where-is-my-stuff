import base64
from contextvars import ContextVar
import io
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
import anyio
import httpx
from PIL import Image, ImageOps, UnidentifiedImageError
from pypdf.errors import PdfReadError
from app.core.config import settings
from app.core.exceptions import BadRequestError
from app.core.logging_config import logger
from app.schemas.item import DetectedItem, VisionAnalysisResponse
from app.services.photo_service import photo_service

_GEMINI_MODEL_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._\-]{0,127}$")
_GENERIC_MODEL_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:/\-]{0,127}$")
_last_search_vision_error: ContextVar[Optional[str]] = ContextVar("last_search_vision_error", default=None)
_TRUNCATION_NOTICE = (
    " (Note: AI response was truncated; review detected items carefully as some items may have been omitted.)"
)


def _extract_provider_text(resp_data: Any, provider: str) -> str:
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


def _validate_model_name(model: str, provider: str) -> str:
    cleaned = model.strip()
    if (
        not cleaned
        or len(cleaned) > 128
        or ".." in cleaned
        or any(ch in cleaned for ch in ("?", "#", "%", "@", "\\"))
        or any(ch.isspace() for ch in cleaned)
    ):
        raise BadRequestError("Invalid vision model identifier.")
    pattern = _GEMINI_MODEL_RE if provider == "gemini" else _GENERIC_MODEL_RE
    if not pattern.match(cleaned):
        raise BadRequestError("Invalid vision model identifier.")
    return cleaned

_VISION_PROMPT = (
    "Analyze this photo of an open storage drawer, bin, tool tray, compartmented assortment container/kit (open or closed lid), or a printed inventory list / packing list / lid chart. "
    "Identify all visible parts, electronic components (such as transistors, resistors, capacitors, potentiometers, ICs, modules), fasteners, screwdrivers, or tools. "
    "CRITICAL: If this is an assortment box, parts kit, printed inventory list, packing list, or lid chart/table listing multiple values, part numbers, or compartments (e.g. '12 Values', '100Ω(101) 5PCS', 'M3*6 Screws 40 Pcs'), you MUST output ONE separate item object in \"items\" for EACH distinct listed item/value/compartment. "
    "If a single chart cell or line lists TWO OR MORE distinct items (for example 'M3*6 Screws 40 Pcs' and 'M3*6+6 mm 10 Pcs' in the same cell), output EACH as its own separate item object with its exact printed count in estimated_qty. NEVER collapse or summarize a multi-value kit or inventory list into fewer items. "
    "Only include printed part numbers, component values, or brand names if clearly readable in the photo; never guess or invent unreadable markings. "
    "Include the specific value or part code in \"name\" or \"part_number\" (e.g. name: 'Square Trimming Potentiometer 100Ω (101)', part_number: '3296-101' or '100Ω(101)', or 'M3*6+6 mm Brass Standoff', '2N2222', '10k ohm'). "
    "In brief_specs, briefly describe what the item is and any visible specs, package type, or markings. "
    "Set estimated_qty to the printed per-cell or per-line count (e.g. 40 for '40 Pcs', 5 for '5PCS') or 1 if no count is shown. "
    "If the items together form a cohesive assortment or kit, set suggested_group_name to a concise descriptive title (e.g. 'M3/M2.5/M2 Brass Spacer Standoff Kit', 'Assorted NPN/PNP Transistors', '3296 Square Trimming Potentiometer Assortment') and suggested_category to its category; otherwise leave suggested_group_name empty. "
    "For each item, ALWAYS include \"bbox\": [x_min, y_min, x_max, y_max] as integers 0-1000 (0=left/top, 1000=right/bottom) framing the physical part/compartment if visible, or that specific value cell/line on the lid chart or inventory list if closed (never omit bbox). "
    "Avoid unescaped double quotes inside string values (write 'in' or 'inch' instead of '\"'). "
    "Return ONLY valid JSON matching: "
    '{"suggested_group_name": "...", "suggested_category": "...", "items": [{"name": "...", "part_number": "...", "category": "...", "estimated_qty": 1, "brief_specs": "...", "bbox": [x_min, y_min, x_max, y_max]}]}'
)


_MULTI_ANGLE_VISION_PROMPT = (
    "You are inspecting MULTIPLE photos taken from different angles or close-ups of the contents inside ONE single storage drawer/bin. "
    "Combine visual details across ALL provided photos (wide overview + side/nameplate/label close-ups) to identify every distinct part, motor, electronic component, fastener, or tool inside this drawer. "
    "CRITICAL MULTI-ANGLE RULES:\n"
    "1. If multiple photos show DIFFERENT SIDES or close-ups of the SAME physical item (for example, photo 1 shows a motor and photo 2 shows its side nameplate/label), merge them into ONE single item entry — DO NOT duplicate the same physical object across angles.\n"
    "2. Identify the specific device/part/motor type whenever any angle shows readable markings, labels, or a nameplate (put exact model/part code in \"part_number\" and clear descriptive title in \"name\").\n"
    "3. Put ALL readable special information from any angle — voltage, current, RPM, gear ratio, specs, pinout, dimensions, package type, or markings — into \"brief_specs\" so it is saved in the item notes.\n"
    "4. Only include part numbers, ratings, or markings that are clearly readable in at least one photo; NEVER guess or invent unreadable digits.\n"
    "5. If the drawer actually contains multiple distinct items or an assortment, output one separate object in \"items\" per distinct item with its count in \"estimated_qty\".\n"
    "6. For each item, include \"bbox\": [x_min, y_min, x_max, y_max] as integers 0-1000 referencing the first photo where it appears.\n"
    "Avoid unescaped double quotes inside string values (write 'in' or 'inch' instead of '\"'). "
    "Return ONLY valid JSON matching: "
    '{"suggested_group_name": "...", "suggested_category": "...", "items": [{"name": "...", "part_number": "...", "category": "...", "estimated_qty": 1, "brief_specs": "...", "bbox": [x_min, y_min, x_max, y_max]}]}'
)


_PDF_EXTRACTION_PROMPT = (
    "You are extracting physical inventory item(s) from a PDF document (such as a product datasheet, manual, "
    "order invoice, packing slip, bill of materials, or specification sheet). "
    "RULES:\n"
    "1. If the PDF is a datasheet, manual, or product page for ONE specific product/component/sensor/tool, output 1 item "
    "object in \"items\" with a clear, descriptive \"name\", exact \"part_number\" (model/SKU/MPN if present), "
    "appropriate \"category\", \"estimated_qty\" (default 1 unless a pack count is stated), and rich \"brief_specs\" "
    "summarizing key technical specifications (e.g., supply voltage, range, dimensions, pinout, interface, ratings).\n"
    "2. If the PDF is an invoice, packing list, order confirmation, BOM, or assortment table listing MULTIPLE distinct items, "
    "output ONE separate item object in \"items\" for EACH distinct line item with its exact ordered/listed quantity in \"estimated_qty\".\n"
    "3. Only include part numbers, specs, brands, and quantities explicitly present in the document text. NEVER fabricate or guess missing values.\n"
    "4. If the items form a cohesive kit or assortment, set \"suggested_group_name\" and \"suggested_category\"; otherwise leave \"suggested_group_name\" empty.\n"
    "Avoid unescaped double quotes inside string values (write 'in' or 'inch' instead of '\"').\n"
    "Return ONLY valid JSON matching: "
    '{"suggested_group_name": "...", "suggested_category": "...", "items": [{"name": "...", "part_number": "...", "category": "...", "estimated_qty": 1, "brief_specs": "..."}]}'
)


_MIME_BY_SUFFIX = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
}


def _build_vision_prompt(
    expected_count: Optional[int] = None,
    image_count: int = 1,
    context_hint: Optional[str] = None,
) -> str:
    base = _MULTI_ANGLE_VISION_PROMPT if image_count > 1 else _VISION_PROMPT
    parts = [base]
    clean_hint = re.sub(r"\s+", " ", (context_hint or "")).strip()[:240]
    if clean_hint:
        parts.append(
            f"CONTEXT: The drawer label is {clean_hint!r}. Use this only as helpful context; report ONLY items visibly present in the photos."
        )
    if expected_count and expected_count > 0:
        parts.append(
            f"HINT: The user indicates there are approximately {expected_count} distinct item types/values/compartments here. "
            f"Inspect every row, column, and compartment carefully so all {expected_count} distinct items are listed."
        )
    return " ".join(parts)


def _try_parse_json_dict(candidate: str) -> Optional[Dict[str, Any]]:
    for attempt in (candidate, re.sub(r",\s*([}\]])", r"\1", candidate)):
        try:
            parsed = json.loads(attempt)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue
    return None


def _recover_items_from_partial_json(text: str) -> List[Dict[str, Any]]:
    """Recover complete item objects from truncated or partially malformed JSON."""
    decoder = json.JSONDecoder()
    recovered: List[Dict[str, Any]] = []
    idx = 0
    while idx < len(text):
        brace_pos = text.find("{", idx)
        if brace_pos == -1:
            break
        # Skip the outer {"items": ...} wrapper by advancing past it if raw_decode fails
        try:
            obj, end_pos = decoder.raw_decode(text, brace_pos)
            if isinstance(obj, dict) and str(obj.get("name", "")).strip():
                recovered.append(obj)
                idx = end_pos
                continue
        except json.JSONDecodeError:
            # Try cleaning trailing comma on just the local object slice up to the next '}'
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


def _extract_json_object(raw_text: str) -> Dict[str, Any]:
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


def _parse_group_metadata(parsed: Dict[str, Any]) -> tuple[Optional[str], Optional[str]]:
    raw_group = parsed.get("suggested_group_name") or parsed.get("container_summary") or ""
    raw_cat = parsed.get("suggested_category") or ""
    group_name = str(raw_group).strip()[:160] or None
    group_cat = str(raw_cat).strip()[:80] or None
    return group_name, group_cat


MAX_DETECTED_ITEMS = 200
MAX_CROPS_PER_ANALYSIS = 100
MAX_ESTIMATED_QTY = 1_000_000


def _parse_detected_items(parsed: Dict[str, Any]) -> List[DetectedItem]:
    raw_items = parsed.get("items")
    if raw_items is None:
        return []
    if not isinstance(raw_items, list):
        raise ValueError("Vision model 'items' field must be a list.")
    detected: List[DetectedItem] = []
    for entry in raw_items:
        if len(detected) >= MAX_DETECTED_ITEMS:
            logger.warning(
                "Truncating vision detected items list at %d (received %d).",
                MAX_DETECTED_ITEMS,
                len(raw_items),
            )
            break
        if not isinstance(entry, dict) or not str(entry.get("name", "")).strip():
            continue
        qty_raw = entry.get("estimated_qty", 1)
        try:
            qty = max(1, min(MAX_ESTIMATED_QTY, int(qty_raw))) if qty_raw is not None else 1
        except (TypeError, ValueError):
            qty = 1
        raw_bbox = (
            entry.get("bbox")
            or entry.get("bbox_2d")
            or entry.get("box_2d")
            or entry.get("bounding_box")
        )
        bbox: Optional[List[float]] = None
        if isinstance(raw_bbox, (list, tuple)) and len(raw_bbox) == 4:
            try:
                bbox = [float(c) for c in raw_bbox]
            except (TypeError, ValueError):
                bbox = None
        raw_part_no = entry.get("part_number") or entry.get("serial_or_part_number")
        part_number = str(raw_part_no).strip()[:120] if raw_part_no and str(raw_part_no).strip() else None
        detected.append(
            DetectedItem(
                name=str(entry["name"]).strip()[:160],
                part_number=part_number,
                category=str(entry["category"]).strip()[:80] if entry.get("category") else None,
                estimated_qty=qty,
                brief_specs=str(entry["brief_specs"]).strip()[:200] if entry.get("brief_specs") else None,
                bbox=bbox,
            )
        )
    return detected


class VisionService:
    """Identifies items in drawer/bin photos using a local (Ollama) or paid (Gemini/OpenAI) model."""

    @staticmethod
    def _extract_error_detail(resp: httpx.Response) -> str:
        try:
            err = resp.json().get("error", "")
            return str(err) if err else ""
        except (ValueError, KeyError, TypeError, AttributeError):
            return ""

    @staticmethod
    async def _post_vision_json(
        url: str,
        payload: dict[str, Any],
        *,
        headers: Optional[dict[str, str]] = None,
        timeout: float = 45.0,
    ) -> httpx.Response:
        async with httpx.AsyncClient(timeout=timeout) as client:
            return await client.post(url, json=payload, headers=headers)

    @staticmethod
    def _effective_gemini_key(override: Optional[str] = None) -> Optional[str]:
        return (override or os.environ.get("GEMINI_API_KEY") or settings.GEMINI_API_KEY or "").strip() or None

    @staticmethod
    def _effective_openai_key(override: Optional[str] = None) -> Optional[str]:
        return (override or os.environ.get("OPENAI_API_KEY") or settings.OPENAI_API_KEY or "").strip() or None

    @staticmethod
    def _effective_ollama_url() -> str:
        return (os.environ.get("OLLAMA_BASE_URL") or settings.OLLAMA_BASE_URL or "http://localhost:11434").rstrip("/")

    @staticmethod
    def _effective_ollama_model(override: Optional[str] = None) -> str:
        return (override or os.environ.get("OLLAMA_VISION_MODEL") or settings.OLLAMA_VISION_MODEL or "qwen3-vl:8b-instruct").strip()

    @staticmethod
    def _effective_ollama_num_ctx() -> int:
        raw = os.environ.get("OLLAMA_NUM_CTX")
        value = settings.OLLAMA_NUM_CTX
        if raw is not None and raw.strip():
            try:
                value = int(raw.strip())
            except ValueError:
                value = settings.OLLAMA_NUM_CTX
        return max(2048, min(131072, int(value)))

    @staticmethod
    def _effective_ollama_think() -> bool:
        raw = os.environ.get("OLLAMA_THINK")
        if raw is not None and raw.strip():
            norm = raw.strip().lower()
            if norm in ("1", "true", "yes", "on"):
                return True
            if norm in ("0", "false", "no", "off"):
                return False
        return bool(settings.OLLAMA_THINK)

    @staticmethod
    def _effective_ollama_image_max_dim(image_count: int) -> int:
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

    @classmethod
    def _build_ollama_chat_payload(
        cls,
        *,
        model: str,
        prompt: str,
        images: Optional[List[str]] = None,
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
            else cls._effective_ollama_num_ctx()
        )
        return {
            "model": model,
            "messages": [message],
            "format": "json",
            "stream": False,
            "think": cls._effective_ollama_think(),
            "options": {
                "num_ctx": resolved_ctx,
                "num_predict": int(num_predict),
                "temperature": float(temperature),
            },
        }

    @staticmethod
    def _resize_pil_for_ollama(img: Image.Image, max_dim: int, jpeg_quality: int = 85) -> str:
        transposed = ImageOps.exif_transpose(img)
        if transposed.mode not in ("RGB", "L"):
            transposed = transposed.convert("RGB")
        resized = transposed.copy()
        resized.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        resized.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
        return base64.b64encode(buf.getvalue()).decode("utf-8")

    @classmethod
    def _encode_image_path(
        cls,
        path: Path,
        *,
        max_dim: Optional[int] = None,
        jpeg_quality: int = 85,
    ) -> tuple[str, str]:
        Image.MAX_IMAGE_PIXELS = settings.MAX_IMAGE_PIXELS
        mime = _MIME_BY_SUFFIX.get(path.suffix.lower(), "image/jpeg")
        if max_dim and max_dim > 0:
            try:
                with Image.open(path) as opened:
                    if opened.width * opened.height > settings.MAX_IMAGE_PIXELS:
                        raise BadRequestError("Image dimensions exceed maximum allowed pixel count.")
                    if opened.width > max_dim or opened.height > max_dim:
                        return cls._resize_pil_for_ollama(opened, max_dim, jpeg_quality=jpeg_quality), "image/jpeg"
            except Image.DecompressionBombError as exc:
                raise BadRequestError("Image dimensions exceed maximum allowed pixel count.") from exc
            except BadRequestError:
                raise
            except (UnidentifiedImageError, OSError) as exc:
                logger.warning("Could not inspect %s before vision encoding (%s); sending raw bytes.", path.name, exc)
        return base64.b64encode(path.read_bytes()).decode("utf-8"), mime

    @classmethod
    def _encode_bytes_for_ollama(
        cls,
        raw_bytes: bytes,
        mime_type: str = "image/jpeg",
        max_dim: int = 1024,
        jpeg_quality: int = 85,
    ) -> str:
        Image.MAX_IMAGE_PIXELS = settings.MAX_IMAGE_PIXELS
        if max_dim and max_dim > 0:
            try:
                with Image.open(io.BytesIO(raw_bytes)) as opened:
                    if opened.width * opened.height > settings.MAX_IMAGE_PIXELS:
                        raise BadRequestError("Image dimensions exceed maximum allowed pixel count.")
                    if opened.width > max_dim or opened.height > max_dim:
                        return cls._resize_pil_for_ollama(opened, max_dim, jpeg_quality=jpeg_quality)
            except Image.DecompressionBombError as exc:
                raise BadRequestError("Image dimensions exceed maximum allowed pixel count.") from exc
            except BadRequestError:
                raise
            except (UnidentifiedImageError, OSError) as exc:
                logger.warning("Could not inspect uploaded image bytes (%s); sending raw bytes.", exc)
        return base64.b64encode(raw_bytes).decode("utf-8")

    async def get_provider_status(self) -> Dict[str, Any]:
        ollama_url = self._effective_ollama_url()
        ollama_model = self._effective_ollama_model()
        ollama_available = False
        installed_models: List[str] = []

        if settings.ALLOW_LOCAL_OLLAMA:
            try:
                async with httpx.AsyncClient(timeout=2.0) as client:
                    resp = await client.get(f"{ollama_url}/api/tags")
                    if resp.status_code == 200:
                        ollama_available = True
                        data = resp.json()
                        installed_models = [
                            m.get("name", "") for m in data.get("models", []) if isinstance(m, dict) and m.get("name")
                        ]
            except Exception:
                ollama_available = False

        gemini_available = bool(self._effective_gemini_key())
        openai_available = bool(self._effective_openai_key())

        default_provider = (os.environ.get("VISION_PROVIDER") or settings.VISION_PROVIDER or "local").lower()
        if default_provider == "auto":
            if ollama_available:
                default_provider = "local"
            elif gemini_available:
                default_provider = "gemini"
            elif openai_available:
                default_provider = "openai"
            else:
                default_provider = "local"

        return {
            "default_provider": default_provider,
            "providers": {
                "local": {
                    "label": "Local Model (Ollama)",
                    "available": ollama_available,
                    "base_url": ollama_url,
                    "model": ollama_model,
                    "installed_models": installed_models,
                },
                "gemini": {
                    "label": "Paid: Google Gemini",
                    "available": gemini_available,
                    "model": settings.GEMINI_VISION_MODEL,
                },
                "openai": {
                    "label": "Paid: OpenAI Vision",
                    "available": openai_available,
                    "model": settings.OPENAI_VISION_MODEL,
                },
            },
        }

    @staticmethod
    def _normalize_image_inputs(
        images_or_b64: Any, mime_type: str = "image/jpeg"
    ) -> List[tuple[str, str]]:
        if isinstance(images_or_b64, str):
            return [(images_or_b64, mime_type or "image/jpeg")]
        return [
            (str(b64), str(mt or "image/jpeg"))
            for b64, mt in (images_or_b64 or [])
            if b64
        ]

    async def _analyze_with_ollama(
        self,
        images_or_b64: Any,
        model: str,
        expected_count: Optional[int] = None,
        context_hint: Optional[str] = None,
    ) -> VisionAnalysisResponse:
        if not settings.ALLOW_LOCAL_OLLAMA:
            return VisionAnalysisResponse(
                status="fallback",
                items=[],
                has_vision_api=False,
                provider_used="local",
                model_used=model,
                message="Local Ollama vision is disabled on this server.",
            )
        ollama_url = self._effective_ollama_url()
        img_list = self._normalize_image_inputs(images_or_b64)
        payload = self._build_ollama_chat_payload(
            model=model,
            prompt=_build_vision_prompt(
                expected_count, image_count=len(img_list), context_hint=context_hint
            ),
            images=[b64 for b64, _ in img_list],
            num_predict=4096,
            temperature=0.1,
        )
        resp = await self._post_vision_json(f"{ollama_url}/api/chat", payload, timeout=120.0)
        if resp.status_code != 200:
            err_detail = self._extract_error_detail(resp)
            detail_suffix = f" ({err_detail})" if err_detail else ""
            return VisionAnalysisResponse(
                status="fallback",
                items=[],
                has_vision_api=False,
                provider_used="local",
                model_used=model,
                message=f"Local model ({model}) returned HTTP {resp.status_code}{detail_suffix}.",
            )
        resp_data = resp.json()
        raw_content = _extract_provider_text(resp_data, "local")
        parsed = _extract_json_object(raw_content)
        detected = _parse_detected_items(parsed)
        group_name, group_cat = _parse_group_metadata(parsed)
        msg = f"Local model ({model}) detected {len(detected)} item(s)."
        if parsed.get("_recovered_partial"):
            msg += _TRUNCATION_NOTICE
        return VisionAnalysisResponse(
            status="success",
            items=detected,
            suggested_group_name=group_name,
            suggested_category=group_cat,
            has_vision_api=True,
            provider_used="local",
            model_used=model,
            message=msg,
        )

    @classmethod
    def _build_gemini_payload(
        cls, prompt: str, images_or_b64: Any, mime_type: str = "image/jpeg"
    ) -> dict[str, Any]:
        parts: List[dict[str, Any]] = [{"text": prompt}]
        for b64, mt in cls._normalize_image_inputs(images_or_b64, mime_type):
            parts.append({"inline_data": {"mime_type": mt, "data": b64}})
        return {
            "contents": [{"parts": parts}],
            "generationConfig": {"response_mime_type": "application/json"},
        }

    @classmethod
    def _build_openai_payload(
        cls, prompt: str, model: str, images_or_b64: Any, mime_type: str = "image/jpeg"
    ) -> dict[str, Any]:
        content: List[dict[str, Any]] = [{"type": "text", "text": prompt}]
        for b64, mt in cls._normalize_image_inputs(images_or_b64, mime_type):
            content.append({"type": "image_url", "image_url": {"url": f"data:{mt};base64,{b64}"}})
        return {
            "model": model,
            "messages": [{"role": "user", "content": content}],
            "response_format": {"type": "json_object"},
        }

    async def _analyze_with_gemini(
        self,
        images_or_b64: Any,
        model: str,
        api_key: str,
        expected_count: Optional[int] = None,
        mime_type: str = "image/jpeg",
        context_hint: Optional[str] = None,
    ) -> VisionAnalysisResponse:
        safe_model = _validate_model_name(model, "gemini")
        img_list = self._normalize_image_inputs(images_or_b64, mime_type)
        prompt = _build_vision_prompt(expected_count, image_count=len(img_list), context_hint=context_hint)
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{safe_model}:generateContent"
        payload = self._build_gemini_payload(prompt, img_list)
        resp = await self._post_vision_json(
            url,
            payload,
            headers={"x-goog-api-key": api_key},
            timeout=45.0,
        )
        if resp.status_code != 200:
            return VisionAnalysisResponse(
                status="fallback",
                items=[],
                has_vision_api=True,
                provider_used="gemini",
                model_used=safe_model,
                message=f"Gemini vision returned HTTP {resp.status_code}. Verify your GEMINI_API_KEY.",
            )
        resp_data = resp.json()
        text_content = _extract_provider_text(resp_data, "gemini")
        parsed = _extract_json_object(text_content)
        detected = _parse_detected_items(parsed)
        group_name, group_cat = _parse_group_metadata(parsed)
        msg = f"Gemini ({safe_model}) detected {len(detected)} item(s)."
        if parsed.get("_recovered_partial"):
            msg += _TRUNCATION_NOTICE
        return VisionAnalysisResponse(
            status="success",
            items=detected,
            suggested_group_name=group_name,
            suggested_category=group_cat,
            has_vision_api=True,
            provider_used="gemini",
            model_used=safe_model,
            message=msg,
        )

    async def _analyze_with_openai(
        self,
        images_or_b64: Any,
        model: str,
        api_key: str,
        expected_count: Optional[int] = None,
        mime_type: str = "image/jpeg",
        context_hint: Optional[str] = None,
    ) -> VisionAnalysisResponse:
        safe_model = _validate_model_name(model, "openai")
        img_list = self._normalize_image_inputs(images_or_b64, mime_type)
        prompt = _build_vision_prompt(expected_count, image_count=len(img_list), context_hint=context_hint)
        payload = self._build_openai_payload(prompt, safe_model, img_list)
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        resp = await self._post_vision_json(
            "https://api.openai.com/v1/chat/completions",
            payload,
            headers=headers,
            timeout=45.0,
        )
        if resp.status_code != 200:
            return VisionAnalysisResponse(
                status="fallback",
                items=[],
                has_vision_api=True,
                provider_used="openai",
                model_used=safe_model,
                message=f"OpenAI vision returned HTTP {resp.status_code}. Verify your OPENAI_API_KEY.",
            )
        resp_data = resp.json()
        text_content = _extract_provider_text(resp_data, "openai")
        parsed = _extract_json_object(text_content)
        detected = _parse_detected_items(parsed)
        group_name, group_cat = _parse_group_metadata(parsed)
        msg = f"OpenAI ({safe_model}) detected {len(detected)} item(s)."
        if parsed.get("_recovered_partial"):
            msg += _TRUNCATION_NOTICE
        return VisionAnalysisResponse(
            status="success",
            items=detected,
            suggested_group_name=group_name,
            suggested_category=group_cat,
            has_vision_api=True,
            provider_used="openai",
            model_used=safe_model,
            message=msg,
        )

    async def analyze_image(
        self,
        image_path: Optional[Path],
        provider: Optional[str] = None,
        model: Optional[str] = None,
        expected_count: Optional[int] = None,
        context_hint: Optional[str] = None,
    ) -> VisionAnalysisResponse:
        return await self.analyze_images(
            [image_path] if image_path else [],
            provider=provider,
            model=model,
            expected_count=expected_count,
            context_hint=context_hint,
        )

    async def analyze_images(
        self,
        image_paths: List[Path],
        provider: Optional[str] = None,
        model: Optional[str] = None,
        expected_count: Optional[int] = None,
        context_hint: Optional[str] = None,
    ) -> VisionAnalysisResponse:
        valid_paths = [p for p in (image_paths or []) if p is not None]
        selected = (provider or os.environ.get("VISION_PROVIDER") or settings.VISION_PROVIDER or "").strip().lower()
        gemini_key = self._effective_gemini_key()
        openai_key = self._effective_openai_key()

        if not selected or selected == "auto":
            selected = "gemini" if gemini_key else ("openai" if openai_key else "local")

        def _read_encoded_images() -> List[tuple[Path, str, str]]:
            existing = [p for p in valid_paths if p.exists()]
            if not existing:
                return []
            local_max_dim = self._effective_ollama_image_max_dim(len(existing)) if selected == "local" else None
            encoded: List[tuple[Path, str, str]] = []
            for p in existing:
                b64, mime = self._encode_image_path(p, max_dim=local_max_dim)
                encoded.append((p, b64, mime))
            return encoded

        encoded_items = await anyio.to_thread.run_sync(_read_encoded_images)
        if not encoded_items:
            return VisionAnalysisResponse(
                status="fallback",
                items=[],
                has_vision_api=bool(gemini_key or openai_key),
                message="Photo uploaded. Enter items line-by-line below to batch-add them to this drawer.",
            )

        primary_path = encoded_items[0][0]
        encoded_pairs = [(b64, mime) for _, b64, mime in encoded_items]

        target_model: Optional[str] = None
        if selected == "gemini":
            target_model = _validate_model_name(model or settings.GEMINI_VISION_MODEL, "gemini")
        elif selected == "openai":
            target_model = _validate_model_name(model or settings.OPENAI_VISION_MODEL, "openai")
        else:
            target_model = _validate_model_name(self._effective_ollama_model(model), "local")

        try:
            if selected == "gemini":
                if not gemini_key:
                    return VisionAnalysisResponse(
                        status="fallback",
                        items=[],
                        has_vision_api=False,
                        provider_used="gemini",
                        message="GEMINI_API_KEY is not configured. Add it to .env or switch to Local Model (Ollama).",
                    )
                result = await self._analyze_with_gemini(
                    encoded_pairs,
                    target_model,
                    gemini_key,
                    expected_count=expected_count,
                    context_hint=context_hint,
                )
            elif selected == "openai":
                if not openai_key:
                    return VisionAnalysisResponse(
                        status="fallback",
                        items=[],
                        has_vision_api=False,
                        provider_used="openai",
                        message="OPENAI_API_KEY is not configured. Add it to .env or switch to Local Model (Ollama).",
                    )
                result = await self._analyze_with_openai(
                    encoded_pairs,
                    target_model,
                    openai_key,
                    expected_count=expected_count,
                    context_hint=context_hint,
                )
            else:
                # Default: local (Ollama)
                result = await self._analyze_with_ollama(
                    encoded_pairs,
                    target_model,
                    expected_count=expected_count,
                    context_hint=context_hint,
                )

            if result.status == "success" and result.items and primary_path.exists():
                def _crop_all() -> int:
                    all_coords = [c for it in result.items if it.bbox for c in it.bbox]
                    batch_mode = "auto"
                    if all_coords:
                        max_all = max(all_coords)
                        if max_all <= 1.0:
                            batch_mode = "norm_1"
                        elif max_all > 1000.0:
                            batch_mode = "pixels"
                        else:
                            batch_mode = "norm_1000"
                    crop_targets = result.items[:MAX_CROPS_PER_ANALYSIS]
                    crops = photo_service.crop_many_and_save(
                        primary_path,
                        [it.bbox for it in crop_targets],
                        coord_mode=batch_mode,
                    )
                    cropped_count = 0
                    for item, crop_path in zip(crop_targets, crops, strict=True):
                        item.crop_photo_path = crop_path
                        if crop_path:
                            cropped_count += 1
                    return cropped_count

                cropped_count = await anyio.to_thread.run_sync(_crop_all)
                logger.info(
                    "Vision (%s) analyzed %d image(s), detected %d item(s), cropped %d bounding box(es).",
                    selected,
                    len(encoded_pairs),
                    len(result.items),
                    cropped_count,
                )
            return result
        except BadRequestError:
            raise
        except (httpx.RequestError, httpx.TimeoutException, ConnectionError, OSError) as exc:
            logger.warning("Vision analysis (%s) connection failed: %s", selected, exc)
            return VisionAnalysisResponse(
                status="fallback",
                items=[],
                has_vision_api=selected in ("gemini", "openai"),
                provider_used=selected,
                message=(
                    f"Could not reach {selected} vision model ({exc.__class__.__name__}). "
                    "You can still enter items manually below."
                ),
            )
        except (json.JSONDecodeError, ValueError, KeyError) as exc:
            logger.warning("Vision analysis (%s) response parse failed: %s", selected, exc)
            return VisionAnalysisResponse(
                status="fallback",
                items=[],
                has_vision_api=selected in ("gemini", "openai"),
                provider_used=selected,
                message=(
                    f"{selected.capitalize()} vision model returned an unreadable response ({exc.__class__.__name__}). "
                    "You can still enter items manually below."
                ),
            )
        except Exception as exc:
            logger.warning("Vision analysis (%s) failed: %s", selected, exc, exc_info=True)
            return VisionAnalysisResponse(
                status="fallback",
                items=[],
                has_vision_api=selected in ("gemini", "openai"),
                provider_used=selected,
                message=(
                    f"{selected.capitalize()} vision model failed ({exc.__class__.__name__}). "
                    "You can still enter items manually below."
                ),
            )

    @staticmethod
    def reset_last_search_vision_error() -> None:
        _last_search_vision_error.set(None)

    @staticmethod
    def get_last_search_vision_error() -> Optional[str]:
        return _last_search_vision_error.get()

    async def extract_search_query(
        self,
        raw_bytes: bytes,
        mime_type: str = "image/jpeg",
    ) -> tuple[str, bool]:
        _last_search_vision_error.set(None)
        last_error: Optional[str] = None
        prompt = (
            "Identify the main tool, part, device, or household item in this photo. "
            'Return JSON: {"query": "short 1-3 word search phrase"}'
        )
        b64_data = await anyio.to_thread.run_sync(lambda: base64.b64encode(raw_bytes).decode("utf-8"))
        gemini_key = self._effective_gemini_key()
        openai_key = self._effective_openai_key()
        has_vision_api = bool(gemini_key or openai_key)

        if gemini_key:
            try:
                model = _validate_model_name(settings.GEMINI_VISION_MODEL, "gemini")
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
                payload = self._build_gemini_payload(prompt, b64_data, mime_type or "image/jpeg")
                resp = await self._post_vision_json(
                    url,
                    payload,
                    headers={"x-goog-api-key": gemini_key},
                    timeout=15.0,
                )
                if resp.status_code == 200:
                    text_content = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
                    query = str(_extract_json_object(text_content).get("query", "")).strip()
                    if query:
                        _last_search_vision_error.set(None)
                        return query, has_vision_api
                else:
                    logger.warning("Vision search query (gemini) returned HTTP %s", resp.status_code)
                    last_error = f"AI photo search (Gemini) returned HTTP {resp.status_code}."
            except httpx.TimeoutException as exc:
                logger.warning("Vision search query extraction (gemini) timed out: %s", exc)
                last_error = "AI photo search timed out while analyzing the photo. Falling back to filename keywords."
            except Exception as exc:
                logger.warning("Vision search query extraction (gemini) failed: %s", exc)
                last_error = "AI photo search could not reach Gemini. Check your API key and connection."

        if openai_key:
            try:
                model = _validate_model_name(settings.OPENAI_VISION_MODEL, "openai")
                payload = self._build_openai_payload(prompt, model, b64_data, mime_type or "image/jpeg")
                headers = {"Authorization": f"Bearer {openai_key}", "Content-Type": "application/json"}
                resp = await self._post_vision_json(
                    "https://api.openai.com/v1/chat/completions",
                    payload,
                    headers=headers,
                    timeout=15.0,
                )
                if resp.status_code == 200:
                    text_content = resp.json()["choices"][0]["message"]["content"]
                    query = str(_extract_json_object(text_content).get("query", "")).strip()
                    if query:
                        _last_search_vision_error.set(None)
                        return query, has_vision_api
                else:
                    logger.warning("Vision search query (openai) returned HTTP %s", resp.status_code)
                    last_error = f"AI photo search (OpenAI) returned HTTP {resp.status_code}."
            except httpx.TimeoutException as exc:
                logger.warning("Vision search query extraction (openai) timed out: %s", exc)
                last_error = "AI photo search timed out while analyzing the photo. Falling back to filename keywords."
            except Exception as exc:
                logger.warning("Vision search query extraction (openai) failed: %s", exc)
                last_error = "AI photo search could not reach OpenAI. Check your API key and connection."

        selected_provider = (os.environ.get("VISION_PROVIDER") or settings.VISION_PROVIDER or "local").strip().lower()
        if settings.ALLOW_LOCAL_OLLAMA and selected_provider in ("", "local", "auto"):
            try:
                safe_model = _validate_model_name(self._effective_ollama_model(), "local")
                ollama_url = self._effective_ollama_url()
                local_b64 = await anyio.to_thread.run_sync(
                    self._encode_bytes_for_ollama,
                    raw_bytes,
                    mime_type or "image/jpeg",
                    self._effective_ollama_image_max_dim(2),
                )
                payload = self._build_ollama_chat_payload(
                    model=safe_model,
                    prompt=prompt,
                    images=[local_b64],
                    num_predict=128,
                    num_ctx=min(8192, self._effective_ollama_num_ctx()),
                    temperature=0.1,
                )
                resp = await self._post_vision_json(f"{ollama_url}/api/chat", payload, timeout=15.0)
                if resp.status_code == 200:
                    resp_data = resp.json()
                    raw_content = (resp_data.get("message") or {}).get("content") or resp_data.get("response") or ""
                    query = str(_extract_json_object(raw_content).get("query", "")).strip()
                    if query:
                        _last_search_vision_error.set(None)
                        return query, True
                else:
                    logger.warning("Vision search query (local) returned HTTP %s", resp.status_code)
                    last_error = f"Local AI photo search returned HTTP {resp.status_code}."
            except BadRequestError:
                raise
            except httpx.TimeoutException as exc:
                logger.warning("Vision search query extraction (local) timed out: %s", exc)
                last_error = "Local AI photo search timed out. Falling back to filename keywords."
            except Exception as exc:
                logger.warning("Vision search query extraction (local) failed: %s", exc)
                last_error = "AI photo search could not reach the local AI service (Ollama)."

        if last_error:
            _last_search_vision_error.set(last_error)
        return "", has_vision_api

    @staticmethod
    def _build_pdf_prompt(
        extracted_text: str,
        *,
        filename: Optional[str] = None,
        expected_count: Optional[int] = None,
        context_hint: Optional[str] = None,
    ) -> str:
        parts = [_PDF_EXTRACTION_PROMPT]
        clean_name = re.sub(r"\s+", " ", (filename or "")).strip()[:160]
        if clean_name:
            parts.append(f"SOURCE FILENAME: {clean_name}")
        clean_hint = re.sub(r"\s+", " ", (context_hint or "")).strip()[:240]
        if clean_hint:
            parts.append(
                f"LOCATION CONTEXT: Stored in {clean_hint!r}. Use only as context; report ONLY items supported by the PDF."
            )
        if expected_count and expected_count > 0:
            parts.append(f"HINT: The user expects approximately {expected_count} distinct item(s).")
        parts.append("PDF DOCUMENT TEXT:\n" + extracted_text[:16000])
        return "\n\n".join(parts)

    @staticmethod
    def _extract_pdf_text_and_images(pdf_path: Path, max_pages: int = 12, max_images: int = 4) -> tuple[str, List[Path]]:
        from pypdf import PdfReader
        import shutil
        import tempfile

        extracted_images: List[Path] = []
        tmp_dir: Optional[Path] = None
        try:
            with open(pdf_path, "rb") as src_fh:
                reader = PdfReader(src_fh)
                text_chunks: List[str] = []
                for idx, page in enumerate(reader.pages[:max_pages]):
                    try:
                        page_text = (page.extract_text() or "").strip()
                    except Exception:
                        page_text = ""
                    if page_text:
                        text_chunks.append(f"--- Page {idx + 1} ---\n{page_text}")
                combined_text = "\n\n".join(text_chunks).strip()
                if len(combined_text) >= 40:
                    return combined_text, []

                # Scanned / image-only PDF fallback: extract embedded images to temporary files lazily
                for p_idx, page in enumerate(reader.pages[:max_pages]):
                    if len(extracted_images) >= max_images:
                        break
                    try:
                        imgs = list(getattr(page, "images", []) or [])
                    except Exception:
                        imgs = []
                    for i_idx, img_obj in enumerate(imgs):
                        if len(extracted_images) >= max_images:
                            break
                        data = getattr(img_obj, "data", None)
                        if not data:
                            continue
                        if tmp_dir is None:
                            tmp_dir = Path(tempfile.mkdtemp(prefix="wims_pdf_img_"))
                        suffix = Path(getattr(img_obj, "name", "") or "img.jpg").suffix.lower()
                        if suffix not in _MIME_BY_SUFFIX:
                            suffix = ".jpg"
                        out_path = tmp_dir / f"p{p_idx + 1}_{i_idx + 1}{suffix}"
                        out_path.write_bytes(data)
                        extracted_images.append(out_path)
        except Exception:
            if tmp_dir is not None:
                shutil.rmtree(tmp_dir, ignore_errors=True)
            raise
        return combined_text, extracted_images

    async def _analyze_pdf_text(
        self,
        extracted_text: str,
        *,
        filename: Optional[str] = None,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        expected_count: Optional[int] = None,
        context_hint: Optional[str] = None,
    ) -> VisionAnalysisResponse:
        selected = (provider or os.environ.get("VISION_PROVIDER") or settings.VISION_PROVIDER or "").strip().lower()
        gemini_key = self._effective_gemini_key()
        openai_key = self._effective_openai_key()
        if not selected or selected == "auto":
            selected = "gemini" if gemini_key else ("openai" if openai_key else "local")

        prompt = self._build_pdf_prompt(
            extracted_text,
            filename=filename,
            expected_count=expected_count,
            context_hint=context_hint,
        )

        try:
            if selected == "gemini":
                if not gemini_key:
                    return VisionAnalysisResponse(
                        status="fallback",
                        items=[],
                        has_vision_api=False,
                        provider_used="gemini",
                        message="GEMINI_API_KEY is not configured. Add it to .env or switch to Local Model (Ollama).",
                    )
                safe_model = _validate_model_name(model or settings.GEMINI_VISION_MODEL, "gemini")
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{safe_model}:generateContent"
                payload = {
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"response_mime_type": "application/json"},
                }
                resp = await self._post_vision_json(
                    url,
                    payload,
                    headers={"x-goog-api-key": gemini_key},
                    timeout=60.0,
                )
                if resp.status_code != 200:
                    return VisionAnalysisResponse(
                        status="fallback",
                        items=[],
                        has_vision_api=True,
                        provider_used="gemini",
                        model_used=safe_model,
                        message=f"Gemini returned HTTP {resp.status_code} while reading PDF.",
                    )
                raw_content = _extract_provider_text(resp.json(), "gemini")
            elif selected == "openai":
                if not openai_key:
                    return VisionAnalysisResponse(
                        status="fallback",
                        items=[],
                        has_vision_api=False,
                        provider_used="openai",
                        message="OPENAI_API_KEY is not configured. Add it to .env or switch to Local Model (Ollama).",
                    )
                safe_model = _validate_model_name(model or settings.OPENAI_VISION_MODEL, "openai")
                payload = {
                    "model": safe_model,
                    "messages": [{"role": "user", "content": prompt}],
                    "response_format": {"type": "json_object"},
                }
                headers = {"Authorization": f"Bearer {openai_key}", "Content-Type": "application/json"}
                resp = await self._post_vision_json(
                    "https://api.openai.com/v1/chat/completions",
                    payload,
                    headers=headers,
                    timeout=60.0,
                )
                if resp.status_code != 200:
                    return VisionAnalysisResponse(
                        status="fallback",
                        items=[],
                        has_vision_api=True,
                        provider_used="openai",
                        model_used=safe_model,
                        message=f"OpenAI returned HTTP {resp.status_code} while reading PDF.",
                    )
                raw_content = _extract_provider_text(resp.json(), "openai")
            else:
                if not settings.ALLOW_LOCAL_OLLAMA:
                    return VisionAnalysisResponse(
                        status="fallback",
                        items=[],
                        has_vision_api=False,
                        provider_used="local",
                        message="Local Ollama AI is disabled on this server.",
                    )
                safe_model = _validate_model_name(self._effective_ollama_model(model), "local")
                ollama_url = self._effective_ollama_url()
                payload = self._build_ollama_chat_payload(
                    model=safe_model,
                    prompt=prompt,
                    num_predict=4096,
                    temperature=0.1,
                )
                resp = await self._post_vision_json(f"{ollama_url}/api/chat", payload, timeout=120.0)
                if resp.status_code != 200:
                    err_detail = self._extract_error_detail(resp)
                    suffix = f" ({err_detail})" if err_detail else ""
                    return VisionAnalysisResponse(
                        status="fallback",
                        items=[],
                        has_vision_api=False,
                        provider_used="local",
                        model_used=safe_model,
                        message=f"Local model ({safe_model}) returned HTTP {resp.status_code}{suffix}.",
                    )
                raw_content = _extract_provider_text(resp.json(), "local")

            parsed = _extract_json_object(raw_content)
            detected = _parse_detected_items(parsed)
            group_name, group_cat = _parse_group_metadata(parsed)
            msg = f"Extracted {len(detected)} item(s) from PDF ({safe_model})."
            if parsed.get("_recovered_partial"):
                msg += _TRUNCATION_NOTICE
            return VisionAnalysisResponse(
                status="success",
                items=detected,
                suggested_group_name=group_name,
                suggested_category=group_cat,
                has_vision_api=True,
                provider_used=selected,
                model_used=safe_model,
                message=msg,
            )
        except BadRequestError:
            raise
        except (httpx.RequestError, httpx.TimeoutException, ConnectionError, OSError) as exc:
            logger.warning("PDF AI analysis (%s) connection failed: %s", selected, exc)
            return VisionAnalysisResponse(
                status="fallback",
                items=[],
                has_vision_api=selected in ("gemini", "openai"),
                provider_used=selected,
                message=f"Could not reach {selected} AI model ({exc.__class__.__name__}). You can still enter items manually.",
            )
        except (json.JSONDecodeError, ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            logger.warning("PDF AI analysis (%s) response parse failed: %s", selected, exc)
            return VisionAnalysisResponse(
                status="fallback",
                items=[],
                has_vision_api=selected in ("gemini", "openai"),
                provider_used=selected,
                message=f"{selected.capitalize()} AI model returned an unreadable response ({exc.__class__.__name__}).",
            )

    async def analyze_pdf(
        self,
        pdf_path: Path,
        *,
        filename: Optional[str] = None,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        expected_count: Optional[int] = None,
        context_hint: Optional[str] = None,
    ) -> VisionAnalysisResponse:
        import shutil

        if not pdf_path or not pdf_path.exists():
            return VisionAnalysisResponse(
                status="fallback",
                items=[],
                message="PDF file could not be read.",
            )

        try:
            extracted_text, extracted_images = await anyio.to_thread.run_sync(
                self._extract_pdf_text_and_images, pdf_path
            )
        except (PdfReadError, OSError, ValueError) as exc:
            logger.warning("Failed to read PDF %s: %s", pdf_path.name, exc)
            return VisionAnalysisResponse(
                status="fallback",
                items=[],
                message="PDF file could not be read or is encrypted.",
            )
        try:
            if len(extracted_text) >= 40:
                return await self._analyze_pdf_text(
                    extracted_text,
                    filename=filename,
                    provider=provider,
                    model=model,
                    expected_count=expected_count,
                    context_hint=context_hint,
                )
            if extracted_images:
                result = await self.analyze_images(
                    extracted_images,
                    provider=provider,
                    model=model,
                    expected_count=expected_count,
                    context_hint=context_hint,
                )
                # Temp image crops shouldn't leak broken paths if any failed; crop_many_and_save writes to /uploads/originals/
                return result
            return VisionAnalysisResponse(
                status="fallback",
                items=[],
                message="This PDF had no readable text or images. You can enter item details manually and the PDF will still be attached.",
            )
        finally:
            if extracted_images:
                shutil.rmtree(extracted_images[0].parent, ignore_errors=True)


vision_service = VisionService()

