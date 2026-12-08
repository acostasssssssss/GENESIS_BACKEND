from __future__ import annotations

import base64
import io
import os
from pathlib import Path
import tempfile
from typing import Any
import unittest
from unittest.mock import patch

import httpx
from PIL import Image

from app.application.services.skill_router import select_tools_with_groups
from app.domain.ports.skills import SkillContext, SkillDefinition
from app.infrastructure.skills.registry import build_default_registry
from app.infrastructure.tools import screen_vision_tools
from app.infrastructure.tools.screen_vision_tools import (
    ScreenCaptureAndAnalyzeSkill,
    analyze_screen_image,
    capture_screen_jpeg_base64,
)


class _FakeShot:
    def __init__(self, width: int, height: int) -> None:
        img = Image.new("RGB", (width, height), color=(24, 64, 128))
        self.size = img.size
        self.rgb = img.tobytes()


class _FakeMSS:
    def __init__(self, width: int = 2560, height: int = 1440, physical_count: int = 1) -> None:
        self._width = width
        self._height = height
        self.monitors = [{"left": 0, "top": 0, "width": width, "height": height}]
        for idx in range(physical_count):
            self.monitors.append(
                {"left": idx * width, "top": 0, "width": width, "height": height}
            )
        self.grabbed_monitors: list[dict[str, int]] = []

    def __enter__(self) -> _FakeMSS:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None

    def grab(self, monitor: dict[str, int]) -> _FakeShot:
        self.grabbed_monitors.append(monitor)
        return _FakeShot(self._width, self._height)


class _FakeResponse:
    def __init__(self, status_code: int, json_body: dict[str, Any] | None = None, text: str = "") -> None:
        self.status_code = status_code
        self._json_body = json_body
        self.text = text

    def json(self) -> dict[str, Any]:
        if self._json_body is None:
            raise ValueError("No JSON body")
        return self._json_body


