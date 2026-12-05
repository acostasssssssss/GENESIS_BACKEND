from pathlib import PurePosixPath

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Response,
    UploadFile,
    status,
)

from app.application.use_cases.synthesize_speech import SynthesizeSpeechUseCase
from app.domain.exceptions import TTSProviderError
from app.infrastructure.voice.groq_whisper_service import (
    GroqWhisperConfigError,
    GroqWhisperProviderError,
    transcribe_audio,
)
from app.presentation.api.dependencies import get_synthesize_speech_use_case
from app.presentation.api.schemas.voice import (
    SpeakRequest,
    VoiceItemResponse,
    VoicesListResponse,
)

router = APIRouter(prefix="/voice", tags=["Voice"])
api_router = APIRouter(prefix="/api/voice", tags=["Voice"])

MAX_AUDIO_BYTES = 10 * 1024 * 1024  # 10 MB

_MIME_TO_CANONICAL: dict[str, tuple[str, str]] = {
    "audio/webm": ("audio/webm", ".webm"),
    "video/webm": ("audio/webm", ".webm"),
    "audio/ogg": ("audio/ogg", ".ogg"),
    "application/ogg": ("audio/ogg", ".ogg"),
    "audio/wav": ("audio/wav", ".wav"),
    "audio/x-wav": ("audio/wav", ".wav"),
    "audio/wave": ("audio/wav", ".wav"),
    "audio/mpeg": ("audio/mpeg", ".mp3"),
    "audio/mp3": ("audio/mpeg", ".mp3"),
    "audio/mp4": ("audio/mp4", ".mp4"),
    "video/mp4": ("audio/mp4", ".mp4"),
    "audio/m4a": ("audio/mp4", ".m4a"),
    "audio/x-m4a": ("audio/mp4", ".m4a"),
    "audio/flac": ("audio/flac", ".flac"),
    "audio/x-flac": ("audio/flac", ".flac"),
}

_EXT_TO_MIME: dict[str, str] = {
    ".webm": "audio/webm",
    ".ogg": "audio/ogg",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".flac": "audio/flac",
}


def _normalize_audio_metadata(
    filename: str | None,
    content_type: str | None,
) -> tuple[str, str]:
    raw_mime = (content_type or "").split(";", 1)[0].strip().lower()
    raw_name = (filename or "").strip().replace("\\", "/")
    safe_name = PurePosixPath(raw_name).name if raw_name else ""
    ext = PurePosixPath(safe_name).suffix.lower() if safe_name else ""

    if raw_mime in _MIME_TO_CANONICAL:
        normalized_mime, default_ext = _MIME_TO_CANONICAL[raw_mime]
        if not safe_name or ext not in _EXT_TO_MIME:
            safe_name = f"recording{default_ext}"
        return safe_name, normalized_mime

    if raw_mime in {"", "application/octet-stream"} and ext in _EXT_TO_MIME:
        normalized_mime = _EXT_TO_MIME[ext]
        return safe_name, normalized_mime

    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=(
            "Formato de audio no soportado. Usa webm, ogg, wav, mp3, m4a, mp4 o flac."
        ),
    )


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


@api_router.post("/transcribe")
async def transcribe_voice(
    file: UploadFile = File(...),
    language: str = Form("es"),
) -> dict[str, str]:
    safe_filename, normalized_mime = _normalize_audio_metadata(
        filename=file.filename,
        content_type=file.content_type,
    )

    audio_bytes = await file.read(MAX_AUDIO_BYTES + 1)
    if not audio_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El archivo de audio está vacío.",
        )

    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="El archivo de audio supera el límite máximo de 10 MB.",
        )

    try:
        text = await transcribe_audio(
            audio_bytes=audio_bytes,
            filename=safe_filename,
            content_type=normalized_mime,
            language=language,
        )
    except GroqWhisperConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except GroqWhisperProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    return {"text": text}
