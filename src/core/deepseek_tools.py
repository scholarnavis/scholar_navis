"""DeepSeek official tool API client (Search, Fetch, OCR).

Encapsulates DeepSeek's standalone tool endpoints:
- ``POST https://api.deepseek.com/v1/tools/search`` (web search)
- ``POST https://api.deepseek.com/v1/tools/fetch``  (URL -> Markdown fetch)
- ``POST https://api.deepseek.com/v1/tools/ocr``    (PDF / Office / Image OCR)

All helpers gracefully return ``None`` or raise structured errors so callers
(:mod:`src.core.academic.web_tools`, :mod:`src.core.pdf_text`) can fall back
cleanly to local parsers or generic search engines when DeepSeek tools are
disabled, unconfigured, or temporarily unreachable.
"""

from __future__ import annotations

import logging
import mimetypes
import os
import re
from typing import Any, Dict, List, Optional, Tuple

import httpx

from src.core.gemini_impl import is_deepseek_endpoint, sanitize_generation_params
from src.core.network_worker import httpx_proxy_kwargs

logger = logging.getLogger("Core.DeepSeekTools")

_DEFAULT_DEEPSEEK_API_ROOT = "https://api.deepseek.com/v1"
_MAX_OCR_BYTES = 100 * 1024 * 1024  # Official DeepSeek OCR limit: 100 MiB


def normalize_deepseek_api_root(base_url: str = "") -> str:
    """Normalize a DeepSeek base_url to ``.../v1`` without trailing slash."""
    url = str(base_url or "").strip().rstrip("/")
    if not url:
        return _DEFAULT_DEEPSEEK_API_ROOT
    url = re.sub(r"/chat/completions/?$", "", url, flags=re.IGNORECASE).rstrip("/")
    if not re.search(r"/v\d+$", url, flags=re.IGNORECASE):
        url = f"{url}/v1"
    return url


def resolve_deepseek_tool_config(
    provider_config: Optional[Dict[str, Any]] = None,
) -> Optional[Tuple[str, str, Dict[str, Any]]]:
    """Return ``(api_root, api_key, sanitized_gen_params)`` if a DeepSeek provider
    with a non-empty API key is configured, otherwise ``None``.

    When *provider_config* is omitted, checks the active chat LLM first and then
    falls back to any configured DeepSeek entry in ``ConfigManager``.
    """
    candidates: List[Dict[str, Any]] = []
    if isinstance(provider_config, dict):
        candidates.append(provider_config)
    else:
        try:
            from src.core.config_manager import ConfigManager

            cm = ConfigManager()
            all_cfgs = cm.load_llm_configs() or []
            active_id = str(
                cm.user_settings.get("chat_llm_id")
                or cm.user_settings.get("active_llm_id")
                or ""
            ).strip()
            active = next((c for c in all_cfgs if c.get("id") == active_id), None)
            if isinstance(active, dict):
                candidates.append(active)
            for cfg in all_cfgs:
                if isinstance(cfg, dict) and cfg is not active:
                    candidates.append(cfg)
        except Exception as exc:
            logger.debug("Unable to load ConfigManager for DeepSeek tools: %s", exc)
            return None

    for cfg in candidates:
        base_url = str(cfg.get("base_url") or "").strip()
        pid = str(cfg.get("id") or "").strip()
        if not is_deepseek_endpoint(base_url, pid):
            continue
        api_key = str(cfg.get("api_key") or "").strip()
        if not api_key:
            continue
        gen_params = sanitize_generation_params(
            cfg.get("generation_params"),
            include_gemini=False,
            include_deepseek=True,
        )
        return normalize_deepseek_api_root(base_url), api_key, gen_params
    return None


def is_deepseek_web_search_enabled(provider_config: Optional[Dict[str, Any]] = None) -> bool:
    resolved = resolve_deepseek_tool_config(provider_config)
    return bool(resolved and resolved[2].get("deepseek_web_search"))


def get_deepseek_ocr_mode(provider_config: Optional[Dict[str, Any]] = None) -> str:
    resolved = resolve_deepseek_tool_config(provider_config)
    if not resolved:
        return ""
    mode = str(resolved[2].get("deepseek_ocr_mode") or "").strip().lower()
    return mode if mode in {"text_recognition", "rich_layout_recognition"} else ""


