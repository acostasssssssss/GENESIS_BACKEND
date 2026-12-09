import copy
import json
import logging
import re
import time
from typing import Any
import unicodedata

from app.application.dto.chat_dto import ProcessChatInput, ProcessChatOutput
from app.application.services.memory_extractor import extract_explicit_memory
from app.application.services.memory_relevance import MemoryRelevanceSelector
from app.application.services.pending_confirmation import (
    PendingAction,
    PendingConfirmationStore,
    classify_pending_reply,
    default_pending_confirmation_store,
)
from app.application.services.skill_router import select_tools_with_groups
from app.domain.entities.confirmation import PendingConfirmation
from app.domain.entities.events import AgentEvent, AgentStatus, EventCallback
from app.domain.entities.memory import MemoryFactEntity
from app.domain.ports.confirmation import ConfirmationStorePort
from app.domain.ports.llm import LLMProviderPort
from app.domain.ports.repositories import (
    ConversationRepositoryPort,
    MemoryRepositoryPort,
)
from app.domain.ports.skills import SkillContext, SkillRegistryPort

logger = logging.getLogger(__name__)

CONFIRMATION_REQUIRED_TOOLS: frozenset[str] = frozenset(
    {
        "mcp_gmail_delete_email",
        "mcp_gmail_batch_delete_emails",
        "os_delete_path",
    }
)

