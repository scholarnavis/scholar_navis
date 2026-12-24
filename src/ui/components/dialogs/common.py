"""Common dialogs: message, progress, unsaved-changes and password prompts."""
import logging
import os
import re
import time

import psutil
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QCheckBox, QLabel, QFrame, QHBoxLayout, QLineEdit, QProgressBar,
                               QScrollArea, QSizePolicy, QWidget)

from src.ui.components.dialogs.base import BaseDialog
from src.ui.components.toast import ToastManager
from src.core.i18n import tr
from src.core.theme_manager import strong_weight_css

logger = logging.getLogger(__name__)

__all__ = [
    "StandardDialog", "ProgressDialog", "UnsavedChangesDialog",
    "ExportPasswordDialog", "ImportPasswordDialog", "AddModelDialog",
]


class StandardDialog(BaseDialog):
    def __init__(self, parent=None, title=None, message="", show_cancel=False, width=420):
        super().__init__(parent, title=title if title is not None else tr("Notification"), width=width)

        self.is_long_text = len(message) > 300 or message.count('\n') > 8

        self.msg_label = QLabel(message)
        self.msg_label.setWordWrap(True)
        self.msg_label.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.msg_label.setTextInteractionFlags(Qt.TextBrowserInteraction)

        if self.is_long_text:
            self.scroll_area = QScrollArea()
            self.scroll_area.setWidgetResizable(True)
            self.scroll_area.setFrameShape(QFrame.NoFrame)
            self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

            self.scroll_area.setWidget(self.msg_label)
            self.scroll_area.setMaximumHeight(350)
            self.scroll_area.setMinimumHeight(200)
            self.content_layout.addWidget(self.scroll_area)
        else:
            self.content_layout.addWidget(self.msg_label)

        if show_cancel:
            self.add_button(tr("Cancel"), self.reject)
        self.add_button(tr("OK"), self.accept, is_primary=True)

        self._apply_theme()

    def _apply_theme(self):
        super()._apply_theme()
        tm = self.tm
        self.msg_label.setStyleSheet(
            f"color: {tm.color('text_main')}; background-color: transparent; font-size: 14px; padding: 5px; border: none;"
        )
        if self.is_long_text:
            self.scroll_area.viewport().setStyleSheet("background-color: transparent;")


