from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
from typing import Any
import unicodedata

from app.domain.ports.skills import BaseSkillPort, SkillContext
from app.infrastructure.config.settings import settings

logger = logging.getLogger(__name__)

PROJECT_MEMORY_CATEGORY = "proyecto"

_ANSI_ESCAPE_RE = re.compile(
    r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1B\\))"
)

_DESTRUCTIVE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\brm\s+-[a-z]*r[a-z]*f\b|\brm\s+-[a-z]*f[a-z]*r\b", re.IGNORECASE),
    re.compile(r"\bremove-item\b[^\n]*-recurse\b", re.IGNORECASE),
    re.compile(r"\bdel\s+/[a-z]*s\b", re.IGNORECASE),
    re.compile(r"\brmdir\s+/[a-z]*s\b|\brd\s+/[a-z]*s\b", re.IGNORECASE),
    re.compile(r"(?:^|[;&|]\s*)format\s+", re.IGNORECASE),
    re.compile(r"\bshutdown\b", re.IGNORECASE),
    re.compile(r"\bgit\s+reset\s+--hard\b", re.IGNORECASE),
    re.compile(r"\bgit\s+push\b[^\n]*(?:--force\b|-f\b)", re.IGNORECASE),
    re.compile(r"\bdrop\s+database\b", re.IGNORECASE),
)

_LAST_OUTPUTS: dict[str, dict[str, Any]] = {}


def clear_last_outputs() -> None:
    _LAST_OUTPUTS.clear()


def strip_ansi(text: str) -> str:
    """Elimina secuencias ANSI de color y control de cursor."""
    if not text:
        return ""
    cleaned = _ANSI_ESCAPE_RE.sub("", text)
    return cleaned.replace("\r\n", "\n").replace("\r", "\n")


def compact_output(text: str, max_chars: int = 2800) -> str:
    """Compacta salidas largas conservando encabezado y tramo final."""
    cleaned = strip_ansi(text).strip()
    if len(cleaned) <= max_chars:
        return cleaned

    head_len = max(200, int(max_chars * 0.30))
    tail_len = max(300, max_chars - head_len - 80)
    omitted = max(0, len(cleaned) - head_len - tail_len)
    return (
        f"{cleaned[:head_len].rstrip()}\n"
        f"...[{omitted} caracteres omitidos]...\n"
        f"{cleaned[-tail_len:].lstrip()}"
    )


def is_destructive_command(command: str) -> bool:
    """Detecta comandos peligrosos o irreversibles que requieren confirmación."""
    raw = (command or "").strip()
    if not raw:
        return False
    return any(pattern.search(raw) for pattern in _DESTRUCTIVE_PATTERNS)


def _slugify(name: str) -> str:
    decomposed = unicodedata.normalize("NFD", name.lower())
    without_accents = "".join(
        ch for ch in decomposed if unicodedata.category(ch) != "Mn"
    )
    slug = re.sub(r"[^a-z0-9]+", "_", without_accents).strip("_")
    return slug or "proyecto"


def _format_project_memory_content(
    name: str,
    path: str,
    commands: str = "",
    notes: str = "",
) -> str:
    lines = [f"Proyecto: {name}", f"Ruta: {path}"]
    if commands.strip():
        lines.append(f"Comandos: {commands.strip()}")
    if notes.strip():
        lines.append(f"Notas: {notes.strip()}")
    return "\n".join(lines)


def _parse_project_memory_content(key: str, content: str) -> dict[str, str]:
    info = {
        "key": key,
        "name": key.removeprefix("proyecto_").replace("_", " ").strip() or key,
        "path": "",
        "commands": "",
        "notes": "",
    }
    for line in (content or "").splitlines():
        stripped = line.strip()
        lower = stripped.lower()
        if lower.startswith("proyecto:"):
            info["name"] = stripped.split(":", 1)[1].strip()
        elif lower.startswith("ruta:"):
            info["path"] = stripped.split(":", 1)[1].strip()
        elif lower.startswith("comandos:"):
            info["commands"] = stripped.split(":", 1)[1].strip()
        elif lower.startswith("notas:"):
            info["notes"] = stripped.split(":", 1)[1].strip()
    return info


async def _find_project_in_memory(
    context: SkillContext,
    project_name: str,
) -> dict[str, str] | None:
    if context.memory_repo is None or not project_name.strip():
        return None
    facts = await context.memory_repo.list_facts(
        category=PROJECT_MEMORY_CATEGORY,
        limit=100,
    )
    target_slug = _slugify(project_name)
    target_lower = project_name.strip().lower()

    for fact in facts:
        parsed = _parse_project_memory_content(fact.key, fact.content)
        if (
            fact.key == f"proyecto_{target_slug}"
            or _slugify(parsed["name"]) == target_slug
            or parsed["name"].lower() == target_lower
        ):
            return parsed

    for fact in facts:
        parsed = _parse_project_memory_content(fact.key, fact.content)
        if target_lower in parsed["name"].lower() or target_slug in fact.key:
            return parsed
    return None


