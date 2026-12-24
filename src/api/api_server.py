import asyncio
import json
import logging
import queue
import re
import threading
import time
import uuid
from typing import List, Dict, Optional, Any

import uvicorn
from fastapi import FastAPI, Request, Depends, Body
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, JSONResponse, Response
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, Field

from src.core.config_manager import ConfigManager
from src.core.core_task import TaskState
from src.core.mcp_manager import MCPManager
from src.core.think_tags import ThinkStreamSplitter
from src.core.version import __github__, __version__, __website__
from src.task.chat_tasks import ChatGenerationTask

app = FastAPI(
    title="Scholar Navis Agentic API",
    version=__version__,
    description=(
        "OpenAI-compatible chat and tooling API for Scholar Navis.\n\n"
        "Supports streaming completions, knowledge-base RAG, MCP tool routing, "
        "and multi-provider LLM selection."
    ),
    openapi_tags=[
        {"name": "Chat", "description": "Chat completions (OpenAI-compatible)"},
        {"name": "Models & Providers", "description": "List available models and providers"},
        {"name": "MCP Tools", "description": "Model Context Protocol tool discovery and filtering"},
        {"name": "Knowledge Bases", "description": "RAG knowledge-base management"},
        {"name": "Chat Sync", "description": "Two-way synchronized chat tabs & web guidance context"},
        {"name": "System", "description": "System state and health"},
    ],
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
logger = logging.getLogger("API_Server")
security = HTTPBearer(auto_error=False)


class OpenAIException(Exception):
    def __init__(self, message: str, status_code: int = 400, error_type: str = "invalid_request_error"):
        self.message = message
        self.status_code = status_code
        self.error_type = error_type


@app.middleware("http")
async def _block_claude_clients_middleware(request: Request, call_next):
    from src.core.claude_guard import CLAUDE_PROHIBITED_MESSAGE, is_claude_client

    ua = request.headers.get("user-agent", "")
    client_hdr = (
        request.headers.get("x-client-name", "")
        or request.headers.get("x-mcp-client", "")
        or request.headers.get("origin", "")
    )
    if is_claude_client(client_name=client_hdr, user_agent=ua):
        return JSONResponse(
            status_code=403,
            content={
                "error": {
                    "message": CLAUDE_PROHIBITED_MESSAGE,
                    "type": "policy_error",
                    "param": None,
                    "code": 403,
                }
            },
        )
    return await call_next(request)


@app.exception_handler(OpenAIException)
async def openai_exception_handler(request: Request, exc: OpenAIException):
    logger.error(f"API Exception Triggered -> Type: {exc.error_type} | Message: {exc.message}")
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "message": exc.message,
                "type": exc.error_type,
                "param": None,
                "code": exc.status_code
            }
        }
    )


def verify_api_key(credentials: Optional[HTTPAuthorizationCredentials] = Depends(security)):
    config = ConfigManager()
    expected_key = config.user_settings.get("api_server_key", "").strip()

    if not expected_key:
        return credentials.credentials if credentials else "anonymous"

    if not credentials or credentials.credentials != expected_key:
        raise OpenAIException(
            message="Invalid or missing API Key. Please provide a valid Bearer token.",
            status_code=401,
            error_type="authentication_error"
        )
    return credentials.credentials


# ==========================================
# Response Models
# ==========================================

class ChoiceMessage(BaseModel):
    role: str = Field(..., description="The role of the message author (e.g. 'assistant').")
    content: str = Field(..., description="The main reply text.")
    reasoning_content: Optional[str] = Field(None, description="Chain-of-thought reasoning tokens (if any).")
    follow_ups: Optional[List[str]] = Field(None, description="Suggested follow-up questions.")
    cited_sources: Optional[List[str]] = Field(None, description="List of cited source descriptions.")
    translated_query: Optional[str] = Field(None, description="Translated version of the user query (when translation was triggered).")


class Choice(BaseModel):
    index: int = Field(..., description="Index of this choice in the list (always 0 for now).")
    message: ChoiceMessage
    finish_reason: Optional[str] = Field(None, description="Reason the model stopped generating. 'stop' means complete, 'length' means truncated.")


class UsageInfo(BaseModel):
    prompt_tokens: int = Field(0, description="Number of tokens in the prompt.")
    completion_tokens: int = Field(0, description="Number of tokens in the completion.")
    total_tokens: int = Field(0, description="Total tokens used.")


class ChatCompletionResponse(BaseModel):
    """Non-streaming response object matching OpenAI chat.completion format."""
    id: str = Field(..., description="Unique identifier for this completion.")
    object: str = Field("chat.completion", description="Object type, always 'chat.completion'.")
    created: int = Field(..., description="Unix timestamp (seconds) of when the completion was created.")
    model: str = Field(..., description="The model used for this completion.")
    choices: List[Choice] = Field(..., description="List of completion choices.")
    usage: Optional[UsageInfo] = Field(None, description="Token usage statistics.")


class StreamChoiceDelta(BaseModel):
    role: Optional[str] = Field(None, description="Role of the author (only in the first chunk).")
    content: Optional[str] = Field(None, description="Incremental content token.")
    reasoning_content: Optional[str] = Field(None, description="Incremental reasoning token.")
    translated_query: Optional[str] = Field(None, description="Translated user query (chunk for translation event).")
    cited_sources: Optional[List[str]] = Field(None, description="Cited sources (flushed in the final chunk).")
    follow_ups: Optional[List[str]] = Field(None, description="Suggested follow-ups (flushed in the final chunk).")


class StreamChoice(BaseModel):
    index: int = Field(0, description="Choice index.")
    delta: StreamChoiceDelta
    finish_reason: Optional[str] = Field(None, description="'stop' on the final chunk, otherwise null.")


class ChatCompletionChunk(BaseModel):
    """A single server-sent event chunk during streaming."""
    id: str = Field(..., description="Completion ID (unique per request).")
    object: str = Field("chat.completion.chunk", description="Always 'chat.completion.chunk'.")
    created: int = Field(..., description="Unix timestamp of creation.")
    model: str = Field(..., description="Model name.")
    choices: List[StreamChoice]


# ==========================================
# Request Models
# ==========================================

class ChatMessage(BaseModel):
    """A single message in the conversation history."""
    role: str = Field(
        ...,
        description="The role of the message author.",
        examples=["system", "user", "assistant"],
    )
    content: str = Field(
        ...,
        description="The text content of the message.",
        examples=["Explain quantum entanglement in simple terms."],
    )


class ChatCompletionRequest(BaseModel):
    """
    Request body for chat completions.
    Compatible with the OpenAI /v1/chat/completions schema, with additional
    Scholar Navis extensions for knowledge-base, translation, and MCP tool control.
    """
    model: str = Field(
        "default",
        description=(
            "Model name to use. Pass 'default' to use the globally configured model. "
            "You can also pass a specific model name from the provider's available models."
        ),
        examples=["default", "gpt-4o", "deepseek-chat"],
    )
    messages: List[ChatMessage] = Field(
        ...,
        description="The conversation history. The last 'user' message is treated as the query.",
        min_length=1,
    )
    stream: Optional[bool] = Field(
        False,
        description="If true, tokens are streamed back as server-sent events (SSE).",
    )
    temperature: Optional[float] = Field(
        None,
        description="Sampling temperature (0.0–2.0). Higher values produce more random outputs.",
        ge=0.0,
        le=2.0,
    )
    provider_id: Optional[str] = Field(
        None,
        description=(
            "ID of the LLM provider to use (e.g. 'openai', 'deepseek'). "
            "Overrides the global setting."
        ),
        examples=["openai"],
    )
    trans_provider_id: Optional[str] = Field(
        None,
        description="Provider ID for the translation model. Overrides global translation provider.",
    )
    trans_model: Optional[str] = Field(
        None,
        description="Specific model name for translation, within the translation provider.",
    )
    kb_id: Optional[str] = Field(
        "none",
        description=(
            "Knowledge-base ID for RAG retrieval. "
            "Pass 'none' or omit to disable RAG entirely."
        ),
        examples=["none", "kb-abc123"],
    )
    use_academic_agent: Optional[bool] = Field(
        True,
        description="Whether to enable the internal academic agent (Native Skills).",
    )
    academic_tags: Optional[List[str]] = Field(
        None,
        description="Filter internal academic tools by tags. Null means use all.",
    )
    use_external_tools: Optional[bool] = Field(
        False,
        description="Whether to enable external tools (MCP + Custom Scripts).",
    )
    external_tool_names: Optional[List[str]] = Field(
        None,
        description="Exact identifiers of enabled external tools (e.g., '[MCP] web_search'). Null means use all.",
    )
    force_translate: Optional[bool] = Field(
        None,
        description=(
            "Force translation of the user query before LLM processing. "
            "When null, translation is auto-detected based on language."
        ),
    )


class CompletionRequest(BaseModel):
    """Request body for legacy /completions-style (single prompt) generation."""
    model: str = Field("default", description="Model name or 'default' for the global setting.")
    prompt: str = Field(..., description="The raw prompt text.")
    stream: Optional[bool] = Field(False, description="Enable SSE streaming.")
    temperature: Optional[float] = Field(None, description="Sampling temperature.", ge=0.0, le=2.0)
    kb_id: Optional[str] = Field("none", description="Knowledge-base ID for RAG, or 'none'.")
    use_mcp: Optional[bool] = Field(True, description="Enable MCP tool usage.")


class SemanticFilterRequest(BaseModel):
    """Request body for semantic Agent tool filtering."""
    query: str = Field(..., description="Natural-language query describing the user's intent.")
    history_context: Optional[str] = Field("", description="Optional conversation history.")
    top_k: Optional[int] = Field(8, description="Maximum number of tools to return after ranking.")
    use_academic_agent: Optional[bool] = Field(True, description="Include internal academic agent tools.")
    academic_tags: Optional[List[str]] = Field(None, description="Pre-filter academic tools by tags.")
    use_external_tools: Optional[bool] = Field(
        False, description="Include user-imported local Skills. Remote MCP servers are disabled.")
    external_tool_names: Optional[List[str]] = Field(None, description="Pre-filter external tools by identifiers.")

class SemanticFilterResponse(BaseModel):
    status: str = Field(..., description="'success', 'bypassed_insufficient_tools', or 'degraded_error'.")
    original_count: Optional[int] = Field(None, description="Tool count before filtering.")
    filtered_count: Optional[int] = Field(None, description="Tool count after filtering.")
    filtered_tools: List[Dict[str, Any]] = Field(..., description="The filtered tool schemas.")
    error: Optional[str] = Field(None, description="Error message if status is 'degraded_error'.")

class AgentFilterPayload(BaseModel):
    deselected_external_tools: List[str] = Field(..., description="List of deselected external tool identifiers.")


class ModelListPayload(BaseModel):
    """Request body for listing models of a specific provider."""
    provider: Optional[str] = Field(
        None,
        description="Provider ID whose models should be listed.",
        examples=["openai", "deepseek"],
    )


# ==========================================
# System State Response Models
# ==========================================

class SystemStateResponse(BaseModel):
    mcp_tools: int = Field(..., description="Number of registered MCP tools.")
    gui_attached: bool = Field(False, description="Whether live Qt GUI ChatTool is attached.")
    active_tab_id: Optional[str] = Field(None, description="Currently active chat tab ID.")
    version: Optional[str] = Field(None, description="Scholar Navis version.")


class CreateChatTabRequest(BaseModel):
    name: Optional[str] = Field(None, description="Optional tab display name.")
    web_context: Optional[Dict[str, Any]] = Field(None, description="Optional initial browser page/site context.")


class WebContextPayload(BaseModel):
    web_context: Dict[str, Any] = Field(..., description="Browser page/site/form digest to persist on the tab.")


class WorkspaceImportRequest(BaseModel):
    filename: str = Field(..., min_length=1, max_length=240, description="Target filename or relative path under inputs/.")
    content_base64: Optional[str] = Field(None, description="Base64-encoded binary/text payload.")
    content_text: Optional[str] = Field(None, description="Plain UTF-8 text payload (used when content_base64 is omitted).")
    source_url: Optional[str] = Field("", description="Source webpage or download URL.")
    content_type: Optional[str] = Field("", description="Detected MIME type.")
    scope: Optional[str] = Field("scratch", description="Sandbox scope ('scratch' default, or 'output').")
    mode: Optional[str] = Field("overwrite", description="Write mode: 'overwrite' (default) or 'append' (deduplicates CSV/TSV headers).")


