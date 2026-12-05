from abc import ABC, abstractmethod

from app.domain.entities.confirmation import PendingConfirmation


class ConfirmationStorePort(ABC):
    """Puerto para almacenar confirmaciones humanas pendientes por sesión."""

    @abstractmethod
    def save(self, pending: PendingConfirmation) -> None:
        ...

    @abstractmethod
    def get_active(self, session_id: str) -> PendingConfirmation | None:
        ...

    @abstractmethod
    def pop_by_id(
        self,
        session_id: str,
        confirmation_id: str,
    ) -> PendingConfirmation | None:
        ...

    @abstractmethod
    def clear(self, session_id: str) -> None:
        ...
