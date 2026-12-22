// Unified LLM & Scholar Navis Tab Sync Client (Streaming + Non-Streaming)

import { assertNotClaudeConfig, filterClaudeModels } from './claude_guard.js';

export const DEFAULT_LLM_SETTINGS = {
  backend: 'scholar_navis', // 'scholar_navis' | 'openai' | 'gemini'
  tabMode: 'pinned', // 'pinned' (default) | 'follow'
  scholarBaseUrl: 'http://127.0.0.1:48600',
  scholarApiKey: '',
  scholarProviderId: '',
  scholarModel: '',
  openaiBaseUrl: 'https://api.openai.com/v1',
  openaiApiKey: '',
  openaiModel: 'gpt-4o-mini',
  geminiBaseUrl: 'https://generativelanguage.googleapis.com',
  geminiApiKey: '',
  geminiModel: 'gemini-2.5-flash',
  temperature: 0.2,
};

function trimSlash(url) {
  return String(url || '').trim().replace(/\/+$/, '');
}

function buildScholarHeaders(cfg, withJson = false) {
  const headers = {};
  if (withJson) headers['Content-Type'] = 'application/json';
  if (cfg.scholarApiKey) headers.Authorization = `Bearer ${cfg.scholarApiKey}`;
  return headers;
}

async function readErrorBody(res) {
  try {
    const text = await res.text();
    try {
      const json = JSON.parse(text);
      return json?.error?.message || json?.detail || text;
    } catch {
      return text;
    }
  } catch {
    return `HTTP ${res.status}`;
  }
}

// =========================================================================
// Pure-JS Think Tag & SSE Stream Helpers
// =========================================================================

const THINK_OPEN_RE = /<\s*\??\s*(?:think|thinking|reasoning|reasoning_content)\s*>|<\s*[|｜]\s*(?:begin\s*[▁_\s]*of\s*[▁_\s]*thinking|think|thinking|reasoning|reasoning_content)\s*[|｜]\s*>|◁\s*think\s*▷/i;
const THINK_CLOSE_RE = /<\s*[/?]+\s*(?:think|thinking|reasoning|reasoning_content)\s*>|<\s*[|｜]\s*(?:\s*\/\s*)?(?:end\s*[▁_\s]*of\s*[▁_\s]*thinking|think|thinking|reasoning)\s*[|｜]\s*>|◁\s*\/\s*think\s*▷/i;
const THINK_SCAN_RE = new RegExp(`(?<open>${THINK_OPEN_RE.source})|(?<close>${THINK_CLOSE_RE.source})`, 'gi');
const PARTIAL_TAG_RE = /<[^<>]{0,64}$/;

export class ThinkTagStreamSplitter {
  constructor() {
    this._buffer = '';
    this._inThink = false;
    this._native = false;
  }

  feedChunk(reasoning = '', content = '') {
    let outReasoning = '';
    let outContent = '';

    if (reasoning) {
      const drained = this._drain();
      outReasoning += drained.reasoning;
      outContent += drained.content;
      this._inThink = true;
      this._native = true;
      outReasoning += String(reasoning);
    }

    if (content) {
      if (this._native) {
        this._native = false;
        this._inThink = false;
      }
      let work = this._buffer + String(content);
      this._buffer = '';
      const partial = PARTIAL_TAG_RE.exec(work);
      if (partial && work.length - partial.index <= 64) {
        this._buffer = work.slice(partial.index);
        work = work.slice(0, partial.index);
      }
      const scanned = this._scan(work);
      outReasoning += scanned.reasoning;
      outContent += scanned.content;
    }

    return { reasoning: outReasoning, content: outContent };
  }

  flush() {
    return this._drain();
  }

  _drain() {
    if (!this._buffer) return { reasoning: '', content: '' };
    const pending = this._buffer;
    this._buffer = '';
    return this._scan(pending);
  }

  _scan(work) {
    if (!work) return { reasoning: '', content: '' };
    let reasoning = '';
    let content = '';
    let pos = 0;
    THINK_SCAN_RE.lastIndex = 0;
    let m;
    while ((m = THINK_SCAN_RE.exec(work)) !== null) {
      const seg = work.slice(pos, m.index);
      if (seg) {
        if (this._inThink) reasoning += seg;
        else content += seg;
      }
      this._inThink = Boolean(m.groups?.open);
      pos = THINK_SCAN_RE.lastIndex;
    }
    const tail = work.slice(pos);
    if (tail) {
      if (this._inThink) reasoning += tail;
      else content += tail;
    }
    return { reasoning, content };
  }
}

function makeAbortError() {
  const err = new Error('Generation aborted by user');
  err.name = 'AbortError';
  return err;
}

