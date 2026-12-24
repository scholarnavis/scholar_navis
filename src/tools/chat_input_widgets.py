"""Chat input area widgets.

拆分自 src/tools/chat_tool.py：拖拽上传容器、自动伸缩输入框、
底部输入容器（含 Agent 开关与工具过滤菜单）。
"""

import logging
import os

from PySide6.QtCore import Qt, Signal, QTimer, QSize, QRectF
from PySide6.QtGui import QPixmap, QPainter, QColor
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout,
                               QPlainTextEdit, QPushButton, QLabel, QFrame,
                               QMenu, QCheckBox, QWidgetAction,
                               QSizePolicy, QApplication)

from src.core.config_manager import ConfigManager
from src.core.feature_flags import (EXTERNAL_TOOLS_CHAT_TOGGLE_ENABLED,
                                    TOOLS_FILTER_CHAT_ENABLED)
from src.core.file_types import is_attachable
from src.core.i18n import tr
from src.core.mcp_manager import MCPManager
from src.core.signals import GlobalSignals
from src.core.skill_manager import SkillManager
from src.core.theme_manager import (ThemeManager, hex_to_rgba, overlay_scrollbar_qss,
                                    strong_weight_css, title_weight_css)
from src.ui.components.toast import ToastManager

#: 输入框的空态提示语。英文原串即 i18n 查表键（译文见 ``src/core/locales.py``），
#: 这里只定义一次：控件构造与 :meth:`ChatInputContainer.unlock_input` 恢复提示语都
#: 引用它，避免同一句文案在两处字面量上各自演化。
INPUT_PLACEHOLDER = "Ask a question... (Enter to send, Shift+Enter for new line)"


class _ImageChip(QWidget):
    """输入区附件预览条中的图片缩略图芯片。

    单击打开查看器预览；右上角内嵌 "x" 按钮移除该附件。
    """
    sig_remove = Signal(object)
    sig_open = Signal(str)

    THUMB_HEIGHT = 56

    def __init__(self, info, parent=None):
        super().__init__(parent)
        self.info = info
        self.image_path = info.get("path", "")

        pix = self._load_pixmap()
        if pix is None or pix.isNull():
            self.setFixedSize(90, self.THUMB_HEIGHT)
            placeholder = QLabel("IMG", self)
            placeholder.setAlignment(Qt.AlignCenter)
            placeholder.resize(self.size())
        else:
            # 约束到芯片包围盒内（等比缩放），避免宽图溢出裁剪
            scaled = pix.scaled(110, self.THUMB_HEIGHT, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            chip_w = max(60, scaled.width())
            self.setFixedSize(chip_w, self.THUMB_HEIGHT + 2)
            lbl = QLabel(self)
            lbl.setPixmap(scaled)
            lbl.setAlignment(Qt.AlignCenter)
            lbl.resize(self.size())
            lbl.setCursor(Qt.PointingHandCursor)
            lbl.mousePressEvent = self._on_click

        # 右上角移除按钮
        self.btn_remove = QLabel("x", self)
        self.btn_remove.setFixedSize(16, 16)
        self.btn_remove.setAlignment(Qt.AlignCenter)
        self.btn_remove.setStyleSheet(
            "QLabel { background-color: rgba(0, 0, 0, 0.55); color: white; "
            "border-radius: 8px; font-size: 10px; font-weight: "
            + strong_weight_css() + "; }")
        self.btn_remove.setCursor(Qt.PointingHandCursor)
        self.btn_remove.setToolTip(tr("Remove this image"))
        self.btn_remove.mousePressEvent = self._on_remove
        self.btn_remove.move(self.width() - 10, -2)
        self.btn_remove.raise_()

    def _load_pixmap(self):
        path = self.image_path
        if not path or not os.path.exists(path):
            return None
        if path.lower().endswith('.svg'):
            try:
                from PySide6.QtSvg import QSvgRenderer
                from PySide6.QtGui import QPainter, QImage
                renderer = QSvgRenderer(path)
                if not renderer.isValid():
                    return None
                size = renderer.defaultSize()
                if not size.isValid() or size.isEmpty():
                    size = QSize(200, 200)
                img = QImage(size.width(), size.height(), QImage.Format_ARGB32)
                img.fill(Qt.transparent)
                painter = QPainter(img)
                renderer.render(painter)
                painter.end()
                return QPixmap.fromImage(img)
            except Exception:
                return None
        return QPixmap(path)

    def _on_click(self, event):
        if event.button() == Qt.LeftButton and os.path.exists(self.image_path):
            self.sig_open.emit(self.image_path)

    def _on_remove(self, event):
        if event.button() == Qt.LeftButton:
            self.sig_remove.emit(self.info)

    def mousePressEvent(self, event):
        event.ignore()


class _FileChip(QWidget):
    """输入区附件预览条中的文档附件芯片（PDF / DOCX / MD / TXT ...）。

    单击打开：复用气泡内 ``cite://`` 链接的统一路由（PDF / 文本走内部查看器，
    其余扩展名交由系统默认程序），保证"发送前预览"与"发送后点击链接"行为一致；
    右侧内嵌 "x" 按钮移除该附件。
    """
    sig_remove = Signal(object)
    #: (path, name)
    sig_open = Signal(str, str)

    #: 文件名展示的最大像素宽度（超出中间省略）
    NAME_MAX_WIDTH = 180

    def __init__(self, info, parent=None):
        super().__init__(parent)
        self.info = info
        self.file_path = info.get("path", "")
        self.file_name = info.get("name") or os.path.basename(self.file_path)

        self.setObjectName("AttachFileChip")
        self.setFixedHeight(24)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tr("{name}\n{path}\nClick to open").format(
            name=self.file_name, path=self.file_path))

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 0, 4, 0)
        layout.setSpacing(6)

        self.lbl_icon = QLabel()
        self.lbl_icon.setFixedSize(14, 14)

        self.lbl_name = QLabel()
        self.lbl_name.setText(self.lbl_name.fontMetrics().elidedText(
            self.file_name, Qt.ElideMiddle, self.NAME_MAX_WIDTH))

        # 图标 / 文件名对鼠标透明：点击落到芯片自身（mousePressEvent 打开附件），
        # 保证点在文字或图标上都能触发打开，而不依赖 QLabel 的事件透传行为。
        for child in (self.lbl_icon, self.lbl_name):
            child.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        self.btn_remove = QLabel("x", self)
        self.btn_remove.setFixedSize(14, 14)
        self.btn_remove.setAlignment(Qt.AlignCenter)
        self.btn_remove.setCursor(Qt.PointingHandCursor)
        self.btn_remove.setToolTip(tr("Remove this attachment"))
        self.btn_remove.mousePressEvent = self._on_remove

        layout.addWidget(self.lbl_icon)
        layout.addWidget(self.lbl_name)
        layout.addWidget(self.btn_remove)

        self._apply_theme()
        ThemeManager().theme_changed.connect(self._apply_theme)

    def _apply_theme(self):
        # 用 objectName 限定选择器：避免子孙 QLabel 继承到芯片的底色与描边
        tm = ThemeManager()
        self.setStyleSheet(
            f"QWidget#AttachFileChip {{ background-color: {hex_to_rgba(tm.color('accent'), 0.12)}; "
            f"border: 1px solid {tm.color('accent')}; border-radius: 4px; }}")
        self.lbl_icon.setPixmap(tm.icon("file-text", "accent").pixmap(14, 14))
        self.lbl_name.setStyleSheet(
            f"QLabel {{ color: {tm.color('accent')}; font-size: 12px; border: none; "
            f"background: transparent; font-family: {tm.font_family()}; }}")
        self.btn_remove.setStyleSheet(
            f"QLabel {{ color: {tm.color('text_muted')}; font-size: 10px; border: none; "
            f"background: transparent; font-weight: {strong_weight_css()}; }}")

    def _on_remove(self, event):
        if event.button() == Qt.LeftButton:
            self.sig_remove.emit(self.info)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.sig_open.emit(self.file_path, self.file_name)
        super().mousePressEvent(event)


