from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import subprocess
import tempfile
from typing import Any
import unittest

from app.application.dto.chat_dto import ProcessChatInput
from app.application.services.pending_confirmation import (
    PENDING_CONFIRMATION_TTL_SECONDS,
    PendingConfirmationStore,
    classify_pending_reply,
)
from app.application.use_cases.process_chat import ProcessChatUseCase
from app.domain.entities.conversation import ConversationSessionEntity, MessageEntity
from app.domain.ports.llm import LLMReply
from app.infrastructure.mcp.bridge import GitHubMCPToolSkill
from app.infrastructure.skills.registry import SkillRegistry
from app.infrastructure.tools.git_local_tools import DevGitExecuteSkill


class _FakeConvRepo:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    async def get_or_create_session(self, session_id: str | None = None, channel: str = "web"):
        return ConversationSessionEntity(
            id=session_id or "s-det",
            channel=channel,
            created_at="2026-01-01T00:00:00Z",
        )

    async def get_recent_messages(self, session_id: str, limit: int = 20):
        return []

    async def save_message(
        self, session_id: str, role: str, content: str, model: str | None = None
    ):
        self.messages.append((role, content))
        return MessageEntity(
            id=f"m{len(self.messages)}",
            session_id=session_id,
            role=role,
            content=content,
            created_at="2026-01-01T00:00:00Z",
        )


class _FakeMemRepo:
    async def get_active_facts(self, limit: int = 20):
        return []

    async def list_facts(self, category: str | None = None, limit: int = 100):
        return []


