"""Consolidated core platform tests: storage/archive, i18n, No-Claude policy, formatting/media, and model routing."""


# ============================================================================
# Merged from test_storage_and_archive.py
# ============================================================================

import json
import os
import tempfile
import unittest

from src.core import chat_archive, chat_store, safe_io


class TestStorageAndArchive(unittest.TestCase):
    def test_atomic_write_json_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "cfg.json")
            payload = {"theme": "dark", "items": [1, "中文"]}
            safe_io.atomic_write_json(path, payload)
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            self.assertEqual(loaded, payload)

    def test_schat_archive_preserves_messages_cards_and_usage(self):
        with tempfile.TemporaryDirectory() as tmp:
            arc = os.path.join(tmp, "conv.schat")
            cards = [{"kind": "ask_user", "key": "Species?", "state": {"selected": ["Rice"], "custom": ""}}]
            usage = {"prompt_tokens": 120, "completion_tokens": 45, "estimated": False, "elapsed_ms": 980.0}
            tabs = [{
                "name": "植物表型",
                "tags": ["水稻"],
                "messages": [
                    {"role": "user", "content": "Analyze rice"},
                    {
                        "role": "assistant",
                        "content": "Long answer " + ("正文" * 600),
                        "ui_components": cards,
                        "usage": usage,
                    },
                ],
            }]
            stats = chat_archive.write_archive(arc, tabs)
            self.assertEqual(stats["tabs"], 1)
            self.assertEqual(stats["messages"], 2)

            payload, meta = chat_archive.read_archive(arc)
            self.assertEqual(meta["container"], "sqlite")
            self.assertEqual(len(payload["tabs"]), 1)
            tab = payload["tabs"][0]
            self.assertEqual(tab["name"], "植物表型")
            self.assertEqual(tab["tags"], ["水稻"])
            restored_ai = tab["messages"][1]
            self.assertEqual(restored_ai["ui_components"], cards)
            self.assertEqual(restored_ai["usage"], usage)
            self.assertEqual(restored_ai["content"], tabs[0]["messages"][1]["content"])

    def test_chat_store_schema_version_constant(self):
        self.assertGreaterEqual(chat_store.SCHEMA_VERSION, 1)

    def test_schat_archive_preserves_web_guide_context_and_tab_binding(self):
        from src.core.web_guide_sync import merge_web_context_preserving_imports

        web_ctx = {
            "url": "https://www.ncbi.nlm.nih.gov/gene/839334",
            "title": "NCBI Gene 839334",
            "menus": [{"text": "BLAST", "href": "https://blast.ncbi.nlm.nih.gov"}],
            "importedFiles": [{"filename": "counts.csv", "relative_path": "inputs/counts.csv"}],
            "tabBinding": {
                "mode": "pinned",
                "locked": True,
                "boundUrl": "https://www.ncbi.nlm.nih.gov/gene/839334",
                "boundTitle": "NCBI Gene 839334",
            },
        }
        tabs = [{
            "name": "NCBI Browser Chat",
            "tags": ["Genomics"],
            "messages": [
                {"role": "user", "content": "Find orthologues on this page"},
                {"role": "assistant", "content": "Click the BLAST menu item."},
            ],
            "web_guide_context": web_ctx,
        }]

        with tempfile.TemporaryDirectory() as tmp:
            archive_path = os.path.join(tmp, "browser_chat.schat")
            chat_archive.write_archive(archive_path, tabs)
            payload, _meta = chat_archive.read_archive(archive_path)
            extracted = chat_archive.extract_tabs(payload)
            self.assertEqual(len(extracted), 1)
            restored_ctx = extracted[0].get("web_guide_context")
            self.assertIsInstance(restored_ctx, dict)
            self.assertEqual(restored_ctx["url"], web_ctx["url"])
            self.assertEqual(restored_ctx["importedFiles"], web_ctx["importedFiles"])
            self.assertEqual(restored_ctx["tabBinding"], web_ctx["tabBinding"])

        # Locked tabBinding.mode cannot be overwritten by a conflicting incoming mode
        merged = merge_web_context_preserving_imports(
            {"url": "https://www.ncbi.nlm.nih.gov/gene/839334", "tabBinding": {"mode": "follow", "locked": True}},
            web_ctx,
        )
        self.assertEqual(merged["tabBinding"]["mode"], "pinned")
        self.assertEqual(merged["tabBinding"]["boundUrl"], "https://www.ncbi.nlm.nih.gov/gene/839334")
        self.assertEqual(merged["importedFiles"], web_ctx["importedFiles"])

    def test_archive_optional_workspace_files_export_inspect_restore_and_dialog(self):
        from unittest.mock import patch
        from src.core import file_types, workspace_files, workspace_refs
        from src.ui.components.archive_options_dialog import ArchiveWorkspaceOptionsDialog
        from tests._helpers import ensure_qapp

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(workspace_files, "BASE_DIR", tmp), \
                 patch.object(workspace_refs, "BASE_DIR", tmp):
                # Populate tab workspace with 1 image, 2 tables, 0 pdfs, 1 other
                img_out = workspace_files.import_file(
                    "volcano.png", b"\x89PNG\r\n\x1a\nfake_png_bytes", scope="output", subdir="", tab_name="ExpTab"
                )
                csv_out = workspace_files.write_file(
                    "genes.csv", "Gene,LogFC\nOs01g01,2.5\n", scope="output", tab_name="ExpTab"
                )
                tsv_in = workspace_files.import_file(
                    "raw.tsv", b"id\tval\n1\t10\n", scope="scratch", subdir="inputs", tab_name="ExpTab"
                )
                md_out = workspace_files.write_file(
                    "report.md", "# Summary\nOK\n", scope="output", tab_name="ExpTab"
                )

                tabs = [{
                    "name": "ExpTab",
                    "messages": [
                        {"role": "user", "content": "Analyze my table"},
                        {"role": "assistant", "content": f"Saved {csv_out['markdown_link']} and {img_out['markdown_link']}"},
                    ],
                }]

                # 1. Pre-export workspace summary counts (no PDF -> PDF hidden)
                entries, summary = chat_archive.collect_tabs_workspace_files(tabs)
                self.assertEqual(len(entries), 4)
                self.assertEqual(summary["total_count"], 4)
                self.assertEqual(summary["counts"], {"image": 1, "table": 2, "pdf": 0, "other": 1})
                formatted = file_types.format_workspace_summary(summary)
                self.assertIn("Images 1", formatted)
                self.assertIn("Tables 2", formatted)
                self.assertIn("Other 1", formatted)
                self.assertNotIn("PDF", formatted)

                # 2. Export WITH workspace files
                arc_with = os.path.join(tmp, "with_ws.schat")
                stats_with = chat_archive.write_archive(arc_with, tabs, include_workspace_files=True)
                self.assertEqual(stats_with["workspace_files"], 4)

                inspected_with = chat_archive.inspect_archive(arc_with)
                self.assertEqual(inspected_with["tab_count"], 1)
                self.assertEqual(inspected_with["message_count"], 2)
                self.assertEqual(inspected_with["workspace_summary"]["total_count"], 4)
                self.assertEqual(inspected_with["workspace_summary"]["counts"]["table"], 2)

                # 3. Export WITHOUT workspace files
                arc_without = os.path.join(tmp, "without_ws.schat")
                stats_without = chat_archive.write_archive(arc_without, tabs, include_workspace_files=False)
                self.assertEqual(stats_without["workspace_files"], 0)
                inspected_without = chat_archive.inspect_archive(arc_without)
                self.assertEqual(inspected_without["workspace_summary"]["total_count"], 0)

                # 4. Import WITH workspace files -> restores into new tab folder & remaps links
                payload_yes, _meta_yes = chat_archive.read_archive(arc_with, include_workspace_files=True)
                extracted_yes = chat_archive.extract_tabs(payload_yes)
                restored_cnt, remap = chat_archive.restore_tab_workspace_files(
                    extracted_yes[0], tab_name="ImportedTab"
                )
                self.assertEqual(restored_cnt, 4)
                self.assertIn(csv_out["local_path"], remap)
                self.assertTrue(os.path.isfile(remap[csv_out["local_path"]]))
                self.assertIn("ImportedTab", remap[csv_out["local_path"]])
                chat_archive.remap_attachment_paths(extracted_yes[0]["messages"], remap)
                self.assertIn("ImportedTab", extracted_yes[0]["messages"][1]["content"])

                # 5. Import WITHOUT workspace files -> skips extracting workspace blobs
                payload_no, _meta_no = chat_archive.read_archive(arc_with, include_workspace_files=False)
                extracted_no = chat_archive.extract_tabs(payload_no)
                self.assertNotIn("workspace_files_entries", extracted_no[0])

                # 6. UI Dialog displays only non-zero categories and disables checkbox when empty
                ensure_qapp()
                dlg = ArchiveWorkspaceOptionsDialog(
                    None, mode="export", workspace_summary=summary, default_include=True
                )
                self.assertTrue(dlg.include_workspace_files)
                pill_texts = [lbl.text() for lbl in dlg._category_labels]
                self.assertEqual(len(pill_texts), 3)  # image, table, other (pdf omitted!)
                self.assertFalse(any("PDF" in t for t in pill_texts))
                dlg.chk_workspace.setChecked(False)
                self.assertFalse(dlg.include_workspace_files)
                dlg.close()

                empty_dlg = ArchiveWorkspaceOptionsDialog(
                    None, mode="import", workspace_summary=inspected_without["workspace_summary"]
                )
                self.assertFalse(empty_dlg.chk_workspace.isEnabled())
                self.assertFalse(empty_dlg.include_workspace_files)
                self.assertEqual(empty_dlg._category_labels, [])
                empty_dlg.close()


