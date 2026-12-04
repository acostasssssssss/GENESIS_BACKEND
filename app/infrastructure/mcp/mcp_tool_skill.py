import asyncio
import logging
import re
from typing import Any

from app.domain.ports.skills import BaseSkillPort, SkillContext
from app.infrastructure.config.settings import settings

logger = logging.getLogger(__name__)

TRUNCATION_SUFFIX = "... [recortado]"


def sanitize_mcp_skill_name(server_name: str, tool_name: str) -> str:
    """Construye un nombre seguro mcp_<server>_<tool> compatible con Groq/Gemini (<= 64 chars)."""
    raw = f"mcp_{server_name}_{tool_name}"
    sanitized = re.sub(r"[^a-zA-Z0-9_-]", "_", raw)
    sanitized = re.sub(r"_+", "_", sanitized).strip("_")
    return sanitized[:64]


def _extract_mcp_text(call_result: Any) -> str:
    content = getattr(call_result, "content", None)
    if content is None and isinstance(call_result, dict):
        content = call_result.get("content")

    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            text = getattr(item, "text", None)
            if text is None and isinstance(item, dict):
                text = item.get("text")
            if text:
                parts.append(str(text))
            elif item is not None:
                parts.append(str(item))
        joined = "\n".join(parts)
    elif content is not None:
        joined = str(content)
    else:
        joined = str(call_result)

    return re.sub(r"[ \t]+", " ", joined).strip()


def _truncate_text(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    keep = max(0, max_chars - len(TRUNCATION_SUFFIX))
    return text[:keep].rstrip() + TRUNCATION_SUFFIX


class MCPToolSkill(BaseSkillPort):
    def __init__(
        self,
        server_name: str,
        tool_name: str,
        description: str,
        input_schema: dict[str, Any] | None,
        session: Any,
        timeout_seconds: float | None = None,
        max_result_chars: int | None = None,
    ) -> None:
        self._server_name = server_name
        self._tool_name = tool_name
        self._session = session
        self._timeout_seconds = (
            timeout_seconds
            if timeout_seconds is not None
            else float(settings.MCP_TIMEOUT_SECONDS)
        )
        self._max_result_chars = (
            max_result_chars
            if max_result_chars is not None
            else int(settings.MCP_MAX_RESULT_CHARS)
        )

        self.name = sanitize_mcp_skill_name(server_name, tool_name)
        self.description = (
            description.strip()
            if description and description.strip()
            else f"Herramienta MCP '{tool_name}' del servidor '{server_name}'."
        )
        schema = input_schema if isinstance(input_schema, dict) else {}
        if schema.get("type") != "object":
            schema = {
                "type": "object",
                "properties": schema.get("properties", {}),
                "required": schema.get("required", []),
            }
        self.parameters_schema = schema

    async def execute(
        self,
        context: SkillContext,
        **kwargs: Any,
    ) -> dict[str, Any]:
        try:
            call_result = await asyncio.wait_for(
                self._session.call_tool(self._tool_name, arguments=kwargs or {}),
                timeout=self._timeout_seconds,
            )
            is_error = bool(getattr(call_result, "isError", False))
            raw_text = _extract_mcp_text(call_result)
            safe_text = _truncate_text(raw_text, self._max_result_chars)

            if is_error:
                return {
                    "error": safe_text or f"Error ejecutando '{self._tool_name}' en MCP.",
                    "server": self._server_name,
                    "tool": self._tool_name,
                }
            return {
                "server": self._server_name,
                "tool": self._tool_name,
                "output": safe_text,
            }
        except asyncio.TimeoutError:
            logger.warning(
                "Timeout (%ss) ejecutando herramienta MCP '%s' en servidor '%s'.",
                self._timeout_seconds,
                self._tool_name,
                self._server_name,
            )
            return {
                "error": (
                    f"La herramienta externa '{self._tool_name}' excedió "
                    f"el tiempo máximo de espera ({self._timeout_seconds}s)."
                ),
                "server": self._server_name,
                "tool": self._tool_name,
            }
        except Exception as exc:
            logger.warning(
                "Error ejecutando herramienta MCP '%s' en servidor '%s': %s",
                self._tool_name,
                self._server_name,
                exc,
            )
            return {
                "error": f"No se pudo ejecutar la herramienta externa '{self._tool_name}'.",
                "server": self._server_name,
                "tool": self._tool_name,
            }
