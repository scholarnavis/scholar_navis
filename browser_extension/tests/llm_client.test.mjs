import test from 'node:test';
import assert from 'node:assert/strict';

import {
  DEFAULT_LLM_SETTINGS,
  ThinkTagStreamSplitter,
  activateScholarTab,
  cancelScholarFulltext,
  cancelScholarTabGeneration,
  clearScholarTab,
  createScholarTab,
  fetchPendingExternalRead,
  fetchPendingFulltext,
  fetchScholarLocalMedia,
  fetchScholarTabState,
  fetchScholarTabs,
  fetchScholarWorkspaceFile,
  fetchScholarWorkspaceFiles,
  importScholarWorkspaceFile,
  openScholarWorkspacePath,
  requestChatCompletion,
  requestChatCompletionStream,
  respondExternalRead,
  revokeExternalReadGrant,
  saveScholarWebContext,
  sendScholarTabMessage,
  sendScholarTabMessageStream,
  submitScholarFulltext,
  testBackendConnection,
} from '../shared/llm_client.js';

function makeSseResponse(lines) {
  const encoder = new TextEncoder();
  const body = new ReadableStream({
    start(controller) {
      for (const chunk of lines) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
  return {
    ok: true,
    status: 200,
    headers: new Headers({ 'content-type': 'text/event-stream; charset=utf-8' }),
    body,
  };
}

test('DEFAULT_LLM_SETTINGS uses port 48600', () => {
  assert.equal(DEFAULT_LLM_SETTINGS.scholarBaseUrl, 'http://127.0.0.1:48600');
});

test('llm_client supports Scholar Navis local HTTP API with academic loop disabled', async () => {
  const calls = [];
  const mockFetch = async (url, init = {}) => {
    calls.push({ url, init });
    if (url.endsWith('/api/state')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({ mcp_tools: 3, gui_attached: true, active_tab_id: 'tab-1' }),
      };
    }
    if (url.endsWith('/api/providers')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          providers: [{ id: 'p1', name: 'DeepSeek', is_active: true, current_model: 'deepseek-chat' }],
        }),
      };
    }
    if (url.endsWith('/v1/chat/completions')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({ choices: [{ message: { content: '{"reply":"ok"}' } }] }),
      };
    }
    throw new Error(`Unexpected URL ${url}`);
  };

  const conn = await testBackendConnection(
    { backend: 'scholar_navis', scholarBaseUrl: 'http://127.0.0.1:48600/' },
    mockFetch
  );
  assert.equal(conn.ok, true);
  assert.equal(conn.guiAttached, true);
  assert.equal(conn.activeTabId, 'tab-1');
  assert.equal(conn.activeProvider.id, 'p1');
  assert.match(conn.message, /桌面软件实时联动/);

  const out = await requestChatCompletion(
    { backend: 'scholar_navis', scholarBaseUrl: 'http://127.0.0.1:48600', scholarProviderId: 'p1' },
    [{ role: 'user', content: 'hi' }],
    {},
    mockFetch
  );
  assert.equal(out, '{"reply":"ok"}');
  const chatCall = calls.find((c) => c.url.endsWith('/v1/chat/completions'));
  const sentBody = JSON.parse(chatCall.init.body);
  assert.equal(sentBody.use_academic_agent, false);
  assert.equal(sentBody.use_external_tools, false);
  assert.equal(sentBody.kb_id, 'none');
  assert.equal(sentBody.provider_id, 'p1');
});

