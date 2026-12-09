from dataclasses import dataclass, field
from datetime import datetime, timezone


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class MemoryFactEntity:
    category: str
    key: str
    content: str
    id: int | None = None
    importance: int = 1
    is_active: bool = True
    is_pinned: bool = False
    created_at: datetime = field(default_factory=_utcnow)
    updated_at: datetime | str | None = field(default_factory=_utcnow)
