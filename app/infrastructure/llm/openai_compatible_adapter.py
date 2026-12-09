import asyncio
import json
import logging
import re
from typing import Any

import httpx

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

RETRYABLE_HTTP_STATUS = {404, 429, 500, 502, 503, 504}
EXHAUSTING_HTTP_STATUS = {404, 429}
AUTH_HTTP_STATUS = {401, 403}
MAX_RETRY_AFTER_WAIT_SECONDS = 10.0


def _parse_retry_after_seconds(headers: httpx.Headers) -> float | None:
    raw = headers.get("retry-after")
    if not raw:
        return None
    try:
        value = float(raw.strip())
    except ValueError:
        return None
    return value if value >= 0 else None


def strip_thinking_blocks(text: str) -> str:
    """Elimina bloques <think>...</think> de modelos de razonamiento."""
    cleaned = re.sub(r"<think>[\s\S]*?</think>", "", text, flags=re.IGNORECASE)
    return cleaned.strip()


def _is_tool_call_validation_error(status_code: int, response_text: str) -> bool:
    """Detecta HTTP 400 de Groq por tool_call malformada (ej. tokens <|...|> fugados)."""
    if status_code != 400:
        return False
    lower = (response_text or "").lower()
    return (
        "tool call validation failed" in lower
        or "tool_use_failed" in lower
        or "attempted to call tool" in lower
    )