test('llm_client Scholar Navis two-way tab sync endpoints format split tool flags and language properly', async () => {
  const calls = [];
  const settings = {
    backend: 'scholar_navis',
    scholarBaseUrl: 'http://127.0.0.1:48600/',
    scholarApiKey: 'secret-token',
    scholarProviderId: 'p1',
    scholarModel: 'deepseek-chat',
  };

  const mockFetch = async (url, init = {}) => {
    calls.push({ url, method: init.method || 'GET', headers: init.headers || {}, body: init.body ? JSON.parse(init.body) : null });
    if (url.endsWith('/api/chat/tabs') && (!init.method || init.method === 'GET')) {
      return { ok: true, status: 200, json: async () => ({ gui_attached: true, active_tab_id: 't1', tabs: [] }) };
    }
    if (url.endsWith('/api/chat/tabs') && init.method === 'POST') {
      return { ok: true, status: 200, json: async () => ({ id: 't2', name: 'CottonGen', is_active: true }) };
    }
    if (url.endsWith('/api/chat/tabs/t2') && (!init.method || init.method === 'GET')) {
      return { ok: true, status: 200, json: async () => ({ id: 't2', sync_version: 2, messages: [] }) };
    }
    if (url.endsWith('/api/chat/tabs/t2/activate')) {
      return { ok: true, status: 200, json: async () => ({ ok: true, tab_id: 't2' }) };
    }
    if (url.endsWith('/api/chat/tabs/t2/clear')) {
      return { ok: true, status: 200, json: async () => ({ ok: true, tab_id: 't2' }) };
    }
    if (url.endsWith('/api/chat/tabs/t2/web_context')) {
      return { ok: true, status: 200, json: async () => ({ ok: true, tab_id: 't2', sync_version: 3 }) };
    }
    if (url.endsWith('/api/chat/tabs/t2/messages')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({ ok: true, status: 'done', tab_id: 't2', sync_version: 4, message: { role: 'assistant', content: 'done' } }),
      };
    }
    throw new Error(`Unexpected sync URL ${url}`);
  };

  const listed = await fetchScholarTabs(settings, mockFetch);
  assert.equal(listed.gui_attached, true);

  const created = await createScholarTab(settings, { name: 'CottonGen', webContext: { topUrl: 'https://www.cottongen.org' } }, mockFetch);
  assert.equal(created.id, 't2');

  const tabState = await fetchScholarTabState(settings, 't2', mockFetch);
  assert.equal(tabState.sync_version, 2);

  await activateScholarTab(settings, 't2', mockFetch);
  await saveScholarWebContext(settings, 't2', { topUrl: 'https://www.cottongen.org/blast' }, mockFetch);

  const msgRes = await sendScholarTabMessage(
    settings,
    't2',
    {
      prompt: 'Which BLAST library should I select?',
      webContext: { topUrl: 'https://www.cottongen.org/blast' },
      useLiteratureTools: false,
      useOtherTools: true,
      useExternalTools: false,
      language: 'en',
    },
    mockFetch
  );
  assert.equal(msgRes.ok, true);
  assert.equal(msgRes.sync_version, 4);

  const sendCall = calls.find((c) => c.url.endsWith('/api/chat/tabs/t2/messages'));
  assert.equal(sendCall.headers.Authorization, 'Bearer secret-token');
  assert.equal(sendCall.body.use_academic_agent, true);
  assert.equal(sendCall.body.use_literature_tools, false);
  assert.equal(sendCall.body.use_other_tools, true);
  assert.equal(sendCall.body.language, 'en');
  assert.equal(sendCall.body.provider_id, 'p1');
  assert.equal(sendCall.body.model, 'deepseek-chat');

  await clearScholarTab(settings, 't2', mockFetch);
  assert.equal(calls[calls.length - 1].url.endsWith('/api/chat/tabs/t2/clear'), true);
});

test('llm_client formats OpenAI and Gemini REST payloads properly', async () => {
  let lastPayload = null;
  const mockFetch = async (url, init = {}) => {
    lastPayload = { url, body: init.body ? JSON.parse(init.body) : null };
    if (url.includes('generativelanguage.googleapis.com')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          candidates: [{ content: { parts: [{ thought: true, text: 'x' }, { text: 'gemini-ok' }] } }],
        }),
      };
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({ choices: [{ message: { content: 'openai-ok' } }] }),
    };
  };

  const oa = await requestChatCompletion(
    { backend: 'openai', openaiBaseUrl: 'https://api.example.com/v1', openaiApiKey: 'k1', openaiModel: 'm1' },
    [{ role: 'user', content: 'hello' }],
    {},
    mockFetch
  );
  assert.equal(oa, 'openai-ok');
  assert.equal(lastPayload.body.model, 'm1');

  const gm = await requestChatCompletion(
    { backend: 'gemini', geminiApiKey: 'gk', geminiModel: 'gemini-2.5-flash' },
    [
      { role: 'system', content: 'sys rule' },
      { role: 'user', content: 'hello' },
    ],
    {},
    mockFetch
  );
  assert.equal(gm, 'gemini-ok');
  assert.equal(lastPayload.body.systemInstruction.parts[0].text, 'sys rule');
  assert.equal(lastPayload.body.contents[0].role, 'user');
});

