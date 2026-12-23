"""Google Gemini native SDK integration (`google-genai`).

Encapsulates all Gemini-specific capabilities behind an interface matching
``OpenAICompatibleLLM`` so callers (chat, streaming, thinking blocks,
multi-turn tool calling with ``thought_signature`` preservation, multimodal
inputs, Nano Banana & Imagen image generation, Gemini Omni Interactions & Veo
video generation, model listing, and limit probing) work transparently without
scattering Google SDK logic across the codebase.

This module ALSO serves as the single source of truth for generation parameter
specifications (general + Gemini-specific), persistence parsing, and the
conversational prompt summary that informs the AI how users can inspect and
adjust these parameters.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import threading
import time
import uuid
from typing import Any, Dict, Generator, List, Optional, Tuple
from urllib.parse import urlsplit

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from src.core.model_capabilities import (
    cached_max_output_tokens,
    record_context_window,
    record_max_output_tokens,
    record_unsupported_param,
    unsupported_params,
)
from src.core.network_worker import httpx_proxy_kwargs
from src.core.output_paths import generated_image_dir, generated_video_dir
from src.core.think_tags import (
    THINK_CLOSE_TAG,
    THINK_OPEN_TAG,
    ThinkStreamSplitter,
    strip as strip_think_blocks,
)

logger = logging.getLogger("LLM.Gemini")

_VIDEO_POLL_INTERVAL = 5.0
_VIDEO_TIMEOUT = 900.0
_DEFAULT_GEMINI_API_ROOT = "https://generativelanguage.googleapis.com"
_DUMMY_THOUGHT_SIGNATURE = b"skip_thought_signature_validator"
_STREAM_EMPTY = object()


# --------------------------------------------------------------------------- #
#  Endpoint & Model Normalization
# --------------------------------------------------------------------------- #
def is_native_gemini_endpoint(base_url: str = "", provider_id: str = "") -> bool:
    """Return True when the provider targets Google's official Gemini API.

    Custom third-party proxies (even if named Gemini) use OpenAI-compatible
    paths and stay on LiteLLM/OpenAI unless pointed at ``generativelanguage``.
    """
    raw = str(base_url or "").strip().lower()
    if raw:
        try:
            host = (urlsplit(raw).hostname or "").lower()
        except ValueError:
            host = ""
        if "generativelanguage.googleapis.com" in host or "generativelanguage." in raw:
            return True
        return False
    return str(provider_id or "").strip().lower() == "gemini"


def is_deepseek_endpoint(base_url: str = "", provider_id: str = "") -> bool:
    """Return True when the provider targets DeepSeek's official API."""
    raw = str(base_url or "").strip().lower()
    if raw:
        try:
            host = (urlsplit(raw).hostname or "").lower()
        except ValueError:
            host = ""
        if host == "api.deepseek.com" or host.endswith(".deepseek.com") or "api.deepseek.com" in raw:
            return True
        return False
    return str(provider_id or "").strip().lower() == "deepseek"


def normalize_gemini_base_url(base_url: str = "") -> str:
    """Strip ``/v1beta/openai/`` etc. to the clean API root."""
    url = str(base_url or "").strip().rstrip("/")
    if not url:
        return _DEFAULT_GEMINI_API_ROOT
    url = re.sub(r"/openai/?$", "", url, flags=re.IGNORECASE).rstrip("/")
    url = re.sub(r"/(?:v1beta|v1alpha|v1)$", "", url, flags=re.IGNORECASE).rstrip("/")
    return url or _DEFAULT_GEMINI_API_ROOT


def normalize_gemini_model_name(model_name: str = "") -> str:
    """Normalize ``models/gemini-2.5-flash`` / ``gemini/...`` -> ``gemini-2.5-flash``."""
    bare = str(model_name or "").strip()
    while bare:
        for prefix in ("gemini/", "openai/", "models/"):
            if bare.startswith(prefix):
                bare = bare[len(prefix):]
                break
        else:
            break
    return bare


# --------------------------------------------------------------------------- #
#  Single-Source Generation Parameter Specification & Prompt Guide
# --------------------------------------------------------------------------- #
THINKING_LEVEL_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("Auto (Model Default)", "auto"),
    ("Minimal", "minimal"),
    ("Low", "low"),
    ("Medium", "medium"),
    ("High", "high"),
)

INCLUDE_THOUGHTS_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("Auto (Show when supported)", ""),
    ("Show thinking", "true"),
    ("Hide thinking", "false"),
)

MEDIA_RESOLUTION_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("Auto (Default)", ""),
    ("Low (faster / fewer tokens)", "low"),
    ("Medium", "medium"),
    ("High (more detail)", "high"),
)

IMAGE_ASPECT_RATIO_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("Auto", ""),
    ("1:1 (Square)", "1:1"),
    ("16:9 (Landscape)", "16:9"),
    ("9:16 (Portrait)", "9:16"),
    ("4:3", "4:3"),
    ("3:4", "3:4"),
    ("3:2", "3:2"),
    ("2:3", "2:3"),
    ("21:9 (Ultrawide)", "21:9"),
)

IMAGE_SIZE_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("Auto", ""),
    ("1K", "1K"),
    ("2K", "2K"),
    ("4K", "4K"),
)

VIDEO_ASPECT_RATIO_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("Auto", ""),
    ("16:9 (Landscape)", "16:9"),
    ("9:16 (Portrait)", "9:16"),
)

VIDEO_RESOLUTION_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("Auto", ""),
    ("720p", "720p"),
    ("1080p", "1080p"),
    ("4K", "4k"),
)

VIDEO_DURATION_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("Auto (Default)", ""),
    ("4s", "4"),
    ("5s", "5"),
    ("6s", "6"),
    ("8s", "8"),
)

DEEPSEEK_THINKING_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("Auto (Model Default)", ""),
    ("Enabled (Thinking)", "enabled"),
    ("Disabled (Fast)", "disabled"),
)

DEEPSEEK_REASONING_EFFORT_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("Auto (Model Default)", ""),
    ("None (Off)", "none"),
    ("Low", "low"),
    ("High (Recommended)", "high"),
    ("Max (Deepest)", "max"),
)

DEEPSEEK_RESPONSE_FORMAT_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("Auto (Text)", ""),
    ("JSON Object", "json_object"),
)

DEEPSEEK_OCR_MODE_OPTIONS: Tuple[Tuple[str, str], ...] = (
    ("Disabled (Local Parser Only)", ""),
    ("Text Recognition (Scanned PDF / Docs)", "text_recognition"),
    ("Rich Layout (Tables & Formulas)", "rich_layout_recognition"),
)

GENERAL_PARAM_KEYS = ("temperature", "top_p")

GEMINI_PARAM_KEYS = (
    "thinking_level",
    "thinking_budget",
    "include_thoughts",
    "top_k",
    "media_resolution",
    "google_search_grounding",
    "image_aspect_ratio",
    "image_size",
    "video_aspect_ratio",
    "video_resolution",
    "video_duration",
)

DEEPSEEK_PARAM_KEYS = (
    "deepseek_thinking",
    "deepseek_reasoning_effort",
    "deepseek_include_thoughts",
    "frequency_penalty",
    "presence_penalty",
    "deepseek_response_format",
    "deepseek_web_search",
    "deepseek_ocr_mode",
)

ALL_GENERATION_PARAM_KEYS = GENERAL_PARAM_KEYS + GEMINI_PARAM_KEYS + DEEPSEEK_PARAM_KEYS


def parse_optional_float(text: Any, *, min_val: float = 0.0, max_val: float = 2.0) -> Optional[float]:
    """Parse an optional float field; empty/invalid returns ``None`` (= Auto)."""
    raw = str(text if text is not None else "").strip().replace(",", ".")
    if not raw:
        return None
    try:
        val = float(raw)
    except ValueError:
        return None
    if val < min_val:
        val = min_val
    elif val > max_val:
        val = max_val
    return round(val, 4)


def parse_optional_nonneg_int(text: Any) -> Optional[int]:
    """Parse an optional non-negative int (keeps ``0`` distinct from empty)."""
    raw = str(text if text is not None else "").strip()
    if not raw:
        return None
    try:
        val = int(float(raw))
    except ValueError:
        return None
    return val if val >= 0 else None


def parse_optional_positive_int(text: Any) -> Optional[int]:
    """Parse an optional positive int (>0); empty/invalid/<=0 returns ``None``."""
    raw = str(text if text is not None else "").strip()
    if not raw:
        return None
    try:
        val = int(float(raw))
    except ValueError:
        return None
    return val if val > 0 else None


