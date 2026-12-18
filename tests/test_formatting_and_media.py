"""Tests for TextFormatter response rendering, tool pool assembly, and media metadata."""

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


if __name__ == "__main__":
    unittest.main()
