from datetime import datetime, timezone
import logging
from typing import Any
from uuid import uuid4

from sqlalchemy import desc, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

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

logger = logging.getLogger(__name__)
_MIGRATED_BINDS: set[int] = set()


def migrate_sqlite_memory_table(conn: Any) -> list[str]:
    """Migra de forma segura una tabla SQLite legacy `memory_facts` sin perder filas.

    Agrega `is_pinned` y `updated_at` si faltan. Devuelve la lista de columnas agregadas.
    """
    added: list[str] = []
    cursor = conn.execute("PRAGMA table_info(memory_facts)")
    rows = cursor.fetchall()
    if not rows:
        return added
    existing_cols = {str(row[1]).lower() for row in rows}

    if "is_pinned" not in existing_cols:
        try:
            conn.execute(
                "ALTER TABLE memory_facts ADD COLUMN is_pinned BOOLEAN NOT NULL DEFAULT 0"
            )
            added.append("is_pinned")
        except Exception as exc:
            logger.debug("Migración SQLite is_pinned omitida: %s", exc)

    if "updated_at" not in existing_cols:
        try:
            conn.execute(
                "ALTER TABLE memory_facts ADD COLUMN updated_at TEXT"
            )
            added.append("updated_at")
        except Exception as exc:
            logger.debug("Migración SQLite updated_at omitida: %s", exc)

    if added:
        try:
            conn.commit()
        except Exception:
            pass
    return added


async def ensure_memory_table_columns(target: AsyncEngine | AsyncSession) -> list[str]:
    """Asegura de forma segura e idempotente que `memory_facts` tenga `is_pinned` y `updated_at`."""
    added: list[str] = []

    if isinstance(target, AsyncEngine):
        bind_id = id(target)
        if bind_id in _MIGRATED_BINDS:
            return added
        dialect_name = (target.dialect.name or "").lower()
        try:
            async with target.begin() as conn:
                if "sqlite" in dialect_name:
                    res = await conn.execute(text("PRAGMA table_info(memory_facts)"))
                    rows = res.fetchall()
                    if rows:
                        existing = {str(r[1]).lower() for r in rows}
                        if "is_pinned" not in existing:
                            await conn.execute(
                                text(
                                    "ALTER TABLE memory_facts "
                                    "ADD COLUMN is_pinned BOOLEAN NOT NULL DEFAULT 0"
                                )
                            )
                            added.append("is_pinned")
                        if "updated_at" not in existing:
                            await conn.execute(
                                text(
                                    "ALTER TABLE memory_facts "
                                    "ADD COLUMN updated_at TEXT"
                                )
                            )
                            added.append("updated_at")
                else:
                    await conn.execute(
                        text(
                            "ALTER TABLE memory_facts "
                            "ADD COLUMN IF NOT EXISTS is_pinned BOOLEAN NOT NULL DEFAULT FALSE"
                        )
                    )
                    await conn.execute(
                        text(
                            "ALTER TABLE memory_facts "
                            "ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()"
                        )
                    )
            _MIGRATED_BINDS.add(bind_id)
        except Exception as exc:
            logger.debug("Auto-migración de memory_facts (engine) omitida: %s", exc)
        return added

    # AsyncSession path
    bind = target.get_bind()
    bind_id = id(bind)
    if bind_id in _MIGRATED_BINDS:
        return added

    dialect_name = (getattr(getattr(bind, "dialect", None), "name", "") or "").lower()
    try:
        if "sqlite" in dialect_name:
            res = await target.execute(text("PRAGMA table_info(memory_facts)"))
            rows = res.fetchall()
            if rows:
                existing = {str(r[1]).lower() for r in rows}
                if "is_pinned" not in existing:
                    await target.execute(
                        text(
                            "ALTER TABLE memory_facts "
                            "ADD COLUMN is_pinned BOOLEAN NOT NULL DEFAULT 0"
                        )
                    )
                    added.append("is_pinned")
                if "updated_at" not in existing:
                    await target.execute(
                        text(
                            "ALTER TABLE memory_facts "
                            "ADD COLUMN updated_at TEXT"
                        )
                    )
                    added.append("updated_at")
                if added:
                    await target.commit()
        else:
            await target.execute(
                text(
                    "ALTER TABLE memory_facts "
                    "ADD COLUMN IF NOT EXISTS is_pinned BOOLEAN NOT NULL DEFAULT FALSE"
                )
            )
            await target.execute(
                text(
                    "ALTER TABLE memory_facts "
                    "ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()"
                )
            )
            await target.commit()
        _MIGRATED_BINDS.add(bind_id)
    except Exception as exc:
        logger.debug("Auto-migración de memory_facts (session) omitida: %s", exc)
        try:
            await target.rollback()
        except Exception:
            pass
    return added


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
        is_pinned=bool(getattr(model, "is_pinned", False)),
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
        await ensure_memory_table_columns(self._db)
        stmt = (
            select(MemoryFactModel)
            .where(MemoryFactModel.is_active.is_(True))
            .order_by(
                desc(MemoryFactModel.is_pinned),
                desc(MemoryFactModel.importance),
                desc(MemoryFactModel.updated_at),
            )
            .limit(limit)
        )
        result = await self._db.execute(stmt)
        return [_to_fact_entity(m) for m in result.scalars().all()]

    async def list_facts(
        self,
        category: str | None = None,
        limit: int = 100,
    ) -> list[MemoryFactEntity]:
        await ensure_memory_table_columns(self._db)
        stmt = select(MemoryFactModel).where(MemoryFactModel.is_active.is_(True))
        if category and category.strip():
            stmt = stmt.where(MemoryFactModel.category == category.strip().lower())
        stmt = stmt.order_by(
            desc(MemoryFactModel.is_pinned),
            desc(MemoryFactModel.updated_at),
            desc(MemoryFactModel.id),
        ).limit(limit)
        result = await self._db.execute(stmt)
        return [_to_fact_entity(m) for m in result.scalars().all()]

    async def upsert_fact(
        self,
        category: str,
        key: str,
        content: str,
        importance: int = 3,
        is_pinned: bool | None = None,
    ) -> MemoryFactEntity:
        await ensure_memory_table_columns(self._db)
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
            if is_pinned is not None:
                existing.is_pinned = bool(is_pinned)
            existing.updated_at = datetime.now(timezone.utc)
            model = existing
        else:
            model = MemoryFactModel(
                category=norm_category,
                key=norm_key,
                content=content.strip(),
                importance=clamped_importance,
                is_active=True,
                is_pinned=bool(is_pinned) if is_pinned is not None else False,
            )
            self._db.add(model)

        await self._db.commit()
        await self._db.refresh(model)
        return _to_fact_entity(model)

    async def set_fact_pinned(
        self,
        key: str,
        is_pinned: bool,
    ) -> MemoryFactEntity | None:
        await ensure_memory_table_columns(self._db)
        norm_key = key.strip().lower()
        if not norm_key:
            return None
        stmt = select(MemoryFactModel).where(
            MemoryFactModel.key == norm_key,
            MemoryFactModel.is_active.is_(True),
        )
        result = await self._db.execute(stmt)
        existing = result.scalars().first()
        if existing is None:
            return None
        existing.is_pinned = bool(is_pinned)
        existing.updated_at = datetime.now(timezone.utc)
        await self._db.commit()
        await self._db.refresh(existing)
        return _to_fact_entity(existing)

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
