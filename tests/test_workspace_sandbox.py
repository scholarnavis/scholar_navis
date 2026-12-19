"""Tests for sandboxed conversation workspace files and artifact references."""

import os
import tempfile
import unittest
from unittest.mock import patch

from src.core import workspace_files, workspace_refs


class TestWorkspaceSandbox(unittest.TestCase):
    def test_outputs_and_scratch_isolation_and_uri(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(workspace_files, "BASE_DIR", tmp):
                out_res = workspace_files.write_file(
                    "reports/summary.md",
                    "# Result\nOK\n",
                    scope="output",
                    tab_name="生物信息 分析",
                )
                self.assertEqual(out_res["status"], "success")
                self.assertEqual(out_res["scope"], "output")
                self.assertIn("markdown_link", out_res)
                self.assertTrue(out_res["file_uri"].startswith("file://"))
                self.assertTrue(os.path.isfile(out_res["local_path"]))
                self.assertIn(os.path.join(tmp, "scholar_workspace", "outputs"), out_res["local_path"])
                self.assertIn("生物信息 分析", out_res["local_path"])

                scr_res = workspace_files.write_file(
                    "notes/draft.txt",
                    "step1",
                    scope="scratch",
                    tab_name="生物信息 分析",
                )
                self.assertEqual(scr_res["scope"], "scratch")
                self.assertNotIn("markdown_link", scr_res)
                self.assertIn(os.path.join(tmp, "scholar_workspace", "scratch"), scr_res["local_path"])

                read_back = workspace_files.read_file(
                    "reports/summary.md",
                    scope="output",
                    tab_name="生物信息 分析",
                )
                self.assertEqual(read_back["status"], "success")
                self.assertIn("# Result", read_back["content"])

                listed = workspace_files.list_files(scope="output", tab_name="生物信息 分析")
                out_files = listed["files"]["output"]
                self.assertEqual(len(out_files), 1)
                self.assertEqual(out_files[0]["relative_path"], "reports/summary.md")

    def test_sandbox_blocks_traversal_absolute_and_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            outside = os.path.join(tmp, "outside.txt")
            with open(outside, "w", encoding="utf-8") as f:
                f.write("secret")

            with patch.object(workspace_files, "BASE_DIR", tmp):
                for bad_path in (
                    "",
                    "/etc/passwd",
                    "../escape.txt",
                    "a/../../escape.txt",
                    "C:\\temp\\bad.txt",
                    "\\\\server\\share\\x.txt",
                    "sub/CON.txt",
                ):
                    with self.assertRaises(workspace_files.SandboxViolationError, msg=bad_path):
                        workspace_files.write_file(bad_path, "x", scope="output", tab_name="tab1")

                t_root, _, _ = workspace_files.resolve_sandbox_path(
                    "output", "probe.txt", tab_name="tab1"
                )
                os.makedirs(t_root, exist_ok=True)
                sym_path = os.path.join(t_root, "link.txt")
                if hasattr(os, "symlink"):
                    os.symlink(outside, sym_path)
                    with self.assertRaises(workspace_files.SandboxViolationError):
                        workspace_files.write_file("link.txt", "overwrite", scope="output", tab_name="tab1")

    def test_workspace_refs_only_collects_outputs_not_scratch(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(workspace_files, "BASE_DIR", tmp), \
                 patch.object(workspace_refs, "BASE_DIR", tmp):
                out_res = workspace_files.write_file("final.csv", "a,b\n1,2\n", scope="output", tab_name="t")
                scr_res = workspace_files.write_file("tmp.txt", "scratch", scope="scratch", tab_name="t")
                text = f"See {out_res['markdown_link']} and {scr_res['local_path']}"
                found = workspace_refs.artifacts_in_text(text)
                self.assertEqual(found, [os.path.abspath(out_res["local_path"])])

    def test_csv_append_import_deduplicates_header_for_paginated_tables(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(workspace_files, "BASE_DIR", tmp):
                page1 = b"Species,GeneID,Trait\nRice,Os01g01,fertility\nRice,Os02g02,yield\n"
                page2 = b"Species,GeneID,Trait\nMaize,Zm01,grain number\n"

                res1 = workspace_files.import_file(
                    "page_table_1.csv", page1, scope="scratch", mode="overwrite", tab_name="gwas"
                )
                self.assertEqual(res1["line_count"], 3)

                res2 = workspace_files.import_file(
                    "page_table_1.csv", page2, scope="scratch", mode="append", tab_name="gwas"
                )
                self.assertEqual(res2["mode"], "append")
                self.assertEqual(res2["line_count"], 4)

                with open(res2["local_path"], "r", encoding="utf-8") as f:
                    lines = [ln.strip() for ln in f.read().splitlines() if ln.strip()]
                self.assertEqual(
                    lines,
                    [
                        "Species,GeneID,Trait",
                        "Rice,Os01g01,fertility",
                        "Rice,Os02g02,yield",
                        "Maize,Zm01,grain number",
                    ],
                )

    def test_resolve_open_target_enforces_sandbox_and_allows_output_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            outside = os.path.join(tmp, "outside.txt")
            with open(outside, "w", encoding="utf-8") as f:
                f.write("nope")

            with patch.object(workspace_files, "BASE_DIR", tmp):
                written = workspace_files.write_file(
                    "result.csv", "a,b\n1,2\n", scope="output", tab_name="tabA"
                )
                self.assertIn("folder_uri", written)
                self.assertIn("folder_markdown_link", written)

                # Folder target (empty relative_path)
                folder_path, is_dir = workspace_files.resolve_open_target(
                    "output", "", tab_name="tabA"
                )
                self.assertTrue(is_dir)
                self.assertTrue(os.path.isdir(folder_path))

                # File target by relative_path (including optional outputs/ prefix)
                file_path, is_dir_file = workspace_files.resolve_open_target(
                    "output", "outputs/result.csv", tab_name="tabA"
                )
                self.assertFalse(is_dir_file)
                self.assertEqual(os.path.abspath(file_path), os.path.abspath(written["local_path"]))

                # File target by file:// URI inside workspace
                uri_path, _ = workspace_files.resolve_open_target(
                    file_uri=written["file_uri"]
                )
                self.assertEqual(os.path.abspath(uri_path), os.path.abspath(written["local_path"]))

                # Reject file:// URI outside workspace
                outside_uri = workspace_files.file_uri_for(outside)
                with self.assertRaises(workspace_files.SandboxViolationError):
                    workspace_files.resolve_open_target(file_uri=outside_uri)

    def test_agent_runtime_outputs_footer_and_web_guide_localized_ui_labels(self):
        from src.core.agent.runtime import AgentRuntime
        from src.core.web_guide_sync import build_web_guide_instruction

        rt = AgentRuntime.__new__(AgentRuntime)
        rt.current_query = "请整理趋同基因表并保存到输出目录"
        rt._turn_workspace_outputs = [
            {
                "relative_path": "convergent.csv",
                "file_uri": "file:///tmp/scholar_workspace/outputs/t/convergent.csv",
                "folder_uri": "file:///tmp/scholar_workspace/outputs/t",
                "tab_folder": "t",
            }
        ]
        footer_zh = rt._build_workspace_outputs_footer("已完成分析。")
        self.assertIn("[convergent.csv](file:///tmp/scholar_workspace/outputs/t/convergent.csv)", footer_zh)
        self.assertIn("[打开输出目录](file:///tmp/scholar_workspace/outputs/t)", footer_zh)

        rt.current_query = "Export convergent genes to CSV"
        footer_en = rt._build_workspace_outputs_footer("Done.")
        self.assertIn("[Open Output Folder](file:///tmp/scholar_workspace/outputs/t)", footer_en)

        # Localized extension UI instructions
        zh_inst = build_web_guide_instruction(use_tools=True, language="zh")
        en_inst = build_web_guide_instruction(use_tools=True, language="en")
        self.assertIn("页面资源与工作区", zh_inst)
        self.assertIn("导入全部页", zh_inst)
        self.assertIn("Page Resources & Workspace", en_inst)
        self.assertIn("Import All Pages", en_inst)

    def test_zero_token_direct_file_display_for_markdown_and_code(self):
        import json
        from src.core.agent.runtime import AgentRuntime
        from src.core.agent.tool_pool import build_tool_pool

        pool = build_tool_pool(
            None, None, use_academic=False, academic_tags=[], use_external=False, external_names=[]
        )
        self.assertTrue(pool.has("display_workspace_file"))

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(workspace_files, "BASE_DIR", tmp):
                rt = AgentRuntime.__new__(AgentRuntime)
                rt.conversation_id = "e" * 32
                rt.tab_name = "DirectDisplayTab"
                rt._turn_workspace_outputs = []
                rt._turn_displayed_blocks = []
                rt._record_provenance = lambda *a, **k: None
                rt.current_query = "写一份 Markdown 报告并在对话中展示"

                emitted = []

                # 1) write_workspace_file(..., display_in_chat=True) injects Markdown straight to UI
                md_body = "# 趋同基因分析报告\n\n| 基因 | 性状 |\n|---|---|\n| Os01g01 | 结实率 |\n"
                raw_res = rt._handle_write_workspace_file(
                    {
                        "relative_path": "report.md",
                        "content": md_body,
                        "scope": "output",
                        "display_in_chat": True,
                    },
                    emit_token=emitted.append,
                )
                res = json.loads(raw_res)
                self.assertEqual(res["status"], "success")
                self.assertTrue(res["displayed_in_chat"])
                # Tool return to LLM must NOT echo the Markdown body back into context
                self.assertNotIn("趋同基因分析报告", raw_res)
                self.assertIn("Do NOT repeat", res["note"])
                # Emitted directly to user chat bubble
                joined = "".join(emitted)
                self.assertIn("# 趋同基因分析报告", joined)
                self.assertIn("[report.md](file://", joined)

                # 2) display_workspace_file reads an existing file from disk with zero LLM body echo
                workspace_files.write_file(
                    "py_summary.md",
                    "## Python Output\n\n- Total genes: 160\n",
                    scope="output",
                    tab_name="DirectDisplayTab",
                )
                emitted2 = []
                raw_disp = rt._handle_display_workspace_file(
                    {"relative_path": "py_summary.md", "scope": "output"},
                    emit_token=emitted2.append,
                )
                disp = json.loads(raw_disp)
                self.assertEqual(disp["status"], "success")
                self.assertTrue(disp["displayed_in_chat"])
                self.assertNotIn("Total genes: 160", raw_disp)
                self.assertIn("Total genes: 160", "".join(emitted2))

                # 3) Non-Markdown file gets wrapped cleanly in a fenced code block
                workspace_files.write_file(
                    "top.csv",
                    "Gene,Score\nOs01g01,9.8\n",
                    scope="output",
                    tab_name="DirectDisplayTab",
                )
                emitted3 = []
                rt._handle_display_workspace_file(
                    {"relative_path": "top.csv", "scope": "output"},
                    emit_token=emitted3.append,
                )
                self.assertIn("```csv\nGene,Score", "".join(emitted3))

                # 4) If evidence-retry clears rendered_text, footer preserves displayed blocks
                recovered = rt._build_workspace_outputs_footer("")
                self.assertIn("# 趋同基因分析报告", recovered)

    def test_edit_workspace_file_supports_edits_and_unified_diff_atomically(self):
        import json
        from src.core.agent.runtime import AgentRuntime
        from src.core.agent.tool_pool import ALWAYS_TOOL_KEYS

        self.assertIn("edit_workspace_file", ALWAYS_TOOL_KEYS)

        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch.object(workspace_files, "BASE_DIR", tmp),
                patch("src.core.BASE_DIR", tmp),
            ):
                orig = (
                    "# Experiment Protocol\n\n"
                    "Sample size: 24 plants.\n"
                    "Camera axis: parallel to blue light.\n"
                    "Endpoint: day 14.\n"
                )
                workspace_files.write_file(
                    "protocol.md",
                    orig,
                    scope="output",
                    tab_name="DiffEditTab",
                    conversation_id="diff-edit-tab",
                )

                # 1) Targeted search/replace edits
                r1 = workspace_files.edit_file(
                    "protocol.md",
                    edits=[
                        {
                            "old_text": "Sample size: 24 plants.",
                            "new_text": "Sample size: 98 plants (P0a=68, P0b=30).",
                        }
                    ],
                    scope="output",
                    tab_name="DiffEditTab",
                    conversation_id="diff-edit-tab",
                )
                self.assertEqual(r1["status"], "success")
                self.assertEqual(r1["edits_applied"], 1)
                after1 = workspace_files.read_file(
                    "protocol.md", scope="output", tab_name="DiffEditTab"
                )["content"]
                self.assertIn("98 plants (P0a=68, P0b=30)", after1)
                self.assertIn("Camera axis: parallel to blue light.", after1)

                # 2) Unified diff patch via AgentRuntime._handle_edit_workspace_file
                rt = AgentRuntime(
                    main_llm=None,
                    skill_manager=None,
                    mcp_manager=None,
                    planner=None,
                    tab_name="DiffEditTab",
                    conversation_id="diff-edit-tab",
                )
                diff_patch = (
                    "--- a/protocol.md\n"
                    "+++ b/protocol.md\n"
                    "@@ -3,3 +3,4 @@\n"
                    " Sample size: 98 plants (P0a=68, P0b=30).\n"
                    "-Camera axis: parallel to blue light.\n"
                    "+Camera axis: 90 degrees orthogonal to blue light.\n"
                    "+Added 940 nm IR backlight.\n"
                    " Endpoint: day 14.\n"
                )
                raw_res = rt._handle_edit_workspace_file(
                    {"relative_path": "protocol.md", "unified_diff": diff_patch, "scope": "output"}
                )
                res = json.loads(raw_res)
                self.assertEqual(res["status"], "success")
                self.assertEqual(res["lines_added"], 2)
                self.assertEqual(res["lines_removed"], 1)
                # Tool response must stay compact and NOT echo the entire document back
                self.assertNotIn("Experiment Protocol", raw_res)

                after2 = workspace_files.read_file(
                    "protocol.md", scope="output", tab_name="DiffEditTab"
                )["content"]
                self.assertIn("90 degrees orthogonal to blue light.", after2)
                self.assertIn("Added 940 nm IR backlight.", after2)
                self.assertNotIn("parallel to blue light.", after2)

                # 3) Atomic failure: non-matching edit must preserve file unchanged
                raw_fail = rt._handle_edit_workspace_file(
                    {
                        "relative_path": "protocol.md",
                        "edits": [{"old_text": "NONEXISTENT TEXT", "new_text": "X"}],
                        "scope": "output",
                    }
                )
                self.assertEqual(json.loads(raw_fail)["status"], "error")
                after3 = workspace_files.read_file(
                    "protocol.md", scope="output", tab_name="DiffEditTab"
                )["content"]
                self.assertEqual(after3, after2)


if __name__ == "__main__":
    unittest.main()
