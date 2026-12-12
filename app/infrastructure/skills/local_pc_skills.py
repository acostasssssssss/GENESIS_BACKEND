import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any
from urllib.parse import urlparse
import webbrowser

from app.domain.ports.skills import BaseSkillPort, SkillContext

logger = logging.getLogger(__name__)


def _first_existing_path(candidates: list[str]) -> str | None:
    for candidate in candidates:
        if not candidate:
            continue
        expanded = os.path.expandvars(candidate)
        if Path(expanded).is_file():
            return expanded
    return None


def _resolve_vscode() -> str | None:
    found = shutil.which("code") or shutil.which("code.cmd")
    if found:
        return found
    return _first_existing_path(
        [
            r"%LocalAppData%\Programs\Microsoft VS Code\Code.exe",
            r"%ProgramFiles%\Microsoft VS Code\Code.exe",
        ]
    )


def _resolve_chrome() -> str | None:
    found = shutil.which("chrome") or shutil.which("chrome.exe")
    if found:
        return found
    return _first_existing_path(
        [
            r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
            r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
            r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
        ]
    )


def _resolve_edge() -> str | None:
    found = shutil.which("msedge") or shutil.which("msedge.exe")
    if found:
        return found
    return _first_existing_path(
        [
            r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
            r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
        ]
    )


def _resolve_terminal() -> str | None:
    return shutil.which("wt") or shutil.which("wt.exe") or shutil.which("powershell.exe") or "powershell.exe"


def _resolve_powershell() -> str | None:
    return shutil.which("pwsh") or shutil.which("pwsh.exe") or shutil.which("powershell.exe") or "powershell.exe"


def _resolve_cmd() -> str | None:
    return shutil.which("cmd.exe") or shutil.which("cmd") or "cmd.exe"


_CUI_CONSOLE_NAMES: frozenset[str] = frozenset(
    {"cmd.exe", "cmd", "powershell.exe", "powershell", "pwsh.exe", "pwsh"}
)
_WINDOWS_TERMINAL_NAMES: frozenset[str] = frozenset({"wt.exe", "wt"})


def _validate_working_directory(raw_dir: str | None) -> tuple[Path | None, str | None]:
    if raw_dir is None:
        return None, None
    cleaned = str(raw_dir).strip()
    if not cleaned:
        return None, None
    if "\x00" in cleaned:
        return None, "La ruta working_directory contiene caracteres de control inválidos."
    try:
        resolved = Path(cleaned).expanduser().resolve()
    except OSError as exc:
        return None, f"No se pudo resolver el directorio '{cleaned}': {exc}"
    if not resolved.exists():
        return None, f"El directorio especificado no existe: {resolved}"
    if not resolved.is_dir():
        return None, f"La ruta especificada no es un directorio válido: {resolved}"
    return resolved, None


def _resolve_spotify() -> str | None:
    found = shutil.which("spotify") or shutil.which("spotify.exe")
    if found:
        return found
    return _first_existing_path(
        [
            r"%AppData%\Spotify\Spotify.exe",
            r"%LocalAppData%\Microsoft\WindowsApps\Spotify.exe",
        ]
    )


# Whitelist explícita de aplicaciones seguras en Windows
APP_WHITELIST: dict[str, dict[str, Any]] = {
    "vscode": {
        "display_name": "Visual Studio Code",
        "synonyms": ["code", "visual studio code", "vs code"],
        "resolver": _resolve_vscode,
    },
    "chrome": {
        "display_name": "Google Chrome",
        "synonyms": ["google chrome"],
        "resolver": _resolve_chrome,
    },
    "edge": {
        "display_name": "Microsoft Edge",
        "synonyms": ["microsoft edge", "msedge"],
        "resolver": _resolve_edge,
    },
    "terminal": {
        "display_name": "Windows Terminal",
        "synonyms": ["wt", "windows terminal", "terminal", "consola"],
        "resolver": _resolve_terminal,
    },
    "powershell": {
        "display_name": "PowerShell",
        "synonyms": ["powershell", "pwsh", "power shell", "windows powershell"],
        "resolver": _resolve_powershell,
    },
    "cmd": {
        "display_name": "Símbolo del sistema (CMD)",
        "synonyms": ["cmd", "simbolo del sistema", "símbolo del sistema", "command prompt"],
        "resolver": _resolve_cmd,
    },
    "explorador": {
        "display_name": "Explorador de archivos",
        "synonyms": ["explorer", "archivos", "explorador de archivos"],
        "resolver": lambda: shutil.which("explorer.exe") or "explorer.exe",
    },
    "calculadora": {
        "display_name": "Calculadora",
        "synonyms": ["calc", "calculator"],
        "resolver": lambda: shutil.which("calc.exe") or "calc.exe",
    },
    "bloc": {
        "display_name": "Bloc de notas",
        "synonyms": ["notepad", "bloc de notas"],
        "resolver": lambda: shutil.which("notepad.exe") or "notepad.exe",
    },
    "spotify": {
        "display_name": "Spotify",
        "synonyms": [],
        "resolver": _resolve_spotify,
    },
}


def resolve_canonical_app(raw_name: str) -> str | None:
    normalized = (raw_name or "").strip().lower()
    if not normalized:
        return None
    if normalized in APP_WHITELIST:
        return normalized
    for canonical, meta in APP_WHITELIST.items():
        if normalized in meta["synonyms"]:
            return canonical
    return None


