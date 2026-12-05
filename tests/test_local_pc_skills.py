import asyncio
from unittest.mock import MagicMock, patch

from app.domain.ports.skills import SkillContext
from app.infrastructure.skills.local_pc_skills import (
    APP_WHITELIST,
    OpenApplicationSkill,
    OpenUrlSkill,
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
    forbidden_inputs = ["cmd", "regedit", "rm -rf /", "powershell -c whoami", ""]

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
    assert "open_url" in local_reg.list_names()

    assert "open_application" not in cloud_reg.list_names()
    assert "open_url" not in cloud_reg.list_names()