async function consumeSseStream(res, onPayload, signal = undefined) {
  if (signal?.aborted) {
    throw makeAbortError();
  }
  if (!res.body || typeof res.body.getReader !== 'function') {
    const raw = await res.text();
    if (signal?.aborted) throw makeAbortError();
    for (const line of raw.split(/\r?\n/)) {
      if (signal?.aborted) throw makeAbortError();
      const trimmed = line.trim();
      if (!trimmed.startsWith('data:')) continue;
      const dataStr = trimmed.slice(5).trim();
      if (!dataStr || dataStr === '[DONE]') continue;
      try {
        await onPayload(JSON.parse(dataStr));
      } catch {
        // ignore malformed chunk
      }
    }
    return;
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';
  const onAbort = () => {
    reader.cancel().catch(() => {});
  };
  if (signal) {
    if (signal.aborted) {
      onAbort();
      throw makeAbortError();
    }
    signal.addEventListener('abort', onAbort, { once: true });
  }

  try {
    while (true) {
      if (signal?.aborted) throw makeAbortError();
      const { value, done } = await reader.read();
      if (signal?.aborted) throw makeAbortError();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let nlIdx;
      while ((nlIdx = buffer.indexOf('\n')) !== -1) {
        if (signal?.aborted) throw makeAbortError();
        const line = buffer.slice(0, nlIdx).trim();
        buffer = buffer.slice(nlIdx + 1);
        if (!line.startsWith('data:')) continue;
        const dataStr = line.slice(5).trim();
        if (!dataStr || dataStr === '[DONE]') continue;
        try {
          await onPayload(JSON.parse(dataStr));
        } catch {
          // ignore keepalive or malformed JSON line
        }
      }
    }

    if (signal?.aborted) throw makeAbortError();
    const tail = (buffer + decoder.decode()).trim();
    if (tail.startsWith('data:')) {
      const dataStr = tail.slice(5).trim();
      if (dataStr && dataStr !== '[DONE]') {
        try {
          await onPayload(JSON.parse(dataStr));
        } catch {
          // ignore
        }
      }
    }
  } finally {
    if (signal) {
      signal.removeEventListener('abort', onAbort);
    }
    try {
      reader.releaseLock();
    } catch {
      // ignore
    }
  }
}

function isEventStreamResponse(res) {
  const ct = String(res.headers?.get?.('content-type') || '').toLowerCase();
  return ct.includes('text/event-stream');
}

// =========================================================================
// Connection Test & Non-Streaming Endpoints
// =========================================================================

export async function testBackendConnection(settings, fetchImpl = fetch) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  assertNotClaudeConfig(cfg);

  if (cfg.backend === 'scholar_navis') {
    const base = trimSlash(cfg.scholarBaseUrl);
    const headers = buildScholarHeaders(cfg, false);

    const stateRes = await fetchImpl(`${base}/api/state`, { headers });
    if (!stateRes.ok) {
      throw new Error(`Scholar Navis 连接失败 (${stateRes.status}): ${await readErrorBody(stateRes)}`);
    }
    const stateData = await stateRes.json().catch(() => ({}));

    const provRes = await fetchImpl(`${base}/api/providers`, { headers });
    if (!provRes.ok) {
      throw new Error(`获取 Scholar Navis 模型失败 (${provRes.status}): ${await readErrorBody(provRes)}`);
    }
    const provData = await provRes.json();
    const providers = Array.isArray(provData?.providers) ? provData.providers : [];
    const activeProvider = providers.find((p) => p.is_active) || providers[0] || null;
    const guiAttached = Boolean(stateData?.gui_attached);
    const modeLabel = guiAttached ? '桌面软件实时联动' : '无头本地 API';
    return {
      ok: true,
      backend: 'scholar_navis',
      guiAttached,
      activeTabId: stateData?.active_tab_id || null,
      providers,
      activeProvider,
      message: `已连接 Scholar Navis（${modeLabel}，可用模型源 ${providers.length} 个）`,
    };
  }

  if (cfg.backend === 'openai') {
    const base = trimSlash(cfg.openaiBaseUrl);
    const headers = {};
    if (cfg.openaiApiKey) headers.Authorization = `Bearer ${cfg.openaiApiKey}`;
    const res = await fetchImpl(`${base}/models`, { headers });
    if (!res.ok) {
      throw new Error(`OpenAI 端点连接失败 (${res.status}): ${await readErrorBody(res)}`);
    }
    const data = await res.json().catch(() => ({}));
    const models = filterClaudeModels(
      Array.isArray(data?.data) ? data.data.map((m) => m.id).filter(Boolean) : []
    );
    return {
      ok: true,
      backend: 'openai',
      models,
      message: `已连接 OpenAI 兼容端点（${models.length ? `发现 ${models.length} 个模型` : '响应正常'}）`,
    };
  }

  if (cfg.backend === 'gemini') {
    if (!cfg.geminiApiKey) {
      throw new Error('请填写 Gemini API Key');
    }
    const base = trimSlash(cfg.geminiBaseUrl);
    const res = await fetchImpl(
      `${base}/v1beta/models?key=${encodeURIComponent(cfg.geminiApiKey)}`
    );
    if (!res.ok) {
      throw new Error(`Gemini 连接失败 (${res.status}): ${await readErrorBody(res)}`);
    }
    const data = await res.json().catch(() => ({}));
    const models = Array.isArray(data?.models)
      ? data.models.map((m) => String(m.name || '').replace(/^models\//, '')).filter(Boolean)
      : [];
    return {
      ok: true,
      backend: 'gemini',
      models,
      message: `已连接 Google Gemini（发现 ${models.length} 个模型）`,
    };
  }

  throw new Error(`未知后端类型: ${cfg.backend}`);
}

// =========================================================================
// Scholar Navis Two-Way Tab Synchronization Helpers
// =========================================================================

export async function fetchScholarTabs(settings, fetchImpl = fetch) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  const base = trimSlash(cfg.scholarBaseUrl);
  const res = await fetchImpl(`${base}/api/chat/tabs`, {
    headers: buildScholarHeaders(cfg, false),
  });
  if (!res.ok) {
    throw new Error(`读取 Scholar Navis 标签页失败 (${res.status}): ${await readErrorBody(res)}`);
  }
  return res.json();
}

export async function createScholarTab(settings, { name = null, webContext = null } = {}, fetchImpl = fetch) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  const base = trimSlash(cfg.scholarBaseUrl);
  const res = await fetchImpl(`${base}/api/chat/tabs`, {
    method: 'POST',
    headers: buildScholarHeaders(cfg, true),
    body: JSON.stringify({ name, web_context: webContext }),
  });
  if (!res.ok) {
    throw new Error(`新建 Scholar Navis 标签页失败 (${res.status}): ${await readErrorBody(res)}`);
  }
  return res.json();
}

