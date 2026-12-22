"""Settings mixin: save flow (validation, persistence and post-save bootstrap).

拆分自 src/tools/settings_tool.py。负责保存按钮触发后的完整流程：
Email 校验 -> 配置落盘 -> 环境变量同步 -> 模型校验任务 -> MCP 重载。
"""

import logging
import os
import re

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication

from src.core import BASE_DIR
from src.core.core_task import TaskManager, TaskMode, TaskState
from src.core.i18n import AUTO, tr
from src.core.mcp_manager import MCPManager
from src.core.network_worker import setup_global_network_env
from src.core.signals import GlobalSignals
from src.core.skill_manager import SkillManager
from src.core.skill_store import delete_skill_source, write_skill_source
from src.core.theme_manager import ThemeManager
from src.task.settings_tasks import EmailVerifyTask
from src.ui.components.dialog import (ProgressDialog, StandardDialog,
                                      UnsavedChangesDialog)


class SaveFlowMixin:
    """保存设置流程。"""

    # ---------- Navigation guard ----------
    def check_unsaved_changes(self, proceed_callback=None) -> bool:
        """
        Navigation Guard: Evaluates the current component state for the main router.
        When unsaved changes exist, it intercepts the navigation with a custom modal.
        @return: True (allow routing), False (block routing and stay on the current component)
        """
        if getattr(self, '_is_loading', False) or not self.btn_undo.isEnabled():
            return True

        dlg = UnsavedChangesDialog(self.widget)
        dlg.exec()

        if dlg.user_choice == "save":
            self.on_save_clicked(on_success=proceed_callback)
            return False
        elif dlg.user_choice == "revert":
            self.on_undo_clicked()
            return True
        else:
            return False

    # ---------- Save ----------
    def on_save_clicked(self, on_success=None):
        # 区块是延迟构建的：极短时间内点保存时先同步补齐，否则后面读到的都是
        # 尚未创建的控件。
        if hasattr(self, "_ensure_sections_built") and not self._ensure_sections_built():
            return
        self._pending_route_callback = on_success
        self.widget.setFocus()

        new_email = self.input_ncbi_email.text().strip()
        old_email = self.config.user_settings.get("ncbi_email", "").strip()

        self.save_pd = ProgressDialog(
            self.widget, tr("Applying Settings"),
            tr("Validating settings and email address..."),
            telemetry_config={"cpu": False, "ram": False, "gpu": False, "net": False, "io": False}
        )
        self.save_pd.pbar.setRange(0, 0)
        self.save_pd.show()
        QApplication.processEvents()

        # 如果email没有发生修改或为空，跳过耗时的email验证
        if new_email == old_email or not new_email:
            QTimer.singleShot(50, lambda: self._on_email_verified_result({"success": True, "msg": ""}))
            return

        self.email_task_mgr = TaskManager()
        self.email_task_mgr.sig_result.connect(self._on_email_verified_result)
        self.save_pd.sig_canceled.connect(self.email_task_mgr.cancel_task)

        self.email_task_mgr.start_task(
            EmailVerifyTask,
            task_id="email_verify",
            mode=TaskMode.THREAD,
            email=new_email
        )

    def _on_email_verified_result(self, result):
        success = result.get("success", False)
        msg = result.get("msg", "")

        # Email validation failure fallback
        if not success:
            if hasattr(self, 'save_pd'):
                self.save_pd.close_safe()
            StandardDialog(
                self.widget,
                tr("Validation Error"),
                msg
            ).exec()
            return

        self.save_pd.update_progress(-1, tr("Saving configurations..."))
        QApplication.processEvents()

        new_email = self.input_ncbi_email.text().strip()

        if hasattr(self, '_sync_llm_data_execute'):
            self._sync_llm_data_execute()

        from src.core.claude_guard import (
            CLAUDE_PROHIBITED_MESSAGE,
            CLAUDE_PROHIBITED_TITLE,
            ClaudeProhibitedError,
            assert_not_claude_llm,
        )
        try:
            for conf in getattr(self, 'llm_configs', []) or []:
                if not isinstance(conf, dict):
                    continue
                assert_not_claude_llm(
                    model_name=conf.get("model_name", ""),
                    base_url=conf.get("base_url", ""),
                    provider_id=conf.get("id", ""),
                    provider_name=conf.get("name", ""),
                )
        except ClaudeProhibitedError:
            if hasattr(self, 'save_pd'):
                self.save_pd.close_safe()
            StandardDialog(
                self.widget,
                tr(CLAUDE_PROHIBITED_TITLE),
                tr(CLAUDE_PROHIBITED_MESSAGE),
            ).exec()
            return

        self._save_llm_config()

        new_mcp_servers = {}
        new_external_skills = {}
        if hasattr(self, 'table_mcp'):
            active_skill_names = set()
            for row in range(self.table_mcp.rowCount()):
                name_item = self.table_mcp.item(row, 1)
                if not name_item: continue

                name = name_item.text()

                if name == "Academic Tool":
                    continue

                cfg = name_item.data(Qt.UserRole).copy()

                chk_widget = self.table_mcp.cellWidget(row, 0)
                if chk_widget:
                    chk = chk_widget.layout().itemAt(0).widget()
                    cfg["enabled"] = chk.isChecked()

                if cfg.get("type") == "SKILL":
                    active_skill_names.add(name)
                    if "_pending_code" in cfg:
                        try:
                            # 明文 0o600 落盘；口径见 src/core/skill_store.py（唯一入口）
                            cfg["command"] = write_skill_source(
                                os.path.join(BASE_DIR, 'tools', 'skill'), name,
                                cfg["_pending_code"])
                        except Exception as e:
                            self.logger.error(f"Failed to write skill '{name}' to disk: {e}")

                        for temp_key in ["_pending_code", "_is_new", "_is_edited"]:
                            cfg.pop(temp_key, None)

                    new_external_skills[name] = cfg
                else:
                    new_mcp_servers[name] = cfg

            old_skills = self.config.mcp_servers.get("external_skills", {})
            skill_dir = os.path.join(self.config.BASE_DIR, 'tools', 'skill')
            for old_name in old_skills:
                if old_name not in active_skill_names:
                    # 只按技能名重新构造路径并校验，绝不拿配置里的 command 直接删除：
                    # 那个字段可被手工改写，会变成任意文件删除。
                    delete_skill_source(skill_dir, old_name)

            self.config.mcp_servers["mcpServers"] = new_mcp_servers
            self.config.mcp_servers["external_skills"] = new_external_skills
            self.config.save_mcp_servers()

        new_key = self.input_ncbi_api_key.text().strip()
        new_openalex_key = self.input_openalex_api_key.text().strip()
        new_s2_key = self.input_s2_api_key.text().strip()
        s2_rate_text = self.input_s2_rate_limit.text().strip()
        try:
            val = float(s2_rate_text.replace(',', '.'))
            if val <= 0: val = 1.0
            s2_rate_text = str(val)
        except ValueError:
            s2_rate_text = "1.0"

        new_github_token = ""

        # 索引与取值一一对应（与 env_section 的 mode_map 同序）：system / off / custom。
        mode_idx = self.combo_proxy_mode.currentIndex()
        new_proxy_mode = ["system", "off", "custom"][mode_idx]
        new_proxy_url = self.input_proxy.text().strip()

        new_theme = self.combo_theme.currentText().lower()

        ThemeManager().apply_application_theme(new_theme)

        new_theme = self.combo_theme.currentText()

        # 界面语言变更只在重启后生效：此处仅记录"是否变更"，
        # 由保存完成回调在结果提示里追加重启说明。
        new_language = self.combo_language.currentData()
        self._language_changed_on_save = (
            new_language != self.config.user_settings.get("language", AUTO))

        api_host = (
            self.input_api_host.text().strip() or "127.0.0.1"
            if hasattr(self, "input_api_host")
            else str(self.config.user_settings.get("api_server_host", "127.0.0.1") or "127.0.0.1")
        )
        try:
            api_port = (
                int(self.input_api_port.text().strip())
                if hasattr(self, "input_api_port") and self.input_api_port.text().strip()
                else int(self.config.user_settings.get("api_server_port", 48600))
            )
        except (ValueError, TypeError):
            api_port = 48600
        if not (1 <= api_port <= 65535):
            api_port = 48600
        api_key = (
            self.input_api_key.text().strip()
            if hasattr(self, "input_api_key")
            else str(self.config.user_settings.get("api_server_key", "") or "")
        )
        api_auto_start = (
            bool(self.chk_api_auto_start.isChecked())
            if hasattr(self, "chk_api_auto_start")
            else bool(self.config.user_settings.get("api_server_auto_start", True))
        )

        self.config.user_settings.update({
            "api_server_auto_start": api_auto_start,
            "api_server_host": api_host,
            "api_server_port": api_port,
            "api_server_key": api_key,
            "proxy_mode": new_proxy_mode,
            "proxy_url": new_proxy_url,
            "journal_use_proxy": self.chk_journal_proxy.isChecked(),
            # 机构数据库代理开关（与界面同向）+ 直连主机后缀（留空即用内置默认）。
            "institutional_use_proxy": self.chk_institutional_proxy.isChecked(),
            "institutional_hosts": [
                host.strip().lower().lstrip(".")
                for host in re.split(r"[,;\s]+", self.input_institutional_hosts.text())
                if host.strip()
            ],
            "hf_mirror": self.input_mirror.text().strip(),
            "active_llm_id": self._get_active_llm_id(),
            "theme": new_theme,
            "log_level": self.combo_log.currentText(),
            "language": new_language,
            "ncbi_email": new_email,
            "ncbi_api_key": new_key,
            "openalex_api_key": new_openalex_key,
            "s2_api_key": new_s2_key,
            "s2_rate_limit": s2_rate_text,
            # 归一化后落盘：与出厂默认一致时存空串（跟随默认），见 prompt_rules。
            "system_prompt": self._collect_system_prompt(),
            **(self._collect_media_settings() if hasattr(self, "_collect_media_settings") else {}),
        })

        # 设置页“主模型”为唯一真相来源：把每个服务商选定的 model_name 同步到
        # chat_model_name_<pid>（并同步当前活动服务商的 chat_model_name），
        # 避免对话页或旧配置残留不同步的旧模型名。
        active_pid = self._get_active_llm_id()
        for conf in (getattr(self, "llm_configs", None) or []):
            pid = str(conf.get("id") or "").strip()
            m_name = str(conf.get("model_name") or "").strip()
            if pid and m_name:
                self.config.user_settings[f"chat_model_name_{pid}"] = m_name
                if pid == active_pid:
                    self.config.user_settings["chat_model_name"] = m_name
                    if not str(self.config.user_settings.get("chat_llm_id") or "").strip():
                        self.config.user_settings["chat_llm_id"] = active_pid

        for old_key in ["external_mcp_enabled", "network_mcps", "network_mcp_enabled", "custom_network_models"]:
            self.config.user_settings.pop(old_key, None)

        self.config.save_settings()

        new_theme_lower = new_theme.lower()
        ThemeManager().apply_application_theme(new_theme_lower)

        if new_s2_key:
            os.environ["S2_API_KEY"] = new_s2_key
        else:
            os.environ.pop("S2_API_KEY", None)

        if self.input_s2_rate_limit.text().strip():
            os.environ["S2_RATE_LIMIT"] = self.input_s2_rate_limit.text().strip()
        else:
            os.environ.pop("S2_RATE_LIMIT", None)

        if new_key:
            os.environ["NCBI_API_KEY"] = new_key
        else:
            os.environ.pop("NCBI_API_KEY", None)

        if new_openalex_key:
            os.environ["OPENALEX_API_KEY"] = new_openalex_key
        else:
            os.environ.pop("OPENALEX_API_KEY", None)

        if new_email:
            os.environ["NCBI_API_EMAIL"] = new_email
        else:
            os.environ.pop("NCBI_API_EMAIL", None)

        # 代理环境变量只由 setup_global_network_env 按当前模式统一应用
        # （system 模式**不能**先把变量 pop 掉：那正是它要用的系统代理）。
        setup_global_network_env()

        try:
            from src.task.s2_task import s2_manager
            s2_manager.reload_config()
            logging.info("S2 Task Manager configuration reloaded successfully.")
        except Exception as e:
            logging.error(f"Failed to reload S2 Task Manager: {e}")

        if hasattr(GlobalSignals(), 'llm_config_changed'):
            GlobalSignals().llm_config_changed.emit()

        logging.getLogger().setLevel(getattr(logging, self.combo_log.currentText()))

        # 到这一步配置已全部落盘并生效（环境变量、LLM 配置、MCP 重载都在上面完成）。
        # 原来这里还要起一个后台任务去校验本地 .onnx 模型文件——本地推理下线后它没有
        # 任何可做的事，于是直接进入完成回调，不再为"检查模型是否下载"多起一个任务。
        self._on_save_task_result({})

    def _on_save_task_result(self, result_dict):
        self._clear_unsaved()

        def _bootstrap_mcp_async():
            try:
                from src.core.mcp_manager import MCPManager
                mcp_mgr = MCPManager.get_instance()
                mcp_mgr.bootstrap_servers()
                skill_mgr = SkillManager.get_instance()
                if hasattr(skill_mgr, 'reload_external_skills'):
                    skill_mgr.reload_external_skills()

                if hasattr(self, '_refresh_mcp_status'):
                    self._refresh_mcp_status()
            except Exception as e:
                self.logger.error(f"MCP Update Failed: {e}")

        QTimer.singleShot(100, _bootstrap_mcp_async)

        msg = tr("Settings saved successfully.")

        if getattr(self, '_language_changed_on_save', False):
            # 界面语言在启动时一次性构建，无法热切换：明确告知需重启，
            # 避免用户以为设置未生效。（提示文案用当前语言，与常规做法一致。）
            self._language_changed_on_save = False
            msg += "\n\n" + tr(
                "Note: Interface language has been changed. "
                "Please restart the application to apply it.")

        if hasattr(self, 'save_pd'):
            self.save_pd.show_finish_state(True, tr("Settings Saved"), msg)

        if hasattr(self, '_pending_route_callback') and self._pending_route_callback:
            cb = self._pending_route_callback
            self._pending_route_callback = None
            cb()