class TestPendingConfirmationDeterministicFlow(unittest.IsolatedAsyncioTestCase):
    def test_classify_pending_reply_strict_rules(self) -> None:
        for ok_msg in (
            "sí",
            "Sii",
            "Siiii",
            "SI creala",
            "sii creala",
            "daleee",
            "okkk",
            "sí confirmo",
            "sí, créala porfa",
            "si dale porfa",
            "procede",
            "dale",
            "claro",
            "hazlo",
            "ok",
            "listo",
            "va",
            "de acuerdo",
        ):
            self.assertEqual(classify_pending_reply(ok_msg), "confirm", msg=ok_msg)

        for cancel_msg in ("no", "no, cancela", "cancela", "cancelar", "cancélalo", "no lo hagas", "déjalo"):
            self.assertEqual(classify_pending_reply(cancel_msg), "cancel", msg=cancel_msg)

        for other_msg in (
            "si, pero mejor en otra rama",
            "sí, pero mejor llámala test/y",
            "espera, cambia el nombre",
            "mejor crea otra rama en otro proyecto",
        ):
            self.assertEqual(classify_pending_reply(other_msg), "other", msg=other_msg)

    def test_pending_confirmation_default_ttl_is_300_seconds(self) -> None:
        self.assertEqual(PENDING_CONFIRMATION_TTL_SECONDS, 300.0)
        store = PendingConfirmationStore()
        action = store.save(
            "s-ttl",
            tool_name="dev_git_execute",
            arguments={"project": "repo", "action": "push"},
            summary="git push",
        )
        # Simular 250s transcurridos (< 300s) -> sigue vigente
        action.created_at -= 250.0
        self.assertIsNotNone(store.get("s-ttl"))
        # Simular 305s transcurridos (> 300s) -> expira
        action.created_at -= 55.0
        self.assertIsNone(store.get("s-ttl"))

    async def test_pending_confirmation_executes_dev_git_execute_on_real_temp_repo(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_dir = Path(tmp).resolve()
            subprocess.run(["git", "init"], cwd=str(repo_dir), check=True, capture_output=True)
            subprocess.run(
                ["git", "config", "user.email", "test@genesis.local"],
                cwd=str(repo_dir),
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Genesis Test"],
                cwd=str(repo_dir),
                check=True,
                capture_output=True,
            )
            (repo_dir / "README.md").write_text("hola\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=str(repo_dir), check=True, capture_output=True)
            subprocess.run(
                ["git", "commit", "-m", "init"],
                cwd=str(repo_dir),
                check=True,
                capture_output=True,
            )

            registry = SkillRegistry()
            registry.register(DevGitExecuteSkill())
            pending_store = PendingConfirmationStore()

            class _CountingLLM:
                def __init__(self) -> None:
                    self.calls = 0

                async def generate_reply(
                    self,
                    messages,
                    memory_context=None,
                    tools=None,
                    tool_executor=None,
                    on_event=None,
                ):
                    self.calls += 1
                    res = await tool_executor(
                        "dev_git_execute",
                        {
                            "project": str(repo_dir),
                            "action": "create_branch",
                            "branch": "test/x",
                            "confirmed": False,
                        },
                    )
                    assert res["status"] == "confirmation_required"
                    assert res["executed"] is False
                    return LLMReply(
                        text="¿Confirmas que cree la rama local test/x?",
                        model="fake-llm",
                        tools_used=[],
                    )

            llm = _CountingLLM()
            uc = ProcessChatUseCase(
                conversation_repo=_FakeConvRepo(),
                memory_repo=_FakeMemRepo(),
                llm_provider=llm,
                skill_registry=registry,
                pending_confirmation_store=pending_store,
            )

            # Turno 1: pide confirmación y guarda acción pendiente
            out1 = await uc.execute(
                ProcessChatInput(message="crea la rama local test/x", session_id="s-real-git")
            )
            self.assertEqual(llm.calls, 1)
            self.assertIsNotNone(pending_store.get("s-real-git"))
            self.assertIn("test/x", out1.reply)

            # Turno 2: usuario dice "sí, créala porfa" -> Python ejecuta directamente con confirmed=True
            out2 = await uc.execute(
                ProcessChatInput(message="sí, créala porfa", session_id="s-real-git")
            )
            # No llamó al LLM en el turno 2 (ejecución determinista en Python)
            self.assertEqual(llm.calls, 1)
            self.assertIsNone(pending_store.get("s-real-git"))
            self.assertEqual(out2.tools_used, ["dev_git_execute"])
            self.assertIn("test/x", out2.reply)

            # Verificar en el repo real temporal que la rama activa es test/x
            current = subprocess.run(
                ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                cwd=str(repo_dir),
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            self.assertEqual(current, "test/x")

    async def test_pending_confirmation_cancel_clears_without_executing(self) -> None:
        registry = SkillRegistry()
        registry.register(DevGitExecuteSkill())
        pending_store = PendingConfirmationStore()
        pending_store.save(
            "s-cancel",
            tool_name="dev_git_execute",
            arguments={
                "project": "C:/inexistente",
                "action": "create_branch",
                "branch": "test/cancel",
            },
            summary="git checkout -b test/cancel",
        )

        class _ShouldNotBeCalledLLM:
            async def generate_reply(self, *args: Any, **kwargs: Any) -> LLMReply:
                raise AssertionError("No debe llamarse al LLM al cancelar")

        uc = ProcessChatUseCase(
            conversation_repo=_FakeConvRepo(),
            memory_repo=_FakeMemRepo(),
            llm_provider=_ShouldNotBeCalledLLM(),
            skill_registry=registry,
            pending_confirmation_store=pending_store,
        )
        out = await uc.execute(
            ProcessChatInput(message="no, cancélalo", session_id="s-cancel")
        )
        self.assertIsNone(pending_store.get("s-cancel"))
        self.assertEqual(out.tools_used, [])
        self.assertIn("cancelé", out.reply.lower())

    async def test_pending_confirmation_github_403_reports_real_failure(self) -> None:
        class _ErrorMCPSession:
            async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
                @dataclass
                class _ErrResult:
                    isError: bool = True
                    content: list[dict[str, str]] = None  # type: ignore[assignment]

                return _ErrResult(
                    isError=True,
                    content=[{"text": "HTTP 403 Resource not accessible by personal access token"}],
                )

        gh_skill = GitHubMCPToolSkill(
            server_name="github",
            tool_name="create_branch",
            description="Create branch on GitHub",
            input_schema={
                "type": "object",
                "properties": {
                    "owner": {"type": "string"},
                    "repo": {"type": "string"},
                    "branch": {"type": "string"},
                },
            },
            session=_ErrorMCPSession(),
        )
        registry = SkillRegistry()
        registry.register(gh_skill)
        pending_store = PendingConfirmationStore()
        pending_store.save(
            "s-gh-403",
            tool_name=gh_skill.name,
            arguments={"owner": "carlosdev", "repo": "creditrack", "branch": "test/x"},
            summary="create_branch",
        )

        class _UnusedLLM:
            async def generate_reply(self, *args: Any, **kwargs: Any) -> LLMReply:
                raise AssertionError("No debe llamarse al LLM")

        uc = ProcessChatUseCase(
            conversation_repo=_FakeConvRepo(),
            memory_repo=_FakeMemRepo(),
            llm_provider=_UnusedLLM(),
            skill_registry=registry,
            pending_confirmation_store=pending_store,
        )
        out = await uc.execute(ProcessChatInput(message="sí, dale", session_id="s-gh-403"))
        self.assertEqual(out.tools_used, [gh_skill.name])
        self.assertIn("no se pudo completar", out.reply.lower())
        self.assertIn("403", out.reply)
        self.assertNotIn("listo,", out.reply.lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
