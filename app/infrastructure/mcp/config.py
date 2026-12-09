from dataclasses import dataclass, field
import json
import logging
from pathlib import Path
import shutil
from typing import Any

from app.infrastructure.config.settings import settings

logger = logging.getLogger(__name__)

GITHUB_STRICT_WHITELIST: frozenset[str] = frozenset(
    {
        "get_me",
        "search_repositories",
        "list_branches",
        "list_commits",
        "list_pull_requests",
        "get_pull_request",
        "list_workflow_runs",
        "list_issues",
    }
)

GITHUB_STRICT_WRITE_TOOLS: frozenset[str] = frozenset(
    {
        "create_branch",
        "create_pull_request",
        "merge_pull_request",
        "create_issue",
    }
)

GITHUB_HARD_BLOCKED_TOOLS: tuple[str, ...] = (
    "delete_repository",
    "delete_branch",
)

GMAIL_STRICT_WHITELIST: frozenset[str] = frozenset(
    {
        "search_emails",
        "read_email",
        "send_email",
        "draft_email",
        "modify_email",
        "delete_email",
    }
)


@dataclass(frozen=True)
class MCPServerConfig:
    name: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    transport: str = "stdio"
    enabled: bool = True
    allowed_tools: list[str] = field(default_factory=list)
    blocked_tools: list[str] = field(default_factory=list)
    confirmation_required_tools: list[str] = field(default_factory=list)

    def is_tool_allowed(self, tool_name: str) -> bool:
        lower_name = tool_name.strip().lower()
        prefix = f"{self.name.strip().lower()}_" if self.name.strip() else ""
        stripped_name = (
            lower_name.removeprefix(prefix)
            if prefix and lower_name.startswith(prefix)
            else lower_name
        )
        if self.allowed_tools:
            allowed_lower = {t.strip().lower() for t in self.allowed_tools if t.strip()}
            if lower_name not in allowed_lower and stripped_name not in allowed_lower:
                return False
        for blocked in self.blocked_tools:
            token = blocked.strip().lower()
            if token and (
                lower_name == token
                or stripped_name == token
                or token in lower_name
            ):
                return False
        return True


def _resolve_command_path(command: str) -> str | None:
    cmd = (command or "").strip()
    if not cmd:
        return None
    candidate = Path(cmd).expanduser()
    if candidate.is_file():
        return str(candidate.resolve())
    found = shutil.which(cmd)
    if found:
        return found
    return None


def build_github_mcp_server_config(
    genesis_mode: str | None = None,
) -> MCPServerConfig | None:
    """Construye la configuración stdio del servidor MCP oficial de GitHub con degradación limpia."""
    if not settings.GITHUB_MCP_ENABLED:
        return None

    mode = (genesis_mode or settings.genesis_mode).strip().lower()
    if mode == "cloud":
        logger.info(
            "Servidor MCP 'github' omitido en GENESIS_MODE=cloud (transporte stdio)."
        )
        return None

    token = (settings.GITHUB_PERSONAL_ACCESS_TOKEN or "").strip()
    if not token:
        logger.warning(
            "GITHUB_MCP_ENABLED=true pero GITHUB_PERSONAL_ACCESS_TOKEN está vacío. "
            "Continuando sin MCP de GitHub."
        )
        return None

    configured_cmd = (settings.GITHUB_MCP_COMMAND or "github-mcp-server").strip()
    resolved_cmd = _resolve_command_path(configured_cmd)
    if not resolved_cmd:
        logger.warning(
            "Binario de GitHub MCP '%s' no encontrado en el sistema. "
            "Instálalo o ajusta GITHUB_MCP_COMMAND. Continuando sin MCP de GitHub.",
            configured_cmd,
        )
        return None

    toolsets = (
        settings.GITHUB_MCP_TOOLSETS or "repos,pull_requests,actions,issues"
    ).strip()
    args: list[str] = ["stdio", "--toolsets", toolsets]
    read_only = bool(settings.GITHUB_MCP_READ_ONLY)
    if read_only:
        args.append("--read-only")

    profile = settings.github_mcp_profile
    if profile == "strict":
        if read_only:
            allowed_tools = sorted(GITHUB_STRICT_WHITELIST)
        else:
            allowed_tools = sorted(GITHUB_STRICT_WHITELIST | GITHUB_STRICT_WRITE_TOOLS)
    else:
        allowed_tools = []

    return MCPServerConfig(
        name="github",
        command=resolved_cmd,
        args=args,
        env={"GITHUB_PERSONAL_ACCESS_TOKEN": token},
        transport="stdio",
        enabled=True,
        allowed_tools=allowed_tools,
        blocked_tools=list(GITHUB_HARD_BLOCKED_TOOLS),
    )


