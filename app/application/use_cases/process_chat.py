from typing import Any

from app.application.dto.chat_dto import ProcessChatInput, ProcessChatOutput
from app.domain.entities.events import AgentEvent, AgentStatus, EventCallback
from app.domain.entities.memory import MemoryFactEntity
from app.domain.ports.llm import LLMProviderPort
from app.domain.ports.repositories import (
    ConversationRepositoryPort,
    MemoryRepositoryPort,
)
from app.domain.ports.skills import SkillContext, SkillRegistryPort


class ProcessChatUseCase:
    def __init__(
        self,
        conversation_repo: ConversationRepositoryPort,
        memory_repo: MemoryRepositoryPort,
        llm_provider: LLMProviderPort,
        skill_registry: SkillRegistryPort,
    ) -> None:
        self._conversation_repo = conversation_repo
        self._memory_repo = memory_repo
        self._llm_provider = llm_provider
        self._skill_registry = skill_registry

    @staticmethod
    def _format_memory_context(facts: list[MemoryFactEntity]) -> str | None:
        if not facts:
            return None
        lines = [
            f"- [{fact.category}] {fact.key}: {fact.content}"
            for fact in facts
        ]
        return "\n".join(lines)

    async def execute(
        self,
        data: ProcessChatInput,
        on_event: EventCallback | None = None,
    ) -> ProcessChatOutput:
        session = await self._conversation_repo.get_or_create_session(
            session_id=data.session_id,
            channel=data.channel,
        )

        async def emit(event: AgentEvent) -> None:
            if on_event is not None:
                enriched = (
                    event
                    if event.session_id is not None
                    else AgentEvent(
                        event=event.event,
                        status=event.status,
                        session_id=session.id,
                        data=event.data,
                        timestamp=event.timestamp,
                    )
                )
                await on_event(enriched)

        await emit(
            AgentEvent(
                event="status",
                status=AgentStatus.THINKING,
                session_id=session.id,
            )
        )

        recent_messages = await self._conversation_repo.get_recent_messages(
            session_id=session.id,
            limit=20,
        )
        active_facts = await self._memory_repo.get_active_facts(limit=20)
        memory_context = self._format_memory_context(active_facts)

        await self._conversation_repo.save_message(
            session_id=session.id,
            role="user",
            content=data.message,
        )

        conversation_payload = [
            {"role": msg.role, "content": msg.content}
            for msg in recent_messages
            if msg.role in {"user", "assistant"}
        ]
        conversation_payload.append({"role": "user", "content": data.message})

        skill_context = SkillContext(
            session_id=session.id,
            channel=data.channel,
            memory_repo=self._memory_repo,
        )

        async def execute_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
            return await self._skill_registry.execute(name, skill_context, arguments)

        llm_reply = await self._llm_provider.generate_reply(
            messages=conversation_payload,
            memory_context=memory_context,
            tools=self._skill_registry.list_definitions(),
            tool_executor=execute_tool,
            on_event=emit if on_event is not None else None,
        )

        await self._conversation_repo.save_message(
            session_id=session.id,
            role="assistant",
            content=llm_reply.text,
            model=llm_reply.model,
        )

        tools_used = [trace.name for trace in llm_reply.tools_used]

        await emit(
            AgentEvent(
                event="reply",
                status=AgentStatus.SPEAKING,
                session_id=session.id,
                data={
                    "reply": llm_reply.text,
                    "model": llm_reply.model,
                    "tools_used": tools_used,
                },
            )
        )
        await emit(
            AgentEvent(
                event="status",
                status=AgentStatus.IDLE,
                session_id=session.id,
            )
        )

        return ProcessChatOutput(
            reply=llm_reply.text,
            model=llm_reply.model,
            session_id=session.id,
            tools_used=tools_used,
        )
