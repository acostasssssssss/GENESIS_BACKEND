from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from google.genai import types
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass
class SkillContext:
    db: AsyncSession
    session_id: str
    channel: str = "api"


class BaseSkill(ABC):
    name: str
    description: str
    parameters_schema: dict[str, Any]

    def to_gemini_declaration(self) -> types.FunctionDeclaration:
        return types.FunctionDeclaration(
            name=self.name,
            description=self.description,
            parameters_json_schema=self.parameters_schema,
        )

    @abstractmethod
    async def execute(
        self,
        context: SkillContext,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Ejecuta la habilidad y devuelve un diccionario serializable a JSON."""