def load_mcp_server_configs(
    config_path: str | Path | None = None,
    genesis_mode: str | None = None,
) -> list[MCPServerConfig]:
    """Carga y filtra configuraciones de servidores MCP de forma segura."""
    mode = (genesis_mode or settings.genesis_mode).strip().lower()
    configs: list[MCPServerConfig] = []

    path = Path(config_path or settings.MCP_CONFIG_PATH)
    if path.exists() and path.is_file():
        try:
            raw_text = path.read_text(encoding="utf-8").strip()
            parsed: dict[str, Any] = json.loads(raw_text) if raw_text else {}
        except Exception as exc:
            logger.warning("No se pudo leer/parsear %s: %s", path, exc)
            parsed = {}

        servers_dict = parsed.get("mcpServers")
        if isinstance(servers_dict, dict):
            for server_name, raw_cfg in servers_dict.items():
                if not isinstance(raw_cfg, dict):
                    continue
                enabled = bool(raw_cfg.get("enabled", True))
                if not enabled:
                    continue

                transport = str(raw_cfg.get("transport", "stdio")).strip().lower()
                if mode == "cloud" and transport == "stdio":
                    logger.info(
                        "Servidor MCP '%s' omitido en GENESIS_MODE=cloud (transporte stdio).",
                        server_name,
                    )
                    continue

                command = str(raw_cfg.get("command") or "").strip()
                if transport == "stdio" and not command:
                    logger.warning(
                        "Servidor MCP '%s' omitido: falta 'command' para transporte stdio.",
                        server_name,
                    )
                    continue

                raw_args = raw_cfg.get("args") or []
                args = [str(a) for a in raw_args] if isinstance(raw_args, list) else []

                raw_env = raw_cfg.get("env") or {}
                env = (
                    {str(k): str(v) for k, v in raw_env.items()}
                    if isinstance(raw_env, dict)
                    else {}
                )

                raw_allowed = raw_cfg.get("allowed_tools") or []
                allowed_tools = (
                    [str(t).strip() for t in raw_allowed if str(t).strip()]
                    if isinstance(raw_allowed, list)
                    else []
                )
                norm_server_name = str(server_name).strip().lower()
                if norm_server_name.startswith("gmail") and not allowed_tools:
                    allowed_tools = sorted(GMAIL_STRICT_WHITELIST)

                raw_blocked = raw_cfg.get("blocked_tools") or []
                blocked_tools = (
                    [str(t).strip() for t in raw_blocked if str(t).strip()]
                    if isinstance(raw_blocked, list)
                    else []
                )

                raw_confirm = raw_cfg.get("confirmation_required_tools") or []
                confirmation_required_tools = (
                    [str(t).strip() for t in raw_confirm if str(t).strip()]
                    if isinstance(raw_confirm, list)
                    else []
                )

                configs.append(
                    MCPServerConfig(
                        name=str(server_name).strip(),
                        command=command,
                        args=args,
                        env=env,
                        transport=transport,
                        enabled=True,
                        allowed_tools=allowed_tools,
                        blocked_tools=blocked_tools,
                        confirmation_required_tools=confirmation_required_tools,
                    )
                )

    existing_names = {c.name.lower() for c in configs}
    if "github" not in existing_names:
        github_cfg = build_github_mcp_server_config(genesis_mode=mode)
        if github_cfg is not None:
            configs.append(github_cfg)

    return configs
