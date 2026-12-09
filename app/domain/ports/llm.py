from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from app.domain.entities.events import EventCallback
from app.domain.entities.rate_limit import LlmRateLimitInfo
from app.domain.ports.skills import SkillDefinition

ToolExecutor = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class ToolExecutionTrace:
    name: str
    arguments: dict[str, Any]
    result: dict[str, Any]


@dataclass(frozen=True)
class LLMReply:
    text: str
    model: str
    tools_used: list[ToolExecutionTrace] = field(default_factory=list)
    rate_limit: LlmRateLimitInfo | None = None


class LLMProviderPort(ABC):
    @property
    @abstractmethod
    def model_name(self) -> str:
        """Nombre del modelo activo en el proveedor."""

    @abstractmethod
    async def generate_reply(
        self,
        messages: list[dict[str, str]],
        memory_context: str | None = None,
        tools: list[SkillDefinition] | None = None,
        tool_executor: ToolExecutor | None = None,
        max_tool_rounds: int = 5,
        on_event: EventCallback | None = None,
    ) -> LLMReply:
        """Genera una respuesta, soportando ciclo de function calling con skills."""
