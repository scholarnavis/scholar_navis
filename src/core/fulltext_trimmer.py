"""学术论文全文非正文尾部裁剪器（单一事实源）。

目标
----
学术论文的尾部通常包含大量非正文元数据（References / Bibliography /
Acknowledgements / Funding / Author Contributions / Competing Interests /
Conflict of Interest / Disclaimer / Publisher's Note / Ethics Declarations /
Data Availability 等），往往占去整篇 PDF 或 XML 字符数的 25%~60%，却几乎不提供
研究方法与实验结论。本模块在返回给模型上下文前安全裁掉这些非正文尾部，节省上下文。

安全护栏
--------
1. **只认独立章节标题或明确声明前缀**，避免正文句中出现 "see References"、
   "we acknowledge" 等误触发；
2. **位置护栏**：默认不在正文前 35% 截断（参考文献独立标题允许在 25% 且 1500 字符后），
   避免误伤目录、摘要或页眉；
3. **Nature / Cell 倒置 Methods 保护**：若在 ``References`` / ``Acknowledgements``
   之后重新出现 ``Methods`` / ``Online Methods`` / ``STAR Methods`` /
   ``Experimental Procedures`` 独立标题，只跳过中间的参考文献/致谢块，保留 Methods
   正文，再在 Methods 后的尾部标题处截断；
4. **最小保留长度护栏**：绝不会把整篇论文裁成过短片段（< 400 字符或不足原文 20% 且
   不足 1500 字符时回退原文）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

__all__ = [
    "TrimResult",
    "strip_jats_xml_back_matter",
    "trim_fulltext",
    "trim_fulltext_pages",
]


@dataclass
class TrimResult:
    """裁剪结果：同时给出正文文本、可选分页列表与裁剪统计。"""

    text: str
    pages: List[Tuple[int, str]] = field(default_factory=list)
    original_chars: int = 0
    trimmed_chars: int = 0
    removed_sections: List[str] = field(default_factory=list)

    @property
    def saved_chars(self) -> int:
        return max(0, self.original_chars - self.trimmed_chars)


# --------------------------------------------------------------------------- #
#  1. Europe PMC / JATS XML 结构化尾部裁剪
# --------------------------------------------------------------------------- #
_JATS_BACK_BLOCK_RE = re.compile(
    r"<(?:back|ref-list|ack|fn-group|notes|bio|glossary)\b[^>]*>.*?</(?:back|ref-list|ack|fn-group|notes|bio|glossary)>",
    re.IGNORECASE | re.DOTALL,
)
_JATS_SEC_NONBODY_RE = re.compile(
    r"<sec\b[^>]*\bsec-type\s*=\s*['\"]"
    r"(?:coi-statement|competing-interests|conflict-of-interest|funding|funding-statement|"
    r"author-contributions|data-availability|ethics|ethics-statement|disclaimer|"
    r"acknowledgments?|acknowledgements?|supplementary-material)"
    r"['\"][^>]*>.*?</sec>",
    re.IGNORECASE | re.DOTALL,
)


def strip_jats_xml_back_matter(xml_text: str) -> str:
    """从 Europe PMC / JATS XML 中移除 ``<back>``、``<ref-list>``、``<ack>`` 等非正文节点。"""
    raw = str(xml_text or "")
    if not raw:
        return ""
    cleaned = _JATS_BACK_BLOCK_RE.sub(" ", raw)
    cleaned = _JATS_SEC_NONBODY_RE.sub(" ", cleaned)
    return cleaned


# --------------------------------------------------------------------------- #
#  2. 文本 / Markdown / 分页 PDF 尾部非正文识别与裁剪
# --------------------------------------------------------------------------- #

# 独立参考文献标题（短论文/快讯可能很早进入 References，单独放宽位置阈值到 25%）
_REF_HEADINGS = (
    r"references?",
    r"references?\s+and\s+notes?",
    r"literature\s+cited",
    r"works?\s+cited",
    r"cited\s+literature",
    r"bibliography",
    r"参考文献",
    r"引用文献",
)

# 其它非正文尾部章节标题（Acknowledgements / Disclaimer / Funding / Ethics / COI 等）
_OTHER_BACK_HEADINGS = (
    r"acknowledg(?:e)?ments?",
    r"disclaimers?",
    r"publisher['’]?s?\s+note",
    r"declarations?",
    r"ethics\s+declarations?",
    r"ethics\s+(?:statement|approval|and\s+consent)",
    r"ethical\s+(?:statement|approval|considerations?)",
    r"consent\s+for\s+publication",
    r"informed\s+consent(?:\s+statement)?",
    r"competing\s+(?:financial\s+)?interests?",
    r"declaration\s+of\s+(?:competing\s+)?interests?",
    r"conflicts?\s+of\s+interest(?:s)?",
    r"disclosures?(?:\s+statement)?",
    r"financial\s+disclosures?",
    r"funding(?:\s+(?:statement|information|sources?|and\s+acknowledg(?:e)?ments?))?",
    r"financial\s+support",
    r"grant\s+support",
    r"authors?['’]?\s+contributions?",
    r"credit\s+authorship\s+contribution\s+statement",
    r"credit\s+author\s+statement",
    r"data\s+availability(?:\s+statement)?",
    r"availability\s+of\s+data(?:\s+and\s+materials?)?",
    r"code\s+availability(?:\s+statement)?",
    r"data\s+and\s+(?:code|materials?)\s+availability",
    r"open\s+research",
    r"additional\s+information",
    r"reporting\s+summary",
    r"peer\s+review\s+information",
    r"reprints?\s+and\s+permissions?(?:\s+information)?",
    r"致谢",
    r"鸣谢",
    r"利益冲突(?:声明)?",
    r"作者贡献",
    r"基金项目",
    r"资助(?:声明|说明)?",
    r"伦理声明",
    r"数据可用性(?:声明)?",
    r"免责声明",
)

# 可能出现在 Nature / Science / Cell 参考文献之后的正文方法章节（必须保留！）
_RESUME_BODY_HEADINGS = (
    r"(?:online\s+|star\s+)?methods?",
    r"materials?\s+and\s+methods?",
    r"experimental\s+(?:procedures?|section|methods?)",
    r"材料与方法",
    r"实验方法",
)

# 章节编号前缀，如 "6.", "5.1", "IV.", "A."
_NUM_PREFIX = r"(?:(?:\d+(?:\.\d+)*|[IVX]+|[A-Z])\.?\s+)?"
# Markdown 标题/粗体包裹前缀
_MD_OPEN = r"(?:#{1,6}\s+)?(?:\*{1,2}|_{1,2})?"
_MD_CLOSE = r"(?:\*{1,2}|_{1,2})?"

_REF_HEADING_RE = re.compile(
    rf"^\s*{_MD_OPEN}{_NUM_PREFIX}(?P<label>{'|'.join(_REF_HEADINGS)}){_MD_CLOSE}\s*[:.\-—]*\s*$",
    re.IGNORECASE,
)

_OTHER_BACK_HEADING_RE = re.compile(
    rf"^\s*{_MD_OPEN}{_NUM_PREFIX}(?P<label>{'|'.join(_OTHER_BACK_HEADINGS)}){_MD_CLOSE}\s*[:.\-—]*\s*$",
    re.IGNORECASE,
)

# 常见行内声明开头，如 "Funding: This work was supported by..." / "Disclaimer: The views..."
# 要求带冒号（或全角冒号），且处于文章后段，避免正文正常句子误命中。
_INLINE_BACK_DECL_RE = re.compile(
    rf"^\s*{_MD_OPEN}(?P<label>{'|'.join(_OTHER_BACK_HEADINGS)}){_MD_CLOSE}\s*[:：]\s+\S",
    re.IGNORECASE,
)

_RESUME_BODY_RE = re.compile(
    rf"^\s*{_MD_OPEN}{_NUM_PREFIX}(?P<label>{'|'.join(_RESUME_BODY_HEADINGS)}){_MD_CLOSE}\s*[:.\-—]*\s*$",
    re.IGNORECASE,
)

_MIN_RETAINED_CHARS = 400
_REF_MIN_RATIO = 0.25
_REF_MIN_OFFSET = 1500
_BACK_MIN_RATIO = 0.35
_BACK_MIN_OFFSET = 1500
_MAX_HEADING_LINE_LEN = 90


def _classify_line(line: str, offset: int, total_len: int) -> Tuple[Optional[str], str]:
    """判定单行属于 ('back', label)、('resume', label) 还是 (None, '')。"""
    stripped = line.strip()
    if not stripped:
        return None, ""

    ratio = offset / max(1, total_len)

    # 先检查是否恢复正文（Methods 等）
    if len(stripped) <= _MAX_HEADING_LINE_LEN:
        m_res = _RESUME_BODY_RE.match(stripped)
        if m_res:
            return "resume", m_res.group("label").strip()

    # 参考文献独立标题
    if len(stripped) <= _MAX_HEADING_LINE_LEN:
        m_ref = _REF_HEADING_RE.match(stripped)
        if m_ref and ratio >= _REF_MIN_RATIO and offset >= _REF_MIN_OFFSET:
            return "back", m_ref.group("label").strip()

        m_other = _OTHER_BACK_HEADING_RE.match(stripped)
        if m_other and ratio >= _BACK_MIN_RATIO and offset >= _BACK_MIN_OFFSET:
            return "back", m_other.group("label").strip()

    # 带冒号的行内声明段（如 "Acknowledgements: We thank..." / "Disclaimer: ..."）
    if ratio >= _BACK_MIN_RATIO and offset >= _BACK_MIN_OFFSET:
        m_inline = _INLINE_BACK_DECL_RE.match(stripped)
        if m_inline:
            return "back", m_inline.group("label").strip()

    return None, ""


def _trim_lines_keep_ranges(text: str) -> Tuple[List[Tuple[int, int]], List[str]]:
    """扫描全文行边界，返回需要保留的字符区间列表 ``[(start, end), ...]`` 与被裁章节名列表。"""
    total_len = len(text)
    if total_len < _MIN_RETAINED_CHARS:
        return [(0, total_len)], []

    keep_ranges: List[Tuple[int, int]] = []
    removed_sections: List[str] = []

    in_back = False
    seg_start = 0
    pos = 0

    for line in text.splitlines(keepends=True):
        line_start = pos
        pos += len(line)
        kind, label = _classify_line(line, line_start, total_len)
        if not in_back and kind == "back":
            if line_start > seg_start:
                keep_ranges.append((seg_start, line_start))
            in_back = True
            if label and label not in removed_sections:
                removed_sections.append(label)
        elif in_back and kind == "resume":
            in_back = False
            seg_start = line_start
        elif in_back and kind == "back":
            if label and label not in removed_sections:
                removed_sections.append(label)

    if not in_back and seg_start < total_len:
        keep_ranges.append((seg_start, total_len))

    if not removed_sections:
        return [(0, total_len)], []

    kept_chars = sum(end - start for start, end in keep_ranges)
    # 安全护栏：绝不把论文裁空或误裁成极短碎片
    if kept_chars < _MIN_RETAINED_CHARS or (kept_chars < 1500 and kept_chars < total_len * 0.2):
        return [(0, total_len)], []

    return keep_ranges, removed_sections


def trim_fulltext(text: str) -> TrimResult:
    """裁剪纯文本 / Markdown 论文的非正文尾部，返回 :class:`TrimResult`。"""
    raw = str(text or "")
    orig_len = len(raw)
    if not raw.strip():
        return TrimResult(text=raw, pages=[], original_chars=orig_len, trimmed_chars=orig_len)

    keep_ranges, removed = _trim_lines_keep_ranges(raw)
    if not removed:
        return TrimResult(text=raw, pages=[], original_chars=orig_len, trimmed_chars=orig_len)

    parts = [raw[s:e].strip() for s, e in keep_ranges if raw[s:e].strip()]
    trimmed = "\n\n".join(parts).strip()
    if len(trimmed) < _MIN_RETAINED_CHARS:
        return TrimResult(text=raw, pages=[], original_chars=orig_len, trimmed_chars=orig_len)

    return TrimResult(
        text=trimmed,
        pages=[],
        original_chars=orig_len,
        trimmed_chars=len(trimmed),
        removed_sections=removed,
    )


def trim_fulltext_pages(pages: Sequence[Tuple[int, str]]) -> TrimResult:
    """按页裁剪 PDF / 分块 Markdown 的非正文尾部，保留原始页码映射。"""
    clean_pages = [(int(pno), str(txt or "")) for pno, txt in (pages or []) if str(txt or "").strip()]
    if not clean_pages:
        return TrimResult(text="", pages=[], original_chars=0, trimmed_chars=0)

    # 拼接全篇以计算每页在全篇中的起止偏移
    sep = "\n\n"
    spans: List[Tuple[int, int, int]] = []  # (page_no, start, end)
    chunks: List[str] = []
    cursor = 0
    for idx, (pno, txt) in enumerate(clean_pages):
        if idx > 0:
            chunks.append(sep)
            cursor += len(sep)
        start = cursor
        chunks.append(txt)
        cursor += len(txt)
        spans.append((pno, start, cursor))

    joined = "".join(chunks)
    orig_len = len(joined)
    keep_ranges, removed = _trim_lines_keep_ranges(joined)
    if not removed:
        return TrimResult(
            text=joined,
            pages=clean_pages,
            original_chars=orig_len,
            trimmed_chars=orig_len,
            removed_sections=[],
        )

    trimmed_pages: List[Tuple[int, str]] = []
    for pno, p_start, p_end in spans:
        page_pieces: List[str] = []
        for k_start, k_end in keep_ranges:
            ov_start = max(p_start, k_start)
            ov_end = min(p_end, k_end)
            if ov_end > ov_start:
                piece = joined[ov_start:ov_end].strip()
                if piece:
                    page_pieces.append(piece)
        if page_pieces:
            trimmed_pages.append((pno, "\n\n".join(page_pieces)))

    trimmed_text = sep.join(txt for _pno, txt in trimmed_pages).strip()
    if len(trimmed_text) < _MIN_RETAINED_CHARS:
        return TrimResult(
            text=joined,
            pages=clean_pages,
            original_chars=orig_len,
            trimmed_chars=orig_len,
            removed_sections=[],
        )

    return TrimResult(
        text=trimmed_text,
        pages=trimmed_pages,
        original_chars=orig_len,
        trimmed_chars=len(trimmed_text),
        removed_sections=removed,
    )
