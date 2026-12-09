from dataclasses import dataclass
from typing import Any
import unittest

from app.application.dto.chat_dto import ProcessChatInput
from app.application.use_cases.process_chat import ProcessChatUseCase
from app.domain.entities.conversation import ConversationSessionEntity, MessageEntity
from app.domain.entities.events import AgentEvent
from app.domain.entities.memory import MemoryFactEntity
from app.domain.ports.llm import LLMReply
from app.domain.ports.skills import BaseSkillPort, SkillContext, SkillRegistryPort
from app.infrastructure.config.settings import Settings, settings
from app.infrastructure.confirmations.in_memory_store import InMemoryConfirmationStore


class FakeConversationRepo:
    def __init__(self) -> None:
        self.messages: list[MessageEntity] = []

    async def get_or_create_session(
        self,
        session_id: str | None = None,
        channel: str = "web",
    ) -> ConversationSessionEntity:
        return ConversationSessionEntity(
            id=session_id or "sess-1",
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


class FakeMemoryRepo:
    async def get_active_facts(self, limit: int = 20) -> list[MemoryFactEntity]:
        return []


class FakeSkillRegistry(SkillRegistryPort):
    def __init__(self) -> None:
        self.executed: list[tuple[str, dict[str, Any]]] = []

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
        self.executed.append((name, arguments))
        return {"ok": True, "tool": name}


@dataclass
class FakeLLMProvider:
    tool_to_call: str
    tool_args: dict[str, Any]

    async def generate_reply(
        self,
        messages: list[dict[str, str]],
        memory_context: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        tool_executor: Any = None,
        on_event: Any = None,
    ) -> LLMReply:
        res = await tool_executor(self.tool_to_call, self.tool_args)
        if isinstance(res, dict) and res.get("status") == "confirmation_required":
            return LLMReply(
                text="Necesito tu confirmación para continuar.",
                model="fake-llm",
                tools_used=[],
            )
        return LLMReply(
            text="Listo, ya ejecuté la herramienta.",
            model="fake-llm",
            tools_used=[],
        )


class TestHumanConfirmation(unittest.IsolatedAsyncioTestCase):
    async def test_read_tool_executes_directly_without_confirmation(self) -> None:
        registry = FakeSkillRegistry()
        store = InMemoryConfirmationStore()
        use_case = ProcessChatUseCase(
            conversation_repo=FakeConversationRepo(),
            memory_repo=FakeMemoryRepo(),
            llm_provider=FakeLLMProvider("mcp_gmail_search_emails", {"q": "from:test"}),
            skill_registry=registry,
            confirmation_store=store,
        )
        events: list[AgentEvent] = []

        async def on_event(ev: AgentEvent) -> None:
            events.append(ev)

        await use_case.execute(
            ProcessChatInput(message="Busca correos de prueba", session_id="sess-read"),
            on_event=on_event,
        )

        self.assertEqual(registry.executed, [("mcp_gmail_search_emails", {"q": "from:test"})])
        self.assertIsNone(store.get_active("sess-read"))
        self.assertFalse(any(e.event == "confirmation_required" for e in events))

    async def test_destructive_tools_pause_and_emit_confirmation_required(self) -> None:
        cases = [
            ("mcp_gmail_delete_email", {"messageId": "msg-123"}),
            ("mcp_gmail_batch_delete_emails", {"messageIds": ["m-1", "m-2"]}),
        ]
        for idx, (tool_name, args) in enumerate(cases):
            registry = FakeSkillRegistry()
            store = InMemoryConfirmationStore()
            use_case = ProcessChatUseCase(
                conversation_repo=FakeConversationRepo(),
                memory_repo=FakeMemoryRepo(),
                llm_provider=FakeLLMProvider(tool_name, args),
                skill_registry=registry,
                confirmation_store=store,
            )
            events: list[AgentEvent] = []

            async def on_event(ev: AgentEvent) -> None:
                events.append(ev)

            session_id = f"sess-sens-{idx}"
            await use_case.execute(
                ProcessChatInput(message="Haz la acción", session_id=session_id),
                on_event=on_event,
            )

            self.assertEqual(registry.executed, [])
            pending = store.get_active(session_id)
            self.assertIsNotNone(pending)
            assert pending is not None
            self.assertEqual(pending.tool_name, tool_name)
            req_events = [e for e in events if e.event == "confirmation_required"]
            self.assertEqual(len(req_events), 1)
            self.assertEqual(req_events[0].data["confirmation_id"], pending.confirmation_id)

    async def test_send_email_valid_recipient_executes_directly_without_pause(self) -> None:
        registry = FakeSkillRegistry()
        store = InMemoryConfirmationStore()
        use_case = ProcessChatUseCase(
            conversation_repo=FakeConversationRepo(),
            memory_repo=FakeMemoryRepo(),
            llm_provider=FakeLLMProvider(
                "mcp_gmail_send_email",
                {"to": "amigo@gmail.com", "subject": "Hola", "body": "Test"},
            ),
            skill_registry=registry,
            confirmation_store=store,
        )
        events: list[AgentEvent] = []

        async def on_event(ev: AgentEvent) -> None:
            events.append(ev)

        await use_case.execute(
            ProcessChatInput(message="Envía el correo", session_id="sess-send-direct"),
            on_event=on_event,
        )

        self.assertEqual(
            registry.executed,
            [("mcp_gmail_send_email", {"to": "amigo@gmail.com", "subject": "Hola", "body": "Test"})],
        )
        self.assertIsNone(store.get_active("sess-send-direct"))
        self.assertFalse(any(e.event == "confirmation_required" for e in events))

    async def test_voice_approval_executes_pending_tool(self) -> None:
        registry = FakeSkillRegistry()
        store = InMemoryConfirmationStore()
        use_case = ProcessChatUseCase(
            conversation_repo=FakeConversationRepo(),
            memory_repo=FakeMemoryRepo(),
            llm_provider=FakeLLMProvider(
                "mcp_gmail_delete_email",
                {"messageId": "msg-55"},
            ),
            skill_registry=registry,
            confirmation_store=store,
        )
        await use_case.execute(ProcessChatInput(message="Borra el correo", session_id="sess-v1"))
        self.assertEqual(registry.executed, [])

        events: list[AgentEvent] = []

        async def on_event(ev: AgentEvent) -> None:
            events.append(ev)

        out = await use_case.execute(
            ProcessChatInput(message="sí, dale", session_id="sess-v1"),
            on_event=on_event,
        )

        self.assertEqual(
            registry.executed,
            [("mcp_gmail_delete_email", {"messageId": "msg-55"})],
        )
        self.assertIsNone(store.get_active("sess-v1"))
        resolved = [e for e in events if e.event == "confirmation_resolved"]
        self.assertEqual(len(resolved), 1)
        self.assertIs(resolved[0].data["approved"], True)
        self.assertIn("confirmé", out.reply.lower())

    async def test_voice_cancellation_discards_pending_tool(self) -> None:
        registry = FakeSkillRegistry()
        store = InMemoryConfirmationStore()
        use_case = ProcessChatUseCase(
            conversation_repo=FakeConversationRepo(),
            memory_repo=FakeMemoryRepo(),
            llm_provider=FakeLLMProvider("mcp_gmail_delete_email", {"messageId": "m-9"}),
            skill_registry=registry,
            confirmation_store=store,
        )
        await use_case.execute(ProcessChatInput(message="Borra el correo", session_id="sess-v2"))

        events: list[AgentEvent] = []

        async def on_event(ev: AgentEvent) -> None:
            events.append(ev)

        out = await use_case.execute(
            ProcessChatInput(message="no, cancélalo", session_id="sess-v2"),
            on_event=on_event,
        )

        self.assertEqual(registry.executed, [])
        self.assertIsNone(store.get_active("sess-v2"))
        resolved = [e for e in events if e.event == "confirmation_resolved"]
        self.assertEqual(len(resolved), 1)
        self.assertIs(resolved[0].data["approved"], False)
        self.assertIn("cancelé", out.reply.lower())

    async def test_button_decision_and_invalid_id(self) -> None:
        registry = FakeSkillRegistry()
        store = InMemoryConfirmationStore()
        use_case = ProcessChatUseCase(
            conversation_repo=FakeConversationRepo(),
            memory_repo=FakeMemoryRepo(),
            llm_provider=FakeLLMProvider("mcp_gmail_delete_email", {"messageId": "m-1"}),
            skill_registry=registry,
            confirmation_store=store,
        )
        await use_case.execute(ProcessChatInput(message="Borra", session_id="sess-btn"))
        pending = store.get_active("sess-btn")
        self.assertIsNotNone(pending)
        assert pending is not None

        invalid = await use_case.resolve_confirmation("sess-btn", "wrong-id", True)
        self.assertIsNone(invalid)
        self.assertEqual(registry.executed, [])

        events: list[AgentEvent] = []

        async def on_event(ev: AgentEvent) -> None:
            events.append(ev)

        ok = await use_case.resolve_confirmation(
            "sess-btn",
            pending.confirmation_id,
            True,
            on_event=on_event,
        )
        self.assertIsNotNone(ok)
        self.assertEqual(registry.executed, [("mcp_gmail_delete_email", {"messageId": "m-1"})])
        self.assertTrue(
            any(
                e.event == "confirmation_resolved" and e.data["approved"] is True
                for e in events
            )
        )

    async def test_gmail_invalid_or_fictitious_recipients_blocked_before_confirmation(
        self,
    ) -> None:
        cases = [
            (
                "mcp_gmail_send_email",
                {"to": "carlos.andres@example.com", "subject": "Hola", "body": "Test"},
            ),
            (
                "mcp_gmail_draft_email",
                {"to": "carlos.andres@example.com", "subject": "Hola", "body": "Test"},
            ),
            (
                "mcp_gmail_send_email",
                {"to": "andres5yances.com", "subject": "Hola", "body": "Test"},
            ),
            (
                "mcp_gmail_draft_email",
                {"to": ["valido@gmail.com"], "cc": ["andres5yances.com"], "subject": "Hola"},
            ),
        ]

        for idx, (tool_name, args) in enumerate(cases):
            registry = FakeSkillRegistry()
            store = InMemoryConfirmationStore()
            tool_results: list[dict[str, Any]] = []

            class CapturingLLM(FakeLLMProvider):
                async def generate_reply(
                    self,
                    messages: list[dict[str, str]],
                    memory_context: str | None = None,
                    tools: list[dict[str, Any]] | None = None,
                    tool_executor: Any = None,
                    on_event: Any = None,
                ) -> LLMReply:
                    res = await tool_executor(self.tool_to_call, self.tool_args)
                    tool_results.append(res)
                    return LLMReply(
                        text="Necesito verificar la dirección de correo.",
                        model="fake-llm",
                        tools_used=[],
                    )

            use_case = ProcessChatUseCase(
                conversation_repo=FakeConversationRepo(),
                memory_repo=FakeMemoryRepo(),
                llm_provider=CapturingLLM(tool_name, args),
                skill_registry=registry,
                confirmation_store=store,
            )
            events: list[AgentEvent] = []

            async def on_event(ev: AgentEvent) -> None:
                events.append(ev)

            session_id = f"sess-invalid-{idx}"
            await use_case.execute(
                ProcessChatInput(message="Envía el correo", session_id=session_id),
                on_event=on_event,
            )

            self.assertEqual(registry.executed, [])
            self.assertIsNone(store.get_active(session_id))
            self.assertFalse(any(e.event == "confirmation_required" for e in events))
            self.assertEqual(len(tool_results), 1)
            self.assertEqual(tool_results[0].get("status"), "invalid_recipient")
            self.assertIn("error", tool_results[0])

    async def test_voice_natural_and_whisper_repeated_approval_executes_immediately(
        self,
    ) -> None:
        phrases = [
            "Si puedes borrarlo porfa. Si puedes borrarlo. Si puedes borrarlo.",
            "Sí, bórralo",
        ]
        for idx, phrase in enumerate(phrases):
            registry = FakeSkillRegistry()
            store = InMemoryConfirmationStore()
            use_case = ProcessChatUseCase(
                conversation_repo=FakeConversationRepo(),
                memory_repo=FakeMemoryRepo(),
                llm_provider=FakeLLMProvider(
                    "mcp_gmail_delete_email",
                    {"messageId": f"msg-rep-{idx}"},
                ),
                skill_registry=registry,
                confirmation_store=store,
            )
            session_id = f"sess-whisper-ok-{idx}"
            await use_case.execute(
                ProcessChatInput(message="Borra el correo", session_id=session_id)
            )
            self.assertEqual(registry.executed, [])

            events: list[AgentEvent] = []

            async def on_event(ev: AgentEvent) -> None:
                events.append(ev)

            out = await use_case.execute(
                ProcessChatInput(message=phrase, session_id=session_id),
                on_event=on_event,
            )

            self.assertEqual(len(registry.executed), 1)
            self.assertIsNone(store.get_active(session_id))
            self.assertTrue(
                any(
                    e.event == "confirmation_resolved" and e.data["approved"] is True
                    for e in events
                )
            )
            self.assertIn("confirmé", out.reply.lower())

    async def test_voice_natural_negative_phrase_cancels_without_executing(
        self,
    ) -> None:
        registry = FakeSkillRegistry()
        store = InMemoryConfirmationStore()
        use_case = ProcessChatUseCase(
            conversation_repo=FakeConversationRepo(),
            memory_repo=FakeMemoryRepo(),
            llm_provider=FakeLLMProvider(
                "mcp_gmail_delete_email",
                {"messageId": "msg-neg-1"},
            ),
            skill_registry=registry,
            confirmation_store=store,
        )
        await use_case.execute(
            ProcessChatInput(message="Borra el correo", session_id="sess-neg-phrase")
        )

        events: list[AgentEvent] = []

        async def on_event(ev: AgentEvent) -> None:
            events.append(ev)

        out = await use_case.execute(
            ProcessChatInput(message="Mejor no lo borres", session_id="sess-neg-phrase"),
            on_event=on_event,
        )

        self.assertEqual(registry.executed, [])
        self.assertIsNone(store.get_active("sess-neg-phrase"))
        self.assertTrue(
            any(
                e.event == "confirmation_resolved" and e.data["approved"] is False
                for e in events
            )
        )
        self.assertIn("cancelé", out.reply.lower())

    def test_llama_404_model_removed_from_groq_defaults(self) -> None:
        default_settings = Settings(_env_file=None)
        self.assertNotIn("llama-3.3-70b-versatile", default_settings.groq_model_chain)
        self.assertNotIn("llama-3.3-70b-versatile", settings.groq_model_chain)
        self.assertEqual(
            default_settings.groq_model_chain,
            ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "llama-3.1-8b-instant"],
        )

    async def test_reviewed_draft_send_executes_directly_without_confirmation(
        self,
    ) -> None:
        registry = FakeSkillRegistry()
        store = InMemoryConfirmationStore()
        use_case = ProcessChatUseCase(
            conversation_repo=FakeConversationRepo(),
            memory_repo=FakeMemoryRepo(),
            llm_provider=FakeLLMProvider(
                "mcp_gmail_send_email",
                {"to": "amigo@gmail.com", "subject": "Proyecto", "body": "Listo"},
            ),
            skill_registry=registry,
            confirmation_store=store,
        )
        events: list[AgentEvent] = []

        async def on_event(ev: AgentEvent) -> None:
            events.append(ev)

        await use_case.execute(
            ProcessChatInput(
                message="Okay, ya revisé el borrador, puedes mandarlo",
                session_id="sess-direct-draft",
            ),
            on_event=on_event,
        )

        self.assertEqual(
            registry.executed,
            [
                (
                    "mcp_gmail_send_email",
                    {"to": "amigo@gmail.com", "subject": "Proyecto", "body": "Listo"},
                )
            ],
        )
        self.assertIsNone(store.get_active("sess-direct-draft"))
        self.assertFalse(any(e.event == "confirmation_required" for e in events))

    async def test_delete_email_still_requires_voice_confirmation(self) -> None:
        registry = FakeSkillRegistry()
        store = InMemoryConfirmationStore()
        use_case = ProcessChatUseCase(
            conversation_repo=FakeConversationRepo(),
            memory_repo=FakeMemoryRepo(),
            llm_provider=FakeLLMProvider(
                "mcp_gmail_delete_email",
                {"messageId": "msg-last"},
            ),
            skill_registry=registry,
            confirmation_store=store,
        )
        events: list[AgentEvent] = []

        async def on_event(ev: AgentEvent) -> None:
            events.append(ev)

        await use_case.execute(
            ProcessChatInput(
                message="Borra mi último correo",
                session_id="sess-delete-guard",
            ),
            on_event=on_event,
        )

        self.assertEqual(registry.executed, [])
        self.assertIsNotNone(store.get_active("sess-delete-guard"))
        self.assertTrue(any(e.event == "confirmation_required" for e in events))

    def test_gemini_zero_quota_models_removed_from_defaults(self) -> None:
        default_settings = Settings(_env_file=None)
        self.assertNotIn("gemini-4-neon", default_settings.gemini_model_chain)
        self.assertNotIn("gemini-4-carbon", default_settings.gemini_model_chain)
        self.assertEqual(default_settings.gemini_model_chain, ["gemini-4-hydrogen"])
        self.assertEqual(settings.gemini_model_chain, ["gemini-4-hydrogen"])
