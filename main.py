import os
import multiprocessing
import sys
import time
import traceback

# Worker mode for frozen builds: run a sandboxed Python script without loading Qt.
if len(sys.argv) >= 3 and sys.argv[1] == "--run-python-sandbox":
    import runpy

    _script_path = sys.argv[2]
    _cwd = os.getcwd()
    if _cwd and _cwd not in sys.path:
        sys.path.insert(0, _cwd)
    sys.argv = sys.argv[2:]
    runpy.run_path(_script_path, run_name="__main__")
    sys.exit(0)

# Headless standard MCP Server (stdio JSON-RPC 2.0 for Claude Code / Cursor / Antigravity).
# Runs without loading Qt or acquiring the GUI single-instance lock.
# Supports both source runs (python main.py --mcp-server) and PyInstaller frozen bundles
# (ScholarNavis.exe --mcp-server / Scholar Navis --mcp-server).
if len(sys.argv) >= 2 and sys.argv[1] == "--mcp-server":
    multiprocessing.freeze_support()
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    from src.api.mcp_server import run_stdio_server

    run_stdio_server()
    sys.exit(0)

# 冻结产物里 LiteLLM 的远程 cost map 可能在导入期卡住 10s+（网络/SSL 握手）。
# 强制使用随包携带的本地 backup，之后由后台任务拉官方表并合并，启动不被网络阻塞。
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

# Qt 运行库预检必须发生在**任何 PySide6 导入之前**。Linux 上缺 X11/xkbcommon 等
# 系统库时，import 抛出的原始 ImportError 无法指导用户修复；本模块把它整理成
# 可照做的安装指引，并按运行环境注入 Chromium（QtWebEngine）启动参数。
from src.core.platform_env import (
    app_root, configure_qt_environment, format_qt_import_error,
    gui_display_available, is_elevated, is_shared_library_error, is_windows,
    log_environment, maybe_relaunch_for_webengine, maybe_relaunch_in_fhs,
    no_display_message, shared_library_hint,
)

configure_qt_environment()

try:
    from PySide6.QtCore import Qt, QThread, Signal, QObject, QTimer, Slot, QCoreApplication
    from PySide6.QtGui import QIcon
    from PySide6.QtSvgWidgets import QSvgWidget
    from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel, QProgressBar, QApplication, QMessageBox
    from src.core.logger import setup_logger
    from src.core.core_task import TaskManager, TaskMode, wait_for_running_tasks
    from src.core.i18n import tr
except ImportError as e:
    # NixOS：PyPI 的 PySide6 依赖标准路径下的系统库，先用 steam-run 自动接管；
    # 接管成功时进程已被替换，下面不会执行。
    if maybe_relaunch_in_fhs(e):
        sys.exit(0)
    # 退出码 3：环境不满足（区别于业务异常退出码 1）
    print(format_qt_import_error(e), file=sys.stderr)
    sys.exit(3)

BASE_DIR = app_root()

os.environ["ANONYMIZED_TELEMETRY"] = "False"
os.environ["SCARF_NO_ANALYTICS"] = "true"
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"

#: 启动模式：API 模式只跑 HTTP 服务，不需要图形运行库，也不该被 FHS 接管打断。
#: **唯一定义处**（下面多个分支都据此分流）。
IS_API_MODE = len(sys.argv) > 1 and sys.argv[1] == "--api-server"

# 基础 Qt 可用 ≠ 内置查看器可用：QtWebEngine（Mermaid / PDF）另需 libnss3、libasound
# 等系统库。NixOS 上若不在此刻接管运行环境，症状会推迟到用户第一次点开图 / PDF 时
# 才出现——那时进程已在运行，只能退化为"提示不可用\"。故在此尽早判定。
if not IS_API_MODE and maybe_relaunch_for_webengine():
    sys.exit(0)


