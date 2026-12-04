from typing import Any

from app.domain.ports.skills import BaseSkillPort, SkillContext


class SaveMemoryFactSkill(BaseSkillPort):
    name = "save_memory_fact"
    description = (
        "Guarda o actualiza un hecho importante y duradero en la memoria a largo plazo de GÉNESIS. "
        "Úsala de forma proactiva cuando el usuario comparta datos clave sobre sí mismo (ciudad, nombre, "
        "proyectos, stack técnico, metas, preferencias o rutinas) o cuando pida recordar o corregir algo."
    )
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "category": {
                "type": "string",
                "enum": [
                    "identidad",
                    "proyectos",
                    "preferencias",
                    "rutina",
                    "general",
                ],
                "description": "Categoría del hecho a recordar.",
            },
            "key": {
                "type": "string",
                "description": "Identificador corto tipo slug (ej. 'ciudad', 'proyecto_principal', 'rol_profesional').",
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

        category = str(kwargs.get("category", "general"))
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


class DeleteMemoryFactSkill(BaseSkillPort):
    name = "delete_memory_fact"
    description = (
        "Elimina un hecho guardado previamente en la memoria a largo plazo de GÉNESIS "
        "usando su clave (`key`). Úsala cuando el usuario pida olvidar o borrar un dato guardado."
    )
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "key": {
                "type": "string",
                "description": "Clave corta tipo slug del recuerdo a eliminar (ej. 'ciudad', 'proyecto_principal').",
            },
        },
        "required": ["key"],
    }

    async def execute(
        self,
        context: SkillContext,
        **kwargs: Any,
    ) -> dict[str, Any]:
        if context.memory_repo is None:
            return {"error": "MemoryRepositoryPort no disponible en el contexto."}

        key = str(kwargs["key"]).strip().lower()
        deleted = await context.memory_repo.delete_fact_by_key(key)
        return {
            "deleted": deleted,
            "key": key,
        }
