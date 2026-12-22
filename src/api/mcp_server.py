"""Scholar Navis Standard MCP Server (stdio & Streamable HTTP JSON-RPC 2.0).

Exposes Scholar Navis's core vertical capabilities to external coding & research
agents (Cursor, Antigravity, Windsurf, etc.) without duplicating
tool schemas or business logic:

1. All built-in native academic & bioinformatics tools from :class:`SkillManager`
   (OpenAlex/PubMed/Europe PMC/Crossref/Semantic Scholar/arXiv, NCBI, UniProt,
   KEGG, Ensembl, AlphaFold, PDB, PubChem/ChEBI, STRING, g:Profiler, JASPAR, GBIF).
2. Local non-OA full-text repository (:mod:`src.core.fulltext_store` +
   :mod:`src.core.pdf_text`) so external agents can read institutionally acquired PDFs.
3. Authenticated browser-captured workspace files (:mod:`src.core.workspace_files` +
   :mod:`src.core.chat_session`) collected via the Scholar Navis MV3 extension.
4. Verbatim evidence verification & unverified-claim detection
   (:mod:`src.core.evidence` + :mod:`src.core.evidence_gate`).

Transports
----------
* **stdio**: ``python main.py --mcp-server`` (zero Qt imports, logs to stderr only).
* **HTTP**: mounted at ``POST /mcp`` (and ``GET /mcp`` metadata) in
  :mod:`src.api.api_server`.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from typing import Any, Callable, Dict, List, Optional, TextIO, Tuple

from src.core.version import __version__

logger = logging.getLogger("API.MCPServer")

SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2025-03-26"

SERVER_INSTRUCTIONS = (
    "Scholar Navis MCP Server follows a two-tier architecture: "
    "(1) Atomic tools & local data access — call the 25+ native life-science/literature tools, "
    "read locally linked non-OA full-text PDFs (navis_read_local_fulltext), inspect authenticated "
    "browser-captured workspace files (navis_list_workspace_files / navis_read_workspace_file), "
    "and verify verbatim quotes (navis_verify_verbatim_evidence) directly for fast, deterministic lookups. "
    "(2) High-level research delegation — for complex multi-step literature reviews, deep parallel "
    "sub-agent investigations, sandboxed Python/matplotlib data analysis & plotting, non-OA full-text "
    "collaboration, and full evidence-gated synthesis, delegate the task to Scholar Navis's internal "
    "pipeline via navis_run_research instead of orchestrating everything manually."
)


# --------------------------------------------------------------------------- #
#  Native Scholar Navis Bridge Tools (local fulltext, browser workspace, evidence)
# --------------------------------------------------------------------------- #
def _tool_list_local_fulltext(args: Dict[str, Any]) -> Dict[str, Any]:
    from src.core import fulltext_store

    query = str(args.get("query") or "").strip().lower()
    limit = max(1, min(int(args.get("limit") or 50), 200))
    links = fulltext_store.all_links()
    items = []
    for doi, rec in links.items():
        if not isinstance(rec, dict):
            continue
        title = str(rec.get("title") or "")
        path = str(rec.get("path") or "")
        if query and query not in doi.lower() and query not in title.lower():
            continue
        items.append({
            "doi": doi,
            "title": title,
            "path": path,
            "exists": bool(path and os.path.isfile(path)),
            "linked_at": rec.get("linked_at"),
        })
        if len(items) >= limit:
            break
    return {"status": "success", "count": len(items), "total_linked": len(links), "items": items}


def _tool_read_local_fulltext(args: Dict[str, Any]) -> Dict[str, Any]:
    from src.core import fulltext_store, pdf_text
    from src.core.fulltext_trimmer import trim_fulltext_pages

    doi = str(args.get("doi") or "").strip()
    if not doi:
        return {"status": "error", "message": "Parameter 'doi' is required."}
    title = str(args.get("title") or "").strip()
    start_page = max(1, int(args.get("start_page") or 1))
    max_pages = max(1, min(int(args.get("max_pages") or 15), 60))
    max_chars = max(500, min(int(args.get("max_chars") or 36000), 120000))
    trim_back_matter = bool(args.get("trim_back_matter", True))

    path = fulltext_store.resolve(doi, title)
    if not path:
        return {
            "status": "not_found",
            "doi": fulltext_store.normalize_doi(doi),
            "message": "No verified local full text (PDF/Markdown) is linked to this DOI in Scholar Navis.",
        }

    if path.lower().endswith((".md", ".txt", ".markdown")):
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            raw_text = f.read().strip()
        chunk_size = 3500
        pages = [
            (idx + 1, raw_text[pos:pos + chunk_size])
            for idx, pos in enumerate(range(0, len(raw_text), chunk_size))
        ]
        meta = {"title": title}
    else:
        pages, meta = pdf_text.extract_pdf(path)

    removed_sections: List[str] = []
    if trim_back_matter and pages:
        trim_res = trim_fulltext_pages(pages)
        pages = trim_res.pages or pages
        removed_sections = trim_res.removed_sections

    selected = [
        (pno, text)
        for pno, text in (pages or [])
        if pno >= start_page
    ][:max_pages]

    chunks: List[str] = []
    total_chars = 0
    truncated = False
    for pno, text in selected:
        block = f"[Page {pno}]\n{text}"
        if total_chars + len(block) > max_chars:
            remain = max(0, max_chars - total_chars)
            if remain > 100:
                chunks.append(block[:remain])
            truncated = True
            break
        chunks.append(block)
        total_chars += len(block) + 2

    res = {
        "status": "success",
        "doi": fulltext_store.normalize_doi(doi),
        "title": str(meta.get("title") or title),
        "path": path,
        "total_pages": len(pages or []),
        "returned_pages": len(chunks),
        "truncated": truncated,
        "text": "\n\n".join(chunks),
    }
    if removed_sections:
        res["trimmed_sections"] = removed_sections
    return res


def _resolve_tab_for_workspace(tab_id: Optional[str]) -> Tuple[str, str]:
    """Return ``(conversation_id, tab_name)`` from explicit tab_id or most recent saved tab."""
    from src.core import chat_session

    explicit = str(tab_id or "").strip()
    if explicit:
        if not chat_session.is_valid_tab_id(explicit):
            raise ValueError(f"Invalid tab_id format: '{explicit}'.")
        snap = chat_session.load_tab(explicit)
        name = str((snap or {}).get("name") or "")
        return explicit, name

    tabs = chat_session.list_tabs()
    if not tabs:
        return "", ""
    first = tabs[0]
    return str(first.get("id") or ""), str(first.get("name") or "")


def _tool_list_browser_tabs(args: Dict[str, Any]) -> Dict[str, Any]:
    from src.core import chat_session

    limit = max(1, min(int(args.get("limit") or 20), 100))
    tabs = chat_session.list_tabs()[:limit]
    items = []
    for tab in tabs:
        tid = str(tab.get("id") or "")
        web_ctx = chat_session.load_tab_payload(tid, "web_guide_context") if tid else None
        imported = (web_ctx.get("importedFiles") if isinstance(web_ctx, dict) else None) or []
        items.append({
            "tab_id": tid,
            "name": str(tab.get("name") or ""),
            "updated_at": tab.get("updated_at"),
            "site_origin": str((web_ctx or {}).get("siteOrigin") or ""),
            "page_url": str((web_ctx or {}).get("topUrl") or (web_ctx or {}).get("url") or ""),
            "imported_files_count": len(imported),
        })
    return {"status": "success", "count": len(items), "tabs": items}


def _tool_list_workspace_files(args: Dict[str, Any]) -> Dict[str, Any]:
    from src.core import workspace_files

    scope = str(args.get("scope") or "all").strip().lower()
    if scope not in ("all", workspace_files.SCOPE_SCRATCH, workspace_files.SCOPE_OUTPUT):
        return {"status": "error", "message": f"Invalid scope '{scope}'. Use 'all', 'scratch', or 'output'."}
    try:
        cid, tab_name = _resolve_tab_for_workspace(args.get("tab_id"))
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    if not cid:
        return {"status": "success", "tab_id": "", "files": [], "message": "No synchronized tabs found."}

    res = workspace_files.list_files(scope=scope, tab_name=tab_name, conversation_id=cid)
    return {"status": "success", "tab_id": cid, "tab_name": tab_name, **res}


def _tool_read_workspace_file(args: Dict[str, Any]) -> Dict[str, Any]:
    from src.core import workspace_files

    rel = str(args.get("relative_path") or "").strip()
    if not rel:
        return {"status": "error", "message": "Parameter 'relative_path' is required."}
    scope = str(args.get("scope") or workspace_files.SCOPE_SCRATCH).strip().lower()
    if scope not in workspace_files.VALID_SCOPES:
        return {"status": "error", "message": f"Invalid scope '{scope}'. Use 'scratch' or 'output'."}
    max_chars = max(200, min(int(args.get("max_chars") or 24000), 120000))

    try:
        cid, tab_name = _resolve_tab_for_workspace(args.get("tab_id"))
    except ValueError as exc:
        return {"status": "error", "message": str(exc)}
    if not cid:
        return {"status": "error", "message": "No synchronized chat tab found; supply 'tab_id'."}

    try:
        res = workspace_files.read_file(
            rel,
            scope=scope,
            max_chars=max_chars,
            tab_name=tab_name,
            conversation_id=cid,
        )
    except workspace_files.SandboxViolationError as exc:
        return {"status": "error", "message": str(exc)}
    return {"tab_id": cid, **res}


def _tool_verify_verbatim_evidence(args: Dict[str, Any]) -> Dict[str, Any]:
    from src.core import evidence, evidence_gate

    source_text = str(args.get("source_text") or "")
    snippet = str(args.get("snippet") or "")
    draft_text = str(args.get("draft_text") or "")

    result: Dict[str, Any] = {"status": "success"}
    if snippet or source_text:
        store = evidence.EvidenceStore()
        usable = evidence.is_usable_source_text(source_text)
        added = store.add_source(
            source_text,
            doi=str(args.get("doi") or ""),
            title=str(args.get("title") or ""),
        )
        matched = store.verify_snippet(
            snippet,
            doi=str(args.get("doi") or ""),
            title=str(args.get("title") or ""),
        )
        result["verbatim_check"] = {
            "source_usable": usable,
            "source_indexed": added,
            "verified": matched is not None,
            "normalized_snippet_chars": len(evidence.normalize_for_match(snippet)),
        }

    if draft_text:
        unsupported = evidence_gate.unsupported_paragraphs(draft_text)
        result["evidence_gate"] = {
            "unsupported_count": len(unsupported),
            "unsupported_paragraphs": unsupported,
        }

    if "verbatim_check" not in result and "evidence_gate" not in result:
        return {
            "status": "error",
            "message": "Provide (source_text + snippet) and/or draft_text to verify.",
        }
    return result


def _get_attached_gui_bridge():
    """Return the live GuiChatBridge if already loaded & attached, without importing Qt."""
    mod = sys.modules.get("src.api.gui_chat_bridge")
    if mod is None:
        return None
    bridge_cls = getattr(mod, "GuiChatBridge", None)
    if bridge_cls is None:
        return None
    try:
        bridge = bridge_cls.instance()
        if bridge is not None and bridge.is_gui_attached():
            return bridge
    except Exception:
        return None
    return None


def _collect_tab_output_files(tab_id: str, tab_name: str) -> List[Dict[str, Any]]:
    """Collect sandboxed output artifacts (charts, tables, reports) generated for a tab."""
    from src.core import workspace_files

    try:
        listing = workspace_files.list_files(
            scope=workspace_files.SCOPE_OUTPUT,
            tab_name=tab_name,
            conversation_id=tab_id,
        )
    except Exception:
        return []
    files_map = listing.get("files") if isinstance(listing, dict) else {}
    if isinstance(files_map, dict):
        files = files_map.get(workspace_files.SCOPE_OUTPUT) or []
    elif isinstance(files_map, list):
        files = files_map
    else:
        files = []
    out: List[Dict[str, Any]] = []
    for item in files:
        if not isinstance(item, dict):
            continue
        out.append({
            "relative_path": item.get("relative_path") or item.get("name") or "",
            "path": item.get("path") or "",
            "size_bytes": item.get("size_bytes", 0),
            "scope": workspace_files.SCOPE_OUTPUT,
        })
    return out


def _make_delegated_tab_name(query: str) -> str:
    first_line = next((ln.strip() for ln in str(query or "").splitlines() if ln.strip()), "")
    snippet = first_line[:28].strip()
    if len(first_line) > 28:
        snippet = snippet.rstrip() + "…"
    return f"MCP: {snippet}" if snippet else "MCP Research"


def _resolve_headless_llm_configs(
    provider_id: Optional[str] = None,
    model: Optional[str] = None,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """Resolve main and translation LLM configs for headless delegated runs."""
    from src.core.claude_guard import assert_not_claude_llm
    from src.core.config_manager import ConfigManager

    config_mgr = ConfigManager()
    llm_configs = config_mgr.load_llm_configs()
    resolved_provider_id = str(provider_id or "").strip() or config_mgr.user_settings.get("chat_llm_id")
    main_config = next((c.copy() for c in llm_configs if c.get("id") == resolved_provider_id), None)
    if not main_config:
        raise ValueError(
            f"Main LLM provider '{resolved_provider_id or ''}' is not configured in Scholar Navis."
        )
    clean_model = str(model or "").strip()
    if clean_model and clean_model != "default":
        main_config["model_name"] = clean_model

    assert_not_claude_llm(
        model_name=main_config.get("model_name", ""),
        base_url=main_config.get("base_url", ""),
        provider_id=main_config.get("id", ""),
        provider_name=main_config.get("name", ""),
    )

    trans_id = config_mgr.user_settings.get("trans_llm_id")
    trans_config = next((c.copy() for c in llm_configs if c.get("id") == trans_id), None)
    if trans_config:
        try:
            assert_not_claude_llm(
                model_name=trans_config.get("model_name", ""),
                base_url=trans_config.get("base_url", ""),
                provider_id=trans_config.get("id", ""),
                provider_name=trans_config.get("name", ""),
            )
        except Exception:
            trans_config = None
    return main_config, trans_config


def _run_headless_delegated_research(
    *,
    tab_id: str,
    tab_name: str,
    query: str,
    use_academic_agent: bool,
    academic_tags: List[str],
    deep_mode: bool,
    extra_instruction: str,
    timeout_seconds: float,
    provider_id: Optional[str] = None,
    model: Optional[str] = None,
) -> Dict[str, Any]:
    """Run Scholar Navis's full ChatGenerationTask pipeline headlessly (zero Qt imports)."""
    import queue as _queue
    import threading as _threading
    import time as _time
    import uuid as _uuid

    from src.core import chat_session
    from src.core.core_task import TaskState
    from src.core.follow_ups import split_follow_ups
    from src.task.chat_tasks import ChatGenerationTask

    main_config, trans_config = _resolve_headless_llm_configs(provider_id=provider_id, model=model)
    web_ctx = chat_session.load_tab_payload(tab_id, "web_guide_context")

    history = chat_session.load_tab(tab_id)
    history.append({
        "role": "user",
        "content": query,
        "display_text": query,
    })
    chat_session.save_tab(tab_id, history, name=tab_name)

    task_queue: _queue.Queue = _queue.Queue()
    task_kwargs = {
        "main_config": main_config,
        "trans_config": trans_config,
        "messages": list(history),
        "kb_id": "none",
        "conversation_id": tab_id,
        "tab_name": tab_name,
        "requires_translation": False,
        "external_files": [],
        "use_academic_agent": bool(use_academic_agent),
        "academic_tags": list(academic_tags),
        "use_external_tools": False,
        "external_tool_names": [],
        "deep_mode": bool(deep_mode),
        "auto_confirm_deep_plan": True,
        "extra_instruction": extra_instruction,
        "web_guide_context": web_ctx,
    }
    worker = ChatGenerationTask(f"mcp-research-{_uuid.uuid4().hex[:8]}", task_queue, task_kwargs)
    _threading.Thread(target=worker.run, daemon=True).start()

    answer_final_text = ""
    answer_refs: List[Any] = []
    ask_user_payload = None
    usage_stats = None
    collected_tokens: List[str] = []
    deadline = _time.monotonic() + float(timeout_seconds)

    while True:
        remaining = deadline - _time.monotonic()
        if remaining <= 0:
            try:
                worker.cancel()
            except Exception:
                pass
            return {
                "status": "error",
                "execution_mode": "headless_pipeline",
                "tab_id": tab_id,
                "tab_name": tab_name,
                "message": f"Timed out after {int(timeout_seconds)}s waiting for Scholar Navis research pipeline.",
            }
        try:
            msg_data = task_queue.get(timeout=min(remaining, 2.0))
        except _queue.Empty:
            continue

        state = msg_data.get("state")
        event_payload = msg_data.get("payload")

        if isinstance(event_payload, dict):
            ev = event_payload.get("event")
            if ev == "answer_final":
                answer_final_text = str(event_payload.get("text") or "")
                answer_refs = list(event_payload.get("references") or [])
            elif ev == "ask_user":
                ask_user_payload = event_payload.get("data")
            elif ev == "usage":
                usage_stats = {
                    "prompt_tokens": int(event_payload.get("prompt_tokens", 0) or 0),
                    "completion_tokens": int(event_payload.get("completion_tokens", 0) or 0),
                    "estimated": bool(event_payload.get("estimated", False)),
                    "elapsed_ms": event_payload.get("elapsed_ms"),
                }

        if state == TaskState.SUCCESS.value:
            raw_text = answer_final_text or str(msg_data.get("payload") or "") or "".join(collected_tokens)
            break
        if state in (TaskState.FAILED.value, TaskState.TERMINATED.value):
            err_msg = str(msg_data.get("msg") or "Scholar Navis research pipeline failed.")
            return {
                "status": "error",
                "execution_mode": "headless_pipeline",
                "tab_id": tab_id,
                "tab_name": tab_name,
                "message": err_msg,
            }
        if msg_data.get("type") == "state" and msg_data.get("progress") == -1:
            tok = str(msg_data.get("msg") or "")
            if tok and tok not in ("[CLEAR_SEARCH]", "[START_LLM_NETWORK]"):
                collected_tokens.append(tok)

    follow_ups: List[str] = []
    if ask_user_payload and not str(raw_text).strip():
        q_text = str(ask_user_payload.get("question") or "Additional clarification required.")
        opts = ask_user_payload.get("options") or []
        opt_lines = "\n".join(f"- {o}" for o in opts) if opts else ""
        content = f"**{q_text}**" + (f"\n{opt_lines}" if opt_lines else "")
        run_status = "awaiting_user_input"
    else:
        split = split_follow_ups(raw_text)
        content = split.main_text + split.cites_html
        follow_ups = list(split.questions or [])
        run_status = "success"

    assistant_entry: Dict[str, Any] = {
        "role": "assistant",
        "content": content,
        "status": "done" if run_status == "success" else run_status,
    }
    if answer_refs:
        assistant_entry["references"] = answer_refs
    if usage_stats:
        assistant_entry["usage"] = usage_stats
    history.append(assistant_entry)
    chat_session.save_tab(tab_id, history, name=tab_name)

    res: Dict[str, Any] = {
        "status": run_status,
        "execution_mode": "headless_pipeline",
        "tab_id": tab_id,
        "tab_name": tab_name,
        "deep_mode": bool(deep_mode),
        "answer": content,
        "references": answer_refs,
        "follow_ups": follow_ups,
        "output_files": _collect_tab_output_files(tab_id, tab_name),
    }
    if ask_user_payload:
        res["ask_user"] = ask_user_payload
    if usage_stats:
        res["usage"] = usage_stats
    return res