def global_exception_handler(exc_type, exc_value, exc_traceback):
    """拦截全局未捕获异常并弹窗显示"""
    # 忽略键盘中断
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_value, exc_traceback)
        return

    tb_str = "".join(traceback.format_exception(exc_type, exc_value, exc_traceback))

    if 'global_logger' in globals():
        try:
            global_logger.error(f"Uncaught Exception:\n{tb_str}")
            # 写盘是异步的，退出前必须排空队列，否则这条 traceback 会随进程消失
            from src.core.logger import flush_logs
            flush_logs()
        except Exception as e:
            # 崩溃处理器内日志失败时降级输出到 stderr
            print(f"CRITICAL: Failed to log uncaught exception: {e}", file=sys.stderr)

    # 崩溃兜底：本处理器最终会 sys.exit(1)，之后再也没有保存机会，故先把"上一次对话"
    # 落盘（含流式进行中的半条）再弹窗。钩子本身失败不影响崩溃处理流程。
    try:
        from src.core.chat_session import flush_hooks
        flush_hooks()
    except Exception as e:
        print(f"CRITICAL: Failed to flush chat session snapshot: {e}", file=sys.stderr)

    try:
        # 检查是否为 API 模式（非 GUI），如果是则只打印终端
        app = QCoreApplication.instance()
        if app and not isinstance(app, QApplication):
            print(f"CRITICAL ERROR (API Mode): {exc_value}\n{tb_str}", file=sys.stderr)
            sys.exit(1)

        # 确保存在 QApplication 以便弹窗
        if not app:
            app = QApplication(sys.argv)

        msg = QMessageBox()
        msg.setIcon(QMessageBox.Critical)
        msg.setWindowTitle("Application Crash")
        msg.setText("Scholar Navis encountered a fatal error and must close.")

        # 针对动态库缺失的专门提示（Windows 为 DLL，Linux 为 .so，macOS 为 dyld）
        if is_shared_library_error(exc_value):
            msg.setInformativeText(
                f"{shared_library_hint(exc_value)}\n\nError: {exc_value}")
        else:
            msg.setInformativeText(str(exc_value))

        msg.setDetailedText(tb_str)
        msg.exec()
    except Exception as e:
        # 崩溃弹窗失败时记录原因并回退到系统默认处理器
        print(f"CRITICAL: Crash dialog failed: {e}", file=sys.stderr)
        sys.__excepthook__(exc_type, exc_value, exc_traceback)

    sys.exit(1)


sys.excepthook = global_exception_handler



class StartupWorker(QThread):
    sig_progress = Signal(int, str)
    sig_finished = Signal()
    sig_error = Signal(str, str)
    # 硬件预热任务必须由主线程发起：TaskManager 内部使用 QTimer，在工作线程里
    # start_task 会触发 "QObject::startTimer: Timers cannot be started from
    # another thread"，定时器不启动则任务结果无法回传。

    def __init__(self, logger):
        super().__init__()
        self.logger = logger

    def run(self):
        # 分阶段耗时进日志：启动变慢时能一眼看出卡在哪一步（否则只能看到
        # 相邻日志间的时间差，无从判断是导入、配置还是网络）。
        phase = "startup"
        phase_started = time.perf_counter()

        def phase_done(next_phase: str):
            nonlocal phase, phase_started
            now = time.perf_counter()
            self.logger.info(f"[startup] {phase}: {now - phase_started:.3f}s -> {next_phase}")
            phase, phase_started = next_phase, now

        try:
            self.sig_progress.emit(5, tr("Initializing engine..."))
            time.sleep(0.1)
            phase_done("model registry import")

            phase_done("config/network import")

            self.sig_progress.emit(7, tr("Loading user settings..."))
            time.sleep(0.1)
            from src.core.network_worker import setup_global_network_env
            from src.core.config_manager import ConfigManager
            from src.core.theme_manager import ThemeManager

            self.sig_progress.emit(10, tr("Loading system configuration & network profiles..."))
            time.sleep(0.1)
            cfg_mgr = ConfigManager()
            _ = cfg_mgr.user_settings
            setup_global_network_env()
            phase_done("workspace gc")

            self.sig_progress.emit(25, tr("Preparing the workspace..."))
            time.sleep(0.1)
            # 过期内容清理：策略与实现见 src/core/workspace_gc.py；后台线程执行，
            # 内部按间隔节流，不参与启动耗时。
            from src.core.workspace_gc import run_in_background
            run_in_background(self.logger)
            phase_done("theme assets")

            self.sig_progress.emit(40, tr("Mounting theme cache and UI assets..."))
            time.sleep(0.1)
            tm = ThemeManager()
            _ = tm.color('bg_main')
            phase_done("mcp metadata")

            self.sig_progress.emit(60, tr("Loading MCP Subsystem metadata..."))
            time.sleep(0.1)
            cfg_mgr.load_mcp_servers()
            phase_done("UI/ML import")

            self.sig_progress.emit(80, tr("Pre-loading UI components & ML libraries..."))
            time.sleep(0.1)
            from src.ui.main_window import MainWindow
            from src.core.mcp_manager import MCPManager
            phase_done("model metadata")

            # LiteLLM 官方模型表可能更新（GPT-6/新 DeepSeek 等）。缓存 7 天有效；
            # 启动页明确显示正在更新，最多等 2 秒，慢的话转后台继续，不卡启动。
            self.sig_progress.emit(86, tr("Updating LiteLLM model metadata..."))
            import threading
            from src.core.token_estimator import ensure_litellm_model_map_fresh

            refresh_result = {}

            def _refresh_model_metadata():
                try:
                    refresh_result["count"] = ensure_litellm_model_map_fresh()
                    if refresh_result.get("count"):
                        from src.core.signals import GlobalSignals
                        GlobalSignals().model_metadata_changed.emit()
                except Exception as e:
                    self.logger.debug("LiteLLM model metadata refresh skipped: %s", e)

            refresh_thread = threading.Thread(
                target=_refresh_model_metadata, daemon=True,
                name="litellm-model-map")
            refresh_thread.start()
            wait_deadline = time.time() + 2.0
            while refresh_thread.is_alive() and time.time() < wait_deadline:
                time.sleep(0.05)
            if refresh_thread.is_alive():
                self.sig_progress.emit(
                    92, tr("Model metadata is still updating in the background..."))
            elif refresh_result.get("count"):
                self.sig_progress.emit(92, tr("Model metadata updated."))
            else:
                self.sig_progress.emit(92, tr("Model metadata is up to date."))
            phase_done("ready")

            self.sig_progress.emit(100, tr("Ready. Building workspace..."))
            time.sleep(0.1)
            self.sig_finished.emit()

        except Exception as e:
            tb_str = traceback.format_exc()
            self.logger.error(f"Startup error: {e}\n{tb_str}")
            self.sig_error.emit(str(e), tb_str)


