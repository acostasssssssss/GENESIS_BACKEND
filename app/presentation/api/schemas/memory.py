from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class MemoryFactCreate(BaseModel):
    category: str = Field(
        default="general",
        max_length=50,
        description="Categoría del recuerdo (identidad, proyectos, preferencias, rutina, general).",
    )
    key: str = Field(
        ...,
        min_length=1,
        max_length=120,
        description="Identificador corto tipo slug.",
    )
    content: str = Field(
        ...,
        min_length=1,
        description="Contenido del hecho personal a guardar.",
    )
    importance: int = Field(default=3, ge=1, le=5)
    is_pinned: bool | None = Field(
        default=None,
        description="Si es true, el recuerdo siempre se prioriza en el contexto.",
    )

    @field_validator("key", "content")
    @classmethod
    def validate_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("El campo no puede estar vacío ni contener solo espacios.")
        return cleaned


class MemoryFactPinUpdate(BaseModel):
    is_pinned: bool = Field(
        ...,
        description="True para fijar el recuerdo en el contexto; False para desfijarlo.",
    )


class MemoryFactResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    category: str
    key: str
    content: str
    importance: int
    is_active: bool
    is_pinned: bool = False
    created_at: datetime
    updated_at: datetime | str | None = None


class MemoryListResponse(BaseModel):
    total: int
    facts: list[MemoryFactResponse]
