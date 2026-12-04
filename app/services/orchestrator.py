from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.memory import MemoryFact
from app.services.gemini_service import GeminiService, gemini_service
from app.services.memory_service import MemoryService


class GenesisOrchestrator:
    def __init__(self, llm_service: GeminiService | None = None) -> None:
        self.llm_service = llm_service or gemini_service

    @staticmethod
    def _format_memory_context(facts: list[MemoryFact]) -> str | None:
        if not facts:
            return None
        lines = [
            f"- [{fact.category}] {fact.key}: {fact.content}"
            for fact in facts
        ]
        return "\n".join(lines)

    async def handle_chat(
        self,
        db: AsyncSession,
        message: str,
        session_id: str | None = None,
        channel: str = "api",
    ) -> dict[str, str]:
        memory = MemoryService(db)

        session = await memory.get_or_create_session(
            session_id=session_id,
            channel=channel,
        )

        recent_messages = await memory.get_recent_messages(session.id, limit=20)
        active_facts = await memory.get_active_facts(limit=20)
        memory_context = self._format_memory_context(active_facts)

        await memory.save_message(
            session_id=session.id,
            role="user",
            content=message,
        )

        conversation_payload = [
            {"role": msg.role, "content": msg.content}
            for msg in recent_messages
            if msg.role in {"user", "assistant"}
        ]
        conversation_payload.append({"role": "user", "content": message})

        reply = await self.llm_service.generate_reply(
            messages=conversation_payload,
            memory_context=memory_context,
        )

        await memory.save_message(
            session_id=session.id,
            role="assistant",
            content=reply,
            model=settings.GEMINI_MODEL,
        )

        return {
            "reply": reply,
            "model": settings.GEMINI_MODEL,
            "session_id": session.id,
        }


orchestrator = GenesisOrchestrator()
