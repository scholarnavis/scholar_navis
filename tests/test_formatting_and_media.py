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


if __name__ == "__main__":
    unittest.main()
