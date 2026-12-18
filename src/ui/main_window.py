import ctypes
import logging
import os
import sys

from PySide6.QtCore import Qt, QTimer, QEvent, QSettings
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import (QFrame, QMainWindow, QSizePolicy, QWidget, QVBoxLayout, QListWidget,
                               QStackedWidget, QSplitter, QPushButton, QLabel, QHBoxLayout, QListWidgetItem,
                               QApplication)

from src.core.config_manager import ConfigManager
from src.core.i18n import tr
from src.core.platform_env import is_windows
from src.core.theme_manager import (ThemeManager, apply_native_titlebar_theme,
                                    strong_weight_css, title_weight_css)
from src.ui.components.dialog import StandardDialog, BaseDialog
from src.ui.components.toast import ToastManager


def _load_tool_class(module_path: str, class_name: str):
    """按需导入工具面板类（惰性）。

    各工具模块的导入链带 litellm / pygments 等重依赖，
    启动期全部导入会把主窗口推迟数秒；改为实例化对应面板时才导入（Python 模块
    缓存保证只真正导入一次）。

    惰性导入发生在**运行期**，读的是磁盘上的当前文件，而依赖模块（如
    ``core.theme_manager``）可能是进程启动时载入的旧版本。若应用运行期间更新过
    代码，就会得到 ``cannot import name 'xxx' from '...'`` 这类裸 ImportError；
    这里补上可操作的上下文，避免被误判为代码缺陷。
    """
    import importlib

    try:
        module = importlib.import_module(module_path)
        return getattr(module, class_name)
    except ImportError as e:
        raise ImportError(
            f"Failed to load panel '{module_path}.{class_name}': {e}. "
            f"If the code was updated while the application was running, restart it "
            f"(a running process keeps the old modules in memory while new files are "
            f"read from disk)."
        ) from e
    except AttributeError as e:
        raise AttributeError(
            f"Panel module '{module_path}' has no class '{class_name}': {e}") from e


def force_windows_taskbar_icon(hwnd, icon_path):
    if not is_windows():
        return
    if not os.path.exists(icon_path):
        return
    try:

        hIcon_small = ctypes.windll.user32.LoadImageW(
            0, os.path.abspath(icon_path), 1, 16, 16, 0x0010
        )
        if hIcon_small:
            ctypes.windll.user32.SendMessageW(int(hwnd), 0x0080, 0, hIcon_small)

        hIcon_big = ctypes.windll.user32.LoadImageW(
            0, os.path.abspath(icon_path), 1, 256, 256, 0x0010
        )
        if not hIcon_big:
            hIcon_big = ctypes.windll.user32.LoadImageW(
                0, os.path.abspath(icon_path), 1, 128, 128, 0x0010
            )
        if not hIcon_big:
            hIcon_big = ctypes.windll.user32.LoadImageW(
                0, os.path.abspath(icon_path), 1, 64, 64, 0x0010
            )

        if hIcon_big:
            ctypes.windll.user32.SendMessageW(int(hwnd), 0x0080, 1, hIcon_big)

    except Exception as e:
        # 任务栏图标强制刷新属外观增强，失败仅记录
        logging.getLogger("UI.MainWindow").debug(f"Taskbar icon patch failed: {e}")


