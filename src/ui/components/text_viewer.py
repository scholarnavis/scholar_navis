"""内部文本查看器：纯文本 / Markdown / 结构化数据的统一阅读窗口。

与 :mod:`src.ui.components.pdf_viewer`（基于 QtWebEngine 的 PDF 阅读器）分离，
两者仅共用搜索工具栏（见 :class:`DocumentSearchBarMixin`）。

按扩展名选择渲染方式（见 :meth:`InternalTextViewer._render_content`）：

* Markdown：复用 :class:`TextFormatter` 的渲染管线；
* yaml / json / toml / xml 等：交给 Pygments 做语法高亮；
* .txt 及未知扩展名：纯文本展示（仅转义 + URL/DOI 可点击）。
"""

import csv
import html
import logging
import os
import re
import shutil
from urllib.parse import unquote

from PySide6.QtCore import QAbstractTableModel, QEvent, QModelIndex, QSize, Qt, QUrl
from PySide6.QtGui import (QColor, QFontMetrics, QImage, QKeySequence, QPainter,
                           QShortcut, QTextCharFormat, QTextCursor,
                           QTextDocument, QTextFrameFormat)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QHeaderView,
                               QLabel, QMainWindow, QMessageBox,
                               QStackedWidget, QTableView, QTextBrowser,
                               QToolBar, QVBoxLayout, QWidget)

from src.core.file_types import DIFF_EXTS, MARKDOWN_EXTS
from src.core.i18n import tr
from src.core.platform_env import open_with_system, prepare_external_open_path
from src.core.theme_manager import ThemeManager, apply_native_titlebar_theme, strong_weight_css
from src.ui.components.document_search import DocumentSearchBarMixin
from src.ui.components.file_dialogs import save_file_name

logger = logging.getLogger(__name__)

#: 跳过语法高亮的体积阈值（字节）。Pygments 词法分析的耗时随文件体积近似
#: 线性增长，超大文件高亮会明显阻塞 UI 线程，此时直接退回纯文本展示。
HIGHLIGHT_MAX_BYTES = 1_500_000

#: CSV/TSV 表格直显扩展名（走虚拟化 QTableView，不拼 HTML）。
DELIMITED_TABLE_EXTS = frozenset({"csv", "tsv"})

#: 单次表格加载上限（行数），兼顾超大数据集流畅度与内存安全。
MAX_TABLE_ROWS = 250_000

#: 仿 Word「窄边距」（0.5 in ≈ 48 px）：左右各 48 px，上下留出舒适阅读呼吸区。
WORD_NARROW_MARGIN_H = 48
WORD_NARROW_MARGIN_TOP = 32
WORD_NARROW_MARGIN_BOTTOM = 44