test('ThinkTagStreamSplitter handles partial tags and native reasoning', () => {
  const splitter = new ThinkTagStreamSplitter();
  const a = splitter.feedChunk('', '<thi');
  const b = splitter.feedChunk('', 'nk>分析页面</thi');
  const c = splitter.feedChunk('', 'nk>最终结果');
  const d = splitter.flush();

  const reasoning = a.reasoning + b.reasoning + c.reasoning + d.reasoning;
  const content = a.content + b.content + c.content + d.content;
  assert.equal(reasoning, '分析页面');
  assert.equal(content, '最终结果');

  const native = splitter.feedChunk('原生推理', '');
  const ans = splitter.feedChunk('', '正文');
  assert.equal(native.reasoning, '原生推理');
  assert.equal(ans.content, '正文');
});

test('requestChatCompletionStream supports OpenAI SSE, Gemini SSE, and JSON fallback', async () => {
  // 1. OpenAI SSE with reasoning_content + <think> tags + final answer
  const openaiSse = makeSseResponse([
    'data: {"choices":[{"delta":{"reasoning_content":"step1 "}}]}\n\n',
    'data: {"choices":[{"delta":{"content":"<think>step2</think>hello "}}]}\n\n',
    'data: {"choices":[{"delta":{"content":"world"}}]}\n\n',
    'data: [DONE]\n\n',
  ]);
  const oaEvents = [];
  const oaText = await requestChatCompletionStream(
    { backend: 'openai', openaiBaseUrl: 'https://api.example.com/v1', openaiApiKey: 'k1', openaiModel: 'm1' },
    [{ role: 'user', content: 'hi' }],
    {},
    (ev) => oaEvents.push(ev),
    async () => openaiSse
  );
  assert.equal(oaText, 'hello world');
  assert.equal(oaEvents.map((e) => e.reasoning || '').join(''), 'step1 step2');
  assert.equal(oaEvents.map((e) => e.content || '').join(''), 'hello world');

  // 2. Gemini SSE with thought parts
  let geminiUrl = '';
  const geminiSse = makeSseResponse([
    'data: {"candidates":[{"content":{"parts":[{"thought":true,"text":"plan "}]}}]}\n\n',
    'data: {"candidates":[{"content":{"parts":[{"text":"gemini-stream"}]}}]}\n\n',
  ]);
  const gmEvents = [];
  const gmText = await requestChatCompletionStream(
    { backend: 'gemini', geminiApiKey: 'gk', geminiModel: 'gemini-2.5-flash' },
    [{ role: 'user', content: 'hi' }],
    {},
    (ev) => gmEvents.push(ev),
    async (url) => {
      geminiUrl = url;
      return geminiSse;
    }
  );
  assert.match(geminiUrl, /:streamGenerateContent\?alt=sse/);
  assert.equal(gmText, 'gemini-stream');
  assert.equal(gmEvents.map((e) => e.reasoning || '').join(''), 'plan ');

  // 3. Non-SSE JSON fallback when upstream ignores stream=true
  const fallbackEvents = [];
  const fbText = await requestChatCompletionStream(
    { backend: 'openai', openaiBaseUrl: 'https://api.example.com/v1', openaiApiKey: 'k1', openaiModel: 'm1' },
    [{ role: 'user', content: 'hi' }],
    {},
    (ev) => fallbackEvents.push(ev),
    async () => ({
      ok: true,
      status: 200,
      headers: new Headers({ 'content-type': 'application/json' }),
      json: async () => ({ choices: [{ message: { content: 'json-fallback' } }] }),
    })
  );
  assert.equal(fbText, 'json-fallback');
  assert.equal(fallbackEvents.map((e) => e.content || '').join(''), 'json-fallback');
});

