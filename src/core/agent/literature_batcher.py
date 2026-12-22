"""Context-aware parallel subagent batching for academic literature results.

When ``search_academic_literature`` / ``search_preprints`` / ``traverse_citation_graph``
returns a large pool of articles (often 15-30+ records, some carrying 20k-char OA full
texts), feeding the raw JSON directly into the main loop either blows past the context
budget or forces deterministic truncation down to ~90-char snippets and dropped records.

This module sits cleanly between evidence harvesting (``_harvest_evidence`` /
``_collect_tool_citations``) and tool-message insertion:

1. Every raw record has ALREADY entered ``evidence_store`` and ``reference_registry`` with
   an authoritative ``_mcp_cite_id`` and ``citation_token``.
2. Articles are packed into **context-budget-aware batches** (typically 3-5 papers per
   subagent, shrinking dynamically when records include full text or the model has a
   smaller context window).
3. Batches are processed **in parallel** via ``ThreadPoolExecutor``. Each subagent screens
   relevance against the user's question and extracts findings + VERBATIM 10-40 word
   quotes + full-text gap flags.
4. Returned digests are re-grounded against the batch's authoritative records so DOIs,
   years, URLs and ``citation_token`` values can never be altered or fabricated by a
   subagent. Any failed batch degrades gracefully to compact deterministic records.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.core.token_estimator import estimate_tokens

logger = logging.getLogger("Agent.LiteratureBatcher")

#: 跨并行子 Agent 共享的批审全局并发闸门，防止 N 路子 Agent × 5 路批审同时争抢 GIL 导致 UI 卡顿。
_GLOBAL_BATCH_SEM = threading.BoundedSemaphore(4)

#: Tools whose ``{"results": [...]}`` payloads benefit from parallel subagent review.
LITERATURE_BATCH_TOOLS = frozenset({
    "search_academic_literature",
    "search_preprints",
    "traverse_citation_graph",
})

#: Do not spawn subagents for tiny pools (not worth the extra LLM roundtrip).
_MIN_RECORDS_FOR_BATCH = 4
#: Trigger even if serialized size happens to fit when there are many articles to triage.
_ALWAYS_BATCH_RECORD_COUNT = 8

_BATCH_SYSTEM_PROMPT = (
    "You are a literature screening sub-agent for a scientific research assistant.\n"
    "You will receive the researcher's question and a small batch of articles (each has an\n"
    "authoritative 'cite_id', 'citation_token', 'doi', 'title', 'abstract', and possibly\n"
    "'full_text').\n\n"
    "Task:\n"
    "1. Assess each article's relevance to the researcher's question.\n"
    "2. For RELEVANT articles ('high' or 'medium' relevance), extract concise findings\n"
    "   (methods, sample sizes, genes/proteins, species, quantitative metrics, conclusions)\n"
    "   and 1-3 VERBATIM quotes (10-40 words copied character-for-character from the article's\n"
    "   abstract or full_text — NEVER paraphrase inside quotes).\n"
    "3. Set 'needs_fulltext': true ONLY when an article has no 'full_text' attached AND the\n"
    "   abstract omits critical quantitative/methodological details needed to answer the question.\n"
    "4. Put off-topic or clearly redundant articles in 'excluded' with only their 'cite_id'.\n\n"
    "Output STRICT valid JSON only (no markdown outside JSON, no commentary):\n"
    "{\n"
    '  "relevant": [\n'
    "    {\n"
    '      "cite_id": <int or string matching input>,\n'
    '      "relevance": "high" | "medium",\n'
    '      "key_findings": "<concise grounded summary with exact numbers/entities>",\n'
    '      "verbatim_quotes": ["<exact 10-40 word excerpt from abstract/full_text>"],\n'
    '      "needs_fulltext": <boolean>\n'
    "    }\n"
    "  ],\n"
    '  "excluded": [\n'
    '    {"cite_id": <int or string>, "reason": "<very short reason>"}\n'
    "  ]\n"
    "}\n"
    "Never invent DOIs, numbers, quotes, or cite_ids not present in the batch input."
)


def _is_local_endpoint(base_url: str) -> bool:
    url = str(base_url or "").lower()
    return any(host in url for host in ("localhost", "127.0.0.1", "0.0.0.0", "::1"))


def derive_batch_limits(context_window: int) -> Dict[str, int]:
    """Compute per-subagent token/char limits and target batch size from context window."""
    window = max(int(context_window or 0), 4_000)
    if window <= 16_000:
        nominal = 3
    elif window <= 64_000:
        nominal = 4
    else:
        nominal = 5

    # Keep each subagent well below window (leaving headroom for system prompt & output)
    # and cap at 28K input tokens so even 1M-window models execute small, fast batches.
    input_tokens = max(2_400, min(int(window * 0.45), 28_000))
    input_chars = input_tokens * 3
    single_article_char_cap = max(2_800, int(input_chars * 0.72))
    return {
        "nominal_batch_size": nominal,
        "subagent_input_tokens": input_tokens,
        "subagent_input_chars": input_chars,
        "single_article_char_cap": single_article_char_cap,
    }


def _trim_head_tail(text: str, cap: int) -> str:
    if len(text) <= cap:
        return text
    if cap < 200:
        return text[:cap]
    head = int(cap * 0.6)
    tail = cap - head - 36
    omitted = len(text) - head - max(0, tail)
    if tail > 80:
        return f"{text[:head]}\n[... omitted {omitted} chars ...]\n{text[-tail:]}"
    return f"{text[:max(1, cap - 24)]}\n[... truncated ...]"


def prepare_article_for_batch(record: Dict[str, Any], index_in_pool: int,
                              single_article_char_cap: int) -> Dict[str, Any]:
    """Build a compact, grounded view of one literature record for a batch subagent."""
    cite_id = record.get("_mcp_cite_id")
    if cite_id is None:
        cite_id = f"item_{index_in_pool}"
    authors = record.get("authors") or []
    if isinstance(authors, list):
        clean_authors = [str(a).strip() for a in authors if str(a).strip()]
        author_str = ", ".join(clean_authors[:3]) + (" et al." if len(clean_authors) > 3 else "")
    else:
        author_str = str(authors or "").strip()

    item: Dict[str, Any] = {
        "cite_id": cite_id,
        "citation_token": str(record.get("citation_token") or ""),
        "title": str(record.get("title") or "").strip(),
        "authors": author_str,
        "year": record.get("year", ""),
        "journal": str(record.get("journal") or "").strip(),
        "citation_count": record.get("citation_count", 0) or 0,
        "doi": str(record.get("doi") or "").strip(),
        "url": str(record.get("url") or "").strip(),
        "abstract": str(record.get("abstract") or "").strip(),
    }
    if record.get("full_text"):
        item["full_text_source"] = str(record.get("full_text_source") or "Open access")
        item["full_text"] = str(record.get("full_text") or "")

    # Fit inside single-article cap without discarding metadata or abstract.
    serialized_len = len(json.dumps(item, ensure_ascii=False))
    if serialized_len > single_article_char_cap:
        excess = serialized_len - single_article_char_cap
        if item.get("full_text"):
            ft = item["full_text"]
            target_ft = max(800, len(ft) - excess - 64)
            item["full_text"] = _trim_head_tail(ft, target_ft)
        serialized_len = len(json.dumps(item, ensure_ascii=False))
        if serialized_len > single_article_char_cap and item.get("abstract"):
            abs_text = item["abstract"]
            excess = serialized_len - single_article_char_cap
            item["abstract"] = _trim_head_tail(abs_text, max(500, len(abs_text) - excess - 48))
    return item


def pack_batches(records: List[Dict[str, Any]], context_window: int) -> List[List[Tuple[int, Dict[str, Any], Dict[str, Any]]]]:
    """Pack articles into batches bounded by BOTH article count and subagent token budget.

    Returns a list of batches; each batch item is ``(pool_idx, raw_record, prepared_item)``.
    """
    limits = derive_batch_limits(context_window)
    nominal = limits["nominal_batch_size"]
    token_budget = limits["subagent_input_tokens"]
    single_cap = limits["single_article_char_cap"]

    batches: List[List[Tuple[int, Dict[str, Any], Dict[str, Any]]]] = []
    current: List[Tuple[int, Dict[str, Any], Dict[str, Any]]] = []
    current_tokens = 250  # overhead for query + wrapper instructions

    for idx, rec in enumerate(records):
        if not isinstance(rec, dict):
            continue
        prepared = prepare_article_for_batch(rec, idx, single_cap)
        rec_tokens = estimate_tokens(json.dumps(prepared, ensure_ascii=False)) + 16
        if current and (len(current) >= nominal or current_tokens + rec_tokens > token_budget):
            batches.append(current)
            current = []
            current_tokens = 250
        current.append((idx, rec, prepared))
        current_tokens += rec_tokens

    if current:
        batches.append(current)
    return batches


def _strip_json_fences(text: str) -> str:
    cleaned = str(text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def _parse_batch_json(text: str) -> Optional[Dict[str, Any]]:
    cleaned = _strip_json_fences(text)
    if not cleaned:
        return None
    for candidate in (cleaned,):
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
            if isinstance(obj, list):
                return {"relevant": obj, "excluded": []}
        except (ValueError, TypeError):
            pass
    # Rescue JSON object embedded in prose
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(cleaned[start:end + 1])
            if isinstance(obj, dict):
                return obj
        except (ValueError, TypeError):
            pass
    return None


def _norm_key_doi(doi: str) -> str:
    text = str(doi or "").strip().lower()
    return re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", text).strip()


def _compact_record(raw_rec: Dict[str, Any], relevance: str = "background",
                    reason: str = "", abstract_cap: int = 0) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key in ("_mcp_cite_id", "citation_token", "title", "year", "journal",
                "citation_count", "doi", "url", "pmid", "type", "source_dbs"):
        val = raw_rec.get(key)
        if val not in (None, "", []):
            out[key] = val
    if reason:
        out["screen_note"] = reason
    if relevance:
        out["relevance"] = relevance
    if abstract_cap > 0 and raw_rec.get("abstract"):
        abs_txt = str(raw_rec.get("abstract") or "").strip()
        out["abstract"] = (abs_txt[:abstract_cap].rstrip() + "…[truncated]"
                           if len(abs_txt) > abstract_cap else abs_txt)
    if raw_rec.get("full_text"):
        out["has_fulltext"] = True
    return out


def _reground_batch(
    batch: List[Tuple[int, Dict[str, Any], Dict[str, Any]]],
    parsed: Optional[Dict[str, Any]],
    fallback_text: str,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Merge subagent output back onto authoritative batch records.

    Returns ``(relevant_items, other_items, fulltext_needed_candidates)``.
    """
    if parsed is None:
        # Subagent failed or returned unparseable output: preserve authoritative records deterministically.
        fallback_items = [_compact_record(raw_rec, relevance="unscreened", abstract_cap=320)
                          for _idx, raw_rec, _prep in batch]
        if fallback_text and fallback_items:
            fallback_items[0]["batch_digest_fallback"] = fallback_text[:600]
        return fallback_items, [], []

    by_cid: Dict[str, Tuple[int, Dict[str, Any]]] = {}
    by_doi: Dict[str, Tuple[int, Dict[str, Any]]] = {}
    for idx, raw_rec, prep in batch:
        cid = str(prep.get("cite_id"))
        by_cid[cid] = (idx, raw_rec)
        doi_k = _norm_key_doi(str(raw_rec.get("doi") or ""))
        if doi_k:
            by_doi[doi_k] = (idx, raw_rec)

    matched_indices = set()
    relevant_out: List[Dict[str, Any]] = []
    fulltext_gaps: List[Dict[str, Any]] = []

    raw_rel = parsed.get("relevant")
    if not isinstance(raw_rel, list):
        raw_rel = []

    for entry in raw_rel:
        if not isinstance(entry, dict):
            continue
        cid_key = str(entry.get("cite_id") if entry.get("cite_id") is not None else "")
        hit = by_cid.get(cid_key)
        if hit is None and entry.get("doi"):
            hit = by_doi.get(_norm_key_doi(str(entry.get("doi"))))
        if hit is None:
            continue
        pool_idx, raw_rec = hit
        if pool_idx in matched_indices:
            continue
        matched_indices.add(pool_idx)

        rel_level = str(entry.get("relevance") or "medium").strip().lower()
        if rel_level not in ("high", "medium"):
            rel_level = "medium"

        item = _compact_record(raw_rec, relevance=rel_level)
        findings = str(entry.get("key_findings") or "").strip()
        if findings:
            item["key_findings"] = findings
        quotes = [str(q).strip() for q in (entry.get("verbatim_quotes") or []) if str(q).strip()]
        if quotes:
            item["verbatim_quotes"] = quotes[:3]
        has_ft = bool(raw_rec.get("full_text"))
        item["has_fulltext"] = has_ft
        needs_ft = bool(entry.get("needs_fulltext")) and not has_ft and bool(raw_rec.get("doi"))
        if needs_ft:
            item["needs_fulltext"] = True
            fulltext_gaps.append({
                "doi": str(raw_rec.get("doi") or ""),
                "title": str(raw_rec.get("title") or ""),
                "_mcp_cite_id": raw_rec.get("_mcp_cite_id"),
                "citation_token": str(raw_rec.get("citation_token") or ""),
            })
        relevant_out.append(item)

    excluded_reasons: Dict[str, str] = {}
    for exc in (parsed.get("excluded") or []):
        if isinstance(exc, dict) and exc.get("cite_id") is not None:
            excluded_reasons[str(exc.get("cite_id"))] = str(exc.get("reason") or "").strip()

    other_out: List[Dict[str, Any]] = []
    for idx, raw_rec, prep in batch:
        if idx in matched_indices:
            continue
        cid_str = str(prep.get("cite_id"))
        other_out.append(_compact_record(
            raw_rec,
            relevance="low",
            reason=excluded_reasons.get(cid_str, "lower relevance to query"),
        ))

    return relevant_out, other_out, fulltext_gaps


