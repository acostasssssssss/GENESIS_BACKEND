from typing import Any

from app.domain.ports.skills import BaseSkillPort, SkillContext


class SaveMemoryFactSkill(BaseSkillPort):
    name = "save_memory_fact"
    description = (
        "Guarda o actualiza un hecho importante en la memoria a largo plazo de GÉNESIS. "
        "Úsala cuando el usuario pida recordar un dato relevante, preferencia personal, "
        "regla de trabajo o información clave sobre sus proyectos para futuras sesiones."
    )
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "category": {
                "type": "string",
                "enum": ["profile", "project", "preference", "rule", "general"],
                "description": "Categoría del hecho a recordar.",
            },
            "key": {
                "type": "string",
                "description": "Identificador corto tipo slug (ej. 'proyecto_principal').",
            },
            "content": {
                "type": "string",
                "description": "Contenido concreto del hecho a almacenar.",
            },
            "importance": {
                "type": "integer",
                "minimum": 1,
                "maximum": 5,
                "description": "Nivel de importancia de 1 a 5 (opcional, por defecto 3).",
            },
        },
        "required": ["category", "key", "content"],
    }

    async def execute(
        self,
        context: SkillContext,
        **kwargs: Any,
    ) -> dict[str, Any]:
        if context.memory_repo is None:
            return {"error": "MemoryRepositoryPort no disponible en el contexto."}

        category = str(kwargs["category"])
        key = str(kwargs["key"])
        content = str(kwargs["content"])
        importance = int(kwargs.get("importance", 3))

        fact = await context.memory_repo.upsert_fact(
            category=category,
            key=key,
            content=content,
            importance=importance,
        )
        return {
            "saved": True,
            "id": fact.id,
            "category": fact.category,
            "key": fact.key,
            "content": fact.content,
        }