def _store_last_output(
    *,
    project: str,
    command: str,
    exit_code: int,
    full_output: str,
) -> None:
    record = {
        "project": project or "general",
        "command": command,
        "exit_code": exit_code,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "output": full_output,
    }
    _LAST_OUTPUTS["__latest__"] = record
    if project.strip():
        _LAST_OUTPUTS[_slugify(project)] = record


def resolve_cli_agent_executable(configured_command: str | None = None) -> str:
    cmd = (configured_command or settings.CLI_AGENT_COMMAND or "ag").strip()
    found = shutil.which(cmd)
    if found:
        return found
    # En este equipo Antigravity CLI puede estar instalado como 'agy' aunque CLI_AGENT_COMMAND sea 'ag'
    if cmd.lower() == "ag":
        agy_found = shutil.which("agy")
        if agy_found:
            return agy_found
    return cmd


def _kill_process_tree(proc: subprocess.Popen[str]) -> None:
    """Termina el proceso y todo su árbol de hijos en Windows y cierra los pipes."""
    try:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        else:
            proc.kill()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    finally:
        for pipe in (proc.stdout, proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except Exception:
                    pass


def _run_subprocess_sync(
    args: list[str] | str,
    *,
    cwd: str,
    timeout: int,
    shell: bool = False,
) -> tuple[int, str]:
    proc = subprocess.Popen(
        args,
        cwd=cwd,
        shell=shell,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_process_tree(proc)
        try:
            proc.wait(timeout=3)
        except Exception:
            pass
        raise

    combined = "\n".join(
        part for part in (stdout, stderr) if part and part.strip()
    )
    return int(proc.returncode or 0), strip_ansi(combined)


class DevRegisterProjectSkill(BaseSkillPort):
    name = "dev_register_project"
    description = (
        "Registra o actualiza un proyecto de desarrollo en la memoria de GÉNESIS (categoría 'proyecto') "
        "con su ruta raíz, comandos frecuentes y notas."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Nombre corto del proyecto."},
            "path": {"type": "string", "description": "Ruta absoluta del directorio raíz del proyecto."},
            "commands": {"type": "string", "description": "Comandos frecuentes (ej. 'npm run dev, pytest')."},
            "notes": {"type": "string", "description": "Notas breves opcionales sobre el proyecto."},
        },
        "required": ["name", "path"],
    }

    async def execute(self, context: SkillContext, **kwargs: Any) -> dict[str, Any]:
        if context.memory_repo is None:
            return {"error": "MemoryRepositoryPort no disponible en el contexto."}

        name = str(kwargs.get("name", "")).strip()
        raw_path = str(kwargs.get("path", "")).strip()
        commands = str(kwargs.get("commands", "") or "").strip()
        notes = str(kwargs.get("notes", "") or "").strip()

        if not name or not raw_path:
            return {"error": "Debes indicar el nombre y la ruta del proyecto."}

        project_path = Path(raw_path).expanduser().resolve()
        if not project_path.exists() or not project_path.is_dir():
            return {"error": f"La ruta del proyecto no existe o no es una carpeta: {project_path}"}

        key = f"proyecto_{_slugify(name)}"
        content = _format_project_memory_content(
            name=name,
            path=str(project_path),
            commands=commands,
            notes=notes,
        )
        fact = await context.memory_repo.upsert_fact(
            category=PROJECT_MEMORY_CATEGORY,
            key=key,
            content=content,
            importance=4,
        )
        return {
            "status": "ok",
            "id": fact.id,
            "key": fact.key,
            "name": name,
            "path": str(project_path),
            "commands": commands,
        }


class DevListProjectsSkill(BaseSkillPort):
    name = "dev_list_projects"
    description = (
        "Lista los proyectos de desarrollo registrados en memoria (categoría 'proyecto') con su ruta y comandos."
    )
    parameters_schema = {"type": "object", "properties": {}, "required": []}

    async def execute(self, context: SkillContext, **kwargs: Any) -> dict[str, Any]:
        if context.memory_repo is None:
            return {"error": "MemoryRepositoryPort no disponible en el contexto."}

        facts = await context.memory_repo.list_facts(
            category=PROJECT_MEMORY_CATEGORY,
            limit=100,
        )
        projects = [
            _parse_project_memory_content(fact.key, fact.content)
            for fact in facts
        ]
        return {
            "status": "ok",
            "total": len(projects),
            "projects": projects,
        }


class DevRunCommandSkill(BaseSkillPort):
    name = "dev_run_command"
    description = (
        "Ejecuta un comando de consola (tests, git status, builds, etc.) en el directorio de un proyecto o ruta dada."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "command": {"type": "string", "description": "Comando de consola a ejecutar."},
            "project_name": {"type": "string", "description": "Nombre del proyecto registrado en memoria (opcional)."},
            "cwd": {"type": "string", "description": "Ruta absoluta de trabajo si no se usa project_name."},
        },
        "required": ["command"],
    }

    async def execute(self, context: SkillContext, **kwargs: Any) -> dict[str, Any]:
        command = str(kwargs.get("command", "")).strip()
        project_name = str(kwargs.get("project_name", "") or "").strip()
        cwd_raw = str(kwargs.get("cwd", "") or "").strip()

        if not command:
            return {"error": "Debes indicar el comando a ejecutar."}

        resolved_cwd: Path | None = None
        label_project = project_name

        if cwd_raw:
            resolved_cwd = Path(cwd_raw).expanduser().resolve()
        elif project_name:
            direct = Path(project_name).expanduser()
            if direct.is_absolute() and direct.is_dir():
                resolved_cwd = direct.resolve()
            else:
                proj = await _find_project_in_memory(context, project_name)
                if proj and proj.get("path"):
                    resolved_cwd = Path(proj["path"]).expanduser().resolve()
                    label_project = proj["name"]
                else:
                    return {
                        "error": f"No encontré el proyecto '{project_name}' en memoria. Regístralo primero o pasa la ruta en cwd."
                    }
        else:
            resolved_cwd = Path.cwd().resolve()

        if not resolved_cwd.exists() or not resolved_cwd.is_dir():
            return {"error": f"El directorio de trabajo no existe: {resolved_cwd}"}

        timeout_s = int(settings.CONSOLE_COMMAND_TIMEOUT_SECONDS or 60)
        shell_cmd: list[str] | str
        if sys.platform == "win32":
            shell_cmd = ["powershell", "-NoProfile", "-Command", command]
            use_shell = False
        else:
            shell_cmd = command
            use_shell = True

        try:
            exit_code, full_output = await asyncio.wait_for(
                asyncio.to_thread(
                    _run_subprocess_sync,
                    shell_cmd,
                    cwd=str(resolved_cwd),
                    timeout=timeout_s,
                    shell=use_shell,
                ),
                timeout=timeout_s + 10,
            )
        except (subprocess.TimeoutExpired, TimeoutError, asyncio.TimeoutError):
            return {
                "error": f"El comando superó el tiempo límite de {timeout_s} segundos.",
                "command": command,
                "cwd": str(resolved_cwd),
            }
        except Exception as exc:
            logger.exception("Error ejecutando comando '%s'", command)
            return {"error": f"No se pudo ejecutar el comando: {exc}"}

        _store_last_output(
            project=label_project or resolved_cwd.name,
            command=command,
            exit_code=exit_code,
            full_output=full_output,
        )
        return {
            "status": "ok" if exit_code == 0 else "error",
            "project": label_project or resolved_cwd.name,
            "cwd": str(resolved_cwd),
            "command": command,
            "exit_code": exit_code,
            "output": compact_output(full_output),
        }


