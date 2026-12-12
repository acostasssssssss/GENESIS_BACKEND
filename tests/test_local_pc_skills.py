import asyncio
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from app.domain.ports.skills import SkillContext
from app.infrastructure.config.settings import settings
from app.infrastructure.skills.local_pc_skills import (
    APP_WHITELIST,
    OpenApplicationSkill,
    OpenUrlSkill,
    ReadLocalFileSkill,
)
from app.infrastructure.skills.registry import build_default_registry


def _run(coro):
    return asyncio.run(coro)


def _ctx() -> SkillContext:
    return SkillContext(session_id="test-pc", channel="api")


def test_open_whitelisted_app_calls_popen_with_shell_false():
    skill = OpenApplicationSkill()
    with patch.dict(
        APP_WHITELIST["vscode"],
        {"resolver": lambda: r"C:\Program Files\Microsoft VS Code\Code.exe"},
    ), patch("subprocess.Popen", return_value=MagicMock()) as mock_popen:
        result = _run(skill.execute(_ctx(), app_name="Visual Studio Code"))

    assert result["opened"] is True
    assert result["app"] == "vscode"
    mock_popen.assert_called_once_with(
        [r"C:\Program Files\Microsoft VS Code\Code.exe"],
        shell=False,
    )


def test_open_application_rejects_unauthorized_apps():
    skill = OpenApplicationSkill()
    forbidden_inputs = [
        "cmd /c dir",
        "cmd & calc",
        "powershell -c whoami",
        "regedit",
        "rm -rf /",
        "",
    ]

    with patch("subprocess.Popen") as mock_popen:
        for bad in forbidden_inputs:
            res = _run(skill.execute(_ctx(), app_name=bad))
            assert res["opened"] is False
            assert "error" in res

    mock_popen.assert_not_called()


def test_open_application_handles_missing_executable_gracefully():
    skill = OpenApplicationSkill()
    with patch.dict(
        APP_WHITELIST["spotify"],
        {"resolver": lambda: None},
    ), patch("subprocess.Popen") as mock_popen:
        res = _run(skill.execute(_ctx(), app_name="spotify"))

    assert res["opened"] is False
    assert "No encontré" in res["error"]
    mock_popen.assert_not_called()


def test_open_url_allows_valid_http_and_https():
    skill = OpenUrlSkill()
    with patch("webbrowser.open", return_value=True) as mock_open:
        res = _run(skill.execute(_ctx(), url="https://github.com/carlos"))

    assert res["opened"] is True
    assert res["url"] == "https://github.com/carlos"
    mock_open.assert_called_once_with("https://github.com/carlos")


def test_open_url_rejects_unsafe_schemes():
    skill = OpenUrlSkill()
    unsafe_urls = [
        "file:///C:/Windows/System32/cmd.exe",
        "javascript:alert(1)",
        "cmd://calc",
        "ftp://example.com/file",
        "not-a-url",
        "",
    ]

    with patch("webbrowser.open") as mock_open:
        for bad_url in unsafe_urls:
            res = _run(skill.execute(_ctx(), url=bad_url))
            assert res["opened"] is False
            assert "error" in res

    mock_open.assert_not_called()


def test_registry_conditional_registration_by_genesis_mode():
    local_reg = build_default_registry(genesis_mode="local")
    cloud_reg = build_default_registry(genesis_mode="cloud")

    assert "open_application" in local_reg.list_names()
    assert "read_local_file" in local_reg.list_names()
    assert "open_url" in local_reg.list_names()

    assert "open_application" not in cloud_reg.list_names()
    assert "read_local_file" not in cloud_reg.list_names()
    assert "open_url" not in cloud_reg.list_names()


