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

    async def test_sensitive_tools_pause_and_emit_confirmation_required(self) -> None:
        cases = [
            ("mcp_gmail_send_email", {"to": "a@b.com", "subject": "Hola", "body": "Test"}),
            ("mcp_gmail_delete_email", {"messageId": "msg-123"}),
        ]
        for tool_name, args in cases:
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

            await use_case.execute(
                ProcessChatInput(message="Haz la acción", session_id="sess-sens"),
                on_event=on_event,
            )

            self.assertEqual(registry.executed, [])
            pending = store.get_active("sess-sens")
            self.assertIsNotNone(pending)
            assert pending is not None
            self.assertEqual(pending.tool_name, tool_name)
            req_events = [e for e in events if e.event == "confirmation_required"]
            self.assertEqual(len(req_events), 1)
            self.assertEqual(req_events[0].data["confirmation_id"], pending.confirmation_id)

    async def test_voice_approval_executes_pending_tool(self) -> None:
        registry = FakeSkillRegistry()
        store = InMemoryConfirmationStore()
        use_case = ProcessChatUseCase(
            conversation_repo=FakeConversationRepo(),
            memory_repo=FakeMemoryRepo(),
            llm_provider=FakeLLMProvider(
                "mcp_gmail_send_email",
                {"to": "a@b.com", "subject": "Hola"},
            ),
            skill_registry=registry,
            confirmation_store=store,
        )
        await use_case.execute(ProcessChatInput(message="Envía un correo", session_id="sess-v1"))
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
            [("mcp_gmail_send_email", {"to": "a@b.com", "subject": "Hola"})],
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
