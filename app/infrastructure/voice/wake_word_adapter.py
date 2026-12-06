from __future__ import annotations

import json
import logging
from pathlib import Path
import re
import time
from typing import Any
import unicodedata

from app.infrastructure.config.settings import settings

logger = logging.getLogger("GENESIS.voice.wake_word")

SAMPLE_RATE_HZ = 16000
DEFAULT_WAKE_COOLDOWN_SECONDS = 2.5
_EXTRA_WAKE_VARIANTS = ("genesis", "jenesis", "genesi", "jenesi")

try:
    import vosk  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - fallback cuando vosk no está instalado
    vosk = None


def _normalize_wake_text(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.lower())
    without_accents = "".join(
        ch for ch in decomposed if unicodedata.category(ch) != "Mn"
    )
    cleaned = re.sub(r"[^\w\s]", " ", without_accents)
    return re.sub(r"\s+", " ", cleaned).strip()


def matches_wake_word(text: str, wake_words: list[str]) -> bool:
    """Devuelve True si el texto normalizado contiene alguna palabra clave."""
    normalized_text = _normalize_wake_text(text)
    if not normalized_text:
        return False

    tokens = normalized_text.split()
    targets: set[str] = set()
    for word in wake_words:
        norm = _normalize_wake_text(word)
        if norm:
            targets.add(norm)
            if norm in {"genesis", "jenesis"}:
                targets.update(_EXTRA_WAKE_VARIANTS)

    for target in targets:
        if " " in target:
            if target in normalized_text:
                return True
        elif any(tok == target for tok in tokens):
            return True

    return False


def build_vosk_grammar(wake_words: list[str]) -> str:
    """Construye una gramática JSON restringida para Vosk enfocada en las palabras clave + [unk]."""
    phrases: list[str] = []
    seen: set[str] = set()

    def _add(phrase: str) -> None:
        cleaned = phrase.strip().lower()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            phrases.append(cleaned)

    for word in wake_words:
        raw = word.strip().lower()
        norm = _normalize_wake_text(word)
        if raw:
            _add(raw)
            _add(f"oye {raw}")
            _add(f"hola {raw}")
        if norm and norm != raw:
            _add(norm)
            _add(f"oye {norm}")
            _add(f"hola {norm}")

    for fallback in ("génesis", "genesis", "oye génesis", "oye genesis", "hola génesis", "hola genesis"):
        _add(fallback)

    phrases.append("[unk]")
    return json.dumps(phrases, ensure_ascii=False)


class WakeWordSession:
    """Sesión de reconocimiento por conexión WebSocket con cooldown anti-rebote."""

    def __init__(
        self,
        model: Any,
        wake_words: list[str],
        cooldown_seconds: float = DEFAULT_WAKE_COOLDOWN_SECONDS,
    ) -> None:
        grammar_json = build_vosk_grammar(wake_words)
        self._recognizer = vosk.KaldiRecognizer(model, SAMPLE_RATE_HZ, grammar_json)
        if hasattr(self._recognizer, "SetWords"):
            self._recognizer.SetWords(False)
        self._wake_words = wake_words
        self._cooldown_seconds = cooldown_seconds
        self._last_trigger_at: float = 0.0

    def reset(self) -> None:
        try:
            self._recognizer.Reset()
        except Exception:
            pass

    def process_pcm_chunk(self, pcm_bytes: bytes) -> dict[str, str] | None:
        if not pcm_bytes:
            return None

        transcript = ""
        if self._recognizer.AcceptWaveform(pcm_bytes):
            raw = self._recognizer.Result()
            try:
                transcript = str(json.loads(raw).get("text", "")).strip()
            except ValueError:
                transcript = ""
        else:
            raw = self._recognizer.PartialResult()
            try:
                transcript = str(json.loads(raw).get("partial", "")).strip()
            except ValueError:
                transcript = ""

        # Limpiar tokens [unk] que Vosk emite cuando escucha habla fuera de gramática
        cleaned_transcript = re.sub(r"\[unk\]", " ", transcript, flags=re.IGNORECASE).strip()
        cleaned_transcript = re.sub(r"\s+", " ", cleaned_transcript)
        if not cleaned_transcript:
            return None

        logger.debug("Vosk wake transcript: %r", cleaned_transcript)

        if not matches_wake_word(cleaned_transcript, self._wake_words):
            return None

        now = time.monotonic()
        if (now - self._last_trigger_at) < self._cooldown_seconds:
            return None

        self._last_trigger_at = now
        self.reset()
        primary_keyword = self._wake_words[0] if self._wake_words else "génesis"
        logger.info(
            "Wake word detectada ('%s') en transcripción: %r",
            primary_keyword,
            cleaned_transcript,
        )
        return {
            "keyword": primary_keyword,
            "transcript": cleaned_transcript,
        }


class VoskWakeWordAdapter:
    """Adaptador offline de wake word basado en Vosk con carga perezosa y degradación limpia."""

    def __init__(
        self,
        model_path: str | None = None,
        wake_words: list[str] | None = None,
        cooldown_seconds: float = DEFAULT_WAKE_COOLDOWN_SECONDS,
    ) -> None:
        self._model_path = Path(
            model_path if model_path is not None else settings.VOSK_MODEL_PATH
        )
        self._wake_words = (
            list(wake_words)
            if wake_words is not None
            else (settings.wake_words_list or ["génesis", "genesis", "jenesis"])
        )
        self._cooldown_seconds = cooldown_seconds
        self._model: Any = None
        self._initialized = False
        self._available = False

    def _ensure_loaded(self) -> None:
        if self._initialized:
            return
        self._initialized = True

        if vosk is None:
            logger.warning(
                "Vosk no está instalado. Wake word offline desactivado; instala 'vosk' para habilitar /ws/wake."
            )
            self._available = False
            return

        if not self._model_path.exists() or not self._model_path.is_dir():
            logger.warning(
                "Modelo Vosk no encontrado en '%s'. Descarga 'vosk-model-small-es-0.42' "
                "desde https://alphacephei.com/vosk/models/vosk-model-small-es-0.42.zip "
                "y descomprímelo en 'models/' para activar /ws/wake.",
                self._model_path,
            )
            self._available = False
            return

        try:
            vosk.SetLogLevel(-1)
            self._model = vosk.Model(str(self._model_path))
            self._available = True
            logger.info("Modelo Vosk cargado correctamente desde '%s'.", self._model_path)
        except Exception as exc:
            logger.warning(
                "No se pudo cargar el modelo Vosk desde '%s': %s",
                self._model_path,
                exc,
            )
            self._model = None
            self._available = False

    @property
    def is_available(self) -> bool:
        self._ensure_loaded()
        return self._available

    @property
    def wake_words(self) -> list[str]:
        return list(self._wake_words)

    def create_session(self) -> WakeWordSession | None:
        self._ensure_loaded()
        if not self._available or self._model is None:
            return None
        return WakeWordSession(
            model=self._model,
            wake_words=self._wake_words,
            cooldown_seconds=self._cooldown_seconds,
        )


_default_wake_adapter: VoskWakeWordAdapter | None = None


def get_wake_word_adapter() -> VoskWakeWordAdapter:
    global _default_wake_adapter
    if _default_wake_adapter is None:
        _default_wake_adapter = VoskWakeWordAdapter()
    return _default_wake_adapter
