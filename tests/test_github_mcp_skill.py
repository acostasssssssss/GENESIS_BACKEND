from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import tempfile
from typing import Any
import unittest
from unittest.mock import patch

from app.application.services.skill_router import select_tools_with_groups
from app.domain.ports.skills import SkillDefinition
from app.infrastructure.mcp import bridge as mcp_bridge_module
from app.infrastructure.mcp import config as mcp_config_module
from app.infrastructure.mcp.bridge import MCPBridge
from app.infrastructure.mcp.config import (
    GITHUB_STRICT_WHITELIST,
    build_github_mcp_server_config,
)
from app.infrastructure.skills.registry import SkillRegistry


@dataclass
class _FakeTool:
    name: str
    description: str = "Fake GitHub MCP tool"
    inputSchema: dict[str, Any] | None = None


@dataclass
class _FakeListToolsResult:
    tools: list[_FakeTool]


class _FakeSession:
    def __init__(self, tool_names: list[str]) -> None:
        self._tool_names = tool_names

    async def list_tools(self) -> _FakeListToolsResult:
        return _FakeListToolsResult(
            tools=[
                _FakeTool(name=n, inputSchema={"type": "object", "properties": {}})
                for n in self._tool_names
            ]
        )

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return {"content": [{"text": f"ok:{name}"}]}


_SIMULATED_32_GITHUB_TOOLS: list[str] = [
    # 8 herramientas de la whitelist (incluyendo una con prefijo github_ para validar tolerancia)
    "get_me",
    "search_repositories",
    "list_branches",
    "github_list_commits",
    "list_pull_requests",
    "get_pull_request",
    "list_workflow_runs",
    "list_issues",
    # 24 herramientas adicionales fuera de la whitelist strict
    "create_issue",
    "update_issue",
    "add_issue_comment",
    "create_pull_request",
    "merge_pull_request",
    "update_pull_request_branch",
    "create_branch",
    "delete_branch",
    "push_files",
    "create_or_update_file",
    "delete_file",
    "fork_repository",
    "create_repository",
    "get_file_contents",
    "get_commit",
    "get_issue",
    "get_pull_request_diff",
    "get_pull_request_files",
    "get_pull_request_reviews",
    "get_pull_request_status",
    "list_workflows",
    "rerun_workflow_run",
    "cancel_workflow_run",
    "download_workflow_run_artifact",
]


