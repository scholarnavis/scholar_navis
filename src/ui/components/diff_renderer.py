"""统一 Diff 语法解析、行内细粒度比对与主题自适应 HTML 渲染（唯一事实源）。

供两处共用，保证聊天气泡中的 ```` ```diff ```` 代码块与 ``InternalTextViewer`` 打开
``.diff`` / ``.patch`` 文件时的配色、变更统计与行内高亮口径完全一致：

* 兼容标准 Git / unified diff（``diff --git``、``--- a/...``、``+++ b/...``、
  ``@@ -16,7 +16,7 @@``）以及不带行号的语义型 hunk 头（``@@ 1. 光路方向 @@``）；
* 相邻删除块（``-``）与新增块（``+``）自动按 :class:`difflib.SequenceMatcher`
  做字符/片段级细粒度比对，高亮真正改动的子串；
* 全部样式以内联 CSS 输出，严格兼容 Qt ``QTextBrowser`` 的 HTML4 渲染子集。
"""

from __future__ import annotations

import difflib
import html
import re
from typing import List, Optional, Tuple

from src.core.theme_manager import ThemeManager, strong_weight_css

DIFF_CODE_LANGS = frozenset({"diff", "patch", "udiff", "unified"})

_HUNK_RANGE_RE = re.compile(r"^@@\s+-(\d+)(?:,\d+)?\s+\+(\d+)(?:,\d+)?\s+@@")


def is_diff_language(lang: str) -> bool:
    """判定代码围栏语言标识是否属于 diff / patch 类。"""
    return str(lang or "").strip().lower() in DIFF_CODE_LANGS


def _classify_line(line: str) -> str:
    """判定单行 diff 角色：``file`` / ``hunk`` / ``del`` / ``add`` / ``meta`` / ``ctx``。"""
    if line.startswith(("diff --git ", "index ", "new file mode", "deleted file mode",
                        "old mode ", "new mode ", "rename from ", "rename to ",
                        "Binary files ")):
        return "meta"
    if line.startswith(("--- ", "+++ ")):
        return "file"
    if line.startswith("@@") and ("@@" in line[2:] or line.startswith("@@ ")):
        return "hunk"
    if line.startswith("-") and not line.startswith("---"):
        return "del"
    if line.startswith("+") and not line.startswith("+++"):
        return "add"
    if line.startswith("\\ No newline"):
        return "meta"
    return "ctx"


def diff_stats(text: str) -> Tuple[int, int, int]:
    """统计 diff 文本的 ``(新增行数, 删除行数, hunk 数)``。"""
    added = 0
    removed = 0
    hunks = 0
    for line in str(text or "").splitlines():
        kind = _classify_line(line)
        if kind == "add":
            added += 1
        elif kind == "del":
            removed += 1
        elif kind == "hunk":
            hunks += 1
    return added, removed, hunks


def _diff_palette(theme_key: Optional[str] = None) -> dict:
    tm = ThemeManager()
    is_dark = (theme_key or tm.current_theme) == "dark"
    if is_dark:
        return {
            "bg": tm.color("code_bg", theme_key),
            "fg": tm.color("code_fg", theme_key),
            "muted": tm.color("text_muted", theme_key),
            "border": tm.color("code_border", theme_key),
            "file_bg": "#1c2638",
            "file_fg": "#93c5fd",
            "meta_bg": "#1a202c",
            "meta_fg": "#94a3b8",
            "hunk_bg": "#24213a",
            "hunk_fg": "#c4b5fd",
            "del_bg": "#351a20",
            "del_fg": "#fca5a5",
            "del_emph": "#6b222e",
            "del_gutter": "#f87171",
            "add_bg": "#162f22",
            "add_fg": "#86efac",
            "add_emph": "#1f5938",
            "add_gutter": "#4ade80",
            "gutter_fg": "#64748b",
            "gutter_bg": "#151921",
        }
    return {
        "bg": tm.color("code_bg", theme_key),
        "fg": tm.color("code_fg", theme_key),
        "muted": tm.color("text_muted", theme_key),
        "border": tm.color("code_border", theme_key),
        "file_bg": "#eef4ff",
        "file_fg": "#1d4ed8",
        "meta_bg": "#f3f4f6",
        "meta_fg": "#6b7280",
        "hunk_bg": "#f3eeff",
        "hunk_fg": "#6d28d9",
        "del_bg": "#ffebe9",
        "del_fg": "#b42318",
        "del_emph": "#ffc2be",
        "del_gutter": "#cf222e",
        "add_bg": "#e6ffec",
        "add_fg": "#116329",
        "add_emph": "#abf2bc",
        "add_gutter": "#1a7f37",
        "gutter_fg": "#9ca3af",
        "gutter_bg": "#f8fafc",
    }