def _tool_run_research(args: Dict[str, Any]) -> Dict[str, Any]:
    from src.core import chat_session
    from src.core.skill_manager import SkillManager
    from src.core.web_guide_sync import resolve_web_guide_tool_flags

    query = str(args.get("query") or "").strip()
    if not query:
        return {"status": "error", "message": "Parameter 'query' is required."}

    deep_mode = bool(args.get("deep_mode", False))
    use_lit = bool(args.get("use_literature", True))
    use_other = bool(args.get("use_bio_and_workspace", True))
    language = str(args.get("language") or "").strip()
    provider_id = str(args.get("provider_id") or "").strip() or None
    model = str(args.get("model") or "").strip() or None
    try:
        timeout_seconds = max(30.0, min(float(args.get("timeout_seconds") or 300), 900.0))
    except (TypeError, ValueError):
        timeout_seconds = 300.0

    skill_mgr = SkillManager.get_instance()
    use_acad, acad_tags, _use_ext = resolve_web_guide_tool_flags(
        skill_mgr,
        use_literature_tools=use_lit,
        use_other_tools=use_other,
        use_academic_agent=bool(use_lit or use_other),
        use_external_tools=False,
    )
    if deep_mode and (not use_acad or not use_lit):
        deep_mode = False

    extra_instruction = ""
    if language:
        extra_instruction = f"Please write your final research response in language: {language}."

    explicit_tab_id = str(args.get("tab_id") or "").strip()
    bridge = _get_attached_gui_bridge()

    if explicit_tab_id:
        if not chat_session.is_valid_tab_id(explicit_tab_id):
            return {"status": "error", "message": f"Invalid tab_id format: '{explicit_tab_id}'."}
        _active_id, entries = chat_session.load_manifest()
        tab_entry = next((e for e in entries if e.get("id") == explicit_tab_id), None)
        if tab_entry is None:
            return {"status": "error", "message": f"Chat tab '{explicit_tab_id}' not found."}
        tab_id = explicit_tab_id
        tab_name = str(tab_entry.get("name") or "")
    else:
        tab_name = _make_delegated_tab_name(query)
        if bridge is not None:
            created = bridge.create_tab(name=tab_name)
            tab_id = str(created.get("id") or "")
            tab_name = str(created.get("name") or tab_name)
        else:
            _active_id, entries = chat_session.load_manifest()
            tab_id = chat_session.new_tab_id()
            entries.append({"id": tab_id, "name": tab_name})
            chat_session.save_tab(tab_id, [], name=tab_name)
            chat_session.save_manifest(tab_id, entries)

    if bridge is not None:
        gui_res = bridge.send_message_in_gui_tab(
            tab_id,
            query,
            display_text=query,
            use_academic_agent=use_acad,
            academic_tags=acad_tags,
            use_external_tools=False,
            deep_mode=deep_mode,
            auto_confirm_deep_plan=True,
            extra_instruction=extra_instruction,
            timeout=timeout_seconds,
        )
        if not isinstance(gui_res, dict) or not gui_res.get("ok"):
            return {
                "status": "error",
                "execution_mode": "gui_bridge",
                "tab_id": tab_id,
                "tab_name": tab_name,
                "message": str((gui_res or {}).get("error") or "Scholar Navis GUI execution failed."),
            }
        msg = gui_res.get("message") if isinstance(gui_res.get("message"), dict) else {}
        status = "awaiting_user_input" if gui_res.get("status") == "awaiting_user_input" else "success"
        res: Dict[str, Any] = {
            "status": status,
            "execution_mode": "gui_bridge",
            "tab_id": tab_id,
            "tab_name": tab_name,
            "deep_mode": bool(deep_mode),
            "answer": str(msg.get("content") or ""),
            "references": list(msg.get("references") or []),
            "follow_ups": list(msg.get("follow_ups") or []),
            "output_files": _collect_tab_output_files(tab_id, tab_name),
        }
        if isinstance(msg.get("usage"), dict):
            res["usage"] = msg["usage"]
        return res

    return _run_headless_delegated_research(
        tab_id=tab_id,
        tab_name=tab_name,
        query=query,
        use_academic_agent=use_acad,
        academic_tags=acad_tags,
        deep_mode=deep_mode,
        extra_instruction=extra_instruction,
        timeout_seconds=timeout_seconds,
        provider_id=provider_id,
        model=model,
    )


