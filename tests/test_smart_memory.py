from datetime import datetime, timedelta, timezone
import sqlite3
import unittest

from app.application.dto.chat_dto import ProcessChatInput
from app.application.services.memory_extractor import extract_explicit_memory
from app.application.services.memory_relevance import MemoryRelevanceSelector
from app.application.use_cases.manage_memory import ManageMemoryUseCase
from app.application.use_cases.process_chat import ProcessChatUseCase
from app.domain.entities.conversation import ConversationSessionEntity, MessageEntity
from app.domain.entities.memory import MemoryFactEntity
from app.domain.ports.llm import LLMReply, ToolExecutionTrace
from app.infrastructure.persistence.sqlalchemy.repositories import (
    migrate_sqlite_memory_table,
)


def _fact(
    key: str,
    content: str,
    category: str = "general",
    importance: int = 3,
    is_pinned: bool = False,
    minutes_ago: int = 0,
    fact_id: int = 1,
) -> MemoryFactEntity:
    ts = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    return MemoryFactEntity(
        id=fact_id,
        category=category,
        key=key,
        content=content,
        importance=importance,
        is_active=True,
        is_pinned=is_pinned,
        created_at=ts,
        updated_at=ts,
    )


class _FakeConvRepo:
    async def get_session(self, session_id: str):
        return ConversationSessionEntity(id=session_id, channel="test")

    async def get_or_create_session(self, session_id=None, channel="test"):
        return ConversationSessionEntity(id=session_id or "sess-1", channel=channel)

    async def save_message(self, session_id: str, role: str, content: str, model=None):
        return MessageEntity(id=1, session_id=session_id, role=role, content=content, model=model)

    async def get_recent_messages(self, session_id: str, limit: int = 20):
        return []


class _FakeMemoryRepo:
    def __init__(self, initial: list[MemoryFactEntity] | None = None) -> None:
        self.facts: list[MemoryFactEntity] = list(initial or [])
        self._next_id = len(self.facts) + 1

    async def get_active_facts(self, limit: int = 20) -> list[MemoryFactEntity]:
        return self.facts[:limit]

    async def list_facts(self, category=None, limit: int = 100) -> list[MemoryFactEntity]:
        items = self.facts
        if category:
            items = [f for f in items if f.category == category]
        return items[:limit]

    async def upsert_fact(
        self,
        category: str,
        key: str,
        content: str,
        importance: int = 3,
        is_pinned: bool | None = None,
    ) -> MemoryFactEntity:
        norm_key = key.strip().lower()
        for existing in self.facts:
            if existing.key == norm_key:
                existing.category = category
                existing.content = content
                existing.importance = importance
                if is_pinned is not None:
                    existing.is_pinned = bool(is_pinned)
                return existing
        entity = MemoryFactEntity(
            id=self._next_id,
            category=category,
            key=norm_key,
            content=content,
            importance=importance,
            is_active=True,
            is_pinned=bool(is_pinned) if is_pinned is not None else False,
        )
        self._next_id += 1
        self.facts.append(entity)
        return entity

    async def set_fact_pinned(self, key: str, is_pinned: bool) -> MemoryFactEntity | None:
        norm_key = key.strip().lower()
        for existing in self.facts:
            if existing.key == norm_key:
                existing.is_pinned = bool(is_pinned)
                return existing
        return None

    async def delete_fact_by_id(self, fact_id: int) -> bool:
        before = len(self.facts)
        self.facts = [f for f in self.facts if f.id != fact_id]
        return len(self.facts) < before

    async def delete_fact_by_key(self, key: str) -> bool:
        before = len(self.facts)
        self.facts = [f for f in self.facts if f.key != key.strip().lower()]
        return len(self.facts) < before


class _FakeSkillRegistry:
    def list_definitions(self):
        return []

    async def execute(self, name, context, arguments):
        return {"ok": True}


class _FakeLLMProvider:
    def __init__(self, tools_used: list[ToolExecutionTrace] | None = None) -> None:
        self._tools_used = tools_used or []
        self.last_memory_context: str | None = None

    async def generate_reply(
        self,
        messages,
        memory_context=None,
        tools=None,
        tool_executor=None,
        on_event=None,
    ) -> LLMReply:
        self.last_memory_context = memory_context
        return LLMReply(
            text="Entendido.",
            model="fake-model",
            tools_used=self._tools_used,
        )