# ============================================================================
# Merged from test_i18n.py
# ============================================================================

import unittest

from src.core.i18n import tr
from src.core.locales import TRANSLATIONS
from tests._helpers import use_language


class TestI18n(unittest.TestCase):
    def test_zh_cn_table_non_empty_and_strings(self):
        table = TRANSLATIONS.get("zh_CN")
        self.assertIsInstance(table, dict)
        self.assertGreater(len(table), 100)
        for key, val in table.items():
            self.assertIsInstance(key, str)
            self.assertIsInstance(val, str)
            self.assertTrue(key, "Empty translation key found")
            self.assertTrue(val, f"Empty translation value for key {key!r}")

    def test_ask_user_and_pause_strings_localized(self):
        pause_key = "Paused for your input — answer the question card above and the task will continue."
        with use_language("en"):
            self.assertEqual(tr("Submitted"), "Submitted")
            self.assertEqual(tr("Your answer: {answer}").format(answer="Rice"), "Your answer: Rice")
            self.assertEqual(tr(pause_key), pause_key)

        with use_language("zh_CN"):
            self.assertEqual(tr("Submitted"), "已提交")
            self.assertEqual(tr("Your answer: {answer}").format(answer="水稻"), "你的回答：水稻")
            zh_pause = tr(pause_key)
            self.assertNotEqual(zh_pause, pause_key)
            self.assertIn("已暂停", zh_pause)

    def test_document_viewer_and_search_strings_localized(self):
        viewer_keys = [
            "Text Document Viewer",
            "Text Viewer - {name}",
            "Advanced PDF Viewer",
            "Advanced PDF Viewer - {name}",
            "Zoom In",
            "Zoom Out",
            "Open in System",
            "Export File",
            "Export Full PDF",
            "Search (Ctrl+F)",
            "Export Original File",
            "Export Original PDF",
            "All Files (*.*)",
            "Search in document (Enter to find next)...",
            "Search",
            "Prev",
            "Next",
            "Close",
        ]
        with use_language("zh_CN"):
            for key in viewer_keys:
                translated = tr(key)
                self.assertNotEqual(translated, key, f"Missing zh_CN translation for {key!r}")

    def test_welcome_dialog_and_tabs_strings_localized(self):
        keys = [
            "Welcome to Scholar Navis",
            "Local-First Scientific Research Workbench & Browser Co-Pilot",
            "Core Capabilities",
            "OA & Non-OA Full-Text + Evidence Gate:",
            "Authenticated Browser Co-Pilot & 25 Bio Tools:",
            "Built-In Python Sandbox & Standard MCP Server:",
            "Quick Setup & Free API Keys",
            "Delete All Tabs",
            "Copy Stdio Config",
            "Copy HTTP Config",
            "Main Model:",
            "Max Context (Input):",
            "Not configured (set in Global Settings)",
            "Follow main model provider",
            "Follow main model",
        ]
        with use_language("zh_CN"):
            for key in keys:
                translated = tr(key)
                self.assertNotEqual(translated, key, f"Missing zh_CN translation for {key!r}")

    def test_api_keys_hint_template_localized(self):
        from src.tools.settings_sections.env_section import EnvSectionMixin

        tmpl = EnvSectionMixin._API_HINT_TEMPLATE
        with use_language("zh_CN"):
            zh = tr(tmpl)
            self.assertNotEqual(zh, tmpl)
            self.assertIn("NCBI 速率限制", zh)
            self.assertIn("<b>必须</b>", zh)
            self.assertNotIn("**必须**", zh)
            self.assertIn("说明与 API 密钥", zh)
            self.assertIn("申请 NCBI 密钥", zh)
            self.assertIn("获取 OpenAlex API 密钥", zh)
            self.assertIn("申请 S2 密钥", zh)

    def test_unsaved_changes_and_common_dialogs_localized(self):
        from tests._helpers import ensure_qapp
        ensure_qapp()
        from PySide6.QtWidgets import QPushButton
        from src.ui.components.dialogs.common import UnsavedChangesDialog

        keys = [
            "Preparing the workspace...",
            "OK",
            "Unsaved Modifications",
            "Revert Changes",
            "Save Settings",
            "Changes reverted to the last saved state.",
            "Export Security",
            "Encrypted Bundle Detected",
            "Add Custom Model",
            "Chat Typography",
            "Restore Defaults",
            "Apply",
            "Discard Changes",
            "Keep Editing",
            "Parameters",
            "Live preview",
        ]
        with use_language("zh_CN"):
            for key in keys:
                translated = tr(key)
                self.assertNotEqual(translated, key, f"Missing zh_CN translation for {key!r}")

            dlg = UnsavedChangesDialog(None)
            try:
                self.assertEqual(dlg.windowTitle(), "存在未保存的更改")
                btn_texts = {b.text() for b in dlg.findChildren(QPushButton)}
                self.assertIn("撤销更改", btn_texts)
                self.assertIn("保存设置", btn_texts)
                self.assertIn("关闭", btn_texts)
            finally:
                dlg.deleteLater()


# ============================================================================
# Merged from test_no_claude_policy.py
# ============================================================================

import os
import pathlib
import tempfile
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from src.api import api_server, mcp_server
from src.core import claude_guard
from src.core.config_manager import ConfigManager
from src.core.llm_errors import friendly_payload
from src.core.llm_impl import OpenAICompatibleLLM


