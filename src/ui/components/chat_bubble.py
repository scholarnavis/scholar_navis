import hashlib
import html
import logging
import math
import os
import re
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

from PySide6.QtCore import Qt, Signal, QEvent, QPoint, QTimer, QSize, QRect, QRectF
from PySide6.QtGui import (QBrush, QColor, QCursor, QGuiApplication, QImageReader, QPainter, QPixmap,
                           QTextBlockFormat, QTextCharFormat, QTextCursor, QTextFormat,
                           QFont)
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                               QTextEdit, QPushButton, QFrame, QSizePolicy, QMenu, QScrollArea, QTextBrowser)

from src.core.bookmarks import (ANCHOR_TEXT_MAX, CONTEXT_LEN, find_anchor,
                                normalize_bookmarks, normalize_plain)
from src.core.chat_assets import (STATUS_LEGACY, STATUS_MISSING, STATUS_STORE_LOST,
                                  STATUS_TOO_LARGE, STATUS_TOTAL_LIMIT)
from src.core.chat_typography import read as read_typography, scope_values
from src.core.config_manager import ConfigManager
from src.core.core_task import TaskManager, TaskMode
from src.core.i18n import tr
from src.core.platform_env import is_windows
from src.core.references import CITE_LINK_RE, render_footer_references, split_footer
from src.core.signals import GlobalSignals
from src.core.think_tags import strip as strip_think_blocks
# hex_to_rgba 由核心层统一实现（全应用唯一来源，避免各 UI 模块各自复制）
from src.core.theme_manager import (ThemeManager, hex_to_rgba, overlay_scrollbar_qss,
                                    strong_weight_css)
from src.task.chat_tasks import DownloadImageTask
from src.ui.components.text_formatter import (TextFormatter, qt_font_family_css,
                                              pick_cjk_font_family,
                                              resolve_qt_font_families,
                                              naturalize_table_html,
                                              card_to_markdown)
from src.ui.components.toast import ToastManager
from src.ui.components.copy_button import CopyButton
from src.ui.components.image_viewer import open_image_viewer


# 字号 / 字符间距 / 行距 / 段前距 / 段后距全部改为**用户可调**，其规格、默认值与
# 配置键统一定义在 src/core/chat_typography.py（设置面板与气泡渲染共用同一份），
# 本模块不再保留硬编码常量——否则"面板显示的值"与"实际渲染的值"会各成一套。

#: 独立滚动块的高度上限（逻辑像素）。取值兼顾「一次能看到足够内容」与
#: 「不让单个块吃掉整屏」：思考链约 20 行、代码块约 24 行、引用约 18 行。
_THINK_MAX_HEIGHT = 420
_CODE_MAX_HEIGHT = 420
_QUOTE_MAX_HEIGHT = 300

#: 正文浏览器高度相对文档高度的额外余量（px）。旧实现固定 +15 并叠加"预测会出现
#: 横向滚动条"的预留，气泡会比内容高出一行以上且不回落。
#:
#: 浏览器的 QSS 已把 ``margin`` 归零（见 ``_browser_qss``），因此视口比控件只矮
#: 2px（浏览器自身的边框）；再加 2px 就恰好等于文档高度——这个余量**留在气泡末尾
#: 会逐条累加**，用户能看到"整页内容还能上下轻微滚动"，所以只保留抗裁切所需的
#: 最小量（实测 ``ceil(文档高)+0`` 在纯文本/标题/表格/代码/图片五类内容下均不裁切，
#: 这里仍留 2px 作为字体差异的缓冲）。
_BROWSER_HEIGHT_SLACK = 2
#: 滚动条与内容之间的呼吸间距（避免滚动条紧贴表格边框/代码底色）。
_BLOCK_SCROLL_GAP = 8

# 气泡内部控件的 objectName。用于把自有 QSS 的选择器提升到"含 id"级别
# （特异性 0,0,1,1），从而稳定压住宿主容器样式表里等优先级的通用规则：
# Qt 的层叠在**特异性相同时是祖先样式优先**，而气泡正文是 QTextBrowser
# （QTextEdit 的子类），会被对话框样式表里的 ``QTextEdit { background/border/
# padding }`` 这类通用输入框规则误伤——表现为正文外凭空多出一层带边框和内边距的
# 底色块（"底纹"）。正文/滚动块都是可复用组件，必须在任何宿主里都保持同一外观，
# 因此不依赖宿主"恰好没写冲突规则"。
_BROWSER_OBJECT_NAME = "BubbleText"
#: 气泡内滚动块（表格 / 代码 / 引用 / 思考链）容器，用于限定滚动条样式作用域。
_BLOCK_OBJECT_NAME = "BubbleBlock"
#: 用户气泡的行内编辑框。
_EDIT_OBJECT_NAME = "BubbleEdit"

#: 气泡正文内联内容图片的最大展示包围盒（逻辑像素）；点击/双击可打开原图查看器。
_INLINE_IMG_MAX_WIDTH = 380
_INLINE_IMG_MAX_HEIGHT = 300
_INLINE_IMG_FALLBACK_WIDTH = 360
#: 显式宽高不超过此阈值的 <img> 视为行内小图标（如折叠箭头 14x14），不按正文大图放大/缩放。
_INLINE_ICON_MAX_PX = 64
#: 块排版行高豁免阈值：像素尺寸超过此值（或未指定尺寸）的图片块改用 SingleHeight。
_LARGE_IMAGE_MIN_PX = 32
_IMG_TAG_RE = re.compile(r'<img\b([^>]*?\bsrc=([\'"])([^\'"]+)\2[^>]*)>', re.IGNORECASE)
_IMG_DIM_RE = re.compile(r'\b(width|height)\s*=\s*(?:[\'"]\s*)?(\d+)(?:\s*[\'"])?', re.IGNORECASE)


def _fit_inline_image_size(
    local_path: str,
    max_w: int = _INLINE_IMG_MAX_WIDTH,
    max_h: int = _INLINE_IMG_MAX_HEIGHT,
) -> Tuple[int, Optional[int]]:
    """读取本地图片头尺寸并按比例缩进包围盒（不放大本身更小的图）。"""
    try:
        if local_path and os.path.exists(local_path):
            size = QImageReader(local_path).size()
            if size.isValid() and size.width() > 0 and size.height() > 0:
                ow, oh = size.width(), size.height()
                scale = min(1.0, max_w / float(ow), max_h / float(oh))
                return (
                    max(1, int(round(ow * scale))),
                    max(1, int(round(oh * scale))),
                )
    except Exception as e:
        logger.debug("Failed to probe inline image size for %s: %s", local_path, e)
    return _INLINE_IMG_FALLBACK_WIDTH, None


def _block_has_large_image(block) -> bool:
    """判断文本块是否包含正文大图（排除 14x14 折叠箭头等行内小图标）。"""
    if "\ufffc" not in block.text():
        return False
    it = block.begin()
    while not it.atEnd():
        frag = it.fragment()
        if frag.isValid():
            cf = frag.charFormat()
            if cf.isImageFormat():
                img_fmt = cf.toImageFormat()
                iw, ih = img_fmt.width(), img_fmt.height()
                if (iw <= 0 and ih <= 0) or iw > _LARGE_IMAGE_MIN_PX or ih > _LARGE_IMAGE_MIN_PX:
                    return True
        it += 1
    return False

#: 书签在字符格式里的**私有属性**：用 ``QTextFormat`` 的用户属性区段存书签 id，
#: 悬停时从光标所在字符的格式里直接读出"这是哪条书签"，不必再按坐标反查范围。
#: 取值须避开 Qt 已占用的内置属性（用户区段从 0x100000 起）。
_BOOKMARK_PROPERTY = int(getattr(QTextFormat.Property, "UserProperty", 0x100000)) + 1
#: 书签文字的背景染色透明度（0~255）。下划线是主视觉，染色只负责"扫一眼能看到"，
#: 取值过大会盖住行内代码/表格自带的底色。
_BOOKMARK_TINT_ALPHA = 26


# --------------------------------------------------------------------------- #
#  资产占位文案
# --------------------------------------------------------------------------- #
def _mb_text(size) -> str:
    """字节数转 MB 文本（保留一位小数，去掉无意义的 .0）。"""
    try:
        value = float(size) / (1024 * 1024)
    except (TypeError, ValueError):
        return "?"
    text = f"{value:.1f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _placeholder_full_reason(meta: Dict[str, Any]) -> str:
    """占位原因（完整句式，用于悬停提示 / 横幅）。"""
    status = str((meta or {}).get("status") or STATUS_MISSING)
    if status == STATUS_TOO_LARGE:
        return tr("Too large to embed (limit {limit} MB). Only the file name is kept.").format(
            limit=_mb_text(meta.get("limit")))
    if status == STATUS_TOTAL_LIMIT:
        return tr("The conversation reached its embedding limit ({limit} MB). "
                  "Only the file name is kept.").format(
            limit=_mb_text(meta.get("limit")))
    if status == STATUS_STORE_LOST:
        return tr("The embedded copy is missing from local storage. "
                  "Only the file name is kept.")
    if status == STATUS_LEGACY or meta.get("legacy"):
        return tr("This conversation was saved by an older version that did not embed "
                  "files. Only the file name is kept.")
    return tr("The source file is no longer available. Only the file name is kept.")


def _placeholder_short_reason(meta: Dict[str, Any]) -> str:
    """占位原因（短语，用于缩略图方块与紧凑行）。"""
    status = str((meta or {}).get("status") or STATUS_MISSING)
    if status == STATUS_TOO_LARGE:
        return tr("Not embedded (over {limit} MB)").format(limit=_mb_text(meta.get("limit")))
    if status == STATUS_TOTAL_LIMIT:
        return tr("Not embedded (storage limit)")
    if status == STATUS_STORE_LOST:
        return tr("Embedded copy missing")
    if status == STATUS_LEGACY or meta.get("legacy"):
        return tr("Not embedded by an older version")
    return tr("Source file unavailable")


def _placeholder_name(meta: Dict[str, Any], fallback: str = "") -> str:
    return str((meta or {}).get("name") or os.path.basename(str(fallback or "")) or "?")

#: 上述控件的**带 id 选择器**：QSS 与开发者模式自检共用同一份，避免别处硬拼
#: 选择器字符串后与 objectName 对不上（对不上就会静默退回"被宿主样式盖住"）。
_BROWSER_SELECTOR = f"QTextBrowser#{_BROWSER_OBJECT_NAME}"
_BLOCK_SELECTOR = f"QScrollArea#{_BLOCK_OBJECT_NAME}"
_EDIT_SELECTOR = f"QTextEdit#{_EDIT_OBJECT_NAME}"

# 气泡的**结构性容器**：只承担布局，不该绘制任何背景。
# 全局样式表里有一条裸 ``QWidget { background: ... }``（qdarktheme 下发，深色下
# 是 #202124）：所有纯 QWidget 容器都会命中它，被 Qt 打开 ``WA_StyledBackground``
# 并填上一块与气泡无关的底色——表现为正文外多一层"底纹"、按钮行变色、气泡旁边
# 多一条暗带、滚动块外面多一圈框。只能靠**带 id 的透明规则**压住：改
# ``WA_StyledBackground`` 属性没用，下一次 polish 会被重新打开（实测如此）。
_BLOCKS_OBJECT_NAME = "BubbleBlocks"
_ACTIONS_OBJECT_NAME = "BubbleActions"
_SPACER_OBJECT_NAME = "BubbleSpacer"

#: 结构性容器的统一规则（唯一一份，QSS 与自检共用）。
#: 覆盖：正文宿主、按钮行、弹簧占位、表格/代码/引用等滚动块容器。
#: 滚动块容器另外要显式清掉外框与内边距：全局样式表里有一条裸
#: ``QAbstractScrollArea { margin: 1px }``（qdarktheme 下发），会让每个滚动容器的
#: **视口**四边各缩进 2px——视口比内容矮 4px，于是每个块都能"莫名地上下轻微滚动"，
#: AsNeeded 策略下还会凭这 4px 弹出一条多余的滚动条。
_STRUCTURAL_QSS = (
    f"QWidget#{_BLOCKS_OBJECT_NAME}, QWidget#{_ACTIONS_OBJECT_NAME}, "
    f"QWidget#{_SPACER_OBJECT_NAME} {{ background-color: transparent; }}"
    f"QScrollArea#{_BLOCK_OBJECT_NAME} {{ background-color: transparent; "
    f"border: none; margin: 0px; padding: 0px; }}")

#: 等待回复（尚无正文）时的动态提示词。任务下发到首个 token 之间可能间隔数秒
#: 至数十秒（模型加载、翻译、知识库检索、连接 provider 等），一直显示静态文案
#: 会让用户误以为卡死。这里轮换展示并叠加跳动圆点，持续表达"仍在推进"。
_LOADING_PHRASES = (
    "Thinking",
    "Preparing context",
    "Consulting sources",
    "Analyzing the question",
    "Working through it",
    "Almost there",
)
#: 单个提示词的展示时长（单位：动画 tick；tick = 500ms）。
_LOADING_PHRASE_TICKS = 6


#: Qt 族名解析已统一由 text_formatter.resolve_qt_font_families 提供（含缓存），
#: 本模块直接复用，保证 HTML 内联样式与文档默认字体来源一致。


def _invalidate_typography(browser) -> None:
    """作废"已下发逐块排版"标记（文档被 setText/setHtml 重写后调用）。

    行距写在块格式里，文档一重写就全丢；任何写文档的路径都必须作废标记，
    否则 :meth:`ChatBubbleWidget._apply_typography` 的幂等判断会认为"已经
    应用过"，表现就是"行距滑块怎么调都没反应"。
    """
    if browser is not None:
        browser._typo_applied = None


def _write_browser_html(browser, html) -> bool:
    """写入浏览器文档，返回是否真的重写了。

    内容与上次写入相同时**不动文档**：``setText`` 会整篇重建（重新解析 + 重排 +
    清空逐块行距），而流式渲染每个节拍都会对全部分段控件走一遍，长回答下这属于
    纯粹的重复劳动。本函数是这些浏览器唯一的写入入口，写文档即作废排版标记。
    """
    if browser is None or getattr(browser, '_written_html', None) == html:
        return False
    browser._written_html = html
    _invalidate_typography(browser)
    browser.setText(html)
    return True


