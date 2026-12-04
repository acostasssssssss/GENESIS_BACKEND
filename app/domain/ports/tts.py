from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class VoiceOption:
    id: str
    label: str
    locale: str
    gender: str


@dataclass(frozen=True)
class AudioSynthesisResult:
    audio_bytes: bytes
    media_type: str
    voice: str


class TTSProviderPort(ABC):
    @property
    @abstractmethod
    def default_voice(self) -> str:
        """Identificador de la voz por defecto configurada."""

    @abstractmethod
    async def synthesize(
        self,
        text: str,
        voice: str | None = None,
        rate: str | None = None,
        pitch: str | None = None,
    ) -> AudioSynthesisResult:
        """Sintetiza texto a audio en memoria."""

    @abstractmethod
    def list_voices(self) -> list[VoiceOption]:
        """Devuelve la lista curada de voces disponibles."""
