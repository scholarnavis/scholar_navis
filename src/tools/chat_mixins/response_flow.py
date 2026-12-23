"""Response flow mixin: streaming render, task events, finish/error handling.

拆分自 src/tools/chat_tool.py：负责 AI 输出的流式渲染、任务事件分发与收尾状态恢复。
"""
from collections import deque
import logging
import re

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from src.core.core_task import TaskState
from src.core.follow_ups import split_follow_ups
from src.core.i18n import tr
from src.core.theme_manager import ThemeManager
from src.ui.components.dialog import StandardDialog
from src.ui.components.toast import ToastManager

logger = logging.getLogger(__name__)

#: 任务框架下发的通用引导文案（见 core_task.BackgroundTask.run）。它们只表示
#: "任务已开始"，并非模型正文；若写进正文会把动态加载指示器顶成静态文字，
#: 让人误以为卡死。这里直接忽略，交由气泡的动态加载指示器按阶段轮换提示词。
_BOOTSTRAP_PLACEHOLDERS = {
    "Initializing...",
    "Initializing",
}


class ChatResponseFlowMixin:
    """流式输出：token -> bubble -> finish / error 状态机。"""

    def set_controls_enabled(self, enabled: bool):
        """锁定或解锁对话控制区的关键配置"""
        if (getattr(self, 'model_selector', None) is not None
                and not getattr(self, '_uses_shared_model_selector', False)):
            self.model_selector.setEnabled(enabled)
        if hasattr(self, 'trans_selector'):
            self.trans_selector.setEnabled(enabled)

        if hasattr(self, 'input_container'):
            if hasattr(self.input_container, 'chk_external_tools'):
                self.input_container.chk_external_tools.setEnabled(enabled)
            elif hasattr(self.input_container, 'chk_mcp_enable'):
                self.input_container.chk_mcp_enable.setEnabled(enabled)

            if hasattr(self.input_container, 'chk_academic_agent'):
                self.input_container.chk_academic_agent.setEnabled(enabled)

            # Deep Mode 与上面两个开关同属"轮次级配置"：三者必须一起禁用，
            # 否则界面会出现"同类控件两个灰、一个可点"的不一致，用户还会以为
            # 中途切换能改变正在跑的这轮（实际只对下一轮生效）。
            if hasattr(self.input_container, 'chk_deep_mode'):
                self.input_container.chk_deep_mode.setEnabled(enabled)

            if hasattr(self.input_container, 'btn_mcp_tags'):
                self.input_container.btn_mcp_tags.setEnabled(enabled)

            if hasattr(self.input_container, 'btn_clear'):
                self.input_container.btn_clear.setEnabled(enabled)
            if hasattr(self.input_container, 'btn_attach'):
                self.input_container.btn_attach.setEnabled(enabled)
            if hasattr(self.input_container, 'btn_export'):
                self.input_container.btn_export.setEnabled(enabled)
            if hasattr(self.input_container, 'btn_import'):
                self.input_container.btn_import.setEnabled(enabled)

    def _throttled_render(self):
        # 渲染节拍器也挂在会话对象上：关闭标签页后不得再往已释放的气泡里写（见 _closed）。
        if self._closed:
            return
        if getattr(self, '_is_rendering_dirty', False) and self.current_ai_bubble:
            self._is_rendering_dirty = False
            idx = getattr(self.current_ai_bubble, 'index', -1)
            # 渲染前先分离追问块：流式期间 suggestions 也不进入正文，避免闪烁
            # log_success=False：流式期间同一文本会被反复拆分，成功日志仅由最终渲染打印
            split = split_follow_ups(
                self.current_ai_text.lstrip(), log_success=False
            )
            self._pending_follow_ups = split.questions
            self.current_ai_bubble.set_content(
                self._format_response(split.main_text + split.cites_html, idx)
            )
            # 半条落盘：与渲染同节拍（10~16 Hz）调用，写盘频率由 core 侧节流控制。
            # 崩溃时这一份让"正在生成的那段"也能回来，而不是只剩上一轮。
            self._autosave_inflight()

            # "是否还在底部"由 is_at_bottom 一处判定（默认阈值即此处原值），
            # 不再就地重算一遍公式。
            if self.is_at_bottom():
                self.scroll_to_bottom()

    def update_ai_bubble(self, token):
        if not self.current_ai_bubble or token == "":
            return
        # 阈值比默认更紧（原值 15）：只判断"用户是否还贴着底"来决定要不要把视图拽下来，
        # 公式本身仍由 is_at_bottom 定义，避免同一件事出现第二处算法。
        is_at_bottom = self.is_at_bottom(threshold=15)
        idx = getattr(self.current_ai_bubble, 'index', -1)

        # 0. 任务框架的通用引导文案（"Initializing..." 等）不是模型正文：写入
        #    正文会把动态加载指示器顶成静态文字，而这句固定文案本身正是"看着
        #    像卡死"的来源。直接忽略，让指示器继续按阶段轮换提示词。
        if token.strip() in _BOOTSTRAP_PLACEHOLDERS:
            return

        if token == "[CLEAR_SEARCH]":
            self.current_ai_text = re.sub(
                r"<div class=['\"]status-msg['\"].*?>.*?</div>\s*(?:<br>\s*)*(?:\n)*",
                '',
                self.current_ai_text,
                flags=re.DOTALL | re.IGNORECASE
            )
            self.current_ai_text = re.sub(
                r'(?:<br>\s*)*<i>(?:🌐\s*|📚\s*)?(?:Translating|Loading|Filtering|Extracting|\[Low VRAM).*?</i>\s*(?:<br>\s*)*(?:\n)*',
                '',
                self.current_ai_text,
                flags=re.DOTALL | re.IGNORECASE
            )
            self.current_ai_text = self.current_ai_text.lstrip()
            self._is_rendering_dirty = True
            return

        # 2. Handle LLM connection start
        if token == "[START_LLM_NETWORK]":
            self._is_waiting_llm = True
            # 用动态指示器的阶段文案代替静态的"连接中"提示：等待 provider 建连
            # 期间仍保留跳动圆点，不会出现"卡住的静态文字"；该文案在首个真实
            # token 到达时随 set_loading(False) 自动清除，不污染正文。
            setter = getattr(self.current_ai_bubble, "set_loading_caption", None)
            if setter is not None:
                setter("Contacting the model")
            else:
                self.current_ai_bubble.set_content(
                    self._format_response(self.current_ai_text.lstrip(), idx) +
                    f"<br><div style='color:{ThemeManager().color('accent')};'>"
                    f"<i>Connecting to LLM provider, please wait...</i></div>"
                )
            self.slow_conn_timer = QTimer(self)
            self.slow_conn_timer.setSingleShot(True)
            self.slow_conn_timer.timeout.connect(self._show_slow_connection_warning)
            self.slow_conn_timer.start(8000)
            if is_at_bottom:
                self.scroll_to_bottom()
            return

        # 3. Stop waiting and clear timer once real content arrives
        if getattr(self, '_is_waiting_llm', False):
            self._is_waiting_llm = False
            if hasattr(self, 'slow_conn_timer'):
                self.slow_conn_timer.stop()
            if self.current_ai_bubble.is_loading:
                self.current_ai_bubble.set_loading(False)

        # 只追加到分段缓冲，不在这里做 O(N) 的字符串拼接；真正 join 发生在
        # 下一次渲染/落盘/收尾读取 current_ai_text 时（见 ChatConversation 属性）。
        parts = getattr(self, "_ai_text_parts", None)
        if parts is None:
            self.current_ai_text = token
        else:
            parts.append(token)
            self._ai_text_len = getattr(self, "_ai_text_len", 0) + len(token)
        self._is_rendering_dirty = True

        # 长文本渲染降频：markdown 全量重排（split_follow_ups + format_response
        # + QTextBrowser 重排）随文本长度线性变贵，固定 60ms 间隔在长回答
        # 后期会产生可感知卡顿；按已累计长度自适应放宽节流间隔。
        n = getattr(self, "_ai_text_len", 0)
        if n > 96000:
            interval = 800
        elif n > 48000:
            interval = 400
        elif n > 24000:
            interval = 240
        elif n > 12000:
            interval = 160
        elif n > 6000:
            interval = 100
        else:
            interval = 60
        if hasattr(self, '_render_timer') and self._render_timer.interval() != interval:
            self._render_timer.setInterval(interval)

    def _format_response(self, text, index, hide_citations=None):
        """统一代理给 TextFormatter，保持内部调用无需修改。

        :param hide_citations: ``None`` 表示按当前阶段自动判定——生成中隐藏引用
            标记（编号尚未定稿），收尾换文后展示；历史重渲染则按"这条消息有没有
            引用列表"显式传入，避免出现有编号却没有列表可对的状态。
        """
        from src.ui.components.text_formatter import TextFormatter
        if not hasattr(self, 'mermaid_codes'):
            self.mermaid_codes = {}
        if hide_citations is None:
            hide_citations = bool(getattr(self, "_citations_hidden", False))

        return TextFormatter.format_response(
            text, index,
            getattr(self, 'expanded_thinks', set()),
            getattr(self, 'user_toggled_thinks', set()),
            self.mermaid_codes,
            hide_citations=hide_citations,
        )

    def _forward_bridge_token(self, token: str):
        active_turn = getattr(self, "_active_bridge_turn", None)
        turn_id = active_turn.get("turn_id") if isinstance(active_turn, dict) else None
        if not turn_id:
            return
        try:
            from src.api.gui_chat_bridge import GuiChatBridge
            GuiChatBridge.instance().emit_turn_token(turn_id, token)
        except Exception:
            pass

    def _forward_bridge_status(self, phase: str, detail: str = ""):
        active_turn = getattr(self, "_active_bridge_turn", None)
        turn_id = active_turn.get("turn_id") if isinstance(active_turn, dict) else None
        if not turn_id:
            return
        try:
            from src.api.gui_chat_bridge import GuiChatBridge
            GuiChatBridge.instance().emit_turn_status(turn_id, phase, detail)
        except Exception:
            pass

    def _on_chat_progress(self, progress, msg):
        if progress == -1:
            self._forward_bridge_token(str(msg or ""))
            self.update_ai_bubble(msg)

    def _on_chat_state_changed(self, state, msg):
        if state == TaskState.SUCCESS.value:
            self.on_chat_finished(is_cancelled=False)
        elif state == TaskState.FAILED.value:
            self.on_chat_error(msg)
        elif state == TaskState.TERMINATED.value:
            self.on_chat_finished(is_cancelled=True)

    def _on_chat_result(self, payload):
        if isinstance(payload, dict) and payload.get("event") == "translated":
            self._on_query_translated(payload.get("text"))
        elif isinstance(payload, dict) and payload.get("event") == "usage":
            # 本次生成任务的 token 用量 + 本轮耗时：显示在当前 AI 气泡下方。
            # 同时暂存到 _current_usage，收尾时随历史条目一起落盘——否则重启、
            # 切换标签页或导入归档后，计数器会整片消失。
            stats = {
                "prompt_tokens": int(payload.get("prompt_tokens", 0) or 0),
                "completion_tokens": int(payload.get("completion_tokens", 0) or 0),
                "estimated": bool(payload.get("estimated", False)),
                "elapsed_ms": payload.get("elapsed_ms"),
            }
            self._current_usage = stats
            bubble = getattr(self, "current_ai_bubble", None)
            if bubble is not None and hasattr(bubble, "set_token_stats"):
                bubble.set_token_stats(
                    stats["prompt_tokens"], stats["completion_tokens"],
                    estimated=stats["estimated"], elapsed_ms=stats["elapsed_ms"])
        elif isinstance(payload, dict) and payload.get("event") == "follow_ups":
            # 结构化追问建议（suggest_follow_ups 工具产出）：缓存到收尾时统一渲染，
            # 优先于 on_chat_finished 里的文本解析兜底。
            self._structured_follow_ups = payload.get("data") or []
        elif isinstance(payload, dict) and payload.get("event") == "ask_user":
            # Human-in-the-loop 提问卡：结构化通道直达渲染，绕过文本管线。
            # 同时进入等待作答状态：锁定通用发送直到卡片提交或强制终止。
            self._awaiting_user_input = True
            self._forward_bridge_status("awaiting_user_input", "ask_user")
            bubble = getattr(self, "current_ai_bubble", None)
            if bubble is not None and hasattr(bubble, "attach_ask_user_card"):
                bubble.attach_ask_user_card(payload.get("data") or {})
        elif isinstance(payload, dict) and payload.get("event") == "references":
            # 参考文献结构化数据（cite_references 工具产出）：同步进引用信息存储，
            # 供正文 [n] 的悬停卡 / 详情面板查询著录与支撑原文。
            data = payload.get("data") or []
            bubble = getattr(self, "current_ai_bubble", None)
            msg_index = getattr(bubble, "index", -1) if bubble is not None else -1
            from src.ui.components.citation_popup import CitationPopupController
            CitationPopupController.instance().merge_references(data, msg_index)
            logger.debug("Reference data synced to citation popup store: %d item(s) for message #%s.",
                         len(data), msg_index)
        elif isinstance(payload, dict) and payload.get("event") == "answer_final":
            # 正文收口：任务端已把编号按出现顺序定稿、并渲染好参考列表。这一刻之前
            # 上屏的是"隐去引用标记"的中间态，从这里开始才显示编号与列表。
            text = payload.get("text") or ""
            if text:
                self.current_ai_text = text
                self._citations_hidden = False
                self._is_rendering_dirty = True
                self._throttled_render()
            data = payload.get("references") or []
            bubble = getattr(self, "current_ai_bubble", None)
            msg_index = getattr(bubble, "index", -1) if bubble is not None else -1
            from src.ui.components.citation_popup import CitationPopupController
            # 定稿条目是权威集合：整条替换，避免生成期按内部号合并的旧键残留，
            # 进而被 _attach_references 一起写进历史。
            CitationPopupController.instance().replace_references(data, msg_index)
            logger.debug("Final answer applied: %d chars, %d cited reference(s) "
                         "for message #%s.", len(text), len(data), msg_index)
        elif isinstance(payload, dict) and payload.get("event") == "await_user":
            # deep-plan 等待确认：同样进入等待状态锁定通用发送。
            self._awaiting_user_input = True
        elif isinstance(payload, dict) and payload.get("event") == "fulltext_request":
            # 取全文：任务线程正挂起等这份 PDF（本轮尚未结束）。
            self._open_fulltext_dialog(dict(payload.get("data") or {}))
        elif isinstance(payload, dict) and payload.get("event") == "external_read_request":
            # 工作区外只读文件/目录访问授权：桌面端与浏览器扩展同步弹窗。
            self._open_external_read_dialog(dict(payload.get("data") or {}))
        elif isinstance(payload, dict) and payload.get("event") == "external_write_request":
            # 工作区外安全写入逐次审批：FIFO 排队弹窗（是什么程序 / 要在哪里 / 写什么）。
            self._open_external_write_dialog(dict(payload.get("data") or {}))

    # ------------------------------------------------------------------ 取全文（FIFO 队列）

    def _ensure_fulltext_queue_state(self):
        if not hasattr(self, "_fulltext_queue") or self._fulltext_queue is None:
            self._fulltext_queue = deque()
        if not hasattr(self, "_fulltext_queue_total"):
            self._fulltext_queue_total = 0
        if not hasattr(self, "_fulltext_queue_done"):
            self._fulltext_queue_done = 0
        if not hasattr(self, "_fulltext_active_data"):
            self._fulltext_active_data = None
        return self._fulltext_queue

    def _open_fulltext_dialog(self, data: dict):
        """把取全文请求加入本对话的 FIFO 队列；当前无弹窗时立即打开，否则排队依次处理。"""
        conversation_id = str(self._tab_id() or "")
        if not conversation_id:
            logger.warning("fulltext_request event carries no conversation id; picker skipped.")
            return
        queue = self._ensure_fulltext_queue_state()
        req_id = str(data.get("request_id") or "").strip()

        active_data = getattr(self, "_fulltext_active_data", None) or {}
        if req_id and (
            str(active_data.get("request_id") or "").strip() == req_id
            or any(str(q.get("request_id") or "").strip() == req_id for q in queue)
        ):
            logger.debug("Duplicate fulltext_request ignored (req=%s).", req_id)
            return

        active_dialog = getattr(self, "_fulltext_dialog", None)
        if active_dialog is not None:
            queue.append(dict(data))
            self._fulltext_queue_total = max(
                int(getattr(self, "_fulltext_queue_total", 1) or 1) + 1,
                int(getattr(self, "_fulltext_queue_done", 0) or 0) + 1 + len(queue),
            )
            if hasattr(active_dialog, "set_queue_status"):
                active_dialog.set_queue_status(
                    self._fulltext_queue_done + 1,
                    self._fulltext_queue_total,
                )
            logger.info("Full-text request queued (%d/%d waiting, conversation=%s, req=%s).",
                        len(queue), self._fulltext_queue_total, conversation_id,
                        req_id or "default")
            return

        self._fulltext_queue_done = 0
        self._fulltext_queue_total = 1 + len(queue)
        self._show_fulltext_dialog(data, conversation_id)

    def _show_fulltext_dialog(self, data: dict, conversation_id: str):
        """显示单条取全文窗口（不抢焦点）并更新系统通知。"""
        from PySide6.QtCore import Qt

        from src.ui.components.fulltext_request import FullTextRequestDialog

        queue = self._ensure_fulltext_queue_state()
        current_idx = int(getattr(self, "_fulltext_queue_done", 0) or 0) + 1
        total_count = max(current_idx + len(queue), int(getattr(self, "_fulltext_queue_total", 1) or 1))
        self._fulltext_queue_total = total_count

        logger.info("Preparing the full-text picker in the background (conversation=%s, queue=%d/%d).",
                    conversation_id, current_idx, total_count)
        dialog = FullTextRequestDialog(
            getattr(self, "widget", None),
            data=data,
            conversation_id=conversation_id,
            queue_index=current_idx,
            queue_total=total_count,
        )
        dialog.setAttribute(Qt.WA_ShowWithoutActivating, True)
        dialog.finished.connect(
            lambda *_, d=dialog: self._on_fulltext_dialog_finished(d))
        self._fulltext_dialog = dialog
        self._fulltext_active_data = dict(data)
        self._fulltext_conversation_id = conversation_id
        dialog.show()
        self._notify_fulltext_request(data, conversation_id)

    def _notify_fulltext_request(self, data: dict, conversation_id: str):
        """发一条"需要全文"的系统通知（文案全部走 i18n，见 locales.py）。"""
        from src.core.version import __app_name__
        from src.ui.components.system_notify import system_notifier

        notifier = system_notifier()
        if not getattr(self, "_fulltext_notify_hooked", False):
            notifier.activated.connect(self._on_fulltext_notification_clicked)
            self._fulltext_notify_hooked = True

        title = str(data.get("title") or "").strip()
        doi = str(data.get("doi") or "").strip()
        url = str(data.get("url") or "").strip()
        reason = str(data.get("reason") or "").strip()

        lines = [tr("Paper: {paper}").format(
            paper=title or doi or url or tr("(no title provided)"))]
        if doi:
            lines.append(f"DOI: {doi}")
        if url:
            lines.append(tr("Link: {url}").format(url=url))
        detail = (tr("Needed for: {reason}").format(reason=reason) if reason else
                  str(data.get("note") or "").strip())
        if detail:
            lines.append(detail)
        lines.append(tr("Download the PDF, then hand it over in the Scholar Navis window."))
        body = "\n".join(lines)

        notified = notifier.notify(f"{__app_name__} · {tr('Full text needed')}", body,
                                   notification_id=conversation_id, timeout_ms=20000)
        if not notified:
            logger.info("No system notification channel; the picker waits in the background.")
            ToastManager().show(tr("The full-text picker is waiting for your PDF."), "info")
        logger.debug("Full-text notification for conversation %s delivered=%s.",
                     conversation_id, notified)

    def _on_fulltext_notification_clicked(self, notification_id: str):
        """用户点了系统通知：这时才把取全文窗口拉到前台（焦点由用户主动触发）。"""
        dialog = getattr(self, "_fulltext_dialog", None)
        if dialog is None:
            return
        current = str(getattr(self, "_fulltext_conversation_id", "") or "")
        if notification_id and current and notification_id != current:
            logger.debug("Notification click ignored: belongs to another conversation.")
            return
        logger.info("Bringing the full-text picker to the front on user request.")
        dialog.showNormal()
        dialog.raise_()
        dialog.activateWindow()

    def _drain_fulltext_queue(self, conversation_id: str, reason: str):
        """排干队列里尚未弹窗的剩余请求，并逐个唤醒等待中的任务线程。"""
        queue = self._ensure_fulltext_queue_state()
        if not queue:
            return
        from src.core import fulltext_bridge

        cid = str(conversation_id or (self._tab_id() if hasattr(self, "_tab_id") else "") or "")
        while queue:
            item = queue.popleft()
            req_id = str(item.get("request_id") or "").strip() or None
            if cid:
                fulltext_bridge.signal(cid, False, "", reason, request_id=req_id)

    def _on_fulltext_dialog_finished(self, dialog):
        """``finished`` 回调：交回/跳过当前篇后自动弹出队列里的下一篇。"""
        if getattr(self, "_fulltext_dialog", None) is not dialog:
            return
        skip_all = bool(getattr(dialog, "skip_all", False))
        cid = str(getattr(self, "_fulltext_conversation_id", "") or self._tab_id() or "")
        self._fulltext_dialog = None
        self._fulltext_active_data = None
        try:
            dialog.deleteLater()
        except Exception:
            pass

        queue = self._ensure_fulltext_queue_state()
        if skip_all:
            self._drain_fulltext_queue(cid, "the user skipped all remaining full-text requests")
            self._fulltext_queue_done = 0
            self._fulltext_queue_total = 0
            self._fulltext_conversation_id = ""
            try:
                from src.ui.components.system_notify import system_notifier
                system_notifier().dismiss()
            except Exception as e:
                logger.debug("Notification dismiss skipped: %s", e)
            return

        if queue and cid:
            self._fulltext_queue_done = int(getattr(self, "_fulltext_queue_done", 0) or 0) + 1
            next_data = queue.popleft()
            self._show_fulltext_dialog(next_data, cid)
            return

        self._fulltext_queue_done = 0
        self._fulltext_queue_total = 0
        self._fulltext_conversation_id = ""
        try:
            from src.ui.components.system_notify import system_notifier
            system_notifier().dismiss()
        except Exception as e:
            logger.debug("Notification dismiss skipped: %s", e)

    def _close_fulltext_dialog(self, drain_queue: bool = False, reason: str = "chat finished"):
        """关闭当前窗口（可选排干队列），防止关闭后遗留悬空等待。"""
        cid = str(getattr(self, "_fulltext_conversation_id", "")
                  or (self._tab_id() if hasattr(self, "_tab_id") else "") or "")
        if drain_queue:
            self._drain_fulltext_queue(cid, reason)
            self._fulltext_queue_done = 0
            self._fulltext_queue_total = 0

        dialog = getattr(self, "_fulltext_dialog", None)
        self._fulltext_dialog = None
        self._fulltext_active_data = None
        self._fulltext_conversation_id = ""
        if dialog is not None:
            try:
                dialog.close()
            except Exception:
                pass
            try:
                dialog.deleteLater()
            except Exception:      # 窗口可能已随父控件销毁
                pass
        try:
            from src.ui.components.system_notify import system_notifier

            system_notifier().dismiss()
        except Exception as e:
            logger.debug("Notification dismiss skipped: %s", e)

    # ------------------------------------------------------------------ 工作区外只读授权（FIFO 队列）

    def _ensure_external_read_queue_state(self):
        if not hasattr(self, "_ext_read_queue") or self._ext_read_queue is None:
            self._ext_read_queue = deque()
        if not hasattr(self, "_ext_read_queue_total"):
            self._ext_read_queue_total = 0
        if not hasattr(self, "_ext_read_queue_done"):
            self._ext_read_queue_done = 0
        if not hasattr(self, "_ext_read_active_data"):
            self._ext_read_active_data = None
        return self._ext_read_queue

    def _should_skip_external_read_popup(self, conversation_id: str, data: dict) -> bool:
        """若该授权请求已结算，或目标路径已被目录/文件级授权覆盖，自动放行并跳过弹窗。"""
        from src.core import external_read_bridge

        cid = str(conversation_id or "").strip()
        req_id = str((data or {}).get("request_id") or "").strip() or None
        if not cid:
            return True
        if req_id and not external_read_bridge.pending(cid, req_id):
            return True
        target_path = str((data or {}).get("resolved_path") or (data or {}).get("path") or "").strip()
        if target_path:
            existing = external_read_bridge.is_authorized(cid, target_path)
            if existing is not None:
                if req_id:
                    external_read_bridge.signal(
                        cid,
                        True,
                        scope=str(existing.get("scope") or external_read_bridge.SCOPE_SESSION_DIR),
                        message=f"auto-approved by existing grant ({existing.get('decided_by') or 'session'})",
                        request_id=req_id,
                        decided_by=str(existing.get("decided_by") or "desktop"),
                    )
                return True
        return False

    def _open_external_read_dialog(self, data: dict):
        conversation_id = str(self._tab_id() or "")
        if not conversation_id:
            logger.warning("external_read_request carries no conversation id; dialog skipped.")
            return
        if self._should_skip_external_read_popup(conversation_id, data):
            return
        queue = self._ensure_external_read_queue_state()
        req_id = str(data.get("request_id") or "").strip()

        active_data = getattr(self, "_ext_read_active_data", None) or {}
        if req_id and (
            str(active_data.get("request_id") or "").strip() == req_id
            or any(str(q.get("request_id") or "").strip() == req_id for q in queue)
        ):
            return

        active_dialog = getattr(self, "_ext_read_dialog", None)
        if active_dialog is not None:
            queue.append(dict(data))
            self._ext_read_queue_total = max(
                int(getattr(self, "_ext_read_queue_total", 1) or 1) + 1,
                int(getattr(self, "_ext_read_queue_done", 0) or 0) + 1 + len(queue),
            )
            if hasattr(active_dialog, "set_queue_status"):
                active_dialog.set_queue_status(
                    self._ext_read_queue_done + 1,
                    self._ext_read_queue_total,
                )
            return

        self._ext_read_queue_done = 0
        self._ext_read_queue_total = 1 + len(queue)
        self._show_external_read_dialog(data, conversation_id)

    def _show_external_read_dialog(self, data: dict, conversation_id: str):
        from PySide6.QtCore import Qt

        from src.ui.components.external_read_dialog import ExternalReadRequestDialog

        queue = self._ensure_external_read_queue_state()
        current_idx = int(getattr(self, "_ext_read_queue_done", 0) or 0) + 1
        total_count = max(current_idx + len(queue), int(getattr(self, "_ext_read_queue_total", 1) or 1))
        self._ext_read_queue_total = total_count

        dialog = ExternalReadRequestDialog(
            getattr(self, "widget", None),
            data=data,
            conversation_id=conversation_id,
            queue_index=current_idx,
            queue_total=total_count,
        )
        dialog.setAttribute(Qt.WA_ShowWithoutActivating, True)
        dialog.finished.connect(lambda *_, d=dialog: self._on_external_read_dialog_finished(d))
        self._ext_read_dialog = dialog
        self._ext_read_active_data = dict(data)
        self._ext_read_conversation_id = conversation_id
        dialog.show()

    def _drain_external_read_queue(self, conversation_id: str, reason: str):
        queue = self._ensure_external_read_queue_state()
        if not queue:
            return
        from src.core import external_read_bridge

        cid = str(conversation_id or (self._tab_id() if hasattr(self, "_tab_id") else "") or "")
        while queue:
            item = queue.popleft()
            req_id = str(item.get("request_id") or "").strip() or None
            if cid:
                external_read_bridge.signal(
                    cid, False, scope="denied", message=reason, request_id=req_id, decided_by="desktop"
                )

    def _on_external_read_dialog_finished(self, dialog):
        if getattr(self, "_ext_read_dialog", None) is not dialog:
            return
        cid = str(getattr(self, "_ext_read_conversation_id", "") or self._tab_id() or "")
        self._ext_read_dialog = None
        self._ext_read_active_data = None
        try:
            dialog.deleteLater()
        except Exception:
            pass

        queue = self._ensure_external_read_queue_state()
        self._ext_read_queue_done = int(getattr(self, "_ext_read_queue_done", 0) or 0) + 1
        while queue:
            next_data = queue.popleft()
            if self._should_skip_external_read_popup(cid, next_data):
                self._ext_read_queue_done += 1
                continue
            self._show_external_read_dialog(next_data, cid)
            return

        self._ext_read_queue_done = 0
        self._ext_read_queue_total = 0
        self._ext_read_conversation_id = ""

    def _close_external_read_dialog(self, drain_queue: bool = False, reason: str = "chat finished"):
        cid = str(getattr(self, "_ext_read_conversation_id", "")
                  or (self._tab_id() if hasattr(self, "_tab_id") else "") or "")
        if drain_queue:
            self._drain_external_read_queue(cid, reason)
            self._ext_read_queue_done = 0
            self._ext_read_queue_total = 0

        dialog = getattr(self, "_ext_read_dialog", None)
        self._ext_read_dialog = None
        self._ext_read_active_data = None
        self._ext_read_conversation_id = ""
        if dialog is not None:
            try:
                dialog.close()
            except Exception:
                pass
            try:
                dialog.deleteLater()
            except Exception:
                pass

    # ------------------------------------------------------------------ 工作区外写入逐次审批（FIFO 队列）

    def _ensure_external_write_queue_state(self):
        if not hasattr(self, "_ext_write_queue") or self._ext_write_queue is None:
            self._ext_write_queue = deque()
        if not hasattr(self, "_ext_write_queue_total"):
            self._ext_write_queue_total = 0
        if not hasattr(self, "_ext_write_queue_done"):
            self._ext_write_queue_done = 0
        if not hasattr(self, "_ext_write_active_data"):
            self._ext_write_active_data = None
        return self._ext_write_queue

    def _open_external_write_dialog(self, data: dict):
        conversation_id = str(self._tab_id() or "")
        if not conversation_id:
            logger.warning("external_write_request carries no conversation id; dialog skipped.")
            return
        queue = self._ensure_external_write_queue_state()
        req_id = str(data.get("request_id") or "").strip()

        active_data = getattr(self, "_ext_write_active_data", None) or {}
        if req_id and (
            str(active_data.get("request_id") or "").strip() == req_id
            or any(str(q.get("request_id") or "").strip() == req_id for q in queue)
        ):
            return

        active_dialog = getattr(self, "_ext_write_dialog", None)
        if active_dialog is not None:
            queue.append(dict(data))
            self._ext_write_queue_total = max(
                int(getattr(self, "_ext_write_queue_total", 1) or 1) + 1,
                int(getattr(self, "_ext_write_queue_done", 0) or 0) + 1 + len(queue),
            )
            if hasattr(active_dialog, "set_queue_status"):
                active_dialog.set_queue_status(
                    self._ext_write_queue_done + 1,
                    self._ext_write_queue_total,
                )
            return

        self._ext_write_queue_done = 0
        self._ext_write_queue_total = 1 + len(queue)
        self._show_external_write_dialog(data, conversation_id)

    def _show_external_write_dialog(self, data: dict, conversation_id: str):
        from PySide6.QtCore import Qt

        from src.ui.components.external_write_dialog import ExternalWriteRequestDialog

        queue = self._ensure_external_write_queue_state()
        current_idx = int(getattr(self, "_ext_write_queue_done", 0) or 0) + 1
        total_count = max(current_idx + len(queue), int(getattr(self, "_ext_write_queue_total", 1) or 1))
        self._ext_write_queue_total = total_count

        dialog = ExternalWriteRequestDialog(
            getattr(self, "widget", None),
            data=data,
            conversation_id=conversation_id,
            queue_index=current_idx,
            queue_total=total_count,
        )
        dialog.setAttribute(Qt.WA_ShowWithoutActivating, True)
        dialog.finished.connect(lambda *_, d=dialog: self._on_external_write_dialog_finished(d))
        self._ext_write_dialog = dialog
        self._ext_write_active_data = dict(data)
        self._ext_write_conversation_id = conversation_id
        dialog.show()

    def _drain_external_write_queue(self, conversation_id: str, reason: str):
        queue = self._ensure_external_write_queue_state()
        if not queue:
            return
        from src.core import external_write_bridge

        cid = str(conversation_id or (self._tab_id() if hasattr(self, "_tab_id") else "") or "")
        while queue:
            item = queue.popleft()
            req_id = str(item.get("request_id") or "").strip() or None
            if cid:
                external_write_bridge.signal(
                    cid, approved=False, request_id=req_id, note=reason, decided_by="desktop"
                )

    def _on_external_write_dialog_finished(self, dialog):
        if getattr(self, "_ext_write_dialog", None) is not dialog:
            return
        cid = str(getattr(self, "_ext_write_conversation_id", "") or self._tab_id() or "")
        deny_all = bool(getattr(dialog, "deny_all", False))
        self._ext_write_dialog = None
        self._ext_write_active_data = None
        try:
            dialog.deleteLater()
        except Exception:
            pass

        if deny_all:
            self._drain_external_write_queue(cid, "denied all remaining write requests")
            self._ext_write_queue_done = 0
            self._ext_write_queue_total = 0
            self._ext_write_conversation_id = ""
            return

        queue = self._ensure_external_write_queue_state()
        self._ext_write_queue_done = int(getattr(self, "_ext_write_queue_done", 0) or 0) + 1
        while queue:
            next_data = queue.popleft()
            from src.core import external_write_bridge
            req_id = str(next_data.get("request_id") or "").strip() or None
            if req_id and not external_write_bridge.pending(cid, req_id):
                self._ext_write_queue_done += 1
                continue
            self._show_external_write_dialog(next_data, cid)
            return

        self._ext_write_queue_done = 0
        self._ext_write_queue_total = 0
        self._ext_write_conversation_id = ""

    def _close_external_write_dialog(self, drain_queue: bool = False, reason: str = "chat finished"):
        cid = str(getattr(self, "_ext_write_conversation_id", "")
                  or (self._tab_id() if hasattr(self, "_tab_id") else "") or "")
        if drain_queue:
            self._drain_external_write_queue(cid, reason)
            self._ext_write_queue_done = 0
            self._ext_write_queue_total = 0

        dialog = getattr(self, "_ext_write_dialog", None)
        self._ext_write_dialog = None
        self._ext_write_active_data = None
        self._ext_write_conversation_id = ""
        if dialog is not None:
            try:
                dialog.close()
            except Exception:
                pass
            try:
                dialog.deleteLater()
            except Exception:
                pass

    def on_chat_finished(self, is_cancelled=False):
        # 本轮已结束：排干剩余队列并关闭取全文与外部读写授权窗口，避免遗留悬空等待。
        if (getattr(self, "_fulltext_dialog", None) is not None
                or getattr(self, "_fulltext_queue", None)):
            self._close_fulltext_dialog(
                drain_queue=True,
                reason="cancelled by the user" if is_cancelled else "chat finished",
            )
        if (getattr(self, "_ext_read_dialog", None) is not None
                or getattr(self, "_ext_read_queue", None)):
            self._close_external_read_dialog(
                drain_queue=True,
                reason="cancelled by the user" if is_cancelled else "chat finished",
            )
        if (getattr(self, "_ext_write_dialog", None) is not None
                or getattr(self, "_ext_write_queue", None)):
            self._close_external_write_dialog(
                drain_queue=True,
                reason="cancelled by the user" if is_cancelled else "chat finished",
            )
        if hasattr(self, '_render_timer'):
            self._render_timer.stop()
        self.set_controls_enabled(True)

        if getattr(self, '_is_rendering_dirty', False):
            self._throttled_render()

        if not self.current_ai_bubble:
            if is_cancelled:
                self._silent_cancel = False
                self._awaiting_user_input = False
                self.input_container.btn_stop.setText(tr("Stop"))
                self.input_container.btn_stop.setEnabled(True)
                self.input_container.btn_stop.setVisible(False)
                self.input_container.btn_send.setVisible(True)
                self.input_container.set_send_locked(False)
                self._notify_bridge_turn_finished(status="interrupted")
            return

        self.input_container.btn_stop.setText(tr("Stop"))
        self.input_container.btn_stop.setEnabled(True)
        awaiting = getattr(self, '_awaiting_user_input', False)

        # Stop 按钮旧连接统一断开；等待作答分支将其重连为强制终止出口。
        try:
            self.input_container.btn_stop.clicked.disconnect()
        except Exception:
            pass

        if is_cancelled:
            silent_cancel = bool(getattr(self, "_silent_cancel", False))
            self._silent_cancel = False
            self._awaiting_user_input = False
            self.input_container.btn_stop.setVisible(False)
            self.input_container.btn_send.setVisible(True)
            # 发送按钮在生成期间被真正禁用（防止回车重入），取消路径必须解锁。
            self.input_container.set_send_locked(False)

            if self.current_ai_bubble:
                self.current_ai_bubble.is_interrupted = True
            # 刻意不回填输入框：被停止的问题本身已作为用户气泡留在对话里，
            # 再塞回输入框会让用户以为"没发出去"，还会连带恢复上一轮附件预览，
            # 导致同一问题被重复发送。需要重发时用用户气泡上的编辑/重发入口
            # （ChatSendFlowMixin.handle_edit_resend）。

            # 中途停止没有参考文献列表可渲染：正文里的引用标记一并抹掉，历史与
            # 屏幕保持一致（不留下"有编号、点开却是空卡"的残迹）。
            entry = {"role": "assistant",
                     "content": self._without_citation_markers(self.current_ai_text),
                     "status": "interrupted"}
            self._attach_usage(entry)
            self._attach_ui_cards(entry)
            self.history.append(entry)
            # 先清零 current_ai_bubble 再落盘与通知桥接：确保外部轮询（浏览器扩展）
            # 在收到中断信号或同步状态时立即看到 is_generating=False，且绝不被弹窗阻塞。
            self.current_ai_bubble = None
            self._autosave_session()
            self._notify_bridge_turn_finished(entry=entry, status="interrupted")
            # 用户停止也是一轮的出口：到这一刻"重新发起"入口才该出现
            self._sync_regenerate_available()
            self.scroll_to_bottom(force=False)
            if silent_cancel:
                ToastManager().show(tr("The AI generation has been stopped by the user."), "info")
            else:
                StandardDialog(self.widget, tr("Task Cancelled"),
                               tr("The AI generation has been stopped by the user."),
                               show_cancel=False).exec()
            return

        if awaiting:
            # Human-in-the-loop 暂停（ask_user / deep-plan 卡等待操作）：
            # 本轮对话尚未真正结束，通用输入框保持锁定防止重复发送；
            # Stop 保留为强制终止出口（cancel_generation 解除等待状态）。
            self.input_container.btn_send.setVisible(False)
            self.input_container.btn_stop.setVisible(True)
            self.input_container.set_send_locked(True)
            self.input_container.btn_stop.clicked.connect(self.cancel_generation)
            self.logger.info(
                "Turn paused for user input; general send locked until the pending card is answered or dismissed.")
        else:
            self.input_container.btn_stop.setVisible(False)
            self.input_container.btn_send.setVisible(True)
            self.input_container.set_send_locked(False)

        if awaiting and not self.current_ai_text.strip():
            # Human-in-the-loop 暂停：提问卡 / 深度计划卡由**结构化事件**直接写进
            # 气泡，正文本身就是空的。这里若继续走下面的收尾，会把那张卡改写成
            # "No response."——用户既看不到问题，也没有入口作答，表现为"点了重新
            # 生成立刻变成 No response"（自动深度模式会走到这条路径）。
            self.logger.info(
                "Turn paused for user input with an empty text body; keeping the "
                "rendered card untouched.")
            if self.current_ai_bubble and self.current_ai_bubble.is_loading:
                self.current_ai_bubble.set_loading(False)
            self._notify_bridge_turn_finished(
                entry={
                    "role": "assistant",
                    "content": "Scholar Navis 正在桌面端等待你的交互卡片确认（ask_user / Deep Plan），确认后将自动同步继续。",
                    "status": "awaiting_user_input",
                },
                status="awaiting_user_input",
            )
            self.current_ai_bubble = None
            self._sync_regenerate_available()
            self.scroll_to_bottom(force=False)
            return

        if self.current_ai_bubble and self.current_ai_bubble.is_loading:
            self.current_ai_bubble.set_loading(False)

        full_text = self.current_ai_text

        # 统一分离：正文 / 追问块 / 引用块（与流式渲染共用同一逻辑）
        split = split_follow_ups(full_text)
        main_text = split.main_text
        web_guide_plan = None
        if main_text.strip():
            try:
                from src.core.web_guide_sync import parse_web_guide_plan, render_plan_markdown
                parsed_plan, prose_prefix = parse_web_guide_plan(main_text)
                if parsed_plan is not None:
                    web_guide_plan = parsed_plan
                    rendered_md = render_plan_markdown(parsed_plan, prose_prefix)
                    if rendered_md:
                        main_text = rendered_md
            except Exception as _wperr:
                logger.debug("parse_web_guide_plan skipped: %s", _wperr)
        self.current_ai_text = main_text + split.cites_html
        self.logger.debug(
            "Follow-up split finished: main=%d chars, questions=%d, cites=%d chars.",
            len(split.main_text), len(split.questions), len(split.cites_html),
        )

        idx = getattr(self.current_ai_bubble, 'index', -1)
        if self.current_ai_text.strip():
            final_html = self._format_response(self.current_ai_text, idx)
            if not str(final_html or "").strip():
                # 有原文却渲染出空 HTML（典型是整轮只产出被展示侧剥离的工具调用文本）：
                # 退回纯文本，至少让用户看到这一轮到底输出了什么，而不是一个空气泡。
                self.logger.warning(
                    "Formatted answer is empty though %d chars of raw text exist "
                    "(index=%s); rendering the raw text instead.",
                    len(self.current_ai_text), idx)
                from html import escape as _escape
                final_html = f"<pre>{_escape(self.current_ai_text)}</pre>"
        else:
            # 空回答：这是程序侧的问题（模型没产出 / 被展示侧过滤干净），必须留日志
            # 并给出可读提示，不能只画一个空白气泡。
            self.logger.warning(
                "Turn finished with an empty answer (history=%d turns, raw=0 chars).",
                len(getattr(self, 'history', []) or []))
            final_html = tr("No response.")
        # 替换正文会让高度在下一轮事件循环才收敛：先记下"替换前是否在底部"，收尾后
        # 再补一次贴底（见 settle_scroll_after_layout），否则错误面板/最终排版一替换，
        # 视图会停在中间，看起来像往上跳了一下。
        was_at_bottom = self.is_at_bottom()
        self.current_ai_bubble.set_content(final_html)
        # 流式已结束：强制收敛气泡高度（中途态可能把高度写成偏大值且因幂等缓存不回落）
        if hasattr(self.current_ai_bubble, 'force_resync_height'):
            self.current_ai_bubble.force_resync_height()
        self.settle_scroll_after_layout(was_at_bottom)

        # 追问建议：优先使用结构化产出（suggest_follow_ups 工具）；缺失时回退文本解析
        # （历史消息重渲染、非 Agent 模式等兼容路径）。
        structured_questions = getattr(self, '_structured_follow_ups', None)
        self._structured_follow_ups = None
        questions = structured_questions or split.questions
        if questions:
            self.render_follow_up_buttons(questions)

        entry = {"role": "assistant", "content": self.current_ai_text}
        if web_guide_plan is not None:
            entry["web_guide_plan"] = web_guide_plan
        self._attach_references(entry)
        self._attach_usage(entry)
        self._attach_ui_cards(entry)
        self.history.append(entry)
        # 轮次边界落盘：先清零 current_ai_bubble 再通知桥接，防止外部立即拉取时读到残留 is_generating=True
        self.current_ai_bubble = None
        self._autosave_session()
        self._notify_bridge_turn_finished(
            entry=entry,
            status="awaiting_user_input" if awaiting else "done",
        )
        self._sync_regenerate_available()   # 回答结束：本轮的重新发起入口此刻出现
        self.logger.info("AI response generation finished and UI updated.")

    @staticmethod
    def _citations_hidden_for(msg) -> bool:
        """历史消息是否应隐藏引用标记：没有引用列表就没有可点的编号。

        生成期的隐藏由 :attr:`_citations_hidden` 控制；重放历史消息时改用这条
        判据——旧记录里可能只剩 ``[n]`` 而条目早已丢失，显示出来只会是空卡。
        """
        return not bool((msg or {}).get("references"))

    @staticmethod
    def _without_citation_markers(text):
        """抹掉正文里的引用标记（取消 / 报错出口用）。

        这两种出口不会生成参考文献列表，编号也就没有落点；留着标记只会让用户
        点到一张空卡。抹除口径与生成期隐藏一致，见
        :func:`src.core.references.strip_citation_markers`。
        """
        from src.core.references import strip_citation_markers
        return strip_citation_markers(text or "")

    def _attach_references(self, entry: dict):
        """把当前 AI 气泡的引用条目写入历史条目（导出无损留存的唯一写入点）。

        引用条目此前只存在于 :class:`CitationPopupController` 的内存缓存里，
        导出再导入后便会全部丢失（正文 ``[n]`` 仍在，悬停却只剩占位文案）。
        故在收尾落历史时按气泡编号取出并挂到该条 ``references`` 字段上：
        ``ExportChatTask`` 的无损导出会原样序列化，导入 / 编辑重发再整批回灌。
        """
        bubble = getattr(self, "current_ai_bubble", None)
        idx = getattr(bubble, "index", -1) if bubble is not None else -1
        try:
            from src.ui.components.citation_popup import CitationPopupController
            refs = CitationPopupController.instance().references_for(idx)
        except Exception as e:  # pragma: no cover - 纯防御
            self.logger.debug("Reference snapshot for message #%s skipped: %s", idx, e)
            return
        if refs:
            entry["references"] = refs
            self.logger.debug("Attached %d reference(s) to history message #%s.",
                              len(refs), idx)

    def _attach_usage(self, entry: dict):
        """把本轮 token 用量写入历史条目（读数持久化的唯一写入点）。

        计数器原本只活在气泡的按钮行里：重启应用、切换标签页、导出再导入之后
        一条都对不上。用量是这一轮回答的属性，应与正文、引用一样随历史保存。
        """
        usage = getattr(self, "_current_usage", None)
        if isinstance(usage, dict) and usage:
            entry["usage"] = dict(usage)

    def _restore_message_usage(self, bubble, msg):
        """把历史条目里的 token 用量回灌到重建后的气泡（:meth:`_attach_usage` 的读取侧）。"""
        usage = (msg or {}).get("usage") if isinstance(msg, dict) else None
        if bubble is None or not isinstance(usage, dict):
            return
        setter = getattr(bubble, "set_token_stats", None)
        if not callable(setter):
            return
        try:
            setter(usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0),
                   estimated=bool(usage.get("estimated", False)),
                   elapsed_ms=usage.get("elapsed_ms"))
        except Exception as e:      # 纯展示，失败不得影响历史回灌
            logger.debug("Token stats restore skipped for message #%s: %s",
                         getattr(bubble, "index", -1), e)

    def _attach_ui_cards(self, entry: dict):
        """把当前 AI 气泡内组件的交互结果写入历史条目（自动保存 / 导出共用的写入点）。

        正文标记只记录"生成时的事实"，用户在这些卡片里做了什么（选了哪些选项、
        是否确认绘图方案、计划被改成什么）只存在于内存里。这里在收尾落历史时导出，
        启动恢复与归档导入再整批回灌并冻结为只读组件。
        """
        bubble = getattr(self, "current_ai_bubble", None)
        snapshots_of = getattr(bubble, "card_snapshots", None)
        if bubble is None or not callable(snapshots_of):
            return
        try:
            snapshots = snapshots_of()
        except Exception as e:      # pragma: no cover - 纯防御
            self.logger.warning("Card snapshot skipped for message #%s: %s",
                                getattr(bubble, "index", -1), e)
            return
        if snapshots:
            entry["ui_components"] = snapshots
            self.logger.debug("Attached %d UI card state(s) to history message #%s.",
                              len(snapshots), getattr(bubble, "index", -1))

    @staticmethod
    def _build_error_marker(msg):
        """把任务端传回的错误转换为统一错误面板标记。

        - 任务端结构化 JSON（{"title","body","details"}）原样转为面板
          payload（details 缺省时回退为 title+body）；
        - 非结构化文本（程序自身异常）包装为通用 payload：首行摘要进入
          正文，完整原文进入折叠详情。

        所有报错最终都渲染为同一样式的 ErrorPanelWidget（含可折叠的
        Technical Details 技术详情栏），保证美术样式全局一致。

        :return: ``<error_panel data="...">`` 标记字符串。
        """
        import json as _json

        from src.core.llm_errors import error_marker, friendly_payload

        data = None
        if isinstance(msg, str) and msg.strip().startswith("{"):
            try:
                parsed = _json.loads(msg)
                if isinstance(parsed, dict) and "body" in parsed:
                    data = {
                        "title": str(parsed.get("title", "Generation Error")),
                        "body": str(parsed.get("body", "")),
                        "details": str(parsed.get("details", "") or
                                       f"{parsed.get('title', '')}\n{parsed.get('body', '')}"),
                    }
                    if isinstance(parsed.get("i18n"), dict):
                        data["i18n"] = parsed["i18n"]
            except ValueError:
                data = None
        if data is None:
            raw = str(msg or "").strip()
            data = friendly_payload("Generation Error", raw.split("\n", 1)[0][:300], details=raw)
        return error_marker(data)

    def on_chat_error(self, msg):
        """处理对话任务抛出的异常，恢复 UI 状态并展示错误"""
        if hasattr(self, '_render_timer'):
            self._render_timer.stop()
        self.set_controls_enabled(True)

        self.input_container.btn_stop.setText(tr("Stop"))
        self.input_container.btn_stop.setEnabled(True)
        if getattr(self, '_awaiting_user_input', False):
            # 提问卡已渲染但本轮后续流程失败：保持等待锁定，
            # 用户仍可在卡片上作答，或点 Stop 解除等待状态。
            self.input_container.btn_send.setVisible(False)
            self.input_container.btn_stop.setVisible(True)
            self.input_container.set_send_locked(True)
        else:
            self.input_container.btn_stop.setVisible(False)
            self.input_container.btn_send.setVisible(True)
            # 报错路径同样要解锁发送（生成期间按钮被真正禁用）。
            self.input_container.set_send_locked(False)

        if self.current_ai_bubble:
            self.current_ai_bubble.set_loading(False)
            self.current_ai_bubble.is_interrupted = True

        # 统一错误面板：任务端结构化 JSON 与程序自身异常都转换为
        # <error_panel> 标记，由气泡渲染为同一样式的错误组件（含折叠详情）。
        error_marker = self._build_error_marker(msg)

        if self.current_ai_text.strip():
            self.current_ai_text += "\n\n" + error_marker
        else:
            self.current_ai_text = error_marker

        # 渲染到气泡
        was_at_bottom = self.is_at_bottom()
        if self.current_ai_bubble:
            idx = getattr(self.current_ai_bubble, 'index', -1)
            final_html = self._format_response(self.current_ai_text, idx)
            self.current_ai_bubble.set_content(final_html)

        # 记录到历史避免上下文结构断裂。报错同样没有参考文献列表，引用标记一并
        # 抹掉，避免历史里留下查不到著的编号。
        entry = {
            "role": "assistant",
            "content": self._without_citation_markers(self.current_ai_text),
            "status": "error"
        }
        self._attach_usage(entry)
        self._attach_ui_cards(entry)
        self.history.append(entry)
        # 轮次边界落盘：报错同样是一轮结束，先清零 current_ai_bubble 再通知桥接
        self.current_ai_bubble = None
        self._autosave_session()
        self._notify_bridge_turn_finished(entry=entry, status="error", error=str(msg or "Generation failed"))

        self._sync_regenerate_available()   # 意外结束同样是一轮的出口
        # 完整原始错误（含 JSON payload 中的 details）写入日志
        self.logger.error("Chat task failed.\n%s", msg)
        ToastManager().show(tr("Generation failed due to an error."), "error")
        # 报错同样不强制拉回底部（错误已在气泡内呈现），但替换前就在底部时要等布局
        # 收敛后补一次——见 settle_scroll_after_layout。
        self.settle_scroll_after_layout(was_at_bottom)

    def _notify_bridge_turn_finished(self, entry=None, status: str = "done", error: str = ""):
        tab_id = self._tab_id()
        try:
            from src.api.gui_chat_bridge import GuiChatBridge
            bridge = GuiChatBridge.instance()
            ver = bridge.bump_tab_version(tab_id)
            active_turn = getattr(self, "_active_bridge_turn", None)
            self._active_bridge_turn = None
            turn_id = active_turn.get("turn_id") if isinstance(active_turn, dict) else None
            if turn_id:
                api_msgs = bridge._sanitize_messages_for_api([entry] if isinstance(entry, dict) else [])
                payload = {
                    "ok": status != "error",
                    "status": status,
                    "tab_id": tab_id,
                    "sync_version": ver,
                    "message": api_msgs[0] if api_msgs else (entry or {}),
                }
                if error:
                    payload["error"] = error
                bridge.complete_turn_waiter(turn_id, payload)
        except Exception as e:
            logger.debug("Bridge turn notification skipped: %s", e)
