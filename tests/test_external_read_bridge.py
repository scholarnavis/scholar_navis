"""Tests for user-authorized read-only external file access and desktop <-> browser sync."""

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


if __name__ == "__main__":
    unittest.main()
