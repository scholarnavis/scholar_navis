"""WebDAV 备份相关的后台任务：列清单、上传、下载恢复。

上传任务刻意继承 :class:`src.task.config_task.ExportConfigTask`：序列化与
PBKDF2 加密沿用本地导出的唯一实现，这里只补一次 PUT。因此"本地 .json 备份"
与"WebDAV 上的备份"在字节层面同构，恢复时可以交给同一条导入链路处理。
"""

from __future__ import annotations

import logging
import os

from src.core.config_bundle import inspect_config_archive
from src.core.core_task import BackgroundTask
from src.core.safe_io import atomic_write_bytes
from src.core.webdav_backup import (
    RESTORE_STAGING_MODE,
    WebDAVClient,
    WebDAVError,
    backup_file_name,
    restore_staging_path,
)
from src.task.config_task import ExportConfigTask

logger = logging.getLogger("BackupTask")


class ListWebDAVBackupsTask(BackgroundTask):
    """连接备份源并列出远端备份文件。"""

    def _execute(self) -> dict:
        profile = self.kwargs.get("profile") or {}
        self.update_progress(15, "Connecting to the WebDAV server...")
        try:
            with WebDAVClient(profile) as client:
                client.ensure_dir()
                self.update_progress(65, "Listing remote backups...")
                files = client.list_backups()
        except WebDAVError as e:
            logger.warning("Listing WebDAV backups failed: %s", e)
            return {"success": False, "msg": str(e)}
        except Exception as e:          # noqa: BLE001 - 兜底，避免任务线程静默死掉
            logger.exception("Unexpected error while listing WebDAV backups")
            return {"success": False, "msg": f"Unexpected error: {e}"}

        self.update_progress(100, f"{len(files)} backup(s) found")
        return {"success": True, "files": files}


class UploadWebDAVBackupTask(ExportConfigTask):
    """打包为 ``.scfg`` 压缩归档（含可选原生 AES-256-GCM 加密）后上传到 WebDAV。"""

    def _execute(self) -> dict:
        archived = super()._execute()
        if not archived.get("success"):
            return archived

        archive_path = str(archived.get("path") or "")
        is_temp = bool(archived.get("temp_archive"))
        profile = self.kwargs.get("profile") or {}
        name = backup_file_name()
        try:
            if self.is_cancelled():
                raise InterruptedError("Backup upload cancelled by user.")

            if not archive_path or not os.path.isfile(archive_path) or os.path.getsize(archive_path) <= 0:
                return {"success": False, "msg": "Generated configuration archive is empty (0 bytes)."}

            from src.core.file_types import format_file_size

            self.update_progress(60, "Uploading backup to the WebDAV server...")

            def _on_upload_progress(sent: int, total: int):
                pct = 60 + int(38 * sent / max(1, total))
                self.update_progress(
                    min(98, pct),
                    f"Uploading ({format_file_size(sent)} / {format_file_size(total)})...",
                )

            try:
                with WebDAVClient(profile) as client:
                    client.ensure_dir()
                    client.upload_file(
                        name,
                        archive_path,
                        progress_cb=_on_upload_progress,
                        is_cancelled=self.is_cancelled,
                    )
            except InterruptedError:
                raise
            except WebDAVError as e:
                logger.warning("Uploading WebDAV backup failed: %s", e)
                return {"success": False, "msg": str(e)}
            except Exception as e:          # noqa: BLE001
                logger.exception("Unexpected error while uploading a WebDAV backup")
                return {"success": False, "msg": f"Unexpected error: {e}"}

            self.update_progress(100, "Backup uploaded")
            return {"success": True, "file": name, "mode": archived.get("mode", "plain")}
        finally:
            if is_temp and archive_path:
                try:
                    os.remove(archive_path)
                except OSError:
                    pass


class RestoreWebDAVBackupTask(BackgroundTask):
    """下载远端备份到本地暂存文件，交由既有导入流程处理。"""

    def _execute(self) -> dict:
        profile = self.kwargs.get("profile") or {}
        name = str(self.kwargs.get("name") or "")

        self.update_progress(20, "Downloading the selected backup...")
        try:
            with WebDAVClient(profile) as client:
                raw = client.download_bytes(name)
        except WebDAVError as e:
            logger.warning("Downloading WebDAV backup failed: %s", e)
            return {"success": False, "msg": str(e)}
        except Exception as e:          # noqa: BLE001
            logger.exception("Unexpected error while downloading a WebDAV backup")
            return {"success": False, "msg": f"Unexpected error: {e}"}

        if self.is_cancelled():
            raise InterruptedError("Backup download cancelled by user.")

        self.update_progress(70, "Validating the downloaded archive...")
        # 走 safe_io 的统一原子落盘口径（支持 .scfg 压缩归档与历史 .json），
        # 同时给导入流程一个稳定的本地路径
        path = restore_staging_path()
        try:
            atomic_write_bytes(path, raw, mode=RESTORE_STAGING_MODE)
        except OSError as e:
            return {"success": False, "msg": f"Failed to stage the backup locally: {e}"}

        try:
            inspect_config_archive(path)
        except Exception as e:
            try:
                os.remove(path)
            except OSError:
                pass
            return {"success": False, "msg": f"Invalid configuration archive: {e}"}

        self.update_progress(100, "Backup downloaded")
        return {"success": True, "path": path, "file": name}