class WorkspaceOpenRequest(BaseModel):
    scope: Optional[str] = Field("output", description="Sandbox scope ('output' or 'scratch').")
    relative_path: Optional[str] = Field("", description="Relative file path inside the scope, or empty to open the directory itself.")
    file_uri: Optional[str] = Field("", description="Optional file:// URI inside the Scholar Navis workspace.")
    reveal: Optional[bool] = Field(False, description="When true and target is a file, reveal it in the OS file manager instead of launching its default app.")


class FulltextSubmitRequest(BaseModel):
    request_id: Optional[str] = Field(None, description="Optional pending request_id (defaults to FIFO oldest waiter).")
    doi: Optional[str] = Field("", description="Paper DOI associated with the submitted full text.")
    title: Optional[str] = Field("", description="Paper title.")
    source_url: Optional[str] = Field("", description="Authenticated page or PDF URL where the text was captured.")
    filename: Optional[str] = Field("", description="Optional filename hint (e.g. paper.pdf or paper.md).")
    content_base64: Optional[str] = Field(None, description="Base64-encoded PDF bytes.")
    content_text: Optional[str] = Field(None, description="Extracted full-text Markdown/plain text from an authenticated journal page.")


class FulltextCancelRequest(BaseModel):
    request_id: Optional[str] = Field(None, description="Specific request_id to skip, or omit to skip oldest / all.")
    skip_all: bool = Field(False, description="When true, cancel all pending full-text requests on this tab.")
    reason: Optional[str] = Field("skipped from browser extension", description="Cancellation note passed to the model.")


class ExternalReadRespondRequest(BaseModel):
    request_id: Optional[str] = Field(None, description="Specific pending request_id (defaults to FIFO oldest waiter).")
    approved: bool = Field(..., description="True to allow read-only access, False to deny.")
    scope: Optional[str] = Field(
        "once",
        description="Authorization scope when approved: 'once', 'session_file', or 'session_dir'.",
    )


class ExternalReadRevokeRequest(BaseModel):
    grant_id: Optional[str] = Field(None, description="Specific grant_id to revoke, or omit to revoke all active grants for this tab.")


class ExternalWriteRespondRequest(BaseModel):
    approved: bool = Field(..., description="True to approve this single write request, False to deny.")
    request_id: Optional[str] = Field(None, description="Specific pending write request_id (defaults to FIFO head).")
    deny_all: bool = Field(False, description="When True (and approved=False), deny all remaining queued write requests for this tab.")
    note: Optional[str] = Field(None, description="Optional user note.")


class TabMessageRequest(BaseModel):
    prompt: str = Field(..., min_length=1, description="User prompt text.")
    display_text: Optional[str] = Field(None, description="Optional clean display text for chat bubble.")
    web_context: Optional[Dict[str, Any]] = Field(None, description="Latest browser context to update on this tab.")
    use_academic_agent: Optional[bool] = Field(False, description="Legacy combined toggle for Scholar Navis tools.")
    use_literature_tools: Optional[bool] = Field(
        None,
        description="Enable Scholar Navis academic literature search & citation tools (default OFF in web guide for speed).",
    )
    use_other_tools: Optional[bool] = Field(
        None,
        description="Enable Scholar Navis bio-database, web fetch, plotting & workspace tools (default ON in web guide).",
    )
    use_external_tools: Optional[bool] = Field(False, description="Enable external local Skills/MCP tools.")
    language: Optional[str] = Field(None, description="Preferred reply language ('zh' or 'en').")
    model: Optional[str] = Field("default", description="Model name (headless mode fallback).")
    provider_id: Optional[str] = Field(None, description="Provider ID (headless mode fallback).")
    images: Optional[List[str]] = Field(None, description="Optional base64 data URLs of attached images / screenshots.")


class ProviderInfo(BaseModel):
    id: str = Field(..., description="Unique provider identifier.")
    name: str = Field(..., description="Human-readable provider name.")
    is_active: bool = Field(..., description="Whether this is the currently active provider.")
    models: List[str] = Field(..., description="List of model names available from this provider.")
    current_model: str = Field(..., description="The currently selected model for this provider.")


class ProviderListResponse(BaseModel):
    providers: List[ProviderInfo]


class ModelInfo(BaseModel):
    id: str = Field(..., description="Model identifier.")
    object: str = Field("model", description="Object type, always 'model'.")
    created: int = Field(..., description="Unix timestamp of retrieval.")
    owned_by: str = Field(..., description="Provider or organization that owns this model.")


class ModelListResponse(BaseModel):
    object: str = Field("list", description="Always 'list'.")
    data: List[ModelInfo]


class MCPToolListResponse(BaseModel):
    available_tags: List[str] = Field(..., description="All available MCP tool tags.")
    tools_count: int = Field(..., description="Total number of MCP tools.")
    tools: List[Dict[str, Any]] = Field(..., description="Full OpenAI-function-call tool schemas.")


class MCPFilterResponse(BaseModel):
    status: str = Field(..., description="'success', 'bypassed_insufficient_tools', or 'degraded_error'.")
    original_count: Optional[int] = Field(None, description="Tool count before filtering.")
    filtered_count: Optional[int] = Field(None, description="Tool count after filtering.")
    filtered_tools: List[Dict[str, Any]] = Field(..., description="The filtered tool schemas.")
    error: Optional[str] = Field(None, description="Error message if status is 'degraded_error'.")


# ==========================================
# Helpers (unchanged logic, trimmed for brevity)
# ==========================================

def _clean_ui_token(raw_token: str) -> str:
    if raw_token in ["[CLEAR_SEARCH]", "[START_LLM_NETWORK]"]:
        return ""
    clean = raw_token
    clean = re.sub(r'<mcp_process.*?>.*?</mcp_process>\n*', '', clean, flags=re.IGNORECASE | re.DOTALL)
    clean = re.sub(r'<div class=[\'"]status-msg[\'"].*?>.*?</div>\n*', '', clean, flags=re.IGNORECASE | re.DOTALL)
    clean = re.sub(r'<i.*?>.*?</i>\n*', '', clean, flags=re.IGNORECASE)
    clean = re.sub(r'<div.*?class=[\'"]header-.*?</div>\n*', '', clean, flags=re.IGNORECASE | re.DOTALL)
    clean = re.sub(r"<a[^>]*href=['\"]cite://[^>]*>.*?<b>\[(\d+)\]</b>.*?</a>", r"[\1]", clean, flags=re.IGNORECASE)
    # 行内引用 token（ref://cite?n=N）在 API 输出里还原为裸编号，客户端无需理解内部路由
    clean = re.sub(r"<a[^>]*href=['\"]ref://cite\?n=(\d+)['\"][^>]*>.*?</a>", r"[\1]", clean,
                   flags=re.IGNORECASE | re.DOTALL)
    clean = re.sub(r'<br\s*/?>', '\n', clean, flags=re.IGNORECASE)
    clean = re.sub(r'<hr.*?>', '\n---\n', clean, flags=re.IGNORECASE)
    clean = re.sub(r'<b>(.*?)</b>', r'**\1**', clean, flags=re.IGNORECASE)
    clean = re.sub(r'<div.*?>', '', clean, flags=re.IGNORECASE)
    clean = re.sub(r'</div>', '', clean, flags=re.IGNORECASE)
    clean = re.sub(r'<span.*?>', '', clean, flags=re.IGNORECASE)
    clean = re.sub(r'</span>', '', clean, flags=re.IGNORECASE)
    return clean


class APIStreamParser:
    """把应用内部 token 流翻译成 OpenAI 风格的 ``(reasoning, content)`` 两路。

    思考/正文的分流复用 :class:`src.core.think_tags.ThinkStreamSplitter`：
    这里曾经只看字面量 ``"<think>"`` 并且从不把 ``is_thinking`` 置为 ``True``，
    于是整条 HTTP 链路的思考链都会以 ``content`` 形式返回，与桌面端
    "折叠进 Reasoning 面板"的口径完全相反。
    """

    def __init__(self):
        self._splitter = ThinkStreamSplitter()
        self.current_section = "content"
        self.follow_up_buffer = ""
        self.cited_sources_buffer = ""

    @property
    def is_thinking(self) -> bool:
        """当前是否处于思考态（保持历史属性名，供兼容读取）。"""
        return self._splitter.in_think

    def parse_token(self, raw_token: str):
        token = _clean_ui_token(raw_token)
        if not token:
            return None, None
        if "📚 Cited Sources" in token or "[CITED_SOURCES]" in token:
            self.current_section = "sources"
            token = re.sub(r'(?i)(📚\s*Cited Sources|\[CITED_SOURCES\]|Cited Sources:?)', '', token)
        if "💡 Suggested Follow-ups" in token or "[FOLLOW_UPS]" in token:
            self.current_section = "follow_ups"
            token = re.sub(r'(?i)(💡\s*Suggested Follow-ups|\[FOLLOW_UPS\]|Suggested Follow-ups:?)', '', token)
        if self.current_section == "sources":
            self.cited_sources_buffer += token
            return None, None
        elif self.current_section == "follow_ups":
            self.follow_up_buffer += token
            return None, None
        if "<error_panel" in token:
            # 错误面板属于正文错误提示，绝不能被未闭合的 <think> 吞进思考块里
            self.current_section = "content"
            if self._splitter.in_think:
                r_pre, c_pre = self._splitter.feed("</think>\n")
                r_post, c_post = self._splitter.feed(token)
                return (r_pre or "") + (r_post or ""), (c_pre or "") + (c_post or "")
        reasoning_chunk, content_chunk = self._splitter.feed(token)
        return reasoning_chunk, content_chunk

    def extract_list_items(self, buffer: str) -> List[str]:
        items = []
        for line in buffer.split('\n'):
            line = line.strip()
            line = re.sub(r'^>\s*', '', line)
            if re.match(r'^([-*]|\d+\.)', line):
                item = re.sub(r'^([-*\s]+|\d+\.\s*)', '', line).strip()
                item = item.replace('**', '').strip()
                if len(item) > 2:
                    items.append(item)
        return items

    def extract_cited_sources(self) -> List[str]:
        return self.extract_list_items(self.cited_sources_buffer)

    def extract_follow_ups(self) -> List[str]:
        return self.extract_list_items(self.follow_up_buffer)


def _validate_prerequisites(request: ChatCompletionRequest, config: ConfigManager):
    provider_id = request.provider_id or config.user_settings.get("chat_llm_id")
    llm_configs = config.load_llm_configs()
    main_config = next((c for c in llm_configs if c.get("id") == provider_id), None)
    if not main_config:
        raise OpenAIException(f"Main Model Provider '{provider_id}' not found.", status_code=400, error_type="invalid_request_error")
    # kb_id 字段保留以兼容老客户端，但知识库已下线：这里不再做任何模型/库校验，
    # 也不会触发本地检索，所有证据都来自学术工具。



# ==========================================
# Endpoints
# ==========================================

