import unittest
from unittest.mock import patch

import httpx

from app.application.dto.chat_dto import ProcessChatInput
from app.application.use_cases.process_chat import ProcessChatUseCase
from app.domain.entities.conversation import ConversationSessionEntity, MessageEntity
from app.domain.entities.events import AgentEvent
from app.domain.entities.rate_limit import LlmRateLimitInfo
from app.domain.exceptions import LLMProviderError
from app.domain.ports.llm import LLMReply
from app.domain.ports.skills import SkillDefinition
from app.infrastructure.llm.openai_compatible_adapter import (
    OpenAICompatibleLLMAdapter,
    _parse_groq_duration_seconds,
    clear_model_cooldowns,
    is_model_in_cooldown,
)


class _FakeConvRepo:
    async def get_session(self, session_id: str):
        return ConversationSessionEntity(id=session_id, channel="ws")

    async def get_or_create_session(self, session_id=None, channel="ws"):
        return ConversationSessionEntity(id=session_id or "sess-rl", channel=channel)

    async def save_message(self, session_id: str, role: str, content: str, model=None):
        return MessageEntity(id=1, session_id=session_id, role=role, content=content, model=model)

    async def get_recent_messages(self, session_id: str, limit: int = 20):
        return []


class _FakeMemoryRepo:
    async def get_active_facts(self, limit: int = 20):
        return []

    async def list_facts(self, category=None, limit: int = 100):
        return []

    async def upsert_fact(self, category, key, content, importance=3, is_pinned=None):
        return None

    async def delete_fact_by_id(self, fact_id: int):
        return False

    async def delete_fact_by_key(self, key: str):
        return False


class _FakeSkillRegistry:
    def list_definitions(self):
        return []

    async def execute(self, name, context, arguments):
        return {"ok": True}


class GroqDurationParserTests(unittest.TestCase):
    def test_parse_groq_duration_seconds_all_formats(self) -> None:
        self.assertEqual(_parse_groq_duration_seconds("26.384s"), 26.384)
        self.assertEqual(_parse_groq_duration_seconds("500ms"), 0.5)
        self.assertEqual(_parse_groq_duration_seconds("1m26.4s"), 86.4)
        self.assertEqual(_parse_groq_duration_seconds("2m52.8s"), 172.8)
        self.assertEqual(_parse_groq_duration_seconds("1h2m3s"), 3723.0)
        self.assertEqual(_parse_groq_duration_seconds("28"), 28.0)
        self.assertIsNone(_parse_groq_duration_seconds(None))
        self.assertIsNone(_parse_groq_duration_seconds(""))
        self.assertIsNone(_parse_groq_duration_seconds("invalid-duration"))
        self.assertIsNone(_parse_groq_duration_seconds("-5"))