def sanitize_generation_params(
    raw: Optional[Dict[str, Any]],
    *,
    include_gemini: bool = True,
    include_deepseek: bool = True,
) -> Dict[str, Any]:
    """Normalize a ``generation_params`` dict to JSON-safe, non-empty values."""
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Any] = {}

    temp = parse_optional_float(raw.get("temperature"), min_val=0.0, max_val=2.0)
    if temp is not None:
        out["temperature"] = temp

    top_p = parse_optional_float(raw.get("top_p"), min_val=0.0, max_val=1.0)
    if top_p is not None and top_p > 0.0:
        out["top_p"] = top_p

    if include_gemini:
        t_level = str(raw.get("thinking_level") or "").strip().lower()
        if t_level in {"auto", "minimal", "low", "medium", "high", "xhigh"}:
            out["thinking_level"] = t_level

        t_budget = parse_optional_nonneg_int(raw.get("thinking_budget"))
        if t_budget is not None:
            out["thinking_budget"] = t_budget

        inc_thoughts = str(raw.get("include_thoughts") or "").strip().lower()
        if inc_thoughts in {"true", "false"}:
            out["include_thoughts"] = inc_thoughts

        top_k = parse_optional_positive_int(raw.get("top_k"))
        if top_k is not None:
            out["top_k"] = top_k

        m_res = str(raw.get("media_resolution") or "").strip().lower()
        if m_res in {"low", "medium", "high"}:
            out["media_resolution"] = m_res

        if bool(raw.get("google_search_grounding", False)):
            out["google_search_grounding"] = True

        img_ratio = str(raw.get("image_aspect_ratio") or "").strip()
        if img_ratio in {"1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3", "21:9"}:
            out["image_aspect_ratio"] = img_ratio

        img_size = str(raw.get("image_size") or "").strip().upper()
        if img_size in {"1K", "2K", "4K"}:
            out["image_size"] = img_size

        vid_ratio = str(raw.get("video_aspect_ratio") or "").strip()
        if vid_ratio in {"16:9", "9:16"}:
            out["video_aspect_ratio"] = vid_ratio

        vid_res = str(raw.get("video_resolution") or "").strip().lower()
        if vid_res in {"360p", "720p", "1080p", "4k"}:
            out["video_resolution"] = vid_res

        vid_dur = parse_optional_positive_int(raw.get("video_duration"))
        if vid_dur is not None:
            out["video_duration"] = vid_dur

    if include_deepseek:
        ds_think = str(raw.get("deepseek_thinking") or "").strip().lower()
        if ds_think in {"enabled", "disabled"}:
            out["deepseek_thinking"] = ds_think

        ds_effort = str(raw.get("deepseek_reasoning_effort") or "").strip().lower()
        if ds_effort in {"none", "low", "high", "max"}:
            out["deepseek_reasoning_effort"] = ds_effort

        ds_inc = str(raw.get("deepseek_include_thoughts") or "").strip().lower()
        if ds_inc in {"true", "false"}:
            out["deepseek_include_thoughts"] = ds_inc

        freq_p = parse_optional_float(raw.get("frequency_penalty"), min_val=-2.0, max_val=2.0)
        if freq_p is not None:
            out["frequency_penalty"] = freq_p

        pres_p = parse_optional_float(raw.get("presence_penalty"), min_val=-2.0, max_val=2.0)
        if pres_p is not None:
            out["presence_penalty"] = pres_p

        ds_fmt = str(raw.get("deepseek_response_format") or "").strip().lower()
        if ds_fmt in {"json_object"}:
            out["deepseek_response_format"] = ds_fmt

        if bool(raw.get("deepseek_web_search", False)):
            out["deepseek_web_search"] = True

        ds_ocr = str(raw.get("deepseek_ocr_mode") or "").strip().lower()
        if ds_ocr in {"text_recognition", "rich_layout_recognition"}:
            out["deepseek_ocr_mode"] = ds_ocr

    return out


def describe_generation_params_for_prompt(
    provider_config: Optional[Dict[str, Any]],
    *,
    is_gemini: Optional[bool] = None,
    is_deepseek: Optional[bool] = None,
) -> str:
    """Build a concise reference block so the AI knows all configurable
    generation parameters, their current active values, valid ranges/options,
    and exact Settings UI steps when the user asks how to inspect or modify them.
    """
    cfg = dict(provider_config or {})
    base_url = str(cfg.get("base_url") or "")
    pid = str(cfg.get("id") or "")
    model_name = str(cfg.get("model_name") or "")
    provider_name = str(cfg.get("name") or pid or "Active Provider")
    native_gemini = is_native_gemini_endpoint(base_url, pid) if is_gemini is None else bool(is_gemini)
    native_deepseek = (
        False if native_gemini
        else (is_deepseek_endpoint(base_url, pid) if is_deepseek is None else bool(is_deepseek))
    )

    params = sanitize_generation_params(
        cfg.get("generation_params"),
        include_gemini=native_gemini,
        include_deepseek=native_deepseek,
    )

    def _fmt(key: str, default_label: str = "Auto") -> str:
        val = params.get(key)
        if val is None or val == "":
            return default_label
        if isinstance(val, bool):
            return "Enabled" if val else "Disabled"
        return str(val)

    if native_gemini:
        engine_label = "Google Gemini Native SDK (google-genai)"
    elif native_deepseek:
        engine_label = "DeepSeek Official API (OpenAI-Compatible / LiteLLM)"
    else:
        engine_label = "OpenAI-Compatible / LiteLLM"

    lines = [
        "MODEL & GENERATION PARAMETERS REFERENCE (READ-ONLY KNOWLEDGE FOR USER ASSISTANCE)",
        f"- Active Provider: {provider_name} | Model: {model_name or '(unset)'} | Engine: {engine_label}",
        "- How the user edits parameters in the app: Open 'Global Settings' (gear icon in sidebar) -> 'LLM Generation API' section -> edit fields below, then click 'Save Settings'.",
        "- General Parameters (available for all providers):",
        f"  * Temperature (0.0 - 2.0, empty=Auto): currently {_fmt('temperature', 'Auto (model default)' if native_gemini else 'Auto (0.01)')}",
        f"  * Top P (0.0 - 1.0, empty=Auto): currently {_fmt('top_p', 'Auto (model default)' if native_gemini else 'Auto (0.1)')}",
        f"  * Context Window / Max Output Tokens (positive int, empty=Auto, or click 'Detect'): currently context={cfg.get('context_window') or 'Auto'}, max_output={cfg.get('max_output_tokens') or 'Auto'}",
        "  * Image Input (Auto prefer main model / Supports images / No image input) & Dedicated Media Routing (Image Generation / Video Generation / optional Vision Fallback for text-only main models; e.g. Nano Banana for images, Veo / Gemini Omni for video).",
    ]
    if native_gemini:
        t_level_disp = params.get("thinking_level") or "medium (default)"
        lines.extend([
            "- Gemini Native Parameters (shown in Settings ONLY when Google Gemini is selected):",
            f"  * Thinking Level (Auto / minimal / low / medium / high — for Gemini 3+; auto-mapped on 2.5): currently {t_level_disp}",
            f"  * Thinking Budget (token count >= 0, empty=Auto, 0=disable thinking on 2.5 models): currently {_fmt('thinking_budget')}",
            f"  * Include Thoughts (Auto / Show thinking / Hide thinking): currently {_fmt('include_thoughts', 'Auto (Show when supported)')}",
            f"  * Top K (positive integer, empty=Auto): currently {_fmt('top_k')}",
            f"  * Media Resolution for image/video/PDF inputs (Auto / low / medium / high): currently {_fmt('media_resolution')}",
            f"  * Google Search Grounding (checkbox, combines with chat; auto-bypassed if a model forbids combining with function declarations): currently {_fmt('google_search_grounding', 'Disabled')}",
            f"  * Image Output Defaults -> Aspect Ratio (Auto / 1:1 / 16:9 / 9:16 / 4:3 / 3:4 / 3:2 / 2:3 / 21:9): currently {_fmt('image_aspect_ratio')}; Size (Auto / 1K / 2K / 4K): currently {_fmt('image_size')}",
            f"  * Video Output Defaults -> Aspect Ratio (Auto / 16:9 / 9:16): currently {_fmt('video_aspect_ratio')}; Resolution (Auto / 720p / 1080p / 4k): currently {_fmt('video_resolution')}; Duration (Auto / 4 / 5 / 6 / 8s): currently {_fmt('video_duration')}",
        ])
        try:
            from src.core.feature_flags import MEDIA_GENERATION_TOOLS_ENABLED
            if MEDIA_GENERATION_TOOLS_ENABLED:
                lines.append(
                    "- Per-request media overrides: When calling generate_image / generate_video tools in chat, you may also pass optional aspect_ratio, image_size, resolution, or seconds if requested by the user."
                )
        except Exception:
            pass
    elif native_deepseek:
        lines.extend([
            "- DeepSeek Native Parameters (shown in Settings ONLY when DeepSeek is selected):",
            f"  * Thinking Mode (Auto / Enabled / Disabled — toggles DeepSeek thinking mode via thinking.type): currently {_fmt('deepseek_thinking', 'Auto (Model Default)')}",
            f"  * Reasoning Effort (Auto / none / low / high / max — controls DeepSeek thinking depth via reasoning_effort): currently {_fmt('deepseek_reasoning_effort', 'Auto (Model Default)')}",
            f"  * Include Thoughts (Auto / Show thinking / Hide thinking — whether to render reasoning_content in the thinking panel): currently {_fmt('deepseek_include_thoughts', 'Auto (Show when supported)')}",
            f"  * Frequency Penalty (-2.0 to 2.0, empty=Auto): currently {_fmt('frequency_penalty')}",
            f"  * Presence Penalty (-2.0 to 2.0, empty=Auto): currently {_fmt('presence_penalty')}",
            f"  * Response Format (Auto Text / JSON Object — bypassed when tool calls are active): currently {_fmt('deepseek_response_format', 'Auto (Text)')}",
            f"  * DeepSeek Web Search & Fetch (POST /v1/tools/search & /v1/tools/fetch — accelerates web search and Markdown page fetching): currently {_fmt('deepseek_web_search', 'Disabled')}",
            f"  * DeepSeek OCR (POST /v1/tools/ocr — Disabled / text_recognition / rich_layout_recognition for scanned PDFs & complex layouts): currently {_fmt('deepseek_ocr_mode', 'Disabled')}",
        ])
    else:
        lines.append(
            "- Provider-specific native controls appear in 'Global Settings -> LLM Generation API' automatically when switching Service Provider to Google Gemini or DeepSeek."
        )
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
#  Error & Timing Helpers
# --------------------------------------------------------------------------- #
def _extract_status_code(exc: BaseException) -> Optional[int]:
    for attr in ("code", "status_code"):
        val = getattr(exc, attr, None)
        if isinstance(val, int) and val > 0:
            return val
    raw_resp = getattr(exc, "raw_response", None) or getattr(exc, "response", None)
    if raw_resp is not None:
        sc = getattr(raw_resp, "status_code", None)
        if isinstance(sc, int) and sc > 0:
            return sc
    return None


