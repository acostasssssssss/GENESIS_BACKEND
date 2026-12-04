from pydantic import BaseModel, ConfigDict, Field


class SpeakRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2500)
    voice: str | None = None
    rate: str | None = None
    pitch: str | None = None


class VoiceItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    label: str
    locale: str
    gender: str


class VoicesListResponse(BaseModel):
    default_voice: str
    voices: list[VoiceItemResponse]