@app.post(
    "/v1/chat/completions",
    tags=["Chat"],
    summary="Create chat completion",
    description=(
        "OpenAI-compatible chat completion endpoint. "
        "Supports both streaming (SSE) and non-streaming modes. "
        "Extends the standard schema with Scholar Navis parameters for "
        "knowledge-base RAG, MCP tool routing, and automatic translation."
    ),
    responses={
        200: {
            "description": "Successful completion",
            "content": {
                "application/json": {
                    "example": {
                        "id": "chatcmpl-abc123",
                        "object": "chat.completion",
                        "created": 1700000000,
                        "model": "gpt-4o",
                        "choices": [
                            {
                                "index": 0,
                                "message": {
                                    "role": "assistant",
                                    "content": "Quantum entanglement is...",
                                    "cited_sources": [],
                                    "follow_ups": []
                                },
                                "finish_reason": "stop"
                            }
                        ],
                        "usage": {"prompt_tokens": 42, "completion_tokens": 128, "total_tokens": 170}
                    }
                }
            },
        },
        401: {"description": "Authentication failed (invalid or missing API key)"},
        404: {"description": "Requested model provider or knowledge base not found"},
        500: {"description": "Required model missing or internal server error"},
    },
)
async def chat_completions(
    body: ChatCompletionRequest,
    api_key: str = Depends(verify_api_key),
):
    config_mgr = ConfigManager()
    provider_id = body.provider_id or config_mgr.user_settings.get("chat_llm_id")
    llm_configs = config_mgr.load_llm_configs()
    main_config = next((c.copy() for c in llm_configs if c.get("id") == provider_id), None)

    if not main_config:
        raise OpenAIException(f"Main Model Provider '{provider_id}' not found.", status_code=404)
    if body.model and body.model != "default":
        main_config["model_name"] = body.model
    from src.core.claude_guard import ClaudeProhibitedError, assert_not_claude_llm
    try:
        assert_not_claude_llm(
            model_name=main_config.get("model_name", ""),
            base_url=main_config.get("base_url", ""),
            provider_id=main_config.get("id", ""),
            provider_name=main_config.get("name", ""),
        )
    except ClaudeProhibitedError as exc:
        raise OpenAIException(str(exc), status_code=403, error_type="policy_error")
    if not str(main_config.get("model_name") or "").strip():
        # provider 条目的 model_name 常常是空的（真正生效的是选择器记在 settings 里的
        # 那个）。不补上就会拿着空模型名去推上下文窗口 → 退化成 32K 默认值，历史被
        # 砍到 8K。统一走 ConfigManager 的单一入口，理由见其 docstring。
        main_config["model_name"] = config_mgr.effective_model_name(main_config, provider_id)

    from src.core.lang_detect import detect_primary_language

    trans_provider_id = body.trans_provider_id or config_mgr.user_settings.get("chat_trans_llm_id")
    trans_config = next((c.copy() for c in llm_configs if c.get("id") == trans_provider_id), None)
    if trans_config and body.trans_model:
        trans_config["model_name"] = body.trans_model

    messages_dict = [{"role": m.role, "content": m.content} for m in body.messages]
    last_user_msg = next((m["content"] for m in reversed(messages_dict) if m["role"] == "user"), "")

    is_english = detect_primary_language(last_user_msg) == 'en'
    if body.force_translate is not None:
        requires_translation = body.force_translate
    else:
        requires_translation = (not is_english) and (trans_config is not None)

    acad_tags = [t.replace("[ACADEMIC]", "").strip() for t in body.academic_tags if
                 isinstance(t, str)] if body.academic_tags else []
    ext_tags = [t.replace("[External]", "").strip() for t in body.external_tool_names if
                isinstance(t, str)] if body.external_tool_names else []

    use_acad = body.use_academic_agent
    if use_acad and body.academic_tags is not None and len(body.academic_tags) == 0:
        use_acad = False

    use_ext = body.use_external_tools
    if use_ext and body.external_tool_names is not None and len(body.external_tool_names) == 0:
        use_ext = False

    task_queue = queue.Queue()
    task_kwargs = {
        "main_config": main_config,
        "trans_config": trans_config,
        "messages": messages_dict,
        "kb_id": body.kb_id,
        "requires_translation": requires_translation,
        "external_context": [],
        "use_academic_agent": use_acad,
        "academic_tags": acad_tags,
        "use_external_tools": use_ext,
        "external_tool_names": ext_tags
    }

    task_id = f"api-{uuid.uuid4().hex[:8]}"
    worker = ChatGenerationTask(task_id, task_queue, task_kwargs)
    threading.Thread(target=worker.run, daemon=True).start()

    async def generate():
        created_time = int(time.time())
        parser = APIStreamParser()
        while True:
            try:
                msg_data = await asyncio.to_thread(task_queue.get, True, 600)
                state = msg_data.get("state")
                msg_type = msg_data.get("type")
                event_payload = msg_data.get("payload")

                if isinstance(event_payload, dict) and event_payload.get("event") == "translated":
                    translated_text = event_payload.get("text")
                    if body.stream:
                        trans_chunk = {
                            "id": f"chatcmpl-{uuid.uuid4()}",
                            "object": "chat.completion.chunk",
                            "created": created_time,
                            "model": main_config.get("model_name", body.model),
                            "choices": [{"index": 0, "delta": {"translated_query": translated_text}, "finish_reason": None}]
                        }
                        yield f"data: {json.dumps(trans_chunk, ensure_ascii=False)}\n\n"
                    continue

                if state == TaskState.SUCCESS.value:
                    if not body.stream:
                        raw_payload = msg_data.get("payload", "")
                        final_clean = _clean_ui_token(raw_payload)
                        temp_parser = APIStreamParser()
                        temp_parser.parse_token(final_clean)
                        response_dict = {
                            "id": f"chatcmpl-{uuid.uuid4()}",
                            "object": "chat.completion",
                            "created": created_time,
                            "model": main_config.get("model_name", body.model),
                            "choices": [{
                                "index": 0,
                                "message": {
                                    "role": "assistant",
                                    "content": final_clean,
                                    "cited_sources": temp_parser.extract_cited_sources(),
                                    "follow_ups": temp_parser.extract_follow_ups()
                                },
                                "finish_reason": "stop"
                            }],
                            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
                        }
                        yield json.dumps(response_dict)
                    else:
                        sources = parser.extract_cited_sources()
                        follow_ups = parser.extract_follow_ups()
                        if sources or follow_ups:
                            final_chunk = {
                                "id": f"chatcmpl-{uuid.uuid4()}",
                                "object": "chat.completion.chunk",
                                "created": created_time,
                                "model": main_config.get("model_name", body.model),
                                "choices": [{"index": 0, "delta": {}, "finish_reason": None}]
                            }
                            if sources:
                                final_chunk["choices"][0]["delta"]["cited_sources"] = sources
                            if follow_ups:
                                final_chunk["choices"][0]["delta"]["follow_ups"] = follow_ups
                            yield f"data: {json.dumps(final_chunk, ensure_ascii=False)}\n\n"
                    break

                if state == TaskState.FAILED.value:
                    err_msg = msg_data.get("msg", "Internal Task Error")
                    error_payload = {
                        "error": {
                            "message": err_msg,
                            "type": "upstream_server_error",
                            "param": None,
                            "code": 500
                        }
                    }
                    if body.stream:
                        yield f"data: {json.dumps(error_payload, ensure_ascii=False)}\n\n"
                    else:
                        yield json.dumps(error_payload, ensure_ascii=False)
                    break

                if msg_type == "state" and msg_data.get("progress") == -1:
                    token = msg_data.get("msg", "")
                    if not token:
                        continue
                    reasoning_chunk, content_chunk = parser.parse_token(token)
                    if body.stream:
                        chunk_dict = {
                            "id": f"chatcmpl-{uuid.uuid4()}",
                            "object": "chat.completion.chunk",
                            "created": created_time,
                            "model": main_config.get("model_name", body.model),
                            "choices": [{"index": 0, "delta": {}, "finish_reason": None}]
                        }
                        has_data = False
                        if reasoning_chunk:
                            chunk_dict["choices"][0]["delta"]["reasoning_content"] = reasoning_chunk
                            has_data = True
                        if content_chunk:
                            chunk_dict["choices"][0]["delta"]["content"] = content_chunk
                            has_data = True
                        if has_data:
                            yield f"data: {json.dumps(chunk_dict, ensure_ascii=False)}\n\n"


            except queue.Empty:
                logger.warning(f"API Task {task_id} timed out waiting for queue message.")
                break

            except Exception as e:
                logger.error(f"Error in API generate loop: {e}")
                error_payload = {
                    "error": {
                        "message": f"Internal API Server Error: {str(e)}",
                        "type": "internal_server_error",
                        "param": None,
                        "code": 500
                    }
                }

                if body.stream:
                    yield f"data: {json.dumps(error_payload, ensure_ascii=False)}\n\n"
                else:
                    yield json.dumps(error_payload, ensure_ascii=False)

                break

        if body.stream:
            yield "data: [DONE]\n\n"

    if body.stream:
        return StreamingResponse(generate(), media_type="text/event-stream")
    else:
        final_output_chunks = []
        async for chunk in generate():
            final_output_chunks.append(chunk)
        final_output = "".join(final_output_chunks)

        try:
            parsed_response = json.loads(final_output)
            # 如果解析结果包含 OpenAI 标准错误体，则抛出 500 状态码
            status_code = 500 if "error" in parsed_response else 200
            return JSONResponse(content=parsed_response, status_code=status_code)
        except (ValueError, TypeError):
            return JSONResponse(
                content={
                    "error": {
                        "message": "Failed to parse model response.",
                        "type": "parse_error",
                        "param": None,
                        "code": 500
                    },
                    "raw": final_output
                },
                status_code=500
            )


@app.get(
    "/api/state",
    response_model=SystemStateResponse,
    tags=["System"],
    summary="Get system state",
    description="Returns registered MCP tool count and live GUI bridge status.",
)
def get_system_state():
    from src.api.gui_chat_bridge import GuiChatBridge
    bridge = GuiChatBridge.instance()
    return {
        "mcp_tools": len(MCPManager.get_instance().get_all_tools_schema()),
        "gui_attached": bridge.is_gui_attached(),
        "active_tab_id": bridge.active_tab_id_fast(),
        "version": __version__,
    }


@app.post(
    "/v1/models",
    response_model=ModelListResponse,
    tags=["Models & Providers"],
    summary="List models for a provider",
    description="Returns available models for the specified LLM provider, OpenAI-compatible.",
)
def list_models(payload: ModelListPayload = Body(...)):
    provider_id = payload.provider
    config = ConfigManager()
    llm_configs = config.load_llm_configs()
    target_conf = next((c for c in llm_configs if c.get("id") == provider_id), {})
    models = target_conf.get("fetched_models", [])
    if target_conf.get("model_name") and target_conf.get("model_name") not in models:
        models.insert(0, target_conf.get("model_name"))
    data = []
    for m in models:
        data.append({
            "id": m,
            "object": "model",
            "created": int(time.time()),
            "owned_by": target_conf.get("name", "custom"),
        })
    return {"object": "list", "data": data}


@app.get(
    "/api/providers",
    response_model=ProviderListResponse,
    tags=["Models & Providers"],
    summary="List all LLM providers",
    description="Returns all configured providers with their models and active status.",
)
def list_all_providers():
    config = ConfigManager()
    configs = config.load_llm_configs()
    active_id = config.user_settings.get("active_llm_id", "openai")
    result = []
    for c in configs:
        result.append({
            "id": c.get("id"),
            "name": c.get("name"),
            "is_active": c.get("id") == active_id,
            "models": c.get("fetched_models", []),
            "current_model": c.get("model_name", ""),
        })
    return {"providers": result}


@app.get(
    "/api/agent/tools",
    tags=["Agent & Tools"],
    summary="List all available Agent tools",
    description="Returns separated lists: Academic tags for internal tools, and exact identifiers for external tools."
)
def list_agent_tools():
    from src.core.skill_manager import SkillManager
    from src.core.mcp_manager import MCPManager
    import re

    skill_mgr = SkillManager.get_instance()
    mcp_mgr = MCPManager.get_instance()

    # 1. Parse unique tags from Academic Skills
    academic_tags = set()
    for schema in skill_mgr.get_academic_schemas():
        desc = schema.get("function", {}).get("description", "")
        match = re.search(r"\[Tags:\s*(.*?)\]", desc)
        if match:
            for t in match.group(1).split(","):
                academic_tags.add(f"[ACADEMIC] {t.strip().title()}")

    # 2. Collect all External Tools with standardized identifiers
    external_tools = []

    for schema in skill_mgr.get_external_schemas():
        name = schema.get("function", {}).get("name", "Unknown")
        external_tools.append({
            "identifier": f"[External] {name}",
            "name": name,
            "type": "native_skill"
        })

    for schema in mcp_mgr.get_all_tools_schema():
        server_name = schema.get("server", "Unknown Server")
        if server_name not in [et["name"] for et in external_tools if et["type"] == "mcp_server"]:
            external_tools.append({
                "identifier": f"[External] {server_name}",
                "name": server_name,
                "type": "mcp_server"
            })

    return {
        "academic_tags": sorted(list(academic_tags)),
        "external_tools": external_tools
    }


@app.post(
    "/api/agent/filter",
    tags=["Agent & Tools"],
    summary="Save disabled external tools filter",
    description="Receives a list of disabled external tool identifiers from the frontend and saves them to ConfigManager."
)
def save_agent_filter(payload: AgentFilterPayload):
    config_mgr = ConfigManager()
    if "external_skills" not in config_mgr.user_settings:
        config_mgr.user_settings["external_skills"] = {}
    config_mgr.user_settings["external_skills"]["deselected_external_tools"] = payload.deselected_external_tools
    config_mgr.save_settings()
    return {"status": "success"}


