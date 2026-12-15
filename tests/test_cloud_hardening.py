import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient
import httpx

from app.application.services.skill_router import select_tools_for_turn
from app.domain.ports.skills import SkillContext, SkillDefinition
from app.infrastructure.config.prompts import build_genesis_system_prompt
from app.infrastructure.config.settings import Settings
from app.infrastructure.llm.openai_compatible_adapter import (
    OpenAICompatibleLLMAdapter,
)
from app.infrastructure.runtime.keep_alive import keep_alive_loop
from app.infrastructure.skills.web_search_skill import WebSearchSkill
from app.main import create_app


def _make_settings(**overrides) -> Settings:
    defaults = {
        "GENESIS_MODE": "local",
        "DATABASE_URL": "",
        "MCP_ENABLED": False,
        "DOCS_USERNAME": None,
        "DOCS_PASSWORD": None,
        "KEEP_ALIVE_ENABLED": False,
        "KEEP_ALIVE_URL": None,
        "KEEP_ALIVE_INTERVAL_MINUTES": 13,
    }
    defaults.update(overrides)
    return Settings(_env_file=None, **defaults)


class TestDocsProtectionAndHealth(unittest.TestCase):
    def test_docs_protected_with_basic_auth(self) -> None:
        cfg = _make_settings(
            GENESIS_MODE="cloud",
            DOCS_USERNAME="genesis_admin",
            DOCS_PASSWORD="test_password_123",
        )
        client = TestClient(create_app(cfg))

        for path in ("/docs", "/redoc", "/openapi.json"):
            with self.subTest(case="no_credentials", path=path):
                resp = client.get(path)
                self.assertEqual(resp.status_code, 401)
                self.assertIn("Basic", resp.headers.get("www-authenticate", ""))

            with self.subTest(case="wrong_password", path=path):
                resp = client.get(path, auth=("genesis_admin", "wrong_pass"))
                self.assertEqual(resp.status_code, 401)
                self.assertIn("Basic", resp.headers.get("www-authenticate", ""))

            with self.subTest(case="wrong_username", path=path):
                resp = client.get(path, auth=("other_user", "test_password_123"))
                self.assertEqual(resp.status_code, 401)
                self.assertIn("Basic", resp.headers.get("www-authenticate", ""))

            with self.subTest(case="valid_credentials", path=path):
                resp = client.get(path, auth=("genesis_admin", "test_password_123"))
                self.assertEqual(resp.status_code, 200)
                if path == "/openapi.json":
                    payload = resp.json()
                    self.assertIn("openapi", payload)
                    self.assertIn("paths", payload)

    def test_cloud_mode_without_credentials_disables_docs(self) -> None:
        cfg = _make_settings(
            GENESIS_MODE="cloud",
            DOCS_USERNAME=None,
            DOCS_PASSWORD=None,
        )
        client = TestClient(create_app(cfg))

        for path in ("/docs", "/redoc", "/openapi.json"):
            with self.subTest(path=path):
                resp = client.get(path)
                self.assertEqual(resp.status_code, 404)

    def test_local_mode_without_credentials_keeps_docs_open(self) -> None:
        cfg = _make_settings(
            GENESIS_MODE="local",
            DOCS_USERNAME=None,
            DOCS_PASSWORD=None,
        )
        client = TestClient(create_app(cfg))

        resp = client.get("/docs")
        self.assertEqual(resp.status_code, 200)

    def test_health_endpoint_returns_200_valid_json_without_auth(self) -> None:
        cfg = _make_settings(
            GENESIS_MODE="cloud",
            DOCS_USERNAME="genesis_admin",
            DOCS_PASSWORD="test_password_123",
        )
        client = TestClient(create_app(cfg))

        resp = client.get("/health")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data.get("status"), "online")
        self.assertIn("service", data)
        self.assertIn("timestamp", data)