def _raw_gemini_error_text(exc: BaseException, endpoint: str = "") -> str:
    parts = [f"{type(exc).__name__}: {exc}"]
    code = _extract_status_code(exc)
    if code:
        parts.append(f"status_code: {code}")
    resp_json = getattr(exc, "response_json", None) or getattr(exc, "body", None)
    if resp_json:
        try:
            parts.append(f"body: {json.dumps(resp_json, ensure_ascii=False)}")
        except (TypeError, ValueError):
            parts.append(f"body: {resp_json!r}")
    if endpoint:
        parts.append(f"url: {endpoint}")
    return "\n".join(parts)


def _error_appendix(exc: BaseException, endpoint: str = "") -> str:
    raw = _raw_gemini_error_text(exc, endpoint)
    _, sep, detail = raw.partition("\n")
    if not sep or not detail.strip():
        return ""
    return f"\n---\n{detail.strip()}\n"


def _is_gemini_context_overflow(text: str) -> bool:
    low = (text or "").lower()
    return any(
        hint in low
        for hint in (
            "exceeds the maximum number of tokens",
            "input token count",
            "maximum context length",
            "context length exceeded",
            "context window exceeded",
            "too many tokens",
            "input is too long",
        )
    )


def _is_gemini_content_filter(text: str) -> bool:
    low = (text or "").lower()
    return any(
        hint in low
        for hint in (
            "safety",
            "prohibited_content",
            "blocklist",
            "recitation",
            "content filter",
            "moderation",
        )
    )


def map_gemini_error(exc: BaseException, endpoint: str = "") -> Tuple[Optional[str], Optional[str]]:
    """Map ``google-genai`` / ``httpx`` exceptions to UI error markers."""
    if isinstance(exc, httpx.TimeoutException):
        return (
            "\n\n[Timeout Error]\nThe Gemini API took too long to respond. "
            "Please check your network or try again.\n",
            "Request timeout.",
        )
    if isinstance(exc, httpx.ConnectError):
        return (
            f"\n\n[System Error: Connection Failed]\n{exc}\n",
            "API Connection Error.",
        )
    code = _extract_status_code(exc)
    msg = str(getattr(exc, "message", None) or exc)
    if _is_gemini_context_overflow(msg):
        return (
            "\n\n[Context Exceeded Error]\nThe input text or document is too long for this model. "
            "Please clear history or use a model with a larger context window.\n",
            "Context window exceeded.",
        )
    if code == 429:
        return (
            "\n\n[Rate Limit Error]\nToo many requests or insufficient quota. "
            "Please try again later.\n",
            "Rate limit hit.",
        )
    if code == 401:
        return f"\n\n[API Request Error: HTTP 401]\n{msg}\n", "Authentication Error."
    if code == 403:
        return f"\n\n[API Request Error: HTTP 403]\n{msg}\n", "Permission Denied Error."
    if code == 404:
        return f"\n\n[API Request Error: HTTP 404]\n{msg}\n", "Not Found Error."
    if code == 400:
        if _is_gemini_content_filter(msg):
            return (
                "\n\n[Content Filter Error]\nGemini blocked or rejected the input due to safety policies. "
                "Try rephrasing or reducing sensitive excerpts.\n",
                "Content safety filter rejected input.",
            )
        return f"\n\n[API Request Error: HTTP 400]\n{msg}\n", "Bad Request Error."
    if code is not None and code >= 400:
        return f"\n\n[API Request Error: HTTP {code}]\n{msg}\n", f"API Error ({code})."
    return None, None


def _make_httpx_client(timeout_seconds: float) -> httpx.Client:
    timeout = httpx.Timeout(timeout_seconds, connect=min(15.0, float(timeout_seconds)))
    return httpx.Client(timeout=timeout, **httpx_proxy_kwargs())


def _build_client(
    api_key: str,
    base_url: str = "",
    timeout_seconds: float = 60.0,
    api_version: str = "v1beta",
    httpx_client: Optional[httpx.Client] = None,
) -> Tuple[genai.Client, Optional[httpx.Client], bool]:
    """Create a ``genai.Client`` honoring app proxy & custom root endpoint."""
    owned_client = httpx_client is None
    hc = httpx_client or _make_httpx_client(timeout_seconds)
    root = normalize_gemini_base_url(base_url)
    http_opts_kwargs: Dict[str, Any] = {
        "api_version": api_version,
        "httpx_client": hc,
        "timeout": int(max(1.0, float(timeout_seconds)) * 1000),
    }
    if root and root.rstrip("/") != _DEFAULT_GEMINI_API_ROOT:
        http_opts_kwargs["base_url"] = root
    client = genai.Client(api_key=api_key, http_options=types.HttpOptions(**http_opts_kwargs))
    return client, (hc if owned_client else None), owned_client


# --------------------------------------------------------------------------- #
#  Public Network Helpers for Settings / Capability Probe
# --------------------------------------------------------------------------- #
def list_models(api_key: str, base_url: str = "", timeout: float = 12.0) -> List[str]:
    """Fetch Gemini model IDs via ``google-genai`` ``client.models.list()``."""
    client, hc, owned = _build_client(api_key=api_key, base_url=base_url, timeout_seconds=timeout)
    try:
        names: List[str] = []
        for model in client.models.list():
            m_name = str(getattr(model, "name", "") or "").strip()
            if m_name:
                names.append(m_name)
        return sorted(set(names))
    finally:
        if owned and hc is not None:
            try:
                hc.close()
            except Exception:
                pass


def probe_limits(api_key: str, model_name: str, base_url: str = "", timeout: float = 8.0) -> Dict[str, int]:
    """Probe native Gemini metadata for ``context_window`` and ``max_output_tokens``."""
    bare = normalize_gemini_model_name(model_name)
    if not api_key or not bare:
        return {}
    client, hc, owned = _build_client(api_key=api_key, base_url=base_url, timeout_seconds=timeout)
    try:
        info = client.models.get(model=bare)
        limits: Dict[str, int] = {}
        ctx = int(getattr(info, "input_token_limit", 0) or 0)
        out = int(getattr(info, "output_token_limit", 0) or 0)
        if ctx > 0:
            limits["context_window"] = ctx
        if out > 0:
            limits["max_output_tokens"] = out
        return limits
    except Exception as exc:
        logger.debug("Gemini native model limit probe failed for %s: %s", bare, exc)
        return {}
    finally:
        if owned and hc is not None:
            try:
                hc.close()
            except Exception:
                pass


def test_connection(
    api_key: str,
    model_name: str,
    base_url: str = "",
    generation_params: Optional[Dict[str, Any]] = None,
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """Run a quick native connectivity test matching ``TestApiTask``'s output shape."""
    bare = normalize_gemini_model_name(model_name)
    if not bare:
        return {"success": False, "msg": "Model name is empty."}
    client, hc, owned = _build_client(api_key=api_key, base_url=base_url, timeout_seconds=timeout)
    try:
        params = sanitize_generation_params(generation_params, include_gemini=True)
        cfg_kwargs: Dict[str, Any] = {"max_output_tokens": 32}
        if "temperature" in params:
            cfg_kwargs["temperature"] = params["temperature"]
        if _supports_thinking_config(bare):
            # Keep connectivity test fast and make sure 32 tokens aren't eaten by thoughts.
            if "2.5" in bare.lower():
                cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
        response = client.models.generate_content(
            model=bare,
            contents="Hello. Please reply with exactly one word: 'OK'.",
            config=types.GenerateContentConfig(**cfg_kwargs),
        )
        text = _extract_text_from_response(response)[0] or "[Empty Response]"
        return {
            "success": True,
            "msg": f"Connection excellent!\nModel replied: '{text.strip()}'",
        }
    except Exception as exc:
        code = _extract_status_code(exc) or 0
        kind = "unknown"
        if code == 401:
            kind = "unauthorized"
        elif code == 403:
            kind = "forbidden"
        elif code in (502, 503, 504):
            kind = "bad_gateway"
        return {
            "success": False,
            "msg": str(exc),
            "failure": {
                "kind": kind,
                "status": code,
                "endpoint": normalize_gemini_base_url(base_url),
                "detail": str(exc)[:600],
            },
        }
    finally:
        if owned and hc is not None:
            try:
                hc.close()
            except Exception:
                pass


# --------------------------------------------------------------------------- #
#  Message / Tool / Config Conversion Helpers
# --------------------------------------------------------------------------- #
def _supports_thinking_config(bare_model: str) -> bool:
    low = str(bare_model or "").lower()
    if not low:
        return False
    if any(low.startswith(p) for p in ("imagen-", "veo-", "embedding-", "text-embedding", "aqa", "gemma-")):
        return False
    if "nano-banana" in low or low.endswith("-image") or "image-generation" in low:
        return False
    if low.startswith("gemini-1.") or (low.startswith("gemini-2.0") and "thinking" not in low):
        return False
    return True


def _needs_thought_signature_fallback(bare_model: str) -> bool:
    low = str(bare_model or "").lower()
    return any(tok in low for tok in ("gemini-3", "gemini-4", "gemini-2.5", "thinking"))


def _decode_data_url_bytes(url: str) -> Optional[Tuple[bytes, str]]:
    if not isinstance(url, str) or not url.startswith("data:"):
        return None
    header, sep, body = url.partition(",")
    if not sep:
        return None
    meta = header[5:]
    mime = meta.split(";", 1)[0].strip() or "image/png"
    is_b64 = ";base64" in meta.lower()
    try:
        raw = base64.b64decode(body) if is_b64 else body.encode("utf-8")
        return raw, mime
    except Exception:
        return None


def _part_from_image_url(url: str) -> Optional[types.Part]:
    url = str(url or "").strip()
    if not url:
        return None
    decoded = _decode_data_url_bytes(url)
    if decoded is not None:
        raw, mime = decoded
        return types.Part.from_bytes(data=raw, mime_type=mime)
    if url.startswith("file://"):
        local = url[7:]
        if os.name == "nt" and local.startswith("/") and len(local) > 2 and local[2] == ":":
            local = local[1:]
        if os.path.isfile(local):
            with open(local, "rb") as fh:
                data = fh.read()
            ext = os.path.splitext(local)[1].lower()
            mime = {
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".webp": "image/webp",
                ".gif": "image/gif",
            }.get(ext, "image/png")
            return types.Part.from_bytes(data=data, mime_type=mime)
    if url.startswith(("http://", "https://", "gs://")):
        return types.Part.from_uri(file_uri=url, mime_type="image/jpeg")
    return None


def _parse_tool_arguments(raw_args: Any) -> Dict[str, Any]:
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str):
        try:
            parsed = json.loads(raw_args)
            if isinstance(parsed, dict):
                return parsed
        except (json.JSONDecodeError, ValueError):
            pass
    return {}


