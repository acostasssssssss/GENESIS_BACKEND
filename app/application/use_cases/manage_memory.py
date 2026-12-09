from app.domain.entities.memory import MemoryFactEntity
from app.domain.ports.repositories import MemoryRepositoryPort

VALID_CATEGORIES = {
    "identidad",
    "proyectos",
    "preferencias",
    "rutina",
    "general",
    "profile",
    "project",
    "preference",
    "rule",
}


class ManageMemoryUseCase:
    def __init__(self, memory_repo: MemoryRepositoryPort) -> None:
        self._memory_repo = memory_repo

    async def list_facts(
        self,
        category: str | None = None,
        limit: int = 100,
    ) -> list[MemoryFactEntity]:
        cleaned_cat = category.strip().lower() if category and category.strip() else None
        return await self._memory_repo.list_facts(category=cleaned_cat, limit=limit)

    async def save_fact(
        self,
        category: str,
        key: str,
        content: str,
        importance: int = 3,
        is_pinned: bool | None = None,
    ) -> MemoryFactEntity:
        norm_key = key.strip().lower().replace(" ", "_")
        norm_content = content.strip()
        if not norm_key:
            raise ValueError("La clave del recuerdo ('key') no puede estar vacía.")
        if not norm_content:
            raise ValueError("El contenido del recuerdo ('content') no puede estar vacío.")

        norm_cat = (category or "general").strip().lower()
        if norm_cat not in VALID_CATEGORIES:
            norm_cat = "general"

        if is_pinned is not None:
            return await self._memory_repo.upsert_fact(
                category=norm_cat,
                key=norm_key,
                content=norm_content,
                importance=importance,
                is_pinned=bool(is_pinned),
            )
        return await self._memory_repo.upsert_fact(
            category=norm_cat,
            key=norm_key,
            content=norm_content,
            importance=importance,
        )

    async def set_pinned(self, key: str, is_pinned: bool) -> MemoryFactEntity | None:
        norm_key = key.strip().lower().replace(" ", "_")
        if not norm_key:
            raise ValueError("La clave del recuerdo ('key') no puede estar vacía.")
        return await self._memory_repo.set_fact_pinned(
            key=norm_key,
            is_pinned=bool(is_pinned),
        )

    async def delete_fact(self, fact_id: int) -> bool:
        return await self._memory_repo.delete_fact_by_id(fact_id)
