import re
import logging
import markdown
import os
import tempfile
import shutil
import hashlib
import json as _json
from base64 import b64decode as _b64decode
from functools import lru_cache
from html import escape as _html_escape
from html.parser import HTMLParser
from urllib.parse import urlparse
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl
from src.core.chat_typography import (PARAM_BY_NAME as _TYPO_PARAMS,
                                      clamp, clamp_font_size, heading_metrics)
from src.core.file_types import MARKDOWN_EXTS, TEXT_VIEWER_EXTS, file_extension
from src.core.platform_env import is_windows, open_with_system, prepare_external_open_path
from src.core.references import (CITE_LINK_RE, CITE_LINK_TEMPLATE,
                                 render_footer_references, split_footer,
                                 strip_citation_markers)

#: CJK 字符（含全角标点）：超长串断行用的零宽空格注入要跳过它们。
#: 中文可在任意字间断行，注入只会污染复制结果。
_CJK_CHAR_RE = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]")
from src.core.think_tags import (
    THINK_NOISE_RE,
    normalize as normalize_think_tags,
    strip as strip_think_blocks,
)
from src.core.tool_call_leak import strip as strip_tool_call_leaks
from src.core.theme_manager import ThemeManager, installed_font_families
from src.ui.components.toast import ToastManager

logger = logging.getLogger(__name__)

#: 标题字号的等比基准 = 聊天气泡的默认正文字号。H1–H6 的 px 取值与段距倍数都
#: 以该基准标定（唯一来源见 :mod:`src.core.chat_typography` 的 ``HEADING_OFFSETS``
#: 与 :func:`~src.core.chat_typography.heading_metrics`），因此把正文字号调到
#: 21px 以上时 h1 不会反而比正文小。
_BASE_FONT_PX = _TYPO_PARAMS["font_size"].default


def _rgba(hex_color: str, alpha: float) -> str:
    """``#RRGGBB`` → ``rgba(r, g, b, a)``；非 hex 值原样返回。

    Qt 富文本支持 ``rgba()``，用于生成"低透明度叠加"的层次底色（表头、
    引用块等）。非法输入直接回退原值，避免样式整体失效。
    """
    color = str(hex_color).strip()
    if not color.startswith("#") or len(color) != 7:
        return color
    try:
        r = int(color[1:3], 16)
        g = int(color[3:5], 16)
        b = int(color[5:7], 16)
    except ValueError:
        return color
    return f"rgba({r}, {g}, {b}, {max(0.0, min(1.0, float(alpha)))})"


def _icon_uri(icon_name: str) -> str:
    """把资源图标解析为绝对 ``file://`` URI，供富文本 ``<img src=...>`` 使用。

    相对路径（``assets/icons/x.svg``）由 QTextBrowser 相对"文档基址"解析，而
    基址默认是进程工作目录：换一个目录启动、或在大小写敏感的文件系统上，
    图标就会静默丢失。这里统一解析为绝对 URI，与工作目录、平台大小写无关。
    """
    path = ThemeManager.get_resource_path("Assets", "Icons", f"{icon_name}.svg")
    if not os.path.exists(path):
        logger.debug(f"Icon not found for rich text: {icon_name}.svg")
        return ""
    return QUrl.fromLocalFile(path).toString()


def resolve_qt_font_families() -> list:
    """返回应用生效字体族列表（代理 ``ThemeManager.font_families``）。

    字体源已统一到 ThemeManager：首选系统默认 UI 字体的真实命中族
    （QFontInfo 解析），附系统已装 CJK 族作按序回退。本函数仅为保持
    既有调用点（chat_bubble 等）兼容的薄代理。
    """
    try:
        return ThemeManager().font_families()
    except Exception as e:
        logger.warning(f"Failed to resolve app font families, fallback to Arial: {e}")
        return ["Arial"]


def qt_font_family_css() -> str:
    """返回可内嵌进 Qt 富文本 style 属性的字体栈（带引号、逗号分隔）。

    Qt 6 的富文本引擎支持 CSS 字体栈并按字形逐个回退（``QTextCharFormat``
    会把整条 ``font-family`` 列表交给 QFont 的字体族列表），因此这里直接下发
    ``'西文族', '中文族'``：英文命中栈首西文族（字重正常、有原生粗体），中文
    回退到 CJK 族。旧实现注入单一 CJK 族，英文由 CJK 字体的拉丁子集渲染，
    小字号下合成加粗、笔画粘连，是"英文又粗又难分辨"的根因。
    """
    return ThemeManager().font_family()


#: 已知含中日韩字形的族名片段（小写）。均为操作系统自带字体，
#: 用于在解析出的族名列表中挑选可直接渲染中文的族。
_CJK_FAMILY_HINTS = (
    "microsoft yahei", "pingfang sc", "hiragino sans gb", "noto sans cjk",
    "source han sans", "wenquanyi", "dengxian", "simhei",
)


def pick_cjk_font_family(families: list) -> str:
    """从解析出的族名列表中挑第一个含中日韩字形的族。

    背景：Qt 富文本对"显式西文单族（如 Segoe UI）+ 中文内容"的渲染
    走系统字体回退，Windows 上常命中衬线宋体（SimSun），导致气泡
    中英混排时中文显示为宋体。把所有单族注入点（HTML 内联样式、QSS、
    文档默认字体主族）统一改为中文字形族（微软雅黑/苹方等，自身含
    西文字形），中英文均由该族直接渲染，系统回退链不再参与。

    找不到已知 CJK 族时退回首族（栈被用户自定义且无 CJK 字体的环境）。
    """
    for name in families:
        low = name.lower()
        if any(hint in low for hint in _CJK_FAMILY_HINTS):
            return name
    return families[0] if families else "Arial"


#: 等宽字体候选（按平台常见度排序：Windows → macOS → Linux）。
#: 均为操作系统自带或发行版常装字体，取第一个已安装者。
_MONO_FAMILY_CANDIDATES = (
    "Consolas", "Cascadia Mono", "Menlo", "DejaVu Sans Mono",
    "Liberation Mono", "Noto Sans Mono", "Courier New",
)

#: 等宽族解析缓存（None = 未解析）。QFontDatabase 查询有开销且系统字体
#: 运行期不变，进程内解析一次即可；流式渲染高频调用依赖此缓存。
_mono_family_cache = None


def mono_font_family_css() -> str:
    """返回等宽单族名（带引号），供代码块 / 行内代码 HTML 直接注入。

    Qt 富文本不支持字体栈（同 CJK 族解析的限制），多族名会导致声明
    整体失效并回退正文字体，使代码失去等宽形态。这里按平台常见度在
    已安装字体中挑第一个等宽候选单族注入；结果进程内缓存，极端环境
    兜底 Courier New（各平台最低限度可用的等宽族）。
    """
    global _mono_family_cache
    if _mono_family_cache is None:
        resolved = "Courier New"
        try:
            from PySide6.QtGui import QFontDatabase
            installed = set(installed_font_families(QFontDatabase))
            resolved = next(
                (c for c in _MONO_FAMILY_CANDIDATES if c in installed), resolved)
        except Exception as e:
            logger.warning(f"Failed to resolve monospace font, fallback to Courier New: {e}")
        logger.info(f"Resolved monospace font family: {resolved}")
        _mono_family_cache = resolved
    return f"'{_mono_family_cache}'"


#: 强调字重候选：(CSS 数值, QFont.Weight 成员名, 中间字重的独立族名后缀)。
#: 按"由轻到重"试探，目标是让强调"只比正文重一档"，而不是直接跳到标题级的 Bold。
#: 后缀用于把非 RIBBI 字重登记成独立族名的平台（Qt 在 Windows 上把 Semibold 记作
#: "<族名> Semibold"，此时光改 font-weight 取不到该字面，族名也得一起换）。
_EMPHASIS_WEIGHT_CANDIDATES = (
    (500, "Medium", (" Medium",)),
    (600, "DemiBold", (" SemiBold", " Semibold", " DemiBold")),
)

#: 字重实测样张：中英混排，覆盖主族（西文）与兜底族（CJK）的真实字形。
#: 判据是墨迹密度（前景像素占比），字重越大笔画越粗、墨迹越多，与字体设计无关。
_WEIGHT_PROBE_SAMPLE = "Hamburgefonstiv 强调"

#: 探针渲染字号（像素）：贴近界面正文字号，避免"大字号才显现的字重差"被误判。
_WEIGHT_PROBE_PIXEL_SIZE = 16

#: 已安装字体族名缓存（None = 未查询）。
_installed_families_cache = None

#: 强调样式解析缓存：``(css_weight, css_family)``；两者皆空表示退回 Qt 原生粗体。
_emphasis_style_cache = None


@lru_cache(maxsize=128)
def _family_ink(family: str, weight_attr=None) -> float:
    """该族在指定字重下的**墨迹密度**（前景像素占比）；``<0`` 表示测不出来。

    为什么判据是实测墨迹密度，而不是推进宽度或字重元数据：

    1. 字重元数据不可信（``QFontInfo.weight`` / ``QRawFont.weight``）：静态字体
       收到 Medium 请求时，部分平台会把请求值原样报回，实际匹配到的却仍是
       Regular——"元数据说支持"与"渲染结果真的不同"是两件事；
    2. 推进宽度同样不可靠，而且方向不固定：CJK 优先字体（Noto Sans CJK、思源
       黑体等）的西文宽度随字重**反向**变化（实测 Noto Sans CJK SC，16px：
       Thin 120.92 > Light 120.88 > Regular 120.83 > Medium 120.73 >
       DemiBold/Bold 120.66 > Black 120.61）。旧实现以"强调必须比正文更宽"
       判定，在这类字体上恒不成立，于是把实际可用的 Medium 误判为不可用，整体
       退回 Qt 原生粗体(700)——用户看到的现象就是"强调文字依然很粗"；
    3. 墨迹密度与字重单调正相关（实测同一字体 300/400/500/600/700/900 →
       0.069/0.088/0.101/0.118/0.148/0.158），且不依赖字体设计意图。

    ``weight_attr=None`` 表示该族的默认（正文）字重。测量退化（密度非正，如族名
    不存在时落到替身字体或渲染失败）返回 -1，由调用方判定为不可用。

    结果按 (族, 字重) 缓存：多族 × 多候选 × 三档基准合计只测十余次，单次为
    毫秒级（灰度图越小越快）。
    """
    try:
        from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter

        font = QFont(str(family))
        if weight_attr:
            font.setWeight(getattr(QFont.Weight, weight_attr))
        font.setPixelSize(_WEIGHT_PROBE_PIXEL_SIZE)

        metrics = QFontMetricsF(font)
        width = int(metrics.horizontalAdvance(_WEIGHT_PROBE_SAMPLE)) + 4
        height = int(metrics.height()) + 4
        if width <= 4 or height <= 4:
            return -1.0

        image = QImage(width, height, QImage.Format_Grayscale8)
        image.fill(0xFF)
        painter = QPainter(image)
        try:
            painter.setFont(font)
            painter.setPen(QColor("black"))
            painter.drawText(2, int(metrics.ascent()) + 2, _WEIGHT_PROBE_SAMPLE)
        finally:
            painter.end()

        # 灰度 8 位：白 255、黑 0。阈值 200 忽略抗锯齿边缘，只统计笔画主体。
        # 行末对齐填充为白，计入分母不影响单调性。
        data = bytes(image.constBits())
        if not data:
            return -1.0
        ink = sum(1 for value in data if value < 200) / len(data)
        return ink if ink > 0 else -1.0
    except Exception as e:
        logger.debug("Weight probe failed (family=%r weight=%r): %s", family, weight_attr, e)
        return -1.0


def _installed_families() -> set:
    """已安装字体族名集合（进程内缓存；查询失败返回空集合）。"""
    global _installed_families_cache
    if _installed_families_cache is None:
        try:
            from PySide6.QtGui import QFontDatabase
            _installed_families_cache = set(installed_font_families(QFontDatabase))
        except Exception as e:
            logger.debug("Font family list unavailable: %s", e)
            _installed_families_cache = set()
    return _installed_families_cache


@lru_cache(maxsize=64)
def _suffixed_family(family: str, suffix: str) -> str:
    """取"独立族名版"的中间字重族；查不到则原样返回 ``family``。

    平台差异：fontconfig（Linux）/ CoreText（macOS）把字重当作族内属性，中间字面
    只能靠 ``font-weight`` 取；Qt 的 Windows 字体库则把非 RIBBI 字重登记成独立
    族名（``Segoe UI`` 的 Semibold 字面即族名 ``Segoe UI Semibold``），这类平台
    必须连族名一起换。查不到该族名时是恒等映射，不会引入新字体。
    """
    if not suffix:
        return family
    candidate = f"{family}{suffix}"
    return candidate if candidate in _installed_families() else family


def _stack_accepts_weight(families: list, weight_attr: str, emphasis_families=None) -> bool:
    """强调配置是否可用（跨平台安全边界）。

    ``families`` 是正文字体栈；``emphasis_families`` 是准备落到强调文本上的族名栈
    （等长；None 表示沿用原族名、只改字重）。判定基准（Regular/Bold）始终量
    ``families``，被测对象量 ``emphasis_families``——独立族名版自身往往只有一个
    字面，拿它自己比 Regular/Bold 会得出"三档全等"的假象。

    判据是**墨迹密度**（见 :func:`_family_ink`；不用推进宽度，CJK 字体的宽度随
    字重反向变化，会把可用的中间字重全部误杀）。规则（顺序即优先级）：

    1. **主族必须真的变重一档**：强调密度严格落在正文主族的 Regular 与 Bold
       密度之间。主族（``families[0]``）渲染绝大部分正文字形，它没变重这次调整
       就没有收益；若平台把它匹配成比 Regular 更轻的字面（如 Light/Semilight，
       Windows 上请求 500 时确实可能发生），强调会比正文还淡，直接否决。

    2. **兜底族（栈尾 CJK 族）必须仍被加重**：强调密度要大于正文密度。
       Windows 微软雅黑只有 Regular/Bold，请求 500/600 会落到哪一档取决于匹配
       规则：落到 Bold（中文仍是粗体）可以接受，落到 Regular 就会"中文强调凭空
       消失、只剩西文加粗"，中英观感不一致，必须否决——此时整体退回 Qt 原生
       粗体，宁可都粗，也不要一半有一半没有。

    任一密度测不出来（``<0``）时按"不可用"处理：主族不可用即否决；兜底族不可用
    则跳过该族（不因测不到而误判可用性）。
    """
    if not families:
        return False
    emphasis = list(emphasis_families) if emphasis_families else list(families)
    if len(emphasis) != len(families):
        return False

    regular = _family_ink(families[0])
    bold = _family_ink(families[0], "Bold")
    actual = _family_ink(emphasis[0], weight_attr)
    details = [f"{families[0]}->{emphasis[0]}={regular:.4f}/{actual:.4f}/{bold:.4f}"]
    if not (regular > 0 and actual > 0 and bold > 0):
        logger.debug("Emphasis probe skipped: primary %r->%r unmeasurable for %s (%.4f/%.4f/%.4f)",
                     families[0], emphasis[0], weight_attr, regular, actual, bold)
        return False
    accepted = regular < actual < bold

    for body_family, emph_family in zip(families[1:], emphasis[1:]):
        base = _family_ink(body_family)
        cur = _family_ink(emph_family, weight_attr)
        details.append(f"{body_family}->{emph_family}={base:.4f}>{cur:.4f}")
        if base > 0 and 0 < cur <= base:
            logger.debug("Emphasis probe rejected: fallback %r->%r is no heavier than body "
                         "at %s (%.4f -> %.4f)", body_family, emph_family, weight_attr, base, cur)
            accepted = False

    logger.debug("Emphasis ink probe %s on %s -> %s (regular/actual/bold)",
                 weight_attr, ", ".join(details), "accept" if accepted else "reject")
    return accepted


def _resolve_emphasis_style():
    """解析强调样式，返回 ``(css_weight, css_family)``；都不可用时各为 ""。

    每个候选字重内先试策略 1、再试策略 2：

    1. 只改 ``font-weight``：Linux/fontconfig、macOS/CoreText 以及 Windows 的可变
       字体（Segoe UI Variable）都能按字重取到中间字面；
    2. 族名 + 字重一起换：平台把中间字重登记成独立族名时（Qt on Windows 的
       ``Segoe UI Semibold``），只改字重只会落到最近的 Bold。

    两种策略都要通过 :func:`_stack_accepts_weight` 的实测墨迹密度校验，因此"平台
    到底怎么解析字重"不影响正确性：判定不过就退回 Qt 原生粗体（强调不消失、也不
    比正文更淡）。各平台的实际落点见 :func:`emphasis_font_weight` 的说明；每次
    解析还会打一条 INFO 日志（候选命中情况 + 最终字重/族名），便于在 Windows
    机器上直接核对。
    """
    global _emphasis_style_cache
    if _emphasis_style_cache is None:
        resolved = ("", "")
        try:
            families = ThemeManager().font_families()
            probes = []
            for value, attr, suffixes in _EMPHASIS_WEIGHT_CANDIDATES:
                if _stack_accepts_weight(families, attr):
                    resolved = (str(value), "")
                    probes.append(f"{attr}:weight")
                    break
                for suffix in suffixes:
                    variants = [_suffixed_family(f, suffix) for f in families]
                    if variants != families and _stack_accepts_weight(families, attr, variants):
                        resolved = (str(value), ", ".join(f"'{f}'" for f in variants))
                        probes.append(f"{attr}:family{suffix.strip()}")
                        break
                if resolved[0]:
                    break
                probes.append(f"{attr}:miss")
            logger.info("Emphasis style resolved to weight=%r family=%r (families=%s, probes=%s)",
                        resolved[0] or "native-bold(700)", resolved[1] or "inherit",
                        families, ",".join(probes))
        except Exception as e:
            logger.warning("Emphasis style probe failed, fall back to native bold: %s", e)
        _emphasis_style_cache = resolved
    return _emphasis_style_cache