def _coerce_tool_response_dict(content: Any) -> Dict[str, Any]:
    if isinstance(content, dict):
        return content
    text = "" if content is None else str(content)
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
        return {"result": parsed}
    except (json.JSONDecodeError, ValueError):
        return {"result": text}


def _messages_to_gemini_payload(
    messages: List[Dict[str, Any]],
    bare_model: str,
    *,
    tool_budget: int = 12000,
    context_trimmer=None,
) -> Tuple[Optional[str], List[types.Content]]:
    """Convert OpenAI-format chat messages into ``(system_instruction, contents)``.

    Assistant turns produced by the native adapter are replayed with their
    original, ordered Gemini parts (see ``_gemini_model_parts``), because
    thought signatures are validated per part position. Turns without stored
    parts (non-Gemini providers, migrated history) fall back to rebuilding text
    and function calls from the OpenAI-shaped message. Consecutive tool
    responses are coalesced into a single ``role='user'`` Content turn.
    """
    system_parts: List[str] = []
    contents: List[types.Content] = []
    call_id_to_name: Dict[str, str] = {}
    require_sig_fallback = _needs_thought_signature_fallback(bare_model)

    def _append_content(role: str, parts: List[types.Part]) -> None:
        if not parts:
            return
        if contents and contents[-1].role == role:
            contents[-1].parts.extend(parts)
        else:
            contents.append(types.Content(role=role, parts=parts))

    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "user").lower()
        raw_content = msg.get("content", "")

        if role == "system":
            text = str(raw_content or "")
            if context_trimmer is not None:
                text = context_trimmer(text)
            if text.strip():
                system_parts.append(text)
            continue

        if role == "tool":
            tc_id = str(msg.get("tool_call_id") or "")
            fn_name = str(msg.get("name") or call_id_to_name.get(tc_id) or "tool")
            text = "" if raw_content is None else str(raw_content)
            text = text[:tool_budget]
            part_kwargs: Dict[str, Any] = {
                "function_response": types.FunctionResponse(
                    name=fn_name,
                    response=_coerce_tool_response_dict(text),
                    id=tc_id or None,
                )
            }
            _append_content("user", [types.Part(**part_kwargs)])
            continue

        if role == "assistant":
            # Native Gemini turns carry their original part list: replay it in
            # order so thought signatures stay attached to the exact parts the
            # API emitted (reordering breaks Gemini 3 validation).
            raw_parts = msg.get("_gemini_model_parts") or []
            if raw_parts:
                parts: List[types.Part] = []
                replayed_ids = set()
                for raw in raw_parts:
                    if not isinstance(raw, dict) or raw.get("thought"):
                        continue
                    try:
                        part = types.Part.model_validate(raw)
                    except Exception:
                        continue
                    fc = getattr(part, "function_call", None)
                    if fc is not None:
                        tc_id = str(getattr(fc, "id", None) or "")
                        if tc_id:
                            replayed_ids.add(tc_id)
                            call_id_to_name[tc_id] = str(getattr(fc, "name", None) or "unknown")
                    parts.append(part)
                # The runtime also executes text-form tool calls parsed from the
                # answer body; those have no Gemini part. Append them with the
                # documented fallback signature so their responses stay paired,
                # while the API-originated parts keep their original order.
                for tc in (msg.get("tool_calls") or []):
                    if not isinstance(tc, dict):
                        continue
                    tc_id = str(tc.get("id") or "")
                    if tc_id and tc_id in replayed_ids:
                        continue
                    fn = tc.get("function") or {}
                    fn_name = str(fn.get("name") or "unknown")
                    if tc_id:
                        call_id_to_name[tc_id] = fn_name
                    parts.append(types.Part(
                        function_call=types.FunctionCall(
                            name=fn_name,
                            args=_parse_tool_arguments(fn.get("arguments")),
                            id=tc_id or None,
                        ),
                        thought_signature=_DUMMY_THOUGHT_SIGNATURE,
                    ))
                _append_content("model", parts)
                continue

            legacy_server_parts: List[types.Part] = []
            for sp in (msg.get("_gemini_server_parts") or []):
                if isinstance(sp, dict):
                    try:
                        legacy_server_parts.append(types.Part.model_validate(sp))
                    except Exception:
                        pass
            parts: List[types.Part] = []

            text = "" if raw_content is None else str(raw_content)
            text = strip_think_blocks(text)
            text = re.sub(r"\[Status:\s*Executing\][^\n]*", "", text, flags=re.IGNORECASE).strip()
            turn_sig_b64 = msg.get("_gemini_thought_signature")
            if text:
                p_kwargs: Dict[str, Any] = {"text": text}
                if turn_sig_b64 and not msg.get("tool_calls"):
                    try:
                        p_kwargs["thought_signature"] = base64.b64decode(turn_sig_b64)
                    except Exception:
                        pass
                parts.append(types.Part(**p_kwargs))

            tool_calls = msg.get("tool_calls") or []
            for idx, tc in enumerate(tool_calls):
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") or {}
                fn_name = str(fn.get("name") or "unknown")
                tc_id = str(tc.get("id") or "")
                if tc_id:
                    call_id_to_name[tc_id] = fn_name
                fc = types.FunctionCall(
                    name=fn_name,
                    args=_parse_tool_arguments(fn.get("arguments")),
                    id=tc_id or None,
                )
                sig_bytes: Optional[bytes] = None
                sig_b64 = tc.get("thought_signature") or (tc.get("provider_specific_fields") or {}).get("thought_signature")
                if sig_b64:
                    try:
                        sig_bytes = base64.b64decode(sig_b64) if isinstance(sig_b64, str) else bytes(sig_b64)
                    except Exception:
                        sig_bytes = None
                elif idx == 0 and require_sig_fallback:
                    # Migrated history from a non-Gemini model (or saved session without sig)
                    sig_bytes = _DUMMY_THOUGHT_SIGNATURE

                fc_part_kwargs: Dict[str, Any] = {"function_call": fc}
                if sig_bytes is not None:
                    fc_part_kwargs["thought_signature"] = sig_bytes
                parts.append(types.Part(**fc_part_kwargs))

            # Legacy turns lack the original part order; append the cached
            # server-side parts after the function calls (the order Gemini
            # accepts when the exact order is unknown).
            parts.extend(legacy_server_parts)

            _append_content("model", parts)
            continue

        # role == "user" (or anything else treated as user)
        user_parts: List[types.Part] = []
        if isinstance(raw_content, list):
            for item in raw_content:
                if isinstance(item, str):
                    if item:
                        user_parts.append(types.Part.from_text(text=item))
                elif isinstance(item, dict):
                    itype = item.get("type")
                    if itype == "text":
                        txt = str(item.get("text") or "")
                        if txt:
                            user_parts.append(types.Part.from_text(text=txt))
                    elif itype == "image_url":
                        img_obj = item.get("image_url")
                        url = img_obj.get("url", "") if isinstance(img_obj, dict) else str(img_obj or "")
                        part = _part_from_image_url(url)
                        if part is not None:
                            user_parts.append(part)
        else:
            txt = "" if raw_content is None else str(raw_content)
            if txt:
                user_parts.append(types.Part.from_text(text=txt))
        _append_content("user", user_parts)

    if not contents:
        contents.append(types.Content(role="user", parts=[types.Part.from_text(text="Hello.")]))

    system_instruction = "\n\n".join(system_parts) if system_parts else None
    return system_instruction, contents


def _openai_tools_to_gemini(tools: Optional[List[Dict[str, Any]]]) -> List[types.FunctionDeclaration]:
    decls: List[types.FunctionDeclaration] = []
    for item in tools or []:
        if not isinstance(item, dict):
            continue
        fn = item.get("function") if item.get("type") == "function" or "function" in item else item
        if not isinstance(fn, dict):
            continue
        name = str(fn.get("name") or "").strip()
        if not name:
            continue
        desc = str(fn.get("description") or "").strip()
        params = fn.get("parameters")
        if not isinstance(params, dict) or not params:
            params = {"type": "object", "properties": {}}
        decls.append(
            types.FunctionDeclaration(
                name=name,
                description=desc,
                parameters_json_schema=params,
            )
        )
    return decls