class ChatDropTargetWidget(QWidget):
    """支持全局拖拽上传文件的容器，并带有视觉叠加层"""
    sig_files_dropped = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.config = ConfigManager()

        self.overlay = QLabel(tr("Drop files here to attach"), self)
        self.overlay.setAlignment(Qt.AlignCenter)
        self.overlay.setStyleSheet(f"""
            background-color: rgba(5, 184, 204, 0.85);
            color: white;
            font-size: 28px;
            font-weight: {title_weight_css()};
            border-radius: 12px;
            border: 4px dashed rgba(255, 255, 255, 0.5);
        """)
        self.overlay.hide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # 确保叠加层始终覆盖整个组件
        self.overlay.resize(self.size())

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self.overlay.show()
            self.overlay.raise_()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self.overlay.hide()
        super().dragLeaveEvent(event)


    def dropEvent(self, event):
        self.overlay.hide()

        # 文档 + 图片附件（图片同样进入多模态对话链路）。可接受的类型统一由
        # core.file_types 判定，与文件选择器、内部查看器共用同一份清单。
        paths = [
            url.toLocalFile() for url in event.mimeData().urls()
            if url.isLocalFile() and is_attachable(url.toLocalFile())
        ]

        if paths:
            self.sig_files_dropped.emit(paths)
        else:
            ToastManager().show(tr("Unsupported file format."), "warning")

        event.acceptProposedAction()


class _InputResizeHandle(QWidget):
    """输入框顶部的纵向拖拽调高手柄（支持双击恢复默认高度）。"""
    sig_drag_started = Signal()
    sig_drag_delta = Signal(int)
    sig_drag_finished = Signal()
    sig_reset_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ChatInputResizeHandle")
        self.setFixedHeight(10)
        self.setCursor(Qt.SizeVerCursor)
        self.setMouseTracking(True)
        self.setToolTip(tr("Drag to resize input height (double-click to reset)"))
        self._hovered = False
        self._dragging = False
        self._drag_start_y = 0.0
        ThemeManager().theme_changed.connect(self.update)

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._dragging = True
            self._drag_start_y = event.globalPosition().y()
            self.sig_drag_started.emit()
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging:
            delta = int(round(self._drag_start_y - event.globalPosition().y()))
            self.sig_drag_delta.emit(delta)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._dragging and event.button() == Qt.LeftButton:
            self._dragging = False
            self.sig_drag_finished.emit()
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._dragging = False
            self.sig_reset_requested.emit()
            self.update()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        tm = ThemeManager()
        active = self._hovered or self._dragging
        pill_w = 48.0 if active else 36.0
        pill_h = 3.0
        if active:
            color = QColor(tm.color("accent"))
        else:
            color = QColor(tm.color("text_muted"))
            color.setAlpha(85)
        x = (self.width() - pill_w) / 2.0
        y = (self.height() - pill_h) / 2.0
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(QRectF(x, y, pill_w, pill_h), 1.5, 1.5)


