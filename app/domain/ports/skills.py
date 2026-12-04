from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from app.domain.ports.repositories import MemoryRepositoryPort


@dataclass
class SkillContext:
    session_id: str
    channel: str = "api"
    memory_repo: MemoryRepositoryPort | None = None


@dataclass(frozen=True)
class SkillDefinition:
    name: str
    description: str
    parameters_schema: dict[str, Any]


class BaseSkillPort(ABC):
    name: str
    description: str
    parameters_schema: dict[str, Any]

    def get_definition(self) -> SkillDefinition:
        return SkillDefinition(
            name=self.name,
            description=self.description,
            parameters_schema=self.parameters_schema,
        )

    @abstractmethod
    async def execute(
        self,
        context: SkillContext,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Ejecuta la skill y devuelve un diccionario serializable."""


class SkillRegistryPort(ABC):
    @abstractmethod
    def register(self, skill: BaseSkillPort) -> None:
        """Registra una skill evitando duplicados."""

    @abstractmethod
    def get(self, name: str) -> BaseSkillPort | None:
        """Obtiene una skill por nombre."""

    @abstractmethod
    def list_names(self) -> list[str]:
        """Lista los nombres de las skills registradas."""

    @abstractmethod
    def list_definitions(self) -> list[SkillDefinition]:
        """Devuelve las definiciones puras de todas las skills registradas."""

    @abstractmethod
    async def execute(
        self,
        name: str,
        context: SkillContext,
        arguments: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Ejecuta una skill por nombre."""
