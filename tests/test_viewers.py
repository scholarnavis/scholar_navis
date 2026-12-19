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

    def test_csv_tsv_renders_as_virtualized_table_with_sort_filter_copy_and_large_file_speed(self):
        import time
        from PySide6.QtCore import Qt

        self.assertEqual(InternalTextViewer._resolve_render_mode("csv", "data.csv"), "table")
        self.assertEqual(InternalTextViewer._resolve_render_mode("tsv", "data.tsv"), "table")

        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = os.path.join(tmpdir, "genes.csv")
            with open(csv_path, "w", encoding="utf-8") as f:
                f.write('Row_ID,GeneID,Aliases,Score\n')
                f.write('10,Os01g01,"FH1,ATFH1,AFH1",2.5\n')
                f.write('2,Os02g02,WAK10,10.0\n')
                f.write('1,Os03g03,DMC1,0.05\n')

            viewer = InternalTextViewer()
            try:
                viewer.load_document(csv_path, display_name="genes.csv")
                viewer.hide()
                self.assertTrue(viewer._showing_table)
                self.assertIs(viewer.stack.currentWidget(), viewer._table_page)
                self.assertEqual(viewer.table_model.rowCount(), 3)
                self.assertEqual(viewer.table_model.columnCount(), 4)
                # Quoted comma stays inside a single cell
                self.assertEqual(
                    viewer.table_model.data(viewer.table_model.index(0, 2)),
                    "FH1,ATFH1,AFH1",
                )

                # Numeric-aware sorting: 1 < 2 < 10 (not lexicographical "1" < "10" < "2")
                viewer.table_model.sort(0, Qt.AscendingOrder)
                ordered_ids = [
                    viewer.table_model.data(viewer.table_model.index(r, 0)) for r in range(3)
                ]
                self.assertEqual(ordered_ids, ["1", "2", "10"])

                # Search filters rows and selects matching cell
                viewer.search_input.setText("WAK10")
                viewer._do_search(forward=True)
                self.assertEqual(viewer.table_model.rowCount(), 1)
                self.assertEqual(viewer.table_model.data(viewer.table_model.index(0, 1)), "Os02g02")

                viewer._clear_search()
                self.assertEqual(viewer.table_model.rowCount(), 3)

                # Toggle to lazy-loaded Raw Text and back to Table View
                viewer._toggle_table_raw_view()
                self.assertFalse(viewer._showing_table)
                self.assertIs(viewer.stack.currentWidget(), viewer.text_browser)
                self.assertIn("FH1,ATFH1,AFH1", viewer.text_browser.toPlainText())
                viewer._toggle_table_raw_view()
                self.assertTrue(viewer._showing_table)

                # Large-file benchmark: 50,000 rows load + numeric sort + filter < 4s
                big_tsv = os.path.join(tmpdir, "big_50k.tsv")
                with open(big_tsv, "w", encoding="utf-8") as f:
                    f.write("ID\tGene\tLogFC\tPVal\n")
                    for i in range(50_000):
                        f.write(f"{50000 - i}\tGene_{i}\t{(i % 100) / 10.0}\t1e-{(i % 9) + 1}\n")
                t0 = time.perf_counter()
                viewer.load_document(big_tsv, display_name="big_50k.tsv")
                viewer.hide()
                viewer.table_model.sort(0, Qt.AscendingOrder)
                hits = viewer.table_model.set_filter("Gene_4999")
                elapsed = time.perf_counter() - t0
                self.assertEqual(viewer.table_model.total_row_count, 50_000)
                self.assertGreater(hits, 0)
                self.assertLess(elapsed, 4.0)
            finally:
                viewer.close()

    def test_diff_viewer_mode_narrow_margins_and_responsive_image_scaling(self):
        from PySide6.QtGui import QImage, QColor
        from src.core.file_types import DIFF_EXTS, TEXT_VIEWER_EXTS
        from src.ui.components.chat_bubble import CodeBlockWidget
        from src.ui.components.diff_renderer import diff_stats, render_diff_html

        self.assertIn("diff", TEXT_VIEWER_EXTS)
        self.assertIn("patch", TEXT_VIEWER_EXTS)
        self.assertIn("diff", DIFF_EXTS)
        self.assertEqual(InternalTextViewer._resolve_render_mode("diff", "changes.diff"), "diff")
        self.assertEqual(InternalTextViewer._resolve_render_mode("patch", "fix.patch"), "diff")

        sample_diff = (
            "--- a/protocol.md\n"
            "+++ b/protocol.md\n"
            "@@ -1,3 +1,4 @@\n"
            " # Protocol\n"
            "-Sample size: 24 plants.\n"
            "+Sample size: 98 plants (split into P0a and P0b).\n"
            "+Added micro-dot marking.\n"
        )
        added, removed, hunks = diff_stats(sample_diff)
        self.assertEqual((added, removed, hunks), (2, 1, 1))
        diff_html = render_diff_html(sample_diff, show_line_numbers=True, wrap_lines=True)
        self.assertIn("protocol.md", diff_html)
        self.assertIn("<table", diff_html)

        # CodeBlockWidget: diff badge + wrap + raw copy + sync_layout(force=True) compatibility
        cb = CodeBlockWidget()
        try:
            cb.set_content(f'<pre><code class="language-diff">{sample_diff}</code></pre>')
            self.assertEqual(cb.lbl_lang.text(), "diff")
            self.assertIn("+2", cb.lbl_diff_stats.text())
            self.assertIn("-1", cb.lbl_diff_stats.text())
            self.assertEqual(cb._raw_code_text.strip(), sample_diff.strip())
            cb.sync_layout(force=True)
        finally:
            cb.deleteLater()

        with tempfile.TemporaryDirectory() as tmpdir:
            # 1) .diff file opens in Diff View and toggles cleanly to Raw Text
            diff_path = os.path.join(tmpdir, "plan.diff")
            with open(diff_path, "w", encoding="utf-8") as f:
                f.write(sample_diff)

            # 2) Markdown file with oversized 2400x1200 image + Word narrow margins
            big_img_path = os.path.join(tmpdir, "wide_figure.png")
            img = QImage(2400, 1200, QImage.Format_RGB32)
            img.fill(QColor("#336699"))
            self.assertTrue(img.save(big_img_path, "PNG"))

            md_path = os.path.join(tmpdir, "report.md")
            with open(md_path, "w", encoding="utf-8") as f:
                f.write("# 实验方案\n\n![广角成像示意图](wide_figure.png)\n")

            viewer = InternalTextViewer()
            viewer.resize(860, 700)
            try:
                viewer.load_document(diff_path, display_name="plan.diff")
                viewer.hide()
                self.assertTrue(viewer._is_diff_file)
                self.assertTrue(viewer._showing_diff_rendered)
                self.assertIn("plan.diff", viewer.text_browser.toPlainText())
                viewer._toggle_table_raw_view()
                self.assertFalse(viewer._showing_diff_rendered)
                viewer._toggle_table_raw_view()
                self.assertTrue(viewer._showing_diff_rendered)

                viewer.load_document(md_path, display_name="report.md")
                viewer.hide()
                root_fmt = viewer.text_browser.document().rootFrame().frameFormat()
                self.assertGreaterEqual(root_fmt.leftMargin(), 18.0)
                self.assertGreaterEqual(root_fmt.rightMargin(), 18.0)
                self.assertGreaterEqual(root_fmt.topMargin(), 20.0)

                # Oversized 2400px image must be scaled down to fit inside page margins
                max_w = viewer.text_browser.max_image_width()
                found_widths = []
                blk = viewer.text_browser.document().begin()
                while blk.isValid():
                    it = blk.begin()
                    while not it.atEnd():
                        frag = it.fragment()
                        if frag.isValid() and frag.charFormat().isImageFormat():
                            found_widths.append(frag.charFormat().toImageFormat().width())
                        it += 1
                    blk = blk.next()
                self.assertEqual(len(found_widths), 1)
                self.assertLessEqual(found_widths[0], max_w + 1.0)
                self.assertGreater(found_widths[0], 100.0)
            finally:
                viewer.close()

    def test_developer_render_preview_includes_diff_code_block_and_diff_fixture(self):
        from src.ui.components.developer_dialog import DeveloperDialog

        logs = []
        dispatched = []
        dlg = DeveloperDialog.__new__(DeveloperDialog)
        dlg._log = lambda msg, level="INFO": logs.append((level, msg))
        dlg.main_window = type(
            "MW",
            (),
            {
                "route_dev_conversation": lambda _self, note, user, ai, refs: dispatched.append(
                    (note, user, ai, refs)
                )
            },
        )()
        dlg._test_render_preview()

        fails = [(lvl, msg) for lvl, msg in logs if lvl == "FAIL"]
        self.assertEqual(fails, [], f"Render Preview FAILs: {fails}")
        self.assertEqual(len(dispatched), 1)
        ai_text = dispatched[0][2]
        self.assertIn("```diff", ai_text)
        self.assertIn("render_preview_demo.diff", ai_text)

        # show_dev_note must render as a clean rich-HTML note, NOT a MSG_ERROR "Generation Terminated" card
        from PySide6.QtWidgets import QTextBrowser
        from src.tools.chat_conversation import ChatConversation
        from src.ui.components.chat_bubble import ChatBubbleWidget

        conv = ChatConversation("22334455667788992233445566778899")
        ui = conv.get_ui_widget()
        try:
            bubble = conv.show_dev_note("Developer test: <b>Render Preview</b> — fake chat.")
            self.assertEqual(bubble.msg_type, ChatBubbleWidget.MSG_AI)
            self.assertIsNone(getattr(bubble, "_error_panel", None))
            plain = "\n".join(tb.toPlainText() for tb in bubble.findChildren(QTextBrowser))
            self.assertIn("Render Preview", plain)
            self.assertNotIn("<b>", plain)
        finally:
            conv.shutdown()
            ui.deleteLater()


if __name__ == "__main__":
    unittest.main()