class ProgressDialog(BaseDialog):
    sig_canceled = Signal()

    def __init__(self, parent=None, title=None, message=None, telemetry_config=None):
        resolved_title = title if title is not None else tr("Processing")
        resolved_msg = message if message is not None else tr("Please wait...")
        super().__init__(parent, title=resolved_title, width=540)
        self.setWindowModality(Qt.ApplicationModal)

        # 恢复系统原生标题栏/边框：不自定义 frameless 窗口。
        self.setWindowFlags(
            Qt.Dialog | Qt.CustomizeWindowHint | Qt.WindowTitleHint
            | Qt.WindowCloseButtonHint)
        self.setWindowTitle(resolved_title)

        self.lbl_message = QLabel(resolved_msg)
        self.lbl_message.setWordWrap(True)
        self.content_layout.addWidget(self.lbl_message)

        self.pbar = QProgressBar()
        self.pbar.setFixedHeight(18)
        self.pbar.setRange(0, 0)
        self.pbar.setAlignment(Qt.AlignCenter)
        self.pbar.setTextVisible(True)
        self.content_layout.addWidget(self.pbar)

        self.stalled_warning_widget = QWidget()
        warn_layout = QHBoxLayout(self.stalled_warning_widget)
        warn_layout.setContentsMargins(5, 5, 5, 5)
        self.lbl_warn_icon = QLabel()
        self.lbl_warn_icon.setFixedSize(16, 16)
        self.lbl_warn_text = QLabel(
            tr("Task is still in progress. Large models or network latency may take extra time, please wait..."))
        self.lbl_warn_text.setWordWrap(True)
        self.lbl_warn_text.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.lbl_warn_text.setMinimumHeight(32)
        warn_layout.addWidget(self.lbl_warn_icon, 0, Qt.AlignTop)
        warn_layout.addWidget(self.lbl_warn_text, 1)

        # 该提示条此前只创建、未加入任何布局：一旦 setVisible(True) 就会脱离父窗口
        # 变成独立浮窗。这里并入内容布局并显式默认隐藏，由 _check_stalled_progress
        # 在检测到进度停滞时再显示。
        self.stalled_warning_widget.setVisible(False)
        self.content_layout.addWidget(self.stalled_warning_widget)

        self.content_layout.addStretch()

        self.btn_cancel = self.add_button(tr("Cancel Task"), self.on_cancel_clicked, is_danger=True)

        self._apply_theme()
        self.adjustSize()

        self._last_progress = -1
        self._last_progress_time = time.time()
        self.stall_timer = QTimer(self)
        self.stall_timer.timeout.connect(self._check_stalled_progress)
        self.stall_timer.start(2000)

        self.main_process = psutil.Process(os.getpid())

        self.main_process.cpu_percent(interval=None)

    def _apply_theme(self):
        super()._apply_theme()
        tm = self.tm
        self.lbl_message.setStyleSheet(
            f"font-size: 13px; color: {tm.color('text_main')}; margin-bottom: 5px; border: none;")

        self.pbar.setStyleSheet(f"""
            QProgressBar {{
                border: 1px solid {tm.color('border')};
                background-color: {tm.color('bg_input')};
                border-radius: 4px;
                color: {tm.color('text_main')};
                font-weight: {strong_weight_css()};
                font-size: 11px;
                text-align: center;
            }}
            QProgressBar::chunk {{ background-color: {tm.color('accent')}; border-radius: 3px; }}
        """)

        self.lbl_warn_icon.setPixmap(tm.icon("info", "warning").pixmap(16, 16))

        self.lbl_warn_icon.setStyleSheet("border: none; background: transparent;")

        self.lbl_warn_text.setStyleSheet(
            f"color: {tm.color('warning')}; font-size: 12px; font-weight: {strong_weight_css()}; border: none; background: transparent;")

        self.stalled_warning_widget.setObjectName("StallWarningBox")
        self.stalled_warning_widget.setStyleSheet(
            f"QWidget#StallWarningBox {{ background-color: {tm.color('bg_input')}; border: 1px dashed {tm.color('warning')}; border-radius: 4px; }}")


    def _format_speed(self, bytes_per_sec):
        if bytes_per_sec >= 1024 * 1024:
            return f"{bytes_per_sec / (1024 * 1024):.1f} MB/s"
        elif bytes_per_sec >= 1024:
            return f"{bytes_per_sec / 1024:.0f} KB/s"
        else:
            return f"{bytes_per_sec:.0f} B/s"

    def _get_process_tree(self):
        try:
            return [self.main_process] + self.main_process.children(recursive=True)
        except psutil.NoSuchProcess:
            return [self.main_process]

    def _check_stalled_progress(self):
        if time.time() - self._last_progress_time > 120:
            if not self.stalled_warning_widget.isVisible() and self.pbar.isVisible():
                self.stalled_warning_widget.setVisible(True)

    def _get_process_tree_io(self):
        read_bytes, write_bytes = 0, 0
        for p in self._get_process_tree():
            try:
                io = p.io_counters()
                read_bytes += io.read_bytes
                write_bytes += io.write_bytes
            except (psutil.NoSuchProcess, psutil.AccessDenied, AttributeError):
                pass
        return read_bytes, write_bytes

    def update_progress(self, percent, msg=None):
        if percent != self._last_progress:
            self._last_progress = percent
            self._last_progress_time = time.time()
            if self.stalled_warning_widget.isVisible():
                self.stalled_warning_widget.setVisible(False)

        if percent < 0:
            if self.pbar.maximum() != 0:
                self.pbar.setRange(0, 0)
                self.pbar.setTextVisible(False)
        else:
            if self.pbar.maximum() == 0:
                self.pbar.setRange(0, 100)
                self.pbar.setTextVisible(True)
            self.pbar.setValue(percent)
        if msg: self.lbl_message.setText(msg)

    def _stop_monitors(self):
        """停止进度/停滞监控定时器，供各结果状态复用。"""
        if hasattr(self, 'metric_timer'):
            self.metric_timer.stop()
        if hasattr(self, 'stall_timer'):
            self.stall_timer.stop()

    def _enter_result_state(self, title, message, success=True, blocking=False):
        """把进度对话框就地切换为"结果确认"状态。

        不再新建窗口，而是复用当前对话框：把唯一的操作按钮从 "Cancel Task"
        改为可见的主按钮 "OK"。这样做有两个原因：

        1. 取消流程（``on_cancel_clicked``）会隐藏该按钮，旧实现只改了文字却未
           恢复可见，任务随后成功时用户就看不到任何确认按钮；
        2. 避免从已隐藏的父窗口弹出新的模态窗口，在 Wayland 上可能因置顶/焦点
           问题表现为"没有弹窗、也没有确定按钮"。

        ``blocking`` 为真时进入嵌套事件循环，等用户确认后再返回（与旧
        ``show_finish_state`` 语义一致）。
        """
        self._stop_monitors()
        self.stalled_warning_widget.setVisible(False)
        self.pbar.setVisible(False)

        self.setWindowTitle(title)
        self.lbl_message.setText(message)

        btn = self.btn_cancel
        try:
            btn.clicked.disconnect()
        except (RuntimeError, TypeError):
            pass
        btn.setText(tr("OK"))
        btn.setEnabled(True)
        # 关键：取消流程会隐藏按钮，这里必须显式恢复可见，否则"确定"会消失
        btn.setVisible(True)

        tm = self.tm
        if success:
            btn.setStyleSheet(f"""
                QPushButton {{ background-color: {tm.color('accent')}; color: {tm.color('bg_main')}; border-radius: 4px; border: none; font-weight:{strong_weight_css()};}}
                QPushButton:hover {{ background-color: {tm.color('accent_hover')}; }}
            """)
        else:
            btn.setStyleSheet(f"""
                QPushButton {{ background-color: {tm.color('warning')}; color: {tm.color('bg_main')}; border-radius: 4px; border: none; font-weight:{strong_weight_css()};}}
                QPushButton:hover {{ background-color: {tm.color('accent_hover')}; }}
            """)
        btn.clicked.connect(self.accept)

        logger.debug("progress dialog -> result state (title=%r, success=%s, blocking=%s)",
                     title, success, blocking)
        self.show()
        self.raise_()
        self.activateWindow()
        if blocking:
            self.exec()

    def show_success_state(self, title=None, message=None):
        """就地提示成功，不阻塞调用方（调用点后续逻辑继续执行）。"""
        self._enter_result_state(
            title if title is not None else tr("Success"),
            message if message is not None else tr("Task completed successfully."),
            success=True,
            blocking=False,
        )

    def show_finish_state(self, success: bool, title: str, message: str):
        """就地提示最终结果，并阻塞到用户点击确认后再返回。"""
        self._enter_result_state(title, message, success=bool(success), blocking=True)

    def on_cancel_clicked(self):
        # 1. 更新 UI 状态，隐藏取消按钮，提示用户等待
        self.lbl_message.setText(tr("Cancelling... waiting for background task to safely terminate."))
        self.btn_cancel.setVisible(False)
        self.stalled_warning_widget.setVisible(False)

        # 2. 停止本地的性能监控器
        if hasattr(self, 'metric_timer'): self.metric_timer.stop()
        if hasattr(self, 'stall_timer'): self.stall_timer.stop()

        # 3. 发送取消请求给 TaskManager
        self.sig_canceled.emit()

    def close_safe(self):
        if hasattr(self, 'metric_timer'): self.metric_timer.stop()
        if hasattr(self, 'stall_timer'): self.stall_timer.stop()
        self.accept()

    def closeEvent(self, event):
        if hasattr(self, 'metric_timer'): self.metric_timer.stop()
        if hasattr(self, 'stall_timer'): self.stall_timer.stop()
        super().closeEvent(event)

    def show_finish_state(self, success: bool, title: str, message: str):
        # 1. 清理监控器与隐藏旧 UI
        if hasattr(self, 'metric_timer'): self.metric_timer.stop()
        if hasattr(self, 'stall_timer'): self.stall_timer.stop()

        self.stalled_warning_widget.setVisible(False)
        self.pbar.setVisible(False)

        # 2. 隐藏自身的弹窗界面，转而使用 StandardDialog 告知最终结果
        self.hide()

        # 3. 弹出最终结果对话框
        result_dialog = StandardDialog(
            self.parent(),
            title=title,
            message=message,
            show_cancel=False
        )
        result_dialog.exec()

        self.accept()


