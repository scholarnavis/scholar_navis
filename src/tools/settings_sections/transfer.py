"""Settings mixin: configuration bundle export / import.

拆分自 src/tools/settings_tool.py。负责配置束（含加密 Skill 文件）的
导出与导入流程，均通过后台 TaskManager 执行。
"""

import base64
import json
import logging
import os

from src.core import safe_io
from src.core.config_bundle import (
    CONFIG_ARCHIVE_SUFFIX,
    build_bundle,
    decompress_limited,
    estimate_fulltext_export,
    inspect_config_archive,
    restore_fulltext_articles,
)
from src.core.core_task import TaskManager, TaskMode
from src.core.i18n import tr
from src.task.config_task import ExportConfigTask, ImportConfigTask
from src.ui.components.dialog import (ExportPasswordDialog, ImportPasswordDialog,
                                      ProgressDialog, StandardDialog)
from src.ui.components.file_dialogs import open_file_name, save_file_name

logger = logging.getLogger(__name__)


class ConfigTransferMixin:
    """配置导入 / 导出流程。"""

    # ---------- Export ----------
    def on_export_clicked(self):
        if not self.check_unsaved_changes(proceed_callback=self._execute_export):
            return
        self._execute_export()

    def _execute_export(self):
        # 1. 获取加密密码与导出选项（默认导出关联文章，并预估体积）
        from src.ui.components.dialog import ExportPasswordDialog, ProgressDialog
        ft_estimate = estimate_fulltext_export()
        pwd_dlg = ExportPasswordDialog(self.widget, fulltext_estimate=ft_estimate)
        pwd_dlg.exec()
        if pwd_dlg.is_cancelled:
            return
        password = pwd_dlg.password
        include_fulltext = bool(pwd_dlg.include_fulltext)

        # 2. 选择保存路径（统一输出为 .scfg 压缩归档）
        path, _ = save_file_name(
            self.widget,
            tr("Save Config"),
            f"scholar_navis_config{CONFIG_ARCHIVE_SUFFIX}",
            tr("Scholar Navis Config (*.scfg)"),
        )
        if not path:
            return
        if not path.lower().endswith(CONFIG_ARCHIVE_SUFFIX):
            path = os.path.splitext(path)[0] + CONFIG_ARCHIVE_SUFFIX

        # 3. 准备基础数据束（关联全文体积可能较大，交由后台 ExportConfigTask 打包，避免卡顿 UI）
        llm_configs = getattr(self, "llm_configs", None)
        if not llm_configs and hasattr(self, "_load_llm_config"):
            llm_configs = self._load_llm_config()
        bundle = build_bundle(self.config, llm_configs or [], include_fulltext=False)

        self.btn_export.setEnabled(False)
        pd = ProgressDialog(self.widget, tr("Security Export"),
                            tr("Performing compression, encryption & serialization..."))
        pd.show()

        # 4. 启动异步导出任务，统一使用 export_task_mgr
        self.export_task_mgr = TaskManager()
        self.export_task_mgr.sig_progress.connect(pd.update_progress)
        self.export_task_mgr.sig_result.connect(lambda res: self._finalize_export(res, path, pd))
        self.export_task_mgr.start_task(
            ExportConfigTask,
            task_id="export_cfg",
            path=path,
            password=password,
            bundle=bundle,
            include_fulltext=include_fulltext,
        )

    def _finalize_export(self, result, path, pd):
        """处理导出任务结果（.scfg 已在后台任务中原子落盘）"""
        self.btn_export.setEnabled(True)

        if result.get("success"):
            from src.core.file_types import format_file_size

            size_bytes = int(result.get("size_bytes") or 0)
            ft_count = int(result.get("fulltext_count") or 0)
            extra = []
            if size_bytes > 0:
                extra.append(tr("Archive size: {size}").format(size=format_file_size(size_bytes)))
            if ft_count > 0:
                extra.append(tr("Included {n} linked full-text paper(s).").format(n=ft_count))
            suffix = ("\n\n" + "\n".join(extra)) if extra else ""
            pd.show_finish_state(
                True,
                tr("Export Successful"),
                tr("Configuration bundle has been securely saved to:\n{path}").format(path=path) + suffix,
            )
        else:
            pd.show_finish_state(
                False, tr("Export Failed"),
                result.get("msg", tr("An analytical error occurred during encryption.")))

    # ---------- Import ----------
    def on_import_clicked(self, auto_path=None):
        if not self.check_unsaved_changes(proceed_callback=lambda: self._execute_import(auto_path)):
            return
        self._execute_import(auto_path)

    def _execute_import(self, auto_path=None):
        # Support retry flow without opening file dialog twice
        path = auto_path
        if not path:
            path, _ = open_file_name(
                self.widget,
                tr("Import Config Bundle"),
                "",
                tr("Scholar Navis Config (*.scfg *.json)"),
            )
        if not path: return

        # Quick Format Check（自动识别新版 .scfg 压缩容器与历史 .json）
        try:
            info = inspect_config_archive(path)
            is_encrypted = bool(info.get("encrypted"))
        except Exception as e:
            StandardDialog(self.widget, tr("Import Error"),
                           tr("Invalid configuration file: {err}").format(err=e)).exec()
            return

        password = None
        if is_encrypted:
            pwd_dlg = ImportPasswordDialog(self.widget)
            pwd_dlg.exec()
            if pwd_dlg.is_cancelled:
                return  # User cancelled the import process
            password = pwd_dlg.password

        self.btn_import.setEnabled(False)
        pd = ProgressDialog(self.widget, tr("Importing"), tr("Reading and decrypting..."))
        pd.show()

        self.import_task_mgr = TaskManager()
        self.import_task_mgr.sig_progress.connect(pd.update_progress)
        self.import_task_mgr.sig_result.connect(lambda res: self._finalize_import(res, pd, path))
        self.import_task_mgr.start_task(ImportConfigTask, "import_cfg", mode=TaskMode.THREAD, path=path,
                                        password=password)

    def _finalize_import(self, result, pd, path):
        self.btn_import.setEnabled(True)

        if not result.get("success"):
            if "Decryption failed" in result.get("msg", ""):
                pd.close_safe()
                from src.ui.components.dialog import StandardDialog
                dlg = StandardDialog(
                    self.widget,
                    tr("Decryption Failed"),
                    tr("Incorrect password or corrupted file.\n"
                       "Would you like to try entering the password again?"),
                    show_cancel=True
                )
                if dlg.exec():
                    self.on_import_clicked(auto_path=path)
            else:
                pd.show_finish_state(False, tr("Import Failed"),
                                     result.get("msg", tr("Unknown error")))
            return

        try:
            final_data = result.get("data", {})

            if "skill_files_zlib_b64" in final_data:
                for s_name, b64_str in final_data["skill_files_zlib_b64"].items():
                    try:
                        compressed_bytes = base64.b64decode(b64_str)
                        plain_code_str = decompress_limited(compressed_bytes).decode('utf-8')

                        if "mcp_servers" in final_data and "external_skills" in final_data["mcp_servers"]:
                            if s_name in final_data["mcp_servers"]["external_skills"]:
                                # 源码明文暂存；落盘由 save_flow 写成 0o600 的 .py
                                final_data["mcp_servers"]["external_skills"][s_name]["_pending_code"] = plain_code_str
                                final_data["mcp_servers"]["external_skills"][s_name]["_is_new"] = True
                                final_data["mcp_servers"]["external_skills"][s_name][
                                    "command"] = f"<Pending Edit: {s_name}>"

                    except Exception as e:
                        self.logger.error(
                            f"Failed to decompress and stage skill '{s_name}': {e}")
                        from src.ui.components.toast import ToastManager
                        ToastManager().show(
                            tr("Failed to restore skill {name}: {err}").format(name=s_name, err=e),
                            "error")

            # 区块是延迟构建的：导入回填 UI 前必须先确保全部设置区块已创建，
            # 否则未构建区块的控件不会加载导入值，点保存时可能被默认值覆盖。
            if hasattr(self, "_ensure_sections_built"):
                self._ensure_sections_built()

            if "settings" in final_data:
                imported_settings = final_data.get("settings", {}).copy()

                # 在当前默认值底盘上覆盖导入键值，避免导入旧版本配置包时丢失新版本新增键。
                merged_settings = dict(self.config.user_settings or {})
                merged_settings.update(imported_settings)
                self.config.user_settings = merged_settings

            if "rss_feeds" in final_data:
                imported_feeds = final_data.get("rss_feeds")
                if isinstance(imported_feeds, list):
                    from src.core.rss_paths import RSS_FEEDS_FILE
                    rss_path = RSS_FEEDS_FILE
                    os.makedirs(os.path.dirname(rss_path), exist_ok=True)
                    safe_io.atomic_write_json(rss_path, imported_feeds, indent=2)
                    self.logger.info("Imported %d RSS feed(s) into %s",
                                     len(imported_feeds), rss_path)

            fulltext_note = ""
            ft_stats = result.get("fulltext_restore_stats")
            if ft_stats is None and "fulltext_articles" in final_data:
                ft_stats = restore_fulltext_articles(final_data.get("fulltext_articles"))
            if isinstance(ft_stats, dict):
                restored_n = int(ft_stats.get("restored") or 0)
                skipped_n = int(ft_stats.get("skipped_existing") or 0)
                failed_n = int(ft_stats.get("failed") or 0)
                if restored_n or skipped_n or failed_n:
                    fulltext_note = tr(
                        "\n\nLinked full-text papers: {restored} restored, {skipped} kept existing, {failed} failed."
                    ).format(restored=restored_n, skipped=skipped_n, failed=failed_n)
                if hasattr(self, "_refresh_fulltext_links"):
                    self._refresh_fulltext_links()

            if "mcp_servers" in final_data:
                self.config.mcp_servers = final_data.get("mcp_servers", {}).copy()
            if "llm_configs" in final_data:
                self.llm_configs = final_data.get("llm_configs", []).copy()

            # 模型表只接受比本地更新的版本：旧备份里的表不应把刚识别出的新模型退回去。
            model_note = ""
            if "litellm_model_map" in final_data:
                from src.core.token_estimator import apply_model_map_snapshot
                status, detail = apply_model_map_snapshot(final_data.get("litellm_model_map"))
                if status == "applied":
                    model_note = tr("\n\nLiteLLM model table was updated from the bundle.")
                elif status == "skipped":
                    model_note = tr("\n\nLiteLLM model table in the bundle is older; kept the current one.")
                else:
                    model_note = tr("\n\nLiteLLM model table in the bundle was ignored.")
                    self.logger.warning("Imported LiteLLM model table rejected: %s", detail)
                if hasattr(self, "_update_model_meta_label"):
                    self._update_model_meta_label()

            self._load_current_settings(reload_from_disk=False)
            self._mark_unsaved()

            mode = result.get("mode", "unknown")
            pd.show_finish_state(
                True,
                tr("Import Successful"),
                tr("Configuration bundle ({mode}) has been loaded into the interface.\n\n"
                   "Please click 'Save Settings' at the bottom to apply these changes permanently.")
                .format(mode=mode) + fulltext_note + model_note
            )
            from src.ui.components.toast import ToastManager
            ToastManager().show(
                tr("Configuration imported to UI ({mode}). Please save to apply.").format(mode=mode),
                "success")
        except Exception as e:
            self.logger.error(f"Import application failed: {e}")
            from src.ui.components.dialog import StandardDialog
            StandardDialog(self.widget, tr("Import Error"),
                           tr("Failed to apply settings to UI:\n{err}").format(err=e)).exec()
