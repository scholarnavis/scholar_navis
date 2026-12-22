"""LLM 错误统一归一化与错误面板标记协议。

职责（高内聚，core 层零 UI 依赖，可安全用于子进程）：

1. 归一化：把不同来源的错误（litellm 异常标题、任务端业务检测、
   Agent 运行时捕获的流式错误）统一为 ``{"title", "body", "details"}``，
   并在命中内置模板时附带 ``i18n`` 元数据供 UI 层按当前语言渲染：

   - ``title``   面向用户的一行摘要（规范英文名，见 ``_TITLE_ALIASES``）；
   - ``body``    面向用户的友好说明与可操作建议（英文基准文案）；
   - ``details`` 程序运行中的真实错误信息（程序自身异常 + LLM 原始返回），
                 由 UI 错误面板的折叠栏展示，并随主流程写入日志文件；
   - ``i18n``    可选结构化翻译键与参数，UI 侧据此本地化显示而不破坏
                 英文单测、API 返回与卡片去重键的一致性。

2. 标记协议：与 ``<rplot_card>`` / ``<plot_plan>`` 相同的 base64 内联
   标记（``<error_panel data="..."></error_panel>``）。core/task 层产出
   标记字符串；UI 层（``chat_bubble._extract_error_panels``）解码渲染
   为统一错误面板组件，保证全部报错美术样式一致。
"""
import base64
import json
import re
from typing import Any, Dict, Optional

#: 流式输出中用于识别异常片段的统一前缀，供 runtime 与 chat_tasks 共用。
STREAM_ERROR_PREFIXES = (
    "[API Request Error",
    "[System Error",
    "[Context Exceeded Error]",
    "[Rate Limit Error]",
    "[Timeout Error]",
    "[Content Filter Error]",
)

# ------------------------------------------------------------------ #
#  标题规范化：把底层零散的错误标题统一为一致的用户可读风格
# ------------------------------------------------------------------ #
_TITLE_ALIASES = {
    "api request error: http 401": "Authentication Failed (HTTP 401)",
    "api request error: http 403": "Permission Denied (HTTP 403)",
    "api request error: http 404": "Model Not Found (HTTP 404)",
    "api request error: http 408": "Request Timeout (HTTP 408)",
    "api request error: http 429": "Rate Limit (HTTP 429)",
    "api request error: http 500": "Provider Server Error (HTTP 500)",
    "api request error: http 502": "Provider Server Error (HTTP 502)",
    "api request error: http 503": "Service Unavailable (HTTP 503)",
    "api request error: http 504": "Provider Server Error (HTTP 504)",
    "system error: connection failed": "Connection Failed",
    "context exceeded error": "Context Window Exceeded",
    "rate limit error": "Rate Limit Exceeded",
    "timeout error": "Request Timeout",
    "content filter error": "Content Blocked by Safety Filter",
    "system error": "System Error",
    "provider error": "Provider Error",
}

# 兜底匹配任意 "API Request Error: HTTP xxx"
_HTTP_TITLE_RE = re.compile(r"^api request error:\s*http\s*(\d+)$")
_HTTP_CODE_IN_TITLE_RE = re.compile(r"\(HTTP\s+(\d+)\)", re.IGNORECASE)

# 从 litellm / OpenAI / Gemini / Anthropic 嵌套错误串中提取最核心的 message 字段
_INNER_MSG_RE = re.compile(
    r"""['"]message['"]\s*:\s*(?:'((?:\\.|[^'\\])*)'|"((?:\\.|[^"\\])*)")"""
)

# llm_impl 在没有具体 provider 文本时附带的占位句：避免在友好正文里重复显示
_BOILERPLATE_STREAM_BODIES = {
    "the input text or document is too long for this model.",
    "the input text or document is too long for this model. please clear history or use a model with a larger context window.",
    "too many requests or insufficient quota.",
    "too many requests or insufficient quota. please try again later.",
    "the model did not respond before the request timed out.",
    "the model took too long to respond. please check your network or try a different provider.",
    "the provider rejected the input during content inspection.",
}

