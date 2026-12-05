from dataclasses import dataclass, field
import time
from typing import Any
import uuid


@dataclass(frozen=True)
class PendingConfirmation:
    session_id: str
    tool_name: str
    title: str
    summary: str
    arguments: dict[str, Any] = field(default_factory=dict)
    confirmation_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    created_at: float = field(default_factory=time.time)
    ttl_seconds: float = 300.0

    def is_expired(self, now: float | None = None) -> bool:
        current = time.time() if now is None else now
        return (current - self.created_at) >= self.ttl_seconds