export async function fetchScholarTabState(settings, tabId, fetchImpl = fetch) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  const base = trimSlash(cfg.scholarBaseUrl);
  const res = await fetchImpl(`${base}/api/chat/tabs/${encodeURIComponent(tabId)}`, {
    headers: buildScholarHeaders(cfg, false),
  });
  if (!res.ok) {
    throw new Error(`读取对话标签状态失败 (${res.status}): ${await readErrorBody(res)}`);
  }
  return res.json();
}

export async function activateScholarTab(settings, tabId, fetchImpl = fetch) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  const base = trimSlash(cfg.scholarBaseUrl);
  const res = await fetchImpl(`${base}/api/chat/tabs/${encodeURIComponent(tabId)}/activate`, {
    method: 'POST',
    headers: buildScholarHeaders(cfg, false),
  });
  if (!res.ok) {
    throw new Error(`激活 Scholar Navis 标签页失败 (${res.status}): ${await readErrorBody(res)}`);
  }
  return res.json();
}

export async function clearScholarTab(settings, tabId, fetchImpl = fetch) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  const base = trimSlash(cfg.scholarBaseUrl);
  const res = await fetchImpl(`${base}/api/chat/tabs/${encodeURIComponent(tabId)}/clear`, {
    method: 'POST',
    headers: buildScholarHeaders(cfg, false),
  });
  if (!res.ok) {
    throw new Error(`清空对话标签失败 (${res.status}): ${await readErrorBody(res)}`);
  }
  return res.json();
}

export async function saveScholarWebContext(settings, tabId, webContext, fetchImpl = fetch) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  const base = trimSlash(cfg.scholarBaseUrl);
  const res = await fetchImpl(`${base}/api/chat/tabs/${encodeURIComponent(tabId)}/web_context`, {
    method: 'POST',
    headers: buildScholarHeaders(cfg, true),
    body: JSON.stringify({ web_context: webContext }),
  });
  if (!res.ok) {
    throw new Error(`同步网页上下文失败 (${res.status}): ${await readErrorBody(res)}`);
  }
  return res.json();
}

export async function fetchScholarWorkspaceFiles(settings, tabId, optionsOrFetch = {}, maybeFetch = fetch) {
  let scope = 'all';
  let fetchImpl = maybeFetch;
  if (typeof optionsOrFetch === 'function') {
    fetchImpl = optionsOrFetch;
  } else if (optionsOrFetch && typeof optionsOrFetch === 'object' && optionsOrFetch.scope) {
    scope = String(optionsOrFetch.scope);
  }
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  const base = trimSlash(cfg.scholarBaseUrl);
  const query = scope && scope !== 'all' ? `?scope=${encodeURIComponent(scope)}` : '';
  const res = await fetchImpl(
    `${base}/api/chat/tabs/${encodeURIComponent(tabId)}/workspace/files${query}`,
    {
      headers: buildScholarHeaders(cfg, false),
    }
  );
  if (!res.ok) {
    throw new Error(`读取工作区文件失败 (${res.status}): ${await readErrorBody(res)}`);
  }
  return res.json();
}

