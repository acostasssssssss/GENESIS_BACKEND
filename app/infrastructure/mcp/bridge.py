import asyncio
from contextlib import AsyncExitStack
import logging
import os
from pathlib import Path
import re
import shutil
import sys
import time
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from app.domain.ports.skills import SkillContext, SkillRegistryPort
from app.infrastructure.config.settings import settings
from app.infrastructure.mcp.config import (
    GITHUB_STRICT_WRITE_TOOLS,
    MCPServerConfig,
    load_mcp_server_configs,
)
from app.infrastructure.mcp.mcp_tool_skill import MCPToolSkill

logger = logging.getLogger(__name__)

MCP_STARTUP_TIMEOUT_SECONDS = 40.0
MCP_STARTUP_RETRY_DELAY_SECONDS = 2.0

_GITHUB_MUTATING_PREFIXES: tuple[str, ...] = (
    "create_",
    "update_",
    "merge_",
    "push_",
    "add_",
    "fork_",
    "delete_",
)

_URL_OR_SHA40_RE = re.compile(
    r"(https?://\S+)|(?<![0-9a-fA-F])([0-9a-fA-F]{40})(?![0-9a-fA-F])"
)


def is_github_mutating_tool(tool_name: str) -> bool:
    """Detecta herramientas de escritura/mutación del servidor MCP de GitHub."""
    norm = (tool_name or "").strip().lower()
    if norm.startswith("mcp_github_"):
        norm = norm.removeprefix("mcp_github_")
    if norm.startswith("github_"):
        norm = norm.removeprefix("github_")
    if not norm:
        return False
    if norm in GITHUB_STRICT_WRITE_TOOLS:
        return True
    return norm.startswith(_GITHUB_MUTATING_PREFIXES)


def compact_github_output(text: str) -> str:
    """Acorta hashes SHA de 40 caracteres hex a 7 caracteres sin alterar URLs."""
    if not text:
        return ""

    def _replace(match: re.Match[str]) -> str:
        if match.group(1) is not None:
            return match.group(1)
        return match.group(2)[:7]

    return _URL_OR_SHA40_RE.sub(_replace, text)


