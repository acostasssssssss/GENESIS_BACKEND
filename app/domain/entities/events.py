from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class AgentStatus(str, Enum):
    IDLE = "idle"
    THINKING = "thinking"
    RUNNING_SKILL = "running_skill"
    SPEAKING = "speaking"
    ERROR = "error"


@dataclass(frozen=True)
class AgentEvent:
    event: str
    status: AgentStatus
    session_id: str | None = None
    data: dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=_utc_iso)


EventCallback = Callable[[AgentEvent], Awaitable[None]]
