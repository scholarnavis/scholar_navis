"""Pure-Python helpers for bridging browser web-guidance context with Scholar Navis chat tabs.

Used by both ``src/task/chat_tasks.py`` (context injection across restarts),
``src/tools/chat_mixins/`` (GUI bubble formatting & sync), and ``src/api/api_server.py``.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

_FALLBACK_NON_LITERATURE_TAGS: Tuple[str, ...] = (
    "Bioinformatics",
    "Code",
    "Ecology",
    "Enrichment",
    "Function",
    "Genomics",
    "ID Mapping",
    "Interaction",
    "Metabolomics",
    "Phytochemistry",
    "Proteomics",
    "Regulatory Genomics",
    "Sequence",
    "Structure",
    "Systems Biology",
    "Taxonomy",
    "Tools",
    "Transcriptomics",
    "Visualization",
    "Web",
)


def resolve_web_guide_tool_flags(
    skill_mgr: Any = None,
    *,
    use_literature_tools: Optional[bool] = None,
    use_other_tools: Optional[bool] = None,
    use_academic_agent: Optional[bool] = False,
    use_external_tools: Optional[bool] = False,
) -> Tuple[bool, List[str], bool]:
    """Resolve Scholar Navis tool flags for a web-guide sync request.

    Returns ``(use_academic_agent, academic_tags, use_external_tools)``.
    When neither split switch is supplied, preserves legacy ``use_academic_agent``
    and ``use_external_tools`` flags verbatim.
    """
    if use_literature_tools is None and use_other_tools is None:
        return bool(use_academic_agent), [], bool(use_external_tools)

    lit_on = bool(use_literature_tools) if use_literature_tools is not None else False
    other_on = bool(use_other_tools) if use_other_tools is not None else False

    if not lit_on and not other_on:
        return False, [], False
    if lit_on and other_on:
        return True, [], False
    if lit_on and not other_on:
        return True, ["Literature"], False

    # Literature OFF, Other tools ON -> collect all non-literature academic tags
    if skill_mgr is None:
        try:
            from src.core.skill_manager import SkillManager

            skill_mgr = SkillManager.get_instance()
        except Exception:
            skill_mgr = None

    non_lit_tags: List[str] = []
    seen = set()
    schemas = getattr(skill_mgr, "academic_schemas", None) or {}
    for schema in schemas.values():
        desc = str((schema.get("function") or {}).get("description") or "")
        match = re.search(r"\[Tags:\s*(.*?)\]", desc)
        if not match:
            continue
        for raw_tag in match.group(1).split(","):
            clean = raw_tag.strip()
            if not clean:
                continue
            low = clean.lower()
            if low == "literature" or low in seen:
                continue
            seen.add(low)
            non_lit_tags.append(clean)

    if not non_lit_tags:
        non_lit_tags = list(_FALLBACK_NON_LITERATURE_TAGS)

    non_lit_tags.sort()
    return True, non_lit_tags, False


def merge_web_context_preserving_imports(
    incoming_ctx: Optional[Dict[str, Any]],
    existing_ctx: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Merge an incoming browser web context while keeping ``importedFiles`` and locked ``tabBinding``."""
    base = dict(existing_ctx) if isinstance(existing_ctx, dict) else {}
    if not isinstance(incoming_ctx, dict) or not incoming_ctx:
        return base
    merged = dict(incoming_ctx)
    if "importedFiles" not in merged and isinstance(base.get("importedFiles"), list):
        merged["importedFiles"] = list(base["importedFiles"])

    # Preserve per-conversation mode lock across syncs/restarts: once a conversation
    # has locked tabBinding.mode ('pinned' or 'follow'), later updates keep that mode
    # and may only refresh boundUrl/boundTitle when in pinned mode.
    old_bind = base.get("tabBinding") if isinstance(base.get("tabBinding"), dict) else None
    new_bind = merged.get("tabBinding") if isinstance(merged.get("tabBinding"), dict) else None
    if old_bind and old_bind.get("locked"):
        locked_mode = str(old_bind.get("mode") or "pinned").strip().lower()
        if locked_mode not in ("pinned", "follow"):
            locked_mode = "pinned"
        preserved = {
            "mode": locked_mode,
            "locked": True,
            "boundUrl": str(
                (new_bind or {}).get("boundUrl")
                or old_bind.get("boundUrl")
                or merged.get("url")
                or base.get("url")
                or ""
            ).strip() if locked_mode == "pinned" else "",
            "boundTitle": str(
                (new_bind or {}).get("boundTitle")
                or old_bind.get("boundTitle")
                or merged.get("title")
                or base.get("title")
                or ""
            ).strip() if locked_mode == "pinned" else "",
        }
        merged["tabBinding"] = preserved
    elif old_bind and not new_bind:
        merged["tabBinding"] = dict(old_bind)

    return merged


