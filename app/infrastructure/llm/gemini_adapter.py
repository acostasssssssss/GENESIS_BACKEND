import asyncio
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
from app.infrastructure.config.prompts import build_genesis_system_prompt
from app.infrastructure.config.settings import settings

logger = logging.getLogger(__name__)


def _is_auth_error(exc: Exception) -> bool:
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if code in {401, 403}:
        return True
    msg = str(exc).upper()
    return (
        "API_KEY_INVALID" in msg
        or "INVALID_API_KEY" in msg
        or "PERMISSION_DENIED" in msg
        or "UNAUTHENTICATED" in msg
        or "401" in msg
        or "403" in msg
    )


def _is_retryable_fallback_error(exc: Exception) -> bool:
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError, ConnectionError, OSError)):
        return True
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    if code in {429, 500, 502, 503, 504}:
        return True
    msg = str(exc).upper()
    retry_tokens = (
        "503",
        "UNAVAILABLE",
        "429",
        "RESOURCE_EXHAUSTED",
        "500",
        "502",
        "504",
        "DEADLINE_EXCEEDED",
        "OVERLOADED",
        "TIMEOUT",
        "TEMPORARILY",
        "CONNECTION",
    )
    return any(token in msg for token in retry_tokens)


class GeminiLLMAdapter(LLMProviderPort):
    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        fallback_models: list[str] | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        self._api_key = api_key if api_key is not None else settings.GEMINI_API_KEY
        self._model = model if model is not None else settings.GEMINI_MODEL
        if fallback_models is not None:
            self._fallback_models = list(fallback_models)
        else:
            self._fallback_models = [
                m for m in settings.gemini_model_chain if m != self._model
            ]
        self._timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else settings.GEMINI_TIMEOUT_SECONDS
        )
        self._client: genai.Client | None = None

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def model_chain(self) -> list[str]:
        chain: list[str] = []
        seen: set[str] = set()
        for candidate in [self._model, *self._fallback_models]:
            cleaned = candidate.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                chain.append(cleaned)
        return chain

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
        base_prompt = build_genesis_system_prompt(genesis_mode=settings.genesis_mode)
        if not memory_context or not memory_context.strip():
            return base_prompt
        return (
            f"{base_prompt}\n\n"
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

    async def _call_with_fallback(
        self,
        client: genai.Client,
        contents: list[types.Content],
        config: types.GenerateContentConfig,
        candidates: list[str],
    ) -> tuple[Any, str]:
        last_exc: Exception | None = None
        for idx, model_id in enumerate(candidates):
            try:
                response = await asyncio.wait_for(
                    client.aio.models.generate_content(
                        model=model_id,
                        contents=contents,
                        config=config,
                    ),
                    timeout=self._timeout_seconds,
                )
                return response, model_id
            except Exception as exc:
                last_exc = exc
                if _is_auth_error(exc):
                    logger.error(
                        "Error de autenticación en Gemini API con modelo '%s': %s",
                        model_id,
                        exc,
                    )
                    raise LLMConfigurationError(
                        "La clave GEMINI_API_KEY es inválida o no tiene permisos."
                    ) from exc

                has_next = idx + 1 < len(candidates)
                if has_next and _is_retryable_fallback_error(exc):
                    next_model = candidates[idx + 1]
                    reason = (
                        f"timeout ({self._timeout_seconds}s)"
                        if isinstance(exc, (asyncio.TimeoutError, TimeoutError))
                        else str(exc)
                    )
                    logger.warning(
                        "Modelo '%s' falló (%s). Cambiando automáticamente a respaldo '%s'.",
                        model_id,
                        reason,
                        next_model,
                    )
                    continue

                if not has_next:
                    break
                # Otros errores no recuperables tampoco deberían ocultar la causa
                break

        logger.error(
            "Todos los modelos de la cadena Gemini fallaron (%s). Último error: %s",
            " -> ".join(candidates),
            last_exc,
        )
        raise LLMProviderError(
            "No pude conectarme con el motor de IA en este momento. Intenta de nuevo en unos segundos."
        ) from last_exc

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

        candidates = self.model_chain
        active_model = candidates[0] if candidates else self._model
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

                # Priorizar el último modelo que respondió bien si ya hubo fallback en una ronda anterior
                ordered_candidates = [active_model] + [
                    m for m in candidates if m != active_model
                ]
                response, used_model = await self._call_with_fallback(
                    client=client,
                    contents=contents,
                    config=config,
                    candidates=ordered_candidates,
                )
                active_model = used_model

                function_calls = getattr(response, "function_calls", None) or []
                if not function_calls or tool_executor is None:
                    text = (getattr(response, "text", None) or "").strip()
                    if not text:
                        raise LLMProviderError("Gemini devolvió una respuesta vacía.")
                    return LLMReply(
                        text=text,
                        model=active_model,
                        tools_used=traces,
                    )

                resp_candidates = getattr(response, "candidates", None) or []
                if (
                    resp_candidates
                    and getattr(resp_candidates[0], "content", None) is not None
                ):
                    contents.append(resp_candidates[0].content)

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
                model=active_model,
                tools_used=traces,
            )
        except (LLMConfigurationError, LLMProviderError):
            raise
        except Exception as exc:
            logger.exception("Error inesperado en GeminiLLMAdapter.")
            raise LLMProviderError(
                "No pude conectarme con el motor de IA en este momento. Intenta de nuevo en unos segundos."
            ) from exc


gemini_adapter = GeminiLLMAdapter()
