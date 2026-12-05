import logging
import os
from pathlib import Path
from typing import Any

from app.domain.ports.skills import BaseSkillPort, SkillContext

logger = logging.getLogger(__name__)

ALLOWED_TEXT_EXTENSIONS = {".txt", ".md", ".json", ".csv", ".log"}
BLOCKED_PATH_PARTS = {".env", "secrets", ".git", ".ssh"}
BLOCKED_FILE_SUFFIXES = (".keys.json", "credentials.json")
MAX_LIST_ITEMS = 25
MAX_FILE_CONTENT_CHARS = 10_000


class SandboxPathError(ValueError):
    """Error controlado cuando una ruta viola la política del sandbox."""


def get_allowed_sandbox_roots() -> list[Path]:
    roots: list[Path] = []
    seen: set[Path] = set()

    def _add(p: Path) -> None:
        try:
            resolved = p.expanduser().resolve()
        except Exception:
            return
        if resolved.exists() and resolved.is_dir() and resolved not in seen:
            seen.add(resolved)
            roots.append(resolved)

    home = Path.home()
    _add(home / "Desktop")
    _add(home / "Documents")

    extra_raw = os.environ.get("GENESIS_SANDBOX_DIRS", "").strip()
    if extra_raw:
        sep = ";" if ";" in extra_raw else ","
        for part in extra_raw.split(sep):
            cleaned = part.strip()
            if cleaned:
                _add(Path(cleaned))

    return roots


def _expand_friendly_alias(raw_path: str) -> Path:
    cleaned = raw_path.strip().replace("\\", "/")
    parts = [p for p in cleaned.split("/") if p]
    if not parts:
        raise SandboxPathError("La ruta no puede estar vacía.")

    first = parts[0].lower()
    rest = parts[1:]
    home = Path.home()

    if first in {"desktop", "escritorio"}:
        return home.joinpath("Desktop", *rest)
    if first in {"documents", "documentos"}:
        return home.joinpath("Documents", *rest)

    return Path(raw_path.strip()).expanduser()


def _has_sensitive_component(path: Path) -> bool:
    for part in path.parts:
        lower = part.lower()
        if lower in BLOCKED_PATH_PARTS:
            return True
        if lower.startswith(".env."):
            return True
        if any(lower.endswith(suffix) for suffix in BLOCKED_FILE_SUFFIXES):
            return True
    return False


def resolve_safe_path(
    raw_path: str,
    allowed_roots: list[Path] | None = None,
) -> Path:
    if not raw_path or not raw_path.strip():
        raise SandboxPathError("Debes indicar una ruta válida dentro del sandbox.")

    roots = allowed_roots if allowed_roots is not None else get_allowed_sandbox_roots()
    if not roots:
        raise SandboxPathError("No hay carpetas de sandbox configuradas en este equipo.")

    resolved_roots = [r.resolve() for r in roots]
    candidate = _expand_friendly_alias(raw_path)

    # Si es una ruta relativa sin alias (ej. "Proyectos"), se rechaza si no está dentro de un root
    try:
        resolved = candidate.resolve()
    except Exception as exc:
        raise SandboxPathError("La ruta especificada no es válida.") from exc

    if not any(resolved.is_relative_to(root) for root in resolved_roots):
        raise SandboxPathError(
            "Acceso denegado por seguridad: la ruta está fuera de las carpetas permitidas (Escritorio/Documentos)."
        )

    if _has_sensitive_component(resolved):
        raise SandboxPathError(
            "Acceso denegado por seguridad: no se permite acceder ni modificar archivos o carpetas sensibles."
        )

    return resolved


