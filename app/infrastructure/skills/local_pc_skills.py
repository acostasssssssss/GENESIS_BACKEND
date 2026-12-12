import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any
from urllib.parse import urlparse
import webbrowser

from app.domain.ports.skills import BaseSkillPort, SkillContext
from app.infrastructure.config.settings import settings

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
_VISUAL_CONSOLE_CANONICAL_APPS: frozenset[str] = frozenset({"cmd", "powershell", "terminal"})

_SENSITIVE_DIR_NAMES: frozenset[str] = frozenset({".ssh", ".aws", ".gnupg"})
_SENSITIVE_SUFFIXES: frozenset[str] = frozenset(
    {".pem", ".key", ".p12", ".pfx", ".jks", ".kdbx"}
)
_SENSITIVE_EXACT_NAMES: frozenset[str] = frozenset(
    {
        ".env",
        "id_rsa",
        "id_ed25519",
        "id_dsa",
        "id_ecdsa",
        "credentials.json",
        "token.json",
        ".netrc",
        ".pypirc",
        ".npmrc",
    }
)
_SENSITIVE_PREFIXES: tuple[str, ...] = (
    "client_secret",
    "service_account",
    "secrets.",
    "id_rsa.",
    "id_ed25519.",
)
_SENSITIVE_SUFFIX_NAMES: tuple[str, ...] = (
    ".keys.json",
    "_token.json",
    "-credentials.json",
)

_DESTRUCTIVE_INITIAL_COMMAND_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\brm\s+-[a-z]*r[a-z]*f\b|\brm\s+-[a-z]*f[a-z]*r\b", re.IGNORECASE),
    re.compile(r"\bdel\s+/[a-z]*s\b", re.IGNORECASE),
    re.compile(r"\brmdir\s+/[a-z]*s\b|\brd\s+/[a-z]*s\b", re.IGNORECASE),
    re.compile(r"(?:^|[;&|]\s*)format\s+", re.IGNORECASE),
    re.compile(r"\bdiskpart\b", re.IGNORECASE),
    re.compile(r"\bshutdown\b", re.IGNORECASE),
    re.compile(r"\breg\s+delete\b", re.IGNORECASE),
    re.compile(r"\bcipher\s+/w\b", re.IGNORECASE),
    re.compile(r"\bpowershell(?:\.exe)?\b[^\n]*(?:-enc\b|-encodedcommand\b)", re.IGNORECASE),
    re.compile(r"\bencodedcommand\b", re.IGNORECASE),
    re.compile(r"(?:^|[;&|]\s*)iex\s+", re.IGNORECASE),
    re.compile(r"\binvoke-expression\b", re.IGNORECASE),
)


def _is_sensitive_file(path: Path) -> bool:
    """Bloqueo incondicional de secretos, llaves privadas y credenciales."""
    lower_parts = {part.lower() for part in path.parts}
    if lower_parts & _SENSITIVE_DIR_NAMES:
        return True

    name = path.name.lower()
    if name == ".env.example":
        return False
    if name in _SENSITIVE_EXACT_NAMES or name.startswith(".env."):
        return True
    if path.suffix.lower() in _SENSITIVE_SUFFIXES:
        return True
    if name.startswith(_SENSITIVE_PREFIXES) or name.endswith(_SENSITIVE_SUFFIX_NAMES):
        return True
    return False


