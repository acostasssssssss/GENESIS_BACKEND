from __future__ import annotations

from pathlib import Path
import subprocess
import tempfile
from typing import Any
import unittest
from unittest.mock import patch

from app.application.services.skill_router import select_tools_with_groups
from app.domain.ports.skills import SkillContext, SkillDefinition
from app.infrastructure.skills.registry import build_default_registry
from app.infrastructure.tools import git_local_tools
from app.infrastructure.tools.git_local_tools import (
    DevGitExecuteSkill,
    DevGitInspectSkill,
)


class _FakeCompleted:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class TestGitLocalSkills(unittest.IsolatedAsyncioTestCase):
    def _make_git_dir(self, tmp: str) -> Path:
        repo_dir = Path(tmp).resolve()
        (repo_dir / ".git").mkdir(parents=True, exist_ok=True)
        return repo_dir

    async def test_dev_git_inspect_status_branches_diff_and_log(self) -> None:
        inspect = DevGitInspectSkill()
        ctx = SkillContext(session_id="s-git-inspect")
        calls: list[list[str]] = []

        def _fake_run(args: list[str], **kwargs: Any) -> _FakeCompleted:
            calls.append(args)
            self.assertEqual(kwargs.get("env", {}).get("GIT_TERMINAL_PROMPT"), "0")
            self.assertNotIn("shell", kwargs)
            if args == ["git", "rev-parse", "--abbrev-ref", "HEAD"]:
                return _FakeCompleted(0, "master")
            if args == ["git", "status", "-sb"]:
                return _FakeCompleted(0, "## master...origin/master\n M app/main.py")
            if args == ["git", "branch", "-a"]:
                return _FakeCompleted(0, "* master\n  deployment\n  remotes/origin/master")
            if args == ["git", "diff", "--stat"]:
                return _FakeCompleted(0, " app/main.py | 4 ++--")
            if args == ["git", "diff", "--cached", "--stat"]:
                return _FakeCompleted(0, "")
            if args == ["git", "log", "-n", "5", "--oneline"]:
                return _FakeCompleted(0, "a1b2c3d feat: l13.3")
            return _FakeCompleted(0, "")

        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = self._make_git_dir(tmp)
            with patch.object(git_local_tools.subprocess, "run", side_effect=_fake_run):
                st = await inspect.execute(ctx, project=str(repo_dir), action="status")
                br = await inspect.execute(ctx, project=str(repo_dir), action="branches")
                df = await inspect.execute(ctx, project=str(repo_dir), action="diff")
                lg = await inspect.execute(ctx, project=str(repo_dir), action="log")

        self.assertEqual(st["status"], "ok")
        self.assertEqual(st["branch"], "master")
        self.assertIn("app/main.py", st["output"])
        self.assertIn("deployment", br["output"])
        self.assertIn("app/main.py | 4", df["output"])
        self.assertIn("a1b2c3d", lg["output"])

    async def test_dev_git_execute_confirmed_false_blocks_writes_and_warns_on_master(
        self,
    ) -> None:
        exec_skill = DevGitExecuteSkill()
        ctx = SkillContext(session_id="s-git-confirm")
        called_cmds: list[list[str]] = []

        def _fake_run(args: list[str], **kwargs: Any) -> _FakeCompleted:
            called_cmds.append(args)
            if args == ["git", "rev-parse", "--abbrev-ref", "HEAD"]:
                return _FakeCompleted(0, "master")
            if args == ["git", "status", "--porcelain"]:
                return _FakeCompleted(0, " M app/main.py\n?? notas.txt")
            return _FakeCompleted(0, "ok")

        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = self._make_git_dir(tmp)
            with (
                patch.object(git_local_tools.settings, "GIT_STRICT_MAIN_LOCK", False),
                patch.object(git_local_tools.settings, "GITHUB_MAIN_BRANCH", "master"),
                patch.object(git_local_tools.subprocess, "run", side_effect=_fake_run),
            ):
                # 1. commit con confirmed=False -> NO ejecuta add/commit y marca main_branch_warning
                res_c = await exec_skill.execute(
                    ctx,
                    project=str(repo_dir),
                    action="commit",
                    message="feat: cambios",
                    confirmed=False,
                )
                self.assertEqual(res_c["status"], "confirmation_required")
                self.assertTrue(res_c["main_branch_warning"])
                self.assertEqual(res_c["current_branch"], "master")
                expected_tail = f"{repo_dir.parent.name}/{repo_dir.name}"
                self.assertEqual(res_c["folder_tail"], expected_tail)
                self.assertIn(expected_tail, res_c["message"])
                self.assertFalse(any(c[1] in {"add", "commit"} for c in called_cmds))

                # 2. commit con confirmed=True -> SÍ ejecuta add -A y commit -m
                res_c_ok = await exec_skill.execute(
                    ctx,
                    project=str(repo_dir),
                    action="commit",
                    message="feat: cambios",
                    confirmed=True,
                )
                self.assertEqual(res_c_ok["status"], "ok")
                self.assertTrue(res_c_ok["main_branch_warning"])
                self.assertIn(["git", "add", "-A"], called_cmds)
                self.assertIn(["git", "commit", "-m", "feat: cambios"], called_cmds)

                # 3. push con confirmed=True -> ejecuta push -u origin master (nunca --force)
                res_p_ok = await exec_skill.execute(
                    ctx,
                    project=str(repo_dir),
                    action="push",
                    confirmed=True,
                )
                self.assertEqual(res_p_ok["status"], "ok")
                self.assertIn(["git", "push", "-u", "origin", "master"], called_cmds)
                self.assertFalse(any("--force" in c for c in called_cmds))

    async def test_dev_git_execute_strict_main_lock_blocks_commit_and_push_on_master(
        self,
    ) -> None:
        exec_skill = DevGitExecuteSkill()
        ctx = SkillContext(session_id="s-git-strict")
        called_cmds: list[list[str]] = []

        def _fake_run(args: list[str], **kwargs: Any) -> _FakeCompleted:
            called_cmds.append(args)
            if args == ["git", "rev-parse", "--abbrev-ref", "HEAD"]:
                return _FakeCompleted(0, "master")
            if args == ["git", "status", "--porcelain"]:
                return _FakeCompleted(0, " M app/main.py")
            return _FakeCompleted(0, "ok")

        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = self._make_git_dir(tmp)
            with (
                patch.object(git_local_tools.settings, "GIT_STRICT_MAIN_LOCK", True),
                patch.object(git_local_tools.settings, "GITHUB_MAIN_BRANCH", "master"),
                patch.object(git_local_tools.subprocess, "run", side_effect=_fake_run),
            ):
                res_commit = await exec_skill.execute(
                    ctx,
                    project=str(repo_dir),
                    action="commit",
                    message="intento en master",
                    confirmed=True,
                )
                res_push = await exec_skill.execute(
                    ctx,
                    project=str(repo_dir),
                    action="push",
                    confirmed=True,
                )

        self.assertIn("error", res_commit)
        self.assertTrue(res_commit.get("blocked_by_strict_lock"))
        self.assertIn("error", res_push)
        self.assertTrue(res_push.get("blocked_by_strict_lock"))
        self.assertFalse(any(c[1] in {"add", "commit", "push"} for c in called_cmds))

    async def test_dev_git_execute_create_branch_checkout_push_and_pull_ff_only(
        self,
    ) -> None:
        exec_skill = DevGitExecuteSkill()
        ctx = SkillContext(session_id="s-git-ops")
        state = {"branch": "master"}
        called_cmds: list[list[str]] = []

        def _fake_run(args: list[str], **kwargs: Any) -> _FakeCompleted:
            called_cmds.append(args)
            if args == ["git", "rev-parse", "--abbrev-ref", "HEAD"]:
                return _FakeCompleted(0, state["branch"])
            if args == ["git", "status", "--porcelain"]:
                return _FakeCompleted(0, "")
            if args[:3] == ["git", "checkout", "-b"]:
                state["branch"] = args[3]
                return _FakeCompleted(0, f"Switched to a new branch '{args[3]}'")
            if args[:2] == ["git", "checkout"]:
                state["branch"] = args[2]
                return _FakeCompleted(0, f"Switched to branch '{args[2]}'")
            if args[:2] == ["git", "push"]:
                return _FakeCompleted(0, "Branch pushed")
            if args[:2] == ["git", "pull"]:
                return _FakeCompleted(0, "Already up to date.")
            return _FakeCompleted(0, "")

        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = self._make_git_dir(tmp)
            with patch.object(git_local_tools.subprocess, "run", side_effect=_fake_run):
                # create_branch desde master (sin exigir deployment)
                r_cb = await exec_skill.execute(
                    ctx,
                    project=str(repo_dir),
                    action="create_branch",
                    branch="feat/nueva-rama",
                    confirmed=True,
                )
                self.assertEqual(r_cb["status"], "ok")
                self.assertTrue(r_cb["executed"])
                self.assertEqual(r_cb["verified_branch"], "feat/nueva-rama")
                self.assertEqual(r_cb["repo_path"], str(repo_dir))
                self.assertEqual(r_cb["base_branch"], "master")
                self.assertIn(["git", "checkout", "-b", "feat/nueva-rama"], called_cmds)

                # push en nueva rama
                r_push = await exec_skill.execute(
                    ctx,
                    project=str(repo_dir),
                    action="push",
                    confirmed=True,
                )
                self.assertEqual(r_push["status"], "ok")
                self.assertIn(["git", "push", "-u", "origin", "feat/nueva-rama"], called_cmds)

                # checkout a master
                r_co = await exec_skill.execute(
                    ctx,
                    project=str(repo_dir),
                    action="checkout",
                    branch="master",
                    confirmed=True,
                )
                self.assertEqual(r_co["status"], "ok")
                self.assertIn(["git", "checkout", "master"], called_cmds)

                # pull --ff-only en master
                r_pull = await exec_skill.execute(
                    ctx,
                    project=str(repo_dir),
                    action="pull",
                    confirmed=True,
                )
                self.assertEqual(r_pull["status"], "ok")
                self.assertIn(["git", "pull", "--ff-only", "origin", "master"], called_cmds)

                # Nombre de rama inseguro y acción destructiva rechazados
                r_bad_branch = await exec_skill.execute(
                    ctx,
                    project=str(repo_dir),
                    action="create_branch",
                    branch="--force-bad",
                    confirmed=True,
                )
                self.assertIn("error", r_bad_branch)

                r_bad_action = await exec_skill.execute(
                    ctx,
                    project=str(repo_dir),
                    action="reset_hard",
                    confirmed=True,
                )
                self.assertIn("error", r_bad_action)

    def test_skill_router_and_registry_for_git_local(self) -> None:
        tools = [
            SkillDefinition(name=n, description=n, parameters_schema={"type": "object"})
            for n in (
                "save_memory_fact",
                "get_system_info",
                "web_search",
                "browser_play_youtube",
                "dev_git_inspect",
                "dev_git_execute",
                "mcp_github_create_branch",
                "mcp_github_list_pull_requests",
            )
        ]

        selected_git, groups_git = select_tools_with_groups(
            user_message="haz git status y push en master",
            recent_messages=[],
            all_tools=tools,
        )
        self.assertIn("git_local", groups_git)
        self.assertNotIn("mcp_github", groups_git)
        self.assertIn("dev_git_inspect", {t.name for t in selected_git})
        self.assertIn("dev_git_execute", {t.name for t in selected_git})

        # Desempate explícito: "crea la rama local test/x" -> solo git_local, sin mcp_github
        selected_local_branch, groups_local_branch = select_tools_with_groups(
            user_message="crea la rama local test/x",
            recent_messages=[],
            all_tools=tools,
        )
        self.assertIn("git_local", groups_local_branch)
        self.assertNotIn("mcp_github", groups_local_branch)
        self.assertNotIn("mcp_github_create_branch", {t.name for t in selected_local_branch})

        # Desempate inverso: consulta de PR en GitHub -> solo mcp_github, sin git_local
        selected_gh, groups_gh = select_tools_with_groups(
            user_message="revisa los pull requests en github",
            recent_messages=[],
            all_tools=tools,
        )
        self.assertIn("mcp_github", groups_gh)
        self.assertNotIn("git_local", groups_gh)
        self.assertIn("mcp_github_list_pull_requests", {t.name for t in selected_gh})

        for non_git in ("qué hora es", "abre youtube"):
            selected_other, groups_other = select_tools_with_groups(
                user_message=non_git,
                recent_messages=[],
                all_tools=tools,
            )
            self.assertNotIn("git_local", groups_other)
            self.assertNotIn("dev_git_execute", {t.name for t in selected_other})

        local_reg = build_default_registry("local")
        cloud_reg = build_default_registry("cloud")
        self.assertIn("dev_git_inspect", local_reg.list_names())
        self.assertIn("dev_git_execute", local_reg.list_names())
        self.assertNotIn("dev_git_inspect", cloud_reg.list_names())
        self.assertNotIn("dev_git_execute", cloud_reg.list_names())


if __name__ == "__main__":
    unittest.main(verbosity=2)