def _escape_code_text(text: str) -> str:
    """HTML 转义并保留行内前导/连续空格。"""
    escaped = html.escape(text)
    return escaped.replace("\t", "    ").replace("  ", "&nbsp; ")


def _inline_highlight_pair(
    old_body: str,
    new_body: str,
    del_emph: str,
    add_emph: str,
) -> Tuple[str, str]:
    """对相邻的删除/新增行做字符级差异标注，仅在文本具备一定相似度时启用。"""
    if not old_body or not new_body:
        return _escape_code_text(old_body), _escape_code_text(new_body)
    if len(old_body) + len(new_body) > 1200:
        return _escape_code_text(old_body), _escape_code_text(new_body)

    matcher = difflib.SequenceMatcher(None, old_body, new_body, autojunk=False)
    if matcher.ratio() < 0.35:
        return _escape_code_text(old_body), _escape_code_text(new_body)

    old_parts: List[str] = []
    new_parts: List[str] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            old_parts.append(_escape_code_text(old_body[i1:i2]))
            new_parts.append(_escape_code_text(new_body[j1:j2]))
        elif tag == "delete":
            seg = _escape_code_text(old_body[i1:i2])
            if seg:
                old_parts.append(f'<span style="background-color:{del_emph};">{seg}</span>')
        elif tag == "insert":
            seg = _escape_code_text(new_body[j1:j2])
            if seg:
                new_parts.append(f'<span style="background-color:{add_emph};">{seg}</span>')
        elif tag == "replace":
            seg_o = _escape_code_text(old_body[i1:i2])
            seg_n = _escape_code_text(new_body[j1:j2])
            if seg_o:
                old_parts.append(f'<span style="background-color:{del_emph};">{seg_o}</span>')
            if seg_n:
                new_parts.append(f'<span style="background-color:{add_emph};">{seg_n}</span>')
    return "".join(old_parts), "".join(new_parts)