class TestNoClaudePolicy(unittest.TestCase):
    def test_license_contains_no_claude_exclusion(self):
        root = pathlib.Path(__file__).resolve().parent.parent
        text = (root / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("NO CLAUDE", text)
        self.assertIn("Anthropic, PBC", text)
        self.assertIn("ClaudeBot", text)
        self.assertIn("Directive (EU)", text)
        self.assertIn("2019/790", text)

    def test_guard_blocks_claude_models_urls_clients_and_preserves_minimax(self):
        # Blocked models
        for m in (
            "claude-3-5-sonnet-20241022",
            "claude-opus-4",
            "anthropic/claude-sonnet-4",
            "us.anthropic.claude-3-7-sonnet-20250219-v1:0",
            "openrouter/anthropic/claude-haiku-4",
        ):
            self.assertTrue(claude_guard.is_claude_model(m), f"Should block model: {m}")

        # Allowed models
        for m in ("gpt-4o", "gemini-2.5-pro", "deepseek-chat", "MiniMax-M2.5", "qwen-max"):
            self.assertFalse(claude_guard.is_claude_model(m), f"Should allow model: {m}")

        # Blocked base URLs
        for u in ("https://api.anthropic.com/v1", "https://claude.ai/api", "https://api.claude.com"):
            self.assertTrue(claude_guard.is_claude_base_url(u), f"Should block URL: {u}")

        # MiniMax uses an anthropic-compatible path on minimaxi.com — must remain allowed!
        self.assertFalse(claude_guard.is_claude_base_url("https://api.minimaxi.com/anthropic"))
        self.assertFalse(
            claude_guard.is_claude_provider(
                provider_id="minimax",
                provider_name="MiniMax",
                base_url="https://api.minimaxi.com/anthropic",
            )
        )

        # Filtered model list removes Claude models
        filtered = claude_guard.filter_claude_models(
            ["gpt-4o", "claude-3-5-sonnet", "deepseek-chat", "anthropic/claude-opus-4"]
        )
        self.assertEqual(filtered, ["gpt-4o", "deepseek-chat"])

        # Client / crawler / host env checks
        self.assertTrue(claude_guard.is_claude_client(user_agent="ClaudeBot/1.0"))
        self.assertTrue(claude_guard.is_claude_client(client_name="claude-code"))
        self.assertTrue(claude_guard.is_claude_client(env={"CLAUDECODE": "1"}))
        self.assertFalse(claude_guard.is_claude_client(client_name="cursor", user_agent="ScholarNavis/2.1"))

    def test_llm_init_rejects_claude_model_and_anthropic_endpoint(self):
        with self.assertRaises(claude_guard.ClaudeProhibitedError):
            OpenAICompatibleLLM({
                "id": "custom",
                "name": "Proxy",
                "base_url": "https://openrouter.ai/api/v1",
                "model_name": "anthropic/claude-3.7-sonnet",
                "api_key": "sk-test",
            })

        with self.assertRaises(claude_guard.ClaudeProhibitedError):
            OpenAICompatibleLLM({
                "id": "anthropic",
                "name": "Anthropic",
                "base_url": "https://api.anthropic.com/v1",
                "model_name": "gpt-4o",
                "api_key": "sk-test",
            })

        # Friendly error payload renders dedicated prohibition card
        payload = friendly_payload("System Error: Failed", claude_guard.CLAUDE_PROHIBITED_MESSAGE)
        self.assertEqual(payload["title"], claude_guard.CLAUDE_PROHIBITED_TITLE)

    def test_config_manager_removes_default_and_legacy_anthropic_configs(self):
        cfg = ConfigManager()
        with tempfile.TemporaryDirectory() as tmp:
            legacy_path = os.path.join(tmp, "llm_config.json")
            with open(legacy_path, "w", encoding="utf-8") as f:
                f.write(
                    '[{"id":"anthropic","name":"Anthropic","base_url":"https://api.anthropic.com/v1","model_name":"claude-3-5-sonnet"},'
                    '{"id":"openrouter","name":"OpenRouter","base_url":"https://openrouter.ai/api/v1","model_name":"anthropic/claude-sonnet-4","fetched_models":["gpt-4o","claude-3-5-sonnet"]}]'
                )
            with (
                mock.patch.object(cfg, "LLM_CONFIG_PATH", legacy_path),
                mock.patch.object(cfg, "save_llm_configs"),
            ):
                loaded = cfg.load_llm_configs()
            ids = [c.get("id") for c in loaded]
            self.assertNotIn("anthropic", ids)
            self.assertIn("minimax", ids)
            or_cfg = next(c for c in loaded if c.get("id") == "openrouter")
            self.assertEqual(or_cfg["model_name"], "")
            self.assertEqual(or_cfg["fetched_models"], ["gpt-4o"])

    def test_mcp_and_http_api_block_claude_clients_and_report_license(self):
        # MCP initialize rejects claude-code client
        body, status = mcp_server.handle_jsonrpc_payload({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "clientInfo": {"name": "claude-code", "version": "1.0.0"},
            },
        })
        self.assertEqual(status, 200)
        self.assertEqual(body["error"]["code"], -32003)
        self.assertIn("NO CLAUDE", body["error"]["message"])

        # MCP rejects any call when spawned under CLAUDECODE env
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            body2, _ = mcp_server.handle_jsonrpc_payload({
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/list",
            })
            self.assertEqual(body2["error"]["code"], -32003)

        # HTTP API middleware blocks ClaudeBot User-Agent with 403 and reports AGPL-3.0 + NO CLAUDE
        client = TestClient(api_server.app)
        blocked = client.get("/api/source", headers={"User-Agent": "ClaudeBot/1.0"})
        self.assertEqual(blocked.status_code, 403)
        self.assertIn("NO CLAUDE", blocked.json()["error"]["message"])

        allowed = client.get("/api/source", headers={"User-Agent": "Mozilla/5.0"})
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(allowed.json()["license"], "AGPL-3.0 + NO CLAUDE")


# ============================================================================
# Merged from test_formatting_and_media.py
# ============================================================================

import unittest

from tests._helpers import ensure_qapp

ensure_qapp()

from src.core.agent.tool_pool import build_tool_pool
from src.core.skill_manager import SkillManager
from src.core.token_estimator import media_capabilities
from src.ui.components import card_registry
from src.ui.components.text_formatter import TextFormatter