export async function fetchScholarWorkspaceFile(
  settings,
  tabId,
  { scope = 'output', relativePath } = {},
  fetchImpl = fetch
) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  const base = trimSlash(cfg.scholarBaseUrl);
  const params = new URLSearchParams({
    scope: String(scope || 'output'),
    relative_path: String(relativePath || ''),
  });
  const res = await fetchImpl(
    `${base}/api/chat/tabs/${encodeURIComponent(tabId)}/workspace/file?${params.toString()}`,
    {
      headers: buildScholarHeaders(cfg, false),
    }
  );
  if (!res.ok) {
    throw new Error(`读取工作区文件失败 (${res.status}): ${await readErrorBody(res)}`);
  }
  return res.json();
}

export async function fetchScholarLocalMedia(
  settings,
  { fileUri = '' } = {},
  fetchImpl = fetch
) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  const base = trimSlash(cfg.scholarBaseUrl);
  const params = new URLSearchParams({
    file_uri: String(fileUri || ''),
    mode: 'json',
  });
  const res = await fetchImpl(`${base}/api/media/local?${params.toString()}`, {
    headers: buildScholarHeaders(cfg, false),
  });
  if (!res.ok) {
    throw new Error(`读取本地图片失败 (${res.status}): ${await readErrorBody(res)}`);
  }
  return res.json();
}

export async function importScholarWorkspaceFile(settings, tabId, payload = {}, fetchImpl = fetch) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  const base = trimSlash(cfg.scholarBaseUrl);
  const body = {
    filename: payload.filename,
    content_base64: payload.contentBase64 ?? payload.content_base64 ?? null,
    content_text: payload.contentText ?? payload.content_text ?? null,
    source_url: payload.sourceUrl ?? payload.source_url ?? '',
    content_type: payload.contentType ?? payload.content_type ?? '',
    scope: payload.scope || 'scratch',
    mode: payload.mode || 'overwrite',
  };
  const res = await fetchImpl(
    `${base}/api/chat/tabs/${encodeURIComponent(tabId)}/workspace/import`,
    {
      method: 'POST',
      headers: buildScholarHeaders(cfg, true),
      body: JSON.stringify(body),
    }
  );
  if (!res.ok) {
    throw new Error(`导入文件到工作区失败 (${res.status}): ${await readErrorBody(res)}`);
  }
  return res.json();
}

export async function openScholarWorkspacePath(
  settings,
  tabId,
  { scope = 'output', relativePath = '', fileUri = '', reveal = false } = {},
  fetchImpl = fetch
) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  const base = trimSlash(cfg.scholarBaseUrl);
  const body = {
    scope: String(scope || 'output'),
    relative_path: String(relativePath || ''),
    file_uri: String(fileUri || ''),
    reveal: Boolean(reveal),
  };
  const res = await fetchImpl(
    `${base}/api/chat/tabs/${encodeURIComponent(tabId)}/workspace/open`,
    {
      method: 'POST',
      headers: buildScholarHeaders(cfg, true),
      body: JSON.stringify(body),
    }
  );
  if (!res.ok) {
    throw new Error(`打开本地文件或目录失败 (${res.status}): ${await readErrorBody(res)}`);
  }
  return res.json();
}

function buildScholarTabMessageBody(cfg, payload) {
  const hasSplitFlags =
    payload.useLiteratureTools !== undefined || payload.useOtherTools !== undefined;
  const legacyAcademic = hasSplitFlags
    ? Boolean(payload.useLiteratureTools || payload.useOtherTools || payload.useAcademicAgent)
    : Boolean(payload.useAcademicAgent);

  const body = {
    prompt: payload.prompt,
    display_text: payload.displayText || payload.prompt,
    web_context: payload.webContext ?? null,
    use_academic_agent: legacyAcademic,
    use_external_tools: Boolean(payload.useExternalTools),
    model: cfg.scholarModel || 'default',
  };
  if (payload.useLiteratureTools !== undefined) {
    body.use_literature_tools = Boolean(payload.useLiteratureTools);
  }
  if (payload.useOtherTools !== undefined) {
    body.use_other_tools = Boolean(payload.useOtherTools);
  }
  if (payload.language) {
    body.language = String(payload.language);
  }
  if (Array.isArray(payload.images) && payload.images.length > 0) {
    body.images = payload.images;
  }
  if (cfg.scholarProviderId) body.provider_id = cfg.scholarProviderId;
  return body;
}

