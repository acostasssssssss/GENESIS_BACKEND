from __future__ import annotations

from typing import Any
import unittest
from unittest.mock import patch

import httpx

from app.domain.ports.tts import AudioSynthesisResult, TTSProviderPort, VoiceOption
from app.infrastructure.tts.elevenlabs_tts_adapter import (
    ElevenLabsTTSAdapter,
    FallbackTTSAdapter,
)


class _FakeFallbackTTS(TTSProviderPort):
    def __init__(self) -> None:
        self.calls: list[str] = []

    @property
    def default_voice(self) -> str:
        return "es-CO-SalomeNeural"

    def list_voices(self) -> list[VoiceOption]:
        return [
            VoiceOption(
                id="es-CO-SalomeNeural",
                label="Salomé",
                locale="es-CO",
                gender="Female",
            )
        ]

    async def synthesize(
        self,
        text: str,
        voice: str | None = None,
        rate: str | None = None,
        pitch: str | None = None,
    ) -> AudioSynthesisResult:
        self.calls.append(text)
        return AudioSynthesisResult(
            audio_bytes=b"ID3_EDGE_FALLBACK_MP3",
            media_type="audio/mpeg",
            voice=voice or self.default_voice,
        )


class _FakeHTTPResponse:
    def __init__(self, status_code: int, content: bytes = b"") -> None:
        self.status_code = status_code
        self.content = content


class TestElevenLabsTTS(unittest.IsolatedAsyncioTestCase):
    async def test_elevenlabs_adapter_sends_headers_payload_clean_text_and_returns_mp3(
        self,
    ) -> None:
        captured: dict[str, Any] = {}

        class _FakeAsyncClient:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                captured["timeout"] = kwargs.get("timeout")

            async def __aenter__(self) -> _FakeAsyncClient:
                return self

            async def __aexit__(self, *args: Any) -> None:
                return None

            async def post(
                self,
                url: str,
                json: dict[str, Any],
                headers: dict[str, str],
            ) -> _FakeHTTPResponse:
                captured["url"] = url
                captured["json"] = json
                captured["headers"] = headers
                return _FakeHTTPResponse(200, b"ID3_ELEVENLABS_MP3_BYTES")

        adapter = ElevenLabsTTSAdapter(
            api_key="xi_test_key_123",
            voice_id="voice_abc_999",
            model_id="eleven_flash_v2_5",
            output_format="mp3_44100_128",
            stability=0.5,
            similarity_boost=0.75,
            style=0.0,
            timeout_seconds=15.0,
        )

        with patch.object(httpx, "AsyncClient", _FakeAsyncClient):
            result = await adapter.synthesize(
                text="# Hola **Carlos**, revisa `main.py`   por favor.",
                voice="es-CO-SalomeNeural",  # voz de Edge del HUD -> debe usar voice_abc_999
            )

        self.assertEqual(result.audio_bytes, b"ID3_ELEVENLABS_MP3_BYTES")
        self.assertEqual(result.media_type, "audio/mpeg")
        self.assertEqual(result.voice, "elevenlabs:voice_abc_999")
        self.assertEqual(
            captured["url"],
            "https://api.elevenlabs.io/v1/text-to-speech/voice_abc_999?output_format=mp3_44100_128",
        )
        self.assertEqual(captured["headers"]["xi-api-key"], "xi_test_key_123")
        self.assertEqual(captured["headers"]["Accept"], "audio/mpeg")
        self.assertEqual(captured["json"]["model_id"], "eleven_flash_v2_5")
        self.assertEqual(
            captured["json"]["text"],
            "Hola Carlos, revisa main.py por favor.",
        )
        self.assertEqual(
            captured["json"]["voice_settings"],
            {"stability": 0.5, "similarity_boost": 0.75, "style": 0.0},
        )

    async def test_fallback_on_401_429_and_timeout_when_fallback_enabled(self) -> None:
        scenarios: list[tuple[str, Any]] = [
            ("401", _FakeHTTPResponse(401)),
            ("429", _FakeHTTPResponse(429)),
            ("timeout", httpx.ReadTimeout("timed out")),
        ]

        for label, outcome in scenarios:
            fallback = _FakeFallbackTTS()
            primary = ElevenLabsTTSAdapter(
                api_key="xi_test_key",
                voice_id="voice_abc",
            )
            hybrid = FallbackTTSAdapter(
                primary=primary,
                fallback=fallback,
                provider="elevenlabs",
                fallback_enabled=True,
            )

            class _FailingClient:
                def __init__(self, *args: Any, **kwargs: Any) -> None:
                    pass

                async def __aenter__(self) -> _FailingClient:
                    return self

                async def __aexit__(self, *args: Any) -> None:
                    return None

                async def post(self, *args: Any, **kwargs: Any) -> _FakeHTTPResponse:
                    if isinstance(outcome, Exception):
                        raise outcome
                    return outcome

            with patch.object(httpx, "AsyncClient", _FailingClient):
                res = await hybrid.synthesize("Prueba de respaldo", voice="es-CO-SalomeNeural")

            self.assertEqual(res.audio_bytes, b"ID3_EDGE_FALLBACK_MP3", msg=label)
            self.assertEqual(res.media_type, "audio/mpeg", msg=label)
            self.assertEqual(len(fallback.calls), 1, msg=label)

    async def test_empty_api_key_with_elevenlabs_provider_degrades_cleanly_to_fallback(
        self,
    ) -> None:
        fallback = _FakeFallbackTTS()
        primary = ElevenLabsTTSAdapter(api_key="", voice_id="voice_abc")
        hybrid = FallbackTTSAdapter(
            primary=primary,
            fallback=fallback,
            provider="elevenlabs",
            fallback_enabled=True,
        )

        with patch.object(httpx, "AsyncClient") as mock_http:
            res = await hybrid.synthesize("Hola Génesis")

        mock_http.assert_not_called()
        self.assertEqual(res.audio_bytes, b"ID3_EDGE_FALLBACK_MP3")
        self.assertEqual(len(fallback.calls), 1)

    async def test_edge_provider_never_invokes_elevenlabs(self) -> None:
        fallback = _FakeFallbackTTS()
        primary = ElevenLabsTTSAdapter(api_key="xi_real", voice_id="voice_abc")
        hybrid = FallbackTTSAdapter(
            primary=primary,
            fallback=fallback,
            provider="edge",
            fallback_enabled=True,
        )

        with patch.object(httpx, "AsyncClient") as mock_http:
            res = await hybrid.synthesize("Hola en modo edge")

        mock_http.assert_not_called()
        self.assertEqual(res.audio_bytes, b"ID3_EDGE_FALLBACK_MP3")
        self.assertEqual(len(fallback.calls), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
