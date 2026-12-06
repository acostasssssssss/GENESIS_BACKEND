from __future__ import annotations

import asyncio
import unittest
from unittest.mock import patch

import httpx

from app.infrastructure.config.settings import settings
from app.infrastructure.voice import groq_whisper_service
from app.main import app

FAKE_SECRET = "gsk_super_secret_test_key_12345"
_REAL_ASYNC_CLIENT = httpx.AsyncClient


class _MockGroqAsyncClient:
    """Reemplaza httpx.AsyncClient solo dentro de groq_whisper_service."""

    def __init__(
        self,
        *,
        status_code: int = 200,
        json_body: dict | None = None,
        text_body: str = "",
        raise_exc: Exception | None = None,
        captured: dict | None = None,
    ) -> None:
        self._status_code = status_code
        self._json_body = json_body
        self._text_body = text_body
        self._raise_exc = raise_exc
        self._captured = captured

    async def __aenter__(self) -> _MockGroqAsyncClient:
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        return None

    async def post(self, url: str, *, headers=None, files=None, data=None) -> httpx.Response:
        if self._captured is not None:
            self._captured["url"] = url
            self._captured["headers"] = headers
            self._captured["files"] = files
            self._captured["data"] = data
        if self._raise_exc is not None:
            raise self._raise_exc
        request = httpx.Request("POST", url)
        if self._json_body is not None:
            return httpx.Response(self._status_code, json=self._json_body, request=request)
        return httpx.Response(self._status_code, text=self._text_body, request=request)


class TestVoiceTranscribeEndpoint(unittest.TestCase):
    def _post_transcribe(
        self,
        *,
        files: dict,
        data: dict | None = None,
        headers: dict | None = None,
    ) -> httpx.Response:
        async def _run() -> httpx.Response:
            transport = httpx.ASGITransport(app=app)
            async with _REAL_ASYNC_CLIENT(
                transport=transport,
                base_url="http://testserver",
            ) as client:
                return await client.post(
                    "/api/voice/transcribe",
                    files=files,
                    data=data,
                    headers=headers,
                )

        return asyncio.run(_run())

    def test_transcribe_success_normalizes_mime_and_uses_whisper_turbo(self) -> None:
        captured: dict = {}

        def _client_factory(*args, **kwargs):
            return _MockGroqAsyncClient(
                status_code=200,
                json_body={"text": "  Hola Génesis, abre Spotify  "},
                captured=captured,
            )

        with (
            patch.object(settings, "GROQ_API_KEY", FAKE_SECRET),
            patch.object(groq_whisper_service.httpx, "AsyncClient", side_effect=_client_factory),
        ):
            response = self._post_transcribe(
                files={"file": ("blob", b"fake-webm-audio-bytes", "audio/webm;codecs=opus")},
                data={"language": "es"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"text": "Hola Génesis, abre Spotify"})
        self.assertEqual(
            captured["url"],
            "https://api.groq.com/openai/v1/audio/transcriptions",
        )
        self.assertEqual(
            captured["headers"],
            {"Authorization": f"Bearer {FAKE_SECRET}"},
        )
        self.assertEqual(
            captured["data"],
            {
                "model": "whisper-large-v3-turbo",
                "language": "es",
                "response_format": "json",
                "temperature": "0",
                "prompt": groq_whisper_service.DEFAULT_WHISPER_PROMPT,
            },
        )
        sent_filename, sent_bytes, sent_mime = captured["files"]["file"]
        self.assertEqual(sent_filename, "recording.webm")
        self.assertEqual(sent_bytes, b"fake-webm-audio-bytes")
        self.assertEqual(sent_mime, "audio/webm")

    def test_transcribe_empty_file_returns_400(self) -> None:
        response = self._post_transcribe(
            files={"file": ("clip.webm", b"", "audio/webm")},
        )
        self.assertEqual(response.status_code, 400)

    def test_transcribe_file_over_10mb_returns_413(self) -> None:
        oversized = b"a" * (10 * 1024 * 1024 + 1)
        response = self._post_transcribe(
            files={"file": ("big.webm", oversized, "audio/webm")},
        )
        self.assertEqual(response.status_code, 413)

    def test_transcribe_unsupported_format_returns_400(self) -> None:
        response = self._post_transcribe(
            files={"file": ("notes.txt", b"hola mundo", "text/plain")},
        )
        self.assertEqual(response.status_code, 400)

    def test_transcribe_missing_groq_api_key_returns_503_without_secrets(self) -> None:
        with patch.object(settings, "GROQ_API_KEY", ""):
            response = self._post_transcribe(
                files={"file": ("clip.wav", b"RIFF....WAVE", "audio/wav")},
            )
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(FAKE_SECRET, response.text)

    def test_transcribe_groq_http_error_returns_502_without_exposing_secret(self) -> None:
        def _client_factory(*args, **kwargs):
            return _MockGroqAsyncClient(
                status_code=500,
                text_body=f"Internal error with {FAKE_SECRET}",
            )

        with (
            patch.object(settings, "GROQ_API_KEY", FAKE_SECRET),
            patch.object(groq_whisper_service.httpx, "AsyncClient", side_effect=_client_factory),
        ):
            response = self._post_transcribe(
                files={"file": ("clip.mp3", b"ID3fakeaudio", "audio/mpeg")},
            )

        self.assertEqual(response.status_code, 502)
        self.assertNotIn(FAKE_SECRET, response.text)

    def test_cors_allows_tauri_and_vite_origins(self) -> None:
        async def _check_origin(origin: str) -> str | None:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://testserver",
            ) as client:
                res = await client.options(
                    "/api/voice/transcribe",
                    headers={
                        "Origin": origin,
                        "Access-Control-Request-Method": "POST",
                    },
                )
                return res.headers.get("access-control-allow-origin")

        for origin in (
            "http://localhost:5173",
            "http://tauri.localhost",
            "tauri://localhost",
        ):
            allowed = asyncio.run(_check_origin(origin))
            self.assertEqual(allowed, origin)


if __name__ == "__main__":
    unittest.main(verbosity=2)