class SplashScreen(QWidget):
    """Elegant academic startup screen fully integrated with ThemeManager"""

    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.SplashScreen)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(500, 280)

        tm = ThemeManager()

        ico_path = ThemeManager.get_resource_path("Assets", "icon.ico")
        png_path = ThemeManager.get_resource_path("Assets", "icon.png")
        if is_windows() and os.path.exists(ico_path):
            self.setWindowIcon(QIcon(ico_path))
        else:
            self.setWindowIcon(QIcon(png_path))

        bg_color = tm.color("bg_main")
        bg_card = tm.color("bg_card")
        text_main = tm.color("title_blue")
        text_sub = tm.color("text_muted")
        border_color = tm.color("border")
        accent = tm.color("accent")
        font_family = tm.font_family()

        container = QWidget(self)
        container.setFixedSize(480, 260)
        container.move(10, 10)
        container.setStyleSheet(f"""
            QWidget {{ background-color: {bg_card}; border-radius: 12px; border: 1px solid {border_color}; font-family: {font_family}; }}
        """)

        layout = QVBoxLayout(container)
        layout.setContentsMargins(30, 30, 30, 30)

        self.logo = QSvgWidget(ThemeManager.get_resource_path("Assets", "ico.svg"))
        self.logo.setFixedSize(64, 64)
        layout.addWidget(self.logo, alignment=Qt.AlignCenter)

        self.title = QLabel("Scholar Navis")
        self.title.setStyleSheet(
            f"color: {text_main}; font-size: 26px; font-weight: bold; border: none; letter-spacing: 1px;")
        self.title.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.title)

        self.subtitle = QLabel(tr("AI-Powered Research Assistant"))
        self.subtitle.setStyleSheet(f"color: {text_sub}; font-size: 14px; border: none; font-style: italic;")
        self.subtitle.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.subtitle)

        layout.addStretch()

        self.lbl_status = QLabel(tr("Initializing engine..."))
        self.lbl_status.setStyleSheet(f"color: {text_sub}; font-size: 12px; border: none;")
        self.lbl_status.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.lbl_status)

        self.progress = QProgressBar()
        self.progress.setFixedHeight(4)
        self.progress.setTextVisible(False)
        self.progress.setStyleSheet(f"""
            QProgressBar {{ background-color: {bg_color}; border: none; border-radius: 2px; }}
            QProgressBar::chunk {{ background-color: {accent}; border-radius: 2px; }}
        """)
        layout.addWidget(self.progress)