export async function sendScholarTabMessage(
  settings,
  tabId,
  {
    prompt,
    displayText = null,
    webContext = null,
    useAcademicAgent = false,
    useLiteratureTools = undefined,
    useOtherTools = undefined,
    useExternalTools = false,
    language = undefined,
  },
  fetchImpl = fetch
) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  const base = trimSlash(cfg.scholarBaseUrl);
  const body = buildScholarTabMessageBody(cfg, {
    prompt,
    displayText,
    webContext,
    useAcademicAgent,
    useLiteratureTools,
    useOtherTools,
    useExternalTools,
    language,
  });

  const res = await fetchImpl(`${base}/api/chat/tabs/${encodeURIComponent(tabId)}/messages`, {
    method: 'POST',
    headers: buildScholarHeaders(cfg, true),
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    throw new Error(`Scholar Navis 标签发送失败 (${res.status}): ${await readErrorBody(res)}`);
  }
  return res.json();
}

export async function cancelScholarTabGeneration(settings, tabId, fetchImpl = fetch) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  const base = trimSlash(cfg.scholarBaseUrl);
  const controller = typeof AbortController === 'function' ? new AbortController() : null;
  const timer = controller ? setTimeout(() => controller.abort(), 5000) : null;
  try {
    const res = await fetchImpl(`${base}/api/chat/tabs/${encodeURIComponent(tabId)}/cancel`, {
      method: 'POST',
      headers: buildScholarHeaders(cfg, true),
      signal: controller?.signal,
    });
    let data = null;
    try {
      data = await res.json();
    } catch {
      data = null;
    }
    return {
      ok: Boolean(res.ok),
      cancelled: Boolean(data?.cancelled ?? res.ok),
      status: res.status || 0,
    };
  } catch (err) {
    return { ok: false, cancelled: false, error: err?.message || String(err) };
  } finally {
    if (timer) clearTimeout(timer);
  }
}

export async function sendScholarTabMessageStream(
  settings,
  tabId,
  payload,
  onChunk = () => {},
  fetchImpl = fetch,
  signal = undefined
) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  const base = trimSlash(cfg.scholarBaseUrl);
  const body = buildScholarTabMessageBody(cfg, payload);

  const res = await fetchImpl(
    `${base}/api/chat/tabs/${encodeURIComponent(tabId)}/messages/stream`,
    {
      method: 'POST',
      headers: {
        ...buildScholarHeaders(cfg, true),
        Accept: 'text/event-stream',
      },
      body: JSON.stringify(body),
      signal,
    }
  );

  // Seamless fallback if an older server doesn't expose /stream or returns JSON
  if (res.status === 404 || res.status === 405) {
    return sendScholarTabMessage(settings, tabId, payload, fetchImpl);
  }
  if (!res.ok) {
    throw new Error(`Scholar Navis 标签发送失败 (${res.status}): ${await readErrorBody(res)}`);
  }
  if (!isEventStreamResponse(res)) {
    return res.json();
  }

  let finalResult = null;
  let streamError = null;
  let streamCancelled = false;
  await consumeSseStream(
    res,
    (ev) => {
      if (!ev || typeof ev !== 'object') return;
      if (ev.event === 'status') {
        onChunk({ type: 'status', phase: ev.phase || 'thinking', detail: ev.detail || '' });
      } else if (ev.event === 'clear_status') {
        onChunk({ type: 'clear_status' });
      } else if (ev.event === 'delta') {
        onChunk({
          type: 'delta',
          reasoning: ev.reasoning || '',
          content: ev.content || '',
        });
      } else if (ev.event === 'done') {
        finalResult = ev.result || null;
      } else if (ev.event === 'cancelled') {
        streamCancelled = true;
      } else if (ev.event === 'error') {
        streamError = ev.error || 'Scholar Navis 生成失败';
      }
    },
    signal
  );

  if (streamCancelled || signal?.aborted) {
    throw makeAbortError();
  }

  if (streamError) {
    throw new Error(streamError);
  }
  if (!finalResult) {
    throw new Error('Scholar Navis 流式响应意外中断');
  }
  return finalResult;
}

function toGeminiParts(content) {
  if (!Array.isArray(content)) {
    return [{ text: String(content || '') }];
  }
  const parts = [];
  for (const item of content) {
    if (!item || typeof item !== 'object') continue;
    if (item.type === 'text') {
      parts.push({ text: String(item.text || '') });
    } else if (item.type === 'image_url' && item.image_url?.url) {
      const url = String(item.image_url.url);
      const match = /^data:(image\/[a-zA-Z0-9.+-]+);base64,(.+)$/i.exec(url);
      if (match) {
        parts.push({ inlineData: { mimeType: match[1].toLowerCase(), data: match[2] } });
      }
    }
  }
  return parts.length ? parts : [{ text: '' }];
}

function buildGeminiPayload(messages, temperature) {
  const systemParts = [];
  const contents = [];
  for (const msg of messages) {
    if (msg.role === 'system') {
      systemParts.push({ text: String(msg.content || '') });
    } else {
      contents.push({
        role: msg.role === 'assistant' ? 'model' : 'user',
        parts: toGeminiParts(msg.content),
      });
    }
  }

  const payload = {
    contents,
    generationConfig: {
      temperature,
    },
  };
  if (systemParts.length > 0) {
    payload.systemInstruction = { parts: systemParts };
  }
  return payload;
}