class GitHubMCPToolSkill(MCPToolSkill):
    """Wrapper seguro para tools MCP de GitHub: confirmación en escritura, owner por defecto y compactación."""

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
        super().__init__(
            server_name=server_name,
            tool_name=tool_name,
            description=description,
            input_schema=dict(input_schema) if isinstance(input_schema, dict) else None,
            session=session,
            timeout_seconds=timeout_seconds,
            max_result_chars=max_result_chars,
        )
        self._is_mutating = is_github_mutating_tool(tool_name)
        props = dict(self.parameters_schema.get("properties") or {})
        self._accepts_owner = "owner" in props

        if self._is_mutating:
            props["confirmed"] = {
                "type": "boolean",
                "description": (
                    "Debe ser false la primera vez para validar parámetros y pedir confirmación al usuario. "
                    "Solo pasar true cuando el usuario haya confirmado explícitamente."
                ),
            }
            self.parameters_schema = {
                **self.parameters_schema,
                "properties": props,
            }

    async def execute(
        self,
        context: SkillContext,
        **kwargs: Any,
    ) -> dict[str, Any]:
        args = dict(kwargs or {})
        confirmed = bool(args.pop("confirmed", False))

        if self._accepts_owner:
            raw_owner = str(args.get("owner") or "").strip()
            default_owner = (settings.GITHUB_DEFAULT_OWNER or "").strip()
            if not raw_owner and default_owner:
                args["owner"] = default_owner

        if self._is_mutating and not confirmed:
            key_fields = (
                "owner",
                "repo",
                "branch",
                "from_branch",
                "head",
                "base",
                "title",
                "pullNumber",
                "pull_number",
                "issue_number",
                "merge_method",
            )
            summary_params = {
                k: args[k]
                for k in key_fields
                if k in args and args[k] not in (None, "")
            }

            main_branch = (settings.GITHUB_MAIN_BRANCH or "master").strip()
            target_branch = str(
                args.get("base") or args.get("branch") or ""
            ).strip()
            targets_main = bool(
                target_branch and target_branch.lower() == main_branch.lower()
            )
            caution = (
                f"Precaución: esta acción impacta la rama principal '{main_branch}'."
                if targets_main
                else ""
            )

            params_desc = ", ".join(f"{k}={v}" for k, v in summary_params.items())
            message = (
                "ACCION NO EJECUTADA (executed=False). Pendiente de confirmacion del usuario. "
                f"Operación remota en GitHub (no requiere rutas locales): se requiere confirmación "
                f"explícita del usuario antes de ejecutar '{self._tool_name}'"
                + (f" ({params_desc})" if params_desc else "")
                + ". Cuando el usuario confirme, vuelve a llamar exactamente esta misma herramienta "
                "enviando confirmed=True."
                + (f" {caution}" if caution else "")
            )
            payload: dict[str, Any] = {
                "status": "confirmation_required",
                "confirmed": False,
                "executed": False,
                "remote_operation": True,
                "server": self._server_name,
                "action": self._tool_name,
                "params": summary_params,
                "message": message,
            }
            if caution:
                payload["caution"] = caution
            return payload

        result = await super().execute(context, **args)

        # Detectar también errores de API devueltos en texto aunque el servidor no marque isError
        raw_error = str(result.get("error") or "").strip()
        if not raw_error and isinstance(result.get("output"), str):
            out_lower = result["output"].lower()
            if any(
                marker in out_lower
                for marker in (
                    "resource not accessible by personal access token",
                    "reference does not exist",
                    "403 forbidden",
                    "http 403",
                    "http 404",
                    "branch not found",
                )
            ):
                raw_error = result["output"].strip()

        if raw_error:
            lower_err = raw_error.lower()
            logger.warning(
                "MCP GitHub FALLO | tool=%s | confirmed=%s | args=%s | err=%s",
                self._tool_name,
                confirmed,
                {k: v for k, v in args.items() if k != "token"},
                raw_error[:260],
            )
            if "403" in lower_err or "forbidden" in lower_err or "resource not accessible" in lower_err:
                cause = (
                    "Error remoto de GitHub (HTTP 403 / permisos insuficientes del token; "
                    f"no es un problema de ruta local): {raw_error}"
                )
            elif (
                "404" in lower_err
                or "not found" in lower_err
                or "branch not found" in lower_err
                or "reference does not exist" in lower_err
            ):
                cause = (
                    "Error remoto de GitHub (recurso, repositorio o rama no encontrada en GitHub, "
                    "por ejemplo una rama 'deployment' inexistente en un repo que solo tiene 'master'; "
                    f"no es un problema de ruta local): {raw_error}"
                )
            else:
                cause = (
                    "Error remoto de GitHub (no es un problema de ruta local): "
                    f"{raw_error}"
                )
            result["error"] = f"ACCION FALLIDA (executed=False): {cause}"
            result["executed"] = False
            result["remote_error"] = True
            return result

        if isinstance(result.get("output"), str):
            result["output"] = compact_github_output(result["output"])
        result["executed"] = True
        logger.info(
            "MCP GitHub OK | tool=%s | confirmed=%s | output=%s",
            self._tool_name,
            confirmed,
            str(result.get("output", ""))[:180],
        )
        return result