class DevRunCliAgentSkill(BaseSkillPort):
    name = "dev_run_cli_agent"
    description = (
        "Envía un prompt de texto o archivo al agente CLI configurado (ej. ag / agy / claude / gemini) "
        "dentro de la carpeta de un proyecto, con opción de continuar la sesión previa (-c)."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "project_name": {
                "type": "string",
                "description": "Nombre del proyecto en memoria o ruta directa existente.",
            },
            "prompt_text": {
                "type": "string",
                "description": "Prompt directo a enviar al agente CLI.",
            },
            "prompt_file": {
                "type": "string",
                "description": "Ruta a un archivo de prompt (relativa al proyecto o absoluta).",
            },
            "continue_session": {
                "type": "boolean",
                "description": "Si es true, agrega el flag de continuación (-c) para seguir la sesión previa.",
            },
        },
        "required": ["project_name"],
    }

    async def execute(self, context: SkillContext, **kwargs: Any) -> dict[str, Any]:
        project_name = str(kwargs.get("project_name", "")).strip()
        prompt_text = str(kwargs.get("prompt_text", "") or "").strip()
        prompt_file = str(kwargs.get("prompt_file", "") or "").strip()
        continue_session = bool(kwargs.get("continue_session", False))

        if not project_name:
            return {"error": "Debes indicar el nombre o ruta del proyecto."}

        direct = Path(project_name).expanduser()
        label_project = project_name
        if direct.is_absolute() and direct.is_dir():
            project_dir = direct.resolve()
        else:
            proj = await _find_project_in_memory(context, project_name)
            if proj and proj.get("path"):
                project_dir = Path(proj["path"]).expanduser().resolve()
                label_project = proj["name"]
            else:
                return {
                    "error": f"No encontré el proyecto '{project_name}' en memoria ni como ruta válida."
                }

        if not project_dir.exists() or not project_dir.is_dir():
            return {"error": f"La carpeta del proyecto no existe: {project_dir}"}

        effective_prompt = prompt_text
        if not effective_prompt and prompt_file:
            pf = Path(prompt_file).expanduser()
            if not pf.is_absolute():
                pf = (project_dir / pf).resolve()
            if not pf.exists() or not pf.is_file():
                return {"error": f"El archivo de prompt no existe: {pf}"}
            effective_prompt = pf.read_text(encoding="utf-8", errors="replace").strip()

        if not effective_prompt:
            return {
                "error": "Debes proporcionar prompt_text o un prompt_file válido con contenido."
            }

        agent_exe = resolve_cli_agent_executable()
        continue_flag = (settings.CLI_AGENT_CONTINUE_FLAG or "-c").strip()
        timeout_s = int(settings.CLI_AGENT_TIMEOUT_SECONDS or 120)
        raw_extra = (settings.CLI_AGENT_EXTRA_ARGS or "").strip()
        extra_args = shlex.split(raw_extra) if raw_extra else []

        cmd_args: list[str] = [agent_exe]
        if continue_session and continue_flag:
            cmd_args.append(continue_flag)
        cmd_args.extend(extra_args)

        if (
            Path(agent_exe).stem.lower() == "agy"
            and "--print-timeout" not in extra_args
        ):
            cmd_args.extend(["--print-timeout", f"{timeout_s}s"])

        cmd_args.extend(["-p", effective_prompt])

        try:
            exit_code, full_output = await asyncio.wait_for(
                asyncio.to_thread(
                    _run_subprocess_sync,
                    cmd_args,
                    cwd=str(project_dir),
                    timeout=timeout_s,
                    shell=False,
                ),
                timeout=timeout_s + 10,
            )
        except FileNotFoundError:
            return {
                "error": f"No se encontró el agente CLI '{agent_exe}' en el PATH del sistema."
            }
        except (subprocess.TimeoutExpired, TimeoutError, asyncio.TimeoutError):
            return {
                "error": f"El agente CLI superó el límite de {timeout_s} segundos y fue detenido.",
                "project": label_project,
            }
        except Exception as exc:
            logger.exception("Error ejecutando agente CLI '%s'", agent_exe)
            return {"error": f"Error al ejecutar el agente CLI: {exc}"}

        cmd_summary = f"{Path(agent_exe).name} {'-c ' if continue_session else ''}-p <prompt>"
        _store_last_output(
            project=label_project,
            command=cmd_summary,
            exit_code=exit_code,
            full_output=full_output,
        )
        return {
            "status": "ok" if exit_code == 0 else "error",
            "project": label_project,
            "cwd": str(project_dir),
            "agent": Path(agent_exe).name,
            "continue_session": continue_session,
            "exit_code": exit_code,
            "output": compact_output(full_output),
        }