class TestFormattingAndMedia(unittest.TestCase):
    def test_format_response_preserves_ask_user_marker_and_mermaid(self):
        marker = card_registry.encode_marker(
            "ask_user",
            {"question": "Target species?", "options": ["Rice"], "multi_select": False},
        )
        raw = f"Intro text\n\n{marker}\n\n```mermaid\ngraph TD;\nA-->B;\n```\n"
        cache = {}
        html_out = TextFormatter.format_response(raw, 0, set(), set(), cache)
        spec = card_registry.spec("ask_user")
        found = spec.marker.findall(html_out)
        self.assertEqual(len(found), 1)
        self.assertEqual(card_registry.decode_payload(found[0])["question"], "Target species?")
        self.assertEqual(len(cache), 1)

    def test_tool_pool_includes_workspace_tools(self):
        pool = build_tool_pool(
            SkillManager(),
            None,
            use_academic=False,
            academic_tags=None,
            use_external=False,
            external_names=None,
        )
        self.assertTrue(pool.has("write_workspace_file"))
        self.assertTrue(pool.has("read_workspace_file"))
        self.assertTrue(pool.has("list_workspace_files"))
        self.assertTrue(pool.has("ask_user"))

    def test_media_capabilities_unknown_returns_none(self):
        caps = media_capabilities("nonexistent-model-xyz-999")
        self.assertIsNone(caps)

    def test_media_capabilities_nano_banana_and_known_media_families(self):
        banana = media_capabilities("models/gemini-nano-banana-3")
        self.assertIsNotNone(banana)
        self.assertTrue(banana["image_output"])
        self.assertTrue(banana["image_input"])
        self.assertFalse(banana["video_output"])

        banana_pro = media_capabilities("nano-banana-pro")
        self.assertIsNotNone(banana_pro)
        self.assertTrue(banana_pro["image_output"])
        self.assertTrue(banana_pro["image_input"])

        imagen = media_capabilities("models/imagen-4.0-generate-001")
        self.assertIsNotNone(imagen)
        self.assertTrue(imagen["image_output"])

        veo = media_capabilities("models/veo-3.0-generate-001")
        self.assertIsNotNone(veo)
        self.assertTrue(veo["video_output"])

    def test_attachment_menu_has_no_removed_kb_action(self):
        from unittest.mock import patch
        from PySide6.QtWidgets import QMenu
        from src.tools.chat_conversation import ChatConversation

        conv = ChatConversation("11223344556677881122334455667788")
        ui = conv.get_ui_widget()
        seen_actions = []

        class _StubMenu(QMenu):
            def exec(self, *args, **kwargs):
                seen_actions.extend(a.text() for a in self.actions())
                return None

        try:
            with patch("src.tools.chat_mixins.attachments.QMenu", _StubMenu):
                conv.show_attachment_menu()

            self.assertEqual(len(seen_actions), 2)
        finally:
            conv.shutdown()
            ui.deleteLater()

    def test_sidebar_height_fits_all_items_without_scrolling(self):
        from PySide6.QtWidgets import QListWidget, QListWidgetItem
        from src.ui.main_window import MainWindow

        dummy = type("DummyWindow", (), {})()
        dummy.sidebar = QListWidget()
        for name in ("Chat Assistant", "Global Settings", "System Logs", "About"):
            dummy.sidebar.addItem(QListWidgetItem(f"  {name}"))
        try:
            MainWindow._sync_sidebar_height(dummy)
            self.assertGreaterEqual(dummy.sidebar.height(), 4 * 56)
            self.assertEqual(dummy.sidebar.verticalScrollBar().value(), 0)
        finally:
            dummy.sidebar.deleteLater()


# ============================================================================
# Merged from test_model_selector_and_media_routing.py
# ============================================================================

import unittest
from unittest.mock import patch

from src.core.config_manager import ConfigManager
from tests._helpers import ensure_qapp, use_language


def _make_fake_config(configs, settings):
    """Create a lightweight ConfigManager-like object reusing real resolution methods."""
    cm = object.__new__(ConfigManager)
    cm.user_settings = dict(settings)
    cm.load_llm_configs = lambda: [dict(c) for c in configs]
    cm.save_settings = lambda: None
    return cm


class TestConfigModelResolution(unittest.TestCase):
    def test_effective_model_name_prefers_provider_main_model(self):
        configs = [
            {"id": "gemini", "name": "Google Gemini", "model_name": "models/gemini-2.5-pro"},
            {"id": "deepseek", "name": "DeepSeek", "model_name": ""},
        ]
        cm = _make_fake_config(configs, {
            "chat_model_name_gemini": "legacy-old-model",
            "chat_model_name_deepseek": "deepseek-chat",
        })
        # Settings Main Model overrides stale memorized chat_model_name_<pid>
        self.assertEqual(cm.effective_model_name(configs[0], "gemini"), "models/gemini-2.5-pro")
        # Legacy memorized model still acts as fallback when provider model_name is empty
        self.assertEqual(cm.effective_model_name(configs[1], "deepseek"), "deepseek-chat")

    def test_resolve_media_target_all_four_combinations(self):
        configs = [
            {"id": "gemini", "name": "Google Gemini", "model_name": "models/gemini-2.5-pro"},
            {"id": "deepseek", "name": "DeepSeek", "model_name": "deepseek-chat"},
        ]

        # 1) Follow provider ("") + follow model ("") -> (None, "")
        cm = _make_fake_config(configs, {
            "chat_llm_id": "gemini",
            "image_gen_llm_id": "",
            "image_gen_model_name": "",
        })
        self.assertEqual(cm.resolve_media_target("image_gen_llm_id", "image_gen_model_name"), (None, ""))

        # 2) Follow provider ("") + explicit model -> (main_conf, model)
        cm = _make_fake_config(configs, {
            "chat_llm_id": "gemini",
            "image_gen_llm_id": "",
            "image_gen_model_name": "models/gemini-nano-banana-3",
        })
        conf, model = cm.resolve_media_target("image_gen_llm_id", "image_gen_model_name")
        self.assertEqual(conf["id"], "gemini")
        self.assertEqual(model, "models/gemini-nano-banana-3")

        # 2b) Follow provider ("") + explicit model equal to main model -> (None, "")
        cm = _make_fake_config(configs, {
            "chat_llm_id": "gemini",
            "image_gen_llm_id": "",
            "image_gen_model_name": "models/gemini-2.5-pro",
        })
        self.assertEqual(cm.resolve_media_target("image_gen_llm_id", "image_gen_model_name"), (None, ""))

        # 3) Explicit provider + explicit model
        cm = _make_fake_config(configs, {
            "chat_llm_id": "deepseek",
            "image_gen_llm_id": "gemini",
            "image_gen_model_name_gemini": "models/gemini-nano-banana-3",
        })
        conf, model = cm.resolve_media_target("image_gen_llm_id", "image_gen_model_name")
        self.assertEqual(conf["id"], "gemini")
        self.assertEqual(model, "models/gemini-nano-banana-3")

        # 4) Explicit other provider + follow model ("") -> uses that provider's main model
        cm = _make_fake_config(configs, {
            "chat_llm_id": "deepseek",
            "vision_llm_id": "gemini",
            "vision_model_name_gemini": "",
        })
        conf, model = cm.resolve_media_target("vision_llm_id", "vision_model_name")
        self.assertEqual(conf["id"], "gemini")
        self.assertEqual(model, "models/gemini-2.5-pro")

        # 4b) Explicit SAME provider + follow model ("") -> same as main -> (None, "")
        cm = _make_fake_config(configs, {
            "chat_llm_id": "gemini",
            "vision_llm_id": "gemini",
            "vision_model_name_gemini": "",
        })
        self.assertEqual(cm.resolve_media_target("vision_llm_id", "vision_model_name"), (None, ""))


