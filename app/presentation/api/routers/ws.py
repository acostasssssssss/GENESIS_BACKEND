import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from app.application.dto.chat_dto import ProcessChatInput
from app.application.use_cases.process_chat import ProcessChatUseCase
from app.domain.entities.events import AgentEvent, AgentStatus
from app.domain.exceptions import LLMConfigurationError, LLMProviderError
from app.infrastructure.config.settings import settings
from app.infrastructure.confirmations import default_confirmation_store
from app.infrastructure.persistence.sqlalchemy.database import get_session_factory
from app.infrastructure.persistence.sqlalchemy.repositories import (
    SQLAlchemyConversationRepository,
    SQLAlchemyMemoryRepository,
)
from app.infrastructure.skills import default_skill_registry
from app.infrastructure.tools.cli_job_manager import default_cli_job_manager
from app.presentation.api.dependencies import get_llm_provider
from app.presentation.api.schemas.ws_events import WsClientMessage, WsServerEvent

logger = logging.getLogger(__name__)

router = APIRouter(tags=["WebSocket"])

_active_chat_sockets: set[WebSocket] = set()


async def _broadcast_cli_job_completed(payload: dict) -> None:
    if not _active_chat_sockets:
        return
    dead_sockets: list[WebSocket] = []
    for socket in list(_active_chat_sockets):
        try:
            await socket.send_json(payload)
        except Exception as exc:
            logger.warning("No se pudo enviar notificación cli_job_completed al WS: %s", exc)
            dead_sockets.append(socket)
    for dead in dead_sockets:
        _active_chat_sockets.discard(dead)


async def _summarize_cli_job_output(
    project_name: str,
    prompt: str,
    status: str,
    raw_output: str,
) -> str:
    provider = get_llm_provider()
    excerpt = raw_output[:2500]
    summary_prompt = (
        "Resume en máximo 3 frases habladas y naturales (sin Markdown ni emojis) "
        "ÚNICAMENTE lo que aparece explícitamente en esta salida. "
        "Prohibido inventar archivos, hallazgos o detalles que no figuren en el texto.\n"
        f"Proyecto: {project_name}\n"
        f"Salida:\n{excerpt}"
    )
    reply = await provider.generate_reply(
        messages=[{"role": "user", "content": summary_prompt}],
        tools=None,
    )
    return reply.text.strip()


default_cli_job_manager.add_completion_listener(_broadcast_cli_job_completed)
default_cli_job_manager.set_summarizer(_summarize_cli_job_output)


def _build_ws_use_case(db) -> ProcessChatUseCase:
    return ProcessChatUseCase(
        conversation_repo=SQLAlchemyConversationRepository(db),
        memory_repo=SQLAlchemyMemoryRepository(db),
        llm_provider=get_llm_provider(),
        skill_registry=default_skill_registry,
        confirmation_store=default_confirmation_store,
        max_memory_items=settings.MEMORY_MAX_CONTEXT_ITEMS,
        max_memory_chars=settings.MEMORY_MAX_CONTEXT_CHARS,
    )


async def _send_event(websocket: WebSocket, event: WsServerEvent) -> None:
    await websocket.send_json(event.model_dump())