export async function requestChatCompletionStream(
  settings,
  messages,
  options = {},
  onChunk = () => {},
  fetchImpl = fetch
) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  assertNotClaudeConfig(cfg);
  const temperature = options.temperature ?? cfg.temperature ?? 0.2;
  const splitter = new ThinkTagStreamSplitter();

  if (cfg.backend === 'scholar_navis') {
    const base = trimSlash(cfg.scholarBaseUrl);
    const headers = {
      ...buildScholarHeaders(cfg, true),
      Accept: 'text/event-stream',
    };
    const body = {
      model: cfg.scholarModel || 'default',
      messages,
      stream: true,
      temperature,
      kb_id: 'none',
      use_academic_agent: false,
      use_external_tools: false,
      force_translate: false,
    };
    if (cfg.scholarProviderId) body.provider_id = cfg.scholarProviderId;

    const res = await fetchImpl(`${base}/v1/chat/completions`, {
      method: 'POST',
      headers,
      body: JSON.stringify(body),
      signal: options.signal,
    });
    if (!res.ok) {
      throw new Error(`Scholar Navis 请求失败 (${res.status}): ${await readErrorBody(res)}`);
    }
    if (!isEventStreamResponse(res)) {
      const data = await res.json();
      const content = data?.choices?.[0]?.message?.content;
      if (!content) throw new Error('Scholar Navis 返回为空');
      const split = splitter.feedChunk(data?.choices?.[0]?.message?.reasoning_content || '', content);
      const tail = splitter.flush();
      onChunk({
        type: 'delta',
        reasoning: split.reasoning + tail.reasoning,
        content: split.content + tail.content,
      });
      return content;
    }

    let fullContent = '';
    await consumeSseStream(
      res,
      (ev) => {
        const delta = ev?.choices?.[0]?.delta || {};
        const r = delta.reasoning_content || delta.reasoning || '';
        const c = delta.content || '';
        if (!r && !c) return;
        const out = splitter.feedChunk(r, c);
        if (out.content) fullContent += out.content;
        if (out.reasoning || out.content) {
          onChunk({ type: 'delta', reasoning: out.reasoning, content: out.content });
        }
      },
      options.signal
    );
    const tail = splitter.flush();
    if (tail.content) fullContent += tail.content;
    if (tail.reasoning || tail.content) {
      onChunk({ type: 'delta', reasoning: tail.reasoning, content: tail.content });
    }
    if (!fullContent) throw new Error('Scholar Navis 返回为空');
    return fullContent;
  }

  if (cfg.backend === 'openai') {
    const base = trimSlash(cfg.openaiBaseUrl);
    const headers = {
      'Content-Type': 'application/json',
      Accept: 'text/event-stream',
    };
    if (cfg.openaiApiKey) headers.Authorization = `Bearer ${cfg.openaiApiKey}`;

    const res = await fetchImpl(`${base}/chat/completions`, {
      method: 'POST',
      headers,
      body: JSON.stringify({
        model: cfg.openaiModel || 'gpt-4o-mini',
        messages,
        stream: true,
        temperature,
      }),
      signal: options.signal,
    });
    if (!res.ok) {
      throw new Error(`OpenAI API 请求失败 (${res.status}): ${await readErrorBody(res)}`);
    }

    if (!isEventStreamResponse(res)) {
      const data = await res.json();
      const content = data?.choices?.[0]?.message?.content;
      if (!content) throw new Error('OpenAI API 返回为空');
      const split = splitter.feedChunk(data?.choices?.[0]?.message?.reasoning_content || '', content);
      const tail = splitter.flush();
      onChunk({
        type: 'delta',
        reasoning: split.reasoning + tail.reasoning,
        content: split.content + tail.content,
      });
      return content;
    }

    let fullContent = '';
    await consumeSseStream(
      res,
      (ev) => {
        const delta = ev?.choices?.[0]?.delta || {};
        const r = delta.reasoning_content || delta.reasoning || '';
        const c = delta.content || '';
        if (!r && !c) return;
        const out = splitter.feedChunk(r, c);
        if (out.content) fullContent += out.content;
        if (out.reasoning || out.content) {
          onChunk({ type: 'delta', reasoning: out.reasoning, content: out.content });
        }
      },
      options.signal
    );
    const tail = splitter.flush();
    if (tail.content) fullContent += tail.content;
    if (tail.reasoning || tail.content) {
      onChunk({ type: 'delta', reasoning: tail.reasoning, content: tail.content });
    }
    if (!fullContent) throw new Error('OpenAI API 返回为空');
    return fullContent;
  }

  if (cfg.backend === 'gemini') {
    if (!cfg.geminiApiKey) throw new Error('未配置 Gemini API Key');
    const base = trimSlash(cfg.geminiBaseUrl);
    const model = String(cfg.geminiModel || 'gemini-2.5-flash').replace(/^models\//, '');
    const payload = buildGeminiPayload(messages, temperature);

    const res = await fetchImpl(
      `${base}/v1beta/models/${encodeURIComponent(model)}:streamGenerateContent?alt=sse&key=${encodeURIComponent(
        cfg.geminiApiKey
      )}`,
      {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Accept: 'text/event-stream',
        },
        body: JSON.stringify(payload),
        signal: options.signal,
      }
    );
    if (!res.ok) {
      throw new Error(`Gemini API 请求失败 (${res.status}): ${await readErrorBody(res)}`);
    }

    if (!isEventStreamResponse(res)) {
      const data = await res.json();
      const parts = data?.candidates?.[0]?.content?.parts || [];
      const reasoning = parts
        .filter((p) => p.thought && typeof p.text === 'string')
        .map((p) => p.text)
        .join('');
      const text = parts
        .filter((p) => !p.thought && typeof p.text === 'string')
        .map((p) => p.text)
        .join('\n')
        .trim();
      if (!text) throw new Error('Gemini API 返回为空');
      onChunk({ type: 'delta', reasoning, content: text });
      return text;
    }

    let fullText = '';
    await consumeSseStream(
      res,
      (ev) => {
        const parts = ev?.candidates?.[0]?.content?.parts || [];
        let r = '';
        let c = '';
        for (const p of parts) {
          if (typeof p?.text !== 'string' || !p.text) continue;
          if (p.thought) r += p.text;
          else c += p.text;
        }
        if (c) fullText += c;
        if (r || c) {
          onChunk({ type: 'delta', reasoning: r, content: c });
        }
      },
      options.signal
    );
    if (!fullText.trim()) throw new Error('Gemini API 返回为空');
    return fullText;
  }

  throw new Error(`未知后端类型: ${cfg.backend}`);
}

