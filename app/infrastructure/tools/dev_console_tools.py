from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import difflib
import logging
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time
from typing import Any
import unicodedata

from app.domain.ports.skills import BaseSkillPort, SkillContext
from app.infrastructure.config.settings import settings
from app.infrastructure.tools.cli_job_manager import (
    REPORT_FILENAME,
    default_cli_job_manager,
    get_report_mtime,
)

logger = logging.getLogger(__name__)

PROJECT_MEMORY_CATEGORY = "proyecto"

MANDATORY_REPORT_INSTRUCTION = (
    "[INSTRUCCIÓN DE SALIDA OBLIGATORIA]\n"
    "1. Ejecuta primero todas las creaciones, ediciones o tareas solicitadas en el prompt del usuario "
    "dentro del directorio actual (a menos que el prompt del usuario pida explícitamente modo solo lectura).\n"
    "2. Al finalizar, guarda o sobrescribe tu bitácora/informe en `GENESIS_ULTIMO_INFORME.md` "
    "en la raíz del directorio actual (sin sustituir los archivos pedidos en el prompt), "
    "incluyendo al inicio la fecha y hora actual (YYYY-MM-DD HH:MM). "
    "Si el prompt del usuario pidió explícitamente modo solo lectura, tienes autorización únicamente "
    "para escribir `GENESIS_ULTIMO_INFORME.md`.\n"
    "3. Responde brevemente en consola confirmando los archivos creados/modificados y que el informe quedó guardado."
)


_PROMPT_VOICE_ALIASES: frozenset[str] = frozenset(
    {"prom", "promt", "prompt", "pront", "pronts", "prompts", "pronto"}
)

