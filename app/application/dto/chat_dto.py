from dataclasses import dataclass, field

from app.domain.entities.conversation import MessageEntity


@dataclass(frozen=True)
class ProcessChatInput:
    message: str
    session_id: str | None = None
    channel: str = "api"


@dataclass(frozen=True)
class ProcessChatOutput:
    reply: str
    model: str
    session_id: str
    tools_used: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SessionHistoryOutput:
    session_id: str
    channel: str
    messages: list[MessageEntity]