def _tool_choice_to_gemini(tool_choice: Any) -> Optional[types.ToolConfig]:
    if not tool_choice:
        return None
    if isinstance(tool_choice, str):
        low = tool_choice.strip().lower()
        mode_map = {
            "auto": types.FunctionCallingConfigMode.AUTO,
            "none": types.FunctionCallingConfigMode.NONE,
            "required": types.FunctionCallingConfigMode.ANY,
            "any": types.FunctionCallingConfigMode.ANY,
        }
        mode = mode_map.get(low)
        if mode is not None:
            return types.ToolConfig(
                function_calling_config=types.FunctionCallingConfig(mode=mode)
            )
    elif isinstance(tool_choice, dict):
        fn_name = str(((tool_choice.get("function") or {}).get("name")) or "").strip()
        if fn_name:
            return types.ToolConfig(
                function_calling_config=types.FunctionCallingConfig(
                    mode=types.FunctionCallingConfigMode.ANY,
                    allowed_function_names=[fn_name],
                )
            )
    return None


def _extract_text_from_response(
    response: Any,
) -> Tuple[str, str, List[Dict[str, Any]], Optional[str], List[Dict[str, Any]]]:
    """Extract ``(text, reasoning, tool_calls, turn_sig_b64, model_parts)``.

    ``model_parts`` is the ordered, JSON-ready list of the model turn's parts
    (thought parts excluded). Gemini 3 validates thought signatures positionally:
    a turn that mixes server-side tool invocations (Google Search) with regular
    function calls is rejected with HTTP 400 when the parts are reordered, even
    if every signature is still present. The caller therefore has to replay this
    list verbatim instead of rebuilding the turn from ``tool_calls``.
    """
    text_parts: List[str] = []
    thought_parts: List[str] = []
    tool_calls: List[Dict[str, Any]] = []
    turn_sig_b64: Optional[str] = None
    model_parts: List[Dict[str, Any]] = []

    candidates = getattr(response, "candidates", None) or []
    parts = []
    if candidates:
        content = getattr(candidates[0], "content", None)
        parts = getattr(content, "parts", None) or []

    for part in parts:
        sig = getattr(part, "thought_signature", None)
        sig_b64: Optional[str] = None
        if sig:
            sig_b64 = (
                sig if isinstance(sig, str) else base64.b64encode(bytes(sig)).decode("ascii")
            )
            turn_sig_b64 = sig_b64

        p_text = getattr(part, "text", None)
        if p_text:
            if getattr(part, "thought", False):
                thought_parts.append(p_text)
            else:
                text_parts.append(p_text)

        fc = getattr(part, "function_call", None)
        tc_id = ""
        if fc is not None:
            tc_id = str(getattr(fc, "id", None) or f"call_{uuid.uuid4().hex[:8]}")
            fc_name = str(getattr(fc, "name", None) or "unknown")
            fc_args = getattr(fc, "args", None) or {}
            tc_dict: Dict[str, Any] = {
                "id": tc_id,
                "type": "function",
                "function": {
                    "name": fc_name,
                    "arguments": json.dumps(fc_args, ensure_ascii=False),
                },
            }
            if sig_b64:
                tc_dict["thought_signature"] = sig_b64
            tool_calls.append(tc_dict)

        # Thought text is not replayed (it would re-inflate every subsequent
        # request); signatures live on the call/text parts that stay.
        if getattr(part, "thought", False):
            continue
        try:
            dumped = part.model_dump(mode="json", exclude_none=True)
        except Exception:
            continue
        if fc is not None and dumped.get("function_call") is not None:
            # Keep the id used by the matching tool message, even when the
            # provider omitted it and we generated one.
            dumped["function_call"]["id"] = tc_id
        model_parts.append(dumped)

    return "".join(text_parts), "".join(thought_parts), tool_calls, turn_sig_b64, model_parts


def _extract_usage_dict(response: Any) -> Optional[Dict[str, int]]:
    um = getattr(response, "usage_metadata", None)
    if um is None:
        return None
    try:
        prompt_t = int(getattr(um, "prompt_token_count", 0) or 0)
        cand_t = int(getattr(um, "candidates_token_count", 0) or 0)
        thought_t = int(getattr(um, "thoughts_token_count", 0) or 0)
        total_t = int(getattr(um, "total_token_count", 0) or 0)
        completion_t = cand_t + thought_t
        if completion_t <= 0 and total_t > prompt_t:
            completion_t = total_t - prompt_t
        if total_t <= 0:
            total_t = prompt_t + completion_t
        return {
            "prompt_tokens": prompt_t,
            "completion_tokens": completion_t,
            "total_tokens": total_t,
        }
    except (TypeError, ValueError):
        return None


def _save_media_bytes(raw: bytes, directory: str, prefix: str, ext: str) -> str:
    os.makedirs(directory, exist_ok=True)
    file_name = f"{prefix}_{hashlib.md5(raw).hexdigest()[:12]}.{ext.lstrip('.')}"
    local_path = os.path.join(directory, file_name)
    if not os.path.exists(local_path):
        with open(local_path, "wb") as fh:
            fh.write(raw)
    uri_path = local_path.replace("\\", "/")
    return f"file:///{uri_path}" if not uri_path.startswith("/") else f"file://{uri_path}"


def _ext_for_mime(mime: str, default: str = "png") -> str:
    low = str(mime or "").lower()
    if "jpeg" in low or "jpg" in low:
        return "jpg"
    if "webp" in low:
        return "webp"
    if "mp4" in low:
        return "mp4"
    if "webm" in low:
        return "webm"
    return default