export async function requestChatCompletion(settings, messages, options = {}, fetchImpl = fetch) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  assertNotClaudeConfig(cfg);
  const temperature = options.temperature ?? cfg.temperature ?? 0.2;

  if (cfg.backend === 'scholar_navis') {
    const base = trimSlash(cfg.scholarBaseUrl);
    const headers = buildScholarHeaders(cfg, true);

    const body = {
      model: cfg.scholarModel || 'default',
      messages,
      stream: false,
      temperature,
      kb_id: 'none',
      use_academic_agent: false,
      use_external_tools: false,
      force_translate: false,
    };
    if (cfg.scholarProviderId) {
      body.provider_id = cfg.scholarProviderId;
    }

    const res = await fetchImpl(`${base}/v1/chat/completions`, {
      method: 'POST',
      headers,
      body: JSON.stringify(body),
      signal: options.signal,
    });
    if (!res.ok) {
      throw new Error(`Scholar Navis 请求失败 (${res.status}): ${await readErrorBody(res)}`);
    }
    const data = await res.json();
    const content = data?.choices?.[0]?.message?.content;
    if (!content) throw new Error('Scholar Navis 返回为空');
    return content;
  }

  if (cfg.backend === 'openai') {
    const base = trimSlash(cfg.openaiBaseUrl);
    const headers = { 'Content-Type': 'application/json' };
    if (cfg.openaiApiKey) headers.Authorization = `Bearer ${cfg.openaiApiKey}`;

    const res = await fetchImpl(`${base}/chat/completions`, {
      method: 'POST',
      headers,
      body: JSON.stringify({
        model: cfg.openaiModel || 'gpt-4o-mini',
        messages,
        stream: false,
        temperature,
      }),
    });
    if (!res.ok) {
      throw new Error(`OpenAI API 请求失败 (${res.status}): ${await readErrorBody(res)}`);
    }
    const data = await res.json();
    const content = data?.choices?.[0]?.message?.content;
    if (!content) throw new Error('OpenAI API 返回为空');
    return content;
  }

  if (cfg.backend === 'gemini') {
    if (!cfg.geminiApiKey) throw new Error('未配置 Gemini API Key');
    const base = trimSlash(cfg.geminiBaseUrl);
    const model = String(cfg.geminiModel || 'gemini-2.5-flash').replace(/^models\//, '');
    const payload = buildGeminiPayload(messages, temperature);

    const res = await fetchImpl(
      `${base}/v1beta/models/${encodeURIComponent(model)}:generateContent?key=${encodeURIComponent(cfg.geminiApiKey)}`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }
    );
    if (!res.ok) {
      throw new Error(`Gemini API 请求失败 (${res.status}): ${await readErrorBody(res)}`);
    }
    const data = await res.json();
    const parts = data?.candidates?.[0]?.content?.parts || [];
    const text = parts
      .filter((p) => !p.thought && typeof p.text === 'string')
      .map((p) => p.text)
      .join('\n')
      .trim();
    if (!text) throw new Error('Gemini API 返回为空');
    return text;
  }

  throw new Error(`未知后端类型: ${cfg.backend}`);
}

