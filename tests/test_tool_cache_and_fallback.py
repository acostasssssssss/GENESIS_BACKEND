from __future__ import annotations

from dataclasses import dataclass
from typing import Any
import unittest
from unittest.mock import patch

import httpx

from app.application.dto.chat_dto import ProcessChatInput
from app.application.use_cases.process_chat import (
    GMAIL_MAX_OUTPUT_CHARS,
    GMAIL_TRUNCATION_SUFFIX,
    ProcessChatUseCase,
    clear_gmail_read_cache,
)
from app.domain.entities.conversation import ConversationSessionEntity, MessageEntity
from app.domain.entities.memory import MemoryFactEntity
from app.domain.exceptions import LLMProviderError
from app.domain.ports.llm import LLMReply
from app.domain.ports.skills import BaseSkillPort, SkillContext, SkillRegistryPort
from app.infrastructure.config.settings import Settings, settings
from app.infrastructure.llm import openai_compatible_adapter
from app.infrastructure.llm.fallback_adapter import FallbackLLMProvider
from app.infrastructure.llm.gemini_adapter import GeminiLLMAdapter
from app.infrastructure.llm.openai_compatible_adapter import OpenAICompatibleLLMAdapter
from app.presentation.api.dependencies import get_llm_provider


class _FakeConversationRepo:
    def __init__(self) -> None:
        self.messages: list[MessageEntity] = []

    async def get_or_create_session(
        self,
        session_id: str | None = None,
        channel: str = "web",
    ) -> ConversationSessionEntity:
        return ConversationSessionEntity(
            id=session_id or "sess-cache",
            channel=channel,
            created_at="2026-01-01T00:00:00Z",
        )

    async def get_recent_messages(
        self,
        session_id: str,
        limit: int = 20,
    ) -> list[MessageEntity]:
        return list(self.messages[-limit:])

    async def save_message(
        self,
        session_id: str,
        role: str,
        content: str,
        model: str | None = None,
    ) -> MessageEntity:
        msg = MessageEntity(
            id=f"m-{len(self.messages) + 1}",
            session_id=session_id,
            role=role,
            content=content,
            model=model,
            created_at="2026-01-01T00:00:00Z",
        )
        self.messages.append(msg)
        return msg


class _FakeMemoryRepo:
    async def get_active_facts(self, limit: int = 20) -> list[MemoryFactEntity]:
        return []