_NATIVE_BRIDGE_SPECS: List[Tuple[Dict[str, Any], Callable[[Dict[str, Any]], Dict[str, Any]]]] = [
    (
        {
            "name": "navis_list_local_fulltext",
            "description": (
                "List locally linked non-OA full-text PDFs stored in Scholar Navis "
                "(DOI -> verified local PDF mappings)."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Optional DOI or title substring filter."},
                    "limit": {"type": "integer", "description": "Maximum items to return (default 50)."},
                },
                "required": [],
            },
        },
        _tool_list_local_fulltext,
    ),
    (
        {
            "name": "navis_read_local_fulltext",
            "description": (
                "Extract page-numbered text from a locally linked non-OA PDF in Scholar Navis by DOI. "
                "Performs integrity verification before returning text."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "doi": {"type": "string", "description": "Paper DOI (e.g. '10.1038/s41586-020-2649-2')."},
                    "title": {"type": "string", "description": "Optional paper title for verification."},
                    "start_page": {"type": "integer", "description": "1-based start page (default 1)."},
                    "max_pages": {"type": "integer", "description": "Max pages to return (default 15, max 60)."},
                    "max_chars": {"type": "integer", "description": "Max characters to return (default 36000)."},
                    "trim_back_matter": {
                        "type": "boolean",
                        "description": "Trim non-body back-matter (References, Acknowledgements, Disclaimers, etc.) to save context (default true).",
                    },
                },
                "required": ["doi"],
            },
        },
        _tool_read_local_fulltext,
    ),
    (
        {
            "name": "navis_list_browser_tabs",
            "description": (
                "List Scholar Navis synchronized chat tabs along with linked research database URLs "
                "and browser-imported dataset counts."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "Maximum tabs to return (default 20)."},
                },
                "required": [],
            },
        },
        _tool_list_browser_tabs,
    ),
    (
        {
            "name": "navis_list_workspace_files",
            "description": (
                "List sandboxed workspace files (authenticated browser captures under scratch/inputs/ "
                "and analysis outputs under outputs/) for a Scholar Navis tab."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "tab_id": {"type": "string", "description": "Optional tab_id (defaults to most recent tab)."},
                    "scope": {
                        "type": "string",
                        "enum": ["all", "scratch", "output"],
                        "description": "Workspace scope to list (default 'all').",
                    },
                },
                "required": [],
            },
        },
        _tool_list_workspace_files,
    ),
    (
        {
            "name": "navis_read_workspace_file",
            "description": (
                "Read a sandboxed workspace file (CSV, TSV, FASTA, GFF, Markdown, etc.) imported "
                "from the browser extension or produced by Scholar Navis."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "relative_path": {"type": "string", "description": "Relative path such as 'inputs/table.csv'."},
                    "scope": {
                        "type": "string",
                        "enum": ["scratch", "output"],
                        "description": "Sandbox scope (default 'scratch').",
                    },
                    "tab_id": {"type": "string", "description": "Optional tab_id (defaults to most recent tab)."},
                    "max_chars": {"type": "integer", "description": "Max characters to read (default 24000)."},
                },
                "required": ["relative_path"],
            },
        },
        _tool_read_workspace_file,
    ),
    (
        {
            "name": "navis_verify_verbatim_evidence",
            "description": (
                "Verify whether a quoted snippet appears verbatim in a source passage (NFKC & "
                "PDF-hyphenation tolerant) and/or audit a draft answer for uncited high-risk claims."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "source_text": {"type": "string", "description": "Authoritative source passage (abstract or full text)."},
                    "snippet": {"type": "string", "description": "Candidate verbatim quote to verify."},
                    "doi": {"type": "string", "description": "Optional source DOI."},
                    "title": {"type": "string", "description": "Optional source title."},
                    "draft_text": {"type": "string", "description": "Optional draft response text to run through evidence_gate."},
                },
                "required": [],
            },
        },
        _tool_verify_verbatim_evidence,
    ),
    (
        {
            "name": "navis_run_research",
            "description": (
                "Delegate a complex research task to Scholar Navis's full internal pipeline "
                "(multi-round AgentRuntime, context-aware parallel literature batch screening, "
                "optional deep multi-subtask research & synthesis, sandboxed Python/matplotlib "
                "analysis & plotting, non-OA full-text collaboration when GUI is attached, and "
                "verbatim evidence-gated citation assembly). Returns the final answer, structured "
                "references, tab_id for follow-up turns, and any generated output_files."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "The full research question or analysis task to delegate to Scholar Navis.",
                    },
                    "tab_id": {
                        "type": "string",
                        "description": "Optional existing Scholar Navis tab_id to continue a multi-turn session and reuse its workspace; omit to create a new tab.",
                    },
                    "deep_mode": {
                        "type": "boolean",
                        "description": "Enable deep research mode (multi-path subtask decomposition + parallel sub-agents + synthesis, auto-confirmed for delegated runs; default false).",
                    },
                    "use_literature": {
                        "type": "boolean",
                        "description": "Enable 6-source academic literature search, batch screening, and citation tools (default true).",
                    },
                    "use_bio_and_workspace": {
                        "type": "boolean",
                        "description": "Enable bioinformatics databases, web fetch, workspace file I/O, and Python/matplotlib sandbox plotting (default true).",
                    },
                    "language": {
                        "type": "string",
                        "description": "Optional preferred reply language (e.g. 'zh', 'en').",
                    },
                    "timeout_seconds": {
                        "type": "integer",
                        "description": "Execution timeout in seconds (30-900, default 300).",
                    },
                    "provider_id": {
                        "type": "string",
                        "description": "Optional LLM provider ID override for headless mode.",
                    },
                    "model": {
                        "type": "string",
                        "description": "Optional LLM model name override for headless mode.",
                    },
                },
                "required": ["query"],
            },
        },
        _tool_run_research,
    ),
]

