from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.entities.conversation import ConversationSessionEntity, MessageEntity
from app.domain.entities.memory import MemoryFactEntity
from app.domain.ports.repositories import (
    ConversationRepositoryPort,
    MemoryRepositoryPort,
)
from app.infrastructure.persistence.sqlalchemy.models import (
    ConversationSessionModel,
    MemoryFactModel,
    MessageModel,
)


def _to_session_entity(model: ConversationSessionModel) -> ConversationSessionEntity:
    return ConversationSessionEntity(
        id=model.id,
        title=model.title,
        channel=model.channel,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


def _to_message_entity(model: MessageModel) -> MessageEntity:
    return MessageEntity(
        id=model.id,
        session_id=model.session_id,
        role=model.role,
        content=model.content,
        model=model.model,
        created_at=model.created_at,
    )


def _to_fact_entity(model: MemoryFactModel) -> MemoryFactEntity:
    return MemoryFactEntity(
        id=model.id,
        category=model.category,
        key=model.key,
        content=model.content,
        importance=model.importance,
        is_active=model.is_active,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


class SQLAlchemyConversationRepository(ConversationRepositoryPort):
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def get_session(self, session_id: str) -> ConversationSessionEntity | None:
        result = await self._db.execute(
            select(ConversationSessionModel).where(
                ConversationSessionModel.id == session_id
            )
        )
        model = result.scalar_one_or_none()
        return _to_session_entity(model) if model is not None else None

    async def get_or_create_session(
        self,
        session_id: str | None = None,
        channel: str = "api",
    ) -> ConversationSessionEntity:
        if session_id:
            existing = await self.get_session(session_id)
            if existing is not None:
                return existing

        new_model = ConversationSessionModel(
            id=session_id or str(uuid4()),
            channel=channel,
        )
        self._db.add(new_model)
        await self._db.commit()
        await self._db.refresh(new_model)
        return _to_session_entity(new_model)

    async def save_message(
        self,
        session_id: str,
        role: str,
        content: str,
        model: str | None = None,
    ) -> MessageEntity:
        msg_model = MessageModel(
            session_id=session_id,
            role=role,
            content=content,
            model=model,
        )
        self._db.add(msg_model)

        result = await self._db.execute(
            select(ConversationSessionModel).where(
                ConversationSessionModel.id == session_id
            )
        )
        session_model = result.scalar_one_or_none()
        if session_model is not None:
            session_model.updated_at = datetime.now(timezone.utc)

        await self._db.commit()
        await self._db.refresh(msg_model)
        return _to_message_entity(msg_model)

    async def get_recent_messages(
        self,
        session_id: str,
        limit: int = 20,
    ) -> list[MessageEntity]:
        stmt = (
            select(MessageModel)
            .where(MessageModel.session_id == session_id)
            .order_by(desc(MessageModel.id))
            .limit(limit)
        )
        result = await self._db.execute(stmt)
        models = list(result.scalars().all())
        models.reverse()
        return [_to_message_entity(m) for m in models]


class SQLAlchemyMemoryRepository(MemoryRepositoryPort):
    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def get_active_facts(self, limit: int = 20) -> list[MemoryFactEntity]:
        stmt = (
            select(MemoryFactModel)
            .where(MemoryFactModel.is_active.is_(True))
            .order_by(desc(MemoryFactModel.importance), desc(MemoryFactModel.updated_at))
            .limit(limit)
        )
        result = await self._db.execute(stmt)
        return [_to_fact_entity(m) for m in result.scalars().all()]

    async def list_facts(
        self,
        category: str | None = None,
        limit: int = 100,
    ) -> list[MemoryFactEntity]:
        stmt = select(MemoryFactModel).where(MemoryFactModel.is_active.is_(True))
        if category and category.strip():
            stmt = stmt.where(MemoryFactModel.category == category.strip().lower())
        stmt = stmt.order_by(desc(MemoryFactModel.updated_at), desc(MemoryFactModel.id)).limit(limit)
        result = await self._db.execute(stmt)
        return [_to_fact_entity(m) for m in result.scalars().all()]

    async def upsert_fact(
        self,
        category: str,
        key: str,
        content: str,
        importance: int = 3,
    ) -> MemoryFactEntity:
        norm_category = category.strip().lower() or "general"
        norm_key = key.strip().lower()
        clamped_importance = max(1, min(5, int(importance)))

        stmt = select(MemoryFactModel).where(
            MemoryFactModel.key == norm_key,
            MemoryFactModel.is_active.is_(True),
        )
        result = await self._db.execute(stmt)
        existing = result.scalars().first()

        if existing is not None:
            existing.category = norm_category
            existing.content = content.strip()
            existing.importance = clamped_importance
            existing.updated_at = datetime.now(timezone.utc)
            model = existing
        else:
            model = MemoryFactModel(
                category=norm_category,
                key=norm_key,
                content=content.strip(),
                importance=clamped_importance,
                is_active=True,
            )
            self._db.add(model)

        await self._db.commit()
        await self._db.refresh(model)
        return _to_fact_entity(model)

    async def delete_fact_by_id(self, fact_id: int) -> bool:
        stmt = select(MemoryFactModel).where(MemoryFactModel.id == fact_id)
        result = await self._db.execute(stmt)
        existing = result.scalar_one_or_none()
        if existing is None:
            return False
        await self._db.delete(existing)
        await self._db.commit()
        return True

    async def delete_fact_by_key(self, key: str) -> bool:
        norm_key = key.strip().lower()
        if not norm_key:
            return False
        stmt = select(MemoryFactModel).where(
            MemoryFactModel.key == norm_key,
            MemoryFactModel.is_active.is_(True),
        )
        result = await self._db.execute(stmt)
        rows = list(result.scalars().all())
        if not rows:
            return False
        for row in rows:
            await self._db.delete(row)
        await self._db.commit()
        return True
