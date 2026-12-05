import asyncio
from pathlib import Path
import tempfile
from unittest.mock import patch

from app.domain.ports.skills import SkillContext
from app.infrastructure.skills.registry import build_default_registry
from app.infrastructure.skills.sandbox_fs_skills import (
    CreateSandboxItemSkill,
    ListSandboxDirectorySkill,
    SandboxPathError,
    resolve_safe_path,
)


def _run(coro):
    return asyncio.run(coro)


def _ctx() -> SkillContext:
    return SkillContext(session_id="test-sandbox", channel="api")


def test_create_and_list_inside_sandbox():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        list_skill = ListSandboxDirectorySkill()
        create_skill = CreateSandboxItemSkill()

        with patch(
            "app.infrastructure.skills.sandbox_fs_skills.get_allowed_sandbox_roots",
            return_value=[root],
        ):
            # Crear carpeta
            r_dir = _run(
                create_skill.execute(
                    _ctx(),
                    path=str(root / "Proyectos"),
                    item_type="folder",
                )
            )
            assert r_dir["created"] is True
            assert (root / "Proyectos").is_dir()

            # Crear archivo .txt y .md
            r_txt = _run(
                create_skill.execute(
                    _ctx(),
                    path=str(root / "Notas_Genesis.txt"),
                    item_type="file",
                    content="Hola desde GÉNESIS",
                )
            )
            assert r_txt["created"] is True
            assert (root / "Notas_Genesis.txt").read_text(encoding="utf-8") == "Hola desde GÉNESIS"

            r_md = _run(
                create_skill.execute(
                    _ctx(),
                    path=str(root / "Proyectos" / "plan.md"),
                    item_type="file",
                    content="# Plan",
                )
            )
            assert r_md["created"] is True

            # Listar directorio (carpetas primero, luego archivos)
            r_list = _run(list_skill.execute(_ctx(), path=str(root)))
            assert r_list["ok"] is True
            assert r_list["total"] == 2
            assert r_list["items"][0] == {"type": "folder", "name": "Proyectos"}
            assert r_list["items"][1] == {"type": "file", "name": "Notas_Genesis.txt"}


def test_blocks_path_traversal_outside_sandbox_and_sensitive_files():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        bad_paths = [
            str(root / ".." / "escape.txt"),
            r"C:\Windows\System32",
            str(root / ".env"),
            str(root / ".env.local"),
            str(root / "secrets" / "gcp-oauth.keys.json"),
            str(root / "gmail-credentials.json"),
            str(root / ".git" / "config"),
            str(root / ".ssh" / "id_rsa"),
        ]
        for bad in bad_paths:
            try:
                resolve_safe_path(bad, allowed_roots=[root])
                raise AssertionError(f"Debió rechazar ruta peligrosa: {bad}")
            except SandboxPathError:
                pass


def test_blocks_dangerous_extensions():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        create_skill = CreateSandboxItemSkill()

        with patch(
            "app.infrastructure.skills.sandbox_fs_skills.get_allowed_sandbox_roots",
            return_value=[root],
        ):
            for fname in ["script.bat", "run.ps1", "virus.exe", "cmd.cmd", "sin_ext"]:
                res = _run(
                    create_skill.execute(
                        _ctx(),
                        path=str(root / fname),
                        item_type="file",
                        content="echo hi",
                    )
                )
                assert res["created"] is False
                assert not (root / fname).exists()


def test_does_not_overwrite_existing_file():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        existing = root / "diario.txt"
        existing.write_text("Contenido original", encoding="utf-8")

        create_skill = CreateSandboxItemSkill()
        with patch(
            "app.infrastructure.skills.sandbox_fs_skills.get_allowed_sandbox_roots",
            return_value=[root],
        ):
            res = _run(
                create_skill.execute(
                    _ctx(),
                    path=str(existing),
                    item_type="file",
                    content="Intento de sobrescritura",
                )
            )
            assert res["created"] is False
            assert "ya existe" in res["error"].lower()
            assert existing.read_text(encoding="utf-8") == "Contenido original"


def test_registry_conditional_registration_by_genesis_mode():
    local_reg = build_default_registry(genesis_mode="local")
    cloud_reg = build_default_registry(genesis_mode="cloud")

    assert "list_sandbox_directory" in local_reg.list_names()
    assert "create_sandbox_item" in local_reg.list_names()

    assert "list_sandbox_directory" not in cloud_reg.list_names()
    assert "create_sandbox_item" not in cloud_reg.list_names()