def append_imported_file_to_web_context(
    existing_ctx: Optional[Dict[str, Any]],
    imported_entry: Dict[str, Any],
    *,
    max_items: int = 30,
) -> Dict[str, Any]:
    """Append/update one imported workspace file record in ``web_guide_context``."""
    ctx = dict(existing_ctx) if isinstance(existing_ctx, dict) else {}
    items = [
        dict(item)
        for item in (ctx.get("importedFiles") or [])
        if isinstance(item, dict) and item.get("relative_path")
    ]
    rel = str(imported_entry.get("relative_path") or "").strip()
    if rel:
        items = [it for it in items if it.get("relative_path") != rel]
    compact = {
        "relative_path": rel,
        "filename": str(imported_entry.get("filename") or ""),
        "format": str(imported_entry.get("format") or "text"),
        "size_bytes": int(imported_entry.get("size_bytes") or 0),
        "line_count": imported_entry.get("line_count"),
        "source_url": str(imported_entry.get("source_url") or "")[:500],
        "preview": str(imported_entry.get("preview") or "")[:240],
        "imported_at": int(imported_entry.get("imported_at") or 0),
    }
    items.append(compact)
    ctx["importedFiles"] = items[-max_items:]
    return ctx


def _format_imported_files_block(imported_files: Any) -> str:
    if not isinstance(imported_files, list) or not imported_files:
        return ""
    lines: List[str] = []
    for entry in imported_files[-20:]:
        if not isinstance(entry, dict):
            continue
        rel = str(entry.get("relative_path") or "").strip()
        if not rel:
            continue
        fmt = str(entry.get("format") or "text")
        size = int(entry.get("size_bytes") or 0)
        lc = entry.get("line_count")
        lc_txt = f", {lc} lines" if lc is not None else ""
        src = str(entry.get("source_url") or "").strip()
        src_txt = f" | source: {src}" if src else ""
        line = f"- `{rel}` ({fmt}, {size} bytes{lc_txt}){src_txt}"
        preview = str(entry.get("preview") or "").strip().replace("\n", " / ")
        if preview:
            line += f"\n  preview: {preview[:180]}"
        lines.append(line)
    if not lines:
        return ""
    return (
        "Imported Browser Files in Conversation Scratch Sandbox "
        "(read with `read_workspace_file(scope='scratch', relative_path=...)` or process with "
        "`run_workspace_python` using relative paths like `inputs/...`):\n"
        + "\n".join(lines)
    )