@app.post(
    "/api/agent/semantic_filter",
    response_model=SemanticFilterResponse,
    tags=["Agent & Tools"],
    summary="Semantic Agent tool filter",
    description="Aggregates internal SKILL and user-imported local Skill schemas based on dual-track toggles, and ranks them against user intent. Remote MCP servers are disabled."
)
def semantic_filter_agent_tools(payload: SemanticFilterRequest):
    from src.core.skill_manager import SkillManager
    from src.core.mcp_manager import MCPManager
    skill_mgr = SkillManager.get_instance()
    mcp_mgr = MCPManager.get_instance()

    # 修改：清洗 API 请求参数的前缀
    acad_tags = [t.replace("[ACADEMIC]", "").strip() for t in payload.academic_tags if isinstance(t, str)] if payload.academic_tags else []
    ext_names = [t.replace("[External]", "").strip() for t in payload.external_tool_names if isinstance(t, str)] if payload.external_tool_names else []

    use_acad = payload.use_academic_agent
    if use_acad and payload.academic_tags is not None and len(payload.academic_tags) == 0:
        use_acad = False

    use_ext = payload.use_external_tools
    if use_ext and payload.external_tool_names is not None and len(payload.external_tool_names) == 0:
        use_ext = False

    logger.warning("\n" + "=" * 50)
    logger.warning("🔍 [RERANKER DEBUG] Starting Semantic Filter Tool Selection")
    logger.warning(f"-> Query Intent: {payload.query}")
    logger.warning(f"-> Academic Agent Enabled: {use_acad}")
    logger.warning(f"-> Cleaned Academic Tags Filter: {acad_tags}")
    logger.warning(f"-> External Tools Enabled: {use_ext}")
    logger.warning(f"-> Cleaned External Names Filter: {ext_names}")

    raw_tools = []

    # 1. Gather Internal Academic Tools
    if use_acad:
        raw_academic = skill_mgr.get_academic_schemas(acad_tags)
        if raw_academic:
            raw_tools.extend(raw_academic)
            logger.warning(f"-> Pulled {len(raw_academic)} Academic Tools based on tags.")

    # 2. Gather External Tools (SKILL + MCP)
    if use_ext:
        ext_skills = skill_mgr.get_external_schemas(ext_names)
        if ext_skills:
            raw_tools.extend(ext_skills)
            logger.warning(f"-> Pulled {len(ext_skills)} External Skills.")

        # 远端 MCP 工具由 feature_flags.MCP_SERVER_TOOLS_ENABLED 硬闸控制，
        # 与聊天管线保持同一口径：关闭时这里也不再返回它们的 schema。
        from src.core.feature_flags import MCP_SERVER_TOOLS_ENABLED
        if MCP_SERVER_TOOLS_ENABLED:
            mcp_tools = mcp_mgr.get_all_tools_schema() or []
            mcp_added_count = 0
            for schema in mcp_tools:
                server_name = schema.get("server", "Unknown Server")
                if not ext_names or any(server_name in str(name) for name in ext_names):
                    raw_tools.append(schema)
                    mcp_added_count += 1
            logger.warning(f"-> Pulled {mcp_added_count} MCP Tools based on names.")
        else:
            logger.warning("-> Remote MCP tools are disabled by feature flag; skipped.")

    # R 可视化是默认内置能力（非可勾选技能）：不受 use_acad / tag 门控，始终暴露
    plot_schema = skill_mgr.academic_schemas.get("plot_chart")
    if plot_schema and not any(
            (t.get("function") or {}).get("name") == "plot_chart" for t in raw_tools):
        raw_tools.append(plot_schema)

    logger.warning(f"✅ Total Candidate Tools before Reranking: {len(raw_tools)}")
    if raw_tools:
        names = [t.get("function", {}).get("name", "Unknown") for t in raw_tools]
        logger.warning(f"-> Candidate Names: {', '.join(names)}")

    if not raw_tools or len(raw_tools) <= payload.top_k:
        logger.warning(f"⏭ Bypassed Reranker: Candidate count ({len(raw_tools)}) <= Top-K ({payload.top_k}).")
        logger.warning("=" * 50 + "\n")
        return {"filtered_tools": raw_tools, "status": "bypassed_insufficient_tools"}

    # 工具筛选改为**词面重合打分**（本地推理下线后的替代）：
    # 逐条比较"用户意图 + 历史上下文"里的词与工具名/描述的词面重合度，同分保持原有
    # 顺序。它比交叉编码器弱，但这一层本来就只是把上百个工具裁到 top_k 给模型看，
    # 真正的取舍由模型在第一轮函数调用里做——而交叉编码器要为此拉起本地 ONNX 模型，
    # 成本与收益完全不成比例。
    def _tokens(text: str) -> set:
        return {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z0-9_]{2,}", str(text or ""))}

    query_tokens = _tokens(payload.query) | _tokens(payload.history_context)
    scored = []
    for order, tool in enumerate(raw_tools):
        func = tool.get("function", {}) or {}
        haystack = _tokens(f"{func.get('name', '')} {func.get('description', '')}")
        overlap = len(query_tokens & haystack)
        scored.append((-overlap, order, tool))
    scored.sort(key=lambda item: (item[0], item[1]))

    best_tools = [tool for _neg, _order, tool in scored[:payload.top_k]]
    best_names = [t.get("function", {}).get("name", "Unknown") for t in best_tools]

    logger.warning(f"🧮 Keyword tool selection: {len(raw_tools)} -> {len(best_tools)}.")
    logger.warning(f"-> Selected Names: {', '.join(best_names)}")
    logger.warning("=" * 50 + "\n")

    return {
        "status": "success",
        "original_count": len(raw_tools),
        "filtered_count": len(best_tools),
        "filtered_tools": best_tools,
    }


@app.get(
    "/api/source",
    tags=["System"],
    summary="Where to obtain the Corresponding Source",
    description=(
        "If this instance is reachable over a network, AGPL-3.0 §13 requires that users be "
        "offered the Corresponding Source. This endpoint reports where to obtain it."
    ),
)
def corresponding_source():
    return {
        "program": "Scholar Navis",
        "version": __version__,
        "license": "AGPL-3.0 + NO CLAUDE",
        "corresponding_source": __github__,
        "website": __website__,
        "third_party_notices": "THIRD_PARTY_NOTICES.md (bundled with the distribution)",
    }


# ==========================================
# Two-Way Chat Tab Sync Endpoints
# ==========================================

def _resolve_main_and_trans_configs(provider_id: Optional[str] = None, model: Optional[str] = "default"):
    config_mgr = ConfigManager()
    pid = provider_id or config_mgr.user_settings.get("chat_llm_id")
    llm_configs = config_mgr.load_llm_configs()
    main_config = next((c.copy() for c in llm_configs if c.get("id") == pid), None)
    if not main_config:
        raise OpenAIException(f"Main Model Provider '{pid}' not found.", status_code=404)
    if model and model != "default":
        main_config["model_name"] = model
    if not str(main_config.get("model_name") or "").strip():
        main_config["model_name"] = config_mgr.effective_model_name(main_config, pid)
    trans_pid = config_mgr.user_settings.get("chat_trans_llm_id")
    trans_config = next((c.copy() for c in llm_configs if c.get("id") == trans_pid), None)
    if trans_config:
        m = config_mgr.user_settings.get(f"chat_trans_model_name_{trans_pid}")
        if m:
            trans_config["model_name"] = str(m).strip()
    return config_mgr, main_config, trans_config


def _resolve_tab_message_tools(body: TabMessageRequest):
    from src.core.skill_manager import SkillManager
    from src.core.web_guide_sync import resolve_web_guide_tool_flags

    skill_mgr = SkillManager.get_instance()
    use_acad, acad_tags, use_ext = resolve_web_guide_tool_flags(
        skill_mgr,
        use_literature_tools=body.use_literature_tools,
        use_other_tools=body.use_other_tools,
        use_academic_agent=body.use_academic_agent,
        use_external_tools=body.use_external_tools,
    )
    if body.use_literature_tools is None and body.use_other_tools is None:
        lit_on = bool(use_acad)
        other_on = bool(use_acad)
    else:
        lit_on = bool(body.use_literature_tools) if body.use_literature_tools is not None else False
        other_on = bool(body.use_other_tools) if body.use_other_tools is not None else False
    # Disable deep-research multi-agent breakdown when literature search is off
    deep_mode_override = False if (not use_acad or not lit_on) else None
    return use_acad, acad_tags, use_ext, lit_on, other_on, deep_mode_override


def _materialize_tab_images(tab_id: str, images: Optional[List[str]]) -> List[Dict[str, Any]]:
    """Decode base64 image data URLs from browser extension into local files."""
    if not images:
        return []
    import base64
    from pathlib import Path
    import tempfile
    from src.core.safe_io import safe_child_name

    ext_map = {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/webp": ".webp",
        "image/gif": ".gif",
    }
    safe_tid = safe_child_name(tab_id, fallback="tab")
    try:
        from src.core import workspace_files
        tab_dir = Path(workspace_files.scratch_root()) / safe_tid
    except Exception:
        tab_dir = Path(tempfile.gettempdir()) / "scholar_navis_web_images" / safe_tid
    tab_dir.mkdir(parents=True, exist_ok=True)

    out: List[Dict[str, Any]] = []
    for idx, raw in enumerate(images[:8]):
        if not isinstance(raw, str) or not raw.startswith("data:image/"):
            continue
        header, _, b64_data = raw.partition(",")
        if ";base64" not in header.lower() or not b64_data:
            continue
        mime = header[5:].split(";", 1)[0].strip().lower()
        ext = ext_map.get(mime)
        if not ext:
            continue
        try:
            blob = base64.b64decode(b64_data, validate=True)
        except Exception:
            continue
        if not blob or len(blob) > 10 * 1024 * 1024:
            continue
        fname = f"web_img_{int(time.time() * 1000)}_{idx}_{uuid.uuid4().hex[:6]}{ext}"
        fpath = tab_dir / fname
        fpath.write_bytes(blob)
        out.append({"type": "image", "path": str(fpath), "name": fname})
    return out


_headless_workers_lock = threading.Lock()
_headless_tab_workers: Dict[str, Any] = {}


def _cancel_headless_tab_worker(tab_id: str) -> bool:
    """Cancel an in-flight headless tab generation worker, if any."""
    try:
        from src.core import external_read_bridge, external_write_bridge, fulltext_bridge
        fulltext_bridge.cancel_conversation(tab_id, message="generation cancelled via API")
        external_read_bridge.cancel_conversation(tab_id, message="generation cancelled via API")
        external_write_bridge.cancel_conversation(tab_id, message="generation cancelled via API")
    except Exception:
        pass
    with _headless_workers_lock:
        worker = _headless_tab_workers.pop(tab_id, None)
    if worker is not None and hasattr(worker, "cancel"):
        try:
            worker.cancel()
            tq = getattr(worker, "task_queue", None)
            if tq is not None:
                try:
                    tq.put_nowait({"state": TaskState.TERMINATED.value, "msg": "Cancelled by user"})
                except Exception:
                    pass
            return True
        except Exception:
            return False
    return False


