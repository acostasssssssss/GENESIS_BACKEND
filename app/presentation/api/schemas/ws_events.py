from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class WsConfirmationDecision(BaseModel):
    confirmation_id: str = Field(..., min_length=1)
    approved: bool


class WsClientMessage(BaseModel):
    message: str | None = Field(default=None, description="Mensaje enviado por el cliente.")
    session_id: str | None = Field(
        default=None,
        description="Identificador opcional de la sesión de conversación.",
    )
    channel: str = Field(
        default="web",
        description="Canal de origen del mensaje.",
    )
    confirmation_decision: WsConfirmationDecision | None = Field(
        default=None,
        description="Decisión explícita desde botón del HUD para una confirmación pendiente.",
    )

    @field_validator("message")
    @classmethod
    def validate_message_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("El mensaje no puede estar vacío ni contener solo espacios.")
        return cleaned

    @model_validator(mode="after")
    def validate_payload_present(self) -> "WsClientMessage":
        if self.message is None and self.confirmation_decision is None:
            raise ValueError("Debe enviarse 'message' o 'confirmation_decision'.")
        return self


class WsServerEvent(BaseModel):
    event: str
    status: str
    session_id: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)
    timestamp: str = Field(default_factory=_utc_iso)