@router.websocket("/ws/chat")
async def websocket_chat(websocket: WebSocket) -> None:
    await websocket.accept()
    _active_chat_sockets.add(websocket)
    await _send_event(
        websocket,
        WsServerEvent(
            event="connected",
            status=AgentStatus.IDLE.value,
            data={"message": "GÉNESIS HUD conectado."},
        ),
    )

    try:
        while True:
            raw_text = await websocket.receive_text()
            try:
                raw_payload = json.loads(raw_text)
                client_msg = WsClientMessage.model_validate(raw_payload)
            except (json.JSONDecodeError, ValidationError) as exc:
                await _send_event(
                    websocket,
                    WsServerEvent(
                        event="error",
                        status=AgentStatus.ERROR.value,
                        data={"detail": f"Mensaje inválido: {exc}"},
                    ),
                )
                await _send_event(
                    websocket,
                    WsServerEvent(
                        event="status",
                        status=AgentStatus.IDLE.value,
                    ),
                )
                continue

            async def on_event(agent_event: AgentEvent) -> None:
                await _send_event(
                    websocket,
                    WsServerEvent(
                        event=agent_event.event,
                        status=agent_event.status.value,
                        session_id=agent_event.session_id,
                        data=agent_event.data,
                        timestamp=agent_event.timestamp,
                    ),
                )

            try:
                session_factory = get_session_factory()
                async with session_factory() as db:
                    use_case = _build_ws_use_case(db)
                    if client_msg.confirmation_decision is not None:
                        if not client_msg.session_id:
                            await _send_event(
                                websocket,
                                WsServerEvent(
                                    event="error",
                                    status=AgentStatus.ERROR.value,
                                    data={"detail": "Falta session_id para resolver la confirmación."},
                                ),
                            )
                            await _send_event(
                                websocket,
                                WsServerEvent(
                                    event="status",
                                    status=AgentStatus.IDLE.value,
                                ),
                            )
                        else:
                            resolved = await use_case.resolve_confirmation(
                                session_id=client_msg.session_id,
                                confirmation_id=client_msg.confirmation_decision.confirmation_id,
                                approved=client_msg.confirmation_decision.approved,
                                channel=client_msg.channel,
                                on_event=on_event,
                            )
                            if resolved is None:
                                await _send_event(
                                    websocket,
                                    WsServerEvent(
                                        event="error",
                                        status=AgentStatus.ERROR.value,
                                        session_id=client_msg.session_id,
                                        data={"detail": "Confirmación inválida o expirada."},
                                    ),
                                )
                                await _send_event(
                                    websocket,
                                    WsServerEvent(
                                        event="status",
                                        status=AgentStatus.IDLE.value,
                                        session_id=client_msg.session_id,
                                    ),
                                )
                    else:
                        await use_case.execute(
                            ProcessChatInput(
                                message=client_msg.message or "",
                                session_id=client_msg.session_id,
                                channel=client_msg.channel,
                            ),
                            on_event=on_event,
                        )
            except (LLMConfigurationError, LLMProviderError) as exc:
                rate_limit_obj = getattr(exc, "rate_limit", None)
                rate_limit_dict = (
                    rate_limit_obj.to_dict()
                    if rate_limit_obj is not None and hasattr(rate_limit_obj, "to_dict")
                    else None
                )
                error_data: dict = {"detail": str(exc)}
                if rate_limit_dict is not None:
                    error_data["rate_limit"] = rate_limit_dict
                    await _send_event(
                        websocket,
                        WsServerEvent(
                            event="rate_limit",
                            status=AgentStatus.ERROR.value,
                            session_id=client_msg.session_id,
                            data={"rate_limit": rate_limit_dict},
                        ),
                    )
                await _send_event(
                    websocket,
                    WsServerEvent(
                        event="error",
                        status=AgentStatus.ERROR.value,
                        session_id=client_msg.session_id,
                        data=error_data,
                    ),
                )
                await _send_event(
                    websocket,
                    WsServerEvent(
                        event="status",
                        status=AgentStatus.IDLE.value,
                        session_id=client_msg.session_id,
                    ),
                )
            except Exception:
                logger.exception("Error inesperado procesando mensaje WebSocket.")
                await _send_event(
                    websocket,
                    WsServerEvent(
                        event="error",
                        status=AgentStatus.ERROR.value,
                        session_id=client_msg.session_id,
                        data={"detail": "Error interno procesando la solicitud."},
                    ),
                )
                await _send_event(
                    websocket,
                    WsServerEvent(
                        event="status",
                        status=AgentStatus.IDLE.value,
                        session_id=client_msg.session_id,
                    ),
                )
    except WebSocketDisconnect:
        logger.info("Cliente WebSocket desconectado de /ws/chat.")
    finally:
        _active_chat_sockets.discard(websocket)