# ------------------------------------------------------------------ #
#  精细分类关键字（按特异性从高到低匹配，仅匹配真实报错文案）
# ------------------------------------------------------------------ #
_CONTENT_FILTER_HINTS = (
    "datainspectionfailed",
    "inappropriate content",
    "content filter",
    "content_policy",
    "content policy",
    "safety system",
    "moderation",
    "prohibited_content",
    "blocked by safety",
)

_CONTEXT_OVERFLOW_HINTS = (
    "maximum context length",
    "context length exceeded",
    "context window exceeded",
    "reduce the length of the messages",
    "too many tokens",
    "input is too long",
    "exceeds the maximum number of tokens",
    "token limit",
)

_MULTITURN_HINTS = (
    "multiturn",
    "multi-turn",
    "chat is not enabled",
    "does not support chat",
    "not a chat model",
    "single-turn",
    "only supports single",
    "v1/completions",
)

_TOOL_UNSUPPORTED_HINTS = (
    "does not support tools",
    "tools is not supported",
    "tools are not supported",
    "function calling is not supported",
    "does not support function",
    "tool_choice",
    "parallel_tool_calls",
)

#: 400 错误中出现以下关键字时，判定为"模型不接受图片输入"
_IMAGE_HINTS = ("image", "image_url", "vision", "multimodal", "modalit", "media")

#: 图片类 400 错误中出现以下关键字时，进一步细分为"图片格式不被接受"
_FORMAT_HINTS = (
    "format",
    "file type",
    "filetype",
    "extension",
    "not a valid",
    "media type",
    "mime",
    "unsupported image",
)

_CONNECTION_HINTS = (
    "connection failed",
    "connection error",
    "apiconnectionerror",
    "connecterror",
    "name or service not known",
    "nodename nor servname",
    "failed to establish a new connection",
    "connection refused",
    "connection reset",
    "ssl",
    "certificate",
    "proxy",
    "network is unreachable",
)

# ------------------------------------------------------------------ #
#  用户友好文案模板（英文基准串 = locales.py 翻译键）
# ------------------------------------------------------------------ #
_PROVIDER_MSG_TPL = "Provider message: {provider}"

_BODY_IMAGE_REJECT = (
    "The model provider rejected the request because the selected model does not "
    "support image input.\n\n"
    "How to fix (choose one):\n"
    "1. Switch the Main Model to a model that accepts images, or configure a "
    "Vision Fallback under Global Settings > LLM;\n"
    "2. Or remove the image attachments and retry with plain text.\n\n"
    "{provider_block}"
)

_BODY_IMAGE_FORMAT = (
    "The provider rejected the image file format. The model may still support "
    "images in general, just not this format.\n\n"
    "How to fix (choose one):\n"
    "1. Convert the image to PNG or JPEG and re-attach;\n"
    "2. Or re-export / re-screenshot the chart as PNG, then retry;\n"
    "3. Or remove the image attachments and send the question as plain text.\n\n"
    "{provider_block}"
)

_BODY_MULTITURN_UNSUPPORTED = (
    "The selected model does not support multi-turn chat or system+conversation "
    "requests (it may be a specialized, preview, or single-turn-only model).\n\n"
    "How to fix:\n"
    "1. Open Global Settings > LLM and switch to a standard chat model "
    "(e.g., Gemini Pro/Flash, GPT, DeepSeek, Qwen);\n"
    "2. Start a new conversation and resend your question.\n\n"
    "{provider_block}"
)

_BODY_TOOL_UNSUPPORTED = (
    "The selected model or endpoint rejected the tool/function-calling parameters "
    "sent by the agent.\n\n"
    "How to fix:\n"
    "1. Switch to a model that supports function/tool calling in Global Settings > LLM;\n"
    "2. Or disable external MCP / local tools if this endpoint only supports plain chat.\n\n"
    "{provider_block}"
)

_BODY_CONTENT_FILTER = (
    "The provider rejected this request under its safety or content policy. "
    "If retrieved context was attached, the app already retried once with it removed.\n\n"
    "How to fix:\n"
    "1. Rephrase the prompt or remove sensitive excerpts from attachments or chat history;\n"
    "2. Start a new chat if earlier turns contain flagged content;\n"
    "3. Or switch to another model or provider.\n\n"
    "{provider_block}"
)

