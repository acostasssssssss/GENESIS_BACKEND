from __future__ import annotations

from dataclasses import dataclass, field
import logging
import re
import time
from typing import Any
import unicodedata

logger = logging.getLogger(__name__)

PENDING_CONFIRMATION_TTL_SECONDS: float = 300.0

_CHANGE_OR_NEGATION_WORDS: frozenset[str] = frozenset(
    {
        "no",
        "cancela",
        "cancelar",
        "cancelalo",
        "espera",
        "pero",
        "mejor",
        "cambia",
        "cambialo",
        "dejalo",
        "olvidalo",
        "aborta",
        "detente",
    }
)

_CORRECTION_WORDS: frozenset[str] = frozenset(
    {
        "pero",
        "mejor",
        "cambia",
        "cambialo",
        "espera",
    }
)

_CANCEL_EXACT_OR_PHRASES: frozenset[str] = frozenset(
    {
        "no",
        "cancela",
        "cancelar",
        "cancelalo",
        "no lo hagas",
        "no hagas eso",
        "dejalo",
        "dejalo asi",
        "olvidalo",
        "aborta",
        "detente",
        "no gracias",
    }
)

_CONFIRM_EXACT_PHRASES: frozenset[str] = frozenset(
    {
        "si",
        "si confirmo",
        "confirmo",
        "si crea la rama",
        "si creala",
        "si creala porfa",
        "si creala por favor",
        "creala",
        "creala porfa",
        "si procede",
        "procede",
        "dale",
        "si dale",
        "hazlo",
        "si hazlo",
        "adelante",
        "si adelante",
        "ok",
        "okay",
        "de acuerdo",
        "si de acuerdo",
        "si haz el commit",
        "si haz el push",
        "si subelo",
        "si envialo",
        "claro",
        "si claro",
        "perfecto",
        "listo",
        "listo dale",
        "va",
    }
)

_CONFIRM_LEAD_TOKENS: frozenset[str] = frozenset(
    {
        "si",
        "dale",
        "claro",
        "confirmo",
        "procede",
        "hazlo",
        "adelante",
        "ok",
        "creala",
        "crealo",
    }
)


def _normalize_reply(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", (text or "").lower())
    without_accents = "".join(
        ch for ch in decomposed if unicodedata.category(ch) != "Mn"
    )
    cleaned = re.sub(r"[^\w\s]", " ", without_accents)
    collapsed_chars = re.sub(r"(.)\1+", r"\1", cleaned)
    return re.sub(r"\s+", " ", collapsed_chars).strip()


def classify_pending_reply(message: str) -> str:
    """Clasifica una respuesta del usuario frente a una acción pendiente: 'confirm', 'cancel' u 'other'."""
    norm = _normalize_reply(message)
    if not norm:
        logger.debug("PendingConfirmation classify | raw=%r -> other (vacío)", message)
        return "other"

    tokens = norm.split()
    if len(tokens) > 8:
        logger.debug("PendingConfirmation classify | norm=%r -> other (>8 tokens)", norm)
        return "other"

    token_set = set(tokens)

    # Si incluye palabras de corrección o matiz ("pero", "mejor", "cambia", "espera"),
    # no ejecutamos ni cancelamos a ciegas: dejamos que el chat procese la corrección.
    if token_set.intersection(_CORRECTION_WORDS):
        logger.debug("PendingConfirmation classify | norm=%r -> other (corrección)", norm)
        return "other"

    # Cancelación clara
    if norm in _CANCEL_EXACT_OR_PHRASES or (
        tokens[0] in {"no", "cancela", "cancelar", "cancelalo", "dejalo"}
        and len(tokens) <= 4
    ):
        logger.debug("PendingConfirmation classify | norm=%r -> cancel", norm)
        return "cancel"

    # Confirmación estricta (sin ninguna palabra de negación o cambio)
    if token_set.intersection(_CHANGE_OR_NEGATION_WORDS):
        logger.debug("PendingConfirmation classify | norm=%r -> other (negación)", norm)
        return "other"

    if norm in _CONFIRM_EXACT_PHRASES:
        logger.debug("PendingConfirmation classify | norm=%r -> confirm (exact)", norm)
        return "confirm"

    if tokens[0] in _CONFIRM_LEAD_TOKENS and len(tokens) <= 6:
        logger.debug("PendingConfirmation classify | norm=%r -> confirm (prefix)", norm)
        return "confirm"

    logger.debug("PendingConfirmation classify | norm=%r -> other", norm)
    return "other"


@dataclass
class PendingAction:
    tool_name: str
    arguments: dict[str, Any]
    summary: str
    created_at: float = field(default_factory=time.monotonic)


class PendingConfirmationStore:
    """Almacén en memoria con TTL de 120s para ejecución determinista tras confirmación del usuario."""

    def __init__(self, ttl_seconds: float = PENDING_CONFIRMATION_TTL_SECONDS) -> None:
        self._ttl_seconds = float(ttl_seconds)
        self._store: dict[str, PendingAction] = {}

    @staticmethod
    def _key(session_id: str | None) -> str:
        cleaned = (session_id or "").strip()
        return cleaned or "default"

    def save(
        self,
        session_id: str | None,
        *,
        tool_name: str,
        arguments: dict[str, Any],
        summary: str,
    ) -> PendingAction:
        ready_args = dict(arguments or {})
        ready_args["confirmed"] = True
        action = PendingAction(
            tool_name=tool_name,
            arguments=ready_args,
            summary=summary,
            created_at=time.monotonic(),
        )
        self._store[self._key(session_id)] = action
        return action

    def get(self, session_id: str | None) -> PendingAction | None:
        key = self._key(session_id)
        action = self._store.get(key)
        if action is None:
            return None
        elapsed = time.monotonic() - action.created_at
        if elapsed > self._ttl_seconds:
            logger.debug(
                "PendingConfirmation expirada por TTL | session=%s | tool=%s | elapsed=%.1fs > %.1fs",
                key,
                action.tool_name,
                elapsed,
                self._ttl_seconds,
            )
            self._store.pop(key, None)
            return None
        return action

    def pop(self, session_id: str | None) -> PendingAction | None:
        action = self.get(session_id)
        if action is not None:
            self._store.pop(self._key(session_id), None)
        return action

    def clear(self, session_id: str | None = None) -> None:
        if session_id is None:
            self._store.clear()
        else:
            self._store.pop(self._key(session_id), None)


default_pending_confirmation_store = PendingConfirmationStore()