test('sendScholarTabMessageStream handles SSE chunks and 404 fallback', async () => {
  const settings = {
    backend: 'scholar_navis',
    scholarBaseUrl: 'http://127.0.0.1:48600',
  };
  const sseChunks = [];
  const res = await sendScholarTabMessageStream(
    settings,
    'tab-1',
    { prompt: 'hi', useLiteratureTools: false, useOtherTools: true, language: 'zh' },
    (ev) => sseChunks.push(ev),
    async () =>
      makeSseResponse([
        'data: {"event":"status","phase":"thinking"}\n\n',
        'data: {"event":"delta","reasoning":"分析","content":""}\n\n',
        'data: {"event":"delta","reasoning":"","content":"回答"}\n\n',
        'data: {"event":"done","result":{"ok":true,"sync_version":5,"message":{"role":"assistant","content":"回答"}}}\n\n',
      ])
  );
  assert.equal(res.ok, true);
  assert.equal(res.sync_version, 5);
  assert.equal(sseChunks[0].type, 'status');
  assert.equal(sseChunks[1].reasoning, '分析');
  assert.equal(sseChunks[2].content, '回答');

  // 404 on /messages/stream seamlessly falls back to /messages
  const calls = [];
  const fbRes = await sendScholarTabMessageStream(
    settings,
    'tab-1',
    { prompt: 'hi' },
    () => {},
    async (url) => {
      calls.push(url);
      if (url.endsWith('/messages/stream')) {
        return { ok: false, status: 404, headers: new Headers(), text: async () => 'Not Found' };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({ ok: true, sync_version: 6, message: { role: 'assistant', content: 'legacy' } }),
      };
    }
  );
  assert.equal(calls.length, 2);
  assert.equal(fbRes.sync_version, 6);
});

test('llm_client workspace import & listing helpers target /workspace endpoints cleanly', async () => {
  const calls = [];
  const settings = {
    backend: 'scholar_navis',
    scholarBaseUrl: 'http://127.0.0.1:48600/',
    scholarApiKey: 'ws-key',
  };
  const mockFetch = async (url, init = {}) => {
    calls.push({ url, method: init.method || 'GET', headers: init.headers || {}, body: init.body ? JSON.parse(init.body) : null });
    if (url.includes('/workspace/import')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          file: { relative_path: 'inputs/table.csv', filename: 'table.csv' },
          imported_files: [{ relative_path: 'inputs/table.csv' }],
        }),
      };
    }
    if (url.includes('/workspace/files')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({ ok: true, files: { scratch: [], output: [] }, imported_files: [] }),
      };
    }
    throw new Error(`Unexpected URL: ${url}`);
  };

  const impRes = await importScholarWorkspaceFile(
    settings,
    'tab-ws',
    {
      filename: 'table.csv',
      contentText: 'a,b\n1,2\n',
      sourceUrl: 'https://example.org/page',
      contentType: 'text/csv',
      mode: 'append',
    },
    mockFetch
  );
  assert.equal(impRes.ok, true);
  assert.equal(impRes.file.relative_path, 'inputs/table.csv');
  assert.equal(calls[0].method, 'POST');
  assert.equal(calls[0].headers.Authorization, 'Bearer ws-key');
  assert.equal(calls[0].body.filename, 'table.csv');
  assert.equal(calls[0].body.scope, 'scratch');
  assert.equal(calls[0].body.mode, 'append');

  const listAll = await fetchScholarWorkspaceFiles(settings, 'tab-ws', mockFetch);
  assert.equal(listAll.ok, true);
  assert.equal(calls[1].url, 'http://127.0.0.1:48600/api/chat/tabs/tab-ws/workspace/files');

  const listScratch = await fetchScholarWorkspaceFiles(settings, 'tab-ws', { scope: 'scratch' }, mockFetch);
  assert.equal(listScratch.ok, true);
  assert.equal(calls[2].url, 'http://127.0.0.1:48600/api/chat/tabs/tab-ws/workspace/files?scope=scratch');
});

test('llm_client openScholarWorkspacePath targets POST /workspace/open cleanly', async () => {
  const seen = [];
  const res = await openScholarWorkspacePath(
    {
      backend: 'scholar_navis',
      scholarBaseUrl: 'http://127.0.0.1:48600/',
      scholarApiKey: 'open-key',
    },
    'tab-open',
    { scope: 'output', relativePath: 'report.csv', reveal: true },
    async (url, init = {}) => {
      seen.push({ url, method: init.method, body: JSON.parse(init.body) });
      return { ok: true, status: 200, json: async () => ({ ok: true, is_dir: false }) };
    }
  );
  assert.equal(res.ok, true);
  assert.equal(seen[0].url, 'http://127.0.0.1:48600/api/chat/tabs/tab-open/workspace/open');
  assert.equal(seen[0].method, 'POST');
  assert.deepEqual(seen[0].body, {
    scope: 'output',
    relative_path: 'report.csv',
    file_uri: '',
    reveal: true,
  });
});

