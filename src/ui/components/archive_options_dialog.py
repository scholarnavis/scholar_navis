"""聊天记录导入 / 导出选项弹窗：展示工作区文件统计并让用户选择是否包含工作区文件。"""

from __future__ import annotations

from typing import Any, Dict, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLabel, QVBoxLayout

from src.core.file_types import format_file_size
from src.core.i18n import tr
from src.core.theme_manager import ThemeManager, strong_weight_css
from src.ui.components.dialogs.base import BaseDialog

__all__ = ["ArchiveWorkspaceOptionsDialog"]


class ArchiveWorkspaceOptionsDialog(BaseDialog):
    """在导出或导入 ``.schat`` 归档前展示工作区文件汇总并让用户勾选是否包含。

    - 显示总文件数、总大小，以及「图片 / 表格 / PDF / 其他」分类数量；
    - 数量为 0 的分类自动隐藏，保持界面简洁；
    - 工作区文件数为 0 时，复选框置灰并提示无文件。
    """

    def __init__(
        self,
        parent=None,
        *,
        mode: str = "export",
        title: str = "",
        description: str = "",
        workspace_summary: Optional[Dict[str, Any]] = None,
        default_include: bool = True,
    ):
        self._mode = "import" if str(mode).lower() == "import" else "export"
        resolved_title = title or (
            tr("Import Conversations") if self._mode == "import" else tr("Export Conversation")
        )
        super().__init__(parent, title=resolved_title, width=480)
        self._description = str(description or "").strip()
        self._summary = dict(workspace_summary or {})
        self._total_count = int(self._summary.get("total_count") or 0)
        self._total_bytes = int(self._summary.get("total_bytes") or 0)
        self._counts = dict(self._summary.get("counts") or {})
        self._default_include = bool(default_include) and self._total_count > 0
        self._build_ui()
        self._apply_theme()

    @property
    def include_workspace_files(self) -> bool:
        return bool(self._total_count > 0 and self.chk_workspace.isChecked())

    @property
    def ignore_size_limits(self) -> bool:
        chk = getattr(self, "chk_ignore_limits", None)
        return bool(chk is not None and chk.isChecked())

    def _build_ui(self):
        if self._description:
            self.lbl_desc = QLabel(self._description)
            self.lbl_desc.setWordWrap(True)
            self.lbl_desc.setObjectName("ArchiveOptDesc")
            self.content_layout.addWidget(self.lbl_desc)

        card = QFrame()
        card.setObjectName("ArchiveWsCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(12, 10, 12, 10)
        card_layout.setSpacing(6)

        chk_text = (
            tr("Import workspace files (outputs & scratch)")
            if self._mode == "import"
            else tr("Include workspace files (outputs & scratch)")
        )
        self.chk_workspace = QCheckBox(chk_text)
        self.chk_workspace.setObjectName("ArchiveWsCheck")
        self.chk_workspace.setChecked(self._default_include)
        self.chk_workspace.setEnabled(self._total_count > 0)
        card_layout.addWidget(self.chk_workspace)

        if self._total_count > 0:
            stats_text = tr("Workspace files: {count} file(s), total {size}").format(
                count=self._total_count,
                size=format_file_size(self._total_bytes),
            )
            self.lbl_stats = QLabel(stats_text)
            self.lbl_stats.setObjectName("ArchiveWsStats")
            self.lbl_stats.setWordWrap(True)
            card_layout.addWidget(self.lbl_stats)

            # 仅显示数量 > 0 的分类：图片 / 表格 / PDF / 其他
            category_specs = (
                ("image", tr("Images")),
                ("table", tr("Tables")),
                ("pdf", tr("PDFs")),
                ("other", tr("Other")),
            )
            non_zero = [
                (label, int(self._counts.get(key) or 0))
                for key, label in category_specs
                if int(self._counts.get(key) or 0) > 0
            ]
            if non_zero:
                pills_row = QHBoxLayout()
                pills_row.setContentsMargins(0, 2, 0, 0)
                pills_row.setSpacing(6)
                self._category_labels = []
                for label, cnt in non_zero:
                    pill = QLabel(f"{label}: {cnt}")
                    pill.setObjectName("ArchiveWsPill")
                    pills_row.addWidget(pill)
                    self._category_labels.append(pill)
                pills_row.addStretch()
                card_layout.addLayout(pills_row)
            else:
                self._category_labels = []
        else:
            empty_text = (
                tr("This archive does not contain any workspace files.")
                if self._mode == "import"
                else tr("Current conversation workspace has no files.")
            )
            self.lbl_stats = QLabel(empty_text)
            self.lbl_stats.setObjectName("ArchiveWsEmpty")
            self.lbl_stats.setWordWrap(True)
            card_layout.addWidget(self.lbl_stats)
            self._category_labels = []

        self.content_layout.addWidget(card)

        if self._mode == "export":
            limit_card = QFrame()
            limit_card.setObjectName("ArchiveWsCard")
            limit_layout = QVBoxLayout(limit_card)
            limit_layout.setContentsMargins(12, 10, 12, 10)
            limit_layout.setSpacing(4)

            self.chk_ignore_limits = QCheckBox(
                tr("Disable size limits (pack all large files)")
            )
            self.chk_ignore_limits.setObjectName("ArchiveWsCheck")
            self.chk_ignore_limits.setChecked(False)
            limit_layout.addWidget(self.chk_ignore_limits)

            self.lbl_limit_hint = QLabel(
                tr(
                    "Default limits: 8 MB per non-image attachment (256 MB total) and "
                    "512 MB total for workspace files. Enable to export without size limits."
                )
            )
            self.lbl_limit_hint.setObjectName("ArchiveWsEmpty")
            self.lbl_limit_hint.setWordWrap(True)
            limit_layout.addWidget(self.lbl_limit_hint)

            self.content_layout.addWidget(limit_card)
        else:
            self.chk_ignore_limits = None

        self.btn_cancel = self.add_button(tr("Cancel"), self.reject)
        confirm_label = tr("Import") if self._mode == "import" else tr("Export")
        self.btn_confirm = self.add_button(confirm_label, self.accept, is_primary=True)

    def _apply_theme(self):
        super()._apply_theme()
        tm = ThemeManager()
        self.setStyleSheet(self.styleSheet() + f"""
            QLabel#ArchiveOptDesc {{
                color: {tm.color('text_main')};
                font-size: 13px;
                border: none;
                background: transparent;
            }}
            QFrame#ArchiveWsCard {{
                background-color: {tm.color('bg_input')};
                border: 1px solid {tm.color('border')};
                border-radius: 8px;
            }}
            QCheckBox#ArchiveWsCheck {{
                color: {tm.color('text_main')};
                font-size: 13px;
                font-weight: {strong_weight_css()};
                spacing: 8px;
                background: transparent;
            }}
            QLabel#ArchiveWsStats {{
                color: {tm.color('text_main')};
                font-size: 12px;
                border: none;
                background: transparent;
            }}
            QLabel#ArchiveWsEmpty {{
                color: {tm.color('text_muted')};
                font-size: 12px;
                border: none;
                background: transparent;
            }}
            QLabel#ArchiveWsPill {{
                color: {tm.color('accent')};
                background-color: {tm.color('bg_card')};
                border: 1px solid {tm.color('border')};
                border-radius: 5px;
                padding: 2px 8px;
                font-size: 11.5px;
                font-weight: {strong_weight_css()};
            }}
        """)
