"""Consolidated bridge & API tests: browser fulltext bridge, external read bridge, local media API, MCP server, extension store, and web guide sync."""


from __future__ import annotations


# ============================================================================
# Merged from test_browser_fulltext_bridge.py
# ============================================================================

import base64
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from tests._helpers import ensure_qapp

ensure_qapp()

from fastapi.testclient import TestClient

from src.api import api_server
from src.core import fulltext_bridge, python_sandbox, web_guide_sync
from src.core.agent.runtime import AgentRuntime
from src.core.agent.tool_pool import ALWAYS_TOOL_KEYS, MEDIA_TOOL_KEYS, build_tool_pool
from src.core.evidence import EvidenceStore
from src.core.feature_flags import MEDIA_GENERATION_TOOLS_ENABLED
from src.core.skill_manager import SkillManager


def _make_minimal_text_pdf_bytes(text: str) -> bytes:
    """Create a real single-page PDF with selectable text via PyMuPDF."""
    import fitz

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), text, fontsize=12)
    raw = doc.tobytes()
    doc.close()
    return raw


class TestBrowserFulltextBridgeAndToolFocus(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        import uuid
        self._tab_id = uuid.uuid4().hex
        self.addCleanup(fulltext_bridge.cancel_conversation, self._tab_id, "test cleanup")

    def test_media_tools_hard_gated_and_r_plot_prompts_cleaned(self):
        self.assertFalse(MEDIA_GENERATION_TOOLS_ENABLED)
        self.assertIn("run_workspace_python", ALWAYS_TOOL_KEYS)
        self.assertIn("check_installed_packages", ALWAYS_TOOL_KEYS)
        for key in MEDIA_TOOL_KEYS:
            self.assertNotIn(key, ALWAYS_TOOL_KEYS)

        skill_mgr = SkillManager.get_instance()
        default_pool = build_tool_pool(
            skill_mgr,
            None,
            use_academic=False,
            academic_tags=None,
            use_external=False,
            external_names=None,
        )
        self.assertFalse(default_pool.has("generate_image"))
        self.assertFalse(default_pool.has("generate_video"))

        enabled_pool = build_tool_pool(
            skill_mgr,
            None,
            use_academic=False,
            academic_tags=None,
            use_external=False,
            external_names=None,
            media_enabled=True,
        )
        self.assertTrue(enabled_pool.has("generate_image"))
        self.assertTrue(enabled_pool.has("generate_video"))

        # Runtime dispatch must also hard-gate generate_image / generate_video when disabled
        rt = AgentRuntime.__new__(AgentRuntime)
        rt._ensure_english_query = lambda _name, args: args
        img_resp = json.loads(rt._dispatch_tool("generate_image", {"prompt": "a flower"}))
        vid_resp = json.loads(rt._dispatch_tool("generate_video", {"prompt": "cell division"}))
        self.assertEqual(img_resp["status"], "unavailable")
        self.assertEqual(vid_resp["status"], "unavailable")

        # Active prompts should no longer instruct the model to invoke retired plot_chart
        self.assertNotIn("plot_chart", python_sandbox.describe_runtime_for_prompt())
        self.assertNotIn("plot_chart", web_guide_sync.build_web_guide_instruction(True))
        self.assertNotIn(
            "plot_chart",
            web_guide_sync.format_web_context_for_prompt({"topUrl": "https://www.cottongen.org/"}),
        )

    def test_fulltext_bridge_pending_submit_pdf_and_markdown_and_cancel(self):
        client = TestClient(api_server.app)

        with (
            mock.patch.object(api_server, "_fulltext_imports_dir", return_value=self._tmp.name),
            mock.patch.dict(api_server.ConfigManager().user_settings, {"api_server_key": "dev-secret"}),
        ):
            headers = {"Authorization": "Bearer dev-secret"}

            # 1. Unauthorized call rejected
            r_unauth = client.get("/api/fulltext/pending")
            self.assertEqual(r_unauth.status_code, 401)

            # 2. Register a pending request with metadata and wait in background thread
            req_pdf = "ft_pdf_001"
            doi_pdf = "10.1038/s41586-026-12345-0"
            title_pdf = "Authenticated PDF Full-Text Delivery Test"
            h_pdf = fulltext_bridge.begin(
                self._tab_id,
                request_id=req_pdf,
                metadata={"doi": doi_pdf, "title": title_pdf, "reason": "Need exact qPCR primer table"},
            )
            box_pdf = {}
            t_pdf = threading.Thread(
                target=lambda: box_pdf.setdefault("res", fulltext_bridge.wait(self._tab_id, h_pdf, timeout=5.0)),
                daemon=True,
            )
            t_pdf.start()

            r_all = client.get("/api/fulltext/pending", headers=headers)
            self.assertEqual(r_all.status_code, 200)
            self.assertTrue(any(it["request_id"] == req_pdf and it["doi"] == doi_pdf for it in r_all.json()["pending"]))

            r_tab = client.get(f"/api/chat/tabs/{self._tab_id}/fulltext/pending", headers=headers)
            self.assertEqual(r_tab.status_code, 200)
            self.assertEqual(r_tab.json()["total"], 1)

            # Reject corrupt / non-PDF payload without terminating waiter
            r_bad = client.post(
                f"/api/chat/tabs/{self._tab_id}/fulltext/submit",
                headers=headers,
                json={"request_id": req_pdf, "content_base64": base64.b64encode(b"<html>paywall</html>").decode("ascii")},
            )
            self.assertEqual(r_bad.status_code, 400)
            self.assertTrue(fulltext_bridge.pending(self._tab_id, req_pdf))

            # Submit genuine selectable-text PDF bytes
            pdf_bytes = _make_minimal_text_pdf_bytes(
                "Authenticated PDF Full-Text Delivery Test. DOI 10.1038/s41586-026-12345-0. "
                "Methods: Cotton ovules were harvested at 0 DPA and analyzed with n=18 replicates."
            )
            r_ok_pdf = client.post(
                f"/api/chat/tabs/{self._tab_id}/fulltext/submit",
                headers=headers,
                json={
                    "request_id": req_pdf,
                    "doi": doi_pdf,
                    "title": title_pdf,
                    "content_base64": base64.b64encode(pdf_bytes).decode("ascii"),
                },
            )
            self.assertEqual(r_ok_pdf.status_code, 200)
            data_pdf = r_ok_pdf.json()
            self.assertEqual(data_pdf["format"], "pdf")
            self.assertTrue(data_pdf["woke_waiter"])
            self.assertTrue(os.path.isfile(data_pdf["path"]))
            t_pdf.join(timeout=3.0)
            self.assertEqual(box_pdf["res"][0], True)
            self.assertEqual(box_pdf["res"][1], data_pdf["path"])

            # 3. Authenticated journal HTML/Markdown full-text path + EvidenceStore ingestion
            req_md = "ft_md_002"
            doi_md = "10.1105/tpc.26.00042"
            title_md = "Authenticated HTML Article Full-Text Capture"
            h_md = fulltext_bridge.begin(
                self._tab_id,
                request_id=req_md,
                metadata={"doi": doi_md, "title": title_md},
            )
            box_md = {}
            t_md = threading.Thread(
                target=lambda: box_md.setdefault("res", fulltext_bridge.wait(self._tab_id, h_md, timeout=5.0)),
                daemon=True,
            )
            t_md.start()

            # Too-short page text (e.g. paywall stub) must be rejected
            r_short = client.post(
                f"/api/chat/tabs/{self._tab_id}/fulltext/submit",
                headers=headers,
                json={"request_id": req_md, "content_text": "Please subscribe to read this article."},
            )
            self.assertEqual(r_short.status_code, 400)

            article_md = (
                "Abstract and Methods: Transgenic Oryza sativa lines overexpressing OsNAC9 showed "
                "a 32.5% increase in root hydraulic conductivity (n=24 plants, ANOVA p < 0.0005) "
                "under PEG-6000 osmotic stress. Total RNA was extracted using TRIzol and quantified "
                "on an Agilent 2100 Bioanalyzer before strand-specific Illumina sequencing."
            )
            r_ok_md = client.post(
                f"/api/chat/tabs/{self._tab_id}/fulltext/submit",
                headers=headers,
                json={
                    "request_id": req_md,
                    "doi": doi_md,
                    "title": title_md,
                    "source_url": f"https://doi.org/{doi_md}",
                    "content_text": article_md,
                },
            )
            self.assertEqual(r_ok_md.status_code, 200)
            data_md = r_ok_md.json()
            self.assertEqual(data_md["format"], "markdown")
            t_md.join(timeout=3.0)
            self.assertEqual(box_md["res"][0], True)

            ev_store = EvidenceStore()
            rt = AgentRuntime.__new__(AgentRuntime)
            rt.evidence_store = ev_store
            rt.log_fn = lambda *_a, **_kw: None
            pages, _meta = rt._load_user_pdf(data_md["path"], {"doi": doi_md, "title": title_md})
            self.assertGreaterEqual(len(pages), 1)
            self.assertIsNotNone(
                ev_store.verify_snippet(
                    "32.5% increase in root hydraulic conductivity (n=24 plants, ANOVA p < 0.0005)",
                    doi=doi_md,
                    title=title_md,
                )
            )

            # 4. Cancel endpoint skips pending waiter
            req_skip = "ft_skip_003"
            h_skip = fulltext_bridge.begin(self._tab_id, request_id=req_skip, metadata={"doi": "10.1000/skip"})
            r_cancel = client.post(
                f"/api/chat/tabs/{self._tab_id}/fulltext/cancel",
                headers=headers,
                json={"request_id": req_skip, "reason": "skipped in extension"},
            )
            self.assertEqual(r_cancel.status_code, 200)
            self.assertEqual(r_cancel.json()["cancelled"], 1)
            ok_s, path_s, msg_s = fulltext_bridge.wait(self._tab_id, h_skip, timeout=1.0)
            self.assertFalse(ok_s)
            self.assertEqual(path_s, "")
            self.assertIn("skipped", msg_s)

            # Submitting when no waiter exists returns 409 Conflict
            r_conflict = client.post(
                f"/api/chat/tabs/{self._tab_id}/fulltext/submit",
                headers=headers,
                json={"content_text": article_md},
            )
            self.assertEqual(r_conflict.status_code, 409)

    def test_developer_dialog_tool_pool_and_bridge_mcp_self_checks_pass(self):
        from src.ui.components.developer_dialog import DeveloperDialog

        logs = []
        dlg = DeveloperDialog.__new__(DeveloperDialog)
        dlg._log = lambda msg, level="INFO": logs.append((level, msg))

        dlg._test_tool_pool()
        dlg._test_bridge_and_mcp()

        fails = [(lvl, msg) for lvl, msg in logs if lvl == "FAIL"]
        self.assertEqual(fails, [], f"Developer self-checks reported FAILs: {fails}")
        self.assertTrue(any("Tool pool OK." in msg for _lvl, msg in logs))
        self.assertTrue(any("Bridge & MCP Server OK." in msg for _lvl, msg in logs))

    def test_extension_v1_1_manifest_and_store_zip_packer(self):
        from pathlib import Path
        import zipfile
        from build_support import pack_extension

        manifest = pack_extension.validate_manifest(pack_extension.EXT_DIR)
        self.assertEqual(manifest["version"], "1.1.0")
        self.assertEqual(manifest["default_locale"], "en")
        descs = pack_extension._resolve_i18n_field(pack_extension.EXT_DIR, manifest["description"])
        self.assertIn("en", descs)
        self.assertIn("zh_CN", descs)
        for loc, text in descs.items():
            self.assertLessEqual(len(text), pack_extension.MAX_CWS_DESCRIPTION_CHARS)
            self.assertNotIn("Python/R", text)

        out_zip = Path(self._tmp.name) / "ext_test.zip"
        built_path, entries = pack_extension.pack_extension(pack_extension.EXT_DIR, out_zip)
        self.assertTrue(built_path.is_file())
        self.assertIn("manifest.json", entries)
        self.assertIn("_locales/en/messages.json", entries)
        self.assertIn("_locales/zh_CN/messages.json", entries)
        self.assertFalse(
            any(
                e.startswith("tests/") or e in ("README.md", "PRIVACY.md", "STORE_LISTING.md")
                for e in entries
            )
        )
        with zipfile.ZipFile(built_path) as zf:
            self.assertIn("sidepanel/sidepanel.js", zf.namelist())

    def test_chat_tool_close_all_tabs_resets_to_single_clean_tab(self):
        from src.core import chat_session
        from src.tools.chat_tool import ChatTool

        cleared_ids = []
        saved_manifests = []
        with (
            mock.patch.object(chat_session, "load_manifest", return_value=(None, [])),
            mock.patch.object(chat_session, "save_manifest", side_effect=lambda *a, **kw: saved_manifests.append((a, kw))),
            mock.patch.object(chat_session, "clear_tab", side_effect=lambda tid: cleared_ids.append(tid)),
            mock.patch.object(chat_session, "save_tab"),
            mock.patch.object(chat_session, "register_flush_hook"),
        ):
            tool = ChatTool()
            widget = tool.get_ui_widget()
            self.addCleanup(widget.deleteLater)
            t1 = tool._tabs[0]["id"]
            t2 = tool.add_tab("CottonGen", activate=False)
            t3 = tool.add_tab("TAIR Search", activate=False)
            self.assertEqual(len(tool._tabs), 3)
            self.assertEqual(tool._tab_bar.count(), 3)

            removed = tool.close_all_tabs(confirm=False)
            self.assertEqual(removed, 3)
            self.assertEqual(len(tool._tabs), 1)
            self.assertEqual(tool._tab_bar.count(), 1)
            self.assertIn(t2, cleared_ids)
            self.assertIn(t3, cleared_ids)
            self.assertIn(t1, cleared_ids)

    def test_first_run_shows_single_unified_welcome_dialog_only_once(self):
        from src.core.config_manager import ConfigManager
        from src.ui.main_window import MainWindow

        calls = []
        mw = MainWindow.__new__(MainWindow)
        mw.show_welcome_dialog = lambda *, mark_seen=False: (calls.append(mark_seen) or True)

        with mock.patch.dict(
            ConfigManager().user_settings,
            {"agreement_accepted": False, "is_first_run": True},
        ):
            self.assertTrue(mw.perform_startup_checks())
            self.assertFalse(mw.show_mandatory_disclaimer())
            self.assertFalse(mw.check_first_run())
        self.assertEqual(calls, [True])


# ============================================================================
# Merged from test_external_read_bridge.py
# ============================================================================

import json
import os
import tempfile
import threading
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.api import api_server
from src.core import external_read_bridge
from src.core.agent.runtime import AgentRuntime
from src.core.agent.tool_pool import build_tool_pool
from tests._helpers import ensure_qapp


class TestExternalReadBridge(unittest.TestCase):
    def setUp(self):
        external_read_bridge.clear_all_state()

    def tearDown(self):
        external_read_bridge.clear_all_state()

    def test_secrets_hard_blocked_and_readonly_file_and_dir_helpers(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = os.path.join(tmp, "config")
            os.makedirs(cfg_dir, exist_ok=True)
            secrets_file = os.path.join(cfg_dir, "secrets.json")
            with open(secrets_file, "w", encoding="utf-8") as f:
                f.write('{"api_key": "secret"}')

            data_dir = os.path.join(tmp, "external_lab_data")
            os.makedirs(data_dir, exist_ok=True)
            csv_file = os.path.join(data_dir, "genes.csv")
            with open(csv_file, "w", encoding="utf-8") as f:
                f.write("Gene,Trait\nOs01g01,fertility\nOs02g02,yield\n")

            with patch.object(external_read_bridge, "BASE_DIR", tmp):
                with self.assertRaises(external_read_bridge.ExternalReadError):
                    external_read_bridge.inspect_target(secrets_file)

                with self.assertRaises(external_read_bridge.ExternalReadError):
                    external_read_bridge.inspect_target(os.path.join(data_dir, "missing.csv"))

                info = external_read_bridge.inspect_target(csv_file, expect_dir=False)
                self.assertEqual(info["target_type"], "file")
                self.assertEqual(info["name"], "genes.csv")
                self.assertGreater(info["size_bytes"], 0)

                read_res = external_read_bridge.read_external_file_content(
                    info["resolved_path"], offset_chars=0, max_chars=25
                )
                self.assertEqual(read_res["status"], "success")
                self.assertTrue(read_res["read_only"])
                self.assertTrue(read_res["truncated"])
                self.assertIn("Gene,Trait", read_res["content"])

                dir_res = external_read_bridge.list_external_directory_entries(data_dir)
                self.assertEqual(dir_res["status"], "success")
                self.assertTrue(dir_res["read_only"])
                self.assertEqual([e["name"] for e in dir_res["entries"]], ["genes.csv"])

    def test_in_turn_wait_signal_grants_reuse_and_revoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = os.path.join(tmp, "lab_folder")
            os.makedirs(data_dir, exist_ok=True)
            f1 = os.path.join(data_dir, "a.tsv")
            f2 = os.path.join(data_dir, "b.tsv")
            with open(f1, "w", encoding="utf-8") as fp:
                fp.write("col1\tcol2\n1\t2\n")
            with open(f2, "w", encoding="utf-8") as fp:
                fp.write("col1\tcol2\n3\t4\n")

            cid = "a" * 32
            info1 = external_read_bridge.inspect_target(f1)
            handle = external_read_bridge.begin(cid, request_id="er_1", metadata=info1)
            self.assertTrue(external_read_bridge.pending(cid, "er_1"))

            result_box = []

            def _waiter():
                result_box.append(external_read_bridge.wait(cid, handle, timeout=5.0))

            t = threading.Thread(target=_waiter, daemon=True)
            t.start()

            ok = external_read_bridge.signal(
                cid, True, scope="session_dir", request_id="er_1", decided_by="browser_extension"
            )
            self.assertTrue(ok)
            t.join(timeout=3.0)
            self.assertEqual(len(result_box), 1)
            approved, scope, _ = result_box[0]
            self.assertTrue(approved)
            self.assertEqual(scope, "session_dir")

            # Directory grant covers both f1 and sibling f2
            self.assertIsNotNone(external_read_bridge.is_authorized(cid, f1))
            grant = external_read_bridge.is_authorized(cid, f2)
            self.assertIsNotNone(grant)
            self.assertEqual(grant["decided_by"], "browser_extension")

            # Revoke clears access immediately
            removed = external_read_bridge.revoke_grant(cid, grant["grant_id"])
            self.assertEqual(removed, 1)
            self.assertIsNone(external_read_bridge.is_authorized(cid, f2))

    def test_agent_runtime_external_read_tool_and_pool_registration(self):
        pool = build_tool_pool(
            None, None, use_academic=False, academic_tags=[], use_external=False, external_names=[]
        )
        self.assertTrue(pool.has("read_external_file"))
        self.assertTrue(pool.has("list_external_directory"))

        with tempfile.TemporaryDirectory() as tmp:
            ext_file = os.path.join(tmp, "notes.txt")
            with open(ext_file, "w", encoding="utf-8") as fp:
                fp.write("External lab notes: line 1\n")

            rt = AgentRuntime.__new__(AgentRuntime)
            rt.conversation_id = "b" * 32
            rt.tab_name = "ExtTest"
            rt._tool_result_chars = 10_000
            rt._record_provenance = lambda *a, **k: None

            # 1) Denied by user
            rt.external_read_waiter = lambda req: (False, "denied", "denied via desktop")
            denied_raw = rt._handle_read_external_file({"path": ext_file, "reason": "Inspect notes"})
            denied = json.loads(denied_raw)
            self.assertEqual(denied["status"], "denied")

            # 2) Approved once -> reads file, then second call prompts again
            calls = []

            def _allow_file(req):
                calls.append(req["resolved_path"])
                external_read_bridge.begin(rt.conversation_id, request_id="r_file", metadata=req)
                external_read_bridge.signal(
                    rt.conversation_id, True, scope="session_file", request_id="r_file", decided_by="desktop"
                )
                return True, "session_file", "approved via desktop"

            rt.external_read_waiter = _allow_file
            ok1 = json.loads(rt._handle_read_external_file({"path": ext_file, "reason": "Inspect notes"}))
            self.assertEqual(ok1["status"], "success")
            self.assertIn("External lab notes", ok1["content"])
            self.assertEqual(len(calls), 1)

            # Second read reuses session_file grant without calling waiter again
            ok2 = json.loads(rt._handle_read_external_file({"path": ext_file, "reason": "Read again"}))
            self.assertEqual(ok2["status"], "success")
            self.assertEqual(len(calls), 1)

    def test_http_api_pending_respond_and_revoke_sync(self):
        client = TestClient(api_server.app)
        tid = "c" * 32
        with tempfile.TemporaryDirectory() as tmp:
            sample = os.path.join(tmp, "reads.fasta")
            with open(sample, "w", encoding="utf-8") as fp:
                fp.write(">seq1\nATGCGTACGT\n")

            info = external_read_bridge.inspect_target(sample)
            handle = external_read_bridge.begin(tid, request_id="er_http_1", metadata={**info, "reason": "Check FASTA"})

            wait_out = []
            t = threading.Thread(target=lambda: wait_out.append(external_read_bridge.wait(tid, handle, timeout=5.0)))
            t.start()

            with patch.dict(api_server.ConfigManager().user_settings, {"api_server_key": "ext-secret"}):
                headers = {"Authorization": "Bearer ext-secret"}
                self.assertEqual(client.get("/api/external-read/pending").status_code, 401)

                p_res = client.get("/api/external-read/pending", headers=headers)
                self.assertEqual(p_res.status_code, 200)
                pdata = p_res.json()
                self.assertEqual(pdata["total"], 1)
                self.assertEqual(pdata["pending"][0]["request_id"], "er_http_1")

                r_res = client.post(
                    f"/api/chat/tabs/{tid}/external-read/respond",
                    json={"request_id": "er_http_1", "approved": True, "scope": "session_file"},
                    headers=headers,
                )
                self.assertEqual(r_res.status_code, 200)
                rdata = r_res.json()
                self.assertTrue(rdata["approved"])
                self.assertEqual(len(rdata["grants"]), 1)
                gid = rdata["grants"][0]["grant_id"]

                t.join(timeout=3.0)
                self.assertEqual(wait_out[0][0], True)
                self.assertEqual(wait_out[0][1], "session_file")

                rev_res = client.post(
                    f"/api/chat/tabs/{tid}/external-read/revoke",
                    json={"grant_id": gid},
                    headers=headers,
                )
                self.assertEqual(rev_res.status_code, 200)
                self.assertEqual(rev_res.json()["revoked"], 1)
                self.assertEqual(rev_res.json()["grants"], [])

    def test_desktop_dialog_auto_closes_when_settled_by_browser(self):
        app = ensure_qapp()
        from src.ui.components.external_read_dialog import ExternalReadRequestDialog

        with tempfile.TemporaryDirectory() as tmp:
            sample = os.path.join(tmp, "matrix.csv")
            with open(sample, "w", encoding="utf-8") as fp:
                fp.write("a,b\n1,2\n")

            cid = "d" * 32
            info = external_read_bridge.inspect_target(sample)
            req = {**info, "request_id": "er_qt_1", "reason": "Analyze external matrix"}
            external_read_bridge.begin(cid, request_id="er_qt_1", metadata=req)

            dlg = ExternalReadRequestDialog(None, data=req, conversation_id=cid)
            dlg.show()
            app.processEvents()
            self.assertFalse(dlg._settled)

            # Simulate approval from browser extension
            external_read_bridge.signal(
                cid, True, scope="once", request_id="er_qt_1", decided_by="browser_extension"
            )
            # Trigger the poll timer slot directly / wait briefly
            if dlg._ext_poll_timer is not None:
                dlg._ext_poll_timer.timeout.emit()
            app.processEvents()
            self.assertTrue(dlg._settled)
            dlg.close()

    def test_session_dir_grant_auto_approves_parallel_siblings_and_persists(self):
        from unittest import mock
        from src.api.gui_chat_bridge import GuiChatBridge
        from src.core import chat_session

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = os.path.join(tmp, "gwas_data")
            sub_dir = os.path.join(data_dir, "nested")
            os.makedirs(sub_dir, exist_ok=True)
            f1 = os.path.join(data_dir, "a.tsv")
            f2 = os.path.join(data_dir, "b.tsv")
            f3 = os.path.join(sub_dir, "c.tsv")
            for p in (f1, f2, f3):
                with open(p, "w", encoding="utf-8") as fp:
                    fp.write("col\n1\n")

            cid = "e" * 32
            with mock.patch.object(chat_session, "BASE_DIR", tmp):
                h1 = external_read_bridge.begin(
                    cid, request_id="er_p1", metadata=external_read_bridge.inspect_target(f1)
                )
                h2 = external_read_bridge.begin(
                    cid, request_id="er_p2", metadata=external_read_bridge.inspect_target(f2)
                )
                h3 = external_read_bridge.begin(
                    cid, request_id="er_p3", metadata=external_read_bridge.inspect_target(f3)
                )

                # Approving session_dir on f1 must immediately wake & auto-approve f2 and nested f3
                ok = external_read_bridge.signal(
                    cid, True, scope="session_dir", request_id="er_p1", decided_by="desktop"
                )
                self.assertTrue(ok)
                self.assertTrue(h1["event"].is_set())
                self.assertTrue(h2["event"].is_set())
                self.assertTrue(h3["event"].is_set())
                self.assertEqual(h2["result"][0], True)
                self.assertEqual(h2["result"][1], "session_dir")
                self.assertEqual(h3["result"][0], True)
                self.assertEqual(h3["result"][1], "session_dir")
                self.assertEqual(external_read_bridge.list_pending(cid), [])

                # Simulate process restart: clear in-memory caches and verify persisted grant re-hydrates
                external_read_bridge.clear_all_state()
                rehydrated = external_read_bridge.is_authorized(cid, f3)
                self.assertIsNotNone(rehydrated)
                self.assertEqual(rehydrated["scope"], "session_dir")

                # Revoking persists removal too
                self.assertEqual(external_read_bridge.revoke_grant(cid), 1)
                external_read_bridge.clear_all_state()
                self.assertIsNone(external_read_bridge.is_authorized(cid, f3))

        # Status-msg banners must route as status events, never leaked as delta content
        bridge = GuiChatBridge.instance()
        tid = "f" * 32
        bridge.register_turn_waiter(tid, with_stream=True)
        q = bridge.get_turn_stream_queue(tid)
        bridge.emit_turn_token(
            tid,
            "<div class='status-msg' style='color:#05B8CC;'>📄 Loading 1 attached file(s) into memory...</div>\n\n",
        )
        ev = q.get_nowait()
        self.assertEqual(ev["event"], "status")
        self.assertIn("Loading 1 attached file(s)", ev["detail"])
        bridge.pop_turn_result(tid)


# ============================================================================
# Merged from test_local_media_api.py
# ============================================================================

import base64
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from src.api import api_server
from src.core import chat_assets, workspace_files, workspace_refs

_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class _FakeConfigManager:
    def __init__(self):
        self.user_settings = {"api_server_key": "media-secret"}


class TestLocalMediaApi(unittest.TestCase):
    def test_serves_workspace_asset_and_output_images_and_blocks_escapes(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as outside:
            asset_dir = os.path.join(tmp, "scholar_workspace", "assets", "d4")
            os.makedirs(asset_dir, exist_ok=True)
            asset_png = os.path.join(asset_dir, "d4c6cd0c.png")
            with open(asset_png, "wb") as f:
                f.write(_TINY_PNG)

            out_dir = os.path.join(tmp, "scholar_workspace", "outputs", "tab_demo")
            os.makedirs(out_dir, exist_ok=True)
            out_svg = os.path.join(out_dir, "fig.svg")
            with open(out_svg, "w", encoding="utf-8") as f:
                f.write('<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>')

            secret_txt = os.path.join(out_dir, "notes.txt")
            with open(secret_txt, "w", encoding="utf-8") as f:
                f.write("not an image")

            outside_png = os.path.join(outside, "leak.png")
            with open(outside_png, "wb") as f:
                f.write(_TINY_PNG)

            symlink_png = os.path.join(asset_dir, "link.png")
            try:
                os.symlink(outside_png, symlink_png)
                has_symlink = True
            except OSError:
                has_symlink = False

            with (
                mock.patch.object(chat_assets, "BASE_DIR", tmp),
                mock.patch.object(workspace_files, "BASE_DIR", tmp),
                mock.patch.object(workspace_refs, "BASE_DIR", tmp),
                mock.patch.object(api_server, "ConfigManager", _FakeConfigManager),
            ):
                client = TestClient(api_server.app)
                headers = {"Authorization": "Bearer media-secret"}
                asset_uri = Path(asset_png).as_uri()
                svg_uri = Path(out_svg).as_uri()

                # 1. Auth enforced
                unauth = client.get("/api/media/local", params={"file_uri": asset_uri})
                self.assertEqual(unauth.status_code, 401)

                # 2. JSON mode returns data_url & base64 for scholar_workspace/assets image
                resp_json = client.get(
                    "/api/media/local",
                    params={"file_uri": asset_uri, "mode": "json"},
                    headers=headers,
                )
                self.assertEqual(resp_json.status_code, 200)
                payload = resp_json.json()
                self.assertTrue(payload["ok"])
                self.assertEqual(payload["content_type"], "image/png")
                self.assertEqual(base64.b64decode(payload["content_base64"]), _TINY_PNG)
                self.assertTrue(payload["data_url"].startswith("data:image/png;base64,"))

                # 3. Raw mode returns image bytes + nosniff
                resp_raw = client.get(
                    "/api/media/local",
                    params={"file_uri": asset_uri, "mode": "raw"},
                    headers=headers,
                )
                self.assertEqual(resp_raw.status_code, 200)
                self.assertEqual(resp_raw.content, _TINY_PNG)
                self.assertEqual(resp_raw.headers.get("x-content-type-options"), "nosniff")

                # 4. SVG raw mode sets CSP sandbox
                resp_svg = client.get(
                    "/api/media/local",
                    params={"file_uri": svg_uri, "mode": "raw"},
                    headers=headers,
                )
                self.assertEqual(resp_svg.status_code, 200)
                self.assertIn("image/svg+xml", resp_svg.headers.get("content-type", ""))
                self.assertEqual(resp_svg.headers.get("content-security-policy"), "sandbox")

                # 5. Non-image file inside workspace rejected (400)
                resp_txt = client.get(
                    "/api/media/local",
                    params={"file_uri": Path(secret_txt).as_uri()},
                    headers=headers,
                )
                self.assertEqual(resp_txt.status_code, 400)

                # 6. File outside workspace rejected (400)
                resp_out = client.get(
                    "/api/media/local",
                    params={"file_uri": Path(outside_png).as_uri()},
                    headers=headers,
                )
                self.assertEqual(resp_out.status_code, 400)

                # 7. Symlink escape rejected (400)
                if has_symlink:
                    resp_sym = client.get(
                        "/api/media/local",
                        params={"file_uri": Path(symlink_png).as_uri()},
                        headers=headers,
                    )
                    self.assertEqual(resp_sym.status_code, 400)

                # 8. Missing image inside workspace returns 404
                missing_uri = Path(os.path.join(asset_dir, "missing.png")).as_uri()
                resp_404 = client.get(
                    "/api/media/local",
                    params={"file_uri": missing_uri},
                    headers=headers,
                )
                self.assertEqual(resp_404.status_code, 404)

                # 9. resolve_open_target also accepts scholar_workspace/assets image URIs
                resolved, is_dir = workspace_files.resolve_open_target(file_uri=asset_uri)
                self.assertEqual(os.path.abspath(resolved), os.path.abspath(asset_png))
                self.assertFalse(is_dir)


# ============================================================================
# Merged from test_mcp_server.py
# ============================================================================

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

        # 5. tools/list contains all 7 bridge tools + academic tools without duplicates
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
            "navis_run_research",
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

    def test_mcp_navis_run_research_delegation_headless_and_gui_bridge(self):
        from src.core.core_task import TaskState
        from src.task import chat_tasks

        # 1. Validation: empty query & invalid tab_id
        raw_empty, err_empty = mcp_server.call_mcp_tool("navis_run_research", {"query": "   "})
        self.assertTrue(err_empty)
        self.assertEqual(json.loads(raw_empty)["status"], "error")

        raw_bad_tab, err_bad_tab = mcp_server.call_mcp_tool(
            "navis_run_research", {"query": "test", "tab_id": "../../bad"}
        )
        self.assertTrue(err_bad_tab)
        self.assertEqual(json.loads(raw_bad_tab)["status"], "error")

        # 2. Headless delegation path: runs ChatGenerationTask with auto_confirm_deep_plan=True
        #    and collects sandbox output artifacts
        captured_kwargs = {}
        saved_tabs = {}
        manifest_entries = []

        class _FakeChatTask:
            def __init__(self, task_id, task_queue, kwargs):
                captured_kwargs.update(kwargs)
                self._q = task_queue
                self._kwargs = kwargs

            def run(self):
                workspace_files.write_file(
                    "volcano.png",
                    "fake-png-bytes",
                    scope=workspace_files.SCOPE_OUTPUT,
                    tab_name=self._kwargs["tab_name"],
                    conversation_id=self._kwargs["conversation_id"],
                )
                self._q.put({
                    "state": TaskState.PROCESSING.value,
                    "payload": {
                        "event": "answer_final",
                        "text": "WRKY33 activates defense genes [1].",
                        "references": [{"id": 1, "title": "Plant Defense", "doi": "10.1000/wrky33"}],
                    },
                })
                self._q.put({
                    "state": TaskState.PROCESSING.value,
                    "payload": {
                        "event": "usage",
                        "prompt_tokens": 120,
                        "completion_tokens": 45,
                        "estimated": False,
                        "elapsed_ms": 320,
                    },
                })
                self._q.put({"state": TaskState.SUCCESS.value, "payload": "done"})

            def cancel(self):
                pass

        def _fake_load_manifest():
            return (manifest_entries[0]["id"] if manifest_entries else None, list(manifest_entries))

        def _fake_save_manifest(active_id, entries):
            manifest_entries[:] = list(entries)

        def _fake_save_tab(tid, msgs, name=""):
            saved_tabs[tid] = {"messages": list(msgs), "name": name}

        def _fake_load_tab(tid):
            return list((saved_tabs.get(tid) or {}).get("messages") or [])

        with (
            mock.patch.object(mcp_server, "_get_attached_gui_bridge", return_value=None),
            mock.patch.object(
                mcp_server,
                "_resolve_headless_llm_configs",
                return_value=({"id": "p1", "model_name": "gemini-2.5-pro", "base_url": "https://example.com"}, None),
            ),
            mock.patch.object(chat_tasks, "ChatGenerationTask", _FakeChatTask),
            mock.patch.object(workspace_files, "BASE_DIR", self._tmp.name),
            mock.patch.object(chat_session, "load_manifest", side_effect=_fake_load_manifest),
            mock.patch.object(chat_session, "save_manifest", side_effect=_fake_save_manifest),
            mock.patch.object(chat_session, "save_tab", side_effect=_fake_save_tab),
            mock.patch.object(chat_session, "load_tab", side_effect=_fake_load_tab),
            mock.patch.object(chat_session, "load_tab_payload", return_value=None),
        ):
            raw_res, is_err = mcp_server.call_mcp_tool(
                "navis_run_research",
                {
                    "query": "Summarize WRKY33 regulation in plant immunity and plot results",
                    "deep_mode": True,
                    "language": "zh",
                },
            )
            self.assertFalse(is_err, raw_res)
            data = json.loads(raw_res)
            self.assertEqual(data["status"], "success")
            self.assertEqual(data["execution_mode"], "headless_pipeline")
            self.assertTrue(data["deep_mode"])
            self.assertTrue(captured_kwargs.get("auto_confirm_deep_plan"))
            self.assertTrue(captured_kwargs.get("deep_mode"))
            self.assertIn("WRKY33 activates defense genes", data["answer"])
            self.assertEqual(len(data["references"]), 1)
            self.assertEqual(data["usage"]["prompt_tokens"], 120)
            self.assertTrue(any(f["relative_path"] == "volcano.png" for f in data["output_files"]))
            # Persisted both user and assistant turns in chat_session
            self.assertEqual(len(saved_tabs[data["tab_id"]]["messages"]), 2)

        # 3. GUI bridge delegation path: forwards auto_confirm_deep_plan=True to attached GUI
        gui_calls = {}

        class _FakeGuiBridge:
            def create_tab(self, name=None, web_context=None):
                return {"id": "abcdef0123456789abcdef0123456789", "name": name or "MCP Research"}

            def send_message_in_gui_tab(self, tab_id, prompt, **kwargs):
                gui_calls["tab_id"] = tab_id
                gui_calls["prompt"] = prompt
                gui_calls["kwargs"] = kwargs
                return {
                    "ok": True,
                    "status": "done",
                    "message": {
                        "content": "Synthesized GUI research result [1].",
                        "references": [{"id": 1, "title": "GUI Paper"}],
                        "follow_ups": ["Check downstream targets?"],
                        "usage": {"prompt_tokens": 50, "completion_tokens": 30},
                    },
                }

        with (
            mock.patch.object(mcp_server, "_get_attached_gui_bridge", return_value=_FakeGuiBridge()),
            mock.patch.object(workspace_files, "BASE_DIR", self._tmp.name),
        ):
            raw_gui, is_err_gui = mcp_server.call_mcp_tool(
                "navis_run_research",
                {"query": "Deep review of auxin transport", "deep_mode": True},
            )
            self.assertFalse(is_err_gui, raw_gui)
            gui_data = json.loads(raw_gui)
            self.assertEqual(gui_data["status"], "success")
            self.assertEqual(gui_data["execution_mode"], "gui_bridge")
            self.assertTrue(gui_calls["kwargs"]["auto_confirm_deep_plan"])
            self.assertTrue(gui_calls["kwargs"]["deep_mode"])
            self.assertEqual(gui_data["answer"], "Synthesized GUI research result [1].")
            self.assertEqual(gui_data["follow_ups"], ["Check downstream targets?"])


# ============================================================================
# Merged from test_extension_store.py
# ============================================================================

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests._helpers import ensure_qapp, use_language


class TestExtensionStore(unittest.TestCase):
    def test_store_url_resolution_and_host_allowlist(self):
        from src.core import extension_store

        # Built-in ID resolution
        with (
            mock.patch.object(extension_store, "CHROME_WEB_STORE_ID", "a" * 32),
            mock.patch.object(extension_store, "EDGE_ADDONS_ID", "b" * 32),
            mock.patch.dict(os.environ, {}, clear=False),
        ):
            chrome_url = extension_store.get_store_url("chrome")
            edge_url = extension_store.get_store_url("edge")
            self.assertEqual(
                chrome_url,
                f"https://chromewebstore.google.com/detail/scholar-navis-web-guide/{'a' * 32}",
            )
            self.assertEqual(
                edge_url,
                f"https://microsoftedge.microsoft.com/addons/detail/scholar-navis-web-guide/{'b' * 32}",
            )

        # Untrusted host in settings or env must be rejected
        bad_settings = {
            "chrome_extension_store_url": "https://evil.example.com/fake.crx",
            "edge_extension_store_url": "http://microsoftedge.microsoft.com/addons/detail/x",
        }
        with (
            mock.patch.object(extension_store, "CHROME_WEB_STORE_ID", ""),
            mock.patch.object(extension_store, "EDGE_ADDONS_ID", ""),
        ):
            self.assertEqual(extension_store.get_store_url("chrome", settings=bad_settings), "")
            self.assertEqual(extension_store.get_store_url("edge", settings=bad_settings), "")

        # Official store HTTPS URL in settings is accepted
        good_settings = {
            "chrome_extension_store_url": "https://chromewebstore.google.com/detail/scholar-navis/xyz",
            "edge_extension_store_url": "https://microsoftedge.microsoft.com/addons/detail/scholar-navis/abc",
        }
        self.assertEqual(
            extension_store.get_store_url("chrome", settings=good_settings),
            good_settings["chrome_extension_store_url"],
        )
        self.assertEqual(
            extension_store.get_store_url("edge", settings=good_settings),
            good_settings["edge_extension_store_url"],
        )

    def test_open_store_page_blocks_non_official_url_and_launches_browser(self):
        from src.core import extension_store

        ok, msg = extension_store.open_store_page("chrome", "https://malicious.example/install")
        self.assertFalse(ok)
        self.assertIn("non-official", msg)

        official = "https://chromewebstore.google.com/detail/scholar-navis-web-guide/abcdef"
        with (
            mock.patch.object(extension_store, "detect_browser_executable", return_value=""),
            mock.patch("src.core.extension_store.webbrowser.open", return_value=True) as m_open,
        ):
            ok2, detail = extension_store.open_store_page("chrome", official)
            self.assertTrue(ok2)
            self.assertEqual(detail, "default-browser")
            m_open.assert_called_once_with(official, new=2)

    def test_local_extension_dir_version_and_store_assets(self):
        from build_support import pack_extension
        from src.core import extension_store

        ext_dir = extension_store.find_local_extension_dir()
        self.assertIsNotNone(ext_dir)
        self.assertTrue((ext_dir / "manifest.json").is_file())
        self.assertEqual(extension_store.read_local_extension_version(), "1.1.0")

        with tempfile.TemporaryDirectory() as tmp:
            assets = pack_extension.export_store_assets(Path(tmp))
            names = {p.name for p in assets}
            self.assertIn("chrome_store_icon_128x128.png", names)
            self.assertIn("edge_store_logo_300x300.png", names)

    def test_settings_api_section_install_buttons_and_i18n(self):
        ensure_qapp()
        from PySide6.QtWidgets import QVBoxLayout, QWidget
        from src.core.i18n import tr
        from src.tools.settings_sections.env_section import EnvSectionMixin

        class _Harness(EnvSectionMixin):
            def __init__(self, user_settings):
                self.config = type("Cfg", (), {"user_settings": dict(user_settings)})()
                self.widget = QWidget()
                self.layout = QVBoxLayout(self.widget)

        with use_language("zh_CN"):
            for key in (
                "Browser Extension:",
                "Install for Chrome",
                "Install for Edge",
                "Local / Offline Install",
                "Chrome Web Store",
                "Microsoft Edge Add-ons",
                "Open Extension Folder",
            ):
                self.assertNotEqual(tr(key), key, f"Missing zh_CN translation for {key!r}")

            h = _Harness({
                "chrome_extension_store_url": "https://chromewebstore.google.com/detail/scholar-navis/test123",
            })
            h.init_api_server_section()
            try:
                self.assertEqual(h.btn_install_chrome_ext.text(), "安装 Chrome 扩展")
                self.assertEqual(h.btn_install_edge_ext.text(), "安装 Edge 扩展")
                self.assertEqual(h.btn_local_browser_ext.text(), "本地 / 离线安装")

                with (
                    mock.patch("src.core.extension_store.open_store_page", return_value=(True, "chrome")) as m_open,
                    mock.patch("src.ui.components.toast.ToastManager.show"),
                ):
                    h._on_install_browser_extension("chrome")
                    m_open.assert_called_once_with(
                        "chrome",
                        "https://chromewebstore.google.com/detail/scholar-navis/test123",
                    )
                    self.assertIn("Chrome 应用商店", h.lbl_ext_install_status.text())

                # Edge URL not configured yet -> opens local/offline guide dialog instead of failing
                with mock.patch.object(h, "_show_extension_install_dialog") as m_dlg:
                    h._on_install_browser_extension("edge")
                    m_dlg.assert_called_once_with(preferred_browser="edge", store_pending=True)
            finally:
                h.widget.deleteLater()


# ============================================================================
# Merged from test_web_guide_sync.py
# ============================================================================

import json
import os
import queue
import socket
import tempfile
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from src.api import api_server
from src.api.gui_chat_bridge import GuiChatBridge
from src.core import chat_assets, chat_session, chat_store
from src.core.core_task import TaskState
from src.core.web_guide_sync import (
    build_web_guide_instruction,
    format_web_context_for_prompt,
    parse_web_guide_plan,
    render_plan_markdown,
    resolve_web_guide_tool_flags,
)


class TestWebGuideSync(unittest.TestCase):
    def test_chat_store_tab_payload_roundtrip_and_compression(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_file = os.path.join(tmp, "session.sqlite3")
            conn = chat_store.create_database(
                db_file, fmt=chat_store.FORMAT_CHAT_TABS, kind=chat_store.KIND_SESSION, wal=True
            )
            tab_id = chat_session.new_tab_id()
            small_payload = {"topUrl": "https://www.cottongen.org", "topTitle": "CottonGen"}
            large_payload = {
                "topUrl": "https://www.cottongen.org/tools/blast",
                "menusDigest": "\n".join(f"- Menu Item {i}" for i in range(180)),
                "formsDigest": "\n".join(f"- <select> opt_{i}" for i in range(180)),
            }

            chat_store.put_tab_payload(conn, tab_id, "small", small_payload)
            chat_store.put_tab_payload(conn, tab_id, "large", large_payload)
            chat_store.put_tab_payload(conn, tab_id, "text_note", "plain-note")
            conn.close()

            # Simulate restart by reopening database from disk
            reopened = chat_store.connect(db_file, readonly=True)
            try:
                self.assertEqual(chat_store.read_tab_payload(reopened, tab_id, "small"), small_payload)
                self.assertEqual(chat_store.read_tab_payload(reopened, tab_id, "large"), large_payload)
                self.assertEqual(chat_store.read_tab_payload(reopened, tab_id, "text_note"), "plain-note")
                self.assertIsNone(chat_store.read_tab_payload(reopened, tab_id, "missing"))
            finally:
                reopened.close()

    def test_web_guide_tool_flags_split_partition(self):
        class FakeSkillMgr:
            academic_schemas = {
                "search_academic_literature": {
                    "function": {"description": "Search papers [Tags: Literature]"}
                },
                "query_uniprot": {
                    "function": {"description": "Query UniProt [Tags: Bioinformatics, Proteomics]"}
                },
                "plot_chart": {
                    "function": {"description": "Render plot [Tags: Visualization]"}
                },
            }

        mgr = FakeSkillMgr()

        # Legacy fallback when split flags are omitted
        self.assertEqual(
            resolve_web_guide_tool_flags(mgr, use_academic_agent=True, use_external_tools=False),
            (True, [], False),
        )
        self.assertEqual(
            resolve_web_guide_tool_flags(mgr, use_literature_tools=False, use_other_tools=False),
            (False, [], False),
        )
        self.assertEqual(
            resolve_web_guide_tool_flags(mgr, use_literature_tools=True, use_other_tools=False),
            (True, ["Literature"], False),
        )
        self.assertEqual(
            resolve_web_guide_tool_flags(mgr, use_literature_tools=True, use_other_tools=True),
            (True, [], False),
        )
        use_acad, tags, use_ext = resolve_web_guide_tool_flags(
            mgr, use_literature_tools=False, use_other_tools=True
        )
        self.assertTrue(use_acad)
        self.assertFalse(use_ext)
        self.assertNotIn("Literature", tags)
        self.assertEqual(tags, ["Bioinformatics", "Proteomics", "Visualization"])

    def test_web_guide_sync_parsing_and_formatting(self):
        ctx = {
            "topUrl": "https://www.cottongen.org/blast",
            "topTitle": "CottonGen BLAST",
            "siteOrigin": "https://www.cottongen.org",
            "siteToolsDigest": "1. BLAST+ -> https://www.cottongen.org/blast",
            "menusDigest": '- [Tools > BLAST+] url="https://www.cottongen.org/blast" selector="#blast"',
            "formsDigest": '- <select> "Database" selector="#db" frame_id=0 current="" (2 options): TM-1 v2.1 (value="tm1_v2")',
            "activeGuide": {"active": True, "summary": "选择 TM-1", "currentIndex": 0, "steps": [{"title": "Step 1"}]},
        }
        prompt_block = format_web_context_for_prompt(ctx)
        self.assertIn("CottonGen BLAST", prompt_block)
        self.assertIn("TM-1 v2.1", prompt_block)
        self.assertIn("step 1/1", prompt_block)
        self.assertIn("human-readable display text", prompt_block)

        self.assertIn("WEB GUIDE SYNC MODE — WITH SCHOLAR NAVIS TOOLS", build_web_guide_instruction(use_tools=True))
        self.assertIn("WEB GUIDE SYNC MODE — FAST GUIDANCE", build_web_guide_instruction(use_tools=False))

        en_no_lit = build_web_guide_instruction(
            use_tools=True, use_literature=False, use_other=True, language="en"
        )
        self.assertIn("DISABLED by the user", en_no_lit)
        self.assertIn("in clear English", en_no_lit)
        self.assertIn("NEVER raw internal enum numbers", en_no_lit)

        # Pure JSON plan with value_label preserved
        pure_json = """<think>check</think>{"reply": "请选择 TM-1 v2.1", "summary": "运行 BLAST", "field_recommendations": [{"field_label": "Database", "selector": "#db", "frame_id": 0, "recommended_value": "tm1_v2", "recommended_label": "TM-1 v2.1", "reason": "最新版参考基因组"}], "guide_steps": [{"step_number": 1, "title": "选库", "instruction": "选 TM-1 v2.1", "action_type": "select", "selector": "#db", "value": "tm1_v2", "value_label": "TM-1 v2.1"}]}"""
        plan1, prose1 = parse_web_guide_plan(pure_json)
        self.assertIsNotNone(plan1)
        self.assertEqual(prose1, "")
        self.assertEqual(plan1["field_recommendations"][0]["recommended_value"], "tm1_v2")
        self.assertEqual(plan1["guide_steps"][0]["value_label"], "TM-1 v2.1")
        md1 = render_plan_markdown(plan1, prose1)
        self.assertIn("请选择 TM-1 v2.1", md1)
        self.assertIn("### 表单参数建议", md1)
        self.assertIn("### 操作引导步骤", md1)

        # Markdown + tool results + trailing ```json block
        mixed = (
            "已检索 GhMYB25 相关文献 [1]。\n\n"
            "```json\n"
            '{"summary": "定位 BLAST", "recommended_tool": {"title": "BLAST+", "url": "https://www.cottongen.org/blast", "menu_path": "Tools > BLAST+"}, "guide_steps": [{"step_number": 1, "title": "打开", "instruction": "点击菜单", "selector": "#blast"}]}\n'
            "```"
        )
        plan2, prose2 = parse_web_guide_plan(mixed)
        self.assertIsNotNone(plan2)
        self.assertEqual(prose2, "已检索 GhMYB25 相关文献 [1]。")
        self.assertEqual(plan2["recommended_tool"]["title"], "BLAST+")
        md2 = render_plan_markdown(plan2, prose2)
        self.assertIn("已检索 GhMYB25 相关文献 [1]。", md2)
        self.assertIn("[BLAST+](https://www.cottongen.org/blast)", md2)

    def test_default_port_48600_and_port_availability_probe(self):
        self.assertEqual(api_server.DEFAULT_API_PORT, 48600)

        # Invalid ports
        inv0 = api_server.check_port_availability("127.0.0.1", 0)
        self.assertEqual(inv0["status"], "invalid")
        self.assertFalse(inv0["available"])

        inv_hi = api_server.check_port_availability("127.0.0.1", 70000)
        self.assertEqual(inv_hi["status"], "invalid")
        self.assertFalse(inv_hi["available"])

        # Occupied vs Free using an ephemeral localhost socket
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        bound_port = sock.getsockname()[1]
        try:
            with mock.patch.object(api_server, "get_embedded_server_address", return_value=None):
                occ = api_server.check_port_availability("127.0.0.1", bound_port)
                self.assertEqual(occ["status"], "occupied")
                self.assertFalse(occ["available"])
        finally:
            sock.close()

        with mock.patch.object(api_server, "get_embedded_server_address", return_value=None):
            free = api_server.check_port_availability("127.0.0.1", bound_port)
            self.assertEqual(free["status"], "free")
            self.assertTrue(free["available"])

        # Self-bound embedded server report
        with mock.patch.object(api_server, "get_embedded_server_address", return_value=("127.0.0.1", 48600)):
            self_res = api_server.check_port_availability("127.0.0.1", 48600)
            self.assertEqual(self_res["status"], "self")
            self.assertTrue(self_res["available"])

    def test_api_tab_sync_endpoints_persist_history_and_web_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            bridge = GuiChatBridge.instance()
            prev_tool = bridge._chat_tool
            prev_disp = bridge._dispatcher
            bridge._chat_tool = None
            bridge._dispatcher = None

            class FakeConfigManager:
                def __init__(self):
                    self.user_settings = {
                        "chat_llm_id": "prov1",
                        "chat_trans_llm_id": "",
                        "api_server_key": "",
                    }

                def load_llm_configs(self):
                    return [{"id": "prov1", "name": "MockProvider", "model_name": "mock-model"}]

                def effective_model_name(self, cfg, pid):
                    return cfg.get("model_name") or "mock-model"

            class FakeChatTask:
                captured_kwargs = []

                def __init__(self, task_id, task_queue, kwargs):
                    self.task_id = task_id
                    self.q = task_queue
                    self.kwargs = kwargs
                    FakeChatTask.captured_kwargs.append(kwargs)

                def run(self):
                    body = (
                        "根据文献，GhMYB25 参与棉纤维起始调控 [1]。\n\n"
                        "```json\n"
                        "{\n"
                        '  "summary": "CottonGen 基因比对",\n'
                        '  "recommended_tool": {"title": "BLAST+", "url": "https://www.cottongen.org/blast", "menu_path": "Tools > BLAST+"},\n'
                        '  "guide_steps": [{"step_number": 1, "title": "选库", "instruction": "选择 TM-1 v2.1", "selector": "#db", "frame_id": 0, "value": "tm1_v2", "value_label": "TM-1 v2.1"}]\n'
                        "}\n"
                        "```"
                    )
                    self.q.put(
                        {
                            "type": "state",
                            "state": TaskState.SUCCESS.value,
                            "payload": body,
                        }
                    )

            with (
                mock.patch.object(chat_session, "BASE_DIR", tmp),
                mock.patch.object(chat_assets, "BASE_DIR", tmp),
                mock.patch.object(api_server, "ConfigManager", FakeConfigManager),
                mock.patch.object(api_server, "ChatGenerationTask", FakeChatTask),
            ):
                client = TestClient(api_server.app)

                # 1. System state reports gui_attached=False in headless mode
                st = client.get("/api/state")
                self.assertEqual(st.status_code, 200)
                self.assertFalse(st.json()["gui_attached"])

                # 2. Create tab with initial browser web_context
                web_ctx = {
                    "topUrl": "https://www.cottongen.org",
                    "topTitle": "CottonGen Home",
                    "siteOrigin": "https://www.cottongen.org",
                    "menusDigest": '- [Tools > BLAST+] selector="#blast"',
                }
                created = client.post(
                    "/api/chat/tabs",
                    json={"name": "www.cottongen.org", "web_context": web_ctx},
                )
                self.assertEqual(created.status_code, 200)
                tab_id = created.json()["id"]

                # 3. Listing tabs exposes persisted web context flag
                listed = client.get("/api/chat/tabs")
                self.assertEqual(listed.status_code, 200)
                tab_entry = next(t for t in listed.json()["tabs"] if t["id"] == tab_id)
                self.assertTrue(tab_entry["has_web_context"])
                self.assertEqual(tab_entry["web_site"], "CottonGen Home")

                # 4. Update web context & send turn with split tools (Literature OFF, Other ON)
                updated_ctx = {**web_ctx, "topUrl": "https://www.cottongen.org/blast"}
                ctx_res = client.post(
                    f"/api/chat/tabs/{tab_id}/web_context",
                    json={"web_context": updated_ctx},
                )
                self.assertEqual(ctx_res.status_code, 200)

                msg_res = client.post(
                    f"/api/chat/tabs/{tab_id}/messages",
                    json={
                        "prompt": "帮我查 GhMYB25 并指导我用 BLAST+",
                        "use_literature_tools": False,
                        "use_other_tools": True,
                        "language": "en",
                    },
                )
                self.assertEqual(msg_res.status_code, 200)
                payload = msg_res.json()
                self.assertTrue(payload["ok"])
                self.assertEqual(payload["message"]["web_guide_plan"]["recommended_tool"]["title"], "BLAST+")
                self.assertEqual(payload["message"]["web_guide_plan"]["guide_steps"][0]["value_label"], "TM-1 v2.1")
                self.assertIn("根据文献，GhMYB25 参与棉纤维起始调控", payload["message"]["content"])
                self.assertTrue(FakeChatTask.captured_kwargs)
                last_kwargs = FakeChatTask.captured_kwargs[-1]
                self.assertEqual(last_kwargs["use_academic_agent"], True)
                self.assertEqual(last_kwargs["deep_mode"], False)
                self.assertTrue(last_kwargs["academic_tags"])
                self.assertNotIn("Literature", last_kwargs["academic_tags"])
                self.assertEqual(last_kwargs["web_guide_context"]["topUrl"], "https://www.cottongen.org/blast")

                # 5. Simulate restart recovery: clear in-memory version cache & read from SQLite via GET /api/chat/tabs/{tab_id}
                bridge._tab_versions.clear()
                tab_state = client.get(f"/api/chat/tabs/{tab_id}")
                self.assertEqual(tab_state.status_code, 200)
                body = tab_state.json()
                self.assertEqual(len(body["messages"]), 2)
                self.assertEqual(body["web_context"]["topUrl"], "https://www.cottongen.org/blast")
                self.assertEqual(body["messages"][1]["web_guide_plan"]["guide_steps"][0]["selector"], "#db")

                # 6. Clear tab messages
                cleared = client.post(f"/api/chat/tabs/{tab_id}/clear")
                self.assertEqual(cleared.status_code, 200)
                after_clear = client.get(f"/api/chat/tabs/{tab_id}").json()
                self.assertEqual(after_clear["messages"], [])
            bridge._chat_tool = prev_tool
            bridge._dispatcher = prev_disp

    def test_api_tab_sync_streaming_sse_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            bridge = GuiChatBridge.instance()
            prev_tool = bridge._chat_tool
            prev_disp = bridge._dispatcher
            bridge._chat_tool = None
            bridge._dispatcher = None

            class FakeConfigManager:
                def __init__(self):
                    self.user_settings = {
                        "chat_llm_id": "prov1",
                        "chat_trans_llm_id": "",
                        "api_server_key": "",
                    }

                def load_llm_configs(self):
                    return [{"id": "prov1", "name": "MockProvider", "model_name": "mock-model"}]

                def effective_model_name(self, cfg, pid):
                    return cfg.get("model_name") or "mock-model"

            class StreamingFakeTask:
                captured_kwargs = []

                def __init__(self, task_id, task_queue, kwargs):
                    self.q = task_queue
                    StreamingFakeTask.captured_kwargs.append(kwargs)

                def run(self):
                    for tok in (
                        "Initializing...",
                        "[START_LLM_NETWORK]",
                        "<think>先分析",
                        "页面表单</think>",
                        "[CLEAR_SEARCH]",
                        "推荐使用 TM-1 v2.1。",
                    ):
                        self.q.put({"type": "state", "progress": -1, "msg": tok})

                    final_body = (
                        "推荐使用 TM-1 v2.1。\n\n"
                        "```json\n"
                        '{"summary": "选择基因组", "guide_steps": [{"step_number": 1, "title": "选库", "instruction": "选择 TM-1 v2.1", "selector": "#db"}]}\n'
                        "```"
                    )
                    self.q.put(
                        {
                            "type": "state",
                            "state": TaskState.SUCCESS.value,
                            "payload": final_body,
                        }
                    )

            with (
                mock.patch.object(chat_session, "BASE_DIR", tmp),
                mock.patch.object(chat_assets, "BASE_DIR", tmp),
                mock.patch.object(api_server, "ConfigManager", FakeConfigManager),
                mock.patch.object(api_server, "ChatGenerationTask", StreamingFakeTask),
            ):
                client = TestClient(api_server.app)
                created = client.post(
                    "/api/chat/tabs",
                    json={"name": "StreamTab", "web_context": {"topUrl": "https://www.cottongen.org"}},
                )
                self.assertEqual(created.status_code, 200)
                tab_id = created.json()["id"]

                with client.stream(
                    "POST",
                    f"/api/chat/tabs/{tab_id}/messages/stream",
                    json={
                        "prompt": "帮我选基因组库",
                        "use_literature_tools": False,
                        "use_other_tools": True,
                    },
                ) as resp:
                    self.assertEqual(resp.status_code, 200)
                    self.assertIn("text/event-stream", resp.headers.get("content-type", ""))
                    events = []
                    for line in resp.iter_lines():
                        if isinstance(line, bytes):
                            line = line.decode("utf-8")
                        if line.startswith("data:"):
                            events.append(json.loads(line[5:].strip()))

                statuses = [e.get("phase") for e in events if e.get("event") == "status"]
                self.assertIn("thinking", statuses)
                self.assertIn("connecting", statuses)
                self.assertTrue(any(e.get("event") == "clear_status" for e in events))

                reasoning_acc = "".join(e.get("reasoning", "") for e in events if e.get("event") == "delta")
                content_acc = "".join(e.get("content", "") for e in events if e.get("event") == "delta")
                self.assertEqual(reasoning_acc, "先分析页面表单")
                self.assertIn("推荐使用 TM-1 v2.1。", content_acc)

                done_ev = next(e for e in events if e.get("event") == "done")
                self.assertTrue(done_ev["result"]["ok"])
                self.assertEqual(done_ev["result"]["message"]["web_guide_plan"]["summary"], "选择基因组")
                self.assertTrue(StreamingFakeTask.captured_kwargs)
                self.assertNotIn("Literature", StreamingFakeTask.captured_kwargs[-1]["academic_tags"])

                persisted = client.get(f"/api/chat/tabs/{tab_id}").json()
                self.assertEqual(len(persisted["messages"]), 2)
            bridge._chat_tool = prev_tool
            bridge._dispatcher = prev_disp


    def test_chat_generation_task_builds_lit_retrieval_rule_with_and_without_literature_tools(self):
        from src.core.agent.runtime import AgentRuntime
        from src.task.chat_tasks import ChatGenerationTask

        captured_prompts = []

        class StubLLM:
            model_name = "gpt-4o"
            base_url = "https://api.openai.com/v1"
            config_data = {"context_window": 128000}

            def reset(self):
                pass

            def cancel(self):
                pass

            def stream_chat(self, *args, **kwargs):
                return iter(["fallback"])

        def fake_init_llms(task_self):
            task_self.main_llm = StubLLM()
            task_self.trans_llm = None

        def fake_agent_run(rt_self, query, rag_messages, system_prompt, candidate_tools, **kwargs):
            captured_prompts.append((system_prompt, [t.get("function", {}).get("name") for t in candidate_tools]))
            return "ok"

        class StubMCPManager:
            def get_all_tools(self):
                return []

        for academic_tags, expect_lit in (
            (["Literature"], True),
            (["Bio"], False),
        ):
            captured_prompts.clear()
            q = queue.Queue()
            task = ChatGenerationTask(
                task_id=f"lit-rule-{expect_lit}",
                task_queue=q,
                kwargs={
                    "main_config": {"model_name": "gpt-4o", "base_url": "https://api.openai.com/v1"},
                    "messages": [{"role": "user", "content": "Test query on Arabidopsis"}],
                    "use_academic_agent": True,
                    "academic_tags": academic_tags,
                    "use_external_tools": False,
                    "deep_mode": False,
                },
            )
            with (
                mock.patch.object(ChatGenerationTask, "_init_llms", fake_init_llms),
                mock.patch("src.task.chat_tasks.MCPManager.get_instance", return_value=StubMCPManager()),
                mock.patch.object(AgentRuntime, "run", fake_agent_run),
            ):
                result = task._execute()

            self.assertIn("ok", result)
            self.assertEqual(len(captured_prompts), 1)
            sys_prompt, tool_names = captured_prompts[0]
            if expect_lit:
                self.assertIn("search_academic_literature", tool_names)
                self.assertIn("1. LITERATURE RETRIEVAL (CRITICAL):", sys_prompt)
                self.assertNotIn("1. NOTE ON LITERATURE TOOLS:", sys_prompt)
            else:
                self.assertNotIn("search_academic_literature", tool_names)
                self.assertIn("1. NOTE ON LITERATURE TOOLS:", sys_prompt)
                self.assertNotIn("1. LITERATURE RETRIEVAL (CRITICAL):", sys_prompt)


class TestExternalWriteBridgeAndDialog(unittest.TestCase):
    def test_security_guard_fifo_queue_no_caching_and_http_api(self):
        import threading
        import uuid
        from src.core import BASE_DIR, external_write_bridge

        # 1. Hard-block protected config/system/credential paths
        secret_path = os.path.join(BASE_DIR, "config", "secrets.json")
        with self.assertRaises(external_write_bridge.ExternalWriteError):
            external_write_bridge.inspect_write_request(secret_path, "hacked", reason="test")
        if os.name != "nt" and os.path.exists("/etc"):
            with self.assertRaises(external_write_bridge.ExternalWriteError):
                external_write_bridge.inspect_write_request("/etc/hosts", "hacked", reason="test")
        ssh_path = os.path.join(os.path.expanduser("~"), ".ssh", "authorized_keys")
        with self.assertRaises(external_write_bridge.ExternalWriteError):
            external_write_bridge.inspect_write_request(ssh_path, "ssh-rsa ...", reason="test")

        # 2. Three-element audit metadata (Who / Where / What) + Create -> Overwrite -> Append
        with tempfile.TemporaryDirectory() as td:
            target = os.path.join(td, "summary.tsv")
            info_create = external_write_bridge.inspect_write_request(
                target,
                "gene\tlog2fc\nAT1G01010\t2.5\n",
                mode="write",
                reason="Export GWAS candidate table",
                caller_program="Scholar Navis",
                caller_component="AgentRuntime · write_external_file",
                tab_name="GWAS",
            )
            self.assertEqual(info_create["caller_program"], "Scholar Navis")
            self.assertEqual(info_create["caller_component"], "AgentRuntime · write_external_file")
            self.assertEqual(info_create["action_type"], "create")
            self.assertIn("AT1G01010", info_create["content_preview"])
            self.assertEqual(len(info_create["content_sha256"]), 64)

            written = external_write_bridge.execute_approved_write(
                info_create["resolved_path"], "gene\tlog2fc\nAT1G01010\t2.5\n", mode="write"
            )
            self.assertEqual(written["status"], "success")
            self.assertTrue(os.path.isfile(target))

            # Second inspection on same path detects overwrite + existing_size_bytes
            info_overwrite = external_write_bridge.inspect_write_request(
                target, "new content", mode="write", reason="Update table"
            )
            self.assertEqual(info_overwrite["action_type"], "overwrite")
            self.assertGreater(info_overwrite["existing_size_bytes"], 0)

            # Append mode appends cleanly
            info_append = external_write_bridge.inspect_write_request(
                target, "AT2G02020\t1.8\n", mode="append", reason="Append row"
            )
            self.assertEqual(info_append["action_type"], "append")
            external_write_bridge.execute_approved_write(
                info_append["resolved_path"], "AT2G02020\t1.8\n", mode="append"
            )
            with open(target, "r", encoding="utf-8") as fh:
                txt = fh.read()
            self.assertIn("AT1G01010", txt)
            self.assertIn("AT2G02020", txt)

            # 3. FIFO queue + HTTP API pending/respond + deny_all
            cid = uuid.uuid4().hex
            h1 = external_write_bridge.begin(cid, metadata={**info_create, "request_id": "ew-1"})
            h2 = external_write_bridge.begin(cid, metadata={**info_overwrite, "request_id": "ew-2"})
            h3 = external_write_bridge.begin(cid, metadata={**info_append, "request_id": "ew-3"})

            client = TestClient(api_server.app)
            with mock.patch.dict(api_server.ConfigManager().user_settings, {"api_server_key": ""}):
                r_list = client.get(f"/api/external-write/pending?tab_id={cid}")
                self.assertEqual(r_list.status_code, 200)
                items = r_list.json()["pending"]
                self.assertEqual([it["request_id"] for it in items], ["ew-1", "ew-2", "ew-3"])
                self.assertEqual(items[0]["queue_index"], 1)
                self.assertEqual(items[0]["queue_total"], 3)

                # Approve only ew-1 via HTTP API
                r_ok = client.post(
                    f"/api/chat/tabs/{cid}/external-write/respond",
                    json={"approved": True, "request_id": "ew-1"},
                )
                self.assertEqual(r_ok.status_code, 200)
                self.assertEqual(external_write_bridge.wait(h1, timeout=1.0)[0], True)

                # Deny all remaining (ew-2 and ew-3)
                r_deny_all = client.post(
                    f"/api/chat/tabs/{cid}/external-write/respond",
                    json={"approved": False, "deny_all": True},
                )
                self.assertEqual(r_deny_all.status_code, 200)
                self.assertEqual(r_deny_all.json()["denied_count"], 2)
                self.assertEqual(external_write_bridge.wait(h2, timeout=1.0)[0], False)
                self.assertEqual(external_write_bridge.wait(h3, timeout=1.0)[0], False)

            # 4. ExternalWriteRequestDialog displays Who / Where / What & queue status
            from PySide6.QtWidgets import QApplication
            from src.ui.components.external_write_dialog import ExternalWriteRequestDialog

            _app = QApplication.instance() or QApplication([])
            dlg = ExternalWriteRequestDialog(
                data=info_overwrite,
                conversation_id=cid,
                queue_index=1,
                queue_total=3,
            )
            self.assertIn("Scholar Navis", dlg.lbl_caller.text())
            self.assertIn("summary.tsv", dlg.lbl_path.text())
            self.assertEqual(dlg.preview_edit.toPlainText(), "new content")
            self.assertFalse(dlg.lbl_queue.isHidden())
            self.assertFalse(dlg.btn_deny_all.isHidden())
            dlg.close()

    def test_gui_chat_bridge_cancel_generation_finds_conv_via_chat_tool(self):
        from src.api.gui_chat_bridge import GuiChatBridge

        called = []

        class _FakeConv:
            def cancel_generation(self, *, force=False, silent=False):
                called.append((force, silent))

        class _FakeChatTool:
            def __init__(self):
                self._conv = _FakeConv()

            def _find(self, tid):
                return {"id": tid, "conv": self._conv} if tid == "tab-1" else None

        bridge = GuiChatBridge()
        bridge._chat_tool = _FakeChatTool()
        bridge._dispatcher = type("_FakeDisp", (), {"call": lambda self, fn, timeout=15.0: fn()})()

        self.assertTrue(bridge.cancel_generation_in_gui_tab("tab-1"))
        self.assertEqual(called, [(True, True)])
        self.assertFalse(bridge.cancel_generation_in_gui_tab("tab-missing"))


if __name__ == "__main__":
    unittest.main()