class DevGetLastOutputSkill(BaseSkillPort):
    name = "dev_get_last_output"
    description = (
        "Recupera la última salida registrada de consola o del agente CLI para resumirla o responder dudas."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "project_name": {
                "type": "string",
                "description": "Nombre del proyecto (vacío para obtener la salida más reciente de cualquier proyecto).",
            },
            "tail_chars": {
                "type": "integer",
                "description": "Cantidad máxima de caracteres finales a devolver (por defecto 3000).",
            },
        },
        "required": [],
    }

    async def execute(self, context: SkillContext, **kwargs: Any) -> dict[str, Any]:
        project_name = str(kwargs.get("project_name", "") or "").strip()
        tail_chars = max(200, min(10000, int(kwargs.get("tail_chars", 3000) or 3000)))

        record = (
            _LAST_OUTPUTS.get(_slugify(project_name))
            if project_name
            else _LAST_OUTPUTS.get("__latest__")
        )
        if record is None:
            return {
                "error": "No hay ninguna salida reciente registrada en consola todavía."
            }

        full_text = str(record.get("output", ""))
        tail = full_text[-tail_chars:] if len(full_text) > tail_chars else full_text
        return {
            "status": "ok",
            "project": record["project"],
            "command": record["command"],
            "exit_code": record["exit_code"],
            "timestamp": record["timestamp"],
            "output": tail,
        }