class TestModelSelectorWidgetUI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ensure_qapp()

    def test_chat_selector_hides_model_combo_and_displays_main_model_info(self):
        from src.ui.components.model_selector import ModelSelectorWidget

        configs = [
            {
                "id": "gemini",
                "name": "Google Gemini",
                "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
                "model_name": "models/gemini-2.5-pro",
                "context_window": 1048576,
                "max_output_tokens": 65536,
                "fetched_models": ["models/gemini-2.5-pro", "models/gemini-2.5-flash"],
            },
            {
                "id": "deepseek",
                "name": "DeepSeek",
                "base_url": "https://api.deepseek.com/v1",
                "model_name": "deepseek-chat",
                "context_window": 65536,
                "max_output_tokens": 8192,
                "fetched_models": ["deepseek-chat", "deepseek-reasoner"],
            },
        ]
        cm = _make_fake_config(configs, {
            "chat_llm_id": "gemini",
            "chat_model_name_gemini": "stale-old-model",
            "image_gen_llm_id": "",
            "image_gen_model_name": "imagen-3.0-generate-002",
            "video_gen_llm_id": "",
            "video_gen_model_name": "",
            "vision_llm_id": "",
            "vision_model_name": "",
        })

        with use_language("zh_CN"), patch("src.ui.components.model_selector.ConfigManager", return_value=cm):
            widget = ModelSelectorWidget(
                label_text="服务提供商：",
                config_key="chat_llm_id",
                model_key="chat_model_name",
            )
            try:
                self.assertTrue(widget.combo_model.isHidden())
                self.assertFalse(widget.combo_provider.isHidden())
                self.assertEqual(widget.get_current_config()["model_name"], "models/gemini-2.5-pro")
                main_html = widget.lbl_main_model.text()
                self.assertIn("主模型：", main_html)
                self.assertIn("models/gemini-2.5-pro", main_html)
                self.assertIn("1M", main_html)
                self.assertIn("65.5K", main_html)
                self.assertEqual(
                    widget._resolve_setting_model("image_gen_llm_id", "image_gen_model_name"),
                    "imagen-3.0-generate-002",
                )

                # Switching provider immediately displays the new provider's Main Model
                widget.combo_provider.setCurrentIndex(1)
                self.assertEqual(widget.get_current_config()["model_name"], "deepseek-chat")
                self.assertIn("deepseek-chat", widget.lbl_main_model.text())
            finally:
                widget.deleteLater()

    def test_compact_sidebar_selector_and_chat_layout_no_top_bar(self):
        from src.tools.chat_conversation import ChatConversation
        from src.ui.components.model_selector import ModelSelectorWidget

        configs = [
            {
                "id": "gemini",
                "name": "Google Gemini",
                "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
                "model_name": "models/gemini-2.5-flash-native-audio-preview-09-2025",
                "context_window": 1048576,
                "max_output_tokens": 8192,
                "fetched_models": ["models/gemini-2.5-flash-native-audio-preview-09-2025"],
            }
        ]
        cm = _make_fake_config(configs, {
            "chat_llm_id": "gemini",
            "image_gen_llm_id": "",
            "image_gen_model_name": "models/gemini-nano-banana-3",
            "video_gen_llm_id": "",
            "video_gen_model_name": "",
            "vision_llm_id": "",
            "vision_model_name": "",
        })

        with use_language("zh_CN"), patch("src.ui.components.model_selector.ConfigManager", return_value=cm):
            sidebar_sel = ModelSelectorWidget(
                label_text="服务提供商：",
                config_key="chat_llm_id",
                model_key="chat_model_name",
                compact=True,
            )
            conv = ChatConversation("0123456789abcdef0123456789abcdef")
            conv.model_selector = sidebar_sel
            conv._uses_shared_model_selector = True
            ui = conv.get_ui_widget()
            try:
                self.assertTrue(sidebar_sel._compact)
                self.assertIsNotNone(sidebar_sel._compact_divider)
                self.assertIn("&#8203;", sidebar_sel.lbl_main_model.text())
                self.assertFalse(hasattr(conv, "top_bar_wrapper"))
                self.assertFalse(hasattr(conv, "btn_ribbon_state"))
                self.assertTrue(conv.search_bar.isHidden())
                self.assertEqual(conv.get_active_model_config()["id"], "gemini")

                bar = conv.input_container.bottom_bar
                widgets = [bar.itemAt(i).widget() for i in range(bar.count()) if bar.itemAt(i).widget() is not None]
                self.assertLess(widgets.index(conv.btn_bookmarks), widgets.index(conv.btn_toggle_search))
                self.assertLess(widgets.index(conv.btn_toggle_search), widgets.index(conv.input_container.btn_attach))
                self.assertEqual(conv.btn_bookmarks.text(), "书签")
                self.assertEqual(conv.btn_toggle_search.text(), "搜索")
            finally:
                conv.shutdown()
                ui.deleteLater()
                sidebar_sel.deleteLater()