_DESTRUCTIVE_CONSOLE_PATTERNS: tuple[re.Pattern[str], ...] = (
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


def _is_destructive_console_command(command: str) -> bool:
    raw = (command or "").strip()
    if not raw:
        return False
    return any(p.search(raw) for p in _DESTRUCTIVE_CONSOLE_PATTERNS)

GMAIL_RECIPIENT_GUARD_TOOLS: frozenset[str] = frozenset(
    {
        "mcp_gmail_send_email",
        "mcp_gmail_draft_email",
    }
)

GMAIL_READ_CACHE_TOOLS: frozenset[str] = frozenset(
    {
        "mcp_gmail_search_emails",
        "mcp_gmail_read_email",
        "mcp_gmail_list_email_labels",
    }
)
GMAIL_READ_CACHE_TTL_SECONDS: float = 90.0
MAX_GMAIL_TOOL_OUTPUT_CHARS: int = 2200
GMAIL_MAX_OUTPUT_CHARS: int = MAX_GMAIL_TOOL_OUTPUT_CHARS
GMAIL_TRUNCATION_SUFFIX: str = "...[contenido truncado]"
MAX_HISTORY_MESSAGES_FOR_LLM: int = 6
MAX_HISTORY_MESSAGE_CHARS: int = 600

_GMAIL_CONFIRMATION_SUFFIXES: tuple[str, ...] = (
    "_delete_email",
    "_batch_delete_emails",
)
_GMAIL_RECIPIENT_GUARD_SUFFIXES: tuple[str, ...] = (
    "_send_email",
    "_draft_email",
)
_GMAIL_READ_CACHE_SUFFIXES: tuple[str, ...] = (
    "_search_emails",
    "_read_email",
    "_list_email_labels",
)


def _is_gmail_tool_with_suffix(name: str, suffixes: tuple[str, ...]) -> bool:
    norm = (name or "").strip().lower()
    return norm.startswith("mcp_gmail") and any(norm.endswith(s) for s in suffixes)


def _is_confirmation_required_tool(name: str) -> bool:
    return name in CONFIRMATION_REQUIRED_TOOLS or _is_gmail_tool_with_suffix(
        name, _GMAIL_CONFIRMATION_SUFFIXES
    )


def _is_gmail_recipient_guard_tool(name: str) -> bool:
    return name in GMAIL_RECIPIENT_GUARD_TOOLS or _is_gmail_tool_with_suffix(
        name, _GMAIL_RECIPIENT_GUARD_SUFFIXES
    )


def _is_gmail_read_cache_tool(name: str) -> bool:
    return name in GMAIL_READ_CACHE_TOOLS or _is_gmail_tool_with_suffix(
        name, _GMAIL_READ_CACHE_SUFFIXES
    )

_GMAIL_READ_CACHE: dict[tuple[str, str, str], tuple[float, dict[str, Any]]] = {}


def clear_gmail_read_cache() -> None:
    _GMAIL_READ_CACHE.clear()


def _normalize_tool_args_key(arguments: dict[str, Any] | None) -> str:
    try:
        return json.dumps(
            arguments or {},
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        )
    except TypeError:
        return str(sorted((arguments or {}).items()))


def _compact_whitespace(text: str) -> str:
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _truncate_text(text: str, max_chars: int = MAX_GMAIL_TOOL_OUTPUT_CHARS) -> str:
    compacted = _compact_whitespace(text)
    if len(compacted) <= max_chars:
        return compacted
    cutoff = max(0, max_chars - len(GMAIL_TRUNCATION_SUFFIX))
    return f"{compacted[:cutoff].rstrip()}{GMAIL_TRUNCATION_SUFFIX}"


def _compact_gmail_value(value: Any, max_chars: int) -> Any:
    if isinstance(value, str):
        return _truncate_text(value, max_chars)
    if isinstance(value, list):
        return [_compact_gmail_value(item, max_chars) for item in value]
    if isinstance(value, dict):
        return {
            key: _compact_gmail_value(val, max_chars)
            for key, val in value.items()
        }
    return value


def _compact_gmail_read_result(
    result: dict[str, Any],
    max_chars: int = MAX_GMAIL_TOOL_OUTPUT_CHARS,
) -> dict[str, Any]:
    compacted = _compact_gmail_value(result, max_chars)
    if not isinstance(compacted, dict):
        return {"result": _truncate_text(str(compacted), max_chars)}
    return compacted


def _is_any_gmail_tool(name: str) -> bool:
    return (name or "").strip().lower().startswith("mcp_gmail")


def _get_cached_gmail_read(
    session_id: str,
    tool_name: str,
    arguments: dict[str, Any] | None,
) -> dict[str, Any] | None:
    cache_key = (session_id, tool_name, _normalize_tool_args_key(arguments))
    entry = _GMAIL_READ_CACHE.get(cache_key)
    if entry is None:
        return None
    stored_at, payload = entry
    if (time.monotonic() - stored_at) > GMAIL_READ_CACHE_TTL_SECONDS:
        _GMAIL_READ_CACHE.pop(cache_key, None)
        return None
    return copy.deepcopy(payload)


def _set_cached_gmail_read(
    session_id: str,
    tool_name: str,
    arguments: dict[str, Any] | None,
    payload: dict[str, Any],
) -> None:
    if payload.get("error"):
        return
    cache_key = (session_id, tool_name, _normalize_tool_args_key(arguments))
    _GMAIL_READ_CACHE[cache_key] = (time.monotonic(), copy.deepcopy(payload))

_FORBIDDEN_EMAIL_DOMAINS: frozenset[str] = frozenset(
    {
        "example.com",
        "example.org",
        "example.net",
        "test.com",
        "localhost",
        "invalid",
    }
)

_EMAIL_ADDRESS_RE = re.compile(
    r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$"
)
_ANGLE_BRACKET_EMAIL_RE = re.compile(r"<([^<>]+)>")


def _extract_recipient_list(raw_value: Any) -> list[str]:
    if raw_value is None:
        return []
    if isinstance(raw_value, str):
        parts = re.split(r"[,;]", raw_value)
        return [p.strip() for p in parts if p.strip()]
    if isinstance(raw_value, list):
        items: list[str] = []
        for entry in raw_value:
            if isinstance(entry, str) and entry.strip():
                items.extend(
                    p.strip() for p in re.split(r"[,;]", entry) if p.strip()
                )
        return items
    return [str(raw_value).strip()] if str(raw_value).strip() else []


def _validate_single_email(raw_email: str) -> str | None:
    candidate = raw_email.strip()
    match = _ANGLE_BRACKET_EMAIL_RE.search(candidate)
    if match:
        candidate = match.group(1).strip()

    if not candidate or "@" not in candidate or not _EMAIL_ADDRESS_RE.match(candidate):
        return (
            f"La dirección de correo '{raw_email}' no tiene un formato válido con '@' y dominio real."
        )

    domain = candidate.rsplit("@", 1)[1].lower()
    if domain in _FORBIDDEN_EMAIL_DOMAINS or any(
        domain.endswith(f".{blocked}") for blocked in _FORBIDDEN_EMAIL_DOMAINS
    ):
        return (
            f"La dirección de correo '{raw_email}' usa un dominio ficticio o reservado ({domain})."
        )
    return None


def _validate_gmail_recipients(arguments: dict[str, Any]) -> str | None:
    args = arguments or {}
    to_recipients = _extract_recipient_list(args.get("to"))
    if not to_recipients:
        return (
            "Falta una dirección de destinatario válida en 'to'. "
            "Busca primero la dirección real con mcp_gmail_search_emails o mcp_gmail_read_email, "
            "o pídele la dirección exacta al usuario."
        )

    for field in ("to", "cc", "bcc"):
        for addr in _extract_recipient_list(args.get(field)):
            err = _validate_single_email(addr)
            if err is not None:
                return (
                    f"{err} No inventes ni supongas direcciones: busca el correo real con "
                    "mcp_gmail_search_emails o mcp_gmail_read_email, o pídele la dirección exacta al usuario."
                )
    return None

_AFFIRMATIVE_WORDS: frozenset[str] = frozenset(
    {
        "si",
        "aprobar",
        "apruebo",
        "confirmo",
        "confirmar",
        "dale",
        "hazlo",
        "adelante",
        "enviar",
        "envialo",
        "enviarlo",
        "procede",
        "proceder",
        "borrar",
        "borralo",
        "ok",
        "acepto",
        "claro",
    }
)

_NEGATIVE_WORDS: frozenset[str] = frozenset(
    {
        "no",
        "cancelar",
        "cancela",
        "cancelalo",
        "detener",
        "detente",
        "abortar",
        "aborta",
        "olvidalo",
        "rechazar",
        "rechazo",
        "espera",
        "cambialo",
        "cambia",
    }
)

_NEGATIVE_PHRASES: tuple[str, ...] = (
    "mejor no",
    "dejalo asi",
    "no lo envies",
    "no envies",
    "no borrar",
    "no lo borres",
)


def _normalize_text(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.lower())
    without_accents = "".join(
        ch for ch in decomposed if unicodedata.category(ch) != "Mn"
    )
    cleaned = re.sub(r"[^\w\s]", " ", without_accents)
    return re.sub(r"\s+", " ", cleaned).strip()


def _collapse_whisper_repetitions(message: str) -> str:
    """Colapsa cláusulas o frases repetidas consecutivas típicas de Whisper."""
    raw_clauses = re.split(r"[.!?\n;]+", message)
    unique_clauses: list[str] = []
    for clause in raw_clauses:
        norm = _normalize_text(clause)
        if not norm:
            continue
        if unique_clauses:
            prev = unique_clauses[-1]
            # Si la cláusula actual repite o está contenida en la anterior (o viceversa)
            if norm == prev or norm in prev:
                continue
            if prev in norm:
                unique_clauses[-1] = norm
                continue
        unique_clauses.append(norm)

    if not unique_clauses:
        return ""

    # Colapsar n-gramas repetidos consecutivos dentro de la frase combinada
    tokens = " ".join(unique_clauses).split()
    changed = True
    while changed:
        changed = False
        max_n = min(6, len(tokens) // 2)
        for n in range(max_n, 0, -1):
            i = 0
            collapsed: list[str] = []
            while i < len(tokens):
                if (
                    i + 2 * n <= len(tokens)
                    and tokens[i : i + n] == tokens[i + n : i + 2 * n]
                ):
                    collapsed.extend(tokens[i : i + n])
                    i += 2 * n
                    while (
                        i + n <= len(tokens)
                        and tokens[i : i + n] == collapsed[-n:]
                    ):
                        i += n
                    changed = True
                else:
                    collapsed.append(tokens[i])
                    i += 1
            tokens = collapsed
            if changed:
                break

    return " ".join(tokens)


def _classify_voice_decision(message: str) -> bool | None:
    collapsed = _collapse_whisper_repetitions(message)
    if not collapsed:
        return None
    tokens = collapsed.split()
    if len(tokens) > 10:
        return None
    if any(phrase in collapsed for phrase in _NEGATIVE_PHRASES):
        return False
    if any(tok in _NEGATIVE_WORDS for tok in tokens):
        return False
    if any(tok in _AFFIRMATIVE_WORDS for tok in tokens):
        return True
    return None


def _build_confirmation_metadata(
    tool_name: str,
    arguments: dict[str, Any],
) -> tuple[str, str]:
    args = arguments or {}
    norm_tool = (tool_name or "").strip().lower()
    if norm_tool.startswith("mcp_gmail") and norm_tool.endswith("_send_email"):
        to_val = args.get("to") or args.get("recipient") or "destinatario"
        if isinstance(to_val, list):
            to_val = ", ".join(str(x) for x in to_val)
        subject = args.get("subject") or "sin asunto"
        return "Enviar correo", f"Enviar correo a {to_val} con asunto '{subject}'."
    if norm_tool.startswith("mcp_gmail") and norm_tool.endswith("_delete_email"):
        msg_id = args.get("messageId") or args.get("id") or "seleccionado"
        return "Eliminar correo", f"Eliminar el correo {msg_id}."
    if norm_tool.startswith("mcp_gmail") and norm_tool.endswith("_batch_delete_emails"):
        ids = args.get("messageIds") or args.get("ids") or []
        count = len(ids) if isinstance(ids, list) else 0
        return "Eliminar correos", f"Eliminar {count} correos seleccionados."
    if norm_tool.startswith("mcp_gmail") and norm_tool.endswith("_modify_email"):
        msg_id = args.get("messageId") or args.get("id") or "seleccionado"
        return "Modificar correo", f"Modificar etiquetas del correo {msg_id}."
    if norm_tool.startswith("mcp_gmail") and norm_tool.endswith("_batch_modify_emails"):
        ids = args.get("messageIds") or args.get("ids") or []
        count = len(ids) if isinstance(ids, list) else 0
        return "Modificar correos", f"Modificar etiquetas de {count} correos."
    if tool_name == "os_delete_path":
        target = args.get("path") or "elemento seleccionado"
        base = args.get("base_location") or "desktop"
        return "Eliminar archivo o carpeta", f"Eliminar '{target}' en {base}."
    if tool_name == "dev_run_command":
        cmd = str(args.get("command") or "comando")
        return "Ejecutar comando destructivo", f"Ejecutar comando peligroso: '{cmd}'."
    return "Confirmar acción", f"Ejecutar {tool_name}."


def _format_deterministic_tool_reply(
    action: PendingAction,
    result: Any,
) -> str:
    """Construye una respuesta hablada, veraz y directa basada en el resultado real de la tool."""
    if not isinstance(result, dict):
        return f"Ejecuté la acción solicitada y el resultado fue: {result}"

    if result.get("error") or result.get("executed") is False:
        err_msg = str(result.get("error") or result.get("message") or "error desconocido").strip()
        return f"No se pudo completar la acción: {err_msg}"

    if result.get("status") == "noop":
        return str(result.get("message") or "No había cambios pendientes para aplicar.")

    if action.tool_name == "dev_git_execute":
        git_action = str(result.get("action") or action.arguments.get("action") or "").strip()
        project = str(result.get("project") or action.arguments.get("project") or "el proyecto").strip()
        verified_branch = str(result.get("verified_branch") or result.get("branch") or "").strip()
        if git_action == "create_branch" and verified_branch:
            base_br = str(result.get("base_branch") or "").strip()
            base_note = f" desde {base_br}" if base_br else ""
            return f"Listo, creé y verifiqué la rama local {verified_branch}{base_note} en {project}."
        if git_action == "checkout" and verified_branch:
            return f"Listo, cambié a la rama local {verified_branch} en {project} y quedó verificada."
        if git_action == "commit":
            return f"Listo, guardé el commit en la rama {verified_branch or 'actual'} de {project}."
        if git_action == "push":
            return f"Listo, subí los cambios de la rama {verified_branch or 'actual'} en {project} al remoto."
        if git_action == "pull":
            return f"Listo, actualicé la rama {verified_branch or 'actual'} en {project}."

    output = str(result.get("output") or "").strip()
    if output:
        short_out = output[:220].replace("\n", " ").strip()
        return f"Listo, confirmé y ejecuté {action.summary}. Resultado: {short_out}"
    return f"Listo, confirmé y ejecuté: {action.summary}."


class ProcessChatUseCase:
    def __init__(
        self,
        conversation_repo: ConversationRepositoryPort,
        memory_repo: MemoryRepositoryPort,
        llm_provider: LLMProviderPort,
        skill_registry: SkillRegistryPort,
        confirmation_store: ConfirmationStorePort | None = None,
        pending_confirmation_store: PendingConfirmationStore | None = None,
        max_memory_items: int = 6,
        max_memory_chars: int = 1800,
    ) -> None:
        self._conversation_repo = conversation_repo
        self._memory_repo = memory_repo
        self._llm_provider = llm_provider
        self._skill_registry = skill_registry
        self._confirmation_store = confirmation_store
        self._pending_confirmation_store = (
            pending_confirmation_store
            if pending_confirmation_store is not None
            else default_pending_confirmation_store
        )
        self._memory_selector = MemoryRelevanceSelector(
            max_items=max_memory_items,
            max_chars=max_memory_chars,
        )

    @staticmethod
    def _format_memory_context(facts: list[MemoryFactEntity]) -> str | None:
        if not facts:
            return None
        lines = [
            f"- [{fact.category}] {fact.key}: {fact.content}"
            for fact in facts
        ]
        return "\n".join(lines)

    async def execute(
        self,
        data: ProcessChatInput,
        on_event: EventCallback | None = None,
    ) -> ProcessChatOutput:
        session = await self._conversation_repo.get_or_create_session(
            session_id=data.session_id,
            channel=data.channel,
        )

        async def emit(event: AgentEvent) -> None:
            if on_event is not None:
                enriched = (
                    event
                    if event.session_id is not None
                    else AgentEvent(
                        event=event.event,
                        status=event.status,
                        session_id=session.id,
                        data=event.data,
                        timestamp=event.timestamp,
                    )
                )
                await on_event(enriched)

        await emit(
            AgentEvent(
                event="status",
                status=AgentStatus.THINKING,
                session_id=session.id,
            )
        )

        if self._confirmation_store is not None:
            pending = self._confirmation_store.get_active(session.id)
            if pending is not None:
                decision = _classify_voice_decision(data.message)
                if decision is not None:
                    await self._conversation_repo.save_message(
                        session_id=session.id,
                        role="user",
                        content=data.message,
                    )
                    return await self._resolve_pending_action(
                        session_id=session.id,
                        pending=pending,
                        approved=decision,
                        channel=data.channel,
                        emit=emit,
                    )

        pending_action = self._pending_confirmation_store.get(session.id)
        if pending_action is not None:
            reply_decision = classify_pending_reply(data.message)
            if reply_decision == "cancel":
                self._pending_confirmation_store.clear(session.id)
                await self._conversation_repo.save_message(
                    session_id=session.id,
                    role="user",
                    content=data.message,
                )
                cancel_reply = f"Entendido, cancelé la acción pendiente: {pending_action.summary}."
                await self._conversation_repo.save_message(
                    session_id=session.id,
                    role="assistant",
                    content=cancel_reply,
                    model="deterministic-confirmation",
                )
                await emit(
                    AgentEvent(
                        event="reply",
                        status=AgentStatus.SPEAKING,
                        session_id=session.id,
                        data={
                            "reply": cancel_reply,
                            "model": "deterministic-confirmation",
                            "tools_used": [],
                        },
                    )
                )
                await emit(
                    AgentEvent(
                        event="status",
                        status=AgentStatus.IDLE,
                        session_id=session.id,
                    )
                )
                return ProcessChatOutput(
                    reply=cancel_reply,
                    model="deterministic-confirmation",
                    session_id=session.id,
                    tools_used=[],
                )
            if reply_decision == "confirm":
                self._pending_confirmation_store.pop(session.id)
                await self._conversation_repo.save_message(
                    session_id=session.id,
                    role="user",
                    content=data.message,
                )
                await emit(
                    AgentEvent(
                        event="status",
                        status=AgentStatus.RUNNING_SKILL,
                        session_id=session.id,
                        data={"skill": pending_action.tool_name},
                    )
                )
                skill_context_confirm = SkillContext(
                    session_id=session.id,
                    channel=data.channel,
                    memory_repo=self._memory_repo,
                )
                result = await self._skill_registry.execute(
                    pending_action.tool_name,
                    skill_context_confirm,
                    pending_action.arguments,
                )
                executed_flag = (
                    bool(result.get("executed", not bool(result.get("error"))))
                    if isinstance(result, dict)
                    else True
                )
                logger.info(
                    "Confirmación determinista ejecutada | tool=%s | args=%s | executed=%s | result=%s",
                    pending_action.tool_name,
                    pending_action.arguments,
                    executed_flag,
                    str(result)[:300],
                )
                reply_text = _format_deterministic_tool_reply(pending_action, result)
                await self._conversation_repo.save_message(
                    session_id=session.id,
                    role="assistant",
                    content=reply_text,
                    model="deterministic-confirmation",
                )
                await emit(
                    AgentEvent(
                        event="reply",
                        status=AgentStatus.SPEAKING,
                        session_id=session.id,
                        data={
                            "reply": reply_text,
                            "model": "deterministic-confirmation",
                            "tools_used": [pending_action.tool_name],
                        },
                    )
                )
                await emit(
                    AgentEvent(
                        event="status",
                        status=AgentStatus.IDLE,
                        session_id=session.id,
                    )
                )
                return ProcessChatOutput(
                    reply=reply_text,
                    model="deterministic-confirmation",
                    session_id=session.id,
                    tools_used=[pending_action.tool_name],
                )
            # Respuesta distinta o corrección de parámetros -> limpiar pendiente y seguir flujo normal
            self._pending_confirmation_store.clear(session.id)

        recent_messages = await self._conversation_repo.get_recent_messages(
            session_id=session.id,
            limit=MAX_HISTORY_MESSAGES_FOR_LLM,
        )
        active_facts = await self._memory_repo.get_active_facts(limit=100)
        memory_context = self._memory_selector.build_memory_context(
            user_message=data.message,
            facts=active_facts,
        )

        await self._conversation_repo.save_message(
            session_id=session.id,
            role="user",
            content=data.message,
        )

        conversation_payload = [
            {
                "role": msg.role,
                "content": _truncate_text(msg.content, MAX_HISTORY_MESSAGE_CHARS),
            }
            for msg in recent_messages
            if msg.role in {"user", "assistant"}
        ]
        conversation_payload.append({"role": "user", "content": data.message})

        skill_context = SkillContext(
            session_id=session.id,
            channel=data.channel,
            memory_repo=self._memory_repo,
        )

        async def execute_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
            if _is_gmail_read_cache_tool(name):
                cached = _get_cached_gmail_read(session.id, name, arguments)
                if cached is not None:
                    return cached

            if _is_gmail_recipient_guard_tool(name):
                validation_error = _validate_gmail_recipients(arguments)
                if validation_error is not None:
                    return {
                        "error": validation_error,
                        "status": "invalid_recipient",
                        "tool_name": name,
                    }

            needs_confirmation = _is_confirmation_required_tool(name) or (
                name == "dev_run_command"
                and _is_destructive_console_command(
                    str((arguments or {}).get("command", ""))
                )
            )

            if self._confirmation_store is not None and needs_confirmation:
                title, summary = _build_confirmation_metadata(name, arguments)
                pending = PendingConfirmation(
                    session_id=session.id,
                    tool_name=name,
                    title=title,
                    summary=summary,
                    arguments=dict(arguments or {}),
                )
                self._confirmation_store.save(pending)
                await emit(
                    AgentEvent(
                        event="confirmation_required",
                        status=AgentStatus.RUNNING_SKILL,
                        session_id=session.id,
                        data={
                            "confirmation_id": pending.confirmation_id,
                            "tool_name": pending.tool_name,
                            "title": pending.title,
                            "summary": pending.summary,
                            "arguments": pending.arguments,
                        },
                    )
                )
                return {
                    "status": "confirmation_required",
                    "confirmation_id": pending.confirmation_id,
                    "tool_name": pending.tool_name,
                    "message": (
                        "Acción pausada esperando confirmación explícita del usuario. "
                        "Pídele amablemente que apruebe o cancele en pantalla o diciendo sí o no."
                    ),
                }
            result = await self._skill_registry.execute(name, skill_context, arguments)
            if (
                isinstance(result, dict)
                and result.get("status") == "confirmation_required"
                and (name == "dev_git_execute" or name.startswith("mcp_github_"))
            ):
                confirmed_args = dict(arguments or {})
                confirmed_args["confirmed"] = True
                if isinstance(result.get("params"), dict) and result["params"].get("owner"):
                    confirmed_args.setdefault("owner", result["params"]["owner"])
                summary_text = str(
                    result.get("command_preview")
                    or result.get("action")
                    or name
                )
                self._pending_confirmation_store.save(
                    session.id,
                    tool_name=name,
                    arguments=confirmed_args,
                    summary=summary_text,
                )
            if _is_any_gmail_tool(name) and isinstance(result, dict):
                result = _compact_gmail_read_result(result)
                if _is_gmail_read_cache_tool(name):
                    _set_cached_gmail_read(session.id, name, arguments, result)
            return result

        all_tool_defs = self._skill_registry.list_definitions()
        has_pending = (
            self._confirmation_store is not None
            and self._confirmation_store.get_active(session.id) is not None
        )
        selected_tools, active_groups = select_tools_with_groups(
            user_message=data.message,
            recent_messages=recent_messages,
            all_tools=all_tool_defs,
            has_pending_confirmation=has_pending,
        )
        logger.debug(
            "SkillRouter: %d/%d tools activas [%s]",
            len(selected_tools),
            len(all_tool_defs),
            ", ".join(active_groups) if active_groups else "ninguna",
        )

        llm_reply = await self._llm_provider.generate_reply(
            messages=conversation_payload,
            memory_context=memory_context,
            tools=selected_tools,
            tool_executor=execute_tool,
            on_event=emit if on_event is not None else None,
        )

        await self._conversation_repo.save_message(
            session_id=session.id,
            role="assistant",
            content=llm_reply.text,
            model=llm_reply.model,
        )

        tools_used = [trace.name for trace in llm_reply.tools_used]

        # Auto-extracción determinista no bloqueante si el LLM no invocó tool de memoria
        if (
            "save_memory_fact" not in tools_used
            and "delete_memory_fact" not in tools_used
        ):
            extracted = extract_explicit_memory(data.message)
            if extracted is not None:
                try:
                    await self._memory_repo.upsert_fact(
                        category=extracted.category,
                        key=extracted.key,
                        content=extracted.content,
                        importance=extracted.importance,
                    )
                    logger.debug(
                        "Auto-memoria extraída: [%s] %s = %s",
                        extracted.category,
                        extracted.key,
                        extracted.content,
                    )
                except Exception as exc:
                    logger.debug("Auto-memoria omitida por error: %s", exc)

        reply_event_data: dict[str, Any] = {
            "reply": llm_reply.text,
            "model": llm_reply.model,
            "tools_used": tools_used,
        }
        if llm_reply.rate_limit is not None:
            reply_event_data["rate_limit"] = llm_reply.rate_limit.to_dict()

        await emit(
            AgentEvent(
                event="reply",
                status=AgentStatus.SPEAKING,
                session_id=session.id,
                data=reply_event_data,
            )
        )
        await emit(
            AgentEvent(
                event="status",
                status=AgentStatus.IDLE,
                session_id=session.id,
            )
        )

        return ProcessChatOutput(
            reply=llm_reply.text,
            model=llm_reply.model,
            session_id=session.id,
            tools_used=tools_used,
            rate_limit=llm_reply.rate_limit,
        )

    async def resolve_confirmation(
        self,
        session_id: str,
        confirmation_id: str,
        approved: bool,
        channel: str = "web",
        on_event: EventCallback | None = None,
    ) -> ProcessChatOutput | None:
        if self._confirmation_store is None:
            return None
        pending = self._confirmation_store.pop_by_id(session_id, confirmation_id)
        if pending is None:
            return None

        async def emit(event: AgentEvent) -> None:
            if on_event is not None:
                await on_event(event)

        return await self._resolve_pending_action(
            session_id=session_id,
            pending=pending,
            approved=approved,
            channel=channel,
            emit=emit,
            already_popped=True,
        )

    async def _resolve_pending_action(
        self,
        session_id: str,
        pending: PendingConfirmation,
        approved: bool,
        channel: str,
        emit: Any,
        already_popped: bool = False,
    ) -> ProcessChatOutput:
        if not already_popped and self._confirmation_store is not None:
            self._confirmation_store.pop_by_id(session_id, pending.confirmation_id)

        tools_used: list[str] = []
        if approved:
            await emit(
                AgentEvent(
                    event="status",
                    status=AgentStatus.RUNNING_SKILL,
                    session_id=session_id,
                    data={"skill": pending.tool_name},
                )
            )
            skill_context = SkillContext(
                session_id=session_id,
                channel=channel,
                memory_repo=self._memory_repo,
            )
            result = await self._skill_registry.execute(
                pending.tool_name,
                skill_context,
                pending.arguments,
            )
            tools_used.append(pending.tool_name)
            if isinstance(result, dict) and result.get("error"):
                reply_text = (
                    f"Intenté completar la acción ({pending.title}), "
                    f"pero ocurrió un problema: {result['error']}"
                )
            else:
                reply_text = f"Listo, confirmé y ejecuté: {pending.summary}"
        else:
            reply_text = f"Entendido, cancelé la acción: {pending.title}."

        await emit(
            AgentEvent(
                event="confirmation_resolved",
                status=AgentStatus.SPEAKING,
                session_id=session_id,
                data={
                    "confirmation_id": pending.confirmation_id,
                    "tool_name": pending.tool_name,
                    "approved": approved,
                    "title": pending.title,
                    "summary": pending.summary,
                },
            )
        )

        await self._conversation_repo.save_message(
            session_id=session_id,
            role="assistant",
            content=reply_text,
            model="human-confirmation",
        )

        await emit(
            AgentEvent(
                event="reply",
                status=AgentStatus.SPEAKING,
                session_id=session_id,
                data={
                    "reply": reply_text,
                    "model": "human-confirmation",
                    "tools_used": tools_used,
                },
            )
        )
        await emit(
            AgentEvent(
                event="status",
                status=AgentStatus.IDLE,
                session_id=session_id,
            )
        )

        return ProcessChatOutput(
            reply=reply_text,
            model="human-confirmation",
            session_id=session_id,
            tools_used=tools_used,
        )
