from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
import logging
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any

logger = logging.getLogger("GENESIS.dev.cli_jobs")


def get_git_status_short(project_path: str) -> str:
    """Devuelve un resumen compacto de `git status --short` en project_path."""
    if not (Path(project_path) / ".git").exists():
        return "no es repo git"
    try:
        completed = subprocess.run(
            ["git", "status", "--short"],
            cwd=project_path,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except Exception:
        return "git no disponible"
    if completed.returncode != 0:
        return "no es repo git"
    lines = [ln.strip() for ln in (completed.stdout or "").splitlines() if ln.strip()]
    if not lines:
        return "sin cambios"
    preview = ", ".join(lines[:10])
    if len(lines) > 10:
        preview += f" (+{len(lines) - 10} más)"
    return preview

REPORT_FILENAME = "GENESIS_ULTIMO_INFORME.md"
SUMMARIZER_MAX_OUTPUT_CHARS = 2500

SummarizerCallback = Callable[[str, str, str, str], Awaitable[str]]
JobCompletionListener = Callable[[dict[str, Any]], Awaitable[None]]
JobRunnerCoroutine = Callable[[], Awaitable[tuple[str, int | None, str]]]

_ANSI_ESCAPE_RE = re.compile(
    r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1B\\))"
)


def _clean_ansi(text: str) -> str:
    if not text:
        return ""
    return _ANSI_ESCAPE_RE.sub("", text).replace("\r\n", "\n").replace("\r", "\n").strip()


def compact_for_summarizer(
    raw_output: str,
    max_chars: int = SUMMARIZER_MAX_OUTPUT_CHARS,
) -> str:
    """Recorta la salida limpia a <= max_chars priorizando inicio y conclusiones finales."""
    clean = _clean_ansi(raw_output)
    if len(clean) <= max_chars:
        return clean
    sep = "\n...[fragmento intermedio omitido]...\n"
    usable = max(200, max_chars - len(sep))
    head_len = int(usable * 0.28)
    tail_len = usable - head_len
    return f"{clean[:head_len].rstrip()}{sep}{clean[-tail_len:].lstrip()}"[:max_chars]


def _build_fallback_summary(
    project_name: str,
    status: str,
    exit_code: int | None,
    raw_output: str,
) -> str:
    lines = [ln.strip() for ln in _clean_ansi(raw_output).splitlines() if ln.strip()]
    if status == "timeout":
        return (
            f"El proceso en {project_name} alcanzó el tiempo límite antes de terminar "
            "y no alcanzó a generar un resultado completo."
        )
    if status == "failed":
        tail = lines[-1][:200] if lines else "sin salida detallada"
        return (
            f"El agente en {project_name} terminó con un error (código {exit_code}). "
            f"Detalle registrado: {tail}."
        )

    if not lines:
        return f"El agente terminó su tarea en {project_name} sin salida de texto."

    key_snippet = lines[-1][:220]
    if len(lines) > 1 and lines[0] != lines[-1]:
        first_line = lines[0][:140]
        return (
            f"El agente completó el análisis en {project_name}. "
            f"Empezó reportando: {first_line}. Y cerró con: {key_snippet}."
        )
    return f"El agente completó el trabajo en {project_name}: {key_snippet}."


def _normalize_project_path(project_path: str) -> str:
    """Normaliza una ruta de proyecto con Path.resolve() (case-insensitive en Windows)."""
    raw = (project_path or "").strip()
    if not raw:
        return ""
    try:
        resolved = str(Path(raw).expanduser().resolve())
    except OSError:
        resolved = raw
    return resolved.lower() if sys.platform == "win32" else resolved


def get_report_mtime(project_path: str) -> float | None:
    """Devuelve el mtime actual de GENESIS_ULTIMO_INFORME.md o None si no existe."""
    report_file = Path(project_path) / REPORT_FILENAME
    try:
        if report_file.is_file():
            return report_file.stat().st_mtime
    except OSError:
        return None
    return None


def read_agent_updated_report(
    project_path: str,
    initial_mtime: float | None,
) -> str | None:
    """Si el agente creó o actualizó GENESIS_ULTIMO_INFORME.md con contenido, lo devuelve."""
    report_file = Path(project_path) / REPORT_FILENAME
    try:
        if not report_file.is_file():
            return None
        current_mtime = report_file.stat().st_mtime
        if initial_mtime is not None and current_mtime <= initial_mtime:
            return None
        content = report_file.read_text(encoding="utf-8", errors="replace").strip()
        return content or None
    except OSError:
        return None


_UNSET_MTIME: Any = object()