class ListSandboxDirectorySkill(BaseSkillPort):
    name = "list_sandbox_directory"
    description = (
        "Lista carpetas y archivos dentro de ubicaciones seguras del PC local "
        "(Escritorio, Documentos o carpetas configuradas en sandbox). "
        "Acepta alias como 'escritorio', 'documentos' o 'escritorio/Proyectos'."
    )
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Carpeta a listar (ej. 'escritorio', 'documentos', 'escritorio/Proyectos').",
            },
        },
        "required": ["path"],
    }

    async def execute(
        self,
        context: SkillContext,
        **kwargs: Any,
    ) -> dict[str, Any]:
        raw_path = str(kwargs.get("path") or "").strip()
        try:
            target = resolve_safe_path(raw_path)
        except SandboxPathError as exc:
            return {"ok": False, "error": str(exc)}

        if not target.exists():
            return {"ok": False, "error": f"La carpeta '{raw_path}' no existe."}
        if not target.is_dir():
            return {"ok": False, "error": f"'{raw_path}' no es una carpeta."}

        try:
            entries = list(target.iterdir())
        except PermissionError:
            return {"ok": False, "error": "No tengo permisos para leer esa carpeta."}
        except Exception as exc:
            logger.warning("Error listando directorio '%s': %s", target, exc)
            return {"ok": False, "error": "No pude leer el contenido de esa carpeta."}

        # Filtrar componentes sensibles antes de listar
        safe_entries = [e for e in entries if not _has_sensitive_component(e)]
        folders = sorted(
            [e.name for e in safe_entries if e.is_dir()],
            key=str.lower,
        )
        files = sorted(
            [e.name for e in safe_entries if e.is_file()],
            key=str.lower,
        )

        combined: list[dict[str, str]] = [
            {"type": "folder", "name": name} for name in folders
        ] + [{"type": "file", "name": name} for name in files]

        total_count = len(combined)
        truncated = total_count > MAX_LIST_ITEMS
        shown = combined[:MAX_LIST_ITEMS]

        return {
            "ok": True,
            "path": str(target),
            "total": total_count,
            "truncated": truncated,
            "remaining": max(0, total_count - MAX_LIST_ITEMS),
            "items": shown,
        }


class CreateSandboxItemSkill(BaseSkillPort):
    name = "create_sandbox_item"
    description = (
        "Crea una carpeta o archivo de texto seguro (.txt, .md, .json, .csv, .log) "
        "dentro del sandbox local (Escritorio/Documentos). Nunca sobrescribe archivos existentes."
    )
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Ruta destino dentro del sandbox (ej. 'escritorio/Notas_Genesis.txt' o 'escritorio/Proyectos').",
            },
            "item_type": {
                "type": "string",
                "enum": ["folder", "file"],
                "description": "Tipo de elemento a crear: 'folder' o 'file'.",
            },
            "content": {
                "type": "string",
                "description": "Contenido de texto UTF-8 (solo para 'file', máximo 10,000 caracteres).",
            },
        },
        "required": ["path", "item_type"],
    }

    async def execute(
        self,
        context: SkillContext,
        **kwargs: Any,
    ) -> dict[str, Any]:
        raw_path = str(kwargs.get("path") or "").strip()
        item_type = str(kwargs.get("item_type") or "").strip().lower()
        content = str(kwargs.get("content") or "")

        if item_type not in {"folder", "file"}:
            return {
                "created": False,
                "error": "El parámetro 'item_type' debe ser 'folder' o 'file'.",
            }

        try:
            target = resolve_safe_path(raw_path)
        except SandboxPathError as exc:
            return {"created": False, "error": str(exc)}

        if item_type == "folder":
            try:
                target.mkdir(parents=True, exist_ok=True)
                logger.info("Carpeta creada en sandbox: %s", target)
                return {
                    "created": True,
                    "item_type": "folder",
                    "path": str(target),
                    "message": f"Listo, creé la carpeta {target.name}.",
                }
            except Exception as exc:
                logger.warning("Error creando carpeta '%s': %s", target, exc)
                return {"created": False, "error": "No pude crear la carpeta en este momento."}

        # item_type == "file"
        suffix = target.suffix.lower()
        if not suffix or suffix not in ALLOWED_TEXT_EXTENSIONS:
            allowed_str = ", ".join(sorted(ALLOWED_TEXT_EXTENSIONS))
            return {
                "created": False,
                "error": (
                    f"Extensión '{suffix or '(sin extensión)'}' no permitida por seguridad. "
                    f"Solo puedo crear archivos de texto: {allowed_str}."
                ),
            }

        if target.exists():
            return {
                "created": False,
                "path": str(target),
                "error": f"El archivo '{target.name}' ya existe y no lo sobrescribiré por seguridad.",
            }

        if len(content) > MAX_FILE_CONTENT_CHARS:
            return {
                "created": False,
                "error": f"El contenido excede el límite de {MAX_FILE_CONTENT_CHARS} caracteres.",
            }

        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            logger.info("Archivo creado en sandbox: %s", target)
            return {
                "created": True,
                "item_type": "file",
                "path": str(target),
                "message": f"Listo, creé el archivo {target.name}.",
            }
        except Exception as exc:
            logger.warning("Error creando archivo '%s': %s", target, exc)
            return {"created": False, "error": "No pude crear el archivo en este momento."}