def render_diff_html(
    text: str,
    *,
    theme_key: Optional[str] = None,
    show_line_numbers: bool = True,
    wrap_lines: bool = True,
    compact: bool = False,
    font_size_px: int = 13,
) -> str:
    """将 unified diff / patch 文本渲染为 Qt ``QTextBrowser`` 友好的主题化 HTML。"""
    from src.ui.components.text_formatter import mono_font_family_css

    pal = _diff_palette(theme_key)
    mono = mono_font_family_css()
    weight = strong_weight_css()
    raw_lines = str(text or "").splitlines()
    if not raw_lines:
        return ""

    # 1) 分类并计算行号（遇到标准 @@ -a,b +c,d @@ 时自动追踪原/新行号）
    records = []
    old_ln: Optional[int] = None
    new_ln: Optional[int] = None
    has_any_line_no = False

    for line in raw_lines:
        kind = _classify_line(line)
        cur_old = ""
        cur_new = ""
        if kind == "hunk":
            m = _HUNK_RANGE_RE.match(line)
            if m:
                old_ln = int(m.group(1))
                new_ln = int(m.group(2))
                has_any_line_no = True
            else:
                old_ln = None
                new_ln = None
        elif kind == "del":
            if old_ln is not None:
                cur_old = str(old_ln)
                old_ln += 1
        elif kind == "add":
            if new_ln is not None:
                cur_new = str(new_ln)
                new_ln += 1
        elif kind == "ctx":
            if old_ln is not None:
                cur_old = str(old_ln)
                old_ln += 1
            if new_ln is not None:
                cur_new = str(new_ln)
                new_ln += 1
        elif kind in ("file", "meta"):
            old_ln = None
            new_ln = None
        records.append({
            "kind": kind,
            "raw": line,
            "old_ln": cur_old,
            "new_ln": cur_new,
            "html": None,
        })

    # 2) 对相邻 del 块与 add 块逐行配对做细粒度高亮
    idx = 0
    n = len(records)
    while idx < n:
        if records[idx]["kind"] == "del":
            d_start = idx
            while idx < n and records[idx]["kind"] == "del":
                idx += 1
            d_end = idx
            a_start = idx
            while idx < n and records[idx]["kind"] == "add":
                idx += 1
            a_end = idx
            pair_count = min(d_end - d_start, a_end - a_start)
            for k in range(pair_count):
                old_body = records[d_start + k]["raw"][1:]
                new_body = records[a_start + k]["raw"][1:]
                o_html, n_html = _inline_highlight_pair(
                    old_body, new_body, pal["del_emph"], pal["add_emph"]
                )
                records[d_start + k]["html"] = o_html
                records[a_start + k]["html"] = n_html
        else:
            idx += 1

    use_ln_cols = bool(show_line_numbers and has_any_line_no)
    ws_rule = "white-space:pre-wrap;" if wrap_lines else "white-space:pre;"
    cell_pad_v = "2px" if compact else "3px"
    rows_html: List[str] = []

    for rec in records:
        kind = rec["kind"]
        raw = rec["raw"]

        if kind == "del":
            bg, fg, sign_fg, sign = pal["del_bg"], pal["del_fg"], pal["del_gutter"], "-"
            body_html = rec["html"] if rec["html"] is not None else _escape_code_text(raw[1:])
        elif kind == "add":
            bg, fg, sign_fg, sign = pal["add_bg"], pal["add_fg"], pal["add_gutter"], "+"
            body_html = rec["html"] if rec["html"] is not None else _escape_code_text(raw[1:])
        elif kind == "hunk":
            bg, fg, sign_fg, sign = pal["hunk_bg"], pal["hunk_fg"], pal["hunk_fg"], "@@"
            body_html = f'<span style="font-weight:{weight};">{_escape_code_text(raw)}</span>'
        elif kind == "file":
            bg, fg, sign_fg, sign = pal["file_bg"], pal["file_fg"], pal["file_fg"], ""
            body_html = f'<span style="font-weight:{weight};">{_escape_code_text(raw)}</span>'
        elif kind == "meta":
            bg, fg, sign_fg, sign = pal["meta_bg"], pal["meta_fg"], pal["meta_fg"], ""
            body_html = _escape_code_text(raw)
        else:
            bg, fg, sign_fg, sign = pal["bg"], pal["fg"], pal["muted"], " "
            body_text = raw[1:] if raw.startswith(" ") else raw
            body_html = _escape_code_text(body_text)

        if not body_html:
            body_html = "&nbsp;"

        cells = []
        if use_ln_cols:
            if kind in ("hunk", "file", "meta"):
                cells.append(
                    f'<td colspan="2" style="background-color:{bg}; color:{pal["gutter_fg"]}; '
                    f'padding:{cell_pad_v} 6px; text-align:right; font-size:{max(11, font_size_px - 2)}px; '
                    f'border-right:1px solid {pal["border"]};"></td>'
                )
            else:
                cells.append(
                    f'<td style="background-color:{pal["gutter_bg"]}; color:{pal["gutter_fg"]}; '
                    f'padding:{cell_pad_v} 6px; text-align:right; font-size:{max(11, font_size_px - 2)}px; '
                    f'width:34px;">{rec["old_ln"] or "&nbsp;"}</td>'
                )
                cells.append(
                    f'<td style="background-color:{pal["gutter_bg"]}; color:{pal["gutter_fg"]}; '
                    f'padding:{cell_pad_v} 6px; text-align:right; font-size:{max(11, font_size_px - 2)}px; '
                    f'width:34px; border-right:1px solid {pal["border"]};">{rec["new_ln"] or "&nbsp;"}</td>'
                )

        if kind in ("hunk", "file", "meta"):
            cells.append(
                f'<td colspan="2" style="background-color:{bg}; color:{fg}; '
                f'padding:{cell_pad_v} 10px; {ws_rule}">{body_html}</td>'
            )
        else:
            cells.append(
                f'<td style="background-color:{bg}; color:{sign_fg}; font-weight:{weight}; '
                f'padding:{cell_pad_v} 4px {cell_pad_v} 8px; text-align:center; width:14px;">'
                f'{html.escape(sign) if sign.strip() else "&nbsp;"}</td>'
            )
            cells.append(
                f'<td style="background-color:{bg}; color:{fg}; '
                f'padding:{cell_pad_v} 10px {cell_pad_v} 2px; {ws_rule}">{body_html}</td>'
            )

        rows_html.append(f'<tr>{"".join(cells)}</tr>')

    return (
        f'<table cellspacing="0" cellpadding="0" width="100%" '
        f'style="border-collapse:collapse; background-color:{pal["bg"]}; '
        f'font-family:{mono}; font-size:{font_size_px}px; line-height:1.45;">'
        f'{"".join(rows_html)}'
        f'</table>'
    )