# --------------------------------------------------------------------------- #
#  GeminiNativeAdapter
# --------------------------------------------------------------------------- #
class GeminiNativeAdapter:
    """Native Google Gemini execution engine using ``google-genai``."""

    def __init__(
        self,
        *,
        config_data: Dict[str, Any],
        api_key: str,
        base_url: str,
        model_name: str,
        provider_id: str = "gemini",
        timeout: float = 60.0,
        missing_api_key: bool = False,
    ):
        self.logger = logger
        self.config_data = dict(config_data or {})
        self.api_key = str(api_key or "")
        self.base_url = str(base_url or "")
        self.model_name = str(model_name or "")
        self.bare_model = normalize_gemini_model_name(self.model_name)
        self.provider_id = str(provider_id or "gemini")
        self.custom_timeout = float(timeout or 60.0)
        self._missing_api_key = bool(missing_api_key)
        self._is_cancelled = False
        self._cancel_lock = threading.Lock()
        self._active_http_client: Optional[httpx.Client] = None
        self._context_char_budget_cache: Optional[int] = None

    def cancel(self) -> None:
        self._is_cancelled = True
        with self._cancel_lock:
            hc = self._active_http_client
            self._active_http_client = None
        if hc is not None:
            try:
                hc.close()
            except Exception:
                pass

    def reset(self) -> None:
        self._is_cancelled = False

    def _register_http_client(self, hc: Optional[httpx.Client]) -> None:
        with self._cancel_lock:
            self._active_http_client = hc

    def _close_http_client(self, hc: Optional[httpx.Client]) -> None:
        with self._cancel_lock:
            if self._active_http_client is hc:
                self._active_http_client = None
        if hc is not None:
            try:
                hc.close()
            except Exception:
                pass

    def _endpoint_for_log(self) -> str:
        return normalize_gemini_base_url(self.base_url)

    def _effective_gen_params(self) -> Dict[str, Any]:
        return sanitize_generation_params(
            self.config_data.get("generation_params"),
            include_gemini=True,
        )

    def _context_char_budget(self) -> int:
        if self._context_char_budget_cache is not None:
            return self._context_char_budget_cache
        try:
            from src.core.token_estimator import derive_context_budgets, resolve_context_window

            declared = self.config_data.get("context_window")
            window = resolve_context_window(self.model_name, self.base_url, declared)
            budgets = derive_context_budgets(window)
            value = max(14_000, int(budgets["kb_token_budget"] * 4.0))
            value = min(value, max(14_000, int(window * 0.50 * 4.0)))
        except Exception:
            value = 48_000
        self._context_char_budget_cache = value
        return value

    def _tool_message_char_budget(self) -> int:
        try:
            from src.core.token_estimator import derive_context_budgets, resolve_context_window

            window = resolve_context_window(self.model_name, self.base_url)
            return max(6_000, int(derive_context_budgets(window)["tool_result_chars"]))
        except Exception:
            return 12_000

    def _trim_context_block(self, text: str) -> str:
        marker = "### CONTEXT:"
        idx = text.find(marker)
        if idx < 0:
            return text
        limit = self._context_char_budget()
        body_start = idx + len(marker)
        if len(text) - body_start <= limit:
            return text
        return (
            text[:body_start]
            + "\n"
            + text[body_start : body_start + limit]
            + "\n...[context truncated by client to fit provider limits]"
        )

    # ------------------------------------------------------------------ #
    #  GenerateContentConfig Construction & Error Adaptation
    # ------------------------------------------------------------------ #
    def _build_thinking_config(
        self,
        params: Dict[str, Any],
        *,
        is_translation: bool = False,
        disable_thinking: bool = False,
    ) -> Optional[types.ThinkingConfig]:
        if disable_thinking or not _supports_thinking_config(self.bare_model):
            return None
        rejected = unsupported_params(self.base_url, self.model_name)
        if "thinking_config" in rejected:
            return None

        if is_translation:
            if "2.5" in self.bare_model.lower():
                return types.ThinkingConfig(thinking_budget=0, include_thoughts=False)
            return types.ThinkingConfig(include_thoughts=False)

        inc_str = str(params.get("include_thoughts") or "").strip().lower()
        t_budget = params.get("thinking_budget")
        t_level = str(params.get("thinking_level") or "").strip().lower()

        tc_kwargs: Dict[str, Any] = {}
        if inc_str == "false":
            tc_kwargs["include_thoughts"] = False
        elif inc_str == "true":
            tc_kwargs["include_thoughts"] = True
        else:
            # Auto: show thoughts unless budget was explicitly zeroed
            tc_kwargs["include_thoughts"] = (t_budget != 0)

        if t_budget is not None:
            tc_kwargs["thinking_budget"] = int(t_budget)
        else:
            effective_level = "medium" if not t_level else t_level
            if effective_level != "auto":
                if "2.5" in self.bare_model.lower():
                    level_to_budget = {
                        "minimal": 1024,
                        "low": 2048,
                        "medium": 8192,
                        "high": 24576,
                        "xhigh": 32768,
                    }
                    tc_kwargs["thinking_budget"] = level_to_budget.get(effective_level, 8192)
                else:
                    enum_key = effective_level.upper()
                    lvl = getattr(types.ThinkingLevel, enum_key, None)
                    if lvl is not None:
                        tc_kwargs["thinking_level"] = lvl

        return types.ThinkingConfig(**tc_kwargs) if tc_kwargs else None

    def _build_generate_config(
        self,
        *,
        system_instruction: Optional[str],
        payload: Dict[str, Any],
        is_translation: bool = False,
        disable_thinking: bool = False,
        disable_search: bool = False,
        disable_server_side_invocations: bool = False,
    ) -> types.GenerateContentConfig:
        params = self._effective_gen_params()
        rejected = unsupported_params(self.base_url, self.model_name)
        cfg: Dict[str, Any] = {}

        if system_instruction:
            cfg["system_instruction"] = system_instruction

        temp = payload.get("temperature", params.get("temperature"))
        if temp is not None and "temperature" not in rejected:
            cfg["temperature"] = float(temp)

        top_p = payload.get("top_p", params.get("top_p"))
        if top_p is not None and "top_p" not in rejected:
            cfg["top_p"] = float(top_p)

        top_k = payload.get("top_k", params.get("top_k"))
        if top_k is not None and "top_k" not in rejected:
            cfg["top_k"] = int(top_k)

        max_out = (
            payload.get("max_output_tokens")
            or payload.get("max_tokens")
            or payload.get("max_completion_tokens")
            or self.config_data.get("max_output_tokens")
        )
        if max_out:
            try:
                max_out_int = int(max_out)
                cap = cached_max_output_tokens(self.base_url, self.model_name)
                if cap and max_out_int > cap:
                    max_out_int = cap
                if max_out_int > 0:
                    cfg["max_output_tokens"] = max_out_int
            except (TypeError, ValueError):
                pass

        m_res = str(payload.get("media_resolution") or params.get("media_resolution") or "").strip().lower()
        if m_res and "media_resolution" not in rejected:
            res_map = {
                "low": types.MediaResolution.MEDIA_RESOLUTION_LOW,
                "medium": types.MediaResolution.MEDIA_RESOLUTION_MEDIUM,
                "high": types.MediaResolution.MEDIA_RESOLUTION_HIGH,
            }
            if m_res in res_map:
                cfg["media_resolution"] = res_map[m_res]

        thinking_cfg = self._build_thinking_config(
            params, is_translation=is_translation, disable_thinking=disable_thinking
        )
        if thinking_cfg is not None:
            cfg["thinking_config"] = thinking_cfg

        tools_list: List[types.Tool] = []
        fn_decls = _openai_tools_to_gemini(payload.get("tools")) if not is_translation else []
        use_search = (
            not is_translation
            and not disable_search
            and bool(params.get("google_search_grounding", False))
        )
        if fn_decls:
            tools_list.append(types.Tool(function_declarations=fn_decls))
            # AgentRuntime executes tool calls itself; disable SDK AFC to avoid noisy warnings.
            cfg["automatic_function_calling"] = types.AutomaticFunctionCallingConfig(disable=True)
        if use_search:
            tools_list.append(types.Tool(google_search=types.GoogleSearch()))

        tc_cfg = _tool_choice_to_gemini(payload.get("tool_choice")) if fn_decls else None
        if fn_decls and use_search and not disable_server_side_invocations:
            if tc_cfg is None:
                tc_cfg = types.ToolConfig(include_server_side_tool_invocations=True)
            else:
                tc_cfg.include_server_side_tool_invocations = True
        if tc_cfg is not None:
            cfg["tool_config"] = tc_cfg

        if tools_list:
            cfg["tools"] = tools_list

        return types.GenerateContentConfig(**cfg)

    def _call_with_adaptation(
        self,
        *,
        client: genai.Client,
        contents: List[types.Content],
        system_instruction: Optional[str],
        payload: Dict[str, Any],
        is_translation: bool,
        stream: bool,
    ):
        """Invoke Gemini ``generate_content`` / ``generate_content_stream`` with parameter adaptation."""
        disable_thinking = False
        disable_search = False
        disable_server_side_invocations = False
        working_payload = dict(payload)

        for attempt in range(4):
            cfg = self._build_generate_config(
                system_instruction=system_instruction,
                payload=working_payload,
                is_translation=is_translation,
                disable_thinking=disable_thinking,
                disable_search=disable_search,
                disable_server_side_invocations=disable_server_side_invocations,
            )
            try:
                if stream:
                    # generate_content_stream returns a lazy generator; pull the first
                    # chunk inside the try block so preflight HTTP 400 / overflow errors
                    # are caught and retried just like non-streaming calls.
                    raw_stream = client.models.generate_content_stream(
                        model=self.bare_model,
                        contents=contents,
                        config=cfg,
                    )
                    it = iter(raw_stream)
                    first = next(it, _STREAM_EMPTY)

                    def _chained_stream():
                        if first is not _STREAM_EMPTY:
                            yield first
                        yield from it

                    return _chained_stream()
                return client.models.generate_content(
                    model=self.bare_model,
                    contents=contents,
                    config=cfg,
                )
            except Exception as exc:
                msg = _raw_gemini_error_text(exc).lower()
                if _is_gemini_context_overflow(msg):
                    from src.core.llm_impl import detect_context_limit

                    lim = detect_context_limit(msg)
                    if lim:
                        record_context_window(self.base_url, self.model_name, lim)
                    raise
                if attempt >= 3:
                    raise
                has_thinking = getattr(cfg, "thinking_config", None) is not None
                has_search = any(
                    getattr(t, "google_search", None) is not None
                    for t in (getattr(cfg, "tools", None) or [])
                )
                has_server_side_inv = (
                    getattr(getattr(cfg, "tool_config", None), "include_server_side_tool_invocations", None)
                    is True
                )
                retried = False
                if (not disable_thinking) and has_thinking and any(
                    tok in msg for tok in ("thinking", "thinking_budget", "thinking_level", "include_thoughts")
                ):
                    disable_thinking = True
                    if "thinking is not supported" in msg or "thinkingconfig" in msg:
                        record_unsupported_param(self.base_url, self.model_name, "thinking_config")
                    self.logger.warning("[%s] Gemini rejected thinking config; retrying without it.", self.bare_model)
                    retried = True
                elif (not disable_search) and has_search and any(
                    tok in msg
                    for tok in (
                        "google_search",
                        "google search",
                        "search grounding",
                        "function calling",
                        "search tool",
                        "tool use with",
                        "include_server_side_tool_invocations",
                        "server_side_tool",
                        "server side tool",
                        "built-in tool",
                        "built_in_tool",
                        "built-in tools",
                    )
                ):
                    disable_search = True
                    disable_server_side_invocations = True
                    self.logger.warning("[%s] Google Search Grounding incompatible with tools; retrying without Search.", self.bare_model)
                    retried = True
                elif (not disable_server_side_invocations) and has_server_side_inv and any(
                    tok in msg
                    for tok in (
                        "include_server_side_tool_invocations",
                        "server_side_tool",
                        "server side tool",
                        "built-in tool",
                        "built_in_tool",
                        "built-in tools",
                    )
                ):
                    disable_server_side_invocations = True
                    disable_search = True
                    self.logger.warning("[%s] Server-side tool invocations rejected; retrying without Google Search.", self.bare_model)
                    retried = True
                elif "top_k" in msg and ("unsupported" in msg or "not supported" in msg or "invalid" in msg):
                    working_payload.pop("top_k", None)
                    record_unsupported_param(self.base_url, self.model_name, "top_k")
                    retried = True
                elif "media_resolution" in msg and ("unsupported" in msg or "not supported" in msg or "invalid" in msg):
                    working_payload.pop("media_resolution", None)
                    record_unsupported_param(self.base_url, self.model_name, "media_resolution")
                    retried = True
                if not retried:
                    raise

    # ------------------------------------------------------------------ #
    #  Chat & Streaming Contracts
    # ------------------------------------------------------------------ #
    def chat(self, messages: List[Dict], is_translation: bool = False, **kwargs) -> Dict[str, Any]:
        if self._missing_api_key:
            raise ValueError("API Key is missing. Please configure your API key in the settings before proceeding.")

        payload = dict(kwargs)
        if is_translation:
            for k in ("tools", "tool_choice", "response_format", "image_generation"):
                payload.pop(k, None)

        system_instruction, contents = _messages_to_gemini_payload(
            messages,
            self.bare_model,
            tool_budget=self._tool_message_char_budget(),
            context_trimmer=self._trim_context_block,
        )
        t0 = time.perf_counter()
        hc = _make_httpx_client(self.custom_timeout)
        self._register_http_client(hc)
        try:
            client, _, _ = _build_client(
                api_key=self.api_key,
                base_url=self.base_url,
                timeout_seconds=self.custom_timeout,
                httpx_client=hc,
            )
            response = self._call_with_adaptation(
                client=client,
                contents=contents,
                system_instruction=system_instruction,
                payload=payload,
                is_translation=is_translation,
                stream=False,
            )
            text, reasoning, tool_calls, turn_sig, model_parts = _extract_text_from_response(response)
            result: Dict[str, Any] = {
                "content": text or "",
                "reasoning_content": reasoning or "",
                "role": "assistant",
            }
            if tool_calls:
                result["tool_calls"] = tool_calls
            if turn_sig and not tool_calls:
                result["_gemini_thought_signature"] = turn_sig
            if model_parts:
                result["_gemini_model_parts"] = model_parts
            usage = _extract_usage_dict(response)
            if usage:
                result["_usage"] = usage
            elapsed = time.perf_counter() - t0
            self.logger.info(
                "[%s] gemini.chat finished in %.2fs (chars=%d%s)",
                self.bare_model,
                elapsed,
                len(result["content"]) + len(result["reasoning_content"]),
                f", tool_calls={len(tool_calls)}" if tool_calls else "",
            )
            return result
        except Exception as exc:
            self.logger.error("Gemini chat error.\n%s", _raw_gemini_error_text(exc, self._endpoint_for_log()), exc_info=True)
            raise
        finally:
            self._close_http_client(hc)

    def stream_chat(self, messages: List[Dict], is_translation: bool = False, **kwargs) -> Generator[str, None, None]:
        if self._missing_api_key:
            raise ValueError("API Key is missing. Please configure your API key in the settings before proceeding.")

        payload = dict(kwargs)
        payload.pop("stream", None)
        if is_translation:
            for k in ("tools", "tool_choice", "response_format", "image_generation"):
                payload.pop(k, None)

        system_instruction, contents = _messages_to_gemini_payload(
            messages,
            self.bare_model,
            tool_budget=self._tool_message_char_budget(),
            context_trimmer=self._trim_context_block,
        )

        splitter = ThinkStreamSplitter()
        emitted_think_open = False
        emitted = 0
        t0 = time.perf_counter()

        def _render(reasoning: str, content: str) -> List[str]:
            nonlocal emitted_think_open
            out: List[str] = []
            if reasoning:
                if not emitted_think_open:
                    out.append(THINK_OPEN_TAG + "\n")
                    emitted_think_open = True
                out.append(reasoning)
            if content:
                if emitted_think_open:
                    out.append("\n" + THINK_CLOSE_TAG + "\n\n")
                    emitted_think_open = False
                out.append(content)
            return out

        hc = _make_httpx_client(self.custom_timeout)
        self._register_http_client(hc)
        try:
            client, _, _ = _build_client(
                api_key=self.api_key,
                base_url=self.base_url,
                timeout_seconds=self.custom_timeout,
                httpx_client=hc,
            )
            stream_iter = self._call_with_adaptation(
                client=client,
                contents=contents,
                system_instruction=system_instruction,
                payload=payload,
                is_translation=is_translation,
                stream=True,
            )
            for chunk in stream_iter:
                if self._is_cancelled:
                    if emitted_think_open:
                        yield "\n" + THINK_CLOSE_TAG + "\n\n"
                        emitted_think_open = False
                    yield "\n\n[⛔ Generation halted by user.]"
                    break
                text, reasoning, _, _, _ = _extract_text_from_response(chunk)
                if not reasoning and not text:
                    continue
                for r_part, c_part in splitter.feed_chunk(reasoning or "", text or ""):
                    for piece in _render(r_part, c_part):
                        emitted += len(piece)
                        yield piece

            r_tail, c_tail = splitter.flush()
            for piece in _render(r_tail, c_tail):
                emitted += len(piece)
                yield piece
            if emitted_think_open:
                piece = "\n" + THINK_CLOSE_TAG + "\n"
                emitted += len(piece)
                yield piece
            self.logger.info("[%s] gemini.stream finished in %.2fs (chars=%d)", self.bare_model, time.perf_counter() - t0, emitted)
        except Exception as exc:
            text_err, label = map_gemini_error(exc, self._endpoint_for_log())
            if text_err is not None:
                self.logger.error("%s\n%s", label, _raw_gemini_error_text(exc, self._endpoint_for_log()))
                yield text_err + _error_appendix(exc, self._endpoint_for_log())
            elif self._is_cancelled or "closed" in str(exc).lower() or "cancel" in str(exc).lower():
                yield "\n\n[⛔ Generation halted by user.]"
            else:
                self.logger.error("Unexpected Gemini error.\n%s", _raw_gemini_error_text(exc, self._endpoint_for_log()), exc_info=True)
                yield f"\n\n[System Error: {type(exc).__name__}: {exc}]{_error_appendix(exc, self._endpoint_for_log())}\n"
        finally:
            self._close_http_client(hc)

    def stream_chat_events(self, messages: List[Dict], is_translation: bool = False, **kwargs) -> Generator[Dict[str, Any], None, None]:
        if self._missing_api_key:
            raise ValueError("API Key is missing. Please configure your API key in the settings before proceeding.")

        payload = dict(kwargs)
        payload.pop("stream", None)
        if is_translation:
            for k in ("tools", "tool_choice", "response_format", "image_generation"):
                payload.pop(k, None)

        system_instruction, contents = _messages_to_gemini_payload(
            messages,
            self.bare_model,
            tool_budget=self._tool_message_char_budget(),
            context_trimmer=self._trim_context_block,
        )

        content_parts: List[str] = []
        reasoning_parts: List[str] = []
        collected_calls: List[Dict[str, Any]] = []
        collected_model_parts: List[Dict[str, Any]] = []
        last_turn_sig: Optional[str] = None
        last_usage: Optional[Dict[str, int]] = None
        t0 = time.perf_counter()

        hc = _make_httpx_client(self.custom_timeout)
        self._register_http_client(hc)
        try:
            client, _, _ = _build_client(
                api_key=self.api_key,
                base_url=self.base_url,
                timeout_seconds=self.custom_timeout,
                httpx_client=hc,
            )
            stream_iter = self._call_with_adaptation(
                client=client,
                contents=contents,
                system_instruction=system_instruction,
                payload=payload,
                is_translation=is_translation,
                stream=True,
            )
            for chunk in stream_iter:
                if self._is_cancelled:
                    content_parts.append("\n\n[⛔ Generation halted by user.]")
                    break
                usage = _extract_usage_dict(chunk)
                if usage:
                    last_usage = usage
                text, reasoning, chunk_calls, chunk_sig, chunk_model_parts = _extract_text_from_response(chunk)
                if chunk_sig:
                    last_turn_sig = chunk_sig
                if chunk_model_parts:
                    collected_model_parts.extend(chunk_model_parts)
                if reasoning:
                    reasoning_parts.append(reasoning)
                    yield {"type": "reasoning", "text": reasoning}
                if text:
                    content_parts.append(text)
                    yield {"type": "text", "text": text}
                if chunk_calls:
                    collected_calls.extend(chunk_calls)
        except Exception as exc:
            text_err, label = map_gemini_error(exc, self._endpoint_for_log())
            if text_err is not None:
                self.logger.error("%s\n%s", label, _raw_gemini_error_text(exc, self._endpoint_for_log()))
                content_parts.append(text_err + _error_appendix(exc, self._endpoint_for_log()))
            elif self._is_cancelled or "closed" in str(exc).lower() or "cancel" in str(exc).lower():
                content_parts.append("\n\n[⛔ Generation halted by user.]")
            else:
                self.logger.error("Unexpected Gemini stream_events error.\n%s", _raw_gemini_error_text(exc, self._endpoint_for_log()), exc_info=True)
                content_parts.append(
                    f"\n\n[System Error: {type(exc).__name__}: {exc}]{_error_appendix(exc, self._endpoint_for_log())}\n"
                )
        finally:
            self._close_http_client(hc)

        final_resp: Dict[str, Any] = {
            "content": "".join(content_parts),
            "reasoning_content": "".join(reasoning_parts),
            "role": "assistant",
        }
        if collected_calls:
            final_resp["tool_calls"] = collected_calls
        elif last_turn_sig:
            final_resp["_gemini_thought_signature"] = last_turn_sig
        if collected_model_parts:
            final_resp["_gemini_model_parts"] = collected_model_parts
        if last_usage is not None:
            final_resp["_usage"] = last_usage

        self.logger.info(
            "[%s] gemini.stream_events finished in %.2fs (chars=%d%s)",
            self.bare_model,
            time.perf_counter() - t0,
            len(final_resp["content"]) + len(final_resp["reasoning_content"]),
            f", tool_calls={len(collected_calls)}" if collected_calls else "",
        )
        yield {"type": "final", "response": final_resp}

    # ------------------------------------------------------------------ #
    #  Image Generation (Gemini Nano Banana & Imagen)
    # ------------------------------------------------------------------ #
    def generate_image(self, prompt: str, **kwargs) -> str:
        if self._missing_api_key:
            raise ValueError("API Key is missing. Please configure your API key.")

        params = self._effective_gen_params()
        aspect_ratio = str(kwargs.get("aspect_ratio") or params.get("image_aspect_ratio") or "").strip()
        image_size = str(kwargs.get("image_size") or params.get("image_size") or "").strip().upper()
        bare = self.bare_model
        self.logger.info("Generating Gemini image (%s): %s...", bare, prompt[:50])

        hc = _make_httpx_client(max(self.custom_timeout, 120.0))
        self._register_http_client(hc)
        try:
            client, _, _ = _build_client(
                api_key=self.api_key,
                base_url=self.base_url,
                timeout_seconds=max(self.custom_timeout, 120.0),
                httpx_client=hc,
            )
            if bare.lower().startswith("imagen-"):
                img_cfg_kw: Dict[str, Any] = {"number_of_images": 1}
                if aspect_ratio:
                    img_cfg_kw["aspect_ratio"] = aspect_ratio
                if image_size:
                    img_cfg_kw["image_size"] = image_size
                res = client.models.generate_images(
                    model=bare,
                    prompt=prompt,
                    config=types.GenerateImagesConfig(**img_cfg_kw),
                )
                generated = getattr(res, "generated_images", None) or []
                for item in generated:
                    img = getattr(item, "image", None)
                    raw = getattr(img, "image_bytes", None) if img is not None else None
                    if raw:
                        mime = str(getattr(img, "mime_type", None) or "image/png")
                        return _save_media_bytes(
                            bytes(raw),
                            generated_image_dir(),
                            "scholar_navis_gen",
                            _ext_for_mime(mime, "png"),
                        )
                raise ValueError("Imagen returned no image bytes.")

            # Gemini native multimodal image generation (Nano Banana / Gemini 2.5+ image models)
            cfg_kw: Dict[str, Any] = {"response_modalities": ["IMAGE", "TEXT"]}
            img_cfg_kw = {}
            if aspect_ratio:
                img_cfg_kw["aspect_ratio"] = aspect_ratio
            if image_size:
                img_cfg_kw["image_size"] = image_size
            if img_cfg_kw:
                cfg_kw["image_config"] = types.ImageConfig(**img_cfg_kw)

            res = client.models.generate_content(
                model=bare,
                contents=prompt,
                config=types.GenerateContentConfig(**cfg_kw),
            )
            candidates = getattr(res, "candidates", None) or []
            refusal_texts: List[str] = []
            for cand in candidates:
                content = getattr(cand, "content", None)
                for part in (getattr(content, "parts", None) or []):
                    inline = getattr(part, "inline_data", None)
                    raw = getattr(inline, "data", None) if inline is not None else None
                    if raw:
                        if isinstance(raw, str):
                            raw = base64.b64decode(raw)
                        mime = str(getattr(inline, "mime_type", None) or "image/png")
                        return _save_media_bytes(
                            bytes(raw),
                            generated_image_dir(),
                            "scholar_navis_gen",
                            _ext_for_mime(mime, "png"),
                        )
                    p_txt = getattr(part, "text", None)
                    if p_txt and not getattr(part, "thought", False):
                        refusal_texts.append(p_txt)

            detail = " ".join(refusal_texts).strip()
            raise ValueError(
                f"Image generation returned no image data ({detail[:200] or 'empty response'})."
            )
        except Exception as exc:
            self.logger.error(
                "Gemini image generation failed.\n%s",
                _raw_gemini_error_text(exc, self._endpoint_for_log()),
                exc_info=True,
            )
            raise
        finally:
            self._close_http_client(hc)

    # ------------------------------------------------------------------ #
    #  Video Generation (Gemini Omni Interactions API & Veo)
    # ------------------------------------------------------------------ #
    def generate_video(self, prompt: str, seconds: int = 4, **kwargs) -> str:
        if self._missing_api_key:
            raise ValueError("API Key is missing. Please configure your API key.")

        params = self._effective_gen_params()
        aspect_ratio = str(kwargs.get("aspect_ratio") or params.get("video_aspect_ratio") or "").strip()
        resolution = str(kwargs.get("resolution") or params.get("video_resolution") or "").strip().lower()
        cfg_duration = params.get("video_duration")
        eff_seconds = int(kwargs.get("seconds") or seconds or cfg_duration or 4)
        if kwargs.get("seconds") is None and seconds == 4 and cfg_duration:
            eff_seconds = int(cfg_duration)

        bare = self.bare_model
        self.logger.info("Generating Gemini video (%s, %ds): %s...", bare, eff_seconds, prompt[:50])

        hc = _make_httpx_client(max(self.custom_timeout, 120.0))
        self._register_http_client(hc)
        try:
            client, _, _ = _build_client(
                api_key=self.api_key,
                base_url=self.base_url,
                timeout_seconds=max(self.custom_timeout, 120.0),
                httpx_client=hc,
            )
            if "omni" in bare.lower():
                return self._generate_video_interactions(
                    client, hc, bare, prompt, eff_seconds, aspect_ratio, resolution
                )
            return self._generate_video_veo(
                client, bare, prompt, eff_seconds, aspect_ratio, resolution
            )
        except Exception as exc:
            self.logger.error(
                "Gemini video generation failed.\n%s",
                _raw_gemini_error_text(exc, self._endpoint_for_log()),
                exc_info=True,
            )
            raise
        finally:
            self._close_http_client(hc)

    def _generate_video_interactions(
        self,
        client: genai.Client,
        hc: httpx.Client,
        model: str,
        prompt: str,
        seconds: int,
        aspect_ratio: str,
        resolution: str,
    ) -> str:
        video_fmt: Dict[str, Any] = {"type": "video"}
        if aspect_ratio in ("16:9", "9:16"):
            video_fmt["aspect_ratio"] = aspect_ratio
        if resolution in ("360p", "720p", "1080p", "4k"):
            video_fmt["resolution"] = resolution
        if seconds > 0:
            video_fmt["duration"] = f"{int(seconds)}s"

        interaction = client.interactions.create(
            model=model,
            input=prompt,
            background=True,
            response_format=video_fmt,
        )
        deadline = time.monotonic() + _VIDEO_TIMEOUT
        status = str(getattr(interaction, "status", "") or "").lower()
        inter_id = str(getattr(interaction, "id", "") or "")

        while status in ("in_progress", "queued", "requires_continuation", ""):
            if self._is_cancelled:
                raise InterruptedError("Video generation cancelled by user.")
            if time.monotonic() >= deadline:
                raise ValueError(
                    f"Gemini video interaction '{inter_id}' timed out after {int(_VIDEO_TIMEOUT)}s (status: {status})."
                )
            time.sleep(_VIDEO_POLL_INTERVAL)
            if not inter_id:
                break
            interaction = client.interactions.get(inter_id)
            status = str(getattr(interaction, "status", "") or "").lower()

        if status in ("failed", "cancelled", "budget_exceeded"):
            errors = getattr(interaction, "errors", None) or []
            raise ValueError(f"Gemini video interaction '{inter_id}' ended as '{status}': {errors}")

        video_block = getattr(interaction, "output_video", None)
        if video_block is None:
            for step in reversed(getattr(interaction, "steps", None) or []):
                for item in reversed(getattr(step, "content", None) or []):
                    if getattr(item, "type", None) == "video":
                        video_block = item
                        break
                if video_block is not None:
                    break

        if video_block is None:
            raise ValueError(f"Gemini interaction '{inter_id}' completed with no video output.")

        raw_data = getattr(video_block, "data", None)
        mime = str(getattr(video_block, "mime_type", None) or "video/mp4")
        video_bytes: Optional[bytes] = None
        if raw_data:
            if isinstance(raw_data, (bytes, bytearray)):
                video_bytes = bytes(raw_data)
            else:
                video_bytes = base64.b64decode(str(raw_data))
        else:
            uri = str(getattr(video_block, "uri", None) or "").strip()
            if uri:
                resp = hc.get(uri, headers={"x-goog-api-key": self.api_key}, follow_redirects=True)
                resp.raise_for_status()
                video_bytes = resp.content

        if not video_bytes:
            raise ValueError("Gemini interaction returned an empty video payload.")
        return _save_media_bytes(
            video_bytes,
            generated_video_dir(),
            "scholar_navis_vid",
            _ext_for_mime(mime, "mp4"),
        )

    def _generate_video_veo(
        self,
        client: genai.Client,
        model: str,
        prompt: str,
        seconds: int,
        aspect_ratio: str,
        resolution: str,
    ) -> str:
        cfg_kw: Dict[str, Any] = {"number_of_videos": 1}
        if seconds > 0:
            cfg_kw["duration_seconds"] = int(seconds)
        if aspect_ratio in ("16:9", "9:16"):
            cfg_kw["aspect_ratio"] = aspect_ratio
        if resolution:
            cfg_kw["resolution"] = resolution

        operation = client.models.generate_videos(
            model=model,
            prompt=prompt,
            config=types.GenerateVideosConfig(**cfg_kw),
        )
        deadline = time.monotonic() + _VIDEO_TIMEOUT
        while not getattr(operation, "done", False):
            if self._is_cancelled:
                raise InterruptedError("Video generation cancelled by user.")
            if time.monotonic() >= deadline:
                raise ValueError(
                    f"Veo video operation timed out after {int(_VIDEO_TIMEOUT)}s."
                )
            time.sleep(_VIDEO_POLL_INTERVAL)
            operation = client.operations.get(operation)

        op_error = getattr(operation, "error", None)
        if op_error:
            raise ValueError(f"Veo video generation error: {op_error}")

        resp = getattr(operation, "response", None)
        vids = getattr(resp, "generated_videos", None) or []
        if not vids:
            raise ValueError("Veo operation completed with no generated videos.")

        gen_vid = vids[0]
        video_obj = getattr(gen_vid, "video", None)
        video_bytes = getattr(video_obj, "video_bytes", None) if video_obj is not None else None
        if not video_bytes:
            target = video_obj or gen_vid
            video_bytes = client.files.download(file=target)
        if not video_bytes:
            raise ValueError("Downloaded Veo video content is empty.")

        mime = str(getattr(video_obj, "mime_type", None) or "video/mp4")
        return _save_media_bytes(
            bytes(video_bytes),
            generated_video_dir(),
            "scholar_navis_vid",
            _ext_for_mime(mime, "mp4"),
        )