class AppController(QObject):
    def __init__(self, logger):
        super().__init__()
        self.logger = logger

        from src.core.config_manager import ConfigManager
        from src.core.theme_manager import ThemeManager

        cfg = ConfigManager().user_settings
        theme_setting = cfg.get("theme", "Dark").lower()
        # 统一入口：基础样式(Fusion) + qdarktheme 样式表 + 同源调色板
        ThemeManager().apply_application_theme(theme_setting)

        self.splash = SplashScreen()
        self.splash.show()
        QApplication.processEvents()

        self.logger.info("System Launching.")

        # 信号单例必须在主线程创建：启动刷新线程完成时会 emit
        # model_metadata_changed，若单例在后台线程首次创建，QObject 线程亲和性
        # 会落到后台线程，后续 UI 连接行为不稳定。
        from src.core.signals import GlobalSignals
        GlobalSignals()

        self.worker = StartupWorker(self.logger)
        self.worker.sig_progress.connect(self.update_splash)
        self.worker.sig_finished.connect(self.on_startup_finished)
        self.worker.sig_error.connect(self.on_startup_error)  # 绑定错误信号
        self.worker.start()

    @Slot(int, str)
    def update_splash(self, val, msg):
        self.splash.progress.setValue(val)
        self.splash.lbl_status.setText(msg)

    @Slot()
    def on_startup_finished(self):
        self.splash.progress.setValue(100)
        self.splash.lbl_status.setText(tr("Ready. Initializing workspace..."))
        QApplication.processEvents()
        QTimer.singleShot(50, self._build_and_show_main_window)

    @Slot(str, str)
    def on_startup_error(self, err_msg, tb_str):
        """处理启动线程中的异常错误"""
        self.splash.hide()
        msg = QMessageBox()
        msg.setIcon(QMessageBox.Critical)
        msg.setWindowTitle("Startup Error")

        if is_shared_library_error(err_msg):
            msg.setText("A required system library is missing.")
            msg.setInformativeText(f"{shared_library_hint(err_msg)}\n\n{err_msg}")
        else:
            msg.setText("Application failed to initialize.")
            msg.setInformativeText(err_msg)
        msg.setDetailedText(tb_str)
        msg.exec()
        sys.exit(1)

    def _build_and_show_main_window(self):
        # 这里的异常会被全局钩子 global_exception_handler 自动接管
        from src.ui.main_window import MainWindow
        from src.core.mcp_manager import MCPManager

        self.main_window = MainWindow()
        self.worker.deleteLater()

        self.main_window.show()
        self.main_window.raise_()
        self.main_window.activateWindow()

        self.splash.close()

        # 首次启动欢迎与免责声明统一由 MainWindow.__init__ 的 perform_startup_checks
        # 单一入口触发（内含 _welcome_checked 防重入），此处不再重复调度。
        QTimer.singleShot(450, self._start_embedded_api_server)
        QTimer.singleShot(1500, lambda: MCPManager.get_instance().bootstrap_servers())

    def _start_embedded_api_server(self):
        from src.core.config_manager import ConfigManager
        if not ConfigManager().user_settings.get("api_server_auto_start", True):
            return
        try:
            from src.api.api_server import start_server_in_background
            start_server_in_background()
        except Exception as e:
            self.logger.warning(f"Embedded API bridge failed to start: {e}")


