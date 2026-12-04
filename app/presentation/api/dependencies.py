from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.use_cases.get_session_history import GetSessionHistoryUseCase
from app.application.use_cases.manage_memory import ManageMemoryUseCase
from app.application.use_cases.process_chat import ProcessChatUseCase
from app.application.use_cases.synthesize_speech import SynthesizeSpeechUseCase
from app.domain.ports.llm import LLMProviderPort
from app.domain.ports.repositories import (
    ConversationRepositoryPort,
    MemoryRepositoryPort,
)
from app.domain.ports.skills import SkillRegistryPort
from app.domain.ports.tts import TTSProviderPort
from app.infrastructure.config.settings import settings
from app.infrastructure.llm.gemini_adapter import GeminiLLMAdapter
from app.infrastructure.persistence.sqlalchemy.database import get_db
from app.infrastructure.persistence.sqlalchemy.repositories import (
    SQLAlchemyConversationRepository,
    SQLAlchemyMemoryRepository,
)
from app.infrastructure.skills import default_skill_registry
from app.infrastructure.tts import edge_tts_adapter


def get_conversation_repository(
    db: AsyncSession = Depends(get_db),
) -> ConversationRepositoryPort:
    return SQLAlchemyConversationRepository(db)


def get_memory_repository(
    db: AsyncSession = Depends(get_db),
) -> MemoryRepositoryPort:
    return SQLAlchemyMemoryRepository(db)


def get_llm_provider() -> LLMProviderPort:
    chain = settings.gemini_model_chain
    primary = chain[0] if chain else settings.GEMINI_MODEL
    fallbacks = chain[1:] if len(chain) > 1 else []
    return GeminiLLMAdapter(
        api_key=settings.GEMINI_API_KEY,
        model=primary,
        fallback_models=fallbacks,
        timeout_seconds=settings.GEMINI_TIMEOUT_SECONDS,
    )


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
    )


def get_session_history_use_case(
    conversation_repo: ConversationRepositoryPort = Depends(
        get_conversation_repository
    ),
) -> GetSessionHistoryUseCase:
    return GetSessionHistoryUseCase(conversation_repo=conversation_repo)


def get_tts_provider() -> TTSProviderPort:
    return edge_tts_adapter


def get_synthesize_speech_use_case(
    tts_provider: TTSProviderPort = Depends(get_tts_provider),
) -> SynthesizeSpeechUseCase:
    return SynthesizeSpeechUseCase(tts_provider=tts_provider)


def get_manage_memory_use_case(
    memory_repo: MemoryRepositoryPort = Depends(get_memory_repository),
) -> ManageMemoryUseCase:
    return ManageMemoryUseCase(memory_repo=memory_repo)
