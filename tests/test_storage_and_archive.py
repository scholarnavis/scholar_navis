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


if __name__ == "__main__":
    unittest.main()
