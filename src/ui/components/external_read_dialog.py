"""工作区外本地文件只读授权弹窗（桌面端 ↔ 浏览器扩展实时同步）。

AI 请求读取工作区之外的本地文件或目录时，任务线程挂起并弹出本窗口（非抢焦点，
并配合系统通知），同时浏览器扩展也会同步收到同一条待授权请求：
- 用户在桌面端点击「拒绝 / 仅本次允许 / 允许此文件 / 允许此目录」后，立即唤醒任务
  线程，浏览器扩展同步消失并刷新已授权列表；
- 若用户在浏览器扩展先行授权或拒绝，本窗口通过 500ms 轮询检测到挂起槽已结算，
  自动关闭并弹出非阻塞 Toast 提示同步结果。
"""

from __future__ import annotations

import logging
import os

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from src.core.i18n import tr
from src.core.theme_manager import ThemeManager, strong_weight_css
from src.ui.components.dialogs.base import BaseDialog

logger = logging.getLogger(__name__)

__all__ = ["ExternalReadRequestDialog"]


def _format_size(size_bytes: int) -> str:
    n = max(0, int(size_bytes or 0))
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


class ExternalReadRequestDialog(BaseDialog):
    """工作区外只读访问授权窗口（支持 FIFO 队列与外部浏览器同步结算）。"""

    def __init__(
        self,
        parent=None,
        data=None,
        conversation_id: str = "",
        queue_index: int = 1,
        queue_total: int = 1,
    ):
        super().__init__(parent, title=tr("Read-only access request"), width=580)
        self._data = dict(data or {})
        self._conversation_id = str(conversation_id or "")
        self._request_id = str(self._data.get("request_id") or "")
        self._queue_index = max(1, int(queue_index or 1))
        self._queue_total = max(self._queue_index, int(queue_total or 1))
        self._settled = False
        self.deny_all = False
        self._ext_poll_timer = None
        self._build_ui()
        self._apply_theme()
        self._start_external_settlement_watch()

    def _start_external_settlement_watch(self):
        """监听浏览器扩展等外部通道是否已处理该授权请求；已结算则自动关闭。"""
        if not self._conversation_id:
            return
        from src.core import external_read_bridge

        if not external_read_bridge.pending(self._conversation_id, self._request_id or None):
            return

        timer = QTimer(self)
        timer.setInterval(500)

        def _check_settled():
            if self._settled:
                timer.stop()
                return
            if not external_read_bridge.pending(self._conversation_id, self._request_id or None):
                timer.stop()
                self._settled = True
                dec = external_read_bridge.get_decision(self._request_id)
                try:
                    from src.ui.components.toast import ToastManager

                    if dec and dec.get("decided_by") == "browser_extension":
                        if dec.get("approved"):
                            ToastManager().show(
                                tr("Read-only authorization synced from browser extension."),
                                "info",
                            )
                        else:
                            ToastManager().show(
                                tr("Read-only request denied from browser extension."),
                                "info",
                            )
                except Exception:
                    pass
                self.accept()

        timer.timeout.connect(_check_settled)
        timer.start()
        self._ext_poll_timer = timer

    def _build_ui(self):
        target_type = str(self._data.get("target_type") or "file").strip().lower()
        is_dir = target_type == "directory"
        resolved_path = str(self._data.get("resolved_path") or self._data.get("path") or "").strip()
        parent_dir = str(self._data.get("parent_dir") or "").strip()
        reason = str(self._data.get("reason") or "").strip()
        size_bytes = int(self._data.get("size_bytes") or 0)
        is_symlink = bool(self._data.get("is_symlink"))

        self.lbl_queue = QLabel("")
        self.lbl_queue.setObjectName("ExtReadQueueBadge")
        self.lbl_queue.setVisible(False)
        self.content_layout.addWidget(self.lbl_queue)

        badge_row = QHBoxLayout()
        badge_row.setContentsMargins(0, 0, 0, 0)
        badge_row.setSpacing(8)
        self.lbl_badge = QLabel(tr("READ-ONLY · Cannot modify or delete files"))
        self.lbl_badge.setObjectName("ExtReadBadge")
        badge_row.addWidget(self.lbl_badge)
        badge_row.addStretch()
        self.content_layout.addLayout(badge_row)

        heading_text = (
            tr("The AI wants to list a directory outside the workspace:")
            if is_dir
            else tr("The AI wants to read a file outside the workspace:")
        )
        self.lbl_heading = QLabel(heading_text)
        self.lbl_heading.setWordWrap(True)
        self.lbl_heading.setObjectName("ExtReadHeading")
        self.content_layout.addWidget(self.lbl_heading)

        # Target path card
        path_box = QFrame()
        path_box.setObjectName("ExtReadPathBox")
        box_layout = QVBoxLayout(path_box)
        box_layout.setContentsMargins(12, 10, 12, 10)
        box_layout.setSpacing(6)

        self.lbl_path = QLabel(resolved_path or "-")
        self.lbl_path.setWordWrap(True)
        self.lbl_path.setObjectName("ExtReadPathText")
        self.lbl_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box_layout.addWidget(self.lbl_path)

        meta_parts = [tr("Directory") if is_dir else tr("File")]
        if not is_dir and size_bytes > 0:
            meta_parts.append(_format_size(size_bytes))
        if is_symlink:
            meta_parts.append(tr("Resolved from symlink"))

        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        self.lbl_meta = QLabel(" · ".join(meta_parts))
        self.lbl_meta.setObjectName("ExtReadMeta")
        meta_row.addWidget(self.lbl_meta)
        meta_row.addStretch()

        if resolved_path and os.path.exists(resolved_path):
            btn_reveal = QPushButton(tr("Show in Folder"))
            btn_reveal.setObjectName("ExtReadRevealBtn")
            btn_reveal.setCursor(Qt.PointingHandCursor)
            btn_reveal.clicked.connect(self._on_reveal_target)
            meta_row.addWidget(btn_reveal)

        box_layout.addLayout(meta_row)
        self.content_layout.addWidget(path_box)

        if reason:
            self.lbl_reason = QLabel(tr("Reason: {reason}").format(reason=reason))
            self.lbl_reason.setWordWrap(True)
            self.lbl_reason.setObjectName("ExtReadMeta")
            self.lbl_reason.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.content_layout.addWidget(self.lbl_reason)

        sync_hint = QLabel(
            tr("Authorization syncs automatically with the connected browser extension and applies read-only access to this conversation.")
        )
        sync_hint.setWordWrap(True)
        sync_hint.setObjectName("ExtReadHint")
        self.content_layout.addWidget(sync_hint)

        # Action buttons
        self.btn_deny = self.add_button(tr("Deny"), self._on_deny)
        self.btn_allow_once = self.add_button(tr("Allow Once"), lambda: self._decide(True, "once"))
        if not is_dir:
            self.btn_allow_file = self.add_button(
                tr("Allow File (This Chat)"),
                lambda: self._decide(True, "session_file"),
                is_primary=True,
            )
            if parent_dir:
                self.btn_allow_dir = self.add_button(
                    tr("Allow Folder (This Chat)"),
                    lambda: self._decide(True, "session_dir"),
                )
        else:
            self.btn_allow_dir = self.add_button(
                tr("Allow Folder (This Chat)"),
                lambda: self._decide(True, "session_dir"),
                is_primary=True,
            )

        self.set_queue_status(self._queue_index, self._queue_total)

    def set_queue_status(self, current_index: int, total_count: int) -> None:
        self._queue_index = max(1, int(current_index or 1))
        self._queue_total = max(self._queue_index, int(total_count or 1))
        remaining = max(0, self._queue_total - self._queue_index)
        if self._queue_total > 1:
            if remaining > 0:
                text = tr("Queue: {current} / {total} ({remaining} more waiting)").format(
                    current=self._queue_index,
                    total=self._queue_total,
                    remaining=remaining,
                )
            else:
                text = tr("Queue: {current} / {total} (last in queue)").format(
                    current=self._queue_index,
                    total=self._queue_total,
                )
            self.lbl_queue.setText(text)
            self.lbl_queue.setVisible(True)
        else:
            self.lbl_queue.setText("")
            self.lbl_queue.setVisible(False)

    def _apply_theme(self):
        super()._apply_theme()
        tm = ThemeManager()
        self.setStyleSheet(self.styleSheet() + f"""
            QLabel#ExtReadQueueBadge {{
                color: {tm.color('accent')}; font-size: 12px;
                font-weight: {strong_weight_css()}; border: none; background: transparent;
            }}
            QLabel#ExtReadBadge {{
                color: {tm.color('accent')};
                background-color: {tm.color('bg_input')};
                border: 1px solid {tm.color('border')};
                border-radius: 6px;
                padding: 3px 8px;
                font-size: 11px;
                font-weight: {strong_weight_css()};
            }}
            QLabel#ExtReadHeading {{
                color: {tm.color('text_main')}; font-size: 14px;
                font-weight: {strong_weight_css()}; border: none; background: transparent;
            }}
            QFrame#ExtReadPathBox {{
                background-color: {tm.color('bg_input')};
                border: 1px solid {tm.color('border')};
                border-radius: 8px;
            }}
            QLabel#ExtReadPathText {{
                color: {tm.color('text_main')};
                font-family: monospace;
                font-size: 12px;
                border: none;
                background: transparent;
            }}
            QLabel#ExtReadMeta, QLabel#ExtReadHint {{
                color: {tm.color('text_muted')}; font-size: 12px;
                border: none; background: transparent;
            }}
            QPushButton#ExtReadRevealBtn {{
                border: 1px solid {tm.color('border')};
                border-radius: 5px;
                padding: 2px 8px;
                font-size: 11px;
                color: {tm.color('text_main')};
                background: transparent;
            }}
            QPushButton#ExtReadRevealBtn:hover {{
                border-color: {tm.color('accent')};
                color: {tm.color('accent')};
            }}
        """)

    def _on_reveal_target(self):
        target = str(self._data.get("resolved_path") or self._data.get("path") or "").strip()
        if not target:
            return
        try:
            from src.core.platform_env import reveal_in_file_manager

            if not reveal_in_file_manager(target):
                from src.ui.components.toast import ToastManager

                ToastManager().show(
                    tr("Could not open folder: {path}").format(path=os.path.dirname(target) or target),
                    "warning",
                )
        except Exception as e:
            logger.debug("Reveal external target failed: %s", e)

    def _decide(self, approved: bool, scope: str):
        if self._settled:
            return
        self._settled = True
        if self._ext_poll_timer is not None:
            self._ext_poll_timer.stop()
        if self._conversation_id:
            from src.core import external_read_bridge

            external_read_bridge.signal(
                self._conversation_id,
                approved,
                scope=scope,
                request_id=self._request_id or None,
                decided_by="desktop",
            )
            try:
                from src.api.gui_chat_bridge import GuiChatBridge

                GuiChatBridge.instance().bump_tab_version(self._conversation_id)
            except Exception:
                pass
        if approved:
            self.accept()
        else:
            self.reject()

    def _on_deny(self):
        self._decide(False, "denied")

    def reject(self):
        if not self._settled:
            self._decide(False, "denied")
            return
        super().reject()

    def closeEvent(self, event):
        if self._ext_poll_timer is not None:
            self._ext_poll_timer.stop()
        if not self._settled and self._conversation_id:
            self._settled = True
            from src.core import external_read_bridge

            external_read_bridge.signal(
                self._conversation_id,
                False,
                scope="denied",
                message="dialog closed by user",
                request_id=self._request_id or None,
                decided_by="desktop",
            )
        super().closeEvent(event)