def should_batch_literature(tool_name: str, raw_json: str, tool_result_chars: int, llm: Any) -> bool:
    """Return True when parallel subagent batching should digest this literature tool result."""
    if tool_name not in LITERATURE_BATCH_TOOLS:
        return False
    if llm is None or not hasattr(llm, "chat"):
        return False
    text = str(raw_json or "").strip()
    if not text.startswith("{") or '"results"' not in text:
        return False
    try:
        payload = json.loads(text)
    except (ValueError, TypeError):
        return False
    if not isinstance(payload, dict):
        return False
    records = payload.get("results")
    if not isinstance(records, list):
        return False
    valid_count = sum(1 for r in records if isinstance(r, dict))
    if valid_count < _MIN_RECORDS_FOR_BATCH:
        return False
    return len(text) > tool_result_chars or valid_count >= _ALWAYS_BATCH_RECORD_COUNT


def batch_review_literature(
    tool_name: str,
    raw_json: str,
    query: str,
    llm: Any,
    context_window: int,
    tool_result_chars: int,
    is_cancelled: Optional[Callable[[], bool]] = None,
    log_fn: Optional[Callable[[str, str], None]] = None,
    on_usage: Optional[Callable[[Dict[str, Any], List[Dict[str, Any]]], None]] = None,
    emit_token: Optional[Callable[[str], None]] = None,
) -> Optional[str]:
    """Split a large literature tool result into context-sized batches and process in parallel.

    Returns the merged JSON string, or ``None`` if batching is skipped / declined so the
    caller can fall back cleanly to deterministic shrinking.
    """
    if not should_batch_literature(tool_name, raw_json, tool_result_chars, llm):
        return None
    if is_cancelled is not None and is_cancelled():
        return None

    try:
        payload = json.loads(raw_json)
    except (ValueError, TypeError):
        return None
    records = [r for r in (payload.get("results") or []) if isinstance(r, dict)]
    if len(records) < _MIN_RECORDS_FOR_BATCH:
        return None

    batches = pack_batches(records, context_window)
    if len(batches) <= 1 and len(raw_json) <= tool_result_chars:
        # Single tiny batch that already fits budget cleanly: keep raw verbatim.
        return None

    base_url = str(getattr(llm, "base_url", "") or "")
    max_workers = 2 if _is_local_endpoint(base_url) else min(5, len(batches))
    question = str(query or "").strip() or (
        "Extract the most scientifically relevant findings, methods, quantitative results, "
        "and verbatim evidence from these articles."
    )

    if log_fn:
        log_fn(
            "INFO",
            f"Literature batch review: {len(records)} article(s) across {len(batches)} "
            f"parallel subagent(s) (workers={max_workers}, window={context_window}).",
        )
    if emit_token is not None:
        emit_token(
            f"<mcp_process>Reviewing {len(records)} articles in {len(batches)} "
            f"parallel subagent batches...</mcp_process>\n"
        )

    def _run_batch(batch_idx: int, batch_items: List[Tuple[int, Dict[str, Any], Dict[str, Any]]]):
        if is_cancelled is not None and is_cancelled():
            return batch_idx, None, ""
        prepared_list = [prep for _idx, _raw, prep in batch_items]
        user_msg = (
            f"Research question: {question}\n"
            f"Batch {batch_idx + 1} of {len(batches)} ({len(prepared_list)} article(s)):\n\n"
            + json.dumps(prepared_list, ensure_ascii=False)
        )
        msgs = [
            {"role": "system", "content": _BATCH_SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ]
        try:
            with _GLOBAL_BATCH_SEM:
                if is_cancelled is not None and is_cancelled():
                    return batch_idx, None, ""
                resp = llm.chat(messages=msgs)
            if on_usage is not None and isinstance(resp, dict):
                on_usage(resp, msgs)
            content = str((resp or {}).get("content") or "").strip()
            parsed = _parse_batch_json(content)
            return batch_idx, parsed, content
        except Exception as exc:
            if log_fn:
                log_fn("WARNING", f"Literature batch {batch_idx + 1}/{len(batches)} failed: {exc}")
            return batch_idx, None, ""

    batch_outputs: List[Optional[Tuple[Optional[Dict[str, Any]], str]]] = [None] * len(batches)
    if len(batches) == 1:
        b_idx, parsed, text_out = _run_batch(0, batches[0])
        batch_outputs[b_idx] = (parsed, text_out)
    else:
        with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="lit-batch") as pool:
            futs = [pool.submit(_run_batch, i, b) for i, b in enumerate(batches)]
            for fut in as_completed(futs):
                try:
                    b_idx, parsed, text_out = fut.result()
                    batch_outputs[b_idx] = (parsed, text_out)
                except Exception as exc:
                    if log_fn:
                        log_fn("WARNING", f"Literature batch future failed: {exc}")

    relevant_all: List[Dict[str, Any]] = []
    other_all: List[Dict[str, Any]] = []
    gaps_all: List[Dict[str, Any]] = []
    for batch_items, out in zip(batches, batch_outputs):
        parsed, text_out = out if out is not None else (None, "")
        rel, oth, gaps = _reground_batch(batch_items, parsed, text_out)
        relevant_all.extend(rel)
        other_all.extend(oth)
        gaps_all.extend(gaps)

    # Order high-relevance first, then medium/unscreened, preserving pool order within tiers.
    tier_rank = {"high": 0, "medium": 1, "unscreened": 2}
    relevant_all.sort(key=lambda r: tier_rank.get(str(r.get("relevance") or "medium"), 3))

    merged: Dict[str, Any] = {
        "status": payload.get("status", "success"),
        "batch_reviewed": True,
        "total_articles": len(records),
        "batch_count": len(batches),
        "results": relevant_all if relevant_all else other_all[:10],
    }
    if payload.get("source"):
        merged["source"] = payload["source"]
    if payload.get("source_stats"):
        merged["source_stats"] = payload["source_stats"]
    if relevant_all and other_all:
        merged["other_articles"] = other_all
    if gaps_all:
        merged["needs_fulltext_candidates"] = gaps_all[:5]
    merged["context_note"] = (
        f"Screened {len(records)} articles across {len(batches)} context-sized parallel "
        f"subagents ({len(relevant_all)} relevant extracted with verbatim quotes; "
        f"{len(other_all)} lower-relevance listed as compact citations). "
        "Cite sources by pasting their 'citation_token' verbatim."
    )

    rendered = json.dumps(merged, ensure_ascii=False)
    if len(rendered) <= tool_result_chars:
        return rendered

    # Fit inside tool_result_chars cleanly without corrupting DOIs or citation_tokens.
    if "other_articles" in merged:
        # First drop screen_note/extra metadata from other_articles, then cap count.
        compact_others = [
            {k: o[k] for k in ("_mcp_cite_id", "citation_token", "title", "doi") if k in o}
            for o in merged["other_articles"]
        ]
        merged["other_articles"] = compact_others
        rendered = json.dumps(merged, ensure_ascii=False)
    if len(rendered) > tool_result_chars and "other_articles" in merged:
        merged.pop("other_articles", None)
        merged["omitted_lower_relevance_count"] = len(other_all)
        rendered = json.dumps(merged, ensure_ascii=False)
    if len(rendered) > tool_result_chars:
        for rec in merged["results"]:
            findings = rec.get("key_findings")
            if isinstance(findings, str) and len(findings) > 280:
                rec["key_findings"] = findings[:280].rstrip() + "…"
            quotes = rec.get("verbatim_quotes")
            if isinstance(quotes, list) and len(quotes) > 1:
                rec["verbatim_quotes"] = quotes[:1]
        rendered = json.dumps(merged, ensure_ascii=False)

    if len(rendered) > tool_result_chars and len(merged["results"]) > 1:
        # Keep top relevant items until fitting budget.
        items = list(merged["results"])
        keep = len(items)
        while keep > 1 and len(rendered) > tool_result_chars:
            keep -= 1
            merged["results"] = items[:keep]
            merged["omitted_tail_relevant"] = len(items) - keep
            rendered = json.dumps(merged, ensure_ascii=False)

    return rendered


__all__ = [
    "LITERATURE_BATCH_TOOLS",
    "batch_review_literature",
    "derive_batch_limits",
    "pack_batches",
    "prepare_article_for_batch",
    "should_batch_literature",
]
