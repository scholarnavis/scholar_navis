"""Settings mixin: 用户可编辑的系统提示词。

只做界面编排：默认值、解析与归一化全部在 :mod:`src.core.prompt_rules`
（``DEFAULT_SYSTEM_PROMPT`` / ``resolve_system_prompt`` / ``normalize_system_prompt``），
保存与回填分别由 ``save_flow`` 与 ``settings_tool._load_current_settings`` 驱动。
本文件不得再写一份默认提示词文本。

为什么落盘的是"空串"而不是默认文本：默认提示词会随版本演进，若把出厂文本原样写进
配置，升级后用户会一直停在旧版本上。因此"与出厂默认一致"统一归一为空串，表示跟随
默认（见 ``normalize_system_prompt``）。
"""

import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QGroupBox, QHBoxLayout, QLabel, QPlainTextEdit,
                               QPushButton, QVBoxLayout)

from src.core.i18n import tr
from src.core.prompt_rules import (DEFAULT_SYSTEM_PROMPT, normalize_system_prompt,
                                   resolve_system_prompt)

logger = logging.getLogger(__name__)

#: 编辑框的最小高度：默认提示词约 20 行，给到能整体扫读的高度，不足时用滚动条。
_EDITOR_MIN_HEIGHT = 220


class PromptSectionMixin:
    """系统提示词区块。"""

    def init_prompt_section(self):
        group = QGroupBox(tr("System Prompt"))
        layout = QVBoxLayout(group)

        self.input_system_prompt = QPlainTextEdit()
        self.input_system_prompt.setMinimumHeight(_EDITOR_MIN_HEIGHT)
        # 样式不在这里设：QPlainTextEdit 的外观由 ThemeManager 的全局 QSS 统一给出，
        # 控件一旦自己 setStyleSheet 就会盖住全局规则，切换主题时停在旧配色上
        # （浅色界面里留下深色编辑框）。
        self.input_system_prompt.setPlaceholderText(
            tr("Leave empty to use the built-in default prompt."))
        layout.addWidget(self.input_system_prompt)

        hint = QLabel(tr(
            "Prepended to every conversation turn. Keep the four principles — reply "
            "language, no fabrication, full-text preference, ask before assuming — "
            "unless you deliberately want different behaviour. Plain text only: "
            "Markdown markers such as # and ** are not interpreted."))
        hint.setWordWrap(True)
        hint.setStyleSheet("font-size: 11px;")
        self.lbl_system_prompt_hint = hint
        layout.addWidget(hint)

        row = QHBoxLayout()
        self.btn_reset_system_prompt = QPushButton(tr("Reset to Default"))
        self.btn_reset_system_prompt.setCursor(Qt.PointingHandCursor)
        self.btn_reset_system_prompt.setToolTip(
            tr("Replace the editor content with the built-in default prompt."))
        self.btn_reset_system_prompt.clicked.connect(self._restore_default_system_prompt)
        row.addWidget(self.btn_reset_system_prompt)
        row.addStretch(1)
        layout.addLayout(row)

        self.layout.addWidget(group)

    def _load_system_prompt_to_ui(self):
        """把已保存的提示词回填到编辑框（空值显示为出厂默认，便于直接编辑）。"""
        raw = self.config.user_settings.get("system_prompt", "")
        self.input_system_prompt.blockSignals(True)
        self.input_system_prompt.setPlainText(resolve_system_prompt(raw))
        self.input_system_prompt.blockSignals(False)

    def _restore_default_system_prompt(self):
        """重置按钮：编辑框填回出厂文本，不直接落盘（仍走 Save 才生效）。

        这样用户可以先看默认内容再决定是否修改；直接写盘会在误点时悄悄覆盖自定义提示词。
        """
        self.input_system_prompt.blockSignals(True)
        self.input_system_prompt.setPlainText(DEFAULT_SYSTEM_PROMPT)
        self.input_system_prompt.blockSignals(False)
        # blockSignals 挡掉了 textChanged，未保存标记要手动补上，否则点了重置但
        # 不点保存会静默丢弃这次重置。
        self._mark_unsaved()
        logger.info("System prompt reset to the built-in default (not saved yet).")

    def _collect_system_prompt(self) -> str:
        """取编辑框内容并归一成待落盘的值（与出厂默认一致时为空串）。"""
        return normalize_system_prompt(self.input_system_prompt.toPlainText())
