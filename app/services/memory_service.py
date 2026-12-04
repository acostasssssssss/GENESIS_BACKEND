from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.conversation import ConversationSession, Message
from app.models.memory import MemoryFact


class MemoryService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get_session(self, session_id: str) -> ConversationSession | None:
        result = await self.db.execute(
            select(ConversationSession).where(ConversationSession.id == session_id)
        )
        return result.scalar_one_or_none()

    async def get_or_create_session(
        self,
        session_id: str | None = None,
        channel: str = "api",
    ) -> ConversationSession:
        if session_id:
            existing = await self.get_session(session_id)
            if existing is not None:
                return existing

        new_session = ConversationSession(
            id=session_id or str(uuid4()),
            channel=channel,
        )
        self.db.add(new_session)
        await self.db.commit()
        await self.db.refresh(new_session)
        return new_session

    async def save_message(
        self,
        session_id: str,
        role: str,
        content: str,
        model: str | None = None,
    ) -> Message:
        msg = Message(
            session_id=session_id,
            role=role,
            content=content,
            model=model,
        )
        self.db.add(msg)

        session = await self.get_session(session_id)
        if session is not None:
            session.updated_at = datetime.now(timezone.utc)

        await self.db.commit()
        await self.db.refresh(msg)
        return msg

    async def get_recent_messages(
        self,
        session_id: str,
        limit: int = 20,
    ) -> list[Message]:
        stmt = (
            select(Message)
            .where(Message.session_id == session_id)
            .order_by(desc(Message.id))
            .limit(limit)
        )
        result = await self.db.execute(stmt)
        messages = list(result.scalars().all())
        messages.reverse()
        return messages

    async def get_active_facts(self, limit: int = 20) -> list[MemoryFact]:
        stmt = (
            select(MemoryFact)
            .where(MemoryFact.is_active.is_(True))
            .order_by(desc(MemoryFact.importance), desc(MemoryFact.updated_at))
            .limit(limit)
        )
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    async def upsert_fact(
        self,
        category: str,
        key: str,
        content: str,
        importance: int = 3,
    ) -> MemoryFact:
        norm_category = category.strip().lower()
        norm_key = key.strip().lower()
        clamped_importance = max(1, min(5, int(importance)))

        stmt = select(MemoryFact).where(
            MemoryFact.category == norm_category,
            MemoryFact.key == norm_key,
            MemoryFact.is_active.is_(True),
        )
        result = await self.db.execute(stmt)
        existing = result.scalar_one_or_none()

        if existing is not None:
            existing.content = content.strip()
            existing.importance = clamped_importance
            existing.updated_at = datetime.now(timezone.utc)
            fact = existing
        else:
            fact = MemoryFact(
                category=norm_category,
                key=norm_key,
                content=content.strip(),
                importance=clamped_importance,
                is_active=True,
            )
            self.db.add(fact)

        await self.db.commit()
        await self.db.refresh(fact)
        return fact