_BODY_CONTEXT_OVERFLOW = (
    "The conversation history, attachments, or retrieved evidence exceed this model's "
    "maximum context window.\n\n"
    "How to fix:\n"
    "1. Start a new chat or shorten your prompt;\n"
    "2. Remove large attachments, or switch to a model with a larger context window "
    "in Global Settings > LLM.\n\n"
    "{provider_block}"
)

_BODY_BAD_REQUEST_400 = (
    "The provider rejected the request (HTTP 400 Bad Request). This usually means "
    "the selected model rejected a parameter, message format, or account setting.\n\n"
    "How to fix:\n"
    "1. Verify the Model ID and API Base URL in Global Settings > LLM;\n"
    "2. Check whether this model supports chat and tool calling, or switch to another model;\n"
    "3. Inspect Technical Details below for the provider's full error payload.\n\n"
    "{provider_block}"
)

_BODY_AUTH_401 = (
    "The provider rejected your API key (HTTP 401 Unauthorized).\n\n"
    "How to fix:\n"
    "1. Open Global Settings > LLM and verify the API key was copied completely without extra spaces;\n"
    "2. Confirm the key belongs to this provider/endpoint and has not expired or been revoked;\n"
    "3. Save and retry.\n\n"
    "{provider_block}"
)

_BODY_FORBIDDEN_403 = (
    "Your API key is recognized, but access to this model or endpoint was denied "
    "(HTTP 403 Forbidden).\n\n"
    "How to fix:\n"
    "1. Confirm the selected model is enabled for your account and billing/quota is active;\n"
    "2. Check whether your region or IP is supported by this provider;\n"
    "3. Or switch to another model or provider.\n\n"
    "{provider_block}"
)

_BODY_NOT_FOUND_404 = (
    "The requested model or API endpoint could not be found (HTTP 404 Not Found).\n\n"
    "How to fix:\n"
    "1. Open Global Settings > LLM and check the API Base URL (including '/v1' if required);\n"
    "2. Click Fetch to refresh available models and pick a valid Model ID;\n"
    "3. Save and retry.\n\n"
    "{provider_block}"
)

_BODY_TIMEOUT = (
    "The model provider did not respond before the request timed out.\n\n"
    "How to fix:\n"
    "1. Check your network connection or proxy settings;\n"
    "2. Retry, shorten a very large prompt/attachment, or switch to a faster model "
    "in Global Settings > LLM.\n\n"
    "{provider_block}"
)

_BODY_RATE_LIMIT = (
    "Too many requests were sent in a short time, or your account has reached its "
    "rate or quota limit.\n\n"
    "How to fix:\n"
    "1. Wait a moment and retry;\n"
    "2. Check your API quota, balance, or concurrency limits on the provider dashboard;\n"
    "3. Or switch to another model or provider.\n\n"
    "{provider_block}"
)

_BODY_SERVER_5XX = (
    "The upstream model provider or proxy gateway encountered an internal error (HTTP {code}).\n\n"
    "How to fix:\n"
    "1. Wait a moment and retry — upstream 5xx errors are usually temporary;\n"
    "2. If using a third-party relay or local proxy, verify that the gateway and upstream service are healthy;\n"
    "3. Or switch to an alternative model or provider.\n\n"
    "{provider_block}"
)

_BODY_SERVICE_UNAVAILABLE_503 = (
    "The provider service is currently overloaded, under maintenance, or temporarily "
    "unavailable (HTTP 503).\n\n"
    "How to fix:\n"
    "1. Wait a few moments and retry;\n"
    "2. Or switch to another model or provider in Global Settings > LLM.\n\n"
    "{provider_block}"
)

_BODY_CONNECTION_FAILED = (
    "Failed to establish a network connection to the API endpoint.\n\n"
    "How to fix:\n"
    "1. Check your internet connection and verify the API Base URL in Global Settings > LLM;\n"
    "2. Check Proxy Settings (System Proxy / Custom Proxy / Off) — if using a local endpoint "
    "such as Ollama, make sure the service is running;\n"
    "3. Expand Technical Details below for the underlying network/TLS error.\n\n"
    "{provider_block}"
)

