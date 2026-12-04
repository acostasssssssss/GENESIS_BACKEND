from dataclasses import dataclass, field
import json
import logging
from pathlib import Path
from typing import Any

from app.infrastructure.config.settings import settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class MCPServerConfig:
    name: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    transport: str = "stdio"
    enabled: bool = True


def load_mcp_server_configs(
    config_path: str | Path | None = None,
    genesis_mode: str | None = None,
) -> list[MCPServerConfig]:
    """Carga y filtra configuraciones de servidores MCP de forma segura."""
    path = Path(config_path or settings.MCP_CONFIG_PATH)
    if not path.exists() or not path.is_file():
        return []

    try:
        raw_text = path.read_text(encoding="utf-8").strip()
        if not raw_text:
            return []
        parsed: dict[str, Any] = json.loads(raw_text)
    except Exception as exc:
        logger.warning("No se pudo leer/parsear %s: %s", path, exc)
        return []

    servers_dict = parsed.get("mcpServers")
    if not isinstance(servers_dict, dict):
        return []

    mode = (genesis_mode or settings.genesis_mode).strip().lower()
    configs: list[MCPServerConfig] = []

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

        configs.append(
            MCPServerConfig(
                name=str(server_name).strip(),
                command=command,
                args=args,
                env=env,
                transport=transport,
                enabled=True,
            )
        )

    return configs
