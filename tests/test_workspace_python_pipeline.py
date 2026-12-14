"""Tests for Browser -> Workspace Sandbox -> Sandboxed Python analysis pipeline."""

from __future__ import annotations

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


if __name__ == "__main__":
    unittest.main()