class MCPBridge:
    def __init__(self, config_path: str | Path | None = None) -> None:
        self._config_path = config_path
        self._exit_stack: AsyncExitStack | None = None
        self._registered_skills: list[str] = []

    @property
    def registered_skills(self) -> list[str]:
        return list(self._registered_skills)

    async def _connect_stdio_server(
        self,
        server_cfg: MCPServerConfig,
        stack: AsyncExitStack,
        startup_timeout: float,
    ) -> Any:
        merged_env = dict(os.environ)
        merged_env.update(server_cfg.env)

        command = server_cfg.command
        if sys.platform == "win32" and command.lower() == "npx":
            command = shutil.which("npx") or "npx.cmd"

        params = StdioServerParameters(
            command=command,
            args=server_cfg.args,
            env=merged_env,
        )
        read_stream, write_stream = await stack.enter_async_context(
            stdio_client(params)
        )
        session = await stack.enter_async_context(
            ClientSession(read_stream, write_stream)
        )
        await asyncio.wait_for(
            session.initialize(),
            timeout=startup_timeout,
        )
        return session

    async def startup(self, skill_registry: SkillRegistryPort) -> list[str]:
        if not settings.MCP_ENABLED:
            logger.info("Puente MCP deshabilitado (MCP_ENABLED=false).")
            return []

        configs = load_mcp_server_configs(config_path=self._config_path)
        if not configs:
            logger.info("No hay servidores MCP habilitados para conectar.")
            return []

        self._exit_stack = AsyncExitStack()
        self._registered_skills = []

        for server_cfg in configs:
            if server_cfg.transport != "stdio":
                logger.info(
                    "Transporte MCP '%s' no soportado aún para servidor '%s'.",
                    server_cfg.transport,
                    server_cfg.name,
                )
                continue

            startup_timeout = max(
                MCP_STARTUP_TIMEOUT_SECONDS,
                float(settings.MCP_TIMEOUT_SECONDS),
            )
            max_attempts = 2

            for attempt in range(1, max_attempts + 1):
                server_stack = AsyncExitStack()
                started_at = time.monotonic()
                try:
                    session = await self._connect_stdio_server(
                        server_cfg,
                        server_stack,
                        startup_timeout=startup_timeout,
                    )
                    tools_response = await asyncio.wait_for(
                        session.list_tools(),
                        timeout=startup_timeout,
                    )
                    tools_list = getattr(tools_response, "tools", None) or []

                    registered_for_server: list[str] = []
                    blocked_count = 0
                    for tool in tools_list:
                        tool_name = str(getattr(tool, "name", "")).strip()
                        if not tool_name:
                            continue
                        if not server_cfg.is_tool_allowed(tool_name):
                            blocked_count += 1
                            continue
                        description = str(getattr(tool, "description", "") or "")
                        input_schema = getattr(tool, "inputSchema", None)

                        skill_cls = (
                            GitHubMCPToolSkill
                            if server_cfg.name.lower() == "github"
                            else MCPToolSkill
                        )
                        skill = skill_cls(
                            server_name=server_cfg.name,
                            tool_name=tool_name,
                            description=description,
                            input_schema=input_schema,
                            session=session,
                        )
                        if skill_registry.get(skill.name) is not None:
                            logger.warning(
                                "Skill MCP '%s' omitida porque ya existe en el registro.",
                                skill.name,
                            )
                            continue
                        skill_registry.register(skill)
                        registered_for_server.append(skill.name)
                        self._registered_skills.append(skill.name)

                    # Transferir el cierre del servidor al stack principal del puente
                    self._exit_stack.push_async_callback(server_stack.aclose)
                    elapsed = time.monotonic() - started_at
                    if server_cfg.name.lower() == "github":
                        logger.info(
                            "Servidor MCP 'github' conectado en %.2fs | perfil=%s | read_only=%s | "
                            "%d/%d herramientas registradas: %s",
                            elapsed,
                            settings.github_mcp_profile,
                            settings.GITHUB_MCP_READ_ONLY,
                            len(registered_for_server),
                            len(tools_list),
                            ", ".join(registered_for_server) if registered_for_server else "ninguna",
                        )
                    else:
                        logger.info(
                            "Servidor MCP '%s' conectado en %.2fs (%d herramientas cargadas, %d bloqueadas por política): %s",
                            server_cfg.name,
                            elapsed,
                            len(registered_for_server),
                            blocked_count,
                            ", ".join(registered_for_server) if registered_for_server else "ninguna",
                        )
                    break
                except (TimeoutError, asyncio.TimeoutError) as exc:
                    elapsed = time.monotonic() - started_at
                    try:
                        await server_stack.aclose()
                    except Exception:
                        pass
                    if attempt < max_attempts:
                        logger.warning(
                            "Timeout conectando servidor MCP '%s' tras %.2fs (intento %d/%d, límite=%.1fs). "
                            "Reintentando en %.1fs...",
                            server_cfg.name,
                            elapsed,
                            attempt,
                            max_attempts,
                            startup_timeout,
                            MCP_STARTUP_RETRY_DELAY_SECONDS,
                        )
                        await asyncio.sleep(MCP_STARTUP_RETRY_DELAY_SECONDS)
                        continue
                    logger.warning(
                        "No se pudo conectar el servidor MCP '%s' tras %.2fs (%s: %s). Continuando sin él.",
                        server_cfg.name,
                        elapsed,
                        type(exc).__name__,
                        exc,
                    )
                except Exception as exc:
                    elapsed = time.monotonic() - started_at
                    logger.warning(
                        "No se pudo conectar el servidor MCP '%s' tras %.2fs (%s: %s). Continuando sin él.",
                        server_cfg.name,
                        elapsed,
                        type(exc).__name__,
                        exc,
                    )
                    try:
                        await server_stack.aclose()
                    except Exception:
                        pass
                    break

        return list(self._registered_skills)

    async def shutdown(self) -> None:
        if self._exit_stack is not None:
            try:
                await self._exit_stack.aclose()
            except Exception as exc:
                logger.warning("Error cerrando conexiones MCP: %s", exc)
            finally:
                self._exit_stack = None
                self._registered_skills = []


mcp_bridge = MCPBridge()