_BODY_API_KEY_MISSING = (
    "No API key is configured for the selected provider.\n\n"
    "How to fix:\n"
    "1. Open Global Settings > LLM;\n"
    "2. Enter a valid API key for the active provider (or switch to a local provider such as Ollama);\n"
    "3. Save and resend your question."
)

_BODY_HTTP_GENERIC = (
    "The provider returned HTTP {code} and could not complete the request.\n\n"
    "How to fix:\n"
    "1. Verify the API Base URL, Model ID, and parameters in Global Settings > LLM;\n"
    "2. Expand Technical Details below for the provider's raw response.\n\n"
    "{provider_block}"
)

_BODY_SYSTEM_GENERIC = (
    "An unexpected error interrupted this request.\n\n"
    "How to fix:\n"
    "1. Retry the request; if it persists, verify your model and network settings in Global Settings > LLM;\n"
    "2. Expand Technical Details below for the full error trace.\n\n"
    "{provider_block}"
)


def _extract_provider_message(raw_body: str) -> str:
    """从原始异常文案里提取最可读的一段服务端说明。"""
    text = (raw_body or "").strip()
    if not text:
        return ""
    if text.lower() in _BOILERPLATE_STREAM_BODIES:
        return ""
    m = _INNER_MSG_RE.search(text)
    if m:
        extracted = (m.group(1) if m.group(1) is not None else m.group(2)) or ""
        extracted = (
            extracted.replace("\\n", " ")
            .replace("\\'", "'")
            .replace('\\"', '"')
            .replace("\\\\", "\\")
        )
        extracted = re.sub(r"\s+", " ", extracted).strip()
        if extracted:
            return extracted[:400]
    collapsed = re.sub(r"\s+", " ", text).strip()
    if collapsed.lower() in _BOILERPLATE_STREAM_BODIES:
        return ""
    return collapsed[:400]


def _render_template(template: str, args: Optional[Dict[str, Any]] = None) -> str:
    """用英文基准参数渲染模板并清理多余空行。"""
    if not args:
        return template.strip()
    flat: Dict[str, str] = {}
    for k, v in args.items():
        if isinstance(v, dict) and "key" in v:
            flat[k] = _render_template(v["key"], v.get("args"))
        elif isinstance(v, list):
            flat[k] = "\n".join(
                _render_template(item["key"], item.get("args"))
                if isinstance(item, dict) and "key" in item else str(item)
                for item in v
            )
        else:
            flat[k] = str(v)
    return template.format(**flat).strip()


def _provider_block_arg(provider: str) -> Any:
    if not provider:
        return ""
    return {"key": _PROVIDER_MSG_TPL, "args": {"provider": provider}}


def normalize_title(title: str) -> str:
    """把底层错误标题规范化为统一命名风格。未知标题原样透传。"""
    t = (title or "").strip()
    if not t:
        return "Generation Error"
    key = t.lower()
    if key in _TITLE_ALIASES:
        return _TITLE_ALIASES[key]
    m = _HTTP_TITLE_RE.match(key)
    if m:
        code = m.group(1)
        family = "Provider Server Error" if code.startswith("5") else "Provider Error"
        return f"{family} (HTTP {code})"
    return t


def _http_code_from_titles(raw_title: str, out_title: str) -> str:
    for cand in (out_title, raw_title):
        m = _HTTP_CODE_IN_TITLE_RE.search(cand or "")
        if m:
            return m.group(1)
    m = _HTTP_TITLE_RE.match((raw_title or "").strip().lower())
    if m:
        return m.group(1)
    return ""


