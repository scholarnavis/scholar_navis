"""Unit tests for browser extension store metadata, launcher safety, and Settings UI."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests._helpers import ensure_qapp, use_language


class TestExtensionStore(unittest.TestCase):
    def test_store_url_resolution_and_host_allowlist(self):
        from src.core import extension_store

        # Built-in ID resolution
        with (
            mock.patch.object(extension_store, "CHROME_WEB_STORE_ID", "a" * 32),
            mock.patch.object(extension_store, "EDGE_ADDONS_ID", "b" * 32),
            mock.patch.dict(os.environ, {}, clear=False),
        ):
            chrome_url = extension_store.get_store_url("chrome")
            edge_url = extension_store.get_store_url("edge")
            self.assertEqual(
                chrome_url,
                f"https://chromewebstore.google.com/detail/scholar-navis-web-guide/{'a' * 32}",
            )
            self.assertEqual(
                edge_url,
                f"https://microsoftedge.microsoft.com/addons/detail/scholar-navis-web-guide/{'b' * 32}",
            )

        # Untrusted host in settings or env must be rejected
        bad_settings = {
            "chrome_extension_store_url": "https://evil.example.com/fake.crx",
            "edge_extension_store_url": "http://microsoftedge.microsoft.com/addons/detail/x",
        }
        with (
            mock.patch.object(extension_store, "CHROME_WEB_STORE_ID", ""),
            mock.patch.object(extension_store, "EDGE_ADDONS_ID", ""),
        ):
            self.assertEqual(extension_store.get_store_url("chrome", settings=bad_settings), "")
            self.assertEqual(extension_store.get_store_url("edge", settings=bad_settings), "")

        # Official store HTTPS URL in settings is accepted
        good_settings = {
            "chrome_extension_store_url": "https://chromewebstore.google.com/detail/scholar-navis/xyz",
            "edge_extension_store_url": "https://microsoftedge.microsoft.com/addons/detail/scholar-navis/abc",
        }
        self.assertEqual(
            extension_store.get_store_url("chrome", settings=good_settings),
            good_settings["chrome_extension_store_url"],
        )
        self.assertEqual(
            extension_store.get_store_url("edge", settings=good_settings),
            good_settings["edge_extension_store_url"],
        )

    def test_open_store_page_blocks_non_official_url_and_launches_browser(self):
        from src.core import extension_store

        ok, msg = extension_store.open_store_page("chrome", "https://malicious.example/install")
        self.assertFalse(ok)
        self.assertIn("non-official", msg)

        official = "https://chromewebstore.google.com/detail/scholar-navis-web-guide/abcdef"
        with (
            mock.patch.object(extension_store, "detect_browser_executable", return_value=""),
            mock.patch("src.core.extension_store.webbrowser.open", return_value=True) as m_open,
        ):
            ok2, detail = extension_store.open_store_page("chrome", official)
            self.assertTrue(ok2)
            self.assertEqual(detail, "default-browser")
            m_open.assert_called_once_with(official, new=2)

    def test_local_extension_dir_version_and_store_assets(self):
        from build_support import pack_extension
        from src.core import extension_store

        ext_dir = extension_store.find_local_extension_dir()
        self.assertIsNotNone(ext_dir)
        self.assertTrue((ext_dir / "manifest.json").is_file())
        self.assertEqual(extension_store.read_local_extension_version(), "1.1.0")

        with tempfile.TemporaryDirectory() as tmp:
            assets = pack_extension.export_store_assets(Path(tmp))
            names = {p.name for p in assets}
            self.assertIn("chrome_store_icon_128x128.png", names)
            self.assertIn("edge_store_logo_300x300.png", names)

    def test_settings_api_section_install_buttons_and_i18n(self):
        ensure_qapp()
        from PySide6.QtWidgets import QVBoxLayout, QWidget
        from src.core.i18n import tr
        from src.tools.settings_sections.env_section import EnvSectionMixin

        class _Harness(EnvSectionMixin):
            def __init__(self, user_settings):
                self.config = type("Cfg", (), {"user_settings": dict(user_settings)})()
                self.widget = QWidget()
                self.layout = QVBoxLayout(self.widget)

        with use_language("zh_CN"):
            for key in (
                "Browser Extension:",
                "Install for Chrome",
                "Install for Edge",
                "Local / Offline Install",
                "Chrome Web Store",
                "Microsoft Edge Add-ons",
                "Open Extension Folder",
            ):
                self.assertNotEqual(tr(key), key, f"Missing zh_CN translation for {key!r}")

            h = _Harness({
                "chrome_extension_store_url": "https://chromewebstore.google.com/detail/scholar-navis/test123",
            })
            h.init_api_server_section()
            try:
                self.assertEqual(h.btn_install_chrome_ext.text(), "安装 Chrome 扩展")
                self.assertEqual(h.btn_install_edge_ext.text(), "安装 Edge 扩展")
                self.assertEqual(h.btn_local_browser_ext.text(), "本地 / 离线安装")

                with (
                    mock.patch("src.core.extension_store.open_store_page", return_value=(True, "chrome")) as m_open,
                    mock.patch("src.ui.components.toast.ToastManager.show"),
                ):
                    h._on_install_browser_extension("chrome")
                    m_open.assert_called_once_with(
                        "chrome",
                        "https://chromewebstore.google.com/detail/scholar-navis/test123",
                    )
                    self.assertIn("Chrome 应用商店", h.lbl_ext_install_status.text())

                # Edge URL not configured yet -> opens local/offline guide dialog instead of failing
                with mock.patch.object(h, "_show_extension_install_dialog") as m_dlg:
                    h._on_install_browser_extension("edge")
                    m_dlg.assert_called_once_with(preferred_browser="edge", store_pending=True)
            finally:
                h.widget.deleteLater()


if __name__ == "__main__":
    unittest.main()
