from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
import re
import subprocess
from typing import Any

from app.domain.ports.skills import BaseSkillPort, SkillContext
from app.infrastructure.config.settings import settings
from app.infrastructure.tools.dev_console_tools import (
    _find_project_in_memory,
    compact_output,
)

logger = logging.getLogger("GENESIS.dev.git_local")

GIT_COMMAND_TIMEOUT_SECONDS = 30

_ALLOWED_INSPECT_ACTIONS: frozenset[str] = frozenset(
    {"status", "branches", "diff", "log"}
)
_ALLOWED_EXECUTE_ACTIONS: frozenset[str] = frozenset(
    {"checkout", "create_branch", "commit", "push", "pull"}
)
_UNSAFE_BRANCH_RE = re.compile(r"[\s~^:?*\[\]\\]|^\-|\.\.|@\{|//|/$|\.$|\.lock$")


def _validate_branch_name(branch: str) -> str | None:
    """Valida que un nombre de rama sea seguro y no pueda interpretarse como flag."""
    cleaned = (branch or "").strip()
    if not cleaned:
        return "Debes indicar el nombre de la rama."
    if len(cleaned) > 120:
        return "El nombre de la rama es demasiado largo."
    if _UNSAFE_BRANCH_RE.search(cleaned):
        return (
            f"El nombre de rama '{cleaned}' no es válido o contiene caracteres no permitidos "
            "(sin espacios, sin guion inicial ni secuencias especiales)."
        )
    return None


def _is_main_branch(branch_name: str) -> bool:
    norm = (branch_name or "").strip().lower()
    if not norm:
        return False
    configured_main = (settings.GITHUB_MAIN_BRANCH or "master").strip().lower()
    return norm in {"master", "main", configured_main}


def _format_folder_tail(project_path: Path) -> str:
    """Devuelve los últimos 2 segmentos de la ruta física (ej. GENESIS/GENESIS_BACKEND)."""
    parts = [p for p in project_path.parts if p not in ("", "/", "\\")]
    if len(parts) >= 2:
        return f"{parts[-2]}/{parts[-1]}"
    return project_path.name or str(project_path)


def _run_git_sync(project_path: Path, git_args: list[str]) -> tuple[int, str, str]:
    """Ejecuta un comando git sin shell=True y sin prompts interactivos."""
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    completed = subprocess.run(
        ["git", *git_args],
        cwd=str(project_path),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=GIT_COMMAND_TIMEOUT_SECONDS,
        env=env,
    )
    return (
        int(completed.returncode),
        (completed.stdout or "").strip(),
        (completed.stderr or "").strip(),
    )


async def _run_git(project_path: Path, git_args: list[str]) -> tuple[int, str, str]:
    return await asyncio.to_thread(_run_git_sync, project_path, git_args)


async def _resolve_git_project(
    context: SkillContext,
    project: str,
) -> tuple[Path | None, str, str]:
    """Resuelve proyecto por ruta directa o memoria de dev_console y valida que exista .git."""
    raw = (project or "").strip()
    if not raw:
        return None, "", "Debes indicar el nombre del proyecto o una ruta local válida."

    direct = Path(raw).expanduser()
    label = raw
    if direct.is_absolute() and direct.is_dir():
        project_dir = direct.resolve()
    else:
        proj = await _find_project_in_memory(context, raw)
        if proj and proj.get("path"):
            project_dir = Path(proj["path"]).expanduser().resolve()
            label = proj["name"]
        else:
            return (
                None,
                raw,
                f"No encontré el proyecto '{raw}' en memoria ni como ruta local válida.",
            )

    if not project_dir.exists() or not project_dir.is_dir():
        return None, label, f"La carpeta del proyecto no existe: {project_dir}"

    git_marker = project_dir / ".git"
    if not git_marker.exists():
        return (
            None,
            label,
            f"La carpeta '{project_dir}' no es un repositorio Git (no contiene .git).",
        )

    return project_dir, label, ""


