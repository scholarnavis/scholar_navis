import logging
import os
import tempfile

from src.core.config_bundle import read_config_archive, write_config_archive
from src.core.core_task import BackgroundTask


logger = logging.getLogger("ConfigTask")


class ExportConfigTask(BackgroundTask):
    """
    Handles .scfg compressed archive creation and optional native AES-256-GCM
    encryption in the background.
    """
    def _execute(self) -> dict:
        bundle = dict(self.kwargs.get("bundle") or {})
        password = self.kwargs.get("password")  # Optional
        include_fulltext = bool(self.kwargs.get("include_fulltext", False))
        path = str(self.kwargs.get("path") or "").strip()

        created_temp = False
        if not path:
            fd, path = tempfile.mkstemp(prefix="scholar_navis_export_", suffix=".scfg")
            os.close(fd)
            created_temp = True

        try:
            res = write_config_archive(
                path,
                bundle,
                password=password,
                include_fulltext=include_fulltext,
                progress_cb=self.update_progress,
                is_cancelled=self.is_cancelled,
            )
            res["temp_archive"] = created_temp
            return res
        except InterruptedError:
            if created_temp:
                try:
                    os.remove(path)
                except OSError:
                    pass
            raise
        except Exception as e:
            if created_temp:
                try:
                    os.remove(path)
                except OSError:
                    pass
            logger.error("Config archive export failed: %s", e)
            return {"success": False, "msg": f"Export failed: {str(e)}"}


class ImportConfigTask(BackgroundTask):
    """
    Handles reading and decrypting .scfg compressed archives (as well as
    legacy .json bundles) in the background.
    """

    def _execute(self) -> dict:
        path = str(self.kwargs.get("path") or "")
        password = self.kwargs.get("password")
        return read_config_archive(
            path,
            password=password,
            progress_cb=self.update_progress,
            is_cancelled=self.is_cancelled,
        )