class UnsavedChangesDialog(BaseDialog):
    def __init__(self, parent):
        super().__init__(parent, title=tr("Unsaved Modifications"), width=460)
        self.user_choice = "close"  # Default fallback action

        # Configure the message label
        msg_label = QLabel(
            tr(
                "You have unsaved configuration changes.\n"
                "Please specify how you would like to proceed before navigating away:"
            )
        )
        msg_label.setWordWrap(True)
        msg_label.setStyleSheet(
            f"color: {self.tm.color('text_main')}; font-size: 14px; border: none; background: transparent;"
        )
        self.content_layout.addWidget(msg_label)

        # Callback generator for buttons
        def set_choice(action, accept=False):
            self.user_choice = action
            self.accept() if accept else self.reject()

        # Construct Footer Buttons
        btn_close = self.add_button(tr("Close"), lambda: set_choice("close"))
        btn_revert = self.add_button(tr("Revert Changes"), lambda: set_choice("revert"), is_danger=True)
        btn_save = self.add_button(tr("Save Settings"), lambda: set_choice("save", True), is_primary=True)

        btn_close.setFixedWidth(80)
        btn_revert.setFixedWidth(130)
        btn_save.setFixedWidth(130)


class ExportPasswordDialog(BaseDialog):
    def __init__(self, parent, fulltext_estimate=None):
        super().__init__(parent, title=tr("Export Security"), width=440)
        self.password = None
        self.is_cancelled = True
        self.regex = re.compile(r'^[a-zA-Z0-9@_\-+=!#$&^*]+$')

        est = fulltext_estimate if isinstance(fulltext_estimate, dict) else {}
        article_count = int(est.get("article_count") or 0)
        raw_bytes = int(est.get("raw_bytes") or 0)
        est_bytes = int(est.get("estimated_bundle_bytes") or 0)
        self.include_fulltext = article_count > 0

        lbl = QLabel(
            tr(
                "Set a password to encrypt the exported configuration archive (.scfg) with AES-256-GCM.\n"
                "Leave completely blank for an unencrypted compressed archive."
            )
        )
        lbl.setWordWrap(True)
        lbl.setStyleSheet(
            f"color: {self.tm.color('text_main')}; font-size: 13px; border: none; background: transparent;")

        self.inp_pass = QLineEdit()
        self.inp_pass.setEchoMode(QLineEdit.Password)
        self.inp_pass.setPlaceholderText(tr("Min 6 chars (a-zA-Z0-9@_-+=!#$&^*)"))

        self.content_layout.addWidget(lbl)
        self.content_layout.addWidget(self.inp_pass)

        # 是否一并导出已关联的论文全文（默认勾选，并预估配置包增量大小）
        if fulltext_estimate is not None:
            from src.core.file_types import format_file_size

            self.chk_include_fulltext = QCheckBox()
            self.chk_include_fulltext.setStyleSheet(
                f"color: {self.tm.color('text_main')}; font-size: 13px; border: none; background: transparent;"
            )
            self.lbl_fulltext_estimate = QLabel()
            self.lbl_fulltext_estimate.setWordWrap(True)
            self.lbl_fulltext_estimate.setStyleSheet(
                f"color: {self.tm.color('text_muted')}; font-size: 11px; border: none; background: transparent; padding-left: 22px;"
            )

            if article_count > 0:
                self.chk_include_fulltext.setText(
                    tr("Export linked full-text papers ({n})").format(n=article_count)
                )
                self.chk_include_fulltext.setChecked(True)
                self.lbl_fulltext_estimate.setText(
                    tr("Estimated bundle increase: ~{est} (original {raw}). Uncheck to export settings only.").format(
                        est=format_file_size(est_bytes),
                        raw=format_file_size(raw_bytes),
                    )
                )
            else:
                self.chk_include_fulltext.setText(tr("Export linked full-text papers (none)"))
                self.chk_include_fulltext.setChecked(False)
                self.chk_include_fulltext.setEnabled(False)
                self.lbl_fulltext_estimate.setText(
                    tr("No linked PDF or full-text files are currently stored.")
                )

            self.content_layout.addWidget(self.chk_include_fulltext)
            self.content_layout.addWidget(self.lbl_fulltext_estimate)
        else:
            self.chk_include_fulltext = None
            self.lbl_fulltext_estimate = None

        btn_cancel = self.add_button(tr("Cancel"), self.reject)
        btn_confirm = self.add_button(tr("Confirm"), self._validate, is_primary=True)
        btn_cancel.setFixedWidth(100)
        btn_confirm.setFixedWidth(100)

    def _validate(self):
        if self.chk_include_fulltext is not None:
            self.include_fulltext = bool(
                self.chk_include_fulltext.isEnabled() and self.chk_include_fulltext.isChecked()
            )
        pwd = self.inp_pass.text()
        if not pwd:
            self.is_cancelled = False
            self.accept()
            return

        if len(pwd) < 6 or not self.regex.match(pwd):
            ToastManager().show(tr("Invalid password! Min 6 chars. Allowed: a-zA-Z0-9@_-+=!#$&^*"), "error")
            return

        self.password = pwd
        self.is_cancelled = False
        self.accept()


