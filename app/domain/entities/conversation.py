from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import uuid4


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class ConversationSessionEntity:
    id: str = field(default_factory=lambda: str(uuid4()))
    title: str | None = None
    channel: str = "api"
    created_at: datetime = field(default_factory=_utcnow)
    updated_at: datetime = field(default_factory=_utcnow)


@dataclass
class MessageEntity:
    session_id: str
    role: str
    content: str
    id: int | None = None
    model: str | None = None
    created_at: datetime = field(default_factory=_utcnow)
