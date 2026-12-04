import logging
from typing import Any

from google import genai
from google.genai import types

from app.domain.entities.events import AgentEvent, AgentStatus, EventCallback
from app.domain.exceptions import LLMConfigurationError, LLMProviderError
from app.domain.ports.llm import (
    LLMProviderPort,
    LLMReply,
    ToolExecutionTrace,
    ToolExecutor,
)
from app.domain.ports.skills import SkillDefinition
from app.infrastructure.config.prompts import GENESIS_SYSTEM_PROMPT
from app.infrastructure.config.settings import settings

logger = logging.getLogger(__name__)


class GeminiLLMAdapter(LLMProviderPort):
    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        self._api_key = api_key if api_key is not None else settings.GEMINI_API_KEY
        self._model = model if model is not None else settings.GEMINI_MODEL
        self._client: genai.Client | None = None

    @property
    def model_name(self) -> str:
        return self._model

    def _get_client(self) -> genai.Client:
        if not self._api_key or not self._api_key.strip():
            raise LLMConfigurationError(
                "GEMINI_API_KEY no está configurada en el entorno."
            )
        if self._client is None:
            self._client = genai.Client(api_key=self._api_key.strip())
        return self._client

    @staticmethod
    def build_contents(messages: list[dict[str, str]]) -> list[types.Content]:
        role_map = {
            "user": "user",
            "assistant": "model",
        }
        contents: list[types.Content] = []
        for msg in messages:
            mapped_role = role_map.get(msg.get("role", ""), "user")
            text = msg.get("content", "")
            contents.append(
                types.Content(
                    role=mapped_role,
                    parts=[types.Part.from_text(text=text)],
                )
            )
        return contents

    @staticmethod
    def build_system_instruction(memory_context: str | None = None) -> str:
        if not memory_context or not memory_context.strip():
            return GENESIS_SYSTEM_PROMPT
        return (
            f"{GENESIS_SYSTEM_PROMPT}\n\n"
            f"Contexto de memoria a largo plazo sobre Carlos y sus proyectos:\n"
            f"{memory_context.strip()}"
        )

    @staticmethod
    def build_gemini_tools(
        tools: list[SkillDefinition] | None,
    ) -> list[types.Tool] | None:
        if not tools:
            return None
        declarations = [
            types.FunctionDeclaration(
                name=defn.name,
                description=defn.description,
                parameters_json_schema=defn.parameters_schema,
            )
            for defn in tools
        ]
        return [types.Tool(function_declarations=declarations)]

    async def generate_reply(
        self,
        messages: list[dict[str, str]],
        memory_context: str | None = None,
        tools: list[SkillDefinition] | None = None,
        tool_executor: ToolExecutor | None = None,
        max_tool_rounds: int = 5,
        on_event: EventCallback | None = None,
    ) -> LLMReply:
        client = self._get_client()
        contents = self.build_contents(messages)
        system_instruction = self.build_system_instruction(memory_context)
        gemini_tools = self.build_gemini_tools(tools)

        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            tools=gemini_tools,
        )

        traces: list[ToolExecutionTrace] = []

        try:
            for _ in range(max(1, max_tool_rounds)):
                if on_event is not None:
                    await on_event(
                        AgentEvent(
                            event="status",
                            status=AgentStatus.THINKING,
                        )
                    )

                response = await client.aio.models.generate_content(
                    model=self._model,
                    contents=contents,
                    config=config,
                )

                function_calls = getattr(response, "function_calls", None) or []
                if not function_calls or tool_executor is None:
                    text = (getattr(response, "text", None) or "").strip()
                    if not text:
                        raise LLMProviderError("Gemini devolvió una respuesta vacía.")
                    return LLMReply(
                        text=text,
                        model=self._model,
                        tools_used=traces,
                    )

                candidates = getattr(response, "candidates", None) or []
                if candidates and getattr(candidates[0], "content", None) is not None:
                    contents.append(candidates[0].content)

                response_parts: list[types.Part] = []
                for fc in function_calls:
                    fn_name = fc.name
                    fn_args: dict[str, Any] = dict(fc.args or {})

                    if on_event is not None:
                        await on_event(
                            AgentEvent(
                                event="skill_start",
                                status=AgentStatus.RUNNING_SKILL,
                                data={"skill": fn_name, "arguments": fn_args},
                            )
                        )

                    result = await tool_executor(fn_name, fn_args)
                    traces.append(
                        ToolExecutionTrace(
                            name=fn_name,
                            arguments=fn_args,
                            result=result,
                        )
                    )

                    if on_event is not None:
                        await on_event(
                            AgentEvent(
                                event="skill_end",
                                status=AgentStatus.THINKING,
                                data={"skill": fn_name},
                            )
                        )

                    response_parts.append(
                        types.Part.from_function_response(
                            name=fn_name,
                            response={"result": result},
                        )
                    )

                contents.append(types.Content(role="user", parts=response_parts))

            return LLMReply(
                text=(
                    "Se alcanzó el límite máximo de ejecución de herramientas "
                    "antes de generar una respuesta final."
                ),
                model=self._model,
                tools_used=traces,
            )
        except (LLMConfigurationError, LLMProviderError):
            raise
        except Exception as exc:
            logger.exception("Error al comunicarse con Gemini API.")
            raise LLMProviderError(
                "No se pudo obtener respuesta del modelo de IA en este momento."
            ) from exc


gemini_adapter = GeminiLLMAdapter()
