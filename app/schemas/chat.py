from pydantic import BaseModel, Field, field_validator


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, description="Mensaje enviado por el usuario.")
    session_id: str | None = Field(
        default=None,
        description="Identificador opcional de la sesión de conversación.",
    )

    @field_validator("message")
    @classmethod
    def validate_message_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("El mensaje no puede estar vacío ni contener solo espacios.")
        return cleaned


class ChatResponse(BaseModel):
    reply: str
    model: str
    session_id: str
