import time

from app.domain.entities.confirmation import PendingConfirmation
from app.domain.ports.confirmation import ConfirmationStorePort


class InMemoryConfirmationStore(ConfirmationStorePort):
    """Store en memoria de confirmaciones pendientes por session_id con TTL."""

    def __init__(self) -> None:
        self._items: dict[str, PendingConfirmation] = {}

    def save(self, pending: PendingConfirmation) -> None:
        self._items[pending.session_id] = pending

    def get_active(self, session_id: str) -> PendingConfirmation | None:
        pending = self._items.get(session_id)
        if pending is None:
            return None
        if pending.is_expired(time.time()):
            self._items.pop(session_id, None)
            return None
        return pending

    def pop_by_id(
        self,
        session_id: str,
        confirmation_id: str,
    ) -> PendingConfirmation | None:
        pending = self.get_active(session_id)
        if pending is None or pending.confirmation_id != confirmation_id:
            return None
        return self._items.pop(session_id, None)

    def clear(self, session_id: str) -> None:
        self._items.pop(session_id, None)


default_confirmation_store = InMemoryConfirmationStore()
