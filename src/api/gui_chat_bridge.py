"""Thread-safe bridge between local FastAPI server threads and Qt GUI ChatTool."""

from __future__ import annotations

import concurrent.futures
import logging
import queue
import threading
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from src.core import chat_session
from src.core.think_tags import ThinkStreamSplitter

logger = logging.getLogger("API.GuiChatBridge")


class _MainThreadDispatcher(QObject):
    _invoke_signal = Signal(object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._invoke_signal.connect(self._on_invoke, Qt.ConnectionType.QueuedConnection)

    @Slot(object, object)
    def _on_invoke(self, fn: Callable[[], Any], future: concurrent.futures.Future):
        if future.set_running_or_notify_cancel():
            try:
                res = fn()
            except Exception as exc:
                future.set_exception(exc)
            else:
                future.set_result(res)

    def call(self, fn: Callable[[], Any], timeout: float = 15.0) -> Any:
        fut: concurrent.futures.Future = concurrent.futures.Future()
        self._invoke_signal.emit(fn, fut)
        return fut.result(timeout=timeout)


class GuiChatBridge:
    """Singleton bridge enabling HTTP API endpoints to inspect/drive live GUI chat tabs."""

    _instance: Optional["GuiChatBridge"] = None
    _lock = threading.Lock()

    def __init__(self):
        self._chat_tool = None
        self._dispatcher: Optional[_MainThreadDispatcher] = None
        self._pending_turns: Dict[str, Dict[str, Any]] = {}
        self._tab_versions: Dict[str, int] = {}
        self._state_lock = threading.Lock()

    @classmethod
    def instance(cls) -> "GuiChatBridge":
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    def register_chat_tool(self, chat_tool: Any) -> None:
        """Must be called from the Qt main thread once ChatTool is constructed."""
        self._chat_tool = chat_tool
        if self._dispatcher is None:
            parent = getattr(chat_tool, "widget", None) or chat_tool
            self._dispatcher = _MainThreadDispatcher(parent=parent)
        logger.info("GuiChatBridge attached to live ChatTool.")

    def is_gui_attached(self) -> bool:
        return self._chat_tool is not None and self._dispatcher is not None

    def active_tab_id_fast(self) -> Optional[str]:
        if self._chat_tool is not None:
            return getattr(self._chat_tool, "_active_id", None)
        active_id, _ = chat_session.load_manifest()
        return active_id

    def clear_tab(self, tab_id: str) -> bool:
        if not self.is_gui_attached():
            _active_id, entries = chat_session.load_manifest()
            entry = next((e for e in entries if e["id"] == tab_id), None)
            if entry is None:
                return False
            web_ctx = chat_session.load_tab_payload(tab_id, "web_guide_context")
            chat_session.clear_tab(tab_id)
            chat_session.save_tab(tab_id, [], name=entry["name"])
            chat_session.save_manifest(tab_id, entries)
            if isinstance(web_ctx, dict) and web_ctx:
                chat_session.save_tab_payload(tab_id, "web_guide_context", web_ctx)
            self.bump_tab_version(tab_id)
            return True

        def _clear():
            ct = self._chat_tool
            tab = ct._find(tab_id)
            if tab is None:
                return False
            web_ctx = chat_session.load_tab_payload(tab_id, "web_guide_context")
            tab["messages"] = []
            conv = tab.get("conv")
            if conv is not None:
                conv.clear_chat_history()
            else:
                chat_session.clear_tab(tab_id)
            chat_session.save_tab(tab_id, [], name=tab["name"])
            if isinstance(web_ctx, dict) and web_ctx:
                chat_session.save_tab_payload(tab_id, "web_guide_context", web_ctx)
            self.bump_tab_version(tab_id)
            return True

        return bool(self._run_main(_clear))

    def _run_main(self, fn: Callable[[], Any], timeout: float = 15.0) -> Any:
        if not self.is_gui_attached():
            raise RuntimeError("GUI ChatTool is not attached.")
        return self._dispatcher.call(fn, timeout=timeout)

    def bump_tab_version(self, tab_id: str) -> int:
        if not tab_id:
            return 0
        with self._state_lock:
            ver = self._tab_versions.get(tab_id, 0) + 1
            self._tab_versions[tab_id] = ver
            return ver

    def sync_tab_browser_badge(self, tab_id: str, web_context: Optional[Dict[str, Any]]) -> None:
        """同步刷新桌面端标签栏上该标签的浏览器来源图标。"""
        if not self.is_gui_attached() or not tab_id or not isinstance(web_context, dict):
            return

        def _update():
            ct = self._chat_tool
            if ct is not None and hasattr(ct, "set_tab_browser_url") and hasattr(ct, "extract_browser_url"):
                ct.set_tab_browser_url(tab_id, ct.extract_browser_url(web_context))

        try:
            self._run_main(_update)
        except Exception:
            pass

    def get_tab_version(self, tab_id: str) -> int:
        with self._state_lock:
            return self._tab_versions.get(tab_id, 0)

    def register_turn_waiter(self, turn_id: str, *, with_stream: bool = False) -> threading.Event:
        evt = threading.Event()
        stream_q = queue.Queue() if with_stream else None
        splitter = ThinkStreamSplitter() if with_stream else None
        with self._state_lock:
            self._pending_turns[turn_id] = {
                "event": evt,
                "result": None,
                "stream_queue": stream_q,
                "splitter": splitter,
            }
        return evt

    def get_turn_stream_queue(self, turn_id: str) -> Optional[queue.Queue]:
        with self._state_lock:
            slot = self._pending_turns.get(turn_id)
            return slot.get("stream_queue") if slot else None

    def emit_turn_status(self, turn_id: Optional[str], phase: str, detail: str = "") -> None:
        if not turn_id:
            return
        with self._state_lock:
            slot = self._pending_turns.get(turn_id)
            stream_q = slot.get("stream_queue") if slot else None
        if stream_q is not None:
            stream_q.put({"event": "status", "phase": phase, "detail": detail})

    def emit_turn_token(self, turn_id: Optional[str], token: str) -> None:
        if not turn_id or not token:
            return
        with self._state_lock:
            slot = self._pending_turns.get(turn_id)
            if slot is None or slot.get("stream_queue") is None:
                return
            stream_q = slot["stream_queue"]
            splitter: Optional[ThinkStreamSplitter] = slot.get("splitter")

        stripped = token.strip()
        if stripped in ("Initializing...", "Initializing"):
            stream_q.put({"event": "status", "phase": "thinking"})
            return
        if token == "[CLEAR_SEARCH]":
            stream_q.put({"event": "clear_status"})
            return
        if token == "[START_LLM_NETWORK]":
            stream_q.put({"event": "status", "phase": "connecting"})
            return
        if "class='status-msg'" in stripped or 'class="status-msg"' in stripped:
            import re as _re
            clean_detail = _re.sub(r"<[^>]+>", "", stripped).strip()
            if clean_detail:
                stream_q.put({"event": "status", "phase": "loading", "detail": clean_detail})
            return

        if splitter is not None:
            reasoning, content = splitter.feed(token)
        else:
            reasoning, content = "", token

        if reasoning or content:
            stream_q.put({"event": "delta", "reasoning": reasoning, "content": content})

    def complete_turn_waiter(self, turn_id: Optional[str], payload: Dict[str, Any]) -> None:
        if not turn_id:
            return
        with self._state_lock:
            slot = self._pending_turns.get(turn_id)
            if slot is None:
                return
            slot["result"] = payload
            stream_q = slot.get("stream_queue")
            splitter: Optional[ThinkStreamSplitter] = slot.get("splitter")
            if stream_q is not None:
                if splitter is not None:
                    tail_r, tail_c = splitter.flush()
                    if tail_r or tail_c:
                        stream_q.put({"event": "delta", "reasoning": tail_r, "content": tail_c})
                if payload.get("ok"):
                    stream_q.put({"event": "done", "result": payload})
                else:
                    stream_q.put({"event": "error", "error": str(payload.get("error") or "Generation failed")})
            slot["event"].set()

    def pop_turn_result(self, turn_id: str) -> Optional[Dict[str, Any]]:
        with self._state_lock:
            slot = self._pending_turns.pop(turn_id, None)
            return slot["result"] if slot else None

    # ------------------------------------------------------------------ #
    #  Operations callable from FastAPI worker threads
    # ------------------------------------------------------------------ #
    def list_tabs(self) -> Dict[str, Any]:
        if not self.is_gui_attached():
            active_id, entries = chat_session.load_manifest()
            tabs = []
            for entry in entries:
                tid = entry["id"]
                msgs = chat_session.load_tab(tid)
                web_ctx = chat_session.load_tab_payload(tid, "web_guide_context")
                tabs.append(
                    {
                        "id": tid,
                        "name": entry["name"],
                        "is_active": tid == active_id,
                        "message_count": len(msgs),
                        "sync_version": self.get_tab_version(tid),
                        "has_web_context": bool(web_ctx),
                        "web_site": (web_ctx or {}).get("topTitle") or (web_ctx or {}).get("siteOrigin") or "",
                    }
                )
            return {"gui_attached": False, "active_tab_id": active_id, "tabs": tabs}

        def _collect():
            ct = self._chat_tool
            ct.get_ui_widget()
            active_id = getattr(ct, "_active_id", None)
            out = []
            for tab in list(getattr(ct, "_tabs", []) or []):
                tid = tab["id"]
                conv = tab.get("conv")
                if conv is not None:
                    msg_count = len(getattr(conv, "history", []) or [])
                    is_generating = getattr(conv, "current_ai_bubble", None) is not None
                else:
                    msgs = tab.get("messages")
                    msg_count = len(msgs) if msgs is not None else len(chat_session.load_tab(tid))
                    is_generating = False
                web_ctx = chat_session.load_tab_payload(tid, "web_guide_context")
                out.append(
                    {
                        "id": tid,
                        "name": tab["name"],
                        "is_active": tid == active_id,
                        "message_count": msg_count,
                        "is_generating": is_generating,
                        "sync_version": self.get_tab_version(tid),
                        "has_web_context": bool(web_ctx),
                        "web_site": (web_ctx or {}).get("topTitle") or (web_ctx or {}).get("siteOrigin") or "",
                    }
                )
            return {"gui_attached": True, "active_tab_id": active_id, "tabs": out}

        return self._run_main(_collect)

    def create_tab(self, name: Optional[str] = None, web_context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if not self.is_gui_attached():
            active_id, entries = chat_session.load_manifest()
            tab_id = chat_session.new_tab_id()
            clean_name = (name or "").strip() or "Web Guide"
            entries.append({"id": tab_id, "name": clean_name})
            chat_session.save_tab(tab_id, [], name=clean_name)
            chat_session.save_manifest(tab_id, entries)
            if isinstance(web_context, dict) and web_context:
                chat_session.save_tab_payload(tab_id, "web_guide_context", web_context)
            return {"id": tab_id, "name": clean_name, "is_active": True}

        def _create():
            ct = self._chat_tool
            ct.get_ui_widget()
            tid = ct.add_tab(name=name or None, activate=True)
            tname = ct.tab_name(tid) or (name or "New Chat")
            if isinstance(web_context, dict) and web_context:
                chat_session.save_tab_payload(tid, "web_guide_context", web_context)
                if hasattr(ct, "set_tab_browser_url") and hasattr(ct, "extract_browser_url"):
                    ct.set_tab_browser_url(tid, ct.extract_browser_url(web_context))
            self.bump_tab_version(tid)
            return {"id": tid, "name": tname, "is_active": True}

        return self._run_main(_create)

    def activate_tab(self, tab_id: str) -> bool:
        if not self.is_gui_attached():
            active_id, entries = chat_session.load_manifest()
            if not any(e["id"] == tab_id for e in entries):
                return False
            return chat_session.save_manifest(tab_id, entries)

        def _activate():
            ct = self._chat_tool
            if ct._find(tab_id) is None:
                return False
            ct.activate_tab(tab_id)
            return True

        return bool(self._run_main(_activate))

    def get_tab_state(self, tab_id: str) -> Optional[Dict[str, Any]]:
        web_ctx = chat_session.load_tab_payload(tab_id, "web_guide_context")

        if not self.is_gui_attached():
            active_id, entries = chat_session.load_manifest()
            tab_entry = next((e for e in entries if e["id"] == tab_id), None)
            if tab_entry is None:
                return None
            msgs = chat_session.load_tab(tab_id)
            return {
                "id": tab_id,
                "name": tab_entry["name"],
                "is_active": tab_id == active_id,
                "is_generating": False,
                "sync_version": self.get_tab_version(tab_id),
                "messages": self._sanitize_messages_for_api(msgs),
                "web_context": web_ctx,
            }

        def _read():
            ct = self._chat_tool
            tab = ct._find(tab_id)
            if tab is None:
                return None
            msgs = ct._tab_messages(tab)
            conv = tab.get("conv")
            is_gen = conv is not None and getattr(conv, "current_ai_bubble", None) is not None
            return {
                "id": tab_id,
                "name": tab["name"],
                "is_active": tab_id == getattr(ct, "_active_id", None),
                "is_generating": is_gen,
                "sync_version": self.get_tab_version(tab_id),
                "messages": self._sanitize_messages_for_api(msgs),
                "web_context": web_ctx,
            }

        return self._run_main(_read)

    @staticmethod
    def _sanitize_messages_for_api(messages) -> list:
        out = []
        for idx, m in enumerate(messages or []):
            if not isinstance(m, dict):
                continue
            role = str(m.get("role") or "")
            if role not in ("user", "assistant"):
                continue
            text = str(m.get("display_text") or m.get("content") or "")
            item: Dict[str, Any] = {
                "seq": idx,
                "role": role,
                "content": text,
                "status": str(m.get("status") or "done"),
            }
            if isinstance(m.get("web_guide_plan"), dict):
                item["web_guide_plan"] = m["web_guide_plan"]
            if isinstance(m.get("references"), list) and m["references"]:
                item["cited_sources"] = [
                    str(r.get("title") or r.get("url") or r.get("doi") or "")
                    for r in m["references"]
                    if isinstance(r, dict)
                ]
            out.append(item)
        return out

    def _dispatch_turn_to_gui(
        self,
        tab_id: str,
        prompt: str,
        *,
        display_text: Optional[str] = None,
        page_context: Optional[Dict[str, Any]] = None,
        use_academic_agent: Optional[bool] = None,
        academic_tags: Optional[List[str]] = None,
        use_external_tools: Optional[bool] = None,
        deep_mode: Optional[bool] = None,
        auto_confirm_deep_plan: bool = False,
        extra_instruction: str = "",
        image_files: Optional[List[Dict[str, Any]]] = None,
        with_stream: bool = False,
    ) -> Tuple[str, threading.Event, Optional[queue.Queue]]:
        if isinstance(page_context, dict) and page_context:
            from src.core.web_guide_sync import merge_web_context_preserving_imports
            existing_ctx = chat_session.load_tab_payload(tab_id, "web_guide_context")
            merged_ctx = merge_web_context_preserving_imports(page_context, existing_ctx)
            chat_session.save_tab_payload(tab_id, "web_guide_context", merged_ctx)
            self.sync_tab_browser_badge(tab_id, merged_ctx)

        turn_id = f"bridge-{uuid.uuid4().hex[:12]}"
        evt = self.register_turn_waiter(turn_id, with_stream=with_stream)
        stream_q = self.get_turn_stream_queue(turn_id)

        def _launch_on_main():
            ct = self._chat_tool
            tab = ct._find(tab_id)
            if tab is None:
                self.complete_turn_waiter(turn_id, {"ok": False, "error": f"Tab '{tab_id}' not found"})
                return
            if tab.get("conv") is None and tab.get("messages") is None:
                tab["messages"] = chat_session.load_tab(tab_id)
            ct.activate_tab(tab_id)
            conv = ct._ensure_conversation(tab)
            if conv is None:
                self.complete_turn_waiter(turn_id, {"ok": False, "error": "Conversation widget unavailable"})
                return

            def _try_send(attempts: int = 0):
                if getattr(conv, "_closed", False):
                    self.complete_turn_waiter(turn_id, {"ok": False, "error": "Tab was closed"})
                    return
                if getattr(conv, "_history_rebuild_state", None) is not None:
                    if attempts < 120:
                        QTimer.singleShot(50, lambda: _try_send(attempts + 1))
                    else:
                        self.complete_turn_waiter(turn_id, {"ok": False, "error": "Tab history loading timed out"})
                    return
                if getattr(conv, "current_ai_bubble", None) is not None:
                    self.complete_turn_waiter(
                        turn_id, {"ok": False, "error": "Scholar Navis is currently generating in this tab; please wait."}
                    )
                    return

                conv.process_synced_send(
                    prompt,
                    display_text=display_text,
                    turn_id=turn_id,
                    use_academic_agent=use_academic_agent,
                    academic_tags=academic_tags,
                    use_external_tools=use_external_tools,
                    deep_mode=deep_mode,
                    auto_confirm_deep_plan=auto_confirm_deep_plan,
                    extra_instruction=extra_instruction,
                    image_files=image_files,
                )

            _try_send(0)

        self._run_main(_launch_on_main)
        return turn_id, evt, stream_q

    def start_message_in_gui_tab_stream(
        self,
        tab_id: str,
        prompt: str,
        *,
        display_text: Optional[str] = None,
        page_context: Optional[Dict[str, Any]] = None,
        use_academic_agent: Optional[bool] = None,
        academic_tags: Optional[List[str]] = None,
        use_external_tools: Optional[bool] = None,
        deep_mode: Optional[bool] = None,
        extra_instruction: str = "",
        image_files: Optional[List[Dict[str, Any]]] = None,
    ) -> Tuple[str, threading.Event, queue.Queue]:
        turn_id, evt, stream_q = self._dispatch_turn_to_gui(
            tab_id,
            prompt,
            display_text=display_text,
            page_context=page_context,
            use_academic_agent=use_academic_agent,
            academic_tags=academic_tags,
            use_external_tools=use_external_tools,
            deep_mode=deep_mode,
            extra_instruction=extra_instruction,
            image_files=image_files,
            with_stream=True,
        )
        assert stream_q is not None
        return turn_id, evt, stream_q

    def send_message_in_gui_tab(
        self,
        tab_id: str,
        prompt: str,
        *,
        display_text: Optional[str] = None,
        page_context: Optional[Dict[str, Any]] = None,
        use_academic_agent: Optional[bool] = None,
        academic_tags: Optional[List[str]] = None,
        use_external_tools: Optional[bool] = None,
        deep_mode: Optional[bool] = None,
        auto_confirm_deep_plan: bool = False,
        extra_instruction: str = "",
        image_files: Optional[List[Dict[str, Any]]] = None,
        timeout: float = 300.0,
    ) -> Dict[str, Any]:
        """Dispatch a turn inside a live GUI ChatConversation and await completion."""
        turn_id, evt, _ = self._dispatch_turn_to_gui(
            tab_id,
            prompt,
            display_text=display_text,
            page_context=page_context,
            use_academic_agent=use_academic_agent,
            academic_tags=academic_tags,
            use_external_tools=use_external_tools,
            deep_mode=deep_mode,
            auto_confirm_deep_plan=auto_confirm_deep_plan,
            extra_instruction=extra_instruction,
            image_files=image_files,
            with_stream=False,
        )
        finished = evt.wait(timeout=timeout)
        result = self.pop_turn_result(turn_id)
        if not finished or result is None:
            return {"ok": False, "error": "Timed out waiting for Scholar Navis response."}
        return result

    def cancel_generation_in_gui_tab(self, tab_id: str) -> bool:
        """Request cancellation of an in-flight generation in a live GUI tab."""
        try:
            from src.core import external_read_bridge, external_write_bridge, fulltext_bridge
            fulltext_bridge.cancel_conversation(tab_id, message="generation cancelled via API")
            external_read_bridge.cancel_conversation(tab_id, message="generation cancelled via API")
            external_write_bridge.cancel_conversation(tab_id, message="generation cancelled via API")
        except Exception:
            pass

        if not self.is_gui_attached():
            return False

        def _cancel_on_main():
            ct = self._chat_tool
            tab = ct._find(tab_id) if ct is not None and hasattr(ct, "_find") else None
            conv = tab.get("conv") if isinstance(tab, dict) else None
            if conv is not None and hasattr(conv, "cancel_generation"):
                try:
                    conv.cancel_generation(force=True, silent=True)
                except TypeError:
                    conv.cancel_generation()
                self.bump_tab_version(tab_id)
                return True
            return False

        try:
            return bool(self._run_main(_cancel_on_main))
        except Exception as exc:
            logger.warning("cancel_generation_in_gui_tab failed for tab %s: %s", tab_id, exc)
            return False
