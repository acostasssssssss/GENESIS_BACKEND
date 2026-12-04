from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.application.use_cases.synthesize_speech import SynthesizeSpeechUseCase
from app.domain.exceptions import TTSProviderError
from app.presentation.api.dependencies import get_synthesize_speech_use_case
from app.presentation.api.schemas.voice import (
    SpeakRequest,
    VoiceItemResponse,
    VoicesListResponse,
)

router = APIRouter(prefix="/voice", tags=["Voice"])


@router.get("/voices", response_model=VoicesListResponse)
async def list_voices(
    use_case: SynthesizeSpeechUseCase = Depends(get_synthesize_speech_use_case),
) -> VoicesListResponse:
    voices = use_case.list_voices()
    return VoicesListResponse(
        default_voice=use_case.default_voice,
        voices=[VoiceItemResponse.model_validate(v) for v in voices],
    )


@router.post("/speak")
async def speak(
    payload: SpeakRequest,
    use_case: SynthesizeSpeechUseCase = Depends(get_synthesize_speech_use_case),
) -> Response:
    try:
        result = await use_case.execute(
            text=payload.text,
            voice=payload.voice,
            rate=payload.rate,
            pitch=payload.pitch,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except TTSProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    return Response(
        content=result.audio_bytes,
        media_type=result.media_type,
        headers={
            "X-Genesis-Voice": result.voice,
            "Cache-Control": "no-store",
        },
    )