def emphasis_font_weight() -> str:
    """强调文本的 CSS ``font-weight`` 数值；"" = 退回 Qt 原生粗体。

    背景：Qt 富文本把 ``<b>`` / ``<strong>`` / 标题 / 表头一律按 QFont::Bold(700)
    渲染，而高质量字体的 Bold 是为标题级强调设计的：正文 14px 下笔画成倍加粗、
    与正文对比突兀（中英文同理，因为西文也由同一字体的 Bold 承担）。

    典型落点：Linux（Noto Sans CJK / 思源黑体，可变字体）→ 500 Medium；Windows
    （Segoe UI 系 + 微软雅黑）→ 600，西文 Semibold、中文仍是雅黑 Bold（雅黑没有
    中间字面，若被压回 Regular 会整体否决）；只有 Regular+Bold 的字体栈 → 返回
    空串，调用方用原生粗体。

    结果进程内缓存（系统字体运行期不变，流式渲染高频调用依赖此缓存）。
    """
    return _resolve_emphasis_style()[0]


def emphasis_font_family() -> str:
    """强调文本需要额外指定的 CSS ``font-family`` 栈；"" = 沿用正文字体栈。

    只有平台把中间字重登记成独立族名时（Qt on Windows 的 ``Segoe UI Semibold``
    等）才非空；非空时强调文本必须同时带上该族名栈，否则取不到中间字面。栈序与
    正文字体栈一一对应（同族名的中间字重版，缺失的族保持原样），因此中文仍落到
    原来的 CJK 族。
    """
    return _resolve_emphasis_style()[1]


def _strong_css() -> str:
    """内部用：强调档的 ``font-weight`` 值，取不到中间字面时退回 ``bold``。

    与 :func:`src.core.theme_manager.strong_weight_css` 同义（后者是给 QSS 调用方
    的公开入口，本函数供本模块内部的样式模板使用，避免自我导入）。
    """
    return emphasis_font_weight() or "bold"


@lru_cache(maxsize=2)
def title_font_weight() -> str:
    """标题字重的 CSS ``font-weight`` 数值；"" = 无可用中间字面（调用方用原生粗体）。

    界面里大量"加粗"其实是控件文案（导航项、表头、状态标签、按钮），旧实现一律写
    死 ``font-weight: bold``(700)。700 是标题级字重，正文尺寸下笔画成倍加粗、整屏
    观感发黑；这里把标题档收敛到 600（比强调档 500 再重一档），层级仍靠字号 +
    字重共同体现。

    候选不可用（字体栈只有 Regular/Bold，如 Windows 微软雅黑）时退回强调档
    :func:`emphasis_font_weight`；强调档也不可用则返回 ""，调用方沿用 ``bold``——
    与 :func:`emphasis_font_weight` 相同的"宁可粗、不要乱"的安全边界。
    """
    try:
        families = ThemeManager().font_families()
        for value, attr, suffixes in _EMPHASIS_WEIGHT_CANDIDATES:
            if value < 600:
                continue
            if _stack_accepts_weight(families, attr):
                return str(value)
            for suffix in suffixes:
                variants = [_suffixed_family(f, suffix) for f in families]
                if variants != families and _stack_accepts_weight(families, attr, variants):
                    return str(value)
    except Exception as e:
        logger.warning("Title weight probe failed, fall back to emphasis weight: %s", e)
    return emphasis_font_weight()


#: HTML 标签分词（属性值可含引号包裹的 ``>``，需按引号整体吞掉）。
_TAG_TOKEN_RE = re.compile(
    r'<(/?)([a-zA-Z][a-zA-Z0-9]*)((?:"[^"]*"|\'[^\']*\'|[^>"\'])*)>')

#: 表格标签匹配：用于把 ``width:100%`` / ``table-layout:fixed`` 换成自然宽度，
#: 使过宽表格能触发独立横向滚动条而不是被压窄换行。
_TABLE_TAG_RE = re.compile(r'<table\b[^>]*>', re.IGNORECASE)


def naturalize_table_html(html: str) -> str:
    """去掉表格的 ``width:100%`` 与 ``table-layout:fixed``，改按内容自然宽度布局。

    Qt 富文本默认让表格撑满可用宽度并压缩列宽；科研数据表列多、
    单元格窄，被压窄后换行严重影响可读性。去掉宽度约束后表格按内容定宽，
    超出容器的部分由外层横向滚动条承担。
    """
    def _repl(match):
        tag = match.group(0)
        tag = re.sub(r'width\s*:\s*100%\s*;?', '', tag, flags=re.IGNORECASE)
        tag = re.sub(r'table-layout\s*:\s*fixed\s*;?', '', tag, flags=re.IGNORECASE)
        return tag
    return _TABLE_TAG_RE.sub(_repl, html)


#: 渲染管线注入的 Mermaid 交互提示块（HTML 形态），导出/复制 Markdown 时应整块移除
_MERMAID_UI_HTML_RE = re.compile(
    r"<br\s*/?>\s*<div[^>]*>\s*<div[^>]*>\s*<b>\s*Mermaid Diagram Generated\s*</b>\s*</div>"
    r"\s*<a\b[^>]*>.*?</a>\s*</div>(?:\s*<br\s*/?>)?",
    re.DOTALL | re.IGNORECASE)

#: 同上，但文本已被转义或换行打散时的兜底匹配
_MERMAID_UI_TEXT_RE = re.compile(
    r"Mermaid Diagram Generated\s*(?:<br\s*/?>)?\s*(?:<a\b[^>]*>\s*)?"
    r"Click here to view\s*/\s*edit interactive diagram\s*(?:</a>)?",
    re.DOTALL | re.IGNORECASE)

#: 非正文标签的整棵子树（用于纯文本导出时彻底丢弃样式/脚本内容）
_DROP_SUBTREE_RE = re.compile(
    r"<(script|style|noscript)\b[^>]*>.*?</\1\s*>", re.DOTALL | re.IGNORECASE)

#: 渲染期下发的 Mermaid 路由链接（含哈希）：复制/导出时据此把卡片还原成源码。
_MERMAID_HASH_RE = re.compile(r"mermaid://view\?hash=([0-9a-f]+)", re.IGNORECASE)

#: Mermaid 卡片的标记属性（值为源码哈希）：渲染期由 :meth:`format_response` 注入。
#: 复制/导出据此**整块**定位卡片并还原成源码围栏，不必靠结构猜测（卡片嵌在正文
#: wrapper 里，按"最外层 div"猜会把整篇正文一起吃掉）。**唯一定义处**。
MERMAID_CARD_ATTR = "data-navis-mermaid"

#: R 图卡源码围栏的语言标注。plot_chart 执行的就是 R 脚本，标注必须是 ``r``。
_PLOT_CODE_FENCE = "r"

#: 复制时附带的绘图源码上限（字符）：脚本异常庞大时截断，避免剪贴板爆量。
_PLOT_CODE_MAX_CHARS = 200_000


def _read_plot_code(data: dict) -> str:
    """读取 R 图卡对应的绘图源码（纯绘图代码优先，其次完整脚本）。

    两个文件都由 :mod:`src.core.plot_engine` 落盘（``<job>.code.R`` / ``<job>.R``），
    路径随卡片载荷下发。文件已被清理时返回空串，复制结果退化为只有图片引用。
    """
    if not isinstance(data, dict):
        return ""
    for key in ("code_path", "script_path"):
        path = data.get(key)
        if not path or not os.path.exists(str(path)):
            continue
        try:
            with open(str(path), "r", encoding="utf-8", errors="replace") as f:
                code = f.read(_PLOT_CODE_MAX_CHARS)
        except OSError as e:
            logger.debug("Plot source unreadable (%s): %s", path, e)
            continue
        code = code.strip()
        if code:
            return code
    return ""


def card_to_markdown(kind: str, data: dict) -> str:
    """内部卡片载荷 → 可复制的 Markdown（复制与导出共用，唯一实现）。

    * ``rplot_card``：图片引用 + ```r 围栏的绘图源码（源码从载荷里的文件读取，
      图卡本身只显示图形，源码不会出现在正文，必须在这里带出）；
    * ``plot_plan`` / ``deep_plan``：方案文本转引用块；
    * ``ask_user``：问题与选项转引用块。

    载荷不可用或类型未知时返回空串（调用方按"卡片不贡献正文"处理）。
    """
    if not isinstance(data, dict):
        return ""
    if kind == "rplot_card":
        img = data.get("png_path") or data.get("svg_path") or ""
        title = data.get("chart_title") or data.get("plot_label") or "chart"
        # 方括号会截断 Markdown 的图片替代文本（如 plot_1 [volcano]），换成圆括号
        alt = str(title).replace("[", "(").replace("]", ")")
        parts = [f"![{alt}]({img})" if img else f"*{alt}*"]
        code = _read_plot_code(data)
        if code:
            parts.append(f"```{_PLOT_CODE_FENCE}\n{code}\n```")
        return "\n\n".join(parts)
    if kind in ("plot_plan", "deep_plan"):
        text = str(data.get("plan_text") or data.get("plan")
                   or data.get("request") or "").strip()
        return "\n".join("> " + ln for ln in text.splitlines()) if text else ""
    if kind == "ask_user":
        question = str(data.get("question") or "").strip()
        if not question:
            return ""
        options = [str(o).strip() for o in (data.get("options") or []) if str(o).strip()]
        return "\n".join(["> " + question] + [f"> - {o}" for o in options])
    return ""


