"""Pure Python tests for i18n keys and translation table integrity."""

import unittest

from src.core.i18n import tr
from src.core.locales import TRANSLATIONS
from tests._helpers import use_language


class TestI18n(unittest.TestCase):
    def test_zh_cn_table_non_empty_and_strings(self):
        table = TRANSLATIONS.get("zh_CN")
        self.assertIsInstance(table, dict)
        self.assertGreater(len(table), 100)
        for key, val in table.items():
            self.assertIsInstance(key, str)
            self.assertIsInstance(val, str)
            self.assertTrue(key, "Empty translation key found")
            self.assertTrue(val, f"Empty translation value for key {key!r}")

    def test_ask_user_and_pause_strings_localized(self):
        pause_key = "Paused for your input — answer the question card above and the task will continue."
        with use_language("en"):
            self.assertEqual(tr("Submitted"), "Submitted")
            self.assertEqual(tr("Your answer: {answer}").format(answer="Rice"), "Your answer: Rice")
            self.assertEqual(tr(pause_key), pause_key)

        with use_language("zh_CN"):
            self.assertEqual(tr("Submitted"), "已提交")
            self.assertEqual(tr("Your answer: {answer}").format(answer="水稻"), "你的回答：水稻")
            zh_pause = tr(pause_key)
            self.assertNotEqual(zh_pause, pause_key)
            self.assertIn("已暂停", zh_pause)

    def test_document_viewer_and_search_strings_localized(self):
        viewer_keys = [
            "Text Document Viewer",
            "Text Viewer - {name}",
            "Advanced PDF Viewer",
            "Advanced PDF Viewer - {name}",
            "Zoom In",
            "Zoom Out",
            "Open in System",
            "Export File",
            "Export Full PDF",
            "Search (Ctrl+F)",
            "Export Original File",
            "Export Original PDF",
            "All Files (*.*)",
            "Search in document (Enter to find next)...",
            "Search",
            "Prev",
            "Next",
            "Close",
        ]
        with use_language("zh_CN"):
            for key in viewer_keys:
                translated = tr(key)
                self.assertNotEqual(translated, key, f"Missing zh_CN translation for {key!r}")

    def test_welcome_dialog_and_tabs_strings_localized(self):
        keys = [
            "Welcome to Scholar Navis",
            "Local-First Scientific Research Workbench & Browser Co-Pilot",
            "Core Capabilities",
            "OA & Non-OA Full-Text + Evidence Gate:",
            "Authenticated Browser Co-Pilot & 25 Bio Tools:",
            "Built-In Python Sandbox & Standard MCP Server:",
            "Quick Setup & Free API Keys",
            "Delete All Tabs",
            "Copy Stdio Config",
            "Copy HTTP Config",
            "Main Model:",
            "Max Context (Input):",
            "Not configured (set in Global Settings)",
            "Follow main model provider",
            "Follow main model",
        ]
        with use_language("zh_CN"):
            for key in keys:
                translated = tr(key)
                self.assertNotEqual(translated, key, f"Missing zh_CN translation for {key!r}")

    def test_api_keys_hint_template_localized(self):
        from src.tools.settings_sections.env_section import EnvSectionMixin

        tmpl = EnvSectionMixin._API_HINT_TEMPLATE
        with use_language("zh_CN"):
            zh = tr(tmpl)
            self.assertNotEqual(zh, tmpl)
            self.assertIn("NCBI 速率限制", zh)
            self.assertIn("<b>必须</b>", zh)
            self.assertNotIn("**必须**", zh)
            self.assertIn("说明与 API 密钥", zh)
            self.assertIn("申请 NCBI 密钥", zh)
            self.assertIn("获取 OpenAlex API 密钥", zh)
            self.assertIn("申请 S2 密钥", zh)

    def test_unsaved_changes_and_common_dialogs_localized(self):
        from tests._helpers import ensure_qapp
        ensure_qapp()
        from PySide6.QtWidgets import QPushButton
        from src.ui.components.dialogs.common import UnsavedChangesDialog

        keys = [
            "Preparing the workspace...",
            "OK",
            "Unsaved Modifications",
            "Revert Changes",
            "Save Settings",
            "Changes reverted to the last saved state.",
            "Export Security",
            "Encrypted Bundle Detected",
            "Add Custom Model",
            "Chat Typography",
            "Restore Defaults",
            "Apply",
            "Discard Changes",
            "Keep Editing",
            "Parameters",
            "Live preview",
        ]
        with use_language("zh_CN"):
            for key in keys:
                translated = tr(key)
                self.assertNotEqual(translated, key, f"Missing zh_CN translation for {key!r}")

            dlg = UnsavedChangesDialog(None)
            try:
                self.assertEqual(dlg.windowTitle(), "存在未保存的更改")
                btn_texts = {b.text() for b in dlg.findChildren(QPushButton)}
                self.assertIn("撤销更改", btn_texts)
                self.assertIn("保存设置", btn_texts)
                self.assertIn("关闭", btn_texts)
            finally:
                dlg.deleteLater()


if __name__ == "__main__":
    unittest.main()
