"""工作区外本地文件安全写入逐次审批弹窗（桌面端 ↔ 浏览器扩展实时同步）。

安全透明三要素：
1. 是什么程序（Caller Program / Component / Reason）
2. 要在哪里写（Resolved Path / Create vs Overwrite vs Append / Original Size / Symlink）
3. 要写什么（Byte Size / Lines / SHA-256 / Full Scrollable Content Preview）

每次文件写入都会单独弹出本窗口，绝不缓存会话级放行；多个连续/并发写入按 FIFO 排队。
"""

from __future__ import annotations

import logging
import os

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from src.core.i18n import tr
from src.core.theme_manager import ThemeManager, strong_weight_css
from src.ui.components.dialogs.base import BaseDialog

logger = logging.getLogger(__name__)

__all__ = ["ExternalWriteRequestDialog"]


def _format_size(size_bytes: int) -> str:
    n = max(0, int(size_bytes or 0))
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


class ExternalWriteRequestDialog(BaseDialog):
    """工作区外单次文件写入审批窗口（支持 FIFO 队列与外部同步结算）。"""

    def __init__(
        self,
        parent=None,
        data=None,
        conversation_id: str = "",
        queue_index: int = 1,
        queue_total: int = 1,
    ):
        super().__init__(parent, title=tr("File write approval required"), width=620)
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
        """监听浏览器扩展等外部通道是否已处理该写入请求；已结算则自动关闭。"""
        if not self._conversation_id:
            return
        from src.core import external_write_bridge

        if not external_write_bridge.pending(self._conversation_id, self._request_id or None):
            return

        timer = QTimer(self)
        timer.setInterval(500)

        def _check_settled():
            if self._settled:
                timer.stop()
                return
            if not external_write_bridge.pending(self._conversation_id, self._request_id or None):
                timer.stop()
                self._settled = True
                dec = external_write_bridge.get_decision(self._request_id)
                try:
                    from src.ui.components.toast import ToastManager

                    if dec and dec.get("decided_by") == "browser_extension":
                        if dec.get("approved"):
                            ToastManager().show(
                                tr("File write approved from browser extension."),
                                "info",
                            )
                        else:
                            ToastManager().show(
                                tr("File write denied from browser extension."),
                                "info",
                            )
                except Exception:
                    pass
                self.accept()

        timer.timeout.connect(_check_settled)
        timer.start()
        self._ext_poll_timer = timer

    def _build_ui(self):
        caller_program = str(self._data.get("caller_program") or "Scholar Navis").strip()
        caller_component = str(self._data.get("caller_component") or "write_external_file").strip()
        tab_name = str(self._data.get("tab_name") or "").strip()
        reason = str(self._data.get("reason") or "").strip()

        resolved_path = str(self._data.get("resolved_path") or self._data.get("raw_path") or "").strip()
        parent_dir = str(self._data.get("parent_dir") or "").strip()
        action_type = str(self._data.get("action_type") or "create").strip().lower()
        existing_size = int(self._data.get("existing_size_bytes") or 0)
        is_symlink = bool(self._data.get("is_symlink"))

        content_bytes = int(self._data.get("content_bytes") or 0)
        line_count = int(self._data.get("line_count") or 0)
        sha256 = str(self._data.get("content_sha256") or "")
        preview = str(self._data.get("content_preview") or "")

        # 队列进度条（多条连续写入时动态展示）
        self.lbl_queue = QLabel("")
        self.lbl_queue.setObjectName("ExtWriteQueueBadge")
        self.lbl_queue.setVisible(False)
        self.content_layout.addWidget(self.lbl_queue)

        # 顶部安全警示徽标
        badge_row = QHBoxLayout()
        badge_row.setContentsMargins(0, 0, 0, 0)
        badge_row.setSpacing(8)
        self.lbl_badge = QLabel(tr("FILE WRITE · Requires approval every time"))
        self.lbl_badge.setObjectName("ExtWriteBadge")
        badge_row.addWidget(self.lbl_badge)

        if action_type == "overwrite":
            op_text = tr("OVERWRITE EXISTING FILE")
            op_obj = "ExtWriteDangerBadge"
        elif action_type == "append":
            op_text = tr("APPEND TO EXISTING FILE")
            op_obj = "ExtWriteWarnBadge"
        else:
            op_text = tr("CREATE NEW FILE")
            op_obj = "ExtWriteCreateBadge"
        self.lbl_op_badge = QLabel(op_text)
        self.lbl_op_badge.setObjectName(op_obj)
        badge_row.addWidget(self.lbl_op_badge)
        badge_row.addStretch()
        self.content_layout.addLayout(badge_row)

        # 1. 是什么程序（Who）
        who_box = QFrame()
        who_box.setObjectName("ExtWriteSectionBox")
        who_lay = QVBoxLayout(who_box)
        who_lay.setContentsMargins(12, 8, 12, 8)
        who_lay.setSpacing(4)
        lbl_who_hdr = QLabel(tr("1. Requesting Program"))
        lbl_who_hdr.setObjectName("ExtWriteSectionTitle")
        who_lay.addWidget(lbl_who_hdr)
        who_summary = f"{caller_program}  ·  {caller_component}"
        if tab_name:
            who_summary += f"  ({tab_name})"
        self.lbl_caller = QLabel(who_summary)
        self.lbl_caller.setWordWrap(True)
        self.lbl_caller.setObjectName("ExtWriteValue")
        self.lbl_caller.setTextInteractionFlags(Qt.TextSelectableByMouse)
        who_lay.addWidget(self.lbl_caller)
        if reason:
            self.lbl_reason = QLabel(tr("Purpose: {reason}").format(reason=reason))
            self.lbl_reason.setWordWrap(True)
            self.lbl_reason.setObjectName("ExtWriteMeta")
            self.lbl_reason.setTextInteractionFlags(Qt.TextSelectableByMouse)
            who_lay.addWidget(self.lbl_reason)
        self.content_layout.addWidget(who_box)

        # 2. 要在哪里写（Where）
        where_box = QFrame()
        where_box.setObjectName("ExtWriteSectionBox")
        where_lay = QVBoxLayout(where_box)
        where_lay.setContentsMargins(12, 8, 12, 8)
        where_lay.setSpacing(4)
        lbl_where_hdr = QLabel(tr("2. Target Location"))
        lbl_where_hdr.setObjectName("ExtWriteSectionTitle")
        where_lay.addWidget(lbl_where_hdr)

        self.lbl_path = QLabel(resolved_path or "-")
        self.lbl_path.setWordWrap(True)
        self.lbl_path.setObjectName("ExtWritePathText")
        self.lbl_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        where_lay.addWidget(self.lbl_path)

        where_meta_parts = []
        if action_type == "overwrite":
            where_meta_parts.append(
                tr("Existing file ({size}) will be overwritten").format(size=_format_size(existing_size))
            )
        elif action_type == "append":
            where_meta_parts.append(
                tr("Will append to existing file ({size})").format(size=_format_size(existing_size))
            )
        else:
            where_meta_parts.append(tr("New file will be created"))
        if is_symlink:
            where_meta_parts.append(tr("Resolved from symlink"))

        where_meta_row = QHBoxLayout()
        where_meta_row.setContentsMargins(0, 0, 0, 0)
        self.lbl_where_meta = QLabel(" · ".join(where_meta_parts))
        self.lbl_where_meta.setObjectName("ExtWriteMeta")
        where_meta_row.addWidget(self.lbl_where_meta)
        where_meta_row.addStretch()

        if parent_dir and os.path.exists(parent_dir):
            btn_reveal = QPushButton(tr("Show Folder"))
            btn_reveal.setObjectName("ExtWriteRevealBtn")
            btn_reveal.setCursor(Qt.PointingHandCursor)
            btn_reveal.clicked.connect(self._on_reveal_parent)
            where_meta_row.addWidget(btn_reveal)
        where_lay.addLayout(where_meta_row)
        self.content_layout.addWidget(where_box)

        # 3. 要写什么（What）
        what_box = QFrame()
        what_box.setObjectName("ExtWriteSectionBox")
        what_lay = QVBoxLayout(what_box)
        what_lay.setContentsMargins(12, 8, 12, 8)
        what_lay.setSpacing(6)
        what_hdr_row = QHBoxLayout()
        what_hdr_row.setContentsMargins(0, 0, 0, 0)
        lbl_what_hdr = QLabel(tr("3. Content to Write"))
        lbl_what_hdr.setObjectName("ExtWriteSectionTitle")
        what_hdr_row.addWidget(lbl_what_hdr)
        what_hdr_row.addStretch()
        digest_str = f"{_format_size(content_bytes)} · {line_count} lines"
        if sha256:
            digest_str += f" · SHA256:{sha256[:12]}"
        self.lbl_content_meta = QLabel(digest_str)
        self.lbl_content_meta.setObjectName("ExtWriteMeta")
        what_hdr_row.addWidget(self.lbl_content_meta)
        what_lay.addLayout(what_hdr_row)

        self.preview_edit = QPlainTextEdit()
        self.preview_edit.setObjectName("ExtWritePreview")
        self.preview_edit.setReadOnly(True)
        self.preview_edit.setPlainText(preview or tr("(empty content)"))
        self.preview_edit.setFixedHeight(140)
        what_lay.addWidget(self.preview_edit)
        self.content_layout.addWidget(what_box)

        # 底部操作按钮（绝不提供“本对话永久允许”——每次写入必须单独确认）
        self.btn_deny_all = self.add_button(tr("Deny Remaining"), self._on_deny_all)
        self.btn_deny_all.setVisible(False)
        self.btn_deny = self.add_button(tr("Deny"), self._on_deny)
        self.btn_approve = self.add_button(
            tr("Approve This Write"),
            self._on_approve,
            is_primary=True,
        )

        self.set_queue_status(self._queue_index, self._queue_total)

    def set_queue_status(self, current_index: int, total_count: int) -> None:
        self._queue_index = max(1, int(current_index or 1))
        self._queue_total = max(self._queue_index, int(total_count or 1))
        remaining = max(0, self._queue_total - self._queue_index)
        if self._queue_total > 1:
            if remaining > 0:
                text = tr("Write queue: {current} / {total} ({remaining} more waiting)").format(
                    current=self._queue_index,
                    total=self._queue_total,
                    remaining=remaining,
                )
            else:
                text = tr("Write queue: {current} / {total} (last in queue)").format(
                    current=self._queue_index,
                    total=self._queue_total,
                )
            self.lbl_queue.setText(text)
            self.lbl_queue.setVisible(True)
        else:
            self.lbl_queue.setText("")
            self.lbl_queue.setVisible(False)
        self.btn_deny_all.setVisible(remaining > 0)

    def _on_reveal_parent(self):
        parent_dir = str(self._data.get("parent_dir") or "").strip()
        if not parent_dir:
            return
        try:
            from src.services.file_service import FileService
            FileService.open_in_file_manager(parent_dir)
        except Exception as exc:
            logger.debug("Failed to reveal folder %s: %s", parent_dir, exc)

    def _settle(self, *, approved: bool, note: str = ""):
        if self._settled:
            return
        self._settled = True
        if self._ext_poll_timer is not None:
            self._ext_poll_timer.stop()
        if self._conversation_id:
            from src.core import external_write_bridge
            external_write_bridge.signal(
                self._conversation_id,
                approved=approved,
                request_id=self._request_id or None,
                note=note,
                decided_by="desktop",
            )

    def _on_approve(self):
        self._settle(approved=True, note="approved by user (once)")
        self.accept()

    def _on_deny(self):
        self._settle(approved=False, note="denied by user")
        self.reject()

    def _on_deny_all(self):
        self.deny_all = True
        self._settle(approved=False, note="denied all remaining write requests")
        self.reject()

    def reject(self):
        self._settle(approved=False, note="dialog dismissed by user")
        super().reject()

    def _apply_theme(self):
        super()._apply_theme()
        tm = ThemeManager()
        self.setStyleSheet(self.styleSheet() + f"""
            QLabel#ExtWriteQueueBadge {{
                color: {tm.color('accent')}; font-size: 12px;
                font-weight: {strong_weight_css()}; border: none; background: transparent;
            }}
            QLabel#ExtWriteBadge {{
                color: #FFFFFF; background-color: {tm.color('academic_blue')};
                border-radius: 4px; padding: 3px 8px; font-size: 11px;
                font-weight: {strong_weight_css()};
            }}
            QLabel#ExtWriteDangerBadge {{
                color: #FFFFFF; background-color: {tm.color('danger')};
                border-radius: 4px; padding: 3px 8px; font-size: 11px;
                font-weight: {strong_weight_css()};
            }}
            QLabel#ExtWriteWarnBadge {{
                color: #111111; background-color: #F59E0B;
                border-radius: 4px; padding: 3px 8px; font-size: 11px;
                font-weight: {strong_weight_css()};
            }}
            QLabel#ExtWriteCreateBadge {{
                color: #FFFFFF; background-color: #10B981;
                border-radius: 4px; padding: 3px 8px; font-size: 11px;
                font-weight: {strong_weight_css()};
            }}
            QFrame#ExtWriteSectionBox {{
                background-color: {tm.color('bg_input')};
                border: 1px solid {tm.color('border')};
                border-radius: 8px;
            }}
            QLabel#ExtWriteSectionTitle {{
                color: {tm.color('accent')}; font-size: 11px;
                font-weight: {strong_weight_css()}; border: none; background: transparent;
            }}
            QLabel#ExtWriteValue, QLabel#ExtWritePathText {{
                color: {tm.color('text_main')}; font-size: 12.5px;
                font-weight: {strong_weight_css()}; border: none; background: transparent;
            }}
            QLabel#ExtWriteMeta {{
                color: {tm.color('text_muted')}; font-size: 11.5px;
                border: none; background: transparent;
            }}
            QPlainTextEdit#ExtWritePreview {{
                background-color: {tm.color('bg_card')};
                color: {tm.color('text_main')};
                border: 1px solid {tm.color('border')};
                border-radius: 6px;
                padding: 6px 8px;
                font-family: monospace;
                font-size: 11.5px;
            }}
            QPushButton#ExtWriteRevealBtn {{
                background: transparent;
                color: {tm.color('accent')};
                border: 1px solid {tm.color('border')};
                border-radius: 4px;
                padding: 2px 8px;
                font-size: 11px;
            }}
        """)