class ImportPasswordDialog(BaseDialog):
    def __init__(self, parent):
        super().__init__(parent, title=tr("Encrypted Bundle Detected"), width=420)
        self.password = None
        self.is_cancelled = True

        lbl = QLabel(tr("This configuration is encrypted.\nPlease enter the password to unlock:"))
        lbl.setWordWrap(True)
        lbl.setStyleSheet(
            f"color: {self.tm.color('text_main')}; font-size: 13px; border: none; background: transparent;")

        self.inp_pass = QLineEdit()
        self.inp_pass.setEchoMode(QLineEdit.Password)
        self.inp_pass.setPlaceholderText(tr("Enter decryption password..."))

        self.content_layout.addWidget(lbl)
        self.content_layout.addWidget(self.inp_pass)

        btn_cancel = self.add_button(tr("Cancel"), self.reject)
        btn_confirm = self.add_button(tr("Confirm"), self._validate, is_primary=True)
        btn_cancel.setFixedWidth(100)
        btn_confirm.setFixedWidth(100)

    def _validate(self):
        pwd = self.inp_pass.text()
        if not pwd:
            from src.ui.components.toast import ToastManager
            ToastManager().show(tr("Password cannot be empty."), "error")
            return
        self.password = pwd
        self.is_cancelled = False
        self.accept()


class AddModelDialog(BaseDialog):
    def __init__(self, parent=None):
        super().__init__(parent, title=tr("Add Custom Model"), width=350)
        self.inp_name = QLineEdit()
        self.inp_name.setPlaceholderText(tr("Enter model ID/name..."))
        self.content_layout.addWidget(self.inp_name)

        self.add_button(tr("Cancel"), self.reject)
        self.add_button(tr("Add"), self.accept, is_primary=True)

        self._apply_theme()

    def get_name(self):
        return self.inp_name.text().strip()
