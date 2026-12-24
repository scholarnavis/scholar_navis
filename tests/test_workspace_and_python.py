"""Consolidated workspace & Python sandbox tests: sandbox isolation and Python execution/plotting pipeline."""


from __future__ import annotations


# ============================================================================
# Merged from test_workspace_sandbox.py
# ============================================================================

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


# ============================================================================
# Merged from test_workspace_python_pipeline.py
# ============================================================================

import base64
import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from src.api import api_server
from src.api.gui_chat_bridge import GuiChatBridge
from src.core import chat_assets, chat_session, python_sandbox, workspace_files
from src.core.agent.runtime import AgentRuntime
from src.core.agent.tool_pool import ALWAYS_TOOL_KEYS, build_tool_pool
from src.core.web_guide_sync import (
    append_imported_file_to_web_context,
    build_web_guide_instruction,
    format_web_context_for_prompt,
    merge_web_context_preserving_imports,
)


class TestWorkspacePythonPipeline(unittest.TestCase):
    def test_sniff_data_preview_and_import_file_sandbox(self):
        csv_sniff = workspace_files.sniff_data_preview(
            b"gene,log2fc,pval\nGhMYB25,2.41,0.001\n",
            "deg_table.csv",
        )
        self.assertEqual(csv_sniff["format"], "csv")
        self.assertTrue(csv_sniff["is_text"])
        self.assertEqual(csv_sniff["line_count"], 2)
        self.assertIn("GhMYB25", csv_sniff["preview"])

        fasta_sniff = workspace_files.sniff_data_preview(b">seq1\nATCGATCG\n", "unknown.txt")
        self.assertEqual(fasta_sniff["format"], "fasta")
        plain_sniff = workspace_files.sniff_data_preview(b"hello\nworld\n", "note.txt")
        self.assertEqual(plain_sniff["format"], "text")

        bin_sniff = workspace_files.sniff_data_preview(b"\x00\x01\x02\x03", "blob.bin")
        self.assertFalse(bin_sniff["is_text"])
        self.assertEqual(bin_sniff["format"], "binary")

        with tempfile.TemporaryDirectory() as tmp:
            outside = os.path.join(tmp, "outside.txt")
            with open(outside, "w", encoding="utf-8") as f:
                f.write("secret")

            with mock.patch.object(workspace_files, "BASE_DIR", tmp):
                saved = workspace_files.import_file(
                    "dir/weird:name?.csv",
                    b"id,val\nA,10\nB,25\n",
                    source_url="https://example.org/data.csv",
                    content_type="text/csv",
                    tab_name="CottonGen",
                    conversation_id="tab-1",
                )
                self.assertEqual(saved["status"], "success")
                self.assertEqual(saved["scope"], "scratch")
                self.assertTrue(saved["relative_path"].startswith("inputs/"))
                self.assertEqual(saved["format"], "csv")
                self.assertEqual(saved["line_count"], 3)
                self.assertTrue(os.path.isfile(saved["local_path"]))

                for bad_name in ("../escape.csv", "a/../../b.txt"):
                    with self.assertRaises(workspace_files.SandboxViolationError):
                        workspace_files.import_file(bad_name, b"abc", tab_name="CottonGen", conversation_id="tab-1")

                with self.assertRaises(workspace_files.SandboxViolationError):
                    workspace_files.import_file("empty.csv", b"", tab_name="CottonGen", conversation_id="tab-1")

                with mock.patch.object(workspace_files, "MAX_FILE_BYTES", 8):
                    with self.assertRaises(workspace_files.SandboxViolationError):
                        workspace_files.import_file("big.csv", b"0123456789", tab_name="CottonGen", conversation_id="tab-1")

                if hasattr(os, "symlink"):
                    t_root = workspace_files.tab_dir("scratch", "CottonGen", conversation_id="tab-1")
                    os.makedirs(t_root, exist_ok=True)
                    sym = os.path.join(t_root, "inputs", "sym.txt")
                    os.symlink(outside, sym)
                    with self.assertRaises(workspace_files.SandboxViolationError):
                        workspace_files.import_file("sym.txt", b"overwrite", tab_name="CottonGen", conversation_id="tab-1")

    def test_python_sandbox_executes_and_collects_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(workspace_files, "BASE_DIR", tmp):
                workspace_files.import_file(
                    "genes.csv",
                    b"gene,score\nGhA,12.5\nGhB,3.1\nGhC,18.0\n",
                    tab_name="Analysis",
                    conversation_id="tab-py",
                )
                script = (
                    "import csv, os\n"
                    "rows = []\n"
                    "with open('inputs/genes.csv', newline='', encoding='utf-8') as f:\n"
                    "    for r in csv.DictReader(f):\n"
                    "        if float(r['score']) >= 10:\n"
                    "            rows.append(r)\n"
                    "out_path = os.path.join(os.environ['NAVIS_OUTPUT_DIR'], 'top_genes.csv')\n"
                    "with open(out_path, 'w', newline='', encoding='utf-8') as f:\n"
                    "    w = csv.DictWriter(f, fieldnames=['gene', 'score'])\n"
                    "    w.writeheader()\n"
                    "    w.writerows(rows)\n"
                    "print(f'kept={len(rows)}')\n"
                )
                res = python_sandbox.run_workspace_python(
                    script,
                    tab_name="Analysis",
                    conversation_id="tab-py",
                )
                self.assertEqual(res["status"], "success")
                self.assertEqual(res["returncode"], 0)
                self.assertIn("kept=2", res["stdout"])
                self.assertEqual(len(res["produced_outputs"]), 1)
                out_item = res["produced_outputs"][0]
                self.assertEqual(out_item["relative_path"], "top_genes.csv")
                self.assertTrue(out_item["file_uri"].startswith("file://"))
                self.assertIn("top_genes.csv", out_item["markdown_link"])
                self.assertTrue(os.path.isfile(out_item["local_path"]))

                # Error exit status
                err_res = python_sandbox.run_workspace_python(
                    "import sys\nprint('boom', file=sys.stderr)\nsys.exit(2)\n",
                    tab_name="Analysis",
                    conversation_id="tab-py",
                )
                self.assertEqual(err_res["status"], "error")
                self.assertEqual(err_res["returncode"], 2)
                self.assertIn("boom", err_res["stderr"])

                # Timeout branch
                with mock.patch.object(
                    python_sandbox.subprocess,
                    "run",
                    side_effect=subprocess.TimeoutExpired(cmd="python", timeout=5, output=b"partial", stderr=b"slow"),
                ):
                    to_res = python_sandbox.run_workspace_python(
                        "print('wait')",
                        tab_name="Analysis",
                        conversation_id="tab-py",
                        timeout_seconds=5,
                    )
                self.assertEqual(to_res["status"], "timeout")
                self.assertIn("timed out", to_res["hint"])
                self.assertIn("partial", to_res["stdout"])

    def test_tool_pool_and_runtime_dispatch_run_workspace_python(self):
        self.assertIn("run_workspace_python", ALWAYS_TOOL_KEYS)
        pool = build_tool_pool(
            skill_mgr=None,
            mcp_manager=None,
            use_academic=False,
            academic_tags=[],
            use_external=False,
            external_names=[],
        )
        self.assertTrue(pool.has("run_workspace_python"))

        class DummyLLM:
            model_name = "gpt-4o"
            base_url = "https://api.openai.com/v1"
            config_data = {"context_window": 128000}

        class DummySkillMgr:
            def is_skill_available(self, _name):
                return False

        rt = AgentRuntime(
            main_llm=DummyLLM(),
            skill_manager=DummySkillMgr(),
            mcp_manager=None,
            tab_name="RT",
            conversation_id="rt-1",
        )
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(workspace_files, "BASE_DIR", tmp):
                raw_json = rt._handle_run_workspace_python(
                    {"code": "print(1 + 2)\n"}
                )
        parsed = json.loads(raw_json)
        self.assertEqual(parsed["status"], "success")
        self.assertIn("3", parsed["stdout"])

    def test_web_guide_sync_imports_and_digests_prompt_formatting(self):
        ctx0 = {"topUrl": "https://ncbi.nlm.nih.gov", "topTitle": "GEO", "importedFiles": []}
        ctx1 = append_imported_file_to_web_context(
            ctx0,
            {
                "relative_path": "inputs/series_matrix.txt",
                "filename": "series_matrix.txt",
                "format": "text",
                "size_bytes": 1024,
                "line_count": 20,
                "source_url": "https://ncbi.nlm.nih.gov/geo/download/series.txt",
                "preview": "!Series_title\tCotton drought",
                "imported_at": 123456,
            },
        )
        # Updating same relative_path replaces previous entry
        ctx2 = append_imported_file_to_web_context(
            ctx1,
            {
                "relative_path": "inputs/series_matrix.txt",
                "filename": "series_matrix.txt",
                "format": "tsv",
                "size_bytes": 2048,
                "line_count": 40,
                "source_url": "https://ncbi.nlm.nih.gov/geo/download/series.txt",
                "preview": "gene\tctrl\tstress",
                "imported_at": 123999,
            },
        )
        self.assertEqual(len(ctx2["importedFiles"]), 1)
        self.assertEqual(ctx2["importedFiles"][0]["format"], "tsv")

        # Subsequent browser snapshot without importedFiles preserves persisted imports
        merged = merge_web_context_preserving_imports(
            {
                "topUrl": "https://ncbi.nlm.nih.gov/geo/query/acc.cgi?acc=GSE12345",
                "topTitle": "GSE12345",
                "accessionsDigest": "- [GEO] GSE12345",
                "downloadsDigest": '- "series_matrix.txt" (txt) url="https://ncbi.nlm.nih.gov/series.txt"',
                "tablesDigest": '- Table #1 (3 rows x 2 cols): ["Sample", "Condition"]',
            },
            ctx2,
        )
        self.assertEqual(len(merged["importedFiles"]), 1)
        prompt_text = format_web_context_for_prompt(merged)
        self.assertIn("Detected Page Accessions & Identifiers:", prompt_text)
        self.assertIn("GSE12345", prompt_text)
        self.assertIn("Detected Page Download & Dataset Links:", prompt_text)
        self.assertIn("Detected Page Tables / Sequence Blocks:", prompt_text)
        self.assertIn("inputs/series_matrix.txt", prompt_text)
        self.assertIn("run_workspace_python", prompt_text)

        instr = build_web_guide_instruction(use_tools=True, use_literature=False, use_other=True)
        self.assertIn("run_workspace_python", instr)

    def test_api_workspace_import_and_list_endpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            bridge = GuiChatBridge.instance()
            prev_tool = bridge._chat_tool
            prev_disp = bridge._dispatcher
            bridge._chat_tool = None
            bridge._dispatcher = None

            class FakeConfigManager:
                def __init__(self):
                    self.user_settings = {"api_server_key": "secret-k"}

            try:
                with (
                    mock.patch.object(chat_session, "BASE_DIR", tmp),
                    mock.patch.object(chat_assets, "BASE_DIR", tmp),
                    mock.patch.object(workspace_files, "BASE_DIR", tmp),
                    mock.patch.object(api_server, "ConfigManager", FakeConfigManager),
                ):
                    client = TestClient(api_server.app)
                    headers = {"Authorization": "Bearer secret-k"}

                    # Auth enforced
                    unauth = client.get("/api/chat/tabs")
                    self.assertEqual(unauth.status_code, 401)

                    created = client.post(
                        "/api/chat/tabs",
                        headers=headers,
                        json={"name": "GEO Tab", "web_context": {"topUrl": "https://ncbi.nlm.nih.gov"}},
                    )
                    self.assertEqual(created.status_code, 200)
                    tab_id = created.json()["id"]

                    csv_b64 = base64.b64encode(b"gene,fc\nGhA,2.5\n").decode("ascii")
                    imp = client.post(
                        f"/api/chat/tabs/{tab_id}/workspace/import",
                        headers=headers,
                        json={
                            "filename": "deg.csv",
                            "content_base64": csv_b64,
                            "source_url": "https://ncbi.nlm.nih.gov/deg.csv",
                            "content_type": "text/csv",
                        },
                    )
                    self.assertEqual(imp.status_code, 200)
                    imp_body = imp.json()
                    self.assertTrue(imp_body["ok"])
                    self.assertEqual(imp_body["file"]["relative_path"], "inputs/deg.csv")
                    self.assertEqual(len(imp_body["imported_files"]), 1)

                    # Subsequent web_context update must NOT wipe importedFiles
                    upd = client.post(
                        f"/api/chat/tabs/{tab_id}/web_context",
                        headers=headers,
                        json={"web_context": {"topUrl": "https://ncbi.nlm.nih.gov/next"}},
                    )
                    self.assertEqual(upd.status_code, 200)

                    listed = client.get(f"/api/chat/tabs/{tab_id}/workspace/files", headers=headers)
                    self.assertEqual(listed.status_code, 200)
                    listed_body = listed.json()
                    self.assertEqual(len(listed_body["files"]["scratch"]), 1)
                    self.assertEqual(listed_body["imported_files"][0]["relative_path"], "inputs/deg.csv")

                    # Invalid inputs rejected with 400
                    bad_b64 = client.post(
                        f"/api/chat/tabs/{tab_id}/workspace/import",
                        headers=headers,
                        json={"filename": "bad.txt", "content_base64": "!!!not-base64!!!"},
                    )
                    self.assertEqual(bad_b64.status_code, 400)

                    bad_trav = client.post(
                        f"/api/chat/tabs/{tab_id}/workspace/import",
                        headers=headers,
                        json={"filename": "../secret.txt", "content_text": "nope"},
                    )
                    self.assertEqual(bad_trav.status_code, 400)

                    # Read back scratch input via /workspace/file
                    read_scratch = client.get(
                        f"/api/chat/tabs/{tab_id}/workspace/file",
                        params={"scope": "scratch", "relative_path": "inputs/deg.csv"},
                        headers=headers,
                    )
                    self.assertEqual(read_scratch.status_code, 200)
                    rs_body = read_scratch.json()
                    self.assertTrue(rs_body["ok"])
                    self.assertEqual(rs_body["filename"], "deg.csv")
                    self.assertIn("GhA,2.5", rs_body["content_text"])
                    self.assertEqual(base64.b64decode(rs_body["content_base64"]), b"gene,fc\nGhA,2.5\n")

                    # Write a deliverable into outputs/ and verify JSON + raw download + symlink/traversal blocks
                    written = workspace_files.write_file(
                        "summary.md",
                        "# Cotton Analysis\n\nTop gene: GhA\n",
                        scope="output",
                        tab_name="GEO Tab",
                        conversation_id=tab_id,
                    )
                    self.assertEqual(written["status"], "success")

                    read_out = client.get(
                        f"/api/chat/tabs/{tab_id}/workspace/file",
                        params={"scope": "output", "relative_path": "summary.md"},
                        headers=headers,
                    )
                    self.assertEqual(read_out.status_code, 200)
                    ro_body = read_out.json()
                    self.assertEqual(ro_body["scope"], "output")
                    self.assertIn("# Cotton Analysis", ro_body["content_text"])

                    read_raw = client.get(
                        f"/api/chat/tabs/{tab_id}/workspace/file",
                        params={"scope": "output", "relative_path": "summary.md", "mode": "raw"},
                        headers=headers,
                    )
                    self.assertEqual(read_raw.status_code, 200)
                    self.assertIn("attachment;", read_raw.headers.get("content-disposition", ""))
                    self.assertEqual(read_raw.content, b"# Cotton Analysis\n\nTop gene: GhA\n")

                    # Auth, missing file, traversal, and symlink escape on /workspace/file
                    self.assertEqual(
                        client.get(
                            f"/api/chat/tabs/{tab_id}/workspace/file",
                            params={"scope": "output", "relative_path": "summary.md"},
                        ).status_code,
                        401,
                    )
                    self.assertEqual(
                        client.get(
                            f"/api/chat/tabs/{tab_id}/workspace/file",
                            params={"scope": "output", "relative_path": "missing.csv"},
                            headers=headers,
                        ).status_code,
                        404,
                    )
                    self.assertEqual(
                        client.get(
                            f"/api/chat/tabs/{tab_id}/workspace/file",
                            params={"scope": "output", "relative_path": "../secret.txt"},
                            headers=headers,
                        ).status_code,
                        400,
                    )
                    if hasattr(os, "symlink"):
                        outside_file = os.path.join(tmp, "outside_secret.txt")
                        with open(outside_file, "w", encoding="utf-8") as f:
                            f.write("leak")
                        out_tab_root = workspace_files.tab_dir("output", "GEO Tab", conversation_id=tab_id)
                        os.symlink(outside_file, os.path.join(out_tab_root, "sym_leak.txt"))
                        self.assertEqual(
                            client.get(
                                f"/api/chat/tabs/{tab_id}/workspace/file",
                                params={"scope": "output", "relative_path": "sym_leak.txt"},
                                headers=headers,
                            ).status_code,
                            400,
                        )
            finally:
                bridge._chat_tool = prev_tool
                bridge._dispatcher = prev_disp

    def test_python_runtime_detection_custom_system_and_frozen_fallback(self):
        import sys
        from pathlib import Path

        python_sandbox.clear_runtime_cache()
        try:
            # 1. Windows Store stub detection
            self.assertTrue(
                python_sandbox._is_windows_store_stub(
                    r"C:\Users\alice\AppData\Local\Microsoft\WindowsApps\python3.exe"
                )
            )
            self.assertFalse(
                python_sandbox._is_windows_store_stub(r"C:\Users\alice\miniconda3\python.exe")
            )

            # 2. Custom valid Python interpreter wins over default
            with mock.patch.object(
                python_sandbox,
                "_probe_python_executable",
                return_value={
                    "executable": "/opt/conda/bin/python",
                    "version": "3.11.9",
                    "packages": ["numpy", "pandas", "scipy", "Bio"],
                },
            ):
                custom_rt = python_sandbox.resolve_python_runtime(
                    custom_path="/opt/conda/bin/python", force_refresh=True
                )
            self.assertEqual(custom_rt["mode"], "custom")
            self.assertEqual(custom_rt["version"], "3.11.9")
            self.assertIn("pandas", custom_rt["packages"])
            self.assertEqual(custom_rt["custom_path_error"], "")

            argv_custom = python_sandbox.python_argv("/tmp/task.py", runtime=custom_rt)
            self.assertIn("/opt/conda/bin/python", argv_custom)
            self.assertNotIn("--run-python-sandbox", argv_custom)

            # 3. Invalid custom path records error and falls back cleanly
            with mock.patch.object(python_sandbox, "_probe_python_executable", return_value=None):
                fb_rt = python_sandbox.resolve_python_runtime(
                    custom_path="/nonexistent/python", force_refresh=True
                )
            self.assertEqual(fb_rt["mode"], "venv")
            self.assertTrue(fb_rt["custom_path_error"])

            # 4. Frozen build with working host Python -> selects 'system' mode and strips PyInstaller env
            with (
                mock.patch.object(sys, "frozen", True, create=True),
                mock.patch.object(
                    python_sandbox,
                    "_discover_system_python_candidates",
                    return_value=["/usr/bin/python3"],
                ),
                mock.patch.object(
                    python_sandbox,
                    "_probe_python_executable",
                    return_value={
                        "executable": "/usr/bin/python3",
                        "version": "3.12.5",
                        "packages": ["numpy", "pandas"],
                    },
                ),
            ):
                sys_rt = python_sandbox.resolve_python_runtime(custom_path="", force_refresh=True)
            self.assertEqual(sys_rt["mode"], "system")
            self.assertEqual(sys_rt["executable"], "/usr/bin/python3")

            with mock.patch.dict(
                os.environ,
                {"PYTHONHOME": "/frozen/home", "LD_LIBRARY_PATH": "/frozen/lib", "LD_LIBRARY_PATH_ORIG": "/sys/lib"},
                clear=False,
            ):
                cleaned = python_sandbox._clean_external_env()
                self.assertNotIn("PYTHONHOME", cleaned)
                self.assertEqual(cleaned.get("LD_LIBRARY_PATH"), "/sys/lib")

            # 5. Frozen build with NO host Python -> falls back to bundled '--run-python-sandbox'
            with (
                mock.patch.object(sys, "frozen", True, create=True),
                mock.patch.object(python_sandbox, "_discover_system_python_candidates", return_value=[]),
            ):
                bundled_rt = python_sandbox.resolve_python_runtime(custom_path="", force_refresh=True)
            self.assertEqual(bundled_rt["mode"], "bundled")
            argv_bundled = python_sandbox.python_argv("/tmp/task.py", runtime=bundled_rt)
            self.assertIn("--run-python-sandbox", argv_bundled)

            # 6. Prompt summary and ModuleNotFoundError actionable hint
            prompt_note = python_sandbox.describe_runtime_for_prompt(custom_path="")
            self.assertIn("Active Python sandbox:", prompt_note)
            self.assertIn("NAVIS_OUTPUT_DIR", prompt_note)
            self.assertNotIn("plot_chart", prompt_note)

            hint = python_sandbox.describe_failure(
                1,
                "Traceback:\nModuleNotFoundError: No module named 'pandas'\n",
                runtime={"packages": ["Bio", "lxml"]},
            )
            self.assertIn("pandas", hint)
            self.assertIn("Bio, lxml", hint)

            # 7. build_app.py includes stdlib/Bio hidden imports for bundled fallback
            build_src = Path("build_app.py").read_text(encoding="utf-8")
            for mod in ('"runpy"', '"statistics"', '"Bio.SeqIO"'):
                self.assertIn(mod, build_src)
        finally:
            python_sandbox.clear_runtime_cache()

    def test_toolenv_python_environment_ui_section_builds(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication, QScrollArea
        from src.tools.toolenv_tool import ToolEnvTool
        from src.ui.components.package_list_widget import PackageListWidget

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)
        panel = ToolEnvTool()
        with mock.patch.object(panel, "init_toolenv_section", lambda: None):
            widget = panel.get_ui_widget()
        self.assertIsNotNone(widget)
        self.assertIsInstance(getattr(panel, "_scroll", None), QScrollArea)
        self.assertTrue(panel._scroll.widgetResizable())
        self.assertEqual(panel._scroll.verticalScrollBarPolicy(), Qt.ScrollBarAsNeeded)
        self.assertLessEqual(widget.minimumSizeHint().height(), 200)
        self.assertTrue(hasattr(panel, "group_python"))
        self.assertTrue(hasattr(panel, "lbl_python_status"))
        self.assertTrue(hasattr(panel, "edit_python_path"))
        self.assertIsInstance(getattr(panel, "pkg_list_r", None), PackageListWidget)
        self.assertIsInstance(getattr(panel, "pkg_list_python", None), PackageListWidget)
        self.assertGreater(panel.pkg_list_python.package_count(), 0)
        self.assertIn("Python", panel.lbl_python_status.text())
        widget.deleteLater()
        app.processEvents()

    def test_unified_package_list_widget_and_r_installed_packages_parser(self):
        from PySide6.QtWidgets import QApplication
        from src.core.r_engine import REngine
        from src.ui.components.package_list_widget import PackageListWidget

        app = QApplication.instance() or QApplication([])
        self.assertIsNotNone(app)

        # 1. Unified widget handles large package lists cleanly (collapsed by default, searchable by name & version)
        w = PackageListWidget(title="Installed packages:")
        many_pkgs = [(f"pkg_{i:03d}", f"1.{i}.0") for i in range(150)]
        many_pkgs.append(("ggplot2", "3.5.1"))
        many_pkgs.append(("biopython", "1.87"))
        w.set_packages(many_pkgs, highlight=("ggplot2", "biopython"))

        self.assertEqual(w.package_count(), 152)
        self.assertFalse(w.is_expanded())
        self.assertIn("ggplot2", w.lbl_summary.text())
        self.assertIn("3.5.1", w.lbl_summary.text())

        w.set_expanded(True)
        self.assertTrue(w.is_expanded())
        self.assertEqual(w.table.rowCount(), 152)
        # Highlighted packages float to top
        top_two = {w.table.item(0, 0).text(), w.table.item(1, 0).text()}
        self.assertEqual(top_two, {"ggplot2", "biopython"})

        # Filter by package name
        w.edit_filter.setText("ggplot")
        self.assertEqual(w.table.rowCount(), 1)
        self.assertEqual(w.table.item(0, 1).text(), "3.5.1")

        # Filter by version
        w.edit_filter.setText("1.42.0")
        self.assertEqual(w.table.rowCount(), 1)
        self.assertEqual(w.table.item(0, 0).text(), "pkg_042")

        w.apply_theme()
        w.deleteLater()
        app.processEvents()

        # 2. REngine.list_installed_packages parses tab-separated output, dedupes, caches, and invalidates
        eng = REngine()
        fake_proc = mock.MagicMock(stdout="ggplot2\t3.5.1\ndplyr\t1.1.4\nggplot2\t3.4.0\n", stderr="", returncode=0)
        with (
            mock.patch.object(eng, "detect", return_value={"available": True, "executable": "/usr/bin/Rscript"}),
            mock.patch("src.core.r_engine.subprocess.run", return_value=fake_proc) as m_run,
        ):
            first = eng.list_installed_packages()
            second = eng.list_installed_packages()
            self.assertEqual(first, [("dplyr", "1.1.4"), ("ggplot2", "3.5.1")])
            self.assertEqual(second, first)
            self.assertEqual(m_run.call_count, 1)
            eng.invalidate_packages()
            eng.list_installed_packages()
            self.assertEqual(m_run.call_count, 2)

        # 3. Tool prompts prioritize already-installed tools & packages (two-tier workflow)
        from pathlib import Path
        from src.core import plot_engine
        from src.core.r_engine import describe_r_runtime_for_prompt

        for pkg in ("ggsci", "stringr", "readr", "UpSetR"):
            self.assertIn(pkg, plot_engine.ALLOWED_R_PACKAGES)

        with (
            mock.patch("src.core.r_engine.get_r_engine") as m_get,
        ):
            m_eng = mock.MagicMock()
            m_eng.detect.return_value = {"available": True, "version": "4.4.1"}
            m_eng.list_installed_packages.return_value = [
                ("ggplot2", "3.5.1"),
                ("DESeq2", "1.44.0"),
                ("some_tiny_dep", "0.1.0"),
            ]
            m_get.return_value = m_eng
            r_summary = describe_r_runtime_for_prompt()
        self.assertIn("ggplot2 3.5.1", r_summary)
        self.assertIn("DESeq2 1.44.0", r_summary)
        self.assertNotIn("some_tiny_dep", r_summary)

        py_note = python_sandbox.describe_runtime_for_prompt(custom_path="")
        self.assertIn("ALWAYS prefer already-installed packages", py_note)
        chat_tasks_src = Path("src/task/chat_tasks.py").read_text(encoding="utf-8")
        self.assertIn("INSTALLED-FIRST TOOL & PACKAGE PREFERENCE (TWO-TIER WORKFLOW):", chat_tasks_src)
        self.assertIn("check_installed_packages", chat_tasks_src)

        # 4. check_installed_packages always-on tool queries cached Python/R packages cleanly
        self.assertIn("check_installed_packages", ALWAYS_TOOL_KEYS)

        class _DummyLLM:
            model_name = "gpt-4o"
            base_url = "https://api.openai.com/v1"
            config_data = {"context_window": 128000}

        class _DummySkillMgr:
            def is_skill_available(self, _name):
                return False

        rt = AgentRuntime(
            main_llm=_DummyLLM(),
            skill_manager=_DummySkillMgr(),
            mcp_manager=None,
            tab_name="PkgCheck",
            conversation_id="pkg-1",
        )
        res_json = rt._handle_check_installed_packages({"query": "biopython, numpy", "ecosystem": "python"})
        res_data = json.loads(res_json)
        self.assertEqual(res_data["status"], "success")
        matched_names = {m["name"].lower() for m in res_data["python"]["matches"]}
        self.assertIn("biopython", matched_names)
        self.assertIn("numpy", matched_names)

    def test_python_sandbox_matplotlib_plotting_and_inline_preview(self):
        from src.ui.components.developer_dialog import DeveloperDialog

        rt_info = python_sandbox.resolve_python_runtime(force_refresh=True)
        self.assertIn("matplotlib", rt_info.get("packages") or [])
        prompt_note = python_sandbox.describe_runtime_for_prompt()
        self.assertIn("matplotlib", prompt_note)

        with tempfile.TemporaryDirectory() as tmp:
            emitted = []
            with mock.patch.object(workspace_files, "BASE_DIR", tmp):
                rt = AgentRuntime.__new__(AgentRuntime)
                rt.tab_name = "PyPlotUnit"
                rt.conversation_id = "pyplot-unit-1"
                rt._record_provenance = lambda *_a, **_kw: None

                code = (
                    "import os\n"
                    "import matplotlib.pyplot as plt\n"
                    "out = os.environ['NAVIS_OUTPUT_DIR']\n"
                    "fig, ax = plt.subplots(figsize=(3, 2))\n"
                    "ax.plot([1, 2, 3], [2, 5, 4])\n"
                    "fig.savefig(os.path.join(out, 'trend.png'), dpi=120)\n"
                    "fig.savefig(os.path.join(out, 'trend.svg'))\n"
                    "fig.savefig(os.path.join(out, 'vector_only.svg'))\n"
                    "plt.close(fig)\n"
                )
                raw = rt._handle_run_workspace_python(
                    {"code": code, "timeout_seconds": 30},
                    emit_token=emitted.append,
                )
                data = json.loads(raw)
                self.assertEqual(data["status"], "success", data)
                rels = {o["relative_path"]: o for o in data["produced_outputs"]}
                self.assertTrue(rels["trend.png"]["is_image"])
                self.assertTrue(rels["trend.svg"]["is_image"])
                self.assertTrue(rels["vector_only.svg"]["is_image"])
                # trend.png + trend.svg deduplicated to 1 inline preview; vector_only.svg also previewed
                self.assertEqual(len(emitted), 2)
                self.assertTrue(any("trend.png" in t and "<img src=\"file://" in t for t in emitted))
                self.assertTrue(any("vector_only.svg" in t and "<img src=\"file://" in t for t in emitted))
                self.assertFalse(any("trend.svg" in t for t in emitted))

        # DeveloperDialog Python plotting self-check passes cleanly with zero FAILs
        logs = []
        dlg = DeveloperDialog.__new__(DeveloperDialog)
        dlg._log = lambda msg, level="INFO": logs.append((level, msg))
        dlg._test_python_plotting()
        fails = [(lvl, msg) for lvl, msg in logs if lvl == "FAIL"]
        self.assertEqual(fails, [], f"Python plotting self-check FAILs: {fails}")
        self.assertTrue(any("Python plotting OK." in msg for _lvl, msg in logs))