def deepseek_web_search(
    query: str,
    *,
    count: int = 5,
    ori_question: str = "",
    need_content: bool = False,
    timeout: float = 20.0,
    provider_config: Optional[Dict[str, Any]] = None,
) -> Optional[List[Dict[str, Any]]]:
    """Call ``POST https://api.deepseek.com/v1/tools/search``.

    Returns a normalized list of result dicts, or ``None`` if unavailable.
    """
    resolved = resolve_deepseek_tool_config(provider_config)
    if not resolved:
        return None
    api_root, api_key, _params = resolved
    clean_query = str(query or "").strip()
    if not clean_query:
        return []

    url = f"{api_root}/tools/search"
    body: Dict[str, Any] = {
        "query": clean_query[:10000],
        "count": max(1, min(int(count or 10), 50)),
        "need_content": bool(need_content),
    }
    if str(ori_question or "").strip():
        body["ori_question"] = str(ori_question).strip()[:4000]

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    client_kwargs = httpx_proxy_kwargs()
    client_kwargs["timeout"] = float(timeout)
    with httpx.Client(**client_kwargs) as client:
        resp = client.post(url, headers=headers, json=body)
        resp.raise_for_status()
        data = resp.json()

    raw_results = data.get("results") if isinstance(data, dict) else []
    if not isinstance(raw_results, list):
        return []

    out: List[Dict[str, Any]] = []
    for item in raw_results:
        if not isinstance(item, dict):
            continue
        link = str(item.get("url") or "").strip()
        if not link:
            continue
        rec: Dict[str, Any] = {
            "cite_link": link,
            "title": str(item.get("title") or link).strip(),
            "url": link,
            "snippet": str(item.get("snippet") or item.get("summary") or "").strip() or "No abstract.",
        }
        if item.get("summary"):
            rec["summary"] = str(item["summary"]).strip()
        if item.get("content"):
            rec["content"] = str(item["content"]).strip()
        if item.get("rerank_score") is not None:
            rec["rerank_score"] = item.get("rerank_score")
        out.append(rec)
    return out


def deepseek_web_fetch(
    target_url: str,
    *,
    timeout: float = 25.0,
    provider_config: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, str]]:
    """Call ``POST https://api.deepseek.com/v1/tools/fetch``.

    Returns ``{"title": ..., "content": ...}`` (Markdown), or ``None`` if unavailable.
    """
    resolved = resolve_deepseek_tool_config(provider_config)
    if not resolved:
        return None
    api_root, api_key, _params = resolved
    clean_url = str(target_url or "").strip()
    if not clean_url:
        return None

    url = f"{api_root}/tools/fetch"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    client_kwargs = httpx_proxy_kwargs()
    client_kwargs["timeout"] = float(timeout)
    with httpx.Client(**client_kwargs) as client:
        resp = client.post(url, headers=headers, json={"url": clean_url})
        resp.raise_for_status()
        data = resp.json()

    if not isinstance(data, dict):
        return None
    content = str(data.get("content") or "").strip()
    title = str(data.get("title") or "").strip()
    if not content:
        return None
    return {"title": title, "content": content}


def deepseek_ocr_file(
    file_path: str,
    *,
    purpose: str = "text_recognition",
    timeout: float = 120.0,
    provider_config: Optional[Dict[str, Any]] = None,
) -> Optional[Tuple[List[Tuple[int, str]], Dict[str, Any]]]:
    """Call ``POST https://api.deepseek.com/v1/tools/ocr`` (multipart/form-data).

    Returns ``([(page_no_1based, text), ...], meta)`` or ``None`` if unavailable.
    """
    resolved = resolve_deepseek_tool_config(provider_config)
    if not resolved:
        return None
    api_root, api_key, _params = resolved

    if not file_path or not os.path.isfile(file_path):
        return None
    try:
        file_size = os.path.getsize(file_path)
    except OSError:
        return None
    if file_size <= 0 or file_size > _MAX_OCR_BYTES:
        logger.warning("Skipping DeepSeek OCR for %s (size=%d bytes exceeds limit).", file_path, file_size)
        return None

    clean_purpose = str(purpose or "text_recognition").strip().lower()
    if clean_purpose not in {"text_recognition", "rich_layout_recognition"}:
        clean_purpose = "text_recognition"

    url = f"{api_root}/tools/ocr"
    headers = {"Authorization": f"Bearer {api_key}"}
    mime, _ = mimetypes.guess_type(file_path)
    mime = mime or "application/octet-stream"
    fname = os.path.basename(file_path)

    client_kwargs = httpx_proxy_kwargs()
    client_kwargs["timeout"] = float(timeout)
    with open(file_path, "rb") as fh:
        files = {"file": (fname, fh, mime)}
        form_data = {"purpose": clean_purpose}
        with httpx.Client(**client_kwargs) as client:
            resp = client.post(url, headers=headers, data=form_data, files=files)
            resp.raise_for_status()
            data = resp.json()

    if not isinstance(data, dict):
        return None
    raw_pages = data.get("pages")
    if not isinstance(raw_pages, list):
        return None

    pages: List[Tuple[int, str]] = []
    for pos, item in enumerate(raw_pages):
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        idx = item.get("index")
        page_no = (int(idx) + 1) if isinstance(idx, int) and idx >= 0 else (pos + 1)
        pages.append((page_no, text))

    meta: Dict[str, Any] = {
        "ocr_provider": "deepseek",
        "purpose": str(data.get("purpose") or clean_purpose),
        "page_count": int(data.get("page_count") or len(raw_pages)),
        "usage": data.get("usage") if isinstance(data.get("usage"), dict) else {},
    }
    return pages, meta


__all__ = [
    "deepseek_ocr_file",
    "deepseek_web_fetch",
    "deepseek_web_search",
    "get_deepseek_ocr_mode",
    "is_deepseek_web_search_enabled",
    "normalize_deepseek_api_root",
    "resolve_deepseek_tool_config",
]
