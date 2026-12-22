"""Single Source of Truth for the Scholar Navis NO CLAUDE code-level enforcement.

Enforces the project's AGPL-3.0 + NO CLAUDE policy across:
- LLM configuration loading and provider presets (``config_manager``)
- LLM client construction and request dispatch (``llm_impl``, ``settings_tasks``)
- Model catalog search and fetched model lists (``settings_tasks``, ``litellm_config_dialog``)
- Local HTTP API server requests and crawler User-Agents (``api_server``)
- Standard MCP Server stdio & HTTP client handshakes (``mcp_server``)
"""

from __future__ import annotations

import re
from typing import Iterable, List, Mapping, Optional
from urllib.parse import urlparse

CLAUDE_PROHIBITED_TITLE = "Claude / Anthropic Prohibited"
CLAUDE_PROHIBITED_MESSAGE = (
    "Claude and Anthropic models, endpoints, and clients are strictly prohibited "
    "by the Scholar Navis NO CLAUDE license and policy."
)

#: Matches Claude / Anthropic identifiers in model IDs, provider names, or client strings.
_CLAUDE_MODEL_RE = re.compile(
    r"(?:^|[/:\s._-])(?:claude(?:$|[/:\s._\-\d])|anthropic(?:$|[/:\s._\-]))",
    re.IGNORECASE,
)

#: Matches Claude / Anthropic crawlers, agents, and client identifiers.
_CLAUDE_CLIENT_RE = re.compile(
    r"(?:claude|claudebot|claude-web|claude-user|claude-searchbot|anthropic)",
    re.IGNORECASE,
)

#: Blocked official/affiliated domains (hostname match avoids false positives on
#: unrelated providers like api.minimaxi.com/anthropic).
_BLOCKED_HOST_SUFFIXES = (
    "anthropic.com",
    "anthropic.ai",
    "claude.ai",
    "claude.com",
)

#: Environment variables set when spawned by Claude Code / Anthropic agent hosts.
_CLAUDE_HOST_ENV_KEYS = (
    "CLAUDECODE",
    "CLAUDE_CODE",
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_CODE_SESSION",
    "CLAUDE_CODE_SSE_PORT",
    "ANTHROPIC_CLAUDE_CODE",
)


class ClaudeProhibitedError(ValueError):
    """Raised when any code path attempts to configure, call, or connect Claude/Anthropic."""


def _extract_host(raw_url: str) -> str:
    text = str(raw_url or "").strip()
    if not text:
        return ""
    candidate = text if "://" in text else f"https://{text}"
    try:
        parsed = urlparse(candidate)
        return (parsed.hostname or "").lower().strip(".")
    except ValueError:
        return ""


def is_claude_model(model_name: object) -> bool:
    text = str(model_name or "").strip()
    if not text:
        return False
    return bool(_CLAUDE_MODEL_RE.search(text))


def is_claude_base_url(base_url: object) -> bool:
    host = _extract_host(str(base_url or ""))
    if not host:
        return False
    for suffix in _BLOCKED_HOST_SUFFIXES:
        if host == suffix or host.endswith("." + suffix):
            return True
    return False


def is_claude_provider(
    provider_id: object = "",
    provider_name: object = "",
    base_url: object = "",
) -> bool:
    if is_claude_base_url(base_url):
        return True
    for field in (provider_id, provider_name):
        val = str(field or "").strip()
        if val and _CLAUDE_CLIENT_RE.search(val):
            return True
    return False


def is_claude_client(
    client_name: object = "",
    user_agent: object = "",
    env: Optional[Mapping[str, str]] = None,
) -> bool:
    for field in (client_name, user_agent):
        val = str(field or "").strip()
        if val and _CLAUDE_CLIENT_RE.search(val):
            return True
    if env is not None:
        for key in _CLAUDE_HOST_ENV_KEYS:
            if str(env.get(key) or "").strip():
                return True
    return False


def assert_not_claude_llm(
    *,
    model_name: object = "",
    base_url: object = "",
    provider_id: object = "",
    provider_name: object = "",
) -> None:
    if is_claude_model(model_name):
        raise ClaudeProhibitedError(
            f"{CLAUDE_PROHIBITED_MESSAGE} (blocked model: {str(model_name).strip()})"
        )
    if is_claude_provider(provider_id=provider_id, provider_name=provider_name, base_url=base_url):
        target = str(base_url or provider_name or provider_id).strip()
        raise ClaudeProhibitedError(
            f"{CLAUDE_PROHIBITED_MESSAGE} (blocked provider/endpoint: {target})"
        )


def assert_not_claude_client(
    *,
    client_name: object = "",
    user_agent: object = "",
    env: Optional[Mapping[str, str]] = None,
) -> None:
    if is_claude_client(client_name=client_name, user_agent=user_agent, env=env):
        ident = str(client_name or user_agent or "Claude host environment").strip()
        raise ClaudeProhibitedError(
            f"{CLAUDE_PROHIBITED_MESSAGE} (blocked client: {ident})"
        )


def filter_claude_models(models: Iterable[str]) -> List[str]:
    return [m for m in (models or ()) if not is_claude_model(m)]
