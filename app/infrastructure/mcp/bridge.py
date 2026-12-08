import asyncio
from contextlib import AsyncExitStack
import logging
import os
from pathlib import Path
import shutil
import sys
import time
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from app.domain.ports.skills import SkillRegistryPort
from app.infrastructure.config.settings import settings
from app.infrastructure.mcp.config import MCPServerConfig, load_mcp_server_configs
from app.infrastructure.mcp.mcp_tool_skill import MCPToolSkill

logger = logging.getLogger(__name__)

MCP_STARTUP_TIMEOUT_SECONDS = 40.0
MCP_STARTUP_RETRY_DELAY_SECONDS = 2.0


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

                        skill = MCPToolSkill(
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