def _validate_initial_command(raw_command: str) -> str | None:
    """Valida initial_command contra caracteres de control y patrones destructivos/ofuscados."""
    if any(ch in raw_command for ch in ("\x00", "\r", "\n")):
        return "El comando inicial no puede contener saltos de línea ni caracteres de control."
    for pattern in _DESTRUCTIVE_INITIAL_COMMAND_PATTERNS:
        if pattern.search(raw_command):
            return (
                "El comando inicial fue bloqueado por política de seguridad "
                "(patrón destructivo u ofuscado no permitido)."
            )
    return None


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
        "Opcionalmente acepta working_directory e initial_command (solo para cmd, powershell y terminal, "
        "ejecutando el comando visible y dejando la ventana abierta e interactiva)."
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
            "initial_command": {
                "type": "string",
                "description": (
                    "Comando inicial opcional para ejecutar en la consola visual manteniendo la ventana "
                    "abierta e interactiva (solo permitido para cmd, powershell y terminal; ej. 'dir' o 'ls')."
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

        raw_initial_cmd = kwargs.get("initial_command")
        initial_command = (
            str(raw_initial_cmd).strip()
            if raw_initial_cmd is not None and str(raw_initial_cmd).strip()
            else None
        )
        if initial_command is not None:
            if not settings.GENESIS_ALLOW_VISUAL_TERMINAL_COMMANDS:
                return {
                    "opened": False,
                    "app": canonical,
                    "error": (
                        "La ejecución de comandos iniciales en terminales visuales está deshabilitada "
                        "(GENESIS_ALLOW_VISUAL_TERMINAL_COMMANDS=false)."
                    ),
                }
            if canonical not in _VISUAL_CONSOLE_CANONICAL_APPS:
                return {
                    "opened": False,
                    "app": canonical,
                    "error": (
                        f"El parámetro initial_command solo está permitido para consolas "
                        f"(cmd, powershell, terminal), no para '{canonical}'."
                    ),
                }
            cmd_error = _validate_initial_command(initial_command)
            if cmd_error is not None:
                return {
                    "opened": False,
                    "app": canonical,
                    "error": cmd_error,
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
            if initial_command is not None:
                shell_bin = _resolve_powershell() or "powershell.exe"
                popen_args.extend([shell_bin, "-NoExit", "-Command", initial_command])
        elif exe_basename in _CUI_CONSOLE_NAMES:
            if initial_command is not None:
                if exe_basename in {"cmd.exe", "cmd"}:
                    popen_args.extend(["/k", initial_command])
                else:
                    popen_args.extend(["-NoExit", "-Command", initial_command])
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
                "Aplicación local lanzada: %s (%s)%s%s",
                canonical,
                executable,
                f" en {resolved_dir}" if resolved_dir is not None else "",
                f" con comando inicial='{initial_command}'" if initial_command else "",
            )
            msg_parts = [f"Listo, abriendo {display_name}"]
            if resolved_dir is not None:
                msg_parts.append(f"en {resolved_dir}")
            if initial_command is not None:
                msg_parts.append(f"ejecutando '{initial_command}'")
            response: dict[str, Any] = {
                "opened": True,
                "app": canonical,
                "message": " ".join(msg_parts) + ".",
            }
            if resolved_dir is not None:
                response["working_directory"] = str(resolved_dir)
            if initial_command is not None:
                response["initial_command"] = initial_command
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


class ReadLocalFileSkill(BaseSkillPort):
    name = "read_local_file"
    description = (
        "Lee de forma segura un archivo de texto local (.md, .txt, .py, .json, .yaml, .ts, etc.) "
        "bloqueando archivos de secretos/credenciales y aplicando un límite adaptativo según el proveedor LLM activo."
    )
    parameters_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "file_path": {
                "type": "string",
                "description": (
                    "Ruta absoluta, con '~' o relativa al directorio de trabajo del archivo de texto a leer "
                    "(ej. 'HAZLO_TUYO.md' o 'C:\\proyectos\\README.md')."
                ),
            },
        },
        "required": ["file_path"],
    }

    async def execute(
        self,
        context: SkillContext,
        **kwargs: Any,
    ) -> dict[str, Any]:
        raw_path = str(kwargs.get("file_path") or "").strip()
        if not raw_path:
            return {"read": False, "error": "Debes especificar la ruta del archivo en file_path."}
        if "\x00" in raw_path:
            return {"read": False, "error": "La ruta contiene caracteres de control inválidos."}

        try:
            resolved = Path(raw_path).expanduser().resolve()
        except OSError as exc:
            return {"read": False, "error": f"No se pudo resolver la ruta '{raw_path}': {exc}"}

        if not resolved.exists():
            return {"read": False, "error": f"El archivo no existe: {resolved}"}
        if not resolved.is_file():
            return {"read": False, "error": f"La ruta especificada no es un archivo válido: {resolved}"}
        if _is_sensitive_file(resolved):
            return {
                "read": False,
                "error": (
                    f"Lectura bloqueada por política de privacidad: '{resolved.name}' "
                    "corresponde a un archivo de secretos o credenciales."
                ),
            }

        limit = settings.effective_file_read_max_chars
        provider = (settings.LLM_PROVIDER or "groq").strip().lower()
        max_bytes_to_read = (limit + 1) * 4

        try:
            with resolved.open("rb") as fh:
                raw_bytes = fh.read(max_bytes_to_read)
        except OSError as exc:
            return {"read": False, "error": f"No se pudo leer el archivo '{resolved.name}': {exc}"}

        if b"\x00" in raw_bytes[:8192]:
            return {
                "read": False,
                "error": f"El archivo '{resolved.name}' parece ser binario y no puede leerse como texto.",
            }

        try:
            decoded = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            try:
                decoded = raw_bytes.decode("latin-1")
            except UnicodeDecodeError:
                return {
                    "read": False,
                    "error": f"No se pudo decodificar '{resolved.name}' como archivo de texto.",
                }

        truncated = len(decoded) > limit
        shown = decoded[:limit] if truncated else decoded
        footer = (
            f"\n\n[... Truncado a {limit} caracteres por límite adaptativo del proveedor activo ({provider}). "
            "Puedes ajustar GENESIS_FILE_READ_MAX_CHARS en .env o cambiar de proveedor para leer archivos más extensos. ...]"
            if truncated
            else ""
        )
        header = f"Archivo: {resolved.name} ({len(shown)} caracteres)\n\n"
        return {
            "read": True,
            "file_name": resolved.name,
            "file_path": str(resolved),
            "chars_read": len(shown),
            "truncated": truncated,
            "provider": provider,
            "limit": limit,
            "content": f"{header}{shown}{footer}",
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