def _prepare_headless_tab_task(
    tab_id: str,
    body: TabMessageRequest,
    extra_instruction: str,
    *,
    use_academic_agent: Optional[bool] = None,
    academic_tags: Optional[List[str]] = None,
    use_external_tools: Optional[bool] = None,
    deep_mode: Optional[bool] = None,
):
    from src.api.gui_chat_bridge import GuiChatBridge
    from src.core import chat_session

    _active_id, entries = chat_session.load_manifest()
    tab_entry = next((e for e in entries if e["id"] == tab_id), None)
    if tab_entry is None:
        raise OpenAIException(f"Chat tab '{tab_id}' not found.", status_code=404)
    tab_name = tab_entry["name"]

    from src.core.web_guide_sync import merge_web_context_preserving_imports

    if isinstance(body.web_context, dict) and body.web_context:
        existing_ctx = chat_session.load_tab_payload(tab_id, "web_guide_context")
        merged_ctx = merge_web_context_preserving_imports(body.web_context, existing_ctx)
        chat_session.save_tab_payload(tab_id, "web_guide_context", merged_ctx)
    web_ctx = chat_session.load_tab_payload(tab_id, "web_guide_context") or body.web_context

    _config_mgr, main_config, trans_config = _resolve_main_and_trans_configs(
        provider_id=body.provider_id, model=body.model
    )

    history = chat_session.load_tab(tab_id)
    image_files = _materialize_tab_images(tab_id, body.images)
    user_entry = {
        "role": "user",
        "content": body.prompt,
        "display_text": body.display_text or body.prompt,
    }
    if image_files:
        user_entry["images"] = [f["path"] for f in image_files]
    history.append(user_entry)
    chat_session.save_tab(tab_id, history, name=tab_name)
    bridge = GuiChatBridge.instance()
    bridge.bump_tab_version(tab_id)

    task_queue: queue.Queue = queue.Queue()
    use_acad = bool(body.use_academic_agent) if use_academic_agent is None else bool(use_academic_agent)
    acad_tags = list(academic_tags) if isinstance(academic_tags, list) else []
    use_ext = bool(body.use_external_tools) if use_external_tools is None else bool(use_external_tools)
    resolved_deep = (False if not use_acad else None) if deep_mode is None else deep_mode
    task_kwargs = {
        "main_config": main_config,
        "trans_config": trans_config,
        "messages": list(history),
        "kb_id": "none",
        "conversation_id": tab_id,
        "tab_name": tab_name,
        "requires_translation": False,
        "external_files": image_files,
        "use_academic_agent": use_acad,
        "academic_tags": acad_tags,
        "use_external_tools": use_ext,
        "external_tool_names": [],
        "deep_mode": resolved_deep,
        "extra_instruction": extra_instruction,
        "web_guide_context": web_ctx,
    }
    task_id = f"sync-{uuid.uuid4().hex[:8]}"
    worker = ChatGenerationTask(task_id, task_queue, task_kwargs)
    with _headless_workers_lock:
        _headless_tab_workers[tab_id] = worker

    def _run_headless():
        try:
            worker.run()
        finally:
            with _headless_workers_lock:
                if _headless_tab_workers.get(tab_id) is worker:
                    _headless_tab_workers.pop(tab_id, None)

    threading.Thread(target=_run_headless, daemon=True).start()
    return bridge, tab_name, history, task_queue


