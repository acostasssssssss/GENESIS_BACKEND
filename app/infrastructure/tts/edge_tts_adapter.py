import logging
import re

import edge_tts

from app.domain.exceptions import TTSProviderError
from app.domain.ports.tts import AudioSynthesisResult, TTSProviderPort, VoiceOption
from app.infrastructure.config.settings import settings

logger = logging.getLogger(__name__)

DEFAULT_FALLBACK_VOICE = "es-CO-SalomeNeural"

_EMOJI_PATTERN = re.compile(
    "["
    "\U0001F600-\U0001F64F"  # emoticons
    "\U0001F300-\U0001F5FF"  # symbols & pictographs
    "\U0001F680-\U0001F6FF"  # transport & map
    "\U0001F700-\U0001F77F"
    "\U0001F780-\U0001F7FF"
    "\U0001F800-\U0001F8FF"
    "\U0001F900-\U0001F9FF"  # supplemental symbols
    "\U0001FA00-\U0001FA6F"
    "\U0001FA70-\U0001FAFF"  # symbols & pictographs ext-A
    "\U0001F1E6-\U0001F1FF"  # flags
    "\U00002600-\U000027BF"  # misc symbols & dingbats
    "\U0000FE0F"             # variation selector-16
    "\U0000200D"             # zero-width joiner
    "]+",
    flags=re.UNICODE,
)


def sanitize_text_for_tts(text: str) -> str:
    """Elimina emojis Unicode y espacios sobrantes antes de sintetizar audio."""
    without_emojis = _EMOJI_PATTERN.sub(" ", text)
    return re.sub(r"\s+", " ", without_emojis).strip()

CURATED_SPANISH_VOICES: tuple[VoiceOption, ...] = (
    # Voces femeninas en español (verificadas en edge-tts)
    VoiceOption(
        id="es-CO-SalomeNeural",
        label="Salomé (Colombia • Femenina)",
        locale="es-CO",
        gender="Female",
    ),
    VoiceOption(
        id="es-MX-DaliaNeural",
        label="Dalia (México • Femenina)",
        locale="es-MX",
        gender="Female",
    ),
    VoiceOption(
        id="es-ES-ElviraNeural",
        label="Elvira (España • Femenina)",
        locale="es-ES",
        gender="Female",
    ),
    VoiceOption(
        id="es-US-PalomaNeural",
        label="Paloma (Neutro • Femenina)",
        locale="es-US",
        gender="Female",
    ),
    VoiceOption(
        id="es-ES-XimenaNeural",
        label="Ximena (España • Femenina)",
        locale="es-ES",
        gender="Female",
    ),
    VoiceOption(
        id="es-AR-ElenaNeural",
        label="Elena (Argentina • Femenina)",
        locale="es-AR",
        gender="Female",
    ),
    VoiceOption(
        id="es-CL-CatalinaNeural",
        label="Catalina (Chile • Femenina)",
        locale="es-CL",
        gender="Female",
    ),
    VoiceOption(
        id="es-VE-PaolaNeural",
        label="Paola (Venezuela • Femenina)",
        locale="es-VE",
        gender="Female",
    ),
    # Voces masculinas para variedad
    VoiceOption(
        id="es-CO-GonzaloNeural",
        label="Gonzalo (Colombia • Masculina)",
        locale="es-CO",
        gender="Male",
    ),
    VoiceOption(
        id="es-ES-AlvaroNeural",
        label="Álvaro (España • Masculina / Tono Asistente)",
        locale="es-ES",
        gender="Male",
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
            or DEFAULT_FALLBACK_VOICE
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
        clean_text = sanitize_text_for_tts(text) or text.strip()

        try:
            communicate = edge_tts.Communicate(
                text=clean_text,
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