class TestScreenVisionSkill(unittest.IsolatedAsyncioTestCase):
    def test_capture_screen_resizes_2560x1440_to_max_width_jpeg_in_memory_without_files(
        self,
    ) -> None:
        fake_mss = _FakeMSS(width=2560, height=1440, physical_count=1)
        prev_cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            try:
                with patch.object(screen_vision_tools.mss, "mss", return_value=fake_mss):
                    shot = capture_screen_jpeg_base64(monitor=1, max_width=1280, quality=80)
                files_created = list(Path(tmp).iterdir())
            finally:
                os.chdir(prev_cwd)

        self.assertEqual(files_created, [])
        self.assertEqual(shot["width"], 1280)
        self.assertEqual(shot["height"], 720)
        self.assertEqual(shot["monitor"], 1)
        self.assertEqual(shot["warning"], "")
        self.assertGreater(shot["size_kb"], 0)

        raw_bytes = base64.b64decode(shot["base64"])
        decoded = Image.open(io.BytesIO(raw_bytes))
        self.assertEqual(decoded.format, "JPEG")
        self.assertEqual(decoded.size, (1280, 720))

    def test_capture_screen_out_of_range_monitor_falls_back_with_warning(self) -> None:
        fake_mss = _FakeMSS(width=1920, height=1080, physical_count=1)
        with patch.object(screen_vision_tools.mss, "mss", return_value=fake_mss):
            shot = capture_screen_jpeg_base64(monitor=3, max_width=1280, quality=80)

        self.assertEqual(shot["monitor"], 1)
        self.assertEqual(shot["physical_monitors"], 1)
        self.assertIn("monitor 3 no existe", shot["warning"].lower())
        self.assertIn("1 monitor", shot["warning"].lower())

    async def test_screen_capture_and_analyze_builds_multimodal_payload_and_returns_analysis(
        self,
    ) -> None:
        captured_request: dict[str, Any] = {}

        class _FakeAsyncClient:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            async def __aenter__(self) -> _FakeAsyncClient:
                return self

            async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
                return None

            async def post(self, url: str, json: dict[str, Any], headers: dict[str, str]) -> _FakeResponse:
                captured_request["url"] = url
                captured_request["json"] = json
                captured_request["headers"] = headers
                return _FakeResponse(
                    200,
                    {
                        "choices": [
                            {
                                "message": {
                                    "content": "En la terminal se ve un error de importación en app/main.py."
                                }
                            }
                        ]
                    },
                )

        fake_shot = {
            "base64": "ZmFrZV9qcGVnX2J5dGVz",
            "width": 1280,
            "height": 720,
            "size_kb": 42.5,
            "monitor": 1,
            "physical_monitors": 1,
            "warning": "",
        }
        skill = ScreenCaptureAndAnalyzeSkill()
        ctx = SkillContext(session_id="s-vision")

        with (
            patch.object(screen_vision_tools, "capture_screen_jpeg_base64", return_value=fake_shot),
            patch.object(screen_vision_tools.httpx, "AsyncClient", _FakeAsyncClient),
            patch.object(screen_vision_tools.settings, "VISION_BASE_URL", "https://api.groq.com/openai/v1"),
            patch.object(screen_vision_tools.settings, "VISION_API_KEY", ""),
            patch.object(screen_vision_tools.settings, "GROQ_API_KEY", "gsk_test_key"),
            patch.object(screen_vision_tools.settings, "VISION_MODEL", "qwen/qwen3.8-27b"),
        ):
            res = await skill.execute(ctx, question="¿Qué error sale en la terminal?", monitor=1)

        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["resolution"], "1280x720")
        self.assertIn("error de importación", res["analysis"])
        self.assertEqual(captured_request["url"], "https://api.groq.com/openai/v1/chat/completions")
        self.assertEqual(captured_request["json"]["model"], "qwen/qwen3.8-27b")
        user_content = captured_request["json"]["messages"][1]["content"]
        self.assertEqual(user_content[0]["type"], "text")
        self.assertEqual(user_content[0]["text"], "¿Qué error sale en la terminal?")
        self.assertEqual(user_content[1]["type"], "image_url")
        self.assertEqual(
            user_content[1]["image_url"]["url"],
            "data:image/jpeg;base64,ZmFrZV9qcGVnX2J5dGVz",
        )

    async def test_analyze_screen_image_handles_429_404_timeout_and_missing_key(
        self,
    ) -> None:
        # 1. Falta API key
        res_no_key = await analyze_screen_image("abc", api_key="")
        self.assertIn("error", res_no_key)
        self.assertIn("clave api", res_no_key["error"].lower())

        # 2. HTTP 429
        class _Client429:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            async def __aenter__(self) -> _Client429:
                return self

            async def __aexit__(self, *args: Any) -> None:
                return None

            async def post(self, *args: Any, **kwargs: Any) -> _FakeResponse:
                return _FakeResponse(429, {"error": {"message": "Rate limit"}})

        with patch.object(screen_vision_tools.httpx, "AsyncClient", _Client429):
            res_429 = await analyze_screen_image("abc", api_key="k", model="qwen/qwen3.8-27b")
        self.assertIn("429", res_429["error"])

        # 3. HTTP 404 (debe mencionar VISION_MODEL)
        class _Client404(_Client429):
            async def post(self, *args: Any, **kwargs: Any) -> _FakeResponse:
                return _FakeResponse(404, {"error": {"message": "Model not found"}})

        with patch.object(screen_vision_tools.httpx, "AsyncClient", _Client404):
            res_404 = await analyze_screen_image("abc", api_key="k", model="qwen/qwen3.8-27b")
        self.assertIn("VISION_MODEL", res_404["error"])
        self.assertIn("qwen/qwen3.8-27b", res_404["error"])

        # 4. Timeout
        class _ClientTimeout(_Client429):
            async def post(self, *args: Any, **kwargs: Any) -> _FakeResponse:
                raise httpx.ReadTimeout("timed out")

        with patch.object(screen_vision_tools.httpx, "AsyncClient", _ClientTimeout):
            res_to = await analyze_screen_image("abc", api_key="k", timeout_seconds=10)
        self.assertIn("tiempo límite", res_to["error"].lower())

    def test_skill_router_and_registry_for_screen_vision(self) -> None:
        tools = [
            SkillDefinition(name=n, description=n, parameters_schema={"type": "object"})
            for n in (
                "save_memory_fact",
                "get_system_info",
                "web_search",
                "mcp_gmail_search_emails",
                "screen_capture_and_analyze",
            )
        ]

        selected_visual, groups_visual = select_tools_with_groups(
            user_message="mira mi pantalla y dime qué error sale",
            recent_messages=[],
            all_tools=tools,
        )
        self.assertIn("screen_vision", groups_visual)
        self.assertIn("screen_capture_and_analyze", {t.name for t in selected_visual})

        for non_visual in ("qué hora es", "revisa mis correos"):
            selected_other, groups_other = select_tools_with_groups(
                user_message=non_visual,
                recent_messages=[],
                all_tools=tools,
            )
            self.assertNotIn("screen_vision", groups_other)
            self.assertNotIn("screen_capture_and_analyze", {t.name for t in selected_other})

        local_registry = build_default_registry("local")
        cloud_registry = build_default_registry("cloud")
        self.assertIn("screen_capture_and_analyze", local_registry.list_names())
        self.assertNotIn("screen_capture_and_analyze", cloud_registry.list_names())


if __name__ == "__main__":
    unittest.main(verbosity=2)
