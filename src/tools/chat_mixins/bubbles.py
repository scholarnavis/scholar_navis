"""Bubble flow mixin: bubble creation, scrolling, follow-ups, link routing.

拆分自 src/tools/chat_tool.py：负责气泡生命周期、滚动定位与追问组件管理。
"""
import logging

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from src.core.i18n import tr
from src.ui.components.chat_bubble import ChatBubbleWidget
from src.ui.components.pill_button import FollowUpGroupWidget
from src.ui.components.toast import ToastManager

logger = logging.getLogger(__name__)


class ChatBubblesMixin:
    """气泡渲染与视图滚动。"""

    def _ensure_chat_ui(self):
        """确保聊天界面骨架已构建。

        外部路由（如 main_window.route_dev_test）可能早于 UI 构建触发
        气泡方法；此时先补建 UI，避免 chat_layout/scroll_area 未定义。
        """
        if getattr(self, 'chat_layout', None) is None:
            logger.warning("Chat UI not built yet; building lazily before bubble ops.")
            self.get_ui_widget()

    def add_bubble(self, text, is_user, context_html=None, image_files=None,
                   placeholder_files=None):
        self._ensure_chat_ui()
        if is_user:
            self.remove_old_follow_ups()
            for i in range(self.chat_layout.count()):
                item = self.chat_layout.itemAt(i)
                if item and item.widget():
                    w = item.widget()
                    if hasattr(w, 'is_user') and w.is_user:
                        w.disable_edit()

        index = len(self.history)
        bubble = ChatBubbleWidget(text, is_user, index, context_html=context_html)
        bubble.index = index
        # 反向引用：气泡在主题切换时需要回到"原始文本"重跑完整渲染管线
        # （think 面板 / Mermaid 卡片等上游生成区块的主题色只能这样刷新）。
        bubble._owner_tool = self

        # 用户消息携带的图片附件：在气泡内渲染可点击的缩略图条
        if image_files:
            bubble.set_image_files(image_files)
        # 未能内嵌 / 源文件缺失的附件：在气泡内显示文件名与原因
        if placeholder_files:
            bubble.set_file_placeholders(placeholder_files)

        # Inject the translator config so plot-plan cards can translate non-English
        # user edits back to English before the plan is confirmed and re-sent.
        if hasattr(self, 'trans_selector'):
            bubble.translator_config = self.trans_selector.get_current_config()

        # Plot-plan confirmation cards may appear in AI bubbles; forward the final
        # English requirement to the chat tool so it re-sends it to the AI to render.
        bubble.sig_plot_plan_confirm.connect(self.handle_plot_plan_confirm)
        # Ask-user 澄清卡 / Deep-plan 计划卡：用户操作回灌到发送管线
        bubble.sig_ask_user_submit.connect(self.handle_ask_user_submit)
        bubble.sig_deep_plan_confirm.connect(self.handle_deep_plan_confirm)
        bubble.sig_deep_plan_skip.connect(self.handle_deep_plan_skip)

        # 交互卡 / 高级 UI 组件的状态落定：立即回写该条历史并落盘（见 card_registry）
        bubble.sig_card_state_changed.connect(self._on_bubble_cards_changed)

        # 书签：气泡只负责"选区 → 锚点载荷"与"画下划线"，落历史 / 落盘由会话层负责。
        # 都带气泡自身作为默认参数，避免信号只传 id 时无法确定是哪条消息。
        bubble.sig_bookmark_requested.connect(
            lambda payload, b=bubble: self._on_bubble_bookmark_requested(b, payload))
        bubble.sig_bookmark_remove_requested.connect(
            lambda bid, b=bubble: self._on_bubble_bookmark_remove(b, bid))
        bubble.sig_bookmark_hover.connect(
            lambda bid, rect, b=bubble: self._on_bubble_bookmark_hover(b, bid, rect))
        bubble.sig_bookmark_move.connect(self._on_bubble_bookmark_move)
        bubble.sig_bookmark_leave.connect(self._on_bubble_bookmark_leave)

        # 链接路由统一走气泡的 sig_link_clicked：正文块（lbl_text）与拆分出的
        # 滚动块（表格 / 引用 / 代码块 / 思考链）内部的 anchorClicked 都会转发到
        # 该信号，避免只连接 lbl_text 导致其他块里的链接（cite://、think:// 等）失效。
        bubble.sig_link_clicked.connect(self.handle_link_click)
        if is_user:
            bubble.sig_edit_confirmed.connect(self.handle_edit_resend)
            # 重新发起：与"编辑"同在最新那条用户消息上（"是不是最新"与编辑同源，见
            # ChatBubbleWidget.disable_edit），但**只在本轮结束之后**才出现（见
            # _sync_regenerate_available）；忙时不给入口，而不是给一个点了被拒的按钮。
            bubble.sig_regenerate_clicked.connect(self.handle_regenerate_last_turn)

        self.chat_layout.addWidget(bubble)

        if not getattr(self, '_is_editing', False):
            if is_user:
                QTimer.singleShot(50, lambda: self.scroll_to_user_message(bubble))
            else:
                # AI 气泡出现时只在用户本来就在底部时跟随，不打断上翻阅读
                QTimer.singleShot(50, lambda: self.scroll_to_bottom(smooth=True, force=False))
        return bubble

    def _sync_regenerate_available(self):
        """"重新发起"入口的**唯一判据**：本轮结束了吗。

        "本轮是否结束"= 三件事同时成立：

        1. 没有正在生成的回答（``current_ai_bubble`` 为空）；
        2. 没有停在等待作答的暂停态（``_awaiting_user_input``）——那是本轮进行中，不是
           结束；
        3. 没有正在进行的会话回灌（``_history_rebuild_state``）。

        调用点是本轮的**各条出口**（正常结束 / 用户停止 / 报错 / 等待被解除 / 会话恢复
        完成），每处都只是"状态变了，重算一次"，判据本身只在这里一份。
        """
        if getattr(self, 'chat_layout', None) is None:
            return
        available = (getattr(self, 'current_ai_bubble', None) is None
                     and not getattr(self, '_awaiting_user_input', False)
                     and getattr(self, '_history_rebuild_state', None) is None)
        for i in range(self.chat_layout.count()):
            item = self.chat_layout.itemAt(i)
            widget = item.widget() if item is not None else None
            setter = getattr(widget, 'set_regenerate_available', None)
            if callable(setter):
                setter(available)

    def _restore_message_references(self, bubble, msg):
        """把历史条目携带的引用整批回灌引用缓存（按该气泡的新编号）。

        历史重放（导入 / 编辑重发）会重建气泡并重新分配编号，编号空间与原文
        一致，故直接以新气泡编号写入即可让正文 ``[n]`` 重新可悬停、可溯源。
        引用条目由 :meth:`ChatResponseFlowMixin._attach_references` 在收尾时写入
        ``history``，此处为其对称的读取侧。
        """
        refs = msg.get("references") if isinstance(msg, dict) else None
        if not refs or bubble is None:
            return
        idx = getattr(bubble, "index", -1)
        try:
            from src.ui.components.citation_popup import CitationPopupController
            CitationPopupController.instance().merge_references(refs, idx)
            logger.debug("Restored %d reference(s) for message #%s.", len(refs), idx)
        except Exception as e:  # pragma: no cover - 纯防御
            logger.warning("Failed to restore references for message #%s: %s", idx, e)

    def _restore_message_cards(self, bubble, msg):
        """把历史条目里的组件交互结果回灌并冻结（与 :meth:`_restore_message_references` 对称）。

        历史重放时组件由正文标记重建，用户当初的选择 / 确认结果存在
        ``ui_components`` 里；这里回灌后整卡冻结为只读（文字仍可框选），使历史中的
        卡片与"回答完就不允许修改"的线上行为完全一致。没有快照时同样执行冻结——
        历史里的组件一律属于过去，不允许再改。
        """
        restore = getattr(bubble, "restore_card_states", None)
        if not callable(restore):
            return
        try:
            restore((msg or {}).get("ui_components") if isinstance(msg, dict) else None)
        except Exception as e:  # pragma: no cover - 纯防御
            logger.warning("Failed to restore card states for message #%s: %s",
                           getattr(bubble, "index", -1), e)

    def show_dev_note(self, text):
        """Show a display-only note bubble (left-aligned, muted info banner) to the user.

        This bubble is NOT appended to ``self.history`` and therefore never
        reaches the LLM — it is purely a user-visible annotation (used by the
        developer-mode tests to label what is being exercised).
        """
        from src.core.theme_manager import ThemeManager

        self._ensure_chat_ui()
        index = len(self.history)
        tm = ThemeManager()
        muted = tm.color("text_muted")
        accent = tm.color("accent")
        note_html = (
            f'<div style="color:{muted}; font-size:12px; '
            f'border-left:3px solid {accent}; padding-left:8px;">'
            f'{text}</div>'
        )
        bubble = ChatBubbleWidget(
            note_html, is_user=False, index=index,
            context_html=None, msg_type=ChatBubbleWidget.MSG_AI,
        )
        bubble._raw_source = note_html
        bubble.index = index
        self.chat_layout.addWidget(bubble)
        QTimer.singleShot(50, lambda: self.scroll_to_bottom(smooth=True, force=False))
        return bubble

    def inject_dev_demo(self, user_text, ai_text, references=None):
        """Inject a fake user+AI bubble pair (developer render preview).

        Used by the Developer Mode "Render Preview" test to showcase the
        rendering capabilities without any AI / network call:

        * Neither bubble is appended to ``self.history``, so the demo text
          never leaks into the LLM context of later real turns.
        * The AI bubble goes through the same final rendering pipeline as a
          real answer (``_format_response``: Markdown / LaTeX degradation /
          identifier auto-linking / file links / Mermaid cards / inline
          ``[n]`` citations).
        * The user bubble has editing disabled so the demo text cannot be
          accidentally re-sent through the real generation pipeline.
        * ``references`` (optional) are written into the citation popup cache
          keyed by this bubble's index, so hovering / clicking the demo's
          ``[n]`` markers opens the real compact card and detail panel.
        """
        self._ensure_chat_ui()
        user_bubble = self.add_bubble(user_text, is_user=True)
        user_bubble.disable_edit()
        ai_bubble = self.add_bubble("", is_user=False)
        # 记住原始文本：演示气泡不进 history，主题切换时只能靠这里回源重渲染
        ai_bubble._raw_source = ai_text
        if references:
            try:
                from src.ui.components.citation_popup import CitationPopupController
                CitationPopupController.instance().merge_references(
                    references, ai_bubble.index)
                logger.info("Dev render preview: %d citation(s) seeded for message #%d.",
                            len(references), ai_bubble.index)
            except Exception as e:
                logger.warning("Failed to seed demo citations: %s", e)
        ai_bubble.set_content(self._format_response(ai_text, ai_bubble.index))
        logger.info("Dev render preview injected (2 bubbles, no history, no LLM call).")
        return ai_bubble

    def rerender_bubble_from_source(self, bubble) -> bool:
        """用"原始文本"重跑完整渲染管线，刷新单个气泡的全部主题样式。

        与 ``handle_link_click`` 的局部重绘同一思路，但可被气泡自身在
        ``theme_changed`` 时调用。优先级：

        1. 流式中的当前回答 -> ``current_ai_text``（最新累积文本）；
        2. 气泡自带的 ``_raw_source``（如开发者模式的演示气泡）；
        3. 会话历史 ``history[index]['content']``。

        取不到原始文本时返回 False，由调用方回退为对已渲染内容重渲染。
        """
        idx = getattr(bubble, 'index', -1)
        raw = ""
        if bubble is getattr(self, 'current_ai_bubble', None):
            # 流式中的回答与 _throttled_render 保持一致：先分离追问块，
            # 避免重渲染瞬间把 suggestions 混进正文。
            streaming = getattr(self, 'current_ai_text', "") or ""
            if streaming.strip():
                try:
                    from src.core.follow_ups import split_follow_ups
                    split = split_follow_ups(streaming.lstrip(), log_success=False)
                    raw = split.main_text + split.cites_html
                except Exception as e:
                    logger.debug(f"split_follow_ups unavailable during re-render: {e}")
                    raw = streaming
        if not raw:
            raw = getattr(bubble, '_raw_source', "") or ""
        if not raw and 0 <= idx < len(self.history):
            raw = self.history[idx].get('content', '') or ""
        if not raw:
            return False
        # 历史消息按"有没有引用列表"决定是否显示 [n]（与回灌时同一判据）；
        # 流式中的回答由 _citations_hidden 控制，_format_response 的默认值会处理。
        hide = None
        if bubble is not getattr(self, 'current_ai_bubble', None) and 0 <= idx < len(self.history):
            hide = self._citations_hidden_for(self.history[idx])
        bubble.set_content(self._format_response(raw, idx, hide_citations=hide))
        return True

    def is_at_bottom(self, threshold: int = 50) -> bool:
        """视口是否已停在（接近）底部。

        用于"是否跟随新内容"的判断：只有用户本来就在底部时才自动滚到底，否则保持
        其阅读位置——此前多处收尾动作无条件 ``setValue(maximum)``，会把正在上翻
        查看历史的用户强行拽回底部。
        """
        # 自动滚动的收尾动作都先问这里（scroll_to_bottom / 各处 50ms 迟到回调），
        # 所以闸门设在这一处就够：关闭标签页后控件已删除，一律当作"不在底部"。
        if self._closed:
            return False
        sb = self.scroll_area.verticalScrollBar()
        return (sb.maximum() - sb.value()) <= threshold

    def scroll_to_bottom(self, smooth=False, force=True):
        """滚到对话底部。

        ``force=False`` 时仅在用户已处于底部才滚动（阈值见 :meth:`is_at_bottom`），
        供 AI 输出结束、报错、取消、追问建议等**非用户主动**的收尾动作使用；用户
        自己发送消息、点击"到底部"按钮等主动行为仍用 ``force=True``。
        """
        # 关闭后任何路径都不得再碰滚动条（force=True 绕过了 is_at_bottom 的闸门）。
        if self._closed:
            return
        if not force and not self.is_at_bottom():
            return

        sb = self.scroll_area.verticalScrollBar()
        target = sb.maximum()

        if smooth and hasattr(self, 'scroll_anim') and sb.value() != target:
            self.scroll_anim.stop()
            self.scroll_anim.setDuration(250)  # 250毫秒的平滑过渡
            self.scroll_anim.setStartValue(sb.value())
            self.scroll_anim.setEndValue(target)
            self.scroll_anim.start()
        else:
            sb.setValue(target)

    def settle_scroll_after_layout(self, was_at_bottom: bool) -> None:
        """正文被整体替换后，等布局收敛再贴底一次。

        ``set_content`` 换掉正文时，气泡高度要到**下一轮事件循环**才定下来：此刻的
        ``scrollBar.maximum()`` 仍按旧内容计算，直接滚会落在偏小的值上；等高度收敛，
        视图就停在中间，看着像"渲染完成时往上跳了一下"（错误面板替换流式中间态时
        最明显）。因此调用方在替换前记录 ``was_at_bottom``，替换后交给这个延迟贴底。

        只在替换前处于底部时补滚：用户上翻阅读时不能被拽回底部。
        """
        if not was_at_bottom or self._closed:
            return
        QTimer.singleShot(0, lambda: self.scroll_to_bottom(force=True))

    def scroll_to_message_top(self, bubble_widget, smooth=True):
        """滚动到指定气泡的顶部，使其顶端完整可见（留 10px 呼吸间距）。

        供长回答导航按钮使用：点击后回到当前阅读的 AI 回答开头。
        """
        # 气泡与滚动条都已随标签页释放时不得再取几何（见 _closed）。
        if self._closed:
            return
        target_y = max(0, bubble_widget.y() - 10)
        sb = self.scroll_area.verticalScrollBar()

        if smooth and hasattr(self, 'scroll_anim') and sb.value() != target_y:
            self.scroll_anim.stop()
            self.scroll_anim.setDuration(300)
            self.scroll_anim.setStartValue(sb.value())
            self.scroll_anim.setEndValue(target_y)
            self.scroll_anim.start()
        else:
            sb.setValue(target_y)

    def scroll_to_user_message(self, bubble_widget):
        QApplication.processEvents()
        self.scroll_to_message_top(bubble_widget)

    def render_follow_up_buttons(self, questions):
        if not questions:
            return

        self.follow_up_group = FollowUpGroupWidget(
            questions,
            self._trigger_follow_up,
            self._edit_follow_up
        )

        # 将其作为对话流的一个整体插入
        self.chat_layout.addWidget(self.follow_up_group)

        if not getattr(self, '_is_editing', False):
            # 追问建议属于收尾动作：用户正在上翻时不强行拉到底部
            QTimer.singleShot(50, lambda: self.scroll_to_bottom(force=False))

    def remove_bubbles_after(self, index: int) -> int:
        """移除历史下标大于 ``index`` 的消息气泡（连同其上的卡片）。

        只服务"撤销最后一轮"的场景（重新生成）：前面的对话原封不动，因此不必像
        编辑重发那样整段重建。按气泡自带的编号从尾部逐个取下，遇到第一个不超过
        ``index`` 的气泡就停手——布局里的气泡严格按编号追加，这一条足以界定边界。

        :return: 实际移除的气泡数量。
        """
        removed = 0
        for i in range(self.chat_layout.count() - 1, -1, -1):
            item = self.chat_layout.itemAt(i)
            widget = item.widget() if item is not None else None
            bubble_index = getattr(widget, 'index', None)
            if not isinstance(bubble_index, int):
                continue
            if bubble_index <= index:
                break
            self.chat_layout.takeAt(i)
            if hasattr(widget, 'clean_up_images'):
                widget.clean_up_images()
            widget.deleteLater()
            removed += 1
        return removed

    def remove_old_follow_ups(self):
        """清理历史中的追问组件，避免重复堆叠"""
        for i in range(self.chat_layout.count()):
            item = self.chat_layout.itemAt(i)
            if item and isinstance(item.widget(), FollowUpGroupWidget):
                item.widget().deleteLater()

    def clear_follow_up_shelf(self):
        while self.follow_up_shelf_layout.count() > 0:
            item = self.follow_up_shelf_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.follow_up_shelf.setVisible(False)

    def clear_chat_history(self):
        self.cancel_generation()
        self.current_ai_bubble = None
        self.history.clear()
        # 清空即"不再恢复"：快照文件必须同步删除，否则下次启动会把刚清掉的对话找回来
        self._forget_autosaved_session()
        try:
            from src.api.gui_chat_bridge import GuiChatBridge
            GuiChatBridge.instance().bump_tab_version(self._tab_id())
        except Exception:
            pass
        # 读盘还挂在后台时同样要作废：迟到快照会把刚清掉的内容灌回来。
        container = getattr(self, "tabs_container", None)
        discard = getattr(container, "discard_history_read", None)
        if callable(discard):
            discard(self.tab_id)
        # 引用缓存与对话同生命周期：清空后编号空间重置，必须一并清掉，
        # 否则新会话尚未登记的 [n] 会命中上一会话残留的旧条目。
        from src.ui.components.citation_popup import CitationPopupController
        CitationPopupController.instance().clear_store()
        self.clear_layout(self.chat_layout)

        self.clear_follow_up_shelf()

        self.input_container.unlock_input()

        self.input_container.clear_text()
        self.clear_attached_context()
        self.is_locked = False
        ToastManager().show(tr("Chat history cleared."), "success")

    def clear_layout(self, layout):
        while layout.count() > 0:
            item = layout.takeAt(0)
            widget = item.widget()
            if widget:
                if hasattr(widget, 'clean_up_images'):
                    widget.clean_up_images()
                widget.deleteLater()
            elif item.spacerItem():
                pass

    def handle_link_click(self, url):
        """统一代理链接路由"""
        from src.ui.components.text_formatter import TextFormatter

        def trigger_render(idx):
            # 仅寻找被点击的那个气泡进行局部重绘
            for i in range(self.chat_layout.count()):
                item = self.chat_layout.itemAt(i)
                if item and item.widget():
                    w = item.widget()
                    from src.ui.components.chat_bubble import ChatBubbleWidget
                    if isinstance(w, ChatBubbleWidget) and getattr(w, 'index', -1) == idx:
                        is_streaming = w == getattr(self, 'current_ai_bubble', None)
                        raw_text = self.current_ai_text if is_streaming else (
                            self.history[idx]['content'] if idx < len(self.history) else "")
                        if raw_text:
                            # 历史消息按"有没有引用列表"决定是否显示 [n]；流式中的
                            # 回答由 _citations_hidden 的默认值处理。
                            hide = (None if is_streaming else
                                    self._citations_hidden_for(self.history[idx]))
                            w.set_content(self._format_response(raw_text, idx,
                                                                hide_citations=hide))
                        break

        if not hasattr(self, 'mermaid_codes'):
            self.mermaid_codes = {}
        if not hasattr(self, 'user_toggled_thinks'):
            self.user_toggled_thinks = set()
        if not hasattr(self, 'expanded_thinks'):
            self.expanded_thinks = set()

        # 本方法是 Qt 信号槽的终点：此处抛出的异常会一路回到事件循环，被全局异常
        # 处理器判定为致命错误并直接退出应用。打开一个链接（尤其是需要 QtWebEngine
        # 的查看器，缺系统库时导入即失败）不该有这种杀伤力，故在此收口。
        try:
            TextFormatter.handle_link_click(
                url=url, parent_widget=self, mermaid_cache=self.mermaid_codes,
                user_toggled_thinks=self.user_toggled_thinks,
                expanded_indices=self.expanded_thinks,
                render_callback=trigger_render
            )
        except Exception:
            logger.exception("Unhandled error while handling link: %s", url)
            ToastManager().show(tr("Failed to open the link."), "error")