class TestBioShellSandbox(unittest.TestCase):
    def test_detect_bio_tools_safety_and_workspace_shell_execution_and_script_delivery(self):
        from src.core import bio_shell_sandbox

        # 1. Tool pool registers both new bioinformatics CLI tools
        self.assertIn("check_installed_bio_tools", ALWAYS_TOOL_KEYS)
        self.assertIn("run_workspace_shell", ALWAYS_TOOL_KEYS)

        # 2. Bio tool & shell detection works without crashing
        probe = bio_shell_sandbox.detect_installed_bio_tools(query="awk nonexistent_bio_xyz_tool")
        self.assertEqual(probe["status"], "success")
        self.assertIn("shells", probe)
        self.assertIn("nonexistent_bio_xyz_tool", probe["missing_requested"])

        # 3. Dangerous commands are hard-blocked before execution
        for bad in (
            "rm -rf /",
            "rm -rf ~",
            "dd if=/dev/zero of=/dev/sda",
            "Remove-Item -Recurse -Force C:\\",
            "echo hacked >> ~/.ssh/authorized_keys",
        ):
            self.assertIsNotNone(bio_shell_sandbox.check_script_safety(bad), f"Should block: {bad}")

        # 4. Execute bash/sh script in workspace reading inputs/ and writing to NAVIS_OUTPUT_DIR
        #    while also saving a reproducible .sh deliverable script
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(workspace_files, "BASE_DIR", td):
                workspace_files.import_file(
                    "genes.tsv",
                    b"gene\tscore\nAT1G01010\t9.5\nAT2G02020\t3.1\n",
                    scope=workspace_files.SCOPE_SCRATCH,
                    subdir="inputs",
                    tab_name="BioCLI",
                )
                script = (
                    "#!/usr/bin/env bash\n"
                    "set -euo pipefail\n"
                    "wc -l < \"$NAVIS_INPUT_DIR/genes.tsv\" > \"$NAVIS_OUTPUT_DIR/line_count.txt\"\n"
                    "echo 'BIO_CLI_OK'\n"
                )
                res = bio_shell_sandbox.run_workspace_shell(
                    script=script,
                    shell="auto",
                    execute=True,
                    save_script_as="count_genes.sh",
                    tab_name="BioCLI",
                )
                self.assertEqual(res["status"], "success", res)
                self.assertTrue(res["executed"])
                self.assertIn("BIO_CLI_OK", res["stdout"])
                rels = {f["relative_path"] for f in res["produced_files"]}
                self.assertIn("line_count.txt", rels)
                self.assertIn("count_genes.sh", rels)
                self.assertIsNotNone(res.get("saved_script"))

                # 5. execute=False saves a reproducible PowerShell (.ps1) & R (.R) script deliverable with run_command
                ps_res = bio_shell_sandbox.run_workspace_shell(
                    script="Write-Output 'Run plink2 on HPC'\nplink2 --bfile data --glm\n",
                    shell="powershell",
                    execute=False,
                    save_script_as="run_gwas_hpc",
                    tab_name="BioCLI",
                )
                self.assertEqual(ps_res["status"], "success", ps_res)
                self.assertFalse(ps_res["executed"])
                self.assertEqual(ps_res["saved_script"]["relative_path"], "run_gwas_hpc.ps1")
                self.assertIn("run_gwas_hpc.ps1", ps_res.get("run_command", ""))

                r_res = bio_shell_sandbox.run_workspace_shell(
                    script="library(ggplot2)\nmessage('plot')\n",
                    shell="r",
                    execute=False,
                    save_script_as="manhattan_plot",
                    tab_name="BioCLI",
                )
                self.assertEqual(r_res["status"], "success", r_res)
                self.assertEqual(r_res["saved_script"]["relative_path"], "manhattan_plot.R")
                self.assertIn("Rscript", r_res.get("run_command", ""))

                # 6. Failed shell script auto-saves script + run_command in user_fallback
                fail_sh = bio_shell_sandbox.run_workspace_shell(
                    script="echo 'about to fail'\nexit 7\n",
                    shell="auto",
                    execute=True,
                    tab_name="BioCLI",
                )
                self.assertEqual(fail_sh["status"], "error")
                fb_sh = fail_sh.get("user_fallback") or {}
                self.assertTrue(os.path.isfile(fb_sh.get("path", "")))
                self.assertIn("file://", fb_sh.get("markdown_link", ""))
                self.assertIn(fb_sh["relative_path"], fb_sh.get("run_command", ""))

                # 7. Failed Python script auto-saves .py + run_command in user_fallback
                fail_py = python_sandbox.run_workspace_python(
                    code="raise RuntimeError('missing_bio_dep')\n",
                    tab_name="BioCLI",
                )
                self.assertEqual(fail_py["status"], "error")
                fb_py = fail_py.get("user_fallback") or {}
                self.assertTrue(os.path.isfile(fb_py.get("path", "")))
                self.assertTrue(fb_py.get("relative_path", "").endswith(".py"))
                self.assertIn("python", fb_py.get("run_command", "").lower())


if __name__ == "__main__":
    unittest.main()