_IGNORED_SEARCH_DIRS: frozenset[str] = frozenset(
    {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next", ".idea", ".vscode"}
)


def _collect_prompt_candidates(base_dir: Path, *, include_subdirs: bool) -> list[Path]:
    candidates: list[Path] = []
    try:
        entries = list(base_dir.iterdir())
    except OSError:
        return candidates

    for entry in entries:
        if entry.is_file():
            if (
                entry.suffix.lower() in {".md", ".txt"}
                and entry.name.lower() != REPORT_FILENAME.lower()
            ):
                candidates.append(entry.resolve())
        elif include_subdirs and entry.is_dir():
            if entry.name.lower() in _IGNORED_SEARCH_DIRS or entry.name.startswith("."):
                continue
            try:
                for sub_entry in entry.iterdir():
                    if (
                        sub_entry.is_file()
                        and sub_entry.suffix.lower() in {".md", ".txt"}
                        and sub_entry.name.lower() != REPORT_FILENAME.lower()
                    ):
                        candidates.append(sub_entry.resolve())
            except OSError:
                continue
    return candidates


def _format_candidate_rel(project_path: Path, candidate: Path) -> str:
    try:
        return str(candidate.relative_to(project_path)).replace("\\", "/")
    except ValueError:
        return str(candidate)


def _match_prompt_in_candidates(
    project_path: Path,
    target_name: str,
    candidates: list[Path],
) -> tuple[Path | None, list[str]]:
    if not candidates:
        return None, []

    norm_name = target_name.strip().lower()
    norm_stem = Path(norm_name).stem.lower() if norm_name else ""

    # 1. Coincidencia exacta por nombre o stem (ignorando mayúsculas y extensión)
    exact_matches = [
        c
        for c in candidates
        if c.name.lower() == norm_name or c.stem.lower() == norm_stem
    ]
    if len(exact_matches) == 1:
        return exact_matches[0], []
    if len(exact_matches) > 1:
        root_exact = [c for c in exact_matches if c.parent == project_path]
        if len(root_exact) == 1:
            return root_exact[0], []
        return None, [_format_candidate_rel(project_path, c) for c in exact_matches[:5]]

    # 2. Alias comunes de transcripción por voz ("prom", "promt", "prompt", "pront")
    if norm_stem in _PROMPT_VOICE_ALIASES:
        alias_matches = [
            c for c in candidates if c.stem.lower() in _PROMPT_VOICE_ALIASES
        ]
        if len(alias_matches) == 1:
            return alias_matches[0], []
        if len(alias_matches) > 1:
            root_alias = [c for c in alias_matches if c.parent == project_path]
            if len(root_alias) == 1:
                return root_alias[0], []
            return None, [_format_candidate_rel(project_path, c) for c in alias_matches[:5]]

    # 3. Similitud difflib por stem y nombre completo
    stem_to_paths: dict[str, list[Path]] = {}
    name_to_paths: dict[str, list[Path]] = {}
    for c in candidates:
        stem_to_paths.setdefault(c.stem.lower(), []).append(c)
        name_to_paths.setdefault(c.name.lower(), []).append(c)

    close_stems = difflib.get_close_matches(
        norm_stem, list(stem_to_paths.keys()), n=5, cutoff=0.6
    )
    close_names = difflib.get_close_matches(
        norm_name, list(name_to_paths.keys()), n=5, cutoff=0.6
    )

    matched: list[Path] = []
    seen: set[Path] = set()
    for st in close_stems:
        for p in stem_to_paths[st]:
            if p not in seen:
                seen.add(p)
                matched.append(p)
    for nm in close_names:
        for p in name_to_paths[nm]:
            if p not in seen:
                seen.add(p)
                matched.append(p)

    if len(matched) == 1:
        return matched[0], []
    if len(matched) > 1:
        return None, [_format_candidate_rel(project_path, c) for c in matched[:5]]
    return None, []


def _resolve_prompt_file(
    project_path: Path,
    prompt_file: str,
) -> tuple[Path | None, list[str]]:
    """Resuelve prompt_file por ruta exacta o coincidencia aproximada (.md/.txt) en raíz y 1 nivel."""
    raw = (prompt_file or "").strip()
    if not raw:
        return None, []

    pf = Path(raw).expanduser()
    if pf.is_absolute():
        if pf.is_file():
            return pf.resolve(), []
        if pf.parent.is_dir():
            candidates = _collect_prompt_candidates(pf.parent, include_subdirs=False)
            return _match_prompt_in_candidates(project_path, pf.name, candidates)
        return None, []

    exact_candidate = (project_path / pf).resolve()
    if exact_candidate.is_file():
        return exact_candidate, []

    # Si especificó una subcarpeta relativa existente, priorizar búsqueda en esa subcarpeta
    if pf.parent != Path("."):
        sub_dir = (project_path / pf.parent).resolve()
        if sub_dir.is_dir():
            sub_candidates = _collect_prompt_candidates(sub_dir, include_subdirs=False)
            resolved, suggestions = _match_prompt_in_candidates(
                project_path, pf.name, sub_candidates
            )
            if resolved is not None or suggestions:
                return resolved, suggestions

    candidates = _collect_prompt_candidates(project_path, include_subdirs=True)
    return _match_prompt_in_candidates(project_path, pf.name, candidates)


def build_agent_prompt(effective_prompt: str) -> str:
    """Agrega la instrucción obligatoria de salida a GENESIS_ULTIMO_INFORME.md."""
    base = (effective_prompt or "").strip()
    if not base:
        return MANDATORY_REPORT_INSTRUCTION
    if "[INSTRUCCIÓN DE SALIDA OBLIGATORIA]" in base:
        return base
    return f"{base}\n\n{MANDATORY_REPORT_INSTRUCTION}"


def build_cli_agent_command(
    *,
    agent_exe: str,
    extra_args: list[str],
    continue_session: bool,
    continue_flag: str,
    timeout_s: int,
    agent_prompt: str,
) -> tuple[list[str], str]:
    """Arma el comando CLI asegurando el flag oficial de auto-aprobación en modo headless."""
    stem = Path(agent_exe).stem.lower()
    cleaned_extra = list(extra_args)

    if stem == "gemini":
        # Gemini CLI usa -y / --yolo (o --approval-mode=yolo) en modo headless;
        # limpiar flags exclusivos de agy/claude si vienen heredados del .env
        filtered: list[str] = []
        skip_next = False
        for arg in cleaned_extra:
            if skip_next:
                skip_next = False
                continue
            if arg == "--dangerously-skip-permissions":
                continue
            if arg == "--print-timeout":
                skip_next = True
                continue
            if arg.startswith("--print-timeout="):
                continue
            filtered.append(arg)
        cleaned_extra = filtered

        has_yolo = any(
            a in {"-y", "--yolo"} or a.startswith("--approval-mode")
            for a in cleaned_extra
        )
        if not has_yolo:
            cleaned_extra.append("-y")
    else:
        # agy / ag / claude: auto-aprobación de herramientas en modo print
        if "--dangerously-skip-permissions" not in cleaned_extra:
            cleaned_extra.append("--dangerously-skip-permissions")
        if stem == "agy" and not any(
            a == "--print-timeout" or a.startswith("--print-timeout=")
            for a in cleaned_extra
        ):
            cleaned_extra.extend(["--print-timeout", f"{timeout_s}s"])

    cmd_args: list[str] = [agent_exe]
    if continue_session and continue_flag:
        cmd_args.append(continue_flag)
    cmd_args.extend(cleaned_extra)

    flags_preview = " ".join([Path(agent_exe).name, *cmd_args[1:], "-p <prompt>"])
    cmd_args.extend(["-p", agent_prompt])
    return cmd_args, flags_preview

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
        target_norm = (
            str(project_path).lower() if sys.platform == "win32" else str(project_path)
        )
        existing_facts = await context.memory_repo.list_facts(
            category=PROJECT_MEMORY_CATEGORY,
            limit=100,
        )
        for existing in existing_facts:
            if existing.key == key:
                continue
            parsed = _parse_project_memory_content(existing.key, existing.content)
            existing_raw_path = parsed.get("path", "").strip()
            if not existing_raw_path:
                continue
            try:
                existing_resolved = str(Path(existing_raw_path).expanduser().resolve())
            except OSError:
                existing_resolved = existing_raw_path
            existing_norm = (
                existing_resolved.lower()
                if sys.platform == "win32"
                else existing_resolved
            )
            if existing_norm == target_norm:
                existing_alias = parsed.get("name") or existing.key
                return {
                    "error": (
                        f"La ruta '{project_path}' ya pertenece al proyecto '{existing_alias}'. "
                        f"No se puede registrar la misma carpeta bajo otro alias ('{name}'). "
                        "Pídele al usuario la ruta exacta del proyecto."
                    ),
                    "conflicting_alias": existing_alias,
                    "path": str(project_path),
                }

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
        "dentro de la carpeta de un proyecto, por defecto en segundo plano (background=true) para no bloquear el chat."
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
            "background": {
                "type": "boolean",
                "description": "Si es true (por defecto), ejecuta en segundo plano y avisa al terminar guardando GENESIS_ULTIMO_INFORME.md.",
            },
            "confirmed": {
                "type": "boolean",
                "description": (
                    "Si es false (por defecto), solo valida proyecto y archivo y pide confirmación al usuario sin lanzar el agente. "
                    "Pasa true únicamente después de que el usuario confirme."
                ),
            },
        },
        "required": ["project_name"],
    }

    async def execute(self, context: SkillContext, **kwargs: Any) -> dict[str, Any]:
        project_name = str(kwargs.get("project_name", "")).strip()
        prompt_text = str(kwargs.get("prompt_text", "") or "").strip()
        prompt_file = str(kwargs.get("prompt_file", "") or "").strip()
        continue_session = bool(kwargs.get("continue_session", False))
        background = bool(kwargs.get("background", True))
        confirmed = bool(kwargs.get("confirmed", False))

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

        active_job = default_cli_job_manager.get_running_job_for_path(str(project_dir))
        if active_job is not None:
            elapsed = round(time.monotonic() - active_job.started_monotonic, 1)
            return {
                "status": "running",
                "already_running": True,
                "background": True,
                "job_id": active_job.job_id,
                "project": active_job.project_name,
                "elapsed_seconds": elapsed,
                "report_path": active_job.report_path,
                "message": (
                    f"Ya hay un análisis en curso ({active_job.job_id}) en {active_job.project_name} "
                    f"desde hace {elapsed} segundos. No lancé un proceso duplicado; "
                    f"te avisaré automáticamente al terminar y dejaré el informe en {REPORT_FILENAME}."
                ),
            }

        effective_prompt = prompt_text
        resolved_pf: Path | None = None
        resolved_rel_path = ""
        prompt_file_corrected = False

        if prompt_file:
            resolved_pf, suggestions = _resolve_prompt_file(project_dir, prompt_file)
            if resolved_pf is None:
                if suggestions:
                    sug_list = ", ".join(suggestions)
                    return {
                        "error": (
                            f"Encontré varios archivos parecidos a '{prompt_file}' en {label_project}: {sug_list}. "
                            "Indícame cuál de ellos quieres usar."
                        ),
                        "project": label_project,
                        "suggestions": suggestions,
                    }
                return {
                    "error": f"El archivo de prompt no existe en la ruta buscada: {prompt_file}"
                }
            file_prompt = resolved_pf.read_text(encoding="utf-8", errors="replace").strip()
            if not file_prompt:
                return {"error": f"El archivo de prompt está vacío: {resolved_pf}"}
            resolved_rel_path = _format_candidate_rel(project_dir, resolved_pf)
            requested_norm = prompt_file.replace("\\", "/").strip().lower()
            prompt_file_corrected = requested_norm != resolved_rel_path.lower() and (
                Path(prompt_file).name.lower() != resolved_pf.name.lower()
            )
            effective_prompt = (
                f"{effective_prompt}\n\n{file_prompt}".strip()
                if effective_prompt
                else file_prompt
            )

        if not effective_prompt:
            return {
                "error": "Debes proporcionar prompt_text o un prompt_file válido con contenido."
            }

        if not confirmed:
            if resolved_pf is not None:
                correction_note = (
                    f" (corregido desde '{prompt_file}')" if prompt_file_corrected else ""
                )
                action_summary = (
                    f"Ejecutar el agente CLI en {label_project} usando el archivo "
                    f"{resolved_rel_path}{correction_note}."
                )
            else:
                preview = effective_prompt[:120].replace("\n", " ").strip()
                action_summary = (
                    f"Ejecutar el agente CLI en {label_project} con el prompt: \"{preview}\"."
                )

            payload: dict[str, Any] = {
                "status": "confirmation_required",
                "confirmed": False,
                "project": label_project,
                "project_path": str(project_dir),
                "background": background,
                "continue_session": continue_session,
                "summary": action_summary,
                "message": (
                    f"{action_summary} Confirma si está todo claro o si quieres corregir algo antes de lanzarlo."
                ),
            }
            if resolved_pf is not None:
                payload["prompt_file_requested"] = prompt_file
                payload["prompt_file_resolved"] = resolved_rel_path
                payload["prompt_file_path"] = str(resolved_pf)
                payload["prompt_file_corrected"] = prompt_file_corrected
            return payload

        agent_exe = resolve_cli_agent_executable()
        continue_flag = (settings.CLI_AGENT_CONTINUE_FLAG or "-c").strip()
        timeout_s = int(settings.CLI_AGENT_TIMEOUT_SECONDS or 780)
        raw_extra = (settings.CLI_AGENT_EXTRA_ARGS or "").strip()
        extra_args = shlex.split(raw_extra) if raw_extra else []

        agent_prompt = build_agent_prompt(effective_prompt)
        cmd_args, cmd_summary = build_cli_agent_command(
            agent_exe=agent_exe,
            extra_args=extra_args,
            continue_session=continue_session,
            continue_flag=continue_flag,
            timeout_s=timeout_s,
            agent_prompt=agent_prompt,
        )
        prompt_excerpt = re.sub(r"\s+", " ", effective_prompt).strip()[:140]

        async def _execute_agent_process() -> tuple[str, int | None, str]:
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
                return (
                    "failed",
                    -1,
                    f"No se encontró el agente CLI '{agent_exe}' en el PATH del sistema.",
                )
            except (subprocess.TimeoutExpired, TimeoutError, asyncio.TimeoutError):
                return (
                    "timeout",
                    -1,
                    f"El agente CLI superó el límite de {timeout_s} segundos y fue detenido.",
                )
            except Exception as exc:
                logger.exception("Error ejecutando agente CLI '%s'", agent_exe)
                return ("failed", -1, f"Error al ejecutar el agente CLI: {exc}")

            _store_last_output(
                project=label_project,
                command=cmd_summary,
                exit_code=exit_code,
                full_output=full_output,
            )
            return ("completed" if exit_code == 0 else "failed", exit_code, full_output)

        if background:
            job = default_cli_job_manager.start_background_job(
                project_name=label_project,
                project_path=str(project_dir),
                prompt=effective_prompt,
                runner=_execute_agent_process,
            )
            logger.info(
                "CLI job iniciado | job_id=%s | mode=background | cwd=%s | cmd=%s | prompt='%s'",
                job.job_id,
                str(project_dir),
                cmd_summary,
                prompt_excerpt,
            )
            return {
                "status": "running",
                "background": True,
                "job_id": job.job_id,
                "project": label_project,
                "agent": Path(agent_exe).name,
                "report_path": job.report_path,
                "message": (
                    f"Agente lanzado en segundo plano ({job.job_id}) en {label_project}. "
                    f"Te avisaré cuando termine y guardaré el informe en {REPORT_FILENAME}."
                ),
            }

        logger.info(
            "CLI job iniciado | mode=sync | cwd=%s | cmd=%s | prompt='%s'",
            str(project_dir),
            cmd_summary,
            prompt_excerpt,
        )

        initial_report_mtime = get_report_mtime(str(project_dir))
        started = time.monotonic()
        status, exit_code, full_output = await _execute_agent_process()
        duration = time.monotonic() - started

        job = await default_cli_job_manager.record_sync_completion(
            project_name=label_project,
            project_path=str(project_dir),
            prompt=effective_prompt,
            status=status,
            exit_code=exit_code,
            duration_seconds=duration,
            raw_output=full_output,
            initial_report_mtime=initial_report_mtime,
        )

        if status == "timeout":
            return {
                "error": full_output,
                "project": label_project,
                "job_id": job.job_id,
                "report_path": job.report_path,
            }
        if status == "failed" and exit_code == -1:
            return {
                "error": full_output,
                "project": label_project,
                "job_id": job.job_id,
                "report_path": job.report_path,
            }

        return {
            "status": "ok" if exit_code == 0 else "error",
            "background": False,
            "job_id": job.job_id,
            "project": label_project,
            "cwd": str(project_dir),
            "agent": Path(agent_exe).name,
            "continue_session": continue_session,
            "exit_code": exit_code,
            "report_path": job.report_path,
            "mini_summary": job.mini_summary,
            "output": compact_output(full_output),
        }