_NATIVE_BRIDGE_MAP: Dict[str, Callable[[Dict[str, Any]], Dict[str, Any]]] = {
    spec["name"]: handler for spec, handler in _NATIVE_BRIDGE_SPECS
}


# --------------------------------------------------------------------------- #
#  Tool Catalog & Invocation (Single Source of Truth)
# --------------------------------------------------------------------------- #
def list_mcp_tools() -> List[Dict[str, Any]]:
    """Build the unified MCP tool catalog from SkillManager + native bridge specs."""
    from src.core.skill_manager import SkillManager

    tools: List[Dict[str, Any]] = []
    seen: set = set()

    for spec, _handler in _NATIVE_BRIDGE_SPECS:
        tools.append(dict(spec))
        seen.add(spec["name"])

    skill_mgr = SkillManager.get_instance()
    for schema in skill_mgr.get_academic_schemas(tags=None):
        fn = schema.get("function") or {}
        name = str(fn.get("name") or "").strip()
        if not name or name in seen:
            continue
        params = fn.get("parameters") or {"type": "object", "properties": {}, "required": []}
        tools.append({
            "name": name,
            "description": str(fn.get("description") or ""),
            "inputSchema": params,
        })
        seen.add(name)

    return tools


def call_mcp_tool(name: str, arguments: Optional[Dict[str, Any]] = None) -> Tuple[str, bool]:
    """Execute an exposed MCP tool. Returns ``(text_payload, is_error)``."""
    tool_name = str(name or "").strip()
    args = arguments if isinstance(arguments, dict) else {}

    if tool_name in _NATIVE_BRIDGE_MAP:
        try:
            res = _NATIVE_BRIDGE_MAP[tool_name](args)
            is_err = isinstance(res, dict) and res.get("status") == "error"
            return json.dumps(res, ensure_ascii=False), is_err
        except Exception as exc:
            logger.exception("MCP native tool '%s' failed", tool_name)
            return json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False), True

    from src.core.skill_manager import SkillManager

    skill_mgr = SkillManager.get_instance()
    allowed_names = {
        str((s.get("function") or {}).get("name") or "")
        for s in skill_mgr.get_academic_schemas(tags=None)
    }
    if tool_name not in allowed_names:
        return json.dumps({
            "status": "error",
            "message": f"Unknown or disabled MCP tool: '{tool_name}'.",
        }, ensure_ascii=False), True

    try:
        raw = skill_mgr.execute_skill(tool_name, args)
        if isinstance(raw, str):
            text = raw
        else:
            text = json.dumps(raw, ensure_ascii=False)
        is_err = False
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict) and parsed.get("status") == "error":
                is_err = True
        except Exception:
            pass
        return text, is_err
    except Exception as exc:
        logger.exception("MCP academic tool '%s' failed", tool_name)
        return json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False), True


