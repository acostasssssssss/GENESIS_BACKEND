from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import tempfile
from typing import Any
import unittest
from unittest.mock import patch

import httpx

from app.application.dto.chat_dto import ProcessChatInput
from app.application.services.skill_router import select_tools_for_turn
from app.application.use_cases.process_chat import (
    CONFIRMATION_REQUIRED_TOOLS,
    ProcessChatUseCase,
)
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
from app.infrastructure.tools import browser_media_tools
from app.infrastructure.tools.browser_media_tools import (
    BrowserOpenUrlSkill,
    BrowserPlayYoutubeSkill,
    normalize_http_url,
)
from app.infrastructure.tools.os_files_tools import (
    OsCreateFolderSkill,
    OsDeletePathSkill,
    OsListDirectorySkill,
    OsRenameOrMoveSkill,
)


def _make_sample_tools() -> list[SkillDefinition]:
    names = [
        "save_memory_fact",
        "delete_memory_fact",
        "get_system_info",
        "web_search",
        "mcp_gmail_search_emails",
        "mcp_gmail_read_email",
        "mcp_gmail_send_email",
        "mcp_gmail_delete_email",
        "os_create_folder",
        "os_list_directory",
        "os_rename_or_move",
        "os_open_in_explorer",
        "os_delete_path",
        "browser_open_url",
        "browser_play_youtube",
        "open_application",
        "read_local_file",
        "dev_run_command",
        "dev_run_cli_agent",
        "dev_cli_job_status",
        "dev_list_projects",
    ]
    return [
        SkillDefinition(name=n, description=n, parameters_schema={"type": "object"})
        for n in names
    ]


class TestSkillRouter(unittest.TestCase):
    def test_weather_question_excludes_gmail(self) -> None:
        selected = select_tools_for_turn(
            user_message="¿cómo está el clima en Montería?",
            recent_messages=[],
            all_tools=_make_sample_tools(),
        )
        names = {t.name for t in selected}
        self.assertIn("web_search", names)
        self.assertFalse(any(n.startswith("mcp_gmail_") for n in names))

    def test_email_question_includes_gmail(self) -> None:
        selected = select_tools_for_turn(
            user_message="revisa mis correos",
            recent_messages=[],
            all_tools=_make_sample_tools(),
        )
        names = {t.name for t in selected}
        self.assertIn("mcp_gmail_search_emails", names)
        self.assertIn("mcp_gmail_read_email", names)

    def test_folder_command_includes_os_files_and_excludes_gmail(self) -> None:
        selected = select_tools_for_turn(
            user_message="crea una carpeta en el escritorio",
            recent_messages=[],
            all_tools=_make_sample_tools(),
        )
        names = {t.name for t in selected}
        self.assertIn("os_create_folder", names)
        self.assertIn("os_list_directory", names)
        self.assertFalse(any(n.startswith("mcp_gmail_") for n in names))

    def test_youtube_command_includes_browser_media(self) -> None:
        selected = select_tools_for_turn(
            user_message="pon música en YouTube en Brave",
            recent_messages=[],
            all_tools=_make_sample_tools(),
        )
        names = {t.name for t in selected}
        self.assertIn("browser_play_youtube", names)
        self.assertIn("browser_open_url", names)
        self.assertFalse(any(n.startswith("mcp_gmail_") for n in names))

    def test_followup_turn_preserves_os_files(self) -> None:
        recent = [
            {"role": "user", "content": "Crea una carpeta llamada Demo en el escritorio"},
            {"role": "assistant", "content": "Listo, creé la carpeta Demo en tu escritorio."},
        ]
        selected = select_tools_for_turn(
            user_message="ábrela",
            recent_messages=recent,
            all_tools=_make_sample_tools(),
        )
        names = {t.name for t in selected}
        self.assertIn("os_open_in_explorer", names)
        self.assertIn("os_create_folder", names)

    def test_open_visual_terminal_routes_to_open_application_without_dev_console(self) -> None:
        tools = _make_sample_tools()
        for phrase in (
            "abre una terminal normal",
            "abre el cmd",
            "abre powershell en C:\\proyectos",
            "lanza una consola",
        ):
            selected = select_tools_for_turn(
                user_message=phrase,
                recent_messages=[],
                all_tools=tools,
            )
            names = {t.name for t in selected}
            self.assertIn("open_application", names, msg=f"Faltó open_application para: {phrase}")
            self.assertNotIn("dev_run_command", names, msg=f"Arrastró dev_run_command para: {phrase}")

    def test_open_visual_terminal_bypasses_gmail_and_cli_agent_diets(self) -> None:
        tools = _make_sample_tools()
        gmail_history = [
            {"role": "user", "content": "revisa mis correos de gmail"},
            {"role": "assistant", "content": "Tienes 2 correos nuevos."},
        ]
        sel_after_gmail = select_tools_for_turn(
            user_message="abre el cmd",
            recent_messages=gmail_history,
            all_tools=tools,
        )
        self.assertIn("open_application", {t.name for t in sel_after_gmail})

        cli_history = [
            {"role": "user", "content": "ejecuta el agente gemini con prom.md"},
            {"role": "assistant", "content": "Agente lanzado en segundo plano."},
        ]
        sel_after_cli = select_tools_for_turn(
            user_message="abre una terminal en mi escritorio",
            recent_messages=cli_history,
            all_tools=tools,
        )
        self.assertIn("open_application", {t.name for t in sel_after_cli})

    def test_explicit_project_execution_still_routes_to_dev_console(self) -> None:
        tools = _make_sample_tools()
        for phrase in (
            "ejecuta pytest en el backend",
            "corre git status en la consola del proyecto",
        ):
            selected = select_tools_for_turn(
                user_message=phrase,
                recent_messages=[],
                all_tools=tools,
            )
            names = {t.name for t in selected}
            self.assertIn("dev_run_command", names, msg=f"Faltó dev_run_command para: {phrase}")

    def test_read_local_file_routing_clean_and_after_diets(self) -> None:
        tools = _make_sample_tools()
        for phrase in (
            "lee el archivo HAZLO_TUYO.md",
            "qué dice el README.md",
            "leer el documento notas.txt",
        ):
            selected = select_tools_for_turn(
                user_message=phrase,
                recent_messages=[],
                all_tools=tools,
            )
            names = {t.name for t in selected}
            self.assertIn("read_local_file", names, msg=f"Faltó read_local_file para: {phrase}")

        gmail_history = [
            {"role": "user", "content": "revisa mis correos de gmail"},
            {"role": "assistant", "content": "Tienes 1 correo nuevo."},
        ]
        sel_after_gmail = select_tools_for_turn(
            user_message="lee el archivo HAZLO_TUYO.md",
            recent_messages=gmail_history,
            all_tools=tools,
        )
        self.assertIn("read_local_file", {t.name for t in sel_after_gmail})

        cli_history = [
            {"role": "user", "content": "ejecuta el agente gemini con prom.md"},
            {"role": "assistant", "content": "Agente lanzado."},
        ]
        sel_after_cli = select_tools_for_turn(
            user_message="qué dice el README.md",
            recent_messages=cli_history,
            all_tools=tools,
        )
        self.assertIn("read_local_file", {t.name for t in sel_after_cli})

    def test_open_terminal_with_initial_command_excludes_dev_console(self) -> None:
        tools = _make_sample_tools()
        for phrase in (
            "abre el cmd en C:\\proyectos y ejecuta dir",
            "abre powershell y corre ls",
        ):
            selected = select_tools_for_turn(
                user_message=phrase,
                recent_messages=[],
                all_tools=tools,
            )
            names = {t.name for t in selected}
            self.assertIn("open_application", names, msg=f"Faltó open_application para: {phrase}")
            self.assertNotIn("dev_run_command", names, msg=f"Arrastró dev_run_command para: {phrase}")


