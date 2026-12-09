from __future__ import annotations

import logging
import re

import httpx

from app.domain.exceptions import TTSProviderError
from app.domain.ports.tts import AudioSynthesisResult, TTSProviderPort, VoiceOption
from app.infrastructure.config.settings import settings
from app.infrastructure.tts.edge_tts_adapter import sanitize_text_for_tts

logger = logging.getLogger("GENESIS.tts.elevenlabs")

ELEVENLABS_BASE_URL = "https://api.elevenlabs.io/v1/text-to-speech"

_EDGE_VOICE_HINT_RE = re.compile(r"^[a-z]{2}-[A-Z]{2}-.+Neural$")


def clean_text_for_elevenlabs(text: str) -> str:
    """Limpia marcas Markdown simples, emojis y espacios redundantes para mejorar dicción y ahorrar créditos."""
    cleaned = sanitize_text_for_tts(text or "")
    cleaned = re.sub(r"```[\s\S]*?```", " ", cleaned)
    cleaned = re.sub(r"`([^`]*)`", r"\1", cleaned)
    cleaned = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", cleaned)
    cleaned = re.sub(r"(\*\*|__|\*|#|`)", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


class ElevenLabsTTSAdapter(TTSProviderPort):
    """Adaptador TTS para la API REST oficial de ElevenLabs usando httpx (sin SDK externo)."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        voice_id: str | None = None,
        model_id: str | None = None,
        output_format: str | None = None,
        stability: float | None = None,
        similarity_boost: float | None = None,
        style: float | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        self._api_key = api_key
        self._voice_id = voice_id
        self._model_id = model_id
        self._output_format = output_format
        self._stability = stability
        self._similarity_boost = similarity_boost
        self._style = style
        self._timeout_seconds = timeout_seconds

    def _resolve_api_key(self) -> str:
        raw = self._api_key if self._api_key is not None else settings.ELEVENLABS_API_KEY
        return (raw or "").strip()

    def _resolve_voice_id(self, requested_voice: str | None = None) -> str:
        configured = (
            self._voice_id if self._voice_id is not None else settings.ELEVENLABS_VOICE_ID
        )
        configured_clean = (configured or "").strip()
        req_clean = (requested_voice or "").strip()
        if req_clean and not _EDGE_VOICE_HINT_RE.match(req_clean):
            return req_clean
        return configured_clean

    @property
    def default_voice(self) -> str:
        return self._resolve_voice_id() or "elevenlabs"

    def list_voices(self) -> list[VoiceOption]:
        vid = self._resolve_voice_id()
        if not vid:
            return []
        return [
            VoiceOption(
                id=vid,
                label="ElevenLabs (Voz configurada)",
                locale="es",
                gender="Neutral",
            )
        ]

    async def synthesize(
        self,
        text: str,
        voice: str | None = None,
        rate: str | None = None,
        pitch: str | None = None,
    ) -> AudioSynthesisResult:
        api_key = self._resolve_api_key()
        if not api_key:
            logger.warning(
                "ElevenLabs TTS no disponible: ELEVENLABS_API_KEY está vacía."
            )
            raise TTSProviderError("ELEVENLABS_API_KEY no configurada.")

        voice_id = self._resolve_voice_id(voice)
        if not voice_id:
            logger.warning(
                "ElevenLabs TTS no disponible: ELEVENLABS_VOICE_ID está vacía."
            )
            raise TTSProviderError("ELEVENLABS_VOICE_ID no configurada.")

        model_id = (
            self._model_id if self._model_id is not None else settings.ELEVENLABS_MODEL_ID
        ).strip() or "eleven_flash_v2_5"
        output_format = (
            self._output_format
            if self._output_format is not None
            else settings.ELEVENLABS_OUTPUT_FORMAT
        ).strip() or "mp3_44100_128"
        stability = float(
            self._stability if self._stability is not None else settings.ELEVENLABS_STABILITY
        )
        similarity_boost = float(
            self._similarity_boost
            if self._similarity_boost is not None
            else settings.ELEVENLABS_SIMILARITY_BOOST
        )
        style = float(
            self._style if self._style is not None else settings.ELEVENLABS_STYLE
        )
        timeout = float(
            self._timeout_seconds
            if self._timeout_seconds is not None
            else settings.ELEVENLABS_TIMEOUT_SECONDS
        )

        clean_text = clean_text_for_elevenlabs(text)
        if not clean_text:
            raise ValueError("Texto vacío para síntesis de voz.")

        url = f"{ELEVENLABS_BASE_URL}/{voice_id}?output_format={output_format}"
        headers = {
            "xi-api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        }
        payload = {
            "text": clean_text,
            "model_id": model_id,
            "voice_settings": {
                "stability": stability,
                "similarity_boost": similarity_boost,
                "style": style,
            },
        }

        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(url, json=payload, headers=headers)
        except httpx.TimeoutException as exc:
            logger.warning(
                "ElevenLabs TTS superó el timeout de %.1fs (model=%s).",
                timeout,
                model_id,
            )
            raise TTSProviderError(
                f"Timeout ({timeout}s) al sintetizar voz con ElevenLabs."
            ) from exc
        except httpx.HTTPError as exc:
            logger.warning("Error de red consultando ElevenLabs TTS: %s", type(exc).__name__)
            raise TTSProviderError(
                "Error de red al conectar con ElevenLabs TTS."
            ) from exc

        if response.status_code in {401, 402, 429} or response.status_code >= 500:
            reason_map = {
                401: "clave API inválida o sin permisos (HTTP 401)",
                402: "cuota o créditos agotados (HTTP 402)",
                429: "límite de solicitudes o cuota excedida (HTTP 429)",
            }
            reason = reason_map.get(
                response.status_code,
                f"error del servidor de ElevenLabs (HTTP {response.status_code})",
            )
            logger.warning(
                "ElevenLabs TTS falló (%s, model=%s).",
                reason,
                model_id,
            )
            raise TTSProviderError(f"ElevenLabs TTS falló: {reason}.")

        if response.status_code >= 400:
            logger.warning(
                "ElevenLabs TTS devolvió HTTP %d (model=%s).",
                response.status_code,
                model_id,
            )
            raise TTSProviderError(
                f"ElevenLabs TTS devolvió error HTTP {response.status_code}."
            )

        audio_bytes = response.content or b""
        if not audio_bytes:
            logger.warning("ElevenLabs TTS devolvió un cuerpo de audio vacío.")
            raise TTSProviderError("ElevenLabs TTS no devolvió datos de audio.")

        return AudioSynthesisResult(
            audio_bytes=audio_bytes,
            media_type="audio/mpeg",
            voice=f"elevenlabs:{voice_id}",
        )


class FallbackTTSAdapter(TTSProviderPort):
    """Orquestador TTS híbrido: intenta ElevenLabs si está activo y cae transparentemente a Edge-TTS."""

    def __init__(
        self,
        primary: TTSProviderPort,
        fallback: TTSProviderPort,
        *,
        provider: str | None = None,
        fallback_enabled: bool | None = None,
    ) -> None:
        self._primary = primary
        self._fallback = fallback
        self._provider = provider
        self._fallback_enabled = fallback_enabled

    def _active_provider(self) -> str:
        raw = self._provider if self._provider is not None else settings.TTS_PROVIDER
        return (raw or "edge").strip().lower()

    def _is_fallback_enabled(self) -> bool:
        if self._fallback_enabled is not None:
            return bool(self._fallback_enabled)
        return bool(settings.TTS_FALLBACK_ENABLED)

    @property
    def default_voice(self) -> str:
        if self._active_provider() == "elevenlabs":
            primary_voice = self._primary.default_voice
            if primary_voice and primary_voice != "elevenlabs":
                return primary_voice
        return self._fallback.default_voice

    def list_voices(self) -> list[VoiceOption]:
        return self._fallback.list_voices()

    async def synthesize(
        self,
        text: str,
        voice: str | None = None,
        rate: str | None = None,
        pitch: str | None = None,
    ) -> AudioSynthesisResult:
        if self._active_provider() != "elevenlabs":
            return await self._fallback.synthesize(
                text=text,
                voice=voice,
                rate=rate,
                pitch=pitch,
            )

        try:
            return await self._primary.synthesize(
                text=text,
                voice=voice,
                rate=rate,
                pitch=pitch,
            )
        except TTSProviderError as exc:
            if not self._is_fallback_enabled():
                raise
            logger.warning(
                "ElevenLabs TTS falló (%s). Activando fallback automático a Edge-TTS.",
                exc,
            )
            return await self._fallback.synthesize(
                text=text,
                voice=voice,
                rate=rate,
                pitch=pitch,
            )
