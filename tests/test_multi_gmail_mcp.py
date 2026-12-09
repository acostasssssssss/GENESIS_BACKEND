import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from app.application.services.skill_router import (
    classify_tool_group,
    select_tools_with_groups,
)
from app.application.use_cases.process_chat import (
    GMAIL_TRUNCATION_SUFFIX,
    MAX_GMAIL_TOOL_OUTPUT_CHARS,
    _compact_gmail_read_result,
    _is_confirmation_required_tool,
    _is_gmail_read_cache_tool,
    _is_gmail_recipient_guard_tool,
)
from app.infrastructure.llm.openai_compatible_adapter import (
    OpenAICompatibleLLMAdapter,
)
from app.infrastructure.mcp.config import (
    GMAIL_STRICT_WHITELIST,
    load_mcp_server_configs,
)


class MultiGmailMCPTests(unittest.TestCase):
    def test_skill_router_groups_all_gmail_server_prefixes_under_gmail(self) -> None:
        tools = [
            {"name": "save_memory_fact"},
            {"name": "mcp_gmail_personal_search_emails"},
            {"name": "mcp_gmail_easymoney_send_email"},
            {"name": "mcp_gmail_trabajo_delete_email"},
            {"name": "mcp_gmail2_read_email"},
            {"name": "mcp_github_list_branches"},
        ]

        for name in (
            "mcp_gmail_personal_search_emails",
            "mcp_gmail_easymoney_send_email",
            "mcp_gmail_trabajo_delete_email",
            "mcp_gmail2_read_email",
        ):
            self.assertEqual(classify_tool_group(name), "gmail")

        # Turno sin intención de correo -> 0 tools de Gmail inyectadas (protección TPM)
        selected_non_email, groups_non_email = select_tools_with_groups(
            user_message="hola, revisa las ramas de mi repositorio en github",
            recent_messages=[],
            all_tools=tools,
        )
        selected_names = [t["name"] for t in selected_non_email]
        self.assertNotIn("gmail", groups_non_email)
        self.assertFalse(any(n.startswith("mcp_gmail") for n in selected_names))

        # Turno de correo sin especificar cuenta -> por defecto solo gmail_personal
        selected_email, groups_email = select_tools_with_groups(
            user_message="revisa los correos nuevos en mi bandeja de gmail",
            recent_messages=[],
            all_tools=tools,
        )
        selected_email_names = [t["name"] for t in selected_email]
        self.assertIn("gmail", groups_email)
        self.assertIn("mcp_gmail_personal_search_emails", selected_email_names)
        self.assertNotIn("mcp_gmail_easymoney_send_email", selected_email_names)

        # Turno pidiendo ambas cuentas -> activa todas las cuentas Gmail
        selected_both, groups_both = select_tools_with_groups(
            user_message="revisa los correos en ambas cuentas de gmail",
            recent_messages=[],
            all_tools=tools,
        )
        selected_both_names = [t["name"] for t in selected_both]
        self.assertIn("gmail", groups_both)
        self.assertIn("mcp_gmail_personal_search_emails", selected_both_names)
        self.assertIn("mcp_gmail_easymoney_send_email", selected_both_names)

    def test_gmail_strict_diet_and_per_account_routing_tpm_savings(self) -> None:
        tools = [
            {"name": "save_memory_fact"},
            {"name": "delete_memory_fact"},
            {"name": "get_system_info"},
            {"name": "web_search"},
            {"name": "dev_run_command"},
            {"name": "dev_list_projects"},
            {"name": "dev_get_last_output"},
            {"name": "mcp_gmail_personal_search_emails"},
            {"name": "mcp_gmail_personal_read_email"},
            {"name": "mcp_gmail_personal_send_email"},
            {"name": "mcp_gmail_personal_draft_email"},
            {"name": "mcp_gmail_personal_modify_email"},
            {"name": "mcp_gmail_personal_delete_email"},
            {"name": "mcp_gmail_easymoney_search_emails"},
            {"name": "mcp_gmail_easymoney_read_email"},
            {"name": "mcp_gmail_easymoney_send_email"},
            {"name": "mcp_gmail_easymoney_draft_email"},
            {"name": "mcp_gmail_easymoney_modify_email"},
            {"name": "mcp_gmail_easymoney_delete_email"},
        ]

        # 1. Consulta típica con palabras ambiguas ("hoy", "resumen", "busca"):
        # NO debe activar web_search, dev_console ni get_system_info, y solo gmail_personal (8 tools)
        sel_default, grp_default = select_tools_with_groups(
            user_message="busca y revisa mis últimos 3 correos de hoy y dame un resumen",
            recent_messages=[],
            all_tools=tools,
        )
        names_default = [t["name"] for t in sel_default]
        self.assertNotIn("web_search", grp_default)
        self.assertNotIn("dev_console", grp_default)
        self.assertNotIn("get_system_info", names_default)
        self.assertTrue(any(n.startswith("mcp_gmail_personal_") for n in names_default))
        self.assertFalse(any(n.startswith("mcp_gmail_easymoney_") for n in names_default))
        self.assertLessEqual(len(names_default), 9)

        # 2. Mencionar "easymoney" activa únicamente mcp_gmail_easymoney_*
        sel_easy, grp_easy = select_tools_with_groups(
            user_message="revisa los correos de easymoney",
            recent_messages=[],
            all_tools=tools,
        )
        names_easy = [t["name"] for t in sel_easy]
        self.assertNotIn("web_search", grp_easy)
        self.assertNotIn("dev_console", grp_easy)
        self.assertTrue(any(n.startswith("mcp_gmail_easymoney_") for n in names_easy))
        self.assertFalse(any(n.startswith("mcp_gmail_personal_") for n in names_easy))
        self.assertLessEqual(len(names_easy), 9)

        # 3. Mencionar "ambas cuentas" activa ambas (12 gmail + 2 core = 14)
        sel_both, _ = select_tools_with_groups(
            user_message="compara los correos de ambas cuentas",
            recent_messages=[],
            all_tools=tools,
        )
        names_both = [t["name"] for t in sel_both]
        self.assertTrue(any(n.startswith("mcp_gmail_personal_") for n in names_both))
        self.assertTrue(any(n.startswith("mcp_gmail_easymoney_") for n in names_both))

    def test_gmail_tool_output_compaction_and_truncation(self) -> None:
        noisy_body = ("Hola   Carlos\n\n\n\n" + ("Firma larga HTML " * 300))
        compacted = _compact_gmail_read_result({"output": noisy_body})
        out = compacted["output"]
        self.assertLessEqual(len(out), MAX_GMAIL_TOOL_OUTPUT_CHARS)
        self.assertTrue(out.endswith(GMAIL_TRUNCATION_SUFFIX))
        self.assertNotIn("\n\n\n", out)
        self.assertNotIn("   ", out)

    def test_process_chat_gmail_guards_support_multi_account_tool_names(self) -> None:
        self.assertTrue(_is_confirmation_required_tool("mcp_gmail_personal_delete_email"))
        self.assertTrue(_is_confirmation_required_tool("mcp_gmail_easymoney_batch_delete_emails"))
        self.assertFalse(_is_confirmation_required_tool("mcp_gmail_personal_search_emails"))

        self.assertTrue(_is_gmail_recipient_guard_tool("mcp_gmail_personal_send_email"))
        self.assertTrue(_is_gmail_recipient_guard_tool("mcp_gmail_easymoney_draft_email"))
        self.assertFalse(_is_gmail_recipient_guard_tool("mcp_gmail_personal_read_email"))

        self.assertTrue(_is_gmail_read_cache_tool("mcp_gmail_personal_search_emails"))
        self.assertTrue(_is_gmail_read_cache_tool("mcp_gmail_easymoney_read_email"))
        self.assertTrue(_is_gmail_read_cache_tool("mcp_gmail_easymoney_list_email_labels"))

    def test_load_mcp_server_configs_isolates_enabled_gmail_accounts(self) -> None:
        payload = {
            "mcpServers": {
                "gmail_personal": {
                    "enabled": True,
                    "transport": "stdio",
                    "command": "npx",
                    "args": ["-y", "@gongrzhe/server-gmail-autoauth-mcp"],
                    "env": {
                        "GMAIL_OAUTH_PATH": "secrets/gcp-oauth.keys.json",
                        "GMAIL_CREDENTIALS_PATH": "secrets/gmail_personal_token.json",
                    },
                    "confirmation_required_tools": ["delete_email"],
                },
                "gmail_secundario": {
                    "enabled": False,
                    "transport": "stdio",
                    "command": "npx",
                    "args": ["-y", "@gongrzhe/server-gmail-autoauth-mcp"],
                    "env": {
                        "GMAIL_OAUTH_PATH": "secrets/gcp-oauth.keys.json",
                        "GMAIL_CREDENTIALS_PATH": "secrets/gmail_secundario_token.json",
                    },
                },
            }
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "mcp_servers.json"
            cfg_path.write_text(json.dumps(payload), encoding="utf-8")

            configs = load_mcp_server_configs(config_path=cfg_path, genesis_mode="local")
            gmail_cfgs = [c for c in configs if c.name.startswith("gmail")]
            self.assertEqual(len(gmail_cfgs), 1)
            self.assertEqual(gmail_cfgs[0].name, "gmail_personal")
            self.assertEqual(
                gmail_cfgs[0].env["GMAIL_CREDENTIALS_PATH"],
                "secrets/gmail_personal_token.json",
            )
            self.assertEqual(
                gmail_cfgs[0].confirmation_required_tools,
                ["delete_email"],
            )

    def test_gmail_strict_whitelist_filters_to_exact_6_tools_per_account(self) -> None:
        all_upstream_gmail_tools = [
            "search_emails",
            "read_email",
            "send_email",
            "draft_email",
            "modify_email",
            "delete_email",
            "batch_delete_emails",
            "batch_modify_emails",
            "create_filter",
            "list_filters",
            "delete_filter",
            "create_label",
            "delete_label",
            "list_email_labels",
            "download_attachment",
            "get_filter",
            "create_filter_from_template",
            "update_label",
            "get_or_create_label",
        ]
        configs = load_mcp_server_configs(genesis_mode="local")
        gmail_cfgs = [c for c in configs if c.name.startswith("gmail")]
        self.assertGreaterEqual(len(gmail_cfgs), 2)

        for cfg in gmail_cfgs:
            allowed = [t for t in all_upstream_gmail_tools if cfg.is_tool_allowed(t)]
            self.assertEqual(set(allowed), set(GMAIL_STRICT_WHITELIST))
            self.assertEqual(len(allowed), 6)
            self.assertFalse(cfg.is_tool_allowed("create_filter"))
            self.assertFalse(cfg.is_tool_allowed("list_filters"))
            self.assertFalse(cfg.is_tool_allowed("create_label"))
            self.assertFalse(cfg.is_tool_allowed("batch_delete_emails"))


class GroqToolValidationResilienceTests(unittest.IsolatedAsyncioTestCase):
    async def test_groq_http_400_tool_validation_retries_once_with_temp_zero(self) -> None:
        recorded_bodies: list[dict] = []

        class _FakeAsyncClient:
            def __init__(self, *args, **kwargs) -> None:
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb) -> None:
                return None

            async def post(self, url, headers=None, json=None):
                recorded_bodies.append(dict(json or {}))
                req = httpx.Request("POST", url)
                if len(recorded_bodies) == 1:
                    return httpx.Response(
                        400,
                        request=req,
                        text='{"error":{"message":"Tool call validation failed: attempted to call tool \'mcp_gmail_personal_read_email<|channel|>co..."}}',
                    )
                return httpx.Response(
                    200,
                    request=req,
                    json={
                        "model": "openai/gpt-oss-120b",
                        "choices": [
                            {
                                "message": {
                                    "role": "assistant",
                                    "content": "Correo leído correctamente tras reintento.",
                                }
                            }
                        ],
                    },
                )

        adapter = OpenAICompatibleLLMAdapter(
            api_key="gsk_fake_test_key",
            base_url="https://api.groq.com/openai/v1",
            model="openai/gpt-oss-120b",
            fallback_models=["openai/gpt-oss-20b"],
            provider_name="groq",
        )

        with patch(
            "app.infrastructure.llm.openai_compatible_adapter.httpx.AsyncClient",
            _FakeAsyncClient,
        ):
            reply = await adapter.generate_reply(
                messages=[{"role": "user", "content": "lee mi último correo"}],
            )

        self.assertEqual(reply.text, "Correo leído correctamente tras reintento.")
        self.assertEqual(len(recorded_bodies), 2)
        self.assertEqual(recorded_bodies[0]["model"], "openai/gpt-oss-120b")
        self.assertNotIn("temperature", recorded_bodies[0])
        self.assertEqual(recorded_bodies[1]["model"], "openai/gpt-oss-120b")
        self.assertEqual(recorded_bodies[1]["temperature"], 0.0)

    async def test_groq_http_400_tool_validation_falls_back_to_next_model(self) -> None:
        recorded_calls: list[tuple[str, float | None]] = []

        class _FakeAsyncClient:
            def __init__(self, *args, **kwargs) -> None:
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, exc_type, exc, tb) -> None:
                return None

            async def post(self, url, headers=None, json=None):
                payload = dict(json or {})
                model_id = str(payload.get("model") or "")
                recorded_calls.append((model_id, payload.get("temperature")))
                req = httpx.Request("POST", url)
                if model_id == "openai/gpt-oss-120b":
                    return httpx.Response(
                        400,
                        request=req,
                        text='{"error":{"code":"tool_use_failed","message":"Tool call validation failed"}}',
                    )
                return httpx.Response(
                    200,
                    request=req,
                    json={
                        "model": "openai/gpt-oss-20b",
                        "choices": [
                            {
                                "message": {
                                    "role": "assistant",
                                    "content": "Respondido desde modelo de respaldo.",
                                }
                            }
                        ],
                    },
                )

        adapter = OpenAICompatibleLLMAdapter(
            api_key="gsk_fake_test_key",
            base_url="https://api.groq.com/openai/v1",
            model="openai/gpt-oss-120b",
            fallback_models=["openai/gpt-oss-20b"],
            provider_name="groq",
        )

        with patch(
            "app.infrastructure.llm.openai_compatible_adapter.httpx.AsyncClient",
            _FakeAsyncClient,
        ):
            reply = await adapter.generate_reply(
                messages=[{"role": "user", "content": "lee mi último correo"}],
            )

        self.assertEqual(reply.text, "Respondido desde modelo de respaldo.")
        self.assertEqual(reply.model, "openai/gpt-oss-20b")
        self.assertEqual(
            recorded_calls,
            [
                ("openai/gpt-oss-120b", None),
                ("openai/gpt-oss-120b", 0.0),
                ("openai/gpt-oss-20b", None),
            ],
        )


if __name__ == "__main__":
    unittest.main()