async def _get_current_branch(project_dir: Path) -> str:
    rc, out, _ = await _run_git(project_dir, ["rev-parse", "--abbrev-ref", "HEAD"])
    if rc == 0 and out:
        return out.splitlines()[0].strip()
    return ""


class DevGitInspectSkill(BaseSkillPort):
    name = "dev_git_inspect"
    description = (
        "Inspecciona en solo lectura un repositorio Git local (status, branches, diff o log) "
        "sin modificar archivos ni pedir confirmación."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "project": {
                "type": "string",
                "description": "Nombre/alias del proyecto registrado en memoria o ruta local absoluta.",
            },
            "action": {
                "type": "string",
                "enum": ["status", "branches", "diff", "log"],
                "description": "Tipo de inspección: status (por defecto), branches, diff o log.",
            },
        },
        "required": ["project"],
    }

    async def execute(self, context: SkillContext, **kwargs: Any) -> dict[str, Any]:
        project = str(kwargs.get("project", "") or "").strip()
        action = str(kwargs.get("action", "status") or "status").strip().lower()

        if action not in _ALLOWED_INSPECT_ACTIONS:
            return {
                "error": (
                    f"Acción de inspección no válida: '{action}'. "
                    "Usa status, branches, diff o log."
                )
            }

        project_dir, label, err = await _resolve_git_project(context, project)
        if err or project_dir is None:
            return {"error": err}

        try:
            current_branch = await _get_current_branch(project_dir)

            if action == "status":
                rc, out, stderr = await _run_git(project_dir, ["status", "-sb"])
                combined = out or stderr or "(árbol limpio)"
            elif action == "branches":
                rc, out, stderr = await _run_git(project_dir, ["branch", "-a"])
                combined = out or stderr or "(sin ramas)"
            elif action == "diff":
                rc1, out1, err1 = await _run_git(project_dir, ["diff", "--stat"])
                rc2, out2, err2 = await _run_git(project_dir, ["diff", "--cached", "--stat"])
                rc = rc1 if rc1 != 0 else rc2
                parts: list[str] = []
                if out1:
                    parts.append(f"Sin stage:\n{out1}")
                if out2:
                    parts.append(f"En stage:\n{out2}")
                if not parts:
                    parts.append(err1 or err2 or "Sin cambios pendientes en el diff.")
                combined = "\n\n".join(parts)
            else:  # log
                rc, out, stderr = await _run_git(project_dir, ["log", "-n", "5", "--oneline"])
                combined = out or stderr or "(sin commits)"
        except subprocess.TimeoutExpired:
            return {
                "error": f"El comando git superó el límite de {GIT_COMMAND_TIMEOUT_SECONDS} segundos."
            }
        except FileNotFoundError:
            return {"error": "No se encontró el ejecutable 'git' en el PATH del sistema."}
        except Exception as exc:
            logger.exception("Error ejecutando dev_git_inspect (%s) en %s", action, project_dir)
            return {"error": f"No se pudo inspeccionar Git en {label}: {exc}"}

        return {
            "status": "ok" if rc == 0 else "error",
            "project": label,
            "project_path": str(project_dir),
            "action": action,
            "branch": current_branch,
            "output": compact_output(combined, max_chars=2200),
        }


