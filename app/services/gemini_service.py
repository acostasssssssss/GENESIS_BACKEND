import logging

from google import genai
from google.genai import types

from app.core.config import settings
from app.core.prompts import GENESIS_SYSTEM_PROMPT

logger = logging.getLogger(__name__)


class GeminiAPIError(Exception):
    """Error controlado al comunicarse con la API de Gemini."""


class GeminiService:
    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        self._api_key = api_key if api_key is not None else settings.GEMINI_API_KEY
        self._model = model if model is not None else settings.GEMINI_MODEL
        self._client: genai.Client | None = None

    def _get_client(self) -> genai.Client:
        if not self._api_key or not self._api_key.strip():
            raise RuntimeError("GEMINI_API_KEY no está configurada en el entorno.")
        if self._client is None:
            self._client = genai.Client(api_key=self._api_key.strip())
        return self._client

    async def generate_reply(self, message: str) -> str:
        client = self._get_client()
        try:
            response = await client.aio.models.generate_content(
                model=self._model,
                contents=message,
                config=types.GenerateContentConfig(
                    system_instruction=GENESIS_SYSTEM_PROMPT,
                ),
            )
            text = (response.text or "").strip()
            if not text:
                raise GeminiAPIError("Gemini devolvió una respuesta vacía.")
            return text
        except GeminiAPIError:
            raise
        except Exception as exc:
            logger.exception("Error al comunicarse con Gemini API.")
            raise GeminiAPIError(
                "No se pudo obtener respuesta del modelo de IA en este momento."
            ) from exc


gemini_service = GeminiService()
