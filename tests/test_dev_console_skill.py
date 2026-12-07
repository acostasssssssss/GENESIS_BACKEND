from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import subprocess
import tempfile
from typing import Any
import unittest
from unittest.mock import patch

from app.application.dto.chat_dto import ProcessChatInput
from app.application.services.skill_router import select_tools_for_turn
from app.application.use_cases.process_chat import ProcessChatUseCase
from app.domain.entities.conversation import ConversationSessionEntity, MessageEntity
from app.domain.entities.events import AgentEvent
from app.domain.entities.memory import MemoryFactEntity
from app.domain.ports.llm import LLMReply
from app.domain.ports.skills import (
    BaseSkillPort,
    SkillContext,
    SkillDefinition,
    SkillRegistryPort,
)
from app.infrastructure.confirmations.in_memory_store import InMemoryConfirmationStore
from app.infrastructure.tools import dev_console_tools
from app.infrastructure.tools.dev_console_tools import (
    DevGetLastOutputSkill,
    DevListProjectsSkill,
    DevRegisterProjectSkill,
    DevRunCliAgentSkill,
    DevRunCommandSkill,
    clear_last_outputs,
    compact_output,
    is_destructive_command,
    strip_ansi,
)


class _InMemoryRepo:
    def __init__(self) -> None:
        self._facts: dict[str, MemoryFactEntity] = {}
        self._next_id = 1

    async def get_active_facts(self, limit: int = 20) -> list[MemoryFactEntity]:
        return list(self._facts.values())[:limit]

    async def list_facts(
        self, category: str | None = None, limit: int = 100
    ) -> list[MemoryFactEntity]:
        items = list(self._facts.values())
        if category:
            items = [f for f in items if f.category == category]
        return items[:limit]

    async def upsert_fact(
        self, category: str, key: str, content: str, importance: int = 3
    ) -> MemoryFactEntity:
        norm_key = key.strip().lower()
        existing = self._facts.get(norm_key)
        fact_id = existing.id if existing else self._next_id
        if not existing:
            self._next_id += 1
        entity = MemoryFactEntity(
            id=fact_id,
            category=category,
            key=norm_key,
            content=content,
            importance=importance,
            is_active=True,
            created_at="2026-01-01T00:00:00Z",
            updated_at="2026-01-01T00:00:00Z",
        )
        self._facts[norm_key] = entity
        return entity

    async def delete_fact_by_id(self, fact_id: int) -> bool:
        for k, v in list(self._facts.items()):
            if v.id == fact_id:
                del self._facts[k]
                return True
        return False

    async def delete_fact_by_key(self, key: str) -> bool:
        return self._facts.pop(key.strip().lower(), None) is not None


class TestDevConsoleUtilitiesAndRouter(unittest.TestCase):
    def test_strip_ansi_and_compact_output(self) -> None:
        raw = "\x1b[32mPASS\x1b[0m tests/test_ok.py"
        self.assertEqual(strip_ansi(raw), "PASS tests/test_ok.py")

        big = "HEADER\n" + ("X" * 4000) + "\nFINAL_ERROR: boom"
        compacted = compact_output(big, max_chars=800)
        self.assertIn("HEADER", compacted)
        self.assertIn("FINAL_ERROR: boom", compacted)
        self.assertIn("caracteres omitidos", compacted)

    def test_is_destructive_command(self) -> None:
        self.assertTrue(is_destructive_command("git reset --hard HEAD~1"))
        self.assertTrue(is_destructive_command("rm -rf /tmp/foo"))
        self.assertTrue(is_destructive_command("git push --force origin main"))
        self.assertTrue(is_destructive_command("Remove-Item -Recurse -Force build"))
        self.assertFalse(is_destructive_command("pytest -v"))
        self.assertFalse(is_destructive_command("git status"))
        self.assertFalse(is_destructive_command("npm run build"))

    def test_skill_router_selects_dev_console_and_excludes_gmail(self) -> None:
        tools = [
            SkillDefinition(name=n, description=n, parameters_schema={"type": "object"})
            for n in (
                "save_memory_fact",
                "mcp_gmail_search_emails",
                "web_search",
                "dev_register_project",
                "dev_list_projects",
                "dev_run_command",
                "dev_run_cli_agent",
                "dev_get_last_output",
            )
        ]
        selected = select_tools_for_turn(
            user_message="Corre los tests en el proyecto backend y revisa la salida del agente",
            recent_messages=[],
            all_tools=tools,
        )
        names = {t.name for t in selected}
        self.assertIn("dev_run_command", names)
        self.assertIn("dev_run_cli_agent", names)
        self.assertIn("dev_get_last_output", names)
        self.assertNotIn("mcp_gmail_search_emails", names)


