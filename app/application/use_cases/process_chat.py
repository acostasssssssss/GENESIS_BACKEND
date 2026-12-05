import re
from typing import Any
import unicodedata

from app.application.dto.chat_dto import ProcessChatInput, ProcessChatOutput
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

CONFIRMATION_REQUIRED_TOOLS: frozenset[str] = frozenset(
    {
        "mcp_gmail_send_email",
        "mcp_gmail_delete_email",
        "mcp_gmail_batch_delete_emails",
        "mcp_gmail_modify_email",
        "mcp_gmail_batch_modify_emails",
    }
)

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
    }
)


def _normalize_text(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.lower())
    without_accents = "".join(
        ch for ch in decomposed if unicodedata.category(ch) != "Mn"
    )
    cleaned = re.sub(r"[^\w\s]", " ", without_accents)
    return re.sub(r"\s+", " ", cleaned).strip()


def _classify_voice_decision(message: str) -> bool | None:
    normalized = _normalize_text(message)
    if not normalized:
        return None
    tokens = normalized.split()
    if len(tokens) > 6:
        return None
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
    if tool_name == "mcp_gmail_send_email":
        to_val = args.get("to") or args.get("recipient") or "destinatario"
        if isinstance(to_val, list):
            to_val = ", ".join(str(x) for x in to_val)
        subject = args.get("subject") or "sin asunto"
        return "Enviar correo", f"Enviar correo a {to_val} con asunto '{subject}'."
    if tool_name == "mcp_gmail_delete_email":
        msg_id = args.get("messageId") or args.get("id") or "seleccionado"
        return "Eliminar correo", f"Eliminar el correo {msg_id}."
    if tool_name == "mcp_gmail_batch_delete_emails":
        ids = args.get("messageIds") or args.get("ids") or []
        count = len(ids) if isinstance(ids, list) else 0
        return "Eliminar correos", f"Eliminar {count} correos seleccionados."
    if tool_name == "mcp_gmail_modify_email":
        msg_id = args.get("messageId") or args.get("id") or "seleccionado"
        return "Modificar correo", f"Modificar etiquetas del correo {msg_id}."
    if tool_name == "mcp_gmail_batch_modify_emails":
        ids = args.get("messageIds") or args.get("ids") or []
        count = len(ids) if isinstance(ids, list) else 0
        return "Modificar correos", f"Modificar etiquetas de {count} correos."
    return "Confirmar acción", f"Ejecutar {tool_name}."


class ProcessChatUseCase:
    def __init__(
        self,
        conversation_repo: ConversationRepositoryPort,
        memory_repo: MemoryRepositoryPort,
        llm_provider: LLMProviderPort,
        skill_registry: SkillRegistryPort,
        confirmation_store: ConfirmationStorePort | None = None,
    ) -> None:
        self._conversation_repo = conversation_repo
        self._memory_repo = memory_repo
        self._llm_provider = llm_provider
        self._skill_registry = skill_registry
        self._confirmation_store = confirmation_store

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

        recent_messages = await self._conversation_repo.get_recent_messages(
            session_id=session.id,
            limit=20,
        )
        active_facts = await self._memory_repo.get_active_facts(limit=20)
        memory_context = self._format_memory_context(active_facts)

        await self._conversation_repo.save_message(
            session_id=session.id,
            role="user",
            content=data.message,
        )

        conversation_payload = [
            {"role": msg.role, "content": msg.content}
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
            if (
                self._confirmation_store is not None
                and name in CONFIRMATION_REQUIRED_TOOLS
            ):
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
            return await self._skill_registry.execute(name, skill_context, arguments)

        llm_reply = await self._llm_provider.generate_reply(
            messages=conversation_payload,
            memory_context=memory_context,
            tools=self._skill_registry.list_definitions(),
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

        await emit(
            AgentEvent(
                event="reply",
                status=AgentStatus.SPEAKING,
                session_id=session.id,
                data={
                    "reply": llm_reply.text,
                    "model": llm_reply.model,
                    "tools_used": tools_used,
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
            reply=llm_reply.text,
            model=llm_reply.model,
            session_id=session.id,
            tools_used=tools_used,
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