class AutoResizingTextEdit(QPlainTextEdit):
    sig_send = Signal()
    # 剪贴板粘贴图片路由：sig_paste_image 无参（由 ChatTool 读剪贴板
    # 落盘），sig_paste_files 携带本地图片文件路径列表
    sig_paste_image = Signal()
    sig_paste_files = Signal(list)

    MAX_HEIGHT = 480

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setPlaceholderText(tr(INPUT_PLACEHOLDER))
        self.setStyleSheet("""
            QPlainTextEdit { background-color: transparent; border: none; font-size: 14px; }
        """)

        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        fm = self.fontMetrics()
        line_h = fm.lineSpacing()
        doc_margins = self.document().documentMargin()
        base_padding = self.contentsMargins().top() + self.contentsMargins().bottom() + int(doc_margins * 2)

        # 3 行足够日常提问：输入框不再默认吃掉 5 行高度，多出的垂直空间还给对话区；
        # 同时允许用户拖拽顶部手柄在 [2 行, 上限] 间自由调整高度。
        self._min_height = max(44, int((line_h * 2) + base_padding + 2))
        self._default_height = max(self._min_height, int((line_h * 3) + base_padding + 2))
        self.setFixedHeight(self._default_height)

    @property
    def min_height(self) -> int:
        return self._min_height

    @property
    def default_height(self) -> int:
        return self._default_height

    def max_height(self) -> int:
        limit = self.MAX_HEIGHT
        win = self.window()
        if (
            win is not None
            and win is not self
            and win is not self.parent()
            and win.isVisible()
            and win.height() >= 360
        ):
            limit = min(limit, max(self._default_height + 40, int(win.height() * 0.55)))
        return max(self._min_height, limit)

    def current_target_height(self) -> int:
        return self.minimumHeight() if self.minimumHeight() > 0 else self.height()

    def set_input_height(self, height: int) -> int:
        clamped = max(self._min_height, min(int(height), self.max_height()))
        self.setFixedHeight(clamped)
        return clamped

    def reset_height(self) -> int:
        return self.set_input_height(self._default_height)

    def canInsertFromMimeData(self, source):
        if source.hasImage() and not source.hasText():
            return True
        return super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source):
        """粘贴路由：本地文件 / 位图转附件链路，其余保持默认文本插入。

        优先级：本地文件 URL（资源管理器复制文件，类型由
        :func:`core.file_types.is_attachable` 判定，与拖拽、文件选择器一致）
        > 纯位图（截图工具、浏览器"复制图片"，均无纯文本伴生）> 文本。
        Excel 等同时携带文本+位图的场景仍按文本粘贴，避免误吞表格数据；
        浏览器复制的链接是 http(s) URL（非本地文件），同样落回文本粘贴。
        """
        if source.hasUrls():
            paths = [
                url.toLocalFile() for url in source.urls()
                if url.isLocalFile() and is_attachable(url.toLocalFile())
            ]
            if paths:
                self.sig_paste_files.emit(paths)
                return

        if source.hasImage() and not source.hasText():
            self.sig_paste_image.emit()
            return

        super().insertFromMimeData(source)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Return and not event.modifiers() & Qt.ShiftModifier:
            self.sig_send.emit()
            event.accept()
        else:
            super().keyPressEvent(event)