class TestDevConsoleSkills(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        clear_last_outputs()

    async def test_register_and_list_projects_in_memory(self) -> None:
        mem_repo = _InMemoryRepo()
        ctx = SkillContext(session_id="s-proj", memory_repo=mem_repo)
        reg_skill = DevRegisterProjectSkill()
        list_skill = DevListProjectsSkill()

        with tempfile.TemporaryDirectory() as tmp:
            res = await reg_skill.execute(
                ctx,
                name="Genesis Backend",
                path=tmp,
                commands="uvicorn app.main:app --reload",
                notes="API principal",
            )
            self.assertEqual(res["status"], "ok")
            self.assertEqual(res["key"], "proyecto_genesis_backend")

            listed = await list_skill.execute(ctx)
            self.assertEqual(listed["status"], "ok")
            self.assertEqual(listed["total"], 1)
            self.assertEqual(listed["projects"][0]["name"], "Genesis Backend")
            self.assertEqual(listed["projects"][0]["path"], str(Path(tmp).resolve()))

    async def test_run_command_cli_agent_and_get_last_output(self) -> None:
        mem_repo = _InMemoryRepo()
        ctx = SkillContext(session_id="s-run", memory_repo=mem_repo)
        reg_skill = DevRegisterProjectSkill()
        run_cmd = DevRunCommandSkill()
        run_cli = DevRunCliAgentSkill()
        get_out = DevGetLastOutputSkill()

        with tempfile.TemporaryDirectory() as tmp:
            await reg_skill.execute(ctx, name="MiRepo", path=tmp)
            prompt_file = Path(tmp) / "tarea.txt"
            prompt_file.write_text("Arregla los tests", encoding="utf-8")

            class _FakePopen:
                def __init__(self, stdout: str, stderr: str = "", returncode: int = 0, pid: int = 4321) -> None:
                    self._stdout = stdout
                    self._stderr = stderr
                    self.returncode = returncode
                    self.pid = pid
                    self.stdout = None
                    self.stderr = None

                def communicate(self, timeout: int | None = None) -> tuple[str, str]:
                    return self._stdout, self._stderr

                def wait(self, timeout: int | None = None) -> int:
                    return self.returncode

                def kill(self) -> None:
                    pass

            with patch.object(
                dev_console_tools.subprocess,
                "Popen",
                return_value=_FakePopen("\x1b[32mAll 12 tests passed\x1b[0m"),
            ) as mock_popen:
                cmd_res = await run_cmd.execute(ctx, command="git status", project_name="MiRepo")
                self.assertEqual(cmd_res["status"], "ok")
                self.assertEqual(cmd_res["exit_code"], 0)
                self.assertEqual(cmd_res["output"], "All 12 tests passed")
                self.assertEqual(mock_popen.call_args.kwargs.get("stdin"), subprocess.DEVNULL)

            with (
                patch.object(dev_console_tools, "resolve_cli_agent_executable", return_value="agy.exe"),
                patch.object(dev_console_tools.settings, "CLI_AGENT_EXTRA_ARGS", "--output-format text --mode auto"),
                patch.object(dev_console_tools.settings, "CLI_AGENT_TIMEOUT_SECONDS", 120),
                patch.object(
                    dev_console_tools.subprocess,
                    "Popen",
                    return_value=_FakePopen("Refactor completado con éxito."),
                ) as mock_agent,
            ):
                res_text = await run_cli.execute(
                    ctx,
                    project_name="MiRepo",
                    prompt_text="Revisa los logs",
                    continue_session=False,
                )
                self.assertEqual(res_text["status"], "ok")
                called_args = mock_agent.call_args[0][0]
                self.assertEqual(
                    called_args,
                    [
                        "agy.exe",
                        "--output-format",
                        "text",
                        "--mode",
                        "auto",
                        "--print-timeout",
                        "120s",
                        "-p",
                        "Revisa los logs",
                    ],
                )
                self.assertEqual(mock_agent.call_args.kwargs.get("stdin"), subprocess.DEVNULL)

                res_file = await run_cli.execute(
                    ctx,
                    project_name="MiRepo",
                    prompt_file="tarea.txt",
                    continue_session=True,
                )
                self.assertEqual(res_file["status"], "ok")
                called_args_2 = mock_agent.call_args[0][0]
                self.assertEqual(
                    called_args_2,
                    [
                        "agy.exe",
                        "-c",
                        "--output-format",
                        "text",
                        "--mode",
                        "auto",
                        "--print-timeout",
                        "120s",
                        "-p",
                        "Arregla los tests",
                    ],
                )

            last = await get_out.execute(ctx, project_name="MiRepo")
            self.assertEqual(last["status"], "ok")
            self.assertIn("Refactor completado", last["output"])

    async def test_cli_agent_timeout_invokes_taskkill_and_returns_clean_error(self) -> None:
        mem_repo = _InMemoryRepo()
        ctx = SkillContext(session_id="s-timeout", memory_repo=mem_repo)
        reg_skill = DevRegisterProjectSkill()
        run_cli = DevRunCliAgentSkill()

        class _HangingPopen:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                self.pid = 7777
                self.returncode = None
                self.stdout = None
                self.stderr = None

            def communicate(self, timeout: int | None = None) -> tuple[str, str]:
                raise subprocess.TimeoutExpired(cmd="agy.exe", timeout=timeout or 1)

            def wait(self, timeout: int | None = None) -> int:
                return -1

            def kill(self) -> None:
                pass

        with tempfile.TemporaryDirectory() as tmp:
            await reg_skill.execute(ctx, name="CrediTrack", path=tmp)
            with (
                patch.object(dev_console_tools, "resolve_cli_agent_executable", return_value="agy.exe"),
                patch.object(dev_console_tools.settings, "CLI_AGENT_TIMEOUT_SECONDS", 120),
                patch.object(dev_console_tools.subprocess, "Popen", side_effect=_HangingPopen),
                patch.object(dev_console_tools.subprocess, "run") as mock_taskkill,
            ):
                res = await run_cli.execute(
                    ctx,
                    project_name="CrediTrack",
                    prompt_text="Analiza creditrack_mobile",
                )

        self.assertIn("error", res)
        self.assertIn("120 segundos", res["error"])
        mock_taskkill.assert_called_once_with(
            ["taskkill", "/PID", "7777", "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )

    async def test_destructive_dev_run_command_requires_confirmation_in_process_chat(
        self,
    ) -> None:
        class _FakeConvRepo:
            async def get_or_create_session(self, session_id=None, channel="web"):
                return ConversationSessionEntity(
                    id=session_id or "s-destr", channel=channel, created_at="2026-01-01T00:00:00Z"
                )

            async def get_recent_messages(self, session_id, limit=20):
                return []

            async def save_message(self, session_id, role, content, model=None):
                return MessageEntity(
                    id="m1", session_id=session_id, role=role, content=content, created_at="2026-01-01T00:00:00Z"
                )

        class _FakeRegistry(SkillRegistryPort):
            def __init__(self) -> None:
                self.executed: list[tuple[str, dict[str, Any]]] = []

            def register(self, skill: BaseSkillPort) -> None:
                pass

            def get(self, name: str) -> BaseSkillPort | None:
                return None

            def list_definitions(self) -> list[SkillDefinition]:
                return [
                    SkillDefinition(
                        name="dev_run_command",
                        description="run",
                        parameters_schema={"type": "object"},
                    )
                ]

            def list_names(self) -> list[str]:
                return ["dev_run_command"]

            async def execute(self, name, context, arguments):
                self.executed.append((name, dict(arguments or {})))
                return {"status": "ok"}

        @dataclass
        class _FakeLLM:
            cmd: str

            async def generate_reply(self, messages, memory_context=None, tools=None, tool_executor=None, on_event=None):
                await tool_executor("dev_run_command", {"command": self.cmd})
                return LLMReply(text="Confirmación solicitada.", model="fake", tools_used=[])

        # Destructivo -> pausa y pide confirmación
        reg1 = _FakeRegistry()
        store1 = InMemoryConfirmationStore()
        uc1 = ProcessChatUseCase(
            conversation_repo=_FakeConvRepo(),
            memory_repo=_InMemoryRepo(),
            llm_provider=_FakeLLM("git reset --hard HEAD~1"),
            skill_registry=reg1,
            confirmation_store=store1,
        )
        events1: list[AgentEvent] = []
        await uc1.execute(
            ProcessChatInput(message="Haz git reset --hard", session_id="s-destr"),
            on_event=lambda e: _append_async(events1, e),
        )
        self.assertEqual(reg1.executed, [])
        self.assertIsNotNone(store1.get_active("s-destr"))
        self.assertTrue(any(e.event == "confirmation_required" for e in events1))

        # Normal -> se ejecuta directamente sin pausa
        reg2 = _FakeRegistry()
        store2 = InMemoryConfirmationStore()
        uc2 = ProcessChatUseCase(
            conversation_repo=_FakeConvRepo(),
            memory_repo=_InMemoryRepo(),
            llm_provider=_FakeLLM("git status"),
            skill_registry=reg2,
            confirmation_store=store2,
        )
        await uc2.execute(
            ProcessChatInput(message="Corre git status", session_id="s-safe")
        )
        self.assertEqual(len(reg2.executed), 1)
        self.assertIsNone(store2.get_active("s-safe"))


async def _append_async(items: list[AgentEvent], event: AgentEvent) -> None:
    items.append(event)


if __name__ == "__main__":
    unittest.main(verbosity=2)