class DevCliJobStatusSkill(BaseSkillPort):
    name = "dev_cli_job_status"
    description = (
        "Consulta el estado de un trabajo del agente CLI en segundo plano (por job_id, proyecto o el más reciente), "
        "devolviendo tiempo transcurrido o el resumen y ruta de GENESIS_ULTIMO_INFORME.md si ya terminó."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "project_name": {
                "type": "string",
                "description": "Nombre del proyecto (opcional).",
            },
            "job_id": {
                "type": "string",
                "description": "ID del job (ej. 'job-01', opcional).",
            },
        },
        "required": [],
    }

    async def execute(self, context: SkillContext, **kwargs: Any) -> dict[str, Any]:
        project_name = str(kwargs.get("project_name", "") or "").strip()
        job_id = str(kwargs.get("job_id", "") or "").strip()

        job = default_cli_job_manager.get_job(
            job_id=job_id,
            project_name=project_name,
        )
        if job is None:
            return {
                "error": "No encontré ningún trabajo del agente CLI registrado todavía."
            }

        if job.status == "running":
            elapsed = round(time.monotonic() - job.started_monotonic, 1)
            return {
                "status": "running",
                "job_id": job.job_id,
                "project": job.project_name,
                "elapsed_seconds": elapsed,
                "report_path": job.report_path,
            }

        return {
            "status": job.status,
            "job_id": job.job_id,
            "project": job.project_name,
            "duration_seconds": job.duration_seconds,
            "exit_code": job.exit_code,
            "mini_summary": job.mini_summary,
            "report_path": job.report_path,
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