class SmartMemoryRelevanceTests(unittest.TestCase):
    def test_pinned_priority_and_project_relevance_order(self) -> None:
        facts = [
            _fact(
                "rutina_gym",
                "Entreno lunes y miércoles a las 7am",
                category="rutina",
                importance=4,
                minutes_ago=5,
                fact_id=1,
            ),
            _fact(
                "genesis_paths",
                "C:\\Users\\carlos\\Desktop\\404-API-PY\\GENESIS",
                category="proyectos",
                importance=4,
                minutes_ago=10,
                fact_id=2,
            ),
            _fact(
                "creditrack_paths",
                "Backend en C:\\Users\\carlos\\Desktop\\404-API-PY\\API-CrediTrack-SAAS\\backend",
                category="proyectos",
                importance=3,
                minutes_ago=20,
                fact_id=3,
            ),
            _fact(
                "regla_respuesta",
                "Responder siempre de forma breve y directa",
                category="preferencias",
                importance=5,
                is_pinned=True,
                minutes_ago=60,
                fact_id=4,
            ),
        ]

        selector = MemoryRelevanceSelector(max_items=3, max_chars=1800)
        selected = selector.select_facts(
            "¿Cuál es la ruta del backend de creditrack?",
            facts,
        )

        keys = [f.key for f in selected]
        # El fijado siempre va primero; luego creditrack_paths por máxima relevancia
        self.assertEqual(keys[0], "regla_respuesta")
        self.assertEqual(keys[1], "creditrack_paths")
        self.assertNotIn("rutina_gym", keys)

    def test_generic_message_only_returns_pinned_and_up_to_two_core_facts(self) -> None:
        facts = [
            _fact(
                "regla_fija",
                "Hablar en español técnico",
                category="preferencias",
                is_pinned=True,
                minutes_ago=100,
                fact_id=1,
            ),
            _fact(
                "nombre_usuario",
                "Carlos",
                category="identidad",
                minutes_ago=2,
                fact_id=2,
            ),
            _fact(
                "editor_favorito",
                "VS Code",
                category="preferencias",
                minutes_ago=5,
                fact_id=3,
            ),
            _fact(
                "idioma_viejo",
                "Español",
                category="preferencias",
                minutes_ago=50,
                fact_id=4,
            ),
            _fact(
                "creditrack_paths",
                "Bloque largo de rutas del proyecto CrediTrack SaaS " + ("x" * 300),
                category="proyectos",
                importance=5,
                minutes_ago=1,
                fact_id=5,
            ),
        ]

        selector = MemoryRelevanceSelector(max_items=6, max_chars=1800)
        selected = selector.select_facts("hola, qué hora es?", facts)
        keys = [f.key for f in selected]

        self.assertEqual(keys, ["regla_fija", "nombre_usuario", "editor_favorito"])
        self.assertNotIn("creditrack_paths", keys)
        self.assertNotIn("idioma_viejo", keys)

    def test_strict_context_budget_items_and_chars(self) -> None:
        facts = [
            _fact(
                f"creditrack_modulo_{i}",
                f"Detalle extenso de creditrack número {i}: " + ("A" * 180),
                category="proyectos",
                importance=5,
                minutes_ago=i,
                fact_id=i,
            )
            for i in range(1, 12)
        ]

        selector = MemoryRelevanceSelector(max_items=4, max_chars=350)
        ctx = selector.build_memory_context("revisa creditrack modulo", facts)

        self.assertIsNotNone(ctx)
        assert ctx is not None
        lines = ctx.splitlines()
        self.assertLessEqual(len(lines), 4)
        self.assertLessEqual(len(ctx), 350)

    def test_accented_genesis_project_query_selects_unpinned_genesis_memory(self) -> None:
        facts = [
            _fact(
                "nombre",
                "Carlos",
                category="identidad",
                importance=5,
                minutes_ago=1,
                fact_id=1,
            ),
            _fact(
                "rutina_diaria",
                "Entrenar a las 7am y revisar correos",
                category="rutina",
                importance=4,
                minutes_ago=2,
                fact_id=2,
            ),
            _fact(
                "creditrack_paths",
                "BACKEND: C:\\proj\\creditrack-backend FRONTEND: C:\\proj\\creditrack-frontend",
                category="Proyectos",
                importance=4,
                minutes_ago=3,
                fact_id=3,
            ),
            _fact(
                "genesis",
                "BACKEND: C:\\proj\\GENESIS\\GENESIS_BACKEND FRONTEND: C:\\proj\\GENESIS\\GENESIS_FRONTEND",
                category="Proyectos",
                importance=3,
                is_pinned=False,
                minutes_ago=15,
                fact_id=4,
            ),
        ]

        selector = MemoryRelevanceSelector(max_items=2, max_chars=1800)
        query = "En el proyecto Génesis ejecuta Geminicli y dile que ejecute prom.md en backing"
        selected = selector.select_facts(query, facts)
        ctx = selector.build_memory_context(query, facts)

        keys = [f.key for f in selected]
        self.assertEqual(keys[0], "genesis")
        self.assertIsNotNone(ctx)
        assert ctx is not None
        self.assertIn("GENESIS_BACKEND", ctx)
        self.assertIn("GENESIS_FRONTEND", ctx)