def format_web_context_for_prompt(web_ctx: Optional[Dict[str, Any]]) -> str:
    """Format persisted ``web_guide_context`` into a compact prompt section."""
    if not isinstance(web_ctx, dict) or not web_ctx:
        return ""

    top_url = str(web_ctx.get("topUrl") or web_ctx.get("url") or "").strip()
    top_title = str(web_ctx.get("topTitle") or web_ctx.get("title") or "").strip()
    site_origin = str(web_ctx.get("siteOrigin") or "").strip()
    site_tools = str(web_ctx.get("siteToolsDigest") or "").strip()
    menus = str(web_ctx.get("menusDigest") or "").strip()
    forms = str(web_ctx.get("formsDigest") or "").strip()
    accessions = str(web_ctx.get("accessionsDigest") or "").strip()
    downloads = str(web_ctx.get("downloadsDigest") or "").strip()
    tables = str(web_ctx.get("tablesDigest") or "").strip()
    imported_block = _format_imported_files_block(web_ctx.get("importedFiles"))
    active_guide = web_ctx.get("activeGuide")
    last_plan = web_ctx.get("lastPlanSummary")

    parts: List[str] = []
    if top_url or top_title or site_origin:
        parts.append(f"Site: {site_origin or top_url}\nCurrent Page: {top_title} ({top_url})")
    if accessions:
        parts.append(f"Detected Page Accessions & Identifiers:\n{accessions[:1200]}")
    if imported_block:
        parts.append(imported_block)
    if downloads:
        parts.append(f"Detected Page Download & Dataset Links:\n{downloads[:2600]}")
    if tables:
        parts.append(f"Detected Page Tables / Sequence Blocks:\n{tables[:2600]}")
    if site_tools:
        parts.append(f"Indexed Site Tools:\n{site_tools[:3500]}")
    if menus:
        parts.append(f"Current Page Menus:\n{menus[:3000]}")
    if forms:
        parts.append(f"Current Page & Iframe Forms (<select> options):\n{forms[:4500]}")
    if isinstance(active_guide, dict) and active_guide.get("active"):
        steps = active_guide.get("steps") or []
        idx = int(active_guide.get("currentIndex") or 0)
        summary = str(active_guide.get("summary") or "")
        parts.append(
            f"Active Guide Progress: '{summary}' (step {idx + 1}/{max(1, len(steps))})"
        )
    elif last_plan:
        parts.append(f"Previous Guide Summary: {str(last_plan)[:400]}")

    if not parts:
        return ""

    return (
        "--- [ATTACHED BROWSER WEB-NAVIGATION CONTEXT] ---\n"
        "This conversation is linked to the user's live/last-visited research website session "
        "(persisted across software restarts). If the user asks how to navigate the site, pick "
        "form/<select> parameters, locate downloadable datasets/tables, or continue a previous web task, "
        "ground your guidance in the real URLs, selectors, frame_ids, and <select> option values below. "
        "When data files have been imported into the conversation scratch workspace (`inputs/...`), inspect them "
        "via `read_workspace_file` or process/analyze/visualize them via `run_workspace_python` (writing tables, "
        "processed data, and matplotlib/seaborn figures into `NAVIS_OUTPUT_DIR`) or enabled `bio_*` tools. "
        "If a download URL or dataset page requires login/cookies or returns 401/403 from desktop fetchers, "
        "advise the user to import it from the browser extension's data/workspace drawer (localized UI labels: "
        "in Chinese use 「页面资源与工作区」抽屉中的「导入工作区」/「导入全部页」/「追加」/「采集正文」/「导入选中文本」; "
        "in English use the 'Page Resources & Workspace' drawer's 'Import' / 'Import All Pages' / 'Append' / 'Capture Page' / 'Import Selection') "
        "so the authenticated browser transfers it into `inputs/`. ALWAYS use UI labels matching the user's language—never mix English extension button names into Chinese text or vice versa. "
        "When you write files into `outputs/` via `write_workspace_file` or `run_workspace_python`, include clickable Markdown hyperlinks (`markdown_link` / `folder_markdown_link`) so the user can open the file or output folder in one click. "
        "Only if the user asks for webpage navigation, menu locations, or form/<select> parameter guidance on this linked site, "
        "you may optionally append ONE fenced ```json block with `recommended_tool`, `field_recommendations`, and `guide_steps` "
        "at the very end so the browser extension renders interactive highlight/fill cards. "
        "In user-visible text (`reply`, `instruction`, `reason`, `recommended_label`, `value_label`), ALWAYS refer to <select> options by their human-readable display text rather than internal enum numbers or codes.\n\n"
        + "\n\n".join(parts)
    )


