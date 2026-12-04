from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field, field_validator


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class WsClientMessage(BaseModel):
    message: str = Field(..., min_length=1, description="Mensaje enviado por el cliente.")
    session_id: str | None = Field(
        default=None,
        description="Identificador opcional de la sesión de conversación.",
    )
    channel: str = Field(
        default="web",
        description="Canal de origen del mensaje.",
    )

    @field_validator("message")
    @classmethod
    def validate_message_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("El mensaje no puede estar vacío ni contener solo espacios.")
        return cleaned


class WsServerEvent(BaseModel):
    event: str
    status: str
    session_id: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)
    timestamp: str = Field(default_factory=_utc_iso)
