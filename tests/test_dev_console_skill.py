from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
import subprocess
import tempfile
from typing import Any
import unittest
from unittest.mock import AsyncMock, patch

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
from app.infrastructure.tools.cli_job_manager import (
    REPORT_FILENAME,
    default_cli_job_manager,
)
from app.infrastructure.tools.dev_console_tools import (
    MANDATORY_REPORT_INSTRUCTION,
    DevCliJobStatusSkill,
    DevGetLastOutputSkill,
    DevListProjectsSkill,
    DevRegisterProjectSkill,
    DevRunCliAgentSkill,
    DevRunCommandSkill,
    _resolve_prompt_file,
    build_agent_prompt,
    build_cli_agent_command,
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
                "dev_cli_job_status",
                "dev_get_last_output",
            )
        ]
        selected = select_tools_for_turn(
            user_message="¿Cómo va el informe del agente?",
            recent_messages=[],
            all_tools=tools,
        )
        names = {t.name for t in selected}
        self.assertIn("dev_run_command", names)
        self.assertIn("dev_run_cli_agent", names)
        self.assertIn("dev_cli_job_status", names)
        self.assertIn("dev_get_last_output", names)
        self.assertNotIn("mcp_gmail_search_emails", names)


class TestDevConsoleSkills(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        clear_last_outputs()
        default_cli_job_manager.clear()
        default_cli_job_manager.set_summarizer(None)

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

    async def test_register_project_rejects_path_collision_across_aliases_but_allows_self_update(
        self,
    ) -> None:
        mem_repo = _InMemoryRepo()
        ctx = SkillContext(session_id="s-collision", memory_repo=mem_repo)
        reg_skill = DevRegisterProjectSkill()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            credi_dir = root / "creditrack-backend"
            genesis_dir = root / "GENESIS" / "GENESIS_BACKEND"
            credi_dir.mkdir(parents=True, exist_ok=True)
            genesis_dir.mkdir(parents=True, exist_ok=True)

            # 1. Registrar creditrack-backend en su carpeta
            res1 = await reg_skill.execute(ctx, name="creditrack-backend", path=str(credi_dir))
            self.assertEqual(res1["status"], "ok")

            # 2. Intentar registrar GENESIS_BACKEND con la misma ruta de creditrack-backend -> rechazado
            res_collision = await reg_skill.execute(
                ctx, name="GENESIS_BACKEND", path=str(credi_dir)
            )
            self.assertIn("error", res_collision)
            self.assertEqual(res_collision.get("conflicting_alias"), "creditrack-backend")

            # 3. Registrar GENESIS_BACKEND en su carpeta real -> OK
            res_ok = await reg_skill.execute(
                ctx, name="GENESIS_BACKEND", path=str(genesis_dir)
            )
            self.assertEqual(res_ok["status"], "ok")

            # 4. Actualizar/corregir el mismo alias GENESIS_BACKEND -> permitido
            genesis_dir_v2 = root / "GENESIS" / "GENESIS_BACKEND_V2"
            genesis_dir_v2.mkdir(parents=True, exist_ok=True)
            res_update = await reg_skill.execute(
                ctx, name="GENESIS_BACKEND", path=str(genesis_dir_v2), notes="Ruta corregida"
            )
            self.assertEqual(res_update["status"], "ok")
            self.assertEqual(res_update["path"], str(genesis_dir_v2))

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
                patch.object(
                    dev_console_tools.settings,
                    "CLI_AGENT_EXTRA_ARGS",
                    "--output-format text --dangerously-skip-permissions",
                ),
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
                    background=False,
                    confirmed=True,
                )
                self.assertEqual(res_text["status"], "ok")
                called_args = mock_agent.call_args[0][0]
                self.assertEqual(
                    called_args,
                    [
                        "agy.exe",
                        "--output-format",
                        "text",
                        "--dangerously-skip-permissions",
                        "--print-timeout",
                        "120s",
                        "-p",
                        build_agent_prompt("Revisa los logs"),
                    ],
                )
                self.assertEqual(mock_agent.call_args.kwargs.get("stdin"), subprocess.DEVNULL)

                res_file = await run_cli.execute(
                    ctx,
                    project_name="MiRepo",
                    prompt_file="tarea.txt",
                    continue_session=True,
                    background=False,
                    confirmed=True,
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
                        "--dangerously-skip-permissions",
                        "--print-timeout",
                        "120s",
                        "-p",
                        build_agent_prompt("Arregla los tests"),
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
                    background=False,
                    confirmed=True,
                )

        self.assertIn("error", res)
        self.assertIn("120 segundos", res["error"])
        mock_taskkill.assert_called_once_with(
            ["taskkill", "/PID", "7777", "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )

    async def test_background_job_report_overwrite_status_fallback_and_listener(
        self,
    ) -> None:
        mem_repo = _InMemoryRepo()
        ctx = SkillContext(session_id="s-bg", memory_repo=mem_repo)
        reg_skill = DevRegisterProjectSkill()
        run_cli = DevRunCliAgentSkill()
        status_skill = DevCliJobStatusSkill()

        received_events: list[dict[str, Any]] = []

        async def _listener(payload: dict[str, Any]) -> None:
            received_events.append(payload)

        async def _failing_summarizer(
            project_name: str, prompt: str, status: str, raw_output: str
        ) -> str:
            raise RuntimeError("HTTP 429 rate limit")

        default_cli_job_manager.add_completion_listener(_listener)
        default_cli_job_manager.set_summarizer(_failing_summarizer)

        try:
            with tempfile.TemporaryDirectory() as tmp:
                await reg_skill.execute(ctx, name="CrediTrack", path=tmp)
                gate = asyncio.Event()
                outputs = ["Primera corrida completada OK", "Segunda corrida actualizada OK"]
                call_idx = 0

                def _fake_sync(*args: Any, **kwargs: Any) -> tuple[int, str]:
                    nonlocal call_idx
                    out = outputs[call_idx]
                    call_idx += 1
                    return 0, out

                async def _delayed_to_thread(fn: Any, *args: Any, **kwargs: Any) -> tuple[int, str]:
                    await gate.wait()
                    return fn(*args, **kwargs)

                with (
                    patch.object(dev_console_tools, "resolve_cli_agent_executable", return_value="agy.exe"),
                    patch.object(dev_console_tools, "_run_subprocess_sync", side_effect=_fake_sync),
                    patch.object(dev_console_tools.asyncio, "to_thread", side_effect=_delayed_to_thread),
                ):
                    # 1. Lanzar en background=True -> retorna de inmediato con job_id
                    started1 = await run_cli.execute(
                        ctx,
                        project_name="CrediTrack",
                        prompt_text="Revisa estado 1",
                        background=True,
                        confirmed=True,
                    )
                    self.assertEqual(started1["status"], "running")
                    self.assertTrue(started1["background"])
                    job_id_1 = started1["job_id"]

                    # Consultar estado mientras corre
                    st_running = await status_skill.execute(ctx, job_id=job_id_1)
                    self.assertEqual(st_running["status"], "running")
                    self.assertIn("elapsed_seconds", st_running)

                    # Liberar ejecución y esperar a que termine la tarea
                    gate.set()
                    job1 = default_cli_job_manager.get_job(job_id=job_id_1)
                    assert job1 is not None and job1.task is not None
                    await job1.task

                    # Verificar estado completado, informe creado y fallback usado
                    st_done = await status_skill.execute(ctx, project_name="CrediTrack")
                    self.assertEqual(st_done["status"], "completed")
                    self.assertIn("Primera corrida completada OK", st_done["mini_summary"])

                    report_file = Path(tmp) / REPORT_FILENAME
                    self.assertTrue(report_file.is_file())
                    content1 = report_file.read_text(encoding="utf-8")
                    self.assertIn("# Informe de GÉNESIS — CrediTrack", content1)
                    self.assertIn("Primera corrida completada OK", content1)

                    # 2. Segunda ejecución sobrescribe el mismo GENESIS_ULTIMO_INFORME.md
                    started2 = await run_cli.execute(
                        ctx,
                        project_name="CrediTrack",
                        prompt_text="Revisa estado 2",
                        background=True,
                        confirmed=True,
                    )
                    job2 = default_cli_job_manager.get_job(job_id=started2["job_id"])
                    assert job2 is not None and job2.task is not None
                    await job2.task

                    content2 = report_file.read_text(encoding="utf-8")
                    self.assertIn("Segunda corrida actualizada OK", content2)
                    self.assertNotIn("Primera corrida completada OK", content2)

                # Listener recibió ambos eventos cli_job_completed
                self.assertEqual(len(received_events), 2)
                self.assertEqual(received_events[0]["type"], "cli_job_completed")
                self.assertEqual(received_events[1]["job_id"], started2["job_id"])
        finally:
            default_cli_job_manager.remove_completion_listener(_listener)
            default_cli_job_manager.set_summarizer(None)

    async def test_timeout_and_failed_do_not_call_summarizer_and_write_honest_report(
        self,
    ) -> None:
        mock_summarizer = AsyncMock(return_value="Esto no debería llamarse")
        default_cli_job_manager.set_summarizer(mock_summarizer)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                # 1. Timeout -> 0 llamadas al LLM
                job_timeout = await default_cli_job_manager.record_sync_completion(
                    project_name="CrediTrack",
                    project_path=tmp,
                    prompt="Audita todo el repo",
                    status="timeout",
                    exit_code=-1,
                    duration_seconds=600.0,
                    raw_output="El agente CLI superó el límite de 600 segundos y fue detenido.",
                )
                mock_summarizer.assert_not_called()
                report_path = Path(tmp) / REPORT_FILENAME
                content_timeout = report_path.read_text(encoding="utf-8")
                self.assertIn("tiempo límite", job_timeout.mini_summary.lower())
                self.assertIn("tiempo límite", content_timeout.lower())

                # 2. Failed -> 0 llamadas al LLM
                job_failed = await default_cli_job_manager.record_sync_completion(
                    project_name="CrediTrack",
                    project_path=tmp,
                    prompt="Audita todo el repo",
                    status="failed",
                    exit_code=1,
                    duration_seconds=12.4,
                    raw_output="Traceback: ModuleNotFoundError: foo",
                )
                mock_summarizer.assert_not_called()
                self.assertIn("error", job_failed.mini_summary.lower())
                self.assertIn("ModuleNotFoundError", job_failed.mini_summary)
        finally:
            default_cli_job_manager.set_summarizer(None)

    async def test_completed_long_output_compacts_for_summarizer_without_original_prompt(
        self,
    ) -> None:
        captured: dict[str, str] = {}

        async def _capture_summarizer(
            project_name: str, prompt: str, status: str, raw_output: str
        ) -> str:
            captured["project_name"] = project_name
            captured["prompt"] = prompt
            captured["raw_output"] = raw_output
            return "Auditoría completada sin errores críticos."

        default_cli_job_manager.set_summarizer(_capture_summarizer)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                long_prompt = "PROMPT_SECRETO_LARGO " * 200
                long_output = "INICIO_AUDITORIA\n" + ("DETALLE " * 1000) + "\nCONCLUSION_FINAL_OK"
                self.assertGreater(len(long_output), 5000)

                job = await default_cli_job_manager.record_sync_completion(
                    project_name="CrediTrack",
                    project_path=tmp,
                    prompt=long_prompt,
                    status="completed",
                    exit_code=0,
                    duration_seconds=45.0,
                    raw_output=long_output,
                )

                self.assertEqual(job.mini_summary, "Auditoría completada sin errores críticos.")
                self.assertEqual(captured["prompt"], "")
                self.assertLessEqual(len(captured["raw_output"]), 2500)
                self.assertNotIn("PROMPT_SECRETO_LARGO", captured["raw_output"])
                self.assertIn("CONCLUSION_FINAL_OK", captured["raw_output"])
        finally:
            default_cli_job_manager.set_summarizer(None)

    async def test_dev_run_cli_agent_reads_prompt_file_from_subfolder_in_workspace_root(
        self,
    ) -> None:
        mem_repo = _InMemoryRepo()
        ctx = SkillContext(session_id="s-sub", memory_repo=mem_repo)
        reg_skill = DevRegisterProjectSkill()
        run_cli = DevRunCliAgentSkill()

        with tempfile.TemporaryDirectory() as tmp:
            workspace_root = Path(tmp).resolve()
            sub_dir = workspace_root / "creditrack-frontend"
            sub_dir.mkdir(parents=True, exist_ok=True)
            prompt_file = sub_dir / "mi_prompt.txt"
            prompt_file.write_text("Audita las rutas del frontend y backend.", encoding="utf-8")

            await reg_skill.execute(ctx, name="CrediTrackWorkspace", path=str(workspace_root))

            captured_call: dict[str, Any] = {}

            def _fake_run(args: list[str], *, cwd: str, timeout: int, shell: bool = False):
                captured_call["args"] = args
                captured_call["cwd"] = cwd
                captured_call["timeout"] = timeout
                return 0, "Todo revisado correctamente."

            with (
                patch.object(dev_console_tools, "resolve_cli_agent_executable", return_value="agy.exe"),
                patch.object(dev_console_tools.settings, "CLI_AGENT_TIMEOUT_SECONDS", 600),
                patch.object(dev_console_tools, "_run_subprocess_sync", side_effect=_fake_run),
            ):
                res = await run_cli.execute(
                    ctx,
                    project_name="CrediTrackWorkspace",
                    prompt_file="creditrack-frontend/mi_prompt.txt",
                    background=False,
                    confirmed=True,
                )

            self.assertEqual(res["status"], "ok")
            self.assertEqual(captured_call["cwd"], str(workspace_root))
            self.assertEqual(captured_call["timeout"], 600)
            self.assertIn("--print-timeout", captured_call["args"])
            self.assertIn("600s", captured_call["args"])
            sent_prompt = captured_call["args"][-1]
            self.assertIn("Audita las rutas del frontend y backend.", sent_prompt)
            self.assertIn("[INSTRUCCIÓN DE SALIDA OBLIGATORIA]", sent_prompt)

    async def test_prompt_includes_mandatory_report_instruction_with_readonly_exception(
        self,
    ) -> None:
        mem_repo = _InMemoryRepo()
        ctx = SkillContext(session_id="s-inst", memory_repo=mem_repo)
        reg_skill = DevRegisterProjectSkill()
        run_cli = DevRunCliAgentSkill()
        captured_args: list[str] = []

        def _fake_run(args: list[str], *, cwd: str, timeout: int, shell: bool = False):
            captured_args.extend(args)
            return 0, "Informe guardado."

        with tempfile.TemporaryDirectory() as tmp:
            await reg_skill.execute(ctx, name="SoloLecturaRepo", path=tmp)
            with (
                patch.object(dev_console_tools, "resolve_cli_agent_executable", return_value="agy.exe"),
                patch.object(dev_console_tools, "_run_subprocess_sync", side_effect=_fake_run),
            ):
                res = await run_cli.execute(
                    ctx,
                    project_name="SoloLecturaRepo",
                    prompt_text="Modo solo lectura: analiza la arquitectura.",
                    background=False,
                    confirmed=True,
                )

        self.assertEqual(res["status"], "ok")
        p_idx = captured_args.index("-p")
        prompt_sent = captured_args[p_idx + 1]
        self.assertIn("Modo solo lectura: analiza la arquitectura.", prompt_sent)
        self.assertIn(MANDATORY_REPORT_INSTRUCTION, prompt_sent)
        self.assertIn("GENESIS_ULTIMO_INFORME.md", prompt_sent)
        self.assertIn("solo lectura", prompt_sent.lower())
        self.assertNotIn("sin modificar ningún otro archivo del proyecto", prompt_sent)

    def test_build_cli_agent_command_auto_approval_flags_for_gemini_and_agy(self) -> None:
        gemini_cmd, gemini_preview = build_cli_agent_command(
            agent_exe="gemini.cmd",
            extra_args=["--output-format", "text", "--dangerously-skip-permissions", "--print-timeout", "780s"],
            continue_session=False,
            continue_flag="-c",
            timeout_s=780,
            agent_prompt="Crea GUIA_DE_USO.md",
        )
        self.assertIn("-y", gemini_cmd)
        self.assertNotIn("--dangerously-skip-permissions", gemini_cmd)
        self.assertNotIn("--print-timeout", gemini_cmd)
        self.assertIn("-p", gemini_cmd)
        self.assertIn("-y", gemini_preview)

        agy_cmd, agy_preview = build_cli_agent_command(
            agent_exe="agy.exe",
            extra_args=["--output-format", "text"],
            continue_session=False,
            continue_flag="-c",
            timeout_s=780,
            agent_prompt="Crea GUIA_DE_USO.md",
        )
        self.assertIn("--dangerously-skip-permissions", agy_cmd)
        self.assertIn("--print-timeout", agy_cmd)
        self.assertIn("780s", agy_cmd)
        self.assertIn("--dangerously-skip-permissions", agy_preview)

    async def test_dev_run_cli_agent_uses_exact_cwd_and_logs_command_and_completion(self) -> None:
        mem_repo = _InMemoryRepo()
        ctx = SkillContext(session_id="s-cwd", memory_repo=mem_repo)
        reg_skill = DevRegisterProjectSkill()
        run_cli = DevRunCliAgentSkill()
        captured: dict[str, Any] = {}

        def _fake_run(args: list[str], *, cwd: str, timeout: int, shell: bool = False):
            captured["args"] = list(args)
            captured["cwd"] = cwd
            return 0, "Creado GUIA_DE_USO.md y actualizado GENESIS_ULTIMO_INFORME.md."

        with tempfile.TemporaryDirectory() as tmp:
            backend_dir = Path(tmp) / "GENESIS_BACKEND"
            backend_dir.mkdir()
            await reg_skill.execute(ctx, name="genesis_backend", path=str(backend_dir))

            with (
                patch.object(dev_console_tools, "resolve_cli_agent_executable", return_value="gemini.cmd"),
                patch.object(dev_console_tools, "_run_subprocess_sync", side_effect=_fake_run),
                self.assertLogs("app.infrastructure.tools.dev_console_tools", level="INFO") as start_logs,
                self.assertLogs("GENESIS.dev.cli_jobs", level="INFO") as end_logs,
            ):
                res = await run_cli.execute(
                    ctx,
                    project_name="genesis_backend",
                    prompt_text="Crea GUIA_DE_USO.md en este directorio.",
                    background=False,
                    confirmed=True,
                )

            self.assertEqual(res.get("status"), "ok")
            self.assertEqual(Path(captured["cwd"]).resolve(), backend_dir.resolve())
            self.assertIn("-y", captured["args"])
            self.assertTrue(any("CLI job iniciado" in m and "cwd=" in m for m in start_logs.output))
            self.assertTrue(any("CLI job finalizado" in m and "git_changes=" in m for m in end_logs.output))

    def test_cli_agent_prom_md_turn_excludes_os_files_and_caps_tools_to_7(self) -> None:
        all_tools = [
            SkillDefinition(name=n, description=n, parameters_schema={"type": "object"})
            for n in (
                "save_memory_fact",
                "delete_memory_fact",
                "get_system_info",
                "web_search",
                "os_create_folder",
                "os_list_directory",
                "os_rename_or_move",
                "os_open_in_explorer",
                "os_delete_path",
                "list_sandbox_directory",
                "create_sandbox_item",
                "browser_open_url",
                "browser_play_youtube",
                "dev_register_project",
                "dev_list_projects",
                "dev_run_command",
                "dev_run_cli_agent",
                "dev_cli_job_status",
                "dev_get_last_output",
            )
        ]

        selected = select_tools_for_turn(
            user_message="ejecuta el agente gemini con el archivo prom.md en la carpeta del proyecto",
            recent_messages=[],
            all_tools=all_tools,
        )
        names = {t.name for t in selected}
        self.assertIn("dev_run_cli_agent", names)
        self.assertIn("dev_cli_job_status", names)
        self.assertNotIn("os_create_folder", names)
        self.assertNotIn("os_list_directory", names)
        self.assertNotIn("os_delete_path", names)
        self.assertNotIn("browser_open_url", names)
        self.assertNotIn("web_search", names)
        self.assertNotIn("get_system_info", names)
        self.assertLessEqual(len(names), 7)

    async def test_case_a_agent_writes_report_preserved_and_compacted_for_summarizer(
        self,
    ) -> None:
        mem_repo = _InMemoryRepo()
        ctx = SkillContext(session_id="s-case-a", memory_repo=mem_repo)
        reg_skill = DevRegisterProjectSkill()
        run_cli = DevRunCliAgentSkill()
        captured_summary_input: dict[str, str] = {}

        async def _capture_summarizer(
            project_name: str, prompt: str, status: str, raw_output: str
        ) -> str:
            captured_summary_input["project_name"] = project_name
            captured_summary_input["prompt"] = prompt
            captured_summary_input["raw_output"] = raw_output
            return "Resumen basado directamente en el informe del agente."

        default_cli_job_manager.set_summarizer(_capture_summarizer)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                await reg_skill.execute(ctx, name="CrediTrack", path=tmp)
                agent_written_markdown = (
                    "# Auditoría Directa del Agente\n"
                    "Fecha: 2026-12-07 19:00\n\n"
                    + ("Hallazgo detallado del módulo. " * 200)
                    + "\nCONCLUSION_AGENTE_OK: 0 vulnerabilidades críticas.\n"
                )
                self.assertGreater(len(agent_written_markdown), 3000)

                def _fake_agent_writes_file(
                    args: list[str], *, cwd: str, timeout: int, shell: bool = False
                ) -> tuple[int, str]:
                    (Path(cwd) / REPORT_FILENAME).write_text(
                        agent_written_markdown,
                        encoding="utf-8",
                    )
                    return 0, "Listo, informe guardado en GENESIS_ULTIMO_INFORME.md."

                with (
                    patch.object(dev_console_tools, "resolve_cli_agent_executable", return_value="agy.exe"),
                    patch.object(
                        dev_console_tools,
                        "_run_subprocess_sync",
                        side_effect=_fake_agent_writes_file,
                    ),
                ):
                    started = await run_cli.execute(
                        ctx,
                        project_name="CrediTrack",
                        prompt_text="Audita el proyecto",
                        background=True,
                        confirmed=True,
                    )
                    job = default_cli_job_manager.get_job(job_id=started["job_id"])
                    assert job is not None and job.task is not None
                    await job.task

                report_path = Path(tmp) / REPORT_FILENAME
                self.assertTrue(report_path.is_file())
                # El archivo del agente debe conservarse intacto (NO sobrescrito por Python)
                self.assertEqual(
                    report_path.read_text(encoding="utf-8"),
                    agent_written_markdown,
                )
                self.assertEqual(
                    job.mini_summary,
                    "Resumen basado directamente en el informe del agente.",
                )
                self.assertEqual(captured_summary_input["prompt"], "")
                self.assertLessEqual(len(captured_summary_input["raw_output"]), 2500)
                self.assertIn("CONCLUSION_AGENTE_OK", captured_summary_input["raw_output"])
        finally:
            default_cli_job_manager.set_summarizer(None)

    async def test_case_b_fallback_writes_report_when_agent_does_not_touch_file(
        self,
    ) -> None:
        mem_repo = _InMemoryRepo()
        ctx = SkillContext(session_id="s-case-b", memory_repo=mem_repo)
        reg_skill = DevRegisterProjectSkill()
        run_cli = DevRunCliAgentSkill()

        with tempfile.TemporaryDirectory() as tmp:
            await reg_skill.execute(ctx, name="CrediTrack", path=tmp)

            def _fake_agent_no_file(
                args: list[str], *, cwd: str, timeout: int, shell: bool = False
            ) -> tuple[int, str]:
                return 0, "Salida estándar sin crear archivo de informe."

            with (
                patch.object(dev_console_tools, "resolve_cli_agent_executable", return_value="agy.exe"),
                patch.object(
                    dev_console_tools,
                    "_run_subprocess_sync",
                    side_effect=_fake_agent_no_file,
                ),
            ):
                started = await run_cli.execute(
                    ctx,
                    project_name="CrediTrack",
                    prompt_text="Revisa estado",
                    background=True,
                    confirmed=True,
                )
                job = default_cli_job_manager.get_job(job_id=started["job_id"])
                assert job is not None and job.task is not None
                await job.task

            report_path = Path(tmp) / REPORT_FILENAME
            self.assertTrue(report_path.is_file())
            written = report_path.read_text(encoding="utf-8")
            self.assertIn("# Informe de GÉNESIS — CrediTrack", written)
            self.assertIn("Salida estándar sin crear archivo de informe.", written)

    async def test_timeout_summary_has_no_redundant_report_phrase_and_skips_summarizer(
        self,
    ) -> None:
        mock_summarizer = AsyncMock(return_value="No debe llamarse")
        default_cli_job_manager.set_summarizer(mock_summarizer)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                job = await default_cli_job_manager.record_sync_completion(
                    project_name="CrediTrack",
                    project_path=tmp,
                    prompt="Audita todo",
                    status="timeout",
                    exit_code=-1,
                    duration_seconds=600.0,
                    raw_output="",
                    initial_report_mtime=None,
                )
                mock_summarizer.assert_not_called()
                self.assertNotIn("Guardé el registro", job.mini_summary)
                self.assertNotIn(REPORT_FILENAME, job.mini_summary)
                self.assertIn("tiempo límite", job.mini_summary.lower())
        finally:
            default_cli_job_manager.set_summarizer(None)

    async def test_deduplication_blocks_second_subprocess_while_running_and_allows_after_finish(
        self,
    ) -> None:
        mem_repo = _InMemoryRepo()
        ctx = SkillContext(session_id="s-dedup", memory_repo=mem_repo)
        reg_skill = DevRegisterProjectSkill()
        run_cli = DevRunCliAgentSkill()

        with tempfile.TemporaryDirectory() as tmp:
            frontend_dir = Path(tmp) / "creditrack-frontend"
            frontend_dir.mkdir(parents=True, exist_ok=True)
            await reg_skill.execute(ctx, name="creditrack-frontend", path=str(frontend_dir))

            gate = asyncio.Event()
            mode = {"timeout": False}

            class _FakePopen:
                def __init__(self, *args: Any, **kwargs: Any) -> None:
                    self.pid = 5555
                    self.returncode = 0
                    self.stdout = None
                    self.stderr = None

                def communicate(self, timeout: int | None = None) -> tuple[str, str]:
                    if mode["timeout"]:
                        raise subprocess.TimeoutExpired(cmd="agy.exe", timeout=timeout or 1)
                    return "Auditoría terminada OK", ""

                def wait(self, timeout: int | None = None) -> int:
                    return self.returncode

                def kill(self) -> None:
                    pass

            async def _gated_to_thread(fn: Any, *args: Any, **kwargs: Any) -> Any:
                await gate.wait()
                return fn(*args, **kwargs)

            with (
                patch.object(dev_console_tools, "resolve_cli_agent_executable", return_value="agy.exe"),
                patch.object(dev_console_tools.subprocess, "Popen", side_effect=_FakePopen) as mock_popen,
                patch.object(dev_console_tools.subprocess, "run"),
                patch.object(dev_console_tools.asyncio, "to_thread", side_effect=_gated_to_thread),
            ):
                # 1. Primer job arranca en segundo plano y queda running
                first = await run_cli.execute(
                    ctx,
                    project_name="creditrack-frontend",
                    prompt_text="Audita el frontend",
                    background=True,
                    confirmed=True,
                )
                self.assertEqual(first["status"], "running")
                self.assertFalse(first.get("already_running", False))
                first_job_id = first["job_id"]

                # Permitir que el task de fondo avance hasta await gate.wait()
                await asyncio.sleep(0)

                # 2. Segundo intento (background=True) sobre la misma carpeta -> bloqueado
                dup_bg = await run_cli.execute(
                    ctx,
                    project_name=str(frontend_dir).upper(),
                    prompt_text="Audita el frontend otra vez",
                    background=True,
                    confirmed=True,
                )
                self.assertEqual(dup_bg["status"], "running")
                self.assertTrue(dup_bg["already_running"])
                self.assertEqual(dup_bg["job_id"], first_job_id)
                self.assertIn("elapsed_seconds", dup_bg)

                # 3. Tercer intento (background=False) sobre la misma carpeta -> también bloqueado
                dup_sync = await run_cli.execute(
                    ctx,
                    project_name="creditrack-frontend",
                    prompt_text="Audita síncrono",
                    background=False,
                    confirmed=True,
                )
                self.assertTrue(dup_sync["already_running"])
                self.assertEqual(dup_sync["job_id"], first_job_id)

                # Liberar el primer job -> completa y Popen solo fue llamado 1 vez
                gate.set()
                job1 = default_cli_job_manager.get_job(job_id=first_job_id)
                assert job1 is not None and job1.task is not None
                await job1.task
                self.assertEqual(job1.status, "completed")
                self.assertEqual(mock_popen.call_count, 1)

                # 4. Una vez completed, sí permite lanzar un nuevo job (que terminará en timeout)
                mode["timeout"] = True
                second = await run_cli.execute(
                    ctx,
                    project_name="creditrack-frontend",
                    prompt_text="Segunda corrida que hará timeout",
                    background=True,
                    confirmed=True,
                )
                self.assertEqual(second["status"], "running")
                self.assertFalse(second.get("already_running", False))
                self.assertNotEqual(second["job_id"], first_job_id)
                job2 = default_cli_job_manager.get_job(job_id=second["job_id"])
                assert job2 is not None and job2.task is not None
                await job2.task
                self.assertEqual(job2.status, "timeout")
                self.assertEqual(mock_popen.call_count, 2)

                # 5. Una vez timeout, también permite lanzar un tercer job
                mode["timeout"] = False
                third = await run_cli.execute(
                    ctx,
                    project_name="creditrack-frontend",
                    prompt_text="Tercera corrida tras timeout",
                    background=True,
                    confirmed=True,
                )
                self.assertFalse(third.get("already_running", False))
                job3 = default_cli_job_manager.get_job(job_id=third["job_id"])
                assert job3 is not None and job3.task is not None
                await job3.task
                self.assertEqual(job3.status, "completed")
                self.assertEqual(mock_popen.call_count, 3)

    async def test_confirmed_false_does_not_spawn_popen_and_returns_confirmation_required(
        self,
    ) -> None:
        mem_repo = _InMemoryRepo()
        ctx = SkillContext(session_id="s-confirm", memory_repo=mem_repo)
        reg_skill = DevRegisterProjectSkill()
        run_cli = DevRunCliAgentSkill()

        with tempfile.TemporaryDirectory() as tmp:
            project_dir = Path(tmp).resolve()
            (project_dir / "prom.md").write_text("Audita el módulo de pagos.", encoding="utf-8")
            await reg_skill.execute(ctx, name="CrediTrack", path=str(project_dir))

            with (
                patch.object(dev_console_tools, "resolve_cli_agent_executable", return_value="agy.exe"),
                patch.object(dev_console_tools.subprocess, "Popen") as mock_popen,
            ):
                res = await run_cli.execute(
                    ctx,
                    project_name="CrediTrack",
                    prompt_file="promt",
                    confirmed=False,
                )

            mock_popen.assert_not_called()
            self.assertIsNone(default_cli_job_manager.get_job())
            self.assertEqual(res["status"], "confirmation_required")
            self.assertFalse(res["confirmed"])
            self.assertEqual(res["project"], "CrediTrack")
            self.assertEqual(res["prompt_file_resolved"], "prom.md")
            self.assertTrue(res["prompt_file_corrected"])

    async def test_resolve_prompt_file_fuzzy_voice_transcription_and_ambiguous_suggestions(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            prom_file = root / "prom.md"
            prom_file.write_text("Contenido del prompt", encoding="utf-8")

            # Transcripciones aproximadas por voz -> resuelven prom.md
            for spoken in ("promt", "prompt", "pront", "PROM"):
                resolved, suggestions = _resolve_prompt_file(root, spoken)
                self.assertEqual(resolved, prom_file)
                self.assertEqual(suggestions, [])

            # Si existen dos candidatas ambiguas en la raíz -> devuelve None y sugerencias
            (root / "prompt.md").write_text("Otro prompt", encoding="utf-8")
            resolved_amb, suggestions_amb = _resolve_prompt_file(root, "promt")
            self.assertIsNone(resolved_amb)
            self.assertIn("prom.md", suggestions_amb)
            self.assertIn("prompt.md", suggestions_amb)

    async def test_confirmed_true_launches_background_job_with_780s_timeout(
        self,
    ) -> None:
        mem_repo = _InMemoryRepo()
        ctx = SkillContext(session_id="s-780", memory_repo=mem_repo)
        reg_skill = DevRegisterProjectSkill()
        run_cli = DevRunCliAgentSkill()
        captured: dict[str, Any] = {}

        def _fake_run(args: list[str], *, cwd: str, timeout: int, shell: bool = False):
            captured["args"] = args
            captured["timeout"] = timeout
            return 0, "Completado OK"

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "prom.md").write_text("Revisa todo el backend.", encoding="utf-8")
            await reg_skill.execute(ctx, name="CrediTrack", path=str(root))

            with (
                patch.object(dev_console_tools, "resolve_cli_agent_executable", return_value="agy.exe"),
                patch.object(dev_console_tools.settings, "CLI_AGENT_TIMEOUT_SECONDS", 780),
                patch.object(dev_console_tools, "_run_subprocess_sync", side_effect=_fake_run),
            ):
                started = await run_cli.execute(
                    ctx,
                    project_name="CrediTrack",
                    prompt_file="prompt",
                    background=True,
                    confirmed=True,
                )
                self.assertEqual(started["status"], "running")
                self.assertTrue(started["background"])
                job = default_cli_job_manager.get_job(job_id=started["job_id"])
                assert job is not None and job.task is not None
                await job.task

        self.assertEqual(captured["timeout"], 780)
        self.assertIn("--print-timeout", captured["args"])
        self.assertIn("780s", captured["args"])
        self.assertIn("Revisa todo el backend.", captured["args"][-1])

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
