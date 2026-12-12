"""Tests for InternalTextViewer, InternalPDFViewer, DocumentSearchBarMixin, and external open path."""

import ast
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QLabel, QToolBar

from tests._helpers import ensure_qapp, use_language

ensure_qapp()

from src.core.platform_env import prepare_external_open_path
from src.ui.components.text_viewer import InternalTextViewer


class TestViewers(unittest.TestCase):
    def test_text_viewer_single_toolbar_no_translate_hint_and_i18n(self):
        with use_language("zh_CN"):
            viewer = InternalTextViewer()
            try:
                toolbars = viewer.findChildren(QToolBar)
                # 1 main toolbar + 1 hidden search toolbar
                self.assertEqual(len(toolbars), 2)
                main_tb = toolbars[0]
                self.assertFalse(viewer.toolBarBreak(viewer.search_toolbar))
                self.assertEqual(viewer.windowTitle(), "文本文档查看器")

                # No translation hint label remains
                labels = [lbl.text() for lbl in viewer.findChildren(QLabel)]
                for text in labels:
                    self.assertNotIn("Translate", text)
                    self.assertNotIn("翻译", text)

                self.assertEqual(viewer.act_zoom_in.toolTip(), "放大")
                self.assertEqual(viewer.act_zoom_out.toolTip(), "缩小")
                self.assertEqual(viewer.act_search.toolTip(), "搜索 (Ctrl+F)")
                self.assertEqual(viewer.act_open_sys.toolTip(), "在系统默认程序中打开")
                self.assertEqual(viewer.act_export.toolTip(), "导出文件")
                self.assertEqual(
                    viewer.search_input.placeholderText(),
                    "在文档中搜索（按回车查找下一个）…",
                )
                self.assertEqual(viewer.btn_do_search.text().strip(), "搜索")
                self.assertEqual(viewer.btn_find_prev.text().strip(), "上一个")
                self.assertEqual(viewer.btn_find_next.text().strip(), "下一个")
                self.assertEqual(viewer.btn_close_search.text().strip(), "关闭")
                # Main toolbar contains all 5 actions in one row
                action_texts = [a.text() for a in main_tb.actions() if not a.isSeparator()]
                self.assertEqual(
                    action_texts,
                    ["放大", "缩小", "搜索 (Ctrl+F)", "在系统默认程序中打开", "导出文件"],
                )
            finally:
                viewer.close()

    def test_text_viewer_open_system_app_preserves_markdown_filename_and_content(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            md_name = "陆地棉野生种质资源优势与前沿育种应用.md"
            md_path = os.path.join(tmpdir, md_name)
            md_body = "# 陆地棉野生种质资源优势与前沿育种应用\n\n正文内容测试。\n"
            with open(md_path, "w", encoding="utf-8") as f:
                f.write(md_body)

            viewer = InternalTextViewer()
            try:
                viewer.load_document(md_path, display_name=md_name)
                viewer.hide()
                with patch("src.ui.components.text_viewer.open_with_system", return_value=True) as mock_open:
                    viewer.open_system_app()
                    mock_open.assert_called_once()
                    called_target = mock_open.call_args.args[0]
                    self.assertEqual(called_target, os.path.abspath(md_path))
                    self.assertEqual(os.path.basename(called_target), md_name)
                    self.assertNotIn("scholar_navis_sys_", called_target)
                    self.assertFalse(called_target.startswith("file://"))
            finally:
                viewer.close()

    def test_prepare_external_open_path_extensionless_blob_uses_clean_filename(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            blob_path = os.path.join(tmpdir, "9f8e7d6c")
            content = "# 标题\n\n内容\n"
            with open(blob_path, "w", encoding="utf-8") as f:
                f.write(content)

            target = prepare_external_open_path(
                blob_path,
                display_name="陆地棉野生种质资源优势与前沿育种应用.md",
            )
            try:
                self.assertEqual(
                    os.path.basename(target),
                    "陆地棉野生种质资源优势与前沿育种应用.md",
                )
                self.assertNotIn("scholar_navis_sys_", target)
                with open(target, "r", encoding="utf-8") as f:
                    self.assertEqual(f.read(), content)
            finally:
                if os.path.exists(target):
                    os.remove(target)

    def test_prepare_external_open_path_keeps_direct_pdf_when_title_has_no_ext(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = os.path.join(tmpdir, "paper_2024.pdf")
            with open(pdf_path, "wb") as f:
                f.write(b"%PDF-1.4\n")

            target = prepare_external_open_path(
                pdf_path,
                display_name="Attention Is All You Need",
                default_ext=".pdf",
            )
            self.assertEqual(target, os.path.abspath(pdf_path))

    def test_pdf_viewer_source_cleaned_and_valid(self):
        pdf_viewer_path = Path("src/ui/components/pdf_viewer.py")
        source = pdf_viewer_path.read_text(encoding="utf-8")
        ast.parse(source, filename=str(pdf_viewer_path))
        self.assertNotIn("scholar_navis_sys_", source)
        self.assertNotIn("Translate", source)
        self.assertNotIn("sig_invoke_translator", source)
        self.assertIn("prepare_external_open_path", source)
        self.assertIn("open_with_system", source)
        self.assertIn('tr("Open in System")', source)


if __name__ == "__main__":
    unittest.main()
