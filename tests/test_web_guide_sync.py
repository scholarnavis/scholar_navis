"""Tests for two-way browser extension <-> Scholar Navis persistent tab sync."""

from __future__ import annotations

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

if __name__ == "__main__":
    unittest.main()