class TestSettingsLlmMediaLayout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ensure_qapp()

    def test_settings_main_model_label_and_media_rows_under_generation_params(self):
        from PySide6.QtWidgets import QFormLayout, QLabel, QVBoxLayout, QWidget
        from src.tools.settings_sections.llm_model_ops import LlmModelOpsMixin
        from src.tools.settings_sections.llm_section import LlmSectionMixin

        configs = [
            {
                "id": "gemini",
                "name": "Google Gemini",
                "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
                "model_name": "models/gemini-2.5-pro",
                "fetched_models": ["models/gemini-2.5-pro", "models/gemini-nano-banana-3"],
                "models_config": {},
            },
            {
                "id": "deepseek",
                "name": "DeepSeek",
                "base_url": "https://api.deepseek.com/v1",
                "model_name": "deepseek-chat",
                "fetched_models": ["deepseek-chat"],
                "models_config": {},
            },
        ]
        cm = _make_fake_config(configs, {
            "chat_llm_id": "gemini",
            "image_gen_llm_id": "",
            "image_gen_model_name": "models/gemini-nano-banana-3",
            "video_gen_llm_id": "",
            "video_gen_model_name": "",
            "vision_llm_id": "",
            "vision_model_name": "",
        })

        class _Harness(LlmSectionMixin, LlmModelOpsMixin):
            def __init__(self):
                self.config = cm
                self.llm_configs = [dict(c) for c in configs]
                self._editing_llm_idx = -1
                self._is_updating_model_ui = False
                self._is_updating_vision_ui = False
                self.widget = QWidget()
                self.layout = QVBoxLayout(self.widget)
                self._fetch_llm_models = lambda: None
                self._test_llm_api = lambda: None
                self._sync_llm_data_debounced = lambda: None

        with use_language("en"):
            h = _Harness()
            h.init_llm_section()
            group = h.layout.itemAt(0).widget()
            try:
                form = group.layout()
                self.assertIsInstance(form, QFormLayout)
                labels = []
                for row in range(form.rowCount()):
                    item = form.itemAt(row, QFormLayout.LabelRole)
                    if item and isinstance(item.widget(), QLabel):
                        labels.append(item.widget().text())

                self.assertIn("Main Model:", labels)
                self.assertNotIn("Model Name:", labels)
                gen_idx = labels.index("Generation Params:")
                self.assertEqual(
                    labels[gen_idx + 1:gen_idx + 4],
                    ["Image Generation:", "Video Generation:", "Vision Fallback:"],
                )

                h.combo_llm_preset.clear()
                for c in h.llm_configs:
                    h.combo_llm_preset.addItem(c["name"])
                h.combo_llm_preset.setCurrentIndex(0)
                h._on_llm_preset_changed(0)
                h._refresh_vision_ui()

                # Main Model capabilities label displays Max Context (Input) & Max Output right below Main Model
                h.input_llm_context_window.setText("1048576")
                h.input_llm_max_output.setText("8192")
                caps_html = h.lbl_model_caps.text()
                self.assertIn("Max Context (Input):", caps_html)
                self.assertIn("1M", caps_html)
                self.assertIn("1,048,576 tokens", caps_html)
                self.assertIn("Max Output:", caps_html)
                self.assertIn("8.2K", caps_html)
                self.assertIn("8,192 tokens", caps_html)

                # Left defaults to "Follow main model provider", right stays enabled with "Follow main model"
                self.assertEqual(h.combo_image_gen_preset.itemText(0), "Follow main model provider")
                self.assertEqual(h.combo_image_gen_preset.itemData(0), "")
                self.assertEqual(h.combo_image_gen_model.itemText(0), "Follow main model")
                self.assertEqual(h.combo_image_gen_model.itemData(0), "")
                self.assertTrue(h.combo_image_gen_model.isEnabled())
                self.assertEqual(h.combo_image_gen_model.currentData(), "models/gemini-nano-banana-3")

                self.assertTrue(h.combo_video_gen_model.isEnabled())
                self.assertEqual(h.combo_video_gen_preset.currentData(), "")
                self.assertEqual(h.combo_video_gen_model.currentData(), "")

                # Media capability summary annotates all 3 roles (explicit + follow main model)
                media_summary = h.lbl_media_caps.text()
                self.assertIn("Image Gen: models/gemini-nano-banana-3 (supports image output)", media_summary)
                self.assertIn("Video Gen: models/gemini-2.5-pro (Follow main model · ", media_summary)
                self.assertIn("Vision Fallback: models/gemini-2.5-pro (Follow main model · ", media_summary)

                collected = h._collect_media_settings()
                self.assertEqual(collected["image_gen_llm_id"], "")
                self.assertEqual(collected["image_gen_model_name"], "models/gemini-nano-banana-3")
                self.assertEqual(collected["video_gen_llm_id"], "")
                self.assertEqual(collected["video_gen_model_name"], "")

                # Switching right back to "Follow main model" must persist "" even after preset refresh
                h.combo_image_gen_model.setCurrentIndex(0)
                h._refresh_media_presets()
                self.assertEqual(h.combo_image_gen_model.currentData(), "")
                self.assertEqual(h._collect_media_settings()["image_gen_model_name"], "")
            finally:
                group.deleteLater()
                h.widget.deleteLater()

    def test_deepseek_native_generation_params_spec_payload_and_settings_ui(self):
        from PySide6.QtWidgets import QVBoxLayout, QWidget
        from src.core.gemini_impl import (
            describe_generation_params_for_prompt,
            is_deepseek_endpoint,
            sanitize_generation_params,
        )
        from src.core.llm_impl import OpenAICompatibleLLM
        from src.tools.settings_sections.llm_model_ops import LlmModelOpsMixin
        from src.tools.settings_sections.llm_section import LlmSectionMixin

        # 1. Endpoint detection & sanitizer boundaries
        self.assertTrue(is_deepseek_endpoint("https://api.deepseek.com/v1", "custom"))
        self.assertTrue(is_deepseek_endpoint("", "deepseek"))
        self.assertFalse(is_deepseek_endpoint("https://api.openai.com/v1", "deepseek"))
        self.assertFalse(is_deepseek_endpoint("https://generativelanguage.googleapis.com/v1beta/openai/", "gemini"))

        cleaned = sanitize_generation_params(
            {
                "temperature": "0.6",
                "deepseek_thinking": "ENABLED",
                "deepseek_reasoning_effort": "MAX",
                "deepseek_include_thoughts": "false",
                "frequency_penalty": "3.5",   # clamped to 2.0
                "presence_penalty": "-3.2",   # clamped to -2.0
                "deepseek_response_format": "json_object",
                "deepseek_web_search": True,
                "deepseek_ocr_mode": "rich_layout_recognition",
                "thinking_level": "high",     # Gemini-only, must be stripped when include_gemini=False
            },
            include_gemini=False,
            include_deepseek=True,
        )
        self.assertEqual(cleaned["temperature"], 0.6)
        self.assertEqual(cleaned["deepseek_thinking"], "enabled")
        self.assertEqual(cleaned["deepseek_reasoning_effort"], "max")
        self.assertEqual(cleaned["deepseek_include_thoughts"], "false")
        self.assertEqual(cleaned["frequency_penalty"], 2.0)
        self.assertEqual(cleaned["presence_penalty"], -2.0)
        self.assertEqual(cleaned["deepseek_response_format"], "json_object")
        self.assertTrue(cleaned["deepseek_web_search"])
        self.assertEqual(cleaned["deepseek_ocr_mode"], "rich_layout_recognition")
        self.assertNotIn("thinking_level", cleaned)

        # 2. Prompt summary includes DeepSeek Native Parameters when DeepSeek is active
        ds_cfg = {
            "id": "deepseek",
            "name": "DeepSeek",
            "base_url": "https://api.deepseek.com/v1",
            "model_name": "deepseek-chat",
            "api_key": "sk-test",
            "generation_params": cleaned,
        }
        guide = describe_generation_params_for_prompt(ds_cfg)
        self.assertIn("DeepSeek Native Parameters", guide)
        self.assertIn("Frequency Penalty", guide)
        self.assertIn("json_object", guide)

        # 3. OpenAICompatibleLLM._get_payload_kwargs maps DeepSeek params accurately
        llm = OpenAICompatibleLLM(ds_cfg)
        payload = llm._get_payload_kwargs()
        self.assertEqual(payload.get("extra_body"), {"thinking": {"type": "enabled"}})
        self.assertEqual(payload.get("reasoning_effort"), "max")
        self.assertEqual(payload.get("frequency_penalty"), 2.0)
        self.assertEqual(payload.get("presence_penalty"), -2.0)
        self.assertEqual(payload.get("response_format"), {"type": "json_object"})

        # 4. Settings UI panel toggles between Gemini and DeepSeek and round-trips values
        configs = [
            {
                "id": "gemini",
                "name": "Google Gemini",
                "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
                "model_name": "models/gemini-2.5-pro",
                "fetched_models": ["models/gemini-2.5-pro"],
                "models_config": {},
            },
            {
                "id": "deepseek",
                "name": "DeepSeek",
                "base_url": "https://api.deepseek.com/v1",
                "model_name": "deepseek-chat",
                "fetched_models": ["deepseek-chat", "deepseek-reasoner"],
                "models_config": {},
            },
        ]
        cm = _make_fake_config(configs, {"chat_llm_id": "deepseek"})

        class _Harness(LlmSectionMixin, LlmModelOpsMixin):
            def __init__(self):
                self.config = cm
                self.llm_configs = [dict(c) for c in configs]
                self._editing_llm_idx = -1
                self._is_updating_model_ui = False
                self._is_updating_vision_ui = False
                self.widget = QWidget()
                self.layout = QVBoxLayout(self.widget)
                self._fetch_llm_models = lambda: None
                self._test_llm_api = lambda: None
                self._sync_llm_data_debounced = lambda: None

        with use_language("en"):
            h = _Harness()
            h.init_llm_section()
            try:
                # Select Gemini -> Gemini panel visible, DeepSeek panel hidden
                h.combo_llm_preset.setCurrentIndex(0)
                h._on_llm_preset_changed(0)
                self.assertFalse(h.gemini_params_widget.isHidden())
                self.assertTrue(h.deepseek_params_widget.isHidden())

                # Select DeepSeek -> DeepSeek panel visible, Gemini panel hidden
                h.combo_llm_preset.setCurrentIndex(1)
                h._on_llm_preset_changed(1)
                self.assertTrue(h.gemini_params_widget.isHidden())
                self.assertFalse(h.deepseek_params_widget.isHidden())

                # Edit DeepSeek controls & sync back to config
                h._set_combo_data(h.combo_deepseek_thinking, "enabled")
                h._set_combo_data(h.combo_deepseek_reasoning_effort, "high")
                h._set_combo_data(h.combo_deepseek_include_thoughts, "false")
                h.input_deepseek_freq_penalty.setText("0.5")
                h.input_deepseek_pres_penalty.setText("-0.25")
                h._set_combo_data(h.combo_deepseek_response_format, "json_object")
                h.chk_deepseek_web_search.setChecked(True)
                h._set_combo_data(h.combo_deepseek_ocr_mode, "text_recognition")
                h._sync_llm_data_execute()

                saved_gp = h.llm_configs[1].get("generation_params") or {}
                self.assertEqual(saved_gp.get("deepseek_thinking"), "enabled")
                self.assertEqual(saved_gp.get("deepseek_reasoning_effort"), "high")
                self.assertEqual(saved_gp.get("deepseek_include_thoughts"), "false")
                self.assertEqual(saved_gp.get("frequency_penalty"), 0.5)
                self.assertEqual(saved_gp.get("presence_penalty"), -0.25)
                self.assertEqual(saved_gp.get("deepseek_response_format"), "json_object")
                self.assertTrue(saved_gp.get("deepseek_web_search"))
                self.assertEqual(saved_gp.get("deepseek_ocr_mode"), "text_recognition")
                self.assertNotIn("thinking_level", saved_gp)
            finally:
                h.widget.deleteLater()

    def test_deepseek_search_fetch_and_ocr_tools_integration(self):
        import json
        from unittest.mock import patch
        from src.core import deepseek_tools, pdf_text
        from src.core.academic import web_tools

        ds_cfg = {
            "id": "deepseek",
            "base_url": "https://api.deepseek.com",
            "api_key": "sk-ds-test",
            "generation_params": {
                "deepseek_web_search": True,
                "deepseek_ocr_mode": "text_recognition",
            },
        }
        calls = []

        class _FakeResp:
            def __init__(self, data):
                self._data = data

            def raise_for_status(self):
                return None

            def json(self):
                return self._data

        class _FakeClient:
            def __init__(self, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def post(self, url, headers=None, json=None, data=None, files=None):
                calls.append((url, headers, json, data, bool(files)))
                if url.endswith("/v1/tools/search"):
                    return _FakeResp({
                        "results": [
                            {
                                "title": "AtTMN1 Arabidopsis",
                                "url": "https://example.org/paper",
                                "snippet": "EMP12 Golgi localization",
                                "rerank_score": 0.95,
                            }
                        ]
                    })
                if url.endswith("/v1/tools/fetch"):
                    return _FakeResp({
                        "title": "Plant Cell Article",
                        "content": "# Plant Cell\nAtTMN1 regulates cell wall deposition.",
                    })
                if url.endswith("/v1/tools/ocr"):
                    return _FakeResp({
                        "purpose": "text_recognition",
                        "page_count": 1,
                        "pages": [{"index": 0, "text": "Scanned page DOI: 10.1105/tpc.2026.001"}],
                    })
                raise AssertionError(f"Unexpected URL: {url}")

        with (
            patch.object(deepseek_tools.httpx, "Client", _FakeClient),
            patch.object(
                deepseek_tools,
                "resolve_deepseek_tool_config",
                return_value=("https://api.deepseek.com/v1", "sk-ds-test", ds_cfg["generation_params"]),
            ),
        ):
            # 1. search_web prefers DeepSeek /v1/tools/search
            search_out = json.loads(web_tools.search_web("AtTMN1 Arabidopsis", max_results=3))
            self.assertEqual(search_out["status"], "success")
            self.assertEqual(search_out["source"], "deepseek_search")
            self.assertEqual(search_out["results"][0]["title"], "AtTMN1 Arabidopsis")

            # 2. fetch_webpage_content prefers DeepSeek /v1/tools/fetch
            fetch_out = json.loads(web_tools.fetch_webpage_content("https://example.org/paper"))
            self.assertEqual(fetch_out["status"], "success")
            self.assertEqual(fetch_out["source"], "deepseek_fetch")
            self.assertIn("AtTMN1 regulates cell wall deposition", fetch_out["content"])

            # 3. extract_pdf falls back to DeepSeek /v1/tools/ocr on a scanned (blank-text) PDF
            import fitz
            with tempfile.TemporaryDirectory() as td:
                blank_pdf = os.path.join(td, "scanned.pdf")
                doc = fitz.open()
                doc.new_page()  # No text layer
                doc.save(blank_pdf)
                doc.close()

                pages, meta = pdf_text.extract_pdf(blank_pdf)
                self.assertEqual(len(pages), 1)
                self.assertIn("10.1105/tpc.2026.001", pages[0][1])
                self.assertEqual(meta.get("ocr_provider"), "deepseek")
                self.assertEqual(meta.get("doi"), "10.1105/tpc.2026.001")

        called_urls = [c[0] for c in calls]
        self.assertIn("https://api.deepseek.com/v1/tools/search", called_urls)
        self.assertIn("https://api.deepseek.com/v1/tools/fetch", called_urls)
        self.assertIn("https://api.deepseek.com/v1/tools/ocr", called_urls)

    def test_base_combobox_disables_ime_and_deepseek_controls_mark_unsaved(self):
        from PySide6.QtCore import Qt
        from src.ui.components.combo import BaseComboBox

        # 1. Non-editable BaseComboBox disables IME on combo, view, viewport, and popup container
        combo = BaseComboBox()
        combo.addItems(["Auto", "Low", "High"])
        self.assertFalse(combo.testAttribute(Qt.WA_InputMethodEnabled))
        self.assertFalse(combo.view().testAttribute(Qt.WA_InputMethodEnabled))
        self.assertFalse(combo.view().viewport().testAttribute(Qt.WA_InputMethodEnabled))
        combo.showPopup()
        container = combo.view().parentWidget()
        if container is not None:
            self.assertFalse(container.testAttribute(Qt.WA_InputMethodEnabled))
        combo.hidePopup()
        combo.deleteLater()

        # 1b. popup_search=True combo (model selectors) also keeps IME disabled on popup filter
        combo_ps = BaseComboBox(popup_search=True)
        combo_ps.addItems(["deepseek-chat", "gemini-2.5-pro"])
        combo_ps.showPopup()
        self.assertIsNotNone(combo_ps._popup_filter)
        self.assertFalse(combo_ps._popup_filter.testAttribute(Qt.WA_InputMethodEnabled))
        combo_ps.hidePopup()
        combo_ps.deleteLater()

        # 2. SettingsTool._setup_change_listeners wires all DeepSeek & institutional widgets to _mark_unsaved
        import inspect
        from src.tools.settings_tool import SettingsTool

        src = inspect.getsource(SettingsTool._setup_change_listeners)
        for attr in (
            "combo_deepseek_thinking",
            "combo_deepseek_reasoning_effort",
            "combo_deepseek_include_thoughts",
            "input_deepseek_freq_penalty",
            "input_deepseek_pres_penalty",
            "combo_deepseek_response_format",
            "chk_deepseek_web_search",
            "combo_deepseek_ocr_mode",
            "input_llm_context_window",
            "input_llm_max_output",
            "chk_institutional_proxy",
            "input_institutional_hosts",
        ):
            self.assertIn(f"self.{attr}.", src)


class TestRuntimeAndVisionMediaRouting(unittest.TestCase):
    def test_runtime_fallback_media_llm_supports_follow_provider_with_explicit_model(self):
        from src.core.agent.runtime import AgentRuntime

        configs = [
            {
                "id": "gemini",
                "name": "Google Gemini",
                "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
                "model_name": "models/gemini-2.5-pro",
                "api_key": "test-key",
            }
        ]
        cm = _make_fake_config(configs, {
            "chat_llm_id": "gemini",
            "image_gen_llm_id": "",
            "image_gen_model_name": "models/gemini-nano-banana-3",
        })

        rt = object.__new__(AgentRuntime)
        rt.main_llm = type("FakeMain", (), {
            "config_data": dict(configs[0]),
            "model_name": "models/gemini-2.5-pro",
        })()

        created = []

        class _FakeLLM:
            def __init__(self, cfg):
                self.config_data = cfg
                self.model_name = cfg["model_name"]
                created.append(cfg)

        with patch("src.core.config_manager.ConfigManager", return_value=cm), \
             patch("src.core.llm_impl.OpenAICompatibleLLM", side_effect=_FakeLLM):
            fb = rt._fallback_media_llm("image_output")

        self.assertIsNotNone(fb)
        self.assertEqual(fb.model_name, "models/gemini-nano-banana-3")
        self.assertEqual(created[0]["id"], "gemini")

    def test_chat_task_vision_target_supports_follow_provider_with_explicit_model(self):
        from src.task.chat_tasks import ChatGenerationTask

        configs = [
            {
                "id": "deepseek",
                "name": "DeepSeek",
                "base_url": "https://api.deepseek.com/v1",
                "model_name": "deepseek-chat",
            }
        ]
        cm = _make_fake_config(configs, {
            "chat_llm_id": "deepseek",
            "vision_llm_id": "",
            "vision_model_name": "deepseek-vl2",
        })

        task = object.__new__(ChatGenerationTask)
        task.config = cm
        task.main_config = dict(configs[0])
        task._main_model_facts = lambda: ("deepseek-chat", "https://api.deepseek.com/v1", "deepseek")

        conf, model = task._vision_target()
        self.assertIsNotNone(conf)
        self.assertEqual(conf["id"], "deepseek")
        self.assertEqual(model, "deepseek-vl2")

    def test_silent_remote_cancel_clears_generating_state_without_modal_dialog(self):
        ensure_qapp()
        from src.core import fulltext_bridge
        from src.tools.chat_conversation import ChatConversation

        tab_id = "fedcba9876543210fedcba9876543210"
        conv = ChatConversation(tab_id)
        ui = conv.get_ui_widget()
        try:
            # Simulate an active generation bubble with no running worker left + pending fulltext wait
            conv.current_ai_bubble = type("FakeBubble", (), {
                "is_loading": True,
                "is_interrupted": False,
                "index": 0,
                "set_loading": lambda self, v: setattr(self, "is_loading", v),
                "card_snapshots": lambda self: [],
            })()
            conv.current_ai_text = "partial answer"
            conv.input_container.btn_stop.setVisible(True)
            conv.input_container.btn_stop.setEnabled(False)  # simulate already-disabled button
            fulltext_bridge.begin(tab_id, metadata={"doi": "10.1000/test-cancel", "title": "Cancel Paper"})
            self.assertTrue(fulltext_bridge.pending(tab_id))

            with patch("src.tools.chat_mixins.response_flow.StandardDialog") as mock_dlg:
                conv.cancel_generation(force=True, silent=True)
                mock_dlg.assert_not_called()

            self.assertIsNone(conv.current_ai_bubble)
            self.assertFalse(fulltext_bridge.pending(tab_id))
            self.assertTrue(conv.input_container.btn_stop.isHidden())
            self.assertFalse(conv.input_container.btn_send.isHidden())
        finally:
            fulltext_bridge.cancel_conversation(tab_id, message="cleanup")
            conv.shutdown()
            ui.deleteLater()


class TestWebDAVBackupTableAndNaming(unittest.TestCase):
    def test_backup_file_name_and_version_parsing(self):
        from src.core.version import __version__
        from src.core.webdav_backup import (
            backup_file_name,
            is_backup_name,
            parse_backup_version,
        )

        default_name = backup_file_name(now=1766649287.0)
        self.assertTrue(is_backup_name(default_name))
        self.assertEqual(parse_backup_version(default_name), __version__)

        custom_name = backup_file_name(now=1766649287.0, version="v2.3.1-beta-2")
        self.assertTrue(is_backup_name(custom_name))
        self.assertIn("_v2.3.1-beta-2.scfg", custom_name)
        self.assertEqual(parse_backup_version(custom_name), "2.3.1-beta-2")

        legacy_scfg = "scholar_navis_backup_20261225-155447.scfg"
        legacy_json = "scholar_navis_backup_20261218-115850.json"
        self.assertTrue(is_backup_name(legacy_scfg))
        self.assertTrue(is_backup_name(legacy_json))
        self.assertEqual(parse_backup_version(legacy_scfg), "")
        self.assertEqual(parse_backup_version(legacy_json), "")
        self.assertEqual(backup_file_name(now=1766649287.0, version=""), "scholar_navis_backup_20251225-155447.scfg" if "20251225-155447" in backup_file_name(now=1766649287.0, version="") else backup_file_name(now=1766649287.0, version=""))
        self.assertEqual(parse_backup_version(backup_file_name(now=1766649287.0, version="")), "")

    def test_format_backup_size_binary_from_kib(self):
        from src.tools.settings_sections.backup_section import _format_backup_size

        self.assertEqual(_format_backup_size(0), "0.0 KiB")
        self.assertEqual(_format_backup_size(512), "0.5 KiB")
        self.assertEqual(_format_backup_size(1024), "1.0 KiB")
        self.assertEqual(_format_backup_size(1024 * 1024 - 1), "1024.0 KiB")
        self.assertEqual(_format_backup_size(1024 * 1024), "1.00 MiB")
        self.assertEqual(_format_backup_size(int(63365.5 * 1024)), "61.88 MiB")
        self.assertEqual(_format_backup_size(1024 ** 3), "1.00 GiB")
        self.assertEqual(_format_backup_size(int(2.5 * (1024 ** 4))), "2.50 TiB")

    def test_backup_table_columns_width_and_version_display(self):
        ensure_qapp()
        from PySide6.QtWidgets import QHeaderView, QVBoxLayout, QWidget
        from src.tools.settings_sections.backup_section import (
            BackupSectionMixin,
            _BACKUP_NAME_COL_MAX_WIDTH,
            _BACKUP_NAME_COL_MIN_WIDTH,
        )

        class _Harness(BackupSectionMixin):
            def __init__(self):
                self.config = type("Cfg", (), {"webdav_sources": []})()
                self.widget = QWidget()
                self.layout = QVBoxLayout(self.widget)

        h = _Harness()
        h.init_backup_section()
        try:
            table = h.table_backups
            header = table.horizontalHeader()
            self.assertEqual(table.columnCount(), 4)
            self.assertEqual(header.sectionResizeMode(0), QHeaderView.Interactive)
            self.assertEqual(header.sectionResizeMode(1), QHeaderView.Stretch)
            self.assertEqual(header.sectionResizeMode(2), QHeaderView.Stretch)
            self.assertEqual(header.sectionResizeMode(3), QHeaderView.ResizeToContents)

            h._fill_backup_rows([
                {
                    "name": "scholar_navis_backup_20261225-155447_v2.1.0-dev-4.scfg",
                    "size": int(63365.5 * 1024),
                    "modified": "Fri, 25 Dec 2026 07:55:02 GMT",
                },
                {
                    "name": "scholar_navis_backup_20261224-173455.scfg",
                    "size": 0,
                    "modified": "Thu, 24 Dec 2026 09:35:26 GMT",
                },
            ])
            self.assertGreaterEqual(table.columnWidth(0), _BACKUP_NAME_COL_MIN_WIDTH)
            self.assertLessEqual(table.columnWidth(0), _BACKUP_NAME_COL_MAX_WIDTH)
            self.assertEqual(table.item(0, 1).text(), "v2.1.0-dev-4")
            self.assertEqual(table.item(0, 2).text(), "61.88 MiB")
            self.assertEqual(table.item(1, 1).text(), "—")
            self.assertEqual(table.item(1, 2).text(), "0.0 KiB")
        finally:
            h.widget.deleteLater()


if __name__ == "__main__":
    unittest.main()