class TestGitHubMCPSkill(unittest.IsolatedAsyncioTestCase):
    async def test_strict_profile_filters_30_plus_tools_to_whitelist_max_8(self) -> None:
        self.assertGreaterEqual(len(_SIMULATED_32_GITHUB_TOOLS), 30)
        registry = SkillRegistry()
        fake_session = _FakeSession(_SIMULATED_32_GITHUB_TOOLS)

        with tempfile.TemporaryDirectory() as tmp:
            fake_exe = Path(tmp) / "github-mcp-server.exe"
            fake_exe.write_text("", encoding="utf-8")
            missing_json = Path(tmp) / "no_mcp_servers.json"

            bridge = MCPBridge(config_path=missing_json)

            async def _fake_connect(server_cfg: Any, stack: Any, startup_timeout: float) -> Any:
                return fake_session

            with (
                patch.object(mcp_bridge_module.settings, "MCP_ENABLED", True),
                patch.object(mcp_config_module.settings, "GENESIS_MODE", "local"),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_ENABLED", True),
                patch.object(mcp_config_module.settings, "GITHUB_PERSONAL_ACCESS_TOKEN", "ghp_fake_token"),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_COMMAND", str(fake_exe)),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_PROFILE", "strict"),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_READ_ONLY", True),
                patch.object(bridge, "_connect_stdio_server", side_effect=_fake_connect),
            ):
                registered = await bridge.startup(registry)

        self.assertLessEqual(len(registered), 8)
        self.assertEqual(len(registered), len(GITHUB_STRICT_WHITELIST))
        self.assertIn("mcp_github_get_me", registered)
        self.assertIn("mcp_github_list_workflow_runs", registered)
        self.assertIn("mcp_github_github_list_commits", registered)
        self.assertNotIn("mcp_github_merge_pull_request", registered)
        self.assertNotIn("mcp_github_push_files", registered)

    async def test_full_profile_exposes_all_github_mcp_tools(self) -> None:
        registry = SkillRegistry()
        fake_session = _FakeSession(_SIMULATED_32_GITHUB_TOOLS)

        with tempfile.TemporaryDirectory() as tmp:
            fake_exe = Path(tmp) / "github-mcp-server.exe"
            fake_exe.write_text("", encoding="utf-8")
            missing_json = Path(tmp) / "no_mcp_servers.json"

            bridge = MCPBridge(config_path=missing_json)

            async def _fake_connect(server_cfg: Any, stack: Any, startup_timeout: float) -> Any:
                return fake_session

            with (
                patch.object(mcp_bridge_module.settings, "MCP_ENABLED", True),
                patch.object(mcp_config_module.settings, "GENESIS_MODE", "local"),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_ENABLED", True),
                patch.object(mcp_config_module.settings, "GITHUB_PERSONAL_ACCESS_TOKEN", "ghp_fake_token"),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_COMMAND", str(fake_exe)),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_PROFILE", "full"),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_READ_ONLY", True),
                patch.object(bridge, "_connect_stdio_server", side_effect=_fake_connect),
            ):
                registered = await bridge.startup(registry)

        self.assertEqual(len(registered), len(_SIMULATED_32_GITHUB_TOOLS))
        self.assertIn("mcp_github_get_file_contents", registered)
        self.assertIn("mcp_github_list_workflows", registered)

    async def test_clean_degradation_when_token_missing_or_binary_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_json = Path(tmp) / "no_mcp_servers.json"

            # 1. Token vacío -> degrada limpiamente sin lanzar excepción
            with (
                patch.object(mcp_bridge_module.settings, "MCP_ENABLED", True),
                patch.object(mcp_config_module.settings, "GENESIS_MODE", "local"),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_ENABLED", True),
                patch.object(mcp_config_module.settings, "GITHUB_PERSONAL_ACCESS_TOKEN", ""),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_COMMAND", "github-mcp-server"),
            ):
                self.assertIsNone(build_github_mcp_server_config("local"))
                bridge1 = MCPBridge(config_path=missing_json)
                res1 = await bridge1.startup(SkillRegistry())
                self.assertEqual(res1, [])

            # 2. Binario inexistente -> degrada limpiamente sin lanzar excepción
            with (
                patch.object(mcp_bridge_module.settings, "MCP_ENABLED", True),
                patch.object(mcp_config_module.settings, "GENESIS_MODE", "local"),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_ENABLED", True),
                patch.object(mcp_config_module.settings, "GITHUB_PERSONAL_ACCESS_TOKEN", "ghp_fake_token"),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_COMMAND", str(Path(tmp) / "no_existe_github_mcp.exe")),
                patch.object(mcp_config_module.shutil, "which", return_value=None),
            ):
                self.assertIsNone(build_github_mcp_server_config("local"))
                bridge2 = MCPBridge(config_path=missing_json)
                res2 = await bridge2.startup(SkillRegistry())
                self.assertEqual(res2, [])

    def test_read_only_flag_and_toolsets_in_stdio_args(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_exe = Path(tmp) / "github-mcp-server.exe"
            fake_exe.write_text("", encoding="utf-8")

            with (
                patch.object(mcp_config_module.settings, "GENESIS_MODE", "local"),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_ENABLED", True),
                patch.object(mcp_config_module.settings, "GITHUB_PERSONAL_ACCESS_TOKEN", "ghp_fake_token"),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_COMMAND", str(fake_exe)),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_TOOLSETS", "repos,pull_requests,actions,issues"),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_READ_ONLY", True),
            ):
                cfg_ro = build_github_mcp_server_config("local")
                assert cfg_ro is not None
                self.assertEqual(
                    cfg_ro.args,
                    ["stdio", "--toolsets", "repos,pull_requests,actions,issues", "--read-only"],
                )
                self.assertEqual(cfg_ro.env["GITHUB_PERSONAL_ACCESS_TOKEN"], "ghp_fake_token")

            with (
                patch.object(mcp_config_module.settings, "GENESIS_MODE", "local"),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_ENABLED", True),
                patch.object(mcp_config_module.settings, "GITHUB_PERSONAL_ACCESS_TOKEN", "ghp_fake_token"),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_COMMAND", str(fake_exe)),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_READ_ONLY", False),
            ):
                cfg_rw = build_github_mcp_server_config("local")
                assert cfg_rw is not None
                self.assertNotIn("--read-only", cfg_rw.args)

    def test_skill_router_activates_mcp_github_only_for_github_queries(self) -> None:
        tools = [
            SkillDefinition(name=n, description=n, parameters_schema={"type": "object"})
            for n in (
                "save_memory_fact",
                "get_system_info",
                "web_search",
                "mcp_gmail_search_emails",
                "browser_play_youtube",
                "mcp_github_list_workflow_runs",
                "mcp_github_list_commits",
            )
        ]

        selected_gh, groups_gh = select_tools_with_groups(
            user_message="revisa si pasaron los workflows de GitHub Actions en deployment",
            recent_messages=[],
            all_tools=tools,
        )
        self.assertIn("mcp_github", groups_gh)
        gh_names = {t.name for t in selected_gh}
        self.assertIn("mcp_github_list_workflow_runs", gh_names)
        self.assertIn("mcp_github_list_commits", gh_names)

        for non_gh in (
            "qué hora es",
            "busca en google el clima",
            "abre youtube",
            "revisa mis correos",
        ):
            selected_other, groups_other = select_tools_with_groups(
                user_message=non_gh,
                recent_messages=[],
                all_tools=tools,
            )
            self.assertNotIn("mcp_github", groups_other)
            self.assertNotIn("mcp_github_list_workflow_runs", {t.name for t in selected_other})


if __name__ == "__main__":
    unittest.main(verbosity=2)
