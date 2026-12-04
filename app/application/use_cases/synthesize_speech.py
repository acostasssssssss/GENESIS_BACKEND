import re

from app.domain.ports.tts import AudioSynthesisResult, TTSProviderPort, VoiceOption

MAX_SPEECH_CHARS = 1500


def clean_text_for_speech(text: str) -> str:
    """Limpia sintaxis Markdown y bloques de código para síntesis de voz natural."""
    cleaned = text

    # Eliminar bloques de código con triple backtick
    cleaned = re.sub(r"```[\s\S]*?```", " ", cleaned)

    # Reemplazar enlaces Markdown [texto](url) dejando solo el texto
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)

    # Eliminar backticks simples preservando el contenido
    cleaned = re.sub(r"`([^`]*)`", r"\1", cleaned)

    # Eliminar encabezados y viñetas al inicio de línea
    cleaned = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", cleaned)
    cleaned = re.sub(r"(?m)^\s*[-*•]\s+", "", cleaned)

    # Eliminar énfasis Markdown (**, *, __, _)
    cleaned = re.sub(r"(\*\*|__|\*|_)", "", cleaned)

    # Colapsar saltos de línea y espacios múltiples
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    if len(cleaned) > MAX_SPEECH_CHARS:
        cleaned = cleaned[:MAX_SPEECH_CHARS].rsplit(" ", 1)[0].strip()

    return cleaned


class SynthesizeSpeechUseCase:
    def __init__(self, tts_provider: TTSProviderPort) -> None:
        self._tts_provider = tts_provider

    @property
    def default_voice(self) -> str:
        return self._tts_provider.default_voice

    def list_voices(self) -> list[VoiceOption]:
        return self._tts_provider.list_voices()

    async def execute(
        self,
        text: str,
        voice: str | None = None,
        rate: str | None = None,
        pitch: str | None = None,
    ) -> AudioSynthesisResult:
        cleaned = clean_text_for_speech(text)
        if not cleaned:
            raise ValueError("Texto vacío para síntesis de voz.")

        return await self._tts_provider.synthesize(
            text=cleaned,
            voice=voice,
            rate=rate,
            pitch=pitch,
        )
