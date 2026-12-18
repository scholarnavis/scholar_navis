"""Tests for browser <-> desktop non-OA full-text bridge, media gate, and R-plot cleanup."""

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


if __name__ == "__main__":
    unittest.main()