def build_web_guide_instruction(
    use_tools: bool = False,
    *,
    use_literature: Optional[bool] = None,
    use_other: Optional[bool] = None,
    language: Optional[str] = None,
) -> str:
    """Return output-contract guidance for turns triggered from the browser extension."""
    if use_literature is None and use_other is None:
        lit_on = bool(use_tools)
        other_on = bool(use_tools)
    else:
        lit_on = bool(use_literature)
        other_on = bool(use_other)
        use_tools = lit_on or other_on

    lang_norm = str(language or "").strip().lower()
    if lang_norm == "en":
        lang_rule = (
            "Write `reply`, `summary`, `title`, `instruction`, and `reason` in clear English. "
            "When referring to browser extension UI controls, use English names only "
            "('Page Resources & Workspace' drawer, 'Import', 'Import All Pages', 'Append', 'Capture Page', 'Import Selection')."
        )
    elif lang_norm == "zh":
        lang_rule = (
            "请使用清晰友好的简体中文撰写 `reply`、`summary`、`title`、`instruction` 和 `reason`。"
            "提及浏览器扩展界面按钮或抽屉时一律使用中文名称（如「页面资源与工作区」抽屉、「导入工作区」、「导入全部页」、「追加」、「采集正文」、「导入选中文本」），不要混入英文按钮名。"
        )
    else:
        lang_rule = (
            "用清晰友好的中文（或随用户提问语种）撰写解答与操作说明；提及扩展界面按钮或抽屉名称时，务必与正文语种保持一致，避免中英混杂。"
        )

    select_rule = (
        "IMPORTANT FOR <select> DROPDOWNS: For `recommended_label` and `value_label`, ALWAYS provide the exact "
        "human-readable <option> display text (e.g. 'TM-1 v2.1'), NEVER raw internal enum numbers/IDs. "
        "Put the exact option `value` attribute in `recommended_value` / `value` for auto-fill only, and NEVER "
        "write internal enum numbers/IDs inside `reply`, `instruction`, or `reason`."
    )

    schema_hint = (
        "{\n"
        '  "reply": "清晰友好的解答或分析总结",\n'
        '  "summary": "简短引导标题（<=20字）",\n'
        '  "recommended_tool": {"title": "工具名", "url": "直达URL", "menu_path": "菜单路径"},\n'
        '  "field_recommendations": [\n'
        '    {"field_label": "字段名", "selector": "CSS选择器", "frame_id": 0, '
        '"recommended_value": "精确option value或输入值", "recommended_label": "选项展示文本（非枚举数值）", '
        '"reason": "通俗科研语言解释"}\n'
        "  ],\n"
        '  "guide_steps": [\n'
        '    {"step_number": 1, "title": "步骤标题", "instruction": "气泡提示（使用可读选项名，不写枚举数值）", '
        '"action_type": "hover|click|select|input|navigate|inspect", '
        '"selector": "CSS选择器", "parent_selectors": [], "target_url": "", '
        '"url_pattern": "", "frame_id": 0, "frame_url_hint": "", "value": "", "value_label": "可读展示名", "opens_new_tab": false}\n'
        "  ]\n"
        "}"
    )

    if use_tools:
        if lit_on and other_on:
            tool_scope = (
                "You have access to Scholar Navis literature search, bio-databases, Python workspace runner "
                "(`run_workspace_python`, including data analysis and matplotlib/seaborn plotting), and workspace file tools. Use them whenever needed."
            )
        elif other_on and not lit_on:
            tool_scope = (
                "You have access to Scholar Navis bioinformatics databases, web fetcher/search, Python workspace runner "
                "(`run_workspace_python`, including data analysis and matplotlib/seaborn plotting), and workspace file tools. Academic literature search "
                "tools are intentionally DISABLED by the user for faster response — do NOT attempt literature search or fabricate paper citations."
            )
        else:
            tool_scope = (
                "You have access to Scholar Navis academic literature search & citation tools (plus workspace/Python tools). "
                "Other database tools are currently disabled."
            )
        return (
            "\n\n[WEB GUIDE SYNC MODE — WITH SCHOLAR NAVIS TOOLS]\n"
            f"{tool_scope}\n"
            f"{lang_rule}\n"
            f"{select_rule}\n"
            "Write a clear Markdown answer first. If the user also needs webpage navigation, menu highlighting, "
            "or form/<select> filling on the linked browser tab, append ONE fenced ```json block at the very end "
            "using only real selectors/frame_ids/values from the attached browser context:\n"
            f"```json\n{schema_hint}\n```"
        )

    return (
        "\n\n[WEB GUIDE SYNC MODE — FAST GUIDANCE]\n"
        f"{lang_rule}\n"
        f"{select_rule}\n"
        "Use ONLY real selectors, parent_selectors, frame_id, URLs, and <select> option values from the attached "
        "browser context (never invent selectors). Respond with ONE valid JSON object matching:\n"
        f"{schema_hint}"
    )