class GroqRateLimitExtractionTests(unittest.IsolatedAsyncioTestCase):
    async def test_extracts_rate_limit_headers_on_200_response(self) -> None:
        class _FakeClient200:
            def __init__(self, *args, **kwargs) -> None:
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb) -> None:
                return None

            async def post(self, url, headers=None, json=None):
                req = httpx.Request("POST", url)
                return httpx.Response(
                    200,
                    request=req,
                    headers={
                        "x-ratelimit-limit-tokens": "8000",
                        "x-ratelimit-remaining-tokens": "4482",
                        "x-ratelimit-reset-tokens": "26.384s",
                        "x-ratelimit-limit-requests": "1000",
                        "x-ratelimit-remaining-requests": "997",
                    },
                    json={
                        "model": "openai/gpt-oss-120b",
                        "choices": [
                            {"message": {"role": "assistant", "content": "Listo."}}
                        ],
                    },
                )

        adapter = OpenAICompatibleLLMAdapter(
            api_key="gsk_fake",
            base_url="https://api.groq.com/openai/v1",
            model="openai/gpt-oss-120b",
            fallback_models=["openai/gpt-oss-20b"],
            provider_name="groq",
        )
        with patch(
            "app.infrastructure.llm.openai_compatible_adapter.httpx.AsyncClient",
            _FakeClient200,
        ):
            reply = await adapter.generate_reply(
                messages=[{"role": "user", "content": "hola"}]
            )

        self.assertIsNotNone(reply.rate_limit)
        assert reply.rate_limit is not None
        self.assertEqual(reply.rate_limit.provider, "groq")
        self.assertEqual(reply.rate_limit.model, "openai/gpt-oss-120b")
        self.assertEqual(reply.rate_limit.limit_tokens, 8000)
        self.assertEqual(reply.rate_limit.remaining_tokens, 4482)
        self.assertEqual(reply.rate_limit.reset_tokens_seconds, 26.384)
        self.assertEqual(reply.rate_limit.limit_requests, 1000)
        self.assertEqual(reply.rate_limit.remaining_requests, 997)
        self.assertTrue(bool(reply.rate_limit.captured_at))

    async def test_attaches_last_rate_limit_when_all_models_hit_429(self) -> None:
        class _FakeClient429:
            def __init__(self, *args, **kwargs) -> None:
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb) -> None:
                return None

            async def post(self, url, headers=None, json=None):
                req = httpx.Request("POST", url)
                return httpx.Response(
                    429,
                    request=req,
                    headers={
                        "x-ratelimit-limit-tokens": "8000",
                        "x-ratelimit-remaining-tokens": "120",
                        "retry-after": "28",
                    },
                    text="rate limit exceeded",
                )

        adapter = OpenAICompatibleLLMAdapter(
            api_key="gsk_fake",
            base_url="https://api.groq.com/openai/v1",
            model="openai/gpt-oss-120b",
            fallback_models=["openai/gpt-oss-20b"],
            provider_name="groq",
        )
        with patch(
            "app.infrastructure.llm.openai_compatible_adapter.httpx.AsyncClient",
            _FakeClient429,
        ):
            with self.assertRaises(LLMProviderError) as ctx:
                await adapter.generate_reply(
                    messages=[{"role": "user", "content": "hola"}]
                )

        rl = ctx.exception.rate_limit
        self.assertIsNotNone(rl)
        assert rl is not None
        self.assertEqual(rl.provider, "groq")
        self.assertEqual(rl.model, "openai/gpt-oss-20b")
        self.assertEqual(rl.limit_tokens, 8000)
        self.assertEqual(rl.remaining_tokens, 120)
        self.assertEqual(rl.reset_tokens_seconds, 28.0)

    async def test_process_chat_propagates_rate_limit_to_output_and_reply_event(self) -> None:
        expected_rl = LlmRateLimitInfo(
            provider="groq",
            model="openai/gpt-oss-120b",
            limit_tokens=8000,
            remaining_tokens=5120,
            reset_tokens_seconds=19.5,
            limit_requests=1000,
            remaining_requests=990,
        )

        class _FakeLLM:
            async def generate_reply(
                self,
                messages,
                memory_context=None,
                tools=None,
                tool_executor=None,
                on_event=None,
            ):
                return LLMReply(
                    text="Todo bien.",
                    model="openai/gpt-oss-120b",
                    tools_used=[],
                    rate_limit=expected_rl,
                )

        events: list[AgentEvent] = []

        async def _capture(ev: AgentEvent) -> None:
            events.append(ev)

        uc = ProcessChatUseCase(
            conversation_repo=_FakeConvRepo(),
            memory_repo=_FakeMemoryRepo(),
            llm_provider=_FakeLLM(),
            skill_registry=_FakeSkillRegistry(),
        )
        out = await uc.execute(
            ProcessChatInput(message="hola", session_id="sess-rl", channel="web"),
            on_event=_capture,
        )

        self.assertEqual(out.rate_limit, expected_rl)
        reply_events = [e for e in events if e.event == "reply"]
        self.assertEqual(len(reply_events), 1)
        self.assertIn("rate_limit", reply_events[0].data)
        self.assertEqual(reply_events[0].data["rate_limit"]["remaining_tokens"], 5120)
        self.assertEqual(reply_events[0].data["rate_limit"]["reset_tokens_seconds"], 19.5)

    async def test_tpd_cooldown_skips_blocked_model_on_subsequent_request(self) -> None:
        clear_model_cooldowns()
        called_models: list[str] = []

        class _FakeClientTPD:
            def __init__(self, *args, **kwargs) -> None:
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb) -> None:
                return None

            async def post(self, url, headers=None, json=None):
                model_id = str((json or {}).get("model") or "")
                called_models.append(model_id)
                req = httpx.Request("POST", url)
                if model_id == "openai/gpt-oss-120b":
                    return httpx.Response(
                        429,
                        request=req,
                        headers={
                            "x-should-retry": "false",
                            "retry-after": "3600",
                        },
                        text="daily token limit exceeded",
                    )
                return httpx.Response(
                    200,
                    request=req,
                    json={
                        "model": model_id,
                        "choices": [
                            {"message": {"role": "assistant", "content": "OK desde respaldo."}}
                        ],
                    },
                )

        adapter = OpenAICompatibleLLMAdapter(
            api_key="gsk_fake",
            base_url="https://api.groq.com/openai/v1",
            model="openai/gpt-oss-120b",
            fallback_models=["openai/gpt-oss-20b"],
            provider_name="groq",
        )

        try:
            with patch(
                "app.infrastructure.llm.openai_compatible_adapter.httpx.AsyncClient",
                _FakeClientTPD,
            ):
                r1 = await adapter.generate_reply(messages=[{"role": "user", "content": "hola 1"}])
                self.assertEqual(r1.model, "openai/gpt-oss-20b")
                self.assertTrue(is_model_in_cooldown("groq", "openai/gpt-oss-120b"))

                # Segunda petición debe saltar directamente a openai/gpt-oss-20b sin tocar gpt-oss-120b
                r2 = await adapter.generate_reply(messages=[{"role": "user", "content": "hola 2"}])
                self.assertEqual(r2.model, "openai/gpt-oss-20b")

            self.assertEqual(
                called_models,
                ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "openai/gpt-oss-20b"],
            )
        finally:
            clear_model_cooldowns()

    async def test_omits_tools_schema_after_dev_run_cli_agent_completes(self) -> None:
        clear_model_cooldowns()
        payloads: list[dict] = []

        class _FakeClientToolClose:
            def __init__(self, *args, **kwargs) -> None:
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb) -> None:
                return None

            async def post(self, url, headers=None, json=None):
                payloads.append(dict(json or {}))
                req = httpx.Request("POST", url)
                if len(payloads) == 1:
                    return httpx.Response(
                        200,
                        request=req,
                        json={
                            "model": "openai/gpt-oss-20b",
                            "choices": [
                                {
                                    "message": {
                                        "role": "assistant",
                                        "content": None,
                                        "tool_calls": [
                                            {
                                                "id": "call_1",
                                                "type": "function",
                                                "function": {
                                                    "name": "dev_run_cli_agent",
                                                    "arguments": '{"project_name":"backend","confirmed":true}',
                                                },
                                            }
                                        ],
                                    }
                                }
                            ],
                        },
                    )
                return httpx.Response(
                    200,
                    request=req,
                    json={
                        "model": "openai/gpt-oss-20b",
                        "choices": [
                            {
                                "message": {
                                    "role": "assistant",
                                    "content": "Agente lanzado en segundo plano.",
                                }
                            }
                        ],
                    },
                )

        async def _fake_exec(name: str, args: dict):
            return {"status": "running", "job_id": "job-01"}

        adapter = OpenAICompatibleLLMAdapter(
            api_key="gsk_fake",
            base_url="https://api.groq.com/openai/v1",
            model="openai/gpt-oss-20b",
            fallback_models=[],
            provider_name="groq",
        )
        sample_tools = [
            SkillDefinition(
                name="dev_run_cli_agent",
                description="Ejecuta CLI",
                parameters_schema={"type": "object", "properties": {}},
            )
        ]

        with patch(
            "app.infrastructure.llm.openai_compatible_adapter.httpx.AsyncClient",
            _FakeClientToolClose,
        ):
            reply = await adapter.generate_reply(
                messages=[{"role": "user", "content": "ejecuta el agente"}],
                tools=sample_tools,
                tool_executor=_fake_exec,
            )

        self.assertEqual(reply.text, "Agente lanzado en segundo plano.")
        self.assertEqual(len(payloads), 2)
        self.assertIn("tools", payloads[0])
        self.assertNotIn("tools", payloads[1])


if __name__ == "__main__":
    unittest.main()
