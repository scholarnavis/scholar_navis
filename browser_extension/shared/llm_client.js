// Unified LLM & Scholar Navis Tab Sync Client

export const DEFAULT_LLM_SETTINGS = {
  backend: 'scholar_navis', // 'scholar_navis' | 'openai' | 'gemini'
  scholarBaseUrl: 'http://127.0.0.1:8000',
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

export async function testBackendConnection(settings, fetchImpl = fetch) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };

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
    const modeLabel = guiAttached ? '桌面 GUI 实时联动' : '无头本地 API';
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
    const models = Array.isArray(data?.data) ? data.data.map((m) => m.id).filter(Boolean) : [];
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

export async function sendScholarTabMessage(
  settings,
  tabId,
  {
    prompt,
    displayText = null,
    webContext = null,
    useAcademicAgent = false,
    useExternalTools = false,
  },
  fetchImpl = fetch
) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
  const base = trimSlash(cfg.scholarBaseUrl);
  const body = {
    prompt,
    display_text: displayText || prompt,
    web_context: webContext,
    use_academic_agent: Boolean(useAcademicAgent),
    use_external_tools: Boolean(useExternalTools),
    model: cfg.scholarModel || 'default',
  };
  if (cfg.scholarProviderId) body.provider_id = cfg.scholarProviderId;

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

export async function requestChatCompletion(settings, messages, options = {}, fetchImpl = fetch) {
  const cfg = { ...DEFAULT_LLM_SETTINGS, ...settings };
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

    const systemParts = [];
    const contents = [];
    for (const msg of messages) {
      if (msg.role === 'system') {
        systemParts.push({ text: String(msg.content || '') });
      } else {
        contents.push({
          role: msg.role === 'assistant' ? 'model' : 'user',
          parts: [{ text: String(msg.content || '') }],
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
