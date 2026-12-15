import asyncio
import json
import logging
import re
import time
from typing import Any

import httpx

from app.domain.entities.events import AgentEvent, AgentStatus, EventCallback
from app.domain.entities.rate_limit import LlmRateLimitInfo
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

RETRYABLE_HTTP_STATUS = {404, 429, 500, 502, 503, 504}
EXHAUSTING_HTTP_STATUS = {404, 429}
AUTH_HTTP_STATUS = {401, 403}
MAX_RETRY_AFTER_WAIT_SECONDS = 10.0
MAX_TPD_COOLDOWN_SECONDS = 900.0
DEFAULT_SHOULD_NOT_RETRY_COOLDOWN_SECONDS = 300.0

_MODEL_COOLDOWNS: dict[tuple[str, str], float] = {}


def clear_model_cooldowns() -> None:
    """Limpia los cooldowns en memoria de modelos bloqueados por TPD."""
    _MODEL_COOLDOWNS.clear()


def set_model_cooldown(provider_name: str, model_id: str, seconds: float) -> None:
    key = (provider_name.strip().lower(), model_id.strip())
    if seconds > 0:
        _MODEL_COOLDOWNS[key] = time.monotonic() + seconds


def is_model_in_cooldown(provider_name: str, model_id: str) -> bool:
    key = (provider_name.strip().lower(), model_id.strip())
    until = _MODEL_COOLDOWNS.get(key)
    if until is None:
        return False
    if time.monotonic() >= until:
        _MODEL_COOLDOWNS.pop(key, None)
        return False
    return True


_GROQ_DURATION_TOKEN_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(ms|h|m|s)",
    re.IGNORECASE,
)


def _parse_groq_duration_seconds(raw: str | None) -> float | None:
    """Convierte duraciones de headers de Groq ('26.384s', '500ms', '1m26.4s', '1h2m3s', '28') a segundos."""
    if raw is None:
        return None
    cleaned = str(raw).strip()
    if not cleaned:
        return None

    # Número simple (ej. retry-after: "28" o "12.5")
    try:
        numeric = float(cleaned)
        return round(numeric, 4) if numeric >= 0 else None
    except ValueError:
        pass

    matches = list(_GROQ_DURATION_TOKEN_RE.finditer(cleaned))
    if not matches:
        return None

    # Asegurar que toda la cadena sea únicamente tokens válidos de duración
    consumed = "".join(m.group(0) for m in matches)
    if re.sub(r"\s+", "", consumed).lower() != re.sub(r"\s+", "", cleaned).lower():
        return None

    total_seconds = 0.0
    for match in matches:
        val = float(match.group(1))
        unit = match.group(2).lower()
        if unit == "h":
            total_seconds += val * 3600.0
        elif unit == "m":
            total_seconds += val * 60.0
        elif unit == "s":
            total_seconds += val
        elif unit == "ms":
            total_seconds += val / 1000.0

    return round(total_seconds, 4) if total_seconds >= 0 else None


def _parse_optional_int(raw: str | None) -> int | None:
    if raw is None:
        return None
    cleaned = str(raw).strip()
    if not cleaned:
        return None
    try:
        return int(cleaned)
    except ValueError:
        try:
            return int(float(cleaned))
        except ValueError:
            return None


def _extract_rate_limit_info(
    headers: httpx.Headers | dict[str, Any] | None,
    provider: str,
    model: str,
) -> LlmRateLimitInfo | None:
    if not headers:
        return None
    lower_map = {str(k).lower(): str(v) for k, v in headers.items()}

    limit_tokens = _parse_optional_int(lower_map.get("x-ratelimit-limit-tokens"))
    remaining_tokens = _parse_optional_int(lower_map.get("x-ratelimit-remaining-tokens"))
    reset_tokens = _parse_groq_duration_seconds(lower_map.get("x-ratelimit-reset-tokens"))
    if reset_tokens is None:
        reset_tokens = _parse_groq_duration_seconds(lower_map.get("retry-after"))
    limit_requests = _parse_optional_int(lower_map.get("x-ratelimit-limit-requests"))
    remaining_requests = _parse_optional_int(lower_map.get("x-ratelimit-remaining-requests"))

    if (
        limit_tokens is None
        and remaining_tokens is None
        and reset_tokens is None
        and limit_requests is None
        and remaining_requests is None
    ):
        return None

    return LlmRateLimitInfo(
        provider=provider,
        model=model,
        limit_tokens=limit_tokens,
        remaining_tokens=remaining_tokens,
        reset_tokens_seconds=reset_tokens,
        limit_requests=limit_requests,
        remaining_requests=remaining_requests,
    )