@dataclass
class CliJobRecord:
    job_id: str
    project_name: str
    project_path: str
    prompt: str
    status: str = "running"
    started_at: datetime = field(default_factory=datetime.now)
    started_monotonic: float = field(default_factory=time.monotonic)
    finished_at: datetime | None = None
    duration_seconds: float | None = None
    exit_code: int | None = None
    raw_output: str = ""
    mini_summary: str = ""
    report_path: str = ""
    task: asyncio.Task[None] | None = field(default=None, repr=False)

    def to_completed_event(self) -> dict[str, Any]:
        return {
            "type": "cli_job_completed",
            "job_id": self.job_id,
            "project_name": self.project_name,
            "status": self.status,
            "duration_seconds": self.duration_seconds,
            "report_path": self.report_path,
            "mini_summary": self.mini_summary,
        }


def write_genesis_report(job: CliJobRecord) -> str:
    target_path = Path(job.project_path) / REPORT_FILENAME
    timestamp_dt = job.finished_at or datetime.now()
    timestamp_str = timestamp_dt.strftime("%Y-%m-%d %H:%M:%S")
    duration_str = (
        f"{job.duration_seconds:.1f}" if job.duration_seconds is not None else "0.0"
    )
    clean_output = _clean_ansi(job.raw_output) or "(Sin salida registrada)"
    summary_text = job.mini_summary.strip() or _build_fallback_summary(
        job.project_name, job.status, job.exit_code, clean_output
    )

    markdown = (
        f"# Informe de GÉNESIS — {job.project_name}\n\n"
        f"- **Fecha y hora:** {timestamp_str}\n"
        f"- **Job ID:** {job.job_id}\n"
        f"- **Estado:** {job.status} (exit_code: {job.exit_code})\n"
        f"- **Duración:** {duration_str}s\n"
        f"- **Prompt enviado:** {job.prompt}\n\n"
        f"## Resumen de GÉNESIS\n"
        f"{summary_text}\n\n"
        f"## Salida completa del agente\n"
        f"{clean_output}\n"
    )

    target_path.write_text(markdown, encoding="utf-8")
    job.report_path = str(target_path)
    return job.report_path