class _ResponsiveTextBrowser(QTextBrowser):
    """带 Word 窄边距排版与自适应图片缩放的文本/Markdown/Diff 浏览器。

    解决两个阅读痛点：
    1. 正文贴边拥挤：为文档根框架设置仿 Word 窄边距（随视口宽度平滑夹取，滚动条保持贴窗边）；
    2. 高分辨率大图裁切：拦截 ``ImageResource`` 加载并在窗口尺寸变化时等比缩放超出内容区宽度的图片
       （只缩小大图、绝不拉伸小图，同时兼容 ``file://``、相对路径与 SVG 图片）。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._image_cache = {}
        self._compact_margins = False
        self._current_h_margin = WORD_NARROW_MARGIN_H
        self._last_fit_width = 0
        self._refitting = False

    def set_compact_margins(self, compact: bool):
        self._compact_margins = bool(compact)
        self._apply_page_margins()

    def clear_image_cache(self):
        self._image_cache.clear()
        self._last_fit_width = 0

    def _compute_margins(self):
        vw = self.viewport().width()
        if vw <= 40:
            vw = max(320, self.width() - 20)
        if self._compact_margins:
            h = min(28, max(12, int(round(vw * 0.03))))
            return h, 20, 28
        h = min(WORD_NARROW_MARGIN_H, max(18, int(round(vw * 0.055))))
        return h, WORD_NARROW_MARGIN_TOP, WORD_NARROW_MARGIN_BOTTOM

    def _apply_page_margins(self):
        doc = self.document()
        if doc is None:
            return
        h, top, bottom = self._compute_margins()
        self._current_h_margin = h
        doc.setDocumentMargin(0)
        root = doc.rootFrame()
        if root is not None:
            fmt = root.frameFormat()
            if (
                abs(fmt.leftMargin() - h) > 0.5
                or abs(fmt.rightMargin() - h) > 0.5
                or abs(fmt.topMargin() - top) > 0.5
                or abs(fmt.bottomMargin() - bottom) > 0.5
            ):
                fmt.setLeftMargin(float(h))
                fmt.setRightMargin(float(h))
                fmt.setTopMargin(float(top))
                fmt.setBottomMargin(float(bottom))
                root.setFrameFormat(fmt)

    def max_image_width(self) -> int:
        vw = self.viewport().width()
        if vw <= 40:
            vw = max(360, self.width() - 20)
        return max(220, vw - 2 * self._current_h_margin - 24)

    def _resolve_local_image_path(self, url: QUrl) -> str:
        if not isinstance(url, QUrl):
            url = QUrl(str(url or ""))
        if url.isLocalFile():
            local = url.toLocalFile()
            if os.path.isfile(local):
                return local
        raw = unquote(url.toString())
        if raw.lower().startswith("file://"):
            local = QUrl(raw).toLocalFile()
            if os.path.isfile(local):
                return local
        if os.path.isabs(raw) and os.path.isfile(raw):
            return raw
        rel = unquote(url.path() or raw).lstrip("/") if url.scheme() == "file" else unquote(raw)
        for base in self.searchPaths():
            cand = os.path.normpath(os.path.join(base, rel))
            if os.path.isfile(cand):
                return cand
        return ""

    def _load_original_image(self, url: QUrl):
        local = self._resolve_local_image_path(url)
        if not local:
            return None
        try:
            mtime = os.path.getmtime(local)
        except OSError:
            mtime = 0.0
        cache_key = (local, mtime)
        cached = self._image_cache.get(cache_key)
        if cached is not None:
            return cached

        img = None
        if local.lower().endswith(".svg"):
            try:
                from PySide6.QtSvg import QSvgRenderer
                renderer = QSvgRenderer(local)
                if renderer.isValid():
                    sz = renderer.defaultSize()
                    if not sz.isValid() or sz.isEmpty():
                        sz = QSize(800, 600)
                    # 按高清晰度栅格化（上限 1600px 宽），再由容器按视口等比缩放
                    w, h = sz.width(), sz.height()
                    if w > 1600:
                        h = max(1, int(round(h * (1600.0 / w))))
                        w = 1600
                    img = QImage(w, h, QImage.Format_ARGB32)
                    img.fill(Qt.transparent)
                    painter = QPainter(img)
                    renderer.render(painter)
                    painter.end()
            except Exception as e:
                logger.debug("SVG render failed in text viewer (%s): %s", local, e)
        if img is None:
            cand = QImage(local)
            if not cand.isNull():
                img = cand
        if img is not None and not img.isNull():
            self._image_cache[cache_key] = img
            return img
        return None

    def loadResource(self, res_type: int, name: QUrl):
        if res_type == int(QTextDocument.ImageResource):
            img = self._load_original_image(name)
            if img is not None and not img.isNull():
                max_w = self.max_image_width()
                if img.width() > max_w:
                    return img.scaledToWidth(max_w, Qt.SmoothTransformation)
                return img
        return super().loadResource(res_type, name)

    def refit_images(self):
        """遍历文档内所有图片片段，按当前视口可用宽度等比例自适应缩放。"""
        if self._refitting:
            return
        doc = self.document()
        if doc is None:
            return
        max_w = self.max_image_width()
        self._refitting = True
        try:
            self._last_fit_width = max_w
            block = doc.begin()
            while block.isValid():
                it = block.begin()
                while not it.atEnd():
                    frag = it.fragment()
                    if frag.isValid() and frag.charFormat().isImageFormat():
                        img_fmt = frag.charFormat().toImageFormat()
                        img_name = img_fmt.name()
                        img = self._load_original_image(QUrl(img_name)) if img_name else None
                        if img is not None and not img.isNull() and img.width() > 0:
                            orig_w, orig_h = img.width(), img.height()
                            if orig_w > max_w:
                                target_w = float(max_w)
                                target_h = float(max(1, int(round(orig_h * (max_w / float(orig_w))))))
                            else:
                                target_w = float(orig_w)
                                target_h = float(orig_h)
                            if (
                                abs(img_fmt.width() - target_w) > 1.0
                                or abs(img_fmt.height() - target_h) > 1.0
                            ):
                                img_fmt.setWidth(target_w)
                                img_fmt.setHeight(target_h)
                                cur = QTextCursor(doc)
                                cur.setPosition(frag.position())
                                cur.setPosition(frag.position() + frag.length(), QTextCursor.KeepAnchor)
                                cur.setCharFormat(img_fmt)
                    it += 1
                block = block.next()
        finally:
            self._refitting = False

    def setHtml(self, text: str):
        super().setHtml(text)
        self._apply_page_margins()
        self.refit_images()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_page_margins()
        cur_w = self.max_image_width()
        if abs(cur_w - self._last_fit_width) >= 6:
            self.refit_images()


def _detect_file_encoding(file_path: str, sample_bytes: int = 65536) -> str:
    """只探测文件头部 64 KiB 识别编码，避免大文件被 chardet 整文件扫描卡顿。"""
    try:
        with open(file_path, "rb") as f:
            head = f.read(sample_bytes)
        if head.startswith(b"\xef\xbb\xbf"):
            return "utf-8-sig"
        if head.startswith((b"\xff\xfe", b"\xfe\xff")):
            return "utf-16"
        try:
            head.decode("utf-8")
            return "utf-8"
        except UnicodeDecodeError:
            pass
        try:
            import chardet
            detected = chardet.detect(head) or {}
            return detected.get("encoding") or "utf-8"
        except Exception:
            return "utf-8"
    except OSError:
        return "utf-8"


def _parse_numeric_sort_key(val: str):
    """数值感知排序键：数字按大小排，空值置尾，其余按忽略大小写的文本排。"""
    s = val.strip()
    if not s:
        return (2, 0.0, "")
    try:
        num = float(s)
        if num == num:  # exclude NaN
            return (0, num, "")
    except ValueError:
        pass
    return (1, 0.0, s.lower())


def load_delimited_table(
    file_path: str,
    delimiter: str = ",",
    max_rows: int = MAX_TABLE_ROWS,
):
    """流式解析 CSV/TSV 文件，返回 ``(headers, rows, truncated)``。"""
    encoding = _detect_file_encoding(file_path)
    headers = []
    rows = []
    truncated = False
    max_cols = 0

    with open(file_path, "r", encoding=encoding, errors="replace", newline="") as f:
        reader = csv.reader(f, delimiter=delimiter)
        for idx, raw_row in enumerate(reader):
            if idx == 0:
                headers = [str(c) for c in raw_row]
                max_cols = len(headers)
                continue
            if len(rows) >= max_rows:
                truncated = True
                break
            tup = tuple(str(c) for c in raw_row)
            if len(tup) > max_cols:
                max_cols = len(tup)
            rows.append(tup)

    if max_cols > len(headers):
        for col_i in range(len(headers), max_cols):
            headers.append(f"col_{col_i + 1}")
    return headers, rows, truncated


class TabularTableModel(QAbstractTableModel):
    """高性能虚拟化表格模型：零 QTableWidgetItem 分配，内置 C 速排序与实时筛选。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._headers = []
        self._all_rows = []
        self._rows = []
        self._col_count = 0
        self._filter_query = ""
        self._sort_col = -1
        self._sort_order = Qt.AscendingOrder
        self._truncated = False

    def set_table_data(self, headers, rows, *, truncated: bool = False):
        self.beginResetModel()
        self._headers = list(headers or [])
        self._all_rows = list(rows or [])
        self._rows = list(self._all_rows)
        self._col_count = len(self._headers)
        self._filter_query = ""
        self._sort_col = -1
        self._sort_order = Qt.AscendingOrder
        self._truncated = bool(truncated)
        self.endResetModel()

    @property
    def total_row_count(self) -> int:
        return len(self._all_rows)

    @property
    def visible_row_count(self) -> int:
        return len(self._rows)

    @property
    def is_truncated(self) -> bool:
        return self._truncated

    def rowCount(self, parent=QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self._rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return self._col_count

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.DisplayRole):
        if role == Qt.DisplayRole:
            if orientation == Qt.Horizontal:
                if 0 <= section < len(self._headers):
                    return self._headers[section]
                return f"col_{section + 1}"
            return str(section + 1)
        if role == Qt.ToolTipRole and orientation == Qt.Horizontal:
            if 0 <= section < len(self._headers):
                return self._headers[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole):
        if not index.isValid():
            return None
        r = index.row()
        c = index.column()
        if r < 0 or r >= len(self._rows) or c < 0 or c >= self._col_count:
            return None
        row = self._rows[r]
        val = row[c] if c < len(row) else ""
        if role == Qt.DisplayRole:
            return val
        if role == Qt.ToolTipRole and val:
            return val if len(val) <= 600 else (val[:600] + "…")
        return None

    def sort(self, column: int, order: Qt.SortOrder = Qt.AscendingOrder):
        if column < 0 or column >= self._col_count or not self._rows:
            return
        self.layoutAboutToBeChanged.emit()
        reverse = order == Qt.DescendingOrder
        self._sort_col = column
        self._sort_order = order
        self._rows.sort(
            key=lambda row: _parse_numeric_sort_key(row[column] if column < len(row) else ""),
            reverse=reverse,
        )
        self.layoutChanged.emit()

    def set_filter(self, query: str) -> int:
        """按子串（不区分大小写）实时筛选行，返回当前命中行数。"""
        q = str(query or "").strip().lower()
        if q == self._filter_query:
            return len(self._rows)
        self.beginResetModel()
        self._filter_query = q
        if not q:
            self._rows = list(self._all_rows)
        else:
            self._rows = [
                row for row in self._all_rows
                if any(q in cell.lower() for cell in row)
            ]
        if 0 <= self._sort_col < self._col_count and self._rows:
            col = self._sort_col
            self._rows.sort(
                key=lambda row: _parse_numeric_sort_key(row[col] if col < len(row) else ""),
                reverse=(self._sort_order == Qt.DescendingOrder),
            )
        self.endResetModel()
        return len(self._rows)

    def find_matching_cells(self, query: str, max_hits: int = 5000):
        """在当前可见行中查找包含关键词的单元格坐标 ``[(row, col), ...]``。"""
        q = str(query or "").strip().lower()
        if not q:
            return []
        hits = []
        for r_idx, row in enumerate(self._rows):
            for c_idx, cell in enumerate(row):
                if q in cell.lower():
                    hits.append((r_idx, c_idx))
                    if len(hits) >= max_hits:
                        return hits
        return hits

    def sample_column_widths(self, font_metrics: QFontMetrics, sample_rows: int = 120):
        """只采样表头与前 120 行估算合理列宽，避免对十万行全量测宽造成卡顿。"""
        widths = []
        pad = 28
        min_w, max_w = 76, 320
        sample = self._rows[:sample_rows]
        for c in range(self._col_count):
            hdr = self._headers[c] if c < len(self._headers) else ""
            best = font_metrics.horizontalAdvance(hdr[:48]) + pad + 18  # extra room for sort arrow
            for row in sample:
                if c < len(row) and row[c]:
                    w = font_metrics.horizontalAdvance(row[c][:48]) + pad
                    if w > best:
                        best = w
                        if best >= max_w:
                            break
            widths.append(max(min_w, min(max_w, best)))
        return widths