def _extract_first_json_object(text: str) -> Optional[str]:
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    in_string = False
    escaped = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        else:
            if ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[start : i + 1]
    return None


def parse_web_guide_plan(raw_text: str) -> Tuple[Optional[Dict[str, Any]], str]:
    """Extract a structured web-guide plan if present, returning ``(plan_or_none, prose_without_json_block)``.

    Handles both pure-JSON responses and Markdown responses with a trailing ```json ... ``` guide block.
    """
    text = str(raw_text or "").strip()
    if not text:
        return None, ""

    stripped = re.sub(r"<think>[\s\S]*?</think>", "", text, flags=re.IGNORECASE).strip()

    # 1. Try fenced ```json block first (common when Scholar Navis tools ran before appending guide JSON)
    fences = list(re.finditer(r"```json\s*([\s\S]*?)```", stripped, flags=re.IGNORECASE))
    if fences:
        last_fence = fences[-1]
        try:
            candidate = json.loads(last_fence.group(1).strip())
            if isinstance(candidate, dict) and any(
                k in candidate for k in ("guide_steps", "field_recommendations", "recommended_tool", "reply")
            ):
                prose_before = (stripped[: last_fence.start()] + stripped[last_fence.end() :]).strip()
                return _normalize_plan(candidate, prose_before), prose_before
        except ValueError:
            pass

    # 2. Try whole-text JSON object
    json_candidate = _extract_first_json_object(stripped)
    if json_candidate and stripped.lstrip().startswith("{"):
        try:
            parsed = json.loads(json_candidate)
            if isinstance(parsed, dict) and any(
                k in parsed for k in ("guide_steps", "field_recommendations", "recommended_tool", "reply")
            ):
                return _normalize_plan(parsed), ""
        except ValueError:
            pass

    return None, text