class TestOsFilesSkills(unittest.IsolatedAsyncioTestCase):
    async def test_create_list_rename_in_temp_dir(self) -> None:
        ctx = SkillContext(session_id="sess-fs")
        create_skill = OsCreateFolderSkill()
        list_skill = OsListDirectorySkill()
        rename_skill = OsRenameOrMoveSkill()

        with tempfile.TemporaryDirectory() as tmp:
            created = await create_skill.execute(
                ctx, folder_name="ProyectoAlpha", base_location=tmp
            )
            self.assertEqual(created.get("status"), "ok")
            self.assertTrue((Path(tmp) / "ProyectoAlpha").is_dir())

            listed = await list_skill.execute(ctx, path="", base_location=tmp)
            self.assertEqual(listed.get("status"), "ok")
            self.assertEqual(listed["items"][0]["name"], "ProyectoAlpha")
            self.assertEqual(listed["items"][0]["type"], "dir")

            renamed = await rename_skill.execute(
                ctx,
                source="ProyectoAlpha",
                destination="ProyectoBeta",
                base_location=tmp,
            )
            self.assertEqual(renamed.get("status"), "ok")
            self.assertFalse((Path(tmp) / "ProyectoAlpha").exists())
            self.assertTrue((Path(tmp) / "ProyectoBeta").is_dir())

    async def test_rejects_protected_system_paths(self) -> None:
        ctx = SkillContext(session_id="sess-sec")
        create_skill = OsCreateFolderSkill()
        delete_skill = OsDeletePathSkill()

        res_create = await create_skill.execute(
            ctx, folder_name=r"C:\Windows\GenesisTest", base_location="custom"
        )
        self.assertIn("error", res_create)

        res_delete = await delete_skill.execute(
            ctx, path=r"C:\Windows", base_location="custom"
        )
        self.assertIn("error", res_delete)

    async def test_os_delete_path_requires_voice_confirmation(self) -> None:
        self.assertIn("os_delete_path", CONFIRMATION_REQUIRED_TOOLS)

        class _FakeConvRepo:
            async def get_or_create_session(self, session_id=None, channel="web"):
                return ConversationSessionEntity(
                    id=session_id or "s-del", channel=channel, created_at="2026-01-01T00:00:00Z"
                )

            async def get_recent_messages(self, session_id, limit=20):
                return []

            async def save_message(self, session_id, role, content, model=None):
                return MessageEntity(
                    id="m1", session_id=session_id, role=role, content=content, created_at="2026-01-01T00:00:00Z"
                )

        class _FakeMemRepo:
            async def get_active_facts(self, limit=20):
                return []

        class _FakeRegistry(SkillRegistryPort):
            def __init__(self) -> None:
                self.executed: list[tuple[str, dict[str, Any]]] = []

            def register(self, skill: BaseSkillPort) -> None:
                pass

            def get(self, name: str) -> BaseSkillPort | None:
                return None

            def list_definitions(self) -> list[SkillDefinition]:
                return _make_sample_tools()

            def list_names(self) -> list[str]:
                return [t.name for t in _make_sample_tools()]

            async def execute(self, name, context, arguments):
                self.executed.append((name, dict(arguments or {})))
                return {"status": "ok"}

        @dataclass
        class _FakeLLM:
            async def generate_reply(self, messages, memory_context=None, tools=None, tool_executor=None, on_event=None):
                await tool_executor("os_delete_path", {"path": "Vieja", "base_location": "desktop"})
                return LLMReply(text="¿Confirmas eliminar la carpeta Vieja?", model="fake", tools_used=[])

        registry = _FakeRegistry()
        store = InMemoryConfirmationStore()
        use_case = ProcessChatUseCase(
            conversation_repo=_FakeConvRepo(),
            memory_repo=_FakeMemRepo(),
            llm_provider=_FakeLLM(),
            skill_registry=registry,
            confirmation_store=store,
        )
        events: list[AgentEvent] = []

        async def on_event(ev: AgentEvent) -> None:
            events.append(ev)

        await use_case.execute(
            ProcessChatInput(message="Borra la carpeta Vieja del escritorio", session_id="s-del"),
            on_event=on_event,
        )
        self.assertEqual(registry.executed, [])
        self.assertIsNotNone(store.get_active("s-del"))
        self.assertTrue(any(e.event == "confirmation_required" for e in events))


