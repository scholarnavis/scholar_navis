"""
Agent Runtime
=============

The modern plan-execute-observe loop for Scholar Navis.

Responsibilities:
    1. Build the effective tool set for a query (via IntentPlanner).
    2. Drive the LLM tool-calling loop with **native function calling as the
       primary path**, and a structured (JSON) fallback for reasoning models
       that cannot expose native tool calls.
    3. Execute Skill calls through SkillManager (local, zero-latency) or
       MCPManager (remote), normalizing every result into a compact string.
    4. Stream final text tokens to the UI and attach a cited-sources block.

Design principles:
    - High cohesion: each concern (routing / planning / execute / observe) is
      a separate method or small module.
    - Low coupling: the runtime depends on narrow interfaces (SkillRegistry,
      SkillManager, MCPManager, main LLM), not on UI widgets.
    - Performance: the heavyweight LLM-routing is optional; the lightweight
      router runs in microseconds. Tool results are truncated before being
      re-fed to the LLM to conserve the context window.
    - Bounded: a hard iteration cap prevents runaway tool loops.
"""

from __future__ import annotations

import copy
import html as _html_mod
import json
import logging
import os
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, Dict, List, Optional, Tuple

from src.core import plot_styles
from src.core.evidence import EvidenceStore, is_usable_source_text
from src.core.feature_flags import MCP_SERVER_TOOLS_ENABLED
from src.core.i18n import tr
from src.core.references import citation_token
from src.core.think_tags import THINK_CLOSE_TAG, THINK_OPEN_TAG, strip as strip_think
from src.core.model_capabilities import resolve_window
from src.core.token_estimator import (estimate_message_tokens, estimate_tokens,
                                      derive_context_budgets)
from src.core.tool_call_leak import (ToolCallStreamFilter, iter_tool_call_objects,
                                     tool_call_fingerprint)


#: 收尾型工具：模型把答案写完之后才调用的动作（登记来源、生成追问）。与它们
#: 同轮的正文是**答案本体**，不是"我先查一下"的过程叙述。
_CLOSING_TOOLS = frozenset({"cite_references", "suggest_follow_ups"})

#: 可折进过程面板的叙述片段长度上限（字符）。更长的段落更可能是被工具调用打断
#: 的半个答案，整段挪进折叠面板反而会让人以为它不存在。
_NARRATION_MAX_CHARS = 4000


def _only_closing_tools(tool_calls) -> bool:
    """本轮是否只调用了收尾型工具（答案已写完，现在补引用 / 生成追问）。"""
    names = {(tc.get("function") or {}).get("name") for tc in tool_calls or []}
    names.discard(None)
    return bool(names) and names <= _CLOSING_TOOLS


def _fold_narration(text: str, segments) -> str:
    """把"工具调用前自言自语"折进 ``<mcp_process>``，不让它冒充回答正文。

    模型在调用工具前常写一句 "I'll gather evidence from multiple sources…"。
    这句话是过程，不是结论；留在正文里会让整条回答看起来像一堆检索计划，
    真正的答案反而被淹没。折叠而不是删除：内容不丢，展开过程面板仍可回看。

    这里有两道闸门，防的是反过来把**答案**折走——实测出现过：模型写完整篇
    2684 字的答案后在**同一轮**调用 ``suggest_follow_ups``，答案被折进过程面板，
    正文区只剩一句总结，用户看到的就是"正文没了、跑进思考链里去了"。

    1. 入口不收：只调用收尾型工具的那一轮，其正文不算叙述（见
       :func:`_only_closing_tools` 与 ``narration`` 的收集处）；
    2. 此处兜底：折走的字符若比折后剩下的正文还多，说明被折的才是答案，放弃折叠。
    """
    out = str(text or "")
    matched: List[Tuple[str, str]] = []
    for segment in segments or []:
        chunk = str(segment or "").strip()
        # 用 ``segment`` 定位而不是 ``chunk``：只有原文里能精确找到的片段才替换。
        # 旧实现按 chunk 判定、按 segment 替换，两者不一致时会空转。
        if not chunk or len(chunk) > _NARRATION_MAX_CHARS or segment not in out:
            continue
        matched.append((segment, chunk))
    if not matched:
        return out

    folded_chars = sum(len(chunk) for _segment, chunk in matched)
    remaining = len(strip_think(out)) - folded_chars
    if folded_chars > remaining:
        logger.info(
            "Narration fold skipped: %d chars would be folded, only %d chars of body would remain.",
            folded_chars, remaining)
        return out

    for segment, chunk in matched:
        out = out.replace(segment, f"\n<mcp_process>{chunk}</mcp_process>\n")
    return out


def _html_escape(text) -> str:
    """Escape a value for safe inline HTML injection (used by plot results)."""
    return _html_mod.escape("" if text is None else str(text), quote=False)


def _rich_text_icon_uri(icon_name: str) -> str:
    """把图标解析为绝对 file:// URI，供富文本 ``<img src=...>`` 使用。

    富文本里的相对路径由 QTextBrowser 相对"文档基址"解析，默认基址是进程工作
    目录：换目录启动或在大小写敏感的文件系统（Linux）上会静默丢图。此处复用
    ThemeManager 的资源定位（含打包后的 _MEIPASS 分支），保证与其它图标一致。

    仅在真正需要发这条消息时才导入 ThemeManager：Agent 运行时是核心层，
    不需要在导入期就把它与 UI/主题模块绑定。
    """
    try:
        from pathlib import Path

        from src.core.theme_manager import ThemeManager

        path = ThemeManager.get_resource_path("Assets", "Icons", f"{icon_name}.svg")
        return Path(path).as_uri() if os.path.exists(path) else ""
    except Exception as e:  # 图标属装饰性内容，失败不影响消息正文
        logger.debug(f"Rich-text icon resolution failed for '{icon_name}': {e}")
        return ""


logger = logging.getLogger("Agent.Runtime")

# Safety limits
MAX_ITERATIONS = 12
#: 证据门禁的**前置一轮**上限：成文后发现"高风险信号、却没有任何编号"的段落时，先给
#: 模型一次补来源的机会（它手上就有取全文的工具），再考虑贴"（未核实）"。只给一轮——
#: 能用的工具都已暴露，更多轮次多半只是换个说法，延迟却翻倍。
EVIDENCE_MAX_RETRIES = 1


def _tool_names(tools: Optional[List[Dict]]) -> set:
    """候选工具的名字集合（"手里有哪些工具"的唯一判定口径）。"""
    return {str((tool or {}).get("function", {}).get("name") or "")
            for tool in (tools or [])}


def _evidence_round_notice(paragraphs: List[str],
                          tools: Optional[List[Dict]] = None) -> str:
    """成文后打回一轮的指令：把无来源的高风险段落递回去，要求补引用或取全文。

    判定规则不在函数里重写，由调用方从 :mod:`src.core.evidence_gate` 传入段落文本——
    这里只负责措辞，保证"该被标哪一段"与"该被要求补来源哪一段"始终是同一批段落。

    措辞按**手里实际有的工具**生成：深度研究的子 Agent 没有 ``cite_references`` /
    ``request_fulltext``（它触达不到用户，付费墙交接只能由主流程做），照主路径的措辞
    写只会让它去调一个不存在的工具，这一轮就白烧了。
    """
    names = _tool_names(tools)
    if "cite_references" in names:
        first = ("(1) attach a source you already have — add its [n] and submit a VERBATIM "
                 "snippet through cite_references;")
    else:
        first = ("(1) attach the [n] of a source you already retrieved through the tools — "
                 "never a number you did not obtain;")
    options = [first]
    if "fetch_paper_fulltext" in names:
        body = ("(2) when the claim depends on the body (methods, sample sizes, statistics, "
                "thresholds, figure-level wording), call fetch_paper_fulltext")
        if "request_fulltext" in names:
            body += (", and if it reports that no free copy exists, call request_fulltext so "
                     "the user can hand over their own PDF;")
        else:
            body += " and cite the body it returns;"
        options.append(body)
    options.append("(3) if the body still cannot be obtained, drop the claim or say plainly "
                   "that only the abstract was available.")
    listed = "\n\n".join(f"[{index}] {text.strip()[:400]}"
                         for index, text in enumerate(paragraphs, 1))
    return (
        "[System Notification: These paragraphs of your answer state high-risk facts "
        "(dated findings, gene/protein names, quantities, causal wording) but carry no "
        "citation, so they cannot be verified as written:\n\n"
        f"{listed}\n\n"
        "Handle EVERY paragraph above, with one of these: " + " ".join(options) +
        " Then output the COMPLETE corrected answer from the beginning. Never invent a "
        "source or a citation number.]"
    )
# 单条工具结果字符上限与工具 token 预算不再写死：按主模型上下文窗口
# 动态推导（见 AgentRuntime.__init__ 与 token_estimator.derive_context_budgets），
# 使 GPT/Gemini/DeepSeek/Qwen/本地小模型等各按自身容量治理。
_MAX_REASONING_CHARS = 4000
#: 思考链展示截断标记：真流式路径与非流式回退路径共用同一文案，保证两条路径
#: 的 Reasoning 面板观感一致。
_REASONING_TRUNCATION_NOTE = "\n...[thinking truncated for display]\n"
# 同一轮内并发执行的工具数量上限；避免一次性拉起过多线程挤占本地推理资源
_MAX_PARALLEL_TOOLS = 6

#: 需要英文化的**检索式参数**：``tool -> 参数名``，白名单，不是"所有中文都翻"。
#:
#: 收录标准只有一条：该参数会被下游按英文关键词做匹配（Crossref / OpenAlex /
#: PubMed / Semantic Scholar / arXiv、EBI ChEMBL、PubChem/ChEBI、RCSB PDB、
#: UniProt、KEGG、JASPAR、GBIF 都是如此）。把中文原句直接发过去不会报错，只会安静
#: 地返回一堆无关结果，所以这几处必须有兜底（判定与缓存见
#: :meth:`AgentRuntime._ensure_english_query`）。
#:
#: 刻意**不在**表里出现的参数，翻了就是错：
#:
#: * ``title`` / ``reason`` —— 论文标题与索要全文的理由是给用户看的正文，翻译会让
#:   标题与出版社记录对不上（``fulltext_store`` 的标题匹配也会失准）；
#: * ``doi`` / ``pmid`` / ``uniprot_id`` / ``gene_id`` / ``symbol`` / ``organism_code``
#:   —— 标识符，本来就没有中文；
#: * 附件正文、PDF 页面文本、对话历史 —— 从不参与任何翻译，见 ``attachment_parser``
#:   与 :func:`src.core.llm_impl.get_cached_translation` 的唯一调用点（用户问题本身）。
_ENGLISH_ONLY_QUERY_ARGS = {
    # 文献 / 网页检索
    "search_academic_literature": ("query",),
    "search_preprints": ("query",),
    "search_web": ("query",),
    # 生信数据库的自由文本检索
    "search_chembl_target": ("query",),
    "query_metabolite_database": ("query",),
    "query_pdb_structure": ("query",),
    "query_uniprot_database": ("query",),
    "query_kegg_database": ("query",),
    "search_jaspar_motifs": ("query",),
    # 物种名要拉丁名，中文俗名直接查 GBIF 匹配不上
    "search_gbif_occurrences": ("scientific_name",),
}

#: 需要英文化的判据：CJK 统一表意文字与其扩展区。只判"有没有中文"，不做语言识别——
#: 日文、韩文混排的查询同样该翻，但它们同样命中这些码位之外的假名/谚文，故再补两段。
_CJK_RE = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"      # 汉字（含扩展 A 与兼容区）
    r"\u3040-\u30ff"                                   # 日文假名
    r"\uac00-\ud7af]"                                  # 谚文
)

#: 检索式翻译的串行化锁：并行工具调用会同时走到翻译这一步。
_QUERY_TRANSLATION_LOCK = threading.Lock()
# ---- 上下文治理：单轮工具循环中的旧工具结果淘汰 ----
# 多步迭代（最多 12 轮 x 6 并发工具）中，旧工具结果会随每步 LLM 请求
# 线性重发。token 预算超限时从最旧未清理条目开始，就地替换为占位摘要。
# - _TOOL_RESULT_KEEP_RECENT：无论预算如何，始终保留最近 N 条原文。
# 注意：OpenAI 协议要求 assistant(tool_calls) 与 tool 消息成对存在，不能
# 直接删除 tool 消息（会触发 400 invalid_request），故只做内容替换，
# 保持消息结构完整。
_TOOL_RESULT_KEEP_RECENT = 3
_TOOL_RESULT_CLEARED_TAG = "[Tool result cleared to save context]"
# ---- 全文类工具：预算同源，避免两刀叠加 ----
# 论文正文、网页正文这类工具自己就按 max_chars 截断并标注 truncated。若运行时再按
# 窗口做一次 head+tail 截断，两刀会叠加：205K 窗口下 6 万字符的正文被腰斩到 2 万，
# 砍掉的正是中段的 Methods / Results —— 模型抓了全文也拿不到要引的数值，抓全文
# 这件动作本身变成负收益。预算只留一处来源（derive_context_budgets 的
# tool_result_chars），由运行时注入给工具。
_FULLTEXT_TOOLS = frozenset({
    "fetch_paper_fulltext",
    "fetch_webpage_content",
    "read_workspace_file",
    "read_external_file",
})
#: 注入全文预算时为工具返回值的 JSON 包装（status / source / chars / truncated）
#: 留出的余量，避免包装把结果顶过 tool_result_chars 而触发二次截断。
_RESULT_WRAPPER_RESERVE = 512

# ---- 自动取全文失败 -> 请用户交 PDF ----
#: 兼容保留模块锁；实际多路并发弹窗由任务层 + UI 端 FIFO 队列管理，不再长持锁阻塞入队。
_FULLTEXT_DIALOG_LOCK = threading.Lock()
#: 本轮已问过的文献标识（跨主 Agent / 子 Agent 共享）：同一篇只问一次，用户放弃后不再
#: 反复弹窗。并发命中同一篇时共享同一个等待事件，用户交回 PDF 后两路都能拿到正文。
#: 每轮入口由任务层调用 :func:`reset_fulltext_escalation` 清空。
_FULLTEXT_ASKED_DOIS: "set[str]" = set()
_FULLTEXT_INFLIGHT: "dict[str, dict]" = {}
_FULLTEXT_ASKED_LOCK = threading.Lock()


def reset_fulltext_escalation() -> None:
    """清空"本轮问过哪些文献"与在途会合状态（任务层每轮入口调用一次）。"""
    with _FULLTEXT_ASKED_LOCK:
        _FULLTEXT_ASKED_DOIS.clear()
        for entry in _FULLTEXT_INFLIGHT.values():
            ev = entry.get("event")
            if ev is not None and not ev.is_set():
                if entry.get("result") is None:
                    entry["result"] = (False, "", "reset by new turn")
                ev.set()
        _FULLTEXT_INFLIGHT.clear()
_ALWAYS_TOOLS = {
    "generate_image": {
        "type": "function",
        "function": {
            "name": "generate_image",
            "description": (
                "Generates a NEW illustration from a text prompt with an AI image model. "
                "Use ONLY when the user explicitly asks to draw, create, or generate a "
                "picture. Never use this for data charts, plots or figures computed from "
                "data - those belong to run_workspace_python (matplotlib/seaborn visualization)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt": {
                        "type": "string",
                        "description": "A highly detailed English prompt describing the image to be generated.",
                    },
                    "aspect_ratio": {
                        "type": "string",
                        "description": "Optional aspect ratio (e.g. '1:1', '16:9', '9:16', '4:3', '3:4').",
                    },
                    "image_size": {
                        "type": "string",
                        "description": "Optional resolution for Gemini image models ('1K', '2K', '4K').",
                    },
                },
                "required": ["prompt"],
            },
        },
    },
    "generate_video": {
        "type": "function",
        "function": {
            "name": "generate_video",
            "description": (
                "Generates a short NEW video clip from a text prompt with an AI video "
                "model. Use ONLY when the user explicitly asks for a video. Never use "
                "this for charts, animations of data, or GIF-like figures computed "
                "from data - those belong to run_workspace_python (matplotlib/seaborn visualization)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt": {
                        "type": "string",
                        "description": "A highly detailed English prompt describing the video.",
                    },
                    "seconds": {
                        "type": "integer",
                        "description": "Desired clip length in seconds (default 4).",
                    },
                    "aspect_ratio": {
                        "type": "string",
                        "description": "Optional aspect ratio ('16:9' or '9:16').",
                    },
                    "resolution": {
                        "type": "string",
                        "description": "Optional resolution ('720p', '1080p', '4k').",
                    },
                },
                "required": ["prompt"],
            },
        },
    },
    "modify_chart": {
        "type": "function",
        "function": {
            "name": "modify_chart",
            "description": (
                "Modify a previously drawn chart and re-render it with the same data: colours, "
                "labels, title, legend, chart type, theme, statistics or annotations. Identify the "
                "chart by the plot_id returned when it was drawn, and pass the user's request "
                "unchanged in its original language. The result is a new plot that can be edited "
                "again in later turns."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "plot_id": {
                        "type": "string",
                        "description": "The plot_id of the chart to modify (e.g. 'plot_1', 'plot_2').",
                    },
                    "modification_request": {
                        "type": "string",
                        "description": "The user's natural-language request describing the desired changes (keep the original language).",
                    },
                },
                "required": ["plot_id", "modification_request"],
            },
        },
    },
    "propose_plot_plan": {
        "type": "function",
        "function": {
            "name": "propose_plot_plan",
            "description": (
                "Propose a concrete data-visualization plan (English) and wait for the user to "
                "confirm before rendering. Use it INSTEAD of plot_chart when the chart type, x/y "
                "columns, title or styling is not clearly specified. Analyse the data (column names, "
                "types, sample rows) and return a journal-style proposal with chart type, axes, "
                "title, style and a short rationale. Do NOT call plot_chart until the user confirms. "
                "The default look, override values and the enrichment dotplot layout are defined in "
                "the system prompt's DATA VISUALIZATION section; reuse them."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "request": {
                        "type": "string",
                        "description": "The user's original natural-language request about visualizing the data (keep the original language).",
                    },
                    "data_context": {
                        "type": "string",
                        "description": "A JSON string describing the data to plot: column names, column types, a few sample rows, and any hint about the intended chart direction.",
                    },
                },
                "required": ["request", "data_context"],
            },
        },
    },
    "ask_user": {
        "type": "function",
        "function": {
            "name": "ask_user",
            "description": (
                "Pause and ask ONE clarifying question with clickable preset options, then wait for "
                "the answer as the next user message. Use it ONLY when an ambiguity would materially "
                "change the scientific result or right before a costly operation, e.g. organism, "
                "gene/protein identifier system (AGI vs UniProt vs RefSeq), omics data type or "
                "database scope. Do not ask when the request is already clear. At most one question "
                "per response, with 2-6 mutually exclusive options, written in the user's language. "
                "After this call, stop: call no other tool and end the turn with one short sentence "
                "saying you are waiting."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": "The single clarifying question, written in the user's language.",
                    },
                    "options": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "2-6 concrete candidate answers shown as clickable options (in the "
                            "user's language). Omit only when no sensible preset exists."
                        ),
                    },
                    "multi_select": {
                        "type": "boolean",
                        "description": "True when the user may pick several options at once (default false).",
                    },
                    "context": {
                        "type": "string",
                        "description": (
                            "Optional one-line explanation of why this decision matters / what "
                            "depends on it (in the user's language)."
                        ),
                    },
                },
                "required": ["question"],
            },
        },
    },
    "request_fulltext": {
        "type": "function",
        "function": {
            "name": "request_fulltext",
            "description": (
                "Ask the user to download ONE paywalled paper as a PDF and hand it over, then wait "
                "for it in the same turn. The picker opens in the background without stealing focus, "
                "this call blocks until the file arrives, and it returns a reading brief with key "
                "points, verbatim quotes and page numbers. Quote those passages verbatim in "
                "cite_references. Call it at most ONCE per paper per turn, never call another tool "
                "while it is pending, and if it returns status 'unavailable' continue with the "
                "abstract and say the full text could not be obtained. A body fetch that comes back "
                "empty already triggers this picker automatically, so do not repeat that request."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "doi": {"type": "string", "description": "DOI of the paper, if known."},
                    "title": {"type": "string",
                              "description": "Paper title, written in the user's language."},
                    "url": {"type": "string",
                            "description": "Publisher / landing-page URL, if known."},
                    "reason": {"type": "string",
                               "description": (
                                   "Which part of the answer needs this paper, in the user's "
                                   "language — shown in the picker window."
                               )},
                },
                "required": [],
            },
        },
    },
    "suggest_follow_ups": {
        "type": "function",
        "function": {
            "name": "suggest_follow_ups",
            "description": (
                "Attach the clickable follow-up suggestions shown under the answer. Call it ONCE at "
                "the end of a substantive response, with 3-6 short high-value items. Each item has "
                "'tag' (the angle, e.g. Deep Dive / Critical / Method / Data / Application) and "
                "'text' (the question, in the user's language). Never print these as plain text and "
                "never emit a [FOLLOW_UPS] block."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "questions": {
                        "type": "array",
                        "description": "3-6 follow-up questions, each {'tag': ..., 'text': ...}, in the user's language.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "tag": {
                                    "type": "string",
                                    "description": "Short angle label, e.g. Deep Dive / Critical / Method / Data / Application.",
                                },
                                "text": {
                                    "type": "string",
                                    "description": "The follow-up question shown on the chip.",
                                },
                            },
                            "required": ["text"],
                        },
                    },
                },
                "required": ["questions"],
            },
        },
    },
    "cite_references": {
        "type": "function",
        "function": {
            "name": "cite_references",
            "description": (
                "Register the sources you cite so the app can render a clickable, verifiable "
                "reference list. Use it ONLY for sources that carry no pre-assigned number, and "
                "follow the citation protocol in the system prompt: the number and 'citation_token' "
                "are assigned by the app, so paste the returned token verbatim and never type or "
                "guess a number. Call it ONCE with every such source; never write a References or "
                "Bibliography section. Fields: 'title' (required), 'authors', 'year', 'journal', "
                "'doi', 'url', 'snippet' and 'note'. The snippet must be a VERBATIM excerpt copied "
                "from a tool result or the provided Context: the app verifies it and drops "
                "non-verbatim passages. Report only real sources; never fabricate DOIs, authors or years."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "references": {
                        "type": "array",
                        "description": "Every source to cite, each with its bibliographic fields.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string", "description": "Title of the work."},
                                "authors": {"type": "string",
                                            "description": "Author list (comma/semicolon separated)."},
                                "year": {"type": "string", "description": "Publication year."},
                                "journal": {"type": "string",
                                            "description": "Journal / venue / database name."},
                                "doi": {"type": "string", "description": "DOI, if any."},
                                "url": {"type": "string", "description": "Canonical link, if any."},
                                "snippet": {
                                    "type": "string",
                                    "description": ("A VERBATIM excerpt copied character-for-"
                                                    "character from a tool result or from the "
                                                    "provided Context (abstract, passage, or "
                                                    "chunk). Do NOT paraphrase, summarize, or "
                                                    "write from memory: the app verifies the "
                                                    "text against captured sources and replaces "
                                                    "or drops non-verbatim passages."),
                                },
                                "note": {"type": "string",
                                         "description": "Optional one-line reason it is cited."},
                                "source_type": {
                                    "type": "string",
                                    "description": "'article' | 'preprint' | 'dataset' | 'web' | 'book'.",
                                },
                            },
                            "required": ["title"],
                        },
                    },
                },
                "required": ["references"],
            },
        },
    },
    "write_workspace_file": {
        "type": "function",
        "function": {
            "name": "write_workspace_file",
            "description": (
                "Create or overwrite a UTF-8 file in this conversation's sandboxed workspace "
                "(scope='output' for deliverables in outputs/<tab>/, 'scratch' for drafts in scratch/<tab>/). "
                "Prefer edit_workspace_file when modifying an existing file. "
                "Set display_in_chat=true to render the saved file directly into chat from disk without repeating it."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "relative_path": {
                        "type": "string",
                        "description": "Relative path inside the conversation sandbox (no leading '/' or '..').",
                    },
                    "content": {
                        "type": "string",
                        "description": "UTF-8 text content to write.",
                    },
                    "scope": {
                        "type": "string",
                        "enum": ["output", "scratch"],
                        "description": "'output' (default) or 'scratch'.",
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["overwrite", "append"],
                        "description": "'overwrite' (default) or 'append'.",
                    },
                    "display_in_chat": {
                        "type": "boolean",
                        "description": "Render saved file straight from disk into chat (zero extra LLM output tokens).",
                    },
                },
                "required": ["relative_path", "content"],
            },
        },
    },
    "edit_workspace_file": {
        "type": "function",
        "function": {
            "name": "edit_workspace_file",
            "description": (
                "DEFAULT tool to modify an EXISTING workspace file atomically via 'unified_diff' or minimal "
                "'edits' [{old_text, new_text}] instead of rewriting the whole file. "
                "Do NOT show ```diff blocks or create .diff files in chat unless the user explicitly asks for a diff."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "relative_path": {
                        "type": "string",
                        "description": "Relative path to the existing file in the conversation sandbox.",
                    },
                    "unified_diff": {
                        "type": "string",
                        "description": "Unified diff patch (@@ hunks with context, '-', '+') to apply atomically.",
                    },
                    "edits": {
                        "type": "array",
                        "description": "List of targeted replacements [{old_text, new_text, replace_all?}].",
                        "items": {
                            "type": "object",
                            "properties": {
                                "old_text": {"type": "string"},
                                "new_text": {"type": "string"},
                                "replace_all": {"type": "boolean"},
                            },
                            "required": ["old_text", "new_text"],
                        },
                    },
                    "scope": {
                        "type": "string",
                        "enum": ["output", "scratch"],
                        "description": "'output' (default) or 'scratch'.",
                    },
                    "display_in_chat": {
                        "type": "boolean",
                        "description": "Render updated file directly from disk into chat.",
                    },
                },
                "required": ["relative_path"],
            },
        },
    },
    "display_workspace_file": {
        "type": "function",
        "function": {
            "name": "display_workspace_file",
            "description": (
                "Render a workspace file (especially a Markdown report/summary generated by "
                "write_workspace_file or run_workspace_python) directly from disk into the user's chat "
                "bubble WITHOUT returning the file contents to the LLM context. Saves context and output "
                "tokens — prefer this over copying file content into your reply. After calling this tool, "
                "do NOT repeat the file content; only add a brief closing note if helpful."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "relative_path": {
                        "type": "string",
                        "description": "Relative file path inside the conversation sandbox (e.g. 'report.md').",
                    },
                    "scope": {
                        "type": "string",
                        "enum": ["output", "scratch"],
                        "description": "Sandbox area containing the file (default 'output').",
                    },
                    "max_chars": {
                        "type": "integer",
                        "description": "Maximum characters to display directly in chat (default 60000).",
                    },
                },
                "required": ["relative_path"],
            },
        },
    },
    "read_workspace_file": {
        "type": "function",
        "function": {
            "name": "read_workspace_file",
            "description": (
                "Read a UTF-8 text file from this conversation's sandboxed workspace ('output' "
                "or 'scratch'). Useful for inspecting intermediate scratch notes or saved outputs "
                "without keeping everything in chat context. Supports offset_chars and max_chars."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "relative_path": {
                        "type": "string",
                        "description": "Relative file path inside the conversation folder.",
                    },
                    "scope": {
                        "type": "string",
                        "enum": ["scratch", "output"],
                        "description": "Sandbox area to read from (default 'scratch').",
                    },
                    "offset_chars": {
                        "type": "integer",
                        "description": "Character offset to start reading from (default 0).",
                    },
                    "max_chars": {
                        "type": "integer",
                        "description": "Maximum characters to return in this chunk.",
                    },
                },
                "required": ["relative_path"],
            },
        },
    },
    "list_workspace_files": {
        "type": "function",
        "function": {
            "name": "list_workspace_files",
            "description": (
                "List files stored in this conversation's sandboxed workspace "
                "('all', 'output', or 'scratch')."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "scope": {
                        "type": "string",
                        "enum": ["all", "output", "scratch"],
                        "description": "Which workspace scope to list (default 'all').",
                    },
                },
                "required": [],
            },
        },
    },
    "read_external_file": {
        "type": "function",
        "function": {
            "name": "read_external_file",
            "description": (
                "Read-only access to a local file OUTSIDE the conversation workspace (supports UTF-8 text, CSV/TSV, FASTA/GFF/VCF, JSON, code, PDF, DOCX). "
                "ALWAYS prompts the user for explicit read-only authorization in the desktop app and synced browser extension unless already authorized for this conversation. "
                "Never use this to modify or delete files — access is strictly read-only. Always pass a clear `reason` explaining why you need to read the file."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Absolute local file path (or '~/...' path) outside the workspace.",
                    },
                    "reason": {
                        "type": "string",
                        "description": "Concise human-readable reason shown to the user in the authorization dialog.",
                    },
                    "offset_chars": {
                        "type": "integer",
                        "description": "Character offset to start reading from (default 0).",
                    },
                    "max_chars": {
                        "type": "integer",
                        "description": "Maximum characters to return in this chunk.",
                    },
                },
                "required": ["path", "reason"],
            },
        },
    },
    "list_external_directory": {
        "type": "function",
        "function": {
            "name": "list_external_directory",
            "description": (
                "Read-only listing of files and subdirectories inside a local directory OUTSIDE the conversation workspace. "
                "Prompts the user for explicit read-only authorization in the desktop app and synced browser extension unless already authorized for this conversation."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Absolute local directory path (or '~/...' path) outside the workspace.",
                    },
                    "reason": {
                        "type": "string",
                        "description": "Concise human-readable reason shown to the user in the authorization dialog.",
                    },
                    "max_entries": {
                        "type": "integer",
                        "description": "Maximum number of entries to list (default 80, max 200).",
                    },
                },
                "required": ["path", "reason"],
            },
        },
    },
    "write_external_file": {
        "type": "function",
        "function": {
            "name": "write_external_file",
            "description": "Write/append a UTF-8 file OUTSIDE workspace (requires per-call user approval).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Absolute local file path."},
                    "content": {"type": "string", "description": "UTF-8 content."},
                    "mode": {"type": "string", "enum": ["write", "append"], "description": "Write mode (default 'write')."},
                    "reason": {"type": "string", "description": "Reason shown to user."},
                },
                "required": ["path", "content", "reason"],
            },
        },
    },
    "run_workspace_python": {
        "type": "function",
        "function": {
            "name": "run_workspace_python",
            "description": (
                "Execute a sandboxed Python 3 script inside this conversation's workspace to analyze, "
                "filter, convert, summarize, or visualize imported/scratch data files (CSV, TSV, JSON, FASTA, GFF, VCF, etc.). "
                "The working directory (cwd) is scratch/<tab>/ (files imported from the browser are under 'inputs/<filename>'). "
                "Built-in matplotlib (MPLBACKEND=Agg) is available: write deliverable files and figures (high-DPI PNG / vector SVG) "
                "into os.environ['NAVIS_OUTPUT_DIR'] (outputs/<tab>/). Produced figures are automatically displayed inline in the chat; "
                "include returned 'markdown_link' entries verbatim for downloadable files."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "code": {
                        "type": "string",
                        "description": (
                            "Python 3 script to execute. Read workspace inputs via relative paths like 'inputs/data.csv' "
                            "(or os.environ['NAVIS_INPUT_DIR']) and save outputs into os.environ['NAVIS_OUTPUT_DIR']."
                        ),
                    },
                    "timeout_seconds": {
                        "type": "integer",
                        "description": "Optional execution timeout in seconds (5-120, default 120).",
                    },
                },
                "required": ["code"],
            },
        },
    },
    "check_installed_packages": {
        "type": "function",
        "function": {
            "name": "check_installed_packages",
            "description": (
                "Check whether specific Python or R packages are installed locally (and their versions) "
                "by keyword. Use on demand before assuming a niche package is available."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Package name or comma-separated keywords (e.g. 'DESeq2, clusterProfiler' or 'scanpy').",
                    },
                    "ecosystem": {
                        "type": "string",
                        "enum": ["all", "python", "r"],
                        "description": "Target runtime to search (default 'all').",
                    },
                },
                "required": ["query"],
            },
        },
    },
    "check_installed_bio_tools": {
        "type": "function",
        "function": {
            "name": "check_installed_bio_tools",
            "description": "Check installed local bioinformatics CLI tools (blastn, samtools, plink, seqkit, mafft, etc.) and shells.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Tool names/categories; empty scans all."},
                },
                "required": [],
            },
        },
    },
    "run_workspace_shell": {
        "type": "function",
        "function": {
            "name": "run_workspace_shell",
            "description": (
                "Run or save a .sh/.ps1/.R bio-tool script in workspace (cwd=scratch/<tab>/, $NAVIS_INPUT_DIR, $NAVIS_OUTPUT_DIR). "
                "Failed runs auto-save script + run_command in user_fallback for the user."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "script": {"type": "string", "description": "Shell/PowerShell/R script."},
                    "shell": {"type": "string", "enum": ["auto", "bash", "sh", "powershell", "r"], "description": "Interpreter (default 'auto')."},
                    "execute": {"type": "boolean", "description": "True to run; False to save only."},
                    "save_script_as": {"type": "string", "description": "Filename saved in outputs/."},
                    "timeout_seconds": {"type": "integer", "description": "Timeout (5-600s, default 120)."},
                },
                "required": ["script"],
            },
        },
    },
}


