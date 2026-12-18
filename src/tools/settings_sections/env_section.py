"""Settings UI mixin: R env, network, system, credentials and API server sections.

拆分自 src/tools/settings_tool.py。所有方法运行于共享的 SettingsTool 实例上，
通过 `self` 访问其状态（config / layout / 各输入控件）。
"""

import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QFormLayout, QHBoxLayout, QLineEdit,
                               QLabel, QPushButton, QGroupBox, QSizePolicy, QVBoxLayout)

from src.core.i18n import AUTO, LANGUAGE_NATIVE_NAMES, tr
from src.core.platform_env import is_windows
from src.core.theme_manager import ThemeManager, strong_weight_css
from src.ui.components.HoverRevealLineEdit import HoverRevealLineEdit
from src.ui.components.combo import BaseComboBox
from src.ui.components.package_list_widget import PackageListWidget

logger = logging.getLogger("Settings.EnvSection")


class EnvSectionMixin:
    """环境、网络、系统与凭据相关的设置区块。"""

    # ---------- R environment ----------
    def init_r_environment_section(self):
        """Detect and configure the R runtime (used by the visualization engine)."""
        from src.core.r_engine import get_r_engine, R_DOWNLOAD_URL

        self.group_r = QGroupBox(tr("R Environment (Visualization)"))
        self.group_r.setObjectName("group_r")
        layout = QVBoxLayout(self.group_r)

        # Status label
        self.lbl_r_status = QLabel(tr("Detecting R environment..."))
        self.lbl_r_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_r_status.setTextFormat(Qt.RichText)
        self.lbl_r_status.setWordWrap(True)
        layout.addWidget(self.lbl_r_status)

        # Path selection row
        path_layout = QHBoxLayout()
        self.edit_r_path = QLineEdit()
        if is_windows():
            self.edit_r_path.setPlaceholderText(
                tr("Rscript path, e.g. C:\\Program Files\\R\\R-4.3.1\\bin\\Rscript.exe"))
        else:
            self.edit_r_path.setPlaceholderText(
                tr("Rscript path, e.g. /usr/bin/Rscript (leave empty to auto-detect from PATH)"))
        self.edit_r_path.textChanged.connect(self._on_r_path_edited)
        path_layout.addWidget(self.edit_r_path, stretch=1)

        self.btn_r_browse = QPushButton(tr("Browse..."))
        self.btn_r_browse.clicked.connect(self._on_browse_r_path)
        path_layout.addWidget(self.btn_r_browse)
        layout.addLayout(path_layout)

        # 统一的可折叠/可筛选 R 包列表（显示全部已安装包及版本号）
        self.pkg_list_r = PackageListWidget(
            self.group_r,
            title=tr("Installed R packages:"),
            empty_text=tr("No R packages detected"),
        )
        layout.addWidget(self.pkg_list_r)

        # 环境维护动作：把缺的包装进私有库，或在没有可用 R 时拉一个独立运行时。
        # 两者都以模态弹窗显示 R 的逐行输出，完成后再刷新本区块的状态。
        action_layout = QHBoxLayout()
        self.btn_r_recheck = QPushButton(tr("Refresh"))
        self.btn_r_recheck.clicked.connect(lambda: self._refresh_r_status(force_refresh=True))
        action_layout.addWidget(self.btn_r_recheck)
        action_layout.addStretch()
        layout.addLayout(action_layout)

        self.layout.addWidget(self.group_r)
        self._refresh_r_status()

    def _refresh_r_status(self, *, force_refresh: bool = False):
        """Re-detect R and refresh the status display."""
        if not hasattr(self, 'lbl_r_status'):
            return
        from src.core.plot_engine import ALLOWED_R_PACKAGES
        from src.core.r_engine import get_r_engine, R_DOWNLOAD_URL

        tm = ThemeManager()
        engine = get_r_engine()
        if force_refresh:
            engine.invalidate_packages()
        # Prefer the user-typed path; otherwise fall back to the configured path.
        custom = ""
        if hasattr(self, 'edit_r_path'):
            custom = self.edit_r_path.text().strip()
        if not custom:
            custom = self.config.get_r_path()
            if custom and hasattr(self, 'edit_r_path'):
                self.edit_r_path.setText(custom)
        engine.set_custom_path(custom or None)

        info = engine.detect()
        installed_r_pkgs = []
        if info.get("available"):
            status_color = tm.color("success")
            status_text = tr("R detected")
            detail = (
                f"<b>{tr('Rscript:')}</b> {info.get('executable', '')}<br>"
                f"<b>{tr('Version:')}</b> R {info.get('version', tr('Unknown'))}"
            )
            detail += self._r_packages_html(engine)
            try:
                installed_r_pkgs = engine.list_installed_packages()
            except Exception as exc:
                logger.debug("Listing installed R packages skipped: %s", exc)
        else:
            status_color = tm.color("warning")
            status_text = tr("R not detected")
            # 下载链接以占位符注入，避免把 URL 混进翻译键
            detail = tr(
                "Visualization requires R.<br>"
                "Download and install it from <a href='{url}'>{url}</a>, "
                "then specify the Rscript path above or add it to PATH."
            ).format(url=R_DOWNLOAD_URL)

        html = (
            f"<div style='font-size:13px; line-height:1.6;'>"
            f"<b>{tr('Status:')}</b> <span style='color:{status_color};'>{status_text}</span><br>"
            f"{detail}</div>"
        )
        self.lbl_r_status.setText(html)
        if hasattr(self, "pkg_list_r"):
            self.pkg_list_r.set_packages(installed_r_pkgs, highlight=ALLOWED_R_PACKAGES)
        # Fill the placeholder with the detected path (only if not user-set).
        if info.get("available") and not self.edit_r_path.text().strip():
            self.edit_r_path.setPlaceholderText(info.get("executable", ""))
        self._update_r_actions(info)

    def _on_r_path_edited(self, _text):
        from src.core.r_engine import get_r_engine
        get_r_engine().set_custom_path(_text.strip() or None)
        self.config.set_r_path(_text.strip() or "")
        self._refresh_r_status()

    def _r_packages_html(self, engine) -> str:
        """检查 R 绘图包并生成状态片段（缺失即给出平台相关的安装指引）。

        检查范围是 :data:`src.core.plot_engine.ALLOWED_R_PACKAGES`——即引擎可能
        用到的**全部**包，而不是只查核心包：箱线图 / 小提琴图需要 ggpubr、
        相关图需要 ggcorrplot，只查核心包会让这些缺失等到出图时才暴露。
        指引统一由 :func:`src.core.r_engine.package_install_guidance` 生成，
        避免在 UI 里写死一条在部分平台走不通的命令。
        """
        from src.core import r_env
        from src.core.plot_engine import ALLOWED_R_PACKAGES

        tm = ThemeManager()
        try:
            status = engine.check_packages(ALLOWED_R_PACKAGES)
        except Exception as e:
            logger.warning(f"R package check skipped: {e}")
            return ""

        missing = [p for p in ALLOWED_R_PACKAGES if not status.get(p)]
        self._r_missing = missing

        private_lib = r_env.library_dir()
        count = len(r_env.installed_packages())
        size_mb = r_env.environment_size_bytes() / 1048576.0
        parts = [
            f"<br><b>{tr('Private library:')}</b> <code>{private_lib}</code>"
            f" <span style='color:{tm.color('text_muted')};'>"
            f"({count} {tr('packages')}, {size_mb:.1f} MB)</span>"
        ]

        try:
            from src.core.r_runtime import private_rscript, runtime_ready

            if runtime_ready():
                parts.append(f"<b>{tr('Private runtime:')}</b> "
                             f"<code>{private_rscript()}</code>")
        except Exception as e:
            logger.debug(f"Private runtime info unavailable: {e}")

        if not missing:
            parts.append(f"<b>{tr('R packages:')}</b> "
                         f"<span style='color:{tm.color('success')};'>"
                         f"{tr('all required packages available')}</span>")
            return "<br>".join(parts)

        from src.core.r_engine import package_install_guidance

        # 指引是纯文本：缩进行表示要在终端执行的命令，渲染时用等宽字体。
        guidance_html = "<br>".join(
            f"<code>{line.strip()}</code>" if line.startswith("  ") else line
            for line in package_install_guidance(missing).splitlines()
            if line.strip()
        )
        parts.append(f"<b>{tr('R packages missing:')}</b> "
                     f"<span style='color:{tm.color('warning')};'>{', '.join(missing)}</span>")
        parts.append(guidance_html)
        return "<br>".join(parts)

    def _update_r_actions(self, info):
        """已移除运行时下载与装包按钮，保留空实现兼容旧调用。"""
        return

    def _on_r_install_packages(self):
        self._open_r_env_dialog("packages")

    def _on_r_setup_runtime(self):
        self._open_r_env_dialog("runtime")

    def _open_r_env_dialog(self, action: str):
        """打开 R 环境弹窗；弹窗内跑任务，结束后刷新状态并提示结果。"""
        from src.core.plot_engine import ALLOWED_R_PACKAGES
        from src.ui.components.dialogs.r_env_dialogs import REnvSetupDialog

        dialog = REnvSetupDialog(self.widget, action=action,
                                 packages=list(ALLOWED_R_PACKAGES))
        # 持有引用：模态对话框在 exec() 前不能只靠局部变量存活。
        self._r_env_dialog = dialog
        dialog.sig_finished.connect(self._on_r_env_finished)
        logger.info(f"Opening R environment dialog for action={action}")
        dialog.exec()
        self._r_env_dialog = None

    def _on_r_env_finished(self, payload: dict):
        """任务结束后刷新状态，并把结论以提示条告知用户。"""
        payload = payload or {}
        summary = str(payload.get("summary") or "")
        logger.info(f"R environment task finished: ok={payload.get('ok')} {summary}")
        self._refresh_r_status()
        if not summary:
            return
        try:
            from src.ui.components.toast import ToastManager

            ToastManager().show(summary, "success" if payload.get("ok") else "warning")
        except Exception as e:  # 提示条不可用不应影响状态刷新
            logger.debug(f"Could not notify R environment result: {e}")

    def _on_browse_r_path(self):
        from src.ui.components.file_dialogs import open_file_name

        # 过滤器按平台给首选项：Windows 的可执行文件是 *.exe，POSIX 上
        # Rscript 无扩展名（旧的 *.exe 优先过滤在 Linux 上会让用户以为选不中）。
        if is_windows():
            filters = "Rscript executable (*.exe);;All Files (*)"
        else:
            filters = "Rscript executable (Rscript);;All Files (*)"

        path, _ = open_file_name(
            self.widget, tr("Select Rscript executable"), "", filters)
        if path:
            self.edit_r_path.setText(path)

    # ---------- Python environment (workspace analysis sandbox) ----------
    def init_python_environment_section(self):
        """Detect and configure the Python 3 interpreter used by ``run_workspace_python``."""
        self.group_python = QGroupBox(tr("Python Environment (Data Analysis)"))
        self.group_python.setObjectName("group_python")
        layout = QVBoxLayout(self.group_python)

        self.lbl_python_status = QLabel(tr("Detecting Python environment..."))
        self.lbl_python_status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_python_status.setTextFormat(Qt.RichText)
        self.lbl_python_status.setWordWrap(True)
        layout.addWidget(self.lbl_python_status)

        path_layout = QHBoxLayout()
        self.edit_python_path = QLineEdit()
        if is_windows():
            self.edit_python_path.setPlaceholderText(
                tr("Python path, e.g. C:\\Users\\you\\miniconda3\\python.exe (leave empty to auto-detect)"))
        else:
            self.edit_python_path.setPlaceholderText(
                tr("Python path, e.g. /usr/bin/python3 or ~/miniconda3/bin/python (leave empty to auto-detect)"))
        saved_py = self.config.get_python_path()
        if saved_py:
            self.edit_python_path.setText(saved_py)
        self.edit_python_path.editingFinished.connect(self._on_python_path_committed)
        path_layout.addWidget(self.edit_python_path, stretch=1)

        self.btn_python_browse = QPushButton(tr("Browse..."))
        self.btn_python_browse.clicked.connect(self._on_browse_python_path)
        path_layout.addWidget(self.btn_python_browse)

        self.btn_python_recheck = QPushButton(tr("Refresh"))
        self.btn_python_recheck.clicked.connect(lambda: self._refresh_python_status(force_refresh=True))
        path_layout.addWidget(self.btn_python_recheck)
        layout.addLayout(path_layout)

        # 与 R 环境共用同一个可折叠/可筛选包列表组件，展示全部已安装 Python 包与版本号
        self.pkg_list_python = PackageListWidget(
            self.group_python,
            title=tr("Installed Python packages:"),
            empty_text=tr("Standard library only"),
        )
        layout.addWidget(self.pkg_list_python)

        self.layout.addWidget(self.group_python)
        self._refresh_python_status(force_refresh=False)

    def _refresh_python_status(self, *, force_refresh: bool = False):
        if not hasattr(self, "lbl_python_status"):
            return
        from html import escape as _escape
        from src.core.python_sandbox import HIGHLIGHT_PYTHON_DIST_NAMES, resolve_python_runtime

        tm = ThemeManager()
        custom = self.edit_python_path.text().strip() if hasattr(self, "edit_python_path") else ""
        info = resolve_python_runtime(custom_path=custom, force_refresh=force_refresh)
        mode = info.get("mode", "venv")
        mode_labels = {
            "custom": tr("Custom Python"),
            "system": tr("System Python (auto-detected)"),
            "venv": tr("Application Python (.venv)"),
            "bundled": tr("Bundled Fallback (stdlib + Biopython)"),
        }
        status_color = tm.color("warning") if info.get("custom_path_error") else (
            tm.color("info") if mode == "bundled" else tm.color("success")
        )
        status_text = mode_labels.get(mode, mode)
        parts = [
            f"<b>{tr('Status:')}</b> <span style='color:{status_color};'>{_escape(status_text)}</span>",
            f"<b>{tr('Executable:')}</b> <code>{_escape(info.get('executable', ''))}</code>",
            f"<b>{tr('Version:')}</b> Python {_escape(info.get('version', tr('Unknown')))}",
        ]
        if info.get("custom_path_error"):
            parts.append(
                f"<span style='color:{tm.color('warning')};'>"
                f"{_escape(tr('Configured Python path is unavailable; fell back automatically.'))}</span>"
            )
        elif mode == "bundled":
            parts.append(
                f"<span style='color:{tm.color('text_muted')};'>"
                f"{_escape(tr('No system Python 3 was detected. Select a local Python / conda environment above to use numpy, pandas, or scipy.'))}"
                f"</span>"
            )

        html = "<div style='font-size:13px; line-height:1.6;'>" + "<br>".join(parts) + "</div>"
        self.lbl_python_status.setText(html)
        if hasattr(self, "pkg_list_python"):
            self.pkg_list_python.set_packages(
                info.get("installed_packages") or [],
                highlight=HIGHLIGHT_PYTHON_DIST_NAMES,
            )
        if not custom and info.get("executable") and hasattr(self, "edit_python_path"):
            self.edit_python_path.setPlaceholderText(info.get("executable", ""))

    def _on_python_path_committed(self):
        from src.core.python_sandbox import clear_runtime_cache

        val = self.edit_python_path.text().strip() if hasattr(self, "edit_python_path") else ""
        self.config.set_python_path(val)
        clear_runtime_cache()
        self._refresh_python_status(force_refresh=True)

    def _on_browse_python_path(self):
        from src.ui.components.file_dialogs import open_file_name

        if is_windows():
            filters = "Python executable (python.exe;*.exe);;All Files (*)"
        else:
            filters = "Python executable (python3 python*);;All Files (*)"

        path, _ = open_file_name(
            self.widget, tr("Select Python 3 executable"), "", filters)
        if path:
            self.edit_python_path.setText(path)
            self._on_python_path_committed()

    # ---------- Network ----------
    def init_network_section(self):
        group = QGroupBox(tr("Network Proxy"))
        layout = QFormLayout(group)
        layout.setLabelAlignment(Qt.AlignRight)

        self.combo_proxy_mode = BaseComboBox()

        # 代理模式按**索引**取值（system=0 / off=1 / custom=2），与显示文本无关，
        # 因此可以安全地本地化选项文本。默认第一项即默认行为（跟随系统代理）。
        self.combo_proxy_mode.addItems([
            tr("Use System Proxy"),
            tr("Disable Proxy (Direct)"),
            tr("Enable Proxy (Custom)"),
        ])
        self.combo_proxy_mode.setToolTip(tr(
            "System proxy follows the operating system's proxy settings (on Windows the "
            "system proxy, elsewhere the HTTP(S)_PROXY environment variables)."))

        current_mode = self.config.user_settings.get("proxy_mode", "system")
        mode_map = {"system": 0, "off": 1, "custom": 2}
        self.combo_proxy_mode.setCurrentIndex(mode_map.get(current_mode, 0))

        self.input_proxy = QLineEdit()
        self.input_proxy.setPlaceholderText(tr("e.g. http://127.0.0.1:7890"))
        self.input_proxy.setText(self.config.user_settings.get("proxy_url", ""))

        self.input_mirror = QLineEdit()
        self.input_mirror.setPlaceholderText(tr("Leave empty for default (huggingface.co)"))
        self.input_mirror.setText(self.config.user_settings.get("hf_mirror", ""))

        self.combo_proxy_mode.currentIndexChanged.connect(self._on_proxy_mode_changed)

        # 期刊登录浏览器是否走全局代理。默认关闭：部分期刊/机构（含 Tair）
        # 通过校园/机构出口 IP 自动登录，走代理反而会落到非机构 IP。
        self.chk_journal_proxy = QCheckBox(tr("Use the global proxy"))
        self.chk_journal_proxy.setToolTip(tr(
            "Off by default: some journals and institutional services auto-login by "
            "recognizing your institution's IP, and a proxy replaces that address."))
        self.chk_journal_proxy.setChecked(
            bool(self.config.user_settings.get("journal_use_proxy", False)))

        # 机构数据库直连（绕过代理）。与上面的 Journal Browser 是两件事：
        # 那条管内置浏览器，这条管应用自己的 HTTP 请求（TAIR 等按机构出口 IP 授权）。
        # 与上面的期刊浏览器开关**同向**：都是"使用全局代理"，默认都不勾（直连）。
        # 一个写"使用代理"、另一个写"直连"，用户每次都要在脑子里取反，也容易把默认值
        # 记错——两个开关的语义、默认值与措辞在此保持一致。
        self.chk_institutional_proxy = QCheckBox(tr("Use the global proxy"))
        self.chk_institutional_proxy.setToolTip(tr(
            "Off by default: TAIR and similar resources grant subscription features by "
            "recognizing your institution's IP address, and a proxy replaces that "
            "address."))
        self.chk_institutional_proxy.setChecked(
            bool(self.config.user_settings.get("institutional_use_proxy", False)))

        self.input_institutional_hosts = QLineEdit()
        self.input_institutional_hosts.setPlaceholderText(
            tr("Extra host suffix(es), comma separated, e.g. arabidopsis.org"))
        hosts = self.config.user_settings.get("institutional_hosts") or []
        self.input_institutional_hosts.setText(
            ", ".join(str(h) for h in hosts if str(h).strip()))
        self.input_institutional_hosts.setToolTip(tr(
            "Leave empty to use the built-in list. Suffixes match the host and its "
            "subdomains."))
        # 主机列表只在"不走代理"时有意义：走代理就不存在直连豁免。
        self.input_institutional_hosts.setEnabled(not self.chk_institutional_proxy.isChecked())
        self.chk_institutional_proxy.toggled.connect(
            lambda use_proxy: self.input_institutional_hosts.setEnabled(not use_proxy))

        layout.addRow(tr("Proxy Mode:"), self.combo_proxy_mode)
        layout.addRow(tr("Proxy URL:"), self.input_proxy)
        layout.addRow(tr("Journal Browser:"), self.chk_journal_proxy)
        layout.addRow(tr("Institutional DBs:"), self.chk_institutional_proxy)
        layout.addRow(tr("Direct Hosts:"), self.input_institutional_hosts)
        layout.addRow(tr("HF Mirror:"), self.input_mirror)

        self.layout.addWidget(group)

    def _on_proxy_mode_changed(self, index):
        """只有自定义模式才需要填代理地址（system=0 / off=1 / custom=2）。"""
        is_custom = (index == 2)
        self.input_proxy.setEnabled(is_custom)

    # ---------- System ----------
    def init_system_section(self):
        group = QGroupBox(tr("System Preferences"))
        layout = QFormLayout(group)
        layout.setLabelAlignment(Qt.AlignRight)

        # 主题 / 日志级别：其**选项文本即配置值本身**（保存流程直接取
        # currentText 写入 settings，见 save_flow 与 ThemeManager），
        # 一旦随界面语言变化就会破坏取值，故这两项保持英文。
        self.combo_theme = BaseComboBox()
        self.combo_theme.addItems(["Dark", "Light", "Auto"])
        self.combo_theme.setCurrentText(self.config.user_settings.get("theme", "Dark"))

        self.combo_log = BaseComboBox()
        self.combo_log.addItems(["DEBUG", "INFO", "WARNING", "ERROR"])
        self.combo_log.setCurrentText(self.config.user_settings.get("log_level", "INFO"))

        # 界面语言：显示名用各语言的原生写法（English / 简体中文），
        # 真实配置值放在 userData，避免"显示文本即配置值"在翻译后失效。
        # 切换后需重启才生效（界面在启动时一次性构建）。
        self.combo_language = BaseComboBox()
        self.combo_language.addItem(tr("Follow System"), AUTO)
        for lang_code in ("en", "zh_CN"):
            self.combo_language.addItem(LANGUAGE_NATIVE_NAMES[lang_code], lang_code)
        saved_language = self.config.user_settings.get("language", AUTO)
        idx_lang = self.combo_language.findData(saved_language)
        self.combo_language.setCurrentIndex(idx_lang if idx_lang >= 0 else 0)

        layout.addRow(tr("Theme:"), self.combo_theme)
        layout.addRow(tr("Log Level:"), self.combo_log)
        layout.addRow(tr("Interface Language:"), self.combo_language)

        # 聊天气泡排版（字号 / 字符间距 / 行距 / 段前距 / 段后距）：参数较多且需要
        # 实时预览，放在**独立的模态小面板**里编辑（含确认 / 取消 / 修改标记 /
        # 未保存退出确认）。该面板自管保存，不参与本页的 Save / Revert 流程。
        self.btn_chat_typography = QPushButton(tr(" Adjust..."))
        self.btn_chat_typography.setCursor(Qt.PointingHandCursor)
        self.btn_chat_typography.setToolTip(
            tr("Adjust font size, letter spacing, line spacing and paragraph spacing "
               "for LLM and user chat bubbles (with live preview)."))
        self.btn_chat_typography.clicked.connect(self._open_chat_typography)
        layout.addRow(tr("Chat text:"), self.btn_chat_typography)

        self.layout.addWidget(group)

    def _open_chat_typography(self):
        """打开聊天气泡排版面板。

        惰性导入：面板会拉起 ``ChatBubbleWidget``（连带 chat_tasks / 知识库等
        依赖），不能挂在设置页的导入链上，否则首次进入设置就要多等数秒。
        """
        from src.ui.components.dialogs.chat_typography_dialog import ChatTypographyDialog

        dialog = ChatTypographyDialog(self.widget)
        dialog.exec()
        # 面板是临时窗口且带 parent，不显式回收会在反复打开时持续堆积 C++ 对象
        dialog.deleteLater()

    # ---------- API Keys ----------
    def init_api_keys_section(self):
        group = QGroupBox(tr("Application Interface (API Keys)"))
        outer = QVBoxLayout(group)
        outer.setSpacing(10)
        layout = QFormLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setLabelAlignment(Qt.AlignRight)

        self.input_ncbi_email = QLineEdit()
        self.input_ncbi_email.setPlaceholderText(tr("Required for NCBI Tools: e.g. user@university.edu"))
        self.input_ncbi_email.setText(self.config.user_settings.get("ncbi_email", ""))

        self.input_ncbi_api_key = HoverRevealLineEdit()
        self.input_ncbi_api_key.setPlaceholderText(tr("NCBI API Key (Optional but recommended)"))
        self.input_ncbi_api_key.setText(self.config.user_settings.get("ncbi_api_key", ""))

        self.input_openalex_api_key = HoverRevealLineEdit()
        self.input_openalex_api_key.setPlaceholderText(tr("OpenAlex Premium API Key (Optional)"))
        self.input_openalex_api_key.setText(self.config.user_settings.get("openalex_api_key", ""))

        self.input_s2_api_key = HoverRevealLineEdit()
        self.input_s2_api_key.setPlaceholderText(tr("Semantic Scholar Key (Prevents 429 Errors)"))
        self.input_s2_api_key.setText(self.config.user_settings.get("s2_api_key", ""))

        self.input_s2_rate_limit = QLineEdit()
        self.input_s2_rate_limit.setPlaceholderText(tr("S2 Rate Limit (requests/sec, default: 1.0)"))

        from PySide6.QtGui import QDoubleValidator
        validator = QDoubleValidator(0.01, 1000.0, 2, self.input_s2_rate_limit)
        validator.setNotation(QDoubleValidator.StandardNotation)
        self.input_s2_rate_limit.setValidator(validator)

        current_limit = self.config.user_settings.get("s2_rate_limit", 1.0)
        try:
            val = float(current_limit)
            if val <= 0: val = 1.0
        except (ValueError, TypeError):
            val = 1.0
        self.input_s2_rate_limit.setText(str(val))

        self.lbl_api_hint = QLabel()
        self.lbl_api_hint.setWordWrap(True)
        self.lbl_api_hint.setOpenExternalLinks(True)
        self.lbl_api_hint.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.lbl_api_hint.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        ThemeManager().apply_class(self.lbl_api_hint, "hint")
        self._update_api_keys_html()

        layout.addRow(tr("NCBI Email:"), self.input_ncbi_email)
        layout.addRow(tr("NCBI API Key:"), self.input_ncbi_api_key)
        layout.addRow(tr("OpenAlex Key:"), self.input_openalex_api_key)
        layout.addRow(tr("S2 API Key:"), self.input_s2_api_key)
        layout.addRow(tr("S2 Rate Limit (req/s):"), self.input_s2_rate_limit)

        outer.addLayout(layout)
        outer.addWidget(self.lbl_api_hint)

        self.layout.addWidget(group)

    #: API 密钥说明的 HTML 模板：颜色与字重以 ``{占位符}`` 注入，
    #: 使整段文案成为**单一稳定翻译键**（不含随主题变化的色值）。
    _API_HINT_TEMPLATE = (
        "<div style='line-height: 1.5;'>"
        "<span style='color:{warning}; font-weight:{bold};'>⚠️ NCBI RATE LIMITS:</span> "
        "You MUST provide a valid email address to use NCBI tools. An API Key is "
        "<span style='color:{success}; font-weight:{bold};'>optional but highly recommended</span>. "
        "Without a key, tools will still function but under strict rate limits, which may slow down massive literature retrieval.<br><br>"
        "<span style='color:{accent}; font-weight:{bold};'>INFO & API Keys:</span><br>"
        "• <b>NCBI PubMed:</b> Email is mandatory. Adding an API key increases rate limits from 3 to 10 requests/sec. "
        "<a href='https://account.ncbi.nlm.nih.gov/settings/' style='color:{accent}; text-decoration:none;'>[Apply for NCBI Key]</a><br>"
        "• <b>OpenAlex:</b> Works without a key, but <span style='color:{warning};'>the daily quota is low and 429 Too Many Requests is common</span>. A <b>free</b> API key (sign in with an email, no payment) raises the daily quota 10&times;; paid plans raise it further. "
        "<a href='https://openalex.org/settings/api-key' style='color:{accent}; text-decoration:none;'>[Get OpenAlex API Key]</a><br>"
        "• <b>Semantic Scholar:</b> An API Key severely prevents '429 Too Many Requests' errors during massive literature retrieval. "
        "<a href='https://www.semanticscholar.org/product/api' style='color:{accent}; text-decoration:none;'>[Apply for S2 Key]</a>"
        "</div>"
    )

    def _update_api_keys_html(self):
        if not hasattr(self, 'lbl_api_hint'): return
        tm = ThemeManager()
        self.lbl_api_hint.setText(tr(self._API_HINT_TEMPLATE).format(
            warning=tm.color('warning'), success=tm.color('success'),
            accent=tm.color('accent'), bold=strong_weight_css()))

    # ---------- API Server ----------
    def init_api_server_section(self):
        """Local HTTP API Server & browser extension two-way sync settings."""
        from PySide6.QtGui import QIntValidator
        from src.api.api_server import DEFAULT_API_PORT

        group = QGroupBox(tr("Local API Server (OpenAI Compatible)"))
        layout = QFormLayout(group)
        layout.setLabelAlignment(Qt.AlignRight)

        self.chk_api_auto_start = QCheckBox(
            tr("Auto-start local API & browser sync bridge on launch")
        )
        self.chk_api_auto_start.setChecked(
            bool(self.config.user_settings.get("api_server_auto_start", True))
        )

        self.input_api_host = QLineEdit()
        self.input_api_host.setPlaceholderText(tr("e.g., 127.0.0.1 or 0.0.0.0"))
        self.input_api_host.setText(
            str(self.config.user_settings.get("api_server_host", "127.0.0.1") or "127.0.0.1")
        )

        port_row = QHBoxLayout()
        port_row.setSpacing(8)
        self.input_api_port = QLineEdit()
        self.input_api_port.setPlaceholderText(tr("Default: 48600"))
        self.input_api_port.setValidator(QIntValidator(1, 65535, self.input_api_port))
        try:
            saved_port = int(self.config.user_settings.get("api_server_port", DEFAULT_API_PORT))
        except (ValueError, TypeError):
            saved_port = DEFAULT_API_PORT
        if not (1 <= saved_port <= 65535):
            saved_port = DEFAULT_API_PORT
        self.input_api_port.setText(str(saved_port))

        self.btn_check_api_port = QPushButton(tr("Check Port"))
        self.btn_check_api_port.setCursor(Qt.PointingHandCursor)
        self.btn_check_api_port.clicked.connect(self._on_check_api_port)

        port_row.addWidget(self.input_api_port, stretch=1)
        port_row.addWidget(self.btn_check_api_port)

        self.lbl_api_port_status = QLabel("")
        self.lbl_api_port_status.setWordWrap(True)
        self.lbl_api_port_status.setVisible(False)

        self.input_api_key = HoverRevealLineEdit()
        self.input_api_key.setPlaceholderText(
            tr("Set a custom API Key to secure your local endpoint (Optional)")
        )
        self.input_api_key.setText(str(self.config.user_settings.get("api_server_key", "") or ""))

        self.lbl_api_server_hint = QLabel(
            tr(
                "<i>API Server runs in the background. It shares all active models, RAG, and "
                "MCP settings with the GUI. Restart the application to apply port/host changes.</i>"
            )
        )
        self.lbl_api_server_hint.setWordWrap(True)
        ThemeManager().apply_class(self.lbl_api_server_hint, "hint")

        mcp_row = QHBoxLayout()
        mcp_row.setSpacing(8)
        self.btn_copy_mcp_stdio = QPushButton(tr("Copy Stdio Config"))
        self.btn_copy_mcp_stdio.setCursor(Qt.PointingHandCursor)
        self.btn_copy_mcp_stdio.setToolTip(
            tr("Copy zero-Qt stdio MCP JSON config for Claude Code / Cursor / Antigravity")
        )
        self.btn_copy_mcp_stdio.clicked.connect(lambda: self._on_copy_mcp_config("stdio"))

        self.btn_copy_mcp_http = QPushButton(tr("Copy HTTP Config"))
        self.btn_copy_mcp_http.setCursor(Qt.PointingHandCursor)
        self.btn_copy_mcp_http.setToolTip(
            tr("Copy Streamable HTTP (/mcp) JSON config using the host, port, and key above")
        )
        self.btn_copy_mcp_http.clicked.connect(lambda: self._on_copy_mcp_config("http"))

        mcp_row.addWidget(self.btn_copy_mcp_stdio)
        mcp_row.addWidget(self.btn_copy_mcp_http)
        mcp_row.addStretch(1)

        self.lbl_mcp_copy_status = QLabel(
            tr(
                "Expose 25+ bio/literature tools, linked non-OA PDFs, browser workspace & "
                "verbatim evidence gate to external AI agents via MCP."
            )
        )
        self.lbl_mcp_copy_status.setWordWrap(True)
        ThemeManager().apply_class(self.lbl_mcp_copy_status, "hint")

        ext_row = QHBoxLayout()
        ext_row.setSpacing(8)
        self.btn_install_chrome_ext = QPushButton(tr("Install for Chrome"))
        self.btn_install_chrome_ext.setCursor(Qt.PointingHandCursor)
        self.btn_install_chrome_ext.setToolTip(
            tr("Open Chrome Web Store in Chrome so you can review permissions and click Install")
        )
        self.btn_install_chrome_ext.clicked.connect(
            lambda: self._on_install_browser_extension("chrome")
        )

        self.btn_install_edge_ext = QPushButton(tr("Install for Edge"))
        self.btn_install_edge_ext.setCursor(Qt.PointingHandCursor)
        self.btn_install_edge_ext.setToolTip(
            tr("Open Microsoft Edge Add-ons in Edge so you can review permissions and click Get")
        )
        self.btn_install_edge_ext.clicked.connect(
            lambda: self._on_install_browser_extension("edge")
        )

        self.btn_local_browser_ext = QPushButton(tr("Local / Offline Install"))
        self.btn_local_browser_ext.setCursor(Qt.PointingHandCursor)
        self.btn_local_browser_ext.setToolTip(
            tr("Open local browser_extension folder and step-by-step Developer Mode instructions")
        )
        self.btn_local_browser_ext.clicked.connect(self._on_open_local_extension_guide)

        ext_row.addWidget(self.btn_install_chrome_ext)
        ext_row.addWidget(self.btn_install_edge_ext)
        ext_row.addWidget(self.btn_local_browser_ext)
        ext_row.addStretch(1)

        self.lbl_ext_install_status = QLabel(
            tr(
                "Opens the official Chrome Web Store or Microsoft Edge Add-ons page in your "
                "browser — you review permissions and manually click Install to authorize."
            )
        )
        self.lbl_ext_install_status.setWordWrap(True)
        ThemeManager().apply_class(self.lbl_ext_install_status, "hint")

        layout.addRow("", self.chk_api_auto_start)
        layout.addRow(tr("Host Address:"), self.input_api_host)
        layout.addRow(tr("Server Port:"), port_row)
        layout.addRow("", self.lbl_api_port_status)
        layout.addRow(tr("Access Key:"), self.input_api_key)
        layout.addRow(tr("MCP Server:"), mcp_row)
        layout.addRow("", self.lbl_mcp_copy_status)
        layout.addRow(tr("Browser Extension:"), ext_row)
        layout.addRow("", self.lbl_ext_install_status)
        layout.addRow("", self.lbl_api_server_hint)

        self.layout.addWidget(group)

    def _on_install_browser_extension(self, browser: str = "chrome"):
        from src.core.extension_store import get_store_url, normalize_browser_key, open_store_page
        from src.ui.components.toast import ToastManager

        key = normalize_browser_key(browser)
        settings = getattr(self.config, "user_settings", None) or {}
        url = get_store_url(key, settings=settings)
        store_name = (
            tr("Chrome Web Store") if key == "chrome" else tr("Microsoft Edge Add-ons")
        )
        if not url:
            self._show_extension_install_dialog(preferred_browser=key, store_pending=True)
            return

        ok, detail = open_store_page(key, url)
        tm = ThemeManager()
        if ok:
            msg = tr(
                "Opened {store} — review permissions and click Install in your browser to authorize."
            ).format(store=store_name)
            if hasattr(self, "lbl_ext_install_status"):
                self.lbl_ext_install_status.setStyleSheet(
                    f"color: {tm.color('success')}; font-size: 12px;"
                )
                self.lbl_ext_install_status.setText(msg)
            ToastManager().show(msg, "success")
        else:
            msg = tr("Could not open {store}: {error}").format(store=store_name, error=detail)
            if hasattr(self, "lbl_ext_install_status"):
                self.lbl_ext_install_status.setStyleSheet(
                    f"color: {tm.color('warning')}; font-size: 12px;"
                )
                self.lbl_ext_install_status.setText(msg)
            ToastManager().show(msg, "warning")

    def _on_open_local_extension_guide(self):
        self._show_extension_install_dialog(preferred_browser="chrome", store_pending=False)

    def _show_extension_install_dialog(
        self,
        preferred_browser: str = "chrome",
        store_pending: bool = False,
    ):
        from PySide6.QtWidgets import QApplication
        from src.core.extension_store import (
            EXTENSION_RELEASES_URL,
            find_local_extension_dir,
            get_extensions_manage_url,
            normalize_browser_key,
            open_local_extension_folder,
            open_store_page,
            read_local_extension_version,
        )
        from src.ui.components.dialogs.base import BaseDialog
        from src.ui.components.toast import ToastManager

        key = normalize_browser_key(preferred_browser)
        manage_url = get_extensions_manage_url(key)
        browser_label = "Microsoft Edge" if key == "edge" else "Google Chrome"
        store_name = (
            tr("Microsoft Edge Add-ons") if key == "edge" else tr("Chrome Web Store")
        )
        ext_dir = find_local_extension_dir()
        ext_ver = read_local_extension_version()
        ver_suffix = f" (v{ext_ver})" if ext_ver else ""

        dlg = BaseDialog(
            self.widget,
            title=tr("Install Browser Extension") + ver_suffix,
            width=520,
        )
        tm = ThemeManager()

        if store_pending:
            banner = QLabel(
                tr(
                    "{store} listing is not linked yet (awaiting store review / ID configuration).\n"
                    "You can install immediately from the local extension folder below or download "
                    "the release package from GitHub."
                ).format(store=store_name)
            )
            banner.setWordWrap(True)
            banner.setStyleSheet(
                f"color: {tm.color('warning')}; font-size: 12px; background: transparent; border: none;"
            )
            dlg.content_layout.addWidget(banner)

        steps_html = (
            f"<div style='line-height: 1.55; font-size: 13px; color: {tm.color('text_main')};'>"
            f"<b>{tr('Manual Installation Steps ({browser}):').format(browser=browser_label)}</b><br>"
            f"1. {tr('Open {url} in {browser} and enable Developer mode.').format(url=f'<code>{manage_url}</code>', browser=browser_label)}<br>"
            f"2. {tr('Click Load unpacked and select the local browser_extension folder below.')}<br>"
            f"3. {tr('Confirm extension permissions and pin Scholar Navis Web Guide to the toolbar.')}"
            f"</div>"
        )
        lbl_steps = QLabel(steps_html)
        lbl_steps.setWordWrap(True)
        lbl_steps.setTextFormat(Qt.RichText)
        lbl_steps.setStyleSheet("background: transparent; border: none;")
        dlg.content_layout.addWidget(lbl_steps)

        if ext_dir is not None:
            path_lbl = QLabel(f"<code>{ext_dir}</code>")
            path_lbl.setWordWrap(True)
            path_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            path_lbl.setStyleSheet(
                f"color: {tm.color('text_muted')}; font-size: 11px; "
                f"background-color: {tm.color('bg_input')}; border: 1px solid {tm.color('border')}; "
                f"border-radius: 4px; padding: 6px 8px;"
            )
            dlg.content_layout.addWidget(path_lbl)

        def _copy_manage_url():
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setText(manage_url)
            ToastManager().show(
                tr("Copied {url} to clipboard.").format(url=manage_url), "success"
            )

        def _open_folder():
            ok, detail = open_local_extension_folder()
            if ok:
                ToastManager().show(
                    tr("Opened local browser_extension folder."), "success"
                )
            else:
                ToastManager().show(detail, "warning")

        def _open_releases():
            open_store_page(key, EXTENSION_RELEASES_URL, allow_releases=True)

        dlg.add_button(
            tr("Copy {url}").format(url=manage_url),
            _copy_manage_url,
        )
        if ext_dir is not None:
            dlg.add_button(
                tr("Open Extension Folder"),
                _open_folder,
                is_primary=True,
            )
        else:
            dlg.add_button(
                tr("GitHub Releases"),
                _open_releases,
                is_primary=True,
            )
        dlg.add_button(tr("Close"), dlg.accept)
        dlg._apply_theme()
        dlg.exec()

    def _on_copy_mcp_config(self, transport: str = "stdio"):
        from PySide6.QtWidgets import QApplication
        from src.api.api_server import DEFAULT_API_PORT
        from src.api.mcp_server import build_client_configs

        tm = ThemeManager()
        host = (self.input_api_host.text().strip() or "127.0.0.1") if hasattr(self, "input_api_host") else "127.0.0.1"
        raw_port = self.input_api_port.text().strip() if hasattr(self, "input_api_port") else ""
        try:
            port_val = int(raw_port)
        except ValueError:
            port_val = DEFAULT_API_PORT
        api_key = self.input_api_key.text().strip() if hasattr(self, "input_api_key") else ""

        configs = build_client_configs(host=host, port=port_val, api_key=api_key)
        is_http = str(transport).strip().lower() == "http"
        payload = configs["http_json"] if is_http else configs["stdio_json"]

        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(payload)

        if is_http:
            msg = tr("Copied Streamable HTTP MCP config ({url}) to clipboard.").format(
                url=configs["http_url"]
            )
        else:
            msg = tr("Copied Stdio MCP config (--mcp-server) to clipboard.")

        self.lbl_mcp_copy_status.setStyleSheet(f"color: {tm.color('success')}; font-size: 12px;")
        self.lbl_mcp_copy_status.setText(msg)

    def _on_check_api_port(self):
        from src.api.api_server import check_port_availability

        tm = ThemeManager()
        host = (self.input_api_host.text().strip() or "127.0.0.1") if hasattr(self, "input_api_host") else "127.0.0.1"
        raw_port = self.input_api_port.text().strip() if hasattr(self, "input_api_port") else ""
        try:
            port_val = int(raw_port)
        except ValueError:
            port_val = 0

        res = check_port_availability(host, port_val)
        status = res.get("status")
        if status == "self":
            color = tm.color("success")
            msg = tr("Port {port} is currently active (Scholar Navis bridge).").format(port=res["port"])
        elif status == "free":
            color = tm.color("success")
            msg = tr("Port {port} is available.").format(port=res["port"])
        elif status == "occupied":
            color = tm.color("danger")
            msg = tr("Port {port} is already in use by another process.").format(port=res["port"])
        else:
            color = tm.color("warning")
            msg = tr("Please enter a valid port number (1-65535).")

        self.lbl_api_port_status.setStyleSheet(f"color: {color}; font-size: 11px;")
        self.lbl_api_port_status.setText(msg)
        self.lbl_api_port_status.setVisible(True)
