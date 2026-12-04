from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.schemas.chat import (
    ChatRequest,
    ChatResponse,
    MessageItem,
    SessionHistoryResponse,
)
from app.services.gemini_service import GeminiAPIError
from app.services.memory_service import MemoryService
from app.services.orchestrator import orchestrator

router = APIRouter(prefix="/chat", tags=["Chat"])


@router.post("", response_model=ChatResponse)
@router.post("/", response_model=ChatResponse, include_in_schema=False)
async def chat_endpoint(
    payload: ChatRequest,
    db: AsyncSession = Depends(get_db),
) -> ChatResponse:
    try:
        result = await orchestrator.handle_chat(
            db=db,
            message=payload.message,
            session_id=payload.session_id,
            channel=payload.channel,
        )
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except GeminiAPIError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    return ChatResponse(**result)


@router.get(
    "/sessions/{session_id}/history",
    response_model=SessionHistoryResponse,
)
async def get_session_history(
    session_id: str,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
) -> SessionHistoryResponse:
    memory = MemoryService(db)
    session = await memory.get_session(session_id)
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"La sesión '{session_id}' no existe.",
        )

    messages = await memory.get_recent_messages(session_id=session.id, limit=limit)
    return SessionHistoryResponse(
        session_id=session.id,
        channel=session.channel,
        messages=[MessageItem.model_validate(m) for m in messages],
    )