# 原生标题栏深浅色适配统一走 src.core.theme_manager.apply_native_titlebar_theme：
# 原实现内联 ctypes 调用未声明 argtypes，64 位系统上句柄值较大时会抛
# OverflowError 并被 except 静默吞掉，表现为"主题切换后标题栏颜色不变"。


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(tr("Scholar Navis - Research Assistant"))
        self.resize(1280, 800)

        self.setWindowIcon(ThemeManager().get_app_icon())

        ToastManager().set_parent(self)

        # 主分割器
        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.main_splitter.setHandleWidth(1)
        self.setCentralWidget(self.main_splitter)

        # --- 左侧面板 ---
        self.left_panel = QWidget()
        self.left_panel.setFixedWidth(220)

        left_layout = QVBoxLayout(self.left_panel)
        left_layout.setContentsMargins(10, 15, 10, 15)
        left_layout.setSpacing(10)

        top_bar = QHBoxLayout()
        top_bar.setContentsMargins(5, 0, 5, 0)

        self.logo_widget = QSvgWidget(ThemeManager.get_resource_path("Assets", "ico.svg"))
        self.logo_widget.setFixedSize(36, 36)

        self.lbl_app_name = QLabel("Scholar Navis")
        self.lbl_app_name.setStyleSheet(f"font-weight: {title_weight_css()}; font-size: 16px;")

        top_bar.addWidget(self.logo_widget)
        top_bar.addWidget(self.lbl_app_name, stretch=1)
        left_layout.addLayout(top_bar)

        # 导航栏：高度仅贴合导航项，释放左下角空白区域用于展示服务商与主模型信息卡
        self.sidebar = QListWidget()
        self.sidebar.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.sidebar.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.sidebar.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.sidebar.currentRowChanged.connect(self.switch_tool)
        left_layout.addWidget(self.sidebar)

        left_layout.addStretch(1)

        # 左下角服务商与主模型信息卡（替代原对话页顶栏）
        from src.ui.components.model_selector import ModelSelectorWidget
        self.sidebar_model_card = QFrame()
        self.sidebar_model_card.setObjectName("SidebarModelCard")
        card_layout = QVBoxLayout(self.sidebar_model_card)
        card_layout.setContentsMargins(10, 10, 10, 10)
        card_layout.setSpacing(0)
        self.sidebar_model_selector = ModelSelectorWidget(
            parent=self.sidebar_model_card,
            label_text=tr("Service Provider:"),
            config_key="chat_llm_id",
            model_key="chat_model_name",
            compact=True,
        )
        card_layout.addWidget(self.sidebar_model_selector)
        left_layout.addWidget(self.sidebar_model_card)

        self.main_splitter.addWidget(self.left_panel)

        # --- 右侧主面板 ---
        self.tool_stack = QStackedWidget()
        self.main_splitter.addWidget(self.tool_stack)

        # 锁定分割线不可拖拽，纯靠代码控制折叠（更符合现代UI逻辑）
        self.main_splitter.setCollapsible(0, False)
        self.main_splitter.setCollapsible(1, False)
        handle = self.main_splitter.handle(1)
        handle.setDisabled(True)

        self.tools =[]

        self.tm = ThemeManager()
        self.icon_map = {
            "Chat Assistant": "send",
            "Literature Tracker": "rss",
            "Tool Environment": "package",
            "System Logs": "list",
            "Global Settings": "settings",
            "About": "info",
        }

        # (显示名, 模块路径, 类名)：模块在首次实例化对应面板时才导入。
        # Library Manager 已从主界面下线：自动证据库常开，旧 KB 后端保留但不再
        # 作为普通入口；需要人工建库时走高级入口/后续证据面板。
        self.tool_classes = [
            ("Chat Assistant", "src.tools.chat_tool", "ChatTool"),
            ("Global Settings", "src.tools.settings_tool", "SettingsTool"),
            ("System Logs", "src.tools.log_tool", "LogTool"),
            ("About", "src.tools.about_tool", "AboutTool")
        ]
        self.tools = [None] * len(self.tool_classes)

        # 仅生成左侧边栏按钮和右侧占位符，不进行耗时的实例化
        # 注意：name 是**内部标识符**（同时用于 icon_map 与工具构造），
        # 必须保持英文；只有侧边栏**显示文本**参与翻译。
        for name, _, _ in self.tool_classes:
            icon_name = self.icon_map.get(name, "tag")
            item = QListWidgetItem(self.tm.icon(icon_name, "text_muted"), f"  {tr(name)}")
            self.sidebar.addItem(item)

            dummy_widget = QWidget()
            dummy_widget.setStyleSheet("background-color: transparent;")
            self.tool_stack.addWidget(dummy_widget)

        # 导航栏按条目实际渲染高度贴合，防止首项（AI 对话）因高度不足被隐式滚动顶出视口
        self._sync_sidebar_height()

        self.clean_old_logs()
        QTimer.singleShot(300, self.perform_startup_checks)

        self.tm.theme_changed.connect(self._apply_theme)
        self._apply_theme()

        from src.core.signals import GlobalSignals
        if hasattr(GlobalSignals(), 'llm_config_changed'):
            GlobalSignals().llm_config_changed.connect(self.sidebar_model_selector.load_llm_configs)
        if hasattr(GlobalSignals(), 'sig_send_to_chat'):
            GlobalSignals().sig_send_to_chat.connect(self.route_to_chat)
        if hasattr(GlobalSignals(), 'sig_route_to_chat_with_mcp'):
            GlobalSignals().sig_route_to_chat_with_mcp.connect(self.route_to_chat_with_mcp)

        self.sidebar.setCurrentRow(0)
        self.switch_tool(0)

        if is_windows():
            ico_path = ThemeManager.get_resource_path("Assets", "icon.ico")
            hwnd = int(self.winId())
            QTimer.singleShot(100, lambda: force_windows_taskbar_icon(hwnd, ico_path))

        self.settings = QSettings("ScholarNavis", "MainApp")
        if self.settings.value("geometry"):
            self.restoreGeometry(self.settings.value("geometry"))
        if self.settings.value("windowState"):
            self.restoreState(self.settings.value("windowState"))

    def closeEvent(self, event):
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("windowState", self.saveState())

        # 退出兜底：让持有会话快照的工具（当前是对话面板）落盘"上一次对话"，含流式
        # 进行中的半条。放在 super() 之前，保证保存先于任何控件销毁。
        from src.core.chat_session import flush_hooks
        flush_hooks()

        super().closeEvent(event)

        QApplication.quit()


    def _lazy_load_tools(self):
        """预热全部工具面板（当前启动流程不调用，保留给需要提前加载的场景）。"""
        for index in range(len(self.tool_classes)):
            self._execute_tool_switch(index)
            QApplication.processEvents()

        self.sidebar.setCurrentRow(0)
        self.clean_old_logs()
        QTimer.singleShot(300, self.perform_startup_checks)

    def _update_logo_theme(self):
        theme = self.tm.current_theme
        filename = "logo_light.svg" if theme == "light" else "logo_dark.svg"

        logo_path = ThemeManager.get_resource_path("Assets", filename)

        if os.path.exists(logo_path):
            self.logo_widget.load(logo_path)

    def _apply_theme(self):
        tm = self.tm
        is_dark = tm.current_theme == "dark"

        # 原生标题栏立即同步一次，并在框架刷新完成后再兜底同步一次：
        # DWM 在样式整体重建期间可能丢弃属性更新；延迟值与 qdarktheme 的
        # 样式事件（changeEvent 中的同步）错开，保证最终状态以 ThemeManager
        # 的当前主题为准。
        self._sync_titlebar_theme()
        self._sync_titlebar_theme(120)

        self._update_logo_theme()
        self.setStyleSheet(f"QMainWindow {{ background-color: {tm.color('bg_main')}; }}")
        self.main_splitter.setStyleSheet(f"QSplitter::handle {{ background-color: {tm.color('border')}; }}")
        self.tool_stack.setStyleSheet(f"background-color: {tm.color('bg_main')};")

        for i in range(self.sidebar.count()):
            item = self.sidebar.item(i)
            tool_name = self.tool_classes[i][0]
            icon_name = self.icon_map.get(tool_name, "tag")
            item.setIcon(tm.icon(icon_name, "text_main"))

        self.sidebar.setStyleSheet(f"""
            QListWidget {{ 
                border: none; 
                background-color: transparent; 
                font-family: {tm.font_family()};
                font-size: 14px; 
                outline: none; 
            }}
            QListWidget::item {{ 
                padding: 10px 8px; 
                color: {tm.color('text_muted')};
                border-radius: 6px;
                margin-bottom: 4px;
            }}
            QListWidget::item:selected {{ 
                background-color: {tm.color('btn_bg')}; 
                color: {tm.color('text_main')}; 
                font-weight: {strong_weight_css()};
            }}
            QListWidget::item:hover:!selected {{ 
                background-color: {tm.color('btn_hover')}; 
            }}
        """)

        self.lbl_app_name.setStyleSheet(f"color: {tm.color('title_blue')}; font-weight: {title_weight_css()}; font-size: 16px;")
        self._sync_sidebar_height()
        if hasattr(self, "sidebar_model_card"):
            self.sidebar_model_card.setStyleSheet(
                f"QFrame#SidebarModelCard {{ background-color: {tm.color('bg_card')}; "
                f"border: 1px solid {tm.color('border')}; border-radius: 8px; }}"
            )

    def _sync_sidebar_height(self):
        """按侧边栏各条目的实际渲染高度计算总高度，防止首项（AI 对话）被隐式滚动顶出视口。"""
        count = self.sidebar.count()
        if count <= 0:
            self.sidebar.setFixedHeight(56)
            return
        self.sidebar.doItemsLayout()
        total = self.sidebar.frameWidth() * 2 + 12
        for i in range(count):
            row_h = self.sidebar.sizeHintForRow(i)
            # QListWidget::item 有 padding: 10px 8px + margin-bottom: 4px + 14px 字体/图标，
            # 样式尚未完全结算时 sizeHintForRow 可能偏小，给足 56px 保底高度确保永不触发滚动。
            total += max(56, (row_h + 6) if row_h > 0 else 56)
        self.sidebar.setFixedHeight(total)
        sb = self.sidebar.verticalScrollBar()
        if sb is not None:
            sb.setValue(0)

    def _sync_titlebar_theme(self, delay_ms: int = 0):
        """把主窗口原生标题栏同步为 ThemeManager 的当前主题。

        ``delay_ms > 0`` 时延迟执行，用于等待 DWM/qdarktheme 的框架刷新完成。
        取值始终来自 :attr:`ThemeManager.current_theme`（延迟回调里重新读取），
        不使用调用时刻的快照——否则"先换调色板、后更新主题"的时序会让迟到的
        定时器把标题栏刷回旧颜色。
        """
        def _apply():
            tm = getattr(self, 'tm', None)
            if tm is None:  # __init__ 早期的样式事件可能早于 tm 就绪
                return
            apply_native_titlebar_theme(self, tm.current_theme == "dark")

        if delay_ms > 0:
            QTimer.singleShot(delay_ms, _apply)
        else:
            _apply()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.StyleChange):
            # 如果是自动主题，让系统事件触发 ThemeManager 重新判定深浅色并向各组件广播
            if ConfigManager().user_settings.get("theme", "Dark").lower() == "auto":
                self.tm.set_theme("auto")

            # 与 _apply_theme 同源：立即 + 延迟各同步一次，避免迟到的样式事件
            # 用旧主题覆盖刚设好的标题栏。
            self._sync_titlebar_theme()
            self._sync_titlebar_theme(120)

    def clean_old_logs(self):
        """按数量清理日志目录。

        目录必须与 :mod:`src.core.logger` 的写入位置同源。此前用
        ``ThemeManager.get_resource_path()``，在冻结形态下（PyInstaller 的
        ``_MEIPASS``、macOS 的 ``Contents/Resources``）指向的并不是日志实际
        写入目录，于是 ``os.path.exists`` 恒为假，清理在发布版里静默永不生效。
        """
        from src.core import BASE_DIR

        log_dirs = [
            os.path.join(BASE_DIR, "logs"),
            os.path.join(BASE_DIR, "logs", "mcp", "academic"),
            os.path.join(BASE_DIR, "logs", "mcp", "common"),
        ]

        for d in log_dirs:
            if not os.path.isdir(d):
                continue

            logs = []
            for name in os.listdir(d):
                # 轮转产物形如 xxx.log.1，不能只匹配 .log 结尾；
                # 再用 isfile 排除同名子目录（对目录调用 os.remove 必然失败）。
                if ".log" not in name:
                    continue
                full = os.path.join(d, name)
                if not os.path.isfile(full):
                    continue
                try:
                    logs.append((os.path.getmtime(full), full))
                except OSError:
                    continue    # 扫描与排序之间被删除或移动

            if len(logs) <= 30:
                continue

            logs.sort()
            for _mtime, old_log in logs[:-30]:
                try:
                    os.remove(old_log)
                except OSError:
                    pass

    def perform_startup_checks(self):
        return self.check_first_run()

    def show_mandatory_disclaimer(self):
        return self.check_first_run()

    def route_to_chat(self, context_text, prompt_text=""):
        chat_index = 0  # Library Manager 下线后 ChatTool 在侧边栏的索引是 0
        self.sidebar.setCurrentRow(chat_index)  # 切换标签（此时会自动实例化 ChatTool）
        chat_tool = self.tools[chat_index]
        if chat_tool:
            chat_tool.handle_external_send(context_text, prompt_text)

        # 激活并前置主窗口
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def route_dev_test(self, prompt_text, note_text="", attachment_paths=None):
        """Developer-mode AI test: switch to Chat, show a user-visible note
        (NOT sent to the LLM), optionally mount attachments (images and/or
        documents), then send the real prompt to the LLM."""
        chat_index = 0
        self.sidebar.setCurrentRow(chat_index)

        def _send():
            chat_tool = self.tools[chat_index]
            if not chat_tool:
                return
            # 0) 确保 Chat UI 已构建（懒加载，等价于 handle_external_send 的前置调用）
            if hasattr(chat_tool, 'get_ui_widget'):
                chat_tool.get_ui_widget()
            # 1) 展示测试说明（仅给用户看，不进 LLM 历史）
            if note_text and hasattr(chat_tool, 'show_dev_note'):
                chat_tool.show_dev_note(note_text)
            # 2) 挂载附件（走标准 attachments 管线：类型校验 + SVG 栅格化 + 预览条；
            #    非图片文件同样经此入口挂载，与用户手动 Attach 完全同一条链路）
            for p in (attachment_paths or []):
                if p and os.path.exists(p) and hasattr(chat_tool, 'process_attached_files'):
                    chat_tool.process_attached_files([p])
            # 3) 发送真实提示词给 LLM
            if hasattr(chat_tool, 'process_send'):
                chat_tool.process_send(prompt_text)

        # 延迟一帧，确保 ChatTool 完成实例化（绕过 check_unsaved_changes 的异步时序）
        QTimer.singleShot(50, _send)

        self.showNormal()
        self.raise_()
        self.activateWindow()

    def route_dev_conversation(self, note_text, user_text, ai_text, references=None):
        """Developer-mode fake conversation: switch to Chat and inject one user
        bubble + one AI bubble WITHOUT any AI call.

        Unlike ``route_dev_test`` (which sends a real prompt to the LLM), this
        only exercises the rendering / interaction pipeline: identifier
        auto-linking, every internal link route (cite:// text/PDF viewer,
        file:// image / system app, mermaid:// viewer), inline ``[n]``
        citations (hover card + detail panel), advanced Markdown / LaTeX and
        Mermaid cards. Both the Render Preview and the Citation Click-Through
        tests use this entry point. The fake bubbles never enter the chat
        history, so subsequent real turns are not affected.

        :param references: optional citation entries for the injected bubble;
            they are written into the citation popup cache so hovering /
            clicking the ``[n]`` markers works in the demo.
        """
        chat_index = 0
        self.sidebar.setCurrentRow(chat_index)

        def _inject():
            chat_tool = self.tools[chat_index]
            if not chat_tool:
                return
            # 0) 确保 Chat UI 已构建（懒加载，与 route_dev_test 相同前置）
            if hasattr(chat_tool, 'get_ui_widget'):
                chat_tool.get_ui_widget()
            # 1) 展示测试说明（仅给用户看，不进 LLM 历史）
            if note_text and hasattr(chat_tool, 'show_dev_note'):
                chat_tool.show_dev_note(note_text)
            # 2) 注入假对话（不进 history，不触发生成管线）
            if hasattr(chat_tool, 'inject_dev_demo'):
                chat_tool.inject_dev_demo(user_text, ai_text, references=references)
            else:
                logging.getLogger(__name__).warning(
                    "ChatTool.inject_dev_demo missing; render preview skipped.")

        # 延迟一帧，确保 ChatTool 完成实例化（与 route_dev_test 相同时序绕行）
        QTimer.singleShot(50, _inject)

        self.showNormal()
        self.raise_()
        self.activateWindow()

    def route_to_chat_with_mcp(self, context_text, prompt_text, target_tag):
        chat_index = 0
        self.sidebar.setCurrentRow(chat_index)
        chat_tool = self.tools[chat_index]
        if chat_tool:
            chat_tool.handle_external_send_with_mcp(context_text, prompt_text, target_tag)

        self.showNormal()
        self.raise_()
        self.activateWindow()

    def add_tool(self, tool):
        self.tools.append(tool)

    def switch_tool(self, index):
        current_index = self.tool_stack.currentIndex()

        if index == current_index and self.tools[index] is not None:
            self.sidebar.blockSignals(True)
            self.sidebar.setCurrentRow(current_index)
            self.sidebar.blockSignals(False)
            return

        if current_index >= 0 and self.tools[current_index] is not None:
            current_tool = self.tools[current_index]
            if hasattr(current_tool, 'check_unsaved_changes'):

                def proceed_switch():
                    self.sidebar.blockSignals(True)
                    self.sidebar.setCurrentRow(index)
                    self.sidebar.blockSignals(False)
                    self._execute_tool_switch(index)

                import inspect
                sig = inspect.signature(current_tool.check_unsaved_changes)
                if 'proceed_callback' in sig.parameters:
                    can_switch = current_tool.check_unsaved_changes(proceed_callback=proceed_switch)
                else:
                    can_switch = current_tool.check_unsaved_changes()

                if not can_switch:
                    QTimer.singleShot(50, lambda: self._force_revert_sidebar(current_index))
                    return

        self._execute_tool_switch(index)

    def _force_revert_sidebar(self, correct_index):
        """延迟执行的方法：强行将侧边栏焦点拽回正确的索引"""
        self.sidebar.blockSignals(True)
        self.sidebar.setCurrentRow(correct_index)
        self.sidebar.blockSignals(False)

    def _execute_tool_switch(self, index):
        if self.tools[index] is None:
            name, module_path, class_name = self.tool_classes[index]
            tool_instance = _load_tool_class(module_path, class_name)()
            self.tools[index] = tool_instance
            if class_name == "ChatTool":
                if hasattr(tool_instance, "set_shared_model_selector"):
                    tool_instance.set_shared_model_selector(self.sidebar_model_selector)
                try:
                    from src.api.gui_chat_bridge import GuiChatBridge
                    GuiChatBridge.instance().register_chat_tool(tool_instance)
                except Exception as _bridge_err:
                    logging.getLogger("UI.MainWindow").debug("GuiChatBridge register skipped: %s", _bridge_err)

            widget = tool_instance.get_ui_widget()

            old_widget = self.tool_stack.widget(index)
            self.tool_stack.insertWidget(index, widget)
            self.tool_stack.removeWidget(old_widget)
            old_widget.deleteLater()

        self.tool_stack.setCurrentIndex(index)



    def _on_integrity_check_result(self, result):
        to_download = result.get("to_download",[])

        if to_download:
            names = "<br>".join([f"• {repo}" for repo in to_download])
            msg = (
                f"<b>Model Check</b><br><br>"
                f"The system cannot verify the following models:<br>{names}<br><br>"
                f"Please go to <b>Global Settings</b> to verify the path or download them."
            )
            dlg = StandardDialog(self, "System Check", msg)

            dlg.exec()
            self._jump_to_settings()

    def _jump_to_settings(self):
        # 顺序为 Chat(0) / Settings(1) / Logs(2) / About(3)
        self.switch_tool(1)
        self.sidebar.setCurrentRow(1)

    def check_first_run(self):
        if getattr(self, "_welcome_checked", False):
            return False
        self._welcome_checked = True
        cfg = ConfigManager()
        needs_agreement = not cfg.user_settings.get("agreement_accepted", False)
        is_first = bool(cfg.user_settings.get("is_first_run", True))
        if needs_agreement or is_first:
            return self.show_welcome_dialog(mark_seen=True)
        return False

    def show_welcome_dialog(self, *, mark_seen: bool = False) -> bool:
        from PySide6.QtWidgets import QFrame, QSizePolicy

        cfg = ConfigManager()
        tm = ThemeManager()
        requires_agreement = mark_seen and not cfg.user_settings.get("agreement_accepted", False)

        dlg = BaseDialog(self, title=tr("Welcome to Scholar Navis"), width=600, resizable=False)
        dlg.setWindowFlags(dlg.windowFlags() | Qt.WindowStaysOnTopHint)
        dlg.content_layout.setContentsMargins(22, 18, 22, 14)
        dlg.content_layout.setSpacing(10)
        dlg.content_layout.setAlignment(Qt.AlignTop)

        # --- Header ---
        lbl_title = QLabel(tr("Local-First Scientific Research Workbench & Browser Co-Pilot"))
        lbl_title.setWordWrap(True)
        lbl_title.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        lbl_title.setStyleSheet(
            f"font-family: {tm.font_family()}; font-size: 16px; "
            f"font-weight: {title_weight_css()}; color: {tm.color('title_blue')}; "
            f"background: transparent; border: none; padding: 0;"
        )
        dlg.content_layout.addWidget(lbl_title)

        lbl_intro = QLabel(
            tr(
                "Welcome! Scholar Navis combines verifiable literature retrieval, "
                "authoritative biological databases, an authenticated browser extension, "
                "and a standard MCP Server in one local-first workspace."
            )
        )
        lbl_intro.setWordWrap(True)
        lbl_intro.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        lbl_intro.setStyleSheet(
            f"font-family: {tm.font_family()}; font-size: 12.5px; "
            f"color: {tm.color('text_muted')}; background: transparent; border: none; "
            f"padding: 0 0 2px 0;"
        )
        dlg.content_layout.addWidget(lbl_intro)

        def _make_card(title_text: str, accent_role: str, bullets: list) -> QFrame:
            accent_hex = tm.color(accent_role)
            card = QFrame(dlg.content_widget)
            card.setObjectName(f"WelcomeCard_{accent_role}")
            card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
            card.setStyleSheet(
                f"QFrame#WelcomeCard_{accent_role} {{"
                f"  background-color: {tm.color('bg_input')};"
                f"  border: 1px solid {tm.color('border')};"
                f"  border-left: 3px solid {accent_hex};"
                f"  border-radius: 6px;"
                f"}}"
            )
            cl = QVBoxLayout(card)
            cl.setContentsMargins(13, 9, 13, 9)
            cl.setSpacing(4)

            head = QLabel(title_text, card)
            head.setWordWrap(True)
            head.setStyleSheet(
                f"font-family: {tm.font_family()}; font-size: 13px; "
                f"font-weight: {strong_weight_css()}; color: {accent_hex}; "
                f"background: transparent; border: none; padding: 0;"
            )
            cl.addWidget(head)

            body_html = (
                f"<div style='font-family: {tm.font_family()}; font-size: 12px; "
                f"color: {tm.color('text_muted')}; line-height: 1.45;'>"
                + "<br>".join(bullets)
                + "</div>"
            )
            body = QLabel(body_html, card)
            body.setTextFormat(Qt.RichText)
            body.setWordWrap(True)
            body.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            body.setStyleSheet("background: transparent; border: none; padding: 0;")
            cl.addWidget(body)
            return card

        text_main_hex = tm.color("text_main")
        dlg.content_layout.addWidget(
            _make_card(
                tr("Core Capabilities"),
                "accent",
                [
                    f"• <b style='color:{text_main_hex};'>{tr('OA & Non-OA Full-Text + Evidence Gate:')}</b> "
                    f"{tr('6-source literature search with same-turn institutional PDF/page handoff and character-for-character verbatim citation verification.')}",
                    f"• <b style='color:{text_main_hex};'>{tr('Authenticated Browser Co-Pilot & 25 Bio Tools:')}</b> "
                    f"{tr('Guide complex bio-database forms, capture cookie-protected tables/datasets into your workspace, and query NCBI + 13 life-science databases natively.')}",
                    f"• <b style='color:{text_main_hex};'>{tr('Built-In Python Sandbox & Standard MCP Server:')}</b> "
                    f"{tr('Analyze data and render inline matplotlib PNG/SVG figures out of the box, or expose your tools and local PDF library to Claude Code / Cursor / Antigravity via MCP.')}",
                ],
            )
        )

        dlg.content_layout.addWidget(
            _make_card(
                tr("Important AI Usage Disclaimer"),
                "danger",
                [
                    f"• <b style='color:{text_main_hex};'>{tr('Accuracy & Hallucinations:')}</b> "
                    f"{tr('AI-generated content may contain inaccuracies or hallucinations, even with authoritative database tools and verbatim evidence verification.')}",
                    f"• <b style='color:{text_main_hex};'>{tr('Mandatory Verification:')}</b> "
                    f"{tr('Users must manually verify all information via the provided citations and source links.')}",
                    f"• <b style='color:{text_main_hex};'>{tr('Responsibility:')}</b> "
                    f"{tr('Developers are not liable for any research errors or academic misconduct resulting from the use of this software.')}",
                ],
            )
        )

        dlg.content_layout.addWidget(
            _make_card(
                tr("Quick Setup & Free API Keys"),
                "success",
                [
                    f"• {tr('Ensure network access for your configured LLM provider and academic APIs, and verify you downloaded Scholar Navis from the official source.')}",
                    f"• {tr('NCBI PubMed, OpenAlex, and Semantic Scholar work without API keys under strict rate limits — configuring free API keys in Global Settings is strongly recommended.')}",
                    f"• {tr('In Global Settings you can also connect the Chrome/Edge Web Guide extension and copy one-click Stdio / HTTP MCP Server configs.')}",
                ],
            )
        )

        lbl_note = QLabel(
            tr(
                "Accepting these terms is required to use the software. "
                "Please proceed to Global Settings to configure your AI models and API keys."
            )
        )
        lbl_note.setWordWrap(True)
        lbl_note.setAlignment(Qt.AlignCenter)
        lbl_note.setStyleSheet(
            f"font-family: {tm.font_family()}; font-size: 12px; "
            f"font-weight: {strong_weight_css()}; color: {tm.color('accent')}; "
            f"background: transparent; border: none; padding: 2px 0 0 0;"
        )
        dlg.content_layout.addWidget(lbl_note)

        # 复用 BaseDialog 原生底部栏，去掉上下漂浮空白
        dlg.add_button(
            tr("Reject and Exit") if requires_agreement else tr("Close"),
            dlg.reject,
        )
        dlg.add_button(
            tr("Accept & Go to Settings") if requires_agreement else tr("Acknowledge & Go to Settings"),
            dlg.accept,
            is_primary=True,
        )

        if dlg.exec():
            if mark_seen:
                cfg.user_settings.update({
                    "agreement_accepted": True,
                    "is_first_run": False,
                })
                cfg.save_settings()
            self._jump_to_settings()
            return True
        if requires_agreement:
            QApplication.quit()
            sys.exit(0)
        return False
