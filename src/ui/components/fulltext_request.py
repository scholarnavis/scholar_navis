"""取全文窗口：付费墙论文请用户手动选择 PDF 并交回（任务线程同轮等待）。

为什么不再监听目录
------------------
旧实现会在“收件目录 + 用户配置的额外目录”里定时扫描 PDF，并按 DOI / 标题词自动
认领。目录一旦混进同领域的旧论文，认错文件的代价是模型读了另一篇、结论整段错位，
而用户完全看不出问题出在“自动认领”。现在只保留一件事：**用户自己选文件**，交回的
是哪份就是哪份（见 :mod:`src.core.fulltext_bridge` 的同轮会合通道）。

窗口不抢焦点 + 队列展示
----------------------
触发方式由上层决定：本窗口由调用方以非激活方式 ``show()``，同时发一条系统通知
（见 :mod:`src.ui.components.system_notify`）。用户点击通知时才把它拉到前台。
当多路工具/子 Agent 同时需要多篇全文时，由聊天页 FIFO 队列依次弹出，窗口顶部动态
显示队列进度（``第 X / Y 篇``），并支持“跳过剩余”一键释放队列中剩余请求。
"""

import logging
import os

from PySide6.QtCore import Qt, QSize, QStandardPaths, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QFrame, QHBoxLayout, QLabel, QVBoxLayout

from src.core.i18n import tr
from src.core.theme_manager import ThemeManager, strong_weight_css
from src.ui.components.copy_button import CopyButton
from src.ui.components.dialogs.base import BaseDialog

logger = logging.getLogger(__name__)

__all__ = ["FullTextRequestDialog"]


def _downloads_dir() -> str:
    """系统下载目录：文件选择框的起始位置（取不到时回退用户主目录）。"""
    return (QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.DownloadLocation)
        or os.path.expanduser("~"))


def _looks_like_pdf(path: str) -> bool:
    """粗校验：PDF 魔数出现在前 1KB 内（规范允许前面有少量垃圾）。"""
    try:
        with open(path, "rb") as f:
            return b"%PDF" in f.read(1024)
    except OSError:
        return False


def _has_text_layer(path: str) -> bool:
    """这份 PDF 是否带可抽取的文本层（纯扫描件没有）。

    窗口只交付“能读”的文件：整篇是扫描图时，任务线程解析为空、这一轮照样白等，
    而窗口在交付瞬间就关闭，用户连重选的入口都没有。只读前几页，几十毫秒。
    解析器不可用时返回 ``True``——判断不了就不要拦。
    """
    try:
        from src.core.pdf_text import probe_pdf

        _doi, head = probe_pdf(path)
        if str(head or "").strip():
            return True
        # 若本地无文本层但已启用 DeepSeek OCR，放行扫描版 PDF 交由云端 OCR 识别。
        from src.core.deepseek_tools import get_deepseek_ocr_mode
        return bool(get_deepseek_ocr_mode())
    except Exception as e:
        logger.debug("Text-layer probe unavailable for %s: %s", path, e)
        return True


class _DropZone(QFrame):
    """点一下就能选文件的虚线框（整窗拖拽见 ``FullTextRequestDialog.dropEvent``）。"""

    def __init__(self, on_click, parent=None):
        super().__init__(parent)
        self._on_click = on_click

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._on_click()
        super().mousePressEvent(event)