class TestKeepAlive(unittest.IsolatedAsyncioTestCase):
    async def test_keep_alive_calls_health_and_survives_request_error(self) -> None:
        called_urls: list[str] = []
        sleep_durations: list[int] = []

        async def fake_get(url: str):
            called_urls.append(url)
            if len(called_urls) == 1:
                raise httpx.RequestError("transient network error")
            response = MagicMock()
            response.status_code = 200
            return response

        fake_client = MagicMock()
        fake_client.get = AsyncMock(side_effect=fake_get)
        fake_client.__aenter__ = AsyncMock(return_value=fake_client)
        fake_client.__aexit__ = AsyncMock(return_value=False)

        async def fake_sleep(seconds: int):
            sleep_durations.append(seconds)
            if len(sleep_durations) > 2:
                raise asyncio.CancelledError()

        with (
            patch(
                "app.infrastructure.runtime.keep_alive.httpx.AsyncClient",
                return_value=fake_client,
            ),
            patch(
                "app.infrastructure.runtime.keep_alive.asyncio.sleep",
                side_effect=fake_sleep,
            ),
        ):
            with self.assertRaises(asyncio.CancelledError):
                await keep_alive_loop("https://example.onrender.com/", interval_minutes=13)

        self.assertEqual(
            called_urls,
            [
                "https://example.onrender.com/health",
                "https://example.onrender.com/health",
            ],
        )
        self.assertEqual(sleep_durations[:2], [13 * 60, 13 * 60])

    async def test_keep_alive_enforces_minimum_one_minute_interval(self) -> None:
        sleep_durations: list[int] = []

        async def fake_sleep(seconds: int):
            sleep_durations.append(seconds)
            raise asyncio.CancelledError()

        with patch(
            "app.infrastructure.runtime.keep_alive.asyncio.sleep",
            side_effect=fake_sleep,
        ):
            with self.assertRaises(asyncio.CancelledError):
                await keep_alive_loop("https://example.onrender.com", interval_minutes=0)

        self.assertEqual(sleep_durations, [60])

    async def test_lifespan_does_not_start_keep_alive_when_disabled_or_empty_url(self) -> None:
        for cfg in (
            _make_settings(KEEP_ALIVE_ENABLED=False, KEEP_ALIVE_URL="https://example.onrender.com"),
            _make_settings(KEEP_ALIVE_ENABLED=True, KEEP_ALIVE_URL=""),
            _make_settings(KEEP_ALIVE_ENABLED=True, KEEP_ALIVE_URL="   "),
        ):
            with (
                patch("app.main.mcp_bridge.startup", new=AsyncMock(return_value=[])),
                patch("app.main.mcp_bridge.shutdown", new=AsyncMock()),
                patch("app.main.keep_alive_loop", new=AsyncMock()) as mock_loop,
            ):
                app = create_app(cfg)
                async with app.router.lifespan_context(app):
                    await asyncio.sleep(0)
                mock_loop.assert_not_called()

    async def test_lifespan_starts_and_cancels_keep_alive_cleanly(self) -> None:
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def fake_keep_alive(base_url: str, interval_minutes: int):
            self.assertEqual(base_url, "https://example.onrender.com")
            self.assertEqual(interval_minutes, 13)
            started.set()
            try:
                await asyncio.sleep(3600)
            except asyncio.CancelledError:
                cancelled.set()
                raise

        cfg = _make_settings(
            KEEP_ALIVE_ENABLED=True,
            KEEP_ALIVE_URL="https://example.onrender.com",
            KEEP_ALIVE_INTERVAL_MINUTES=13,
        )

        with (
            patch("app.main.mcp_bridge.startup", new=AsyncMock(return_value=[])),
            patch("app.main.mcp_bridge.shutdown", new=AsyncMock()),
            patch("app.main.keep_alive_loop", side_effect=fake_keep_alive),
        ):
            app = create_app(cfg)
            async with app.router.lifespan_context(app):
                await asyncio.wait_for(started.wait(), timeout=2.0)

        self.assertTrue(cancelled.is_set())