if __name__ == "__main__":

    multiprocessing.freeze_support()

    try:
        multiprocessing.set_start_method('spawn', force=True)
    except RuntimeError:
        pass

    # 1. 启动模式见模块顶部的 IS_API_MODE（唯一定义处）

    # 2. 图形会话预检（仅 GUI 模式）：无 X11/Wayland 会话时给出可操作提示，
    #    而不是让 Qt 以原生错误码中断在用户读不到的位置（SSH、纯终端、容器）。
    has_display = gui_display_available()
    if not IS_API_MODE and not has_display:
        print(no_display_message(), file=sys.stderr)
        sys.exit(3)

    def _fatal_message(title, text, detail=""):
        """致命提示：可用界面则弹窗，否则写 stderr（API 模式/无显示会话）。"""
        print(f"{title}: {text}" + (f"\n{detail}" if detail else ""), file=sys.stderr)
        if IS_API_MODE or not has_display:
            return
        try:
            QApplication.instance() or QApplication(sys.argv)
            box = QMessageBox()
            box.setIcon(QMessageBox.Critical)
            box.setWindowTitle(title)
            box.setText(text)
            if detail:
                box.setInformativeText(detail)
            box.setStandardButtons(QMessageBox.Ok)
            box.exec()
        except Exception as e:
            print(f"CRITICAL: failed to display message box: {e}", file=sys.stderr)

    # 3. 提权检测（Windows 的 IsUserAnAdmin 与 POSIX 的 geteuid 差异由
    #    platform_env.is_elevated 统一处理，探测失败按"未提权"放行）
    if is_elevated():
        _fatal_message(
            "Security Alert: Elevated Privileges",
            "Scholar Navis cannot be run with Administrator / Root privileges.",
            "For security reasons and to prevent sandbox escapes, "
            "please restart the application as a standard user.")
        sys.exit(1)

    # 4. 统一在最开始创建 Qt 应用实例
    app = QCoreApplication(sys.argv) if IS_API_MODE else QApplication(sys.argv)

    # 退出前请求取消并等待仍在运行的任务线程：否则解释器清理模块全局时会回收
    # 仍在运行的 QThread，Qt 打印
    # "QThread: Destroyed while thread '' is still running"（有总时限，不阻塞退出）。
    # 退出顺序：先同步落盘"上一次对话"（毫秒级），再等待运行中的后台任务收尾。
    # closeEvent 已覆盖正常关闭；这里兜住其它不经过它的退出路径。
    from src.core.chat_session import flush_hooks as flush_session_hooks
    from src.core.logger import flush_logs
    app.aboutToQuit.connect(flush_session_hooks)
    app.aboutToQuit.connect(lambda: wait_for_running_tasks(1500))
    # 日志写盘是异步的，最后一步排空队列（atexit 是兜底，这里能更早拿到结果）
    app.aboutToQuit.connect(flush_logs)

    from PySide6.QtNetwork import QLocalServer, QLocalSocket

    # 5. 全局单例锁检测
    unique_server_name = "ScholarNavis_SingleInstance_Lock"
    socket = QLocalSocket()
    socket.connectToServer(unique_server_name)

    if socket.waitForConnected(500):
        if IS_API_MODE:
            print("Initialization Failed: Scholar Navis (GUI or API) is currently executing.")
        else:
            msg_box = QMessageBox()
            msg_box.setIcon(QMessageBox.Warning)
            msg_box.setWindowTitle("Execution Alert")
            msg_box.setText("Scholar Navis is currently executing.")
            msg_box.setInformativeText(
                "The application (GUI or API) is already operating in the background. Concurrent instantiation is prohibited.")
            msg_box.setStandardButtons(QMessageBox.Ok)
            msg_box.exec()
        sys.exit(0)

    # 6. 当前无其他实例，抢占互斥锁
    local_server = QLocalServer()
    QLocalServer.removeServer(unique_server_name)
    local_server.listen(unique_server_name)

    # 7. 根据模式进入相应的启动流程
    if IS_API_MODE:
        os.environ["SCARF_NO_ANALYTICS"] = "true"


        global_logger = setup_logger()
        log_environment()

        from src.core.config_manager import ConfigManager
        from src.core.network_worker import setup_global_network_env
        from src.core.mcp_manager import MCPManager

        ConfigManager()
        setup_global_network_env()

        # 过期内容清理与 GUI 模式共用同一份策略（见 src/core/workspace_gc.py），
        # 否则"只用 API"的机器上工作区永远不收缩。后台线程，不阻塞监听。
        from src.core.workspace_gc import run_in_background
        run_in_background(global_logger)

        # 与 GUI 启动页共用同一条刷新链：缓存过期时后台拉官方模型表（走用户在
        # 设置里选的代理），失败或超时只记日志，本地表保持不变，不影响监听与请求。
        import threading
        from src.core.token_estimator import ensure_litellm_model_map_fresh
        threading.Thread(
            target=ensure_litellm_model_map_fresh, daemon=True,
            name="litellm-model-map").start()

        global_logger.info("Bootstrapping MCP Servers for API mode...")
        MCPManager.get_instance().bootstrap_servers(force_all=True)

        from src.api.api_server import run_server

        run_server()
        sys.exit(0)

    else:
        import ctypes
        from src.core.logger import setup_logger

        if is_windows():
            try:
                myappid = ctypes.c_wchar_p("scholar.navis.app")
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(myappid)
            except (OSError, AttributeError):
                pass

        global_logger = setup_logger()
        log_environment()

        from src.core.theme_manager import ThemeManager
        from src.core.config_manager import ConfigManager

        tm = ThemeManager()
        global_icon = tm.get_app_icon()
        app.setWindowIcon(global_icon)

        app.processEvents()

        saved_theme = ConfigManager().user_settings.get("theme", "dark").lower()
        tm.apply_application_theme(saved_theme)

        controller = AppController(global_logger)
        controller.splash.setWindowIcon(global_icon)

        sys.exit(app.exec())