class DevGitExecuteSkill(BaseSkillPort):
    name = "dev_git_execute"
    description = (
        "Ejecuta operaciones controladas de Git local (checkout, create_branch, commit, push, pull) "
        "con confirmación obligatoria previa (confirmed=false) y bloqueo de comandos destructivos."
    )
    parameters_schema = {
        "type": "object",
        "properties": {
            "project": {
                "type": "string",
                "description": "Nombre/alias del proyecto registrado en memoria o ruta local absoluta.",
            },
            "action": {
                "type": "string",
                "enum": ["checkout", "create_branch", "commit", "push", "pull"],
                "description": "Operación Git controlada a ejecutar.",
            },
            "branch": {
                "type": "string",
                "description": "Nombre de rama (obligatorio para checkout y create_branch).",
            },
            "message": {
                "type": "string",
                "description": "Mensaje de commit (obligatorio para commit).",
            },
            "confirmed": {
                "type": "boolean",
                "description": (
                    "Debe ser false la primera vez para inspeccionar y pedir confirmación al usuario. "
                    "Solo pasar true cuando el usuario confirme explícitamente."
                ),
            },
        },
        "required": ["project", "action"],
    }

    async def execute(self, context: SkillContext, **kwargs: Any) -> dict[str, Any]:
        project = str(kwargs.get("project", "") or "").strip()
        action = str(kwargs.get("action", "") or "").strip().lower()
        branch = str(kwargs.get("branch", "") or "").strip()
        message = str(kwargs.get("message", "") or "").strip()
        confirmed = bool(kwargs.get("confirmed", False))

        if action not in _ALLOWED_EXECUTE_ACTIONS:
            return {
                "error": (
                    f"Acción Git no permitida: '{action}'. "
                    "Solo se permiten checkout, create_branch, commit, push y pull "
                    "(comandos destructivos como force, reset --hard, clean o borrado de ramas están prohibidos)."
                )
            }

        project_dir, label, err = await _resolve_git_project(context, project)
        if err or project_dir is None:
            return {"error": err}

        try:
            current_branch = await _get_current_branch(project_dir)
            _, porcelain_out, _ = await _run_git(project_dir, ["status", "--porcelain"])
        except subprocess.TimeoutExpired:
            return {
                "error": f"Git superó el límite de {GIT_COMMAND_TIMEOUT_SECONDS} segundos al leer el estado."
            }
        except FileNotFoundError:
            return {"error": "No se encontró el ejecutable 'git' en el PATH del sistema."}
        except Exception as exc:
            logger.exception("Error leyendo estado Git en %s", project_dir)
            return {"error": f"No se pudo leer el estado Git de {label}: {exc}"}

        changed_lines = [ln for ln in porcelain_out.splitlines() if ln.strip()]

        # Validaciones específicas por acción
        if action in {"checkout", "create_branch"}:
            branch_err = _validate_branch_name(branch)
            if branch_err:
                return {"error": branch_err}

        if action == "commit":
            if not message:
                return {"error": "Debes proporcionar un mensaje de commit no vacío."}
            if not changed_lines:
                return {
                    "status": "noop",
                    "project": label,
                    "branch": current_branch,
                    "message": f"No hay cambios pendientes para hacer commit en {label} (rama {current_branch}).",
                }

        if action in {"push", "pull"}:
            if not current_branch or current_branch == "HEAD":
                return {
                    "error": (
                        f"El repositorio {label} está en HEAD desacoplado; "
                        "cambia a una rama antes de hacer push o pull."
                    )
                }

        # Política de rama principal (master/main) para commit y push
        main_branch_warning = False
        if action in {"commit", "push"} and _is_main_branch(current_branch):
            if settings.GIT_STRICT_MAIN_LOCK:
                return {
                    "error": (
                        f"ACCION FALLIDA (executed=False): Operación '{action}' bloqueada por política estricta "
                        f"(GIT_STRICT_MAIN_LOCK=true): no se permite hacer {action} directamente "
                        f"sobre la rama principal '{current_branch}'."
                    ),
                    "executed": False,
                    "repo_path": str(project_dir),
                    "project": label,
                    "branch": current_branch,
                    "blocked_by_strict_lock": True,
                }
            main_branch_warning = True

        # Descripción exacta del comando previsto
        if action == "checkout":
            command_preview = f"git checkout {branch}"
        elif action == "create_branch":
            command_preview = f"git checkout -b {branch} (desde {current_branch})"
        elif action == "commit":
            command_preview = f'git add -A && git commit -m "{message}"'
        elif action == "push":
            command_preview = f"git push -u origin {current_branch}"
        else:  # pull
            command_preview = f"git pull --ff-only origin {current_branch}"

        # Candado de confirmación obligatoria
        if not confirmed:
            folder_tail = _format_folder_tail(project_dir)
            warning_text = (
                f" Atención: estás trabajando directamente sobre la rama principal '{current_branch}'."
                if main_branch_warning
                else ""
            )
            payload: dict[str, Any] = {
                "status": "confirmation_required",
                "confirmed": False,
                "executed": False,
                "project": label,
                "project_path": str(project_dir),
                "repo_path": str(project_dir),
                "folder_tail": folder_tail,
                "current_branch": current_branch,
                "action": action,
                "command_preview": command_preview,
                "modified_files_count": len(changed_lines),
                "main_branch_warning": main_branch_warning,
                "message": (
                    "ACCION NO EJECUTADA (executed=False). Pendiente de confirmacion del usuario. "
                    f"Listo para ejecutar en {label} (carpeta '{folder_tail}', rama '{current_branch}'): "
                    f"{command_preview}.{warning_text} Confirma si quieres que proceda."
                ),
            }
            if changed_lines:
                payload["modified_preview"] = changed_lines[:8]
            return payload

        # Ejecución real (confirmed=True)
        try:
            if action == "checkout":
                cmd = ["checkout", branch]
                rc, out, stderr = await _run_git(project_dir, cmd)
                logger.info("git_local exec | cmd=git %s | cwd=%s | rc=%s", " ".join(cmd), project_dir, rc)
                if rc != 0:
                    err_text = stderr or out or "Error al cambiar de rama."
                    if (
                        "local changes" in err_text.lower()
                        or "would be overwritten" in err_text.lower()
                    ):
                        return {
                            "error": (
                                f"ACCION FALLIDA (executed=False): No pude cambiar a la rama '{branch}' en {label} "
                                "porque hay cambios locales sin guardar que se sobrescribirían. Haz commit primero "
                                "(no aplico reset ni stash automático)."
                            ),
                            "executed": False,
                            "repo_path": str(project_dir),
                            "project": label,
                            "branch": current_branch,
                        }
                    return {
                        "error": f"ACCION FALLIDA (executed=False): No pude cambiar a la rama '{branch}': {err_text}",
                        "executed": False,
                        "repo_path": str(project_dir),
                    }
                verified_branch = await _get_current_branch(project_dir)
                if verified_branch != branch:
                    return {
                        "error": (
                            f"ACCION FALLIDA (executed=False): git checkout retornó 0 pero la rama activa "
                            f"verificada es '{verified_branch}' en lugar de '{branch}'."
                        ),
                        "executed": False,
                        "repo_path": str(project_dir),
                        "verified_branch": verified_branch,
                    }
                return {
                    "status": "ok",
                    "executed": True,
                    "repo_path": str(project_dir),
                    "project": label,
                    "action": action,
                    "branch": verified_branch,
                    "verified_branch": verified_branch,
                    "output": compact_output(out or stderr or f"Cambiado a la rama {verified_branch}.", max_chars=1500),
                }

            if action == "create_branch":
                cmd = ["checkout", "-b", branch]
                rc, out, stderr = await _run_git(project_dir, cmd)
                logger.info("git_local exec | cmd=git %s | cwd=%s | rc=%s", " ".join(cmd), project_dir, rc)
                if rc != 0:
                    return {
                        "error": f"ACCION FALLIDA (executed=False): No pude crear la rama '{branch}': {stderr or out}",
                        "executed": False,
                        "repo_path": str(project_dir),
                    }
                verified_branch = await _get_current_branch(project_dir)
                if verified_branch != branch:
                    return {
                        "error": (
                            f"ACCION FALLIDA (executed=False): git checkout -b retornó 0 pero la rama activa "
                            f"verificada es '{verified_branch}' en lugar de '{branch}'."
                        ),
                        "executed": False,
                        "repo_path": str(project_dir),
                        "verified_branch": verified_branch,
                    }
                return {
                    "status": "ok",
                    "executed": True,
                    "repo_path": str(project_dir),
                    "project": label,
                    "action": action,
                    "branch": verified_branch,
                    "verified_branch": verified_branch,
                    "base_branch": current_branch,
                    "output": compact_output(
                        out or stderr or f"Rama '{verified_branch}' creada desde '{current_branch}'.",
                        max_chars=1500,
                    ),
                }

            if action == "commit":
                rc_add, out_add, err_add = await _run_git(project_dir, ["add", "-A"])
                logger.info("git_local exec | cmd=git add -A | cwd=%s | rc=%s", project_dir, rc_add)
                if rc_add != 0:
                    return {
                        "error": f"ACCION FALLIDA (executed=False): Error en git add -A: {err_add or out_add}",
                        "executed": False,
                        "repo_path": str(project_dir),
                    }
                rc_c, out_c, err_c = await _run_git(project_dir, ["commit", "-m", message])
                logger.info("git_local exec | cmd=git commit -m <msg> | cwd=%s | rc=%s", project_dir, rc_c)
                if rc_c != 0:
                    combined_c = err_c or out_c
                    if "nothing to commit" in combined_c.lower():
                        return {
                            "status": "noop",
                            "executed": False,
                            "repo_path": str(project_dir),
                            "project": label,
                            "branch": current_branch,
                            "message": f"No había cambios para confirmar en {label}.",
                        }
                    return {
                        "error": f"ACCION FALLIDA (executed=False): Error al hacer commit: {combined_c}",
                        "executed": False,
                        "repo_path": str(project_dir),
                    }
                return {
                    "status": "ok",
                    "executed": True,
                    "repo_path": str(project_dir),
                    "project": label,
                    "action": action,
                    "branch": current_branch,
                    "main_branch_warning": main_branch_warning,
                    "output": compact_output(out_c or err_c, max_chars=1500),
                }

            if action == "push":
                cmd = ["push", "-u", "origin", current_branch]
                rc, out, stderr = await _run_git(project_dir, cmd)
                logger.info("git_local exec | cmd=git %s | cwd=%s | rc=%s", " ".join(cmd), project_dir, rc)
                if rc != 0:
                    return {
                        "error": f"ACCION FALLIDA (executed=False): Error al hacer push de '{current_branch}': {stderr or out}",
                        "executed": False,
                        "repo_path": str(project_dir),
                    }
                return {
                    "status": "ok",
                    "executed": True,
                    "repo_path": str(project_dir),
                    "project": label,
                    "action": action,
                    "branch": current_branch,
                    "main_branch_warning": main_branch_warning,
                    "output": compact_output(
                        out or stderr or f"Push completado a origin/{current_branch}.",
                        max_chars=1500,
                    ),
                }

            # pull --ff-only
            cmd = ["pull", "--ff-only", "origin", current_branch]
            rc, out, stderr = await _run_git(project_dir, cmd)
            logger.info("git_local exec | cmd=git %s | cwd=%s | rc=%s", " ".join(cmd), project_dir, rc)
            if rc != 0:
                return {
                    "error": (
                        f"ACCION FALLIDA (executed=False): No se pudo actualizar '{current_branch}' "
                        f"con pull --ff-only: {stderr or out}"
                    ),
                    "executed": False,
                    "repo_path": str(project_dir),
                }
            return {
                "status": "ok",
                "executed": True,
                "repo_path": str(project_dir),
                "project": label,
                "action": action,
                "branch": current_branch,
                "output": compact_output(
                    out or stderr or f"Rama '{current_branch}' actualizada con pull --ff-only.",
                    max_chars=1500,
                ),
            }
        except subprocess.TimeoutExpired:
            return {
                "error": (
                    f"ACCION FALLIDA (executed=False): La operación '{action}' superó el límite "
                    f"de {GIT_COMMAND_TIMEOUT_SECONDS} segundos."
                ),
                "executed": False,
                "repo_path": str(project_dir),
            }
        except Exception as exc:
            logger.exception("Error ejecutando dev_git_execute (%s) en %s", action, project_dir)
            return {
                "error": f"ACCION FALLIDA (executed=False): Error ejecutando '{action}' en {label}: {exc}",
                "executed": False,
                "repo_path": str(project_dir),
            }
