import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient
import httpx

from app.infrastructure.config.settings import Settings
from app.infrastructure.runtime.keep_alive import keep_alive_loop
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


if __name__ == "__main__":
    unittest.main()
