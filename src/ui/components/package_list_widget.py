"""Unified collapsible & searchable package-list widget (shared by R and Python sections).

当用户环境里安装了数十到数百个 R 包或 Python 包时，直接拼成一整段逗号分隔文本会把
设置/工具环境页撑得非常长且难以查阅。本组件把「精简摘要 + 一键展开 + 关键字筛选 +
固定高度双列表格（包名 / 版本号）」封装为一处，供 R 与 Python 区块共用。
"""

from __future__ import annotations

from html import escape as _escape
from typing import Iterable, List, Sequence, Tuple

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from src.core.i18n import tr
from src.core.theme_manager import ThemeManager


class PackageListWidget(QWidget):
    """可折叠、可按名称/版本筛选的已安装包展示组件（R / Python 共用）。"""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        title: str = "",
        empty_text: str = "",
        preview_limit: int = 6,
    ):
        super().__init__(parent)
        self._title = title or tr("Installed packages:")
        self._empty_text = empty_text or tr("No packages detected")
        self._preview_limit = max(1, int(preview_limit))
        self._all_packages: List[Tuple[str, str]] = []
        self._highlight_lower: set[str] = set()
        self._expanded = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 4, 0, 0)
        root.setSpacing(6)

        # Top summary bar: concise count + highlighted preview + expand/collapse button
        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(8)

        self.lbl_summary = QLabel()
        self.lbl_summary.setTextFormat(Qt.RichText)
        self.lbl_summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_summary.setWordWrap(True)
        header_row.addWidget(self.lbl_summary, stretch=1)

        self.btn_toggle = QPushButton()
        self.btn_toggle.setCursor(Qt.PointingHandCursor)
        self.btn_toggle.clicked.connect(self._on_toggle_clicked)
        header_row.addWidget(self.btn_toggle, alignment=Qt.AlignTop)
        root.addLayout(header_row)

        # Collapsible detail area: filter bar + compact scrollable Package/Version table
        self.detail_container = QWidget(self)
        detail_layout = QVBoxLayout(self.detail_container)
        detail_layout.setContentsMargins(0, 2, 0, 0)
        detail_layout.setSpacing(6)

        filter_row = QHBoxLayout()
        filter_row.setContentsMargins(0, 0, 0, 0)
        filter_row.setSpacing(8)

        # 不对 QLineEdit 单独 setStyleSheet，沿用 ThemeManager 全局输入控件样式（AGENTS.md §13 #17）
        self.edit_filter = QLineEdit()
        self.edit_filter.setClearButtonEnabled(True)
        self.edit_filter.setPlaceholderText(tr("Filter by package name or version..."))
        self.edit_filter.textChanged.connect(self._render_table)
        filter_row.addWidget(self.edit_filter, stretch=1)

        self.lbl_match_count = QLabel()
        filter_row.addWidget(self.lbl_match_count)
        detail_layout.addLayout(filter_row)

        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels([tr("Package"), tr("Version")])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setAlternatingRowColors(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.table.setMinimumHeight(140)
        self.table.setMaximumHeight(220)
        detail_layout.addWidget(self.table)

        self.detail_container.setVisible(False)
        root.addWidget(self.detail_container)

        self.apply_theme()
        self.set_packages([])

    # ------------------------------------------------------------------ #
    #  Public API
    # ------------------------------------------------------------------ #
    def set_packages(
        self,
        packages: Iterable[Tuple[str, str]],
        *,
        highlight: Sequence[str] = (),
    ) -> None:
        """更新已安装包列表 ``[(name, version), ...]`` 与优先高亮的包名集合。"""
        self._highlight_lower = {str(h).strip().lower() for h in highlight if str(h).strip()}
        dedup: dict[str, Tuple[str, str]] = {}
        for item in packages or ():
            if not isinstance(item, (list, tuple)) or len(item) < 1:
                continue
            name = str(item[0] or "").strip()
            ver = str(item[1] or "").strip() if len(item) >= 2 else ""
            if not name:
                continue
            key = name.lower()
            if key not in dedup:
                dedup[key] = (name, ver)

        # 高亮核心包排在最前，其余按字母序排列，方便用户一眼看到核心生信/绘图包
        self._all_packages = sorted(
            dedup.values(),
            key=lambda pair: (0 if pair[0].lower() in self._highlight_lower else 1, pair[0].lower()),
        )
        if not self._all_packages and self._expanded:
            self._expanded = False
            self.detail_container.setVisible(False)

        self._render_summary()
        self._update_toggle_button()
        if self._expanded:
            self._render_table()

    def is_expanded(self) -> bool:
        return self._expanded

    def set_expanded(self, expanded: bool) -> None:
        target = bool(expanded) and bool(self._all_packages)
        if target == self._expanded:
            return
        self._expanded = target
        self.detail_container.setVisible(self._expanded)
        self._update_toggle_button()
        if self._expanded:
            self._render_table()

    def package_count(self) -> int:
        return len(self._all_packages)

    def apply_theme(self) -> None:
        """响应主题切换，仅重刷表格与辅助文字颜色，不重新探测包。"""
        tm = ThemeManager()
        self.table.setStyleSheet(
            f"QTableWidget {{ background-color: {tm.color('bg_card')};"
            f" color: {tm.color('text_main')};"
            f" border: 1px solid {tm.color('border')}; }}"
            f"QHeaderView::section {{ background-color: {tm.color('bg_input')};"
            f" color: {tm.color('text_muted')};"
            f" border: 1px solid {tm.color('border')}; padding: 4px 6px; }}"
        )
        self.lbl_match_count.setStyleSheet(
            f"color: {tm.color('text_muted')}; font-size: 11px;"
        )
        self._render_summary()

    # ------------------------------------------------------------------ #
    #  Internals
    # ------------------------------------------------------------------ #
    def _on_toggle_clicked(self) -> None:
        self.set_expanded(not self._expanded)

    def _update_toggle_button(self) -> None:
        total = len(self._all_packages)
        self.btn_toggle.setVisible(total > 0)
        self.btn_toggle.setEnabled(total > 0)
        if self._expanded:
            self.btn_toggle.setText(tr("Hide list"))
        else:
            self.btn_toggle.setText(tr("View all ({n})").format(n=total))

    def _render_summary(self) -> None:
        tm = ThemeManager()
        total = len(self._all_packages)
        if total == 0:
            self.lbl_summary.setText(
                f"<div style='font-size:13px; line-height:1.5;'>"
                f"<b>{_escape(self._title)}</b> "
                f"<span style='color:{tm.color('text_muted')};'>{_escape(self._empty_text)}</span>"
                f"</div>"
            )
            return

        # 优先预览核心/常用包（含版本号），若无命中则展示前若干个已安装包
        highlighted = [p for p in self._all_packages if p[0].lower() in self._highlight_lower]
        preview_items = (highlighted or self._all_packages)[: self._preview_limit]
        preview_tokens = [
            f"{_escape(name)} <span style='color:{tm.color('text_muted')};'>{_escape(ver)}</span>"
            if ver
            else _escape(name)
            for name, ver in preview_items
        ]
        more_suffix = " …" if total > len(preview_items) else ""
        preview_html = ", ".join(preview_tokens) + more_suffix
        self.lbl_summary.setText(
            f"<div style='font-size:13px; line-height:1.5;'>"
            f"<b>{_escape(self._title)}</b> {tr('{n} installed').format(n=total)} "
            f"<span style='color:{tm.color('text_muted')};'>({preview_html})</span>"
            f"</div>"
        )

    def _render_table(self) -> None:
        query = self.edit_filter.text().strip().lower()
        if query:
            rows = [
                pair
                for pair in self._all_packages
                if query in pair[0].lower() or query in pair[1].lower()
            ]
        else:
            rows = self._all_packages

        total = len(self._all_packages)
        self.lbl_match_count.setText(
            f"{len(rows)} / {total}" if query else tr("{n} packages").format(n=total)
        )

        self.table.setRowCount(len(rows))
        for idx, (name, ver) in enumerate(rows):
            name_item = QTableWidgetItem(name)
            ver_item = QTableWidgetItem(ver or "—")
            self.table.setItem(idx, 0, name_item)
            self.table.setItem(idx, 1, ver_item)
