import logging

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.use_cases.get_session_history import GetSessionHistoryUseCase
from app.application.use_cases.manage_memory import ManageMemoryUseCase
from app.application.use_cases.process_chat import ProcessChatUseCase
from app.application.use_cases.synthesize_speech import SynthesizeSpeechUseCase
from app.domain.exceptions import LLMConfigurationError
from app.domain.ports.llm import LLMProviderPort
from app.domain.ports.repositories import (
    ConversationRepositoryPort,
    MemoryRepositoryPort,
)
from app.domain.ports.skills import SkillRegistryPort
from app.domain.ports.tts import TTSProviderPort
from app.infrastructure.config.settings import settings
from app.infrastructure.llm.fallback_adapter import FallbackLLMProvider
from app.infrastructure.llm.gemini_adapter import GeminiLLMAdapter
from app.infrastructure.llm.openai_compatible_adapter import (
    OpenAICompatibleLLMAdapter,
)
from app.infrastructure.persistence.sqlalchemy.database import get_db
from app.infrastructure.persistence.sqlalchemy.repositories import (
    SQLAlchemyConversationRepository,
    SQLAlchemyMemoryRepository,
)
from app.infrastructure.skills import default_skill_registry
from app.infrastructure.tts import hybrid_tts_adapter

logger = logging.getLogger("GENESIS.llm")
_last_logged_llm_summary: str | None = None


def get_conversation_repository(
    db: AsyncSession = Depends(get_db),
) -> ConversationRepositoryPort:
    return SQLAlchemyConversationRepository(db)


def get_memory_repository(
    db: AsyncSession = Depends(get_db),
) -> MemoryRepositoryPort:
    return SQLAlchemyMemoryRepository(db)


def _build_groq_provider() -> OpenAICompatibleLLMAdapter:
    chain = settings.groq_model_chain
    primary = chain[0] if chain else settings.GROQ_MODEL
    fallbacks = chain[1:] if len(chain) > 1 else []
    return OpenAICompatibleLLMAdapter(
        api_key=settings.GROQ_API_KEY,
        base_url=settings.GROQ_BASE_URL,
        model=primary,
        fallback_models=fallbacks,
        timeout_seconds=settings.GROQ_TIMEOUT_SECONDS,
        provider_name="groq",
    )


def _build_gemini_provider() -> GeminiLLMAdapter:
    chain = settings.gemini_model_chain
    primary = chain[0] if chain else settings.GEMINI_MODEL
    fallbacks = chain[1:] if len(chain) > 1 else []
    return GeminiLLMAdapter(
        api_key=settings.GEMINI_API_KEY,
        model=primary,
        fallback_models=fallbacks,
        timeout_seconds=settings.GEMINI_TIMEOUT_SECONDS,
    )


def get_llm_provider() -> LLMProviderPort:
    global _last_logged_llm_summary

    has_groq = bool(settings.GROQ_API_KEY and settings.GROQ_API_KEY.strip())
    has_gemini = bool(settings.GEMINI_API_KEY and settings.GEMINI_API_KEY.strip())
    gemini_fallback_enabled = bool(settings.ENABLE_GEMINI_FALLBACK)

    preferred = settings.LLM_PROVIDER.strip().lower()
    providers: list[LLMProviderPort] = []

    if preferred == "gemini":
        if has_gemini:
            providers.append(_build_gemini_provider())
        if has_groq:
            providers.append(_build_groq_provider())
    else:
        if has_groq:
            providers.append(_build_groq_provider())
        if gemini_fallback_enabled and has_gemini:
            providers.append(_build_gemini_provider())

    if not providers:
        raise LLMConfigurationError(
            "No hay ningún proveedor de IA configurado (define GROQ_API_KEY o habilita Gemini)."
        )

    groq_chain_str = " -> ".join(settings.groq_model_chain) or settings.GROQ_MODEL
    gemini_chain_str = " -> ".join(settings.gemini_model_chain) or settings.GEMINI_MODEL
    if preferred == "gemini" and has_gemini:
        summary = (
            f"LLM activo: gemini ({gemini_chain_str}) | "
            f"Respaldo Groq: {'activado (' + groq_chain_str + ')' if has_groq else 'desactivado'}"
        )
    else:
        gemini_status = (
            f"activado ({gemini_chain_str})"
            if (gemini_fallback_enabled and has_gemini)
            else "desactivado"
        )
        summary = f"LLM activo: groq ({groq_chain_str}) | Respaldo Gemini: {gemini_status}"

    if summary != _last_logged_llm_summary:
        _last_logged_llm_summary = summary
        logger.info(summary)

    if len(providers) == 1:
        return providers[0]
    return FallbackLLMProvider(providers)


def get_skill_registry() -> SkillRegistryPort:
    return default_skill_registry


def get_process_chat_use_case(
    conversation_repo: ConversationRepositoryPort = Depends(
        get_conversation_repository
    ),
    memory_repo: MemoryRepositoryPort = Depends(get_memory_repository),
    llm_provider: LLMProviderPort = Depends(get_llm_provider),
    skill_registry: SkillRegistryPort = Depends(get_skill_registry),
) -> ProcessChatUseCase:
    return ProcessChatUseCase(
        conversation_repo=conversation_repo,
        memory_repo=memory_repo,
        llm_provider=llm_provider,
        skill_registry=skill_registry,
        max_memory_items=settings.MEMORY_MAX_CONTEXT_ITEMS,
        max_memory_chars=settings.MEMORY_MAX_CONTEXT_CHARS,
    )


def get_session_history_use_case(
    conversation_repo: ConversationRepositoryPort = Depends(
        get_conversation_repository
    ),
) -> GetSessionHistoryUseCase:
    return GetSessionHistoryUseCase(conversation_repo=conversation_repo)


def get_tts_provider() -> TTSProviderPort:
    return hybrid_tts_adapter


def get_synthesize_speech_use_case(
    tts_provider: TTSProviderPort = Depends(get_tts_provider),
) -> SynthesizeSpeechUseCase:
    return SynthesizeSpeechUseCase(tts_provider=tts_provider)


def get_manage_memory_use_case(
    memory_repo: MemoryRepositoryPort = Depends(get_memory_repository),
) -> ManageMemoryUseCase:
    return ManageMemoryUseCase(memory_repo=memory_repo)
