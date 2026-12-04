import logging

import httpx

from app.infrastructure.config.settings import settings

logger = logging.getLogger(__name__)

TELEGRAM_MAX_CHUNK_SIZE = 4000


class TelegramClient:
    def __init__(self, bot_token: str | None = None, timeout: float = 15.0) -> None:
        self._bot_token = bot_token
        self._timeout = timeout

    def _resolve_token(self) -> str:
        token = (
            self._bot_token
            if self._bot_token is not None
            else settings.TELEGRAM_BOT_TOKEN
        )
        token = token.strip()
        if not token:
            raise RuntimeError("TELEGRAM_BOT_TOKEN no está configurado en el entorno.")
        return token

    def _base_url(self) -> str:
        return f"https://api.telegram.org/bot{self._resolve_token()}"

    @staticmethod
    def _split_text(text: str, max_length: int = TELEGRAM_MAX_CHUNK_SIZE) -> list[str]:
        if len(text) <= max_length:
            return [text]
        chunks: list[str] = []
        remaining = text
        while remaining:
            if len(remaining) <= max_length:
                chunks.append(remaining)
                break
            split_at = remaining.rfind("\n", 0, max_length)
            if split_at <= 0:
                split_at = remaining.rfind(" ", 0, max_length)
            if split_at <= 0:
                split_at = max_length
            chunks.append(remaining[:split_at].rstrip())
            remaining = remaining[split_at:].lstrip()
        return [c for c in chunks if c]

    async def send_chat_action(self, chat_id: int, action: str = "typing") -> None:
        try:
            url = f"{self._base_url()}/sendChatAction"
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                await client.post(url, json={"chat_id": chat_id, "action": action})
        except RuntimeError:
            raise
        except Exception:
            logger.warning(
                "No se pudo enviar chat_action='%s' a Telegram chat_id=%s.",
                action,
                chat_id,
            )

    async def send_message(self, chat_id: int, text: str) -> None:
        url = f"{self._base_url()}/sendMessage"
        chunks = self._split_text(text)
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            for chunk in chunks:
                response = await client.post(
                    url,
                    json={"chat_id": chat_id, "text": chunk},
                )
                response.raise_for_status()


telegram_client = TelegramClient()
