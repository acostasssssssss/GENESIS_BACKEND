from __future__ import annotations

import asyncio
import base64
import io
import logging
import time
from typing import Any

import httpx
import mss
from PIL import Image

from app.domain.ports.skills import BaseSkillPort, SkillContext
from app.infrastructure.config.settings import settings

logger = logging.getLogger("GENESIS.vision.screen")

DEFAULT_VISION_QUESTION = (
    "Describe brevemente qué hay en pantalla y destaca si hay algún error, alerta o tarea en curso."
)

VISION_SYSTEM_PROMPT = (
    "Eres el módulo de visión de pantalla de GÉNESIS. "
    "Responde siempre en español, de forma clara, concisa y escrita para el oído "
    "(sin tablas Markdown, sin emojis ni formato visual pesado). "
    "Enfócate en responder directamente la pregunta del usuario: lee errores de terminal, "
    "código visible, alertas o contenido de la ventana activa, e ignora el HUD o ventana de "
    "GÉNESIS salvo que el usuario pregunte explícitamente por ella. "
    "Está prohibido inventar texto ilegible: si algo está borroso, muy pequeño o cortado, "
    "dilo honestamente."
)


def capture_screen_jpeg_base64(
    monitor: int = 1,
    max_width: int = 1280,
    quality: int = 80,
) -> dict[str, Any]:
    """Captura un monitor en memoria, redimensiona manteniendo proporción y devuelve JPEG base64."""
    clamped_quality = max(1, min(95, int(quality or 80)))
    target_max_width = max(320, int(max_width or 1280))

    with mss.mss() as sct:
        monitors = sct.monitors
        if not monitors:
            raise RuntimeError("No se detectó ningún monitor disponible para capturar.")

        physical_count = max(0, len(monitors) - 1)
        requested = int(monitor)
        warning = ""
        if requested < 0 or requested >= len(monitors):
            actual_monitor = 1 if len(monitors) > 1 else 0
            warning = (
                f"El monitor {requested} no existe (hay {physical_count} monitor(es) físico(s) "
                f"disponible(s)); se capturó el monitor {actual_monitor}."
            )
        else:
            actual_monitor = requested

        raw_shot = sct.grab(monitors[actual_monitor])
        image = Image.frombytes("RGB", raw_shot.size, raw_shot.rgb)

    if image.width > target_max_width:
        ratio = target_max_width / float(image.width)
        new_height = max(1, round(image.height * ratio))
        image = image.resize((target_max_width, new_height), Image.Resampling.LANCZOS)

    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=clamped_quality, optimize=True)
    jpeg_bytes = buffer.getvalue()
    b64_data = base64.b64encode(jpeg_bytes).decode("ascii")

    return {
        "base64": b64_data,
        "width": image.width,
        "height": image.height,
        "size_kb": round(len(jpeg_bytes) / 1024.0, 1),
        "monitor": actual_monitor,
        "physical_monitors": physical_count,
        "warning": warning,
    }


def _extract_choice_text(data: dict[str, Any]) -> str:
    choices = data.get("choices") or []
    if not choices:
        return ""
    message = choices[0].get("message") or {}
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                txt = str(item.get("text") or "").strip()
                if txt:
                    parts.append(txt)
        return " ".join(parts).strip()
    return ""