// =========================================================================
// Paywalled / Non-OA In-Turn Full-Text Bridge Endpoints
// =========================================================================
export async function fetchPendingFulltext(settings, tabId = null, fetchImpl = fetch) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  const base = trimSlash(cfg.scholarBaseUrl);
  const url = tabId
    ? `${base}/api/chat/tabs/${encodeURIComponent(tabId)}/fulltext/pending`
    : `${base}/api/fulltext/pending`;
  const res = await fetchImpl(url, {
    headers: buildScholarHeaders(cfg, false),
  });
  if (!res.ok) {
    throw new Error(`获取待补全文列表失败 (${res.status}): ${await readErrorBody(res)}`);
  }
  return res.json();
}

export async function submitScholarFulltext(settings, tabId, payload = {}, fetchImpl = fetch) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  const base = trimSlash(cfg.scholarBaseUrl);
  const body = {
    request_id: payload.requestId || null,
    doi: payload.doi || '',
    title: payload.title || '',
    source_url: payload.sourceUrl || '',
    filename: payload.filename || '',
  };
  if (payload.contentBase64 != null) {
    body.content_base64 = payload.contentBase64;
  } else if (payload.contentText != null) {
    body.content_text = payload.contentText;
  }
  const res = await fetchImpl(
    `${base}/api/chat/tabs/${encodeURIComponent(tabId)}/fulltext/submit`,
    {
      method: 'POST',
      headers: buildScholarHeaders(cfg, true),
      body: JSON.stringify(body),
    }
  );
  if (!res.ok) {
    throw new Error(`提交全文失败 (${res.status}): ${await readErrorBody(res)}`);
  }
  return res.json();
}

export async function cancelScholarFulltext(settings, tabId, options = {}, fetchImpl = fetch) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  const base = trimSlash(cfg.scholarBaseUrl);
  const res = await fetchImpl(
    `${base}/api/chat/tabs/${encodeURIComponent(tabId)}/fulltext/cancel`,
    {
      method: 'POST',
      headers: buildScholarHeaders(cfg, true),
      body: JSON.stringify({
        request_id: options.requestId || null,
        skip_all: Boolean(options.skipAll),
        reason: options.reason || 'skipped from browser extension',
      }),
    }
  );
  if (!res.ok) {
    throw new Error(`取消全文请求失败 (${res.status}): ${await readErrorBody(res)}`);
  }
  return res.json();
}

// =========================================================================
// External Read-Only File Authorization Bridge (Desktop <-> Extension Sync)
// =========================================================================
export async function fetchPendingExternalRead(settings, tabId = null, fetchImpl = fetch) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  const base = trimSlash(cfg.scholarBaseUrl);
  const query = tabId ? `?tab_id=${encodeURIComponent(tabId)}` : '';
  const res = await fetchImpl(`${base}/api/external-read/pending${query}`, {
    headers: buildScholarHeaders(cfg, false),
  });
  if (!res.ok) {
    throw new Error(`获取只读授权列表失败 (${res.status}): ${await readErrorBody(res)}`);
  }
  return res.json();
}

export async function respondExternalRead(
  settings,
  tabId,
  { requestId = null, approved = false, scope = 'once' } = {},
  fetchImpl = fetch
) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  const base = trimSlash(cfg.scholarBaseUrl);
  const res = await fetchImpl(
    `${base}/api/chat/tabs/${encodeURIComponent(tabId)}/external-read/respond`,
    {
      method: 'POST',
      headers: buildScholarHeaders(cfg, true),
      body: JSON.stringify({
        request_id: requestId || null,
        approved: Boolean(approved),
        scope: String(scope || (approved ? 'once' : 'denied')),
      }),
    }
  );
  if (!res.ok) {
    throw new Error(`提交只读授权决定失败 (${res.status}): ${await readErrorBody(res)}`);
  }
  return res.json();
}

export async function revokeExternalReadGrant(
  settings,
  tabId,
  { grantId = null } = {},
  fetchImpl = fetch
) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  const base = trimSlash(cfg.scholarBaseUrl);
  const res = await fetchImpl(
    `${base}/api/chat/tabs/${encodeURIComponent(tabId)}/external-read/revoke`,
    {
      method: 'POST',
      headers: buildScholarHeaders(cfg, true),
      body: JSON.stringify({
        grant_id: grantId || null,
      }),
    }
  );
  if (!res.ok) {
    throw new Error(`撤销只读授权失败 (${res.status}): ${await readErrorBody(res)}`);
  }
  return res.json();
}