def _build_i18n_spec(
    title_key: Optional[str],
    title_args: Optional[Dict[str, Any]],
    body_key: Optional[str],
    body_args: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    spec: Dict[str, Any] = {}
    if title_key:
        spec["title_key"] = title_key
        if title_args:
            spec["title_args"] = title_args
    if body_key:
        spec["body_key"] = body_key
        if body_args:
            spec["body_args"] = body_args
    return spec or None


def friendly_payload(
    title: str,
    body: str,
    details: str = "",
    *,
    title_key: Optional[str] = None,
    title_args: Optional[Dict[str, Any]] = None,
    body_key: Optional[str] = None,
    body_args: Optional[Dict[str, Any]] = None,
) -> dict:
    """归一化错误 payload。

    :param title:   底层错误标题（如 ``API Request Error: HTTP 400``）。
    :param body:    底层错误描述 / 友好建议。
    :param details: 真实错误信息（异常文本、Provider 原始返回等）。
                    缺省时回退为 ``title\\nbody``，保证折叠栏始终可追溯。
    """
    raw_title = (title or "").strip()
    raw_body = (body or "").strip()
    out_details = (details or "").strip() or f"{raw_title}\n{raw_body}".strip()

    # 调用方显式指定了结构化模板（如 chat_tasks / r_engine）时直接组装返回
    if body_key is not None:
        out_title = normalize_title(raw_title)
        out_body = raw_body or _render_template(body_key, body_args)
        payload: Dict[str, Any] = {
            "title": out_title,
            "body": out_body,
            "details": out_details,
        }
        spec = _build_i18n_spec(title_key or out_title, title_args, body_key, body_args)
        if spec:
            payload["i18n"] = spec
        return payload

    combined = f"{raw_title}\n{raw_body}".lower()
    if "no claude" in combined or "claude and anthropic models, endpoints, and clients are strictly prohibited" in combined:
        from src.core.claude_guard import CLAUDE_PROHIBITED_MESSAGE, CLAUDE_PROHIBITED_TITLE
        payload: Dict[str, Any] = {
            "title": CLAUDE_PROHIBITED_TITLE,
            "body": CLAUDE_PROHIBITED_MESSAGE,
            "details": out_details,
        }
        spec = _build_i18n_spec(CLAUDE_PROHIBITED_TITLE, None, CLAUDE_PROHIBITED_MESSAGE, None)
        if spec:
            payload["i18n"] = spec
        return payload

    out_title = normalize_title(raw_title)
    provider = _extract_provider_message(raw_body)
    provider_arg = _provider_block_arg(provider)

    # 仅对系统 / HTTP / 通用错误标题启用语义归因；未知自定义标题（如测试传入的 "Timeout"）保持透传
    raw_lower = raw_title.lower()
    is_system_prefixed = raw_lower.startswith("system error:")
    is_known_or_generic = (
        not raw_title
        or raw_lower in _TITLE_ALIASES
        or _HTTP_TITLE_RE.match(raw_lower) is not None
        or is_system_prefixed
        or out_title in ("Generation Error", "Provider Error", "System Error")
        or "400" in raw_title
        or "bad request" in combined
        or "api key is missing" in combined
    )

    resolved_title_key: Optional[str] = title_key
    resolved_title_args: Optional[Dict[str, Any]] = title_args
    resolved_body_key: Optional[str] = None
    resolved_body_args: Optional[Dict[str, Any]] = None
    out_body = raw_body

    if is_known_or_generic:
        http_code = _http_code_from_titles(raw_title, out_title)
        is_400 = (http_code == "400" or "400" in raw_title or "bad request" in combined)

        # 1) 缺 API Key（ValueError）
        if "api key is missing" in combined:
            out_title = "API Key Missing"
            resolved_title_key = "API Key Missing"
            resolved_body_key = _BODY_API_KEY_MISSING
            out_body = _render_template(resolved_body_key)

        # 2) 内容安全审查（[Content Filter Error] 或 400 带敏感词拒答提示）
        elif (out_title == "Content Blocked by Safety Filter"
              or any(h in combined for h in _CONTENT_FILTER_HINTS)):
            out_title = "Content Blocked by Safety Filter"
            resolved_title_key = "Content Blocked by Safety Filter"
            resolved_body_key = _BODY_CONTENT_FILTER
            resolved_body_args = {"provider_block": provider_arg}
            out_body = _render_template(resolved_body_key, resolved_body_args)

        # 3) 上下文窗口超限
        elif (out_title == "Context Window Exceeded"
              or any(h in combined for h in _CONTEXT_OVERFLOW_HINTS)):
            out_title = "Context Window Exceeded"
            resolved_title_key = "Context Window Exceeded"
            resolved_body_key = _BODY_CONTEXT_OVERFLOW
            resolved_body_args = {"provider_block": provider_arg}
            out_body = _render_template(resolved_body_key, resolved_body_args)

        # 4) HTTP 400 细分：多轮对话不支持 / 工具调用不支持 / 图片问题 / 其他参数错误
        elif is_400:
            if any(h in combined for h in _MULTITURN_HINTS):
                out_title = "Model Does Not Support Chat (HTTP 400)"
                resolved_title_key = out_title
                resolved_body_key = _BODY_MULTITURN_UNSUPPORTED
                resolved_body_args = {"provider_block": provider_arg}
                out_body = _render_template(resolved_body_key, resolved_body_args)
            elif any(h in combined for h in _TOOL_UNSUPPORTED_HINTS):
                out_title = "Tool Calling Not Supported (HTTP 400)"
                resolved_title_key = out_title
                resolved_body_key = _BODY_TOOL_UNSUPPORTED
                resolved_body_args = {"provider_block": provider_arg}
                out_body = _render_template(resolved_body_key, resolved_body_args)
            elif any(h in combined for h in _IMAGE_HINTS):
                if any(h in combined for h in _FORMAT_HINTS):
                    out_title = "Image Format Not Accepted"
                    resolved_title_key = out_title
                    resolved_body_key = _BODY_IMAGE_FORMAT
                    resolved_body_args = {"provider_block": provider_arg}
                    out_body = _render_template(resolved_body_key, resolved_body_args)
                else:
                    out_title = "Model Cannot Read Images"
                    resolved_title_key = out_title
                    resolved_body_key = _BODY_IMAGE_REJECT
                    resolved_body_args = {"provider_block": provider_arg}
                    out_body = _render_template(resolved_body_key, resolved_body_args)
            else:
                out_title = "Provider Error (HTTP 400)"
                resolved_title_key = "Provider Error (HTTP {code})"
                resolved_title_args = {"code": "400"}
                resolved_body_key = _BODY_BAD_REQUEST_400
                resolved_body_args = {"provider_block": provider_arg}
                out_body = _render_template(resolved_body_key, resolved_body_args)

        # 5) 认证 / 权限 / 未找到 / 限流 / 超时 / 服务端 / 连接失败
        elif http_code == "401" or out_title == "Authentication Failed (HTTP 401)":
            out_title = "Authentication Failed (HTTP 401)"
            resolved_title_key = out_title
            resolved_body_key = _BODY_AUTH_401
            resolved_body_args = {"provider_block": provider_arg}
            out_body = _render_template(resolved_body_key, resolved_body_args)
        elif http_code == "403" or out_title == "Permission Denied (HTTP 403)":
            out_title = "Permission Denied (HTTP 403)"
            resolved_title_key = out_title
            resolved_body_key = _BODY_FORBIDDEN_403
            resolved_body_args = {"provider_block": provider_arg}
            out_body = _render_template(resolved_body_key, resolved_body_args)
        elif http_code == "404" or out_title == "Model Not Found (HTTP 404)":
            out_title = "Model Not Found (HTTP 404)"
            resolved_title_key = out_title
            resolved_body_key = _BODY_NOT_FOUND_404
            resolved_body_args = {"provider_block": provider_arg}
            out_body = _render_template(resolved_body_key, resolved_body_args)
        elif http_code == "408" or out_title in ("Request Timeout (HTTP 408)", "Request Timeout"):
            resolved_title_key = out_title
            resolved_body_key = _BODY_TIMEOUT
            resolved_body_args = {"provider_block": provider_arg}
            out_body = _render_template(resolved_body_key, resolved_body_args)
        elif http_code == "429" or out_title in ("Rate Limit (HTTP 429)", "Rate Limit Exceeded"):
            resolved_title_key = out_title
            resolved_body_key = _BODY_RATE_LIMIT
            resolved_body_args = {"provider_block": provider_arg}
            out_body = _render_template(resolved_body_key, resolved_body_args)
        elif http_code == "503" or out_title == "Service Unavailable (HTTP 503)":
            out_title = "Service Unavailable (HTTP 503)"
            resolved_title_key = out_title
            resolved_body_key = _BODY_SERVICE_UNAVAILABLE_503
            resolved_body_args = {"provider_block": provider_arg}
            out_body = _render_template(resolved_body_key, resolved_body_args)
        elif http_code.startswith("5"):
            out_title = f"Provider Server Error (HTTP {http_code})"
            resolved_title_key = "Provider Server Error (HTTP {code})"
            resolved_title_args = {"code": http_code}
            resolved_body_key = _BODY_SERVER_5XX
            resolved_body_args = {"code": http_code, "provider_block": provider_arg}
            out_body = _render_template(resolved_body_key, resolved_body_args)
        elif http_code:
            out_title = f"Provider Error (HTTP {http_code})"
            resolved_title_key = "Provider Error (HTTP {code})"
            resolved_title_args = {"code": http_code}
            resolved_body_key = _BODY_HTTP_GENERIC
            resolved_body_args = {"code": http_code, "provider_block": provider_arg}
            out_body = _render_template(resolved_body_key, resolved_body_args)
        elif out_title == "Connection Failed" or any(h in combined for h in _CONNECTION_HINTS):
            out_title = "Connection Failed"
            resolved_title_key = "Connection Failed"
            resolved_body_key = _BODY_CONNECTION_FAILED
            resolved_body_args = {"provider_block": provider_arg}
            out_body = _render_template(resolved_body_key, resolved_body_args)
        elif is_system_prefixed or out_title in ("System Error", "Provider Error", "Generation Error"):
            if is_system_prefixed:
                exc_summary = raw_title.split(":", 1)[1].strip()
                if not provider and exc_summary:
                    provider = exc_summary[:400]
                    provider_arg = _provider_block_arg(provider)
                out_title = "System Error"
            resolved_title_key = out_title
            resolved_body_key = _BODY_SYSTEM_GENERIC
            resolved_body_args = {"provider_block": provider_arg}
            out_body = _render_template(resolved_body_key, resolved_body_args)

    if not out_body:
        resolved_body_key = "The request could not be completed. See Technical Details for the raw error."
        out_body = resolved_body_key

    payload = {"title": out_title, "body": out_body, "details": out_details}
    spec = _build_i18n_spec(resolved_title_key, resolved_title_args, resolved_body_key, resolved_body_args)
    if spec:
        payload["i18n"] = spec
    return payload


# ------------------------------------------------------------------ #
#  <error_panel> 标记协议（base64 JSON）
# ------------------------------------------------------------------ #
_MARKER_RE = re.compile(r'<error_panel data="[^"]*"\s*>\s*</error_panel>', re.DOTALL)
_OPEN_TAG_RE = re.compile(r'<error_panel[^>]*/?>')


def error_marker(payload: dict) -> str:
    """把错误 payload 编码为内联标记字符串。"""
    data = json.dumps(payload, ensure_ascii=False)
    b64 = base64.b64encode(data.encode("utf-8")).decode("ascii")
    return f'<error_panel data="{b64}"></error_panel>'


def error_marker_from(title: str, body: str, details: str = "") -> str:
    """归一化并直接生成内联标记（一步到位）。"""
    return error_marker(friendly_payload(title, body, details))


def strip_markers(text: str) -> str:
    """从文本中剥离错误面板标记（导出复制 / 历史清洗时使用）。"""
    if not text or "<error_panel" not in text:
        return text
    text = _MARKER_RE.sub("", text)
    # 清理流式渲染中可能残留的不完整标记
    text = _OPEN_TAG_RE.sub("", text)
    return text


def has_error_panel(text: str) -> bool:
    """正文里是否含**完整的**错误面板标记。

    调用方需要区分"模型什么都没说"与"请求失败、错误面板已经讲清原因"：前者该给
    "重新发送/拆小问题"的建议，后者再套一层同样的建议就是在误导用户。只认完整标记
    ——残缺的开标签渲染不出面板，不能当作已告知用户。
    """
    if not text or "<error_panel" not in text:
        return False
    return _MARKER_RE.search(text) is not None
