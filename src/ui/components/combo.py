import logging

from PySide6.QtCore import QEvent, QPoint, QTimer, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QAbstractItemView, QComboBox, QLineEdit, QListView, QWidget

from src.core.i18n import tr
from src.core.theme_manager import ThemeManager

logger = logging.getLogger(__name__)


class _NoImeListView(QListView):
    """下拉弹层列表视图：永久关闭内联编辑与输入法（IME），防止展开下拉框时唤起输入法指示器。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setAttribute(Qt.WA_InputMethodEnabled, False)
        self.viewport().setAttribute(Qt.WA_InputMethodEnabled, False)

    def currentChanged(self, current, previous):
        super().currentChanged(current, previous)
        self.setAttribute(Qt.WA_InputMethodEnabled, False)

    def focusInEvent(self, event):
        self.setAttribute(Qt.WA_InputMethodEnabled, False)
        super().focusInEvent(event)

    def inputMethodQuery(self, query):
        if query == Qt.ImEnabled:
            return False
        return None


class BaseComboBox(QComboBox):
    """统一样式的下拉框：可选输入过滤、可限制弹层高度。

    ``popup_search`` 与 ``searchable`` 的差别：前者把过滤框放进弹层，控件本身仍
    不可编辑——列表里有几百个模型时既能按关键词筛，又不会在控件里留下光标与
    可选中文字。后者是可编辑输入框过滤，适合确实要手填自由文本的场景。

    弹层高度在 :meth:`showPopup` 里按「可见行数 × 行高」直接固定容器：Qt 的
    ``maxVisibleItems`` 在自定义 view 下不一定压得住容器（实测 10 行上限时容器仍
    按 40 项撑到 800px）。也不能只压 ``view().setMaximumHeight()``——容器会按项数
    撑高、列表被压扁，中间空出一整块**没有背景**的区域。

    弹层宽度也在这里对齐控件：Qt 默认按列表内容的 sizeHint 取宽度，比控件窄时
    左边缘会明显错位（模型选择器实测窄了 280px）。

    弹层方向统一为"贴控件下沿向下展开、从第一项开始、最多 ``MAX_VISIBLE_ROWS``
    行"。Qt 默认会翻转/居中当前项，长列表一打开就上下都有、还盖住控件；这些都
    在 :meth:`showPopup` 里纠正，调用方不需要再处理定位与行数。
    """

    #: 弹层最多可见行数。超出由列表滚动条承接，不向上翻、不居中当前项。
    MAX_VISIBLE_ROWS = 10

    def __init__(self, parent=None, min_height=None, min_width=None, max_width=None,
                 searchable: bool = False, max_popup_height: int = 0,
                 popup_search: bool = False, flat: bool = False):
        super().__init__(parent)

        self._flat = bool(flat)
        self._max_popup_height = int(max_popup_height or 0)
        self._popup_search = bool(popup_search) and not searchable
        self._popup_filter = None
        self.setView(_NoImeListView(self))
        if searchable:
            from PySide6.QtWidgets import QCompleter
            self.setEditable(True)
            self.setInsertPolicy(QComboBox.NoInsert)
            self.lineEdit().setPlaceholderText(self.lineEdit().placeholderText() or "Search…")
            completer = self.completer()
            if completer is not None:
                completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
                completer.setFilterMode(Qt.MatchContains)
                completer.setCaseSensitivity(Qt.CaseInsensitive)
        # 参数化控制尺寸
        if min_height is not None:
            self.setMinimumHeight(min_height)

        if min_width is not None:
            self.setMinimumWidth(min_width)

        if max_width is not None:
            self.setMaximumWidth(max_width)

        # 不需要滚动时吞掉弹层上的滚轮：高度精确到像素仍可能有 1px 余量，滚轮
        # 一旦被列表收下，内容就会被顶出可视区（滚动条是藏着的，看起来"无故滚动"）。
        self._block_popup_wheel = False
        view = self.view()
        view.installEventFilter(self)
        view.viewport().installEventFilter(self)

        # 非可编辑下拉框禁用输入法（IME），避免在 Linux(Fcitx5/IBus)/Windows/macOS
        # 点击展开弹层获取焦点时误唤起输入法切换指示器。
        # 注意：setInputMethodHints 会隐式重开 WA_InputMethodEnabled，因此仅设
        # WA_InputMethodEnabled=False（不可再追加 setInputMethodHints）。
        if not searchable:
            self.setAttribute(Qt.WA_InputMethodEnabled, False)
        view.setAttribute(Qt.WA_InputMethodEnabled, False)
        view.viewport().setAttribute(Qt.WA_InputMethodEnabled, False)

        self.setFocusPolicy(Qt.StrongFocus)
        self.currentTextChanged.connect(self._update_tooltip)
        # 挂载 ThemeManager 监听主题切换
        ThemeManager().theme_changed.connect(self._apply_theme)
        self._apply_theme()

    def _apply_theme(self):
        tm = ThemeManager()

        # ``flat`` 用于嵌在表格/工具栏里的下拉：不画自己的边框与底色，避免与宿主
        # 的背景形成一块突兀的矩形。样式仍只在这里定义，调用方不再各自写 QSS。
        background = "transparent" if self._flat else tm.color('bg_input')
        border = "none" if self._flat else f"1px solid {tm.color('border')}"
        padding = "4px 4px" if self._flat else "4px 8px"
        hover = ("" if self._flat else
                 f"QComboBox:hover {{ border: 1px solid {tm.color('accent')}; }}")

        self.setStyleSheet(f"""
            QComboBox {{
                background-color: {background};
                color: {tm.color('text_main')};
                border: {border};
                border-radius: 4px;
                padding: {padding};
            }}
            {hover}
            QToolTip {{
                background-color: {tm.color('bg_card')};
                color: {tm.color('text_main')};
                border: 1px solid {tm.color('border')};
                padding: 4px 8px;
                border-radius: 4px;
                font-family: {tm.font_family()};
                font-size: 13px;
            }}
        """)

        self.view().setStyleSheet(f"""
            QListView {{
                background-color: {tm.color('bg_card')};
                color: {tm.color('text_main')};
                border: 1px solid {tm.color('border')};
                outline: none;
            }}
            QListView::item {{
                padding: 4px 6px;
            }}
            QListView::item:selected {{
                background-color: {tm.color('btn_hover')};
                color: {tm.color('text_main')};
            }}
        """)

        if self._popup_filter is not None:
            self._popup_filter.setStyleSheet(f"""
                QLineEdit {{
                    background-color: {tm.color('bg_input')};
                    color: {tm.color('text_main')};
                    border: none;
                    border-bottom: 1px solid {tm.color('border')};
                    padding: 6px 8px;
                    selection-background-color: {tm.color('accent')};
                    selection-color: {tm.color('selection_fg')};
                }}
            """)

    def _update_tooltip(self, text):
        self.setToolTip(text)

    def showPopup(self):
        """弹层固定贴控件下沿向下展开，列表从第一项开始。

        Qt 默认在下方空间不足时把弹层翻到上方，并把当前项滚到可视区中间——长
        列表里一打开就"上下都有"，还盖住控件本身。这里统一：压可见行数、强制
        向下、滚回顶部，调用方不必再处理任何定位。
        """
        self.setMaxVisibleItems(self._popup_rows())
        # 在 super().showPopup() 弹出并获取焦点之前先关闭 IME，避免 Fcitx5/IBus 收到 focus_in
        view = self.view()
        if view is not None:
            view.setAttribute(Qt.WA_InputMethodEnabled, False)
            pre_container = view.parentWidget()
            if pre_container is not None and not self.isEditable():
                pre_container.setAttribute(Qt.WA_InputMethodEnabled, False)
        super().showPopup()
        if self._popup_search:
            self._mount_popup_filter()
        view = self.view()
        container = view.parentWidget() if view is not None else None
        if container is None:
            logger.debug("Popup container missing; skip alignment.")
            return

        # 滚轮也可能落在弹层容器或过滤框上，一并装上守卫（容器会被复用，只装一次）。
        if not container.property("navisWheelGuard"):
            container.installEventFilter(self)
            container.setProperty("navisWheelGuard", True)
        if not self.isEditable():
            container.setAttribute(Qt.WA_InputMethodEnabled, False)
        view.setAttribute(Qt.WA_InputMethodEnabled, False)

        combo_pos = self.mapToGlobal(QPoint(0, 0))
        widened = container.width() < self.width()
        if widened:
            # 只加宽不缩窄：内容更宽的弹层保持原样，避免截断较长的项文本。
            container.setFixedWidth(self.width())
        # QComboBox 的 maxVisibleItems 在自定义 view 下不一定压住容器高度，
        # 这里直接把容器固定成"可见行数 × 行高"：视图由容器布局分配剩余空间，
        # 多出来的行交给滚动条，不会出现"容器按项数撑高、中间空一块"的问题。
        # 行数取**实际可见**的项（过滤后可能只剩几条），否则两项的列表也会被
        # 撑到十行高，余下全是空白。
        self._resize_popup_container()
        # 一律贴控件下沿：覆盖 Qt 的翻转定位。
        container.move(combo_pos.x(), combo_pos.y() + self.height())
        # Qt 在 showPopup 时会把当前项滚到中间；放到事件循环之后再滚回顶部，
        # 才能盖住它的自动定位。同一拍再校准一次高度：弹层刚显示时行高与滚动条
        # 策略可能被 Qt 的布局覆盖，此时 view 已完成布局，量到的是真实行高。
        QTimer.singleShot(0, view.scrollToTop)
        QTimer.singleShot(0, self._resize_popup_container)
        logger.debug(
            "Popup aligned: container=%dx%d view=%dx%d rows=%d widened=%s",
            container.width(), container.height(), view.width(), view.height(),
            self.maxVisibleItems(), widened)

    def _row_height(self) -> int:
        """弹层单行高度；行高随图标与字体变化，不用写死值。"""
        view = self.view()
        row = view.sizeHintForRow(0) if self.count() else 0
        if row <= 0:
            row = max(1, self.fontMetrics().height() + 8)
        return row

    def _space_below(self) -> int:
        """控件下沿到屏幕可用区底部的像素数。"""
        screen = self.screen()
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        if screen is None:
            return 0
        bottom = self.mapToGlobal(QPoint(0, self.height())).y()
        return max(0, screen.availableGeometry().bottom() - bottom - 8)

    def _visible_rows(self) -> int:
        """过滤后仍可见的项数；弹层高度按它算，而不是按项数或行数上限。"""
        view = self.view()
        if view is None or view.model() is None:
            return 0
        return sum(1 for row in range(self.count()) if not view.isRowHidden(row))

    def _popup_body_height(self, rows: int) -> int:
        """列表部分的高度：逐行累加实际行高。

        优先用已布局的 ``visualRect``（弹层显示后就是真实像素高度），未布局时才
        退回 ``sizeHintForRow``——估算值比真实渲染矮一两像素，列表就"能滚一滚"，
        滚动条虽然藏了，滚轮照样把内容顶出去。
        """
        view = self.view()
        if view is None or rows <= 0:
            return 0
        model = self.model()
        total = 0
        taken = 0
        for row in range(self.count()):
            if view.isRowHidden(row):
                continue
            height = 0
            if model is not None:
                rect = view.visualRect(model.index(row, self.modelColumn()))
                if rect.isValid() and rect.height() > 0:
                    height = rect.height()
            height = height or view.sizeHintForRow(row)
            total += max(1, height)
            taken += 1
            if taken >= rows:
                break
        return total if taken else rows * self._row_height()

    def _resize_popup_container(self):
        """把弹层压到「可见行数对应的高度 + 过滤框」，装不下的行交给滚动条。

        两个要点：`view` 与容器必须一起定高（只压容器会把滚动条挤到容器外裁掉，
        表现为"项全在、不能滚"）；项数不超过可见行数时强制关掉滚动条，否则 1px
        的行高误差就会画出一条空转的滚动条。
        """
        view = self.view()
        container = view.parentWidget() if view is not None else None
        if container is None or container is self or not container.isWindow():
            return
        visible = self._visible_rows()
        rows = min(visible, max(1, self.maxVisibleItems()))
        if rows <= 0:
            return
        body = self._popup_body_height(rows)
        self._block_popup_wheel = visible <= rows
        if visible <= rows:
            body += 2
        view.setVerticalScrollBarPolicy(
            Qt.ScrollBarAsNeeded if visible > rows else Qt.ScrollBarAlwaysOff)
        view.setFixedHeight(body)
        extra = self._popup_filter.sizeHint().height() if self._popup_filter else 0
        container.setFixedHeight(body + extra + 4)
        self._hide_popup_scrollers(container)

    @staticmethod
    def _hide_popup_scrollers(container) -> None:
        """去掉 Qt 自带的上下滚动箭头（``QComboBoxPrivateScroller``）。

        滚动条不可用时 Qt 会改用这两个箭头代替，它们占着列表高度、点一下滚一屏，
        还会盖住选项；需要滚动时我们用列表自己的滚动条，箭头一律压成零高。
        """
        for child in container.findChildren(QWidget):
            if child.metaObject().className() == "QComboBoxPrivateScroller":
                child.setFixedHeight(0)
                child.hide()

    def _popup_rows(self) -> int:
        """弹层可见行数：不超过 ``MAX_VISIBLE_ROWS``，且不超过下方放得下的行数。

        超出这个行数由列表自己的滚动条承接，弹层不会为了显示全部项而向上翻。
        """
        if self.count() <= 0:
            return 1
        row = self._row_height()
        rows = min(self.count(), self.MAX_VISIBLE_ROWS)
        if self._max_popup_height > 0:
            rows = min(rows, max(3, self._max_popup_height // row))
        space = self._space_below()
        if space > 0:
            # 弹层里还有过滤框，约占一行高度。
            overhead = 44 if self._popup_search else 0
            rows = min(rows, max(1, (space - overhead) // row))
        return max(1, rows)

    def _mount_popup_filter(self):
        """把过滤框挂到弹层顶部；弹层由 Qt 创建，这里只借用它的容器布局。"""
        view = self.view()
        container = view.parentWidget() if view is not None else None
        if container is None:
            return
        layout = container.layout()
        if layout is None:
            logger.debug("Popup container has no layout; filter skipped.")
            return
        if self._popup_filter is None:
            edit = QLineEdit(container)
            # 弹层过滤框主要用于过滤英文模型 ID：禁用 IME，避免展开模型下拉框时
            # 自动聚焦立刻唤起 Fcitx5/IBus 输入法指示器（直接敲字母数字过滤不受影响）。
            edit.setAttribute(Qt.WA_InputMethodEnabled, False)
            edit.setPlaceholderText(tr("Type to filter…"))
            edit.setClearButtonEnabled(True)
            edit.textChanged.connect(self._filter_popup_rows)
            edit.returnPressed.connect(self._commit_popup_selection)
            edit.installEventFilter(self)
            self._popup_filter = edit
            self._apply_theme()
        edit = self._popup_filter
        if layout.indexOf(edit) < 0:
            layout.insertWidget(0, edit)
        edit.blockSignals(True)
        edit.clear()
        edit.blockSignals(False)
        self._filter_popup_rows("")
        QTimer.singleShot(0, self, edit.setFocus)

    def _filter_popup_rows(self, text: str):
        """按子串隐藏行；输入过滤词时把当前行移到首个命中项。"""
        needle = (text or "").strip().lower()
        view = self.view()
        if view is None:
            return
        first = -1
        for row in range(self.count()):
            hidden = bool(needle) and needle not in self.itemText(row).lower()
            view.setRowHidden(row, hidden)
            if not hidden and first < 0:
                first = row
        if needle:
            if first >= 0:
                view.setCurrentIndex(self.model().index(first, 0))
        else:
            cur = view.currentIndex()
            if (not cur.isValid() or view.isRowHidden(cur.row())) and first >= 0:
                view.setCurrentIndex(self.model().index(first, 0))
        # 搜索时可见项变少，弹层跟着收；清空搜索时再放回上限行数。
        self._resize_popup_container()

    def _move_popup_selection(self, step: int):
        view = self.view()
        if view is None or self.count() == 0:
            return
        current = max(0, view.currentIndex().row())
        for offset in range(1, self.count() + 1):
            row = (current + step * offset) % self.count()
            if not view.isRowHidden(row):
                idx = self.model().index(row, 0)
                view.setCurrentIndex(idx)
                view.scrollTo(idx)
                return

    def _commit_popup_selection(self):
        view = self.view()
        if view is None or self.count() == 0:
            self.hidePopup()
            return
        row = view.currentIndex().row()
        if row < 0 or view.isRowHidden(row):
            self._move_popup_selection(1)
            row = view.currentIndex().row()
        if row >= 0 and not view.isRowHidden(row):
            self.setCurrentIndex(row)
        self.hidePopup()

    def hidePopup(self):
        # Qt 在点击列表项时会先调用 hidePopup() 再读取 view.currentIndex() 激活选中项；
        # 这里只能清过滤文本和恢复行可见性，绝不能改写 view.currentIndex()，否则点击
        # 任何项都会被重置回第一行。
        if self._popup_filter is not None:
            edit = self._popup_filter
            edit.blockSignals(True)
            edit.clear()
            edit.blockSignals(False)
            view = self.view()
            if view is not None:
                for row in range(self.count()):
                    view.setRowHidden(row, False)
        super().hidePopup()

    def eventFilter(self, obj, event):
        """合并弹层滚轮拦截（项数未超上限）与过滤框键盘导航。"""
        if event.type() == QEvent.Wheel and self._block_popup_wheel:
            event.accept()
            return True
        if obj is self._popup_filter and event.type() == QEvent.KeyPress:
            key = event.key()
            if key == Qt.Key_Down:
                self._move_popup_selection(1)
                return True
            if key == Qt.Key_Up:
                self._move_popup_selection(-1)
                return True
            if key == Qt.Key_Escape:
                self.hidePopup()
                return True
        return super().eventFilter(obj, event)

    def wheelEvent(self, e):
        if not self.hasFocus():
            e.ignore()
        else:
            super().wheelEvent(e)