def _finalize_headless_tab_message(
    bridge,
    tab_id: str,
    tab_name: str,
    history: List[Dict[str, Any]],
    raw_text: str,
    answer_refs: list,
    ask_user_payload: Optional[Dict[str, Any]],
    usage_stats: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    from src.core import chat_session
    from src.core.follow_ups import split_follow_ups
    from src.core.web_guide_sync import parse_web_guide_plan, render_plan_markdown

    if ask_user_payload and not str(raw_text).strip():
        q_text = str(ask_user_payload.get("question") or "请补充确认信息")
        opts = ask_user_payload.get("options") or []
        opt_lines = "\n".join(f"- {o}" for o in opts) if opts else ""
        content = f"**{q_text}**" + (f"\n{opt_lines}" if opt_lines else "")
        status = "awaiting_user_input"
        parsed_plan = None
    else:
        split = split_follow_ups(raw_text)
        body_part = split.main_text
        parsed_plan, prose_prefix = parse_web_guide_plan(body_part)
        if parsed_plan is not None:
            rendered_md = render_plan_markdown(parsed_plan, prose_prefix)
            content = (rendered_md + split.cites_html) if rendered_md else (body_part + split.cites_html)
        else:
            content = body_part + split.cites_html
        status = "done"

    assistant_entry: Dict[str, Any] = {
        "role": "assistant",
        "content": content,
        "status": status,
    }
    if parsed_plan is not None:
        assistant_entry["web_guide_plan"] = parsed_plan
    if answer_refs:
        assistant_entry["references"] = answer_refs
    if usage_stats:
        assistant_entry["usage"] = usage_stats

    history.append(assistant_entry)
    chat_session.save_tab(tab_id, history, name=tab_name)
    sync_ver = bridge.bump_tab_version(tab_id)
    api_msgs = bridge._sanitize_messages_for_api([assistant_entry])

    return {
        "ok": True,
        "status": status,
        "tab_id": tab_id,
        "sync_version": sync_ver,
        "message": api_msgs[0] if api_msgs else assistant_entry,
    }


def _run_headless_tab_message(
    tab_id: str,
    body: TabMessageRequest,
    extra_instruction: str,
    *,
    use_academic_agent: Optional[bool] = None,
    academic_tags: Optional[List[str]] = None,
    use_external_tools: Optional[bool] = None,
    deep_mode: Optional[bool] = None,
) -> Dict[str, Any]:
    bridge, tab_name, history, task_queue = _prepare_headless_tab_task(
        tab_id,
        body,
        extra_instruction,
        use_academic_agent=use_academic_agent,
        academic_tags=academic_tags,
        use_external_tools=use_external_tools,
        deep_mode=deep_mode,
    )

    answer_final_text = ""
    answer_refs = []
    ask_user_payload = None
    usage_stats = None
    collected_tokens: List[str] = []

    while True:
        try:
            msg_data = task_queue.get(timeout=300)
        except queue.Empty:
            raise OpenAIException("Timed out waiting for headless Scholar Navis generation.", status_code=504)

        state = msg_data.get("state")
        event_payload = msg_data.get("payload")

        if isinstance(event_payload, dict):
            ev = event_payload.get("event")
            if ev == "answer_final":
                answer_final_text = str(event_payload.get("text") or "")
                answer_refs = event_payload.get("references") or []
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
        if state == TaskState.FAILED.value:
            err_msg = str(msg_data.get("msg") or "Headless generation failed")
            raise OpenAIException(err_msg, status_code=500, error_type="upstream_server_error")
        if msg_data.get("type") == "state" and msg_data.get("progress") == -1:
            tok = str(msg_data.get("msg") or "")
            if tok and tok not in ("[CLEAR_SEARCH]", "[START_LLM_NETWORK]"):
                collected_tokens.append(tok)

    return _finalize_headless_tab_message(
        bridge, tab_id, tab_name, history, raw_text, answer_refs, ask_user_payload, usage_stats
    )


@app.get(
    "/api/chat/tabs",
    tags=["Chat Sync"],
    summary="List Scholar Navis chat tabs",
)
def api_list_chat_tabs(api_key: str = Depends(verify_api_key)):
    from src.api.gui_chat_bridge import GuiChatBridge
    return GuiChatBridge.instance().list_tabs()


@app.post(
    "/api/chat/tabs",
    tags=["Chat Sync"],
    summary="Create a synchronized Scholar Navis chat tab",
)
def api_create_chat_tab(
    body: CreateChatTabRequest = Body(default=CreateChatTabRequest()),
    api_key: str = Depends(verify_api_key),
):
    from src.api.gui_chat_bridge import GuiChatBridge
    return GuiChatBridge.instance().create_tab(name=body.name, web_context=body.web_context)


@app.get(
    "/api/chat/tabs/{tab_id}",
    tags=["Chat Sync"],
    summary="Get full persisted history and web context for a chat tab",
)
def api_get_chat_tab(tab_id: str, api_key: str = Depends(verify_api_key)):
    from src.api.gui_chat_bridge import GuiChatBridge
    from src.core import chat_session

    if not chat_session.is_valid_tab_id(tab_id):
        raise OpenAIException("Invalid tab_id format.", status_code=400)
    state = GuiChatBridge.instance().get_tab_state(tab_id)
    if state is None:
        raise OpenAIException(f"Chat tab '{tab_id}' not found.", status_code=404)
    return state


@app.post(
    "/api/chat/tabs/{tab_id}/activate",
    tags=["Chat Sync"],
    summary="Activate a chat tab in Scholar Navis GUI",
)
def api_activate_chat_tab(tab_id: str, api_key: str = Depends(verify_api_key)):
    from src.api.gui_chat_bridge import GuiChatBridge
    from src.core import chat_session

    if not chat_session.is_valid_tab_id(tab_id):
        raise OpenAIException("Invalid tab_id format.", status_code=400)
    if not GuiChatBridge.instance().activate_tab(tab_id):
        raise OpenAIException(f"Chat tab '{tab_id}' not found.", status_code=404)
    return {"ok": True, "tab_id": tab_id}


@app.post(
    "/api/chat/tabs/{tab_id}/clear",
    tags=["Chat Sync"],
    summary="Clear messages in a synchronized chat tab",
)
def api_clear_chat_tab(tab_id: str, api_key: str = Depends(verify_api_key)):
    from src.api.gui_chat_bridge import GuiChatBridge
    from src.core import chat_session

    if not chat_session.is_valid_tab_id(tab_id):
        raise OpenAIException("Invalid tab_id format.", status_code=400)
    if not GuiChatBridge.instance().clear_tab(tab_id):
        raise OpenAIException(f"Chat tab '{tab_id}' not found.", status_code=404)
    return {"ok": True, "tab_id": tab_id}


@app.post(
    "/api/chat/tabs/{tab_id}/web_context",
    tags=["Chat Sync"],
    summary="Persist browser page/site/form context on a chat tab",
)
def api_save_tab_web_context(
    tab_id: str,
    body: WebContextPayload,
    api_key: str = Depends(verify_api_key),
):
    from src.api.gui_chat_bridge import GuiChatBridge
    from src.core import chat_session
    from src.core.web_guide_sync import merge_web_context_preserving_imports

    if not chat_session.is_valid_tab_id(tab_id):
        raise OpenAIException("Invalid tab_id format.", status_code=400)
    bridge = GuiChatBridge.instance()
    if bridge.get_tab_state(tab_id) is None:
        raise OpenAIException(f"Chat tab '{tab_id}' not found.", status_code=404)
    existing_ctx = chat_session.load_tab_payload(tab_id, "web_guide_context")
    merged_ctx = merge_web_context_preserving_imports(body.web_context, existing_ctx)
    chat_session.save_tab_payload(tab_id, "web_guide_context", merged_ctx)
    bridge.sync_tab_browser_badge(tab_id, merged_ctx)
    ver = bridge.bump_tab_version(tab_id)
    return {"ok": True, "tab_id": tab_id, "sync_version": ver}


@app.get(
    "/api/chat/tabs/{tab_id}/workspace/files",
    tags=["Chat Sync"],
    summary="List sandboxed workspace files for a synchronized chat tab",
)
def api_list_tab_workspace_files(
    tab_id: str,
    scope: str = "all",
    api_key: str = Depends(verify_api_key),
):
    from src.api.gui_chat_bridge import GuiChatBridge
    from src.core import chat_session, workspace_files

    if not chat_session.is_valid_tab_id(tab_id):
        raise OpenAIException("Invalid tab_id format.", status_code=400)
    bridge = GuiChatBridge.instance()
    tab_state = bridge.get_tab_state(tab_id)
    if tab_state is None:
        raise OpenAIException(f"Chat tab '{tab_id}' not found.", status_code=404)
    try:
        res = workspace_files.list_files(
            scope=scope,
            tab_name=tab_state.get("name") or "",
            conversation_id=tab_id,
        )
    except workspace_files.SandboxViolationError as exc:
        raise OpenAIException(str(exc), status_code=400)
    web_ctx = chat_session.load_tab_payload(tab_id, "web_guide_context") or {}
    return {
        "ok": True,
        "tab_id": tab_id,
        **res,
        "imported_files": web_ctx.get("importedFiles") or [],
    }


@app.post(
    "/api/chat/tabs/{tab_id}/workspace/import",
    tags=["Chat Sync"],
    summary="Import a browser-captured dataset/table/file into a chat tab workspace",
)
def api_import_tab_workspace_file(
    tab_id: str,
    body: WorkspaceImportRequest,
    api_key: str = Depends(verify_api_key),
):
    import base64
    import binascii
    import os
    from src.api.gui_chat_bridge import GuiChatBridge
    from src.core import chat_session, workspace_files
    from src.core.web_guide_sync import append_imported_file_to_web_context

    if not chat_session.is_valid_tab_id(tab_id):
        raise OpenAIException("Invalid tab_id format.", status_code=400)
    bridge = GuiChatBridge.instance()
    tab_state = bridge.get_tab_state(tab_id)
    if tab_state is None:
        raise OpenAIException(f"Chat tab '{tab_id}' not found.", status_code=404)

    if body.content_base64 is not None:
        try:
            raw_bytes = base64.b64decode(body.content_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise OpenAIException(f"Invalid base64 payload: {exc}", status_code=400)
    elif body.content_text is not None:
        raw_bytes = body.content_text.encode("utf-8")
    else:
        raise OpenAIException("Either content_base64 or content_text is required.", status_code=400)

    req_scope = str(body.scope or "scratch").strip().lower()
    if req_scope not in workspace_files.VALID_SCOPES:
        raise OpenAIException(f"Invalid workspace scope '{body.scope}'.", status_code=400)

    subdir = "inputs" if req_scope == workspace_files.SCOPE_SCRATCH else ""
    req_mode = str(body.mode or "overwrite").strip().lower()
    try:
        saved = workspace_files.import_file(
            body.filename,
            raw_bytes,
            scope=req_scope,
            subdir=subdir,
            mode=req_mode,
            source_url=body.source_url or "",
            content_type=body.content_type or "",
            tab_name=tab_state.get("name") or "",
            conversation_id=tab_id,
        )
    except workspace_files.SandboxViolationError as exc:
        raise OpenAIException(str(exc), status_code=400)

    saved["imported_at"] = int(time.time() * 1000)
    existing_ctx = chat_session.load_tab_payload(tab_id, "web_guide_context")
    updated_ctx = append_imported_file_to_web_context(existing_ctx, saved)
    chat_session.save_tab_payload(tab_id, "web_guide_context", updated_ctx)
    ver = bridge.bump_tab_version(tab_id)
    return {
        "ok": True,
        "tab_id": tab_id,
        "sync_version": ver,
        "file": saved,
        "imported_files": updated_ctx.get("importedFiles") or [],
    }


@app.post(
    "/api/chat/tabs/{tab_id}/workspace/open",
    tags=["Chat Sync"],
    summary="Open a sandboxed workspace file or directory in the host OS (Windows/macOS/Linux)",
)
def api_open_tab_workspace_path(
    tab_id: str,
    body: WorkspaceOpenRequest,
    api_key: str = Depends(verify_api_key),
):
    from src.api.gui_chat_bridge import GuiChatBridge
    from src.core import chat_session, platform_env, workspace_files

    if not chat_session.is_valid_tab_id(tab_id):
        raise OpenAIException("Invalid tab_id format.", status_code=400)
    bridge = GuiChatBridge.instance()
    tab_state = bridge.get_tab_state(tab_id)
    if tab_state is None:
        raise OpenAIException(f"Chat tab '{tab_id}' not found.", status_code=404)

    req_scope = str(body.scope or "output").strip().lower()
    if not body.file_uri and req_scope not in workspace_files.VALID_SCOPES:
        raise OpenAIException(f"Invalid workspace scope '{body.scope}'.", status_code=400)

    try:
        target_path, is_dir = workspace_files.resolve_open_target(
            req_scope,
            body.relative_path or "",
            tab_name=tab_state.get("name") or "",
            conversation_id=tab_id,
            file_uri=body.file_uri or "",
            create_dir=(not body.relative_path and not body.file_uri),
        )
    except workspace_files.SandboxViolationError as exc:
        raise OpenAIException(str(exc), status_code=400)
    except FileNotFoundError as exc:
        raise OpenAIException(str(exc), status_code=404)

    want_reveal = bool(body.reveal) and not is_dir
    opened = (
        platform_env.reveal_in_file_manager(target_path)
        if want_reveal
        else platform_env.open_with_system(target_path)
    )
    if not opened:
        raise OpenAIException(
            f"Unable to open local path on this OS: {os.path.basename(target_path)}",
            status_code=500,
        )
    return {
        "ok": True,
        "tab_id": tab_id,
        "path": target_path,
        "file_uri": workspace_files.file_uri_for(target_path),
        "is_dir": is_dir,
        "revealed": want_reveal,
    }


@app.get(
    "/api/chat/tabs/{tab_id}/workspace/file",
    tags=["Chat Sync"],
    summary="Read or download a sandboxed workspace file for a synchronized chat tab",
)
def api_read_tab_workspace_file(
    tab_id: str,
    relative_path: str,
    scope: str = "output",
    mode: str = "json",
    api_key: str = Depends(verify_api_key),
):
    import base64
    from urllib.parse import quote
    from src.api.gui_chat_bridge import GuiChatBridge
    from src.core import chat_session, workspace_files

    if not chat_session.is_valid_tab_id(tab_id):
        raise OpenAIException("Invalid tab_id format.", status_code=400)
    bridge = GuiChatBridge.instance()
    tab_state = bridge.get_tab_state(tab_id)
    if tab_state is None:
        raise OpenAIException(f"Chat tab '{tab_id}' not found.", status_code=404)

    try:
        res = workspace_files.read_file_bytes(
            relative_path,
            scope=scope,
            tab_name=tab_state.get("name") or "",
            conversation_id=tab_id,
        )
    except workspace_files.SandboxViolationError as exc:
        raise OpenAIException(str(exc), status_code=400)

    if res.get("status") == "not_found":
        raise OpenAIException(str(res.get("message") or "Workspace file not found."), status_code=404)

    raw_bytes: bytes = res["bytes"]
    filename = res["filename"] or "workspace_file"
    if str(mode or "json").strip().lower() == "raw":
        ascii_fallback = re.sub(r'[^A-Za-z0-9._-]', "_", filename) or "workspace_file"
        disposition = f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{quote(filename)}"
        return Response(
            content=raw_bytes,
            media_type=res["content_type"],
            headers={"Content-Disposition": disposition},
        )

    max_preview_chars = 128 * 1024
    content_text = None
    text_truncated = False
    if res["is_text"]:
        decoded = raw_bytes.decode("utf-8", errors="replace")
        if len(decoded) > max_preview_chars:
            content_text = decoded[:max_preview_chars]
            text_truncated = True
        else:
            content_text = decoded

    return {
        "ok": True,
        "tab_id": tab_id,
        "scope": res["scope"],
        "relative_path": res["relative_path"],
        "filename": filename,
        "size_bytes": res["size_bytes"],
        "content_type": res["content_type"],
        "format": res["format"],
        "is_text": res["is_text"],
        "line_count": res["line_count"],
        "text_truncated": text_truncated,
        "content_text": content_text,
        "content_base64": base64.b64encode(raw_bytes).decode("ascii"),
    }


@app.get(
    "/api/media/local",
    tags=["Chat Sync"],
    summary="Read a sandboxed local image referenced by a file:// URI in synced chat messages",
)
def api_read_local_media(
    file_uri: str,
    mode: str = "raw",
    api_key: str = Depends(verify_api_key),
):
    import base64
    from src.core import workspace_files

    try:
        res = workspace_files.read_local_image_bytes(file_uri)
    except workspace_files.SandboxViolationError as exc:
        raise OpenAIException(str(exc), status_code=400)
    except FileNotFoundError as exc:
        raise OpenAIException(str(exc), status_code=404)

    raw_bytes: bytes = res["bytes"]
    content_type = res["content_type"]
    if str(mode or "raw").strip().lower() == "json":
        b64 = base64.b64encode(raw_bytes).decode("ascii")
        return {
            "ok": True,
            "filename": res["filename"],
            "file_uri": res["file_uri"],
            "size_bytes": res["size_bytes"],
            "content_type": content_type,
            "content_base64": b64,
            "data_url": f"data:{content_type};base64,{b64}",
        }

    headers = {
        "Cache-Control": "private, max-age=300",
        "X-Content-Type-Options": "nosniff",
    }
    if content_type == "image/svg+xml":
        headers["Content-Security-Policy"] = "sandbox"
    return Response(content=raw_bytes, media_type=content_type, headers=headers)


def _fulltext_imports_dir() -> str:
    import os
    from src.core import BASE_DIR
    folder = os.path.join(BASE_DIR, "scholar_workspace", "fulltext_imports")
    os.makedirs(folder, exist_ok=True)
    return folder


@app.get(
    "/api/external-read/pending",
    tags=["External Read Bridge"],
    summary="List pending external read-only authorization requests and active grants across synchronized tabs",
)
def api_list_pending_external_read(
    tab_id: Optional[str] = None,
    api_key: str = Depends(verify_api_key),
):
    from src.core import chat_session, external_read_bridge

    clean_tid = str(tab_id or "").strip() or None
    if clean_tid is not None and not chat_session.is_valid_tab_id(clean_tid):
        raise OpenAIException("Invalid tab_id format.", status_code=400)
    pending_items = external_read_bridge.list_pending(clean_tid)
    grants = external_read_bridge.list_grants(clean_tid)
    return {
        "ok": True,
        "tab_id": clean_tid,
        "pending": pending_items,
        "total": len(pending_items),
        "grants": grants,
        "grants_version": external_read_bridge.get_grants_version(),
    }


@app.post(
    "/api/chat/tabs/{tab_id}/external-read/respond",
    tags=["External Read Bridge"],
    summary="Approve or deny a pending external read-only authorization request from the browser extension",
)
def api_respond_tab_external_read(
    tab_id: str,
    body: ExternalReadRespondRequest,
    api_key: str = Depends(verify_api_key),
):
    from src.api.gui_chat_bridge import GuiChatBridge
    from src.core import chat_session, external_read_bridge

    if not chat_session.is_valid_tab_id(tab_id):
        raise OpenAIException("Invalid tab_id format.", status_code=400)
    req_id = (str(body.request_id or "").strip() or None)
    pending_item = external_read_bridge.get_pending(tab_id, request_id=req_id)
    if pending_item is None:
        raise OpenAIException(
            f"No pending external read-only request found for tab '{tab_id}'"
            + (f" (request_id='{req_id}')" if req_id else "") + ".",
            status_code=409,
        )

    scope = str(body.scope or "once").strip().lower()
    if body.approved and scope not in external_read_bridge.VALID_APPROVAL_SCOPES:
        raise OpenAIException(
            f"Invalid approval scope '{body.scope}'; expected one of {external_read_bridge.VALID_APPROVAL_SCOPES}.",
            status_code=400,
        )
    if not body.approved:
        scope = external_read_bridge.SCOPE_DENIED

    target_req_id = pending_item["request_id"]
    woken = external_read_bridge.signal(
        tab_id,
        bool(body.approved),
        scope=scope,
        request_id=target_req_id,
        decided_by="browser_extension",
    )
    if not woken:
        raise OpenAIException("Pending external read request was already settled.", status_code=409)

    ver = GuiChatBridge.instance().bump_tab_version(tab_id)
    return {
        "ok": True,
        "tab_id": tab_id,
        "request_id": target_req_id,
        "approved": bool(body.approved),
        "scope": scope,
        "sync_version": ver,
        "grants": external_read_bridge.list_grants(tab_id),
        "grants_version": external_read_bridge.get_grants_version(),
    }


@app.post(
    "/api/chat/tabs/{tab_id}/external-read/revoke",
    tags=["External Read Bridge"],
    summary="Revoke one or all active external read-only grants for a chat tab",
)
def api_revoke_tab_external_read(
    tab_id: str,
    body: ExternalReadRevokeRequest,
    api_key: str = Depends(verify_api_key),
):
    from src.api.gui_chat_bridge import GuiChatBridge
    from src.core import chat_session, external_read_bridge

    if not chat_session.is_valid_tab_id(tab_id):
        raise OpenAIException("Invalid tab_id format.", status_code=400)
    removed = external_read_bridge.revoke_grant(tab_id, body.grant_id or None)
    ver = GuiChatBridge.instance().bump_tab_version(tab_id)
    return {
        "ok": True,
        "tab_id": tab_id,
        "revoked": removed,
        "sync_version": ver,
        "grants": external_read_bridge.list_grants(tab_id),
        "grants_version": external_read_bridge.get_grants_version(),
    }


@app.get(
    "/api/external-write/pending",
    tags=["External Write Bridge"],
    summary="List pending external file write approval requests (FIFO queue with program/path/content metadata)",
)
def api_list_pending_external_write(
    tab_id: Optional[str] = None,
    api_key: str = Depends(verify_api_key),
):
    from src.core import chat_session, external_write_bridge

    clean_tid = str(tab_id or "").strip() or None
    if clean_tid is not None and not chat_session.is_valid_tab_id(clean_tid):
        raise OpenAIException("Invalid tab_id format.", status_code=400)
    pending_items = external_write_bridge.list_pending(clean_tid)
    return {
        "ok": True,
        "tab_id": clean_tid,
        "pending": pending_items,
        "total": len(pending_items),
    }


@app.post(
    "/api/chat/tabs/{tab_id}/external-write/respond",
    tags=["External Write Bridge"],
    summary="Approve or deny a pending single external file write request (zero persistent caching)",
)
def api_respond_tab_external_write(
    tab_id: str,
    body: ExternalWriteRespondRequest,
    api_key: str = Depends(verify_api_key),
):
    from src.api.gui_chat_bridge import GuiChatBridge
    from src.core import chat_session, external_write_bridge

    if not chat_session.is_valid_tab_id(tab_id):
        raise OpenAIException("Invalid tab_id format.", status_code=400)

    if not body.approved and body.deny_all:
        denied_count = external_write_bridge.deny_all_pending(
            tab_id,
            note=str(body.note or "denied all remaining write requests from browser extension"),
            decided_by="browser_extension",
        )
        ver = GuiChatBridge.instance().bump_tab_version(tab_id)
        return {
            "ok": True,
            "tab_id": tab_id,
            "approved": False,
            "denied_count": denied_count,
            "sync_version": ver,
        }

    req_id = str(body.request_id or "").strip() or None
    woken = external_write_bridge.signal(
        tab_id,
        approved=bool(body.approved),
        request_id=req_id,
        note=str(body.note or ("approved from browser extension" if body.approved else "denied from browser extension")),
        decided_by="browser_extension",
    )
    if not woken:
        raise OpenAIException(
            f"No pending external write request found for tab '{tab_id}'"
            + (f" (request_id='{req_id}')" if req_id else "") + ".",
            status_code=409,
        )
    ver = GuiChatBridge.instance().bump_tab_version(tab_id)
    return {
        "ok": True,
        "tab_id": tab_id,
        "request_id": req_id or "",
        "approved": bool(body.approved),
        "sync_version": ver,
    }


@app.get(
    "/api/fulltext/pending",
    tags=["Fulltext Bridge"],
    summary="List all pending paywalled full-text requests across synchronized tabs",
)
def api_list_all_pending_fulltext(api_key: str = Depends(verify_api_key)):
    from src.core import fulltext_bridge

    items = fulltext_bridge.list_pending()
    return {"ok": True, "pending": items, "total": len(items)}


@app.get(
    "/api/chat/tabs/{tab_id}/fulltext/pending",
    tags=["Fulltext Bridge"],
    summary="List pending in-turn full-text requests for a specific chat tab",
)
def api_list_tab_pending_fulltext(
    tab_id: str,
    api_key: str = Depends(verify_api_key),
):
    from src.core import chat_session, fulltext_bridge

    if not chat_session.is_valid_tab_id(tab_id):
        raise OpenAIException("Invalid tab_id format.", status_code=400)
    items = fulltext_bridge.list_pending(tab_id)
    return {"ok": True, "tab_id": tab_id, "pending": items, "total": len(items)}


@app.post(
    "/api/chat/tabs/{tab_id}/fulltext/submit",
    tags=["Fulltext Bridge"],
    summary="Submit an authenticated browser PDF or full-text article to wake a paused turn",
)
def api_submit_tab_fulltext(
    tab_id: str,
    body: FulltextSubmitRequest,
    api_key: str = Depends(verify_api_key),
):
    import base64
    import binascii
    import os
    from src.api.gui_chat_bridge import GuiChatBridge
    from src.core import chat_session, fulltext_bridge, pdf_text, safe_io

    if not chat_session.is_valid_tab_id(tab_id):
        raise OpenAIException("Invalid tab_id format.", status_code=400)

    req_id = (str(body.request_id or "").strip() or None)
    pending_item = fulltext_bridge.get_pending(tab_id, request_id=req_id)
    if pending_item is None:
        raise OpenAIException(
            f"No pending full-text request found for tab '{tab_id}'"
            + (f" (request_id='{req_id}')" if req_id else "") + ".",
            status_code=409,
        )

    target_req_id = pending_item["request_id"]
    effective_doi = str(body.doi or pending_item.get("doi") or "").strip()
    effective_title = str(body.title or pending_item.get("title") or "").strip()
    root_dir = _fulltext_imports_dir()
    slug_seed = effective_doi or effective_title or target_req_id
    safe_stem = safe_io.safe_child_name(slug_seed, fallback="paper")[:80]
    stamp = uuid.uuid4().hex[:8]

    max_pdf_bytes = 50 * 1024 * 1024
    min_text_chars = 200

    if body.content_base64 is not None:
        try:
            raw_bytes = base64.b64decode(body.content_base64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise OpenAIException(f"Invalid base64 PDF payload: {exc}", status_code=400)
        if not raw_bytes:
            raise OpenAIException("Submitted PDF payload is empty.", status_code=400)
        if len(raw_bytes) > max_pdf_bytes:
            raise OpenAIException("Submitted PDF exceeds the 50 MB size limit.", status_code=400)
        if not raw_bytes[:16].lstrip().startswith(b"%PDF-"):
            raise OpenAIException(
                "Submitted binary payload is not a valid PDF (missing %PDF- header).",
                status_code=400,
            )
        fname = f"{safe_stem}_{stamp}.pdf"
        dest_path = os.path.abspath(os.path.join(root_dir, fname))
        if not safe_io.ensure_within(root_dir, dest_path):
            raise OpenAIException("Unsafe target filename for full-text PDF.", status_code=400)
        safe_io.atomic_write_bytes(dest_path, raw_bytes)
        try:
            pages, _meta = pdf_text.extract_pdf(dest_path)
            extracted_chars = sum(len(str(t or "").strip()) for _p, t in (pages or []))
        except Exception as exc:
            try:
                os.remove(dest_path)
            except OSError:
                pass
            raise OpenAIException(f"Submitted PDF could not be parsed: {exc}", status_code=400)
        if extracted_chars < 40:
            try:
                os.remove(dest_path)
            except OSError:
                pass
            raise OpenAIException(
                "Submitted PDF has no readable text layer (looks like an OCR-less scan).",
                status_code=400,
            )
        fmt = "pdf"
        size_bytes = len(raw_bytes)
    elif body.content_text is not None:
        clean_text = str(body.content_text or "").strip()
        if len(clean_text) < min_text_chars:
            raise OpenAIException(
                f"Submitted full text is too short ({len(clean_text)} chars; minimum {min_text_chars} chars).",
                status_code=400,
            )
        header_lines = []
        if effective_title:
            header_lines.append(f"# {effective_title}")
        if effective_doi:
            header_lines.append(f"DOI: {effective_doi}")
        if body.source_url:
            header_lines.append(f"Source URL: {body.source_url}")
        payload_text = ("\n".join(header_lines) + "\n\n" + clean_text) if header_lines else clean_text
        raw_bytes = payload_text.encode("utf-8")
        fname = f"{safe_stem}_{stamp}.md"
        dest_path = os.path.abspath(os.path.join(root_dir, fname))
        if not safe_io.ensure_within(root_dir, dest_path):
            raise OpenAIException("Unsafe target filename for full-text document.", status_code=400)
        safe_io.atomic_write_bytes(dest_path, raw_bytes)
        fmt = "markdown"
        size_bytes = len(raw_bytes)
    else:
        raise OpenAIException(
            "Either content_base64 (PDF) or content_text (authenticated article text) is required.",
            status_code=400,
        )

    woke = fulltext_bridge.signal(
        tab_id,
        True,
        dest_path,
        message="submitted via browser extension",
        request_id=target_req_id,
    )
    if not woke:
        raise OpenAIException(
            "The pending full-text request ended before the file could be delivered.",
            status_code=409,
        )

    bridge = GuiChatBridge.instance()
    ver = bridge.bump_tab_version(tab_id) if bridge.get_tab_state(tab_id) is not None else 0
    return {
        "ok": True,
        "tab_id": tab_id,
        "request_id": target_req_id,
        "doi": effective_doi,
        "title": effective_title,
        "format": fmt,
        "size_bytes": size_bytes,
        "path": dest_path,
        "woke_waiter": True,
        "sync_version": ver,
    }


@app.post(
    "/api/chat/tabs/{tab_id}/fulltext/cancel",
    tags=["Fulltext Bridge"],
    summary="Cancel or skip pending in-turn full-text request(s) from the browser extension",
)
def api_cancel_tab_fulltext(
    tab_id: str,
    body: FulltextCancelRequest,
    api_key: str = Depends(verify_api_key),
):
    from src.core import chat_session, fulltext_bridge

    if not chat_session.is_valid_tab_id(tab_id):
        raise OpenAIException("Invalid tab_id format.", status_code=400)

    reason = str(body.reason or "skipped from browser extension").strip()
    if body.skip_all:
        woken = fulltext_bridge.cancel_conversation(tab_id, message=reason)
        return {"ok": True, "tab_id": tab_id, "cancelled": woken}

    req_id = (str(body.request_id or "").strip() or None)
    woke = fulltext_bridge.signal(tab_id, False, "", reason, request_id=req_id)
    return {"ok": True, "tab_id": tab_id, "cancelled": 1 if woke else 0}


@app.get(
    "/mcp",
    tags=["MCP Server"],
    summary="Discover Scholar Navis MCP Server capabilities and connection info",
)
def api_mcp_info(api_key: str = Depends(verify_api_key)):
    from src.api.mcp_server import DEFAULT_PROTOCOL_VERSION, list_mcp_tools

    tools = list_mcp_tools()
    return {
        "ok": True,
        "name": "scholar-navis",
        "version": __version__,
        "protocolVersion": DEFAULT_PROTOCOL_VERSION,
        "transports": ["streamable-http", "stdio"],
        "stdio_command": "uv run main.py --mcp-server",
        "tool_count": len(tools),
        "tools": [t["name"] for t in tools],
    }


@app.post(
    "/mcp",
    tags=["MCP Server"],
    summary="Standard MCP JSON-RPC 2.0 endpoint (Streamable HTTP) for external AI agents",
)
async def api_mcp_jsonrpc(
    request: Request,
    api_key: str = Depends(verify_api_key),
):
    from src.api.mcp_server import handle_jsonrpc_payload

    try:
        payload = await request.json()
    except Exception as exc:
        return JSONResponse(
            status_code=400,
            content={
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            },
        )

    body, status_code = await asyncio.to_thread(handle_jsonrpc_payload, payload)
    if body is None:
        return Response(status_code=status_code)
    return JSONResponse(status_code=status_code, content=body)


@app.post(
    "/api/chat/tabs/{tab_id}/messages",
    tags=["Chat Sync"],
    summary="Send a message in a synchronized Scholar Navis chat tab",
)
async def api_send_tab_message(
    tab_id: str,
    body: TabMessageRequest,
    api_key: str = Depends(verify_api_key),
):
    from src.api.gui_chat_bridge import GuiChatBridge
    from src.core import chat_session
    from src.core.web_guide_sync import build_web_guide_instruction

    if not chat_session.is_valid_tab_id(tab_id):
        raise OpenAIException("Invalid tab_id format.", status_code=400)

    bridge = GuiChatBridge.instance()
    has_ctx = bool(body.web_context) or bool(chat_session.load_tab_payload(tab_id, "web_guide_context"))
    use_acad, acad_tags, use_ext, lit_on, other_on, deep_mode_override = _resolve_tab_message_tools(body)
    use_tools = bool(use_acad) or bool(use_ext)
    extra_instruction = (
        build_web_guide_instruction(
            use_tools=use_tools,
            use_literature=lit_on,
            use_other=other_on,
            language=body.language,
        )
        if has_ctx
        else ""
    )

    if bridge.is_gui_attached():
        image_files = await asyncio.to_thread(_materialize_tab_images, tab_id, body.images)
        result = await asyncio.to_thread(
            bridge.send_message_in_gui_tab,
            tab_id,
            body.prompt,
            display_text=body.display_text or body.prompt,
            page_context=body.web_context,
            use_academic_agent=use_acad,
            academic_tags=acad_tags,
            use_external_tools=use_ext,
            deep_mode=deep_mode_override,
            extra_instruction=extra_instruction,
            image_files=image_files,
        )
        if not result.get("ok"):
            raise OpenAIException(
                str(result.get("error") or "Scholar Navis GUI generation failed."),
                status_code=500,
                error_type="upstream_server_error",
            )
        return result

    return await asyncio.to_thread(
        _run_headless_tab_message,
        tab_id,
        body,
        extra_instruction,
        use_academic_agent=use_acad,
        academic_tags=acad_tags,
        use_external_tools=use_ext,
        deep_mode=deep_mode_override,
    )


def _format_sse(payload: Dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@app.post(
    "/api/chat/tabs/{tab_id}/messages/stream",
    tags=["Chat Sync"],
    summary="Stream a synchronized Scholar Navis chat turn via SSE",
)
async def api_stream_tab_message(
    tab_id: str,
    body: TabMessageRequest,
    request: Request,
    api_key: str = Depends(verify_api_key),
):
    from src.api.gui_chat_bridge import GuiChatBridge
    from src.core import chat_session
    from src.core.web_guide_sync import build_web_guide_instruction

    if not chat_session.is_valid_tab_id(tab_id):
        raise OpenAIException("Invalid tab_id format.", status_code=400)

    bridge = GuiChatBridge.instance()
    has_ctx = bool(body.web_context) or bool(chat_session.load_tab_payload(tab_id, "web_guide_context"))
    use_acad, acad_tags, use_ext, lit_on, other_on, deep_mode_override = _resolve_tab_message_tools(body)
    use_tools = bool(use_acad) or bool(use_ext)
    extra_instruction = (
        build_web_guide_instruction(
            use_tools=use_tools,
            use_literature=lit_on,
            use_other=other_on,
            language=body.language,
        )
        if has_ctx
        else ""
    )

    if bridge.is_gui_attached():
        image_files = await asyncio.to_thread(_materialize_tab_images, tab_id, body.images)
        turn_id, _evt, stream_q = await asyncio.to_thread(
            bridge.start_message_in_gui_tab_stream,
            tab_id,
            body.prompt,
            display_text=body.display_text or body.prompt,
            page_context=body.web_context,
            use_academic_agent=use_acad,
            academic_tags=acad_tags,
            use_external_tools=use_ext,
            deep_mode=deep_mode_override,
            extra_instruction=extra_instruction,
            image_files=image_files,
        )

        async def _gui_sse_gen():
            yield _format_sse({"event": "status", "phase": "thinking"})
            deadline = time.monotonic() + 300.0
            try:
                while time.monotonic() < deadline:
                    if await request.is_disconnected():
                        await asyncio.to_thread(bridge.cancel_generation_in_gui_tab, tab_id)
                        break
                    try:
                        item = await asyncio.to_thread(stream_q.get, True, 0.2)
                    except queue.Empty:
                        continue
                    yield _format_sse(item)
                    if item.get("event") in ("done", "error"):
                        break
                else:
                    yield _format_sse({"event": "error", "error": "Timed out waiting for Scholar Navis response."})
            finally:
                bridge.pop_turn_result(turn_id)

        return StreamingResponse(_gui_sse_gen(), media_type="text/event-stream")

    # Headless mode streaming
    bridge, tab_name, history, task_queue = await asyncio.to_thread(
        lambda: _prepare_headless_tab_task(
            tab_id,
            body,
            extra_instruction,
            use_academic_agent=use_acad,
            academic_tags=acad_tags,
            use_external_tools=use_ext,
            deep_mode=deep_mode_override,
        )
    )

    async def _headless_sse_gen():
        splitter = ThinkStreamSplitter()
        answer_final_text = ""
        answer_refs = []
        ask_user_payload = None
        usage_stats = None
        collected_tokens: List[str] = []
        yield _format_sse({"event": "status", "phase": "thinking"})
        deadline = time.monotonic() + 300.0

        while time.monotonic() < deadline:
            if await request.is_disconnected():
                _cancel_headless_tab_worker(tab_id)
                return
            try:
                msg_data = await asyncio.to_thread(task_queue.get, True, 0.2)
            except queue.Empty:
                continue

            state = msg_data.get("state")
            event_payload = msg_data.get("payload")
            if isinstance(event_payload, dict):
                ev = event_payload.get("event")
                if ev == "answer_final":
                    answer_final_text = str(event_payload.get("text") or "")
                    answer_refs = event_payload.get("references") or []
                elif ev == "ask_user":
                    ask_user_payload = event_payload.get("data")
                    yield _format_sse({"event": "status", "phase": "awaiting_user_input"})
                elif ev == "usage":
                    usage_stats = {
                        "prompt_tokens": int(event_payload.get("prompt_tokens", 0) or 0),
                        "completion_tokens": int(event_payload.get("completion_tokens", 0) or 0),
                        "estimated": bool(event_payload.get("estimated", False)),
                        "elapsed_ms": event_payload.get("elapsed_ms"),
                    }

            if state == TaskState.SUCCESS.value:
                tail_r, tail_c = splitter.flush()
                if tail_r or tail_c:
                    yield _format_sse({"event": "delta", "reasoning": tail_r, "content": tail_c})
                raw_text = answer_final_text or str(msg_data.get("payload") or "") or "".join(collected_tokens)
                result = await asyncio.to_thread(
                    _finalize_headless_tab_message,
                    bridge, tab_id, tab_name, history, raw_text, answer_refs, ask_user_payload, usage_stats,
                )
                yield _format_sse({"event": "done", "result": result})
                return

            if state == TaskState.FAILED.value:
                err_msg = str(msg_data.get("msg") or "Headless generation failed")
                yield _format_sse({"event": "error", "error": err_msg})
                return

            if state == TaskState.TERMINATED.value:
                yield _format_sse({"event": "cancelled", "cancelled": True})
                return

            if msg_data.get("type") == "state" and msg_data.get("progress") == -1:
                tok = str(msg_data.get("msg") or "")
                if not tok:
                    continue
                if tok.strip() in ("Initializing...", "Initializing"):
                    yield _format_sse({"event": "status", "phase": "thinking"})
                    continue
                if tok == "[CLEAR_SEARCH]":
                    yield _format_sse({"event": "clear_status"})
                    continue
                if tok == "[START_LLM_NETWORK]":
                    yield _format_sse({"event": "status", "phase": "connecting"})
                    continue
                if "class='status-msg'" in tok or 'class="status-msg"' in tok:
                    clean_detail = re.sub(r"<[^>]+>", "", tok).strip()
                    if clean_detail:
                        yield _format_sse({"event": "status", "phase": "loading", "detail": clean_detail})
                    continue
                collected_tokens.append(tok)
                r_part, c_part = splitter.feed(tok)
                if r_part or c_part:
                    yield _format_sse({"event": "delta", "reasoning": r_part, "content": c_part})

        yield _format_sse({"event": "error", "error": "Timed out waiting for headless Scholar Navis generation."})

    return StreamingResponse(_headless_sse_gen(), media_type="text/event-stream")


@app.post(
    "/api/chat/tabs/{tab_id}/cancel",
    tags=["Chat Sync"],
    summary="Cancel an in-flight generation in a Scholar Navis chat tab",
)
async def api_cancel_tab_generation(
    tab_id: str,
    api_key: str = Depends(verify_api_key),
):
    from src.api.gui_chat_bridge import GuiChatBridge
    from src.core import chat_session

    if not chat_session.is_valid_tab_id(tab_id):
        raise OpenAIException("Invalid tab_id format.", status_code=400)

    cancelled_gui = await asyncio.to_thread(
        GuiChatBridge.instance().cancel_generation_in_gui_tab,
        tab_id,
    )
    cancelled_headless = _cancel_headless_tab_worker(tab_id)
    return {"ok": True, "cancelled": bool(cancelled_gui or cancelled_headless)}


# ==========================================
# Thread Launcher & Port Probe
# ==========================================
DEFAULT_API_PORT = 48600
_bg_server_lock = threading.Lock()
_bg_server_started = False
_bg_server_host: Optional[str] = None
_bg_server_port: Optional[int] = None


def get_embedded_server_address() -> Optional[tuple]:
    """Return ``(host, port)`` if the embedded API server is currently running."""
    with _bg_server_lock:
        if _bg_server_started and _bg_server_port is not None:
            return (_bg_server_host or "127.0.0.1", _bg_server_port)
        return None


def check_port_availability(host: str, port: int) -> Dict[str, Any]:
    """Probe whether ``(host, port)`` is free, used by this app's embedded server, or occupied."""
    import socket

    bind_host = str(host or "127.0.0.1").strip() or "127.0.0.1"
    try:
        port_num = int(port)
    except (ValueError, TypeError):
        return {"available": False, "status": "invalid", "host": bind_host, "port": 0}
    if port_num < 1 or port_num > 65535:
        return {"available": False, "status": "invalid", "host": bind_host, "port": port_num}

    active = get_embedded_server_address()
    if active is not None:
        active_host, active_port = active
        if active_port == port_num and (
            active_host == bind_host or active_host == "0.0.0.0" or bind_host == "0.0.0.0"
        ):
            return {"available": True, "status": "self", "host": bind_host, "port": port_num}

    probe_target = "127.0.0.1" if bind_host in ("0.0.0.0", "::", "") else bind_host
    conn_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    conn_sock.settimeout(0.25)
    try:
        if conn_sock.connect_ex((probe_target, port_num)) == 0:
            return {"available": False, "status": "occupied", "host": bind_host, "port": port_num}
    except OSError:
        pass
    finally:
        conn_sock.close()

    bind_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        bind_sock.bind((bind_host, port_num))
        return {"available": True, "status": "free", "host": bind_host, "port": port_num}
    except OSError as exc:
        return {
            "available": False,
            "status": "occupied",
            "host": bind_host,
            "port": port_num,
            "error": str(exc),
        }
    finally:
        bind_sock.close()


class _DaemonUvicornServer(uvicorn.Server):
    def install_signal_handlers(self):
        # Signal handlers can only be registered on the Python main thread.
        return


def start_server_in_background() -> bool:
    """Start the local HTTP API server on a daemon thread (used by GUI mode)."""
    global _bg_server_started, _bg_server_host, _bg_server_port
    with _bg_server_lock:
        if _bg_server_started:
            return True

        import socket
        import sys

        config_mgr = ConfigManager()
        host = str(config_mgr.user_settings.get("api_server_host", "127.0.0.1") or "127.0.0.1")
        try:
            port = int(config_mgr.user_settings.get("api_server_port", DEFAULT_API_PORT))
        except (ValueError, TypeError):
            port = DEFAULT_API_PORT

        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if sys.platform != "win32":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((host, port))
        except OSError as e:
            logger.warning(f"Embedded API server skipped: {host}:{port} unavailable ({e}).")
            return False
        finally:
            probe.close()

        uv_config = uvicorn.Config(app, host=host, port=port, log_config=None, access_log=False)
        server = _DaemonUvicornServer(uv_config)

        def _serve():
            try:
                server.run()
            except Exception as exc:
                logger.warning(f"Embedded API server stopped: {exc}")

        threading.Thread(target=_serve, name="scholar-navis-api-bridge", daemon=True).start()
        _bg_server_started = True
        _bg_server_host = host
        _bg_server_port = port
        logger.info(f"Embedded HTTP API bridge started at http://{host}:{port}")
        return True


def run_server():
    config_mgr = ConfigManager()
    host = config_mgr.user_settings.get("api_server_host", "127.0.0.1")
    try:
        port = int(config_mgr.user_settings.get("api_server_port", DEFAULT_API_PORT))
    except (ValueError, TypeError):
        port = DEFAULT_API_PORT
    api_key = config_mgr.user_settings.get("api_server_key", "").strip()

    logger.info(f"Starting Standalone API Server on {host}:{port}")
    # AGPL-3 §13：通过网络与本程序交互的用户必须获得获取 Corresponding Source 的
    # 机会，因此把源码地址与声明位置一并打在启动日志里（另有 GET /api/source）。
    logger.info(f"Corresponding Source (AGPL-3.0): {__github__}")
    logger.info("Third-party license notices: THIRD_PARTY_NOTICES.md in the distribution "
                "(also available via GET /api/source).")
    if api_key:
        logger.info("API Key authentication is ENABLED.")
    else:
        logger.warning("API Key is NOT set! Authentication is DISABLED. Allowing anonymous access.")

    uvicorn.run(app, host=host, port=port, log_config=None)