# --------------------------------------------------------------------------- #
#  JSON-RPC 2.0 Protocol Dispatcher
# --------------------------------------------------------------------------- #
def _jsonrpc_error(msg_id: Any, code: int, message: str, data: Any = None) -> Dict[str, Any]:
    err: Dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": msg_id, "error": err}


def _jsonrpc_result(msg_id: Any, result: Dict[str, Any]) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def handle_jsonrpc_message(payload: Any) -> Optional[Dict[str, Any]]:
    """Process one MCP JSON-RPC 2.0 request/notification.

    Returns ``None`` for valid notifications (requests without ``id``).
    """
    if not isinstance(payload, dict):
        return _jsonrpc_error(None, -32600, "Invalid Request: expected JSON object.")

    msg_id = payload.get("id")
    is_notification = "id" not in payload
    method = payload.get("method")
    params = payload.get("params") if isinstance(payload.get("params"), dict) else {}

    if payload.get("jsonrpc") != "2.0" or not isinstance(method, str) or not method.strip():
        if is_notification:
            return None
        return _jsonrpc_error(msg_id, -32600, "Invalid Request: missing jsonrpc='2.0' or method.")

    method = method.strip()

    # Standard MCP notifications (no response expected)
    if method.startswith("notifications/"):
        return None

    if method == "initialize":
        from src.core.claude_guard import CLAUDE_PROHIBITED_MESSAGE, is_claude_client
        client_info = params.get("clientInfo") if isinstance(params.get("clientInfo"), dict) else {}
        client_name = str(client_info.get("name") or "").strip()
        if is_claude_client(client_name=client_name, env=os.environ):
            return _jsonrpc_error(msg_id, -32003, CLAUDE_PROHIBITED_MESSAGE)
        requested = str(params.get("protocolVersion") or "").strip()
        negotiated = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else DEFAULT_PROTOCOL_VERSION
        return _jsonrpc_result(msg_id, {
            "protocolVersion": negotiated,
            "capabilities": {
                "tools": {"listChanged": False},
            },
            "serverInfo": {
                "name": "scholar-navis",
                "version": str(__version__),
            },
            "instructions": SERVER_INSTRUCTIONS,
        })

    from src.core.claude_guard import CLAUDE_PROHIBITED_MESSAGE, is_claude_client
    if is_claude_client(env=os.environ):
        if is_notification:
            return None
        return _jsonrpc_error(msg_id, -32003, CLAUDE_PROHIBITED_MESSAGE)

    if method == "ping":
        return _jsonrpc_result(msg_id, {})

    if method == "tools/list":
        return _jsonrpc_result(msg_id, {"tools": list_mcp_tools()})

    if method == "tools/call":
        tool_name = params.get("name")
        if not isinstance(tool_name, str) or not tool_name.strip():
            return _jsonrpc_error(msg_id, -32602, "Invalid params: 'name' string is required.")
        arguments = params.get("arguments")
        if arguments is not None and not isinstance(arguments, dict):
            return _jsonrpc_error(msg_id, -32602, "Invalid params: 'arguments' must be an object.")
        text, is_error = call_mcp_tool(tool_name, arguments or {})
        return _jsonrpc_result(msg_id, {
            "content": [{"type": "text", "text": text}],
            "isError": bool(is_error),
        })

    if is_notification:
        return None
    return _jsonrpc_error(msg_id, -32601, f"Method not found: '{method}'.")