def _normalize_plan(parsed: Dict[str, Any], fallback_reply: str = "") -> Dict[str, Any]:
    steps_raw = parsed.get("guide_steps") if isinstance(parsed.get("guide_steps"), list) else []
    recs_raw = (
        parsed.get("field_recommendations")
        if isinstance(parsed.get("field_recommendations"), list)
        else []
    )
    tool_raw = parsed.get("recommended_tool") if isinstance(parsed.get("recommended_tool"), dict) else None

    guide_steps = []
    for idx, s in enumerate(steps_raw):
        if not isinstance(s, dict):
            continue
        val_raw = "" if s.get("value") is None else str(s.get("value"))
        val_label_raw = s.get("value_label") if s.get("value_label") is not None else s.get("valueLabel")
        guide_steps.append(
            {
                "step_number": int(s.get("step_number") or (idx + 1)),
                "title": str(s.get("title") or f"步骤 {idx + 1}"),
                "instruction": str(s.get("instruction") or s.get("reason") or ""),
                "action_type": str(s.get("action_type") or "inspect"),
                "selector": str(s.get("selector") or ""),
                "parent_selectors": [str(p) for p in (s.get("parent_selectors") or []) if p],
                "target_url": str(s.get("target_url") or ""),
                "url_pattern": str(s.get("url_pattern") or ""),
                "frame_id": int(s.get("frame_id") or 0),
                "frame_url_hint": str(s.get("frame_url_hint") or ""),
                "value": val_raw,
                "value_label": "" if val_label_raw is None else str(val_label_raw),
                "opens_new_tab": bool(s.get("opens_new_tab")),
            }
        )

    field_recs = []
    for r in recs_raw:
        if not isinstance(r, dict):
            continue
        val = "" if r.get("recommended_value") is None else str(r.get("recommended_value"))
        field_recs.append(
            {
                "field_label": str(r.get("field_label") or ""),
                "selector": str(r.get("selector") or ""),
                "frame_id": int(r.get("frame_id") or 0),
                "recommended_value": val,
                "recommended_label": str(r.get("recommended_label") or val),
                "reason": str(r.get("reason") or ""),
            }
        )

    rec_tool = None
    if tool_raw and (tool_raw.get("url") or tool_raw.get("title") or tool_raw.get("menu_path")):
        rec_tool = {
            "title": str(tool_raw.get("title") or ""),
            "url": str(tool_raw.get("url") or ""),
            "menu_path": str(tool_raw.get("menu_path") or ""),
        }

    reply = str(parsed.get("reply") or fallback_reply or parsed.get("summary") or "").strip()
    return {
        "reply": reply,
        "summary": str(parsed.get("summary") or ""),
        "recommended_tool": rec_tool,
        "field_recommendations": field_recs,
        "guide_steps": guide_steps,
    }


def render_plan_markdown(plan: Dict[str, Any], prose_prefix: str = "") -> str:
    """Render a structured web-guide plan into clean Markdown for Scholar Navis GUI bubbles."""
    lines: List[str] = []
    if prose_prefix:
        lines.append(prose_prefix.strip())
    elif plan.get("reply"):
        lines.append(str(plan["reply"]).strip())

    rec_tool = plan.get("recommended_tool")
    if isinstance(rec_tool, dict) and (rec_tool.get("title") or rec_tool.get("url")):
        title = rec_tool.get("title") or rec_tool.get("url")
        url = rec_tool.get("url") or ""
        menu = rec_tool.get("menu_path") or ""
        link_part = f"[{title}]({url})" if url else f"**{title}**"
        menu_part = f"（菜单路径：`{menu}`）" if menu else ""
        lines.append(f"### 推荐网页入口\n- {link_part}{menu_part}")

    field_recs = plan.get("field_recommendations") or []
    if field_recs:
        sec = ["### 表单参数建议"]
        for r in field_recs:
            label = r.get("field_label") or r.get("selector") or "参数"
            val = r.get("recommended_label") or r.get("recommended_value") or ""
            reason = r.get("reason") or ""
            sec.append(f"- **{label}** → `{val}`" + (f"：{reason}" if reason else ""))
        lines.append("\n".join(sec))

    steps = plan.get("guide_steps") or []
    if steps:
        sec = ["### 操作引导步骤"]
        for i, s in enumerate(steps, 1):
            stitle = s.get("title") or f"步骤 {i}"
            sinst = s.get("instruction") or ""
            sec.append(f"{i}. **{stitle}**" + (f"：{sinst}" if sinst else ""))
        lines.append("\n".join(sec))

    return "\n\n".join(part for part in lines if part).strip()
