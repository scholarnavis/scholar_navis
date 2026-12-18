"""Tests for the standard Scholar Navis MCP Server (JSON-RPC 2.0 HTTP & stdio)."""

import io
import json
import os
import tempfile
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from src.api import api_server, mcp_server
from src.core import chat_session, fulltext_store, workspace_files


def _write_sample_pdf(path: str, text: str) -> None:
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text, fontsize=12)
    doc.save(path)
    doc.close()


class TestScholarNavisMCPServer(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def test_jsonrpc_lifecycle_discovery_and_error_codes(self):
        # 1. initialize
        init_resp = mcp_server.handle_jsonrpc_message({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-03-26"},
        })
        self.assertEqual(init_resp["id"], 1)
        self.assertEqual(init_resp["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "scholar-navis")
        self.assertIn("tools", init_resp["result"]["capabilities"])

        # 2. notification returns None
        self.assertIsNone(
            mcp_server.handle_jsonrpc_message({
                "jsonrpc": "2.0",
                "method": "notifications/initialized",
            })
        )

        # 3. ping
        ping_resp = mcp_server.handle_jsonrpc_message({"jsonrpc": "2.0", "id": "p1", "method": "ping"})
        self.assertEqual(ping_resp["result"], {})

        # 4. unknown method -> -32601
        err_resp = mcp_server.handle_jsonrpc_message({"jsonrpc": "2.0", "id": 2, "method": "no/such_method"})
        self.assertEqual(err_resp["error"]["code"], -32601)

        # 5. tools/list contains all 6 bridge tools + academic tools without duplicates
        list_resp = mcp_server.handle_jsonrpc_message({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        tools = list_resp["result"]["tools"]
        names = [t["name"] for t in tools]
        self.assertEqual(len(names), len(set(names)))
        for expected in (
            "navis_list_local_fulltext",
            "navis_read_local_fulltext",
            "navis_list_browser_tabs",
            "navis_list_workspace_files",
            "navis_read_workspace_file",
            "navis_verify_verbatim_evidence",
        ):
            self.assertIn(expected, names)

    def test_mcp_native_tools_local_fulltext_workspace_and_evidence(self):
        # 1. Local non-OA PDF linking & reading via MCP tools
        doi = "10.1016/j.cell.2026.01.009"
        title = "Single-Cell Plant Immune Atlas"
        pdf_path = os.path.join(self._tmp.name, "immune_atlas.pdf")
        _write_sample_pdf(
            pdf_path,
            f"{title}\nDOI: {doi}\nResults: WRKY33 expression increased 6.2-fold in guard cells.",
        )
        links_file = os.path.join(self._tmp.name, "fulltext_links.json")

        with mock.patch.object(fulltext_store, "links_path", return_value=links_file):
            linked = fulltext_store.link(doi, pdf_path, title)
            self.assertTrue(linked)

            raw_list, err_list = mcp_server.call_mcp_tool("navis_list_local_fulltext", {"query": "cell.2026"})
            self.assertFalse(err_list)
            listed = json.loads(raw_list)
            self.assertEqual(listed["count"], 1)
            self.assertEqual(listed["items"][0]["doi"], doi)

            raw_read, err_read = mcp_server.call_mcp_tool(
                "navis_read_local_fulltext",
                {"doi": doi, "title": title, "max_pages": 5},
            )
            self.assertFalse(err_read)
            read_data = json.loads(raw_read)
            self.assertEqual(read_data["status"], "success")
            self.assertIn("WRKY33 expression increased 6.2-fold", read_data["text"])

        # 2. Browser workspace file listing, reading, and path-traversal blocking
        import uuid
        tab_id = uuid.uuid4().hex
        with (
            mock.patch.object(workspace_files, "BASE_DIR", self._tmp.name),
            mock.patch.object(chat_session, "load_tab", return_value={"id": tab_id, "name": "CottonGen"}),
        ):
            saved = workspace_files.import_file(
                "genes.csv",
                b"gene,log2fc\nGhMYB25,3.4\nGhPDF1,2.1\n",
                scope=workspace_files.SCOPE_SCRATCH,
                subdir="inputs",
                tab_name="CottonGen",
                conversation_id=tab_id,
            )
            raw_ws_list, err_ws_list = mcp_server.call_mcp_tool(
                "navis_list_workspace_files",
                {"tab_id": tab_id, "scope": "scratch"},
            )
            self.assertFalse(err_ws_list, raw_ws_list)
            ws_list = json.loads(raw_ws_list)
            scratch_entries = (ws_list.get("files") or {}).get("scratch") or []
            self.assertTrue(any(f["relative_path"] == saved["relative_path"] for f in scratch_entries))

            raw_ws_read, err_ws_read = mcp_server.call_mcp_tool(
                "navis_read_workspace_file",
                {"tab_id": tab_id, "scope": "scratch", "relative_path": saved["relative_path"]},
            )
            self.assertFalse(err_ws_read)
            self.assertIn("GhMYB25,3.4", json.loads(raw_ws_read)["content"])

            raw_bad, err_bad = mcp_server.call_mcp_tool(
                "navis_read_workspace_file",
                {"tab_id": tab_id, "scope": "scratch", "relative_path": "../../etc/passwd"},
            )
            self.assertTrue(err_bad)
            self.assertEqual(json.loads(raw_bad)["status"], "error")

        # 3. Verbatim evidence verification & evidence_gate audit
        raw_ev, err_ev = mcp_server.call_mcp_tool(
            "navis_verify_verbatim_evidence",
            {
                "source_text": (
                    "Transcriptome profiling revealed that OsDREB1A induces a 5.1-fold accumulation "
                    "of proline in rice leaves under cold treatment (4 C for 24 h)."
                ),
                "snippet": "OsDREB1A induces a 5.1-fold accumulation of proline in rice leaves",
                "draft_text": "Studies show OsDREB1A increases proline 5.1-fold in 2025.",
            },
        )
        self.assertFalse(err_ev)
        ev_data = json.loads(raw_ev)
        self.assertTrue(ev_data["verbatim_check"]["verified"])
        self.assertEqual(ev_data["evidence_gate"]["unsupported_count"], 1)

        # Paraphrased snippet must fail verbatim verification
        raw_ev_fail, _ = mcp_server.call_mcp_tool(
            "navis_verify_verbatim_evidence",
            {
                "source_text": (
                    "Transcriptome profiling revealed that OsDREB1A induces a 5.1-fold accumulation "
                    "of proline in rice leaves under cold treatment (4 C for 24 h)."
                ),
                "snippet": "OsDREB1A roughly quintuples proline levels in cold-treated rice foliage",
            },
        )
        self.assertFalse(json.loads(raw_ev_fail)["verbatim_check"]["verified"])

    def test_stdio_transport_and_http_mcp_endpoint(self):
        # 1. Stdio framing
        stdin_buf = io.StringIO(
            '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26"}}\n'
            '{"jsonrpc":"2.0","method":"notifications/initialized"}\n'
            '{"jsonrpc":"2.0","id":2,"method":"ping"}\n'
            'not-valid-json\n'
        )
        stdout_buf = io.StringIO()
        mcp_server.run_stdio_server(stdin=stdin_buf, stdout=stdout_buf)
        frames = [json.loads(line) for line in stdout_buf.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(frames), 3)
        self.assertEqual(frames[0]["id"], 1)
        self.assertEqual(frames[1]["id"], 2)
        self.assertEqual(frames[2]["error"]["code"], -32700)

        # 2. HTTP /mcp endpoint with Bearer auth
        client = TestClient(api_server.app)
        with mock.patch.dict(
            api_server.ConfigManager().user_settings,
            {"api_server_key": "mcp-secret"},
        ):
            self.assertEqual(client.get("/mcp").status_code, 401)
            headers = {"Authorization": "Bearer mcp-secret"}

            r_get = client.get("/mcp", headers=headers)
            self.assertEqual(r_get.status_code, 200)
            self.assertEqual(r_get.json()["name"], "scholar-navis")

            r_notif = client.post(
                "/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            )
            self.assertEqual(r_notif.status_code, 202)

            r_batch = client.post(
                "/mcp",
                headers=headers,
                json=[
                    {"jsonrpc": "2.0", "id": 11, "method": "ping"},
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {"jsonrpc": "2.0", "id": 12, "method": "tools/list"},
                ],
            )
            self.assertEqual(r_batch.status_code, 200)
            batch_data = r_batch.json()
            self.assertEqual(len(batch_data), 2)
            self.assertEqual(batch_data[0]["id"], 11)
            self.assertEqual(batch_data[1]["id"], 12)

    def test_build_client_configs_and_markdown_fulltext_store_linking(self):
        # 1. Source / Linux source bundle vs frozen (Windows/macOS) MCP client config generation
        src_cfg = mcp_server.build_client_configs(
            host="0.0.0.0",
            port=48600,
            api_key="my-secret",
            frozen=False,
            executable="/workspace/scholar_navis/.venv/bin/python",
            project_dir="/workspace/scholar_navis",
        )
        self.assertEqual(src_cfg["http_url"], "http://127.0.0.1:48600/mcp")
        self.assertEqual(
            src_cfg["stdio"]["mcpServers"]["scholar-navis"],
            {
                "command": "/workspace/scholar_navis/.venv/bin/python",
                "args": ["/workspace/scholar_navis/main.py", "--mcp-server"],
            },
        )
        self.assertEqual(
            src_cfg["http"]["mcpServers"]["scholar-navis-http"]["headers"]["Authorization"],
            "Bearer my-secret",
        )

        frozen_cfg = mcp_server.build_client_configs(
            host="127.0.0.1",
            port=48605,
            api_key="",
            frozen=True,
            executable="/opt/ScholarNavis/ScholarNavis",
        )
        self.assertEqual(
            frozen_cfg["stdio"]["mcpServers"]["scholar-navis"],
            {"command": "/opt/ScholarNavis/ScholarNavis", "args": ["--mcp-server"]},
        )
        self.assertNotIn("headers", frozen_cfg["http"]["mcpServers"]["scholar-navis-http"])

        # 1b. Simulated --windowed frozen build with sys.stderr=None still handles UTF-8 JSON-RPC cleanly
        stdin_utf8 = io.StringIO('{"jsonrpc":"2.0","id":7,"method":"ping"}\n')
        stdout_utf8 = io.StringIO()
        with mock.patch("sys.stderr", None):
            mcp_server.run_stdio_server(stdin=stdin_utf8, stdout=stdout_utf8)
        frame = json.loads(stdout_utf8.getvalue().strip())
        self.assertEqual(frame["id"], 7)
        self.assertEqual(frame["result"], {})

        # 2. Authenticated Markdown full text links & verifies via fulltext_store + MCP reader
        doi = "10.1038/s41477-026-00999-z"
        title = "Rice Heat Tolerance Gene Network"
        md_path = os.path.join(self._tmp.name, "rice_heat.md")
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(
                f"# {title}\nDOI: {doi}\n\n"
                "Methods: Oryza sativa plants were subjected to 42 C heat stress for 48 hours "
                "across 15 biological replicates. Quantitative proteomics revealed a 5.4-fold "
                "accumulation of OsHSP101 in heat-tolerant lines compared with wild-type controls."
            )
        links_file = os.path.join(self._tmp.name, "fulltext_links.json")
        with mock.patch.object(fulltext_store, "links_path", return_value=links_file):
            self.assertTrue(fulltext_store.link(doi, md_path, title))
            self.assertEqual(fulltext_store.resolve(doi, title), os.path.abspath(md_path))

            raw_read, is_err = mcp_server.call_mcp_tool("navis_read_local_fulltext", {"doi": doi, "title": title})
            self.assertFalse(is_err, raw_read)
            self.assertIn("OsHSP101", json.loads(raw_read)["text"])

            # Tampering content to a different paper must auto-unlink on next resolve
            with open(md_path, "w", encoding="utf-8") as f:
                f.write(
                    "# Completely Unrelated Astrophysics Paper\n"
                    "Observations of distant galaxy clusters using radio interferometry "
                    "measured dark matter halo mass distributions over 400 megaparsecs."
                )
            os.utime(md_path, (os.path.getatime(md_path), os.path.getmtime(md_path) + 5))
            self.assertEqual(fulltext_store.resolve(doi, title), "")


if __name__ == "__main__":
    unittest.main()
