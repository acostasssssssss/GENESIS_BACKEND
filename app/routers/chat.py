from uuid import uuid4

from fastapi import APIRouter, HTTPException, status

from app.core.config import settings
from app.schemas.chat import ChatRequest, ChatResponse
from app.services.gemini_service import GeminiAPIError, gemini_service

router = APIRouter(prefix="/chat", tags=["Chat"])


@router.post("", response_model=ChatResponse)
@router.post("/", response_model=ChatResponse, include_in_schema=False)
async def chat_endpoint(payload: ChatRequest) -> ChatResponse:
    session_id = payload.session_id or str(uuid4())
    try:
        reply = await gemini_service.generate_reply(payload.message)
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

    return ChatResponse(
        reply=reply,
        model=settings.GEMINI_MODEL,
        session_id=session_id,
    )