class ImageAwareTextBrowser(QTextBrowser):
    """支持双击激活内联图片、悬停探测行内引用的 QTextBrowser。

    * 双击：探测光标下是否为图片，发出 ``sig_image_activated``（携带本地路径）；
    * 悬停/离开：探测光标下是否为行内引用锚点（``ref://``），发出
      ``sig_citation_hover``（编号 + 锚点全局矩形；编号 -1 表示离开），供外层
      弹出引用悬停卡。QTextBrowser 本身不提供锚点悬停事件，故用鼠标跟踪实现。
    """
    sig_image_activated = Signal(str)
    #: (引用编号, 锚点全局矩形)；编号 <= 0 表示鼠标已离开引用锚点。
    sig_citation_hover = Signal(int, object)
    #: (书签 id, 锚点全局矩形)：悬停在带书签的文本上。
    sig_bookmark_hover = Signal(str, object)
    #: 仍在同一条书签文字内移动：只带新的锚点，用于让预览卡跟随光标。
    sig_bookmark_move = Signal(object)
    #: 鼠标离开书签文本（上层据此收起预览卡）。
    sig_bookmark_leave = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self._hover_ref_index = -1
        self._hover_bookmark_id = ""
        #: 书签下划线：(起, 止, 颜色)。由气泡在书签定位后写入，按当前排版实时绘制。
        self._bookmark_marks: List[Tuple[int, int, str]] = []

    # ---- 行内引用悬停 ----
    @staticmethod
    def _ref_index(href: str) -> int:
        """从 ``ref://cite?n=N`` 解析引用编号；非引用链接返回 -1。

        路由形态与解析口径统一在 :mod:`src.core.references`（``CITE_LINK_RE``）：
        工具回传的 token、渲染注入的锚点、这里的悬停识别共用一个定义。
        """
        if not href:
            return -1
        match = CITE_LINK_RE.search(str(href))
        return int(match.group(1)) if match else -1

    def _anchor_global_rect(self, pos):
        """把光标所在的**整个引用编号**（``[n]``）换算为全局坐标矩形。

        为什么不能直接用 ``cursorForPosition(pos)`` 的 caret 矩形：它返回的是
        "光标"位置（一竖条），会随鼠标落在编号字符的左半/右半而在编号**前**与
        **后**跳变，也会把 ``[12]`` 这种多字符编号只算成其中一个字符——这正是
        "同一个 [n] 弹窗位置忽左忽右、落点不固定"的根因。

        这里改为：先用 ``anchorHref`` 把锚点扩展到属于同一链接的连续字符区间，
        再取区间首尾两个 caret 矩形的并集，得到编号整体的包围盒。
        """
        try:
            href = self.anchorAt(pos)
            if not href:
                return QRect()
            doc = self.document()
            total = max(0, doc.characterCount() - 1)

            def href_at(index):
                """第 ``index`` 个字符的链接地址（越界返回空串）。

                用"位置 index+1 处光标的前一个字符"取格式，避开
                ``charFormat()`` 在文本块首返回后一个字符的特殊情形。
                """
                if index < 0 or index >= total:
                    return ""
                probe = QTextCursor(doc)
                probe.setPosition(min(index + 1, doc.characterCount() - 1))
                return probe.charFormat().anchorHref()

            anchor_pos = self.cursorForPosition(pos).position()
            if href_at(anchor_pos) != href and href_at(anchor_pos - 1) == href:
                anchor_pos -= 1                      # 光标落在编号右端之后

            start = anchor_pos
            while start > 0 and href_at(start - 1) == href:
                start -= 1
            end = anchor_pos + 1
            while end < total and href_at(end) == href:
                end += 1

            first = QTextCursor(doc)
            first.setPosition(start)
            last = QTextCursor(doc)
            last.setPosition(end)
            rect = self.cursorRect(first).united(self.cursorRect(last))
            top_left = self.viewport().mapToGlobal(rect.topLeft())
            return QRect(top_left, rect.size())
        except Exception as e:  # pragma: no cover - 纯防御
            logger.debug("Anchor rect resolution failed: %s", e)
            return QRect()

    def _update_citation_hover(self, pos):
        index = self._ref_index(self.anchorAt(pos))
        if index == self._hover_ref_index:
            return
        self._hover_ref_index = index
        if index > 0:
            self.sig_citation_hover.emit(index, self._anchor_global_rect(pos))
        else:
            self.sig_citation_hover.emit(-1, None)

    # ---- 书签悬停 ----
    def bookmark_id_at(self, pos) -> str:
        """取鼠标位置所在字符的书签 id；不在书签上时返回空串。

        ``cursorForPosition`` 的落点可能偏向字符前/后，因此同时探测
        ``position`` 与其前一个字符——否则在文字边缘移动时悬停会时有时无。
        """
        try:
            doc = self.document()
            total = doc.characterCount()
            cursor = self.cursorForPosition(pos)
            candidates = [cursor.position(), cursor.position() - 1,
                          cursor.position() + 1]
            for probe in candidates:
                if not (0 <= probe < total):
                    continue
                reader = QTextCursor(doc)
                # charFormat() 读的是光标**前一个**字符的格式，故右移一位再读
                reader.setPosition(min(probe + 1, total - 1))
                value = reader.charFormat().property(_BOOKMARK_PROPERTY)
                if value:
                    return str(value)
        except Exception as e:      # pragma: no cover - 纯防御
            logger.debug("Bookmark hit test failed: %s", e)
        return ""

    # ---- 书签下划线（自绘，QTextCharFormat 的下划线无法调粗细） ----
    def set_bookmark_marks(self, marks):
        """写入需要绘制的书签区间：``[(start, end, color), …]``。"""
        cleaned = []
        for item in marks or []:
            try:
                start, end, color = int(item[0]), int(item[1]), str(item[2])
            except (TypeError, ValueError, IndexError):
                continue
            if end > start:
                cleaned.append((start, end, color))
        if cleaned == self._bookmark_marks:
            return
        self._bookmark_marks = cleaned
        self.viewport().update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._bookmark_marks:
            return
        painter = QPainter(self.viewport())
        try:
            painter.setRenderHint(QPainter.Antialiasing, False)
            painter.setPen(Qt.NoPen)
            for start, end, color in self._bookmark_marks:
                painter.setBrush(QColor(color))
                try:
                    rects = self._bookmark_line_rects(start, end)
                except (RuntimeError, ValueError) as e:  # 文档正在重建时跳过这一帧
                    logger.debug("Bookmark underline layout skipped: %s", e)
                    continue
                for rect in rects:
                    painter.drawRect(rect)
        finally:
            painter.end()

    @staticmethod
    def _cursor_at(doc, position: int) -> QTextCursor:
        cursor = QTextCursor(doc)
        cursor.setPosition(max(0, min(int(position), doc.characterCount() - 1)))
        return cursor

    def _bookmark_line_rects(self, start: int, end: int):
        """按当前排版把字符区间拆成逐行矩形：2px 下划线，位于基线下方。"""
        doc = self.document()
        total = doc.characterCount()
        start = max(0, min(int(start), total - 1))
        end = max(start + 1, min(int(end), total - 1))
        rects = []
        block = doc.findBlock(start)
        while block.isValid() and block.position() < end:
            layout = block.layout()
            block_start = block.position()
            if layout is not None and layout.lineCount() > 0:
                local_start = max(0, start - block_start)
                local_end = min(end - block_start, max(0, block.length() - 1))
                if local_end > local_start:
                    for i in range(layout.lineCount()):
                        line = layout.lineAt(i)
                        line_start = line.textStart()
                        line_end = line_start + line.textLength()
                        seg_start = max(local_start, line_start)
                        seg_end = min(local_end, line_end)
                        if seg_end <= seg_start:
                            continue
                        # 用 cursorRect 取两端：QTextLine.cursorToX 在折行后的
                        # 第 2 行起会返回 0（PySide 下的实测行为），不能依赖。
                        line_rect = self.cursorRect(self._cursor_at(doc, block_start + line_start))
                        if line_rect.isNull():
                            continue
                        start_rect = self.cursorRect(self._cursor_at(doc, block_start + seg_start))
                        if start_rect.isNull():
                            continue
                        x1 = start_rect.left()
                        if seg_end >= line_end:
                            x2 = line_rect.left() + line.naturalTextWidth()
                        else:
                            end_rect = self.cursorRect(self._cursor_at(doc, block_start + seg_end))
                            if end_rect.isNull() or end_rect.top() != start_rect.top():
                                x2 = line_rect.left() + line.naturalTextWidth()
                            else:
                                x2 = end_rect.left()
                        if x2 < x1:
                            x1, x2 = x2, x1
                        if x2 - x1 < 0.5:
                            continue
                        y = start_rect.top() + line.ascent() + 1
                        rects.append(QRectF(x1, y, x2 - x1, 2.0))
            block = block.next()
        return rects

    def _bookmark_anchor(self, pos) -> QRect:
        """把浏览器内的光标位置换成全局锚点矩形（2px 宽，避免挡住命中判定）。"""
        return QRect(self.viewport().mapToGlobal(pos), QSize(2, 16))

    def _update_bookmark_hover(self, pos):
        bookmark_id = self.bookmark_id_at(pos)
        anchor = self._bookmark_anchor(pos)
        if bookmark_id == self._hover_bookmark_id:
            # 同一条书签内移动：刷新锚点，让预览卡不会因为"光标离开最初那个点"
            # 而被当成已走开自动收起。基类 mouseMoveEvent 可能已把光标改回 I 形，
            # 这里一并复位，保证整段下划线内都是手型。
            if bookmark_id:
                self.sig_bookmark_move.emit(anchor)
                self.viewport().setCursor(Qt.PointingHandCursor)
            return
        self._hover_bookmark_id = bookmark_id
        if bookmark_id:
            self.sig_bookmark_hover.emit(bookmark_id, anchor)
            self.viewport().setCursor(Qt.PointingHandCursor)
        else:
            self.sig_bookmark_leave.emit()
            self.viewport().setCursor(Qt.IBeamCursor)

    def mouseMoveEvent(self, event):
        self._update_citation_hover(event.pos())
        # 先交给 QTextBrowser（它会按锚点/选区切换光标形状），再设置书签光标：
        # 顺序反过来会被基类覆盖，"悬停在书签上显示手型"就永远看不到。
        super().mouseMoveEvent(event)
        self._update_bookmark_hover(event.pos())

    def leaveEvent(self, event):
        if self._hover_ref_index > 0:
            self._hover_ref_index = -1
            self.sig_citation_hover.emit(-1, None)
        if self._hover_bookmark_id:
            self._hover_bookmark_id = ""
            self.sig_bookmark_leave.emit()
            self.viewport().setCursor(Qt.IBeamCursor)
        super().leaveEvent(event)

    def mouseDoubleClickEvent(self, event):
        cursor = self.cursorForPosition(event.pos())
        fmt = cursor.charFormat()
        if fmt.isImageFormat():
            img_fmt = fmt.toImageFormat()
            src = img_fmt.name() or ""
            local_path = self._resolve_local_path(src)
            if local_path and os.path.exists(local_path):
                self.sig_image_activated.emit(local_path)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    @staticmethod
    def _resolve_local_path(src: str) -> str:
        """把文档内图片的 src（file:// URI 或绝对路径）解析为本地路径。"""
        if not src:
            return ""
        if src.startswith("file://"):
            from urllib.parse import urlparse, unquote
            try:
                path = unquote(urlparse(src).path)
            except ValueError:
                return ""
            if is_windows() and path.startswith("/"):
                path = path.lstrip("/")
            return path
        if src.startswith("data:image"):
            # data URL 在渲染阶段已被替换为本地临时文件路径，这里兜底还原
            try:
                import base64
                import hashlib
                import tempfile
                header, encoded = src.split(",", 1)
                ext = header.split(";")[0].split("/")[1] if "/" in header else "png"
                img_data = base64.b64decode(encoded)
                local_path = os.path.join(
                    tempfile.gettempdir(), f"navis_base64_{hashlib.md5(img_data).hexdigest()[:12]}.{ext}")
                if not os.path.exists(local_path):
                    with open(local_path, "wb") as f:
                        f.write(img_data)
                return local_path
            except (ValueError, OSError):
                return ""
        return src if os.path.isabs(src) else ""


class OverflowBlock(QScrollArea):
    """为「超宽 / 超高」的富文本块提供独立滚动条。

    Qt 富文本引擎无法在同一个文档内为单个元素（表格、引用、代码块、思考
    链）单独加滚动条，因此 :meth:`ChatBubbleWidget._render_blocks` 会先把
    这些块从正文文档中拆出来，再各自放进本容器：

    * ``wrap=False``（表格 / 代码块）：按内容自然宽度布局（不换行），内容
      宽于容器时出现横向滚动条；
    * ``wrap=True``（引用 / 思考链）：先按容器宽度换行排版，若仍有内容无
      法收纳（超长不可断行片段、内嵌宽表）则退化为自然宽度并横向滚动。

    垂直方向由 ``max_height`` 限制（``None`` 表示不限制），超出时出现纵向
    滚动条；``viewportMargins`` 预留了滚动条与内容之间的呼吸间距，符合常见
    软件 / 网页的视觉习惯。
    """

    def __init__(self, html="", *, block_kind="text", horizontal=True,
                 vertical=True, max_height=None, wrap=False, parent=None):
        super().__init__(parent)
        self._block_kind = block_kind
        self._max_height = max_height
        self._wrap = wrap
        self._horizontal = horizontal
        self._vertical = vertical

        self._inner_html = ""
        self._html_natural = ""
        self._html_fill = ""
        self._applied_html = None
        self._natural_width = None
        self._last_html = None
        self._last_outer_h = -1
        self._syncing = False

        self.setFrameShape(QFrame.NoFrame)
        self.setWidgetResizable(False)
        self.setFocusPolicy(Qt.NoFocus)
        # objectName 供 _scrollbar_qss 的作用域化选择器使用（见模块顶部说明）
        self.setObjectName(_BLOCK_OBJECT_NAME)
        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarAsNeeded if horizontal else Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(
            Qt.ScrollBarAsNeeded if vertical else Qt.ScrollBarAlwaysOff)
        # 右侧留出滚动条间距（横向滚动条在底部，由高度计算单独预留）
        self.setViewportMargins(0, 0, _BLOCK_SCROLL_GAP if horizontal else 0, 0)

        self.browser = ImageAwareTextBrowser()
        self.browser.setObjectName(_BROWSER_OBJECT_NAME)
        self.browser.setFrameShape(QFrame.NoFrame)
        self.browser.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.browser.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.browser.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        doc = self.browser.document()
        doc.setDocumentMargin(0)
        self.setWidget(self.browser)

        # 拖选自动滚动：QTextBrowser 自身的滚动条被强制关闭（滚动由本容器提供），
        # Qt 原生的"选区拖到视口边缘就自动滚动"因此失效——这里在浏览器视口上补回来。
        self._edge_dir = (0, 0)
        self._edge_selecting = False
        self._edge_timer = QTimer(self)
        self._edge_timer.setInterval(self._EDGE_INTERVAL_MS)
        self._edge_timer.timeout.connect(self._auto_scroll_step)
        self.browser.viewport().installEventFilter(self)

        if html:
            self.set_content(html)

    #: 拖选到边缘时的自动滚动参数：触发带宽（px）、每拍最小/最大步长、节拍（约 60fps）。
    #: 步长按"进入触发带的深度"线性插值——贴边越快，刚进带内只挪一点，避免滚过头。
    _EDGE_BAND_PX = 28
    _EDGE_STEP_MIN = 1
    _EDGE_STEP_MAX = 14
    _EDGE_INTERVAL_MS = 16

    # --- 内容与尺寸同步 ---
    def set_content(self, html):
        """更新块内容；内容未变化时直接返回（流式渲染下的高频调用保护）。"""
        if html == self._last_html:
            return
        self._last_html = html
        self._inner_html = html
        if self._block_kind == 'table':
            self._html_natural = naturalize_table_html(html)
            self._html_fill = html
        else:
            self._html_natural = html
            self._html_fill = html
        self._applied_html = None
        self._natural_width = None
        self._resync(force=True)

    def sync_layout(self, force: bool = False):
        """外部布局变化（窗口/气泡宽度改变）后重新测量并收敛高度。

        ``force=True`` 时忽略"高度未变就不写回"的幂等判断，用于流式结束后把高度
        强制收敛到最终内容（中途态可能已把高度写成偏大值）。
        """
        self._resync(force=force)

    def _apply_html(self, html):
        if html != self._applied_html:
            self._applied_html = html
            self.browser.setHtml(html)
            # 文档整篇重建，逐块行距随之清空：作废标记，下次 _apply_typography 重下发。
            _invalidate_typography(self.browser)

    def _set_wrap_mode(self, wrap):
        """切换浏览器换行模式。

        ``NoWrap`` 是获得横向滚动的前提：QTextBrowser 默认按视口宽度换行
        并同步文档宽度，会彻底吃掉"内容比容器宽"的信息。
        """
        mode = QTextEdit.WidgetWidth if wrap else QTextEdit.NoWrap
        if self.browser.lineWrapMode() != mode:
            self.browser.setLineWrapMode(mode)

    def _resync(self, force=False):
        if self._syncing or not self._inner_html:
            return
        self._syncing = True
        try:
            vw = self.viewport().width()
            if vw < 20:  # 尚未完成首次布局，避免按错误宽度排版
                return
            doc = self.browser.document()

            if self._block_kind == 'table':
                # 表格：先量一次自然宽度，能放下就撑满容器（width:100% 换行
                # 排版），放不下则按自然宽度布局并交给横向滚动条。
                if self._natural_width is None:
                    self._set_wrap_mode(False)
                    self._apply_html(self._html_natural)
                    doc.setTextWidth(-1)
                    self._natural_width = max(1, int(doc.size().width()))
                if self._natural_width > vw + 1:
                    self._set_wrap_mode(False)
                    self._apply_html(self._html_natural)
                    doc.setTextWidth(-1)
                    can_fit_width = False
                else:
                    self._set_wrap_mode(True)
                    self._apply_html(self._html_fill)
                    doc.setTextWidth(vw)
                    can_fit_width = True
            elif self._wrap:
                self._set_wrap_mode(True)
                self._apply_html(self._inner_html)
                doc.setTextWidth(vw)
                can_fit_width = True
            else:
                self._set_wrap_mode(False)
                self._apply_html(self._inner_html)
                doc.setTextWidth(-1)
                can_fit_width = False

            size = doc.size()
            content_w = max(1, int(size.width()))
            # 浏览器自身的边框/内边距（QSS chrome）同样占掉它自己的视口高度：
            # 不预留的话文档最后一行会被裁掉 1~2px（且浏览器内部多出一个隐藏的
            # 滚动范围，滚轮能把它滚走）。frameWidth() 已含 QSS 的 border/margin。
            content_h = max(1, int(math.ceil(size.height()))
                            + 2 * self.browser.frameWidth())
            if not can_fit_width:
                content_w = max(content_w, vw)

            # 1px 容差：QTextDocument 的浮点宽度取整后可能与视口差 1px，
            # 若按严格比较会误判为溢出并弹出多余的横向滚动条。
            needs_h_scroll = self._horizontal and content_w > vw + 1
            self.browser.setFixedSize(content_w, content_h)

            # 容器自身的边框 / 内边距（QSS chrome）不承载内容，但会占掉视口高度：
            # 不计入的话视口永远比内容矮几个像素，于是"没溢出的块也能上下轻微
            # 滚动"（AsNeeded 下还会凭这点差值弹出一条多余滚动条）。frameWidth()
            # 已包含 QSS 的 border / margin，故按上下各一份计入。
            chrome = 2 * self.frameWidth()
            outer_h = content_h
            if self._max_height is not None:
                outer_h = min(outer_h, self._max_height)
            outer_h += chrome
            if needs_h_scroll:
                outer_h += self.horizontalScrollBar().sizeHint().height()

            if force or outer_h != self._last_outer_h:
                self._last_outer_h = outer_h
                self.setFixedHeight(outer_h)
        finally:
            self._syncing = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._resync(force=False)

    def hideEvent(self, event):
        self._stop_edge_scroll()
        super().hideEvent(event)

    # --- 拖选到边缘自动滚动（横向为主，纵向同理） ---
    def eventFilter(self, obj, event):
        """浏览器视口上的鼠标事件：把可见滚动视口的左右/上下边缘当作选区自动滚动触发带。

        只有"按住左键拖动选区"时才生效；事件一律不拦截（返回 False），选中行为仍由
        QTextBrowser 自己完成——本类只负责推滚动条并在滚动时同步延伸选区。
        """
        if obj is self.browser.viewport():
            etype = event.type()
            if etype == QEvent.MouseButtonPress:
                if event.button() == Qt.LeftButton:
                    self._edge_selecting = True
                    self._edge_dir = (0, 0)
                    self._edge_timer.stop()
            elif etype == QEvent.MouseMove:
                if self._edge_selecting and (event.buttons() & Qt.LeftButton):
                    # 必须把 browser.viewport()（完整内容画布）坐标映射到本 QScrollArea
                    # 的可见 viewport()，否则内容宽于视口时右边缘永远判不到。
                    vp_pos = self.browser.viewport().mapTo(
                        self.viewport(), event.position().toPoint()
                    )
                    self._update_edge_dir(vp_pos.x(), vp_pos.y())
                else:
                    # 拖拽已在别处结束（没收到 Release 的兜底）：停表
                    self._stop_edge_scroll()
            elif etype in (QEvent.MouseButtonRelease, QEvent.UngrabMouse):
                self._stop_edge_scroll()
        return super().eventFilter(obj, event)

    def _update_edge_dir(self, x, y):
        """按指针到可见视口（self.viewport）各边的距离更新自动滚动方向（0 表示该轴不滚）。"""
        band = self._EDGE_BAND_PX
        vp = self.viewport()
        w, h = vp.width(), vp.height()
        dir_x = dir_y = 0
        if self.horizontalScrollBar().maximum() > 0:
            if x < band:
                dir_x = -self._edge_step(band - x)
            elif x > w - band:
                dir_x = self._edge_step(x - (w - band))
        if self.verticalScrollBar().maximum() > 0:
            if y < band:
                dir_y = -self._edge_step(band - y)
            elif y > h - band:
                dir_y = self._edge_step(y - (h - band))
        self._edge_dir = (dir_x, dir_y)
        if (dir_x or dir_y) and not self._edge_timer.isActive():
            self._edge_timer.start()
        elif not (dir_x or dir_y):
            self._edge_timer.stop()

    def _edge_step(self, depth_in_band):
        """把"进入触发带的深度"换算成每拍滚动像素数（线性，越贴边越快）。"""
        ratio = min(1.0, max(0.0, float(depth_in_band) / float(self._EDGE_BAND_PX)))
        return int(round(self._EDGE_STEP_MIN
                         + (self._EDGE_STEP_MAX - self._EDGE_STEP_MIN) * ratio))

    def _extend_selection_to_cursor(self):
        """滚动条推进后，把文本选区终点同步延伸到当前可见视口内鼠标所指位置。"""
        vp = self.viewport()
        if vp.width() <= 0 or vp.height() <= 0:
            return
        vp_pt = vp.mapFromGlobal(QCursor.pos())
        clamped_vp = QPoint(
            max(0, min(vp.width() - 1, vp_pt.x())),
            max(0, min(vp.height() - 1, vp_pt.y())),
        )
        bvp_pt = vp.mapTo(self.browser.viewport(), clamped_vp)
        hit = self.browser.cursorForPosition(bvp_pt)
        cur = self.browser.textCursor()
        if cur.position() != hit.position():
            cur.setPosition(hit.position(), QTextCursor.KeepAnchor)
            self.browser.setTextCursor(cur)

    def _auto_scroll_step(self):
        """计时器每拍推进滚动条并同步延伸选区；松键或已到边界时停表。"""
        if not self._edge_selecting or not (QGuiApplication.mouseButtons() & Qt.LeftButton):
            self._stop_edge_scroll()
            return
        dir_x, dir_y = self._edge_dir
        moved = False
        for delta, bar in ((dir_x, self.horizontalScrollBar()),
                           (dir_y, self.verticalScrollBar())):
            if not delta:
                continue
            before = bar.value()
            bar.setValue(before + delta)
            moved = moved or bar.value() != before
        if moved:
            self._extend_selection_to_cursor()
        else:
            self._edge_timer.stop()

    def _stop_edge_scroll(self):
        self._edge_selecting = False
        self._edge_dir = (0, 0)
        self._edge_timer.stop()


