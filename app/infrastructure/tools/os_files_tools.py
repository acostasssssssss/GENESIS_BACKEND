from __future__ import annotations

import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

from app.domain.ports.skills import BaseSkillPort, SkillContext

logger = logging.getLogger(__name__)

_PROTECTED_SYSTEM_ROOTS: tuple[Path, ...] = (
    Path("C:/Windows"),
    Path("C:/Program Files"),
    Path("C:/Program Files (x86)"),
    Path("C:/ProgramData"),
)


def resolve_base_location(base_location: str = "desktop") -> Path:
    loc = (base_location or "desktop").strip().lower()
    home = Path.home()

    if loc in {"desktop", "escritorio"}:
        for candidate in (
            home / "Desktop",
            home / "OneDrive" / "Desktop",
            home / "OneDrive" / "Escritorio",
        ):
            if candidate.exists() and candidate.is_dir():
                return candidate.resolve()
        return (home / "Desktop").resolve()

    if loc in {"documents", "documentos"}:
        for candidate in (
            home / "Documents",
            home / "OneDrive" / "Documents",
            home / "OneDrive" / "Documentos",
        ):
            if candidate.exists() and candidate.is_dir():
                return candidate.resolve()
        return (home / "Documents").resolve()

    if loc in {"downloads", "descargas"}:
        return (home / "Downloads").resolve()

    if loc == "custom":
        return home.resolve()

    custom_path = Path(base_location).expanduser()
    if custom_path.is_absolute():
        return custom_path.resolve()
    return (home / "Desktop").resolve()


def is_protected_system_path(target: Path) -> bool:
    resolved = target.expanduser().resolve()
    home = Path.home().resolve()

    # Bloquear raíz de unidad (ej. C:\) o raíz del perfil de usuario
    if resolved == resolved.parent or resolved == home:
        return True

    resolved_str = str(resolved).lower().rstrip("\\/")
    for protected in _PROTECTED_SYSTEM_ROOTS:
        prot_str = str(protected.resolve()).lower().rstrip("\\/")
        if resolved_str == prot_str or resolved_str.startswith(prot_str + os.sep):
            return True

    return False


def _resolve_target_path(raw_path: str, base_location: str = "desktop") -> Path:
    cleaned = (raw_path or "").strip()
    base = resolve_base_location(base_location)
    if not cleaned:
        return base

    candidate = Path(cleaned).expanduser()
    if candidate.is_absolute():
        return candidate.resolve()
    return (base / candidate).resolve()


class OsCreateFolderSkill(BaseSkillPort):
    name = "os_create_folder"
    description = (
        "Crea una carpeta en el Escritorio, Documentos, Descargas o una ruta permitida."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "folder_name": {
                "type": "string",
                "description": "Nombre o subruta de la carpeta a crear (ej. 'Proyectos/Nuevo').",
            },
            "base_location": {
                "type": "string",
                "enum": ["desktop", "documents", "downloads", "custom"],
                "description": "Ubicación base (por defecto 'desktop').",
            },
        },
        "required": ["folder_name"],
    }

    async def execute(
        self,
        context: SkillContext,
        **kwargs: Any,
    ) -> dict[str, Any]:
        folder_name = str(kwargs.get("folder_name", "")).strip()
        base_location = str(kwargs.get("base_location", "desktop") or "desktop")
        if not folder_name:
            return {"error": "Debes indicar el nombre de la carpeta a crear."}

        target = _resolve_target_path(folder_name, base_location)
        if is_protected_system_path(target):
            return {
                "error": f"Operación bloqueada por seguridad en ruta protegida del sistema: {target}"
            }

        try:
            target.mkdir(parents=True, exist_ok=True)
            return {
                "status": "ok",
                "path": str(target),
                "name": target.name,
            }
        except Exception as exc:
            logger.exception("Error creando carpeta '%s'", target)
            return {"error": f"No se pudo crear la carpeta: {exc}"}


class OsListDirectorySkill(BaseSkillPort):
    name = "os_list_directory"
    description = (
        "Lista de forma compacta las carpetas y archivos de una ubicación local."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Subruta o ruta absoluta a listar (vacío para listar la ubicación base).",
            },
            "base_location": {
                "type": "string",
                "enum": ["desktop", "documents", "downloads", "custom"],
                "description": "Ubicación base (por defecto 'desktop').",
            },
            "max_items": {
                "type": "integer",
                "description": "Máximo de elementos a devolver (por defecto 30).",
            },
        },
        "required": [],
    }

    async def execute(
        self,
        context: SkillContext,
        **kwargs: Any,
    ) -> dict[str, Any]:
        raw_path = str(kwargs.get("path", "") or "")
        base_location = str(kwargs.get("base_location", "desktop") or "desktop")
        max_items = max(1, min(100, int(kwargs.get("max_items", 30) or 30)))

        target = _resolve_target_path(raw_path, base_location)
        if not target.exists():
            return {"error": f"La ruta no existe: {target}"}
        if not target.is_dir():
            return {"error": f"La ruta no es una carpeta: {target}"}

        try:
            entries = sorted(
                target.iterdir(),
                key=lambda p: (not p.is_dir(), p.name.lower()),
            )
            items = [
                {
                    "name": entry.name,
                    "type": "dir" if entry.is_dir() else "file",
                }
                for entry in entries[:max_items]
            ]
            return {
                "status": "ok",
                "path": str(target),
                "total": len(entries),
                "shown": len(items),
                "items": items,
            }
        except Exception as exc:
            logger.exception("Error listando directorio '%s'", target)
            return {"error": f"No se pudo listar el directorio: {exc}"}