class ChatInputContainer(QFrame):
    sig_send_clicked = Signal(str)
    sig_export_clicked = Signal()
    sig_import_clicked = Signal()
    sig_clear_clicked = Signal()
    sig_attach_clicked = Signal()
    sig_workspace_clicked = Signal()
    sig_clear_context_clicked = Signal()
    sig_remove_image = Signal(object)
    sig_open_image = Signal(str)
    #: 文档附件芯片：sig_open_file 携带 (path, name)
    sig_remove_file = Signal(object)
    sig_open_file = Signal(str, str)
    sig_paste_image = Signal()
    sig_paste_files = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.config = ConfigManager()
        self.logger = logging.getLogger("ChatInputContainer")
        self.setObjectName("ChatInputContainer")
        # 初始样式留空：配色统一由 _apply_theme 注入（避免构造期的硬编码
        # 深色底在浅色主题首帧短暂闪出）。
        self.setStyleSheet("")

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(10, 2, 10, 10)
        main_layout.setSpacing(5)

        self.resize_handle = _InputResizeHandle(self)
        main_layout.addWidget(self.resize_handle)

        self.text_edit = AutoResizingTextEdit()
        saved_height = self.config.user_settings.get("chat_input_height", 0)
        if isinstance(saved_height, (int, float)) and saved_height > 0:
            self.text_edit.set_input_height(int(saved_height))
        main_layout.addWidget(self.text_edit)

        self._resize_start_height = self.text_edit.height()
        self.resize_handle.sig_drag_started.connect(self._on_resize_started)
        self.resize_handle.sig_drag_delta.connect(self._on_resize_delta)
        self.resize_handle.sig_drag_finished.connect(self._on_resize_finished)
        self.resize_handle.sig_reset_requested.connect(self._on_resize_reset)

        self.context_banner = QWidget()
        self.context_banner.setVisible(False)
        self.banner_layout = QHBoxLayout(self.context_banner)
        self.banner_layout.setContentsMargins(8, 4, 8, 4)

        self.lbl_context_icon = QLabel()
        self.lbl_context_info = QLabel(tr("Context Attached"))

        self.btn_clear_context = QPushButton("")
        self.btn_clear_context.setCursor(Qt.PointingHandCursor)
        self.btn_clear_context.clicked.connect(self.sig_clear_context_clicked.emit)

        self.banner_layout.addWidget(self.lbl_context_icon)
        self.banner_layout.addWidget(self.lbl_context_info)
        self.banner_layout.addStretch()
        self.banner_layout.addWidget(self.btn_clear_context)
        main_layout.addWidget(self.context_banner)

        self.mcp_toolbar = QHBoxLayout()
        use_academic = self.config.user_settings.get("chat_use_academic_agent", True)
        use_external = self.config.user_settings.get("chat_use_external_tools", False)
        # 功能开关关闭时强制停用外部工具（见 src/core/feature_flags.py）：
        # 入口隐藏的同时把状态置 False，避免"入口看不见、功能却仍在生效"。
        # 若旧配置为 True，这里的 setChecked(False) 会触发一次保存，清掉残留状态。
        if not EXTERNAL_TOOLS_CHAT_TOGGLE_ENABLED:
            use_external = False

        # 1. 学术 Agent 开关
        self.chk_academic_agent = QCheckBox(tr("Academic Agent"))
        self.chk_academic_agent.setChecked(use_academic)
        self.chk_academic_agent.setToolTip(tr("Enable built-in native academic skills (Zero Latency)"))
        self.chk_academic_agent.toggled.connect(lambda c: self._save_agent_state("chat_use_academic_agent", c))

        # 2. 外部 Tools 开关
        self.chk_external_tools = QCheckBox(tr("External Tools"))
        self.chk_external_tools.setChecked(use_external)
        self.chk_external_tools.setToolTip(tr("Enable external MCP servers and custom Python scripts"))
        self.chk_external_tools.toggled.connect(lambda c: self._save_agent_state("chat_use_external_tools", c))

        # 3. 深度研究开关：分解为并行子任务，分节汇总（默认关闭）
        use_deep = self.config.user_settings.get("agent_deep_mode", False)
        self.chk_deep_mode = QCheckBox(tr("Deep Mode"))
        self.chk_deep_mode.setChecked(use_deep)
        self.chk_deep_mode.setToolTip(tr(
            "Deep research mode.\n"
            "Off (default): single-agent answer, faster.\n"
            "On: decompose the query into parallel sub-investigations, "
            "then synthesize a section-by-section answer (broader coverage, "
            "higher cost)"))
        self.chk_deep_mode.toggled.connect(lambda c: self._save_agent_state("agent_deep_mode", c))
        # Deep Mode 不再作为用户可见开关：深度研究由发送时自动判断（复杂/综述型
        # 问题升级）。控件保留只为兼容旧代码里的 hasattr 读取。
        self.chk_deep_mode.setVisible(False)

        # 4. 工具过滤：多选菜单，决定本轮加载哪些内置学术工具
        #    （外部工具启用时还会列出外部技能与 MCP 服务）。
        self.btn_mcp_tags = QPushButton(tr("Tools Filter"), self)
        self.btn_mcp_tags.setIcon(ThemeManager().icon("filter", "text_muted"))
        self.btn_mcp_tags.setCursor(Qt.PointingHandCursor)

        self.menu_mcp_tags = QMenu(self)
        self.btn_mcp_tags.clicked.connect(self._show_filter_menu)

        self.lbl_tool_hint = QLabel(tr(" (Tip: tick only what you need — fewer wrong tool calls)"))

        self.tag_actions = {}
        self.user_deselected_tags = set()
        self.known_tags = set()

        self.mcp_toolbar.addWidget(self.chk_academic_agent)
        if EXTERNAL_TOOLS_CHAT_TOGGLE_ENABLED:
            self.mcp_toolbar.addWidget(self.chk_external_tools)
        else:
            # 控件仍需存在（send_flow / response_flow / _apply_theme 会读取），
            # 但不进布局且显式隐藏——带父控件者否则会悬浮在父窗口角落
            self.chk_external_tools.hide()
        self.mcp_toolbar.addWidget(self.chk_deep_mode)
        if TOOLS_FILTER_CHAT_ENABLED:
            self.mcp_toolbar.addWidget(self.btn_mcp_tags)
            self.mcp_toolbar.addWidget(self.lbl_tool_hint)
        else:
            self.btn_mcp_tags.hide()
            self.lbl_tool_hint.hide()
        self.mcp_toolbar.addStretch()
        main_layout.insertLayout(main_layout.indexOf(self.text_edit) + 1, self.mcp_toolbar)

        self.chk_external_tools.toggled.connect(self._on_external_tools_toggled)

        self.bottom_bar = QHBoxLayout()
        self.bottom_bar.setContentsMargins(0, 0, 0, 0)

        # 底部工具按钮：配色统一在 _apply_theme 注入，构造期不设样式，
        # 避免浅色主题下首帧闪出硬编码深色。
        self.btn_export = QPushButton(tr("Export"))
        self.btn_export.setCursor(Qt.PointingHandCursor)
        self.btn_export.setToolTip(tr("Export the current or all conversations to a .schat archive"))
        self.btn_export.clicked.connect(self.sig_export_clicked.emit)

        self.btn_import = QPushButton(tr("Import"))
        self.btn_import.setCursor(Qt.PointingHandCursor)
        self.btn_import.setToolTip(tr(
            "Load a previously exported conversation archive (.schat / .json)"))
        self.btn_import.clicked.connect(self.sig_import_clicked.emit)

        self.btn_clear = QPushButton(tr("Clear"))
        self.btn_clear.setCursor(Qt.PointingHandCursor)
        self.btn_clear.clicked.connect(self.sig_clear_clicked.emit)

        self.btn_attach = QPushButton(tr("Attach"))
        self.btn_attach.setCursor(Qt.PointingHandCursor)
        self.btn_attach.clicked.connect(self.sig_attach_clicked.emit)
        self.bottom_bar.insertWidget(0, self.btn_attach)

        self.btn_workspace = QPushButton(tr("Folder"))
        self.btn_workspace.setCursor(Qt.PointingHandCursor)
        self.btn_workspace.setToolTip(tr("Open the workspace folder for this conversation"))
        self.btn_workspace.clicked.connect(self.sig_workspace_clicked.emit)

        self.bottom_bar.addWidget(self.btn_workspace)
        self.bottom_bar.addWidget(self.btn_export)
        self.bottom_bar.addWidget(self.btn_import)
        self.bottom_bar.addWidget(self.btn_clear)
        self.bottom_bar.addStretch()

        self.btn_send = QPushButton(tr("Send"))
        self.btn_send.setCursor(Qt.PointingHandCursor)
        self.btn_send.setFixedSize(90, 32)  # 加宽以防止文字截断
        self.bottom_bar.addWidget(self.btn_send)

        self.btn_stop = QPushButton(tr("Stop"))
        self.btn_stop.setCursor(Qt.PointingHandCursor)
        self.btn_stop.setFixedSize(90, 32)
        self.btn_stop.setVisible(False)
        self.bottom_bar.addWidget(self.btn_stop)

        main_layout.addLayout(self.bottom_bar)

        self.btn_send.clicked.connect(self._emit_send)
        self.text_edit.sig_send.connect(self._emit_send)
        # 剪贴板粘贴图片（Ctrl+V / 右键粘贴）：转发给 ChatTool 附件链路
        self.text_edit.sig_paste_image.connect(self.sig_paste_image.emit)
        self.text_edit.sig_paste_files.connect(self.sig_paste_files.emit)

        GlobalSignals().mcp_status_changed.connect(self._on_mcp_status_changed)

        ThemeManager().theme_changed.connect(self._apply_theme)
        self._apply_theme()
        if TOOLS_FILTER_CHAT_ENABLED:
            QTimer.singleShot(100, self.refresh_mcp)
            if self.chk_external_tools.isChecked():
                self.refresh_mcp()

    def _save_agent_state(self, key, checked):
        self.config.user_settings[key] = checked
        self.config.save_settings()

    def _on_resize_started(self):
        self._resize_start_height = self.text_edit.current_target_height()

    def _on_resize_delta(self, delta_y: int):
        self.text_edit.set_input_height(self._resize_start_height + delta_y)

    def _on_resize_finished(self):
        self.config.user_settings["chat_input_height"] = self.text_edit.current_target_height()
        self.config.save_settings()

    def _on_resize_reset(self):
        self.text_edit.reset_height()
        self.config.user_settings["chat_input_height"] = 0
        self.config.save_settings()


    def _apply_theme(self):
        tm = ThemeManager()
        self.setStyleSheet(
            f"QFrame#ChatInputContainer {{ background-color: {tm.color('bg_card')}; border: 1px solid {tm.color('border')}; border-radius: 8px; }}")

        # 三个 Agent 开关：原为硬编码青色（浅色主题下白底青字对比度不足），
        # 改为跟随 accent，并在主题切换时同步刷新。
        agent_chk_style = (
            f"QCheckBox {{ color: {tm.color('accent')}; font-weight: {strong_weight_css()}; "
            f"font-family: {tm.font_family()}; }}"
            f"QCheckBox:disabled {{ color: {tm.color('text_muted')}; }}"
        )
        for chk in (getattr(self, 'chk_academic_agent', None),
                    getattr(self, 'chk_external_tools', None),
                    getattr(self, 'chk_deep_mode', None)):
            if chk is not None:
                chk.setStyleSheet(agent_chk_style)

        # 附件上下文提示条：主题色底纹 + 边框（原硬编码 rgba(5,184,204,…)）
        if hasattr(self, 'context_banner'):
            self.context_banner.setStyleSheet(
                f"background-color: {hex_to_rgba(tm.color('accent'), 0.1)}; "
                f"border: 1px solid {tm.color('accent')}; border-radius: 4px;")
            self.lbl_context_info.setStyleSheet(
                f"color: {tm.color('accent')}; font-size: 12px; border: none; "
                f"font-family: {tm.font_family()};")

        self.text_edit.setStyleSheet(f"""
                    QPlainTextEdit {{ 
                        background-color: transparent; 
                        color: {tm.color('text_main')}; 
                        border: none; 
                        font-size: 14px; 
                        font-family: {tm.font_family()}; 
                    }}
                    QScrollBar:vertical {{ 
                        background: transparent; 
                        width: 6px; 
                        margin: 0px;
                    }}
                    QScrollBar::handle:vertical {{ 
                        background: {hex_to_rgba(tm.color('text_muted'), 0.4) if 'hex_to_rgba' in globals() else 'rgba(150, 150, 150, 0.35)'}; 
                        border-radius: 3px; 
                        min-height: 20px;
                    }}
                    QScrollBar::handle:vertical:hover {{ 
                        background: {tm.color('accent')}; 
                    }}
                    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                        height: 0px; 
                    }}
                """)


        tool_btn_style = f"""
                     QPushButton {{ background-color: transparent; color: {tm.color('text_muted')}; border: 1px solid transparent; border-radius: 4px; padding: 4px 10px; font-family: {tm.font_family()}; font-size: 13px; text-align: left; }}
                     QPushButton:hover {{ background-color: {tm.color('btn_hover')}; border: 1px solid {tm.color('border')}; color: {tm.color('text_main')};}}
                 """

        self.btn_export.setText(tr("Export"))
        self.btn_export.setIcon(tm.icon("upload", "text_muted"))
        self.btn_export.setStyleSheet(tool_btn_style)

        self.btn_import.setText(tr("Import"))
        self.btn_import.setIcon(tm.icon("download", "text_muted"))
        self.btn_import.setStyleSheet(tool_btn_style)

        self.btn_clear.setText(tr("Clear"))
        self.btn_clear.setIcon(tm.icon("delete", "text_muted"))
        self.btn_clear.setStyleSheet(tool_btn_style)

        self.btn_attach.setText(tr("Attach"))
        self.btn_attach.setIcon(tm.icon("link", "text_muted"))
        self.btn_attach.setStyleSheet(tool_btn_style)

        self.btn_workspace.setText(tr("Folder"))
        self.btn_workspace.setIcon(tm.icon("folder", "text_muted"))
        self.btn_workspace.setStyleSheet(tool_btn_style)

        if hasattr(self, 'lbl_context_icon'):
            self.lbl_context_icon.setPixmap(tm.icon("link", "accent").pixmap(14, 14))
            self.lbl_context_info.setStyleSheet(f"color: {tm.color('accent')}; font-size: 12px; border: none;")

        self.btn_clear_context.setIcon(tm.icon("close", "danger"))
        self.btn_clear_context.setToolTip(tr("Clear all attached contexts"))
        self.btn_clear_context.setStyleSheet(f"""
                    QPushButton {{ border: none; background: transparent; padding: 4px; border-radius: 4px; }} 
                    QPushButton:hover {{ background: {hex_to_rgba(tm.color('danger'), 0.2)}; }}
                """)

        btn_mcp_style = f"""
                    QPushButton {{ color: {tm.color('text_muted')}; background: transparent; border: 1px solid {tm.color('border')}; border-radius: 4px; padding: 4px 8px; font-size: 12px; }}
                    QPushButton:hover {{ background: {tm.color('btn_hover')}; color: {tm.color('text_main')}; }}
                """
        self.btn_mcp_tags.setIcon(tm.icon("filter", "text_muted"))
        self.btn_mcp_tags.setStyleSheet(btn_mcp_style)

        if hasattr(self, 'lbl_tool_hint'):
            self.lbl_tool_hint.setStyleSheet(
                f"color: {tm.color('text_muted')}; font-size: 11px; font-style: italic; border: none;")

        self.btn_send.setIcon(tm.icon("send", "bg_main"))
        self.btn_send.setStyleSheet(f"""
                            QPushButton {{ background-color: {tm.color('academic_blue')}; color: #ffffff; border-radius: 6px; font-weight: {strong_weight_css()}; font-family: {tm.font_family()}; }}
                            QPushButton:hover {{ background-color: {tm.color('academic_blue_hover')}; }}
                        """)

        self.btn_stop.setIcon(tm.icon("close", "bg_main"))
        self.btn_stop.setStyleSheet(f"""
                    QPushButton {{ background-color: {tm.color('danger')}; color: {tm.color('bg_main')}; border-radius: 6px; font-weight: {strong_weight_css()}; font-family: {tm.font_family()}; }}
                    QPushButton:hover {{ background-color: rgba(255, 107, 107, 0.8); }}
                """)

        menu_style = f"""
                    QMenu {{ background-color: {tm.color('bg_card')}; border: 1px solid {tm.color('border')}; border-radius: 6px; padding: 4px; }}
                    QMenu::item {{ padding: 6px 12px; margin: 2px 0px; color: {tm.color('text_main')}; border-radius: 4px; }}
                    QMenu::item:selected {{ background-color: {tm.color('accent')}; color: #ffffff; }}
                    QMenu QCheckBox {{ color: {tm.color('text_main')}; background-color: transparent; padding: 6px 12px; font-size: 13px; border-radius: 4px; }}
                    QMenu QCheckBox:hover {{ background-color: {tm.color('accent')}; color: #ffffff; }}
                """
        self.menu_mcp_tags.setStyleSheet(menu_style)

    def set_uploading(self, is_uploading: bool):
        tm = ThemeManager()
        self.btn_send.setEnabled(not is_uploading)
        self.btn_attach.setEnabled(not is_uploading)
        if is_uploading:
            self.btn_send.setToolTip(tr("Please wait for file upload to complete..."))
            # 禁用态取主题色（原硬编码 #555/#888 在浅色主题下观感突兀）
            self.btn_send.setStyleSheet(
                self.btn_send.styleSheet()
                + f"QPushButton:disabled {{ background-color: {tm.color('btn_bg')}; "
                  f"color: {tm.color('text_muted')}; }}")
        else:
            self.btn_send.setToolTip("")
            # 恢复 _apply_theme 注入的正常样式（去掉追加的禁用规则）
            self._apply_theme()

    def _on_mcp_status_changed(self):
        if hasattr(self, 'chk_external_tools') and self.chk_external_tools.isChecked():
            self.refresh_mcp()
        elif hasattr(self, 'chk_mcp_enable') and self.chk_mcp_enable.isChecked():
            self.refresh_mcp()

    def _on_tag_toggled(self, tag, checked):
        if hasattr(self.config, 'toggle_mcp_tag'):
            self.config.toggle_mcp_tag(tag, checked)
        else:
            deselected = self.config.mcp_servers.get("deselected_mcp_tags", [])
            if checked and tag in deselected:
                deselected.remove(tag)
            elif not checked and tag not in deselected:
                deselected.append(tag)
            self.config.mcp_servers["deselected_mcp_tags"] = deselected

            if hasattr(self.config, 'save_mcp_servers'):
                self.config.save_mcp_servers()
            else:
                self.config.save_settings()

        self._update_tag_button_text()

    def _on_external_tools_toggled(self, checked):
        self.refresh_mcp()

    def _show_filter_menu(self):
        self.btn_mcp_tags.setText(tr("Tools Filter: Fetching..."))
        QApplication.processEvents()

        self.refresh_mcp()

        pos = self.btn_mcp_tags.mapToGlobal(self.btn_mcp_tags.rect().topLeft())
        menu_height = self.menu_mcp_tags.sizeHint().height()
        pos.setY(pos.y() - menu_height - 4)

        self.menu_mcp_tags.popup(pos)

    def get_all_available_tags(self) -> list:
        """本轮可勾选的工具标签：内置学术工具，外加（仅当外部工具启用时）外部技能与 MCP 服务。

        外部工具关闭时不列 ``[External]``：发送时那一侧根本不会加载它们
        （见 :mod:`src.tools.chat_mixins.send_flow` 对 ``use_external_tools`` 的判定），
        列出来只会让用户勾了却没反应。
        """
        tags = set()
        try:
            skill_mgr = SkillManager.get_instance()
            import re

            # 1. 内置学术工具：描述里的 [Tags: ...] 即它的分组标签
            for schema in skill_mgr.academic_schemas.values():
                desc = schema.get("function", {}).get("description", "")
                match = re.search(r"\[Tags:\s*(.*?)\]", desc)
                if match:
                    for t in match.group(1).split(","):
                        # R 可视化（Visualization）是默认内置能力、始终可用，不再作为
                        # 可勾选的独立技能出现在筛选列表里（是否画图由模型自行判断）。
                        if t.strip().lower() in ("visualization", "bioinformatics"):
                            continue
                        tags.add(f"[ACADEMIC] {t.strip().title()}")

            if EXTERNAL_TOOLS_CHAT_TOGGLE_ENABLED:
                # 2. 外部导入的技能：按函数名勾选
                for schema in skill_mgr.external_schemas.values():
                    name = schema.get("function", {}).get("name", "Unknown")
                    tags.add(f"[External] {name}")

                # 3. 外部 MCP 服务：按服务名勾选
                mcp_mgr = MCPManager.get_instance()
                for server in mcp_mgr.get_available_mcp():
                    tags.add(f"[External] {server}")

        except Exception as e:
            self.logger.error(f"Failed to fetch combined tags from SkillManager and MCPManager: {e}", exc_info=True)

        return sorted(list(tags))


    def refresh_mcp(self):
        try:
            available_tags = self.get_all_available_tags()
            deselected_tags = self.config.mcp_servers.get("deselected_mcp_tags", [])

            self.menu_mcp_tags.clear()
            self.tag_actions.clear()
            self.known_tags.clear()

            if not available_tags:
                self.btn_mcp_tags.setText(tr("🏷️ Tools Filter: None"))
                from PySide6.QtGui import QAction
                dummy = QAction(tr("⏳ No active skills or MCP servers..."), self)
                dummy.setEnabled(False)
                self.menu_mcp_tags.addAction(dummy)
                return

            class MenuContainerWidget(QWidget):
                def mousePressEvent(self, event):
                    event.accept()

                def mouseReleaseEvent(self, event):
                    event.accept()

            self.menu_container = MenuContainerWidget()
            self.menu_layout = QVBoxLayout(self.menu_container)
            self.menu_layout.setContentsMargins(8, 6, 8, 6)
            self.menu_layout.setSpacing(2)

            for tag in available_tags:
                display_label = tag.replace("[ACADEMIC]", "", 1).strip() if tag.startswith("[ACADEMIC]") else tag
                chk = QCheckBox(f"  {display_label}")
                chk.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                chk.setChecked(tag not in deselected_tags)
                chk.setCursor(Qt.PointingHandCursor)
                chk.toggled.connect(lambda checked, t=tag: self._on_tag_toggled(t, checked))

                self.menu_layout.addWidget(chk)
                self.tag_actions[tag] = chk
                self.known_tags.add(tag)

            wa = QWidgetAction(self)
            wa.setDefaultWidget(self.menu_container)
            self.menu_mcp_tags.addAction(wa)

            self._update_tag_button_text()

        except Exception as e:
            self.logger.error(f"Error refreshing skill and tool tags: {e}", exc_info=True)
            self.btn_mcp_tags.setText(tr("Tools Filter: Error"))

    def _update_tag_button_text(self):
        selected = self.get_selected_tags()
        total = len(self.tag_actions)
        if total == 0:
            self.btn_mcp_tags.setText(tr("Tools Filter: None"))
        elif len(selected) == total:
            self.btn_mcp_tags.setText(tr("Tools Filter: All"))
        else:
            self.btn_mcp_tags.setText(tr("Tools Filter: {n} selected").format(n=len(selected)))

    def get_selected_tags(self) -> list:
        try:
            available = self.get_all_available_tags()
            deselected = self.config.mcp_servers.get("deselected_mcp_tags", [])
            return [t for t in available if t not in deselected]
        except Exception as e:
            self.logger.error(f"Failed to retrieve selected user tags: {e}")
            return []

    def set_send_locked(self, locked: bool, reason: str = ""):
        """锁定通用发送（等待交互卡作答期间调用）。

        禁用 Send 按钮即可同时拦截按钮点击与 Enter 快捷发送
        （_emit_send 统一检查 btn_send.isEnabled()）。
        """
        self.btn_send.setEnabled(not locked)
        if locked:
            self.btn_send.setToolTip(
                reason or tr("Answer the pending question card in the chat first."))
        else:
            self.btn_send.setToolTip("")

    def _emit_send(self):
        if not self.btn_send.isEnabled():
            return
        text = self.text_edit.toPlainText().strip()
        # 允许"仅附件"发送（如只拖入图片并按回车），默认提示语由发送链路补全
        if text or getattr(self, '_has_attachments', False):
            self.sig_send_clicked.emit(text)

    def clear_text(self):
        self.text_edit.clear()
        self.text_edit.setFocus()

    def set_text(self, text):
        self.text_edit.setPlainText(text)
        self.text_edit.setFocus()

    def lock_input(self):
        self.text_edit.setPlaceholderText(
            tr("Knowledge base updated. Clear history to resume chat."))
        tip = tr("The linked knowledge base or model has changed. Continuing may cause "
                 "context inconsistency. Please click 'Clear' to reset history.")
        self.text_edit.setToolTip(tip)
        self.btn_send.setToolTip(tip)

    def unlock_input(self):
        self.text_edit.setEnabled(True)
        self.text_edit.setPlaceholderText(tr(INPUT_PLACEHOLDER))
        self.btn_send.setEnabled(True)

    def show_context_preview(self, text_info):
        """显示输入框上方的附件预览条"""
        self.lbl_context_info.setText(tr("📎 Attached: {name}").format(name=text_info))
        self.context_banner.setVisible(True)
        self._has_attachments = True

    def hide_context_preview(self):
        """隐藏输入框上方的附件预览条，并清空全部附件芯片。"""
        self.context_banner.setVisible(False)
        self.lbl_context_info.setText(tr("📎 Context Attached"))
        self._has_attachments = False
        self.set_image_thumbs([])
        self.set_file_chips([])

    def set_image_thumbs(self, image_infos):
        """同步输入区预览条中的图片缩略图芯片。

        :param image_infos: 当前待发送的图片附件 dict 列表。
        """
        # 清理旧芯片
        for chip in getattr(self, '_image_chips', []):
            try:
                chip.setParent(None)
                chip.deleteLater()
            except RuntimeError:
                pass
        self._image_chips = []

        if not image_infos:
            return

        self.context_banner.setVisible(True)
        # 插入到 stretch 与清除按钮之前，保证布局顺序稳定
        insert_pos = max(0, self.banner_layout.count() - 2)
        for info in image_infos:
            chip = _ImageChip(info)
            chip.sig_remove.connect(self.sig_remove_image.emit)
            chip.sig_open.connect(self.sig_open_image.emit)
            self.banner_layout.insertWidget(insert_pos, chip)
            self._image_chips.append(chip)
            insert_pos += 1

    def set_file_chips(self, file_infos):
        """同步输入区预览条中的文档附件芯片（可点击打开 / 移除）。

        :param file_infos: 当前待发送的非图片附件 dict 列表（需含 path / name）。
        """
        # 清理旧芯片
        for chip in getattr(self, '_file_chips', []):
            try:
                chip.setParent(None)
                chip.deleteLater()
            except RuntimeError:
                pass
        self._file_chips = []

        if not file_infos:
            return

        self.context_banner.setVisible(True)
        # 插入到 stretch 与清除按钮之前，保证布局顺序稳定
        insert_pos = max(0, self.banner_layout.count() - 2)
        for info in file_infos:
            chip = _FileChip(info)
            chip.sig_remove.connect(self.sig_remove_file.emit)
            chip.sig_open.connect(self.sig_open_file.emit)
            self.banner_layout.insertWidget(insert_pos, chip)
            self._file_chips.append(chip)
            insert_pos += 1