class _RecordingSkillRegistry(SkillRegistryPort):
    def __init__(self, payload: dict[str, Any] | None = None) -> None:
        self.executed: list[tuple[str, dict[str, Any]]] = []
        self._payload = payload or {"ok": True}

    def register(self, skill: BaseSkillPort) -> None:
        pass

    def get(self, name: str) -> BaseSkillPort | None:
        return None

    def list_definitions(self) -> list[dict[str, Any]]:
        return []

    def list_names(self) -> list[str]:
        return []

    async def execute(
        self,
        name: str,
        context: SkillContext,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        self.executed.append((name, dict(arguments)))
        return dict(self._payload)


@dataclass
class _MultiCallLLMProvider:
    calls: list[tuple[str, dict[str, Any]]]
    results: list[dict[str, Any]]

    async def generate_reply(
        self,
        messages: list[dict[str, str]],
        memory_context: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        tool_executor: Any = None,
        on_event: Any = None,
    ) -> LLMReply:
        for tool_name, args in self.calls:
            res = await tool_executor(tool_name, args)
            self.results.append(res)
        return LLMReply(text="Listo.", model="fake-llm", tools_used=[])


class TestToolCacheAndGroqFallback(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        clear_gmail_read_cache()

    async def test_gmail_read_email_uses_cache_and_truncates_long_body(self) -> None:
        long_body = "A" * (GMAIL_MAX_OUTPUT_CHARS + 1200)
        registry = _RecordingSkillRegistry(
            payload={"subject": "Factura", "body": long_body}
        )
        results: list[dict[str, Any]] = []
        llm = _MultiCallLLMProvider(
            calls=[
                ("mcp_gmail_read_email", {"messageId": "msg-42", "format": "full"}),
                ("mcp_gmail_read_email", {"format": "full", "messageId": "msg-42"}),
            ],
            results=results,
        )
        use_case = ProcessChatUseCase(
            conversation_repo=_FakeConversationRepo(),
            memory_repo=_FakeMemoryRepo(),
            llm_provider=llm,
            skill_registry=registry,
        )

        await use_case.execute(
            ProcessChatInput(message="Lee el correo", session_id="sess-read-cache")
        )

        # La tool real solo se ejecutó 1 vez pese a invocarse 2 veces con mismos args
        self.assertEqual(len(registry.executed), 1)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0], results[1])
        self.assertLessEqual(len(results[0]["body"]), GMAIL_MAX_OUTPUT_CHARS)
        self.assertTrue(results[0]["body"].endswith(GMAIL_TRUNCATION_SUFFIX))

    async def test_gmail_send_and_draft_are_never_cached(self) -> None:
        registry = _RecordingSkillRegistry(payload={"ok": True, "id": "sent-1"})
        results: list[dict[str, Any]] = []
        llm = _MultiCallLLMProvider(
            calls=[
                (
                    "mcp_gmail_draft_email",
                    {"to": "carlos@gmail.com", "subject": "Hola", "body": "1"},
                ),
                (
                    "mcp_gmail_draft_email",
                    {"to": "carlos@gmail.com", "subject": "Hola", "body": "1"},
                ),
                (
                    "mcp_gmail_send_email",
                    {"to": "carlos@gmail.com", "subject": "Hola", "body": "1"},
                ),
                (
                    "mcp_gmail_send_email",
                    {"to": "carlos@gmail.com", "subject": "Hola", "body": "1"},
                ),
            ],
            results=results,
        )
        use_case = ProcessChatUseCase(
            conversation_repo=_FakeConversationRepo(),
            memory_repo=_FakeMemoryRepo(),
            llm_provider=llm,
            skill_registry=registry,
            confirmation_store=None,
        )

        await use_case.execute(
            ProcessChatInput(message="Redacta y envía", session_id="sess-no-cache")
        )

        self.assertEqual(len(registry.executed), 4)

    def test_invalid_qwen_model_not_in_groq_configuration(self) -> None:
        default_settings = Settings(_env_file=None)
        self.assertNotIn("qwen/qwen3.8-27bs", default_settings.groq_model_chain)
        self.assertNotIn("qwen/qwen3.8-27bs", settings.groq_model_chain)

    async def test_groq_adapter_does_not_retry_429_exhausted_model_in_same_request(
        self,
    ) -> None:
        attempted_models: list[str] = []

        class _FakeAsyncClient:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            async def __aenter__(self) -> _FakeAsyncClient:
                return self

            async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
                return None

            async def post(
                self,
                url: str,
                *,
                headers: dict[str, str] | None = None,
                json: dict[str, Any] | None = None,
            ) -> httpx.Response:
                model = str((json or {}).get("model") or "")
                attempted_models.append(model)
                req = httpx.Request("POST", url)

                # Ronda 1: 120b devuelve 429 -> 20b responde con tool_call
                if len(attempted_models) == 1:
                    return httpx.Response(429, text="rate limit", request=req)
                if len(attempted_models) == 2:
                    return httpx.Response(
                        200,
                        json={
                            "model": "openai/gpt-oss-20b",
                            "choices": [
                                {
                                    "message": {
                                        "content": None,
                                        "tool_calls": [
                                            {
                                                "id": "call_1",
                                                "function": {
                                                    "name": "dummy_tool",
                                                    "arguments": "{}",
                                                },
                                            }
                                        ],
                                    }
                                }
                            ],
                        },
                        request=req,
                    )
                # Ronda 2: 20b devuelve 429 -> debe saltar 120b e ir directo a llama-3.3-70b-versatile
                if len(attempted_models) == 3:
                    return httpx.Response(429, text="rate limit", request=req)
                return httpx.Response(
                    200,
                    json={
                        "model": model,
                        "choices": [{"message": {"content": "Respuesta final"}}],
                    },
                    request=req,
                )

        adapter = OpenAICompatibleLLMAdapter(
            api_key="gsk_fake_test_key",
            model="openai/gpt-oss-120b",
            fallback_models=["openai/gpt-oss-20b", "llama-3.3-70b-versatile"],
        )

        async def _dummy_executor(name: str, args: dict[str, Any]) -> dict[str, Any]:
            return {"ok": True}

        with patch.object(
            openai_compatible_adapter.httpx,
            "AsyncClient",
            side_effect=_FakeAsyncClient,
        ):
            reply = await adapter.generate_reply(
                messages=[{"role": "user", "content": "Hola"}],
                tool_executor=_dummy_executor,
            )

        self.assertEqual(reply.text, "Respuesta final")
        self.assertEqual(reply.model, "llama-3.3-70b-versatile")
        self.assertEqual(
            attempted_models,
            [
                "openai/gpt-oss-120b",
                "openai/gpt-oss-20b",
                "openai/gpt-oss-20b",
                "llama-3.3-70b-versatile",
            ],
        )

    def test_enable_gemini_fallback_defaults_to_false(self) -> None:
        default_settings = Settings(_env_file=None)
        self.assertFalse(default_settings.ENABLE_GEMINI_FALLBACK)

    def test_get_llm_provider_only_groq_when_gemini_fallback_disabled(self) -> None:
        with (
            patch.object(settings, "LLM_PROVIDER", "groq"),
            patch.object(settings, "GROQ_API_KEY", "gsk_fake"),
            patch.object(settings, "GEMINI_API_KEY", "fake-gemini-key"),
            patch.object(settings, "ENABLE_GEMINI_FALLBACK", False),
        ):
            provider = get_llm_provider()

        self.assertIsInstance(provider, OpenAICompatibleLLMAdapter)
        self.assertNotIsInstance(provider, FallbackLLMProvider)
        self.assertNotIsInstance(provider, GeminiLLMAdapter)

    def test_get_llm_provider_includes_gemini_when_fallback_enabled(self) -> None:
        with (
            patch.object(settings, "LLM_PROVIDER", "groq"),
            patch.object(settings, "GROQ_API_KEY", "gsk_fake"),
            patch.object(settings, "GEMINI_API_KEY", "fake-gemini-key"),
            patch.object(settings, "ENABLE_GEMINI_FALLBACK", True),
        ):
            provider = get_llm_provider()

        self.assertIsInstance(provider, FallbackLLMProvider)
        assert isinstance(provider, FallbackLLMProvider)
        self.assertEqual(len(provider._providers), 2)
        self.assertIsInstance(provider._providers[0], OpenAICompatibleLLMAdapter)
        self.assertIsInstance(provider._providers[1], GeminiLLMAdapter)

    async def test_groq_all_429_returns_friendly_spanish_error(self) -> None:
        class _Always429Client:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            async def __aenter__(self) -> _Always429Client:
                return self

            async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
                return None

            async def post(self, url: str, **kwargs: Any) -> httpx.Response:
                return httpx.Response(
                    429,
                    text="rate limit exceeded",
                    request=httpx.Request("POST", url),
                )

        adapter = OpenAICompatibleLLMAdapter(
            api_key="gsk_fake",
            model="openai/gpt-oss-120b",
            fallback_models=["openai/gpt-oss-20b"],
            provider_name="groq",
        )

        with patch.object(
            openai_compatible_adapter.httpx,
            "AsyncClient",
            side_effect=_Always429Client,
        ):
            with self.assertRaises(LLMProviderError) as ctx:
                await adapter.generate_reply(
                    messages=[{"role": "user", "content": "Hola"}]
                )

        self.assertIn("límite por minuto", str(ctx.exception).lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
