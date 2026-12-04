from app.application.dto.chat_dto import SessionHistoryOutput
from app.domain.exceptions import SessionNotFoundError
from app.domain.ports.repositories import ConversationRepositoryPort


class GetSessionHistoryUseCase:
    def __init__(self, conversation_repo: ConversationRepositoryPort) -> None:
        self._conversation_repo = conversation_repo

    async def execute(
        self,
        session_id: str,
        limit: int = 50,
    ) -> SessionHistoryOutput:
        session = await self._conversation_repo.get_session(session_id)
        if session is None:
            raise SessionNotFoundError(f"La sesión '{session_id}' no existe.")

        messages = await self._conversation_repo.get_recent_messages(
            session_id=session.id,
            limit=limit,
        )
        return SessionHistoryOutput(
            session_id=session.id,
            channel=session.channel,
            messages=messages,
        )