class OpenApplicationSkill(BaseSkillPort):
    name = "open_application"
    description = (
        "Abre una aplicación local autorizada o una consola visual interactiva en el PC. "
        "Alias permitidos: terminal, powershell, cmd, vscode, chrome, edge, explorador, calculadora, bloc, spotify. "
        "Opcionalmente acepta working_directory para abrir terminal, powershell, cmd o vscode directamente en una carpeta."
    )
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "app_name": {
                "type": "string",
                "description": (
                    "Nombre o alias de la aplicación o consola a abrir. "
                    "Permitidos: terminal, powershell, cmd, vscode, chrome, edge, explorador, calculadora, bloc, spotify."
                ),
            },
            "working_directory": {
                "type": "string",
                "description": (
                    "Directorio inicial opcional para abrir terminal, powershell, cmd o vscode "
                    "(ej. 'C:\\proyectos\\GENESIS_BACKEND' o '~/Desktop')."
                ),
            },
        },
        "required": ["app_name"],
    }

    async def execute(
        self,
        context: SkillContext,
        **kwargs: Any,
    ) -> dict[str, Any]:
        raw_name = str(kwargs.get("app_name") or "").strip()
        canonical = resolve_canonical_app(raw_name)

        if canonical is None:
            allowed_list = ", ".join(APP_WHITELIST.keys())
            return {
                "opened": False,
                "error": (
                    f"La aplicación '{raw_name}' no está autorizada por seguridad. "
                    f"Solo puedo abrir: {allowed_list}."
                ),
            }

        raw_working_dir = kwargs.get("working_directory")
        resolved_dir, dir_error = _validate_working_directory(
            str(raw_working_dir) if raw_working_dir is not None else None
        )
        if dir_error is not None:
            return {
                "opened": False,
                "app": canonical,
                "error": dir_error,
            }

        meta = APP_WHITELIST[canonical]
        display_name = str(meta["display_name"])
        executable = meta["resolver"]()

        if not executable:
            return {
                "opened": False,
                "app": canonical,
                "error": f"No encontré {display_name} instalado en este equipo.",
            }

        exe_basename = Path(executable).name.lower()
        popen_args: list[str] = [executable]
        popen_kwargs: dict[str, Any] = {"shell": False}

        if exe_basename in _WINDOWS_TERMINAL_NAMES:
            if resolved_dir is not None:
                popen_args.extend(["-d", str(resolved_dir)])
        elif exe_basename in _CUI_CONSOLE_NAMES:
            if resolved_dir is not None:
                popen_kwargs["cwd"] = str(resolved_dir)
            if sys.platform == "win32":
                popen_kwargs["creationflags"] = subprocess.CREATE_NEW_CONSOLE
        elif canonical == "vscode" and resolved_dir is not None:
            popen_args.append(str(resolved_dir))
        elif resolved_dir is not None:
            popen_kwargs["cwd"] = str(resolved_dir)

        try:
            subprocess.Popen(popen_args, **popen_kwargs)
            logger.info(
                "Aplicación local lanzada: %s (%s)%s",
                canonical,
                executable,
                f" en {resolved_dir}" if resolved_dir is not None else "",
            )
            response: dict[str, Any] = {
                "opened": True,
                "app": canonical,
                "message": (
                    f"Listo, abriendo {display_name} en {resolved_dir}."
                    if resolved_dir is not None
                    else f"Listo, abriendo {display_name}."
                ),
            }
            if resolved_dir is not None:
                response["working_directory"] = str(resolved_dir)
            return response
        except FileNotFoundError:
            return {
                "opened": False,
                "app": canonical,
                "error": f"No encontré {display_name} instalado en este equipo.",
            }
        except Exception as exc:
            logger.warning("Error lanzando aplicación '%s': %s", canonical, exc)
            return {
                "opened": False,
                "app": canonical,
                "error": f"No pude abrir {display_name} en este momento.",
            }


class OpenUrlSkill(BaseSkillPort):
    name = "open_url"
    description = (
        "Abre una página web segura (solo http o https) en el navegador predeterminado del PC local."
    )
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "url": {
                "type": "string",
                "description": "URL completa con esquema http:// o https:// para abrir en el navegador.",
            },
        },
        "required": ["url"],
    }

    async def execute(
        self,
        context: SkillContext,
        **kwargs: Any,
    ) -> dict[str, Any]:
        raw_url = str(kwargs.get("url") or "").strip()
        parsed = urlparse(raw_url)

        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            return {
                "opened": False,
                "error": (
                    "URL rechazada por seguridad. Solo se permiten enlaces válidos "
                    "que comiencen con http:// o https://."
                ),
            }

        try:
            webbrowser.open(raw_url)
            logger.info("URL abierta en navegador local: %s", raw_url)
            return {
                "opened": True,
                "url": raw_url,
                "message": f"Listo, abriendo {parsed.netloc} en tu navegador.",
            }
        except Exception as exc:
            logger.warning("Error abriendo URL '%s': %s", raw_url, exc)
            return {
                "opened": False,
                "error": "No pude abrir el enlace en el navegador en este momento.",
            }
