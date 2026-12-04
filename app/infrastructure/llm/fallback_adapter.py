import logging

from app.domain.entities.events import EventCallback
from app.domain.exceptions import LLMConfigurationError, LLMProviderError
from app.domain.ports.llm import LLMProviderPort, LLMReply, ToolExecutor
from app.domain.ports.skills import SkillDefinition

logger = logging.getLogger(__name__)


class FallbackLLMProvider(LLMProviderPort):
    def __init__(self, providers: list[LLMProviderPort]) -> None:
        if not providers:
            raise LLMConfigurationError(
                "Debe configurarse al menos un proveedor de LLM."
            )
        self._providers = list(providers)

    @property
    def model_name(self) -> str:
        return self._providers[0].model_name

    async def generate_reply(
        self,
        messages: list[dict[str, str]],
        memory_context: str | None = None,
        tools: list[SkillDefinition] | None = None,
        tool_executor: ToolExecutor | None = None,
        max_tool_rounds: int = 5,
        on_event: EventCallback | None = None,
    ) -> LLMReply:
        last_exc: Exception | None = None
        for idx, provider in enumerate(self._providers):
            try:
                return await provider.generate_reply(
                    messages=messages,
                    memory_context=memory_context,
                    tools=tools,
                    tool_executor=tool_executor,
                    max_tool_rounds=max_tool_rounds,
                    on_event=on_event,
                )
            except (LLMProviderError, LLMConfigurationError) as exc:
                last_exc = exc
                has_next = idx + 1 < len(self._providers)
                if has_next:
                    next_provider = self._providers[idx + 1]
                    logger.warning(
                        "Proveedor LLM '%s' (%s) falló: %s. Cambiando automáticamente a '%s' (%s).",
                        type(provider).__name__,
                        provider.model_name,
                        exc,
                        type(next_provider).__name__,
                        next_provider.model_name,
                    )
                    continue
                raise

        if isinstance(last_exc, (LLMConfigurationError, LLMProviderError)):
            raise last_exc
        raise LLMProviderError(
            "Todos los proveedores de IA configurados fallaron en este momento."
        )