class CodeBlockWidget(QFrame):
    """代码块容器：顶部语言标识 +（diff 时）变更统计徽标 + 复制按钮 + 下方独立滚动区。"""

    def __init__(self, max_height=None, parent=None):
        super().__init__(parent)
        self._block_kind = "code"
        self._raw_code_text = None
        self.setObjectName("CodeBlockContainer")
        self.setFrameShape(QFrame.NoFrame)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.header = QWidget(self)
        self.header.setObjectName("CodeBlockHeader")
        header_layout = QHBoxLayout(self.header)
        header_layout.setContentsMargins(10, 4, 8, 4)
        header_layout.setSpacing(8)

        self.lbl_lang = QLabel("text", self.header)
        self.lbl_lang.setObjectName("CodeBlockLang")
        header_layout.addWidget(self.lbl_lang)

        self.lbl_diff_stats = QLabel("", self.header)
        self.lbl_diff_stats.setObjectName("CodeBlockDiffStats")
        self.lbl_diff_stats.setTextFormat(Qt.RichText)
        self.lbl_diff_stats.setVisible(False)
        header_layout.addWidget(self.lbl_diff_stats)

        header_layout.addStretch(1)

        self.btn_copy = QPushButton(tr("Copy"), self.header)
        self.btn_copy.setObjectName("CodeBlockCopyBtn")
        self.btn_copy.setCursor(Qt.PointingHandCursor)
        self.btn_copy.clicked.connect(self._copy_code_only)
        header_layout.addWidget(self.btn_copy)

        layout.addWidget(self.header)

        self.scroll_area = OverflowBlock(
            block_kind="code",
            horizontal=True,
            vertical=True,
            max_height=max_height,
            wrap=False,
            parent=self,
        )
        layout.addWidget(self.scroll_area)

        self._copy_reset_timer = QTimer(self)
        self._copy_reset_timer.setSingleShot(True)
        self._copy_reset_timer.setInterval(1500)
        self._copy_reset_timer.timeout.connect(
            lambda: self.btn_copy.setText(tr("Copy"))
        )

    @property
    def browser(self):
        return self.scroll_area.browser

    @staticmethod
    def _extract_raw_code(block_html: str) -> str:
        """从 ``<pre ...><code ...>...</code></pre>`` 提取原始未转义代码正文。"""
        text = str(block_html or "")
        m = re.search(r"<code\b[^>]*>(.*?)</code>", text, re.IGNORECASE | re.DOTALL)
        inner = m.group(1) if m else text
        inner = re.sub(r"<br\s*/?>", "\n", inner, flags=re.IGNORECASE)
        inner = re.sub(r"<[^>]+>", "", inner)
        return html.unescape(inner).strip("\r\n")

    def set_content(self, block_html: str):
        from src.ui.components.diff_renderer import (
            diff_stats,
            is_diff_language,
            render_diff_html,
        )

        m = re.search(
            r'<code\b[^>]*class=["\'][^"\']*\blanguage-([a-zA-Z0-9_+-]+)',
            str(block_html or ""),
            re.IGNORECASE,
        )
        lang = m.group(1).lower() if m else "text"
        self.lbl_lang.setText(lang)

        if is_diff_language(lang):
            raw = self._extract_raw_code(block_html)
            self._raw_code_text = raw
            added, removed, _hunks = diff_stats(raw)
            tm = ThemeManager()
            is_dark = tm.current_theme == "dark"
            add_c = "#4ade80" if is_dark else "#1a7f37"
            del_c = "#f87171" if is_dark else "#cf222e"
            if added or removed:
                self.lbl_diff_stats.setText(
                    f"<span style='color:{add_c}; font-weight:600;'>+{added}</span>"
                    f"&nbsp;&nbsp;"
                    f"<span style='color:{del_c}; font-weight:600;'>-{removed}</span>"
                )
                self.lbl_diff_stats.setVisible(True)
            else:
                self.lbl_diff_stats.setVisible(False)

            diff_html = render_diff_html(
                raw,
                show_line_numbers=False,
                wrap_lines=True,
                compact=True,
            )
            self.scroll_area._wrap = True
            self.scroll_area._set_wrap_mode(True)
            self.scroll_area.set_content(diff_html or block_html)
        else:
            self._raw_code_text = None
            self.lbl_diff_stats.setVisible(False)
            self.scroll_area._wrap = False
            self.scroll_area._set_wrap_mode(False)
            self.scroll_area.set_content(block_html)

    def sync_layout(self, force: bool = False):
        self.scroll_area.sync_layout(force=force)

    def _copy_code_only(self):
        """仅复制代码块正文（不包含顶部语言名称与 diff 行号/装饰）。"""
        text = (
            self._raw_code_text
            if self._raw_code_text is not None
            else self.scroll_area.browser.toPlainText()
        )
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(text)
        self.btn_copy.setText(tr("Copied"))
        self._copy_reset_timer.start()


class _ImageThumb(QLabel):
    """用户消息中的图片缩略图（点击/双击打开查看器，右键菜单支持保存）。"""
    sig_activated = Signal(str)

    def __init__(self, info, parent=None):
        super().__init__(parent)
        self.info = info
        primary = str(info.get("path") or "")
        fallback = str(info.get("image_path") or "")
        # SVG 的 path 是源文件、image_path 是栅格化 PNG：源文件被移走时仍可显示 PNG
        self.image_path = primary if (primary and os.path.exists(primary)) else (fallback or primary)
        self._placeholder = dict(info.get("asset_placeholder") or {})
        self._is_placeholder = False
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Click or double-click to view the image\nRight-click: Save / Copy")
        self._load_pixmap()
        self._style()

    def _load_pixmap(self):
        path = self.image_path
        pix = None
        if path and path.lower().endswith('.svg') and os.path.exists(path):
            try:
                from PySide6.QtSvg import QSvgRenderer
                from PySide6.QtGui import QPainter, QImage
                renderer = QSvgRenderer(path)
                if renderer.isValid():
                    size = renderer.defaultSize()
                    if not size.isValid() or size.isEmpty():
                        size = QSize(400, 300)
                    img = QImage(size.width(), size.height(), QImage.Format_ARGB32)
                    img.fill(Qt.transparent)
                    painter = QPainter(img)
                    renderer.render(painter)
                    painter.end()
                    pix = QPixmap.fromImage(img)
            except Exception as e:
                logger.warning(f"SVG thumbnail rendering failed: {e}")
        if pix is None and path and os.path.exists(path):
            pix = QPixmap(path)

        if pix is None or pix.isNull():
            self._show_placeholder()
            return

        scaled = pix.scaledToHeight(96, Qt.SmoothTransformation)
        self.setPixmap(scaled)
        self.setFixedSize(scaled.size() + QSize(2, 2))

    def _show_placeholder(self):
        """图片本体不可用：用**源文件名 + 原因**占位，而不是一块空白。"""
        meta = self._placeholder
        self._is_placeholder = True
        name = _placeholder_name(meta, self.image_path)
        short = _placeholder_short_reason(meta)
        full = _placeholder_full_reason(meta)
        self.setText(f"🖼 {name}\n{short}")
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignCenter)
        self.setFixedSize(180, 100)
        self.setToolTip(f"{name}\n{full}")
        self.setCursor(Qt.ArrowCursor)

    def _style(self):
        if self._is_placeholder:
            self.setStyleSheet(
                "QLabel { border: 1px dashed rgba(128, 128, 128, 0.55); border-radius: 6px; "
                "background: rgba(128, 128, 128, 0.08); color: rgba(150, 150, 150, 0.95); "
                "font-size: 11px; padding: 4px; }")
        else:
            self.setStyleSheet(
                "QLabel { border: 1px solid rgba(128, 128, 128, 0.4); border-radius: 6px; "
                "background: rgba(128, 128, 128, 0.08); }")

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and os.path.exists(self.image_path):
            self.sig_activated.emit(self.image_path)
        elif event.button() == Qt.LeftButton:
            ToastManager().show(
                f"{_placeholder_name(self._placeholder, self.image_path)}: "
                f"{_placeholder_full_reason(self._placeholder)}", "warning")
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        # 双击同样打开查看器（单击已触发，双击时保持一致行为）
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        tm = ThemeManager()
        menu = QMenu(self)
        menu.setStyleSheet(f"""
            QMenu {{ background-color: {tm.color('bg_card')}; color: {tm.color('text_main')};
                     border: 1px solid {tm.color('border')}; border-radius: 6px; padding: 4px; }}
            QMenu::item {{ padding: 6px 18px; border-radius: 4px; }}
            QMenu::item:selected {{ background-color: {tm.color('btn_hover')}; }}
        """)
        act_open = menu.addAction(tm.icon("open", "text_main"), "Open Viewer")
        act_save = menu.addAction(tm.icon("download", "text_main"), "Save As...")
        act_copy = menu.addAction(tm.icon("copy", "text_main"), "Copy Image")

        chosen = menu.exec(event.globalPos())
        if chosen == act_open:
            if os.path.exists(self.image_path):
                self.sig_activated.emit(self.image_path)
        elif chosen == act_save:
            self._save_image()
        elif chosen == act_copy:
            self._copy_image()

    def _save_image(self):
        if not os.path.exists(self.image_path):
            ToastManager().show(f"Image file not found: {os.path.basename(self.image_path)}", "error")
            return
        from src.ui.components.file_dialogs import save_file_name
        # 仓库里的文件名是内容哈希：保存对话框优先用消息里保留的原始文件名
        display_name = str(self.info.get("name") or os.path.basename(self.image_path))
        target, _ = save_file_name(
            self, "Save Image As", display_name,
            "Image (*.png *.jpg *.jpeg *.webp *.gif *.bmp *.svg)")
        if not target:
            return
        try:
            import shutil
            shutil.copy2(self.image_path, target)
            ToastManager().show(f"Image saved: {os.path.basename(target)}", "success")
        except OSError as e:
            logger.error(f"Failed to save image: {e}")
            ToastManager().show(f"Failed to save image: {e}", "error")

    def _copy_image(self):
        pix = self.pixmap()
        if pix:
            QGuiApplication.clipboard().setPixmap(pix)
            ToastManager().show("Image copied to clipboard.", "success")