class OpenAICompatibleLLMAdapter(LLMProviderPort):
    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        fallback_models: list[str] | None = None,
        timeout_seconds: float | None = None,
        provider_name: str = "groq",
    ) -> None:
        self._api_key = api_key if api_key is not None else settings.GROQ_API_KEY
        raw_base = base_url if base_url is not None else settings.GROQ_BASE_URL
        self._base_url = raw_base.rstrip("/")
        self._model = model if model is not None else settings.GROQ_MODEL
        if fallback_models is not None:
            self._fallback_models = list(fallback_models)
        else:
            self._fallback_models = [
                m for m in settings.groq_model_chain if m != self._model
            ]
        self._timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else settings.GROQ_TIMEOUT_SECONDS
        )
        self._provider_name = provider_name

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
    def build_messages(
        messages: list[dict[str, str]],
        memory_context: str | None = None,
    ) -> list[dict[str, Any]]:
        payload: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": OpenAICompatibleLLMAdapter.build_system_instruction(
                    memory_context
                ),
            }
        ]
        for msg in messages:
            role = msg.get("role", "user")
            if role not in {"user", "assistant", "system"}:
                role = "user"
            payload.append({"role": role, "content": msg.get("content", "")})
        return payload

    @staticmethod
    def build_openai_tools(
        tools: list[SkillDefinition] | None,
    ) -> list[dict[str, Any]] | None:
        if not tools:
            return None
        return [
            {
                "type": "function",
                "function": {
                    "name": defn.name,
                    "description": defn.description,
                    "parameters": defn.parameters_schema,
                },
            }
            for defn in tools
        ]

    @staticmethod
    def _parse_tool_arguments(raw_args: Any) -> dict[str, Any]:
        if isinstance(raw_args, dict):
            return raw_args
        if not raw_args or not isinstance(raw_args, str):
            return {}
        try:
            parsed = json.loads(raw_args)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            logger.warning(
                "Argumentos JSON malformados en tool_call: %r. Usando {}.",
                raw_args,
            )
            return {}

    async def _post_with_fallback(
        self,
        client: httpx.AsyncClient,
        openai_messages: list[dict[str, Any]],
        openai_tools: list[dict[str, Any]] | None,
        candidates: list[str],
        exhausted_models: set[str] | None = None,
    ) -> tuple[dict[str, Any], str]:
        if not candidates:
            raise LLMProviderError(
                "Groq alcanzó temporalmente el límite por minuto. "
                "Espera unos segundos e intenta de nuevo."
                if self._provider_name.lower() == "groq"
                else f"No quedan modelos disponibles en {self._provider_name} para esta petición."
            )

        url = f"{self._base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._api_key.strip()}",
            "Content-Type": "application/json",
        }

        last_exc: Exception | None = None
        saw_rate_limit = False
        for idx, model_id in enumerate(candidates):
            body: dict[str, Any] = {
                "model": model_id,
                "messages": openai_messages,
            }
            if openai_tools:
                body["tools"] = openai_tools
                body["tool_choice"] = "auto"

            try:
                response = await client.post(url, headers=headers, json=body)
                status_code = response.status_code

                if status_code == 429:
                    retry_after = _parse_retry_after_seconds(response.headers)
                    if (
                        retry_after is not None
                        and retry_after <= MAX_RETRY_AFTER_WAIT_SECONDS
                    ):
                        wait_seconds = retry_after + 0.5
                        logger.warning(
                            "Modelo '%s' (%s) respondió HTTP 429 con retry-after=%.2fs. "
                            "Esperando %.2fs para 1 reintento.",
                            model_id,
                            self._provider_name,
                            retry_after,
                            wait_seconds,
                        )
                        await asyncio.sleep(wait_seconds)
                        response = await client.post(url, headers=headers, json=body)
                        status_code = response.status_code

                if status_code in AUTH_HTTP_STATUS:
                    logger.error(
                        "Error de autenticación (%s) en %s con modelo '%s'.",
                        status_code,
                        self._provider_name,
                        model_id,
                    )
                    raise LLMConfigurationError(
                        f"La API key de {self._provider_name} es inválida o no tiene permisos."
                    )

                has_next = idx + 1 < len(candidates)
                if status_code in RETRYABLE_HTTP_STATUS:
                    if status_code == 429:
                        saw_rate_limit = True
                    if exhausted_models is not None and status_code in EXHAUSTING_HTTP_STATUS:
                        exhausted_models.add(model_id)
                    err = LLMProviderError(
                        f"HTTP {status_code} en {self._provider_name} ({model_id})"
                    )
                    last_exc = err
                    if has_next:
                        next_model = candidates[idx + 1]
                        logger.warning(
                            "Modelo '%s' (%s) respondió HTTP %s. Cambiando a respaldo '%s'.",
                            model_id,
                            self._provider_name,
                            status_code,
                            next_model,
                        )
                        continue
                    break

                if _is_tool_call_validation_error(status_code, response.text):
                    logger.warning(
                        "Modelo '%s' (%s) falló validación de tool_call (HTTP 400: %s). "
                        "Reintentando 1 vez con temperature=0.0.",
                        model_id,
                        self._provider_name,
                        response.text[:180],
                    )
                    retry_body = {**body, "temperature": 0.0}
                    response = await client.post(url, headers=headers, json=retry_body)
                    status_code = response.status_code

                    if status_code < 400:
                        data = response.json()
                        actual_model = str(data.get("model") or model_id)
                        return data, actual_model

                    if _is_tool_call_validation_error(status_code, response.text) or status_code in RETRYABLE_HTTP_STATUS:
                        if status_code == 429:
                            saw_rate_limit = True
                        last_exc = LLMProviderError(
                            f"HTTP {status_code} en {self._provider_name} ({model_id}): {response.text[:180]}"
                        )
                        if has_next:
                            next_model = candidates[idx + 1]
                            logger.warning(
                                "Reintento con temperature=0.0 también falló en '%s' (%s, HTTP %s). "
                                "Cambiando a respaldo '%s'.",
                                model_id,
                                self._provider_name,
                                status_code,
                                next_model,
                            )
                            continue
                        break

                if status_code >= 400:
                    raise LLMProviderError(
                        f"Error HTTP {status_code} desde {self._provider_name}: {response.text[:200]}"
                    )

                data = response.json()
                actual_model = str(data.get("model") or model_id)
                return data, actual_model

            except LLMConfigurationError:
                raise
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                last_exc = exc
                has_next = idx + 1 < len(candidates)
                if has_next:
                    next_model = candidates[idx + 1]
                    logger.warning(
                        "Modelo '%s' (%s) falló por red/timeout (%s). Cambiando a respaldo '%s'.",
                        model_id,
                        self._provider_name,
                        type(exc).__name__,
                        next_model,
                    )
                    continue
                break
            except LLMProviderError:
                raise
            except Exception as exc:
                last_exc = exc
                break

        logger.error(
            "Todos los modelos de %s fallaron (%s). Último error: %s",
            self._provider_name,
            " -> ".join(candidates),
            last_exc,
        )
        if saw_rate_limit and self._provider_name.lower() == "groq":
            raise LLMProviderError(
                "Groq alcanzó temporalmente el límite por minuto. "
                "Espera unos segundos e intenta de nuevo."
            ) from last_exc
        raise LLMProviderError(
            f"No se pudo obtener respuesta de {self._provider_name} en este momento."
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
        if not self._api_key or not self._api_key.strip():
            raise LLMConfigurationError(
                f"API key de {self._provider_name} no está configurada en el entorno."
            )

        openai_messages = self.build_messages(messages, memory_context)
        openai_tools = self.build_openai_tools(tools)
        candidates = self.model_chain
        active_model = candidates[0] if candidates else self._model
        exhausted_models: set[str] = set()
        traces: list[ToolExecutionTrace] = []

        def _available_candidates() -> list[str]:
            ordered = [active_model] + [m for m in candidates if m != active_model]
            return [m for m in ordered if m not in exhausted_models]

        async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
            for _ in range(max(1, max_tool_rounds)):
                if on_event is not None:
                    await on_event(
                        AgentEvent(
                            event="status",
                            status=AgentStatus.THINKING,
                        )
                    )

                data, used_model = await self._post_with_fallback(
                    client=client,
                    openai_messages=openai_messages,
                    openai_tools=openai_tools,
                    candidates=_available_candidates(),
                    exhausted_models=exhausted_models,
                )
                active_model = used_model

                choices = data.get("choices") or []
                if not choices:
                    raise LLMProviderError(
                        f"{self._provider_name} devolvió una respuesta sin opciones."
                    )

                assistant_msg = choices[0].get("message") or {}
                tool_calls = assistant_msg.get("tool_calls") or []

                if not tool_calls or tool_executor is None:
                    raw_text = str(assistant_msg.get("content") or "")
                    text = strip_thinking_blocks(raw_text)
                    if not text:
                        raise LLMProviderError(
                            f"{self._provider_name} devolvió una respuesta vacía."
                        )
                    return LLMReply(
                        text=text,
                        model=active_model,
                        tools_used=traces,
                    )

                openai_messages.append(
                    {
                        "role": "assistant",
                        "content": assistant_msg.get("content"),
                        "tool_calls": tool_calls,
                    }
                )

                for tc in tool_calls:
                    tc_id = str(tc.get("id") or "")
                    fn_obj = tc.get("function") or {}
                    fn_name = str(fn_obj.get("name") or "")
                    fn_args = self._parse_tool_arguments(fn_obj.get("arguments"))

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

                    openai_messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc_id,
                            "content": json.dumps(result, ensure_ascii=False),
                        }
                    )

            # Cierre limpio anti-bucle: sintetizar respuesta natural sin herramientas
            openai_messages.append(
                {
                    "role": "system",
                    "content": (
                        "Ya no puedes llamar más herramientas en este turno. "
                        "Responde ahora de forma natural, breve y honesta usando la información obtenida."
                    ),
                }
            )
            final_data, used_model = await self._post_with_fallback(
                client=client,
                openai_messages=openai_messages,
                openai_tools=None,
                candidates=_available_candidates(),
                exhausted_models=exhausted_models,
            )
            active_model = used_model
            final_choices = final_data.get("choices") or []
            final_msg = final_choices[0].get("message") if final_choices else {}
            final_text = strip_thinking_blocks(str((final_msg or {}).get("content") or ""))
            if not final_text:
                final_text = (
                    "No logré encontrar el dato exacto en este momento, "
                    "¿quieres que intentemos buscarlo de otra forma?"
                )

            return LLMReply(
                text=final_text,
                model=active_model,
                tools_used=traces,
            )