class TestCloudSkillRouterWebSearchAndPrompts(unittest.IsolatedAsyncioTestCase):
    def test_skill_router_in_cloud_always_keeps_web_search_for_web_and_phantom_prompts(self) -> None:
        cloud_tools = [
            SkillDefinition(name=n, description=n, parameters_schema={"type": "object"})
            for n in (
                "get_system_info",
                "save_memory_fact",
                "delete_memory_fact",
                "web_search",
            )
        ]
        prompts = (
            "averiguame los links de paginas sobre inversiones de riesgo para mi proyecto",
            "revisa esta pagina web",
            "que dice sobre un error en github",
            "busca noticias en internet",
            "revisa mis correos y dime el dolar hoy",
            "abre cmd o lee el archivo README.md",
        )
        for prompt in prompts:
            with self.subTest(prompt=prompt):
                selected = select_tools_for_turn(
                    user_message=prompt,
                    recent_messages=[],
                    all_tools=cloud_tools,
                )
                selected_names = {t.name for t in selected}
                self.assertIn("web_search", selected_names)

    async def test_web_search_duckduckgo_detects_antibot_202_and_anomaly_modal(self) -> None:
        skill = WebSearchSkill()
        ctx = SkillContext(session_id="s-cloud", channel="web")

        cases = (
            (202, "<html><body>Please verify you are human</body></html>"),
            (200, '<html><body><div class="anomaly-modal">Challenge</div></body></html>'),
        )
        for status_code, html_body in cases:
            with self.subTest(status_code=status_code):
                fake_response = MagicMock()
                fake_response.status_code = status_code
                fake_response.text = html_body
                fake_response.raise_for_status = MagicMock()

                fake_client = MagicMock()
                fake_client.post = AsyncMock(return_value=fake_response)
                fake_client.__aenter__ = AsyncMock(return_value=fake_client)
                fake_client.__aexit__ = AsyncMock(return_value=False)

                with (
                    patch(
                        "app.infrastructure.skills.web_search_skill.httpx.AsyncClient",
                        return_value=fake_client,
                    ),
                    patch(
                        "app.infrastructure.skills.web_search_skill.settings.TAVILY_API_KEY",
                        "",
                    ),
                    self.assertLogs(
                        "app.infrastructure.skills.web_search_skill",
                        level="WARNING",
                    ) as captured_logs,
                ):
                    result = await skill.execute(ctx, query="noticias tecnologia")

                self.assertIn("error", result)
                self.assertIn("TAVILY_API_KEY", result["error"])
                self.assertEqual(result.get("results"), [])
                self.assertTrue(
                    any("TAVILY_API_KEY" in line for line in captured_logs.output)
                )

    def test_system_prompt_cloud_mode_omits_local_tools_and_declares_web_search(self) -> None:
        cloud_prompt = build_genesis_system_prompt(genesis_mode="cloud")

        forbidden_tokens = (
            "Brave",
            "Chrome",
            "Edge",
            "open_application",
            "read_local_file",
            "dev_run_cli_agent",
            "screen_capture_and_analyze",
            "mcp_gmail_search_emails",
            "mcp_github_",
        )
        for token in forbidden_tokens:
            with self.subTest(forbidden=token):
                self.assertNotIn(token, cloud_prompt)

        self.assertIn("web_search", cloud_prompt)
        self.assertIn("modo nube", cloud_prompt.lower())
        self.assertIn("sin acceso al pc local", cloud_prompt.lower())

    def test_system_prompt_local_mode_preserves_local_instructions(self) -> None:
        local_prompt = build_genesis_system_prompt(genesis_mode="local")
        for expected in (
            "web_search",
            "Brave",
            "open_application",
            "read_local_file",
            "dev_run_cli_agent",
            "screen_capture_and_analyze",
            "mcp_gmail_search_emails",
            "mcp_github_",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, local_prompt)

    def test_llm_adapter_build_system_instruction_follows_genesis_mode(self) -> None:
        with patch(
            "app.infrastructure.llm.openai_compatible_adapter.settings.GENESIS_MODE",
            "cloud",
        ):
            instruction = OpenAICompatibleLLMAdapter.build_system_instruction()
        self.assertIn("web_search", instruction)
        self.assertNotIn("open_application", instruction)
        self.assertNotIn("Brave", instruction)


if __name__ == "__main__":
    unittest.main()
