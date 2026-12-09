from dataclasses import dataclass, field

from app.domain.entities.conversation import MessageEntity
from app.domain.entities.rate_limit import LlmRateLimitInfo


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
    rate_limit: LlmRateLimitInfo | None = None


@dataclass(frozen=True)
class SessionHistoryOutput:
    session_id: str
    channel: str
    messages: list[MessageEntity]