class FullTextRequestDialog(BaseDialog):
    """一次取一份全文：用户选择或拖入 PDF，交回后唤醒挂起的本轮生成（支持队列进度）。"""

    def __init__(self, parent=None, data=None, conversation_id="",
                 queue_index: int = 1, queue_total: int = 1):
        super().__init__(parent, title=tr("Full text needed"), width=560)
        self._data = dict(data or {})
        self._conversation_id = str(conversation_id or "")
        self._request_id = str(self._data.get("request_id") or "")
        self._queue_index = max(1, int(queue_index or 1))
        self._queue_total = max(self._queue_index, int(queue_total or 1))
        #: 用户点“跳过剩余”时由上层队列排干后续请求。
        self.skip_all = False
        #: 已交付（或已确认没有等待方）后不再重复通知等待方。
        self._settled = False
        self._build_ui()
        self.setAcceptDrops(True)
        self._apply_theme()
        self._ext_poll_timer = None
        self._start_external_settlement_watch()

    def _start_external_settlement_watch(self):
        """监听浏览器扩展等外部通道是否已提交该条全文请求；已解决则自动关闭本弹窗。"""
        if not self._conversation_id:
            return
        from PySide6.QtCore import QTimer
        from src.core import fulltext_bridge

        # 仅在当前确实存在挂起等待槽时才启用监听，避免离线 UI 预览/单元测试被误关。
        if not fulltext_bridge.pending(self._conversation_id, self._request_id or None):
            return

        timer = QTimer(self)
        timer.setInterval(500)

        def _check_settled():
            if self._settled:
                timer.stop()
                return
            if not fulltext_bridge.pending(self._conversation_id, self._request_id or None):
                timer.stop()
                self._settled = True
                logger.info(
                    "Full-text request settled externally (e.g. browser extension); closing picker (req=%s).",
                    self._request_id or "default",
                )
                self.accept()

        timer.timeout.connect(_check_settled)
        timer.start()
        self._ext_poll_timer = timer

    # ------------------------------------------------------------------ 构建

    def _build_ui(self):
        title = str(self._data.get("title") or "").strip()
        doi = str(self._data.get("doi") or "").strip()
        url = str(self._data.get("url") or "").strip()

        self.lbl_queue = QLabel("")
        self.lbl_queue.setWordWrap(True)
        self.lbl_queue.setObjectName("FulltextQueueBadge")
        self.lbl_queue.setVisible(False)
        self.content_layout.addWidget(self.lbl_queue)

        # 不要说“付费墙”：自动下载失败可能是出版社 WAF 拦截，与是否付费无关。
        # 具体原因由下方 note/reason 另行说明。
        head = QLabel(tr(
            "The answer needs the full text of this paper. Download the PDF in "
            "your browser, then hand it over here."))
        head.setWordWrap(True)
        head.setObjectName("FulltextMeta")
        self.content_layout.addWidget(head)

        self.btn_copy_title = None
        self.btn_copy_doi = None

        paper = QLabel(title or doi or url or tr("(no title provided)"))
        paper.setWordWrap(True)
        paper.setObjectName("FulltextPaper")
        paper.setTextInteractionFlags(Qt.TextSelectableByMouse)
        if title:
            title_row = QHBoxLayout()
            title_row.setContentsMargins(0, 0, 0, 0)
            title_row.setSpacing(8)
            title_row.addWidget(paper, 1)
            self.btn_copy_title = self._make_mini_copy_button(
                provider=lambda t=title: t,
                tooltip=tr("Copy title"),
            )
            title_row.addWidget(self.btn_copy_title, 0, Qt.AlignTop)
            self.content_layout.addLayout(title_row)
        else:
            self.content_layout.addWidget(paper)

        meta_text = " · ".join(p for p in (f"DOI: {doi}" if doi else "", url) if p)
        self.lbl_meta = QLabel(meta_text or tr("(no DOI or link provided)"))
        self.lbl_meta.setWordWrap(True)
        self.lbl_meta.setObjectName("FulltextMeta")
        self.lbl_meta.setTextInteractionFlags(Qt.TextSelectableByMouse)
        if doi or url:
            meta_row = QHBoxLayout()
            meta_row.setContentsMargins(0, 0, 0, 0)
            meta_row.setSpacing(8)
            meta_row.addWidget(self.lbl_meta, 1)
            copy_val = doi if doi else url
            copy_tip = tr("Copy DOI") if doi else tr("Copy link")
            self.btn_copy_doi = self._make_mini_copy_button(
                provider=lambda v=copy_val: v,
                tooltip=copy_tip,
            )
            meta_row.addWidget(self.btn_copy_doi, 0, Qt.AlignTop)
            self.content_layout.addLayout(meta_row)
        else:
            self.content_layout.addWidget(self.lbl_meta)

        # reason = 模型自己写的“为什么需要它”；note = 自动升级带来的“为什么没拿到”
        # （已是完整句子，不再套 "Needed for:"）。两者只显示一条，优先 reason。
        reason = str(self._data.get("reason") or "").strip()
        note = str(self._data.get("note") or "").strip()
        detail = (tr("Needed for: {reason}").format(reason=reason) if reason
                  else note)
        if detail:
            self.lbl_reason = QLabel(detail)
            self.lbl_reason.setWordWrap(True)
            self.lbl_reason.setObjectName("FulltextMeta")
            self.lbl_reason.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.content_layout.addWidget(self.lbl_reason)

        self.drop_zone = _DropZone(self._pick_file)
        self.drop_zone.setObjectName("FulltextDropZone")
        self.drop_zone.setCursor(Qt.PointingHandCursor)
        self.drop_zone.setMinimumHeight(84)
        zone_layout = QVBoxLayout(self.drop_zone)
        zone_layout.setContentsMargins(12, 12, 12, 12)
        self.lbl_drop = QLabel(tr("Drop the downloaded PDF here\n"
                                  "or pick it from disk"))
        self.lbl_drop.setWordWrap(True)
        self.lbl_drop.setAlignment(Qt.AlignCenter)
        self.lbl_drop.setObjectName("FulltextDropHint")
        zone_layout.addWidget(self.lbl_drop)
        self.content_layout.addWidget(self.drop_zone)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.setObjectName("FulltextStatus")
        self.status_label.setVisible(False)
        self.content_layout.addWidget(self.status_label)

        self.btn_skip_all = self.add_button(tr("Skip Remaining"), self._on_skip_all)
        self.btn_skip_all.setVisible(False)
        btn_cancel = self.add_button(tr("Cancel"), self._on_cancel)
        btn_cancel.setFixedWidth(90)
        if url or doi:
            btn_open = self.add_button(tr("Open Page"), self._open_page)
            btn_open.setFixedWidth(100)
        btn_pick = self.add_button(tr("Choose PDF"), self._pick_file, is_primary=True)
        btn_pick.setFixedWidth(112)

        self.set_queue_status(self._queue_index, self._queue_total)

    def _make_mini_copy_button(self, *, provider, tooltip: str) -> CopyButton:
        """创建紧凑型迷你复制按钮（仅显示小图标 + 悬停提示，复制后短时显示 ✓）。"""
        btn = CopyButton("", copied_text="✓", provider=provider, parent=self)
        btn.setObjectName("FulltextMiniCopy")
        btn.setToolTip(tooltip)
        btn.setIconSize(QSize(13, 13))
        btn.setFixedSize(26, 24)
        return btn

    def set_queue_status(self, current_index: int, total_count: int) -> None:
        """动态刷新队列进度提示与“跳过剩余”按钮可见性。"""
        self._queue_index = max(1, int(current_index or 1))
        self._queue_total = max(self._queue_index, int(total_count or 1))
        remaining = max(0, self._queue_total - self._queue_index)
        if self._queue_total > 1:
            if remaining > 0:
                text = tr("Queue: {current} / {total} ({remaining} more waiting)").format(
                    current=self._queue_index,
                    total=self._queue_total,
                    remaining=remaining,
                )
            else:
                text = tr("Queue: {current} / {total} (last in queue)").format(
                    current=self._queue_index,
                    total=self._queue_total,
                )
            self.lbl_queue.setText(text)
            self.lbl_queue.setVisible(True)
        else:
            self.lbl_queue.setText("")
            self.lbl_queue.setVisible(False)
        self.btn_skip_all.setVisible(remaining > 0)

    def _apply_theme(self):
        super()._apply_theme()
        tm = ThemeManager()
        # 追加在基类样式之后：这些 objectName 只有本窗口用。
        self.setStyleSheet(self.styleSheet() + f"""
            QFrame#FulltextDropZone {{
                background-color: {tm.color('bg_input')};
                border: 1px dashed {tm.color('border')};
                border-radius: 8px;
            }}
            QFrame#FulltextDropZone:hover {{ border: 1px dashed {tm.color('accent')}; }}
            QLabel#FulltextPaper {{
                color: {tm.color('text_main')}; font-size: 14px;
                font-weight: {strong_weight_css()}; border: none; background: transparent;
            }}
            QLabel#FulltextQueueBadge {{
                color: {tm.color('accent')}; font-size: 12px;
                font-weight: {strong_weight_css()}; border: none; background: transparent;
            }}
            QLabel#FulltextMeta, QLabel#FulltextDropHint {{
                color: {tm.color('text_muted')}; font-size: 12px;
                border: none; background: transparent;
            }}
            QPushButton#FulltextMiniCopy {{
                background: transparent;
                color: {tm.color('text_muted')};
                border: 1px solid transparent;
                border-radius: 4px;
                padding: 0px;
                font-size: 12px;
            }}
            QPushButton#FulltextMiniCopy:hover {{
                background-color: {tm.color('bg_input')};
                border: 1px solid {tm.color('border')};
                color: {tm.color('text_main')};
            }}
        """)
        copy_icon = tm.icon("copy", "text_muted")
        for btn in (getattr(self, "btn_copy_title", None), getattr(self, "btn_copy_doi", None)):
            if btn is not None:
                btn.setIcon(copy_icon)

    # ------------------------------------------------------------------ 交付

    def _set_status(self, text: str, error: bool = False):
        color = ThemeManager().color('warning' if error else 'text_muted')
        self.status_label.setStyleSheet(
            f"color: {color}; font-size: 12px; border: none; background: transparent;")
        self.status_label.setText(text)
        self.status_label.setVisible(bool(text))

    def _deliver(self, path: str):
        """把 PDF 交回挂起的任务线程；交付成功即关窗。"""
        if self._settled:
            return
        path = os.path.abspath(str(path or ""))
        if not path.lower().endswith(".pdf") or not os.path.isfile(path):
            self._set_status(
                tr("That is not a readable PDF file: {name}").format(
                    name=os.path.basename(path or "-")), error=True)
            return
        # 0 字节 / 还在写入的文件先挡住：交给任务只会换来一次“PDF 无法解析”，
        # 而那时窗口已经关了，用户连重选的入口都没有。
        if not _looks_like_pdf(path):
            self._set_status(
                tr("This file is not a complete PDF yet: {name} "
                   "(the download may still be running)").format(
                    name=os.path.basename(path)), error=True)
            return
        # 纯扫描件没有文字层，交回只会让这一轮白等：当场说明并留在窗口里让用户重选。
        if not _has_text_layer(path):
            logger.info("Provided PDF has no text layer: %s", os.path.basename(path))
            self._set_status(
                tr("This PDF has no text layer (it looks like a scan), so its text "
                   "cannot be read. Please download the publisher's text PDF instead."),
                error=True)
            return

        from src.core import fulltext_bridge

        if not fulltext_bridge.signal(
            self._conversation_id, True, path,
            request_id=self._request_id or None,
        ):
            # 等待点已经不在了（多为用户中途终止了本次生成）：如实说明，别把文件默默吞掉。
            logger.info("Full-text PDF not accepted (no waiter) for conversation %s.",
                        self._conversation_id)
            self._set_status(
                tr("This run is no longer waiting for the full text (it may have "
                   "been stopped or timed out). Send the PDF as an attachment instead."),
                error=True)
            self._settled = True
            return

        logger.info("Full-text PDF handed over: %s (conversation=%s, req=%s).",
                    os.path.basename(path), self._conversation_id,
                    self._request_id or "default")
        self._settled = True
        self.accept()

    def _cancel_pending(self, message: str = "the user closed the picker without a file"):
        """告知等待方“用户没给文件”，避免任务线程白等到超时。"""
        if self._settled or not self._conversation_id:
            return
        self._settled = True
        from src.core import fulltext_bridge

        fulltext_bridge.signal(
            self._conversation_id, False, "", message,
            request_id=self._request_id or None,
        )

    def _on_cancel(self):
        self._cancel_pending()
        self.reject()

    def _on_skip_all(self):
        self.skip_all = True
        self._cancel_pending("the user skipped all remaining full-text requests")
        self.reject()

    def closeEvent(self, event):
        if getattr(self, "_ext_poll_timer", None) is not None:
            self._ext_poll_timer.stop()
        self._cancel_pending()
        super().closeEvent(event)

    # ------------------------------------------------------------------ 取文件

    def _pick_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Choose the paper's PDF"), _downloads_dir(), "PDF (*.pdf)")
        if path:
            self._deliver(path)

    def _open_page(self):
        url = str(self._data.get("url") or "").strip()
        doi = str(self._data.get("doi") or "").strip()
        target = url or (f"https://doi.org/{doi}" if doi else "")
        if not target:
            return
        logger.info("Opening the paper page for the full-text request: %s", target[:120])
        QDesktopServices.openUrl(QUrl(target))

    # ------------------------------------------------------------------ 拖拽

    @staticmethod
    def _first_pdf(event) -> str:
        mime = event.mimeData() if event is not None else None
        if mime is None or not mime.hasUrls():
            return ""
        for url in mime.urls():
            local = url.toLocalFile()
            if local and local.lower().endswith(".pdf"):
                return local
        return ""

    def dragEnterEvent(self, event):
        if self._first_pdf(event):
            event.acceptProposedAction()

    def dropEvent(self, event):
        path = self._first_pdf(event)
        if not path:
            return
        event.acceptProposedAction()
        self._deliver(path)
