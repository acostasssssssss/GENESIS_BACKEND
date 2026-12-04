import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from app.application.dto.chat_dto import ProcessChatInput
from app.application.use_cases.process_chat import ProcessChatUseCase
from app.domain.entities.events import AgentEvent, AgentStatus
from app.domain.exceptions import LLMConfigurationError, LLMProviderError
from app.infrastructure.persistence.sqlalchemy.database import get_session_factory
from app.infrastructure.persistence.sqlalchemy.repositories import (
    SQLAlchemyConversationRepository,
    SQLAlchemyMemoryRepository,
)
from app.infrastructure.skills import default_skill_registry
from app.presentation.api.dependencies import get_llm_provider
from app.presentation.api.schemas.ws_events import WsClientMessage, WsServerEvent

logger = logging.getLogger(__name__)

router = APIRouter(tags=["WebSocket"])


def _build_ws_use_case(db) -> ProcessChatUseCase:
    return ProcessChatUseCase(
        conversation_repo=SQLAlchemyConversationRepository(db),
        memory_repo=SQLAlchemyMemoryRepository(db),
        llm_provider=get_llm_provider(),
        skill_registry=default_skill_registry,
    )


async def _send_event(websocket: WebSocket, event: WsServerEvent) -> None:
    await websocket.send_json(event.model_dump())


@router.websocket("/ws/chat")
async def websocket_chat(websocket: WebSocket) -> None:
    await websocket.accept()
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
                    await use_case.execute(
                        ProcessChatInput(
                            message=client_msg.message,
                            session_id=client_msg.session_id,
                            channel=client_msg.channel,
                        ),
                        on_event=on_event,
                    )
            except (LLMConfigurationError, LLMProviderError) as exc:
                await _send_event(
                    websocket,
                    WsServerEvent(
                        event="error",
                        status=AgentStatus.ERROR.value,
                        session_id=client_msg.session_id,
                        data={"detail": str(exc)},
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
