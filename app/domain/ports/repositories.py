from abc import ABC, abstractmethod

from app.domain.entities.conversation import ConversationSessionEntity, MessageEntity
from app.domain.entities.memory import MemoryFactEntity


class ConversationRepositoryPort(ABC):
    @abstractmethod
    async def get_session(self, session_id: str) -> ConversationSessionEntity | None:
        """Obtiene una sesión por su ID o None si no existe."""

    @abstractmethod
    async def get_or_create_session(
        self,
        session_id: str | None = None,
        channel: str = "api",
    ) -> ConversationSessionEntity:
        """Obtiene una sesión existente o crea una nueva."""

    @abstractmethod
    async def save_message(
        self,
        session_id: str,
        role: str,
        content: str,
        model: str | None = None,
    ) -> MessageEntity:
        """Guarda un mensaje en la sesión y actualiza updated_at."""

    @abstractmethod
    async def get_recent_messages(
        self,
        session_id: str,
        limit: int = 20,
    ) -> list[MessageEntity]:
        """Devuelve los últimos N mensajes en orden cronológico."""


class MemoryRepositoryPort(ABC):
    @abstractmethod
    async def get_active_facts(self, limit: int = 20) -> list[MemoryFactEntity]:
        """Devuelve los hechos activos ordenados por importancia y fecha."""

    @abstractmethod
    async def list_facts(
        self,
        category: str | None = None,
        limit: int = 100,
    ) -> list[MemoryFactEntity]:
        """Lista los hechos activos, opcionalmente filtrados por categoría."""

    @abstractmethod
    async def upsert_fact(
        self,
        category: str,
        key: str,
        content: str,
        importance: int = 3,
        is_pinned: bool | None = None,
    ) -> MemoryFactEntity:
        """Crea o actualiza un hecho activo por clave normalizada."""

    async def set_fact_pinned(
        self,
        key: str,
        is_pinned: bool,
    ) -> MemoryFactEntity | None:
        """Fija o desfija un hecho activo por su clave normalizada."""
        return None

    @abstractmethod
    async def delete_fact_by_id(self, fact_id: int) -> bool:
        """Elimina un hecho por su ID. Retorna True si existía."""

    @abstractmethod
    async def delete_fact_by_key(self, key: str) -> bool:
        """Elimina un hecho activo por su clave normalizada. Retorna True si existía."""