class TestBrowserMediaSkills(unittest.IsolatedAsyncioTestCase):
    async def test_open_url_normalizes_missing_scheme(self) -> None:
        self.assertEqual(normalize_http_url("github.com/carlos"), "https://github.com/carlos")
        ctx = SkillContext(session_id="sess-web")
        skill = BrowserOpenUrlSkill()

        with (
            patch.object(browser_media_tools, "resolve_browser_executable", return_value="C:/brave.exe"),
            patch.object(browser_media_tools.subprocess, "Popen") as mock_popen,
        ):
            result = await skill.execute(ctx, url="github.com", browser="brave")

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["url"], "https://github.com")
        self.assertEqual(result["browser_used"], "brave")
        mock_popen.assert_called_once()
        self.assertEqual(mock_popen.call_args[0][0], ["C:/brave.exe", "https://github.com"])

    async def test_play_youtube_extracts_video_id_and_falls_back_on_error(self) -> None:
        ctx = SkillContext(session_id="sess-yt")
        skill = BrowserPlayYoutubeSkill()

        class _OkYoutubeClient:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            async def __aenter__(self) -> _OkYoutubeClient:
                return self

            async def __aexit__(self, *args: Any) -> None:
                return None

            async def get(self, url: str) -> httpx.Response:
                return httpx.Response(
                    200,
                    text='<html>{"videoId":"dQw4w9WgXcQ"}</html>',
                    request=httpx.Request("GET", url),
                )

        with (
            patch.object(browser_media_tools.httpx, "AsyncClient", side_effect=_OkYoutubeClient),
            patch.object(browser_media_tools, "resolve_browser_executable", return_value="C:/brave.exe"),
            patch.object(browser_media_tools.subprocess, "Popen") as mock_popen,
        ):
            res_ok = await skill.execute(ctx, query="lofi beats", browser="brave", direct_play=True)

        self.assertEqual(res_ok["status"], "ok")
        self.assertEqual(res_ok["mode"], "direct_video")
        self.assertEqual(res_ok["url"], "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        mock_popen.assert_called_once()

        class _FailYoutubeClient:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            async def __aenter__(self) -> _FailYoutubeClient:
                return self

            async def __aexit__(self, *args: Any) -> None:
                return None

            async def get(self, url: str) -> httpx.Response:
                raise httpx.ConnectTimeout("timeout")

        with (
            patch.object(browser_media_tools.httpx, "AsyncClient", side_effect=_FailYoutubeClient),
            patch.object(browser_media_tools, "resolve_browser_executable", return_value=None),
            patch.object(browser_media_tools.webbrowser, "open") as mock_open,
        ):
            res_fb = await skill.execute(ctx, query="lofi beats", browser="chrome", direct_play=True)

        self.assertEqual(res_fb["status"], "ok")
        self.assertEqual(res_fb["mode"], "search")
        self.assertIn("results?search_query=lofi+beats", res_fb["url"])
        self.assertTrue(res_fb["fallback_used"])
        mock_open.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
