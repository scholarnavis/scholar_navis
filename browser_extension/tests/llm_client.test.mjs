import test from 'node:test';
import assert from 'node:assert/strict';

import {
  activateScholarTab,
  clearScholarTab,
  createScholarTab,
  fetchScholarTabState,
  fetchScholarTabs,
  requestChatCompletion,
  saveScholarWebContext,
  sendScholarTabMessage,
  testBackendConnection,
} from '../shared/llm_client.js';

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
    { backend: 'scholar_navis', scholarBaseUrl: 'http://127.0.0.1:8000/' },
    mockFetch
  );
  assert.equal(conn.ok, true);
  assert.equal(conn.guiAttached, true);
  assert.equal(conn.activeTabId, 'tab-1');
  assert.equal(conn.activeProvider.id, 'p1');
  assert.match(conn.message, /桌面 GUI 实时联动/);

  const out = await requestChatCompletion(
    { backend: 'scholar_navis', scholarBaseUrl: 'http://127.0.0.1:8000', scholarProviderId: 'p1' },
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

test('llm_client Scholar Navis two-way tab sync endpoints format requests properly', async () => {
  const calls = [];
  const settings = {
    backend: 'scholar_navis',
    scholarBaseUrl: 'http://127.0.0.1:8000/',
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
      prompt: '查一下棉花 GhMYB25 文献并告诉我 BLAST 选哪个库',
      webContext: { topUrl: 'https://www.cottongen.org/blast' },
      useAcademicAgent: true,
      useExternalTools: false,
    },
    mockFetch
  );
  assert.equal(msgRes.ok, true);
  assert.equal(msgRes.sync_version, 4);

  const sendCall = calls.find((c) => c.url.endsWith('/api/chat/tabs/t2/messages'));
  assert.equal(sendCall.headers.Authorization, 'Bearer secret-token');
  assert.equal(sendCall.body.use_academic_agent, true);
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
