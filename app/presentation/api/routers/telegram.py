import hmac
import logging

from fastapi import APIRouter, Depends, Header, HTTPException, status

from app.application.dto.chat_dto import ProcessChatInput
from app.application.use_cases.process_chat import ProcessChatUseCase
from app.domain.exceptions import LLMConfigurationError, LLMProviderError
from app.infrastructure.channels.telegram_client import telegram_client
from app.infrastructure.config.settings import settings
from app.presentation.api.dependencies import get_process_chat_use_case
from app.presentation.api.schemas.telegram import TelegramUpdate

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/telegram", tags=["Telegram"])


@router.post("/webhook")
async def telegram_webhook(
    update: TelegramUpdate,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
    use_case: ProcessChatUseCase = Depends(get_process_chat_use_case),
) -> dict[str, bool]:
    expected_secret = settings.TELEGRAM_WEBHOOK_SECRET.strip()
    if expected_secret:
        provided = (x_telegram_bot_api_secret_token or "").strip()
        if not hmac.compare_digest(provided, expected_secret):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Secret token de Telegram inválido.",
            )

    if not settings.TELEGRAM_BOT_TOKEN.strip():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="TELEGRAM_BOT_TOKEN no está configurado en el entorno.",
        )

    if update.message is None or not (update.message.text and update.message.text.strip()):
        return {"ok": True, "ignored": True}

    chat_id = update.message.chat.id
    allowed_ids = settings.telegram_allowed_chat_ids_set
    if allowed_ids and chat_id not in allowed_ids:
        logger.warning(
            "Mensaje ignorado de chat_id=%s no autorizado en TELEGRAM_ALLOWED_CHAT_IDS.",
            chat_id,
        )
        return {"ok": True, "ignored": True}

    user_text = update.message.text.strip()
    await telegram_client.send_chat_action(chat_id, "typing")

    try:
        output = await use_case.execute(
            ProcessChatInput(
                message=user_text,
                session_id=f"tg-{chat_id}",
                channel="telegram",
            )
        )
        await telegram_client.send_message(chat_id, output.reply)
    except (LLMConfigurationError, LLMProviderError) as exc:
        logger.warning("Error controlado de LLM en webhook Telegram: %s", exc)
        await telegram_client.send_message(
            chat_id,
            f"GÉNESIS no pudo procesar tu solicitud en este momento: {exc}",
        )
    except Exception:
        logger.exception("Error inesperado procesando webhook de Telegram.")
        await telegram_client.send_message(
            chat_id,
            "Ocurrió un error interno en GÉNESIS al procesar tu mensaje.",
        )

    return {"ok": True}