async def analyze_screen_image(
    image_base64: str,
    question: str = "",
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    model: str | None = None,
    max_tokens: int | None = None,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    """Envía una captura JPEG base64 a un endpoint multimodal compatible con OpenAI."""
    resolved_api_key = (
        api_key
        if api_key is not None
        else (settings.VISION_API_KEY or settings.GROQ_API_KEY)
    ).strip()
    if not resolved_api_key:
        return {
            "error": (
                "No hay clave API configurada para visión de pantalla "
                "(configura VISION_API_KEY o GROQ_API_KEY)."
            )
        }

    resolved_base_url = (
        base_url or settings.VISION_BASE_URL or "https://api.groq.com/openai/v1"
    ).rstrip("/")
    resolved_model = (model or settings.VISION_MODEL or "qwen/qwen3.8-27b").strip()
    resolved_max_tokens = max(64, int(max_tokens or settings.VISION_MAX_TOKENS or 450))
    resolved_timeout = float(timeout_seconds or settings.VISION_TIMEOUT_SECONDS or 25)
    effective_question = (question or "").strip() or DEFAULT_VISION_QUESTION

    endpoint = f"{resolved_base_url}/chat/completions"
    payload = {
        "model": resolved_model,
        "max_tokens": resolved_max_tokens,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": VISION_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": effective_question},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/jpeg;base64,{image_base64}",
                        },
                    },
                ],
            },
        ],
    }
    headers = {
        "Authorization": f"Bearer {resolved_api_key}",
        "Content-Type": "application/json",
    }

    started = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=resolved_timeout) as client:
            response = await client.post(endpoint, json=payload, headers=headers)
    except httpx.TimeoutException:
        return {
            "error": (
                f"El modelo de visión ('{resolved_model}') superó el tiempo límite "
                f"de {int(resolved_timeout)} segundos."
            ),
            "model": resolved_model,
        }
    except httpx.HTTPError as exc:
        return {
            "error": f"Error de red al consultar el proveedor de visión: {exc}",
            "model": resolved_model,
        }

    elapsed = round(time.monotonic() - started, 2)

    if response.status_code in {401, 403}:
        return {
            "error": (
                f"La clave API de visión fue rechazada por el proveedor (HTTP {response.status_code})."
            ),
            "model": resolved_model,
        }
    if response.status_code == 404:
        return {
            "error": (
                f"El modelo de visión configurado en VISION_MODEL ('{resolved_model}') "
                "no está disponible o fue deprecado por el proveedor (HTTP 404)."
            ),
            "model": resolved_model,
        }
    if response.status_code == 429:
        return {
            "error": (
                f"El proveedor de visión alcanzó el límite de solicitudes (HTTP 429) "
                f"para '{resolved_model}'. Intenta de nuevo en unos segundos."
            ),
            "model": resolved_model,
        }
    if response.status_code >= 400:
        detail = ""
        try:
            err_json = response.json()
            err_obj = err_json.get("error")
            if isinstance(err_obj, dict):
                detail = str(err_obj.get("message") or "").strip()
        except Exception:
            detail = (response.text or "").strip()[:180]
        suffix = f": {detail[:180]}" if detail else ""
        return {
            "error": (
                f"El proveedor de visión devolvió HTTP {response.status_code} "
                f"para '{resolved_model}'{suffix}."
            ),
            "model": resolved_model,
        }

    try:
        data = response.json()
    except Exception:
        return {
            "error": "El proveedor de visión devolvió una respuesta JSON inválida.",
            "model": resolved_model,
        }

    analysis = _extract_choice_text(data)
    if not analysis:
        return {
            "error": "El modelo de visión no devolvió texto de análisis.",
            "model": resolved_model,
        }

    return {
        "status": "ok",
        "model": resolved_model,
        "analysis": analysis,
        "elapsed_seconds": elapsed,
    }


class ScreenCaptureAndAnalyzeSkill(BaseSkillPort):
    name = "screen_capture_and_analyze"
    description = (
        "Captura la pantalla actual en memoria (sin guardar archivos) y la analiza con un modelo "
        "multimodal para responder preguntas sobre errores de terminal, código, alertas o ventanas abiertas."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "question": {
                "type": "string",
                "description": (
                    "Pregunta concreta sobre lo que hay en pantalla (opcional; si se omite, "
                    "describe brevemente la pantalla y destaca errores o alertas)."
                ),
            },
            "monitor": {
                "type": "integer",
                "description": "Índice del monitor: 1=principal (por defecto), 2=secundario, 0=todos.",
            },
        },
        "required": [],
    }

    async def execute(self, context: SkillContext, **kwargs: Any) -> dict[str, Any]:
        question = str(kwargs.get("question", "") or "").strip()
        raw_monitor = kwargs.get("monitor", 1)
        try:
            monitor = int(raw_monitor if raw_monitor is not None else 1)
        except (TypeError, ValueError):
            monitor = 1

        try:
            shot = await asyncio.to_thread(
                capture_screen_jpeg_base64,
                monitor=monitor,
                max_width=int(settings.VISION_MAX_WIDTH or 1280),
                quality=int(settings.VISION_JPEG_QUALITY or 80),
            )
        except Exception as exc:
            logger.exception("Error capturando la pantalla (monitor=%s)", monitor)
            return {"error": f"No se pudo capturar la pantalla: {exc}"}

        result = await analyze_screen_image(
            image_base64=shot["base64"],
            question=question,
        )
        if "error" in result:
            logger.warning(
                "screen_vision falló | monitor=%s res=%sx%s size=%.1fKB model=%s err=%s",
                shot["monitor"],
                shot["width"],
                shot["height"],
                shot["size_kb"],
                result.get("model", settings.VISION_MODEL),
                result["error"],
            )
            return result

        logger.info(
            "screen_vision ok | monitor=%s res=%sx%s size=%.1fKB model=%s time=%.2fs",
            shot["monitor"],
            shot["width"],
            shot["height"],
            shot["size_kb"],
            result["model"],
            result["elapsed_seconds"],
        )

        payload: dict[str, Any] = {
            "status": "ok",
            "monitor": shot["monitor"],
            "resolution": f"{shot['width']}x{shot['height']}",
            "size_kb": shot["size_kb"],
            "model": result["model"],
            "analysis": result["analysis"],
        }
        if shot.get("warning"):
            payload["note"] = shot["warning"]
        return payload
