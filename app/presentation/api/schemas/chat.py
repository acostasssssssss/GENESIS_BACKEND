from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, description="Mensaje enviado por el usuario.")
    session_id: str | None = Field(
        default=None,
        description="Identificador opcional de la sesión de conversación.",
    )
    channel: str = Field(
        default="api",
        description="Canal de origen del mensaje (api, web, telegram, desktop).",
    )

    @field_validator("message")
    @classmethod
    def validate_message_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("El mensaje no puede estar vacío ni contener solo espacios.")
        return cleaned


class LlmRateLimitSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    provider: str
    model: str
    limit_tokens: int | None = None
    remaining_tokens: int | None = None
    reset_tokens_seconds: float | None = None
    limit_requests: int | None = None
    remaining_requests: int | None = None
    captured_at: str


class ChatResponse(BaseModel):
    reply: str
    model: str
    session_id: str
    tools_used: list[str] = Field(default_factory=list)
    rate_limit: LlmRateLimitSchema | None = None


class MessageItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    role: str
    content: str
    model: str | None = None
    created_at: datetime


class SessionHistoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    session_id: str
    channel: str
    messages: list[MessageItem]
