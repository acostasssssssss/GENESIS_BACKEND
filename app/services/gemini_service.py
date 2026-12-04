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

    @staticmethod
    def build_contents(messages: list[dict[str, str]]) -> list[types.Content]:
        role_map = {
            "user": "user",
            "assistant": "model",
        }
        contents: list[types.Content] = []
        for msg in messages:
            mapped_role = role_map.get(msg.get("role", ""), "user")
            text = msg.get("content", "")
            contents.append(
                types.Content(
                    role=mapped_role,
                    parts=[types.Part.from_text(text=text)],
                )
            )
        return contents

    @staticmethod
    def build_system_instruction(memory_context: str | None = None) -> str:
        if not memory_context or not memory_context.strip():
            return GENESIS_SYSTEM_PROMPT
        return (
            f"{GENESIS_SYSTEM_PROMPT}\n\n"
            f"Contexto de memoria a largo plazo sobre Carlos y sus proyectos:\n"
            f"{memory_context.strip()}"
        )

    async def generate_reply(
        self,
        messages: list[dict[str, str]],
        memory_context: str | None = None,
    ) -> str:
        client = self._get_client()
        contents = self.build_contents(messages)
        system_instruction = self.build_system_instruction(memory_context)

        try:
            response = await client.aio.models.generate_content(
                model=self._model,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=system_instruction,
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