test('llm_client external read-only authorization helpers hit pending/respond/revoke endpoints cleanly', async () => {
  const seen = [];
  const settings = {
    backend: 'scholar_navis',
    scholarBaseUrl: 'http://127.0.0.1:48600/',
    scholarApiKey: 'ext-key',
  };
  const mockFetch = async (url, init = {}) => {
    seen.push({ url, method: init.method || 'GET', body: init.body ? JSON.parse(init.body) : null });
    return { ok: true, status: 200, json: async () => ({ ok: true, pending: [], grants: [] }) };
  };

  await fetchPendingExternalRead(settings, 'tab-ext', mockFetch);
  await respondExternalRead(
    settings,
    'tab-ext',
    { requestId: 'er_1', approved: true, scope: 'session_dir' },
    mockFetch
  );
  await revokeExternalReadGrant(settings, 'tab-ext', { grantId: 'gr_1' }, mockFetch);

  assert.equal(seen[0].url, 'http://127.0.0.1:48600/api/external-read/pending?tab_id=tab-ext');
  assert.equal(seen[0].method, 'GET');
  assert.equal(seen[1].url, 'http://127.0.0.1:48600/api/chat/tabs/tab-ext/external-read/respond');
  assert.deepEqual(seen[1].body, { request_id: 'er_1', approved: true, scope: 'session_dir' });
  assert.equal(seen[2].url, 'http://127.0.0.1:48600/api/chat/tabs/tab-ext/external-read/revoke');
  assert.deepEqual(seen[2].body, { grant_id: 'gr_1' });
});

test('llm_client fetchScholarWorkspaceFile encodes scope/path and handles errors', async () => {
  const seen = [];
  const settings = {
    backend: 'scholar_navis',
    scholarBaseUrl: 'http://127.0.0.1:48600/',
    scholarApiKey: 'ws-key',
  };
  const res = await fetchScholarWorkspaceFile(
    settings,
    'tab-ws',
    { scope: 'output', relativePath: 'plots/fig 1.svg' },
    async (url, init = {}) => {
      seen.push({ url, headers: init.headers || {} });
      return {
        ok: true,
        status: 200,
        json: async () => ({ ok: true, filename: 'fig 1.svg', content_text: '<svg/>' }),
      };
    }
  );
  assert.equal(res.ok, true);
  assert.equal(res.filename, 'fig 1.svg');
  assert.equal(seen[0].headers.Authorization, 'Bearer ws-key');
  assert.match(seen[0].url, /\/api\/chat\/tabs\/tab-ws\/workspace\/file\?scope=output&relative_path=plots%2Ffig\+1\.svg/);

  await assert.rejects(
    () =>
      fetchScholarWorkspaceFile(
        settings,
        'tab-ws',
        { scope: 'output', relativePath: 'missing.csv' },
        async () => ({
          ok: false,
          status: 404,
          text: async () => JSON.stringify({ error: { message: 'not found' } }),
        })
      ),
    /404.*not found/
  );
});

test('llm_client non-OA full-text bridge helpers hit pending/submit/cancel endpoints cleanly', async () => {
  const seen = [];
  const settings = {
    backend: 'scholar_navis',
    scholarBaseUrl: 'http://127.0.0.1:48600/',
    scholarApiKey: 'ft-key',
  };
  const mockFetch = async (url, init = {}) => {
    seen.push({
      url,
      method: init.method || 'GET',
      headers: init.headers || {},
      body: init.body ? JSON.parse(init.body) : null,
    });
    if (url.endsWith('/api/fulltext/pending')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          pending: [{ conversation_id: 'tab-1', request_id: 'ft_1', doi: '10.1038/x' }],
          total: 1,
        }),
      };
    }
    if (url.includes('/fulltext/submit')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({ ok: true, format: 'pdf', woke_waiter: true }),
      };
    }
    if (url.includes('/fulltext/cancel')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({ ok: true, cancelled: 1 }),
      };
    }
    throw new Error(`Unexpected URL: ${url}`);
  };

  const pend = await fetchPendingFulltext(settings, null, mockFetch);
  assert.equal(pend.total, 1);
  assert.equal(seen[0].url, 'http://127.0.0.1:48600/api/fulltext/pending');
  assert.equal(seen[0].headers.Authorization, 'Bearer ft-key');

  const sub = await submitScholarFulltext(
    settings,
    'tab-1',
    { requestId: 'ft_1', doi: '10.1038/x', contentBase64: 'JVBERi0xLjQ=' },
    mockFetch
  );
  assert.equal(sub.woke_waiter, true);
  assert.equal(seen[1].method, 'POST');
  assert.equal(seen[1].body.request_id, 'ft_1');
  assert.equal(seen[1].body.content_base64, 'JVBERi0xLjQ=');

  const can = await cancelScholarFulltext(
    settings,
    'tab-1',
    { requestId: 'ft_1', skipAll: false, reason: 'skip' },
    mockFetch
  );
  assert.equal(can.cancelled, 1);
  assert.equal(seen[2].body.request_id, 'ft_1');
  assert.equal(seen[2].body.skip_all, false);
});

