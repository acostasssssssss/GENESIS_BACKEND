import logging

import edge_tts

from app.domain.exceptions import TTSProviderError
from app.domain.ports.tts import AudioSynthesisResult, TTSProviderPort, VoiceOption
from app.infrastructure.config.settings import settings

logger = logging.getLogger(__name__)

CURATED_SPANISH_VOICES: tuple[VoiceOption, ...] = (
    VoiceOption(
        id="es-CO-GonzaloNeural",
        label="Gonzalo (Colombia • Masculina)",
        locale="es-CO",
        gender="Male",
    ),
    VoiceOption(
        id="es-CO-SalomeNeural",
        label="Salomé (Colombia • Femenina)",
        locale="es-CO",
        gender="Female",
    ),
    VoiceOption(
        id="es-ES-AlvaroNeural",
        label="Álvaro (España • Masculina / Tono Asistente)",
        locale="es-ES",
        gender="Male",
    ),
    VoiceOption(
        id="es-MX-JorgeNeural",
        label="Jorge (México • Masculina)",
        locale="es-MX",
        gender="Male",
    ),
    VoiceOption(
        id="es-MX-DaliaNeural",
        label="Dalia (México • Femenina)",
        locale="es-MX",
        gender="Female",
    ),
)


class EdgeTTSAdapter(TTSProviderPort):
    def __init__(
        self,
        default_voice: str | None = None,
        default_rate: str | None = None,
        default_pitch: str | None = None,
    ) -> None:
        self._default_voice = (
            (default_voice or settings.TTS_VOICE or "").strip()
            or "es-CO-GonzaloNeural"
        )
        self._default_rate = (
            (default_rate or settings.TTS_RATE or "").strip() or "+0%"
        )
        self._default_pitch = (
            (default_pitch or settings.TTS_PITCH or "").strip() or "+0Hz"
        )

    @property
    def default_voice(self) -> str:
        return self._default_voice

    def list_voices(self) -> list[VoiceOption]:
        return list(CURATED_SPANISH_VOICES)

    async def synthesize(
        self,
        text: str,
        voice: str | None = None,
        rate: str | None = None,
        pitch: str | None = None,
    ) -> AudioSynthesisResult:
        selected_voice = (voice or self._default_voice).strip()
        selected_rate = (rate or self._default_rate).strip()
        selected_pitch = (pitch or self._default_pitch).strip()

        try:
            communicate = edge_tts.Communicate(
                text=text,
                voice=selected_voice,
                rate=selected_rate,
                pitch=selected_pitch,
            )
            audio_buffer = bytearray()
            async for chunk in communicate.stream():
                if chunk.get("type") == "audio":
                    audio_buffer.extend(chunk["data"])

            if not audio_buffer:
                raise TTSProviderError(
                    "El proveedor edge-tts no devolvió datos de audio."
                )

            return AudioSynthesisResult(
                audio_bytes=bytes(audio_buffer),
                media_type="audio/mpeg",
                voice=selected_voice,
            )
        except TTSProviderError:
            raise
        except Exception as exc:
            logger.exception("Error sintetizando audio con edge-tts.")
            raise TTSProviderError(
                "No se pudo sintetizar la voz en este momento."
            ) from exc


edge_tts_adapter = EdgeTTSAdapter()