class CliJobManager:
    """Gestor ligero de jobs asíncronos para el agente CLI con informe y notificaciones push."""

    def __init__(self) -> None:
        self._jobs: dict[str, CliJobRecord] = {}
        self._job_order: list[str] = []
        self._counter = 0
        self._summarizer: SummarizerCallback | None = None
        self._listeners: list[JobCompletionListener] = []

    def clear(self) -> None:
        for job in self._jobs.values():
            if job.task is not None and not job.task.done():
                job.task.cancel()
        self._jobs.clear()
        self._job_order.clear()
        self._counter = 0

    def set_summarizer(self, callback: SummarizerCallback | None) -> None:
        self._summarizer = callback

    def add_completion_listener(self, listener: JobCompletionListener) -> None:
        if listener not in self._listeners:
            self._listeners.append(listener)

    def remove_completion_listener(self, listener: JobCompletionListener) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

    def _next_job_id(self) -> str:
        self._counter += 1
        return f"job-{self._counter:02d}"

    async def _generate_summary(
        self,
        job: CliJobRecord,
        *,
        source_text: str | None = None,
    ) -> str:
        from_agent_file = source_text is not None
        clean_out = _clean_ansi(source_text if from_agent_file else job.raw_output)

        # Blindaje anti-alucinación y ahorro de tokens:
        # Si no hubo archivo actualizado por el agente y el job no completó con éxito
        # o no dejó salida útil, NO llamar al LLM (0 tokens).
        if not clean_out or (not from_agent_file and job.status != "completed"):
            return _build_fallback_summary(
                job.project_name,
                job.status,
                job.exit_code,
                clean_out,
            )

        if self._summarizer is not None:
            compacted_output = compact_for_summarizer(
                clean_out,
                max_chars=SUMMARIZER_MAX_OUTPUT_CHARS,
            )
            try:
                # Nunca reenviar el prompt original largo al resumidor
                generated = await self._summarizer(
                    job.project_name,
                    "",
                    job.status,
                    compacted_output,
                )
                cleaned = (generated or "").strip()
                if cleaned:
                    return cleaned
            except Exception as exc:
                logger.warning(
                    "Summarizer LLM falló para %s (%s). Usando resumen determinístico.",
                    job.job_id,
                    exc,
                )
        return _build_fallback_summary(
            job.project_name,
            job.status,
            job.exit_code,
            clean_out,
        )

    async def _notify_listeners(self, job: CliJobRecord) -> None:
        payload = job.to_completed_event()
        for listener in list(self._listeners):
            try:
                await listener(payload)
            except Exception as exc:
                logger.warning(
                    "Error notificando listener de %s: %s",
                    job.job_id,
                    exc,
                )

    def start_background_job(
        self,
        *,
        project_name: str,
        project_path: str,
        prompt: str,
        runner: JobRunnerCoroutine,
    ) -> CliJobRecord:
        job_id = self._next_job_id()
        report_path = str(Path(project_path) / REPORT_FILENAME)
        initial_report_mtime = get_report_mtime(project_path)
        job = CliJobRecord(
            job_id=job_id,
            project_name=project_name,
            project_path=project_path,
            prompt=prompt,
            status="running",
            report_path=report_path,
        )
        self._jobs[job_id] = job
        self._job_order.append(job_id)

        async def _run_and_finalize() -> None:
            try:
                status, exit_code, raw_output = await runner()
            except Exception as exc:
                logger.exception("Error inesperado en job %s", job_id)
                status = "failed"
                exit_code = -1
                raw_output = f"Error ejecutando el agente CLI: {exc}"

            job.finished_at = datetime.now()
            job.duration_seconds = round(time.monotonic() - job.started_monotonic, 1)
            job.status = status
            job.exit_code = exit_code
            job.raw_output = _clean_ansi(raw_output)

            agent_report_text = read_agent_updated_report(
                job.project_path,
                initial_report_mtime,
            )
            job.mini_summary = await self._generate_summary(
                job,
                source_text=agent_report_text,
            )

            if agent_report_text is None:
                try:
                    write_genesis_report(job)
                except Exception as exc:
                    logger.warning(
                        "No se pudo escribir %s para %s: %s",
                        REPORT_FILENAME,
                        job.job_id,
                        exc,
                    )
            else:
                job.report_path = str(Path(job.project_path) / REPORT_FILENAME)

            git_changes = await asyncio.to_thread(get_git_status_short, job.project_path)
            logger.info(
                "CLI job finalizado | job_id=%s | status=%s | returncode=%s | duration=%.1fs | cwd=%s | git_changes=%s",
                job.job_id,
                job.status,
                job.exit_code,
                job.duration_seconds or 0.0,
                job.project_path,
                git_changes,
            )

            await self._notify_listeners(job)

        job.task = asyncio.create_task(_run_and_finalize(), name=f"cli-{job_id}")
        return job

    async def record_sync_completion(
        self,
        *,
        project_name: str,
        project_path: str,
        prompt: str,
        status: str,
        exit_code: int | None,
        duration_seconds: float,
        raw_output: str,
        initial_report_mtime: Any = _UNSET_MTIME,
    ) -> CliJobRecord:
        job_id = self._next_job_id()
        now = datetime.now()
        job = CliJobRecord(
            job_id=job_id,
            project_name=project_name,
            project_path=project_path,
            prompt=prompt,
            status=status,
            started_at=now,
            finished_at=now,
            duration_seconds=round(duration_seconds, 1),
            exit_code=exit_code,
            raw_output=_clean_ansi(raw_output),
            report_path=str(Path(project_path) / REPORT_FILENAME),
        )
        agent_report_text = (
            read_agent_updated_report(project_path, initial_report_mtime)
            if initial_report_mtime is not _UNSET_MTIME
            else None
        )
        job.mini_summary = await self._generate_summary(
            job,
            source_text=agent_report_text,
        )
        if agent_report_text is None:
            try:
                write_genesis_report(job)
            except Exception as exc:
                logger.warning(
                    "No se pudo escribir %s para %s: %s",
                    REPORT_FILENAME,
                    job.job_id,
                    exc,
                )
        else:
            job.report_path = str(Path(project_path) / REPORT_FILENAME)
        git_changes = await asyncio.to_thread(get_git_status_short, job.project_path)
        logger.info(
            "CLI job finalizado | job_id=%s | status=%s | returncode=%s | duration=%.1fs | cwd=%s | git_changes=%s",
            job.job_id,
            job.status,
            job.exit_code,
            job.duration_seconds or 0.0,
            job.project_path,
            git_changes,
        )
        self._jobs[job_id] = job
        self._job_order.append(job_id)
        return job

    def get_running_job_for_path(self, project_path: str) -> CliJobRecord | None:
        """Devuelve el job activo (status='running') en la misma ruta normalizada, si existe."""
        target = _normalize_project_path(project_path)
        if not target:
            return None
        for jid in reversed(self._job_order):
            rec = self._jobs[jid]
            if (
                rec.status == "running"
                and _normalize_project_path(rec.project_path) == target
            ):
                return rec
        return None

    def get_job(
        self,
        *,
        job_id: str = "",
        project_name: str = "",
    ) -> CliJobRecord | None:
        clean_id = (job_id or "").strip().lower()
        if clean_id:
            return self._jobs.get(clean_id)

        clean_proj = (project_name or "").strip().lower()
        if clean_proj:
            for jid in reversed(self._job_order):
                rec = self._jobs[jid]
                if (
                    rec.project_name.lower() == clean_proj
                    or clean_proj in rec.project_name.lower()
                ):
                    return rec
            return None

        if self._job_order:
            return self._jobs[self._job_order[-1]]
        return None


default_cli_job_manager = CliJobManager()