class ChatBubbleWidget(QWidget):
    # --- 1. 新增消息类型常量 (请放在类属性最顶端) ---
    MSG_USER = 1
    MSG_AI = 2
    MSG_ERROR = 3

    sig_edit_confirmed = Signal(int, str)
    sig_link_clicked = Signal(str)
    #: "重新发起"入口（只出现在**最新一条用户消息**上，且**本轮已结束**）：携带本气泡
    #: 编号，也就是该条问题在 ``history`` 里的下标，上层据此核对它是否仍是最新那一条
    #: （见 ChatSendFlowMixin.handle_regenerate_last_turn）。
    sig_regenerate_clicked = Signal(int)
    sig_plot_plan_confirm = Signal(str)
    sig_ask_user_submit = Signal(str)
    sig_deep_plan_confirm = Signal(str)
    sig_deep_plan_skip = Signal(str)
    #: 组件（交互卡 / 高级 UI 组件）交互落定后发出，携带本气泡：上层据此把
    #: ``ui_components`` 回写历史条目并落盘（见 card_registry 与 ChatSessionMixin）。
    sig_card_state_changed = Signal(object)
    #: 用户请求为选中文字添加书签，携带锚点载荷（见 ChatBubbleWidget._bookmark_payload）。
    sig_bookmark_requested = Signal(object)
    #: 用户请求移除某条书签，携带书签 id。
    sig_bookmark_remove_requested = Signal(str)
    #: 悬停某条书签 / 在同一条书签内移动 / 离开书签文本。
    sig_bookmark_hover = Signal(str, object)
    sig_bookmark_move = Signal(object)
    sig_bookmark_leave = Signal()

    # 由 init_ui/add_translation_widget 创建，仅作静态检查声明
    main_layout: QHBoxLayout
    spacer: QWidget
    content_container: QWidget
    content_layout: QVBoxLayout
    ctx_frame: QFrame
    ctx_header: QLabel
    ctx_content: QLabel
    lbl_text: QTextBrowser
    blocks_host: QWidget
    blocks_layout: QVBoxLayout
    edit_input: QTextEdit
    btn_widget: QWidget
    btn_layout: QHBoxLayout
    btn_copy: QPushButton
    btn_copy_md: QPushButton
    btn_regenerate: QPushButton
    btn_edit: QPushButton
    edit_btn_widget: QWidget
    edit_btn_layout: QHBoxLayout
    btn_cancel: QPushButton
    btn_confirm: QPushButton
    trans_container: QWidget
    btn_toggle_trans: QPushButton
    lbl_trans: QLabel

    # --- 2. 完整的 __init__ 方法 ---
    def __init__(self, text, is_user, index, context_html=None, parent=None, msg_type=None):
        super().__init__(parent)
        self.original_text = text
        self.is_user = is_user
        self.index = index
        self.context_html = context_html

        if msg_type is not None:
            self.msg_type = msg_type
        else:
            self.msg_type = self.MSG_USER if is_user else self.MSG_AI

        self.is_editing = False
        self._can_edit = True
        self.is_interrupted = False
        # Translator model config injected by the chat tool; used by plot-plan cards
        # to translate non-English user edits back to English before confirming.
        self.translator_config = None

        self.loading_timer = QTimer(self)
        self.loading_timer.timeout.connect(self._animate_loading)
        self.loading_dots = 0
        #: 动态加载提示的轮换状态：当前提示词下标、已累计 tick 数、外部阶段
        #: 文案覆盖（由 response_flow 通过 set_loading_caption 注入）。
        self._loading_phase = 0
        self._loading_ticks = 0
        self._loading_caption = None
        self.is_loading = False

        self.downloaded_images = {}
        self.downloading_urls = set()
        self.download_failed_urls = {}
        self.download_timeouts = {}
        self.image_task_mgrs = {}
        #: 归档 / 历史快照记录的"远程图未内嵌"原因：url -> {status, name, ...}
        self.remote_image_placeholders = {}
        #: 非图片附件的占位横幅（缺失 / 过大时显示文件名与原因）
        self._placeholder_frame = None

        self.image_loading_timer = QTimer(self)
        self.image_loading_timer.timeout.connect(self._animate_image_loading)
        self.image_loading_dots = 0

        # 正文块渲染状态：lbl_text 承载首个文本块，后续的表格/引用/代码块/
        # 思考链由 _extra_blocks 中的独立滚动控件承载（见 _render_blocks）。
        self._extra_blocks = []
        #: R 图卡的建卡载荷（按出现顺序）：图卡标记渲染后即从正文删除，复制
        #: Markdown 时靠这份记录把图形与 ```r 源码一并带出。
        self._plot_card_payloads = []
        self._lbl_last_height = -1
        self._height_sync_pending = False
        #: 最近一次悬停的行内引用锚点全局矩形：点击展开详情面板时用于定位。
        self._last_citation_rect = None
        #: 本消息的书签（历史条目里的同一份数据的界面副本）与"书签 id -> 文档范围"。
        #: 范围缓存用于滚动条定位与跳转后高亮脉冲，重新渲染时由 apply_bookmarks 重建。
        self._bookmarks = []
        self._bookmark_index = {}
        self._bookmark_ranges = {}

        #: 本气泡作用域（LLM / 用户）下的排版参数。必须在 init_ui 之前读取：
        #: init_ui 末尾的 set_content 就会用到字号 / 行距 / 段距。
        self._typo = self._resolve_typography()

        self.init_ui()
        ThemeManager().theme_changed.connect(self._apply_theme)
        # 主题切换后富文本必须重渲染：代码块底色、行内代码、链接色等主题色
        # 以 HTML 内联样式固化在文档里，仅刷 QSS 无法更新（详见 _rerender_on_theme）。
        ThemeManager().theme_changed.connect(self._rerender_on_theme)
        # 排版参数被保存后，已存在的气泡就地重排（无需重建消息 / 重发请求）
        GlobalSignals().chat_typography_changed.connect(self.refresh_typography)
        self._apply_theme()
        # "Thinking" 等纯文本 setText 不经过 set_content，提前固化文档默认字体
        self._ensure_document_font()

    # --- 3.0 排版参数（字号 / 字符间距 / 行距 / 段距） ---
    def _resolve_typography(self, values: dict = None) -> dict:
        """取本气泡作用域下的排版参数。

        :param values: 全量参数字典（设置面板传入的**草稿值**，用于实时预览）；
                       缺省时从 :class:`ConfigManager` 现读。
        """
        all_values = (read_typography(ConfigManager().user_settings)
                      if values is None else values)
        return scope_values(all_values, "user" if self.is_user else "ai")

    def refresh_typography(self, values: dict = None):
        """重新读取排版配置并就地生效（不重建气泡、不重发请求）。

        设置面板会传入草稿值，使"面板预览"与"最终落地"走同一条渲染路径——
        预览所见即保存后的效果。

        必须**重跑一遍渲染管线**：标题（H1–H6）的字号与段距不是块格式，而是
        markdown 阶段派生后写进 HTML 内联样式的（见
        ``TextFormatter.markdown_to_html``），只改块格式影响不到它们。这里复用
        主题切换的同一条重渲染链路（卡片 / 图片均有去重与缓存保护）。
        """
        try:
            self._typo = self._resolve_typography(values)
            # 1) 先刷 QSS（字号）：文档随后按新字号解析
            self._apply_theme()
            # 2) 再用"原始文本"重渲染：标题层级偏移量与正文段距随之重算；
            #    set_content 内部会为每个浏览器落实字距与行距
            self._rerender_on_theme()
            self.force_resync_height()
        except Exception as e:
            logger.warning(f"Failed to apply chat typography: {e}")

    # --- 3. 完整的 init_ui 方法 ---
    def init_ui(self):
        tm = ThemeManager()

        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.main_layout = QHBoxLayout(self)
        self.main_layout.setContentsMargins(10, 5, 10, 5)
        self.main_layout.setSpacing(10)

        self.spacer = QWidget()
        # objectName 供结构性容器的透明规则使用（见 _STRUCTURAL_QSS）
        self.spacer.setObjectName(_SPACER_OBJECT_NAME)
        self.spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)

        self.content_container = QWidget()
        self.content_container.setObjectName("BubbleWrapper")
        self.content_container.setAttribute(Qt.WA_StyledBackground, True)
        self.content_container.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)

        self.content_layout = QVBoxLayout(self.content_container)
        self.content_layout.setContentsMargins(12, 12, 12, 12)
        self.content_layout.setSpacing(6)
        self.content_layout.setAlignment(Qt.AlignTop)

        if self.context_html:
            self.ctx_frame = QFrame()
            self.ctx_frame.setObjectName("ContextFrame")
            ctx_layout = QVBoxLayout(self.ctx_frame)
            ctx_layout.setContentsMargins(10, 8, 10, 8)
            ctx_layout.setSpacing(4)

            self.ctx_header = QLabel("📎 Attached Context (Click to View)")

            self.ctx_content = QLabel()
            self.ctx_content.setTextFormat(Qt.RichText)
            self.ctx_content.setTextInteractionFlags(Qt.TextBrowserInteraction)
            self.ctx_content.setOpenExternalLinks(False)
            self.ctx_content.linkActivated.connect(self.sig_link_clicked.emit)
            self.ctx_content.setText(self.context_html)
            self.ctx_content.setWordWrap(True)

            self.ctx_frame.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
            self.ctx_content.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)

            ctx_layout.addWidget(self.ctx_header)
            ctx_layout.addWidget(self.ctx_content)
            self.content_layout.addWidget(self.ctx_frame)

        # 正文块容器：lbl_text 承载第一段常规文本，表格/引用/代码块/思考链
        # 作为独立滚动控件追加在同一竖直布局里，从而在文档内部获得"按块滚动"
        # 的能力（Qt 富文本自身无法为单个元素加滚动条）。
        self.blocks_host = QWidget()
        self.blocks_host.setObjectName(_BLOCKS_OBJECT_NAME)
        self.blocks_host.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        self.blocks_layout = QVBoxLayout(self.blocks_host)
        self.blocks_layout.setContentsMargins(0, 0, 0, 0)
        self.blocks_layout.setSpacing(6)

        self.lbl_text = ImageAwareTextBrowser()
        self.lbl_text.setObjectName(_BROWSER_OBJECT_NAME)
        self.lbl_text.setOpenExternalLinks(False)
        self.lbl_text.setOpenLinks(False)
        self.lbl_text.setFrameShape(QFrame.NoFrame)
        self.lbl_text.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # 正文只允许按视口换行，不允许横向滚动：超宽内容（表格 / 代码）由拆分出的
        # OverflowBlock 自己承担横向滚动，气泡正文出现横向滚动条是纯噪声。
        self.lbl_text.setLineWrapMode(QTextEdit.WidgetWidth)
        self.lbl_text.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.lbl_text.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        self.lbl_text.setContextMenuPolicy(Qt.CustomContextMenu)
        self.lbl_text.customContextMenuRequested.connect(self.show_context_menu)
        self.lbl_text.anchorClicked.connect(self._on_anchor_clicked)
        # 双击内联图片（AI 生成 / 工具产图）时打开内部查看器
        self.lbl_text.sig_image_activated.connect(self.open_image_viewer)
        # 行内引用 [n] 的悬停探测：弹出引用预览卡（编号 -1 表示已离开锚点）
        self.lbl_text.sig_citation_hover.connect(self._on_citation_hover)
        self._wire_bookmark_hover(self.lbl_text)
        self.blocks_layout.addWidget(self.lbl_text)

        # 文档尺寸变化只做"合并调度"：流式期间 documentSizeChanged 会高频触发，
        # 逐次同步高度会引发"改高度 → 重排 → 再改高度"的正反馈抖动（闪烁）。
        self.lbl_text.document().documentLayout().documentSizeChanged.connect(
            lambda *_: self._schedule_height_sync())

        # 布局逻辑：MSG_ERROR 靠左（类似 AI 气泡）。
        # 气泡与弹簧按 18:2 的 stretch 比例分配宽度（气泡约 90%）：此前
        # 两者同为 Expanding 策略会被平分为各约 50%，气泡永远只占半窗宽，
        # 文本过早换行；stretch 比例使气泡无论内容长短都稳定填充 90%。
        if self.msg_type == self.MSG_ERROR:
            self.main_layout.addWidget(self.content_container, 18)
            self.main_layout.addWidget(self.spacer, 2)
            btn_alignment = Qt.AlignLeft
        elif self.is_user:
            self.main_layout.addWidget(self.spacer, 2)
            self.main_layout.addWidget(self.content_container, 18)
            btn_alignment = Qt.AlignRight
        else:
            self.main_layout.addWidget(self.content_container, 18)
            self.main_layout.addWidget(self.spacer, 2)
            btn_alignment = Qt.AlignLeft

        self.set_content(self.original_text, msg_type=self.msg_type)

        self.edit_input = QTextEdit()
        self.edit_input.setObjectName(_EDIT_OBJECT_NAME)
        self.edit_input.setVisible(False)
        self.edit_input.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.edit_input.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.edit_input.installEventFilter(self)
        self.edit_input.textChanged.connect(self.adjust_edit_height)

        self.content_layout.addWidget(self.blocks_host)
        self.content_layout.addWidget(self.edit_input)

        self.btn_widget = QWidget()
        self.btn_widget.setObjectName(_ACTIONS_OBJECT_NAME)
        self.btn_layout = QHBoxLayout(self.btn_widget)
        self.btn_layout.setContentsMargins(0, 0, 5, 0)
        self.btn_layout.setSpacing(10)
        self.btn_layout.setAlignment(btn_alignment)

        # 复制按钮统一用 CopyButton：provider 每次点击求值（流式增长的内容也能
        # 复制到最新一版），且复制成功会在按钮上给出可见反馈。
        self.btn_copy = CopyButton(" Copy", copied_text=" Copied",
                                   provider=self._plain_copy_text,
                                   toast=tr("Plain text successfully copied to clipboard."))
        self.btn_copy.setIcon(tm.icon("copy", "text_muted"))
        self.btn_layout.addWidget(self.btn_copy)

        self.btn_copy_md = CopyButton(" Copy MD", copied_text=" Copied",
                                      provider=self._markdown_copy_text,
                                      toast=tr("Markdown successfully copied to clipboard."))
        self.btn_copy_md.setIcon(tm.icon("markdown_copy", "text_muted"))
        self.btn_layout.addWidget(self.btn_copy_md)

        if self.is_user:
            self.btn_edit = QPushButton(tr("Edit"))
            self.btn_edit.setIcon(tm.icon("edit", "text_muted"))
            self.btn_edit.setCursor(Qt.PointingHandCursor)
            self.btn_edit.clicked.connect(self.toggle_edit)
            self.btn_layout.addWidget(self.btn_edit)

            # 重新发起：与复制按钮同一套小按钮外观（文字 + SVG 图标，随主题取色）。
            # 它与"编辑"同属**只作用于最新一条问题**的入口，因此就放在编辑按钮旁边
            # ——"重新发起"与"编辑后再发送"本来就是同一件事（同一个 handle_edit_resend
            # 路径）。可见性另有一条：**本轮必须已经结束**（见 set_regenerate_available）。
            self._regenerate_available = False
            self.btn_regenerate = QPushButton(tr("Regenerate"))
            self.btn_regenerate.setIcon(tm.icon("sync", "text_muted"))
            self.btn_regenerate.setCursor(Qt.PointingHandCursor)
            self.btn_regenerate.clicked.connect(
                lambda: self.sig_regenerate_clicked.emit(self.index))
            self.btn_regenerate.setVisible(False)
            self.btn_layout.addWidget(self.btn_regenerate)

        self.content_layout.addWidget(self.btn_widget)

        if self.is_user:
            self.edit_btn_widget = QWidget()
            self.edit_btn_layout = QHBoxLayout(self.edit_btn_widget)
            self.edit_btn_layout.setContentsMargins(0, 0, 0, 0)
            self.edit_btn_layout.setSpacing(6)
            self.edit_btn_layout.setAlignment(btn_alignment)

            self.btn_cancel = QPushButton(" " + tr("Cancel"))
            self.btn_cancel.setIcon(tm.icon("close", "text_muted"))
            self.btn_cancel.clicked.connect(self.cancel_edit)

            self.btn_confirm = QPushButton(" " + tr("Confirm"))
            self.btn_confirm.setIcon(tm.icon("check-circle", "bg_main"))
            # 配色在 _apply_theme 中按主题注入（academic_blue 为跨主题固定蓝）
            self.btn_confirm.clicked.connect(self.save_edit)

            self.edit_btn_layout.addWidget(self.btn_cancel)
            self.edit_btn_layout.addWidget(self.btn_confirm)

            self.edit_btn_widget.setVisible(False)
            self.content_layout.addWidget(self.edit_btn_widget)

    # --- 3.1 用户消息图片缩略图条 ---
    def set_remote_image_placeholders(self, mapping):
        """登记正文远程图的占位原因（``url -> {status, name, ...}``）。"""
        if not isinstance(mapping, dict):
            return
        self.remote_image_placeholders = {
            str(url): dict(meta) for url, meta in mapping.items()
            if isinstance(meta, dict)
        }

    def set_file_placeholders(self, items):
        """在附件上下文下方显示"未内嵌文件"的说明横幅。

        :param items: 带 ``asset_placeholder`` 的 ``external_files`` 条目（非图片）。
        """
        items = [it for it in (items or [])
                 if isinstance(it, dict) and isinstance(it.get("asset_placeholder"), dict)]
        if not items or self._placeholder_frame is not None:
            return

        frame = QFrame()
        frame.setObjectName("AssetPlaceholderFrame")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(3)

        header = QLabel(tr("Some attached files were not embedded"))
        header.setObjectName("AssetPlaceholderHeader")
        layout.addWidget(header)

        for item in items:
            meta = item.get("asset_placeholder") or {}
            name = _placeholder_name(meta, item.get("path"))
            row = QLabel(f"• {name} — {_placeholder_full_reason(meta)}")
            row.setObjectName("AssetPlaceholderRow")
            row.setWordWrap(True)
            row.setTextInteractionFlags(Qt.TextSelectableByMouse)
            layout.addWidget(row)

        insert_idx = 0
        if getattr(self, "ctx_frame", None) is not None:
            insert_idx += 1
        if getattr(self, "_image_strip", None) is not None:
            insert_idx += 1
        self.content_layout.insertWidget(
            min(insert_idx, self.content_layout.count()), frame)
        self._placeholder_frame = frame
        self._style_placeholder_frame()

    def _style_placeholder_frame(self):
        """占位横幅的主题配色（创建时与主题切换时共用一处）。"""
        frame = getattr(self, "_placeholder_frame", None)
        if frame is None:
            return
        tm = ThemeManager()
        frame.setStyleSheet(f"""
            QFrame#AssetPlaceholderFrame {{
                background-color: {hex_to_rgba(tm.color('danger'), 0.08)};
                border-left: 3px solid {hex_to_rgba(tm.color('danger'), 0.7)};
                border-radius: 4px;
            }}
        """)
        header = frame.findChild(QLabel, "AssetPlaceholderHeader")
        if header is not None:
            header.setStyleSheet(
                f"color: {tm.color('danger')}; font-size: 11px; "
                f"font-weight: {strong_weight_css()}; border: none; background: transparent;")
        for row in frame.findChildren(QLabel, "AssetPlaceholderRow"):
            row.setStyleSheet(
                f"color: {tm.color('text_muted')}; font-size: 11px; "
                f"border: none; background: transparent;")

    def set_image_files(self, image_infos):
        """在气泡中渲染上传图片的缩略图条（用户消息）。

        :param image_infos: 附件信息 dict 列表（``type == "image"``），
                            需含 ``path`` 字段。
        """
        if not image_infos:
            return
        if getattr(self, '_image_strip', None) is not None:
            return  # 幂等：重建气泡时不会重复插入

        strip = QWidget()
        strip_layout = QHBoxLayout(strip)
        strip_layout.setContentsMargins(0, 2, 0, 2)
        strip_layout.setSpacing(8)
        strip_layout.setAlignment(Qt.AlignLeft)

        for info in image_infos:
            thumb = _ImageThumb(info)
            thumb.sig_activated.connect(self.open_image_viewer)
            strip_layout.addWidget(thumb)

        self._image_strip = strip
        # 插到文本上方：有附件上下文框时紧跟其后，否则置顶
        insert_idx = 1 if getattr(self, 'ctx_frame', None) is not None else 0
        self.content_layout.insertWidget(min(insert_idx, self.content_layout.count()), strip)

    def open_image_viewer(self, image_path):
        """用内部查看器打开本地图片（含 SVG）。

        查看器必须挂在**顶层窗口**上：气泡会在流式渲染 / 重建（``set_content``）
        时被回收，若把查看器作为气泡的子对象，气泡一重建窗口就被连带销毁，
        表现为"图片预览点开一闪就没了"。挂到顶层窗口后，查看器与气泡生命周期
        解耦，实例仍缓存在宿主窗口的 ``_image_viewers`` 中（同图不重复弹窗）。
        """
        if not image_path or not os.path.exists(image_path):
            ToastManager().show(f"Image file not found: {os.path.basename(str(image_path))}", "error")
            return
        host = self.window() or self
        logger.debug("Open image viewer for %s (host=%s)", image_path, type(host).__name__)
        open_image_viewer(image_path, parent=host)

    # --- 3.1b 行内引用交互（悬停预览卡 / 点击详情面板） ---
    def _on_citation_hover(self, index, anchor_rect):
        """正文 ``[n]`` 悬停 / 离开：驱动引用卡片的悬停意图与位置。

        ``index <= 0`` 表示鼠标已离开锚点，转告控制器取消/收尾；
        引用弹窗自身是否真正关闭由控制器按"锚点 + 卡片"的区域轮询决定，
        因此鼠标可以从锚点平滑移入卡片继续操作。
        """
        from src.ui.components.citation_popup import CitationPopupController
        controller = CitationPopupController.instance()
        if index and index > 0 and anchor_rect is not None:
            self._last_citation_rect = anchor_rect
            # 带上本消息编号：每轮回答的引用编号都从 1 重新开始，必须按
            # (消息, 引用号) 定位，历史气泡才不会被新回答的数据覆盖。
            # 同时传入所在窗口：浮层是该窗口的子控件（Wayland 下位置/拖拽才受控）。
            controller.hover(self.index, index, anchor_rect, host=self.window())
        else:
            controller.leave_hover()

    def _wire_bookmark_hover(self, browser):
        """把浏览器上的书签悬停信号转发给上层（气泡不持有预览卡片）。"""
        browser.sig_bookmark_hover.connect(self.sig_bookmark_hover.emit)
        browser.sig_bookmark_move.connect(self.sig_bookmark_move.emit)
        browser.sig_bookmark_leave.connect(self.sig_bookmark_leave.emit)

    def _on_anchor_clicked(self, url):
        """锚点点击统一入口：行内引用展开详情面板，其余链接照旧路由。"""
        text = url.toString() if hasattr(url, "toString") else str(url)
        if text.startswith("ref://"):
            from src.ui.components.citation_popup import CitationPopupController
            index = ImageAwareTextBrowser._ref_index(text)
            if index > 0:
                rect = self._last_citation_rect or QRect()
                CitationPopupController.instance().expand(
                    self.index, index, rect, host=self.window())
                return
        self.sig_link_clicked.emit(text)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        parent = self.parentWidget()
        if parent:
            # 文本区上限为父宽 85%：气泡主体已由布局 stretch 固定为约 85%
            # 父宽，此上限仅作兜底（≥ 气泡内容区实际宽度，正常不触发约束），
            # 防止极端情况下文档 idealWidth 撑破容器
            max_w = int(parent.width() * 0.85)

            if self.blocks_host.maximumWidth() != max_w:
                self.blocks_host.setMaximumWidth(max_w)
                if hasattr(self, 'edit_input'):
                    self.edit_input.setMaximumWidth(max_w)
                # 不再调用 updateGeometry()：宽度约束变化本身会让布局失效，
                # 额外触发一次会在窗口拖动时放大重排抖动。

        self._schedule_height_sync()

    def adjust_edit_height(self):
        doc_h = int(self.edit_input.document().size().height())
        new_h = doc_h + 14
        if new_h > 350:
            self.edit_input.setFixedHeight(350)
            self.edit_input.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        else:
            self.edit_input.setFixedHeight(max(40, new_h))
            self.edit_input.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    def _animate_image_loading(self):
        if not self.downloading_urls:
            self.image_loading_timer.stop()
            return

        self.image_loading_dots = (self.image_loading_dots + 1) % 4

        current_time = time.time()
        timed_out_urls = []
        for url in list(self.downloading_urls):
            if current_time > self.download_timeouts.get(url, current_time + 30):
                timed_out_urls.append(url)

        if timed_out_urls:
            for url in timed_out_urls:
                self.downloading_urls.remove(url)
                if getattr(self, 'download_failed_urls', None) is None:
                    self.download_failed_urls = {}
                self.download_failed_urls[url] = "网络下载超时 (Timeout)"

        self.set_content(self.original_text)

    # --- 3.3 书签：锚点提取、彩色下划线、悬停与跳转定位 ---
    def _iter_bookmark_browsers(self):
        """按文档顺序产出 ``(块下标, 块类型, 浏览器)``。

        块下标 0 固定是正文浏览器；拆分出的表格/代码/引用/思考链从 1 起。
        书签记录里保存块下标只用于"优先在原地找回"，找不到时仍会遍历全部块。
        """
        yield 0, "text", self.lbl_text
        for index, block in enumerate(getattr(self, "_extra_blocks", ()) or ()):
            browser = getattr(block, "browser", None)
            if browser is not None:
                yield index + 1, getattr(block, "_block_kind", "text"), browser

    def _block_ref_of(self, browser):
        for block_index, kind, candidate in self._iter_bookmark_browsers():
            if candidate is browser:
                return block_index, kind
        return 0, "text"

    def _bookmark_payload(self, browser):
        """把"当前选区"变成可持久化的锚点载荷；没有选区时返回 ``None``。

        锚点 = 归一化后的选中文字 + 前后各一小段上下文 + 创建时它是第几次出现。
        重渲染后字符偏移量会变，但这四项合起来足以在文档里重新找回同一段文字。
        """
        try:
            cursor = browser.textCursor()
            if not cursor.hasSelection():
                return None
            doc = browser.document()
            raw = doc.toPlainText()
            start, end = cursor.selectionStart(), cursor.selectionEnd()
            if end <= start:
                return None

            selection = raw[start:end]
            lead = len(selection) - len(selection.lstrip())
            trail = len(selection) - len(selection.rstrip())
            start += lead
            end -= trail
            if end <= start:
                return None
            if end - start > ANCHOR_TEXT_MAX:
                end = start + ANCHOR_TEXT_MAX

            plain = normalize_plain(raw)
            selected = normalize_plain(raw[start:end])
            if not selected.strip():
                return None

            block_index, block_kind = self._block_ref_of(browser)
            return {
                "message_index": self.index,
                "text": selected,
                "prefix": plain[max(0, start - CONTEXT_LEN):start],
                "suffix": plain[end:end + CONTEXT_LEN],
                "occurrence": plain[:start].count(selected),
                "block": block_index,
                "block_kind": block_kind,
            }
        except Exception as e:      # pragma: no cover - 纯防御
            logger.warning("Failed to build bookmark anchor for message #%s: %s",
                           getattr(self, "index", -1), e)
            return None

    def _locate_bookmark(self, bookmark):
        """在当前的（可能已重渲染的）文档里重新定位书签，返回落点三元组。"""
        preferred = int(bookmark.get("block", 0) or 0)
        preferred_kind = str(bookmark.get("block_kind") or "")
        browsers = list(self._iter_bookmark_browsers())
        browsers.sort(key=lambda item: 0 if item[0] == preferred else 1)

        best = None
        for block_index, kind, browser in browsers:
            try:
                plain = normalize_plain(browser.document().toPlainText())
            except RuntimeError:
                continue
            hit = find_anchor(plain, bookmark)
            if hit is None:
                continue
            score = 2.0 if block_index == preferred else 0.0
            if preferred_kind and kind == preferred_kind:
                score += 0.5
            if best is None or score > best[0]:
                best = (score, browser, hit[0], hit[1])
            if score >= 2.5:        # 原地且块类型一致：不必再看其它块
                break
        if best is None:
            return None
        return best[1], best[2], best[3]

    def bookmarks(self):
        return list(self._bookmarks)

    def apply_bookmarks(self, bookmarks, animate_ids=None):
        """整体替换本气泡的书签并重绘下划线（流式/主题重渲染后也会被调用）。"""
        self._bookmarks = normalize_bookmarks(bookmarks)
        self._bookmark_index = {b["id"]: b for b in self._bookmarks}
        self._apply_bookmark_highlights(animate_ids=animate_ids)

    def refresh_bookmarks(self, bookmarks):
        """书签内容变化（例如删除）后刷新：优先整篇重渲染，彻底清掉旧下划线。"""
        self._bookmarks = normalize_bookmarks(bookmarks)
        self._bookmark_index = {b["id"]: b for b in self._bookmarks}
        tool = getattr(self, "_owner_tool", None)
        if tool is not None and hasattr(tool, "rerender_bubble_from_source"):
            try:
                if tool.rerender_bubble_from_source(self):
                    return
            except Exception as e:
                logger.warning("Bookmark refresh re-render failed; falling back: %s", e)
        self._clear_bookmark_marks()
        self._apply_bookmark_highlights()

    def _apply_bookmark_highlights(self, animate_ids=None):
        self._bookmark_ranges = {}
        # 先清掉所有浏览器上的旧下划线：书签被删 / 重新定位后不能留下残线
        for _index, _kind, browser in self._iter_bookmark_browsers():
            setter = getattr(browser, "set_bookmark_marks", None)
            if callable(setter):
                setter([])
        if not self._bookmarks:
            return

        animate = set(animate_ids or ())
        marks = {}
        for bookmark in self._bookmarks:
            located = self._locate_bookmark(bookmark)
            if located is None:
                logger.debug("Bookmark %s not found after re-render (message #%s)",
                             bookmark.get("id"), getattr(self, "index", -1))
                continue
            browser, start, end = located
            alpha = 0 if bookmark["id"] in animate else _BOOKMARK_TINT_ALPHA
            self._merge_bookmark_format(browser, start, end, bookmark, alpha)
            self._bookmark_ranges[bookmark["id"]] = (browser, start, end)
            marks.setdefault(browser, []).append((start, end, bookmark["color"]))

        for browser, segments in marks.items():
            setter = getattr(browser, "set_bookmark_marks", None)
            if callable(setter):
                setter(segments)

        if animate:
            # 新书签先只画下划线，再让背景色淡入：避免"啪"地出现一块色条。
            QTimer.singleShot(0, self, lambda ids=tuple(animate): self._fade_in_bookmarks(ids))
        self._schedule_height_sync()

    def _merge_bookmark_format(self, browser, start, end, bookmark, alpha):
        """写入书签 id 与背景染色。

        下划线不交给 ``QTextCharFormat``：Qt 的下划线固定 1px、无法调粗细，
        统一由 :meth:`ImageAwareTextBrowser.paintEvent` 自绘 2px。
        """
        try:
            doc = browser.document()
            cursor = QTextCursor(doc)
            cursor.setPosition(max(0, start))
            cursor.setPosition(min(end, doc.characterCount() - 1), QTextCursor.KeepAnchor)
            fmt = QTextCharFormat()
            fmt.setProperty(_BOOKMARK_PROPERTY, bookmark["id"])
            if alpha > 0:
                tint = QColor(bookmark["color"])
                tint.setAlpha(max(0, min(255, int(alpha))))
                fmt.setBackground(tint)
            cursor.mergeCharFormat(fmt)
        except RuntimeError:        # 控件已销毁（切换标签页 / 清空历史）
            pass
        except Exception as e:      # pragma: no cover - 纯防御
            logger.debug("Apply bookmark format failed: %s", e)

    def _fade_in_bookmarks(self, bookmark_ids, step=0):
        """书签背景染色的 4 帧淡入（约 150ms），下划线始终可见。"""
        steps = (8, 16, _BOOKMARK_TINT_ALPHA)
        if step >= len(steps):
            return
        alpha = steps[step]
        for bookmark_id in bookmark_ids:
            self._tint_bookmark(bookmark_id, alpha)
        QTimer.singleShot(
            45, self,
            lambda ids=tuple(bookmark_ids), s=step + 1: self._fade_in_bookmarks(ids, s))

    def _tint_bookmark(self, bookmark_id, alpha):
        entry = self._bookmark_ranges.get(bookmark_id)
        bookmark = self._bookmark_index.get(bookmark_id)
        if entry is None or bookmark is None:
            return
        browser, start, end = entry
        self._merge_bookmark_format(browser, start, end, bookmark, alpha)

    def pulse_bookmark(self, bookmark_id):
        """跳转到书签后做一次短暂的高亮脉冲，指示"就是这一段"。"""
        if bookmark_id not in self._bookmark_ranges:
            return
        for delay, alpha in ((0, 95), (150, _BOOKMARK_TINT_ALPHA),
                             (300, 75), (450, _BOOKMARK_TINT_ALPHA)):
            QTimer.singleShot(
                delay, self,
                lambda a=alpha, bid=bookmark_id: self._tint_bookmark(bid, a))

    def _clear_bookmark_marks(self):
        """清掉已记录区间上的染色与 id（整篇重渲染不可用时的兜底）。

        不下发 ``NoUnderline``：书签不再使用字符格式下划线，若在这里清掉会把
        链接自带的默认下划线一并抹掉。自绘下划线随 ``set_bookmark_marks([])``
        消失。
        """
        for browser, start, end in list(self._bookmark_ranges.values()):
            try:
                doc = browser.document()
                cursor = QTextCursor(doc)
                cursor.setPosition(max(0, start))
                cursor.setPosition(min(end, doc.characterCount() - 1),
                                    QTextCursor.KeepAnchor)
                fmt = QTextCharFormat()
                fmt.setBackground(QBrush())
                fmt.setProperty(_BOOKMARK_PROPERTY, "")
                cursor.mergeCharFormat(fmt)
            except RuntimeError:
                continue
        for _index, _kind, browser in self._iter_bookmark_browsers():
            setter = getattr(browser, "set_bookmark_marks", None)
            if callable(setter):
                setter([])
        self._bookmark_ranges = {}

    def bookmark_anchor_point(self, bookmark_id):
        """书签在**气泡坐标系**中的落点；定位失败时返回 ``None``。"""
        entry = self._bookmark_ranges.get(bookmark_id)
        if entry is None:
            return None
        browser, start, _end = entry
        try:
            cursor = QTextCursor(browser.document())
            cursor.setPosition(start)
            rect = browser.cursorRect(cursor)
            return browser.viewport().mapTo(self, rect.topLeft())
        except RuntimeError:
            return None

    def bookmark_id_at(self, browser, pos):
        getter = getattr(browser, "bookmark_id_at", None)
        return getter(pos) if callable(getter) else ""

    @staticmethod
    def _resolve_local_file_at(source, pos) -> str:
        """解析右键位置是否落在本地 ``file://`` 超链接上，返回本地路径（否则空串）。"""
        anchor_fn = getattr(source, "anchorAt", None)
        if not callable(anchor_fn):
            return ""
        href = ""
        try:
            href = str(anchor_fn(pos) or "").strip()
        except Exception:
            href = ""
        if not href:
            vp = getattr(source, "viewport", None)
            if callable(vp):
                try:
                    viewport = vp()
                    if viewport is not None:
                        href = str(anchor_fn(viewport.mapFrom(source, pos)) or "").strip()
                except Exception:
                    href = ""
        if not href or not href.lower().startswith("file://"):
            return ""
        from PySide6.QtCore import QUrl

        qurl = QUrl(href)
        qurl.setQuery("")
        qurl.setFragment("")
        local_path = qurl.toLocalFile()
        if not local_path:
            from urllib.parse import unquote, urlparse

            parsed = urlparse(href)
            local_path = unquote(parsed.path or "")
            if len(local_path) >= 3 and local_path[0] == "/" and local_path[2] == ":":
                local_path = local_path[1:]
        return os.path.abspath(local_path) if local_path else ""

    @staticmethod
    def _open_file_location(local_path: str) -> None:
        """在系统文件管理器中打开本地文件/工作区产物所在位置。"""
        from src.core.platform_env import reveal_in_file_manager

        target = os.path.abspath(str(local_path or ""))
        if not target:
            return
        if not os.path.exists(target):
            parent = os.path.dirname(target)
            if parent and os.path.isdir(parent):
                target = parent
            else:
                ToastManager().show(
                    tr("File not found: {name}").format(name=os.path.basename(local_path)),
                    "warning",
                )
                return
        if not reveal_in_file_manager(target):
            ToastManager().show(
                tr("Could not open folder: {path}").format(
                    path=os.path.dirname(target) if os.path.isfile(target) else target
                ),
                "warning",
            )

    def show_context_menu(self, pos):
        tm = ThemeManager()
        menu = QMenu(self)
        menu.setStyleSheet(f"""
                    QMenu {{ background-color: {tm.color('bg_card')}; color: {tm.color('text_main')}; border: 1px solid {tm.color('border')}; border-radius: 4px; padding: 4px; }} 
                    QMenu::item {{ padding: 6px 20px; border-radius: 2px; }}
                    QMenu::item:selected {{ background-color: {tm.color('btn_hover')}; }}
                """)

        source = self.sender()
        if not isinstance(source, QWidget):
            source = self.lbl_text

        # 工作区 / 本地 file:// 超链接右键：提供「打开文件位置」快速定位到工作目录
        local_file = self._resolve_local_file_at(source, pos)
        if local_file:
            act_reveal = menu.addAction(
                tm.icon("folder", "text_main"), tr("Open File Location")
            )
            act_reveal.triggered.connect(
                lambda _=False, p=local_file: self._open_file_location(p)
            )
            menu.addSeparator()

        # 书签：只有存在选区时才可添加；右键落在已有书签上时额外给出移除入口。
        has_selection = False
        try:
            has_selection = bool(source.textCursor().hasSelection())
        except (AttributeError, RuntimeError):
            has_selection = False
        act_bookmark = menu.addAction(tm.icon("bookmark", "text_main"), tr("Add Bookmark"))
        act_bookmark.setEnabled(has_selection)
        act_bookmark.setToolTip(tr("Select some text first."))
        act_bookmark.triggered.connect(lambda: self._request_bookmark(source))

        hovered_bookmark = self.bookmark_id_at(source, pos)
        if hovered_bookmark:
            act_remove = menu.addAction(
                tm.icon("delete", "danger"), tr("Remove Bookmark"))
            act_remove.triggered.connect(
                lambda _=False, bid=hovered_bookmark:
                self.sig_bookmark_remove_requested.emit(bid))
        menu.addSeparator()

        act_copy = menu.addAction(tm.icon("copy", "text_main"), tr("Copy Plain Text"))
        act_copy.triggered.connect(self.copy_plain_text)

        act_copy_md = menu.addAction(tm.icon("file-text", "text_main"), tr("Copy Markdown"))
        act_copy_md.triggered.connect(self.copy_markdown)


        if self.is_user and self._can_edit:
            act_edit = menu.addAction(tm.icon("edit", "text_main"), tr("Edit"))
            act_edit.triggered.connect(self.toggle_edit)

        menu.exec(source.mapToGlobal(pos))

    def _request_bookmark(self, browser):
        payload = self._bookmark_payload(browser)
        if payload is None:
            ToastManager().show(tr("Select some text first."), "warning")
            return
        logger.info("Bookmark requested: message #%s, %d chars, block=%s",
                    getattr(self, "index", -1), len(payload.get("text", "")),
                    payload.get("block"))
        self.sig_bookmark_requested.emit(payload)

    def disable_edit(self):
        """"只作用于最新一条问题"的入口一并收起：编辑 + 重新发起。

        两者共用一条判据（``_can_edit``）：新问题一入场，旧问题上这两个入口就都不该
        再响应——点下去会把"当前轮次之外"的内容重跑一遍。因此放在同一个方法里收，
        不另立一套"哪条才是最新"的判定。
        """
        self._can_edit = False
        if hasattr(self, 'btn_edit'):
            self.btn_edit.setVisible(False)
        self._refresh_regenerate_visible()
        if self.is_editing:
            self.cancel_edit()

    def set_regenerate_available(self, available: bool):
        """本轮对话是否**已结束**——只有结束了才给出"重新发起"入口。

        由对话面板按生成生命周期统一下发，气泡不自判"忙不忙"：整轮是否结束只有一处
        判据（见 ``ChatBubblesMixin._sync_regenerate_available``），这里只负责与
        "是不是最新一条"（``_can_edit``）取交集。

        为什么必须有这条：本轮还在跑（或停在等待作答的暂停态）时给出入口，点下去要么
        与新任务抢同一条生成管线、要么重跑一段还没落定的内容；这两种结果都不该由一次
        误点触发。因此"忙"时直接不给入口，而不是给一个点了会被拒的按钮。
        """
        self._regenerate_available = bool(available)
        self._refresh_regenerate_visible()

    def _refresh_regenerate_visible(self):
        """"最新一条" ∧ "本轮已结束" → 显示；其余一律收起。"""
        btn = getattr(self, 'btn_regenerate', None)
        if btn is not None:
            btn.setVisible(getattr(self, '_regenerate_available', False) and self._can_edit)

    # --- 3.2 富文本浏览器 / 滚动块的统一样式（随主题刷新） ---
    def _browser_qss(self) -> str:
        """正文浏览器 / 块内浏览器的 QSS：透明底 + 主题文字色 + 全局字体。

        字号来自用户可调排版参数（``self._typo``）；这里只管字号与字体栈，
        字符间距由文档默认字体下发（QSS 的 ``letter-spacing`` 不被支持，
        见 :meth:`_ensure_document_font`）。

        选择器带 ``#BubbleText``：不加 id 的话，宿主容器样式表里等优先级的
        ``QTextEdit { background/border/padding }``（对话框的通用输入框规则）
        会盖住这里——Qt 在特异性相同时祖先样式优先，于是正文外多出一层"底纹"。

        ``margin: 0`` 同样必要：全局样式表里有一条裸 ``QAbstractScrollArea
        { margin: 1px }``（qdarktheme 下发），会让浏览器的**视口**四边内缩，正文
        被吃掉几像素，也把气泡的整体高度余量算错（见 ``_BROWSER_HEIGHT_SLACK``）。
        """
        tm = ThemeManager()
        # 字体栈与 HTML 内联样式同源（西文族优先、CJK 族回退），见
        # text_formatter.qt_font_family_css 的说明。
        css_family = qt_font_family_css()
        return f"""
            {_BROWSER_SELECTOR} {{
                background-color: transparent; color: {tm.color('text_main')};
                border: none; padding: 0px; margin: 0px;
                font-size: {self._typo['font_size']:.0f}px; font-family: {css_family};
            }}
        """

    def _scrollbar_qss(self) -> str:
        """气泡内滚动块（表格/引用/代码/思考链）的滚动条样式。

        与聊天滚动区共用同一套 overlay 样式（唯一实现在 theme_manager）：
        滑块常态即为浅色可见，鼠标移入或拖动时加深。常态必须可见——宽表格 /
        长代码行下方的横向滚动条若常态透明，用户看不出内容还能左右滚动。

        作用域限定在 ``#BubbleBlock`` 内：否则宿主容器的 ``QScrollBar { ... }``
        会以同样的"祖先优先"规则把气泡内的滚动条换掉（粗细、滑块色全变），
        预览与聊天页就不再一致。
        """
        return overlay_scrollbar_qss(thickness=8, prefix=_BLOCK_SELECTOR)

    def _style_block(self, block):
        """给独立滚动块套上当前主题的滚动条、整块底纹与浏览器样式。"""
        if isinstance(block, CodeBlockWidget):
            tm = ThemeManager()
            block.setStyleSheet(
                f"QFrame#CodeBlockContainer {{"
                f" background-color: {tm.color('code_bg')};"
                f" border: 1px solid {tm.color('code_border')};"
                f" border-radius: 6px; }}"
                f"QWidget#CodeBlockHeader {{"
                f" background-color: transparent;"
                f" border-bottom: 1px solid {tm.color('code_border')}; }}"
                f"QLabel#CodeBlockLang {{"
                f" color: {tm.color('text_muted')};"
                f" font-size: 11px; font-weight: {strong_weight_css()};"
                f" background: transparent; border: none; }}"
                f"QPushButton#CodeBlockCopyBtn {{"
                f" background: transparent; border: none;"
                f" color: {tm.color('text_muted')}; font-size: 11px;"
                f" padding: 2px 6px; border-radius: 4px; }}"
                f"QPushButton#CodeBlockCopyBtn:hover {{"
                f" color: {tm.color('text_main')};"
                f" background-color: {tm.color('btn_hover')}; }}"
            )
            block.scroll_area.setStyleSheet(
                self._scrollbar_qss()
                + f"\nQScrollArea#{_BLOCK_OBJECT_NAME} {{ background-color: transparent; border: none; }}"
            )
            block.browser.setStyleSheet(self._browser_qss())
            return
        block.setStyleSheet(self._scrollbar_qss() + self._block_chrome_qss(block))
        block.browser.setStyleSheet(self._browser_qss())

    def _block_chrome_qss(self, block: "OverflowBlock") -> str:
        """代码块的**整体底纹 + 边框**；其余块类型返回空串。

        代码块必须由**承载它的容器**画底纹与边框，不能靠 ``<pre>``：Qt 富文本不
        支持块级 ``border``（被静默忽略），``background-color`` 又是**逐
        QTextBlock** 绘制的——行距产生的行间间隙不被覆盖，视觉上就成了一排断开的
        灰条（"每行一条底纹"）。把底色与边框放到容器上，行间间隙由容器底色补齐，
        整块自然连成一片；容器内 ``<pre>`` 的底色用的是同一个 ``code_bg``，因此
        不会叠出第二层。
        """
        if getattr(block, '_block_kind', '') != 'code':
            return ""
        tm = ThemeManager()
        return (f"\nQScrollArea#{_BLOCK_OBJECT_NAME} {{"
                f" background-color: {tm.color('code_bg')};"
                f" border: 1px solid {tm.color('code_border')};"
                f" border-radius: 4px; }}")

    def _apply_theme(self):
        tm = ThemeManager()
        # 注入"西文族优先 + CJK 族回退"的字体栈：栈内所有族都经过存在性校验，
        # 不含 system-ui 之类通用关键字，避免 Qt 走 last-resort 回退。
        css_family = qt_font_family_css()

        # MSG_ERROR 气泡：错误框线（danger 左侧竖条 + 浅色底）由
        # ErrorPanelWidget 统一承载，容器使用与 AI 气泡一致的卡片样式，
        # 避免双重描边，保证全应用报错美术样式一致。
        if self.is_user:
            bg_color = hex_to_rgba(tm.color('success'), 0.15) if tm.current_theme == 'dark' else hex_to_rgba(
                tm.color('success'), 0.1)
            border_color = tm.color('success')
            self.content_container.setStyleSheet(f"""
                QWidget#BubbleWrapper {{
                    background-color: {bg_color};
                    border: 1px solid {border_color};
                    border-radius: 8px;
                }}
            """)
        else:
            bg_color = tm.color('bg_card')
            border_color = tm.color('border')
            self.content_container.setStyleSheet(f"""
                QWidget#BubbleWrapper {{
                    background-color: {bg_color};
                    border: 1px solid {border_color};
                    border-radius: 8px;
                }}
            """)

        # 结构性容器（正文宿主 / 按钮行 / 弹簧占位 / 滚动块）必须显式透明：全局
        # 样式表里那条裸 ``QWidget`` 背景规则会把它们逐个填成与气泡无关的底色
        # （见 _STRUCTURAL_QSS 的说明）。规则挂在气泡本体上，因此对
        # content_container 的兄弟节点（弹簧占位）同样生效。
        self.setStyleSheet(_STRUCTURAL_QSS)

        self.lbl_text.setStyleSheet(self._browser_qss() + self._scrollbar_qss())

        # 拆分出的滚动块（表格 / 引用 / 代码块 / 思考链）同步刷新配色
        for block in getattr(self, '_extra_blocks', ()):
            self._style_block(block)

        self.edit_input.setStyleSheet(f"""
            {_EDIT_SELECTOR} {{ 
                background-color: {tm.color('bg_input')}; color: {tm.color('text_main')}; border: 1px solid {tm.color('accent')}; 
                border-radius: 6px; padding: 6px 10px; font-family: {css_family}; font-size: {self._typo['font_size']:.0f}px;
            }}
        """)

        btn_style = f"QPushButton {{ background-color: transparent; border: none; color: {tm.color('text_muted')}; font-size: 12px; padding: 2px 4px; border-radius: 4px; }} QPushButton:hover {{ color: {tm.color('text_main')}; background-color: {tm.color('btn_hover')}; }}"
        self.btn_copy.setStyleSheet(btn_style)
        if hasattr(self, 'btn_copy_md'): self.btn_copy_md.setStyleSheet(btn_style)
        if hasattr(self, 'btn_edit'): self.btn_edit.setStyleSheet(btn_style)
        if hasattr(self, 'btn_cancel'): self.btn_cancel.setStyleSheet(btn_style)

        # 重新发起：与复制按钮同一套取值（图标 + 文字都随主题刷新，深/浅模式一致）
        if hasattr(self, 'btn_regenerate'):
            self.btn_regenerate.setIcon(tm.icon("sync", "text_muted"))
            self.btn_regenerate.setStyleSheet(btn_style)

        # Confirm：原为固定蓝，改为主题取色后随深浅模式自动刷新。
        if hasattr(self, 'btn_confirm'):
            self.btn_confirm.setIcon(tm.icon("check-circle", "bg_main"))
            self.btn_confirm.setStyleSheet(f"""
                QPushButton {{ background-color: {tm.color('academic_blue')}; border: none;
                               color: #ffffff; font-size: 12px; padding: 5px 12px;
                               border-radius: 4px; font-weight: {strong_weight_css()}; }}
                QPushButton:hover {{ background-color: {tm.color('academic_blue_hover')}; }}
            """)

        if hasattr(self, 'ctx_frame'):
            self.ctx_frame.setStyleSheet(f"""
                QFrame#ContextFrame {{ background-color: {hex_to_rgba(tm.color('bg_input'), 0.5)}; border-left: 3px solid {tm.color('accent')}; border-radius: 4px; }}
            """)
            self.ctx_header.setStyleSheet(
                f"color: {tm.color('accent')}; font-size: 11px; font-weight: {strong_weight_css()}; border: none; background: transparent; font-family: {css_family};")
            self.ctx_content.setStyleSheet(
                f"color: {tm.color('text_muted')}; font-size: 12px; border: none; background: transparent; font-family: {css_family}; margin: 0px; padding: 0px;")

        # 未内嵌附件的占位横幅：主题切换后同步配色
        self._style_placeholder_frame()

        # QSS 重新应用（polish）会改变控件字体并可能同步覆盖文档默认字体，
        # 必须在其后重新固化无衬线默认字体，保证正文渲染命中预定字体。
        self._ensure_document_font()
        self._apply_token_stats_style()

    def _rerender_on_theme(self):
        """主题切换后重渲染富文本内容。

        ``TextFormatter`` 把标题色、代码块/行内代码底色、表格表头底色等
        以 HTML 内联样式写入文档（内联样式优先级高于 QSS），此外
        ``format_chat_text`` 注入的 think 折叠面板与 Mermaid 卡片也自带
        主题色固化的内联样式。因此主题切换时仅刷 QSS 不够，必须重渲染：

        1. 首选让所属 ChatTool 用**原始文本**重跑完整渲染管线
           （``rerender_bubble_from_source``）——只有这样才能刷新 think 面板
           与 Mermaid 卡片这类由上游生成的区块；
        2. 拿不到原始文本时回退为对 ``original_text`` 重渲染：渲染管线本身
           已做幂等处理（先清除上次注入的内联样式再按当前主题重建），因此
           标题/表格/代码块等仍能正确切换主题。

        图片下载缓存与卡片去重集保证重渲染不产生副作用（不重复下载、
        不重复插卡）。
        """
        tool = getattr(self, '_owner_tool', None)
        if tool is not None and hasattr(tool, 'rerender_bubble_from_source'):
            try:
                if tool.rerender_bubble_from_source(self):
                    return
            except Exception as e:
                logger.warning(f"Source-based re-render failed, falling back: {e}")
        try:
            self.set_content(self.original_text)
        except Exception as e:
            logger.warning(f"Failed to re-render bubble content on theme change: {e}")

    def set_loading(self, loading: bool):
        self.is_loading = loading
        if loading:
            self.loading_dots = 0
            self._loading_phase = 0
            self._loading_ticks = 0
            self._loading_caption = None
            self.btn_widget.hide()

            if not self.original_text.strip():
                _write_browser_html(self.lbl_text, self._loading_label())
                self.loading_timer.start(500)
            else:
                self.set_content(self.original_text)
        else:
            self.loading_timer.stop()
            self._loading_caption = None
            self.btn_widget.show()
            self.set_content(self.original_text)

    def set_loading_caption(self, caption: str):
        """设置等待阶段的阶段名（如 "Contacting the model"），叠加在动态加载
        指示器上；传空串则恢复提示词自动轮换。

        相比直接把阶段文本写进正文，这样做有两个好处：一是等待期间始终保留
        跳动圆点，不会出现"卡住的静态文字"；二是阶段切换只改一行提示，不污染
        消息正文。若气泡当前已有正文，则本调用只更新状态，不打断正文渲染。
        """
        self._loading_caption = (caption or "").strip() or None
        if self.is_loading and not self.original_text.strip():
            _write_browser_html(self.lbl_text, self._loading_label())
            if not self.loading_timer.isActive():
                self.loading_timer.start(500)

    def _loading_label(self) -> str:
        """构造当前加载提示文案（阶段名优先，否则按 tick 轮换提示词）。"""
        caption = self._loading_caption
        if not caption:
            phase = self._loading_phase % len(_LOADING_PHRASES)
            caption = _LOADING_PHRASES[phase]
        return f"{caption}{'.' * self.loading_dots}"

    def _animate_loading(self):
        if self.original_text.strip():
            self.loading_timer.stop()
            return

        self.loading_dots = (self.loading_dots + 1) % 4
        # 无外部阶段文案时，按固定 tick 轮换提示词，避免长时间停在同一句话。
        if not self._loading_caption:
            self._loading_ticks += 1
            if self._loading_ticks % _LOADING_PHRASE_TICKS == 0:
                self._loading_phase = (self._loading_phase + 1) % len(_LOADING_PHRASES)
        _write_browser_html(self.lbl_text, self._loading_label())

    # --- 4.5 R 绘图卡片提取（流式标记 → 固定 QWidget） ---
    def _extract_rplot_cards(self, text: str) -> str:
        """检测 ``<rplot_card data="...">`` 标记并转换为 RPlotCardWidget。

        - 标记内为 base64 编码的 JSON（见 runtime._handle_plot_result）。
        - 去重、插入与残留标记清理统一由 :meth:`_render_marker_cards` 处理（规则取自
          :mod:`src.ui.components.card_registry`），``set_content`` 被流式多次调用也
          只会插入一张卡。
        """
        def _create(data):
            from src.ui.components.r_plot_card import RPlotCardWidget
            # 复制 Markdown 要带出绘图源码：建卡时留下载荷（去重由 card_registry
            # 完成，同一张图只会记一次），顺序即卡片出现顺序。
            self._plot_card_payloads.append(data)
            return RPlotCardWidget(data)

        return self._render_marker_cards(text, "r_plot", _create)

    # --- 4.6 Plot 方案确认卡片提取（流式标记 → 固定 QWidget） ---
    def _extract_plot_plan_cards(self, text: str) -> str:
        """检测 ``<plot_plan data="...">`` 标记并转换为 PlotPlanCardWidget。

        - 标记内为 base64 编码的 JSON（见 runtime._handle_propose_plot_plan）。
        - 卡片允许用户查看 / 编辑 / 翻译 / 确认绘图方案；确认后通过
          ``sig_plot_plan_confirm`` 将最终需求（英文）交给 ChatTool 重新发送。
        - 去重、插入与残留标记清理统一由 :meth:`_render_marker_cards` 处理。
        """
        def _create(data):
            from src.ui.components.plot_plan_card import PlotPlanCardWidget

            card = PlotPlanCardWidget(data, translator_config=self.translator_config)
            card.sig_confirm.connect(self.sig_plot_plan_confirm)
            self._wire_card_state(card)
            return card

        return self._render_marker_cards(text, "plot_plan", _create)

    # --- 4.7 Ask-user 澄清卡（文本标记提取 + 结构化事件双通道） ---
    def _build_ask_user_card(self, data):
        """建卡 + 接线；去重与插入由统一路径负责（见 :meth:`_render_marker_cards`）。"""
        from src.ui.components.ask_user_card import AskUserCardWidget

        card = AskUserCardWidget(data)
        card.sig_submit.connect(self.sig_ask_user_submit)
        self._wire_card_state(card)
        return card

    def _create_ask_user_card(self, data) -> bool:
        """创建 ask_user 卡并插入气泡（返回是否创建）。

        卡片可能从两条通道到达：文本标记（历史持久化后备）与结构化
        事件（runtime 暂存载荷，任务层经状态事件送达）。两路竞速，去重口径
        由 :mod:`src.ui.components.card_registry` 统一给出，只会渲染一张。
        """
        from src.ui.components import card_registry as registry

        if registry.begin_card(self, "ask_user", data or {}) is None:
            return False
        registry.insert_card(self, self._build_ask_user_card(data))
        return True

    def attach_ask_user_card(self, data):
        """结构化事件入口：由 ChatTool._on_chat_result 调用（UI 线程）。"""
        try:
            self._create_ask_user_card(data)
        except Exception as e:
            logger.error(f"Failed to attach ask-user card: {e}")

    def _extract_ask_user_cards(self, text: str) -> str:
        """检测 ``<ask_user data="...">`` 标记并转换为 AskUserCardWidget。

        标记内为 base64 编码的 JSON（见 runtime._handle_ask_user）；用户在
        卡内点选/输入答案后通过 ``sig_ask_user_submit`` 交回发送管线。
        主通路为结构化事件（attach_ask_user_card），本提取为历史重渲染
        提供后备。
        """
        return self._render_marker_cards(text, "ask_user", self._build_ask_user_card)

    # --- 4.8 Deep-plan 计划确认卡提取（流式标记 → DeepPlanCardWidget） ---
    def _extract_deep_plan_cards(self, text: str) -> str:
        """检测 ``<deep_plan data="...">`` 标记并转换为 DeepPlanCardWidget。

        标记内为 base64 编码的 JSON（见 chat_tasks._propose_deep_plan）；
        用户确认/跳过后分别触发 ``sig_deep_plan_confirm`` / ``sig_deep_plan_skip``。
        去重、插入与残留标记清理统一由 :meth:`_render_marker_cards` 处理。
        """
        def _create(data):
            from src.ui.components.deep_plan_card import DeepPlanCardWidget

            card = DeepPlanCardWidget(data)
            card.sig_confirm.connect(self.sig_deep_plan_confirm)
            card.sig_skip.connect(self.sig_deep_plan_skip)
            self._wire_card_state(card)
            return card

        return self._render_marker_cards(text, "deep_plan", _create)

    def _insert_card(self, card):
        """把交互卡片插到气泡尾部按钮区之前（多种卡片共用的插入逻辑）。"""
        anchor = getattr(self, "btn_widget", None)
        idx = self.content_layout.indexOf(anchor) if anchor is not None else -1
        if idx >= 0:
            self.content_layout.insertWidget(idx, card)
        else:
            self.content_layout.addWidget(card)

    # --- 4.8b 组件统一渲染与快照（协议见 src/ui/components/card_registry.py） ---
    def _render_marker_cards(self, text: str, kind: str, create) -> str:
        """内置组件的统一标记渲染：去重 → 建卡 → 插入 → 清理残留标记。

        正则、去重键与清理规则一律取自 :mod:`src.ui.components.card_registry`
        的登记表，避免各抽取器各写一份；外部注册的组件类型则走
        ``card_registry.extract_registered_cards``（同一套机制）。

        :param kind: 已登记的类型名
        :param create: ``(data) -> widget | None``，只负责建卡与信号接线
        """
        from src.ui.components import card_registry as registry

        spec = registry.spec(kind)
        if spec is None or f"<{spec.tag}" not in text:
            return text

        def _replace(match):
            data = registry.decode_payload(match.group(1))
            if data is None:
                return ""
            if registry.begin_card(self, kind, data) is None:
                return ""
            try:
                widget = create(data)
                if widget is not None:
                    registry.insert_card(self, widget)
            except Exception as e:
                logger.error("Failed to create '%s' card: %s", kind, e)
            return ""

        text = spec.marker.sub(_replace, text)
        for pattern in spec.cleanup:
            text = pattern.sub("", text)
        return text

    def _wire_card_state(self, card):
        """把组件的"交互落定"信号接到本气泡（转发给会话层回写历史）。"""
        sig = getattr(card, "sig_state_changed", None)
        if sig is not None:
            sig.connect(self._on_card_state_changed)

    def _on_card_state_changed(self):
        """中转：组件 → 气泡 → ChatTool（见 ChatSessionMixin._on_bubble_cards_changed）。"""
        try:
            self.sig_card_state_changed.emit(self)
        except Exception as e:
            logger.warning("Failed to forward card state change: %s", e)

    def card_snapshots(self):
        """气泡内全部组件的用户交互结果，写进历史条目的 ``ui_components``。"""
        from src.ui.components import card_registry as registry
        return registry.snapshot_cards(self)

    def restore_card_states(self, snapshots):
        """回灌历史组件的交互结果并**全部冻结**：只读，但文字仍可框选复制。"""
        from src.ui.components import card_registry as registry
        applied = registry.restore_cards(self, snapshots)
        if applied:
            logger.debug("Restored %d card state(s) on bubble #%s.", applied, self.index)
        return applied

    # --- 4.9 统一错误面板提取（流式标记 → 固定 QWidget） ---
    def _extract_error_panels(self, text: str) -> str:
        """检测 ``<error_panel data="...">`` 标记并转换为 ErrorPanelWidget。

        与 ``<rplot_card>`` / ``<plot_plan>`` 相同的协议：core/task 层产出
        base64 标记（见 src/core/llm_errors.py），UI 层解码渲染为统一
        错误面板（含可折叠的 Technical Details 技术详情栏）。
        去重、插入与残留标记清理统一由 :meth:`_render_marker_cards` 处理。
        """
        def _create(data):
            from src.ui.components.error_panel import ErrorPanelWidget
            return ErrorPanelWidget(data)

        return self._render_marker_cards(text, "error_panel", _create)

    # --- 4.8 MSG_ERROR 气泡统一渲染 ---
    def _render_error_payload(self, text: str):
        """MSG_ERROR 气泡统一渲染：解析 JSON payload -> ErrorPanelWidget。

        兼容非 JSON 纯文本（如开发提示），回退为 "Generation Terminated"
        通用标题；多次调用（如 set_loading 复原）时幂等更新同一面板。
        """
        import json
        try:
            data = json.loads(text)
            if not isinstance(data, dict):
                raise ValueError("payload is not a dict")
        except ValueError:
            data = {"title": "Generation Terminated", "body": text, "details": ""}

        if getattr(self, '_error_panel', None) is None:
            from src.ui.components.error_panel import ErrorPanelWidget
            self._error_panel = ErrorPanelWidget(data)
            idx = self.content_layout.indexOf(self.blocks_host)
            if idx >= 0:
                self.content_layout.insertWidget(idx, self._error_panel)
            else:
                self.content_layout.addWidget(self._error_panel)
        else:
            self._error_panel.update_payload(data)

        self.blocks_host.setVisible(False)

    # --- Token 用量展示（AI 气泡） ---
    def set_token_stats(self, prompt_tokens, completion_tokens, estimated=False, elapsed_ms=None):
        """在气泡按钮行显示本次生成任务的 token 用量与本轮耗时。

        数据来源：provider 返回的真实 usage（runtime 逐步累计）；provider
        未返回 usage 时为估算值（estimated=True，显示带 ~ 前缀）。用户
        气泡或数据无效时不显示。``elapsed_ms`` 为本轮墙钟耗时（毫秒），
        缺省则不显示耗时段。
        """
        if self.is_user:
            return
        try:
            p_txt = f"{int(prompt_tokens):,}"
            c_txt = f"{int(completion_tokens):,}"
        except (TypeError, ValueError):
            return
        if getattr(self, "lbl_token_stats", None) is None:
            from PySide6.QtWidgets import QLabel
            self.lbl_token_stats = QLabel()
            self.lbl_token_stats.setVisible(False)
            # 插到按钮组最前（Copy 之前），不干扰既有按钮布局
            self.btn_layout.insertWidget(0, self.lbl_token_stats)
        prefix = "~" if estimated else ""
        text = f"{prefix}Tokens: {p_txt} in / {c_txt} out"
        elapsed_txt = self._format_elapsed(elapsed_ms)
        if elapsed_txt:
            text += f"  ·  {elapsed_txt}"
        self.lbl_token_stats.setText(text)
        if elapsed_txt:
            self.lbl_token_stats.setToolTip(f"This turn took {elapsed_txt} (wall clock).")
        self.lbl_token_stats.setVisible(True)
        self._apply_token_stats_style()

    @staticmethod
    def _format_elapsed(elapsed_ms) -> str:
        """把毫秒格式化为可读耗时；无效或非正值返回空串。

        ``< 60s`` 用秒（保留一位小数，便于比较不同模型的响应速度），
        更长时用 ``分:秒``，避免出现 1234.5s 这种难读的数字。
        """
        try:
            ms = float(elapsed_ms)
        except (TypeError, ValueError):
            return ""
        if ms <= 0:
            return ""
        seconds = ms / 1000.0
        if seconds < 60:
            return f"{seconds:.1f}s"
        minutes, sec = divmod(int(round(seconds)), 60)
        return f"{minutes}m{sec:02d}s"

    def _apply_token_stats_style(self):
        """同步用量标签的 QSS 样式（由 _apply_theme 一并刷新）。"""
        lbl = getattr(self, "lbl_token_stats", None)
        if lbl is None:
            return
        tm = ThemeManager()
        lbl.setStyleSheet(
            f"color: {tm.color('text_muted')}; font-size: 11px; "
            "background: transparent; border: none; padding: 0px;")

    # --- 4.8 排版优化：富文本文档字体 / 行距 / 段距 ---
    def _ensure_document_font(self, browser=None):
        """把 QTextDocument 默认字体设为全局无衬线栈（必须在 setText 之前调用）。

        Qt 在 ``setText`` 解析 HTML 时即用当时的默认字体固化未显式指定
        font-family 的文本；且渲染时未显式指定字体的文本块会**动态**取
        文档默认字体。因此除 ``setText`` 前调用外，还需在 QSS 重新应用
        （``_apply_theme``）后调用，防止 QSS polish 触发的 FontChange 把
        默认字体覆盖为 Qt 未知族名的 last-resort 回退（衬线体）。

        同一方法服务 ``lbl_text`` 与拆分出的滚动块浏览器（``browser`` 参数），
        保证两者排版完全同源。
        """
        browser = browser if browser is not None else getattr(self, 'lbl_text', None)
        if browser is None:
            return
        try:
            doc = browser.document()
            if doc is None:
                return

            # 沿用控件字号（QSS font-size），仅把字体族换成全局字体栈。
            f = QFont(browser.font())
            families = resolve_qt_font_families()
            if families:
                # 直接用 ThemeManager 的栈序（西文族在前、CJK 族随后）：
                # setFamilies 按字形逐个回退，英文取西文族的原生字重，
                # 中文取 CJK 字形。与 HTML 内联 / QSS 注入族完全同源。
                ordered = list(families)
                if hasattr(f, "setFamilies"):
                    try:
                        f.setFamilies(ordered)
                    except TypeError:  # 老版本无 setFamilies，退化为单族
                        f.setFamily(ordered[0])
                else:
                    f.setFamily(ordered[0])

            # 字符间距：QTextDocument 的富文本 CSS 不支持 letter-spacing，只能
            # 通过**文档默认字体**下发；显式指定 font-family 的片段（代码块）会
            # 退化为等宽字体自身的字距，属预期。0 时显式复位为百分比 100%——
            # 否则「调大后再调回 0」会残留上一次的绝对字距。
            spacing = float(self._typo.get('letter_spacing', 0.0))
            if spacing:
                f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
            else:
                f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 100)

            # 流式渲染会高频调用本方法；字体未变化时跳过写回，避免触发
            # 文档字体变更信号与随之而来的整篇重排。
            if doc.defaultFont() != f:
                doc.setDefaultFont(f)
            if browser.font() != f:
                # 控件字体与文档默认字体保持同源：QSS polish / FontChange 触发的
                # widget→document 字体同步只会回写同一个正确值，而非衬线回退。
                browser.setFont(f)

            # 诊断日志：每个气泡仅记录一次，便于核对实际命中的字体族。
            if browser is getattr(self, 'lbl_text', None) and not getattr(self, "_font_diag_logged", False):
                from PySide6.QtGui import QFontInfo
                try:
                    resolved = QFontInfo(f).family()
                except Exception:
                    resolved = "<unavailable>"
                logger.info("Bubble font applied: families=%s, resolved=%s",
                            families, resolved)
                self._font_diag_logged = True
        except Exception as e:
            logger.debug(f"Failed to set document default font: {e}")

    def _apply_typography(self, browser=None):
        """逐块应用**行距**（在 setText 之后调用）。

        字体族与字符间距由 ``_ensure_document_font`` 在 setText 前设置；段前 /
        段后距由渲染管线以**内联 margin** 注入正文段落
        （见 :meth:`TextFormatter.markdown_to_html`），本方法不再插手——Qt 对
        ``<p>`` 有内置默认段距（实测上下各 12px），在块格式里只能"抬高、不能
        压低"，会把"把段落调紧"这个最常见的方向整体堵死。

        行距反过来只能靠块格式下发：内联 ``line-height`` 需要给每个元素都写一遍，
        还要顾虑嵌套继承；而逐块写块格式一次覆盖正文/标题/表格/列表所有块，且
        优先级最高、不会被任何内联样式盖掉。

        本方法**幂等**：逐块 ``setBlockFormat`` 的代价随文档块数线性增长，而流式
        渲染每个节拍都会对全部分段控件走一遍（长回答下分段控件会到上百个），重复
        应用只是白烧 CPU。文档被重写时由 :func:`_invalidate_typography` 清标记。
        """
        browser = browser if browser is not None else getattr(self, 'lbl_text', None)
        if browser is None:
            return
        try:
            line_height = float(self._typo.get('line_height', 150.0))
        except (TypeError, ValueError):
            line_height = 150.0
        if getattr(browser, '_typo_applied', None) == line_height:
            return
        try:
            doc = browser.document()
            if doc is None:
                return
            # heightType 形参按 **int** 校验：PySide6 6.10 起不再接受枚举对象，
            # 直接传 QTextBlockFormat.ProportionalHeight 会抛 TypeError，取枚举的
            # ``.value`` 在 IntEnum / 纯 Enum 两种形态下都成立。
            height_type = QTextBlockFormat.LineHeightTypes.ProportionalHeight.value
            single_height_type = QTextBlockFormat.LineHeightTypes.SingleHeight.value

            # 整段包在一个编辑块里：逐块 setBlockFormat 若各自独立提交，Qt 每块都要
            # 走一次文档变更与随之而来的重排，长文档下是 O(块数²) 量级。
            cur = QTextCursor(doc)
            cur.beginEditBlock()
            try:
                block = doc.begin()
                while block.isValid():
                    fmt = block.blockFormat()
                    # 内联图片块若套用 ProportionalHeight(150%)，Qt 会把整张图片高度
                    # 也乘 1.5 倍，在图片下方拉出半张图高的空白；大图块固定使用 SingleHeight。
                    if _block_has_large_image(block):
                        fmt.setLineHeight(0.0, single_height_type)
                    else:
                        fmt.setLineHeight(line_height, height_type)
                    cur.setPosition(block.position())
                    cur.setBlockFormat(fmt)
                    block = block.next()
            finally:
                cur.endEditBlock()

            # 只有走到这里才算"当前文档已按此数值下发过行距"，标记必须成功后才落。
            browser._typo_applied = line_height

            # QTextBrowser 会根据视口宽度自动决定换行，无需手动 setTextWidth，
            # 避免固定过宽导致横向溢出。
        except Exception as e:
            # 这里曾经是 logger.debug：上面那个 TypeError 让整段排版静默失效，
            # 用户只看到"滑块怎么调都没反应"，日志里连一行痕迹都没有。失败必须
            # 可见；只报一次——流式渲染会高频调用本方法，避免刷屏。
            if not getattr(self, '_typography_failed_logged', False):
                logger.warning("Failed to apply bubble typography: %s", e,
                               exc_info=True)
                self._typography_failed_logged = True

    # --- 5. 完整的 set_content 方法 ---
    def set_content(self, text, msg_type=None):
        text = self._extract_error_panels(text)
        text = self._extract_rplot_cards(text)
        text = self._extract_plot_plan_cards(text)
        text = self._extract_ask_user_cards(text)
        text = self._extract_deep_plan_cards(text)
        # 外部（第三方）注册的组件类型：标记协议与内置一致，建卡由各自工厂负责
        from src.ui.components import card_registry as registry
        text = registry.extract_registered_cards(self, text)
        self.original_text = text
        if msg_type is not None:
            self.msg_type = msg_type

        if self.msg_type == self.MSG_ERROR:
            self._render_error_payload(text)
            return

        if self.is_loading:
            if not text.strip():
                if not self.loading_timer.isActive():
                    self.loading_dots = 0
                    _write_browser_html(self.lbl_text, self._loading_label())
                    self.loading_timer.start(500)
                return
            else:
                if self.loading_timer.isActive():
                    self.loading_timer.stop()

        try:
            # 表格/表头/单元格的主题化样式已统一由 TextFormatter.markdown_to_html
            # 注入（theme_key 决定配色），此处不再二次替换：消费方（气泡、PDF
            # 导出等）拿到的是同一套样式，避免"某一方漏主题化"。
            # 三个排版参数在渲染管线里落地：字号参与派生**标题层级**的大小与段距
            # （面板只给正文字参，H1–H6 的偏移量自动套用，否则字号调到 21px 以上
            # 时 h1 会比正文还小）；段前/段后距还会注入正文 ``<p>`` 的内联 margin
            # （见 TextFormatter.markdown_to_html）。行距不经 HTML，见
            # :meth:`_apply_typography`。
            html = TextFormatter.markdown_to_html(
                text,
                base_font_px=self._typo['font_size'],
                space_before=self._typo['space_before'],
                space_after=self._typo['space_after'])
            tm = ThemeManager()
            _accent = tm.color('accent')
            _danger = tm.color('danger')

            def _convert_svg_to_png(svg_path: str) -> str:
                """Convert an SVG file to PNG (cached) for inline display.

                ``QTextBrowser`` cannot natively render SVG, so we rasterize it
                with ``QSvgRenderer`` and cache the PNG next to the source file.
                Returns the PNG path, or the original path on failure.
                """
                try:
                    from PySide6.QtSvg import QSvgRenderer
                    from PySide6.QtGui import QPixmap, QPainter
                    png_path = os.path.splitext(svg_path)[0] + ".png"
                    if os.path.exists(png_path):
                        return png_path
                    renderer = QSvgRenderer(svg_path)
                    if not renderer.isValid():
                        return svg_path
                    # Use the SVG's intrinsic size; fall back to 800x600 if unknown.
                    size = renderer.defaultSize()
                    w = max(1, int(size.width())) if size.isValid() and size.width() > 0 else 800
                    h = max(1, int(size.height())) if size.isValid() and size.height() > 0 else 600
                    pixmap = QPixmap(w, h)
                    pixmap.fill(Qt.transparent)
                    painter = QPainter(pixmap)
                    painter.setRenderHint(QPainter.Antialiasing)
                    painter.setRenderHint(QPainter.SmoothPixmapTransform)
                    renderer.render(painter)
                    painter.end()
                    if pixmap.save(png_path, "PNG"):
                        return png_path
                    return svg_path
                except Exception as e:
                    print(f"SVG to PNG conversion failed: {e}")
                    return svg_path

            def _local_uri(path: str) -> str:
                p = path.replace("\\", "/")
                return f"file:///{p}" if not p.startswith("/") else f"file://{p}"

            def _already_linked(pos: int) -> bool:
                last_open = html.rfind("<a", 0, pos)
                if last_open < 0:
                    return False
                return last_open > html.rfind("</a>", 0, pos)

            def _inline_img_html(uri: str, local_path: str = "", pos: int = 0) -> str:
                disp_w, disp_h = _fit_inline_image_size(local_path)
                size_attrs = f'width="{disp_w}"' + (f' height="{disp_h}"' if disp_h else "")
                tag = f'<img {size_attrs} src="{uri}" title="Click to view full image" />'
                return tag if _already_linked(pos) else f'<a href="{uri}">{tag}</a>'

            def repl_img(match):
                raw_tag = match.group(0)
                raw_src_url = match.group(3)
                src_url = raw_src_url.replace("&amp;", "&")

                # 跳过 UI 小图标（如思考链折叠按钮 chevron-down.svg width=14 height=14），
                # 避免被当成正文大图强行放大或包裹点击链接。
                dims = {k.lower(): int(v) for k, v in _IMG_DIM_RE.findall(raw_tag)}
                if ("/assets/icons/" in src_url.lower().replace("\\", "/")
                        or (dims.get("width") and dims["width"] <= _INLINE_ICON_MAX_PX)
                        or (dims.get("height") and dims["height"] <= _INLINE_ICON_MAX_PX)):
                    return raw_tag

                if src_url.startswith("data:image"):
                    try:
                        header, encoded = src_url.split(",", 1)
                        ext = header.split(";")[0].split("/")[1] if "/" in header else "png"
                        import base64
                        import hashlib
                        import tempfile

                        img_data = base64.b64decode(encoded)

                        file_name = f"navis_base64_{hashlib.md5(img_data).hexdigest()[:12]}.{ext}"
                        local_path = os.path.join(tempfile.gettempdir(), file_name)

                        if not os.path.exists(local_path):
                            with open(local_path, "wb") as f:
                                f.write(img_data)

                        self.downloaded_images[src_url] = local_path
                        local_uri = f"file:///{local_path.replace(os.sep, '/')}"
                        return _inline_img_html(local_uri, local_path, match.start())
                    except (ValueError, OSError) as e:
                        logger.warning(f"Base64 image decode failed: {e}")
                        return f'<img width="{_INLINE_IMG_FALLBACK_WIDTH}" src="{src_url}" />'

                if src_url.startswith("file://"):
                    # Resolve the local file path.
                    try:
                        from urllib.parse import urlparse, unquote
                        parsed = urlparse(src_url)
                        local_path = unquote(parsed.path)
                        if is_windows() and local_path.startswith("/"):
                            local_path = local_path.lstrip("/")
                        lower = local_path.lower()
                    except (ValueError, ImportError):
                        return match.group(0)

                    # PDF cannot render inline; route via cite://view to the internal viewer.
                    if lower.endswith(".pdf"):
                        import urllib.parse as _up
                        file_name = os.path.basename(local_path)
                        cite_url = (
                            "cite://view?path=" + _up.quote(local_path)
                            + "&name=" + _up.quote(file_name) + "&text=&page=1"
                        )
                        return (
                            f'<a href="{cite_url}" style="text-decoration:none;">'
                            f'<div style="display:inline-block; padding:14px 18px; border:2px dashed '
                            f'{_accent}; border-radius:8px; margin-top:5px; color:{_accent}; '
                            f'font-weight:{strong_weight_css()};">📄 View PDF (open in internal viewer)</div></a>'
                        )

                    # Convert SVG to PNG before inline display.
                    if lower.endswith(".svg"):
                        local_path = _convert_svg_to_png(local_path)
                        src_url = _local_uri(local_path)

                    return _inline_img_html(src_url, local_path, match.start())

                if src_url.startswith("http"):
                    cached_path = self.downloaded_images.get(src_url)
                    if cached_path and os.path.exists(cached_path):
                        local_path = cached_path.replace('\\', '/')
                        if not local_path.startswith('/'):
                            local_uri = f"file:///{local_path}"
                        else:
                            local_uri = f"file://{local_path}"

                        return _inline_img_html(local_uri, cached_path, match.start())

                    if cached_path:
                        # 缓存文件被清理（临时目录 / 历史迁移）：丢掉失效映射，重新下载
                        self.downloaded_images.pop(src_url, None)

                    if src_url in getattr(self, 'download_failed_urls', {}):
                        return self._remote_image_placeholder_html(
                            src_url, self.download_failed_urls[src_url])

                    import time
                    if src_url not in self.downloading_urls:
                        self.downloading_urls.add(src_url)
                        self.download_timeouts[src_url] = time.time() + 30
                        self._start_image_download(src_url)

                        if not self.image_loading_timer.isActive():
                            self.image_loading_timer.start(500)

                    dots = "." * getattr(self, 'image_loading_dots', 0)
                    return f'<div style="color:{_accent}; padding: 20px; border: 2px dashed {_accent}; border-radius: 8px; width: 400px; margin-top: 5px;">⏳ <span style="vertical-align: middle;">Downloading image to local cache, please wait. {dots}</span></div>'

                return match.group(0)

            html = _IMG_TAG_RE.sub(repl_img, html)

            self._ensure_document_font()
            self._render_blocks(html)
            # 空回答兜底：分块渲染把内容切进多个控件（正文块 / 表格 / 代码 / 引用）。
            # 只要切分或某个块控件出错，界面上就会出现"气泡很高、里面什么都没有"，
            # 而日志仍然是"generation finished"——用户看到的就是一条空白回答。
            # 这里按实际渲染出的可见字符数做校验，明显少于原文就退回纯文本重画。
            visible = self._rendered_text_length()
            if text.strip() and visible < max(8, len(text) // 20):
                logger.warning(
                    "Bubble rendered almost no text (source=%d chars, visible=%d); "
                    "falling back to plain text rendering.", len(text), visible)
                self._set_browser_text(self.lbl_text, text)
            # 正文/块已按最新内容重建：把书签下划线重新找回并画上。
            # 没有书签时该方法立刻返回，流式高频渲染下不产生额外开销。
            self._apply_bookmark_highlights()

        except Exception as e:
            logger.warning(f"Failed to render bubble content: {e}")
            self._set_browser_text(self.lbl_text, text)

    def _rendered_text_length(self) -> int:
        """已渲染块里可见纯文本的总字符数（空回答兜底的判据）。

        ``lbl_text`` 与额外的滚动块都是 ``QTextBrowser``：一块内容被分错控件时，
        它的 ``toPlainText()`` 就是空的，因此求和能反映"用户实际看得到多少字"。
        """
        total = 0
        targets = [self.lbl_text]
        for widget in getattr(self, "_extra_blocks", []) or []:
            for attr in ("browser", "lbl_text"):
                inner = getattr(widget, attr, None)
                if inner is not None and hasattr(inner, "toPlainText"):
                    targets.append(inner)
                    break
        for view in targets:
            try:
                total += len(view.toPlainText())
            except Exception as e:      # 控件已销毁：只影响判据，不影响正常渲染
                logger.debug("Cannot read rendered text length: %s", e)
        return total

    # --- 5.1 分块渲染：正文 / 表格 / 引用 / 代码块 / 思考链 ---
    def _render_blocks(self, html):
        """把完整富文本按块拆分，逐块交给合适的控件渲染。

        * 第一段 ``text`` 块复用 ``lbl_text``（保持既有的字体、样式、链接与
          图片交互连接），其余块（含后续 text 块）作为独立滚动控件承载；
        * 最终按块在原文中的顺序重排 ``blocks_layout``（思考链通常排在正文
          之前，不能简单把 lbl_text 固定在首位）；
        * 复用同类型的既有控件，流式渲染下只在尾部增长时零重建；
        * 整个过程批量关闭重绘（``setUpdatesEnabled``），结束后统一恢复，
          避免流式中高频调用时中间态被反复绘制造成闪烁。
        """
        blocks = TextFormatter.split_overflow_blocks(html)
        text_slot = next((i for i, (kind, _) in enumerate(blocks) if kind == 'text'), -1)

        self.setUpdatesEnabled(False)
        try:
            # 1) 除 lbl_text 之外的全部块（顺序即其在文档中的先后顺序）
            extras_target = [bf for i, bf in enumerate(blocks) if i != text_slot]
            extra_widgets = self._acquire_extra_blocks(extras_target)

            # 2) lbl_text：承载第一段文本；没有文本块时隐藏（不占位）
            if text_slot >= 0:
                if not self.lbl_text.isVisible():
                    self.lbl_text.setVisible(True)
                self._set_browser_text(self.lbl_text, blocks[text_slot][1])
            else:
                _write_browser_html(self.lbl_text, "")
                self.lbl_text.setVisible(False)

            # 3) 按块顺序重排并写入内容
            order = []
            ei = 0
            for i, (kind, fragment) in enumerate(blocks):
                if i == text_slot:
                    order.append((self.lbl_text, None))
                else:
                    order.append((extra_widgets[ei], fragment))
                    ei += 1

            for position, (widget, fragment) in enumerate(order):
                if self.blocks_layout.indexOf(widget) != position:
                    self.blocks_layout.removeWidget(widget)
                    self.blocks_layout.insertWidget(position, widget)
                if fragment is not None:
                    self._fill_block(widget, fragment)
        finally:
            self.setUpdatesEnabled(True)
            self.update()

        self._schedule_height_sync()

    def _acquire_extra_blocks(self, extras_target):
        """按目标块序列复用 / 新建滚动块控件，返回与目标一一对应的控件列表。

        流式渲染时块序列基本只在尾部增长，按下标比对类型即可命中绝大多数
        复用分支；类型变化（例如表格从「文本」变为「表格」）才从该下标起
        重建（一次性代价）。
        """
        existing = self._extra_blocks
        widgets = []
        for i, (kind, _fragment) in enumerate(extras_target):
            if i < len(existing) and existing[i]._block_kind == kind:
                widget = existing[i]
                if not widget.isVisible():
                    widget.setVisible(True)
            else:
                if i < len(existing):
                    self._discard_blocks(existing, i)
                widget = self._create_block(kind)
                self.blocks_layout.addWidget(widget)
                existing.append(widget)
            widgets.append(widget)

        if len(existing) > len(extras_target):
            self._discard_blocks(existing, len(extras_target))
        return widgets

    def _set_browser_text(self, browser, html):
        """写入 HTML 并固化字体/排版（对文本块与滚动块一致）。

        写入走 :func:`_write_browser_html`：内容没变就不重建文档。字体固化与
        逐块排版仍然每次都问一次——它们各自有"未变化则跳过"的内部判断，
        不会因为内容未变就漏掉主题 / 字距 / 行距的变更。
        """
        self._ensure_document_font(browser)
        _write_browser_html(browser, html)
        self._apply_typography(browser)

    def _fill_block(self, block, html):
        """写入块内容：字体必须在写 HTML 前固化，排版在写 HTML 后应用。"""
        self._ensure_document_font(block.browser)
        block.set_content(html)
        self._apply_typography(block.browser)

    def _discard_blocks(self, existing, start):
        """移除并回收下标 ``start`` 起的滚动块控件。"""
        for widget in existing[start:]:
            self.blocks_layout.removeWidget(widget)
            widget.setParent(None)
            widget.deleteLater()
        del existing[start:]

    def _create_block(self, kind):
        """按块类型创建带独立滚动条的控件（内容随后经 ``_fill_block`` 写入）。"""
        if kind == 'text':
            # 后续文本块（正文被表格/代码块打断后的延续段）：与 lbl_text 一致，
            # 高度自适应、不出现滚动条。
            block = OverflowBlock(block_kind=kind, horizontal=False,
                                  vertical=False, max_height=None, wrap=True)
        elif kind == 'think':
            # 思考链：限制最大高度，超出后内部纵向滚动；横向仅在内嵌宽内容
            # 时出现（换行排版优先）。
            block = OverflowBlock(block_kind=kind, horizontal=True,
                                  vertical=True, max_height=_THINK_MAX_HEIGHT, wrap=True)
        elif kind == 'table':
            # 表格：只关心左右太宽；高度按内容自适应（不压缩列宽）。
            block = OverflowBlock(block_kind=kind, horizontal=True,
                                  vertical=False, wrap=False)
        elif kind == 'code':
            # 代码块：顶部语言标识 + 复制按钮 + 独立横纵滚动区。
            block = CodeBlockWidget(max_height=_CODE_MAX_HEIGHT)
        else:  # quote
            # 引用块：上下太长与左右太宽都要可滚动。
            block = OverflowBlock(block_kind=kind, horizontal=True,
                                  vertical=True, max_height=_QUOTE_MAX_HEIGHT, wrap=True)

        browser = block.browser
        browser.setOpenExternalLinks(False)
        browser.setOpenLinks(False)
        browser.setContextMenuPolicy(Qt.CustomContextMenu)
        browser.customContextMenuRequested.connect(self.show_context_menu)
        browser.anchorClicked.connect(self._on_anchor_clicked)
        browser.sig_image_activated.connect(self.open_image_viewer)
        browser.sig_citation_hover.connect(self._on_citation_hover)
        self._wire_bookmark_hover(browser)

        self._style_block(block)
        return block

    # --- 5.2 高度同步（合并调度，杜绝布局正反馈抖动） ---
    def _schedule_height_sync(self):
        """请求一次延迟的高度收敛；同一事件循环内多次请求只执行一次。"""
        if self._height_sync_pending:
            return
        self._height_sync_pending = True
        # 必须把 self 作为**上下文**传入：气泡可能在定时器触发前就被销毁
        # （清空对话、关闭设置面板都会带走还挂着的排队请求），没有上下文时 Qt 仍会
        # 调用已析构对象上的 Python 方法，抛出 "Internal C++ object already deleted"
        # 这类异常（在 eventFilter 里表现为一整片红色 traceback）。
        QTimer.singleShot(0, self, self._sync_heights)

    def _sync_heights(self):
        self._height_sync_pending = False
        if self.lbl_text.isVisible():
            self._adjust_browser_height()
        for block in getattr(self, '_extra_blocks', ()):
            block.sync_layout()

    def clean_up_images(self):
        """清理本气泡下载到**临时目录**的图片。

        历史快照恢复的图片指向 ``scholar_workspace/assets`` 内容寻址仓库，那里
        可能被多个对话共享，绝不能跟着气泡销毁一起删——只删临时目录内的缓存。
        """
        from src.core.chat_assets import is_asset_store_path

        temp_root = os.path.abspath(tempfile.gettempdir()) + os.sep
        for path in list(self.downloaded_images.values()):
            try:
                absolute = os.path.abspath(str(path))
            except (TypeError, ValueError):
                continue
            if (absolute.startswith(temp_root)
                    and not is_asset_store_path(absolute)
                    and os.path.exists(absolute)):
                try:
                    os.remove(absolute)
                except OSError:
                    pass
        self.downloaded_images.clear()

    def add_translation_widget(self, translated_text):
        if not self.is_user:
            return

        tm = ThemeManager()

        self.trans_container = QWidget()
        trans_layout = QVBoxLayout(self.trans_container)
        trans_layout.setContentsMargins(0, 5, 0, 0)
        trans_layout.setSpacing(4)

        self.btn_toggle_trans = QPushButton(" " + tr("Show Translated Query"))
        self.btn_toggle_trans.setIcon(tm.icon("language", "text_muted"))
        self.btn_toggle_trans.setCursor(Qt.PointingHandCursor)

        self.lbl_trans = QLabel(translated_text)
        self.lbl_trans.setWordWrap(True)
        self.lbl_trans.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.lbl_trans.setVisible(False)

        def toggle_trans():
            is_vis = self.lbl_trans.isVisible()
            self.lbl_trans.setVisible(not is_vis)
            self.btn_toggle_trans.setText(" " + tr("Hide Translated Query") if not is_vis
                                               else " " + tr("Show Translated Query"))
            self._apply_trans_theme()

        self.btn_toggle_trans.clicked.connect(toggle_trans)

        trans_layout.addWidget(self.btn_toggle_trans)
        trans_layout.addWidget(self.lbl_trans)

        if hasattr(self, 'btn_widget'):
            idx = self.content_layout.indexOf(self.btn_widget)
            self.content_layout.insertWidget(max(0, idx), self.trans_container)
        else:
            self.content_layout.addWidget(self.trans_container)

        ThemeManager().theme_changed.connect(self._apply_trans_theme)

        self._apply_trans_theme()

    def _apply_trans_theme(self):
        if not hasattr(self, 'btn_toggle_trans') or not hasattr(self, 'lbl_trans'):
            return

        tm = ThemeManager()
        # 与 _apply_theme 一致：QSS 仅接受真实族名，且须含中文字形，
        # 避免未知族或西文族的衬线/宋体回退。
        _families = resolve_qt_font_families()
        css_family = f"'{pick_cjk_font_family(_families)}'"

        self.btn_toggle_trans.setIcon(tm.icon("language", "text_muted"))
        self.btn_toggle_trans.setStyleSheet(f"""
            QPushButton {{
                background: transparent;
                border: none;
                text-align: left;
                color: {tm.color('text_muted')};
                font-size: 11px;
                font-weight: {strong_weight_css()};
                font-family: {css_family};
                padding: 2px 0px;
            }}
            QPushButton:hover {{
                color: {tm.color('accent')};
            }}
        """)

        if tm.current_theme == 'dark':
            bg = hex_to_rgba(tm.color('accent'), 0.08)
            border = hex_to_rgba(tm.color('accent'), 0.35)
            text_color = tm.color('text_muted')
        else:
            bg = hex_to_rgba(tm.color('academic_blue'), 0.06)
            border = hex_to_rgba(tm.color('academic_blue'), 0.3)
            text_color = tm.color('text_muted')

        self.lbl_trans.setStyleSheet(f"""
                   QLabel {{
                       color: {text_color};
                       background-color: {bg};
                       border: 1px solid {border};
                       border-left: 3px solid {tm.color('accent')};
                       border-radius: 6px;
                       padding: 8px 10px;
                       font-size: 12px;
                       font-family: {css_family};
                   }}
               """)

    def _adjust_browser_height(self):
        """把正文浏览器高度收敛到文档内容高度（幂等，变化时才写回）。

        仅在目标高度真正变化时调用 ``setFixedHeight``：流式期间文档尺寸会高频变化，
        反复写入相同高度会持续触发父布局失效，形成「改高度 → 重排 → 再改高度」的
        抖动（视觉上表现为闪烁）。

        正文浏览器的横向滚动条已永久关闭（超宽内容交给拆分出的块控件），因此高度
        只由文档高度决定，不再为"可能出现的横向滚动条"预留空行。
        """
        if not self.lbl_text.isVisible():
            return
        doc = self.lbl_text.document()
        # 向上取整：文档高度是浮点的，截断会让最后一行被吃掉不到 1px（并且浏览器
        # 内部多出一个隐藏滚动范围）。
        doc_height = int(math.ceil(doc.size().height()))
        target = doc_height + _BROWSER_HEIGHT_SLACK
        if target != self._lbl_last_height:
            self._lbl_last_height = target
            self.lbl_text.setFixedHeight(target)

    def force_resync_height(self):
        """忽略幂等缓存，强制把气泡高度收敛到最终内容。

        流式输出的中间态（图片未加载完、宽表格未换行、横向滚动条闪现）会把高度写成
        偏大值；幂等缓存命中同一目标值时不再写回，于是气泡"长高不缩回"。回答结束
        （含报错、取消）时调用一次即可收敛，并连带重排拆分出的滚动块。
        """
        self._lbl_last_height = -1
        self._adjust_browser_height()
        for block in getattr(self, '_extra_blocks', ()):
            block.sync_layout(force=True)


    def _remote_image_placeholder_html(self, url, error=None):
        """远程图片无法显示时的占位块：源文件名 + 原因，避免正文出现空白。"""
        import html as _html
        from urllib.parse import urlparse

        name = os.path.basename(urlparse(str(url)).path) or str(url)
        meta = self.remote_image_placeholders.get(url) or {}
        reason = _placeholder_full_reason(meta) if meta \
            else tr("The source image is not available.")
        if error:
            reason = tr("Download failed: {err}").format(err=error) + " " + reason
        danger = ThemeManager().color('danger')
        return (
            f'<div style="color:{danger}; padding: 14px; border: 2px dashed {danger}; '
            f'border-radius: 8px; width: 400px; margin-top: 5px;">'
            f'🖼 <b>{_html.escape(name)}</b><br>'
            f'<span style="font-size: 12px;">{_html.escape(reason)}</span></div>'
        )

    def _start_image_download(self, url):
        ext = url.split("?")[0].split(".")[-1]
        if ext.lower() not in ['png', 'jpg', 'jpeg', 'gif', 'webp','svg']:
            ext = 'png'
        file_name = f"navis_img_{hashlib.md5(url.encode()).hexdigest()}.{ext}"
        save_path = os.path.join(tempfile.gettempdir(), file_name)

        if os.path.exists(save_path) and os.path.getsize(save_path) > 0:
            self._on_image_downloaded({"success": True, "url": url, "path": save_path})
            return

        task_mgr = TaskManager()
        task_mgr.sig_result.connect(self._on_image_downloaded)
        self.image_task_mgrs[url] = task_mgr

        task_mgr.start_task(
            DownloadImageTask,
            task_id=f"dl_img_{hashlib.md5(url.encode()).hexdigest()[:8]}",
            mode=TaskMode.THREAD,
            url=url,
            save_path=save_path
        )

    def _on_image_downloaded(self, result):
        success = result.get("success", False)
        url = result.get("url")
        result_path = result.get("path")

        if url in self.downloading_urls:
            self.downloading_urls.remove(url)

        # 清理已完成的任务管理器实例
        if url in self.image_task_mgrs:
            del self.image_task_mgrs[url]

        if success:
            self.downloaded_images[url] = result_path
        else:
            if not hasattr(self, 'download_failed_urls'):
                self.download_failed_urls = {}
            self.download_failed_urls[url] = result.get("msg", "Network transmission error")
            print(f"Failed to fetch image: {result_path}")

        if not self.downloading_urls and hasattr(self, 'image_loading_timer'):
            self.image_loading_timer.stop()

        self.set_content(self.original_text)

    def _extract_content_for_copy(self, is_markdown=False):
        """核心提取逻辑：只复制**正文 + 参考文献**。

        与导出走同一口径（见 ``TextFormatter.clean_text_for_export``）：

        * 思考链（``<think>`` 及各 provider 变体）与 Provenance 追溯日志不复制；
        * 参考文献从页脚回收后按目标格式重排版（Markdown 给可点击链接，
          纯文本给裸地址），不再像旧实现那样"MD 直接丢弃 / TXT 混成裸文本"；
        * 代码一律带准确语言标注：Mermaid 图表还原成 ```mermaid 源码（否则只有
          一句"点击查看"的 UI 提示），R 图卡补上图形引用与 ```r 绘图源码；
        * R 源码只进 Markdown（纯文本复制是给人读的正文，塞整段脚本只会更难读）。
        """
        text = self.original_text
        target = "markdown" if is_markdown else "plain"

        # 0. 错误内容：错误气泡导出为可读文本（标题/建议/真实详情），
        #    AI 气泡剥离错误面板标记，避免 base64 噪声进入剪贴板。
        if self.msg_type == self.MSG_ERROR:
            try:
                import json as _json
                data = _json.loads(text)
                if isinstance(data, dict):
                    parts = [str(data.get(k, "") or "").strip()
                             for k in ("title", "body", "details")]
                    return "\n".join(p for p in parts if p)
            except ValueError:
                pass
        else:
            from src.core.llm_errors import strip_markers
            text = strip_markers(text)

        # 1. 正文 / 页脚分离：页脚里只有参考文献被回收，Provenance 等一并丢弃。
        text, footer_refs = split_footer(text)

        # 2. 预处理：移除思考链与系统标识。
        #    气泡的 original_text 是**渲染结果**，思考链在 data-navis-think 面板里
        #    而非 <think> 标签里，两条路都要走（顺序无关，先摘面板可让后续的
        #    Mermaid 处理不必面对面板内的转义代码块）。
        text = TextFormatter.strip_think_panels(text)
        text = strip_think_blocks(text)
        text = re.sub(r'Initializing\.\.\.|Reasoning & Tool Execution|\[FINAL_ANSWER\]', '', text, flags=re.IGNORECASE)
        if self.is_loading:
            text = re.sub(r'^Thinking\.{0,3}', '', text)

        # 2. Mermaid 源码回填：卡片还原成 ```mermaid 围栏（实现见 TextFormatter，
        #    与"卡片 → Markdown"的其余规则共处一处）。
        text = TextFormatter.restore_mermaid_cards(text, self._mermaid_code_by_hash)

        # 3. 内部协议链接统一还原为纯文本：cite:// 保留 [n] 编号，mermaid:// / think://
        #    一并清理，避免把只在应用内可点击的路由链接复制进 .md/.txt。
        text = TextFormatter.strip_internal_links(text)

        # 4. HTTP 与格式化处理
        # 提前用占位符保护好已经捞回来的 Mermaid 代码，防止下一步剥离 HTML 标签时误伤箭头符号
        mermaids = []

        def protect_mermaid(match):
            mermaids.append(match.group(0))
            return f"__MERMAID_{len(mermaids) - 1}__"

        text = re.sub(r'(```mermaid\s*\n.*?\n```)', protect_mermaid, text, flags=re.DOTALL | re.IGNORECASE)

        if not is_markdown:
            # 纯文本模式：将 HTTP 转换为“文字 (URL)”格式
            text = re.sub(r'<a[^>]+href=[\'"](https?://[^\'"]+)[\'"][^>]*>(.*?)</a>', r'\2 (\1)', text,
                          flags=re.IGNORECASE)
            text = re.sub(r'\[([^\]]+)\]\((https?://[^\)]+)\)', r'\1 (\2)', text, flags=re.IGNORECASE)
            # 剥离所有 HTML 标签
            text = re.sub(r'<[^>]+>', '', text)
        else:
            # Markdown模式：HTTP 保持原状（页脚已在第 1 步分离，这里无需再截断）
            # 残留 HTML 转成 Markdown（表格 / 图片 / 加粗 / 代码 / 卡片…）：复制出来的
            # .md 应当尽量是 Markdown，只有 Markdown 表达不了的结构才保留精简 HTML。
            text = TextFormatter.html_to_markdown(text)

        # 释放被保护的 Mermaid 代码
        for i, m in enumerate(mermaids):
            text = text.replace(f"__MERMAID_{i}__", m)

        # 收尾：清除过多换行。零宽空格是给 QTextBrowser 制造断行机会用的，
        # 复制出去只会变成"每​个​字​之​间​都​有​东​西"，一律去掉。
        text = text.replace("\u200b", "")
        lines = [line.rstrip() for line in text.splitlines()]
        cleaned = '\n'.join(lines)
        cleaned = re.sub(r'\n{3,}', '\n\n', cleaned).strip()

        # R 图卡的图形与绘图源码：卡片标记渲染后即从正文删除，这里按建卡顺序补回，
        # 且必须晚于 html_to_markdown——R 代码里的 `<`、`>`（如 `<-`、比较运算）
        # 会被 HTML 解析器当成标签吞掉。
        plot_blocks = self._plot_cards_markdown() if is_markdown else []
        if plot_blocks:
            cleaned = "\n\n".join([cleaned] + plot_blocks) if cleaned else "\n\n".join(plot_blocks)

        # 参考文献按目标格式补回（页脚里的其它内容已经在第 1 步丢弃）
        references = render_footer_references(footer_refs, target)
        if references:
            cleaned = f"{cleaned}\n\n{references}" if cleaned else references

        return cleaned

    def _plot_cards_markdown(self) -> list:
        """本气泡内 R 图卡的 Markdown 片段（图形引用 + ```r 绘图源码）。

        图卡只显示图形，源码不在正文里，因此复制 Markdown 时从建卡载荷读取；
        顺序与卡片出现顺序一致。
        """
        blocks = []
        for data in getattr(self, '_plot_card_payloads', ()):
            markdown = card_to_markdown('rplot_card', data)
            if markdown:
                blocks.append(markdown)
        return blocks

    def _mermaid_code_by_hash(self, code_hash: str) -> str:
        """按哈希取 Mermaid 源码（复制时把卡片还原成源码围栏）。

        两层查找：先沿父链找到渲染管线写入的 ``mermaid_codes`` 缓存；父链在
        历史恢复 / 控件重建后可能断裂，再退到全局顶层控件里找。
        """
        if not code_hash:
            return ""

        curr = self
        while curr:
            cache = getattr(curr, 'mermaid_cache', getattr(curr, 'mermaid_codes', None))
            if cache is not None and code_hash in cache:
                return cache[code_hash]
            curr = curr.parentWidget()

        from PySide6.QtWidgets import QApplication, QWidget
        for top_widget in QApplication.topLevelWidgets():
            cache = getattr(top_widget, 'mermaid_cache', getattr(top_widget, 'mermaid_codes', None))
            if cache is not None and code_hash in cache:
                return cache[code_hash]
            for child in top_widget.findChildren(QWidget):
                cache = getattr(child, 'mermaid_cache', getattr(child, 'mermaid_codes', None))
                if cache is not None and code_hash in cache:
                    return cache[code_hash]
        return ""

    def _plain_copy_text(self) -> str:
        """CopyButton 的纯文本来源（会话被打断时不复制）。"""
        if getattr(self, 'is_interrupted', False):
            return ""
        return self._extract_content_for_copy(is_markdown=False)

    def _markdown_copy_text(self) -> str:
        """CopyButton 的 Markdown 来源（会话被打断时不复制）。"""
        if getattr(self, 'is_interrupted', False):
            return ""
        return self._extract_content_for_copy(is_markdown=True)

    def copy_plain_text(self):
        """兼容入口：交由 CopyButton 统一处理（右键菜单仍走此处）。"""
        self.btn_copy.copy_now()

    def copy_markdown(self):
        """兼容入口：交由 CopyButton 统一处理（右键菜单仍走此处）。"""
        self.btn_copy_md.copy_now()


    def toggle_edit(self):
        if not self.is_editing:
            self.is_editing = True

            scroll_area = self.window().findChild(QScrollArea)
            current_scroll = scroll_area.verticalScrollBar().value() if scroll_area else 0

            self.blocks_host.setVisible(False)
            self.btn_widget.setVisible(False)

            self.content_layout.setSpacing(4)
            self.content_layout.setContentsMargins(12, 12, 12, 8)

            self.edit_input.setVisible(True)
            self.edit_btn_widget.setVisible(True)

            self.edit_input.setText(self.original_text)
            self.edit_input.setFocus()

            if scroll_area:
                scroll_area.verticalScrollBar().setValue(current_scroll)
        else:
            self.cancel_edit()

    def cancel_edit(self):
        self.is_editing = False
        self.edit_input.setVisible(False)
        if hasattr(self, 'edit_btn_widget'):
            self.edit_btn_widget.setVisible(False)

        self.content_layout.setSpacing(6)
        self.content_layout.setContentsMargins(12, 12, 12, 12)

        self.blocks_host.setVisible(True)
        self.btn_widget.setVisible(True)

    def eventFilter(self, obj, event):
        if obj == self.edit_input and event.type() == QEvent.KeyPress:
            if event.key() == Qt.Key_Return:
                if event.modifiers() & Qt.ShiftModifier:
                    return False
                else:
                    self.save_edit()
                    return True
        return super().eventFilter(obj, event)

    def save_edit(self):
        new_text = self.edit_input.toPlainText().strip()
        self.cancel_edit()

        if new_text and new_text != self.original_text:
            self.sig_edit_confirmed.emit(self.index, new_text)



def closeEvent(self, event):

    # 1. 停止图片加载动画定时器
    if hasattr(self, 'image_loading_timer') and self.image_loading_timer.isActive():
        self.image_loading_timer.stop()
        self.logger.debug("Image loading timer stopped.")

    # 2. 遍历所有任务管理器，取消正在进行的下载任务
    if hasattr(self, 'image_task_mgrs') and self.image_task_mgrs:

        for url in list(self.image_task_mgrs.keys()):
            task_mgr = self.image_task_mgrs[url]
            task_mgr.cancel_task()

            del self.image_task_mgrs[url]

            self.logger.debug(f"Cancelled image download task for URL: {url[:30]}...")

    if hasattr(self, 'downloading_urls'):
        self.downloading_urls.clear()

    super().closeEvent(event)