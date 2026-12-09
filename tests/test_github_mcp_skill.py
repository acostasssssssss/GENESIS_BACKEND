from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import tempfile
from typing import Any
import unittest
from unittest.mock import patch

from app.application.services.skill_router import select_tools_with_groups
from app.domain.ports.skills import SkillContext, SkillDefinition
from app.infrastructure.mcp import bridge as mcp_bridge_module
from app.infrastructure.mcp import config as mcp_config_module
from app.infrastructure.mcp.bridge import (
    GitHubMCPToolSkill,
    MCPBridge,
    compact_github_output,
    is_github_mutating_tool,
)
from app.infrastructure.mcp.config import (
    GITHUB_STRICT_WHITELIST,
    GITHUB_STRICT_WRITE_TOOLS,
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
    def __init__(self, tool_names: list[str], call_output: str = "") -> None:
        self._tool_names = tool_names
        self._call_output = call_output
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def list_tools(self) -> _FakeListToolsResult:
        return _FakeListToolsResult(
            tools=[
                _FakeTool(
                    name=n,
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "owner": {"type": "string"},
                            "repo": {"type": "string"},
                        },
                    },
                )
                for n in self._tool_names
            ]
        )

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((name, dict(arguments or {})))
        return {"content": [{"text": self._call_output or f"ok:{name}"}]}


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

        # En modo full pasan todas excepto la lista negra dura (delete_branch / delete_repository)
        self.assertEqual(len(registered), len(_SIMULATED_32_GITHUB_TOOLS) - 1)
        self.assertIn("mcp_github_get_file_contents", registered)
        self.assertIn("mcp_github_list_workflows", registered)
        self.assertNotIn("mcp_github_delete_branch", registered)

    async def test_read_only_false_strict_enables_4_write_tools_max_12_without_read_only_flag(
        self,
    ) -> None:
        registry = SkillRegistry()
        fake_session = _FakeSession(_SIMULATED_32_GITHUB_TOOLS)
        captured_args: list[str] = []

        with tempfile.TemporaryDirectory() as tmp:
            fake_exe = Path(tmp) / "github-mcp-server.exe"
            fake_exe.write_text("", encoding="utf-8")
            missing_json = Path(tmp) / "no_mcp_servers.json"

            bridge = MCPBridge(config_path=missing_json)

            async def _fake_connect(server_cfg: Any, stack: Any, startup_timeout: float) -> Any:
                captured_args.extend(server_cfg.args)
                return fake_session

            with (
                patch.object(mcp_bridge_module.settings, "MCP_ENABLED", True),
                patch.object(mcp_config_module.settings, "GENESIS_MODE", "local"),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_ENABLED", True),
                patch.object(mcp_config_module.settings, "GITHUB_PERSONAL_ACCESS_TOKEN", "ghp_fake_token"),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_COMMAND", str(fake_exe)),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_PROFILE", "strict"),
                patch.object(mcp_config_module.settings, "GITHUB_MCP_READ_ONLY", False),
                patch.object(bridge, "_connect_stdio_server", side_effect=_fake_connect),
            ):
                registered = await bridge.startup(registry)

        self.assertNotIn("--read-only", captured_args)
        self.assertLessEqual(len(registered), 12)
        self.assertEqual(
            len(registered),
            len(GITHUB_STRICT_WHITELIST) + len(GITHUB_STRICT_WRITE_TOOLS),
        )
        for write_tool in ("create_branch", "create_pull_request", "merge_pull_request", "create_issue"):
            self.assertIn(f"mcp_github_{write_tool}", registered)
        self.assertNotIn("mcp_github_delete_branch", registered)
        self.assertNotIn("mcp_github_push_files", registered)

    async def test_mutating_tool_confirmed_false_blocks_mcp_and_confirmed_true_strips_flag(
        self,
    ) -> None:
        self.assertTrue(is_github_mutating_tool("create_pull_request"))
        self.assertTrue(is_github_mutating_tool("merge_pull_request"))
        self.assertTrue(is_github_mutating_tool("github_push_files"))
        self.assertFalse(is_github_mutating_tool("list_commits"))

        fake_session = _FakeSession(["create_pull_request", "merge_pull_request"])
        pr_skill = GitHubMCPToolSkill(
            server_name="github",
            tool_name="create_pull_request",
            description="Create a PR",
            input_schema={
                "type": "object",
                "properties": {
                    "owner": {"type": "string"},
                    "repo": {"type": "string"},
                    "head": {"type": "string"},
                    "base": {"type": "string"},
                    "title": {"type": "string"},
                },
            },
            session=fake_session,
        )
        self.assertIn("confirmed", pr_skill.parameters_schema["properties"])

        ctx = SkillContext(session_id="s-gh-write")
        with (
            patch.object(mcp_bridge_module.settings, "GITHUB_DEFAULT_OWNER", "carlosdev"),
            patch.object(mcp_bridge_module.settings, "GITHUB_MAIN_BRANCH", "master"),
        ):
            # 1. Sin confirmed (por defecto False) -> NO llama al MCP y advierte sobre master
            res_unconfirmed = await pr_skill.execute(
                ctx,
                repo="creditrack",
                head="deployment",
                base="master",
                title="Release a producción",
            )
            self.assertEqual(res_unconfirmed["status"], "confirmation_required")
            self.assertFalse(res_unconfirmed["confirmed"])
            self.assertTrue(res_unconfirmed["remote_operation"])
            self.assertIn("operación remota en github", res_unconfirmed["message"].lower())
            self.assertIn("confirmed=true", res_unconfirmed["message"].lower())
            self.assertEqual(res_unconfirmed["params"]["owner"], "carlosdev")
            self.assertEqual(res_unconfirmed["params"]["base"], "master")
            self.assertIn("master", res_unconfirmed.get("caution", ""))
            self.assertEqual(fake_session.calls, [])

            # 2. Con confirmed=False explícito -> tampoco llama al MCP
            res_false = await pr_skill.execute(
                ctx,
                repo="creditrack",
                head="deployment",
                base="master",
                title="Release a producción",
                confirmed=False,
            )
            self.assertEqual(res_false["status"], "confirmation_required")
            self.assertEqual(fake_session.calls, [])

            # 3. Con confirmed=True -> SÍ invoca al MCP y NO reenvía 'confirmed'
            res_true = await pr_skill.execute(
                ctx,
                repo="creditrack",
                head="deployment",
                base="master",
                title="Release a producción",
                confirmed=True,
            )
            self.assertEqual(res_true["output"], "ok:create_pull_request")
            self.assertEqual(len(fake_session.calls), 1)
            called_name, called_args = fake_session.calls[0]
            self.assertEqual(called_name, "create_pull_request")
            self.assertNotIn("confirmed", called_args)
            self.assertEqual(called_args["owner"], "carlosdev")
            self.assertEqual(called_args["repo"], "creditrack")

    async def test_default_owner_auto_injected_and_sha40_compacted_without_breaking_urls(
        self,
    ) -> None:
        sha1 = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
        raw_commits = (
            f'{{"sha": "{sha1}", "message": "fix: auth", '
            f'"url": "https://github.com/carlosdev/creditrack/commit/{sha1}"}}'
        )
        fake_session = _FakeSession(["list_commits"], call_output=raw_commits)
        commits_skill = GitHubMCPToolSkill(
            server_name="github",
            tool_name="list_commits",
            description="List commits",
            input_schema={
                "type": "object",
                "properties": {
                    "owner": {"type": "string"},
                    "repo": {"type": "string"},
                },
            },
            session=fake_session,
        )
        # Herramienta de solo lectura no debe tener 'confirmed' inyectado
        self.assertNotIn("confirmed", commits_skill.parameters_schema["properties"])

        ctx = SkillContext(session_id="s-gh-read")
        with patch.object(mcp_bridge_module.settings, "GITHUB_DEFAULT_OWNER", "carlosdev"):
            res = await commits_skill.execute(ctx, owner="", repo="creditrack")

        self.assertEqual(len(fake_session.calls), 1)
        self.assertEqual(fake_session.calls[0][1]["owner"], "carlosdev")
        # El SHA suelto se acorta a 7 chars, pero la URL queda intacta
        self.assertIn('"sha": "a1b2c3d"', res["output"])
        self.assertIn(
            f"https://github.com/carlosdev/creditrack/commit/{sha1}",
            res["output"],
        )
        self.assertEqual(
            compact_github_output(f"commit {sha1}"),
            "commit a1b2c3d",
        )

    async def test_remote_github_error_clarifies_cloud_cause_not_local_path(
        self,
    ) -> None:
        class _ErrorSession:
            def __init__(self, msg: str) -> None:
                self._msg = msg

            async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
                @dataclass
                class _ErrResult:
                    isError: bool = True
                    content: list[dict[str, str]] = None  # type: ignore[assignment]

                return _ErrResult(isError=True, content=[{"text": self._msg}])

        ctx = SkillContext(session_id="s-gh-err")
        skill_404 = GitHubMCPToolSkill(
            server_name="github",
            tool_name="create_pull_request",
            description="Create PR",
            input_schema={"type": "object", "properties": {"repo": {"type": "string"}}},
            session=_ErrorSession("404 Branch not found: deployment"),
        )
        res_404 = await skill_404.execute(ctx, repo="solo-master", confirmed=True)
        self.assertTrue(res_404.get("remote_error"))
        self.assertFalse(res_404.get("executed"))
        self.assertIn("accion fallida (executed=false)", res_404["error"].lower())
        self.assertIn("error remoto de github", res_404["error"].lower())
        self.assertIn("no es un problema de ruta local", res_404["error"].lower())

        skill_403 = GitHubMCPToolSkill(
            server_name="github",
            tool_name="create_issue",
            description="Create issue",
            input_schema={"type": "object", "properties": {"repo": {"type": "string"}}},
            session=_ErrorSession("HTTP 403 Resource not accessible by personal access token"),
        )
        res_403 = await skill_403.execute(ctx, repo="creditrack", confirmed=True)
        self.assertTrue(res_403.get("remote_error"))
        self.assertFalse(res_403.get("executed"))
        self.assertIn("accion fallida (executed=false)", res_403["error"].lower())
        self.assertIn("403", res_403["error"])
        self.assertIn("no es un problema de ruta local", res_403["error"].lower())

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