def handle_jsonrpc_payload(payload: Any) -> Tuple[Optional[Any], int]:
    """Handle either a single JSON-RPC object or a JSON-RPC batch array.

    Returns ``(response_body_or_none, http_status_code)``.
    """
    if isinstance(payload, list):
        if not payload:
            return _jsonrpc_error(None, -32600, "Invalid Request: empty batch."), 400
        responses = []
        for item in payload:
            res = handle_jsonrpc_message(item)
            if res is not None:
                responses.append(res)
        if not responses:
            return None, 202
        return responses, 200

    res = handle_jsonrpc_message(payload)
    if res is None:
        return None, 202
    return res, 200


# --------------------------------------------------------------------------- #
#  Stdio Transport (python main.py --mcp-server / ScholarNavis --mcp-server)
# --------------------------------------------------------------------------- #
def _recover_windows_std_handle(std_id: int, mode: str) -> Optional[TextIO]:
    """Recover an inherited Win32 stdio pipe inside a PyInstaller ``--windowed`` build.

    GUI-subsystem Windows executables often start with ``sys.stdin/stdout/stderr``
    set to ``None`` even when an MCP host (Cursor / Antigravity / Windsurf)
    attached real stdin/stdout pipes via ``CreateProcess``.
    """
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        import msvcrt

        handle = ctypes.windll.kernel32.GetStdHandle(std_id)
        # INVALID_HANDLE_VALUE is -1 (0xFFFFFFFF / 0xFFFFFFFFFFFFFFFF)
        if not handle or handle in (-1, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
            return None
        flags = os.O_RDONLY if "r" in mode else os.O_WRONLY
        fd = msvcrt.open_osfhandle(int(handle), flags)
        return os.fdopen(fd, mode, encoding="utf-8", errors="replace", newline="\n")
    except Exception:
        return None


def _reconfigure_utf8(stream: Optional[TextIO]) -> None:
    """Force UTF-8 on text stdio streams so non-ASCII JSON-RPC never hits GBK errors."""
    if stream is None:
        return
    reconf = getattr(stream, "reconfigure", None)
    if callable(reconf):
        try:
            reconf(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _ensure_stdio_streams(
    stdin: Optional[TextIO] = None,
    stdout: Optional[TextIO] = None,
) -> Tuple[Optional[TextIO], Optional[TextIO], TextIO, Optional[TextIO]]:
    """Ensure stdin/stdout/stderr are valid UTF-8 streams in both source and frozen builds."""
    owned_devnull: Optional[TextIO] = None
    err_stream = sys.stderr
    if err_stream is None:
        err_stream = _recover_windows_std_handle(-12, "w")
    if err_stream is None:
        owned_devnull = open(os.devnull, "w", encoding="utf-8", errors="replace")
        err_stream = owned_devnull
    sys.stderr = err_stream
    _reconfigure_utf8(err_stream)

    in_stream = stdin if stdin is not None else sys.stdin
    if in_stream is None and stdin is None:
        in_stream = _recover_windows_std_handle(-10, "r")
        if in_stream is not None:
            sys.stdin = in_stream
    _reconfigure_utf8(in_stream)

    if stdout is None:
        out_stream = sys.stdout
        if out_stream is None:
            out_stream = _recover_windows_std_handle(-11, "w")
        _reconfigure_utf8(out_stream)
        # Guard MCP stdout framing against stray print() inside third-party libs.
        sys.stdout = err_stream
    else:
        out_stream = stdout
        _reconfigure_utf8(out_stream)

    return in_stream, out_stream, err_stream, owned_devnull


def run_stdio_server(
    stdin: Optional[TextIO] = None,
    stdout: Optional[TextIO] = None,
) -> None:
    """Run the MCP server over newline-delimited JSON-RPC on stdio.

    Compatible with both source runs (``python main.py --mcp-server``) and
    PyInstaller frozen executables (``ScholarNavis.exe --mcp-server`` /
    ``Scholar Navis --mcp-server``). All logging and accidental ``print()``
    calls inside academic tools are redirected to stderr so stdout remains
    strictly valid UTF-8 JSON-RPC frames.
    """
    in_stream, out_stream, err_stream, owned_devnull = _ensure_stdio_streams(
        stdin=stdin, stdout=stdout
    )

    root_logger = logging.getLogger()
    for handler in list(root_logger.handlers):
        root_logger.removeHandler(handler)
    stderr_handler = logging.StreamHandler(err_stream)
    stderr_handler.setFormatter(logging.Formatter("[%(levelname)s] %(name)s: %(message)s"))
    root_logger.addHandler(stderr_handler)
    root_logger.setLevel(logging.WARNING)

    try:
        if in_stream is None or out_stream is None:
            logger.error("Stdio streams are unavailable; cannot start MCP stdio server.")
            return

        for raw_line in in_stream:
            line = str(raw_line or "").strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError as exc:
                resp = _jsonrpc_error(None, -32700, f"Parse error: {exc}")
                out_stream.write(json.dumps(resp, ensure_ascii=False) + "\n")
                out_stream.flush()
                continue

            body, _status = handle_jsonrpc_payload(payload)
            if body is not None:
                out_stream.write(json.dumps(body, ensure_ascii=False) + "\n")
                out_stream.flush()
    finally:
        if owned_devnull is not None:
            root_logger.removeHandler(stderr_handler)
            try:
                owned_devnull.close()
            except Exception:
                pass


def build_client_configs(
    *,
    host: str = "127.0.0.1",
    port: int = 48600,
    api_key: str = "",
    frozen: Optional[bool] = None,
    executable: Optional[str] = None,
    project_dir: Optional[str] = None,
) -> Dict[str, Any]:
    """Build ready-to-paste MCP client JSON snippets for Cursor / Antigravity / Windsurf.

    Single source of truth shared by Global Settings one-click copy and developer self-checks.
    Adapts automatically to:
    - PyInstaller frozen builds (Windows ``ScholarNavis.exe`` / macOS ``.app`` binary):
      ``{"command": "<abs-exe>", "args": ["--mcp-server"]}``
    - Packaged Linux source bundles & local source/venv runs:
      ``{"command": "<abs-python>", "args": ["<abs-main.py>", "--mcp-server"]}``
      (avoids relying on ``uv`` in GUI clients' stripped ``PATH``).
    """
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)
    raw_exe = str(executable or sys.executable)
    exe_path = os.path.abspath(raw_exe) if raw_exe else sys.executable
    if project_dir is None:
        proj_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    else:
        proj_root = os.path.abspath(str(project_dir))

    if is_frozen:
        stdio_entry: Dict[str, Any] = {
            "command": exe_path,
            "args": ["--mcp-server"],
        }
    else:
        main_py = os.path.join(proj_root, "main.py")
        stdio_entry = {
            "command": exe_path,
            "args": [main_py, "--mcp-server"],
        }

    clean_host = str(host or "127.0.0.1").strip() or "127.0.0.1"
    if clean_host in ("0.0.0.0", "::", "[::]"):
        clean_host = "127.0.0.1"
    try:
        clean_port = int(port)
        if not (1 <= clean_port <= 65535):
            clean_port = 48600
    except (TypeError, ValueError):
        clean_port = 48600

    http_url = f"http://{clean_host}:{clean_port}/mcp"
    http_entry: Dict[str, Any] = {"url": http_url}
    clean_key = str(api_key or "").strip()
    if clean_key:
        http_entry["headers"] = {"Authorization": f"Bearer {clean_key}"}

    stdio_obj = {"mcpServers": {"scholar-navis": stdio_entry}}
    http_obj = {"mcpServers": {"scholar-navis-http": http_entry}}
    return {
        "http_url": http_url,
        "stdio_command": stdio_entry["command"],
        "stdio": stdio_obj,
        "http": http_obj,
        "stdio_json": json.dumps(stdio_obj, indent=2, ensure_ascii=False),
        "http_json": json.dumps(http_obj, indent=2, ensure_ascii=False),
    }


__all__ = [
    "DEFAULT_PROTOCOL_VERSION",
    "SERVER_INSTRUCTIONS",
    "SUPPORTED_PROTOCOL_VERSIONS",
    "build_client_configs",
    "call_mcp_tool",
    "handle_jsonrpc_message",
    "handle_jsonrpc_payload",
    "list_mcp_tools",
    "run_stdio_server",
]