class TestLocalPcSkillsVisualTerminals(unittest.TestCase):
    def test_open_whitelisted_vscode_without_working_dir_exact_popen(self) -> None:
        test_open_whitelisted_app_calls_popen_with_shell_false()

    def test_open_application_rejects_injections_and_forbidden_bins(self) -> None:
        test_open_application_rejects_unauthorized_apps()

    def test_open_cmd_uses_create_new_console_on_windows(self) -> None:
        skill = OpenApplicationSkill()
        with (
            patch.dict(APP_WHITELIST["cmd"], {"resolver": lambda: r"C:\Windows\System32\cmd.exe"}),
            patch("app.infrastructure.skills.local_pc_skills.sys.platform", "win32"),
            patch("subprocess.Popen", return_value=MagicMock()) as mock_popen,
        ):
            res = _run(skill.execute(_ctx(), app_name="cmd"))

        self.assertTrue(res["opened"])
        self.assertEqual(res["app"], "cmd")
        mock_popen.assert_called_once_with(
            [r"C:\Windows\System32\cmd.exe"],
            shell=False,
            creationflags=subprocess.CREATE_NEW_CONSOLE,
        )

    def test_open_powershell_uses_create_new_console_on_windows(self) -> None:
        skill = OpenApplicationSkill()
        with (
            patch.dict(
                APP_WHITELIST["powershell"],
                {"resolver": lambda: r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"},
            ),
            patch("app.infrastructure.skills.local_pc_skills.sys.platform", "win32"),
            patch("subprocess.Popen", return_value=MagicMock()) as mock_popen,
        ):
            res = _run(skill.execute(_ctx(), app_name="powershell"))

        self.assertTrue(res["opened"])
        self.assertEqual(res["app"], "powershell")
        mock_popen.assert_called_once_with(
            [r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"],
            shell=False,
            creationflags=subprocess.CREATE_NEW_CONSOLE,
        )

    def test_open_terminal_with_wt_and_fallback_to_powershell(self) -> None:
        skill = OpenApplicationSkill()
        with (
            patch.dict(APP_WHITELIST["terminal"], {"resolver": lambda: r"C:\Tools\wt.exe"}),
            patch("app.infrastructure.skills.local_pc_skills.sys.platform", "win32"),
            patch("subprocess.Popen", return_value=MagicMock()) as mock_popen,
        ):
            res = _run(skill.execute(_ctx(), app_name="terminal"))

        self.assertTrue(res["opened"])
        self.assertEqual(res["app"], "terminal")
        mock_popen.assert_called_once_with([r"C:\Tools\wt.exe"], shell=False)

        with (
            patch.dict(APP_WHITELIST["terminal"], {"resolver": lambda: r"C:\Windows\System32\powershell.exe"}),
            patch("app.infrastructure.skills.local_pc_skills.sys.platform", "win32"),
            patch("subprocess.Popen", return_value=MagicMock()) as mock_popen_fb,
        ):
            res_fb = _run(skill.execute(_ctx(), app_name="terminal"))

        self.assertTrue(res_fb["opened"])
        mock_popen_fb.assert_called_once_with(
            [r"C:\Windows\System32\powershell.exe"],
            shell=False,
            creationflags=subprocess.CREATE_NEW_CONSOLE,
        )

    def test_working_directory_valid_for_cmd_powershell_wt_and_vscode(self) -> None:
        skill = OpenApplicationSkill()
        with tempfile.TemporaryDirectory() as tmpdir:
            resolved_str = str(Path(tmpdir).resolve())

            with (
                patch.dict(APP_WHITELIST["cmd"], {"resolver": lambda: r"C:\Windows\System32\cmd.exe"}),
                patch("app.infrastructure.skills.local_pc_skills.sys.platform", "win32"),
                patch("subprocess.Popen", return_value=MagicMock()) as mock_cmd,
            ):
                res_cmd = _run(skill.execute(_ctx(), app_name="cmd", working_directory=tmpdir))
            self.assertTrue(res_cmd["opened"])
            self.assertEqual(res_cmd["working_directory"], resolved_str)
            mock_cmd.assert_called_once_with(
                [r"C:\Windows\System32\cmd.exe"],
                shell=False,
                cwd=resolved_str,
                creationflags=subprocess.CREATE_NEW_CONSOLE,
            )

            with (
                patch.dict(APP_WHITELIST["powershell"], {"resolver": lambda: r"C:\Windows\System32\powershell.exe"}),
                patch("app.infrastructure.skills.local_pc_skills.sys.platform", "win32"),
                patch("subprocess.Popen", return_value=MagicMock()) as mock_ps,
            ):
                res_ps = _run(skill.execute(_ctx(), app_name="powershell", working_directory=tmpdir))
            self.assertTrue(res_ps["opened"])
            mock_ps.assert_called_once_with(
                [r"C:\Windows\System32\powershell.exe"],
                shell=False,
                cwd=resolved_str,
                creationflags=subprocess.CREATE_NEW_CONSOLE,
            )

            with (
                patch.dict(APP_WHITELIST["terminal"], {"resolver": lambda: r"C:\Tools\wt.exe"}),
                patch("app.infrastructure.skills.local_pc_skills.sys.platform", "win32"),
                patch("subprocess.Popen", return_value=MagicMock()) as mock_wt,
            ):
                res_wt = _run(skill.execute(_ctx(), app_name="terminal", working_directory=tmpdir))
            self.assertTrue(res_wt["opened"])
            mock_wt.assert_called_once_with(
                [r"C:\Tools\wt.exe", "-d", resolved_str],
                shell=False,
            )

            with (
                patch.dict(APP_WHITELIST["vscode"], {"resolver": lambda: r"C:\VSCode\Code.exe"}),
                patch("subprocess.Popen", return_value=MagicMock()) as mock_code,
            ):
                res_code = _run(skill.execute(_ctx(), app_name="vscode", working_directory=tmpdir))
            self.assertTrue(res_code["opened"])
            mock_code.assert_called_once_with(
                [r"C:\VSCode\Code.exe", resolved_str],
                shell=False,
            )

    def test_working_directory_invalid_nonexistent_file_or_null_byte_blocked(self) -> None:
        skill = OpenApplicationSkill()
        with tempfile.TemporaryDirectory() as tmpdir:
            file_path = Path(tmpdir) / "nota_dir.txt"
            file_path.write_text("hola", encoding="utf-8")
            missing_path = str(Path(tmpdir) / "no_existe_xyz")

            with patch("subprocess.Popen") as mock_popen:
                res_missing = _run(skill.execute(_ctx(), app_name="cmd", working_directory=missing_path))
                res_file = _run(skill.execute(_ctx(), app_name="powershell", working_directory=str(file_path)))
                res_null = _run(skill.execute(_ctx(), app_name="terminal", working_directory=f"{tmpdir}\x00bad"))

            self.assertFalse(res_missing["opened"])
            self.assertIn("no existe", res_missing["error"].lower())
            self.assertFalse(res_file["opened"])
            self.assertIn("no es un directorio", res_file["error"].lower())
            self.assertFalse(res_null["opened"])
            mock_popen.assert_not_called()

    def test_initial_command_for_cmd_powershell_and_wt(self) -> None:
        skill = OpenApplicationSkill()
        with tempfile.TemporaryDirectory() as tmpdir:
            resolved_str = str(Path(tmpdir).resolve())

            with (
                patch.dict(APP_WHITELIST["cmd"], {"resolver": lambda: r"C:\Windows\System32\cmd.exe"}),
                patch("app.infrastructure.skills.local_pc_skills.sys.platform", "win32"),
                patch.object(settings, "GENESIS_ALLOW_VISUAL_TERMINAL_COMMANDS", True),
                patch("subprocess.Popen", return_value=MagicMock()) as mock_cmd,
            ):
                res_cmd = _run(
                    skill.execute(
                        _ctx(),
                        app_name="cmd",
                        working_directory=tmpdir,
                        initial_command="dir",
                    )
                )
            self.assertTrue(res_cmd["opened"])
            self.assertEqual(res_cmd["initial_command"], "dir")
            mock_cmd.assert_called_once_with(
                [r"C:\Windows\System32\cmd.exe", "/k", "dir"],
                shell=False,
                cwd=resolved_str,
                creationflags=subprocess.CREATE_NEW_CONSOLE,
            )

            with (
                patch.dict(APP_WHITELIST["powershell"], {"resolver": lambda: r"C:\Windows\System32\powershell.exe"}),
                patch("app.infrastructure.skills.local_pc_skills.sys.platform", "win32"),
                patch.object(settings, "GENESIS_ALLOW_VISUAL_TERMINAL_COMMANDS", True),
                patch("subprocess.Popen", return_value=MagicMock()) as mock_ps,
            ):
                res_ps = _run(
                    skill.execute(_ctx(), app_name="powershell", initial_command="ls")
                )
            self.assertTrue(res_ps["opened"])
            mock_ps.assert_called_once_with(
                [r"C:\Windows\System32\powershell.exe", "-NoExit", "-Command", "ls"],
                shell=False,
                creationflags=subprocess.CREATE_NEW_CONSOLE,
            )

            with (
                patch.dict(APP_WHITELIST["terminal"], {"resolver": lambda: r"C:\Tools\wt.exe"}),
                patch(
                    "app.infrastructure.skills.local_pc_skills._resolve_powershell",
                    return_value=r"C:\Windows\System32\powershell.exe",
                ),
                patch("app.infrastructure.skills.local_pc_skills.sys.platform", "win32"),
                patch.object(settings, "GENESIS_ALLOW_VISUAL_TERMINAL_COMMANDS", True),
                patch("subprocess.Popen", return_value=MagicMock()) as mock_wt,
            ):
                res_wt = _run(
                    skill.execute(
                        _ctx(),
                        app_name="terminal",
                        working_directory=tmpdir,
                        initial_command="ls",
                    )
                )
            self.assertTrue(res_wt["opened"])
            mock_wt.assert_called_once_with(
                [
                    r"C:\Tools\wt.exe",
                    "-d",
                    resolved_str,
                    r"C:\Windows\System32\powershell.exe",
                    "-NoExit",
                    "-Command",
                    "ls",
                ],
                shell=False,
            )

    def test_initial_command_security_rejections_and_env_toggle(self) -> None:
        skill = OpenApplicationSkill()
        with (
            patch.object(settings, "GENESIS_ALLOW_VISUAL_TERMINAL_COMMANDS", True),
            patch("subprocess.Popen") as mock_popen,
        ):
            res_non_console = _run(
                skill.execute(_ctx(), app_name="calculadora", initial_command="dir")
            )
            self.assertFalse(res_non_console["opened"])

            for bad_cmd in (
                "rm -rf /",
                "del /s /q C:\\",
                "powershell -enc AAA",
                "dir\nwhoami",
                "iex (New-Object Net.WebClient)",
            ):
                res = _run(
                    skill.execute(_ctx(), app_name="powershell", initial_command=bad_cmd)
                )
                self.assertFalse(res["opened"], msg=f"No bloqueó comando peligroso: {bad_cmd}")

        with (
            patch.object(settings, "GENESIS_ALLOW_VISUAL_TERMINAL_COMMANDS", False),
            patch("subprocess.Popen") as mock_popen_disabled,
        ):
            res_disabled = _run(
                skill.execute(_ctx(), app_name="cmd", initial_command="dir")
            )
            self.assertFalse(res_disabled["opened"])
            self.assertIn("deshabilitada", res_disabled["error"].lower())

        mock_popen.assert_not_called()
        mock_popen_disabled.assert_not_called()

    def test_registry_registers_read_local_file_only_in_local_mode(self) -> None:
        test_registry_conditional_registration_by_genesis_mode()


class TestReadLocalFileSkill(unittest.TestCase):
    def test_read_valid_markdown_and_adaptive_truncation_by_provider(self) -> None:
        skill = ReadLocalFileSkill()
        with tempfile.TemporaryDirectory() as tmpdir:
            md_file = Path(tmpdir) / "GUIA_DEMO.md"
            big_text = "A" * 6000
            md_file.write_text(big_text, encoding="utf-8")

            # Groq (automático -> 4500 chars)
            with (
                patch.object(settings, "LLM_PROVIDER", "groq"),
                patch.object(settings, "GENESIS_FILE_READ_MAX_CHARS", None),
            ):
                res_groq = _run(skill.execute(_ctx(), file_path=str(md_file)))
            self.assertTrue(res_groq["read"])
            self.assertTrue(res_groq["truncated"])
            self.assertEqual(res_groq["chars_read"], 4500)
            self.assertIn("Truncado a 4500 caracteres", res_groq["content"])

            # Gemini (automático -> 35000 chars, lee todo sin truncar)
            with (
                patch.object(settings, "LLM_PROVIDER", "gemini"),
                patch.object(settings, "GENESIS_FILE_READ_MAX_CHARS", None),
            ):
                res_gemini = _run(skill.execute(_ctx(), file_path=str(md_file)))
            self.assertTrue(res_gemini["read"])
            self.assertFalse(res_gemini["truncated"])
            self.assertEqual(res_gemini["chars_read"], 6000)

            # Override explícito por .env
            with (
                patch.object(settings, "LLM_PROVIDER", "groq"),
                patch.object(settings, "GENESIS_FILE_READ_MAX_CHARS", 1200),
            ):
                res_custom = _run(skill.execute(_ctx(), file_path=str(md_file)))
            self.assertTrue(res_custom["read"])
            self.assertTrue(res_custom["truncated"])
            self.assertEqual(res_custom["chars_read"], 1200)

    def test_blocks_sensitive_files_unconditionally_and_allows_env_example(self) -> None:
        skill = ReadLocalFileSkill()
        with tempfile.TemporaryDirectory() as tmpdir:
            sensitive_names = [
                ".env",
                ".env.local",
                ".env.production",
                "id_rsa",
                "clave.pem",
                "secret.key",
                "credentials.json",
                "token.json",
            ]
            with (
                patch.object(settings, "LLM_PROVIDER", "gemini"),
                patch.object(settings, "GENESIS_FILE_READ_MAX_CHARS", 50000),
            ):
                for fname in sensitive_names:
                    fpath = Path(tmpdir) / fname
                    fpath.write_text("SECRET=123", encoding="utf-8")
                    res = _run(skill.execute(_ctx(), file_path=str(fpath)))
                    self.assertFalse(res["read"], msg=f"No bloqueó archivo sensible: {fname}")
                    self.assertIn("privacidad", res["error"].lower())

                # .env.example SÍ está permitido
                env_ex = Path(tmpdir) / ".env.example"
                env_ex.write_text("APP_NAME=GENESIS\n", encoding="utf-8")
                res_ex = _run(skill.execute(_ctx(), file_path=str(env_ex)))
                self.assertTrue(res_ex["read"])
                self.assertIn("APP_NAME=GENESIS", res_ex["content"])

    def test_rejects_binary_directory_and_missing_file(self) -> None:
        skill = ReadLocalFileSkill()
        with tempfile.TemporaryDirectory() as tmpdir:
            bin_file = Path(tmpdir) / "blob.bin"
            bin_file.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00IHDR")

            res_bin = _run(skill.execute(_ctx(), file_path=str(bin_file)))
            res_dir = _run(skill.execute(_ctx(), file_path=tmpdir))
            res_missing = _run(skill.execute(_ctx(), file_path=str(Path(tmpdir) / "nope.md")))

            self.assertFalse(res_bin["read"])
            self.assertIn("binario", res_bin["error"].lower())
            self.assertFalse(res_dir["read"])
            self.assertFalse(res_missing["read"])