class SmartMemoryMigrationTests(unittest.TestCase):
    def test_sqlite_legacy_migration_adds_columns_without_losing_rows(self) -> None:
        conn = sqlite3.connect(":memory:")
        try:
            conn.execute(
                """
                CREATE TABLE memory_facts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category VARCHAR(50) NOT NULL,
                    key VARCHAR(120) NOT NULL,
                    content TEXT NOT NULL,
                    importance INTEGER NOT NULL DEFAULT 1,
                    is_active BOOLEAN NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                INSERT INTO memory_facts (category, key, content, importance, is_active, created_at)
                VALUES ('identidad', 'nombre', 'Carlos', 5, 1, '2026-01-01T00:00:00Z')
                """
            )
            conn.commit()

            added_first = migrate_sqlite_memory_table(conn)
            self.assertIn("is_pinned", added_first)
            self.assertIn("updated_at", added_first)

            # Segunda ejecución debe ser idempotente (no agrega nada ni falla)
            added_second = migrate_sqlite_memory_table(conn)
            self.assertEqual(added_second, [])

            row = conn.execute(
                "SELECT category, key, content, is_pinned FROM memory_facts WHERE key = 'nombre'"
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row[0], "identidad")
            self.assertEqual(row[1], "nombre")
            self.assertEqual(row[2], "Carlos")
            self.assertEqual(row[3], 0)
        finally:
            conn.close()


class SmartMemoryExtractorTests(unittest.TestCase):
    def test_extracts_backend_port_phrase(self) -> None:
        extracted = extract_explicit_memory("recuerda que el puerto del backend es 8000")
        self.assertIsNotNone(extracted)
        assert extracted is not None
        self.assertEqual(extracted.key, "puerto_del_backend")
        self.assertEqual(extracted.content, "8000")
        self.assertEqual(extracted.category, "proyectos")

    def test_extracts_guarda_en_memoria_and_no_olvides_and_mi_es(self) -> None:
        e1 = extract_explicit_memory(
            "guarda en memoria que la rama de pruebas es deployment."
        )
        self.assertIsNotNone(e1)
        assert e1 is not None
        self.assertEqual(e1.key, "rama_de_pruebas")
        self.assertEqual(e1.content, "deployment")
        self.assertEqual(e1.category, "proyectos")

        e2 = extract_explicit_memory(
            "no olvides que mi correo principal es carlos@ejemplo.com"
        )
        self.assertIsNotNone(e2)
        assert e2 is not None
        self.assertEqual(e2.key, "correo_principal")
        self.assertEqual(e2.content, "carlos@ejemplo.com")
        self.assertEqual(e2.category, "identidad")

        e3 = extract_explicit_memory("mi editor favorito es VS Code")
        self.assertIsNotNone(e3)
        assert e3 is not None
        self.assertEqual(e3.key, "editor_favorito")
        self.assertEqual(e3.content, "VS Code")
        self.assertEqual(e3.category, "preferencias")

    def test_ignores_questions(self) -> None:
        self.assertIsNone(extract_explicit_memory("¿cuál es el puerto del backend?"))
        self.assertIsNone(extract_explicit_memory("recuerdas si mi editor es VS Code?"))


class SmartMemoryUseCaseIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_manage_memory_set_pinned(self) -> None:
        repo = _FakeMemoryRepo([_fact("nombre", "Carlos", category="identidad")])
        uc = ManageMemoryUseCase(repo)

        pinned = await uc.set_pinned("nombre", True)
        self.assertIsNotNone(pinned)
        assert pinned is not None
        self.assertTrue(pinned.is_pinned)

        unpinned = await uc.set_pinned("nombre", False)
        self.assertIsNotNone(unpinned)
        assert unpinned is not None
        self.assertFalse(unpinned.is_pinned)

        missing = await uc.set_pinned("inexistente", True)
        self.assertIsNone(missing)

    async def test_process_chat_auto_extracts_memory_when_llm_skips_tool(self) -> None:
        mem_repo = _FakeMemoryRepo()
        llm = _FakeLLMProvider(tools_used=[])
        uc = ProcessChatUseCase(
            conversation_repo=_FakeConvRepo(),
            memory_repo=mem_repo,
            llm_provider=llm,
            skill_registry=_FakeSkillRegistry(),
            max_memory_items=6,
            max_memory_chars=1800,
        )

        await uc.execute(
            ProcessChatInput(
                message="recuerda que el puerto del backend es 8000",
                session_id="sess-auto-mem",
                channel="test",
            )
        )

        saved = {f.key: f for f in mem_repo.facts}
        self.assertIn("puerto_del_backend", saved)
        self.assertEqual(saved["puerto_del_backend"].content, "8000")

    async def test_process_chat_skips_auto_extract_if_llm_called_save_memory_fact(self) -> None:
        mem_repo = _FakeMemoryRepo()
        llm = _FakeLLMProvider(
            tools_used=[
                ToolExecutionTrace(
                    name="save_memory_fact",
                    arguments={"key": "puerto", "content": "8000"},
                    result={"saved": True},
                )
            ]
        )
        uc = ProcessChatUseCase(
            conversation_repo=_FakeConvRepo(),
            memory_repo=mem_repo,
            llm_provider=llm,
            skill_registry=_FakeSkillRegistry(),
        )

        await uc.execute(
            ProcessChatInput(
                message="recuerda que el puerto del backend es 8000",
                session_id="sess-no-dup",
                channel="test",
            )
        )

        self.assertEqual(len(mem_repo.facts), 0)


if __name__ == "__main__":
    unittest.main()