class AgentRuntime:
    """Plan -> Execute -> Observe loop."""

    def __init__(self, main_llm, skill_manager, mcp_manager, planner=None, cite_collector=None, log_fn=None,
                 plot_registry: Optional[Dict[str, Dict]] = None, plot_seq: int = 0,
                 reference_registry=None, evidence_store: Optional[EvidenceStore] = None,
                 conversation_id: str = "", tab_name: str = ""):
        self.main_llm = main_llm
        self.skill_manager = skill_manager
        self.conversation_id = str(conversation_id or "")
        self.tab_name = str(tab_name or "")
        self.mcp_manager = mcp_manager
        self.registry = None
        if planner is not None:
            # 兼容两种命名：IntentPlanner.registry（公开属性）或旧式 _registry（私有）。
            self.registry = getattr(planner, "registry", None) or getattr(planner, "_registry", None)
        self.planner = planner
        self._is_cancelled = False
        # cite_collector(metadata: dict) -> int : registers an online source for the
        # 'Cited Sources' UI block; returns a citation id or None.
        self.cite_collector = cite_collector
        # 会话级参考文献注册表（唯一编号来源）：由任务层创建并注入，本地 KB 文档、
        # 在线 MCP 来源与 cite_references 工具提交的条目共用同一编号空间。
        self.reference_registry = reference_registry
        # 会话级逐字证据库：收集工具结果 / KB chunk 中的原文，用于校验并强制
        # cite_references 提交的 snippet 为来源逐字内容（未注入时本地兜底）。
        self.evidence_store = evidence_store or EvidenceStore()
        #: 取全文通道，由任务层注入：``waiter(payload) -> (ok, path, note)``。付费墙
        #: 论文需要用户下载 PDF 时调用；任务层在此挂起本线程并弹窗，拿到文件后唤醒
        #: （见 :mod:`src.core.fulltext_bridge`）。无界面调用（子 Agent）时为 None。
        self.fulltext_waiter = None
        #: 工作区外只读文件授权通道，由任务层注入：``waiter(payload) -> (approved, scope, note)``。
        self.external_read_waiter = None
        self.external_write_waiter = None
        #: 开发者自检用：为真时取全文**不读也不写** DOI↔本地 PDF 关联。
        #:
        #: 自检要反复演练同一条链路，若把"这篇 = 这份文件"记进关联表，第二次点按钮
        #: 就会直接命中本地副本、不再走"请用户交文件"，等于把要测的环节跳过去了。
        #: 正常对话保持 False：关联是为了减少重复索取。
        self.fulltext_link_exempt = False
        #: 本轮的用户问题（``run()`` 每次刷新）：抽取子代理据此判断该从全文里挑什么。
        self.current_query = ""
        # log_fn(level: str, msg: str) : optional logger hook (e.g. ChatTask.send_log)
        self.log_fn = log_fn or (lambda level, msg: None)
        # plot_id -> {script_path, code_path, data_path, chart_title, chart_type,
        #             columns, column_types, preview, total_rows, extra_packages}
        # 记录会话内已绘制的图，供 modify_chart 工具按 plot_id 定位并重绘。
        # 可跨轮次注入（由调用方传入上一轮缓存），且每次新图注册都会落盘
        # （plot_registry.json），因此即使进程重启、runtime 重建也能恢复。
        self._plot_registry: Dict[str, Dict] = dict(plot_registry or {})
        # 本轮生成任务的 token 用量统计（真实 provider usage 优先，估算兜底）。
        # prompt_tokens 为每次 LLM 调用重发的全部上下文之和（计费视角累计），
        # completion_tokens 含各步工具调用输出与最终流式回答。
        self.last_usage = {"prompt_tokens": 0, "completion_tokens": 0, "estimated": False}
        self._usage_lock = threading.Lock()
        self._tool_result_cache: Dict[Tuple[str, str], str] = {}
        self._query_translation_cache: Dict[str, str] = {}
        self._tool_cache_lock = threading.Lock()
        # 按主模型上下文窗口动态推导治理预算：litellm 自带的模型元数据
        # （model_cost，含 max_input_tokens）优先，内置家族表兜底，使
        # DeepSeek(1M) / GPT / Gemini / Qwen / 本地小模型各按
        # 自身容量执行截断与淘汰，而非套用固定阈值。
        # 窗口来源：用户声明（provider 配置 context_window）→ 运行时实测（能力表）
        # → 静态推断（litellm/家族表）→ 保守默认；合成点见 src.core.model_capabilities。
        _model_name = str(getattr(self.main_llm, "model_name", "") or "")
        _base_url = str(getattr(self.main_llm, "base_url", "") or "")
        _declared = (getattr(self.main_llm, "config_data", None) or {}).get("context_window")
        _ctx_window, _window_source = resolve_window(_model_name, _base_url, _declared)
        self._context_window = _ctx_window
        _budgets = derive_context_budgets(_ctx_window)
        self._tool_result_chars = _budgets["tool_result_chars"]
        self._tool_token_budget = _budgets["tool_token_budget"]
        logger.info("Context budgets derived from model '%s': window=%d tokens (source=%s), "
                    "tool_result_chars=%d, tool_token_budget=%d",
                    _model_name or "<unknown>", _ctx_window, _window_source,
                    self._tool_result_chars, self._tool_token_budget)
        self._plot_seq = int(plot_seq) if plot_seq else (max((int(k.split("_")[-1]) for k in self._plot_registry if k.startswith("plot_")), default=0) if self._plot_registry else 0)

    # ------------------------------------------------------------------ #
    #  Public entry
    # ------------------------------------------------------------------ #
    def run(
        self,
        query: str,
        rag_messages: List[Dict],
        system_prompt: str,
        candidate_tools: List[Dict],
        emit_token: Callable[[str], None],
        is_cancelled: Callable[[], bool],
        max_iterations: int = MAX_ITERATIONS,
        evidence_unsupported: Optional[Callable[[str], List[str]]] = None,
    ) -> str:
        """
        Drive the agent loop and return the final generated text.

        Args:
            query:             the (translated) user query.
            rag_messages:      message history + system prompt (index 0) + user content.
            system_prompt:     the base system prompt. Reserved for reference; the tool
                               directive is injected by the caller via the system message
                               (dynamic_tool_prompt), so the runtime never mutates user
                               content (which may be multimodal).
            candidate_tools:   the raw schemas to expose to the model.
            emit_token:        UI stream callback.
            is_cancelled:      cancellation probe.
            max_iterations:    hard safety cap on tool-calling rounds.
            evidence_unsupported: 判定入口（见 src.core.evidence_gate），给定候选正文
                               返回"高风险却没有编号"的段落。非空时**不直接收尾**，而是
                               再给模型一轮去补引用/取全文（上限 EVIDENCE_MAX_RETRIES），
                               本轮之后仍无来源的段落才由任务层标"（未核实）"。
        """
        self._is_cancelled = False
        #: 本轮的用户问题：抽取子代理要按"用户到底问了什么"决定从全文里挑哪些内容。
        self.current_query = str(query or "").strip()
        # 同一轮内重复的检索/阅读调用直接复用结果：真人不会把同一条检索
        # 原样重跑五遍；这也能避免模型陷入"搜索 -> 再搜索"的机器式循环。
        self._tool_result_cache: Dict[Tuple[str, str], str] = {}
        #: 本轮内"非英文检索式 -> 英文"的翻译缓存（见 :meth:`_translate_query`）。
        self._query_translation_cache: Dict[str, str] = {}
        #: 本轮写入 outputs/<tab>/ 的工作区产物记录，用于收尾自动补充可点击文件与目录超链接。
        self._turn_workspace_outputs: List[Dict[str, str]] = []
        #: 本轮绕过模型直投对话的工作区文件展示块，防止草稿重试误清。
        self._turn_displayed_blocks: List[str] = []
        full_response_cache: List[str] = []
        #: 工具调用步骤里"我先检索一下"式的自我叙述。它属于过程，不属于回答；
        #: 收尾时统一折进工具过程面板（见 :meth:`_compose_final_text`）。
        narration: List[str] = []

        def _emit(tok: str):
            full_response_cache.append(tok)
            emit_token(tok)

        def _final_text() -> str:
            """收尾文本：把工具调用步骤的叙述折进 mcp_process，而不是留在正文。"""
            return _fold_narration("".join(full_response_cache), narration)

        # Fresh working copy; never mutate the caller's message list.
        # NOTE: the tool directive is already injected into the system prompt by
        # the caller (dynamic_tool_prompt). We must NOT prepend to messages[-1]
        # because its content may be a multimodal list, not a plain string.
        messages = [dict(m) for m in rag_messages]

        # Local mutable copy of the candidate tools. Each round we refresh the
        # modify_chart description with the CURRENT plot catalog so the LLM can
        # distinguish one chart from another (semantic labels) when it decides
        # which plot_id to modify — this is how a single conversation can draw
        # multiple visualizations and keep them mapped to the right requirement.
        # Deep-copy so we never mutate the caller's / shared _ALWAYS_TOOLS dicts.
        candidate_tools = copy.deepcopy(list(candidate_tools or []))

        iterations = 0
        plot_leak_retries = 0
        evidence_rounds = 0
        while iterations < max_iterations:
            if is_cancelled():
                self._emit_cancel_notice(_emit)
                break
            iterations += 1

            # Keep the modify_chart schema's plot_id description in sync with the
            # current set of charts (grows as charts are drawn within this run).
            self._refresh_modify_chart_tools(candidate_tools)

            response = self._llm_step(messages, candidate_tools, _emit, is_cancelled)
            tool_calls = self._extract_tool_calls(response)
            reasoning = (response or {}).get("reasoning_content", "") or ""
            content = (response or {}).get("content", "") or ""

            # reasoning 已在 _llm_step 流式阶段实时透出（<think> 包裹 + 展示
            # 截断），此处不再重复 emit

            # No tools requested -> final answer text.
            if not tool_calls:
                if content:
                    is_error_resp = bool(response.get("_is_error"))
                    if not is_error_resp:
                        try:
                            from src.core.llm_errors import has_error_panel
                            is_error_resp = has_error_panel(content)
                        except Exception:
                            is_error_resp = False
                    # Reasoning 模型可能把 plot_chart 的参数以纯文本“泄漏”到答案里，
                    # 而不是真正调用工具。检测到后强制它调用 plot_chart 重新绘图。
                    if (
                        not is_error_resp
                        and plot_leak_retries < 2
                        and self._has_tool(candidate_tools, "plot_chart")
                        and self._looks_like_plot_leak(content)
                    ):
                        plot_leak_retries += 1
                        self.log_fn(
                            "WARN",
                            "Detected plot parameter leak; forcing a plot_chart tool call.",
                        )
                        messages.append({"role": "assistant", "content": content})
                        messages.append({
                            "role": "user",
                            "content": (
                                "[System Notification: You described chart parameters in plain text "
                                "instead of calling the plot_chart tool. Invoke the plot_chart tool NOW "
                                "to render the figure. If native function calling is unavailable, output "
                                "exactly this JSON block and nothing else:\n"
                                "```json {\"name\": \"plot_chart\", \"arguments\": {\"chart_type\": \"bubble\", \"data\": \"[...]\", \"x\": \"...\", \"y\": \"...\"}} ```]"
                            ),
                        })
                        _emit("[CLEAR_SEARCH]")
                        _emit("[START_LLM_NETWORK]")
                        continue

                    # 证据门禁的前置一轮：这些段落有高风险信号却没有编号，照原样交付
                    # 就是"没法核对"。与其只在事后贴"（未核实）"，不如现在花一轮让模型
                    # 去补来源——取全文的工具（含付费墙的 request_fulltext）仍在手边。
                    # 只有这一轮之后仍无来源的段落，才由任务层标记。
                    if (not is_error_resp
                            and evidence_unsupported is not None
                            and evidence_rounds < EVIDENCE_MAX_RETRIES):
                        unsourced = [p for p in (evidence_unsupported(content) or []) if p.strip()]
                        if unsourced:
                            evidence_rounds += 1
                            self.log_fn(
                                "INFO",
                                f"Evidence gate: {len(unsourced)} paragraph(s) carry no "
                                "source; running one sourcing round before finalizing.")
                            _ev_msg = {"role": "assistant", "content": content}
                            if response.get("_gemini_thought_signature"):
                                _ev_msg["_gemini_thought_signature"] = response["_gemini_thought_signature"]
                            if response.get("_gemini_model_parts"):
                                _ev_msg["_gemini_model_parts"] = response["_gemini_model_parts"]
                            messages.append(_ev_msg)
                            messages.append({"role": "user",
                                             "content": _evidence_round_notice(unsourced,
                                                                              candidate_tools)})
                            # 草稿作废：屏幕与返回缓存一起清，否则"草稿 + 定稿"会拼成
                            # 两段正文（UI 已收到 [CLEAR_SEARCH] 清空气泡）。
                            full_response_cache.clear()
                            _emit("[CLEAR_SEARCH]")
                            _emit("[START_LLM_NETWORK]")
                            continue

                    _emit("[CLEAR_SEARCH]")
                    # 真流式路径（_llm_step_stream）正文已实时上屏，跳过回放；
                    # 仅非流式回退路径（provider 不支持流式工具调用、正文整块
                    # 产出）才用轻量打字机回放补足视觉平滑。
                    if is_error_resp:
                        if not response.get("_live_streamed"):
                            _emit(content)
                    elif not response.get("_live_streamed"):
                        self._stream_final_text(content, _emit, is_cancelled)
                    if not is_error_resp:
                        _ws_footer = self._build_workspace_outputs_footer("".join(full_response_cache))
                        if _ws_footer:
                            _emit(_ws_footer)
                    self._finalize_usage("".join(full_response_cache))
                    return _final_text()
                # Empty answer with no tool calls: force the model to produce a
                # real final answer instead of returning an empty response.
                messages.append({
                    "role": "user",
                    "content": (
                        "[System Notification: You did not produce any output. Analyze the conversation "
                        "and answer the user's original query now. FINAL OUTPUT RULE: You MUST NOT invoke "
                        "any tools. Output your final response directly in plain Markdown.]"
                    ),
                })
                _emit("[CLEAR_SEARCH]")
                _emit("[START_LLM_NETWORK]")
                self._compact_tool_history(messages)
                for token in self._final_stream(messages, [], is_cancelled):
                    _emit(token)
                _ws_footer = self._build_workspace_outputs_footer("".join(full_response_cache))
                if _ws_footer:
                    _emit(_ws_footer)
                self._finalize_usage("".join(full_response_cache))
                return _final_text()

            # 工具调用步骤的正文通常是"接下来我要查什么"的叙述：记下来，
            # 收尾时折进过程面板（见 _final_text），不留在回答里。例外是只调用
            # 收尾型工具的那一轮——模型先写完答案，再补引用或生成追问，
            # 这轮的正文是答案本体，折起来用户就看不到答案了。
            if content.strip() and not _only_closing_tools(tool_calls):
                narration.append(content)

            # Execute requested tools, then loop back to the model.
            assistant_msg = self._assistant_tool_msg(content, reasoning, tool_calls)
            if response.get("_gemini_thought_signature"):
                assistant_msg["_gemini_thought_signature"] = response["_gemini_thought_signature"]
            if response.get("_gemini_model_parts"):
                assistant_msg["_gemini_model_parts"] = response["_gemini_model_parts"]
            messages.append(assistant_msg)
            self._execute_tool_calls(tool_calls, messages, _emit, is_cancelled)

            # Human-in-the-loop: ask_user pauses the run DETERMINISTICALLY.
            # The question card is already on screen. The pause must be
            # mechanical — relying on the model to "stop by itself" fails in
            # practice (models ignore the instruction and keep calling
            # retrieval tools), so the run ends here unconditionally.
            if any((tc.get("function") or {}).get("name") == "ask_user"
                   for tc in tool_calls):
                self.log_fn("INFO", "ask_user triggered; pausing run for user input.")
                _icon = _rich_text_icon_uri("pause_circle")
                _icon_tag = (f"<img src='{_icon}' width='14' height='14' "
                             f"style='vertical-align: middle;' /> ") if _icon else ""
                _emit(
                    "\n\n---\n"
                    f"{_icon_tag}"
                    f"<i>{tr('Paused for your input — answer the question card above and the task will continue.')}</i>\n"
                )
                self._finalize_usage("".join(full_response_cache))
                return _final_text()

        # Loop exhausted: force a final plain-text answer.
        if not messages or messages[-1].get("role") != "tool":
            messages.append({
                "role": "user",
                "content": (
                    "[System Notification: Tool execution limit reached. Analyze the tool results "
                    "above and answer the user's original query. FINAL OUTPUT RULE: You MUST NOT "
                    "invoke any more tools. Output your final response directly in plain Markdown.]"
                ),
            })
        else:
            messages[-1]["content"] = messages[-1]["content"] + (
                "\n\n[System Notification: Tool execution limit reached. Analyze the tool results "
                "above and answer the user's original query. FINAL OUTPUT RULE: You MUST NOT "
                "invoke any more tools. Output your final response directly in plain Markdown.]"
            )

        _emit("[CLEAR_SEARCH]")
        _emit("[START_LLM_NETWORK]")
        self._compact_tool_history(messages)
        for token in self._final_stream(messages, candidate_tools, is_cancelled):
            _emit(token)
        _ws_footer = self._build_workspace_outputs_footer("".join(full_response_cache))
        if _ws_footer:
            _emit(_ws_footer)
        self._finalize_usage("".join(full_response_cache))
        return _final_text()

    # ------------------------------------------------------------------ #
    #  Step / observe helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _cleared_placeholder(name: str, content: str) -> str:
        """结果被移出上下文时的占位文本。

        ``_compact_tool_history`` 与回填阶段的预算降级共用同一文案：模型看到
        "已清理"就该重新调用工具，两处用不同措辞会让它误判数据仍然可用。
        """
        text = str(content or "")
        excerpt = text[:200].replace("\n", " ")
        return (
            f"{_TOOL_RESULT_CLEARED_TAG} [{name}] "
            f"original {len(text)} chars. Head excerpt: {excerpt}..."
            "\n(Data removed from context; call the tool again if you need it.)"
        )

    def _compact_tool_history(self, messages: List[Dict]) -> None:
        """多步工具循环中的旧工具结果清理（就地替换为占位摘要）。

        触发条件：全部 ``role=tool`` 消息的 token 估算总量超过
        ``_TOOL_CONTEXT_TOKEN_BUDGET``。从最旧的未清理条目开始替换，
        始终跳过最近 ``_TOOL_RESULT_KEEP_RECENT`` 条原文；以占位符前缀
        识别已清理条目，保证每步 LLM 调用前重复调用幂等无副作用。
        占位摘要保留工具名、原始长度与头部摘录，并提示模型需要数据时
        重新调用工具获取。
        """
        tool_msgs = [m for m in messages
                     if m.get("role") == "tool" and isinstance(m.get("content"), str)]
        if not tool_msgs:
            return
        total = estimate_message_tokens(tool_msgs)
        budget = self._tool_token_budget
        if total <= budget:
            return
        keep_ids = {id(m) for m in tool_msgs[-_TOOL_RESULT_KEEP_RECENT:]}
        cleared = 0
        for m in tool_msgs:
            if total <= budget:
                break
            if id(m) in keep_ids or m["content"].startswith(_TOOL_RESULT_CLEARED_TAG):
                continue
            content = m["content"]
            placeholder = self._cleared_placeholder(m.get("name", "tool"), content)
            total -= estimate_tokens(content) - estimate_tokens(placeholder)
            m["content"] = placeholder
            cleared += 1
        if cleared:
            logger.info("Compacted %d stale tool result(s) to save context "
                        "(tool-token budget=%d).", cleared, budget)

    @staticmethod
    def _strip_stale_reasoning(messages: List[Dict]) -> None:
        """剥除所有 assistant 消息中的思维链（reasoning_content），不回传上下文。

        与 DeepSeek / Qwen 等推理模型的官方约定一致：思维链只属于产生它的
        那一轮（UI 已流式展示），下一轮请求不再拼接——既节约 token，也避免
        部分 provider 对回传 reasoning_content 返回 400 错误。
        """
        for m in messages:
            if m.get("role") == "assistant" and "reasoning_content" in m:
                m.pop("reasoning_content", None)

    def _accumulate_usage(self, messages: List[Dict], response) -> None:
        """累计单次 LLM 调用的 token 用量（真实 usage 优先，估算兜底；线程安全）。"""
        usage = None
        if isinstance(response, dict):
            usage = response.pop("_usage", None)
        lock = getattr(self, "_usage_lock", None)
        if usage:
            p_tok = int(usage.get("prompt_tokens") or 0)
            c_tok = int(usage.get("completion_tokens") or 0)
            if lock is not None:
                with lock:
                    self.last_usage["prompt_tokens"] += p_tok
                    self.last_usage["completion_tokens"] += c_tok
            else:
                self.last_usage["prompt_tokens"] += p_tok
                self.last_usage["completion_tokens"] += c_tok
            return
        est_p = estimate_message_tokens(messages)
        est_c = 0
        if isinstance(response, dict):
            txt = (response.get("content") or "") + (response.get("reasoning_content") or "")
            est_c = estimate_tokens(txt)
        if lock is not None:
            with lock:
                self.last_usage["estimated"] = True
                self.last_usage["prompt_tokens"] += est_p
                self.last_usage["completion_tokens"] += est_c
        else:
            self.last_usage["estimated"] = True
            self.last_usage["prompt_tokens"] += est_p
            self.last_usage["completion_tokens"] += est_c

    def _finalize_usage(self, final_text: str) -> None:
        """把最终流式回答的 completion token 计入统计。

        流式接口不回传 usage，此处按 token 估算兜底（计入 estimated 标记）。
        """
        self.last_usage["estimated"] = True
        self.last_usage["completion_tokens"] += estimate_tokens(final_text)

    def _llm_step(self, messages: List[Dict], tools: List[Dict],
                  emit_token: Optional[Callable[[str], None]] = None,
                  is_cancelled: Optional[Callable[[], bool]] = None) -> Dict:
        # 发送前执行上下文治理（均幂等）：旧工具结果淘汰 + 思维链剥除。
        self._compact_tool_history(messages)
        self._strip_stale_reasoning(messages)
        kwargs = {"messages": messages, "tools": tools, "tool_choice": "auto"} if tools else {"messages": messages}
        response = None
        #: 本步是否已向界面吐过 token。上下文超限必定发生在 prefill 阶段（还没有
        #: 任何输出），但流式路径的其它失败可能发生在半途——那种情况重试会把已显示的
        #: 内容再说一遍，因此只在"一个字都没吐"时才允许压缩重试。
        streamed_any = False

        def _stream_emit(text: str) -> None:
            nonlocal streamed_any
            streamed_any = True
            emit_token(text)

        if emit_token is not None:
            try:
                response = self._invoke_with_overflow_retry(
                    kwargs,
                    lambda kw: self._llm_step_stream(kw, _stream_emit),
                    can_retry=lambda: not streamed_any)
            except Exception as e:
                # 流式路径异常（provider 不支持流式工具调用等）：回退非流式
                # 完整调用，保证结果正确；重复计费由异常场景兜底接受
                logger.warning(f"Streamed LLM step failed; falling back to blocking chat: {e}")
        if response is None:
            # 展开成关键字参数：``chat(messages, ...)`` 的第一个位置参数是消息列表，
            # 而这里的契约是"把整个 kwargs 交给被调方"。按位置传 dict 会让
            # ``_process_messages`` 把 dict 的键当成消息去 ``m.copy()``，报
            # "'str' object has no attribute 'copy'"——子 Agent 第一次调用就失败，
            # 全文阅读于是退回"正文前 4000 字"的兜底，简报质量明显下降。
            response = self._invoke_with_overflow_retry(kwargs, lambda kw: self.main_llm.chat(**kw))
            # 非流式回退路径：正文由主循环打字机回放（_stream_final_text），但思维链
            # 若不在此补齐，该路径下 Reasoning 面板会整段缺失——与真流式路径的展示
            # 口径不一致。此处一次性 emit 整块 reasoning（折叠格式与截断策略同流式）。
            if emit_token is not None and isinstance(response, dict):
                reasoning = response.get("reasoning_content") or ""
                if self._emit_reasoning_block(reasoning, emit_token):
                    logger.info(
                        "Non-stream fallback: emitted reasoning block (%d chars) for display.",
                        len(reasoning),
                    )
        self._accumulate_usage(kwargs["messages"], response)
        return response

    def _invoke_with_overflow_retry(self, kwargs: Dict, invoke: Callable[[Dict], Dict],
                                    can_retry: Optional[Callable[[], bool]] = None) -> Dict:
        """执行一次 LLM 调用；上下文超限则压缩历史后重试一次（唯一实现）。

        provider 报上下文超限是**唯一**能证明"它认为上下文太长"的信号，而我们对窗口
        的估计可能偏大（自建网关的模型名识别不出，落回兜底默认：远程 300K / 本地 32K；
        或静态元数据滞后）。
        此时把最旧的历史砍掉再试一次，比直接把错误甩给用户有用得多。

        重试只做一次：压缩后仍超限说明真实上限比我们能推断的更小，继续硬试只是重复
        失败——provider 报错文案里的真值已被记入能力表（llm_impl 侧），下一轮预算
        会自动收紧。
        """
        # 函数内导入：判定逻辑与错误解析同在 llm_impl（那里是 provider 文案解析
        # 的唯一归属地），模块级 import 会让本模块与 llm_impl 互相牵连。
        from src.core.llm_impl import is_context_overflow_error
        try:
            return invoke(kwargs)
        except Exception as e:
            if not is_context_overflow_error(e) or (can_retry is not None and not can_retry()):
                raise
            trimmed = self._shrink_step_messages(kwargs.get("messages") or [])
            if trimmed is None:
                raise
            logger.warning("Context window exceeded; retrying this step with a trimmed "
                           "history (%d -> %d messages).",
                           len(kwargs.get("messages") or []), len(trimmed))
            kwargs["messages"] = trimmed
            return invoke(kwargs)

    def _shrink_step_messages(self, messages: List[Dict]) -> Optional[List[Dict]]:
        """上下文超限应急压缩：丢掉最旧的非 system 消息，保留最新一整轮对话。

        返回压缩后的列表；当已经无处可砍（只剩 system + 最新一轮）时返回 ``None``，
        表示"再试也没意义"。工具消息与其配对的 assistant.tool_calls 必须一起丢，
        否则消息序列不合法（缺 tool 响应 / 悬空 tool_call_id）。
        """
        if len(messages) <= 2:
            return None
        head = [m for m in messages if m.get("role") == "system"]
        body = [m for m in messages if m.get("role") != "system"]
        if len(body) <= 1:
            return None
        # 保留最后一轮：从尾部往前找到最近的 user 消息，其后（含）全部保留
        keep_from = len(body) - 1
        for idx in range(len(body) - 1, -1, -1):
            if body[idx].get("role") == "user":
                keep_from = idx
                break
        else:
            keep_from = max(0, len(body) - 2)
        trimmed = head + body[keep_from:]
        if len(trimmed) >= len(messages):
            return None
        return trimmed

    def _llm_step_stream(self, kwargs: Dict, emit_token: Callable[[str], None]) -> Dict:
        """流式执行一步 Agent LLM 调用。

        - reasoning delta 实时 emit（``<think>`` 包裹 + 展示截断），长思考
          阶段用户可见，消除非流式整块等待的干等感；
        - content delta 实时 emit（真流式）：LLM 产出的正文 token 逐段透传
          给 UI，最终答案生成期间用户实时可见，不再等待整轮结束后假打字机
          回放。透传前先经 :class:`src.core.tool_call_leak.ToolCallStreamFilter`
          暂扣"文本形态工具调用"——没有原生 function-calling 的推理模型按提示词
          把工具调用写成 ```` ```json {"name": ..., "arguments": {...}} ``` ````，
          这类片段一旦照直上屏就会永久留在气泡里（表现为"每轮回答末尾夹着一段
          JSON"）。**只有显示被扣下**：``content_parts`` 照旧累积，仍交给
          :meth:`_extract_tool_calls` 解析执行。流结束后调用方按
          ``_live_streamed`` 标记跳过重复回放；
        - 返回与 chat() 结构一致的完整 response dict。
        """
        reasoning_parts: List[str] = []
        content_parts: List[str] = []
        response: Dict = {}
        think_open = False
        truncated = False
        live_text = False
        # 显示侧暂扣器：文本形态的工具调用不上屏（缓冲内容不受影响）。
        leak_filter = ToolCallStreamFilter()
        try:
            for ev in self.main_llm.stream_chat_events(**kwargs):
                ev_type = ev.get("type")
                if ev_type == "reasoning":
                    text = ev.get("text") or ""
                    reasoning_parts.append(text)
                    if not think_open:
                        emit_token(THINK_OPEN_TAG + "\n")
                        think_open = True
                    if not truncated:
                        if sum(map(len, reasoning_parts)) <= _MAX_REASONING_CHARS:
                            emit_token(text)
                        else:
                            emit_token(_REASONING_TRUNCATION_NOTE)
                            truncated = True
                elif ev_type == "text":
                    text = ev.get("text") or ""
                    content_parts.append(text)
                    # 正文 token 真流式上屏。首个正文前若 <think> 仍开启，
                    # 先闭合思考块，避免正文被吞进 think 区间渲染异常。
                    if text:
                        if think_open:
                            emit_token("\n" + THINK_CLOSE_TAG + "\n\n")
                            think_open = False
                        released = leak_filter.feed(text)
                        if released:
                            emit_token(released)
                            live_text = True
                elif ev_type == "final":
                    response = ev.get("response") or {}
        finally:
            # 任何异常路径都保证闭合思考块，避免 UI 残留未闭合块
            if think_open:
                emit_token("\n" + THINK_CLOSE_TAG + "\n\n")
            # 轮末必须放出暂扣内容：确认是工具调用的已被丢弃，其余（含收尾仍未
            # 闭合的片段）原样上屏——暂扣只能是延迟显示，绝不能吞掉正文。
            tail = leak_filter.flush()
            if tail:
                emit_token(tail)
                live_text = True

        content = "".join(content_parts)
        raw_final_content = (
            str(response.get("content") or "") if isinstance(response, dict) else ""
        )
        is_err_content = False
        if not content and raw_final_content:
            # stream_chat_events 在尚未吐出任何 text 事件时就捕获异常，会把错误文本
            # 直接放在 final.response["content"] 中；若覆盖成 "" 会被 run() 误判为空回答。
            content = raw_final_content
            is_err_content = self._is_error_token(content)
            if is_err_content:
                content = self._format_error(content)
        elif (
            content
            and len(raw_final_content) > len(content)
            and raw_final_content.startswith(content)
            and self._is_error_token(raw_final_content[len(content):])
        ):
            err_panel = self._format_error(raw_final_content[len(content):])
            content = content + err_panel
            is_err_content = True
            if live_text:
                emit_token(err_panel)
        elif content and self._is_error_token(content):
            # 流式错误文本转统一错误面板（与 _final_stream 相同的处理路径）
            content = self._format_error(content)
            is_err_content = True

        if response:
            # 以缓冲内容为准（错误映射/停止标记已同步进缓冲）
            response["content"] = content
            if is_err_content:
                response["_is_error"] = True
            response.setdefault("reasoning_content", "".join(reasoning_parts))
            response.setdefault("role", "assistant")
        else:
            # 生成器未产出 final（异常兜底）：用已收集内容组装
            response = {
                "content": content,
                "reasoning_content": "".join(reasoning_parts),
                "role": "assistant",
            }
            if is_err_content:
                response["_is_error"] = True
        # 真流式标记：本轮正文已实时上屏，主循环据此跳过打字机回放，
        # 防止最终答案显示两遍。
        response["_live_streamed"] = live_text
        return response

    @staticmethod
    def _emit_reasoning_block(reasoning: str, emit_token: Callable[[str], None]) -> bool:
        """把整段思维链以 ``<think>`` 折叠块一次性 emit 给 UI。

        仅非流式回退路径使用：真流式路径逐 delta 实时透出，回退路径（provider
        不支持流式工具调用）只能拿到整块 reasoning，此处补齐，避免该路径下
        Reasoning 面板整段缺失。展示长度受 ``_MAX_REASONING_CHARS`` 约束，超限
        截断，与真流式路径保持同一展示策略。

        **必须闭合**：结束标记一旦缺失，含义就完全不同——UI 会把标记之后的
        一切（含随后流式上屏的正文本体）当作"未闭合的思考链"折进 Reasoning
        面板，而下游所有"成对剥离"的逻辑（导出、引用扫描、子任务合成）也会
        全部失配，把思考原文当正文处理。

        Returns:
            是否实际 emit 了思考块（reasoning 为空时返回 ``False``）。
        """
        text = (reasoning or "").strip()
        if not text:
            return False
        emit_token(THINK_OPEN_TAG + "\n")
        if len(text) <= _MAX_REASONING_CHARS:
            emit_token(text)
        else:
            emit_token(text[:_MAX_REASONING_CHARS])
            emit_token(_REASONING_TRUNCATION_NOTE)
        emit_token("\n" + THINK_CLOSE_TAG + "\n\n")
        return True

    @staticmethod
    def _has_tool(tools: List[Dict], name: str) -> bool:
        """Return True when ``name`` is present in the candidate tool list."""
        return name in _tool_names(tools)

    @staticmethod
    def _looks_like_plot_leak(content: str) -> bool:
        """Detect a reasoning model leaking plot_chart parameters as plain text.

        A chart-parameter leak is characterized by content that starts with a
        chart-type value (bubble/bar/scatter/volcano/heatmap) and contains a JSON
        data array. Such output is never a legitimate final answer, so the caller
        forces a real plot_chart tool invocation instead of returning it verbatim.
        """
        text = (content or "").strip()
        if not text or len(text) > _MAX_REASONING_CHARS:
            return False
        chart_types = ("bubble", "bar", "scatter", "volcano", "heatmap")
        first_line = text.splitlines()[0].strip().lower()
        if first_line not in chart_types:
            return False
        return bool(re.search(r"\[\s*\{.*?\}\s*\]", text, re.DOTALL))

    def _extract_tool_calls(self, response: Dict) -> List[Dict]:
        """收集本轮要执行的工具调用：原生调用 + 正文里的文本形态调用。

        两者**同时**收，按 (工具名, 参数) 去重合并。早期实现一旦发现原生调用就直接
        返回，把同一响应正文里的文本形态调用整段丢掉：它不会执行（引用注册不上、
        正文里的内联 key 被当作未注册 key 删掉），却仍会留在气泡里——这正是
        "别的引用都正常、只有某一条不对"的来源。
        """
        native = self._collect_native_tool_calls(response)
        content = (response or {}).get("content", "") or ""
        # 文本形态（fallback 协议）：正文里的 JSON / JSONL。
        text_calls = self._parse_text_tool_calls(content)
        if not text_calls:
            # XML / DSML invoke tags (reasoning models)。
            text_calls = self._parse_xml_tool_blocks(content)
        if not native:
            return text_calls
        if not text_calls:
            return native
        merged, extra = self._merge_tool_calls(native, text_calls)
        logger.debug(
            "Tool calls: %d native + %d text-form -> %d to execute (%d deduped).",
            len(native), len(text_calls), len(merged), len(text_calls) - len(extra),
        )
        return merged

    @staticmethod
    def _collect_native_tool_calls(response: Dict) -> List[Dict]:
        """把 provider 返回的原生 ``tool_calls`` 归一化成内部结构。"""
        raw = (response or {}).get("tool_calls")
        if not raw:
            return []
        calls = []
        for tc in raw:
            if hasattr(tc, "model_dump"):
                calls.append(tc.model_dump())
            elif isinstance(tc, dict):
                calls.append(tc)
            else:
                calls.append({
                    "id": getattr(tc, "id", f"call_{uuid.uuid4().hex[:8]}"),
                    "type": getattr(tc, "type", "function"),
                    "function": {
                        "name": getattr(getattr(tc, "function", None), "name", "unknown"),
                        "arguments": getattr(getattr(tc, "function", None), "arguments", "{}"),
                    },
                })
        return calls

    @classmethod
    def _merge_tool_calls(cls, native: List[Dict], text_calls: List[Dict]) -> Tuple[List[Dict], List[Dict]]:
        """原生调用在前，追加正文里未被原生覆盖的调用。

        Returns:
            ``(合并结果, 新追加的调用)``。
        """
        seen = {cls._tool_call_fingerprint(call) for call in native}
        extra: List[Dict] = []
        for call in text_calls:
            fingerprint = cls._tool_call_fingerprint(call)
            if fingerprint in seen:
                continue
            seen.add(fingerprint)
            extra.append(call)
        return native + extra, extra

    @staticmethod
    def _tool_call_fingerprint(call: Dict) -> str:
        """调用指纹：``arguments`` 在原生调用里是 JSON 字符串，先解析再归一化。"""
        function = call.get("function") or {}
        arguments = function.get("arguments", "{}")
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except (json.JSONDecodeError, ValueError):
                pass
        return tool_call_fingerprint({"name": function.get("name"), "arguments": arguments})

    @staticmethod
    def _parse_text_tool_calls(content: str) -> List[Dict]:
        """正文里的文本形态工具调用（fallback 协议）。

        边界判定与剥离口径共用 ``src/core/tool_call_leak.py``：``snippet`` 里出现
        ``{}`` 乃至 ```` ``` ```` 都不会再截断该调用。
        """
        calls: List[Dict] = []
        for data in iter_tool_call_objects(content):
            args = data.get("arguments")
            if args is None:
                args = data.get("parameters", data.get("input"))
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except (json.JSONDecodeError, ValueError):
                    args = {}
            if not isinstance(args, dict):
                args = {}
            calls.append({
                "id": f"call_{uuid.uuid4().hex[:12]}",
                "type": "function",
                "function": {"name": data["name"], "arguments": json.dumps(args, ensure_ascii=False)},
            })
        return calls

    @staticmethod
    def _parse_xml_tool_blocks(content: str) -> List[Dict]:
        calls = []
        for m in re.finditer(r'<｜DSML｜invoke name=["\'](.*?)["\'](?:>(.*?)</｜DSML｜invoke>| />)', content, re.DOTALL):
            name, args_raw = m.group(1), m.group(2) or ""
            arg_dict = {}
            for p in re.finditer(r'<｜DSML｜parameter name=["\'](.*?)["\'][^>]*>(.*?)</｜DSML｜parameter>',
                                 args_raw, re.DOTALL):
                val = p.group(2).strip()
                if val.lower() == "true":
                    val = True
                elif val.lower() == "false":
                    val = False
                arg_dict[p.group(1)] = val
            calls.append({
                "id": f"call_{uuid.uuid4().hex[:12]}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(arg_dict, ensure_ascii=False)},
            })
        return calls

    @staticmethod
    def _assistant_tool_msg(content: str, reasoning: str, tool_calls: List[Dict]) -> Dict:
        msg = {"role": "assistant", "content": content or "", "tool_calls": tool_calls}
        if reasoning:
            msg["reasoning_content"] = reasoning
        return msg

    def _execute_tool_calls(
        self,
        tool_calls: List[Dict],
        messages: List[Dict],
        emit_token: Callable[[str], None],
        is_cancelled: Callable[[], bool],
    ):
        # 先解析所有调用参数（保持与 tool_calls 的原始顺序一致）。
        parsed: List[Dict] = []
        for tc in tool_calls:
            t_id = tc.get("id", f"call_{uuid.uuid4().hex[:8]}")
            t_func = tc.get("function", {})
            t_name = t_func.get("name", "unknown")
            raw_args = t_func.get("arguments", "{}")
            try:
                tool_args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
                if not isinstance(tool_args, dict):
                    tool_args = {}
            except json.JSONDecodeError:
                tool_args = {}
            parsed.append({"id": t_id, "name": t_name, "args": tool_args})

        # 并行执行互不依赖的工具调用。结果按原始顺序回填，
        # 以符合 OpenAI 协议对 tool 消息顺序的要求。
        results: List[str] = [""] * len(parsed)

        def _run_one(idx: int) -> int:
            if is_cancelled():
                results[idx] = "[Cancelled] Tool execution aborted by user."
                return idx
            name = parsed[idx]["name"]
            # 全文类工具的字符预算由运行时注入：工具自己切并标注，运行时不再二次截断。
            args = self._fit_result_budget(name, parsed[idx]["args"])
            cacheable = name in {
                "search_academic_literature", "search_preprints", "search_web",
                "fetch_open_access_pdf", "fetch_pubmed_abstract",
                "fetch_webpage_content", "traverse_citation_graph",
            }
            cache_key = (name, json.dumps(args, sort_keys=True,
                                          ensure_ascii=False, default=str))
            if cacheable:
                with self._tool_cache_lock:
                    cached = self._tool_result_cache.get(cache_key)
                if cached is not None:
                    results[idx] = cached
                    return idx
            self._emit_tool_start(name, args, emit_token)
            try:
                raw = self._dispatch_tool(name, args, emit_token)
                # 原文先进证据库：压缩/截断后的文本已不能保证 snippet 可校验。
                self._harvest_evidence(raw)
                results[idx] = raw
                # 缓存只收"本来就短"的结果：超长文本缓存的是一份原始大字符串，
                # 既占内存又不是最终送进上下文的那份。
                if cacheable and len(raw) <= self._tool_result_chars:
                    with self._tool_cache_lock:
                        if len(self._tool_result_cache) < 64:
                            self._tool_result_cache[cache_key] = raw
            except Exception as e:
                logger.error(f"Tool '{name}' raised unexpectedly: {e}")
                results[idx] = f"[TOOL ERROR] Execution of '{name}' raised: {e}"
            return idx

        if len(parsed) == 1:
            _run_one(0)
        else:
            workers = min(_MAX_PARALLEL_TOOLS, len(parsed))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [pool.submit(_run_one, i) for i in range(len(parsed))]
                # 等待全部任务结束（取消时任务会各自返回取消占位结果）。
                # 不主动 shutdown(wait=False) 中断，避免线程状态不一致。
                for _ in as_completed(futures):
                    pass

        # 文献检索大结果先交给上下文预算感知的并行分批子代理消化（每批 N 篇，保留逐字引文与
        # 原生 citation_token）；其余超长结果或子代理不可用时退回确定性压缩 / 摘要子代理。
        # （原文与引用号在 _run_one 里已先进证据库与注册表，分批压缩不破坏任何逐字校验。）
        for i, p in enumerate(parsed):
            raw = results[i]
            if not raw:
                continue
            digested = self._maybe_batch_literature_result(
                p["name"], raw, emit_token=emit_token, is_cancelled=is_cancelled
            )
            if digested is not None:
                results[i] = digested
            elif len(raw) > self._tool_result_chars:
                results[i] = self._compress_tool_result(p["name"], raw)

        # 顺序回填 tool 消息，保证与 assistant.tool_calls 对齐。
        # 同轮多个结果会累加进上下文：单条上限（窗口的 4%）乘上 6 并发仍可能
        # 超出 tool_token_budget。因此按剩余预算二次分配，超出的当场降级为占位，
        # 而不是等下一次发送前才发现 prompt 已经过大。
        budget = self._tool_token_budget
        used = 0
        for i, p in enumerate(parsed):
            content = results[i]
            remaining = budget - used
            if remaining <= 0:
                content = self._cleared_placeholder(p["name"], content)
            else:
                content = self._truncate(content, min(self._tool_result_chars,
                                                      remaining * 4))
            used += estimate_tokens(content)
            messages.append({
                "role": "tool",
                "tool_call_id": p["id"],
                "name": p["name"],
                "content": content,
            })

    #: 工具结果压缩子代理的指令。只约束**摘要的篇幅与保留项**，不限制模型输出长度。
    _COMPRESS_SYSTEM = (
        "You compress raw tool output for a research assistant. Keep every fact that "
        "could answer the current question, and keep quotable sentences VERBATIM "
        "(exact wording, 10-40 words) together with their source identifiers "
        "(DOI, PMID, PMCID, URL, title, page or line numbers). Reproduce numbers, "
        "gene/protein IDs, species names and strand orientation exactly as written. "
        "Drop HTML, navigation menus, repeated boilerplate and empty fields. Output "
        "plain text only. Never invent content that is not in the input."
    )

    #: 结构化结果里"长文本"字段：只有这些可以被截断，其余字段原样保留。
    _RECORD_TEXT_FIELDS = ("abstract", "full_text", "summary", "description",
                           "full_text_excerpt", "snippet")

    def _shrink_structured_result(self, raw: str, budget: int) -> str:
        """JSON 记录型结果的**确定性**压缩：只截长文本，标识符与计数一个字不动。

        为什么不能交给摘要子代理：``search_academic_literature`` 返回的是 30 条记录
        的列表，让模型"总结"它会**整条**丢论文，还可能把 DOI / 年份 / 引用数改写。
        模型据此再调 ``fetch_paper_fulltext`` 就会拿一个不存在的 DOI 去查，而界面上
        看不出是谁错了。结构化数据只做两件可控的事：截断长文本字段、必要时丢掉排在
        最后的整条记录，并在结果里写清丢了几条。

        只处理顶层带 ``results`` 列表的载荷；其他形状（网页正文、全文简报）返回空串，
        由调用方退回摘要子代理。
        """
        text = str(raw or "").strip()
        if not text.startswith("{") or '"results"' not in text:
            return ""
        try:
            payload = json.loads(text)
            records = payload.get("results")
        except (ValueError, TypeError):
            return ""
        if not isinstance(payload, dict) or not isinstance(records, list) or not records:
            return ""

        def _capped(items, cap: int):
            out = []
            for record in items:
                if not isinstance(record, dict):
                    out.append(record)
                    continue
                copy_rec = dict(record)
                for field in self._RECORD_TEXT_FIELDS:
                    value = copy_rec.get(field)
                    if isinstance(value, str) and len(value) > cap:
                        copy_rec[field] = value[:cap].rstrip() + "…[truncated]"
                out.append(copy_rec)
            return out

        def _render(items, cap: int, dropped: int) -> str:
            body = dict(payload)
            body["results"] = _capped(items, cap)
            notes = [f"long text fields truncated to {cap} chars"]
            if dropped:
                notes.append(
                    f"{dropped} lowest-ranked record(s) omitted to fit the context "
                    f"budget; narrow the query (or paginate with offset) to see them")
            if any(len(str(rec.get(f) or "")) > cap
                   for rec in items if isinstance(rec, dict)
                   for f in self._RECORD_TEXT_FIELDS):
                body["context_note"] = "; ".join(notes)
            elif dropped:
                body["context_note"] = "; ".join(notes)
            return json.dumps(body, ensure_ascii=False)

        for cap in (700, 400, 250, 150, 90):
            rendered = _render(records, cap, 0)
            if len(rendered) <= budget:
                return rendered
        # 单条记录本身就放不下：从尾部整条丢弃，至少保留第一条（最相关的那条）。
        keep = len(records)
        while keep > 1:
            keep -= 1
            rendered = _render(records[:keep], 90, len(records) - keep)
            if len(rendered) <= budget:
                return rendered
        return _render(records[:1], 90, len(records) - 1)

    def _maybe_batch_literature_result(
        self,
        name: str,
        raw: str,
        emit_token: Optional[Callable[[str], None]] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
    ) -> Optional[str]:
        """Run context-aware parallel subagent batching on large literature lists."""
        try:
            from src.core.agent.literature_batcher import batch_review_literature

            return batch_review_literature(
                tool_name=name,
                raw_json=raw,
                query=self.current_query,
                llm=self.main_llm,
                context_window=getattr(self, "_context_window", 32_768),
                tool_result_chars=self._tool_result_chars,
                is_cancelled=is_cancelled,
                log_fn=self.log_fn,
                on_usage=lambda resp, msgs: self._accumulate_usage(msgs, resp),
                emit_token=emit_token,
            )
        except Exception as exc:
            logger.debug("Literature batch review skipped for '%s': %s", name, exc)
            return None

    def _compress_tool_result(self, name: str, raw: str) -> str:
        """把超长工具结果压成"够用且可引用"的摘要；任何失败都退回截断。

        与 :meth:`_truncate` 的分工：截断是零成本兜底（可能丢掉中段结论），压缩是
        需要一次模型调用的主路径。原文在压缩前已进证据库，因此摘要里保留的逐字引文
        依然能被引用校验命中。
        """
        # 1) 记录型 JSON 优先走确定性压缩：不经过模型，标识符、计数、记录条数都可控。
        structural = self._shrink_structured_result(raw, self._tool_result_chars)
        if structural:
            self.log_fn(
                "INFO",
                f"Structurally shrunk '{name}' output: {len(raw)} -> {len(structural)} "
                f"chars (records, DOIs and counts kept verbatim).")
            return structural
        # 2) 散文型结果（网页正文、全文页块）才交给摘要子代理。
        target = max(2000, int(self._tool_result_chars))
        if self.main_llm is None or not hasattr(self.main_llm, "chat"):
            return self._truncate(raw, self._tool_result_chars)
        prompt = (
            f"Tool: {name}\n"
            f"Current question: {self.current_query or '(not specified)'}\n"
            f"Target length: at most {target} characters.\n\n"
            f"Raw output:\n{raw}"
        )
        try:
            resp = self.main_llm.chat(messages=[
                {"role": "system", "content": self._COMPRESS_SYSTEM},
                {"role": "user", "content": prompt},
            ])
            text = str((resp or {}).get("content") or "").strip()
        except Exception as e:
            self.log_fn("WARNING", f"Tool-result compression failed for '{name}': {e}")
            text = ""
        if not text:
            return self._truncate(raw, self._tool_result_chars)
        self.log_fn("INFO", f"Compressed '{name}' output: {len(raw)} -> {len(text)} chars.")
        return (self._truncate(text, self._tool_result_chars)
                if len(text) > self._tool_result_chars else text)

    def _ensure_english_query(self, name: str, args: dict) -> dict:
        """把"只吃英文"的检索参数在**真正要调用时**翻成英文（惰性、按原文缓存）。

        为什么不在每轮开头统一翻译：``chat_skip_translation_roundtrip`` 关掉那次固定
        往返，就是为了省掉每轮一次串行模型调用。但把英文化完全交给模型自觉并不可靠：
        它偶尔把中文原句直接塞进 ``query``，Crossref / OpenAlex / PubMed 拿这串字符做
        关键词匹配，召回直接塌掉，而界面上看不出任何原因。

        这里只做兜底：参数里真的出现中文才翻，同一句在本轮内只翻一次；翻译失败就原样
        继续——宁可退回原来的行为，也不要因为一个辅助调用失败而阻断检索。
        """
        keys = _ENGLISH_ONLY_QUERY_ARGS.get(name)
        if not keys or not isinstance(args, dict):
            return args
        for key in keys:
            value = args.get(key)
            if not isinstance(value, str) or not _CJK_RE.search(value):
                continue
            translated = self._translate_query(value)
            if translated and translated != value:
                patched = dict(args)
                patched[key] = translated
                args = patched
                self.log_fn(
                    "INFO",
                    f"Tool '{name}': non-English '{key}' translated for retrieval "
                    f"({value[:40]} -> {translated[:60]})")
        return args

    def _translate_query(self, text: str) -> str:
        """把一个非英文检索意图翻成英文关键词；失败返回空串（调用方保留原文）。"""
        cache = getattr(self, "_query_translation_cache", None)
        if cache is None:
            cache = self._query_translation_cache = {}
        if text in cache:
            return cache[text]
        if self.main_llm is None or not hasattr(self.main_llm, "chat"):
            return ""
        prompt = (
            "Translate the research search intent below into concise English keywords "
            "for an academic literature database. Keep gene names, protein names, "
            "species names, chemical names, DOIs and numbers exactly as written. "
            "Output ONLY the query text: no quotes, no explanation, no extra lines.\n\n"
            f"{text}"
        )
        # 并行工具调用会同时走到这里：加锁串行化，避免同一时刻打多路翻译请求，
        # 也避免 main_llm 的并发使用问题。
        with _QUERY_TRANSLATION_LOCK:
            if text in cache:
                return cache[text]
            try:
                resp = self.main_llm.chat(messages=[{"role": "user", "content": prompt}])
                out = str((resp or {}).get("content") or "").strip()
            except Exception as e:
                logger.warning("Query translation for retrieval failed: %s", e)
                return ""
        out = out.strip().strip('"').strip("'").strip()
        if not out:
            return ""
        cache[text] = out
        return out

    def _fallback_media_llm(self, capability: str = "image_output"):
        """按能力返回设置页指定的专用模型实例；未配置返回 ``None``。

        ``image_output`` / ``video_output`` 分别读取各自专属的生图 / 生视频设置，
        未设置（即 UI 的“跟随主模型”）时直接返回 ``None``，不再借道识图回退模型。
        ``vision_llm_id`` 仅作纯文本主模型读图失败时的识图回退。每个 ``AgentRuntime``
        对应一轮对话，按能力缓存一次，轮内不跟随设置页中途改动。
        """
        cap_cache = getattr(self, "_fallback_media_llms", None)
        if cap_cache is None:
            cap_cache = {}
            self._fallback_media_llms = cap_cache
        if capability in cap_cache:
            return cap_cache[capability]

        role_keys = {
            "image_output": [("image_gen_llm_id", "image_gen_model_name")],
            "video_output": [("video_gen_llm_id", "video_gen_model_name")],
            "image_input": [("vision_llm_id", "vision_model_name")],
        }.get(capability, [("vision_llm_id", "vision_model_name")])

        instance = None
        try:
            from src.core.config_manager import ConfigManager
            from src.core.llm_impl import OpenAICompatibleLLM

            config = ConfigManager()
            configs = config.load_llm_configs()
            inst_cache = getattr(self, "_fallback_media_instances_by_key", None)
            if inst_cache is None:
                inst_cache = {}
                self._fallback_media_instances_by_key = inst_cache

            main_conf = getattr(self.main_llm, "config_data", None)
            main_model = str(getattr(self.main_llm, "model_name", "") or "").strip()

            for id_key, model_prefix in role_keys:
                conf, model = config.resolve_media_target(
                    id_key,
                    model_prefix,
                    main_config=main_conf,
                    main_model=main_model,
                    configs=configs,
                )
                if not conf or not model:
                    continue
                pid = str(conf.get("id") or "").strip()
                inst_key = (pid, model)
                if inst_key not in inst_cache:
                    cfg = dict(conf)
                    cfg["model_name"] = model
                    cfg["tools"] = []
                    inst_cache[inst_key] = OpenAICompatibleLLM(cfg)
                    logger.info("Fallback media model for %s: %s (provider %s).",
                                capability, model, pid)
                instance = inst_cache[inst_key]
                break
        except Exception as e:      # noqa: BLE001 - 配置读失败不应阻断主链路
            logger.warning("Fallback media model unavailable for %s: %s", capability, e)

        cap_cache[capability] = instance
        return instance

    def _media_llm(self, capability: str = "image_output"):
        """按能力选执行模型：主模型支持就用主模型，否则回落对应生图/生视频/多模态模型。

        主模型优先是刻意的：媒体产物要能接回主对话（同一上下文、同一套引用与
        展示链路），只有在主模型缺这项能力时才换模型。``capability`` 取
        ``token_estimator.MEDIA_CAPABILITY_KEYS`` 里的键，能力来自 LiteLLM 元数据。
        """
        cache = getattr(self, "_media_llm_cache", None)
        if cache is None:
            cache = {}
            self._media_llm_cache = cache
        if capability in cache:
            return cache[capability]

        chosen = self.main_llm
        try:
            from src.core.token_estimator import media_capabilities

            model_name = str(getattr(self.main_llm, "model_name", "") or "")
            caps = media_capabilities(model_name)
            # ``None`` = LiteLLM 表里查不到，按"可能支持"处理：先用主模型，
            # 真调用失败由 _generate_media 换专用/回退模型重试。
            if caps is not None and not caps.get(capability):
                fallback = self._fallback_media_llm(capability)
                if fallback is not None:
                    chosen = fallback
                    logger.info("Main model lacks %s; using configured %s model (%s).",
                                capability, capability,
                                getattr(fallback, "model_name", ""))
        except Exception as e:      # noqa: BLE001 - 元数据查询失败按主模型继续
            logger.debug("Media capability lookup failed for %s: %s", capability, e)
        cache[capability] = chosen
        return chosen

    def _generate_media(self, capability: str, call: Callable[[object], object]):
        """按能力执行一次媒体生成；主模型出错且存在回退模型时再试一次。

        "不支持"能提前从 LiteLLM 元数据看出来，"出现问题"（接口未实现、鉴权、
        超时、限流）只有真调用时才知道，所以这里保留一次换模型的兜底。
        """
        primary = self._media_llm(capability)
        try:
            return call(primary)
        except Exception as e:      # noqa: BLE001 - 换模型重试后仍失败会重新抛出
            fallback = self._fallback_media_llm(capability)
            if fallback is None or fallback is primary:
                raise
            if (getattr(fallback, "provider_id", None) == getattr(primary, "provider_id", None)
                    and getattr(fallback, "model_name", None) == getattr(primary, "model_name", None)):
                raise
            logger.warning("Media call failed on primary model (%s), retrying with "
                           "fallback: %s", capability, e)
            return call(fallback)

    def _dispatch_tool(self, name: str, args: dict, emit_token: Optional[Callable[[str], None]] = None) -> str:
        # 0. 英文检索式兜底：模型偶尔会漏翻译，这里在调用前补齐（见 _ensure_english_query）。
        args = self._ensure_english_query(name, args or {})
        # 1. Built-in image generator (hard-gated by feature_flags.MEDIA_GENERATION_TOOLS_ENABLED).
        if name == "generate_image":
            from src.core.feature_flags import MEDIA_GENERATION_TOOLS_ENABLED
            if not MEDIA_GENERATION_TOOLS_ENABLED:
                return json.dumps({
                    "status": "unavailable",
                    "tool": "generate_image",
                    "message": "AI image generation is disabled in focused research mode (feature_flags.MEDIA_GENERATION_TOOLS_ENABLED=False). For data figures, use run_workspace_python.",
                }, ensure_ascii=False)
            try:
                prompt_text = args.get("prompt", "")
                extra_img = {}
                if str(args.get("aspect_ratio") or "").strip():
                    extra_img["aspect_ratio"] = str(args["aspect_ratio"]).strip()
                if str(args.get("image_size") or "").strip():
                    extra_img["image_size"] = str(args["image_size"]).strip()
                if emit_token is not None:
                    emit_token(f"<mcp_process>🎨 Generating image (Prompt: {prompt_text[:30]}...)</mcp_process>\n")
                img_url = self._generate_media(
                    "image_output",
                    lambda llm: llm.generate_image(prompt=prompt_text, **extra_img))
                if emit_token is not None:
                    emit_token(
                        f'\n\n<img src="{img_url}" alt="Generated Image" />\n\n'
                    )
                return f"Image generated successfully. URL: {img_url}"
            except Exception as e:
                logger.error(f"Internal Image Tool failed: {e}")
                return f"Image generation failed: {str(e)}"

        # 1b. Built-in video generator (hard-gated by feature_flags.MEDIA_GENERATION_TOOLS_ENABLED).
        # 视频是异步任务，这里会阻塞到轮询结束；中断（轮询上限 900s）由 llm_impl.generate_video 抛错，交给模型转述。
        if name == "generate_video":
            from src.core.feature_flags import MEDIA_GENERATION_TOOLS_ENABLED
            if not MEDIA_GENERATION_TOOLS_ENABLED:
                return json.dumps({
                    "status": "unavailable",
                    "tool": "generate_video",
                    "message": "AI video generation is disabled in focused research mode (feature_flags.MEDIA_GENERATION_TOOLS_ENABLED=False). For data figures, use run_workspace_python.",
                }, ensure_ascii=False)
            try:
                prompt_text = str(args.get("prompt") or "").strip()
                try:
                    seconds = max(1, int(args.get("seconds") or 4))
                except (TypeError, ValueError):
                    seconds = 4
                extra_vid = {}
                if str(args.get("aspect_ratio") or "").strip():
                    extra_vid["aspect_ratio"] = str(args["aspect_ratio"]).strip()
                if str(args.get("resolution") or "").strip():
                    extra_vid["resolution"] = str(args["resolution"]).strip()
                if emit_token is not None:
                    emit_token(f"<mcp_process>🎬 Generating video (Prompt: {prompt_text[:30]}...)</mcp_process>\n")
                video_uri = self._generate_media(
                    "video_output",
                    lambda llm: llm.generate_video(prompt=prompt_text, seconds=seconds, **extra_vid))
                if emit_token is not None:
                    emit_token(f'\n\n<a href="{video_uri}">Open generated video</a>\n\n')
                return f"Video generated successfully. File: {video_uri}"
            except Exception as e:
                logger.error(f"Internal Video Tool failed: {e}")
                return f"Video generation failed: {e}"

        # 1b. Built-in chart modifier (re-render an existing plot with new code).
        if name == "modify_chart":
            return self._handle_modify_chart(args, emit_token)

        # 1c. Built-in plotting-plan proposer (show a confirmation card before rendering).
        if name == "propose_plot_plan":
            return self._handle_propose_plot_plan(args, emit_token)

        # 1d. Built-in human-in-the-loop clarification (pause for user input).
        if name == "ask_user":
            return self._handle_ask_user(args, emit_token)

        # 1d2. Paywalled full text: the user hands over the PDF and this run waits for it
        # in-turn (see src/core/fulltext_bridge.py).
        if name == "request_fulltext":
            return self._handle_request_fulltext(args)

        # 1e. Structured follow-up suggestions (replaces the [FOLLOW_UPS] text block +
        # regex parsing: the model passes chips through a real function call).
        if name == "suggest_follow_ups":
            return self._handle_suggest_follow_ups(args)

        # 1f. Structured bibliography (replaces the model-authored 'References' section:
        # the model submits entries through a real function call, the app renders the list).
        if name == "cite_references":
            return self._handle_cite_references(args)

        # 1g. Sandboxed conversation workspace files (outputs/<tab> vs scratch/<tab>).
        if name == "write_workspace_file":
            return self._handle_write_workspace_file(args, emit_token=emit_token)
        if name == "edit_workspace_file":
            return self._handle_edit_workspace_file(args, emit_token=emit_token)
        if name == "read_workspace_file":
            return self._handle_read_workspace_file(args)
        if name == "display_workspace_file":
            return self._handle_display_workspace_file(args, emit_token=emit_token)
        if name == "list_workspace_files":
            return self._handle_list_workspace_files(args)
        if name == "read_external_file":
            return self._handle_read_external_file(args)
        if name == "list_external_directory":
            return self._handle_list_external_directory(args)
        if name == "write_external_file":
            return self._handle_write_external_file(args)
        if name == "run_workspace_python":
            return self._handle_run_workspace_python(args, emit_token=emit_token)
        if name == "run_workspace_shell":
            return self._handle_run_workspace_shell(args, emit_token=emit_token)
        if name == "check_installed_packages":
            return self._handle_check_installed_packages(args)
        if name == "check_installed_bio_tools":
            return self._handle_check_installed_bio_tools(args)

        # 2. Local Skills (academic + bioinformatics + external) — zero latency.
        if self.skill_manager.is_skill_available(name):
            # 日志前缀与证据链分类由同一处判定：分两处写会出现"日志说 academic、
            # 证据链记 external"这类对同一次调用给出不同来源的情况。
            if name in getattr(self.skill_manager, "bio_skill_names", ()):
                prefix, pool = "[BIO]", "bioenv"
            elif getattr(self.skill_manager, "academic_skills", None) and \
                    name in self.skill_manager.academic_skills:
                prefix, pool = "[ACADEMIC]", "academic"
            else:
                prefix, pool = "[SKILL]", "external"
            self.log_fn("INFO", f"{prefix} Executing skill: {name}")
            try:
                # 取全文先看本地关联：用户交过一次的 PDF 不再联网重复获取。
                linked = (self._linked_fulltext_result(args)
                          if name == "fetch_paper_fulltext" else None)
                result = (linked if linked is not None
                          else self.skill_manager.call_skill(name, args))
                self._record_provenance(name, pool, args, "success", result)
                if name == "plot_chart":
                    return self._handle_plot_result(result, emit_token)
                if isinstance(result, (dict, list)):
                    result = json.dumps(result, ensure_ascii=False)
                # 自动取全文失败时把球交给用户：同一轮内弹窗并等待，拿到 PDF 就换成
                # 阅读简报。不能指望模型"记得"再调一次 request_fulltext——它只会照
                # 工具原话写成"本次未能取回全文"，用户看到的就是一句干巴巴的失败。
                # 两个工具都接：``fetch_paper_fulltext`` 是"取正文"，而
                # ``fetch_open_access_pdf`` 是"查有没有 OA 副本"——后者判为付费墙时
                # 同样是"正文拿不到"，用户该被问一次而不是被一句结论打发。
                if name in ("fetch_paper_fulltext", "fetch_open_access_pdf") \
                        and isinstance(result, str):
                    result = self._escalate_fulltext(args, result)
                # 本地技能（如 search_academic_literature）返回的文献列表同样要注入
                # 编号与引用 token：否则模型手里只有"标题+URL"，只能自拟
                # [pksreview2022] 这类别名，而程序并不认别名。Deep 模式的子 Agent
                # 更无退路——cite_references 被从它的工具池里剔除，来源编号必须由
                # 工具这一侧直接给出。故此处与 MCP 分支共用同一注入实现。
                if self.cite_collector is not None and isinstance(result, str):
                    result = self._collect_tool_citations(name, result)
                return result if isinstance(result, str) else str(result)
            except Exception as e:
                logger.error(f"Local Skill '{name}' execution failed: {e}")
                self._record_provenance(name, pool, args, "error", str(e))
                failure = {"status": "error", "message": str(e)}
                # 取全文时"抛异常"通常就是网络被拦/超时：同样算"没拿到正文"，
                # 一样要问用户一次，否则这条链路在最常见的失败形态上反而没有兜底。
                if name == "fetch_paper_fulltext":
                    failure["conclusion"] = "incomplete_sources_failed"
                    failure["doi"] = str((args or {}).get("doi") or "")
                    return self._escalate_fulltext(
                        args, json.dumps(failure, ensure_ascii=False))
                return json.dumps(failure, ensure_ascii=False)

        # 3. Remote MCP tools. feature_flags 的硬闸关闭时，即使模型凭泄漏的名字
        # 拼出调用也落到下面的 unknown 分支，不会真的打到远端服务。
        if self.mcp_manager and MCP_SERVER_TOOLS_ENABLED and self.mcp_manager.is_tool_available(name):
            self.log_fn("INFO", f"[MCP] Requesting external MCP service: {name}")
            try:
                result = self.mcp_manager.call_tool_sync(name, args)
                self._record_provenance(name, "mcp", args, "success", result)
                if self.cite_collector is not None:
                    result = self._collect_tool_citations(name, result)
                # Instruct the LLM to explain any access/API-key failure to the user.
                if isinstance(result, str) and ("API Key" in result or "missing" in result.lower()):
                    result = (
                        f"[TOOL EXECUTION FAILED] The tool '{name}' returned an error:\n\"{result}\"\n\n"
                        f"INSTRUCTION TO AI:\n1. Explain to the user EXACTLY why the access failed."
                    )
                return result
            except Exception as e:
                logger.error(f"MCP tool {name} failed: {e}")
                self._record_provenance(name, "mcp", args, "error", str(e))
                return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)

        # 4. Unknown / disabled.
        logger.warning(f"Model hallucinated or attempted to call unavailable tool: {name}")
        return (
            f"[TOOL ERROR] The tool '{name}' does not exist or is disabled. "
            "Please answer the user using only your current knowledge or valid tools."
        )

    def _final_stream(self, messages: List[Dict], tools: List[Dict], is_cancelled) -> List[str]:
        """Stream the final answer after the loop (used only when the loop exhausts)."""
        kwargs = {}
        if tools:
            kwargs["tools"] = tools
        error_buffer = ""
        for token in self.main_llm.stream_chat(messages, **kwargs):
            if is_cancelled():
                break
            if self._is_error_token(token) or error_buffer:
                error_buffer += token
                continue
            yield token
        if error_buffer:
            yield self._format_error(error_buffer)

    @staticmethod
    def _is_error_token(token: str) -> bool:
        from src.core.llm_errors import STREAM_ERROR_PREFIXES
        return any(m in token for m in STREAM_ERROR_PREFIXES)

    @staticmethod
    def _format_error(error_buffer: str) -> str:
        """把底层流式错误统一为 ``<error_panel>`` 标记。

        UI 侧（chat_bubble._extract_error_panels）将标记渲染为统一
        错误面板：title/body 面向用户，details（原始错误全文）进入
        折叠栏；真实错误同时写入日志。
        """
        from src.core.llm_errors import friendly_payload, error_marker

        m = re.match(r"^\s*\[(.*?)\]\s*\n*(.*)", error_buffer, re.DOTALL)
        if m:
            # llm_impl 在错误 token 末尾用 "---" 附了结构化细节（状态码 / 端点 /
            # 服务端响应体）：正文只留摘一句，细节全部进折叠栏。正文的职责是让用户
            # 一眼看出哪一环失败，不是堆排障字段。
            body = m.group(2).strip()
            summary, sep, appendix = body.partition("\n---\n")
            # 只有附录里确实含结构化字段时才按附录处理：错误正文自己带 Markdown
            # 分隔线时（少数 provider 的 message 是多段文本）不能被截断。
            if not (sep and any(k in appendix for k in
                                ("status_code:", "url:", "body:", "response:"))):
                summary = body
            payload = friendly_payload(m.group(1).strip(), summary.strip(),
                                       details=error_buffer.strip())
        else:
            payload = friendly_payload("Provider Error", error_buffer.strip()[:400],
                                       details=error_buffer.strip())
        logger.error(f"LLM stream error captured.\n{payload['details']}")
        # 前置空行确保标记独占块级位置，Markdown 原样透传给 UI 提取
        return "\n\n" + error_marker(payload)

    def _record_turn_workspace_output(
        self,
        relative_path: str,
        file_uri: str,
        folder_uri: str = "",
        tab_folder: str = "",
    ) -> None:
        uri = str(file_uri or "").strip()
        if not uri:
            return
        bucket = getattr(self, "_turn_workspace_outputs", None)
        if bucket is None:
            bucket = []
            self._turn_workspace_outputs = bucket
        for existing in bucket:
            if existing.get("file_uri") == uri:
                return
        bucket.append({
            "relative_path": str(relative_path or "").strip(),
            "file_uri": uri,
            "folder_uri": str(folder_uri or "").strip(),
            "tab_folder": str(tab_folder or "").strip(),
        })

    def _build_workspace_outputs_footer(self, rendered_text: str) -> str:
        """为本轮写入 ``outputs/`` 的文件自动补齐直投正文（若被重试清空）与可点击文件/目录超链接。"""
        text = str(rendered_text or "")
        chunks: List[str] = []

        # 若本轮曾触发证据重试清空过流式缓存，补回绕过模型直投的文件正文块
        for blk in list(getattr(self, "_turn_displayed_blocks", None) or []):
            if blk and blk.strip() and blk.strip() not in text:
                chunks.append(blk)

        items = list(getattr(self, "_turn_workspace_outputs", None) or [])
        if items:
            folder_uri = next((it.get("folder_uri") for it in items if it.get("folder_uri")), "")
            combined_so_far = text + "".join(chunks)
            missing_files = [
                it for it in items if it.get("file_uri") and it["file_uri"] not in combined_so_far
            ]
            need_folder = bool(folder_uri and folder_uri not in combined_so_far)
            if missing_files or need_folder:
                from src.core.lang_detect import detect_primary_language

                lang = detect_primary_language(getattr(self, "current_query", "") or text[:400])
                is_zh = lang == "zh"
                folder_label = "打开输出目录" if is_zh else "Open Output Folder"
                title_label = "工作区输出文件" if is_zh else "Workspace Outputs"

                parts: List[str] = []
                missing_uris = {m.get("file_uri") for m in missing_files}
                for it in (missing_files or items):
                    rel = it.get("relative_path") or "output"
                    fname = os.path.basename(rel)
                    uri = it.get("file_uri") or ""
                    if uri and uri in missing_uris:
                        parts.append(f"[{fname}]({uri})")
                if need_folder and folder_uri:
                    parts.append(f"[{folder_label}]({folder_uri})")
                if parts:
                    chunks.append(f"\n\n> **{title_label}**: " + " · ".join(parts) + "\n")

        return "".join(chunks)

    @staticmethod
    def _format_direct_file_display(
        relative_path: str,
        file_uri: str,
        content: str,
        *,
        truncated: bool = False,
        total_chars: int = 0,
    ) -> str:
        """把从磁盘读出的工作区文件内容格式化为可直接注入聊天气泡的 Markdown 块。"""
        from src.core.file_types import file_extension, is_markdown

        fname = os.path.basename(str(relative_path or "file"))
        header = f"\n\n---\n> **[{fname}]({file_uri})**\n\n"
        body = str(content or "").strip()
        if is_markdown(fname):
            rendered = f"{header}{body}\n"
        else:
            ext = file_extension(fname)
            lang_tag = ext if ext in (
                "csv", "tsv", "json", "yaml", "yml", "xml", "html",
                "py", "r", "sh", "bash", "sql", "toml", "ini", "js", "ts", "css",
            ) else "text"
            fence = "````" if "```" in body else "```"
            rendered = f"{header}{fence}{lang_tag}\n{body}\n{fence}\n"
        if truncated:
            rendered += (
                f"\n*(Truncated at {len(body):,} / {int(total_chars or len(body)):,} chars — "
                f"open [{fname}]({file_uri}) to view the full file.)*\n"
            )
        rendered += "\n---\n\n"
        return rendered

    def _emit_workspace_file_to_chat(
        self,
        relative_path: str,
        *,
        scope: str = "output",
        max_chars: int = 60_000,
        emit_token: Optional[Callable[[str], None]] = None,
    ) -> Dict[str, Any]:
        """绕过 LLM 上下文，直接从磁盘读取工作区文件并注入对话流。"""
        from src.core.workspace_files import read_file

        cap = max(500, min(200_000, int(max_chars or 60_000)))
        read_res = read_file(
            relative_path=relative_path,
            scope=scope,
            offset_chars=0,
            max_chars=cap,
            tab_name=self.tab_name,
            conversation_id=self.conversation_id,
        )
        if read_res.get("status") != "success":
            return read_res

        block = self._format_direct_file_display(
            relative_path=str(read_res.get("relative_path") or relative_path),
            file_uri=str(read_res.get("file_uri") or ""),
            content=str(read_res.get("content") or ""),
            truncated=bool(read_res.get("truncated")),
            total_chars=int(read_res.get("total_chars") or 0),
        )
        bucket = getattr(self, "_turn_displayed_blocks", None)
        if bucket is None:
            bucket = []
            self._turn_displayed_blocks = bucket
        bucket.append(block)
        if emit_token is not None:
            emit_token(block)

        return {
            "status": "success",
            "displayed_in_chat": True,
            "scope": read_res.get("scope"),
            "relative_path": read_res.get("relative_path"),
            "file_uri": read_res.get("file_uri"),
            "chars_displayed": int(read_res.get("returned_chars") or 0),
            "total_chars": int(read_res.get("total_chars") or 0),
            "truncated": bool(read_res.get("truncated")),
            "note": (
                "The file content was read directly from disk and rendered into the user's chat bubble "
                "WITHOUT passing through the LLM (zero extra context/output tokens). "
                "Do NOT repeat or copy the file content in your final reply — only add a brief closing note if helpful."
            ),
        }

    # ------------------------------------------------------------------ #
    #  Sandboxed workspace file tools
    # ------------------------------------------------------------------ #
    def _handle_write_workspace_file(
        self,
        args: Dict,
        emit_token: Optional[Callable[[str], None]] = None,
    ) -> str:
        from src.core.workspace_files import SandboxViolationError, write_file
        args = args or {}
        rel = args.get("relative_path", "")
        content = args.get("content", "")
        scope = args.get("scope", "output")
        mode = args.get("mode", "overwrite")
        display_in_chat = bool(args.get("display_in_chat", False))
        try:
            res = write_file(
                relative_path=rel,
                content=content,
                scope=scope,
                mode=mode,
                tab_name=self.tab_name,
                conversation_id=self.conversation_id,
            )
            if res.get("scope") == "output":
                self._record_turn_workspace_output(
                    relative_path=str(res.get("relative_path") or ""),
                    file_uri=str(res.get("file_uri") or ""),
                    folder_uri=str(res.get("folder_uri") or ""),
                    tab_folder=str(res.get("tab_folder") or ""),
                )
            if display_in_chat:
                disp = self._emit_workspace_file_to_chat(
                    str(res.get("relative_path") or rel),
                    scope=str(res.get("scope") or scope),
                    emit_token=emit_token,
                )
                if disp.get("status") == "success":
                    res["displayed_in_chat"] = True
                    res["chars_displayed"] = disp.get("chars_displayed", 0)
                    res["note"] = disp.get("note", "")
            self._record_provenance(
                "write_workspace_file", "workspace",
                {"relative_path": res.get("relative_path"), "scope": res.get("scope"),
                 "mode": res.get("mode"), "bytes_written": res.get("bytes_written"),
                 "display_in_chat": display_in_chat},
                "success", res.get("local_path", ""),
            )
            return json.dumps(res, ensure_ascii=False)
        except (SandboxViolationError, OSError, ValueError) as e:
            logger.warning("write_workspace_file rejected/failed: %s", e)
            self._record_provenance(
                "write_workspace_file", "workspace",
                {"relative_path": str(rel), "scope": str(scope)}, "error", str(e),
            )
            return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)

    def _handle_edit_workspace_file(
        self,
        args: Dict,
        emit_token: Optional[Callable[[str], None]] = None,
    ) -> str:
        from src.core.workspace_files import SandboxViolationError, edit_file

        args = args or {}
        rel = args.get("relative_path", "")
        edits = args.get("edits")
        unified_diff = args.get("unified_diff")
        scope = args.get("scope", "output")
        display_in_chat = bool(args.get("display_in_chat", False))
        try:
            res = edit_file(
                relative_path=rel,
                edits=edits,
                unified_diff=unified_diff,
                scope=scope,
                tab_name=self.tab_name,
                conversation_id=self.conversation_id,
            )
            if res.get("scope") == "output":
                self._record_turn_workspace_output(
                    relative_path=str(res.get("relative_path") or ""),
                    file_uri=str(res.get("file_uri") or ""),
                    folder_uri=str(res.get("folder_uri") or ""),
                    tab_folder=str(res.get("tab_folder") or ""),
                )
            if display_in_chat:
                disp = self._emit_workspace_file_to_chat(
                    str(res.get("relative_path") or rel),
                    scope=str(res.get("scope") or scope),
                    emit_token=emit_token,
                )
                if disp.get("status") == "success":
                    res["displayed_in_chat"] = True
                    res["chars_displayed"] = disp.get("chars_displayed", 0)
                    res["note"] = disp.get("note", "")
            self._record_provenance(
                "edit_workspace_file", "workspace",
                {
                    "relative_path": res.get("relative_path"),
                    "scope": res.get("scope"),
                    "edits_applied": res.get("edits_applied"),
                    "lines_added": res.get("lines_added"),
                    "lines_removed": res.get("lines_removed"),
                    "display_in_chat": display_in_chat,
                },
                "success", res.get("local_path", ""),
            )
            return json.dumps(res, ensure_ascii=False)
        except (SandboxViolationError, FileNotFoundError, OSError, ValueError) as e:
            logger.warning("edit_workspace_file rejected/failed: %s", e)
            self._record_provenance(
                "edit_workspace_file", "workspace",
                {"relative_path": str(rel), "scope": str(scope)}, "error", str(e),
            )
            return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)

    def _handle_display_workspace_file(
        self,
        args: Dict,
        emit_token: Optional[Callable[[str], None]] = None,
    ) -> str:
        from src.core.workspace_files import SandboxViolationError

        args = args or {}
        rel = args.get("relative_path", "")
        scope = args.get("scope", "output")
        max_chars = args.get("max_chars", 60_000)
        try:
            disp = self._emit_workspace_file_to_chat(
                rel,
                scope=scope,
                max_chars=max_chars,
                emit_token=emit_token,
            )
            self._record_provenance(
                "display_workspace_file", "workspace",
                {"relative_path": str(rel), "scope": str(scope),
                 "chars_displayed": disp.get("chars_displayed", 0)},
                "success" if disp.get("status") == "success" else "error",
                str(disp.get("relative_path") or disp.get("message") or ""),
            )
            return json.dumps(disp, ensure_ascii=False)
        except (SandboxViolationError, OSError, ValueError) as e:
            logger.warning("display_workspace_file rejected/failed: %s", e)
            return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)

    def _handle_read_workspace_file(self, args: Dict) -> str:
        from src.core.workspace_files import SandboxViolationError, read_file
        args = args or {}
        rel = args.get("relative_path", "")
        scope = args.get("scope", "scratch")
        offset = args.get("offset_chars", 0)
        budget = max(1_000, self._tool_result_chars - _RESULT_WRAPPER_RESERVE)
        req_max = args.get("max_chars")
        try:
            max_chars = min(budget, max(1, int(req_max))) if req_max is not None else budget
        except (TypeError, ValueError):
            max_chars = budget
        try:
            res = read_file(
                relative_path=rel,
                scope=scope,
                offset_chars=offset,
                max_chars=max_chars,
                tab_name=self.tab_name,
                conversation_id=self.conversation_id,
            )
            return json.dumps(res, ensure_ascii=False)
        except (SandboxViolationError, OSError, ValueError) as e:
            logger.warning("read_workspace_file rejected/failed: %s", e)
            hint = ""
            if isinstance(e, SandboxViolationError) and ("Absolute paths" in str(e) or "drive letters" in str(e)):
                hint = " To read a local file outside the conversation workspace (read-only with user consent), call `read_external_file(path=..., reason=...)`."
            return json.dumps({"status": "error", "message": f"{e}{hint}"}, ensure_ascii=False)

    def _authorize_external_read(self, target_info: Dict[str, Any], *, operation: str, reason: str) -> Tuple[bool, str, str]:
        """检查是否已有只读授权，否则通过同轮会合通道请桌面端或浏览器扩展授权。"""
        from src.core import external_read_bridge

        resolved = str(target_info.get("resolved_path") or "")
        existing = external_read_bridge.is_authorized(self.conversation_id, resolved)
        if existing is not None:
            return True, str(existing.get("scope") or "session_file"), f"reused existing grant ({existing.get('decided_by') or 'session'})"

        waiter = getattr(self, "external_read_waiter", None)
        if waiter is None:
            return False, external_read_bridge.SCOPE_DENIED, (
                "User authorization UI is not available in this execution context; external read-only access cannot be granted."
            )

        req_payload = {
            **target_info,
            "operation": operation,
            "reason": str(reason or "").strip() or (
                f"Read external {target_info.get('target_type', 'file')} for user query"
            ),
            "tab_name": self.tab_name,
        }
        return waiter(req_payload)

    def _handle_read_external_file(self, args: Dict) -> str:
        from src.core import external_read_bridge

        args = args or {}
        raw_path = args.get("path", "")
        reason = str(args.get("reason") or "").strip()
        offset = args.get("offset_chars", 0)
        budget = max(1_000, self._tool_result_chars - _RESULT_WRAPPER_RESERVE)
        req_max = args.get("max_chars")
        try:
            max_chars = min(budget, max(1, int(req_max))) if req_max is not None else budget
        except (TypeError, ValueError):
            max_chars = budget

        try:
            info = external_read_bridge.inspect_target(raw_path, expect_dir=False)
        except (external_read_bridge.ExternalReadError, OSError, ValueError) as exc:
            self._record_provenance("read_external_file", "external_fs", {"path": str(raw_path)}, "error", str(exc))
            return json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False)

        approved, scope, note = self._authorize_external_read(info, operation="read_file", reason=reason)
        if not approved:
            self._record_provenance(
                "read_external_file", "external_fs",
                {"path": info["resolved_path"], "reason": reason}, "denied", note,
            )
            return json.dumps({
                "status": "denied",
                "read_only": True,
                "path": info["resolved_path"],
                "message": f"User did not grant read-only permission for '{info['name']}' ({note}). Do NOT attempt to access this file again without user instruction.",
            }, ensure_ascii=False)

        try:
            res = external_read_bridge.read_external_file_content(
                info["resolved_path"],
                offset_chars=offset,
                max_chars=max_chars,
            )
            res["grant_scope"] = scope
            res["authorization_note"] = note
            self._record_provenance(
                "read_external_file", "external_fs",
                {"path": info["resolved_path"], "scope": scope, "returned_chars": res.get("returned_chars")},
                "success", res.get("path", ""),
            )
            return json.dumps(res, ensure_ascii=False)
        except (external_read_bridge.ExternalReadError, OSError, ValueError) as exc:
            self._record_provenance("read_external_file", "external_fs", {"path": info["resolved_path"]}, "error", str(exc))
            return json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False)

    def _handle_list_external_directory(self, args: Dict) -> str:
        from src.core import external_read_bridge

        args = args or {}
        raw_path = args.get("path", "")
        reason = str(args.get("reason") or "").strip()
        max_entries = args.get("max_entries", 80)

        try:
            info = external_read_bridge.inspect_target(raw_path, expect_dir=True)
        except (external_read_bridge.ExternalReadError, OSError, ValueError) as exc:
            self._record_provenance("list_external_directory", "external_fs", {"path": str(raw_path)}, "error", str(exc))
            return json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False)

        approved, scope, note = self._authorize_external_read(info, operation="list_directory", reason=reason)
        if not approved:
            self._record_provenance(
                "list_external_directory", "external_fs",
                {"path": info["resolved_path"], "reason": reason}, "denied", note,
            )
            return json.dumps({
                "status": "denied",
                "read_only": True,
                "path": info["resolved_path"],
                "message": f"User did not grant read-only permission to list '{info['resolved_path']}' ({note}).",
            }, ensure_ascii=False)

        try:
            res = external_read_bridge.list_external_directory_entries(
                info["resolved_path"],
                max_entries=max_entries,
            )
            res["grant_scope"] = scope
            res["authorization_note"] = note
            self._record_provenance(
                "list_external_directory", "external_fs",
                {"path": info["resolved_path"], "scope": scope, "total_listed": res.get("total_listed")},
                "success", res.get("path", ""),
            )
            return json.dumps(res, ensure_ascii=False)
        except (external_read_bridge.ExternalReadError, OSError, ValueError) as exc:
            self._record_provenance("list_external_directory", "external_fs", {"path": info["resolved_path"]}, "error", str(exc))
            return json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False)

    def _handle_write_external_file(self, args: Dict) -> str:
        from src.core import external_write_bridge

        args = args or {}
        raw_path = args.get("path", "")
        content = args.get("content", "")
        mode = str(args.get("mode") or "write").strip().lower()
        reason = str(args.get("reason") or "").strip()
        if not reason:
            reason = "Write requested output file outside the conversation workspace."

        try:
            info = external_write_bridge.inspect_write_request(
                raw_path,
                content,
                mode=mode,
                reason=reason,
                caller_program="Scholar Navis",
                caller_component="AgentRuntime · write_external_file",
                tab_name=self.tab_name,
            )
        except (external_write_bridge.ExternalWriteError, OSError, ValueError) as exc:
            self._record_provenance("write_external_file", "external_fs", {"path": str(raw_path)}, "error", str(exc))
            return json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False)

        waiter = getattr(self, "external_write_waiter", None)
        if waiter is None:
            return json.dumps({
                "status": "denied",
                "path": info["resolved_path"],
                "message": "Interactive user write approval is unavailable in this execution context.",
            }, ensure_ascii=False)

        approved, note = waiter(info)
        if not approved:
            self._record_provenance(
                "write_external_file", "external_fs",
                {"path": info["resolved_path"], "action_type": info["action_type"], "bytes": info["content_bytes"]},
                "denied", note or "User denied file write request.",
            )
            return json.dumps({
                "status": "denied",
                "path": info["resolved_path"],
                "action_type": info["action_type"],
                "message": f"User denied write access to '{info['resolved_path']}'. Do not retry writing without explicit user instruction.",
                "note": note,
            }, ensure_ascii=False)

        try:
            res = external_write_bridge.execute_approved_write(
                info["resolved_path"],
                str(content),
                mode=mode,
            )
            res["action_type"] = info["action_type"]
            res["authorization_note"] = note
            self._record_provenance(
                "write_external_file", "external_fs",
                {
                    "path": res["path"],
                    "action_type": info["action_type"],
                    "written_bytes": res["written_bytes"],
                    "sha256": res["sha256"][:16],
                },
                "success", res["path"],
            )
            return json.dumps(res, ensure_ascii=False)
        except (external_write_bridge.ExternalWriteError, OSError, ValueError) as exc:
            self._record_provenance("write_external_file", "external_fs", {"path": info["resolved_path"]}, "error", str(exc))
            return json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False)

    def _handle_list_workspace_files(self, args: Dict) -> str:
        from src.core.workspace_files import SandboxViolationError, list_files
        scope = (args or {}).get("scope", "all")
        try:
            res = list_files(
                scope=scope,
                tab_name=self.tab_name,
                conversation_id=self.conversation_id,
            )
            return json.dumps(res, ensure_ascii=False)
        except (SandboxViolationError, OSError, ValueError) as e:
            logger.warning("list_workspace_files rejected/failed: %s", e)
            return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)

    @staticmethod
    def _select_inline_preview_images(produced_outputs: List[Dict]) -> List[Dict]:
        """Pick produced image files for inline bubble preview, deduplicating same-stem raster+SVG pairs."""
        from src.core.image_utils import RASTER_EXTENSIONS, is_image_file

        images = [
            item for item in (produced_outputs or [])
            if isinstance(item, dict)
            and (item.get("is_image") or is_image_file(str(item.get("local_path") or "")))
            and str(item.get("file_uri") or "").strip()
        ]
        if not images:
            return []

        raster_stems = set()
        for item in images:
            rel = str(item.get("relative_path") or item.get("local_path") or "")
            stem, ext = os.path.splitext(rel)
            if ext.lower() in RASTER_EXTENSIONS:
                raster_stems.add(stem.lower())

        selected: List[Dict] = []
        for item in images:
            rel = str(item.get("relative_path") or item.get("local_path") or "")
            stem, ext = os.path.splitext(rel)
            # When a script saves both fig.png and fig.svg, preview the PNG inline once
            # while keeping the SVG markdown_link in produced_outputs for vector download.
            if ext.lower() == ".svg" and stem.lower() in raster_stems:
                continue
            selected.append(item)
        return selected

    def _handle_run_workspace_python(self, args: Dict, emit_token: Optional[Callable[[str], None]] = None) -> str:
        from html import escape as _html_escape
        from src.core.python_sandbox import run_workspace_python
        from src.core.workspace_files import SandboxViolationError

        args = args or {}
        code = args.get("code", "")
        timeout_seconds = args.get("timeout_seconds")
        try:
            res = run_workspace_python(
                code=code,
                tab_name=self.tab_name,
                conversation_id=self.conversation_id,
                timeout_seconds=timeout_seconds,
            )
            self._record_provenance(
                "run_workspace_python",
                "workspace",
                {"code_chars": len(str(code)), "returncode": res.get("returncode")},
                "success" if res.get("status") == "success" else "error",
                res.get("stdout", "") or res.get("stderr", ""),
            )
            if res.get("status") == "success":
                out_dir_uri = str(res.get("output_dir_uri") or "")
                tab_folder = str(res.get("tab_folder") or "")
                for item in (res.get("produced_outputs") or []):
                    if isinstance(item, dict) and item.get("file_uri"):
                        self._record_turn_workspace_output(
                            relative_path=str(item.get("relative_path") or ""),
                            file_uri=str(item.get("file_uri") or ""),
                            folder_uri=out_dir_uri,
                            tab_folder=tab_folder,
                        )
            elif isinstance(res.get("user_fallback"), dict) and res["user_fallback"].get("file_uri"):
                fb = res["user_fallback"]
                self._record_turn_workspace_output(
                    relative_path=str(fb.get("relative_path") or ""),
                    file_uri=str(fb.get("file_uri") or ""),
                    folder_uri=str(res.get("output_dir_uri") or ""),
                    tab_folder=str(res.get("tab_folder") or ""),
                )
            if res.get("status") == "success" and emit_token is not None:
                preview_imgs = self._select_inline_preview_images(res.get("produced_outputs") or [])
                if preview_imgs:
                    res["inline_previewed_images"] = [
                        str(it.get("relative_path") or "") for it in preview_imgs
                    ]
                for img in preview_imgs:
                    uri = str(img.get("file_uri") or "").strip()
                    alt = _html_escape(
                        os.path.basename(str(img.get("relative_path") or "Python Figure")),
                        quote=True,
                    )
                    emit_token(f'\n\n<img src="{uri}" alt="{alt}" />\n\n')
            return json.dumps(res, ensure_ascii=False)
        except (SandboxViolationError, OSError, ValueError) as e:
            logger.warning("run_workspace_python rejected/failed: %s", e)
            self._record_provenance(
                "run_workspace_python",
                "workspace",
                {"code_chars": len(str(code))},
                "error",
                str(e),
            )
            return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)

    def _handle_check_installed_bio_tools(self, args: Dict) -> str:
        from src.core.bio_shell_sandbox import detect_installed_bio_tools

        args = args or {}
        query = str(args.get("query") or "").strip()
        try:
            res = detect_installed_bio_tools(query=query)
            self._record_provenance(
                "check_installed_bio_tools",
                "workspace",
                {"query": query, "installed_count": res.get("installed_count", 0)},
                "success",
                f"{res.get('installed_count', 0)} tool(s)",
            )
            return json.dumps(res, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)

    def _handle_run_workspace_shell(self, args: Dict, *, emit_token=None) -> str:
        from src.core.bio_shell_sandbox import run_workspace_shell

        args = args or {}
        script = args.get("script", "")
        shell = str(args.get("shell") or "auto")
        execute = bool(args.get("execute", True))
        save_script_as = str(args.get("save_script_as") or "")
        timeout_seconds = args.get("timeout_seconds")
        try:
            res = run_workspace_shell(
                script=script,
                shell=shell,
                execute=execute,
                save_script_as=save_script_as,
                tab_name=self.tab_name,
                conversation_id=self.conversation_id,
                timeout=timeout_seconds or 120,
            )
            self._record_provenance(
                "run_workspace_shell",
                "workspace",
                {
                    "shell": res.get("shell", shell),
                    "executed": res.get("executed", execute),
                    "returncode": res.get("returncode"),
                    "save_script_as": save_script_as,
                },
                "success" if res.get("status") == "success" else "error",
                res.get("stdout", "") or res.get("stderr", "") or res.get("message", ""),
            )
            if res.get("status") == "success":
                produced = res.get("produced_files") or []
                for item in produced:
                    if isinstance(item, dict) and item.get("file_uri"):
                        self._record_turn_workspace_output(
                            relative_path=str(item.get("relative_path") or ""),
                            file_uri=str(item.get("file_uri") or ""),
                            folder_uri="",
                            tab_folder="",
                        )
                if emit_token is not None:
                    preview_imgs = self._select_inline_preview_images(produced)
                    if preview_imgs:
                        res["inline_previewed_images"] = [
                            str(it.get("relative_path") or "") for it in preview_imgs
                        ]
                    for img in preview_imgs:
                        uri = str(img.get("file_uri") or "").strip()
                        alt = _html_escape(
                            os.path.basename(str(img.get("relative_path") or "Bioinformatics Figure")),
                            quote=True,
                        )
                        emit_token(f'\n\n<img src="{uri}" alt="{alt}" />\n\n')
            elif isinstance(res.get("user_fallback"), dict) and res["user_fallback"].get("file_uri"):
                fb = res["user_fallback"]
                self._record_turn_workspace_output(
                    relative_path=str(fb.get("relative_path") or ""),
                    file_uri=str(fb.get("file_uri") or ""),
                    folder_uri="",
                    tab_folder="",
                )
            return json.dumps(res, ensure_ascii=False)
        except Exception as e:
            logger.warning("run_workspace_shell failed: %s", e)
            return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)

    def _handle_check_installed_packages(self, args: Dict) -> str:
        args = args or {}
        raw_query = str(args.get("query") or "").strip()
        ecosystem = str(args.get("ecosystem") or "all").strip().lower()
        if ecosystem not in ("all", "python", "r"):
            ecosystem = "all"
        terms = [t.strip().lower() for t in re.split(r"[,;\s]+", raw_query) if t.strip()]
        if not terms:
            return json.dumps({"status": "error", "message": "query must not be empty"}, ensure_ascii=False)

        out: Dict[str, Any] = {"status": "success", "query": raw_query, "ecosystem": ecosystem}
        if ecosystem in ("all", "python"):
            try:
                from src.core.python_sandbox import resolve_python_runtime

                rt = resolve_python_runtime()
                all_py = rt.get("installed_packages") or []
                hits = [
                    {"name": nm, "version": ver}
                    for nm, ver in all_py
                    if any(term in nm.lower() for term in terms)
                ][:40]
                out["python"] = {
                    "mode": rt.get("mode", ""),
                    "version": rt.get("version", ""),
                    "total_installed": len(all_py),
                    "matches": hits,
                }
            except Exception as e:
                out["python"] = {"error": str(e), "matches": []}

        if ecosystem in ("all", "r"):
            try:
                from src.core.r_engine import get_r_engine

                eng = get_r_engine()
                r_info = eng.detect()
                if r_info.get("available"):
                    all_r = eng.list_installed_packages()
                    hits = [
                        {"name": nm, "version": ver}
                        for nm, ver in all_r
                        if any(term in nm.lower() for term in terms)
                    ][:40]
                    out["r"] = {
                        "available": True,
                        "version": r_info.get("version", ""),
                        "total_installed": len(all_r),
                        "matches": hits,
                    }
                else:
                    out["r"] = {"available": False, "matches": []}
            except Exception as e:
                out["r"] = {"available": False, "error": str(e), "matches": []}

        return json.dumps(out, ensure_ascii=False)

    # ------------------------------------------------------------------ #
    #  Provenance tracking
    # ------------------------------------------------------------------ #
    @staticmethod
    def _record_provenance(tool: str, pool: str, args: dict, status: str, result: str):
        """Record one evidence-chain link into the shared ProvenanceCollector.

        Failure to record must never break the conversation, so any error is
        logged and swallowed. ``source`` is left empty here; upstream databases
        are inferred downstream when a tool's result is parsed into citations.
        """
        try:
            from src.core.provenance import get_collector
            get_collector().record(
                tool=tool,
                pool=pool,
                params=args or {},
                status=status,
                result_summary=result if status == "success" else "",
            )
        except Exception as e:
            logger.warning(f"Provenance recording skipped for '{tool}': {e}")

    # ------------------------------------------------------------------ #
    #  Plot result handling
    # ------------------------------------------------------------------ #
    def _notify_plot_failure(self, payload, raw_result: str, emit_token) -> str:
        """把绘图失败渲染成统一 ``<error_panel>``，并把提醒一并交给模型。

        为什么不让模型转述：R 的原始 stderr 里写着 ``install.packages(...)``，
        模型会原样复述，而 NixOS 上该命令必然失败（store 只读）。这里由 Python
        侧按平台生成指引、以标记形式**确定性**上屏，同时明确告知模型"用户已经
        看到修复面板"，避免它再编一套命令或把报错原文贴出来。

        UI 侧（``chat_bubble._extract_error_panels``）按 ``title|details`` 去重，
        因此模型对同一次失败重试多次时，用户只会看到一个面板。

        :return: 回给模型的结果 JSON（失败时尽量保留原有字段）。
        """
        try:
            from src.core.llm_errors import error_marker
            from src.core.r_engine import plot_failure_payload
        except Exception as e:  # 渲染指引失败不能反过来影响主流程
            logger.warning(f"Plot failure panel unavailable: {e}")
            return raw_result

        out = dict(payload) if isinstance(payload, dict) else {
            "status": "error", "message": raw_result}

        detail = str(out.get("message", "") or "")
        if out.get("r_stderr"):
            detail = f"{detail}\n\n{out['r_stderr']}"

        # 面板构建 + 上屏只允许"降级"，不允许"升级"：异常一律吞掉并退回原始
        # 结果。提醒必须是**内联**的（气泡内卡片），绝不能因为这里出问题而冒泡
        # 成任务级失败——那条路径会在聊天里弹 Toast 并中断本轮。
        try:
            # tool 层已按平台生成指引时直接复用，避免二次探测 R 环境（会拉起 R 进程）。
            guide = out.get("guidance")
            panel = guide if isinstance(guide, dict) else plot_failure_payload(detail)
            if emit_token is not None:
                emit_token(f"{error_marker(panel)}\n")
            self.log_fn("WARN",
                        f"Plotting failed; inline notice shown: {panel.get('title', '')}")
        except Exception as e:
            logger.warning(f"Plot failure notice skipped: {e}")
            return raw_result

        title = panel.get("title", "Chart Rendering Failed")
        out["message"] = (
            f"{detail}\n\n"
            f"[Notice: the figure could not be rendered. A fix-it panel titled '{title}' has "
            "already been shown to the user with platform-specific instructions. Do NOT output "
            "your own installation commands, do NOT paste R's raw error text, and do NOT claim "
            "the chart was drawn. Briefly tell the user the figure failed and what the panel "
            "says to do; continue helping with the rest of their request.]"
        )
        return json.dumps(out, ensure_ascii=False)

    def _handle_plot_result(self, result: str, emit_token) -> str:
        """Handle a ``plot_chart`` skill result.

        On success, a dedicated ``<rplot_card>`` marker (carrying the plot
        paths as base64-encoded JSON) is streamed directly to the UI via
        ``emit_token``. The UI turns it into a fixed R plot card widget with
        preview + downloads — it must NOT depend on the LLM re-echoing it.
        A short confirmation is returned to the LLM so it can narrate the
        result without re-printing the chart.

        On failure, a ``<error_panel>`` marker carries a platform-specific
        fix-it reminder (see :func:`src.core.r_engine.plot_failure_payload`)
        straight to the UI, so a broken R environment is reported to the user
        deterministically instead of relying on the model to relay it.
        """
        try:
            payload = json.loads(result)
        except (json.JSONDecodeError, TypeError):
            return result

        if not isinstance(payload, dict) or payload.get("status") != "success":
            return self._notify_plot_failure(payload, result, emit_token)

        title = payload.get("chart_title", "Chart")
        total_rows = payload.get("total_rows", 0)
        chart_type = payload.get("chart_type", "")

        # 为每个图分配唯一 plot_id，并生成一个稳定、人类可读的语义标签
        # plot_label（如 plot_2 "volcano - Differential expression"）。
        # AI 靠 plot_label 而非单纯的递增编号来区分多张图，从而更准确地
        # 回应用户"改第X张/那个散点图/火山图"之类的后续需求。
        self._plot_seq += 1
        plot_id = f"plot_{self._plot_seq}"
        plot_label = self._build_plot_label(plot_id, title, chart_type)
        self._plot_registry[plot_id] = {
            "script_path": payload.get("script_path", ""),
            # 纯绘图代码路径：修改图时优先基于它改写，避免重复包裹 prelude。
            "code_path": payload.get("code_path", ""),
            "data_path": payload.get("data_path", ""),
            "chart_title": title,
            "chart_type": chart_type,
            "plot_label": plot_label,
            "columns": payload.get("columns", []),
            "column_types": payload.get("column_types", {}),
            "preview": payload.get("preview", [])[:5],
            "total_rows": total_rows,
            "extra_packages": payload.get("extra_packages", []),
            # 原图画布尺寸（英寸）：后续 modify_chart 重绘时沿用，保持期刊尺寸。
            "figure_size": payload.get("figure_size") or None,
        }
        # 落盘持久化：runtime 每轮重建，但 registry 保留在磁盘上，后续轮次 /
        # 新会话仍可对这张图用自然语言继续修改。
        self._persist_plot_registry()

        # Pass everything the UI card needs in one base64-encoded JSON blob.
        # Base64 avoids any HTML-escaping / markdown mangling of the paths.
        import base64
        card_payload = {
            "plot_id": plot_id,
            "plot_label": plot_label,
            "chart_title": title,
            "svg_path": payload.get("svg_path", ""),
            "png_path": payload.get("png_path", ""),
            "pdf_path": payload.get("pdf_path", ""),
            "script_path": payload.get("script_path", ""),
            # 纯绘图代码（无沙箱 prelude）：复制 Markdown 时按 ```r 围栏原样带出，
            # 因此随卡片一起下发，避免复制方再去磁盘上反推。
            "code_path": payload.get("code_path", ""),
            "data_path": payload.get("data_path", ""),
            "columns": payload.get("columns", []),
            "preview": payload.get("preview", [])[:5],
            "total_rows": total_rows,
        }
        encoded = base64.b64encode(
            json.dumps(card_payload, ensure_ascii=False).encode("utf-8")
        ).decode("ascii")
        if emit_token is not None:
            emit_token(f'<rplot_card data="{encoded}"></rplot_card>\n')

        # Short confirmation for the LLM (do not re-print the whole chart).
        # 注入 plot_label 与已绘制的图目录，让 LLM 能清晰区分多图并支持后续修改。
        plot_list = self._plot_catalog_text()
        # 版式说明（如条目截断、刻度字号调整）需要转达给用户：这些是"为了可读性
        # 主动做过的取舍"，不能让用户以为图里就是全部数据。
        notes = payload.get("notes") or []
        note_text = ""
        if notes:
            note_text = ("Layout notes you MUST mention briefly and transparently: "
                         + " ".join(str(n) for n in notes) + " ")
        return json.dumps({
            "status": "success",
            "message": (
                f"Chart '{title}' rendered (SVG/PNG/PDF) and streamed to the user. "
                f"Its plot_id is '{plot_id}' (semantic label: {plot_label}). "
                f"Data has {total_rows} rows; full CSV saved locally. "
                f"{note_text}"
                f"Plots drawn so far in this conversation:\n{plot_list}\n"
                "Briefly summarize the chart's key finding for the user; do not re-print the data. "
                "If the user later asks to modify this chart, call the modify_chart tool with the "
                "matching plot_id above."
            ),
        }, ensure_ascii=False)

    @staticmethod
    def _build_plot_label(plot_id: str, title: str, chart_type: str) -> str:
        """Build a stable, human-readable semantic label for a chart.

        Instead of a bare incrementing id (``plot_2``), the label combines the
        id with the chart type and title, e.g. ``plot_2 [volcano] Differential
        expression``. This gives both the AI and the user a way to tell which
        chart corresponds to which requirement, which is essential when a single
        conversation draws several visualizations.
        """
        title = (title or "").strip() or "Chart"
        ctype = (chart_type or "").strip().lower()
        if ctype:
            return f'{plot_id} [{ctype}] {title}'
        return f'{plot_id} {title}'

    def _plot_catalog_text(self) -> str:
        """Render a compact catalog of every chart drawn in this conversation.

        Each line is ``<plot_id> [<type>] <title>`` so the AI can distinguish
        charts precisely when choosing which one to modify or describe.
        """
        if not self._plot_registry:
            return "none"
        lines = []
        for pid, info in self._plot_registry.items():
            label = info.get("plot_label") or self._build_plot_label(
                pid, info.get("chart_title", ""), info.get("chart_type", "")
            )
            lines.append(f"- {label}")
        return "\n".join(lines)

    def _ensure_disk_registry_loaded(self) -> None:
        """Merge the persisted plot registry into memory if this runtime was
        rebuilt (a fresh runtime starts with an empty registry even though
        charts drawn in previous turns/sessions exist on disk)."""
        if self._plot_registry:
            return
        disk = self._load_persisted_plot_registry()
        if not disk:
            return
        for pid, val in disk.items():
            self._plot_registry.setdefault(pid, val)
        seqs = [
            int(p.split("_")[-1])
            for p in disk
            if p.startswith("plot_") and p.split("_")[-1].isdigit()
        ]
        if seqs:
            self._plot_seq = max(self._plot_seq, max(seqs))

    def _build_modify_chart_catalog(self) -> str:
        """A single-line catalog string embedded into the modify_chart tool
        description so the LLM can pick the correct plot_id even across turns
        (when this runtime was rebuilt and only the persisted registry remains).
        """
        self._ensure_disk_registry_loaded()
        if not self._plot_registry:
            return "none yet (this will be the first chart)"
        return "; ".join(
            self._plot_registry[pid].get("plot_label")
            or self._build_plot_label(pid, self._plot_registry[pid].get("chart_title", ""),
                                      self._plot_registry[pid].get("chart_type", ""))
            for pid in self._plot_registry
        )

    def _refresh_modify_chart_tools(self, tools: List[Dict]) -> None:
        """Dynamically inject the current plot catalog into the modify_chart
        tool's ``plot_id`` parameter description.

        A single conversation can draw multiple charts; the plain incrementing
        plot_id is meaningless to the LLM. Embedding the live catalog (semantic
        labels like ``plot_2 [volcano] Differential expression``) lets the model
        distinguish one chart from another and pick the right one to modify.
        The catalog is refreshed each round because new charts may be drawn in
        earlier iterations of the same run.
        """
        catalog = self._build_modify_chart_catalog()
        for tool in tools or []:
            func = (tool or {}).get("function", {})
            if (func or {}).get("name") != "modify_chart":
                continue
            props = (func.get("parameters") or {}).get("properties", {})
            pid_desc = props.get("plot_id")
            if isinstance(pid_desc, dict):
                pid_desc["description"] = (
                    f"The plot_id of the chart to modify. Charts drawn in this conversation:\n"
                    f"{catalog}\n"
                    "If the user refers to a chart by its type, title, or the data it shows, "
                    "match it to the most relevant entry above and use that plot_id."
                )
            return

    # ------------------------------------------------------------------ #
    #  Chart modification
    # ------------------------------------------------------------------ #
    def _handle_modify_chart(self, args: dict, emit_token) -> str:
        """Modify a previously drawn chart and re-render it with the same data.

        Reads the original *pure plotting* R code (persisted alongside the chart),
        asks the LLM to produce a modified version honoring the user's natural
        language request, then re-runs the plot engine against the same data.
        The new result is streamed as a fresh ``<rplot_card>`` and registered as
        a new plot (so it can be modified again in a later turn).
        """
        plot_id = (args or {}).get("plot_id", "")
        modification_request = (args or {}).get("modification_request", "")
        # 兼容跨轮次：本轮 runtime 是新建的，registry 可能为空，
        # 从磁盘加载持久化注册表并合并到内存。
        if plot_id and plot_id not in self._plot_registry:
            self._ensure_disk_registry_loaded()

        if not plot_id or plot_id not in self._plot_registry:
            return json.dumps({
                "status": "error",
                "message": (
                    f"Unknown plot_id '{plot_id}'. Available plots in this conversation:\n"
                    f"{self._plot_catalog_text()}\n"
                    "Tell the user which chart to modify and ask them to clarify."
                ),
            }, ensure_ascii=False)

        info = self._plot_registry[plot_id]
        data_path = info.get("data_path", "")
        if not data_path or not os.path.exists(data_path):
            return json.dumps({
                "status": "error",
                "message": f"Data file for '{plot_id}' is missing ({data_path}). Cannot re-render.",
            }, ensure_ascii=False)

        # 优先读取"纯绘图代码"（无 prelude / 输出指令）；旧版注册只有完整脚本
        # 时，回退读取并剥离出其中的绘图部分。
        code_source = ""
        code_path = info.get("code_path", "")
        if code_path and os.path.exists(code_path):
            try:
                with open(code_path, "r", encoding="utf-8") as f:
                    code_source = f.read()
            except Exception as e:
                logger.warning(f"modify_chart: failed to read code_path {code_path}: {e}")
        if not code_source:
            script_path = info.get("script_path", "")
            if script_path and os.path.exists(script_path):
                try:
                    with open(script_path, "r", encoding="utf-8") as f:
                        code_source = self._extract_plot_code(f.read())
                except Exception as e:
                    logger.warning(f"modify_chart: failed to read script_path {script_path}: {e}")
        if not code_source:
            return json.dumps({
                "status": "error",
                "message": f"Source code for '{plot_id}' is missing. Cannot modify.",
            }, ensure_ascii=False)

        # 让 LLM 基于原绘图代码 + 修改需求生成新代码，并可选更新标题/类型。
        new_code, new_title, new_chart_type = self._generate_modified_script(
            code_source, modification_request, info
        )
        if not new_code:
            return json.dumps({
                "status": "error",
                "message": "Failed to generate a modified R script. Please try rephrasing the request.",
            }, ensure_ascii=False)

        # 用同一份数据重新渲染（沿用原图的扩展包，避免 pheatmap 等包未加载）。
        # 画布尺寸沿用原图，避免改一次配色就把期刊尺寸换成设备默认值。
        try:
            from src.core.plot_engine import PlotEngine
            engine = PlotEngine()
            plot_data = engine.load_plot_data(data_path)
            job_id = f"mod_{plot_id}_{int(time.time())}"
            stored_size = info.get("figure_size") or None
            figure_size = None
            if isinstance(stored_size, (list, tuple)) and len(stored_size) == 2:
                try:
                    figure_size = (float(stored_size[0]), float(stored_size[1]))
                except (TypeError, ValueError):
                    figure_size = None
            result = engine.run_plot(
                r_code=new_code,
                plot_data=plot_data,
                job_id=job_id,
                extra_packages=info.get("extra_packages") or None,
                figure_size=figure_size,
            )
        except Exception as e:
            logger.error(f"modify_chart re-render failed: {e}")
            return json.dumps({
                "status": "error",
                "message": f"Re-render failed: {e}",
            }, ensure_ascii=False)

        if result.success:
            # 组装与 plot_chart 一致的 payload，复用 rplot_card 流式输出逻辑。
            # 新标题/类型优先取 LLM 更新值，否则沿用旧值。
            payload = {
                "status": "success",
                "chart_title": new_title or info.get("chart_title", "Modified Chart"),
                "chart_type": new_chart_type or info.get("chart_type", ""),
                "svg_path": result.svg_path,
                "png_path": result.png_path,
                "pdf_path": result.pdf_path,
                "script_path": result.script_path,
                "code_path": result.code_path,
                "data_path": plot_data.data_path,
                "columns": plot_data.columns,
                "column_types": dict(plot_data.column_types or {}),
                "preview": plot_data.preview[:5],
                "total_rows": plot_data.total_rows,
                "extra_packages": info.get("extra_packages") or [],
                "figure_size": list(figure_size) if figure_size else None,
            }
            return self._handle_plot_result(json.dumps(payload, ensure_ascii=False), emit_token)
        # 重绘失败同样走统一提醒：与首次绘图共用同一条"平台相关修复指引"通道。
        failed = json.dumps({
            "status": "error",
            "message": f"Re-render failed: {result.error_message}",
            "r_stderr": (result.stderr or "")[:2000],
        }, ensure_ascii=False)
        return self._notify_plot_failure(json.loads(failed), failed, emit_token)

    def _handle_propose_plot_plan(self, args: dict, emit_token) -> str:
        """Propose an English data-visualization plan to the user and wait for confirmation.

        Triggered via the ``propose_plot_plan`` tool whenever the user asks to visualize
        data but did not specify the chart type / axes / title / styling. The handler:

        1. Asks the main LLM to analyze the data structure + the user's direction and
           produce a concrete, journal-style English plotting proposal (chart type, x,
           y, title, style/palette/theme, and a short rationale).
        2. Streams a ``<plot_plan data="...">`` marker (base64 JSON) to the UI, which
           renders a confirmation card the user can review / edit / translate / confirm.
        3. Returns an instruction to the LLM to NOT render yet and to wait for the user's
           confirmation.
        """
        request = (args or {}).get("request", "")
        data_context = (args or {}).get("data_context", "")

        plan = self._generate_plot_plan_text(request, data_context)
        if not plan:
            return json.dumps({
                "status": "error",
                "message": (
                    "Failed to produce a plotting plan. Please ask the user for more detail "
                    "about the data structure and the intended chart direction, then retry."
                ),
            }, ensure_ascii=False)

        # Stream the plan card to the UI (base64-encoded JSON, same pattern as <rplot_card>).
        import base64
        card_payload = {
            "request": request,
            "data_context": data_context,
            "plan_text": plan,
        }
        encoded = base64.b64encode(
            json.dumps(card_payload, ensure_ascii=False).encode("utf-8")
        ).decode("ascii")
        if emit_token is not None:
            emit_token(f'<plot_plan data="{encoded}"></plot_plan>\n')

        return json.dumps({
            "status": "success",
            "message": (
                "A plotting plan has been proposed to the user via a confirmation card. "
                "The user will review, edit, translate, and confirm it. You MUST NOT call "
                "plot_chart (or any other rendering tool) now. Wait for the user's next "
                "message; once they confirm the plan, follow their finalized requirements "
                "and call plot_chart to render the figure."
            ),
        }, ensure_ascii=False)

    def _handle_suggest_follow_ups(self, args: dict) -> str:
        """登记结构化追问建议，交由任务层随状态事件送到 UI 渲染胶囊按钮。

        与 :meth:`_handle_ask_user` 共用同一条结构化通道：payload 暂存在 runtime 实例
        上，任务层在 ``run()`` 返回后读取并转发。旧实现要求模型在文末输出
        ``[FOLLOW_UPS]`` 固定文本、再由正则解析——格式一旦漂移（漏写标记、列表符号
        不对、被 markdown 管线改写）整块建议就会丢失。改为函数调用后字段显式、
        参数可校验，且不会在答案正文里留下任何机器标记。

        结果写入 ``last_follow_ups``（``[{"tag": ..., "text": ...}]``）。
        """
        raw_items = (args or {}).get("questions") or []
        questions = []
        for item in raw_items:
            if isinstance(item, dict):
                text = str(item.get("text") or item.get("question") or "").strip()
                tag = str(item.get("tag") or "General").strip() or "General"
            else:
                text, tag = str(item or "").strip(), "General"
            if text:
                questions.append({"tag": tag, "text": text})

        # 去重后最多 8 条（与旧文本解析的 _MAX_QUESTIONS 上限一致）
        seen, unique = set(), []
        for q in questions[:12]:
            key = q["text"].lower()
            if key not in seen:
                seen.add(key)
                unique.append(q)

        if not unique:
            return json.dumps({
                "status": "error",
                "message": "No usable follow-up question was provided; pass a non-empty "
                           "'questions' array of {tag, text} items.",
            }, ensure_ascii=False)

        self.last_follow_ups = unique[:8]
        self.log_fn("INFO", f"Follow-up suggestions registered: {len(self.last_follow_ups)} item(s).")
        return json.dumps({
            "status": "success",
            "message": (f"Registered {len(self.last_follow_ups)} follow-up suggestion(s); "
                        f"they will be shown to the user as clickable chips. "
                        f"Do not repeat them in your answer."),
        }, ensure_ascii=False)

    def _handle_cite_references(self, args: dict) -> str:
        """登记参考文献：编号与引用 token 由本工具当场生成并回传。

        模型只提交结构化著录（标题/作者/年份/期刊/DOI/链接/支撑原文）；编号由
        :class:`~src.core.references.ReferenceRegistry` 分配，随后本工具把编号包装成
        **带超链接的可粘贴文本**（``<a href="ref://cite?n=3">[3]</a>``）回传。模型
        正文只需粘贴该 token——编号在工具调用这一刻就固定，正文不再参与编号分配，
        因此"列表与正文对不上""别名无人登记"这类问题从机制上消失。
        """
        from src.core.references import ReferenceRegistry, ReferenceItem

        raw_items = (args or {}).get("references") or []
        if not isinstance(raw_items, list):
            raw_items = []
        payloads = [r for r in raw_items if isinstance(r, dict)][:40]
        if not payloads:
            return json.dumps({
                "status": "error",
                "message": ("No usable reference was provided; pass a non-empty 'references' "
                            "array of objects, each with at least a 'title'."),
            }, ensure_ascii=False)

        if self.reference_registry is None:
            # 未注入注册表（如某些子任务路径）时本地兜底，保证工具不报错。
            self.reference_registry = ReferenceRegistry()

        entries = []
        replaced = cleared = 0
        for entry in payloads:
            item = ReferenceItem.from_ai_payload(entry, index=0)
            if not (item.title or item.url or item.doi or item.path):
                continue
            had_snippet = bool(item.snippet)
            if self._enforce_verbatim_snippet(item):
                replaced += 1
            elif had_snippet and not item.snippet:
                cleared += 1
            ref_id = self.reference_registry.add(item)
            entries.append({
                "citation_id": ref_id,
                "citation_token": citation_token(ref_id),
                "title": item.display_name,
                "doi": item.doi,
                "url": item.url,
            })

        if not entries:
            return json.dumps({
                "status": "error",
                "message": "Every submitted reference was empty; provide at least a title.",
            }, ensure_ascii=False)

        self.log_fn("INFO", f"References registered: {len(entries)} item(s) -> "
                            f"{[e['citation_id'] for e in entries]}"
                            + (f" (snippet rewritten: {replaced}, dropped: {cleared})"
                               if replaced or cleared else ""))
        return json.dumps({
            "status": "success",
            "references": entries,
            "message": (
                f"Registered {len(entries)} entr"
                f"{'y' if len(entries) == 1 else 'ies'}. Paste each entry's "
                f"'citation_token' VERBATIM at the claim it supports — for example "
                f"{entries[0]['citation_token']} for \"{entries[0]['title'][:60]}\". "
                "The number inside a token identifies the source: never change, renumber "
                "or re-type it (final numbering is applied by the app when the answer "
                "completes). Sources that came with a pre-assigned number (knowledge-base "
                "documents, tool results with a 'citation_token' field) must reuse THAT "
                "number/token. Do NOT write a References/Bibliography section yourself."
            ),
        }, ensure_ascii=False)

    def _enforce_verbatim_snippet(self, item) -> bool:
        """强制引用条目的支撑原文（snippet）为来源逐字内容（唯一执行点）。

        判定与处置（与 :mod:`~src.core.evidence` 的逐字标准一致）：

        * snippet 逐字命中已采集的原文（含省略号切分的片段级命中）：
          保留模型版本并置 ``verified=True``；
        * 不逐字、但能按 DOI / URL / 标题定位到已采集原文：
          用程序持有的原文**覆盖**模型版本（不信任模型复述），置 ``verified=True``；
        * 无任何原文可定位：清空 snippet（UI 显示"未记录支撑原文"），
          模型的改写/凭记忆文本绝不进入溯源链路。

        :return: True 表示 snippet 被程序改写（覆盖），False 表示保留或清空。
        """
        if not item.snippet:
            return False
        store = self.evidence_store
        if store.verify_snippet(item.snippet, doi=item.doi, url=item.url,
                                title=item.title) is not None:
            item.verified = True
            return False
        held = store.source_for(doi=item.doi, url=item.url, title=item.title)
        if held:
            self.log_fn(
                "INFO",
                f"Citation '{item.display_name[:60]}' snippet was not verbatim; replaced "
                f"with the captured source text ({len(held)} chars).")
            item.snippet = held
            item.verified = True
            return True
        self.log_fn(
            "WARNING",
            f"Citation '{item.display_name[:60]}' snippet could not be verified verbatim "
            f"against any captured source text; passage dropped (reference kept).")
        item.snippet = ""
        item.verified = False
        return False


    def _handle_ask_user(self, args: dict, emit_token) -> str:
        """Show an ask-user clarification card and pause the task for user input.

        The tool streams an ``<ask_user data="...">`` marker (base64 JSON) to the
        UI, which renders an interactive card (preset options + free text). The
        user's composed answer is re-sent as the next user message through the
        normal send pipeline. The return value instructs the LLM to stop and
        wait (end-turn), mirroring the propose_plot_plan protocol.
        """
        question = str((args or {}).get("question", "") or "").strip()
        if not question:
            return json.dumps({
                "status": "error",
                "message": (
                    "The 'question' argument is empty. Provide a concrete clarifying "
                    "question, or proceed with your best judgement instead of asking."
                ),
            }, ensure_ascii=False)

        options = [str(o).strip() for o in ((args or {}).get("options") or [])
                   if str(o).strip()][:8]
        payload = {
            "question": question,
            "options": options,
            "multi_select": bool((args or {}).get("multi_select", False)),
            "context": str((args or {}).get("context", "") or "").strip(),
        }
        import base64
        encoded = base64.b64encode(
            json.dumps(payload, ensure_ascii=False).encode("utf-8")
        ).decode("ascii")
        # 结构化通道：payload 暂存于 runtime 实例，任务层在 run() 返回后
        # 经状态事件送达 UI（文本标记只作历史持久化后备——它要穿过
        # markdown/链接化多层管线，存在被改写的风险，不能作为唯一通路）。
        self.last_ask_user = payload
        if emit_token is not None:
            emit_token(f'<ask_user data="{encoded}"></ask_user>\n')
        self.log_fn("INFO", f"Agent paused for user input: {question[:80]}")

        return json.dumps({
            "status": "success",
            "message": (
                "A clarification card with your question and options has been shown to "
                "the user. STOP NOW: do not call any further tool. End your turn with ONE "
                "short sentence (in the user's language) telling them to answer the "
                "question above. Their answer will arrive as the next user message; "
                "continue the task from there."
            ),
        }, ensure_ascii=False)

    #: 全文抽取向导的输入上限（字符）：全文只在这个一次性调用里出现，主模型只拿简报。
    _FULLTEXT_ANALYST_CHARS = 60000

    @classmethod
    def _fulltext_paper_key(cls, doi: str, url: str, title: str) -> str:
        norm_doi = cls._normalize_doi(doi)
        if norm_doi:
            return f"doi:{norm_doi}"
        clean_url = str(url or "").strip().lower()
        if clean_url:
            return f"url:{clean_url}"
        clean_title = " ".join(str(title or "").lower().split())
        if clean_title:
            return f"title:{clean_title}"
        return ""

    def _handle_request_fulltext(self, args: dict) -> str:
        """Ask the user for one paper's PDF, wait in-turn (with queue + dedupe), return a reading brief.

        Multiple concurrent workers / subagents can request different papers at once:
        distinct papers enqueue in the UI FIFO queue without blocking each other's
        submission, while concurrent requests for the SAME paper share one in-flight
        waiter so the user is never prompted twice.
        """
        args = args or {}
        title = " ".join(str(args.get("title") or "").split())[:200]
        doi = str(args.get("doi") or "").strip()
        doi = doi.split("doi.org/")[-1].strip() if "doi.org/" in doi else doi
        url = str(args.get("url") or "").strip()[:300]
        if not (title or doi or url):
            return json.dumps({
                "status": "error",
                "message": ("Nothing identifies the paper: pass at least a DOI, a title or "
                            "the landing-page URL, otherwise the user cannot know what to "
                            "download."),
            }, ensure_ascii=False)

        payload = {"doi": doi, "title": title, "url": url,
                   "reason": str(args.get("reason") or "").strip(),
                   # note：自动升级（见 _escalate_fulltext）带过来的"为什么没拿到"，
                   # 与模型自己写的 reason 分开，窗口据此显示准确的原因。
                   "note": str(args.get("note") or "").strip()}

        # 这个 DOI 已经有校验通过的本地 PDF：直接用，既不再联网也不再弹窗。
        from src.core import fulltext_store

        max_chars = args.get("max_chars")
        linked = ""
        if doi and self.fulltext_link_exempt:
            self.log_fn("INFO", "Developer self-test: DOI link memory is disabled for this "
                                "run; the PDF will not be remembered.")
        elif doi:
            try:
                linked = fulltext_store.resolve(doi, title)
            except Exception as e:
                logger.warning("fulltext_store.resolve failed for %s: %s", doi, e)
                linked = ""
        if linked:
            ok, brief_json = self._brief_from_pdf(linked, payload, doi, max_chars=max_chars)
            if ok:
                self.log_fn("INFO", f"Full text already linked to {doi}: "
                                    f"using {os.path.basename(linked)} (no download needed).")
                return brief_json
            # 关联的文件读不出正文：解除关联，老老实实回到"请用户交文件"。
            fulltext_store.unlink(doi)
            self.log_fn("WARNING", f"Linked PDF for {doi} is unusable; asking again.")

        waiter = self.fulltext_waiter
        if not callable(waiter):
            # 没有界面（子 Agent / 批处理）：如实报"拿不到"，让模型退回摘要作答，
            # 而不是反复请求一个永远不会开的窗口。
            return json.dumps({
                "status": "unavailable",
                "message": ("No UI is attached to this run, so the user cannot hand over the "
                            "PDF. Answer with the evidence you already have and state "
                            "plainly that only the abstract was available."),
            }, ensure_ascii=False)

        paper_key = "" if self.fulltext_link_exempt else self._fulltext_paper_key(doi, url, title)
        inflight_entry = None
        is_owner = True

        if paper_key:
            with _FULLTEXT_ASKED_LOCK:
                existing = _FULLTEXT_INFLIGHT.get(paper_key)
                if existing is not None:
                    inflight_entry = existing
                    is_owner = False
                elif paper_key in _FULLTEXT_ASKED_DOIS:
                    return json.dumps({
                        "status": "unavailable",
                        "message": ("This paper's full text was already requested during this "
                                    "turn and no usable PDF was obtained. Do NOT ask again this "
                                    "turn: answer with the sources you already have."),
                    }, ensure_ascii=False)
                else:
                    _FULLTEXT_ASKED_DOIS.add(paper_key)
                    inflight_entry = {"event": threading.Event(), "result": None}
                    _FULLTEXT_INFLIGHT[paper_key] = inflight_entry
                    is_owner = True

        if not is_owner and inflight_entry is not None:
            self.log_fn("INFO", f"Waiting on existing in-flight full-text request: "
                                f"{(title or doi or url)[:80]}")
            from src.core import fulltext_bridge
            inflight_entry["event"].wait(timeout=fulltext_bridge.DEFAULT_TIMEOUT)
            res_tuple = inflight_entry.get("result")
            ok, path, note = res_tuple if isinstance(res_tuple, tuple) else (False, "", "in-flight request ended")
        else:
            self.log_fn("INFO", f"Requesting the full text from the user: "
                                f"{(title or doi or url)[:80]}")
            ok, path, note = False, "", ""
            try:
                ok, path, note = waiter(payload)
            except Exception as e:
                self.log_fn("WARNING", f"Full-text rendezvous failed: {e}")
                ok, path, note = False, "", str(e)
            finally:
                if inflight_entry is not None:
                    inflight_entry["result"] = (bool(ok), str(path or ""), str(note or ""))
                    inflight_entry["event"].set()
                    if paper_key:
                        with _FULLTEXT_ASKED_LOCK:
                            if _FULLTEXT_INFLIGHT.get(paper_key) is inflight_entry:
                                _FULLTEXT_INFLIGHT.pop(paper_key, None)

        if not ok or not path:
            return json.dumps({
                "status": "unavailable",
                "message": (f"The user did not hand over a PDF ({note or 'no file'}). Do NOT "
                            "ask again this turn: answer with the sources you already have "
                            "and tell the user which paper's full text is missing."),
            }, ensure_ascii=False)

        ok, brief_json = self._brief_from_pdf(path, payload, doi, max_chars=max_chars)
        can_link_path = str(path or "").lower().endswith(fulltext_store.SUPPORTED_FULLTEXT_EXTS)
        if ok and doi and self.fulltext_link_exempt:
            self.log_fn("INFO", "Developer self-test: the delivered full text is NOT linked to "
                                f"{doi}; the next run has to ask again.")
        elif ok and doi and can_link_path:
            # 记下"这篇 = 这份文件"：下次同一篇直接用，不必再让用户下载。
            # 登记用的标题优先取参考文献注册表里的**原题**：模型给的 title 可能是译名，
            # 而出版社 PDF 只有英文，标题词对不上时登记会失败——那样下一篇还得再问一次
            # 同一份文件（正文本身已经读过，只是"记住"没成）。
            registered = self._title_for_doi(doi)
            if not fulltext_store.link(doi, path, registered or title) and registered:
                fulltext_store.link(doi, path, title)
        return brief_json

    def _brief_from_pdf(
        self,
        path: str,
        payload: dict,
        doi: str = "",
        max_chars: Optional[int] = None,
    ) -> tuple:
        """解析本地 PDF 或浏览器采集全文（.md/.txt），裁剪非正文尾部后直接返回正文；返回 ``(是否成功, JSON 文本)``。

        全文完整文本同时进入证据库（见 :meth:`_load_user_pdf`），因此引用校验能逐字命中；
        返回给模型上下文的则是裁掉 References / Acknowledgements / Disclaimers 等非正文尾部后的正文。
        """
        from src.core.fulltext_trimmer import trim_fulltext_pages

        pages, meta = self._load_user_pdf(path, payload)
        is_pdf = str(path or "").lower().endswith(".pdf")
        if not pages:
            kind_label = "a PDF" if is_pdf else "a full-text document"
            return False, json.dumps({
                "status": "unavailable",
                "message": (f"The file '{os.path.basename(path)}' could not be read as {kind_label} "
                            "with extractable text. Answer with what you have and tell the "
                            "user the file was unusable."),
            }, ensure_ascii=False)

        trim_res = trim_fulltext_pages(pages)
        trimmed_pages = trim_res.pages or pages
        body = "\n\n".join(f"[p{page}] {text}" for page, text in trimmed_pages)

        try:
            limit = int(max_chars) if max_chars is not None else self._FULLTEXT_ANALYST_CHARS
        except (TypeError, ValueError):
            limit = self._FULLTEXT_ANALYST_CHARS
        limit = max(2000, min(limit, 120000))
        truncated = len(body) > limit
        body_out = body[:limit]

        source_label = "user-provided PDF" if is_pdf else "browser-captured full text"
        self.log_fn(
            "INFO",
            f"Full text ready from {os.path.basename(path)} ({source_label}): "
            f"{len(trimmed_pages)}/{len(pages)} page block(s), "
            f"{len(body_out)} chars (saved {trim_res.saved_chars} chars)",
        )
        out = {
            "status": "success",
            "source": source_label,
            "pages": len(trimmed_pages),
            "total_pages": len(pages),
            "doi": str(meta.get("doi") or doi or ""),
            "content": body_out,
            "full_text": body_out,
            "chars": len(body),
            "truncated": truncated,
            "message": (
                "Trimmed full text extracted from the paper (non-body back-matter such as "
                "References, Acknowledgements, and Disclaimers removed to save context). "
                "The body is already in the app's evidence store, so verbatim snippets copied "
                "from it pass verification. Cite it like any other source."
            ),
        }
        if trim_res.removed_sections:
            out["original_chars"] = trim_res.original_chars
            out["trimmed_sections"] = trim_res.removed_sections
        return True, json.dumps(out, ensure_ascii=False)

    def _linked_fulltext_result(self, args: dict) -> Optional[str]:
        """``fetch_paper_fulltext`` 的本地优先：该 DOI 已关联 PDF/Markdown 就直接读取并裁剪出正文。

        用户交过一次的文件不该再联网取一遍：网络既慢又可能 503，而正确答案就躺在
        本地。若关联文件丢失、无法读取或解析失败，自动解除关联并返回 None，让后续
        链路继续（OA 查询或自动弹出手动递交窗口）。
        """
        doi = str((args or {}).get("doi") or "").strip()
        if not doi or self.fulltext_link_exempt:
            # 自检模式不读关联：同一篇每次都要重新走"请用户交文件"，否则测不到那条路。
            return None
        from src.core import fulltext_store

        title = str((args or {}).get("title") or "").strip()
        max_chars = (args or {}).get("max_chars")
        try:
            path = fulltext_store.resolve(doi, title)
        except Exception as e:
            logger.warning("fulltext_store.resolve failed for %s: %s", doi, e)
            fulltext_store.unlink(doi)
            return None
        if not path:
            return None
        ok, brief_json = self._brief_from_pdf(path, {"doi": doi, "title": title}, doi, max_chars=max_chars)
        if not ok:
            fulltext_store.unlink(doi)
            return None
        try:
            data = json.loads(brief_json)
        except (TypeError, ValueError):
            fulltext_store.unlink(doi)
            return None
        data["full_text"] = str(data.get("full_text") or data.pop("content", "") or "")
        data.pop("content", None)
        data["source"] = "linked local full text"
        data["conclusion"] = "user_provided_pdf"
        self.log_fn("INFO", f"Full text served from the linked file for {doi} "
                            f"({os.path.basename(path)}); network fetch skipped.")
        return json.dumps(data, ensure_ascii=False)

    # ------------------------------------------------------------------ #
    #  自动取全文失败 -> 同一轮内请用户交回 PDF
    # ------------------------------------------------------------------ #
    def _title_for_doi(self, doi: str) -> str:
        """按 DOI 在引用注册表里反查标题（弹窗要让用户知道"下哪一篇"）。"""
        target = self._normalize_doi(doi)
        if not target or self.reference_registry is None:
            return ""
        try:
            for item in self.reference_registry.items():
                if self._normalize_doi(getattr(item, "doi", "") or "") == target:
                    return str(getattr(item, "title", "") or "")
        except Exception as e:      # 反查失败只影响弹窗里的标题
            logger.debug(f"DOI title lookup failed: {e}")
        return ""

    @staticmethod
    def _normalize_doi(doi: str) -> str:
        text = str(doi or "").strip().lower()
        for prefix in ("https://doi.org/", "http://doi.org/",
                       "https://dx.doi.org/", "http://dx.doi.org/", "doi:"):
            if text.startswith(prefix):
                text = text[len(prefix):]
        return text.strip()

    def _escalate_fulltext(self, args: dict, raw: str) -> str:
        """自动取全文失败时，立刻把球交给用户（同一轮内等待），而不是让模型解释"取不到"。

        "失败"覆盖**所有**拿不到正文的形态，不只"这篇没有 OA 版本"：

        * ``no_open_access_copy``：确实没有免费副本；
        * ``incomplete_sources_failed``：来源被拦/超时/返回的不是 PDF（出版社 WAF 最常见）；
        * 工具调用直接抛异常（网络层故障，见调用点的 except 分支）。

        触发条件（缺一不可）：

        * 结果是"没拿到正文"——带 ``conclusion``（取值见上），参数错误之类的失败不打扰用户；
        * 本次运行挂着 waiter（主流程有界面；子 Agent 没有，保持工具原话）；
        * 这个 DOI 本轮还没问过（用户放弃后不再反复弹窗）。

        用户交回 PDF → 返回阅读简报（逐字引用 + 页码，正文已入证据库）；用户放弃 →
        返回原始结果并注明"已经问过用户、用户没有提供"，模型据实说明即可。
        """
        try:
            data = json.loads(raw) if isinstance(raw, str) else {}
        except (TypeError, ValueError):
            return raw
        if not isinstance(data, dict) or data.get("full_text"):
            return raw
        if not data.get("conclusion"):
            return raw
        if not callable(self.fulltext_waiter):
            return raw

        doi = self._normalize_doi(data.get("doi") or (args or {}).get("doi") or "")
        title = self._title_for_doi(doi) or str((args or {}).get("title") or "").strip()
        landing = str(data.get("landing_page_url") or (args or {}).get("url") or "").strip()
        paper_key = "" if self.fulltext_link_exempt else self._fulltext_paper_key(doi, landing, title)
        if paper_key:
            with _FULLTEXT_ASKED_LOCK:
                if paper_key in _FULLTEXT_ASKED_DOIS and paper_key not in _FULLTEXT_INFLIGHT:
                    return raw
        failed = [str(x) for x in (data.get("sources_failed") or []) if str(x).strip()]
        self.log_fn(
            "INFO",
            "Open-access full text unavailable for "
            f"{doi or 'this paper'}; queueing user full-text request.")
        # 给用户看的原因要区分"没有免费副本"与"自动下载被拦"：前者是论文性质，
        # 后者多半是出版社 WAF 挡了机器请求——把技术细节括在句子里，便于用户
        # 判断该不该自己再试一次下载。
        note = (tr("The automatic download did not succeed ({detail}).").format(
                    detail="; ".join(failed[:2]))
                if failed else
                tr("No open-access copy was found for this paper."))
        answer_raw = self._handle_request_fulltext({
            "doi": doi,
            "title": title,
            "url": landing,
            "reason": str((args or {}).get("reason") or "").strip(),
            "max_chars": (args or {}).get("max_chars"),
            "note": note,
        })

        try:
            answer = json.loads(answer_raw) if isinstance(answer_raw, str) else {}
        except (TypeError, ValueError):
            answer = {}
        if isinstance(answer, dict) and answer.get("status") == "success":
            merged = dict(data)
            merged.pop("conclusion", None)
            merged.pop("sources_failed", None)
            if "is_oa" in merged:
                # 用户交回的文件就是可读正文：这条结论不该继续挂着 False。
                merged["is_oa"] = True
            body_text = str(answer.get("full_text") or answer.get("content") or "")
            merged.update({
                "source": str(answer.get("source") or "user-provided PDF"),
                "full_text": body_text,
                "pages": answer.get("pages", 0),
                "total_pages": answer.get("total_pages", answer.get("pages", 0)),
                "chars": int(answer.get("chars") or len(body_text)),
                "truncated": bool(answer.get("truncated", False)),
                "doi": str(answer.get("doi") or doi),
                "conclusion": "user_provided_pdf",
                "message": (
                    "The trimmed paper body is now available (non-body back-matter such as "
                    "References, Acknowledgements, and Disclaimers removed to save context). "
                    "Use it directly and quote verbatim for cite_references."),
            })
            if answer.get("trimmed_sections"):
                merged["trimmed_sections"] = answer["trimmed_sections"]
            if answer.get("original_chars"):
                merged["original_chars"] = answer["original_chars"]
            return json.dumps(merged, ensure_ascii=False)

        # 用户放弃 / 文件不可用：把"问过了"写进结果，模型据实说明即可，别再请求一次。
        fallback = dict(data)
        fallback["user_asked"] = True
        fallback["message"] = (
            str(data.get("message") or "").strip()
            + " The app already asked the user for their own PDF and no usable copy was "
              "handed over; answer with what you have and name the paper.")
        return json.dumps(fallback, ensure_ascii=False)

    def _load_user_pdf(self, path: str, payload: dict):
        """解析用户提供的 PDF 或浏览器采集的完整正文（.md/.txt），并纳入逐字证据库。

        入库这一步有两个作用：``cite_references`` 提交的 snippet 会与"已采集原文"逐字
        校验（见 :meth:`_enforce_verbatim_snippet`），引用弹窗也能显示被引用的原文，
        而不是空着。
        """
        low = str(path or "").lower()
        if low.endswith((".md", ".txt", ".markdown")):
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    raw_text = f.read().strip()
            except Exception as e:
                self.log_fn("WARNING", f"Cannot read the provided full-text file: {e}")
                return [], {}
            if not raw_text:
                return [], {}
            # 按约 3500 字符逻辑分页，复用下游按问题挑页与逐字简报抽取逻辑。
            chunk_size = 3500
            pages = []
            buf: List[str] = []
            buf_len = 0
            for para in re.split(r"\n{2,}", raw_text):
                para = para.strip()
                if not para:
                    continue
                if buf and buf_len + len(para) > chunk_size:
                    pages.append((len(pages) + 1, "\n\n".join(buf)))
                    buf, buf_len = [], 0
                if len(para) > chunk_size:
                    for start in range(0, len(para), chunk_size):
                        pages.append((len(pages) + 1, para[start:start + chunk_size]))
                else:
                    buf.append(para)
                    buf_len += len(para) + 2
            if buf:
                pages.append((len(pages) + 1, "\n\n".join(buf)))
            meta = {
                "doi": str(payload.get("doi") or ""),
                "title": str(payload.get("title") or ""),
                "source": "browser-captured full text",
            }
            self.evidence_store.add_source(
                raw_text,
                doi=meta["doi"],
                url=str(payload.get("url") or ""),
                title=meta["title"],
            )
            return pages, meta

        from src.core.pdf_text import extract_pdf

        try:
            pages, meta = extract_pdf(path)
        except Exception as e:
            self.log_fn("WARNING", f"Cannot read the provided PDF: {e}")
            return [], {}
        body = "\n".join(text for _page, text in pages)
        if not body.strip():
            return [], meta
        self.evidence_store.add_source(
            body,
            doi=str(payload.get("doi") or meta.get("doi") or ""),
            url=str(payload.get("url") or ""),
            title=str(payload.get("title") or meta.get("title") or ""))
        return pages, meta

    def _select_fulltext_pages(self, pages, query: str):
        """按与问题的词面重合度挑页：超预算时先留"相关的那几页"。

        负号是为了直接用一个升序 sort 拿到"重合度高 -> 页码小"的顺序（同分时靠前的
        页优先：引言/结果通常在前面）。
        """
        tokens = {t for t in re.findall(r"[A-Za-z]{3,}|\d+", str(query or "").lower())}
        scored = [(-sum(1 for t in tokens if t in str(text or "").lower()), page, text)
                  for page, text in pages or []]
        scored.sort(key=lambda item: (item[0], item[1]))
        picked, used = [], 0
        for _neg, page, text in scored:
            size = len(text)
            if picked and used + size > self._FULLTEXT_ANALYST_CHARS:
                continue
            picked.append((page, text))
            used += size
            if used >= self._FULLTEXT_ANALYST_CHARS:
                break
        picked.sort(key=lambda item: item[0])
        return picked, used

    def _analyse_fulltext(self, pages, payload: dict) -> str:
        """抽取子代理：读全文，只回"与当前问题相关"的要点 + 原文片段 + 页码。"""
        question = (self.current_query or str(payload.get("reason") or "")
                    or str(payload.get("title") or "")).strip()
        picked, used = self._select_fulltext_pages(pages, question)
        if not picked:
            return ""
        body = "\n\n".join(f"[p{page}] {text}" for page, text in picked)
        paper = " / ".join(part for part in (str(payload.get("title") or "").strip(),
                                             str(payload.get("doi") or "").strip()) if part)
        prompt = (
            "You are a reading sub-agent. A researcher asked the question below and the "
            "paper's full text is attached page by page. Extract ONLY what is needed to "
            "answer that question — do not summarize the paper as a whole.\n"
            "Output, in this order:\n"
            "1. 3-8 bullet points, each a claim the full text actually supports, written in "
            "the user's language, ending with the page number like [p7].\n"
            "2. Under each bullet, one VERBATIM quote from the text (exact wording, 10-40 "
            "words, keep the paper's original language) with its page number. Never "
            "paraphrase inside quotes; if no exact quote supports a bullet, drop that "
            "bullet.\n"
            "3. One short line: any limitation, contradiction or missing piece that matters "
            "for the question.\n"
            "If the full text does not answer the question at all, reply with exactly "
            "NOT_FOUND plus one sentence saying what is missing."
        )
        block = (f"Question: {question}\nPaper: {paper or '(title unknown)'}\n"
                 f"Pages sent: {len(picked)} of {len(pages)} "
                 f"({used} chars, most relevant pages first)\n\nFULL TEXT:\n{body}")
        try:
            resp = self._llm_step([{"role": "system", "content": prompt},
                                   {"role": "user", "content": block}], [])
            return str((resp or {}).get("content") or "").strip()
        except Exception as e:
            # 兜底：抽取失败也要把链路走完——给模型正文开头，总比"没等到全文"强。
            self.log_fn("WARNING", f"Full-text reading sub-agent failed: {e}")
            return body[:4000]

    def _generate_plot_plan_text(self, request: str, data_context: str) -> str:
        """Ask the LLM to produce an English plotting proposal (natural-language text)."""
        prompt = (
            "You are an expert bioinformatician and data-visualization designer. "
            "The user wants to visualize some data but did NOT fully specify the chart. "
            "Based on the data structure below and the user's general direction, propose a "
            "concrete, publication-quality plotting plan.\n\n"
            "Output requirements:\n"
            "- Respond ONLY with a concise English plan using short bullet lines. Do NOT add "
            "any markdown fences, headers, or extra prose.\n"
            "- Explicitly state: the recommended chart_type, the x column, the y column, an "
            "optional size/label column, a suggested title, the style/palette/theme, and one "
            "short rationale sentence.\n"
            "- Keep it actionable so the AI can later translate it into a plot_chart call.\n"
            "- If the user hinted a specific direction, honor it; otherwise pick the most "
            "academically appropriate chart for the data.\n"
            "- Unless the user asks for another look, keep the project DEFAULT figure style "
            "below (say 'default style' rather than inventing palettes):\n"
            f"{plot_styles.describe_defaults()}\n"
            f"{plot_styles.describe_overrides()}\n\n"
            f"User's visualization request: {request or '(not specified)'}\n\n"
            f"Data structure (columns, types, preview rows):\n{data_context or '(not provided)'}"
        )
        try:
            resp = self.main_llm.chat(messages=[{"role": "user", "content": prompt}])
            content = (resp or {}).get("content", "") or ""
            content = re.sub(r"^```(?:text|markdown)?\s*", "", content.strip())
            content = re.sub(r"\s*```$", "", content)
            content = re.sub(r"^#+\s*", "", content, flags=re.MULTILINE)
            return content.strip()
        except Exception as e:
            logger.error(f"propose_plot_plan generation failed: {e}")
            return ""

    def _generate_modified_script(self, original_code: str, request: str, info: dict) -> tuple:
        """Ask the LLM to produce a modified R script for an existing chart.

        Returns ``(script, new_title, new_chart_type)``. The LLM may declare an
        updated title / chart type via trailing ``# CHART_TITLE:`` /
        ``# CHART_TYPE:`` comment lines (parsed and stripped); otherwise the
        original values are kept.
        """
        preview_rows = info.get("preview", [])
        preview_text = "\n".join(
            " | ".join(str(c) for c in row) for row in preview_rows
        ) or "(no rows)"
        col_types = ", ".join(
            f"{k}={v}" for k, v in (info.get("column_types") or {}).items()
        ) or "unknown"
        prompt = (
            "You are an expert R/ggplot2 developer. Below is the R plotting code that "
            "produced a chart, together with the user's requested modification. "
            "Rewrite the code so the chart reflects the user's request.\n\n"
            "Environment contract (MUST follow):\n"
            "- The dataset is ALREADY loaded as a data.frame named `.data`. Do NOT read "
            "any CSV file, do NOT change/load the data, do NOT write any file.\n"
            "- The final plot object MUST be assigned to a variable named `p`; for a "
            "base-graphics chart (e.g. an igraph network) define a function named "
            "`draw_plot` that draws the figure instead of assigning `p`. The runtime "
            "prints `p` (or calls `draw_plot()`) onto the SVG/PNG/PDF devices for you, "
            "so do NOT open any device, do NOT call `print()`, `dev.off()`, `svg()`, "
            "`png()`, `pdf()`.\n"
            "- Use the existing column names exactly as shown below; coerce types if "
            "needed (e.g. `as.factor(...)`, `as.numeric(...)`) but never rename data.\n"
            "- Keep the overall data-to-geometry mapping unless the user asks otherwise.\n"
            "- If the user asks to change the title or chart type, reflect it in code "
            "and ALSO declare it with comment lines at the END of the script:\n"
            "  `# CHART_TITLE: <new title>` and/or `# CHART_TYPE: <new chart type>` "
            "(e.g. bar, line, scatter, box, heatmap, histogram). These comment lines "
            "are optional; omit them if unchanged.\n"
            "- Change ONLY what the user asked for and keep the rest of the figure as it "
            "is, so the chart stays in the project's default publication style:\n"
            f"{plot_styles.describe_defaults()}\n"
            "Output ONLY the R code, no markdown fences, no explanations.\n\n"
            f"Chart title: {info.get('chart_title', '')}\n"
            f"Chart type: {info.get('chart_type', '')}\n"
            f"Columns: {', '.join(info.get('columns', [])) or 'unknown'}\n"
            f"Column types: {col_types}\n"
            f"Data preview (first rows):\n{preview_text}\n\n"
            f"User modification request: {request}\n\n"
            "Current R plotting code:\n```r\n" + original_code + "\n```"
        )
        try:
            resp = self.main_llm.chat(messages=[{"role": "user", "content": prompt}])
            content = (resp or {}).get("content", "") or ""
            # 去除可能的 markdown 代码围栏。
            content = re.sub(r"^```(?:r|R)?\s*", "", content.strip())
            content = re.sub(r"\s*```$", "", content)
            # 解析可选的标题/类型声明行，并从代码中剥离。
            new_title = ""
            new_chart_type = ""
            m_title = re.search(r"^#\s*CHART_TITLE:\s*(.+?)\s*$", content, re.MULTILINE)
            m_type = re.search(r"^#\s*CHART_TYPE:\s*(.+?)\s*$", content, re.MULTILINE)
            if m_title:
                new_title = m_title.group(1).strip()
            if m_type:
                new_chart_type = m_type.group(1).strip().lower()
            content = re.sub(r"^#\s*CHART_(TITLE|TYPE):.*$\n?", "", content, flags=re.MULTILINE)
            return content.strip(), new_title, new_chart_type
        except Exception as e:
            logger.error(f"modify_chart script generation failed: {e}")
            return "", "", ""

    @staticmethod
    def _extract_plot_code(full_script: str) -> str:
        """Strip the sandbox prelude and output directives from a composed
        script, leaving only the user-visible plotting code."""
        marker = full_script.find("# --- output device directives ---")
        if marker != -1:
            full_script = full_script[:marker]
        end_prelude = full_script.rfind("# --- end prelude ---")
        if end_prelude != -1:
            full_script = full_script[end_prelude + len("# --- end prelude ---"):]
        return full_script.strip()

    # -- plot registry persistence -------------------------------------- #
    def _persist_plot_registry(self) -> None:
        """Persist the in-memory plot registry to disk (best-effort)."""
        try:
            from src.core.plot_engine import PlotEngine
            PlotEngine().save_plot_registry(self._plot_registry)
        except Exception as e:
            logger.warning(f"persist plot registry failed: {e}")

    def _load_persisted_plot_registry(self) -> dict:
        """Load the plot registry persisted on disk by previous turns/sessions."""
        try:
            from src.core.plot_engine import PlotEngine
            return PlotEngine().load_plot_registry()
        except Exception as e:
            logger.warning(f"load plot registry failed: {e}")
            return {}

    # ------------------------------------------------------------------ #
    #  Citation extraction
    # ------------------------------------------------------------------ #
    #: 工具结果条目中可作为"逐字原文"的字段（按优先级取第一个**可用**值）。
    #: 可用性判据统一在 :func:`src.core.evidence.is_usable_source_text`：检索列表里的
    #: 占位串（``"No abstract"`` / ``"Fetch via ..."`` 一类）长度远不及一条摘要，
    #: 会被同一门槛挡下，无需在本处再维护一份占位串字面量清单。
    #: 采集优先级（**信息面从大到小**）：OA 正文 > 摘要 > 片段。逐字校验与引用片段
    #: 展示都要尽可能完整的原文——只拿摘要比对，正文里的原句一律对不上，只能退回
    #: 更短的摘要片段。
    _EVIDENCE_TEXT_KEYS = ("full_text", "abstract", "abstractText", "snippet",
                           "summary", "content")
    _EVIDENCE_URL_KEYS = ("url", "pdf_url", "landing_page_url", "link")
    _EVIDENCE_TITLE_KEYS = ("title", "name")

    def _harvest_evidence(self, raw: str) -> None:
        """把工具结果中的逐字原文（摘要/片段）采集进证据库（截断前调用）。

        只解析 JSON 结构（``{"results": [...]}`` 列表形或单条 dict 形），纯文本
        结果直接跳过。防御式实现：任何解析失败都不影响工具结果本身。
        """
        if not isinstance(raw, str):
            return
        if not raw.lstrip().startswith(("{", "[")):
            return
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, ValueError):
            return
        if isinstance(data, dict):
            items = data.get("results") if isinstance(data.get("results"), list) else [data]
        elif isinstance(data, list):
            items = data
        else:
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            texts = [str(item.get(key) or "").strip()
                     for key in self._EVIDENCE_TEXT_KEYS]
            texts = [text for text in texts if is_usable_source_text(text)]
            if not texts:
                continue
            url = next((str(item.get(k) or "").strip()
                        for k in self._EVIDENCE_URL_KEYS if item.get(k)), "")
            title = next((str(item.get(k) or "").strip()
                          for k in self._EVIDENCE_TITLE_KEYS if item.get(k)), "")
            # 按优先级**反向**入库：``source_for`` 取最新一条，于是同一 DOI 的正文
            # 优先于摘要返回；被 ``evidence._MAX_SOURCE_CHARS`` 拒掉的超长正文也不会
            # 连累摘要——摘要已在库里，来源不会整条消失。
            for text in reversed(texts):
                self.evidence_store.add_source(
                    text, doi=str(item.get("doi") or ""), url=url, title=title)

    #: 注入到工具结果条目里的引用编号字段名（**唯一事实来源**）：模型正文写 ``[该编号]``
    #: 即可引用该来源，无需自拟 key，也不需要 cite_references 登记。系统提示词
    #: （chat_tasks 的 RESPONSE GUIDELINES）引用的是同一个字面量。
    TOOL_CITE_ID_FIELD = "_mcp_cite_id"
    #: 注入到工具结果条目里的**可粘贴引用 token** 字段名：带超链接的编号文本，
    #: 由 :func:`src.core.references.citation_token` 生成。编号与链接同源，
    #: 模型只需原样粘贴，不再由正文反推编号。
    TOOL_CITE_TOKEN_FIELD = "citation_token"

    def _collect_tool_citations(self, tool_name: str, result: str) -> str:
        """把工具结果里的来源列表登记进注册表，并把编号与引用 token 注入各条目。

        **本地技能与远程 MCP 共用此实现**（见 ``_dispatch_tool`` 的两个分支）：
        凡是返回 ``{"results": [{"url"/"title"/"abstract", ...}]}`` 的工具结果，
        其来源都会获得一个编号，随后连同带超链接的 token 一起写回条目：

        * ``_mcp_cite_id``：编号（机器可读，供程序侧核对）；
        * ``citation_token``：``<a href="ref://cite?n=3">[3]</a>``，模型原样粘贴。

        编号在这一步就固定，模型不必自拟 ``[pksreview2022]`` 这类别名，程序也不
        需要对正文做任何别名解析。解析失败或结构不符时原样返回，绝不影响工具结果。
        """
        if not isinstance(result, str):
            result = json.dumps(result, ensure_ascii=False)
        try:
            res_data = json.loads(result)
            if isinstance(res_data, dict) and "results" in res_data:
                for item in res_data["results"]:
                    if not isinstance(item, dict):
                        continue
                    source_url = item.get("url") or item.get("pdf_url") or item.get("landing_page_url")
                    source_title = (
                        item.get("title") or item.get("name") or item.get("pref_name")
                        or item.get("display_name") or item.get("scientific_name")
                        or f"Result from {tool_name}"
                    )
                    if source_url:
                        # 逐字原文：只有达到"可引用原文"门槛的摘要才作为支撑原文。
                        # 达不到门槛的（占位串 / "No abstract" / 三五个词的碎片）
                        # 一律登记为**无原文**——引用卡会明确显示"未记录支撑原文"，
                        # 绝不把不是原文的字符串放到 "Cited passage" 上。
                        source_text = str(item.get("abstract") or "").strip()
                        if not is_usable_source_text(source_text):
                            source_text = ""
                        ref_id = self.cite_collector({
                            "path": source_url,
                            "page": 1,
                            "name": f"[Online] {source_title}",
                            # 完整原文（不再截断）：snippet 必须是来源逐字内容。
                            "search_text": source_text,
                        })
                        if ref_id:
                            item[self.TOOL_CITE_ID_FIELD] = ref_id
                            item[self.TOOL_CITE_TOKEN_FIELD] = citation_token(ref_id)
                return json.dumps(res_data, ensure_ascii=False)
        except json.JSONDecodeError:
            pass
        return result

    # ------------------------------------------------------------------ #
    #  Small helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _emit_tool_start(name: str, args: dict, emit_token: Callable[[str], None]):
        """给用户看的工具步骤：像研究者在做事，而不是打印函数名和参数 JSON。"""
        args = args or {}

        def _short(value, limit=120):
            text = " ".join(str(value or "").split())
            return text if len(text) <= limit else text[:limit] + "..."

        query = _short(args.get("query") or args.get("term") or args.get("q"), 100)
        doi = _short(args.get("doi") or args.get("paper_doi"), 80)

        if name in ("search_academic_literature", "search_literature"):
            step = f"Searching the literature: {query}" if query else "Searching the literature"
        elif name == "search_preprints":
            step = f"Checking preprints: {query}" if query else "Checking preprints"
        elif name in ("fetch_open_access_pdf", "fetch_pubmed_abstract"):
            step = f"Reading the full text: {doi}" if doi else "Reading the full text"
        elif name == "traverse_citation_graph":
            step = f"Following citations: {doi}" if doi else "Following citations"
        elif name in ("fetch_webpage_content", "search_web"):
            step = f"Reading the web: {query}" if query else "Reading the web"
        elif name == "cite_references":
            step = "Preparing the reference list"
        elif name == "suggest_follow_ups":
            step = "Preparing follow-up questions"
        elif name == "ask_user":
            step = "Checking one detail with you"
        elif name == "write_workspace_file":
            rel = _short(args.get("relative_path"), 80)
            scope = str(args.get("scope") or "output").strip().lower()
            label = "scratch note" if scope == "scratch" else "result file"
            step = f"Saving {label}: {rel}" if rel else f"Saving {label}"
        elif name == "edit_workspace_file":
            rel = _short(args.get("relative_path"), 80)
            step = f"Updating workspace file: {rel}" if rel else "Updating workspace file"
        elif name == "read_workspace_file":
            rel = _short(args.get("relative_path"), 80)
            step = f"Reading workspace file: {rel}" if rel else "Reading workspace file"
        elif name == "display_workspace_file":
            rel = _short(args.get("relative_path"), 80)
            step = f"Displaying workspace file: {rel}" if rel else "Displaying workspace file"
        elif name == "list_workspace_files":
            step = "Checking workspace files"
        elif name == "read_external_file":
            p = _short(args.get("path"), 80)
            step = f"Requesting read-only access: {p}" if p else "Requesting external file read"
        elif name == "list_external_directory":
            p = _short(args.get("path"), 80)
            step = f"Requesting read-only directory listing: {p}" if p else "Listing external directory"
        elif name == "write_external_file":
            p = _short(args.get("path"), 80)
            step = f"Requesting write approval: {p}" if p else "Requesting external file write"
        elif name == "check_installed_bio_tools":
            q = _short(args.get("query"), 60)
            step = f"Checking installed bio CLI tools: {q}" if q else "Checking installed bio CLI tools"
        elif name == "run_workspace_shell":
            script_name = _short(args.get("save_script_as"), 60)
            if args.get("execute") is False:
                step = f"Saving bioinformatics script: {script_name}" if script_name else "Saving bioinformatics script"
            else:
                step = f"Running bioinformatics shell script: {script_name}" if script_name else "Running bioinformatics shell script"
        else:
            step = f"Working on {name.replace('_', ' ')}"

        emit_token(f"<mcp_process>{step}</mcp_process>\n")

    def _fit_result_budget(self, name: str, args: Dict) -> Dict:
        """给自带截断能力的全文工具注入运行时的结果预算（唯一来源）。

        全文工具自己会按 ``max_chars`` 截断并标注 ``truncated``。若运行时再按窗口做
        一次 head+tail 截断，两刀叠加：205K 窗口下 6 万字符的正文被腰斩到 2 万，砍掉
        的正是中段的 Methods / Results —— 模型抓了全文也拿不到要引的数值，抓全文这
        个动作本身成了负收益。这里把预算统一成 ``self._tool_result_chars``，工具切完
        即达上限，运行时不再二次截断。

        模型显式给出的 ``max_chars``（例如刻意只要一段短摘录）优先，不覆盖。
        """
        if name not in _FULLTEXT_TOOLS or args.get("max_chars"):
            return args
        budget = max(1_000, self._tool_result_chars - _RESULT_WRAPPER_RESERVE)
        logger.debug("Full-text budget injected: %s max_chars=%d (runtime budget %d chars)",
                     name, budget, self._tool_result_chars)
        return {**args, "max_chars": budget}

    @staticmethod
    def _truncate(text: str, limit: int) -> str:
        """超长工具结果截断为 head + tail 形式（上限不变）。

        纯头部硬切会把 JSON 尾部汇总字段、文献列表末尾条目（DOI/URL/
        统计常在末尾）全部切掉，且可能把 JSON 切成非法半截。head+tail
        在总长度不变的前提下保留两端信息，中段插入含省略量的明确标记。
        """
        text = text or ""
        if len(text) <= limit:
            return text
        reserve = 64  # 省略标记自身长度预算
        head = max(1, int((limit - reserve) * 0.75))
        tail = max(0, limit - reserve - head)
        omitted = len(text) - head - tail
        mid = f"\n...[... omitted {omitted} chars ...]...\n"
        if tail > 0:
            return text[:head] + mid + text[-tail:]
        return text[:head] + mid

    @staticmethod
    def _stream_final_text(content: str, emit_token: Callable[[str], None], is_cancelled):
        """非流式最终答案的轻量打字机回放。

        纯视觉平滑效果：UI 端另有 60ms 渲染节流。块尺寸 32 字符、间隔
        5ms 时 2000 字回答约 0.3s 回放完毕；旧实现（5 字符 / 15ms）会
        引入约 6s 的固定空转延迟，是纯浪费。
        """
        # 回放同样要过暂扣器：非流式回退路径拿到的 content 里也可能夹着文本
        # 形态的工具调用（口径见 src/core/tool_call_leak.py）。
        leak_filter = ToolCallStreamFilter()
        for i in range(0, len(content), 32):
            if is_cancelled():
                break
            chunk = leak_filter.feed(content[i:i + 32])
            if chunk:
                emit_token(chunk)
            time.sleep(0.005)
        tail = leak_filter.flush()
        if tail:
            emit_token(tail)

    @staticmethod
    def _emit_cancel_notice(emit_token: Callable[[str], None]):
        emit_token("\n\n[⛔ Generation halted by user.]")

    def cancel(self):
        self._is_cancelled = True
        if hasattr(self.main_llm, "cancel"):
            self.main_llm.cancel()
