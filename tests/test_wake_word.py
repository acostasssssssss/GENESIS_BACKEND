from __future__ import annotations

import json
import unittest

from app.infrastructure.config.prompts import GENESIS_SYSTEM_PROMPT
from app.infrastructure.tts.edge_tts_adapter import sanitize_text_for_tts
from app.infrastructure.voice.wake_word_adapter import (
    VoskWakeWordAdapter,
    build_vosk_grammar,
    matches_wake_word,
)


class TestWakeWordAndWelcomeProtocol(unittest.TestCase):
    def test_matches_wake_word_positive_and_negative_cases(self) -> None:
        wake_words = ["génesis", "genesis", "jenesis"]

        for positive in (
            "Génesis",
            "oye genesis",
            "jenesis revisa esto",
            "hola génesis cómo estás",
        ):
            self.assertTrue(
                matches_wake_word(positive, wake_words),
                f"Debió detectar wake word en: {positive!r}",
            )

        for negative in ("hola", "clima", "correo", "buenos días", ""):
            self.assertFalse(
                matches_wake_word(negative, wake_words),
                f"No debió detectar wake word en: {negative!r}",
            )

    def test_missing_model_path_degrades_gracefully_without_exception(self) -> None:
        adapter = VoskWakeWordAdapter(model_path="models/ruta-inexistente-vosk")
        self.assertFalse(adapter.is_available)
        self.assertIsNone(adapter.create_session())

    def test_system_prompt_contains_welcome_protocol_guidance(self) -> None:
        self.assertIn("[PROTOCOLO_BIENVENIDA]", GENESIS_SYSTEM_PROMPT)

    def test_build_vosk_grammar_contains_wake_words_and_unk(self) -> None:
        grammar_raw = build_vosk_grammar(["génesis", "genesis", "jenesis"])
        grammar = json.loads(grammar_raw)
        self.assertIn("[unk]", grammar)
        self.assertIn("génesis", grammar)
        self.assertIn("genesis", grammar)
        self.assertIn("oye génesis", grammar)

    def test_sanitize_text_for_tts_strips_emojis(self) -> None:
        self.assertEqual(
            sanitize_text_for_tts("¡Buenos días, Carlos! 🎉🚀"),
            "¡Buenos días, Carlos!",
        )

    def test_system_prompt_forbids_emojis(self) -> None:
        self.assertIn("No uses emojis", GENESIS_SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main(verbosity=2)
