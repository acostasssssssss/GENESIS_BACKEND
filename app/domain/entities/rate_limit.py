from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class LlmRateLimitInfo:
    """Instantánea de cuota/rate-limit reportada por el proveedor LLM (ej. Groq)."""

    provider: str
    model: str
    limit_tokens: int | None = None
    remaining_tokens: int | None = None
    reset_tokens_seconds: float | None = None
    limit_requests: int | None = None
    remaining_requests: int | None = None
    captured_at: str = field(default_factory=_utcnow_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "limit_tokens": self.limit_tokens,
            "remaining_tokens": self.remaining_tokens,
            "reset_tokens_seconds": self.reset_tokens_seconds,
            "limit_requests": self.limit_requests,
            "remaining_requests": self.remaining_requests,
            "captured_at": self.captured_at,
        }