def _parse_retry_after_seconds(headers: httpx.Headers) -> float | None:
    raw = headers.get("retry-after")
    return _parse_groq_duration_seconds(raw)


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
        base_prompt = build_genesis_system_prompt(genesis_mode=settings.genesis_mode)
        if not memory_context or not memory_context.strip():
            return base_prompt
        return (
            f"{base_prompt}\n\n"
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
    ) -> tuple[dict[str, Any], str, LlmRateLimitInfo | None]:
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

        # Saltar modelos bloqueados por cuota diaria (TPD cooldown) si hay alternativas libres
        active_candidates = [
            m for m in candidates if not is_model_in_cooldown(self._provider_name, m)
        ]
        if not active_candidates:
            active_candidates = list(candidates)

        last_exc: Exception | None = None
        last_rate_limit: LlmRateLimitInfo | None = None
        saw_rate_limit = False
        for idx, model_id in enumerate(active_candidates):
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
                captured_rl = _extract_rate_limit_info(
                    response.headers,
                    provider=self._provider_name,
                    model=model_id,
                )
                if captured_rl is not None:
                    last_rate_limit = captured_rl

                if status_code == 429:
                    retry_after = _parse_retry_after_seconds(response.headers)
                    should_retry_hdr = (
                        str(response.headers.get("x-should-retry") or "").strip().lower()
                    )
                    should_not_retry = should_retry_hdr == "false"

                    if should_not_retry or (
                        retry_after is not None and retry_after > 60.0
                    ):
                        cooldown_s = (
                            min(retry_after, MAX_TPD_COOLDOWN_SECONDS)
                            if (retry_after is not None and retry_after > 60.0)
                            else DEFAULT_SHOULD_NOT_RETRY_COOLDOWN_SECONDS
                        )
                        set_model_cooldown(self._provider_name, model_id, cooldown_s)
                        logger.warning(
                            "Modelo '%s' (%s) bloqueado por cuota (HTTP 429, retry-after=%s, x-should-retry=%s). "
                            "Cooldown activo por %.0fs.",
                            model_id,
                            self._provider_name,
                            retry_after,
                            should_retry_hdr or "unset",
                            cooldown_s,
                        )
                    elif (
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
                        retry_rl = _extract_rate_limit_info(
                            response.headers,
                            provider=self._provider_name,
                            model=model_id,
                        )
                        if retry_rl is not None:
                            last_rate_limit = retry_rl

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

                has_next = idx + 1 < len(active_candidates)
                if status_code in RETRYABLE_HTTP_STATUS:
                    if status_code == 429:
                        saw_rate_limit = True
                    if exhausted_models is not None and status_code in EXHAUSTING_HTTP_STATUS:
                        exhausted_models.add(model_id)
                    err = LLMProviderError(
                        f"HTTP {status_code} en {self._provider_name} ({model_id})",
                        rate_limit=last_rate_limit,
                    )
                    last_exc = err
                    if has_next:
                        next_model = active_candidates[idx + 1]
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
                    retry_rl = _extract_rate_limit_info(
                        response.headers,
                        provider=self._provider_name,
                        model=model_id,
                    )
                    if retry_rl is not None:
                        last_rate_limit = retry_rl

                    if status_code < 400:
                        data = response.json()
                        actual_model = str(data.get("model") or model_id)
                        final_rl = _extract_rate_limit_info(
                            response.headers,
                            provider=self._provider_name,
                            model=actual_model,
                        ) or last_rate_limit
                        return data, actual_model, final_rl

                    if _is_tool_call_validation_error(status_code, response.text) or status_code in RETRYABLE_HTTP_STATUS:
                        if status_code == 429:
                            saw_rate_limit = True
                        last_exc = LLMProviderError(
                            f"HTTP {status_code} en {self._provider_name} ({model_id}): {response.text[:180]}",
                            rate_limit=last_rate_limit,
                        )
                        if has_next:
                            next_model = active_candidates[idx + 1]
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
                        f"Error HTTP {status_code} desde {self._provider_name}: {response.text[:200]}",
                        rate_limit=last_rate_limit,
                    )

                data = response.json()
                actual_model = str(data.get("model") or model_id)
                final_rl = _extract_rate_limit_info(
                    response.headers,
                    provider=self._provider_name,
                    model=actual_model,
                ) or last_rate_limit
                return data, actual_model, final_rl

            except LLMConfigurationError:
                raise
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                last_exc = exc
                has_next = idx + 1 < len(active_candidates)
                if has_next:
                    next_model = active_candidates[idx + 1]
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
                "Espera unos segundos e intenta de nuevo.",
                rate_limit=last_rate_limit,
            ) from last_exc
        raise LLMProviderError(
            f"No se pudo obtener respuesta de {self._provider_name} en este momento.",
            rate_limit=last_rate_limit,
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
        latest_rate_limit: LlmRateLimitInfo | None = None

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

                data, used_model, step_rl = await self._post_with_fallback(
                    client=client,
                    openai_messages=openai_messages,
                    openai_tools=openai_tools,
                    candidates=_available_candidates(),
                    exhausted_models=exhausted_models,
                )
                active_model = used_model
                if step_rl is not None:
                    latest_rate_limit = step_rl

                choices = data.get("choices") or []
                if not choices:
                    raise LLMProviderError(
                        f"{self._provider_name} devolvió una respuesta sin opciones.",
                        rate_limit=latest_rate_limit,
                    )

                assistant_msg = choices[0].get("message") or {}
                tool_calls = assistant_msg.get("tool_calls") or []

                if not tool_calls or tool_executor is None:
                    raw_text = str(assistant_msg.get("content") or "")
                    text = strip_thinking_blocks(raw_text)
                    if not text:
                        raise LLMProviderError(
                            f"{self._provider_name} devolvió una respuesta vacía.",
                            rate_limit=latest_rate_limit,
                        )
                    return LLMReply(
                        text=text,
                        model=active_model,
                        tools_used=traces,
                        rate_limit=latest_rate_limit,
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

                    # Tras completar o pedir confirmación en dev_run_cli_agent,
                    # omitir el array tools en el paso siguiente de redacción (ahorro directo de TPM)
                    if (
                        fn_name == "dev_run_cli_agent"
                        and isinstance(result, dict)
                        and (
                            result.get("status")
                            in {"running", "ok", "confirmation_required", "error"}
                            or "error" in result
                        )
                    ):
                        openai_tools = None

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
            final_data, used_model, final_rl = await self._post_with_fallback(
                client=client,
                openai_messages=openai_messages,
                openai_tools=None,
                candidates=_available_candidates(),
                exhausted_models=exhausted_models,
            )
            active_model = used_model
            if final_rl is not None:
                latest_rate_limit = final_rl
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
                rate_limit=latest_rate_limit,
            )