test('llm_client fetchScholarLocalMedia calls /api/media/local with auth headers', async () => {
  const settings = {
    backend: 'scholar_navis',
    scholarBaseUrl: 'http://127.0.0.1:48600/',
    scholarApiKey: 'media-key',
  };
  const fileUri =
    'file:///home/shiyora/apps/scholar_navis/scholar_workspace/assets/d4/test.png';
  let captured = null;
  const mockFetch = async (url, init) => {
    captured = { url, headers: init?.headers || {} };
    return {
      ok: true,
      status: 200,
      json: async () => ({
        ok: true,
        filename: 'test.png',
        content_type: 'image/png',
        data_url: 'data:image/png;base64,iVBORw0KGgo=',
      }),
    };
  };

  const res = await fetchScholarLocalMedia(settings, { fileUri }, mockFetch);
  assert.equal(res.ok, true);
  assert.equal(res.data_url, 'data:image/png;base64,iVBORw0KGgo=');
  assert.equal(captured.headers.Authorization, 'Bearer media-key');
  const parsed = new URL(captured.url);
  assert.equal(parsed.pathname, '/api/media/local');
  assert.equal(parsed.searchParams.get('file_uri'), fileUri);
  assert.equal(parsed.searchParams.get('mode'), 'json');
});

test('sendScholarTabMessageStream aborts mid-SSE via AbortSignal and cancelScholarTabGeneration returns structured result', async () => {
  const settings = {
    backend: 'scholar_navis',
    scholarBaseUrl: 'http://127.0.0.1:48600',
    scholarApiKey: 'stop-key',
  };

  // 1. Mid-stream AbortController abort cancels reader immediately and rejects with AbortError
  const ac = new AbortController();
  let readerCancelled = false;
  const stallingStream = new ReadableStream({
    start(controller) {
      controller.enqueue(new TextEncoder().encode('data: {"event":"status","phase":"thinking"}\n\n'));
    },
    cancel() {
      readerCancelled = true;
    },
  });
  const mockStreamFetch = async () => ({
    ok: true,
    status: 200,
    headers: new Headers({ 'content-type': 'text/event-stream' }),
    body: stallingStream,
  });

  const streamPromise = sendScholarTabMessageStream(
    settings,
    'tab-abort',
    { prompt: 'long run' },
    () => {
      ac.abort();
    },
    mockStreamFetch,
    ac.signal
  );

  await assert.rejects(streamPromise, (err) => err?.name === 'AbortError');
  assert.equal(readerCancelled, true);

  // 2. Backend 'cancelled' SSE event also resolves as AbortError
  const cancelledFetch = async () =>
    makeSseResponse(['data: {"event":"cancelled","cancelled":true}\n\n']);
  await assert.rejects(
    () => sendScholarTabMessageStream(settings, 'tab-abort', { prompt: 'x' }, () => {}, cancelledFetch),
    (err) => err?.name === 'AbortError'
  );

  // 3. cancelScholarTabGeneration returns structured object
  const mockCancelFetch = async () => ({
    ok: true,
    status: 200,
    json: async () => ({ ok: true, cancelled: true }),
  });
  const cancelRes = await cancelScholarTabGeneration(settings, 'tab-abort', mockCancelFetch);
  assert.deepEqual(cancelRes, { ok: true, cancelled: true, status: 200 });
});