class OsRenameOrMoveSkill(BaseSkillPort):
    name = "os_rename_or_move"
    description = (
        "Renombra o mueve un archivo o carpeta dentro de rutas permitidas."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "source": {
                "type": "string",
                "description": "Nombre o ruta de origen.",
            },
            "destination": {
                "type": "string",
                "description": "Nuevo nombre o ruta de destino.",
            },
            "base_location": {
                "type": "string",
                "enum": ["desktop", "documents", "downloads", "custom"],
                "description": "Ubicación base (por defecto 'desktop').",
            },
        },
        "required": ["source", "destination"],
    }

    async def execute(
        self,
        context: SkillContext,
        **kwargs: Any,
    ) -> dict[str, Any]:
        source_raw = str(kwargs.get("source", "")).strip()
        dest_raw = str(kwargs.get("destination", "")).strip()
        base_location = str(kwargs.get("base_location", "desktop") or "desktop")

        if not source_raw or not dest_raw:
            return {"error": "Debes indicar origen y destino."}

        src = _resolve_target_path(source_raw, base_location)
        dst = _resolve_target_path(dest_raw, base_location)

        if is_protected_system_path(src) or is_protected_system_path(dst):
            return {
                "error": "Operación bloqueada por seguridad: no se permite modificar rutas protegidas del sistema."
            }
        if not src.exists():
            return {"error": f"El origen no existe: {src}"}

        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            moved_path = shutil.move(str(src), str(dst))
            return {
                "status": "ok",
                "source": str(src),
                "destination": str(Path(moved_path).resolve()),
            }
        except Exception as exc:
            logger.exception("Error moviendo/renombrando '%s' -> '%s'", src, dst)
            return {"error": f"No se pudo renombrar o mover: {exc}"}


class OsOpenInExplorerSkill(BaseSkillPort):
    name = "os_open_in_explorer"
    description = "Abre una carpeta en el Explorador de archivos de Windows."
    parameters_schema = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Subruta o ruta absoluta a abrir (vacío para la ubicación base).",
            },
            "base_location": {
                "type": "string",
                "enum": ["desktop", "documents", "downloads", "custom"],
                "description": "Ubicación base (por defecto 'desktop').",
            },
        },
        "required": [],
    }

    async def execute(
        self,
        context: SkillContext,
        **kwargs: Any,
    ) -> dict[str, Any]:
        raw_path = str(kwargs.get("path", "") or "")
        base_location = str(kwargs.get("base_location", "desktop") or "desktop")
        target = _resolve_target_path(raw_path, base_location)

        if not target.exists():
            return {"error": f"La ruta no existe: {target}"}

        try:
            if sys.platform == "win32" and hasattr(os, "startfile"):
                os.startfile(str(target))  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["explorer", str(target)])
            return {"status": "ok", "opened_path": str(target)}
        except Exception as exc:
            logger.exception("Error abriendo Explorador en '%s'", target)
            return {"error": f"No se pudo abrir en el Explorador: {exc}"}


class OsDeletePathSkill(BaseSkillPort):
    name = "os_delete_path"
    description = (
        "Elimina un archivo o carpeta local (requiere confirmación explícita por voz antes de ejecutarse)."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Nombre o ruta del archivo/carpeta a eliminar.",
            },
            "base_location": {
                "type": "string",
                "enum": ["desktop", "documents", "downloads", "custom"],
                "description": "Ubicación base (por defecto 'desktop').",
            },
        },
        "required": ["path"],
    }

    async def execute(
        self,
        context: SkillContext,
        **kwargs: Any,
    ) -> dict[str, Any]:
        raw_path = str(kwargs.get("path", "")).strip()
        base_location = str(kwargs.get("base_location", "desktop") or "desktop")
        if not raw_path:
            return {"error": "Debes indicar la ruta o nombre del elemento a eliminar."}

        target = _resolve_target_path(raw_path, base_location)
        if is_protected_system_path(target):
            return {
                "error": f"Operación bloqueada por seguridad: no se puede eliminar la ruta protegida {target}"
            }
        if not target.exists():
            return {"error": f"El elemento no existe: {target}"}

        try:
            if target.is_dir():
                shutil.rmtree(target)
                kind = "dir"
            else:
                target.unlink()
                kind = "file"
            return {"status": "ok", "deleted_path": str(target), "type": kind}
        except Exception as exc:
            logger.exception("Error eliminando '%s'", target)
            return {"error": f"No se pudo eliminar: {exc}"}