class InternalTextViewer(DocumentSearchBarMixin, QMainWindow):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Text Document Viewer"))
        self.resize(1000, 800)

        self.original_file_path = ""
        self.display_name = ""
        #: 最近一次加载的原始文本与其扩展名（主题切换时据此重渲染）
        self._raw_content = None
        self._content_ext = ""
        self._is_table_file = False
        self._showing_table = False
        self._is_diff_file = False
        self._showing_diff_rendered = False
        self._table_font_pt = 11
        self._table_search_hits = []
        self._table_search_idx = -1

        self.stack = QStackedWidget(self)

        # Page 0: Rich text / Markdown / Diff / Highlighted code viewer (Word narrow margins + responsive images)
        self.text_browser = _ResponsiveTextBrowser(self)
        self.text_browser.setOpenExternalLinks(True)
        base_font = self.text_browser.font()
        base_font.setPointSize(13)
        self.text_browser.setFont(base_font)
        self.stack.addWidget(self.text_browser)

        # Page 1: High-performance virtualized CSV/TSV QTableView
        self._table_page = QWidget(self)
        tbl_layout = QVBoxLayout(self._table_page)
        tbl_layout.setContentsMargins(0, 0, 0, 0)
        tbl_layout.setSpacing(0)

        self.table_model = TabularTableModel(self)
        self.table_view = QTableView(self._table_page)
        self.table_view.setModel(self.table_model)
        self.table_view.setSortingEnabled(True)
        self.table_view.setAlternatingRowColors(True)
        self.table_view.setSelectionBehavior(QAbstractItemView.SelectItems)
        self.table_view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table_view.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table_view.setWordWrap(False)
        self.table_view.setTextElideMode(Qt.ElideRight)
        self.table_view.setShowGrid(True)
        self.table_view.setCornerButtonEnabled(True)
        h_hdr = self.table_view.horizontalHeader()
        h_hdr.setSectionResizeMode(QHeaderView.Interactive)
        h_hdr.setSectionsMovable(True)
        h_hdr.setStretchLastSection(False)
        h_hdr.setHighlightSections(True)
        v_hdr = self.table_view.verticalHeader()
        v_hdr.setSectionResizeMode(QHeaderView.Fixed)
        v_hdr.setDefaultSectionSize(28)
        v_hdr.setMinimumWidth(44)
        self._apply_table_font()
        tbl_layout.addWidget(self.table_view, 1)

        self.lbl_table_status = QLabel("", self._table_page)
        self.lbl_table_status.setObjectName("TableViewerStatus")
        self.lbl_table_status.setContentsMargins(10, 4, 10, 4)
        tbl_layout.addWidget(self.lbl_table_status, 0)

        self.stack.addWidget(self._table_page)
        self.setCentralWidget(self.stack)

        self.text_browser.installEventFilter(self)
        self.table_view.installEventFilter(self)
        self.table_view.viewport().installEventFilter(self)

        # 使用 QShortcut 强制注册快捷键，避免子视图吞噬键盘事件
        self.shortcut_ctrl_f = QShortcut(QKeySequence("Ctrl+F"), self)
        self.shortcut_ctrl_f.activated.connect(self._toggle_search)

        self.shortcut_ctrl_c = QShortcut(QKeySequence.Copy, self.table_view)
        self.shortcut_ctrl_c.setContext(Qt.WidgetWithChildrenShortcut)
        self.shortcut_ctrl_c.activated.connect(self._copy_table_selection)

        self.shortcut_esc = QShortcut(QKeySequence(Qt.Key_Escape), self)
        self.shortcut_esc.activated.connect(self._close_search)

        self._setup_toolbar()
        self._setup_search_bar()

        ThemeManager().theme_changed.connect(self._apply_theme)
        self._apply_theme()

    # ------------------------------------------------------------- 主题 ---
    def _apply_theme(self):
        tm = ThemeManager()

        self.setStyleSheet(f"QMainWindow {{ background-color: {tm.color('bg_main')}; }}")
        # 强制操作系统原生标题栏跟随深浅色模式
        apply_native_titlebar_theme(self, tm.current_theme == "dark")

        # 1. 文本与表格区域样式
        self.text_browser.setStyleSheet(f"""
            QTextBrowser {{
                background-color: {tm.color('bg_main')};
                color: {tm.color('text_main')};
                border: none;
                selection-background-color: {tm.color('accent')};
                selection-color: {tm.color('selection_fg')};
            }}
        """)
        self.table_view.setStyleSheet(f"""
            QTableView {{
                background-color: {tm.color('bg_main')};
                alternate-background-color: {tm.color('bg_card')};
                color: {tm.color('text_main')};
                gridline-color: {tm.color('border')};
                border: none;
                selection-background-color: {tm.color('accent')};
                selection-color: {tm.color('selection_fg')};
            }}
            QHeaderView::section {{
                background-color: {tm.color('bg_card')};
                color: {tm.color('text_main')};
                border: none;
                border-right: 1px solid {tm.color('border')};
                border-bottom: 1px solid {tm.color('border')};
                padding: 5px 8px;
                font-weight: {strong_weight_css()};
            }}
            QTableCornerButton::section {{
                background-color: {tm.color('bg_card')};
                border: none;
                border-right: 1px solid {tm.color('border')};
                border-bottom: 1px solid {tm.color('border')};
            }}
        """)
        self.lbl_table_status.setStyleSheet(f"""
            QLabel#TableViewerStatus {{
                background-color: {tm.color('bg_card')};
                color: {tm.color('text_muted')};
                border-top: 1px solid {tm.color('border')};
                font-size: 12px;
            }}
        """)

        # 2. 统一所有工具栏样式
        common_tb_style = f"""
            QToolBar {{ 
                background: {tm.color('bg_card')}; 
                border-bottom: 1px solid {tm.color('border')}; 
                padding: 6px; 
            }} 
            QToolButton, QPushButton {{ 
                color: {tm.color('text_main')}; 
                padding: 5px 10px; 
                border-radius: 4px; 
                font-weight: {strong_weight_css()};
                background: transparent; 
                border: none;
            }} 
            QToolButton:hover, QPushButton:hover {{ 
                background: {tm.color('btn_hover')}; 
                color: {tm.color('accent')}; 
            }}
        """
        for tb in self.findChildren(QToolBar):
            tb.setStyleSheet(common_tb_style)

        # 3. 搜索输入框样式
        self.search_input.setStyleSheet(f"""
            background-color: {tm.color('bg_input')}; 
            color: {tm.color('text_main')}; 
            border: 1px solid {tm.color('border')}; 
            border-radius: 4px; 
            padding: 4px 8px;
        """)

        # 4. 图标更新与文本颜色更新 (支持深色/浅色动态切换)
        if hasattr(self, 'lbl_search_count'):
            self.lbl_search_count.setStyleSheet(f"color: {tm.color('text_main')}; font-weight: {strong_weight_css()}; padding: 0 10px;")

        if hasattr(self, 'act_zoom_in'):
            self.act_zoom_in.setIcon(tm.icon("add", "text_main"))
            self.act_zoom_out.setIcon(tm.icon("remove", "text_main"))
            self.act_search.setIcon(tm.icon("search", "text_main"))
            self.act_open_sys.setIcon(tm.icon("link", "text_main"))
            self.act_export.setIcon(tm.icon("download", "text_main"))
        if hasattr(self, 'act_toggle_view'):
            if self._is_table_file:
                self.act_toggle_view.setIcon(
                    tm.icon("table" if not self._showing_table else "file-text", "text_main")
                )
            elif self._is_diff_file:
                self.act_toggle_view.setIcon(
                    tm.icon("file-text" if self._showing_diff_rendered else "list", "text_main")
                )

        if hasattr(self, 'btn_find_prev'):
            self.btn_do_search.setIcon(tm.icon("search", "text_main"))
            self.btn_find_prev.setIcon(tm.icon("chevron-left", "text_main"))
            self.btn_find_next.setIcon(tm.icon("chevron-right", "text_main"))
            self.btn_close_search.setIcon(tm.icon("close", "danger"))

        # 5. 正文重渲染：Markdown 标题/代码块、Pygments 词法配色、纯文本链接色都是
        #    渲染期固化进 HTML 的内联样式，仅刷 QSS 不会更新，必须重建文档。
        #    用当前滚动位置包裹，避免主题切换后视线跳回文档顶部。
        if self._raw_content is not None and not self._showing_table:
            scrollbar = self.text_browser.verticalScrollBar()
            pos = scrollbar.value()
            self._render_content()
            scrollbar.setValue(min(pos, scrollbar.maximum()))

    # ----------------------------------------------------------- 工具栏 ---
    def _setup_toolbar(self):
        tm = ThemeManager()

        tb = QToolBar()
        tb.setMovable(False)
        self.addToolBar(Qt.TopToolBarArea, tb)

        self.act_zoom_in = tb.addAction(tm.icon("add", "text_main"), tr("Zoom In"), self.zoom_in)
        self.act_zoom_in.setToolTip(tr("Zoom In"))

        self.act_zoom_out = tb.addAction(tm.icon("remove", "text_main"), tr("Zoom Out"), self.zoom_out)
        self.act_zoom_out.setToolTip(tr("Zoom Out"))

        tb.addSeparator()

        self.act_search = tb.addAction(tm.icon("search", "text_main"), tr("Search (Ctrl+F)"), self._toggle_search)
        self.act_search.setToolTip(tr("Search (Ctrl+F)"))

        self.act_open_sys = tb.addAction(tm.icon("link", "text_main"), tr("Open in System"), self.open_system_app)
        self.act_open_sys.setToolTip(tr("Open in System"))

        self._main_toolbar = tb
        self.act_export = tb.addAction(tm.icon("download", "text_main"), tr("Export File"), self.export_file)
        self.act_export.setToolTip(tr("Export File"))

        from PySide6.QtGui import QAction
        self.act_toggle_view = QAction(tm.icon("file-text", "text_main"), tr("Raw Text"), self)
        self.act_toggle_view.setToolTip(tr("Switch between Table View and Raw Text"))
        self.act_toggle_view.triggered.connect(self._toggle_table_raw_view)

    def _apply_table_font(self):
        font = self.table_view.font()
        font.setPointSize(self._table_font_pt)
        self.table_view.setFont(font)
        self.table_view.verticalHeader().setDefaultSectionSize(max(24, self._table_font_pt + 16))

    def zoom_in(self):
        if self._showing_table:
            self._table_font_pt = min(24, self._table_font_pt + 1)
            self._apply_table_font()
        else:
            self.text_browser.zoomIn(2)

    def zoom_out(self):
        if self._showing_table:
            self._table_font_pt = max(8, self._table_font_pt - 1)
            self._apply_table_font()
        else:
            self.text_browser.zoomOut(2)

    def eventFilter(self, obj, event):
        if obj in (self.text_browser, self.table_view, self.table_view.viewport()):
            if event.type() == QEvent.Wheel and event.modifiers() == Qt.ControlModifier:
                delta = event.angleDelta().y()
                if delta > 0:
                    self.zoom_in()
                else:
                    self.zoom_out()
                return True
        return super().eventFilter(obj, event)

    def _copy_table_selection(self):
        """复制选中的表格区域为制表符分隔（TSV）文本，可直接粘贴进 Excel / R / Python。"""
        if not self._showing_table:
            return
        sel = self.table_view.selectionModel()
        if sel is None:
            return
        indexes = sel.selectedIndexes()
        if not indexes:
            return
        rows_map = {}
        min_col = min(idx.column() for idx in indexes)
        max_col = max(idx.column() for idx in indexes)
        for idx in indexes:
            rows_map.setdefault(idx.row(), {})[idx.column()] = str(
                self.table_model.data(idx, Qt.DisplayRole) or ""
            )
        lines = []
        for r in sorted(rows_map.keys()):
            cols = rows_map[r]
            line = "\t".join(cols.get(c, "") for c in range(min_col, max_col + 1))
            lines.append(line)
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText("\n".join(lines))

    def _update_table_status(self):
        total = self.table_model.total_row_count
        visible = self.table_model.visible_row_count
        cols = self.table_model.columnCount()
        if visible != total:
            summary = tr("Showing {visible} / {total} rows × {cols} cols").format(
                visible=f"{visible:,}", total=f"{total:,}", cols=cols
            )
        else:
            summary = tr("{rows} rows × {cols} cols").format(
                rows=f"{total:,}", cols=cols
            )
        parts = [summary]
        if self.table_model.is_truncated:
            parts.append(tr("Truncated at {limit} rows").format(limit=f"{MAX_TABLE_ROWS:,}"))
        parts.append(tr("Click header to sort · Drag headers to reorder · Ctrl+C to copy"))
        self.lbl_table_status.setText("  ·  ".join(parts))

    def _toggle_table_raw_view(self):
        if self._is_table_file:
            if self._showing_table:
                # 懒加载原始文本（仅用户手动切换原始文本视图时才读入）
                if self._raw_content is None and self.original_file_path:
                    self._raw_content = self._read_file_content(self.original_file_path)
                self._showing_table = False
                self.stack.setCurrentWidget(self.text_browser)
                self._render_content()
                self.act_toggle_view.setText(tr("Table View"))
                self.act_toggle_view.setIcon(ThemeManager().icon("table", "text_main"))
            else:
                self._showing_table = True
                self.stack.setCurrentWidget(self._table_page)
                self.act_toggle_view.setText(tr("Raw Text"))
                self.act_toggle_view.setIcon(ThemeManager().icon("file-text", "text_main"))
            self._clear_search()
            return

        if self._is_diff_file:
            self._showing_diff_rendered = not self._showing_diff_rendered
            self._render_content()
            if self._showing_diff_rendered:
                self.act_toggle_view.setText(tr("Raw Text"))
                self.act_toggle_view.setIcon(ThemeManager().icon("file-text", "text_main"))
            else:
                self.act_toggle_view.setText(tr("Diff View"))
                self.act_toggle_view.setIcon(ThemeManager().icon("list", "text_main"))
            self._clear_search()

    # --------------------------------------------------------- 读取 / 渲染 ---
    def load_document(self, file_path, highlight_text="", display_name=""):
        self.original_file_path = file_path
        self.display_name = display_name or os.path.basename(file_path)
        self.setWindowTitle(tr("Text Viewer - {name}").format(name=self.display_name))

        try:
            self._content_ext = os.path.splitext(file_path or "")[1].lower().lstrip(".")
            mode = self._resolve_render_mode(self._content_ext, self.display_name or file_path)
            self._table_search_hits = []
            self._table_search_idx = -1

            if mode == "table":
                delimiter = "\t" if self._content_ext == "tsv" else ","
                headers, rows, truncated = load_delimited_table(file_path, delimiter=delimiter)
                self._raw_content = None  # 避免大 CSV 同时占双份内存，切原始文本时再懒加载
                self._is_table_file = True
                self._showing_table = True
                self._is_diff_file = False
                self._showing_diff_rendered = False
                self.table_view.setSortingEnabled(False)
                self.table_model.set_table_data(headers, rows, truncated=truncated)
                self.table_view.setSortingEnabled(True)
                self.table_view.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)
                widths = self.table_model.sample_column_widths(self.table_view.fontMetrics())
                for col_idx, w in enumerate(widths):
                    self.table_view.setColumnWidth(col_idx, w)
                self.stack.setCurrentWidget(self._table_page)
                if self.act_toggle_view not in self._main_toolbar.actions():
                    self._main_toolbar.addAction(self.act_toggle_view)
                self.act_toggle_view.setText(tr("Raw Text"))
                self.act_toggle_view.setToolTip(tr("Switch between Table View and Raw Text"))
                self.act_toggle_view.setIcon(ThemeManager().icon("file-text", "text_main"))
                self._update_table_status()
                if highlight_text:
                    self._highlight_table_text(highlight_text)
            else:
                self._is_table_file = False
                self._showing_table = False
                self._is_diff_file = (mode == "diff")
                self._showing_diff_rendered = self._is_diff_file
                if self._is_diff_file:
                    if self.act_toggle_view not in self._main_toolbar.actions():
                        self._main_toolbar.addAction(self.act_toggle_view)
                    self.act_toggle_view.setText(tr("Raw Text"))
                    self.act_toggle_view.setToolTip(tr("Switch between Diff View and Raw Text"))
                    self.act_toggle_view.setIcon(ThemeManager().icon("file-text", "text_main"))
                elif self.act_toggle_view in self._main_toolbar.actions():
                    self._main_toolbar.removeAction(self.act_toggle_view)
                self._raw_content = self._read_file_content(file_path)
                self.text_browser.clear_image_cache()
                # 以文件所在目录作为相对资源基准：Markdown 里引用的本地图片等才能解析
                self.text_browser.setSearchPaths([os.path.dirname(os.path.abspath(file_path))])
                self.stack.setCurrentWidget(self.text_browser)
                self._render_content()
                if highlight_text:
                    self._highlight_and_scroll(highlight_text)

            self.show()
            self.raise_()
            self.activateWindow()
        except Exception as e:
            logger.exception("Failed to open text document: %s", e)
            QMessageBox.critical(
                self,
                tr("Error"),
                tr("Failed to open text document:\n{error}").format(error=e),
            )

    def _highlight_table_text(self, text: str):
        clean = re.sub(r"\s+", " ", str(text or "")).strip()
        if not clean:
            return
        hits = self.table_model.find_matching_cells(clean, max_hits=1)
        if not hits and len(clean) > 25:
            hits = self.table_model.find_matching_cells(clean[:25], max_hits=1)
        if hits:
            r, c = hits[0]
            idx = self.table_model.index(r, c)
            self.table_view.setCurrentIndex(idx)
            self.table_view.scrollTo(idx, QAbstractItemView.PositionAtCenter)

    @staticmethod
    def _read_file_content(file_path):
        """读取文件文本：DOCX 走 python-docx，其余按头部 64 KiB 探测编码解码。"""
        if (file_path or "").lower().endswith('.docx'):
            try:
                import docx
                doc = docx.Document(file_path)
                return "\n".join([p.text for p in doc.paragraphs])
            except Exception as e:
                logger.error("Failed to read DOCX %s: %s", file_path, e)
                return f"Error reading DOCX:\n{e}"

        try:
            encoding = _detect_file_encoding(file_path)
            with open(file_path, 'rb') as f:
                raw_data = f.read()
            return raw_data.decode(encoding, errors='replace')
        except Exception as e:
            logger.error("Failed to read text file %s: %s", file_path, e)
            return f"Error reading text file:\n{e}"

    def _render_content(self):
        """按扩展名选择渲染方式并写入浏览器。

        * Markdown（:data:`src.core.file_types.MARKDOWN_EXTS`）：复用项目内
          Markdown 渲染管线（标题 / 列表 / 表格 / 代码块 / LaTeX / 化学式等，
          与聊天气泡同源）；
        * 其余：尝试用 Pygments 做语法高亮（yaml / json / toml / xml 等配置与
          标记语言、脚本）；
        * 高亮不可用或本就无需高亮（.txt、未知扩展名）时回退为纯文本展示。

        三种方式都会把主题色以**内联样式**固化进 HTML，因此主题切换时必须
        重新调用本方法（见 :meth:`_apply_theme`）。
        """
        content = self._raw_content or ""
        ext = self._content_ext
        file_name = self.display_name or self.original_file_path
        mode = self._resolve_render_mode(ext, file_name)

        if mode == "diff" and self._showing_diff_rendered:
            self.text_browser.set_compact_margins(True)
            html_content = self._render_diff(content, file_name)
        elif mode == "markdown":
            self.text_browser.set_compact_margins(False)
            html_content = self._render_markdown(content)
        elif mode == "highlight":
            self.text_browser.set_compact_margins(False)
            # 高亮分支仍可能因空内容 / 超大体积 / Pygments 异常而放弃，届时回退纯文本
            html_content = (self._render_highlighted(content, file_name)
                            or self._plain_text_to_html(content))
        else:
            self.text_browser.set_compact_margins(False)
            html_content = self._plain_text_to_html(content)

        self.text_browser.setHtml(html_content)
        logger.debug("Text viewer render: file=%s ext=%s mode=%s chars=%d",
                     file_name, ext or "<none>", mode, len(content))

    @staticmethod
    def _lexer_for(file_name):
        """解析文件名对应的 Pygments 词法器；无需高亮或不可用时返回 ``None``。

        **只按文件名判定**，不把内容作为二次消歧输入：渲染模式必须只由扩展名
        决定，否则同一文件在"模式判定"与"实际渲染"两处可能得出不同结果。
        ``.txt`` 这类只命中 ``TextLexer``（不产生任何高亮 token）的文件返回
        ``None``，交由纯文本分支处理。
        """
        try:
            from pygments.lexers import TextLexer, get_lexer_for_filename
            from pygments.util import ClassNotFound
        except ImportError:
            return None

        try:
            lexer = get_lexer_for_filename(file_name)
        except ClassNotFound:
            return None
        except Exception as e:
            logger.warning("Lexer lookup failed for %s: %s", file_name, e)
            return None
        return None if isinstance(lexer, TextLexer) else lexer

    @classmethod
    def _resolve_render_mode(cls, ext: str, file_name: str) -> str:
        """扩展名 → 渲染模式：``table`` / ``markdown`` / ``highlight`` / ``plain``。

        :meth:`_render_content` 与开发者模式自检共用本判定——测试断言的就是
        实际执行的那份逻辑，不会出现"测试覆盖的判定"与"线上判定"各写一份而
        悄悄漂移。
        """
        if ext in DELIMITED_TABLE_EXTS:
            return "table"
        if ext in DIFF_EXTS:
            return "diff"
        if ext in MARKDOWN_EXTS:
            return "markdown"
        return "highlight" if cls._lexer_for(file_name) is not None else "plain"

    @staticmethod
    def _render_diff(content: str, file_name: str = "") -> str:
        """以友好 Diff 视图渲染 ``.diff`` / ``.patch`` 文件（顶部汇总条 + 逐行/行内高亮）。"""
        from src.ui.components.diff_renderer import diff_stats, render_diff_html

        tm = ThemeManager()
        is_dark = tm.current_theme == "dark"
        added, removed, hunks = diff_stats(content)
        add_c = "#4ade80" if is_dark else "#1a7f37"
        del_c = "#f87171" if is_dark else "#cf222e"
        weight = strong_weight_css()

        summary_bits = [
            f'<span style="color:{add_c}; font-weight:{weight};">+{added}</span>',
            f'<span style="color:{del_c}; font-weight:{weight};">-{removed}</span>',
        ]
        if hunks:
            summary_bits.append(
                f'<span style="color:{tm.color("text_muted")};">'
                f'{html.escape(tr("{n} hunk(s)").format(n=hunks))}</span>'
            )
        header_html = (
            f'<div style="background-color:{tm.color("bg_card")}; '
            f'border:1px solid {tm.color("border")}; padding:8px 12px; margin-bottom:10px; '
            f'color:{tm.color("text_main")}; font-size:13px;">'
            f'<span style="font-weight:{weight};">{html.escape(os.path.basename(file_name or "diff"))}</span>'
            f'&nbsp;&nbsp;·&nbsp;&nbsp;'
            + "&nbsp;&nbsp;".join(summary_bits)
            + "</div>"
        )
        body_html = render_diff_html(
            content,
            show_line_numbers=True,
            wrap_lines=True,
            compact=False,
            font_size_px=13,
        )
        return header_html + body_html

    @staticmethod
    def _render_markdown(content):
        """复用项目内 Markdown 渲染管线（唯一实现在 TextFormatter）。"""
        from src.ui.components.text_formatter import TextFormatter
        return TextFormatter.markdown_to_html(content)

    @classmethod
    def _render_highlighted(cls, content, file_name):
        """用 Pygments 生成语法高亮 HTML；不可用 / 无需高亮时返回 None。

        统一以 ``noclasses=True`` 输出**内联样式**——QTextBrowser 不解析外部
        CSS 类，只有内联 ``style="color:..."`` 才会生效；外层再套一个主题化的
        ``<pre>``（等宽字体 + 主题代码底色），否则深浅主题下会有"浅底配亮字"
        之类的对比度问题。
        """
        if not content.strip():
            return None
        if len(content.encode('utf-8', errors='ignore')) > HIGHLIGHT_MAX_BYTES:
            logger.info("Skip syntax highlighting for oversized file: %s", file_name)
            return None

        try:
            from pygments import highlight as _pygments_highlight
            from pygments.formatters import HtmlFormatter
        except ImportError as e:
            logger.warning("Pygments unavailable; falling back to plain text: %s", e)
            return None

        lexer = cls._lexer_for(file_name)
        if lexer is None:
            return None

        tm = ThemeManager()
        formatter = HtmlFormatter(
            nowrap=True,
            noclasses=True,
            style="monokai" if tm.current_theme == "dark" else "friendly",
        )
        try:
            body = _pygments_highlight(content, lexer, formatter)
        except Exception as e:
            logger.warning("Pygments highlighting failed for %s: %s", file_name, e)
            return None

        from src.ui.components.text_formatter import mono_font_family_css
        return (
            f'<pre style="background-color:{tm.color("code_bg")}; '
            f'color:{tm.color("code_fg")}; font-family:{mono_font_family_css()}; '
            f'font-size:13px; margin:0;">{body}</pre>'
        )

    @staticmethod
    def _plain_text_to_html(content):
        """纯文本 → HTML：转义并按既有规则把 URL / DOI / Markdown 链接变为可点击。

        不做任何 Markdown 解释，保证 ".txt 就是纯文本" 的观感。
        """
        accent_color = ThemeManager().color('accent')

        pattern = re.compile(
            r'('
            r'\[[^\]]+\]\([^)]+\)|'
            r'<a\s+[^>]*>.*?</a>|'
            r'https?://[^\s<]+[^\s<.,;?)\]]|'
            r'10\.\d{4,9}/[-._;()/:A-Za-z0-9]+[A-Za-z0-9/]'
            r')',
            flags=re.IGNORECASE
        )

        parts = pattern.split(content)
        html_chunks = []

        for i, part in enumerate(parts):
            if not part:
                continue
            if i % 2 == 0:
                html_chunks.append(html.escape(part).replace('\n', '<br>'))
            else:
                if part.startswith('['):
                    match_md = re.match(r'\[([^\]]+)\]\(([^)]+)\)', part)
                    if match_md:
                        t = html.escape(match_md.group(1))
                        u = html.escape(match_md.group(2))
                        html_chunks.append(
                            f'<a href="{u}" style="color: {accent_color}; text-decoration: none;">{t}</a>')
                    else:
                        html_chunks.append(html.escape(part))
                elif part.lower().startswith('<a '):
                    html_chunks.append(part)
                elif part.lower().startswith('http'):
                    u = html.escape(part)
                    html_chunks.append(
                        f'<a href="{u}" style="color: {accent_color}; text-decoration: none;">{u}</a>')
                elif part.startswith('10.'):
                    doi = html.escape(part)
                    html_chunks.append(
                        f'<a href="https://doi.org/{doi}" style="color: {accent_color}; text-decoration: none;">{doi}</a>')
                else:
                    html_chunks.append(html.escape(part))

        return "".join(html_chunks)

    def _highlight_and_scroll(self, text):
        if not text:
            return
        document = self.text_browser.document()
        clean_text = re.sub(r'\s+', ' ', text).strip()
        cursor = document.find(clean_text)

        if cursor.isNull():
            chunks = [c.strip() for c in re.split(r'[,.，。;\n]', clean_text) if len(c.strip()) > 15]
            for chunk in chunks:
                cursor = document.find(chunk)
                if not cursor.isNull():
                    break

        if cursor.isNull() and len(clean_text) > 25:
            cursor = document.find(clean_text[:25])

        if not cursor.isNull():
            fmt = QTextCharFormat()
            hl_color = QColor(ThemeManager().color('warning'))
            hl_color.setAlpha(120)
            fmt.setBackground(hl_color)
            cursor.mergeCharFormat(fmt)

            self.text_browser.setTextCursor(cursor)
            self.text_browser.ensureCursorVisible()

    # --------------------------------------------------------- 交互 / 搜索 ---
    def _do_search(self, forward=True):
        """通用搜索逻辑：文本视图循环查找，表格视图实时行筛选 + 单元格跳转。"""
        text = self.search_input.text()
        if self._showing_table:
            q = text.strip()
            if not q:
                self.table_model.set_filter("")
                self._table_search_hits = []
                self._table_search_idx = -1
                self.lbl_search_count.setText(" 0 / 0 ")
                self._update_table_status()
                return
            self.table_model.set_filter(q)
            self._update_table_status()
            hits = self.table_model.find_matching_cells(q)
            self._table_search_hits = hits
            if not hits:
                self._table_search_idx = -1
                self.lbl_search_count.setText(" 0 / 0 ")
                return
            if forward:
                self._table_search_idx = (self._table_search_idx + 1) % len(hits)
            else:
                self._table_search_idx = (self._table_search_idx - 1) % len(hits)
            r, c = hits[self._table_search_idx]
            idx = self.table_model.index(r, c)
            self.table_view.setCurrentIndex(idx)
            self.table_view.scrollTo(idx, QAbstractItemView.PositionAtCenter)
            self.lbl_search_count.setText(f" {self._table_search_idx + 1} / {len(hits)} ")
            return

        if not text:
            self.lbl_search_count.setText(" 0 / 0 ")
            self._clear_search()
            return

        flags = QTextDocument.FindFlag(0) if forward else QTextDocument.FindBackward
        found = self.text_browser.find(text, flags)

        if not found:
            # 没找到则从头或从尾巴循环跳转
            self.text_browser.moveCursor(QTextCursor.Start if forward else QTextCursor.End)
            found = self.text_browser.find(text, flags)

        if found:
            # 统计匹配总数，以及当前选中项是第几个
            lower_text = self.text_browser.toPlainText().lower()
            target = text.lower()
            total = lower_text.count(target)
            pos = self.text_browser.textCursor().position()
            current = lower_text[:pos].count(target)

            self.lbl_search_count.setText(f" {current} / {total} ")
        else:
            self.lbl_search_count.setText(" 0 / 0 ")

    def _find_next(self):
        self._do_search(forward=True)

    def _find_prev(self):
        self._do_search(forward=False)

    def _clear_search(self):
        """清除搜索选中态（关闭搜索栏时由 mixin 调用）。"""
        if self._showing_table:
            self.table_model.set_filter("")
            self._table_search_hits = []
            self._table_search_idx = -1
            self._update_table_status()
            return
        cursor = self.text_browser.textCursor()
        cursor.clearSelection()
        self.text_browser.setTextCursor(cursor)

    # --------------------------------------------------------- 外部工具 ---
    def open_system_app(self):
        if self.original_file_path and os.path.exists(self.original_file_path):
            try:
                target_path = prepare_external_open_path(
                    self.original_file_path,
                    display_name=self.display_name,
                )
                if not open_with_system(target_path):
                    raise RuntimeError(tr("Could not open the file with the system viewer."))
            except Exception as e:
                QMessageBox.critical(
                    self,
                    tr("Error"),
                    tr("Failed to open with system app:\n{error}").format(error=str(e)),
                )

    def export_file(self):
        if not self.original_file_path or not os.path.exists(self.original_file_path):
            return
        save_path, _ = save_file_name(
            self,
            tr("Export Original File"),
            self.display_name,
            tr("All Files (*.*)"),
        )
        if save_path:
            try:
                shutil.copy2(self.original_file_path, save_path)
                QMessageBox.information(
                    self,
                    tr("Success"),
                    tr("File exported successfully to:\n{path}").format(path=save_path),
                )
            except Exception as e:
                QMessageBox.critical(
                    self,
                    tr("Error"),
                    tr("Failed to export file:\n{error}").format(error=str(e)),
                )
