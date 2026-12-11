"""Tests for atomic safe_io, chat_store, and .schat archive round-trip."""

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


if __name__ == "__main__":
    unittest.main()