class _HtmlToMarkdown(HTMLParser):
    """HTML → Markdown 提取器（导出/复制 Markdown 共用）。

    取舍原则：**能用 Markdown 表达的一律用 Markdown**（表格、图片、加粗、斜体、
    代码、列表、链接、标题、引用、分隔线）；Markdown 表达不了的（带显示尺寸的
    图片、自定义卡片）保留精简 HTML 或转成等价可读文本；纯样式容器
    （div/span/font）只丢属性、内容照旧。多余空行由 :func:`_tidy_markdown` 收敛。
    """

    #: 内联标记标签 → Markdown 包裹符
    _MARKERS = {"b": "**", "strong": "**", "i": "*", "em": "*",
                "s": "~~", "strike": "~~", "del": "~~", "ins": "__"}
    #: 只保留内容、丢弃容器的标签
    _TRANSPARENT = {"div", "span", "font", "u", "small", "label", "center",
                    "section", "article", "header", "footer", "main", "tbody",
                    "thead", "tfoot", "abbr", "mark", "sub", "sup", "time"}
    #: 内部协议卡片标记（payload 为 base64 JSON）
    _CARDS = {"rplot_card", "plot_plan", "ask_user", "deep_plan"}
    _HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
    #: 内容不属于正文、整棵子树丢弃的标签（否则样式/脚本会被当成正文写进 .md）
    _DROP_SUBTREES = {"script", "style", "noscript"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._parts = []
        self._pre = 0          # <pre> 嵌套深度：内部一律原样保留
        self._skip = 0         # _DROP_SUBTREES 嵌套深度：内部一律丢弃
        self._table = None     # 表格缓冲 {"rows": [], "row": ..., "cell": ...}
        self._lists = []       # 列表栈 [(ordered, counter)]
        self._li_open = 0      # 当前打开的 <li> 层数（判断"段落是否在列表项内"）
        self._li_multi = []    # <li> 栈：该条目是否含多个段落（含多段的条目要保留空行）
        self._drop_ws = False  # 刚发出块边界：紧随其后的空白一律丢弃
        self._links = []       # <a href> 栈
        self._markers = []     # 已开启的内联标记栈
        self._span_bold = []   # <span> 栈：该 span 是否承载强调（font-weight）

    # ---------------- 缓冲 ----------------
    def _emit(self, text):
        if not text:
            return
        cell = self._table.get("cell") if self._table else None
        if cell is not None:
            cell.append(text)
        else:
            self._parts.append(text)

    def _tail_char(self):
        buf = (self._table.get("cell") if self._table else None) or self._parts
        for part in reversed(buf):
            if part:
                return part[-1]
        return ""

    def _break_line(self):
        """断行（已有行尾换行时不重复追加）。

        列表相关的块边界（``<ul>``/``<ol>``、条目间的源码换行）会连着触发多次，
        逐次追加换行就会把紧凑列表撑成"每个条目之间一个空行"，嵌套列表还会多出
        空行导致结构被解析成平级。
        """
        if self._tail_char() not in ("", "\n"):
            self._emit("\n")

    def _rstrip_buffer_newlines(self):
        """去掉代码块末尾多余换行。

        源 Markdown 的围栏内文本自带行尾换行，原样转回围栏会在闭合围栏前多出
        一行空白（``summary(df)\\n\\n``` ``）。
        """
        buf = self._table.get("cell") if self._table else None
        if buf is None:
            buf = self._parts
        while buf and not buf[-1].strip():
            buf.pop()
        if buf:
            buf[-1] = buf[-1].rstrip("\n")

    def result(self):
        return "".join(self._parts)

    # ---------------- 事件 ----------------
    def handle_data(self, data):
        if not data:
            return
        if self._skip:
            return
        if self._pre:
            self._emit(data)
            return
        if data.strip():
            # 列表标记刚发出时，紧跟的空白（源码缩进）要一并去掉，否则 "-  内容"
            # 会多出空格；内容一到位就恢复正常处理。
            if self._drop_ws:
                data = data.lstrip()
                self._drop_ws = False
            elif self._tail_char() == "\n":
                # 行首缩进/换行已由上一个块标签（如 <br>）表达，数据里再带一个
                # 换行就会把软换行写成空行（段落被拆开）。
                data = data.lstrip("\n \t")
                if not data:
                    return
            self._emit(data)
            return
        # 列表标记/条目收尾之后的源码空白整段丢弃：留一个换行就会把编号与正文
        # 拆成两行（条目丢失），或者把紧凑列表撑成"松散列表"。
        if self._drop_ws:
            return
        # 纯空白：标签换行/缩进不进入正文；行内空白压缩为单个空格
        if "\n" in data:
            self._break_line()
        elif self._tail_char() not in ("", " ", "\n"):
            self._emit(" ")

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        data = dict(attrs)
        # <script>/<style> 的内容是代码而非正文，整棵子树丢弃（含嵌套）
        if tag in self._DROP_SUBTREES:
            self._skip += 1
            return
        if self._skip:
            return
        if self._pre:
            if tag == "br":
                self._emit("\n")
            elif tag == "code":
                self._capture_code_language(data)
            else:
                self._emit(f"<{tag}>")
            return
        if tag == "br":
            self._emit("\n")
        elif tag == "hr":
            self._emit("\n\n---\n\n")
        elif tag == "img":
            self._emit_image(data)
        elif tag == "a":
            self._links.append((data.get("href") or "").strip())
            self._emit("[")
        elif tag == "code":
            self._emit("`")
        elif tag == "pre":
            self._pre += 1
            self._emit("\n\n```\n")
        elif tag in self._MARKERS:
            self._markers.append(tag)
            self._emit(self._MARKERS[tag])
        elif tag in ("ul", "ol"):
            self._lists.append([tag == "ol", 0])
            self._break_line()
        elif tag == "li":
            # 缩进按列表层级给：嵌套列表必须缩进，否则会被渲染成同级条目。每级 4 个
            # 空格是 CommonMark 与 python-markdown 都认的写法（2 空格后者不认）。
            ordered, idx = self._lists[-1] if self._lists else (False, 0)
            indent = "    " * max(0, len(self._lists) - 1)
            if ordered:
                self._lists[-1][1] = idx + 1
                self._emit(f"{indent}{idx + 1}. ")
            else:
                self._emit(f"{indent}- ")
            self._li_open += 1
            self._li_multi.append(False)
            self._drop_ws = True
        elif tag in self._HEADINGS:
            self._emit("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "blockquote":
            self._emit("\n\n> ")
        elif tag == "table":
            self._table = {"rows": [], "row": None, "cell": None}
        elif tag == "tr":
            if self._table:
                self._table["row"] = []
        elif tag in ("td", "th"):
            if self._table:
                self._table["cell"] = []
        elif tag == "span":
            # 强调被渲染成带 font-weight 的 span：还原成 Markdown 的 **。
            bold = _carries_emphasis(data.get("style") or "")
            self._span_bold.append(bold)
            if bold:
                self._emit("**")
        elif tag in self._CARDS:
            self._emit_card(tag, data)
        elif tag in self._TRANSPARENT:
            pass                                    # 纯样式容器透明化
        elif tag == "p":
            if self._li_open:
                # 列表项内的段落：第一段紧跟标记，后续段落按列表缩进续行
                if not self._drop_ws:
                    if self._li_multi:
                        self._li_multi[-1] = True
                    self._emit("\n\n" + "    " * len(self._lists))
            else:
                self._emit("\n\n")
        elif tag in ("title", "body", "html", "head"):
            self._emit("\n\n")
        else:
            self._emit(f"<{tag}>")                  # 未知标签保守保留

    def handle_startendtag(self, tag, attrs):
        tag = tag.lower()
        if tag == "br":
            self._emit("\n")
        elif tag == "hr":
            self._emit("\n\n---\n\n")
        elif tag == "img":
            self._emit_image(dict(attrs))
        else:
            self.handle_starttag(tag, attrs)
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in self._DROP_SUBTREES:
            self._skip = max(0, self._skip - 1)
            return
        if self._skip:
            return
        if tag == "pre":
            self._pre = max(0, self._pre - 1)
            self._rstrip_buffer_newlines()
            self._emit("\n```\n\n")
            return
        if self._pre:
            return
        if tag == "code":
            self._emit("`")
        elif tag == "a":
            href = self._links.pop() if self._links else ""
            self._emit(f"]({href})" if href else "]")
        elif tag in self._MARKERS:
            if self._markers and self._markers[-1] == tag:
                self._markers.pop()
                self._emit(self._MARKERS[tag])
        elif tag in ("ul", "ol"):
            if self._lists:
                self._lists.pop()
            self._emit("\n")
            self._drop_ws = True    # 列表后的源码换行不能变成条目之间的空行
        elif tag == "li":
            self._li_open = max(0, self._li_open - 1)
            multi = self._li_multi.pop() if self._li_multi else False
            # 条目内尾随换行先收掉：否则与下面的条目换行叠成空行，紧凑列表变松散。
            self._rstrip_buffer_newlines()
            # 多段条目后面必须留空行：紧贴下一个条目时，很多解析器（含
            # python-markdown 的 sane_lists）会把下一条目并进上一段正文。
            self._emit("\n\n" if multi else "\n")
            # 条目已收尾：紧随其后的源码空白由下一个条目的标记直接接上。
            self._drop_ws = True
        elif tag in self._HEADINGS or tag == "blockquote":
            self._emit("\n\n")
        elif tag == "table":
            self._finish_table()
        elif tag == "tr":
            if self._table and self._table["row"] is not None:
                self._table["rows"].append(self._table["row"])
                self._table["row"] = None
        elif tag in ("td", "th"):
            self._finish_cell()
        elif tag == "p":
            if self._li_open:
                return      # 段落边界由 </li> 与下一个 <p> 的首部负责
            self._emit("\n\n")
        elif tag in ("title", "body", "html", "head"):
            self._emit("\n\n")
        elif tag == "span":
            if self._span_bold and self._span_bold.pop():
                self._emit("**")
        elif tag in self._CARDS or tag in self._TRANSPARENT:
            pass
        else:
            self._emit(f"</{tag}>")

    # ---------------- 元素渲染 ----------------
    def _capture_code_language(self, data):
        """从 ``<pre><code class="language-python">`` 中提取围栏语言。

        渲染管线会给代码块标注语言；Markdown 围栏带上语言才能被高亮，因此把
        已经发出的空围栏（三反引号加换行）就地补成带语言的围栏。
        """
        match = re.search(r"(?:language|lang)-([\w#+.-]+)", data.get("class") or "")
        if not match or not self._parts:
            return
        tail = self._parts[-1]
        if tail.endswith("```\n"):
            self._parts[-1] = tail[:-4] + f"```{match.group(1)}\n"

    def _finish_cell(self):
        if not self._table or self._table["cell"] is None:
            return
        # 单元格内不能出现换行与竖线（会破坏表格结构）
        text = "".join(self._table["cell"]).strip()
        text = text.replace("|", "\\|").replace("\n", " ")
        if self._table["row"] is None:
            self._table["row"] = []
        self._table["row"].append(text)
        self._table["cell"] = None

    def _finish_table(self):
        table, self._table = self._table, None
        rows = [r for r in table["rows"] if r]
        if not rows:
            return
        width = max(len(r) for r in rows)
        rows = [r + [""] * (width - len(r)) for r in rows]
        lines = ["| " + " | ".join(rows[0]) + " |",
                 "| " + " | ".join(["---"] * width) + " |"]
        lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
        self._parts.append("\n\n" + "\n".join(lines) + "\n\n")

    def _emit_image(self, data):
        """图片：Markdown 语法优先；带显示尺寸时改用精简 HTML（Markdown 表达不了）。"""
        src = (data.get("src") or "").strip()
        if not src:
            return
        alt = (data.get("alt") or "").strip()
        width = (data.get("width") or "").strip()
        height = (data.get("height") or "").strip()
        if width or height:
            size = (f' width="{width}"' if width else "") + (f' height="{height}"' if height else "")
            self._emit(f'\n\n<img src="{src}" alt="{alt}"{size}>\n\n')
        else:
            self._emit(f"\n\n![{alt}]({src})\n\n")

    def _emit_card(self, tag, data):
        """内部卡片标记 → 可读 Markdown（规则见 :func:`card_to_markdown`）。"""
        payload = None
        raw = data.get("data") or ""
        if raw:
            try:
                payload = _json.loads(_b64decode(raw).decode("utf-8"))
            except Exception:
                payload = None
        markdown = card_to_markdown(tag, payload)
        if markdown:
            self._emit("\n\n" + markdown + "\n\n")


def _tidy_markdown(text: str) -> str:
    """收敛转换副作用：行尾空白、连续空行、首尾空行。

    刻意**不**压缩行内空格——``<pre>`` 内的缩进属于代码内容，压缩会破坏代码块。
    """
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip() + "\n"


def _carries_emphasis(style: str) -> bool:
    """内联样式是否表示"强调"（字重 ≥ 500 或 ``bold``）。

    渲染管线把 ``<b>`` / ``<strong>`` 改写成带显式 ``font-weight`` 的 ``<span>``
    （见 :meth:`TextFormatter.apply_emphasis_weight`，目的是避开 Qt 一律用
    Bold(700) 的过重效果）。复制/导出时若只认 ``<b>``，所有强调都会默默变成普通
    文本——因此改为从内联字重反推。
    """
    match = re.search(r"font-weight\s*:\s*([0-9]{3}|bold)", style or "", re.IGNORECASE)
    if not match:
        return False
    value = match.group(1).lower()
    return True if value == "bold" else int(value) >= 500


def _drop_empty_code_fences(text: str) -> str:
    """删除工具输出清理后留下的**空**围栏（按行配对，逐块判定）。

    不能用一条正则去配 `````lang\\s*`````：那会把"上一块的闭合围栏 + 下一块的
    开头围栏"当成同一个空块整体删掉，相邻两个代码块就被拼成一块，后一块的
    语言标注（如 ```r）也随之丢失。这里按行扫描，逐对围栏判定块内是否为空。
    """
    lines = text.split("\n")
    out = []
    i = 0
    while i < len(lines):
        if not lines[i].lstrip().startswith("```"):
            out.append(lines[i])
            i += 1
            continue
        j = i + 1
        while j < len(lines) and not lines[j].lstrip().startswith("```"):
            j += 1
        if j >= len(lines):                 # 未闭合：原样保留
            out.extend(lines[i:])
            break
        if "".join(lines[i + 1:j]).strip():  # 有内容：整块保留（含语言行）
            out.extend(lines[i:j + 1])
        i = j + 1
    return "\n".join(out)


# 思考链/工具过程块的标签词表与规范化实现统一收敛在 src/core/think_tags.py，
# 此处不再自建正则：历史上 UI 渲染、引用扫描、导出、HTTP API 各写一份且口径
# 不一致，是"思考链漏进正文"的根因之一。

#: 思考链 / 工具过程折叠面板的标记属性。渲染期由 :meth:`TextFormatter.format_chat_text`
#: 注入，供两处共用：:meth:`TextFormatter.split_overflow_blocks` 把它拆成独立滚动块，
#: :meth:`TextFormatter.strip_think_panels` 在复制/导出时整块剔除。**唯一定义处**，
#: 不要在别处再写死该字面量。
THINK_PANEL_ATTR = "data-navis-think"


def load_webengine_viewer(module_path: str, class_name: str):
    """惰性导入**依赖 QtWebEngine** 的查看器；失败时返回 ``None`` 并给出可照做的提示。

    QtWebEngine 是 Chromium 侧单独编译的运行库，Linux 上还额外依赖 libnss3 /
    libasound 等系统库（清单见 :mod:`src.core.platform_env`）。这些模块刻意不在
    启动路径上，只在用户第一次打开 PDF / Mermaid 图时才导入——此刻的 ImportError
    会从 Qt 信号槽里抛回事件循环，被全局异常处理器当成致命错误而**直接结束应用**。
    链接点击这类用户动作不该有这种杀伤力，因此这里把失败收敛成一条提示。

    :return: 查看器类；不可用时为 ``None``（调用方直接放弃本次打开）。
    """
    import importlib

    from src.core.i18n import tr
    from src.core.platform_env import is_shared_library_error, shared_library_hint

    try:
        module = importlib.import_module(module_path)
        return getattr(module, class_name)
    except Exception as e:
        # 用户可见的说法只有一条，由 Toast 给出（ToastManager 会按等级记入日志：
        # 用户点了却打不开，属 ERROR）。这里只留一条开发期诊断，避免同一件事在
        # 日志里出现两种措辞。
        logger.debug("QtWebEngine viewer '%s.%s' unavailable: %s", module_path, class_name, e)
        detail = shared_library_hint(e) if is_shared_library_error(e) else str(e)
        ToastManager().show(
            tr("Cannot open the viewer: the QtWebEngine runtime could not be loaded.")
            + f"\n{detail}", "error")
        return None


class TextFormatter:

    #: 本管线"自有样式"的标签：每次渲染都会重新注入这些标签的样式，因此渲染
    #: 前必须先把上一次注入的 style 清掉。否则当入参已是"渲染结果"时（多处
    #: 调用点把 ``_format_response(...)`` 的输出再送进 ``set_content``），主题
    #: 切换后的重渲染只会保留固化在旧 HTML 里的主题色——典型症状是浅色主题
    #: 下标题仍是深色主题的浅灰、代码块仍是深色底、表格仍是深色边框。
    #:
    #: ``p`` 也在此列：正文段前/段后距由本管线以**内联 margin** 注入（见
    #: :meth:`markdown_to_html`），必须同样先清后注入，否则重复渲染会把同一
    #: 属性叠加成一长串声明。
    _STYLE_OWNED_TAGS = ('h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'p', 'table', 'th',
                         'td', 'ul', 'ol', 'li', 'blockquote', 'hr', 'pre', 'code')

    #: 上一次渲染注入的外层样式 div 的签名（font-family + color 组合，双引号）。
    #: 命中后降级为无样式 div，避免其 color 继续影响正文，同时保留配对的
    #: ``</div>`` 结构（Qt 富文本对多余闭合标签是容错的）。
    _WRAPPER_SIGN_RE = re.compile(
        r'<div style="font-family: [^"]*?;\s*color: [^"]*?;">', re.IGNORECASE)

    #: 自有样式标签的匹配：属性段允许出现引号包裹的值（如 ``style="a: b;"``）。
    #: ``\b`` 用于卡死标签名边界，避免 ``th`` 吃掉 ``<thead>``、``li`` 吃掉
    #: ``<link ...>`` 之类的同前缀标签。
    _OWNED_TAG_RE = re.compile(
        r'<(' + '|'.join(_STYLE_OWNED_TAGS) + r')\b((?:"[^"]*"|[^>"])*)>',
        re.IGNORECASE)

    #: ``<b>`` / ``<strong>`` 开标签（属性段允许引号包裹的值，如 ``style="a: b;"``）。
    #: ``\b`` 卡死标签名边界：没有它 ``<br />`` 会被当成 ``<b`` + 属性 ``r /`` 改写掉，
    #: 于是换行标签变成空 span——所有多行正文的换行会在渲染时整段消失（``<big>`` 同理）。
    _BOLD_OPEN_RE = re.compile(r'<(b|strong)\b((?:"[^"]*"|[^>"])*)>', re.IGNORECASE)
    #: 对应的闭标签（``</b >`` 之类带空格的写法一并容忍）。
    _BOLD_CLOSE_RE = re.compile(r'</(b|strong)\s*>', re.IGNORECASE)

    @staticmethod
    def apply_emphasis_weight(html: str) -> str:
        """把 ``<b>`` / ``<strong>`` 改写成带显式强调样式的 ``<span>``。

        Qt 的 ``<b>``/``<strong>`` 由富文本解析器直接钉死为 QFont::Bold，内联
        ``font-weight`` 能否覆盖它属实现细节；改写成 ``<span>`` 后样式只由内联
        声明决定，行为确定。字重取自 :func:`emphasis_font_weight`（无可用中间
        字重时为空串，此时原样返回、退回 Qt 原生粗体）；平台把中间字重登记成
        独立族名时（Qt on Windows），再带上 :func:`emphasis_font_family` 的族名栈。

        幂等：改写结果里已无 ``<b>``/``<strong>``，重复渲染不会叠加样式；标签
        属性（含 AI 自带的内联样式）原样保留，只把样式声明合并进去。
        """
        weight = emphasis_font_weight()
        if not weight or '<' not in html:
            return html

        declarations = f"font-weight:{weight};"
        family = emphasis_font_family()
        if family:
            declarations += f" font-family:{family};"

        def _open(match):
            attrs = match.group(2) or ""
            existing = re.search(r'style="([^"]*)"', attrs, re.IGNORECASE)
            if existing:
                kept = existing.group(1).strip().rstrip(';')
                merged = f"{kept}; {declarations}" if kept else declarations
                attrs = f'{attrs[:existing.start()]}style="{merged}"{attrs[existing.end():]}'
            else:
                attrs = f' style="{declarations}"{attrs}'
            return f"<span{attrs}>"

        html = TextFormatter._BOLD_OPEN_RE.sub(_open, html)
        return TextFormatter._BOLD_CLOSE_RE.sub('</span>', html)

    @classmethod
    def _reset_injected_styles(cls, text: str) -> str:
        """清除上一次渲染注入的内联样式，使本管线渲染幂等。

        只处理 :attr:`_STYLE_OWNED_TAGS` 中的标签（这些标签的样式完全由本
        管线决定），并保留 ``text-align``（python-markdown 表格列对齐语义）。
        其它标签（``<a>``/``<img>``/``<span>`` 等）与 AI 自带的内联 HTML
        不受影响。
        """
        if '<' not in text:
            return text

        text = cls._WRAPPER_SIGN_RE.sub('<div>', text)

        # 行内引用锚点（ref://）由本管线按主题注入强调色/底色：先还原为裸 ``[n]``，
        # 后续链接化规则会用当前主题重新建链，避免旧主题色被固化在文档里。
        text = re.sub(r"<a\b[^>]*href=['\"]ref://[^'\"]*['\"][^>]*>(.*?)</a>",
                      r"\1", text, flags=re.DOTALL | re.IGNORECASE)

        def _clean(match):
            tag, attrs = match.group(1), match.group(2)
            align = re.search(r'text-align\s*:\s*[^;"\']+', attrs, re.IGNORECASE)
            # 表格的历史表现型属性一并清掉，保证 <table> 能重新按主题重建
            attrs = re.sub(r'\s*(?:style|border|cellspacing|cellpadding)="[^"]*"',
                           '', attrs, flags=re.IGNORECASE)
            if align:
                attrs += f' style="{align.group(0).strip()}"'
            return f'<{tag}{attrs}>'

        return cls._OWNED_TAG_RE.sub(_clean, text)

    #: 常见 LaTeX 命令 → Unicode 符号映射（键不含反斜杠）。
    #: 仅用于行内简单公式的降级渲染（无 LaTeX 引擎场景），映射均为
    #: 数学/物理标准符号，保证公式语义不变。
    _LATEX_SYMBOLS = {
        # 运算与关系
        "times": "×", "div": "÷", "pm": "±", "mp": "∓", "cdot": "·",
        "approx": "≈", "simeq": "≃", "cong": "≅", "equiv": "≡",
        "neq": "≠", "ne": "≠", "leq": "≤", "geq": "≥",
        "ll": "≪", "gg": "≫", "sim": "∼", "propto": "∝",
        # 希腊字母（小写）
        "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ",
        "epsilon": "ε", "varepsilon": "ε", "zeta": "ζ", "eta": "η",
        "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ",
        "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π",
        "rho": "ρ", "sigma": "σ", "varsigma": "ς", "tau": "τ",
        "upsilon": "υ", "phi": "φ", "varphi": "φ", "chi": "χ",
        "psi": "ψ", "omega": "ω",
        # 希腊字母（大写）
        "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ",
        "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ", "Upsilon": "Υ",
        "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
        # 微积分 / 算子
        "sum": "∑", "prod": "∏", "int": "∫", "iint": "∬", "iiint": "∭",
        "oint": "∮", "partial": "∂", "nabla": "∇", "infty": "∞",
        # 集合与逻辑
        "in": "∈", "notin": "∉", "ni": "∋", "subset": "⊂", "subseteq": "⊆",
        "supset": "⊃", "supseteq": "⊇", "cup": "∪", "cap": "∩",
        "emptyset": "∅", "varnothing": "∅", "forall": "∀", "exists": "∃",
        "neg": "¬", "land": "∧", "lor": "∨",
        # 几何与其他
        "perp": "⊥", "parallel": "∥", "angle": "∠", "degree": "°",
        "hbar": "ℏ", "ell": "ℓ", "Re": "ℜ", "Im": "ℑ", "aleph": "ℵ",
        "langle": "⟨", "rangle": "⟩", "prime": "′",
        # 箭头
        "to": "→", "rightarrow": "→", "leftarrow": "←",
        "Rightarrow": "⇒", "Leftarrow": "⇐",
        "leftrightarrow": "↔", "Leftrightarrow": "⇔",
        "mapsto": "↦", "uparrow": "↑", "downarrow": "↓",
        "longrightarrow": "⟶",
        # 省略号
        "cdots": "⋯", "ldots": "…", "dots": "…", "vdots": "⋮", "ddots": "⋱",
    }

    @staticmethod
    def _latex_expand_frac_sqrt(formula):
        """降级展开带参数命令：\\frac{a}{b} 与 \\sqrt{a} / \\sqrt[n]{a}。

        堆叠分数转斜杠形式：参数长度 >1 时加括号保持运算优先级不变
        （如 ``\\frac{\\Delta PE}{kT}`` → ``(ΔPE)/(kT)``），保证语义等价；
        n 次根号转分数指数：``\\sqrt[3]{x}`` → ``x^(1/3)``。
        迭代展开以支持嵌套（最多 4 层，防死循环）。
        """
        # \sqrt[n]{a} → a^(1/n)（先处理更具体的形式）
        formula = re.sub(r'\\sqrt\[([^\[\]]*)\]\{([^{}]*)\}',
                         lambda m: f"{m.group(2)}^(1/{m.group(1)})" if m.group(1)
                         else f"√({m.group(2)})",
                         formula)
        # \frac{a}{b} 迭代展开（内层先展开，逐层向外）
        for _ in range(4):
            new = re.sub(
                r'\\frac\{([^{}]*)\}\{([^{}]*)\}',
                lambda m: f"{m.group(1)}/{m.group(2)}"
                if (len(m.group(1)) == 1 and len(m.group(2)) == 1)
                else f"({m.group(1)})/({m.group(2)})",
                formula)
            if new == formula:
                break
            formula = new
        # \sqrt{a} → √(a)
        for _ in range(4):
            new = re.sub(r'\\sqrt\{([^{}]*)\}', r'√(\1)', formula)
            if new == formula:
                break
            formula = new
        return formula

    @staticmethod
    def _render_simple_latex(text):
        """把行内/独立 LaTeX 公式降级为 Qt 富文本可显示的 HTML。

        QTextBrowser 无 LaTeX 引擎，按顺序做四类转换：
        1. ``\\text{...}`` 还原为纯文本，``\\left``/``\\right`` 定界符剥离；
        2. 带参数命令展开（``\\frac`` / ``\\sqrt``，见 _latex_expand_frac_sqrt）；
        3. 符号命令映射为 Unicode（``\\approx``→≈、``\\Delta``→Δ 等）；
        4. ``^{}``/``_{}`` 上下标转 HTML sup/sub。
        转换后若仍残留未知命令，记录 debug 日志便于补充映射表。
        """

        def replacer(match):
            formula = match.group(1)
            formula = re.sub(r'\\text\{([^}]+)\}', r'\1', formula)
            formula = re.sub(r'\\mathrm\{([^}]+)\}', r'\1', formula)
            formula = re.sub(r'\\mathit\{([^}]+)\}', r'\1', formula)
            # \left( \right) 等自适应定界符：剥离前缀，保留定界符本身
            formula = re.sub(r'\\left\s*', '', formula)
            formula = re.sub(r'\\right\s*', '', formula)
            # 间距命令降级：薄空格/空隙 → 普通空格
            formula = re.sub(r'\\[,;:]', ' ', formula)
            formula = re.sub(r'\\quad|\\qquad', ' ', formula)
            formula = re.sub(r'\\ ', ' ', formula)
            # ^\circ / _\circ → °（温度/角度常见写法，需在符号映射前处理）
            formula = re.sub(r'([\^_])\s*\\circ(?![a-zA-Z])', '°', formula)

            formula = TextFormatter._latex_expand_frac_sqrt(formula)

            # 符号命令映射：按命令名长度降序替换，防止前缀误吃
            # （如 \simeq 必须先于 \sim、\neq 先于 \ne）。
            for name in sorted(TextFormatter._LATEX_SYMBOLS, key=len, reverse=True):
                formula = re.sub(r'\\' + name + r'(?![a-zA-Z])',
                                 TextFormatter._LATEX_SYMBOLS[name], formula)

            # 上下标（花括号形式优先，再处理单字符形式）
            formula = re.sub(r'\^\{([^}]+)\}', r'<sup>\1</sup>', formula)
            formula = re.sub(r'\^([a-zA-Z0-9])', r'<sup>\1</sup>', formula)
            formula = re.sub(r'_\{([^}]+)\}', r'<sub>\1</sub>', formula)
            formula = re.sub(r'_([a-zA-Z0-9])', r'<sub>\1</sub>', formula)
            formula = formula.replace('{}', '')

            residual = sorted(set(re.findall(r'\\[a-zA-Z]+', formula)))
            if residual:
                logger.debug("Unresolved LaTeX commands in inline formula: %s", residual)

            return f"<i>{formula}</i>"

        text = re.sub(r'\$\$(.*?)\$\$', replacer, text, flags=re.DOTALL)
        text = re.sub(r'\$(.*?)\$', replacer, text)
        return text

    @staticmethod
    def _render_chemistry(text):
        """识别并格式化化学分子式"""

        def formula_replacer(match):
            prefix = match.group(1)
            formula = match.group(2)
            subscripted = re.sub(r'(?<=[A-Za-z\)\]])(\d+)', r'<sub>\1</sub>', formula)
            return f"{prefix}{subscripted}"

        text = re.sub(
            r'(?i)((?:Molecular|Chemical|Empirical)[\s\*_]*formula[\s\*_:]*)([A-Za-z0-9\(\)\[\]]+)',
            formula_replacer,
            text
        )

        return text

    @staticmethod
    def markdown_to_plain_text(text):
        """将 Markdown 转换为适合纯文本阅读的格式（例如去除加粗、格式化表格制表符）"""
        # 去除 LaTeX 包装符
        text = re.sub(r'\$\$(.*?)\$\$', r'\1', text, flags=re.DOTALL)
        text = re.sub(r'\$(.*?)\$', r'\1', text)
        # 去除标题符
        text = re.sub(r'^#{1,6}\s*(.*)', r'\1', text, flags=re.MULTILINE)
        # 去除加粗和斜体
        text = re.sub(r'\*\*(.*?)\*\*', r'\1', text)
        text = re.sub(r'\*(.*?)\*', r'\1', text)
        # 去除链接，保留文本
        text = re.sub(r'\[([^\]]+)\]\([^\)]+\)', r'\1', text)

        # 格式化表格
        lines = text.split('\n')
        clean_lines = []
        for line in lines:
            if re.match(r'^\s*\|?.*\|.*\|?\s*$', line):
                if re.match(r'^\s*\|?[\s\-\:\|]+\|?\s*$', line):  # 跳过 Markdown 表格分隔线
                    continue
                # 按列拆分，并使用制表符对齐
                row = [cell.strip() for cell in line.strip('| \t').split('|') if cell.strip() or cell == '']
                clean_lines.append('\t'.join(row))
            else:
                clean_lines.append(line)
        return '\n'.join(clean_lines)


    @staticmethod
    def _strip_leaked_tool_output(text: str) -> str:
        """清掉正文里残留的工具过程行 / 工具结果 JSON。

        正常链路里 ``<mcp_process>`` 会在上游被摘除；但以下两种情况仍会把
        内部执行信息漏进气泡：

        * ``[FINAL_ANSWER]`` 恰好落在一个工具过程块中间，切片后只剩半截
          ``</span></b>``；
        * 模型把 ``search_academic_literature`` 返回的 ``{"query":...,
          "results":[...]}`` 当成正文抄了一遍。

        这里只做**展示层**兜底，不动历史原文。
        """
        if not text:
            return text

        # 1) 残留的 [Status: Executing] 行（可能已丢 <mcp_process> 开头）
        kept = []
        for line in text.splitlines():
            if "[Status: Executing]" in line:
                continue
            if "search_academic_literature" in line and "</span>" in line:
                continue
            kept.append(line)
        text = "\n".join(kept)

        # 2) 工具结果 JSON：有 results，且带 query 或 _mcp_cite_id 字段
        decoder = _json.JSONDecoder()
        out = []
        i = 0
        while i < len(text):
            if text[i] == "{":
                try:
                    obj, end = decoder.raw_decode(text[i:])
                except (ValueError, _json.JSONDecodeError):
                    out.append(text[i])
                    i += 1
                    continue
                results = obj.get("results") if isinstance(obj, dict) else None
                looks_like_tool_result = isinstance(results, list) and any(
                    isinstance(it, dict)
                    and ("_mcp_cite_id" in it or "source_dbs" in it
                         or "confidence" in it)
                    for it in results)
                if isinstance(obj, dict) and looks_like_tool_result:
                    i += end
                    continue
            out.append(text[i])
            i += 1
        text = "".join(out)

        # 3) JSON 被包在围栏里时，删除后留下的空围栏（按块配对删除，见该函数说明）
        text = _drop_empty_code_fences(text)
        return text.strip()

    @staticmethod
    def format_chat_text(text, index, expanded_indices, user_toggled_thinks):
        tm = ThemeManager()
        accent_color = tm.color('accent')
        bg_color = tm.color('bg_input')
        border_color = tm.color('border')
        text_muted = tm.color('text_muted')

        think_contents = []
        mcp_contents = []
        is_closed = True

        # 统一规范化：把各家 provider 的思考/工具过程写法折叠成 <think> /
        # <mcp_process>，供下方的配对抽取使用。实现见 src/core/think_tags.py
        # （唯一事实来源），此处不再自建正则。
        text = normalize_think_tags(text)

        # 工具过程块必须在定位 [FINAL_ANSWER] **之前**整体摘除：
        # marker 可能正好落在 <mcp_process> 块中间。若先按 marker 切片，
        # 块会被切成半截，残留的 </span></b> 等 HTML 会当正文渲染出来
        # （典型症状：气泡里出现 "[Status: Executing] Args..." 原文）。
        def _consume_mcp(match):
            mcp_contents.append(match.group(1).strip())
            return ""

        text, _closed_mcp_count = re.subn(
            r'<mcp_process>(.*?)</mcp_process>', _consume_mcp, text,
            flags=re.DOTALL | re.IGNORECASE)
        text, open_mcp_count = re.subn(
            r'<mcp_process>(.*)$', _consume_mcp, text,
            flags=re.DOTALL | re.IGNORECASE)
        had_open_mcp = bool(open_mcp_count)
        if had_open_mcp:
            is_closed = False

        # [FINAL_ANSWER] 的位置必须在规范化之后重算：规范化会改变其前缀长度
        # （如角括号写法会多出字符），沿用规范化前的偏移切片会让标记前后的
        # 内容错位，从而把思考链残留在正文。
        final_answer_match = re.search(r'\[FINAL_ANSWER\]\s*', text, flags=re.IGNORECASE)

        if final_answer_match:
            raw_hidden = text[:final_answer_match.start()]
            main_text = text[final_answer_match.end():].strip()
            is_closed = not had_open_mcp

            # 提取已闭合的所有标签内容
            for t_match in re.finditer(r'<think>(.*?)</think>', raw_hidden, flags=re.DOTALL | re.IGNORECASE):
                think_contents.append(t_match.group(1).strip())
        else:
            def think_repl(match):
                think_contents.append(match.group(1).strip())
                return ""

            main_text = re.sub(r'<think>(.*?)</think>', think_repl, text, flags=re.DOTALL | re.IGNORECASE)

            unclosed_think = re.search(r'<think>(.*)$', main_text, flags=re.DOTALL | re.IGNORECASE)
            if unclosed_think:
                think_contents.append(unclosed_think.group(1).strip())
                main_text = main_text[:unclosed_think.start()].strip()
                is_closed = False

        # 兜底：工具块被上层切半、或模型把工具结果 JSON 抄进正文时，正文里
        # 仍可能残留 "[Status: Executing] Args..." 片段和 {"results": ...}。
        main_text = TextFormatter._strip_leaked_tool_output(main_text)

        def render_hidden(raw: str) -> str:
            """把一段思考/工具过程文本转成面板内可安全渲染的 HTML。

            模型输出必须先转义再套强调标签：思考文本里出现裸 ``<div>`` /
            ``</div>`` 时会破坏面板自身的 ``<div>`` 配对，导致
            :meth:`split_overflow_blocks` 认不出这个 ``data-navis-think``
            容器，整段思考就退化成普通文本块落进**正文区**
            （症状即"思考内容跑到正文里"）。
            """
            safe = _html_escape(raw).replace('\n', '<br>')
            safe = re.sub(r'\*\*(.*?)\*\*', r'<b>\1</b>', safe)
            return re.sub(r'\*(.*?)\*', r'<i>\1</i>', safe)

        hidden_blocks = []
        if think_contents:
            hidden_blocks.append("<b>🧠 AI Reasoning:</b><br>"
                                 + "<br><br>".join(render_hidden(c) for c in think_contents if c))
        if mcp_contents:
            # 老消息里可能还带着 "[Status: Executing] Args: {...}"；面板只保留
            # 人类可读的步骤，不再展示原始参数 JSON。
            cleaned_steps = []
            for content in mcp_contents:
                step = re.sub(r"\[Status:\s*Executing\]\s*Args:.*", "", content or "",
                              flags=re.IGNORECASE | re.DOTALL).strip()
                if step:
                    cleaned_steps.append(step)
            steps_html = "<br>".join(render_hidden(c) for c in cleaned_steps)
            if think_contents:
                hidden_blocks.append("<b>🔎 Research Process:</b><br>" + steps_html)
            else:
                hidden_blocks.append(steps_html)

        hidden_content = "<br><br>".join(hidden_blocks)
        final_html = ""

        if hidden_content or not is_closed:
            if index in user_toggled_thinks:
                is_expanded = index in expanded_indices
            else:
                # 默认展开：思考链作为独立的折叠区域呈现，但默认态为"展开"，
                # 内容随流式实时可见。高度由 chat_bubble 的独立滚动块限制
                # （_THINK_MAX_HEIGHT），超出后由该块自身的纵向滚动条承担，
                # 因此不需要靠默认收起来控制篇幅。用户手动收起后（index 进入
                # user_toggled_thinks）才沿用其选择。
                is_expanded = True
            logger.debug("Think panel state: index=%s expanded=%s closed=%s user_toggled=%s",
                         index, is_expanded, is_closed, index in user_toggled_thinks)

            action = "collapse" if is_expanded else "expand"
            icon_name = "chevron-down" if is_expanded else "chevron-right"
            icon_uri = _icon_uri(icon_name)
            icon_html = (f"<img src='{icon_uri}' width='14' height='14' "
                         f"style='vertical-align: middle;' />") if icon_uri else ""

            # 根据内容智能显示折叠面板标题
            if mcp_contents and not think_contents:
                status_title = "Research Process" if is_closed else "Researching..."
            elif mcp_contents and think_contents:
                status_title = "Reasoning & Research" if is_closed else "AI is Analyzing & Working..."
            else:
                status_title = "AI Reasoning" if is_closed else "AI is thinking..."

            link = f"<a href='think://{action}?index={index}' style='color:{accent_color}; text-decoration:none;'><nobr>{icon_html} <b>{status_title}</b></nobr></a>"

            # THINK_PANEL_ATTR 标记：供 UI 层拆分块（split_overflow_blocks）与
            # 复制/导出剔除（strip_think_panels）共同识别，Qt 渲染时忽略未知属性。
            if not is_expanded:
                final_html += (f"<div {THINK_PANEL_ATTR}='1' style='background:{bg_color}; border-left: 3px solid {border_color}; "
                               f"padding: 8px 12px; margin: 10px 0; border-radius: 4px; font-size: 13px;'>{link}</div>")
            else:
                suffix = "" if is_closed else f" <span style='color:{accent_color};'><i>...</i></span>"
                # 严禁在 data-navis-think 外层 div 内嵌套子 div：QTextBrowser 的
                # RichText 盒模型遇到子 div 会截断外层 background，导致渲染成两个
                # 断开的灰框。用行内 span + 单次 <br> 保持单盒连续背景。
                final_html += (
                    f"<div {THINK_PANEL_ATTR}='1' style='background:{bg_color}; border-left: 3px solid {accent_color}; padding: 8px 12px; "
                    f"margin: 10px 0; border-radius: 4px; font-size: 13px; color: {text_muted};'>"
                    f"{link}<br><span style='color:{text_muted};'>{hidden_content}{suffix}</span></div>")

        if main_text:
            main_text = re.sub(r'\[FINAL_ANSWER\]\s*', '', main_text, flags=re.IGNORECASE)
            main_text = re.sub(r'\[\s*FOLLOW[_-]?\s*UPS?\s*\]\s*', '', main_text, flags=re.IGNORECASE)
            # 兜底清除孤立的推理/Harmony 协议标记：它们不承载正文，若上游
            # 传入了不配对的开闭标签，会以裸标记形式残留在正文里。
            main_text = THINK_NOISE_RE.sub('', main_text)

            main_text = re.sub(r'<br\s*/?>', '\n', main_text, flags=re.IGNORECASE)

            rendered_main_html = TextFormatter.markdown_to_html(main_text)
            final_html += f"\n\n{rendered_main_html}"

        # 折叠面板标题（🧠 Reasoning / 🛠️ Tool Execution）等旁路 HTML 不经过
        # markdown_to_html，统一在此补一次强调字重；正文已处理过，是幂等的 no-op。
        return TextFormatter.apply_emphasis_weight(final_html)

    # ------------------------------------------------------------------
    # 残缺表格还原：分隔行漏写竖线 / 多行被压成一行
    # ------------------------------------------------------------------
    #: 表格分隔行：整行仅由竖线 / 连字符 / 冒号 / 空格组成，且至少含一个连字符。
    #: 允许模型漏写首尾竖线（如 ``---``、``--- | :---``），与 python-markdown
    #: tables 扩展对分隔行的字符集校验（``set ⊆ '|:- '``）保持一致的宽松度。
    _TABLE_DELIM_LINE_RE = re.compile(r'^[\s|:-]*-[\s|:-]*$')

    @staticmethod
    def _split_table_cells(line: str) -> list:
        """按未转义竖线切分一行表格，返回去掉首尾边框竖线后的单元格列表。

        取值方式对齐 python-markdown 的 ``TableProcessor._split_row``（忽略
        ``\\|`` 转义）；代码跨度内的竖线属罕见边界情况，这里不做处理。
        """
        text = line.strip()
        if text.startswith('|'):
            text = text[1:]
        if text.endswith('|') and not text.endswith(r'\|'):
            text = text[:-1]
        if not text:
            return []
        return [cell.strip() for cell in re.split(r'(?<!\\)\|', text)]

    @classmethod
    def _is_table_delimiter(cls, line: str) -> bool:
        """该行是否是 Markdown 表格分隔行（允许漏写首尾竖线）。

        纯 ``---`` 也命中，因此调用方必须限定在"上一行确为表头"的上下文里用。
        """
        stripped = line.strip()
        return bool(stripped) and bool(cls._TABLE_DELIM_LINE_RE.match(stripped))

    @staticmethod
    def _build_table_delimiter(columns: int) -> str:
        """按列数生成标准分隔行 ``| --- | --- |``（列数至少为 1）。"""
        return '|' + '|'.join([' --- '] * max(1, int(columns))) + '|'

    @classmethod
    def _repair_broken_tables(cls, text: str) -> str:
        """把模型输出的残缺表格还原为 python-markdown 可解析的标准表格。

        处理两类常见残缺（都会让 tables 扩展整体放弃解析、表格退化成"竖线原样
        显示"的纯文本）：

        1. **分隔行漏写竖线**：``|属性|内容|`` 之后跟 ``---``。``---`` 会被当成
           setext 下划线，把表头变成 ``<h2>``；这里按表头列数重建分隔行。
        2. **多行被压成一行**：``|A1|B1|A2|B2|``，单元格总数是表头列数的整数倍。
           扩展只认表头列数，会把后半段数据静默丢弃；这里按列数重新切分成多行。

        只在"上一行确为多列表头（至少 2 个竖线）、下一行确为分隔行"时触发，
        其余情况一律原样返回，绝不把普通含竖线的文本误判成表格。
        """
        lines = text.split('\n')
        result = []
        i, total = 0, len(lines)
        while i < total:
            header = lines[i]
            result.append(header)
            # 表头须"有边框"（首或尾为竖线）且至少 2 个竖线：把"普通含竖线的
            # 句子 + 一行 ---"这类误判挡在外面（无边框的规范表格本就解析正常，
            # 无需在此修复）。
            stripped_header = header.strip()
            bordered = (stripped_header.startswith('|')
                        or stripped_header.endswith('|'))
            columns = (len(cls._split_table_cells(header))
                       if bordered and header.count('|') >= 2 else 0)
            if (columns >= 2 and i + 1 < total
                    and cls._is_table_delimiter(lines[i + 1])):
                result.append(cls._build_table_delimiter(columns))
                i += 2
                while (i < total and lines[i].strip() and '|' in lines[i]
                       and not cls._is_table_delimiter(lines[i])):
                    cells = cls._split_table_cells(lines[i])
                    if len(cells) > columns and len(cells) % columns == 0:
                        for start in range(0, len(cells), columns):
                            chunk = cells[start:start + columns]
                            result.append('| ' + ' | '.join(chunk) + ' |')
                    else:
                        result.append(lines[i])
                    i += 1
                continue
            i += 1
        return '\n'.join(result)

    @staticmethod
    def _repair_glued_horizontal_rules(text: str) -> str:
        """修复被压成一行的水平分割线（``正文 --- 正文`` → 独立成块）。

        逐行处理并跳过含竖线的行：表格分隔行 ``| --- | --- |`` 同样满足
        "空白 + 连字符 + 空白"，若一并拆开会把整张表退化成纯文本。
        """
        lines = text.split('\n')
        for idx, line in enumerate(lines):
            if '|' in line:
                continue
            lines[idx] = re.sub(r'(?<=\S)\s+(--+)\s+(?=\S)', r'\n\n\1\n\n', line)
        return '\n'.join(lines)

    # ------------------------------------------------------------------
    # 压平列表还原：列表标记挤进正文一行 / 列表块前缺空行
    # ------------------------------------------------------------------
    #: 顶层列表项标记（允许至多 3 空格缩进）：``- `` / ``* `` / ``+ `` / ``1. ``。
    #: 宽松度对齐 python-markdown 的列表处理器（``[ ]{0,3}`` 前缀 + 标记后至少
    #: 一个空白），否则本可解析的列表项会被漏掉。
    _LIST_ITEM_RE = re.compile(r'^[ \t]{0,3}([-*+]|\d{1,3}\.)[ \t]+(?=\S)')

    #: 被压进正文一行的列表标记：紧跟在句末标点（中英文）之后，
    #: 形如 ``这一步。 - 证据：…`` / ``…弯曲[1]；- PKS4 是…``。
    #: 判据取"标记前一个字符是句末标点"而非"标记前是空格"：正文里的连字符与
    #: 减号（``A - B``、``3 - 2``）及破折号（``——``，后随字符非空白）前面都不是
    #: 句末标点，因此不会被误判。
    _GLUED_LIST_MARKER_RE = re.compile(
        r'(?<=[。；！？：.;!?])[ \t]*([-*+]|\d{1,3}\.)(?=[ \t]+\S)')

    @classmethod
    def _repair_glued_lists(cls, text: str) -> str:
        """把被压平的列表还原为 python-markdown 能解析的形态。

        模型输出的压缩文本里有两类压平，都会让列表标记 ``- `` / ``1. `` 原样显示
        成正文（症状即"整段读起来像用横线分隔的句子，而不是列表"）：

        1. **整段列表挤在一行**：``这一步。 - 证据：…； - 结论：…``。整行不含换行，
           python-markdown 连块边界都看不见，只会当成一个普通段落；
        2. **列表紧跟正文、中间没有空行**：``这一步。\\n- 证据：…``。python-markdown
           （含 ``sane_lists``）要求列表块与上一段之间有空行，否则标记连同缩进一起
           被并入段落。

        对应两步，顺序固定：

        * **步骤 1 拆行**：把紧贴句末标点的列表标记拆到独立行；
        * **步骤 2 补空行**：给紧跟在正文行之后的顶层列表块补一个空行。

        两步都不触碰代码围栏内容，也只在上述两种形态下触发：触发点由
        :attr:`_GLUED_LIST_MARKER_RE`（标记前必须是句末标点）与
        :attr:`_LIST_ITEM_RE`（标记必须独占行首）共同界定，因此不会误伤正文里的
        连字符、减号、破折号或表格行。
        """
        if not text:
            return text

        result = []
        in_list = False     # 当前行是否处于顶层列表块内
        in_fence = False    # 是否位于 ``` 代码围栏内
        splits = 0

        def _push(piece):
            nonlocal in_list
            if not piece.strip():
                in_list = False
            elif cls._LIST_ITEM_RE.match(piece):
                # 列表块与上一段之间必须是空行，否则标记会被并入段落
                if not in_list and result and result[-1].strip():
                    result.append('')
                in_list = True
            elif piece[:1] in (' ', '\t'):
                pass        # 列表项的续行/嵌套内容：保持在该列表块内
            else:
                in_list = False
            result.append(piece)

        for line in text.split('\n'):
            if line.lstrip().startswith('```'):
                # 围栏开/闭行本身不属于正文，其内部一律原样保留
                in_fence = not in_fence
                in_list = False
                result.append(line)
                continue
            if in_fence:
                result.append(line)
                continue

            # 步骤 1：一行里可能挤着多个列表项，拆分后逐段重新判定块归属
            split_line, hits = cls._GLUED_LIST_MARKER_RE.subn(r'\n\1', line)
            splits += hits
            for piece in split_line.split('\n'):
                _push(piece)

        if splits:
            logger.debug("Repaired glued list markers: split %d marker(s) onto their own line.", splits)
        return '\n'.join(result)

    _FENCE_OPEN_RE = re.compile(r'^([ \t]*)(`{3,}|~{3,})([^\n]*)$')

    @classmethod
    def _extract_and_normalize_fences(cls, text: str):
        """规范化并暂存所有围栏代码块（含列表项下的缩进围栏）。

        解决两类常见渲染失败：
        1. ``python-markdown`` 的 ``fenced_code`` 扩展要求围栏位于第 0 列，
           列表项下缩进的 ``   ```bash ... ``` `` 会被整体忽略，导致围栏裸露、
           其中的 ``# 注释`` 被当成一级标题渲染；
        2. 后续的标题 / 表格 / 分割线 / LaTeX / 化学式救砖正则若扫进代码块，
           会破坏代码中的 ``#``、``|``、``$VAR``、``---`` 等语法。

        返回 ``(replaced_text, blocks)``，其中每个围栏块已被去缩进到第 0 列
        并替换为不含任何 Markdown/化学式/LaTeX 特征的占位符。
        """
        if not text or ("```" not in text and "~~~" not in text):
            return text, []

        def _strip_indent(line: str, max_cols: int) -> str:
            if max_cols <= 0:
                return line
            cols = 0
            idx = 0
            n = len(line)
            while idx < n and cols < max_cols:
                ch = line[idx]
                if ch == " ":
                    cols += 1
                    idx += 1
                elif ch == "\t":
                    step = 4 - (cols % 4)
                    if cols + step > max_cols:
                        idx += 1
                        break
                    cols += step
                    idx += 1
                else:
                    break
            return line[idx:]

        def _indent_cols(prefix: str) -> int:
            cols = 0
            for ch in prefix:
                cols += (4 - (cols % 4)) if ch == "\t" else 1
            return cols

        lines = text.split("\n")
        out_lines = []
        blocks = []
        i = 0
        n = len(lines)
        while i < n:
            m = cls._FENCE_OPEN_RE.match(lines[i])
            if m:
                indent_str, fence_seq, info = m.group(1), m.group(2), m.group(3)
                fence_char = fence_seq[0]
                fence_len = len(fence_seq)
                # CommonMark: 反引号围栏的 info string 不能再包含反引号（排除行内 ```code```）
                if fence_char == "`" and "`" in info:
                    out_lines.append(lines[i])
                    i += 1
                    continue

                indent_cols = _indent_cols(indent_str)
                close_re = re.compile(
                    rf'^[ \t]*{re.escape(fence_char)}{{{fence_len},}}[ \t]*$'
                )
                body = [f"{fence_seq}{info}"]
                j = i + 1
                closed = False
                while j < n:
                    if close_re.match(lines[j]):
                        body.append(fence_seq)
                        j += 1
                        closed = True
                        break
                    body.append(_strip_indent(lines[j], indent_cols))
                    j += 1

                if not closed:
                    # 流式未闭合围栏：补临时闭合标记，保证代码形态稳定且不漏出 # 标题
                    body.append(fence_seq)

                token = f"\x00NAVISFENCEBLOCK{len(blocks)}\x00"
                blocks.append((token, "\n".join(body)))
                # 前后确保空行，使 python-markdown 始终将其识别为独立块级围栏
                if out_lines and out_lines[-1].strip():
                    out_lines.append("")
                out_lines.append(token)
                if j < n and lines[j].strip():
                    out_lines.append("")
                i = j
                continue

            out_lines.append(lines[i])
            i += 1

        if not blocks:
            return text, []
        return "\n".join(out_lines), blocks

    @staticmethod
    def markdown_to_html(text, theme_key=None, base_font_px=None,
                         space_before=None, space_after=None):
        """Markdown → Qt 富文本 HTML。

        :param theme_key: 显式指定取色主题（如 PDF 导出固定 "light"）；
                          None 时跟随 ThemeManager 当前主题。主题色以
                          HTML 内联样式固化进文档，调用方（气泡层）需在
                          theme_changed 时重渲染以刷新内联主题色。
        :param base_font_px: 正文字号（逻辑像素），缺省取排版参数的默认值。
        :param space_before: 正文段前距，缺省取排版参数的默认值。
        :param space_after: 正文段后距，缺省取排版参数的默认值。

        后三个参数用于：
        * **标题层级**（H1–H6）的字号与段距——由
          :func:`~src.core.chat_typography.heading_metrics` 自动派生；
        * ``space_before`` / ``space_after`` **显式传入时**，还会注入正文
          ``<p>`` 的段前/段后距（不传则不动 ``<p>``，沿用 Qt 默认段距）。

        因此 PDF 导出、渲染预览等"不传参"的消费方输出完全不变（标题推导结果
        即历史硬编码外观），只有气泡这条会传参的链路才带上正文段距。
        """
        # 幂等前提：先清掉上一次渲染注入的主题样式，再重新注入当前主题的样式。
        # 入参既可能是原始 Markdown，也可能是已渲染过的 HTML（气泡重渲染路径）。
        processed_text = TextFormatter._reset_injected_styles(text)

        # 先抽取并规范化围栏代码块（含列表下缩进围栏），避免被下方救砖正则、
        # LaTeX / 化学式替换破坏，并确保 python-markdown 正确解析为 <pre><code>。
        processed_text, _fence_blocks = TextFormatter._extract_and_normalize_fences(processed_text)

        # ================= 救砖：修复丢失换行符的极度压缩 Markdown =================
        # 0. 先把残缺表格还原成标准 Markdown 表格。表格一旦残缺（分隔行漏写竖线、
        #    多行被压成一行），python-markdown 的 tables 扩展会整体放弃解析，表格
        #    退化成"竖线原样显示"的纯文本；这一步必须先于其它救砖规则执行。
        processed_text = TextFormatter._repair_broken_tables(processed_text)
        # 1. 修复连成一行的水平分割线。逐行处理并跳过含竖线的行：表格分隔行
        #    "| --- | --- |" 同样命中"空白 + 连字符 + 空白"，旧实现会把它拆成
        #    "|"、"<hr>"，从而破坏整张表——这正是表格渲染异常的根因。
        processed_text = TextFormatter._repair_glued_horizontal_rules(processed_text)
        # 1.5 修复被压平的列表：列表标记挤进正文一行，或列表块前缺空行。
        #     两者都会让列表标记原样显示成正文（见 _repair_glued_lists）。
        processed_text = TextFormatter._repair_glued_lists(processed_text)
        # 2. 修复紧贴文本的标题，以及跟在表格后面的标题
        processed_text = re.sub(r'(\|\s*)(#{1,6}\s+)', r'\1\n\n\2', processed_text)
        processed_text = re.sub(r'(?<=\S)\s+(#{1,6}\s+)', r'\n\n\1', processed_text)
        processed_text = re.sub(r'([^\n])\n(#{1,6}\s+)', r'\1\n\n\2', processed_text)
        # 3. 修复标题和表格完全粘在一行的情况
        processed_text = re.sub(r'(#{1,6}\s+[^|\n]+?)\s+(\|)', r'\1\n\n\2', processed_text)
        # 4. 修复表格缺空行导致的解析失败 (紧贴文本的表格前加强制换行)
        processed_text = re.sub(r'([^\n])\n(\s*\|.*\|)\s*\n(\s*\|[-:| ]+\|)', r'\1\n\n\2\n\3', processed_text)
        # 5. 修复表格内部被压扁成单行的情况
        processed_text = processed_text.replace('| |-', '|\n|-')
        processed_text = re.sub(r'(\|\s*\[\d+\]\s*\|)\s*(?=\|)', r'\1\n', processed_text)
        # =========================================================================

        processed_text = TextFormatter._render_simple_latex(processed_text)
        processed_text = TextFormatter._render_chemistry(processed_text)

        # 还原规范化后的围栏代码块，再交给 python-markdown 解析
        for token, block_md in _fence_blocks:
            processed_text = processed_text.replace(token, block_md)

        html = markdown.markdown(processed_text, extensions=['extra', 'nl2br', 'sane_lists', 'tables'])

        # 强调字重：把 <b>/<strong> 换成显式强调样式的 <span>，避免 Qt 一律用
        # Bold(700) 造成的"中英文粗体都过重"（见 emphasis_font_weight）。
        _emph_weight = emphasis_font_weight()
        _emph_family = emphasis_font_family() if _emph_weight else ""
        # 无中间字重时退回 Qt 原生 bold，保持"强调仍是强调"。
        _emph_css = f"font-weight:{_emph_weight}; " if _emph_weight else ""
        # 平台把中间字重登记为独立族名时（Qt on Windows），族名也要一起下发，
        # 否则标题/表头/链接仍会落回最近的原生 Bold。
        _emph_family_decl = f"font-family:{_emph_family}; " if _emph_family else ""
        _emph_css += _emph_family_decl
        _emph_value = _emph_weight or 'bold'
        html = TextFormatter.apply_emphasis_weight(html)

        # ================= 代码视觉区分（对齐主流商业聊天软件惯例） =================
        # QTextBrowser 无原生代码样式：为块级 <pre><code> 与行内 <code> 注入
        # 主题化底色/边框/等宽字体（深浅色主题各自适配），使代码与正文明显
        # 区分。所有颜色（含文字色）按主题显式注入——HTML 内联样式会随文档
        # 固化，主题切换后由气泡层重渲染整体重建，避免"深底配深字"失效对比。
        # Qt 富文本不支持 border-radius 与行内 padding，无效属性会被静默忽略。
        _tm = ThemeManager()
        _mono_css = mono_font_family_css()
        _code_bg = _tm.color('code_bg', theme_key)
        _code_fg = _tm.color('code_fg', theme_key)
        _code_border = _tm.color('code_border', theme_key)
        _inline_bg = _tm.color('inline_code_bg', theme_key)
        # 块级代码：底色/边框挂在 <pre>，内部 <code> 置透明，避免双层底色叠加
        _pre_style = (f"background-color:{_code_bg}; border:1px solid {_code_border}; "
                      f"padding:8px 12px; margin:8px 0; border-radius:4px; "
                      f"font-family:{_mono_css}; color:{_code_fg};")
        _block_code_style = (f"font-family:{_mono_css}; color:{_code_fg}; "
                             f"background-color:transparent;")
        # 行内代码：主题灰底 + 等宽 + 显式文字色
        _code_style = (f"background-color:{_inline_bg}; font-family:{_mono_css}; "
                       f"color:{_code_fg};")

        # 1) 围栏代码块：<pre><code ...>（含无语言标注的裸 <code>）。
        #    块内 code 一并注入 style，行内规则凭 style= 前瞻跳过，避免重复命中。
        html = re.sub(r'<pre><code([^>]*)>',
                      lambda m: (f'<pre style="{_pre_style}">'
                                 f'<code{m.group(1)} style="{_block_code_style}">'),
                      html)
        # 2) 行内代码：剩余不带 style 的 <code>（至此仅剩正文行内形式）
        html = re.sub(r'<code(?![^>]*style=)', f'<code style="{_code_style}"', html)

        # 3) 标题层级：显式主题正文色 + 递减字号；h1/h2 加下边框增强分区感。
        #    不依赖文档默认色渲染，保证深浅主题与任意容器底色下对比稳定。
        #    font-weight 亦显式下发：标题的粗体默认来自 Qt 内置样式表，内联声明
        #    优先级更高（与上面的 font-size 同理），可压掉过重的 Bold(700)。
        _text_main = _tm.color('text_main', theme_key)
        _border = _tm.color('border', theme_key)
        # 各级标题的字号 / 段前距 / 段后距**由正文字参自动派生**（见
        # chat_typography.HEADING_OFFSETS）：面板只有 5 个正文字参，标题不需要
        # 单独的控件，但"H1 > H2 > … > 正文"的层级关系在任何设置下都成立。
        _scale = clamp_font_size(base_font_px) / _BASE_FONT_PX
        _h_underline_pad = max(1, int(round(4 * _scale)))
        for _lvl in (1, 2, 3, 4, 5, 6):
            _px, _mt, _mb = heading_metrics(_lvl, base_font_px, space_before, space_after)
            _h_style = (f"color:{_text_main}; font-size:{_px}px; {_emph_css}"
                        f"margin-top:{_mt}px; margin-bottom:{_mb}px;")
            if _lvl <= 2:
                _h_style += (f" border-bottom:1px solid {_border}; "
                             f"padding-bottom:{_h_underline_pad}px;")
            html = html.replace(f'<h{_lvl}>', f'<h{_lvl} style="{_h_style}">')

        # 4) 引用块：主题色左边条 + 弱化文字色（Qt 忽略不支持的属性，无害）
        html = html.replace(
            '<blockquote>',
            f'<blockquote style="border-left:3px solid {_border}; '
            f'padding-left:10px; margin:8px 0; '
            f'color:{_tm.color("text_muted", theme_key)};">')

        # 5) 水平分割线：显式主题边框色（默认黑线在深色主题下几乎不可见）
        _hr_html = f'<hr style="border:none; border-top:1px solid {_border}; margin:10px 0;" />'
        html = re.sub(r'<hr\s*/?>', lambda m: _hr_html, html)

        # 6) 表格：边框 / 表头底纹 / 单元格文字色全部显式注入。此前表头底纹与
        #    边框在气泡层（chat_bubble.set_content）二次替换，导致其它消费者
        #    （如 PDF 导出）拿不到主题化表格，且单元格文字色依赖容器调色板——
        #    深浅模式与固定浅色导出混用时会出现"文字与底色同色"。统一在此处理，
        #    theme_key 决定配色，任何调用方的结果一致。
        #    python-markdown 的 tables 扩展会为对齐生成 <th style="text-align:...">，
        #    直接再挂一个 style= 会产生重复属性（Qt 取首个，后者失效），故用
        #    正则与既有 style 合并；无 style 的标签直接新建。
        _is_dark_theme = (theme_key if theme_key in _tm.themes
                          else _tm.current_theme) == 'dark'
        _th_bg = (_rgba(_tm.color('bg_input', theme_key), 0.5) if _is_dark_theme
                  else _rgba(_border, 0.12))
        _cell_border = f"1px solid {_border}"

        def _merge_style(tag: str, extra: str):
            def _repl(match):
                existing = (match.group(1) or "").strip().rstrip(";")
                merged = f"{existing}; {extra}" if existing else extra
                return f'<{tag} style="{merged}">'
            return _repl

        # 正文段落段距。必须走**内联 margin**，不能事后用 QTextBlockFormat 补：
        # Qt 对 <p> 有内置默认段距（实测上下各 12px），解析出的块格式里读到的就是
        # 这个 12px，"取较大值"式的补丁只能抬高、无法压低——用户把段距调到 12px
        # 以下时会发现"怎么改都没反应"。内联样式优先级最高，上下都能生效，且
        # 表格 / 引用 / 列表等自带版式的元素各保留自己的 margin，互不干扰。
        # 只在调用方**显式传入**段距时注入：PDF 导出、文本查看器等不传参的消费方
        # 输出保持原样（继续沿用 Qt 默认段距）。
        if space_before is not None or space_after is not None:
            _sb_param = _TYPO_PARAMS["space_before"]
            _sa_param = _TYPO_PARAMS["space_after"]
            _sb = clamp(_sb_param,
                        _sb_param.default if space_before is None else space_before)
            _sa = clamp(_sa_param,
                        _sa_param.default if space_after is None else space_after)
            html = re.sub(
                r'<p(?:\s+style="([^"]*)")?\s*>',
                _merge_style('p', f"margin-top:{_sb:g}px; margin-bottom:{_sa:g}px;"),
                html)

        html = re.sub(r'<th(?:\s+style="([^"]*)")?\s*>',
                      _merge_style('th', f"color:{_text_main}; background-color:{_th_bg}; "
                                         f"font-weight:{_emph_value}; {_emph_family_decl}"
                                         f"border:{_cell_border}; "
                                         f"padding:6px 10px; vertical-align:top;"), html)
        html = re.sub(r'<td(?:\s+style="([^"]*)")?\s*>',
                      _merge_style('td', f"color:{_text_main}; border:{_cell_border}; "
                                         f"padding:6px 10px; vertical-align:top;"), html)
        html = html.replace(
            '<table>',
            f'<table border="1" cellspacing="0" cellpadding="8" style="'
            f'border-collapse:collapse; border-color:{_border}; margin:10px 0; '
            f'width:100%; table-layout:fixed;">')

        # 7) 列表：显式主题文字色 + 缩进/间距（Qt 对 ul/ol 的默认缩进偏小，
        #    嵌套列表与正文几乎无区分度）。保留既有属性（如 <ol start="3">），
        #    仅追加样式——渲染前已由 _reset_injected_styles 清掉旧 style，
        #    不会产生重复属性。
        html = re.sub(
            r'<(ul|ol)([^>]*)>',
            lambda m: (f'<{m.group(1)}{m.group(2)} style="-qt-list-indent:1; '
                       f'color:{_text_main}; margin-top:4px; margin-bottom:8px;">'),
            html)
        html = re.sub(r'<li(?:\s+style="([^"]*)")?\s*>',
                      _merge_style('li', f"color:{_text_main}; margin-bottom:2px;"), html)
        # =========================================================================

        # skip 保护：a/pre/code/img 维持"整元素"保护（元素内文本不再重复建链）；
        # 末位追加"任意单个标签"兜底 <[^>]+>——保护所有标签的属性值（如本函数
        # 注入的 style="color:#e0e0e0"），否则科学 ID 链接器会在 (?si) 不区分
        # 大小写下把形如 UniProt 登录号（[A-NR-Z][0-9][A-Z][A-Z0-9]{2}[0-9]）
        # 的十六进制色值 e0e0e0/f6f7f8/e1e4e8 误判为蛋白 ID，向属性内注入
        # <a> 导致标签被截断、样式内容漏成正文。alternation 按序匹配，前四
        # 个整元素规则优先命中，文本节点（标签之间）仍正常扫描建链。
        skip_pattern = (r'(?si)(<a\b[^>]*>.*?</a>|<pre\b[^>]*>.*?</pre>|<code\b[^>]*>.*?</code>'
                        r'|<img\b[^>]*>|<[^>]+>)')

        url_pattern = skip_pattern + r'|(?<![="\'/])\b((?:https?|ftp|file)://[^\s<>\)\]"\'，。？！；：“”‘’\n]+(?<![.,?!;:：]))'

        def url_repl(match):
            if match.group(1): return match.group(1)  # 返回原样 (因被 Skip 保护)
            return f'<a href="{match.group(2)}">{match.group(2)}</a>'

        html = re.sub(url_pattern, url_repl, html)

        # 3. 匹配常见科研数据库/论文 ID 及其它标识，自动挂载官方解析链接
        #    行内引用标记 [n] 优先建链（置于首位）：链接化为内部 ref:// 协议，
        #    由气泡层渲染为"可悬停预览、可点开溯源"的参考文献入口（悬浮卡 /
        #    详情面板）。外观按超链接处理（主题强调色 + 下划线 + 手型光标），
        #    让用户一眼看出可点；写成带 style 的 <a>，通用链接色规则会跳过它，
        #    且后续标识符规则因 <a>...</a> 被 skip_pattern 保护而不会误伤编号。
        _cite_accent = _tm.color('accent', theme_key)
        # 行内引用：上标 + 主题色 + 下划线，但**不加底色**——浅色底块在深色主题
        # 里像一块蓝色补丁，连续两个引用（[21][8]）会连成一片，非常抢眼。
        _cite_style = (f"color:{_cite_accent}; text-decoration:underline; "
                       f"vertical-align:super; font-size:0.78em; line-height:0; "
                       f"font-weight:{_emph_value}; {_emph_family_decl}")
        # 工具回传的引用 token 可能被模型原样粘贴进正文（<a href="ref://cite?n=N">[N]</a>）。
        # 它的编号是工具的产出，外观却由模型决定（可能缺样式、被拆行）。这里先把 token
        # 还原成裸编号 [N]，下面"行内引用标记"规则再统一建链——引用锚点**只在一处生成**，
        # 因此两条来源（工具 token / 模型照抄的编号）渲染结果必然一致，也不会嵌套锚点。
        # 编号本身不被改写：这里只是取下已分配给它的数字。
        html = re.sub(
            r"<a\b[^>]*href=['\"]" + CITE_LINK_RE.pattern + r"['\"][^>]*>[^<]*</a>",
            lambda m: f"[{m.group(1)}]", html, flags=re.IGNORECASE)
        # 漏写 </a> 的残缺 token：只丢掉开标签、保留其可见文本（其中通常已带 [N]），
        # 避免跨元素匹配吞掉正文，也避免留下无法闭合的锚点。
        html = re.sub(
            r"<a\b[^>]*href=['\"]" + CITE_LINK_RE.pattern + r"['\"][^>]*>",
            "", html, flags=re.IGNORECASE)
        _cite_href_template = CITE_LINK_TEMPLATE.replace("{index}", "\\1")
        replacements = [
            # 正文行内引用标记：[1] / [12] / [101]（模板中的 \1 即 group(2)）
            (r'\[(\d{1,3})\]', f'<a href="{_cite_href_template}" '
                               f'style="{_cite_style}">[\\1]</a>'),
            # 棉花基因 ID（CottonGen feature 页；置于首位优先建链获得 skip 保护）。
            # 覆盖多套命名体系（[AD]=亚基因组，\d{2}=染色体号）：
            #   Ghir_[AD]xxGxxxx / Gxxxxx（4-5 位，可带 .x 版本号，TM-1 参考基因组）
            #   GH_[AD]xxGxxxx / GhChr[AD]xxGxxxx / Gh_[AD]xxGxxxx（4 位）
            #   Gh_[AD]xxGxxxxxx（6 位）/ Ghi_[AD]xxGxxxx / Gohir.[AD]xxGxxxxxx（6 位）
            # 注意：skip_pattern 前缀的 (?si) 对合并后正则全局生效，本条与
            # 其余标识符一致为不区分大小写匹配（链接文本保留原始大小写）。
            # 捕获组为整体 ID：skip 机制占用 group(1)，模板中的 \1 即 group(2)。
            (r'\b((?:Ghir_[AD]\d{2}G\d{4,5}|Gohir\.[AD]\d{2}G\d{6}'
             r'|GhChr[AD]\d{2}G\d{4}|GH_[AD]\d{2}G\d{4}'
             r'|Gh_[AD]\d{2}G\d{6}|Ghi?_[AD]\d{2}G\d{4})(?:\.\d+)?)\b',
             r'<a href="https://www.cottongen.org/feature/\1">\1</a>'),
            # DOI
            (r'\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)(?<![.,?!;:：])', r'<a href="https://doi.org/\1">\1</a>'),
            # TaxID
            (r'\b(?:taxid|taxonomy\s*id)\s*:?\s*(\d+)\b',
             r'<a href="https://www.ncbi.nlm.nih.gov/Taxonomy/Browser/wwwtax.cgi?id=\1">TaxID: \1</a>'),
            # BioProject
            (r'\b(PRJN[A-Z]\d+)\b', r'<a href="https://www.ncbi.nlm.nih.gov/bioproject/\1">\1</a>'),
            # NCBI Assembly (GCF / GCA)
            (r'\b(GC[FA]_\d{9}(?:\.\d+)?)\b', r'<a href="https://www.ncbi.nlm.nih.gov/datasets/genome/\1/">\1</a>'),
            # NCBI RefSeq / GenBank / Accessions
            (r'\b((?:NM|NP|NR|NC|NG|XM|XP|XR|WP|YP|AP)_\d{4,10}(?:\.\d+)?)\b',
             r'<a href="https://www.ncbi.nlm.nih.gov/search/all/?term=\1">\1</a>'),

            # AlphaFold 原始模型文件下载提取
            (r'\b(AF-[A-Z0-9]{6,10}-F\d+-model_v\d+\.(?:pdb|cif))\b',
             r'<a href="https://alphafold.ebi.ac.uk/files/\1" style="color: #10b981;">📥 \1</a>'),
            # AlphaFold 结构标识符
            (r'\b(AF-[A-Z0-9]{6,10}-F\d+)\b',
             r'<a href="https://alphafold.ebi.ac.uk/entry/\1">AlphaFold \1</a>'),

            # UniProt
            (r'\b([OPQ][0-9][A-Z0-9]{3}[0-9]|[A-NR-Z][0-9](?:[A-Z][A-Z0-9]{2}[0-9]){1,2})\b',
             r'<a href="https://www.uniprot.org/uniprotkb/\1/entry">\1</a>'),
            # Ensembl
            (r'\b(ENS[GTPER]\d{11})\b', r'<a href="https://www.ensembl.org/id/\1">\1</a>'),
            # E.C. 酶编号
            (r'\b(?:EC\s+|E\.C\.\s*)(\d+\.\d+\.\d+\.(?:\d+|-))\b',
             r'<a href="https://enzyme.expasy.org/EC/\1">EC \1</a>'),
            # PubChem CID
            (r'\b(?:CID|PubChem\s*CID)\s*:?\s*(\d+)\b',
             r'<a href="https://pubchem.ncbi.nlm.nih.gov/compound/\1">CID \1</a>'),
            # PDB 晶体结构
            (r'\bPDB\s*(?:ID\s*)?:?\s*([1-9][A-Z0-9]{3})\b', r'<a href="https://www.rcsb.org/structure/\1">PDB \1</a>'),
            # STRING DB 蛋白互作网络
            (r'\b(\d+\.ENSP\d{11})\b', r'<a href="https://string-db.org/network/\1">\1</a>'),

            # PubMed PMID (新增)
            (r'\b(?:PMID|PubMed\s*ID)\s*:?\s*(\d+)\b',
             r'<a href="https://pubmed.ncbi.nlm.nih.gov/\1/">PMID \1</a>'),

            # GBIF Taxon Key (分类单元唯一标识符)
            (r'\b(?:GBIF\s*Taxon\s*Key|GBIF\s*ID|TaxonKey)\s*:?\s*(\d+)\b',
             r'<a href="https://www.gbif.org/species/\1">GBIF Taxon \1</a>'),
            # GBIF 发生记录主页映射
            (r'(Global\s*Biodiversity\s*Information\s*Facility\s*\(GBIF\)\s*-\s*Occurrence\s*(?:Download|Records?))',
             r'<a href="https://www.gbif.org/occurrence/search">\1</a>'),

            # Gene Ontology (GO) 映射
            (r'\b(GO:\d{7})\b', r'<a href="https://www.ebi.ac.uk/QuickGO/term/\1">\1</a>'),

            (r'\b(K\d{5})\b', r'<a href="https://www.kegg.jp/entry/\1">KEGG \1</a>'),
            # KEGG Pathway Identifier mapping
            (r'\b([a-z]{2,4}\d{5})\b', r'<a href="https://www.kegg.jp/pathway/\1">KEGG Pathway \1</a>'),

            # InterPro (IPR) - 新增
            (r'\b(IPR\d{6})\b',
             r'<a href="https://www.ebi.ac.uk/interpro/entry/InterPro/\1/">\1</a>'),

            # ChEMBL Target ID 映射
            (r'\b(CHEMBL\d+)\b', r'<a href="https://www.ebi.ac.uk/chembl/target_report_card/\1">\1</a>'),

            # ChEBI ID 映射
            (r'\b(CHEBI:\d+)\b', r'<a href="https://www.ebi.ac.uk/chebi/searchId.do?chebiId=\1">\1</a>'),

            # 拟南芥 AGI 基因号（TAIR 官方检索）
            (r'\b(AT[1-5CM]G\d{5})\b',
             r'<a href="https://www.arabidopsis.org/results?mainType=general&amp;searchText=\1&amp;category=genes">\1</a>'),

            # JASPAR Motif ID (例如: MA0001.1)
            (r'\b(MA\d{4}\.\d+)\b', r'<a href="https://jaspar.elixir.no/matrix/\1/">JASPAR \1</a>'),

            # SNP / Variation ID (例如: rs1234567)
            (r'\b(rs\d+)\b', r'<a href="https://www.ensembl.org/Variation/Explore?v=\1">SNP \1</a>'),



        ]

        for pat, template in replacements:
            combined_pat = re.compile(skip_pattern + r'|' + pat)

            def get_replacer(tmpl):
                def replacer_func(match):
                    if match.group(1): return match.group(1)
                    return tmpl.replace(r'\1', match.group(2))

                return replacer_func

            html = combined_pat.sub(get_replacer(template), html)

        # 链接主题化：跟随主题 accent 色（原硬编码 #4daafc 在浅色主题下
        # 对比度不足）。负向前瞻跳过已自带 style 的专用链接（如 AlphaFold
        # 下载绿色、think/mermaid 面板），避免产生重复 style 属性导致
        # 专用样式被通用链接色覆盖。字重用强调字重：链接密度高（引用编号、
        # 数据库 ID），Bold(700) 会让行内链接比正文"跳"得过头。
        _accent = _tm.color('accent', theme_key)
        html = re.sub(
            r'<a(?![^>]*style=)(\s+href=)',
            lambda m: (f'<a style="color:{_accent}; text-decoration:none; '
                       f'font-weight:{_emph_value}; {_emph_family_decl}"{m.group(1)}'),
            html)
        # 超长无空格串插入零宽空格，给 QTextBrowser 制造换行机会。只对**非 CJK**
        # 串生效：中文本身可在任意字间断行，而这段注入会随复制一起带走
        # （粘贴出来变成"每​个​字​之​间​都​有​东西"），必须避免。
        parts = re.split(r'(<[^>]+>)', html)
        for i in range(0, len(parts), 2):
            if parts[i]:
                parts[i] = re.sub(
                    r'[^\s&;]{40,}',
                    lambda m: (m.group(0) if _CJK_CHAR_RE.search(m.group(0))
                               else '\u200b'.join(list(m.group(0)))),
                    parts[i]
                )
        html = ''.join(parts)

        # 注入全局字体栈（西文族优先、CJK 族回退）与正文文字色：
        # style 属性统一用双引号，避免族名内单引号截断属性导致声明失效；
        # 显式 color 让所有无独立样式的节点跟随 theme_key，避免正文与主题色
        # 节点不同源时出现反色。
        final_html = (f"<div style=\"font-family: {qt_font_family_css()}; "
                      f"color: {_text_main};\">{html}</div>")

        return final_html

    # ------------------------------------------------------------------
    # 块拆分：为表格 / 引用 / 代码块 / 思考链提供独立滚动容器
    # ------------------------------------------------------------------
    @classmethod
    def _matching_close_end(cls, html: str, start: int, tag: str) -> int:
        """返回 ``tag`` 元素配对的闭合标签之后的位置；找不到返回 -1。

        采用同名标签计数法：只统计同名的开/闭标签，忽略其它标签与自闭合
        标签。渲染管线的 HTML 由 python-markdown 生成，结构良好（代码块
        内的 ``<`` 已转义为实体），该计数法足够稳健。
        """
        depth = 1
        pos = start
        while True:
            m = _TAG_TOKEN_RE.search(html, pos)
            if not m:
                return -1
            pos = m.end()
            if m.group(2).lower() != tag:
                continue
            if m.group(1):  # 闭合标签
                depth -= 1
                if depth == 0:
                    return m.end()
            elif not m.group(0).endswith('/>'):
                depth += 1

    @classmethod
    def _strip_outer_wrapper(cls, html: str):
        """剥掉最外层样式 wrapper，返回 ``(inner_html, wrapper_open_tag)``。

        wrapper 由 :meth:`markdown_to_html` 注入（``<div style="font-family:
        ...; color: ...">``），它包住整篇文档；拆分块时必须先剥掉，否则
        首/末个文本片段会各自带着未配对的 ``<div>``。历史调用点会把「上一
        轮渲染结果」再次送进管线，此时旧 wrapper 已被
        :meth:`_reset_injected_styles` 降级为裸 ``<div>``，一并剥离。
        """
        wrapper = ""
        m = cls._WRAPPER_SIGN_RE.match(html)
        if m:
            close_start = html.rfind('</div>')
            if close_start > m.end():
                wrapper = m.group(0)
                html = html[m.end():close_start]

        stripped = True
        while stripped:
            stripped = False
            m2 = re.match(r'<div\s*>', html)
            if m2:
                end = cls._matching_close_end(html, m2.end(), 'div')
                if end > 0 and not html[end:].strip():
                    html = html[m2.end():end - len('</div>')]
                    stripped = True
        return html, wrapper

    @classmethod
    def split_overflow_blocks(cls, html: str):
        """把渲染后的正文 HTML 拆成若干可独立承载滚动条的块。

        返回 ``[(kind, html), ...]``，``kind`` 取值：

        * ``text``  —— 常规富文本（段落 / 标题 / 列表 / 行内代码 / 图片…）；
        * ``think`` —— 思考链折叠面板（带 ``data-navis-think`` 的顶层 div）；
        * ``table`` —— Markdown 表格；
        * ``quote`` —— Markdown 引用（``>``，**不含**文末参考文献区）；
        * ``code``  —— 围栏代码块。

        只拆``顶层``容器：嵌套在引用内的代码块仍归外层引用块管辖，避免
        同一段内容被套两层滚动条。未命中任何目标块时原样返回单个 text 块，
        保证「普通回答」与旧的单文档渲染路径完全一致。
        """
        if not html:
            return []

        inner, wrapper = cls._strip_outer_wrapper(html)

        def _wrap(fragment: str) -> str:
            return f"{wrapper}{fragment}</div>" if wrapper else fragment

        blocks = []
        buf_start = 0
        pos = 0
        hit = False
        while True:
            m = _TAG_TOKEN_RE.search(inner, pos)
            if not m:
                break
            pos = m.end()
            if m.group(1):  # 闭合标签，跳过
                continue
            name = m.group(2).lower()
            tag_text = m.group(0)
            if name == 'table':
                kind = 'table'
            elif name == 'blockquote':
                kind = 'quote'
            elif name == 'pre':
                kind = 'code'
            elif name == 'div' and THINK_PANEL_ATTR in tag_text:
                kind = 'think'
            else:
                continue
            if tag_text.endswith('/>'):
                continue
            end = cls._matching_close_end(inner, m.end(), name)
            if end < 0:
                continue
            if m.start() > buf_start:
                lead = inner[buf_start:m.start()]
                if lead.strip():
                    blocks.append(('text', _wrap(lead)))
            blocks.append((kind, inner[m.start():end]))
            buf_start = end
            pos = end
            hit = True

        if not hit:
            return [('text', html)]
        tail = inner[buf_start:]
        if tail.strip():
            blocks.append(('text', _wrap(tail)))
        return blocks

    @classmethod
    def strip_think_panels(cls, html: str) -> str:
        """移除渲染期注入的思考链 / 工具过程折叠面板（``THINK_PANEL_ATTR``）。

        复制与导出拿到的文本经常是**渲染结果**——气泡的 ``original_text`` 即
        :meth:`format_chat_text` 的输出，此时思考链已不在 ``<think>`` 标签里，
        而是这段面板 HTML。只剥标签会把面板内的思考原文当作正文复制/导出出去
        （用户可见症状："复制的正文里夹着整段推理"）。

        面板内部含嵌套 ``<div>``（内容层），纯正则无法可靠配对，故复用
        :meth:`_matching_close_end` 的同名标签计数法——与
        :meth:`split_overflow_blocks` 判定"什么是思考面板"的口径完全一致。
        """
        if not html or THINK_PANEL_ATTR not in html:
            return html
        out = []
        pos = 0
        for m in _TAG_TOKEN_RE.finditer(html):
            if m.start() < pos:
                continue
            if m.group(1):  # 闭合标签
                continue
            if m.group(2).lower() != 'div' or THINK_PANEL_ATTR not in m.group(0):
                continue
            end = cls._matching_close_end(html, m.end(), 'div')
            if end < 0:
                # 配对不上：只摘掉开标签，宁可残留样式也不要整段吞掉正文。
                logger.warning("Unbalanced think panel; dropping its opening tag only.")
                end = m.end()
            out.append(html[pos:m.start()])
            pos = end
        if not out:
            return html
        out.append(html[pos:])
        return "".join(out)

    @classmethod
    def restore_mermaid_cards(cls, text: str, lookup) -> str:
        """把渲染期替换掉的 Mermaid 卡片还原成 ```mermaid 源码围栏。

        渲染管线（:meth:`format_response`）把 ```mermaid 围栏换成了"点击查看"
        卡片，正文里只剩卡片 HTML；复制/导出若不做还原，用户只能拿到一句 UI
        提示。这里按卡片上的 :data:`MERMAID_CARD_ATTR`（值为源码哈希）整块定位，
        再用 ``lookup`` 取回源码写进围栏，**语言标注固定为 mermaid**。

        :param lookup: ``(hash) -> 源码``；取不到时返回空串，此时整块卡片被
            丢弃（保留一个指向不存在图形的链接只会是噪声）。
        """
        if not text or "mermaid://" not in text:
            return text

        def _fence(code_hash: str) -> str:
            try:
                code = (lookup(code_hash) or "").strip()
            except Exception as e:
                logger.debug("Mermaid source lookup failed (hash=%s): %s", code_hash, e)
                code = ""
            return f"\n\n```mermaid\n{code}\n```\n\n" if code else ""

        # 1) 整块卡片：按标记属性定位（属性由渲染期注入），整块替换成源码围栏。
        #    只认带属性的 div，绝不按"最外层 div"猜测——卡片嵌在正文 wrapper 内，
        #    猜错会把整篇正文一起吃掉。
        attr_re = re.compile(MERMAID_CARD_ATTR + r"""=['"]?([0-9a-f]+)""", re.IGNORECASE)
        pieces = []
        pos = 0
        for m in _TAG_TOKEN_RE.finditer(text):
            if m.start() < pos or m.group(1) or m.group(0).endswith('/>'):
                continue
            if m.group(2).lower() != "div" or MERMAID_CARD_ATTR not in m.group(0):
                continue
            found = attr_re.search(m.group(0))
            if not found:
                continue
            end = cls._matching_close_end(text, m.end(), "div")
            if end < 0:
                continue
            pieces.append(text[pos:m.start()])
            pieces.append(_fence(found.group(1)))
            pos = end
        if pieces:
            pieces.append(text[pos:])
            text = "".join(pieces)

        # 2) 兜底：早期渲染结果（无标记属性，卡片文案被打散）与残缺卡片。
        #    先整块摘掉包着路由链接的锚点，再把残留文案与空壳元素清掉——顺序
        #    不能反：先抹文案会让锚点变成 href 里塞着源码围栏的怪链接。
        text = re.sub(
            r"<a\b[^>]*href=['\"]mermaid://view\?hash=([0-9a-f]+)['\"][^>]*>.*?</a\s*>",
            lambda m: _fence(m.group(1)), text, flags=re.DOTALL | re.IGNORECASE)
        text = re.sub(r"\[[^\]]*\]\(mermaid://view\?hash=([0-9a-f]+)\)",
                      lambda m: _fence(m.group(1)), text, flags=re.IGNORECASE)
        text = re.sub(_MERMAID_HASH_RE, lambda m: _fence(m.group(1)), text)
        text = _MERMAID_UI_HTML_RE.sub("", text)
        text = _MERMAID_UI_TEXT_RE.sub("", text)
        text = re.sub(r"Mermaid Diagram Generated|Click here to view\s*/\s*edit interactive diagram",
                      "", text, flags=re.IGNORECASE)
        # 文案被摘掉后只剩空标签的壳（如 <b></b>、<div></div>）：留着会在转换里
        # 变成空的强调符号或多余结构，逐层收敛几次即可清完。
        for _ in range(4):
            stripped = re.sub(r"<(b|strong|i|em|span|div|a)\b[^>]*>\s*</\1\s*>",
                              "", text, flags=re.IGNORECASE)
            if stripped == text:
                break
            text = stripped
        return text

    @staticmethod
    def html_to_markdown(html: str) -> str:
        """把 HTML 片段转成 Markdown：能转的转，转不了的保留精简 HTML。

        导出/复制 Markdown 时会混入渲染管线注入或模型自己输出的 HTML。旧实现两条路
        都不对：复制 MD 原样返回（``.md`` 里塞满 ``<div style=...>``）；导出 MD 用
        ``re.sub(r'<[^>]+>', '')`` 剥标签（表格塌成一行行文字、图片直接丢失）。这里
        统一按"Markdown 优先"转换，规则见 :class:`_HtmlToMarkdown`。
        """
        if not html or "<" not in html:
            return html or ""
        parser = _HtmlToMarkdown()
        try:
            parser.feed(html)
            parser.close()
        except Exception as e:
            logger.debug("html_to_markdown failed, keeping raw HTML: %s", e)
            return html
        return _tidy_markdown(parser.result())

    @staticmethod
    def strip_internal_links(text):
        """把内部协议链接还原为纯文本，供导出/复制 Markdown 使用。

        渲染管线会注入只在应用内可点击的路由链接：``cite://``（文献与 PDF 跳转）、
        ``mermaid://``（图表查看/编辑）、``think://``（思考折叠）。它们写进 .md/.txt
        毫无意义，这里统一还原为可见文字（``cite://`` 保留 ``[1]`` 编号），并清掉
        裸露的协议 URL。Markdown 与 HTML 两种形态都处理，便于在转 Markdown 前后调用。
        """
        if not text:
            return text
        # Markdown 形态的内部链接 → 保留锚文本（锚文本本身可能含 []，如 [[1]](cite://…)）
        text = re.sub(r"\[((?:[^\[\]]|\[[^\[\]]*\])*)\]\((?:cite|mermaid|think|ref)://[^)]*\)",
                      r"\1", text, flags=re.IGNORECASE)
        # HTML 形态的内部链接 → 保留锚文本（含行内引用 ref://，还原为 [n]）
        text = re.sub(r"<a\b[^>]*?href=['\"](?:cite|mermaid|think|ref)://[^'\"]*['\"][^>]*>(.*?)</a>",
                      r"\1", text, flags=re.DOTALL | re.IGNORECASE)
        # 裸露的内部协议 URL
        text = re.sub(r"(?:cite|mermaid|think|ref)://[^\s)\"'<>]+", "", text, flags=re.IGNORECASE)
        return text

    @staticmethod
    def _strip_internal_markup(text):
        """移除仅在应用内有效的交互提示块（导出/复制 Markdown 前调用）。"""
        if not text:
            return text
        text = _MERMAID_UI_HTML_RE.sub("", text)
        text = _MERMAID_UI_TEXT_RE.sub("", text)
        text = _DROP_SUBTREE_RE.sub("", text)
        return TextFormatter.strip_internal_links(text)

    @staticmethod
    def clean_text_for_export(text, target="plain"):
        """清理待导出 / 待复制文本：**只保留正文 + 参考文献**。

        ``target`` 取 ``"markdown"`` / ``"plain"``：

        * ``markdown`` —— 残留 HTML 交给 :meth:`html_to_markdown` 转成 Markdown
          语法（表格 / 图片 / 加粗 / 代码…），输出 .md 与 Markdown 复制用；
        * ``plain`` —— 剥掉所有标签，输出 .txt 纯文本用。

        两类内容**一律不进导出**：

        * 思考链（``<think>`` 及各家变体，口径见 :mod:`src.core.think_tags`）——
          在正文抽取前整体剥离；
        * Provenance 追溯日志与其它 UI 页脚 —— 随页脚丢弃，其中只有参考文献行
          会被回收，并按目标格式重新排版（见
          :func:`src.core.references.render_footer_references`）。
        """
        markdown_mode = (target == "markdown")

        def _strip(value):
            # 顺序要紧：先摘掉只在应用内有效的交互块/路由链接与样式脚本，再决定
            # 转 Markdown 还是纯文本，否则 cite://、mermaid:// 会被写进导出文件。
            cleaned = TextFormatter._strip_internal_markup(value)
            if markdown_mode:
                return TextFormatter.html_to_markdown(cleaned)
            return re.sub(r"<[^>]+>", "", cleaned.replace("<br>", "\n")).strip()

        final_match = re.search(r'\[FINAL_ANSWER\]\s*', text, flags=re.IGNORECASE)
        if final_match:
            text = text[final_match.end():]
        else:
            # 与渲染侧共用同一套标签口径（含 thinking/reasoning/管道/Harmony 变体），
            # 否则变体写法会被原样导出成"正文里夹着思考链"。
            text = strip_think_blocks(text)
        # 入参也可能已经是**渲染结果**（气泡的 original_text 即 format_chat_text 的
        # 输出）：此时思考链在面板 HTML 里，不在 <think> 标签里，必须整块剔除。
        text = TextFormatter.strip_think_panels(text)

        # 全局清理不需要的运行标识与文字
        text = re.sub(r"\[CLEAR_SEARCH\]|\[START_LLM_NETWORK\]|\[\s*FOLLOW[_-]?\s*UPS?\s*\]", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\[AI is reasoning in the background\.\.\.\]", "", text, flags=re.IGNORECASE)
        text = re.sub(r"Initializing\.\.\.", "", text, flags=re.IGNORECASE)
        text = re.sub(r"Reasoning & Tool Execution", "", text, flags=re.IGNORECASE)

        # 正文 / 页脚分离：页脚里的参考文献回收重排，Provenance 等一并丢弃。
        body, refs = split_footer(text)
        # 逐段 strip：正文尾部常带多个空行（思考块被摘除后留下），不收敛就会在
        # 正文与参考文献之间留下成片空行。
        sections = [_strip(body).strip()]
        references = render_footer_references(refs, target)
        if references:
            sections.append(references.strip())
        text = "\n\n".join(s for s in sections if s)

        # 兜底：剥离混入正文的文本工具调用 JSON/JSONL（reasoning fallback 常见泄漏），
        # 避免导出里出现"正文中断后跟一段工具 JSON"。口径与显示侧共用，
        # 定义在 src/core/tool_call_leak.py（唯一事实来源）。
        return strip_tool_call_leaks(text)

    @staticmethod
    def hide_think_tags(text, for_display=False):
        final_answer_match = re.search(r'\[FINAL_ANSWER\]\s*', text, flags=re.IGNORECASE)
        if final_answer_match:
            cleaned = normalize_think_tags(text[final_answer_match.end():])
            cleaned = re.sub(r'</?(think|mcp_process)\s*>', '', cleaned, flags=re.IGNORECASE)
            return TextFormatter._strip_leaked_tool_output(cleaned).strip()

        cleaned = strip_think_blocks(text)

        # 整条消息只有思考链（流式早期/后台推理）：给占位提示，而不是留一片空白。
        # 判定依据是"剥离后什么都不剩"，因此不再依赖具体的标签字面量，
        # thinking/reasoning/管道等变体写法同样能命中。
        if not cleaned.strip() and text.strip():
            if for_display:
                from src.core.theme_manager import ThemeManager
                tm = ThemeManager()
                return f"<span style='color:{tm.color('text_muted')}; font-style:italic;'>[AI is working in the background...]</span>"
            return ""
        return TextFormatter._strip_leaked_tool_output(cleaned).lstrip()

    @staticmethod
    def format_response(text, index, expanded_indices, user_toggled_thinks, mermaid_cache,
                        hide_citations: bool = False):
        """统一处理包含 Mermaid 图表和 Think 面板的对话渲染。

        :param hide_citations: 生成过程中传 ``True``：把引用标记（含思考面板内的）
            整体抹掉。编号要等整条回答收尾、按出现顺序统一分配，中途展示的只是
            内部号，既没有列表可对，收尾时还会被改写。抹除发生在原始文本上，
            因此正文与思考块两处都不会露出半截编号。
        """
        if not text:
            return ""
        if hide_citations:
            # 参考文献块整体不显示：只抹标记的话，历史里残留的列表会变成
            # "没有编号的著录行"，比不显示更让人困惑。
            text = split_footer(text)[0]
            text = strip_citation_markers(text)
            if not text.strip():
                return ""

        # 显示侧兜底：剥离混入正文的文本工具调用（口径见 src/core/tool_call_leak.py）。
        # 主防线在 emit 侧（AgentRuntime 的流式暂扣过滤器）；这里再兜一次，覆盖
        # 历史消息重渲染，以及 emit 侧因超出暂扣上限而放行的极端情况。
        text = strip_tool_call_leaks(text)
        text = TextFormatter._strip_leaked_tool_output(text)
        if not text:
            return ""

        tm = ThemeManager()
        pattern = r'```mermaid\s*\n(.*?)\n```'

        def repl_mermaid(match):
            code = match.group(1).strip()
            code_hash = hashlib.md5(code.encode('utf-8')).hexdigest()
            mermaid_cache[code_hash] = code  # 存入外部传入的字典中
            return (
                f"<br><div {MERMAID_CARD_ATTR}='{code_hash}' style='padding:12px; margin: 8px 0; border:1px solid {tm.color('accent')}; border-radius:6px; background-color: transparent;'>"
                f"<div style='margin-bottom: 5px;'><b>Mermaid Diagram Generated</b></div>"
                f"<a href='mermaid://view?hash={code_hash}' style='color:{tm.color('accent')}; text-decoration:none; font-weight:{_strong_css()};'>"
                f"Click here to view / edit interactive diagram</a></div><br>")

        processed_text = re.sub(pattern, repl_mermaid, text, flags=re.DOTALL | re.IGNORECASE)
        return TextFormatter.format_chat_text(processed_text, index, expanded_indices, user_toggled_thinks)

    @staticmethod
    def handle_link_click(url, parent_widget, mermaid_cache, user_toggled_thinks, expanded_indices,
                          render_callback=None):
        """统一分发系统的自定义链接路由 (mermaid://, think://, cite:// 等)"""
        from PySide6.QtWidgets import QWidget
        from PySide6.QtCore import QUrlQuery, QUrl
        from PySide6.QtGui import QDesktopServices
        import os, tempfile, shutil

        # 入参兼容：AI 气泡的 anchorClicked 传入 QUrl，而用户气泡的
        # sig_link_clicked 传 str（linkActivated 亦为 str），统一归一化。
        if isinstance(url, str):
            url = QUrl(url)

        qt_parent = parent_widget if isinstance(parent_widget, QWidget) else None

        scheme = url.scheme()
        query = QUrlQuery(url)

        # 0. 行内引用（ref://cite?n=N）：由气泡层就地弹出悬停卡 / 详情面板处理，
        #    此处显式拦截，避免落到最后的 QDesktopServices 打开无效协议。
        if scheme == "ref":
            return

        # 1. 处理 Mermaid 图表
        if scheme == "mermaid":
            code_hash = query.queryItemValue("hash")
            code = mermaid_cache.get(code_hash, "")
            if code:
                viewer = getattr(parent_widget, 'mermaid_viewer', None)
                if viewer is None:
                    viewer_cls = load_webengine_viewer(
                        "src.ui.components.mermaid_viewer", "MermaidViewer")
                    if viewer_cls is None:
                        return
                    viewer = viewer_cls(qt_parent)
                    parent_widget.mermaid_viewer = viewer
                viewer.load_diagram(code)
            else:
                ToastManager().show("Diagram data lost. Please ask the AI to generate it again.", "error")
            return

        # 2. 处理 Think 折叠面板
        if scheme == "think":
            # 兼容 host 或 path (应对归一化)
            action = url.host() if url.host() else url.path().strip('/')
            idx_str = query.queryItemValue("index")
            idx = int(idx_str) if idx_str and idx_str.lstrip('-').isdigit() else -1

            if idx != -1:
                user_toggled_thinks.add(idx)
                if action == 'expand':
                    expanded_indices.add(idx)
                else:
                    expanded_indices.discard(idx)

                if render_callback:
                    render_callback(idx)
            return

        def _try_open_external(path: str, display_name: str = "", default_ext: str = "") -> bool:
            """优先交由用户系统默认软件打开；失败或不支持时返回 False 以便回退内置查看器。"""
            try:
                target_path = prepare_external_open_path(
                    path,
                    display_name=display_name,
                    default_ext=default_ext,
                )
                if open_with_system(target_path):
                    return True
            except Exception as exc:
                logger.warning("Failed to open %s with system app: %s", path, exc)
            return False

        def _open_internal_pdf(path: str, snippet: str, display_name: str) -> bool:
            viewer = getattr(parent_widget, "pdf_viewer", None)
            if viewer is None:
                viewer_cls = load_webengine_viewer(
                    "src.ui.components.pdf_viewer", "InternalPDFViewer"
                )
                if viewer_cls is None:
                    return False
                viewer = viewer_cls(qt_parent)
                parent_widget.pdf_viewer = viewer
            viewer.load_document(path, 0, snippet, display_name=display_name)
            return True

        def _open_internal_text(path: str, snippet: str, display_name: str) -> None:
            from src.ui.components.text_viewer import InternalTextViewer
            if getattr(parent_widget, "text_viewer", None) is None:
                parent_widget.text_viewer = InternalTextViewer(qt_parent)
            parent_widget.text_viewer.load_document(path, snippet, display_name=display_name)

        def _open_local_file_routed(path: str, snippet: str = "", display_name: str = "") -> None:
            """统一的本地文件打开路由：
            - Markdown：始终使用内置 Markdown 查看器；
            - 图片 / PDF / 非 Markdown 文本：优先使用用户系统默认软件，失败或不支持时回退内置查看器；
            - 其他文件：交由系统默认软件打开。
            """
            from src.core.image_utils import is_image_file

            shown_name = display_name or os.path.basename(path)
            ext = file_extension(path) or file_extension(shown_name)

            if is_image_file(path):
                from src.ui.components.image_viewer import open_image_viewer
                open_image_viewer(path, parent=qt_parent, prefer_external=True)
                return

            if ext == "pdf":
                if _try_open_external(path, display_name=shown_name, default_ext=".pdf"):
                    return
                logger.info("System PDF opener unavailable; falling back to InternalPDFViewer: %s", path)
                if not _open_internal_pdf(path, snippet, shown_name):
                    ToastManager().show(
                        f"Failed to invoke external program: {os.path.basename(path)}",
                        "error",
                    )
                return

            if ext in MARKDOWN_EXTS:
                _open_internal_text(path, snippet, shown_name)
                return

            if ext in TEXT_VIEWER_EXTS:
                if _try_open_external(path, display_name=shown_name):
                    return
                logger.info("System text opener unavailable; falling back to InternalTextViewer: %s", path)
                _open_internal_text(path, snippet, shown_name)
                return

            if not _try_open_external(path, display_name=shown_name or "document.bin"):
                ToastManager().show(
                    f"Failed to invoke external program: {os.path.basename(path)}",
                    "error",
                )

        # 3. 处理文献/PDF引用跳转
        if scheme == "cite":
            # 必须用 FullyDecoded 取值：QUrlQuery 默认的 PrettyDecoded 不解码
            # %3A（冒号），而 cite:// 各生产方（chat_tasks / attachments /
            # send_flow / ncbi）统一用 urllib.parse.quote 编码路径，Windows
            # 盘符路径会被解码成 "C%3A\..." 导致文件永远找不到。
            fully_decoded = QUrl.ComponentFormattingOption.FullyDecoded
            file_path = query.queryItemValue("path", fully_decoded)

            if file_path.startswith(("http://", "https://")):
                QDesktopServices.openUrl(QUrl(file_path))
                return

            text_snippet = query.queryItemValue("text", fully_decoded)
            source_name = query.queryItemValue("name", fully_decoded)

            if os.path.exists(file_path):
                _open_local_file_routed(file_path, snippet=text_snippet, display_name=source_name)
            else:
                ToastManager().show(f"File not found: {source_name or file_path}", "error")
            return

        # 3.5 本地文件/目录链接（含工作区写入的结果文件与 outputs/ 目录）：
        #     目录直接用系统文件管理器打开；带 ?reveal=1 时定位文件所在目录；
        #     Markdown 走内置查看器；图片/PDF/其他文本优先系统默认软件，失败再回退内置查看器
        if scheme == "file":
            try:
                file_path = url.toLocalFile()
                if not file_path:
                    from urllib.parse import unquote, urlparse
                    file_path = unquote(urlparse(url.toString()).path)
                    if is_windows() and file_path.startswith("/"):
                        file_path = file_path.lstrip("/")

                if not file_path or not os.path.exists(file_path):
                    ToastManager().show(
                        f"File not found: {os.path.basename(file_path) if file_path else url.toString()}",
                        "error",
                    )
                    return

                want_reveal = query.queryItemValue("reveal").strip().lower() in ("1", "true", "yes")
                if os.path.isdir(file_path):
                    if not open_with_system(os.path.abspath(file_path)):
                        ToastManager().show(
                            f"Failed to open folder: {os.path.basename(file_path) or file_path}",
                            "error",
                        )
                    return

                if want_reveal:
                    from src.core.platform_env import reveal_in_file_manager
                    if not reveal_in_file_manager(os.path.abspath(file_path)):
                        ToastManager().show(
                            f"Failed to reveal file: {os.path.basename(file_path)}",
                            "error",
                        )
                    return

                _open_local_file_routed(file_path, snippet="", display_name=os.path.basename(file_path))
                return
            except Exception as e:
                logger.warning(f"Failed to open local file link: {e}")

        # 4. 普通网络链接交由系统默认浏览器
        url_str = url.toString() if hasattr(url, 'toString') else str(url)
        QDesktopServices.openUrl(QUrl(url_str))


