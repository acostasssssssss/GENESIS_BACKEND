from __future__ import annotations

import logging
from typing import Final

import httpx

from app.infrastructure.config.settings import settings

logger = logging.getLogger("GENESIS.voice.groq_whisper")

GROQ_TRANSCRIPTIONS_URL: Final[str] = (
    "https://api.groq.com/openai/v1/audio/transcriptions"
)
GROQ_WHISPER_MODEL: Final[str] = "whisper-large-v3-turbo"
GROQ_WHISPER_TIMEOUT_SECONDS: Final[float] = 20.0
DEFAULT_WHISPER_PROMPT: Final[str] = (
    "Génesis, Carlos, correo electrónico, arroba, @gmail.com, @hotmail.com, "
    "@outlook.com, Gmail, borrador, enviar, cancelar, aprobar."
)


class GroqWhisperError(RuntimeError):
    """Error base del servicio de transcripción Groq Whisper."""


class GroqWhisperConfigError(GroqWhisperError):
    """Error cuando falta la configuración requerida (ej. GROQ_API_KEY)."""


class GroqWhisperProviderError(GroqWhisperError):
    """Error al comunicarse con la API de Groq Whisper."""


class GroqWhisperService:
    """Cliente asíncrono ligero para transcripción de voz vía Groq Whisper."""

    def __init__(
        self,
        api_key: str | None = None,
        endpoint_url: str = GROQ_TRANSCRIPTIONS_URL,
        model: str = GROQ_WHISPER_MODEL,
        timeout_seconds: float = GROQ_WHISPER_TIMEOUT_SECONDS,
    ) -> None:
        self._api_key = api_key
        self._endpoint_url = endpoint_url
        self._model = model
        self._timeout_seconds = timeout_seconds

    def _resolve_api_key(self) -> str:
        raw_key = self._api_key if self._api_key is not None else settings.GROQ_API_KEY
        api_key = (raw_key or "").strip()
        if not api_key:
            raise GroqWhisperConfigError(
                "El servicio de transcripción de voz no está disponible: falta GROQ_API_KEY."
            )
        return api_key

    async def transcribe_audio(
        self,
        audio_bytes: bytes,
        filename: str,
        content_type: str,
        language: str = "es",
        prompt: str | None = DEFAULT_WHISPER_PROMPT,
    ) -> str:
        api_key = self._resolve_api_key()
        safe_language = (language or "es").strip() or "es"
        effective_prompt = (prompt or "").strip()

        headers = {"Authorization": f"Bearer {api_key}"}
        files = {"file": (filename, audio_bytes, content_type)}
        data = {
            "model": self._model,
            "language": safe_language,
            "response_format": "json",
            "temperature": "0",
        }
        if effective_prompt:
            data["prompt"] = effective_prompt

        try:
            async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
                response = await client.post(
                    self._endpoint_url,
                    headers=headers,
                    files=files,
                    data=data,
                )
        except httpx.TimeoutException as exc:
            logger.error(
                "Timeout al transcribir audio con Groq Whisper (%ss).",
                self._timeout_seconds,
            )
            raise GroqWhisperProviderError(
                "El servicio de transcripción tardó demasiado en responder."
            ) from exc
        except httpx.HTTPError as exc:
            logger.error(
                "Error de red al conectar con Groq Whisper: %s",
                exc.__class__.__name__,
            )
            raise GroqWhisperProviderError(
                "No se pudo conectar con el servicio de transcripción de voz."
            ) from exc

        if response.status_code >= 400:
            body_preview = (response.text or "")[:300].replace(api_key, "[REDACTED]")
            logger.error(
                "Groq Whisper devolvió HTTP %s: %s",
                response.status_code,
                body_preview,
            )
            raise GroqWhisperProviderError(
                f"El proveedor de transcripción devolvió un error (HTTP {response.status_code})."
            )

        try:
            payload = response.json()
        except ValueError as exc:
            logger.error("Respuesta JSON inválida desde Groq Whisper.")
            raise GroqWhisperProviderError(
                "El proveedor de transcripción devolvió una respuesta inválida."
            ) from exc

        text = payload.get("text", "") if isinstance(payload, dict) else ""
        return str(text).strip()


_default_service = GroqWhisperService()


async def transcribe_audio(
    audio_bytes: bytes,
    filename: str,
    content_type: str,
    language: str = "es",
    prompt: str | None = DEFAULT_WHISPER_PROMPT,
) -> str:
    """Transcribe bytes de audio usando Groq Whisper (whisper-large-v3-turbo)."""
    return await _default_service.transcribe_audio(
        audio_bytes=audio_bytes,
        filename=filename,
        content_type=content_type,
        language=language,
        prompt=prompt,
    )
