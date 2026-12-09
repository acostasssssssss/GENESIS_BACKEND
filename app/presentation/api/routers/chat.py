from fastapi import APIRouter, Depends, HTTPException, status

from app.application.dto.chat_dto import ProcessChatInput
from app.application.use_cases.get_session_history import GetSessionHistoryUseCase
from app.application.use_cases.process_chat import ProcessChatUseCase
from app.domain.exceptions import (
    LLMConfigurationError,
    LLMProviderError,
    SessionNotFoundError,
)
from app.presentation.api.dependencies import (
    get_process_chat_use_case,
    get_session_history_use_case,
)
from app.presentation.api.schemas.chat import (
    ChatRequest,
    ChatResponse,
    LlmRateLimitSchema,
    MessageItem,
    SessionHistoryResponse,
)

router = APIRouter(prefix="/chat", tags=["Chat"])


@router.post("", response_model=ChatResponse)
@router.post("/", response_model=ChatResponse, include_in_schema=False)
async def chat_endpoint(
    payload: ChatRequest,
    use_case: ProcessChatUseCase = Depends(get_process_chat_use_case),
) -> ChatResponse:
    try:
        output = await use_case.execute(
            ProcessChatInput(
                message=payload.message,
                session_id=payload.session_id,
                channel=payload.channel,
            )
        )
    except LLMConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except LLMProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    return ChatResponse(
        reply=output.reply,
        model=output.model,
        session_id=output.session_id,
        tools_used=output.tools_used,
        rate_limit=(
            LlmRateLimitSchema.model_validate(output.rate_limit.to_dict())
            if output.rate_limit is not None
            else None
        ),
    )


@router.get(
    "/sessions/{session_id}/history",
    response_model=SessionHistoryResponse,
)
async def get_session_history(
    session_id: str,
    limit: int = 50,
    use_case: GetSessionHistoryUseCase = Depends(get_session_history_use_case),
) -> SessionHistoryResponse:
    try:
        output = await use_case.execute(session_id=session_id, limit=limit)
    except SessionNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc

    return SessionHistoryResponse(
        session_id=output.session_id,
        channel=output.channel,
        messages=[MessageItem.model_validate(m) for m in output.messages],
    )
