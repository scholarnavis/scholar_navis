import {
  buildGuideMessages,
  parseGuideResponse,
  summarizeWebContextForTab,
} from '../shared/form_analyzer.js';
import { getCurrentStep } from '../shared/guide_state_machine.js';
import { createSvgIcon } from '../shared/icons.js';
import { DEFAULT_LLM_SETTINGS } from '../shared/llm_client.js';

const SETTINGS_KEY = 'navis_llm_settings';
const THEME_KEY = 'navis_theme';
const SCHOLAR_TAB_KEY = 'navis_scholar_tab_id';
const SCHOLAR_TOOLS_KEY = 'navis_scholar_use_tools';
const STANDALONE_HISTORY_KEY = 'navis_standalone_history';

const state = {
  snapshot: null,
  siteIndex: null,
  guideState: null,
  theme: 'auto',
  settings: { ...DEFAULT_LLM_SETTINGS },
  history: [], // { role, content, ... }
  busy: false,
  selectedScholarTabId: null,
  scholarTabs: [],
  scholarConnected: false,
  guiAttached: false,
  useScholarTools: true,
  lastRenderedSyncKey: '',
  lastPlan: null,
  pollTimer: null,
};

const els = {
  chatView: document.getElementById('chatView'),
  settingsView: document.getElementById('settingsView'),
  pageDomain: document.getElementById('pageDomain'),
  chipMenus: document.getElementById('chipMenus'),
  chipForms: document.getElementById('chipForms'),
  chipFrames: document.getElementById('chipFrames'),
  chipIndex: document.getElementById('chipIndex'),
  crawlProgressBar: document.getElementById('crawlProgressBar'),
  scholarSyncBar: document.getElementById('scholarSyncBar'),
  scholarSyncBadge: document.getElementById('scholarSyncBadge'),
  scholarTabSelect: document.getElementById('scholarTabSelect'),
  btnNewScholarTab: document.getElementById('btnNewScholarTab'),
  btnSyncWebCtx: document.getElementById('btnSyncWebCtx'),
  btnCrawlSite: document.getElementById('btnCrawlSite'),
  btnRefreshDom: document.getElementById('btnRefreshDom'),
  btnIndexToggle: document.getElementById('btnIndexToggle'),
  btnCloseIndex: document.getElementById('btnCloseIndex'),
  indexDrawer: document.getElementById('indexDrawer'),
  indexFilterInput: document.getElementById('indexFilterInput'),
  indexList: document.getElementById('indexList'),
  btnSettingsToggle: document.getElementById('btnSettingsToggle'),
  btnCloseSettings: document.getElementById('btnCloseSettings'),
  cfgTheme: document.getElementById('cfgTheme'),
  cfgBackend: document.getElementById('cfgBackend'),
  panelScholar: document.getElementById('panelScholar'),
  panelOpenai: document.getElementById('panelOpenai'),
  panelGemini: document.getElementById('panelGemini'),
  cfgScholarUrl: document.getElementById('cfgScholarUrl'),
  cfgScholarKey: document.getElementById('cfgScholarKey'),
  cfgScholarProvider: document.getElementById('cfgScholarProvider'),
  cfgScholarModel: document.getElementById('cfgScholarModel'),
  cfgOpenaiUrl: document.getElementById('cfgOpenaiUrl'),
  cfgOpenaiKey: document.getElementById('cfgOpenaiKey'),
  cfgOpenaiModel: document.getElementById('cfgOpenaiModel'),
  cfgGeminiUrl: document.getElementById('cfgGeminiUrl'),
  cfgGeminiKey: document.getElementById('cfgGeminiKey'),
  cfgGeminiModel: document.getElementById('cfgGeminiModel'),
  btnTestConn: document.getElementById('btnTestConn'),
  btnSaveSettings: document.getElementById('btnSaveSettings'),
  settingsStatus: document.getElementById('settingsStatus'),
  guideBar: document.getElementById('guideBar'),
  guideStepBadge: document.getElementById('guideStepBadge'),
  guideSummaryText: document.getElementById('guideSummaryText'),
  guideStepTitle: document.getElementById('guideStepTitle'),
  guideStepInst: document.getElementById('guideStepInst'),
  btnStopGuide: document.getElementById('btnStopGuide'),
  btnGuidePrev: document.getElementById('btnGuidePrev'),
  btnGuideRelocate: document.getElementById('btnGuideRelocate'),
  btnGuideNext: document.getElementById('btnGuideNext'),
  chatContainer: document.getElementById('chatContainer'),
  welcomeCard: document.getElementById('welcomeCard'),
  composerOpts: document.getElementById('composerOpts'),
  chkScholarTools: document.getElementById('chkScholarTools'),
  userInput: document.getElementById('userInput'),
  btnSend: document.getElementById('btnSend'),
  btnClearChat: document.getElementById('btnClearChat'),
};

function isScholarBackend() {
  return (state.settings?.backend || 'scholar_navis') === 'scholar_navis';
}

function applyTheme(theme) {
  const mode = theme === 'light' || theme === 'dark' ? theme : 'auto';
  state.theme = mode;
  if (mode === 'light' || mode === 'dark') {
    document.documentElement.setAttribute('data-theme', mode);
  } else {
    document.documentElement.removeAttribute('data-theme');
  }
}

function setSendButtonState(busy, label = '发送引导请求') {
  els.btnSend.disabled = Boolean(busy);
  const icon = createSvgIcon(busy ? 'loader' : 'send', {
    size: 13,
    className: busy ? 'svg-spin' : '',
  });
  const span = document.createElement('span');
  span.textContent = label;
  els.btnSend.replaceChildren(icon, span);
}

function openSettingsView(open) {
  const showSettings = Boolean(open);
  els.indexDrawer.classList.add('hidden');
  if (showSettings) {
    populateSettingsForm(state.settings);
    if (els.cfgTheme) els.cfgTheme.value = state.theme || 'auto';
  }
  els.chatView.classList.toggle('hidden', showSettings);
  els.settingsView.classList.toggle('hidden', !showSettings);
}

function sendBg(msg) {
  return new Promise((resolve) => {
    chrome.runtime.sendMessage(msg, (res) => {
      if (chrome.runtime.lastError) {
        resolve({ ok: false, error: chrome.runtime.lastError.message });
      } else {
        resolve(res || { ok: false, error: 'Empty response' });
      }
    });
  });
}

function sendBgStream(msg, { onStatus, onClearStatus, onChunk } = {}) {
  return new Promise((resolve, reject) => {
    let port;
    try {
      port = chrome.runtime.connect({ name: 'navis_stream' });
    } catch (err) {
      reject(err);
      return;
    }

    let settled = false;
    const finish = (fn, value) => {
      if (settled) return;
      settled = true;
      try {
        port.disconnect();
      } catch {
        // ignore
      }
      fn(value);
    };

    port.onMessage.addListener((ev) => {
      if (!ev || typeof ev !== 'object') return;
      if (ev.type === 'status') {
        onStatus?.(ev.phase || 'thinking', ev.detail || '');
      } else if (ev.type === 'clear_status') {
        onClearStatus?.();
      } else if (ev.type === 'chunk') {
        onChunk?.(ev.reasoning || '', ev.content || '');
      } else if (ev.type === 'done') {
        finish(resolve, ev);
      } else if (ev.type === 'error') {
        finish(reject, new Error(ev.error || '流式请求失败'));
      }
    });

    port.onDisconnect.addListener(() => {
      if (!settled) {
        const errMsg = chrome.runtime.lastError?.message || '流式连接已断开';
        finish(reject, new Error(errMsg));
      }
    });

    port.postMessage(msg);
  });
}

function showBannerNotice(text, timeoutMs = 3000) {
  els.crawlProgressBar.classList.remove('hidden');
  els.crawlProgressBar.textContent = text;
  if (timeoutMs > 0) {
    setTimeout(() => {
      if (els.crawlProgressBar.textContent === text) {
        els.crawlProgressBar.classList.add('hidden');
      }
    }, timeoutMs);
  }
}

function suggestTabName() {
  const snap = state.snapshot;
  if (!snap) return 'Web Guide';
  try {
    const u = new URL(snap.topUrl || '');
    return u.host || snap.topTitle || 'Web Guide';
  } catch {
    return (snap.topTitle || 'Web Guide').slice(0, 32);
  }
}

function buildCurrentWebContext(userQuery = '') {
  if (!state.snapshot && !state.siteIndex) return null;
  return summarizeWebContextForTab({
    pageSnapshot: state.snapshot,
    siteIndex: state.siteIndex,
    guideState: state.guideState,
    lastPlan: state.lastPlan,
    userQuery,
  });
}

// =========================================================================
// XSS-Safe Markdown Renderer
// =========================================================================
function sanitizeHref(rawUrl) {
  const s = String(rawUrl || '').trim();
  if (/^(https?:|file:)/i.test(s)) return s;
  return '';
}

function cleanSyncedText(rawText) {
  let txt = String(rawText || '');
  txt = txt.replace(/<think>[\s\S]*?<\/think>/gi, '');
  txt = txt.replace(/\[mcp_process\][\s\S]*?\[\/mcp_process\]/gi, '');
  // Strip Scholar Navis desktop HTML footer (<br><hr ...>...) because cited_sources are rendered natively
  txt = txt.replace(/<br\s*\/?>\s*<hr\b[\s\S]*$/i, '');
  // Unwrap ref:// anchors & <sup> tags into clean readable markers
  txt = txt.replace(/<a\b[^>]*href=["']ref:\/\/[^"']*["'][^>]*>([\s\S]*?)<\/a>/gi, '$1');
  txt = txt.replace(/<\/?(?:sup|b|strong|em|span|div|br)\b[^>]*>/gi, (m) =>
    /^<br/i.test(m) ? '\n' : ''
  );
  return txt.trim();
}

function appendInlineFormatted(parent, text) {
  const tokenRe = /(`[^`]+`|\*\*[^*]+\*\*|\[[^\]]+\]\([^)]+\))/g;
  let lastIndex = 0;
  let match;
  while ((match = tokenRe.exec(text)) !== null) {
    if (match.index > lastIndex) {
      parent.appendChild(document.createTextNode(text.slice(lastIndex, match.index)));
    }
    const token = match[0];
    if (token.startsWith('`') && token.endsWith('`')) {
      const code = document.createElement('code');
      code.textContent = token.slice(1, -1);
      parent.appendChild(code);
    } else if (token.startsWith('**') && token.endsWith('**')) {
      const strong = document.createElement('strong');
      strong.textContent = token.slice(2, -2);
      parent.appendChild(strong);
    } else if (token.startsWith('[')) {
      const linkMatch = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(token);
      if (linkMatch) {
        const href = sanitizeHref(linkMatch[2]);
        if (href) {
          const a = document.createElement('a');
          a.href = href;
          a.target = '_blank';
          a.rel = 'noopener noreferrer';
          a.textContent = linkMatch[1];
          parent.appendChild(a);
        } else {
          parent.appendChild(document.createTextNode(linkMatch[1]));
        }
      } else {
        parent.appendChild(document.createTextNode(token));
      }
    }
    lastIndex = tokenRe.lastIndex;
  }
  if (lastIndex < text.length) {
    parent.appendChild(document.createTextNode(text.slice(lastIndex)));
  }
}

function renderMarkdownSafe(container, rawText) {
  container.replaceChildren();
  const text = cleanSyncedText(rawText);
  if (!text) return;

  const lines = text.split(/\r?\n/);
  let inCode = false;
  let codeLines = [];
  let listEl = null;
  let listType = '';
  let paraLines = [];

  const flushPara = () => {
    if (!paraLines.length) return;
    const p = document.createElement('p');
    appendInlineFormatted(p, paraLines.join('\n'));
    container.appendChild(p);
    paraLines = [];
  };

  const flushList = () => {
    if (listEl) {
      container.appendChild(listEl);
      listEl = null;
      listType = '';
    }
  };

  for (const line of lines) {
    if (/^\s*```/.test(line)) {
      flushPara();
      flushList();
      if (!inCode) {
        inCode = true;
        codeLines = [];
      } else {
        const pre = document.createElement('pre');
        pre.className = 'md-code-block';
        const code = document.createElement('code');
        code.textContent = codeLines.join('\n');
        pre.appendChild(code);
        container.appendChild(pre);
        inCode = false;
        codeLines = [];
      }
      continue;
    }

    if (inCode) {
      codeLines.push(line);
      continue;
    }

    const trimmed = line.trim();
    if (!trimmed) {
      flushPara();
      flushList();
      continue;
    }

    const headingMatch = /^(#{1,4})\s+(.+)$/.exec(trimmed);
    if (headingMatch) {
      flushPara();
      flushList();
      const level = headingMatch[1].length;
      const h = document.createElement('div');
      h.className = `md-heading md-h${level}`;
      appendInlineFormatted(h, headingMatch[2]);
      container.appendChild(h);
      continue;
    }

    const ulMatch = /^\s*[-*•]\s+(.+)$/.exec(line);
    if (ulMatch) {
      flushPara();
      if (listType !== 'ul') {
        flushList();
        listEl = document.createElement('ul');
        listType = 'ul';
      }
      const li = document.createElement('li');
      appendInlineFormatted(li, ulMatch[1]);
      listEl.appendChild(li);
      continue;
    }

    const olMatch = /^\s*\d+[.)]\s+(.+)$/.exec(line);
    if (olMatch) {
      flushPara();
      if (listType !== 'ol') {
        flushList();
        listEl = document.createElement('ol');
        listType = 'ol';
      }
      const li = document.createElement('li');
      appendInlineFormatted(li, olMatch[1]);
      listEl.appendChild(li);
      continue;
    }

    const quoteMatch = /^\s*>\s*(.+)$/.exec(line);
    if (quoteMatch) {
      flushPara();
      flushList();
      const bq = document.createElement('blockquote');
      appendInlineFormatted(bq, quoteMatch[1]);
      container.appendChild(bq);
      continue;
    }

    flushList();
    paraLines.push(line);
  }

  if (inCode && codeLines.length) {
    const pre = document.createElement('pre');
    pre.className = 'md-code-block';
    const code = document.createElement('code');
    code.textContent = codeLines.join('\n');
    pre.appendChild(code);
    container.appendChild(pre);
  }
  flushPara();
  flushList();
}

function splitPreviewForStreaming(rawContent) {
  const txt = String(rawContent || '');
  const trimmed = txt.trimStart();
  if (!trimmed) {
    return { prose: '', generatingGuideJson: false };
  }
  if (trimmed.startsWith('{')) {
    return { prose: '', generatingGuideJson: true };
  }
  const fenceMatch = /```\s*json\b[\s\S]*$/i.exec(txt);
  if (fenceMatch) {
    const fenceBody = fenceMatch[0].replace(/^```\s*json\b/i, '').trimStart();
    if (!fenceBody || fenceBody.startsWith('{')) {
      return {
        prose: txt.slice(0, fenceMatch.index).trimEnd(),
        generatingGuideJson: true,
      };
    }
  }
  const partialFence = /```(?:j|js|jso)$/i.exec(txt);
  if (partialFence) {
    return {
      prose: txt.slice(0, partialFence.index).trimEnd(),
      generatingGuideJson: false,
    };
  }
  return { prose: txt, generatingGuideJson: false };
}

// =========================================================================
// Top Status / Index / Guide Stepper Rendering
// =========================================================================
function updateStatusChips() {
  const snap = state.snapshot;
  if (!snap) {
    els.pageDomain.textContent = '当前标签页不可读取';
    els.chipMenus.textContent = '菜单 0';
    els.chipForms.textContent = '表单 0';
    els.chipFrames.textContent = 'Frame 0';
    els.chipIndex.textContent = '索引: 未知';
    return;
  }

  try {
    const u = new URL(snap.topUrl);
    els.pageDomain.textContent = `${u.host} · ${snap.topTitle || u.pathname}`;
  } catch {
    els.pageDomain.textContent = snap.topTitle || snap.topUrl || '';
  }

  els.chipMenus.textContent = `菜单 ${(snap.menus || []).length}`;
  els.chipForms.textContent = `表单 ${(snap.forms || []).length}`;
  els.chipFrames.textContent = `Frame ${snap.frameCount || 0}`;

  if (state.siteIndex?.toolCount) {
    const expiredTag = state.siteIndex.expired ? ' · 已过期' : '';
    els.chipIndex.textContent = `索引 ${state.siteIndex.toolCount} 项${expiredTag}`;
  } else {
    els.chipIndex.textContent = '索引: 未扫描';
  }
}

function updateScholarSyncUi() {
  const show = isScholarBackend();
  els.scholarSyncBar.classList.toggle('hidden', !show);
  els.composerOpts.classList.toggle('hidden', !show);
  if (!show) return;

  if (!state.scholarConnected) {
    els.scholarSyncBadge.className = 'sync-badge disconnected';
    els.scholarSyncBadge.textContent = '未连接';
  } else if (state.guiAttached) {
    els.scholarSyncBadge.className = 'sync-badge connected-gui';
    els.scholarSyncBadge.textContent = 'GUI 已联动';
  } else {
    els.scholarSyncBadge.className = 'sync-badge connected-headless';
    els.scholarSyncBadge.textContent = '无头 API';
  }
}

function renderIndexList() {
  const tools = state.siteIndex?.tools || [];
  const q = (els.indexFilterInput.value || '').trim().toLowerCase();
  const filtered = q
    ? tools.filter(
        (t) =>
          (t.title || '').toLowerCase().includes(q) ||
          (t.url || '').toLowerCase().includes(q) ||
          (t.menuPaths || []).join(' ').toLowerCase().includes(q)
      )
    : tools;

  els.indexList.replaceChildren();
  if (filtered.length === 0) {
    const empty = document.createElement('div');
    empty.className = 'index-item-meta';
    empty.textContent = tools.length
      ? '未找到匹配工具，请调整关键词。'
      : '尚未建立本站工具索引，请点击顶部「扫描全站」。';
    els.indexList.appendChild(empty);
    return;
  }

  for (const item of filtered.slice(0, 80)) {
    const row = document.createElement('div');
    row.className = 'index-item';

    const info = document.createElement('div');
    const title = document.createElement('div');
    title.className = 'index-item-title';
    title.textContent = item.title || item.url;

    const meta = document.createElement('div');
    meta.className = 'index-item-meta';
    const pathText = (item.menuPaths || []).length ? `${item.menuPaths[0]} · ` : '';
    meta.textContent = `${pathText}${item.url}`;

    info.appendChild(title);
    info.appendChild(meta);

    const goBtn = document.createElement('button');
    goBtn.className = 'mini-btn mini-btn-primary';
    goBtn.textContent = '打开';
    goBtn.addEventListener('click', async () => {
      await sendBg({ type: 'NAVIS_NAVIGATE_AND_GUIDE', url: item.url });
    });

    row.appendChild(info);
    row.appendChild(goBtn);
    els.indexList.appendChild(row);
  }
}

function renderGuideBar() {
  const gs = state.guideState;
  const step = getCurrentStep(gs);
  if (!gs?.active || !step) {
    els.guideBar.classList.add('hidden');
    return;
  }

  els.guideBar.classList.remove('hidden');
  els.guideStepBadge.textContent = `步骤 ${(gs.currentIndex || 0) + 1} / ${gs.steps.length}`;
  els.guideSummaryText.textContent = gs.summary || '操作引导中';
  els.guideStepTitle.textContent = step.title || '';
  els.guideStepInst.textContent = step.instruction || '';
  els.btnGuidePrev.disabled = (gs.currentIndex || 0) <= 0;
  els.btnGuideNext.textContent =
    (gs.currentIndex || 0) + 1 >= gs.steps.length ? '完成引导' : '下一步';
}

async function refreshSnapshot() {
  const res = await sendBg({ type: 'NAVIS_GET_SNAPSHOT' });
  if (res.ok) {
    state.snapshot = res.snapshot;
    state.siteIndex = res.siteIndex || null;
    state.guideState = res.guideState || null;
  } else {
    state.snapshot = null;
  }
  updateStatusChips();
  renderIndexList();
  renderGuideBar();
}

// =========================================================================
// Settings Management
// =========================================================================
function toggleBackendPanels() {
  const backend = els.cfgBackend.value;
  els.panelScholar.classList.toggle('hidden', backend !== 'scholar_navis');
  els.panelOpenai.classList.toggle('hidden', backend !== 'openai');
  els.panelGemini.classList.toggle('hidden', backend !== 'gemini');
}

function readSettingsForm() {
  return {
    ...state.settings,
    backend: els.cfgBackend.value,
    scholarBaseUrl: els.cfgScholarUrl.value.trim() || DEFAULT_LLM_SETTINGS.scholarBaseUrl,
    scholarApiKey: els.cfgScholarKey.value.trim(),
    scholarProviderId: els.cfgScholarProvider.value,
    scholarModel: els.cfgScholarModel.value.trim(),
    openaiBaseUrl: els.cfgOpenaiUrl.value.trim() || DEFAULT_LLM_SETTINGS.openaiBaseUrl,
    openaiApiKey: els.cfgOpenaiKey.value.trim(),
    openaiModel: els.cfgOpenaiModel.value.trim() || DEFAULT_LLM_SETTINGS.openaiModel,
    geminiBaseUrl: els.cfgGeminiUrl.value.trim() || DEFAULT_LLM_SETTINGS.geminiBaseUrl,
    geminiApiKey: els.cfgGeminiKey.value.trim(),
    geminiModel: els.cfgGeminiModel.value.trim() || DEFAULT_LLM_SETTINGS.geminiModel,
  };
}

function populateSettingsForm(cfg) {
  els.cfgBackend.value = cfg.backend || 'scholar_navis';
  els.cfgScholarUrl.value = cfg.scholarBaseUrl || DEFAULT_LLM_SETTINGS.scholarBaseUrl;
  els.cfgScholarKey.value = cfg.scholarApiKey || '';
  els.cfgScholarModel.value = cfg.scholarModel || '';
  if (cfg.scholarProviderId) {
    const existing = Array.from(els.cfgScholarProvider.options).find(
      (o) => o.value === cfg.scholarProviderId
    );
    if (!existing) {
      const opt = document.createElement('option');
      opt.value = cfg.scholarProviderId;
      opt.textContent = cfg.scholarProviderId;
      opt.selected = true;
      els.cfgScholarProvider.appendChild(opt);
    } else {
      existing.selected = true;
    }
  } else {
    els.cfgScholarProvider.value = '';
  }
  els.cfgOpenaiUrl.value = cfg.openaiBaseUrl || DEFAULT_LLM_SETTINGS.openaiBaseUrl;
  els.cfgOpenaiKey.value = cfg.openaiApiKey || '';
  els.cfgOpenaiModel.value = cfg.openaiModel || DEFAULT_LLM_SETTINGS.openaiModel;
  els.cfgGeminiUrl.value = cfg.geminiBaseUrl || DEFAULT_LLM_SETTINGS.geminiBaseUrl;
  els.cfgGeminiKey.value = cfg.geminiApiKey || '';
  els.cfgGeminiModel.value = cfg.geminiModel || DEFAULT_LLM_SETTINGS.geminiModel;
  toggleBackendPanels();
}

async function loadSettings() {
  const res = await chrome.storage.local.get([
    SETTINGS_KEY,
    THEME_KEY,
    SCHOLAR_TAB_KEY,
    SCHOLAR_TOOLS_KEY,
    STANDALONE_HISTORY_KEY,
  ]);
  const savedTheme = res[THEME_KEY] || 'auto';
  applyTheme(savedTheme);
  if (els.cfgTheme) {
    els.cfgTheme.value = state.theme;
  }

  state.settings = { ...DEFAULT_LLM_SETTINGS, ...(res[SETTINGS_KEY] || {}) };
  state.selectedScholarTabId = res[SCHOLAR_TAB_KEY] || null;
  if (typeof res[SCHOLAR_TOOLS_KEY] === 'boolean') {
    state.useScholarTools = res[SCHOLAR_TOOLS_KEY];
  } else {
    state.useScholarTools = true;
  }
  els.chkScholarTools.checked = state.useScholarTools;
  populateSettingsForm(state.settings);
  updateScholarSyncUi();

  if (!isScholarBackend() && Array.isArray(res[STANDALONE_HISTORY_KEY])) {
    state.history = res[STANDALONE_HISTORY_KEY];
    renderStandaloneHistory();
  }
}

// =========================================================================
// Chat Rendering & Streaming Card
// =========================================================================
function clearChatMessagesDom() {
  els.chatContainer.querySelectorAll('.msg').forEach((n) => n.remove());
}

function scrollChatToBottomIfNear() {
  const c = els.chatContainer;
  const distFromBottom = c.scrollHeight - c.scrollTop - c.clientHeight;
  if (distFromBottom < 120) {
    c.scrollTop = c.scrollHeight;
  }
}

function createSectionTitle(iconName, text) {
  const title = document.createElement('div');
  title.className = 'section-title';
  title.appendChild(createSvgIcon(iconName, { size: 13 }));
  const span = document.createElement('span');
  span.textContent = text;
  title.appendChild(span);
  return title;
}

function appendUserMessage(text) {
  els.welcomeCard?.classList.add('hidden');
  const div = document.createElement('div');
  div.className = 'msg msg-user';
  div.textContent = text;
  els.chatContainer.appendChild(div);
  els.chatContainer.scrollTop = els.chatContainer.scrollHeight;
}

function appendErrorMessage(text) {
  els.welcomeCard?.classList.add('hidden');
  const div = document.createElement('div');
  div.className = 'msg msg-assistant msg-error';
  div.textContent = text;
  els.chatContainer.appendChild(div);
  els.chatContainer.scrollTop = els.chatContainer.scrollHeight;
}

function appendPendingMessage(text) {
  const div = document.createElement('div');
  div.className = 'msg msg-assistant msg-pending';

  const bar = document.createElement('div');
  bar.className = 'stream-thinking-bar';
  bar.style.padding = '0';
  bar.appendChild(createSvgIcon('loader', { size: 13, className: 'svg-spin' }));

  const span = document.createElement('span');
  span.textContent = text;
  bar.appendChild(span);

  const dots = document.createElement('span');
  dots.className = 'thinking-dots';
  dots.append(document.createElement('i'), document.createElement('i'), document.createElement('i'));
  bar.appendChild(dots);

  div.appendChild(bar);
  els.chatContainer.appendChild(div);
  els.chatContainer.scrollTop = els.chatContainer.scrollHeight;
}

function createStreamingAssistantCard(initialStatusText = '正在思考并分析网页...') {
  els.welcomeCard?.classList.add('hidden');
  const card = document.createElement('div');
  card.className = 'msg msg-assistant';

  const thinkingBar = document.createElement('div');
  thinkingBar.className = 'stream-thinking-bar';
  thinkingBar.appendChild(createSvgIcon('loader', { size: 13, className: 'svg-spin' }));

  const statusText = document.createElement('span');
  statusText.textContent = initialStatusText;
  thinkingBar.appendChild(statusText);

  const dots = document.createElement('span');
  dots.className = 'thinking-dots';
  dots.append(document.createElement('i'), document.createElement('i'), document.createElement('i'));
  thinkingBar.appendChild(dots);

  const thinkPanel = document.createElement('details');
  thinkPanel.className = 'think-panel hidden';
  const thinkSummary = document.createElement('summary');
  thinkSummary.appendChild(createSvgIcon('sparkles', { size: 12 }));
  const thinkLabel = document.createElement('span');
  thinkLabel.textContent = '思考过程';
  thinkSummary.appendChild(thinkLabel);
  const thinkBody = document.createElement('pre');
  thinkBody.className = 'think-body';
  thinkPanel.appendChild(thinkSummary);
  thinkPanel.appendChild(thinkBody);

  const mdBody = document.createElement('div');
  mdBody.className = 'msg-markdown';

  const guideHint = document.createElement('div');
  guideHint.className = 'stream-guide-hint hidden';
  guideHint.appendChild(createSvgIcon('loader', { size: 12, className: 'svg-spin' }));
  const guideHintText = document.createElement('span');
  guideHintText.textContent = '正在生成操作引导步骤...';
  guideHint.appendChild(guideHintText);

  card.appendChild(thinkingBar);
  card.appendChild(thinkPanel);
  card.appendChild(mdBody);
  card.appendChild(guideHint);

  els.chatContainer.appendChild(card);
  els.chatContainer.scrollTop = els.chatContainer.scrollHeight;

  let accReasoning = '';
  let accContent = '';
  let userClickedThink = false;
  let autoCollapsedThink = false;
  let renderTimer = null;

  thinkSummary.addEventListener('click', () => {
    userClickedThink = true;
  });

  const renderBodyNow = () => {
    renderTimer = null;
    const { prose, generatingGuideJson } = splitPreviewForStreaming(accContent);
    if (prose) {
      renderMarkdownSafe(mdBody, prose);
    } else {
      mdBody.replaceChildren();
    }
    guideHint.classList.toggle('hidden', !generatingGuideJson);
    scrollChatToBottomIfNear();
  };

  const scheduleRender = () => {
    if (renderTimer !== null) return;
    renderTimer = setTimeout(renderBodyNow, 50);
  };

  return {
    setStatus(phase, detail = '') {
      thinkingBar.classList.remove('hidden');
      if (detail) {
        statusText.textContent = phase === 'tool' ? `正在调用工具: ${detail}` : detail;
        return;
      }
      const phaseMap = {
        connecting: '正在连接模型...',
        thinking: '正在思考并分析网页...',
        tool: '正在调用科研工具...',
        awaiting_user_input: '等待补充确认...',
        answering: '正在输出回答...',
      };
      statusText.textContent = phaseMap[phase] || '正在生成回复...';
    },
    clearStatus() {
      statusText.textContent = '正在输出回答...';
    },
    appendChunk(reasoning = '', content = '') {
      if (reasoning) {
        accReasoning += reasoning;
        thinkPanel.classList.remove('hidden');
        thinkBody.textContent = accReasoning;
        thinkBody.scrollTop = thinkBody.scrollHeight;
        if (!userClickedThink && !accContent.trim()) {
          thinkPanel.open = true;
        }
        statusText.textContent = '正在深度思考...';
      }
      if (content) {
        accContent += content;
        if (!userClickedThink && !autoCollapsedThink) {
          thinkPanel.open = false;
          autoCollapsedThink = true;
        }
        statusText.textContent = '正在生成回复...';
        scheduleRender();
      }
    },
    getAccumulated() {
      return { reasoning: accReasoning, content: accContent };
    },
    flush() {
      if (renderTimer !== null) {
        clearTimeout(renderTimer);
        renderTimer = null;
      }
      renderBodyNow();
    },
    remove() {
      if (renderTimer !== null) {
        clearTimeout(renderTimer);
        renderTimer = null;
      }
      card.remove();
    },
  };
}

function appendCitedSourcesSection(card, citedSources) {
  if (!Array.isArray(citedSources) || citedSources.length === 0) return;
  const sec = document.createElement('div');
  sec.className = 'card-section';
  sec.appendChild(createSectionTitle('book', `引用来源 · ${citedSources.length}`));

  const row = document.createElement('div');
  row.className = 'cited-sources-row';
  for (const [idx, src] of citedSources.slice(0, 12).entries()) {
    const chip = document.createElement('span');
    chip.className = 'cited-chip';
    chip.textContent = `[${idx + 1}] ${String(src)}`;
    row.appendChild(chip);
  }
  sec.appendChild(row);
  card.appendChild(sec);
}

function appendAssistantMarkdownMessage(text, citedSources = []) {
  els.welcomeCard?.classList.add('hidden');
  const card = document.createElement('div');
  card.className = 'msg msg-assistant';

  const body = document.createElement('div');
  body.className = 'msg-markdown';
  renderMarkdownSafe(body, text);
  card.appendChild(body);

  appendCitedSourcesSection(card, citedSources);
  els.chatContainer.appendChild(card);
  els.chatContainer.scrollTop = els.chatContainer.scrollHeight;
}

function appendAssistantPlan(plan, citedSources = [], reasoning = '') {
  els.welcomeCard?.classList.add('hidden');
  const card = document.createElement('div');
  card.className = 'msg msg-assistant';

  if (reasoning && reasoning.trim()) {
    const thinkPanel = document.createElement('details');
    thinkPanel.className = 'think-panel';
    const summary = document.createElement('summary');
    summary.appendChild(createSvgIcon('sparkles', { size: 12 }));
    const lbl = document.createElement('span');
    lbl.textContent = '思考过程';
    summary.appendChild(lbl);
    const body = document.createElement('pre');
    body.className = 'think-body';
    body.textContent = reasoning.trim();
    thinkPanel.appendChild(summary);
    thinkPanel.appendChild(body);
    card.appendChild(thinkPanel);
  }

  const reply = document.createElement('div');
  reply.className = 'msg-markdown';
  renderMarkdownSafe(reply, plan.reply || '');
  card.appendChild(reply);

  // Recommended tool section
  if (plan.recommended_tool && (plan.recommended_tool.url || plan.recommended_tool.title)) {
    const sec = document.createElement('div');
    sec.className = 'card-section';
    sec.appendChild(createSectionTitle('target', '推荐工具入口'));

    const box = document.createElement('div');
    box.className = 'tool-rec-box';

    const left = document.createElement('div');
    const tName = document.createElement('div');
    tName.className = 'index-item-title';
    tName.textContent = plan.recommended_tool.title || plan.recommended_tool.url;
    const tPath = document.createElement('div');
    tPath.className = 'index-item-meta';
    tPath.textContent =
      plan.recommended_tool.menu_path || plan.recommended_tool.url || '';
    left.appendChild(tName);
    left.appendChild(tPath);
    box.appendChild(left);

    if (plan.recommended_tool.url) {
      const openBtn = document.createElement('button');
      openBtn.className = 'mini-btn mini-btn-primary';
      openBtn.textContent = '前往入口';
      openBtn.addEventListener('click', async () => {
        if (plan.guide_steps?.length) {
          await sendBg({ type: 'NAVIS_START_GUIDE', plan });
        }
        await sendBg({
          type: 'NAVIS_NAVIGATE_AND_GUIDE',
          url: plan.recommended_tool.url,
        });
      });
      box.appendChild(openBtn);
    }
    sec.appendChild(box);
    card.appendChild(sec);
  }

  // Form field & <select> recommendations
  if (plan.field_recommendations?.length) {
    const sec = document.createElement('div');
    sec.className = 'card-section';
    sec.appendChild(createSectionTitle('flask', '表单与下拉选项建议'));

    for (const rec of plan.field_recommendations) {
      const item = document.createElement('div');
      item.className = 'field-rec-item';

      const head = document.createElement('div');
      head.className = 'field-rec-head';
      const lbl = document.createElement('span');
      lbl.textContent = rec.field_label || rec.selector;
      head.appendChild(lbl);

      const btnGroup = document.createElement('div');
      btnGroup.style.display = 'flex';
      btnGroup.style.gap = '4px';

      if (rec.selector) {
        const locBtn = document.createElement('button');
        locBtn.className = 'mini-btn';
        locBtn.textContent = '定位';
        locBtn.addEventListener('click', () => {
          sendBg({
            type: 'NAVIS_HIGHLIGHT_SINGLE_STEP',
            step: {
              title: rec.field_label || '表单参数',
              instruction: rec.reason || `建议选择: ${rec.recommended_label}`,
              selector: rec.selector,
              frame_id: rec.frame_id ?? 0,
              value: rec.recommended_value,
            },
          });
        });
        btnGroup.appendChild(locBtn);

        if (rec.recommended_value !== '') {
          const applyBtn = document.createElement('button');
          applyBtn.className = 'mini-btn mini-btn-teal';
          applyBtn.textContent = '填入';
          applyBtn.addEventListener('click', async () => {
            const res = await sendBg({
              type: 'NAVIS_APPLY_VALUE',
              selector: rec.selector,
              frameId: rec.frame_id ?? 0,
              value: rec.recommended_value,
            });
            if (!res.ok) {
              appendErrorMessage(res.error || '未能自动填入该字段');
            }
          });
          btnGroup.appendChild(applyBtn);
        }
      }

      head.appendChild(btnGroup);
      item.appendChild(head);

      if (rec.recommended_label || rec.recommended_value) {
        const val = document.createElement('div');
        val.className = 'field-rec-val';
        val.textContent = `推荐选择: ${rec.recommended_label || rec.recommended_value}`;
        item.appendChild(val);
      }
      if (rec.reason) {
        const reason = document.createElement('div');
        reason.className = 'field-rec-reason';
        reason.textContent = rec.reason;
        item.appendChild(reason);
      }

      sec.appendChild(item);
    }
    card.appendChild(sec);
  }

  // Interactive Guide Steps
  if (plan.guide_steps?.length) {
    const sec = document.createElement('div');
    sec.className = 'card-section';

    const headerRow = document.createElement('div');
    headerRow.style.display = 'flex';
    headerRow.style.justifyContent = 'space-between';
    headerRow.style.alignItems = 'center';
    headerRow.style.marginBottom = '6px';

    const title = createSectionTitle('sparkles', `分步高亮引导 · ${plan.guide_steps.length} 步`);
    title.style.marginBottom = '0';

    const startAllBtn = document.createElement('button');
    startAllBtn.className = 'mini-btn mini-btn-primary';
    startAllBtn.textContent = '开始全程高亮引导';
    startAllBtn.addEventListener('click', async () => {
      const res = await sendBg({ type: 'NAVIS_START_GUIDE', plan });
      if (res.ok) {
        state.guideState = res.state;
        renderGuideBar();
      }
    });

    headerRow.appendChild(title);
    headerRow.appendChild(startAllBtn);
    sec.appendChild(headerRow);

    plan.guide_steps.forEach((step, idx) => {
      const stepEl = document.createElement('div');
      stepEl.className = 'step-card';

      const sTitle = document.createElement('div');
      sTitle.className = 'step-card-title';
      sTitle.textContent = `${idx + 1}. ${step.title}`;

      const sInst = document.createElement('div');
      sInst.className = 'step-card-inst';
      sInst.textContent = step.instruction;

      const sBtns = document.createElement('div');
      sBtns.className = 'step-card-btns';

      if (step.selector) {
        const hlBtn = document.createElement('button');
        hlBtn.className = 'mini-btn';
        hlBtn.textContent = '高亮定位';
        hlBtn.addEventListener('click', () => {
          sendBg({
            type: 'NAVIS_HIGHLIGHT_SINGLE_STEP',
            step,
            stepIndex: idx,
            totalSteps: plan.guide_steps.length,
          });
        });
        sBtns.appendChild(hlBtn);
      }

      if (step.target_url) {
        const navBtn = document.createElement('button');
        navBtn.className = 'mini-btn mini-btn-primary';
        navBtn.textContent = '跳转并继续';
        navBtn.addEventListener('click', async () => {
          await sendBg({ type: 'NAVIS_START_GUIDE', plan });
          await sendBg({ type: 'NAVIS_GUIDE_ACTION', action: 'jump', index: idx });
          await sendBg({ type: 'NAVIS_NAVIGATE_AND_GUIDE', url: step.target_url });
        });
        sBtns.appendChild(navBtn);
      }

      stepEl.appendChild(sTitle);
      stepEl.appendChild(sInst);
      if (sBtns.children.length > 0) stepEl.appendChild(sBtns);
      sec.appendChild(stepEl);
    });

    card.appendChild(sec);
  }

  appendCitedSourcesSection(card, citedSources);
  els.chatContainer.appendChild(card);
  els.chatContainer.scrollTop = els.chatContainer.scrollHeight;
}

function renderStandaloneHistory() {
  clearChatMessagesDom();
  const list = state.history || [];
  if (list.length === 0) {
    els.welcomeCard?.classList.remove('hidden');
    return;
  }
  for (const m of list) {
    if (m.role === 'user') {
      appendUserMessage(m.content || '');
    } else if (m.role === 'assistant') {
      if (m.web_guide_plan) {
        appendAssistantPlan(
          { ...m.web_guide_plan, reply: m.content || m.web_guide_plan.reply || '' },
          [],
          m.reasoning || ''
        );
      } else {
        appendAssistantMarkdownMessage(m.content || '');
      }
    }
  }
}

// =========================================================================
// Scholar Navis Two-Way Sync Logic
// =========================================================================
function renderSyncedMessages(tabState) {
  const msgs = Array.isArray(tabState?.messages) ? tabState.messages : [];
  const syncKey = `${tabState?.id || ''}:${tabState?.sync_version || 0}:${msgs.length}:${Boolean(
    tabState?.is_generating
  )}:${tabState?.web_context?.updatedAt || ''}`;
  if (syncKey === state.lastRenderedSyncKey) {
    return;
  }
  state.lastRenderedSyncKey = syncKey;
  state.history = msgs;

  clearChatMessagesDom();
  if (msgs.length === 0 && !tabState?.is_generating) {
    els.welcomeCard?.classList.remove('hidden');
    return;
  }
  els.welcomeCard?.classList.add('hidden');

  for (const m of msgs) {
    if (m.role === 'user') {
      appendUserMessage(m.content || '');
    } else if (m.role === 'assistant') {
      const cited = Array.isArray(m.cited_sources) ? m.cited_sources : [];
      if (m.web_guide_plan && typeof m.web_guide_plan === 'object') {
        const mergedPlan = {
          ...m.web_guide_plan,
          reply: m.content || m.web_guide_plan.reply || '',
        };
        state.lastPlan = mergedPlan;
        appendAssistantPlan(mergedPlan, cited);
      } else {
        const parsed = parseGuideResponse(m.content || '');
        if (
          parsed.guide_steps.length > 0 ||
          parsed.field_recommendations.length > 0 ||
          parsed.recommended_tool
        ) {
          state.lastPlan = parsed;
          appendAssistantPlan(parsed, cited);
        } else {
          appendAssistantMarkdownMessage(m.content || '', cited);
        }
      }
    }
  }

  if (tabState?.is_generating) {
    appendPendingMessage('Scholar Navis 正在生成回复，桌面端与扩展自动同步');
  }
}

async function loadScholarTab(tabId, { activateInGui = false, forceRender = false } = {}) {
  if (!tabId) return null;
  const res = await sendBg({
    type: 'NAVIS_SCHOLAR_LOAD_TAB',
    settings: state.settings,
    tabId,
  });
  if (!res.ok || !res.tabState) return null;
  if (activateInGui) {
    await sendBg({
      type: 'NAVIS_SCHOLAR_ACTIVATE_TAB',
      settings: state.settings,
      tabId,
    });
  }
  if (forceRender) {
    state.lastRenderedSyncKey = '';
  }
  renderSyncedMessages(res.tabState);
  return res.tabState;
}

async function refreshScholarTabs({ autoLoad = true, activateInGui = false } = {}) {
  if (!isScholarBackend()) {
    updateScholarSyncUi();
    return;
  }

  const res = await sendBg({
    type: 'NAVIS_SCHOLAR_LIST_TABS',
    settings: state.settings,
  });
  if (!res.ok) {
    state.scholarConnected = false;
    state.guiAttached = false;
    updateScholarSyncUi();
    return;
  }

  state.scholarConnected = true;
  state.guiAttached = Boolean(res.gui_attached);
  state.scholarTabs = Array.isArray(res.tabs) ? res.tabs : [];

  const exists = (id) => state.scholarTabs.some((t) => t.id === id);
  let targetId = state.selectedScholarTabId;
  if (!targetId || !exists(targetId)) {
    targetId = exists(res.active_tab_id) ? res.active_tab_id : state.scholarTabs[0]?.id || null;
  }

  els.scholarTabSelect.replaceChildren();
  if (state.scholarTabs.length === 0) {
    const emptyOpt = document.createElement('option');
    emptyOpt.value = '';
    emptyOpt.textContent = '暂无标签页，发送时自动新建';
    els.scholarTabSelect.appendChild(emptyOpt);
  } else {
    for (const t of state.scholarTabs) {
      const opt = document.createElement('option');
      opt.value = t.id;
      const tags = [];
      if (t.has_web_context) tags.push('网页');
      if (t.is_generating) tags.push('生成中');
      const suffix = tags.length ? ` · ${tags.join('/')}` : '';
      opt.textContent = `${t.name} [${t.message_count}]${suffix}`;
      els.scholarTabSelect.appendChild(opt);
    }
  }

  if (targetId) {
    els.scholarTabSelect.value = targetId;
  }
  if (targetId !== state.selectedScholarTabId) {
    state.selectedScholarTabId = targetId;
    state.lastRenderedSyncKey = '';
    await chrome.storage.local.set({ [SCHOLAR_TAB_KEY]: targetId || '' });
  }

  updateScholarSyncUi();
  if (autoLoad && targetId) {
    await loadScholarTab(targetId, { activateInGui });
  }
}

function startPollingLoop() {
  if (state.pollTimer) clearInterval(state.pollTimer);
  state.pollTimer = setInterval(() => {
    if (!state.busy && !document.hidden && isScholarBackend() && els.settingsView.classList.contains('hidden')) {
      refreshScholarTabs({ autoLoad: true, activateInGui: false }).catch(() => {});
    }
  }, 2500);
}

// =========================================================================
// Sending Queries (Streaming in Both Synced & Standalone Modes)
// =========================================================================
async function handleSendQuery(overrideQuery = null) {
  if (state.busy) return;
  const query = (overrideQuery ?? els.userInput.value).trim();
  if (!query) return;

  if (!overrideQuery) els.userInput.value = '';
  state.busy = true;
  setSendButtonState(true, isScholarBackend() ? '同步生成中...' : '分析网页中...');

  appendUserMessage(query);
  const streamCard = createStreamingAssistantCard(
    isScholarBackend() ? '正在连接 Scholar Navis...' : '正在思考并分析网页...'
  );

  try {
    await refreshSnapshot();

    if (isScholarBackend()) {
      const webContext = buildCurrentWebContext(query);

      if (!state.selectedScholarTabId || !state.scholarTabs.some((t) => t.id === state.selectedScholarTabId)) {
        const created = await sendBg({
          type: 'NAVIS_SCHOLAR_CREATE_TAB',
          settings: state.settings,
          name: suggestTabName(),
          webContext,
        });
        if (!created.ok || !created.tab?.id) {
          throw new Error(created.error || '无法连接 Scholar Navis 创建同步标签页');
        }
        state.selectedScholarTabId = created.tab.id;
        await chrome.storage.local.set({ [SCHOLAR_TAB_KEY]: state.selectedScholarTabId });
        await refreshScholarTabs({ autoLoad: false });
      }

      const streamRes = await sendBgStream(
        {
          type: 'NAVIS_SCHOLAR_SEND_IN_TAB_STREAM',
          settings: state.settings,
          tabId: state.selectedScholarTabId,
          prompt: query,
          displayText: query,
          webContext,
          useAcademicAgent: state.useScholarTools,
          useExternalTools: false,
        },
        {
          onStatus: (phase, detail) => streamCard.setStatus(phase, detail),
          onClearStatus: () => streamCard.clearStatus(),
          onChunk: (reasoning, content) => streamCard.appendChunk(reasoning, content),
        }
      );

      if (!streamRes?.result) {
        throw new Error('Scholar Navis 生成失败');
      }

      streamCard.remove();
      const tabState = await loadScholarTab(state.selectedScholarTabId, { forceRender: true });
      await refreshScholarTabs({ autoLoad: false });

      const replyMsg = streamRes.result.message || {};
      let plan = replyMsg.web_guide_plan || null;
      if (!plan && replyMsg.content) {
        const parsed = parseGuideResponse(replyMsg.content);
        if (
          parsed.guide_steps.length > 0 ||
          parsed.field_recommendations.length > 0 ||
          parsed.recommended_tool
        ) {
          plan = parsed;
        }
      }
      if (!plan && tabState?.messages?.length) {
        const lastAssistant = [...tabState.messages].reverse().find((m) => m.role === 'assistant');
        plan = lastAssistant?.web_guide_plan || null;
      }
      if (plan) {
        state.lastPlan = plan;
        if (plan.guide_steps?.length && plan.guide_steps[0].selector) {
          const startRes = await sendBg({ type: 'NAVIS_START_GUIDE', plan });
          if (startRes.ok) {
            state.guideState = startRes.state;
            renderGuideBar();
          }
        }
      }
      return;
    }

    // Standalone OpenAI / Gemini mode (local to extension with SSE streaming)
    if (!state.snapshot) {
      throw new Error('未能读取当前网页 DOM，请确认当前标签页为常规 http/https 网页并重试。');
    }

    const messages = buildGuideMessages({
      userQuery: query,
      pageSnapshot: state.snapshot,
      siteIndex: state.siteIndex,
      history: state.history,
      activeGuide: state.guideState,
    });

    const streamRes = await sendBgStream(
      {
        type: 'NAVIS_LLM_CHAT_STREAM',
        settings: state.settings,
        messages,
      },
      {
        onStatus: (phase, detail) => streamCard.setStatus(phase, detail),
        onClearStatus: () => streamCard.clearStatus(),
        onChunk: (reasoning, content) => streamCard.appendChunk(reasoning, content),
      }
    );

    const acc = streamCard.getAccumulated();
    const rawContent = streamRes?.content || acc.content;
    if (!rawContent) {
      throw new Error('AI 响应为空');
    }

    streamCard.remove();
    const plan = parseGuideResponse(rawContent);
    state.lastPlan = plan;
    state.history.push({ role: 'user', content: query });
    state.history.push({
      role: 'assistant',
      content: plan.reply,
      reasoning: acc.reasoning || undefined,
      web_guide_plan:
        plan.guide_steps.length || plan.field_recommendations.length || plan.recommended_tool
          ? plan
          : undefined,
    });
    await chrome.storage.local.set({ [STANDALONE_HISTORY_KEY]: state.history.slice(-40) });
    appendAssistantPlan(plan, [], acc.reasoning);

    if (plan.guide_steps?.length && plan.guide_steps[0].selector) {
      const startRes = await sendBg({ type: 'NAVIS_START_GUIDE', plan });
      if (startRes.ok) {
        state.guideState = startRes.state;
        renderGuideBar();
      }
    }
  } catch (err) {
    streamCard.remove();
    appendErrorMessage(`请求失败: ${err?.message || err}`);
  } finally {
    state.busy = false;
    setSendButtonState(false, '发送引导请求');
  }
}

// =========================================================================
// Event Bindings
// =========================================================================
els.btnRefreshDom.addEventListener('click', refreshSnapshot);

els.btnCrawlSite.addEventListener('click', async () => {
  els.btnCrawlSite.disabled = true;
  els.btnCrawlSite.textContent = '扫描中...';
  els.crawlProgressBar.classList.remove('hidden');
  els.crawlProgressBar.textContent = '正在扫描同域菜单与工具页...';
  const res = await sendBg({ type: 'NAVIS_CRAWL_SITE' });
  els.btnCrawlSite.disabled = false;
  els.btnCrawlSite.textContent = '扫描全站';
  if (res.ok) {
    state.siteIndex = res.siteIndex;
    state.snapshot = res.snapshot;
    updateStatusChips();
    renderIndexList();

    // Auto-sync updated site index to current Scholar Navis tab if connected
    if (isScholarBackend() && state.selectedScholarTabId) {
      const webContext = buildCurrentWebContext();
      if (webContext) {
        await sendBg({
          type: 'NAVIS_SCHOLAR_SYNC_WEB_CONTEXT',
          settings: state.settings,
          tabId: state.selectedScholarTabId,
          webContext,
        });
      }
    }

    showBannerNotice(
      `扫描完成：抓取 ${res.siteIndex.fetchedPages} 页，索引 ${res.siteIndex.toolCount} 个入口。`,
      3500
    );
  } else {
    els.crawlProgressBar.textContent = `扫描失败: ${res.error}`;
  }
});

els.scholarTabSelect.addEventListener('change', async () => {
  const nextId = els.scholarTabSelect.value;
  if (!nextId) return;
  state.selectedScholarTabId = nextId;
  state.lastRenderedSyncKey = '';
  await chrome.storage.local.set({ [SCHOLAR_TAB_KEY]: nextId });
  await loadScholarTab(nextId, { activateInGui: true, forceRender: true });
});

els.btnNewScholarTab.addEventListener('click', async () => {
  await refreshSnapshot();
  const webContext = buildCurrentWebContext();
  const res = await sendBg({
    type: 'NAVIS_SCHOLAR_CREATE_TAB',
    settings: state.settings,
    name: suggestTabName(),
    webContext,
  });
  if (!res.ok || !res.tab?.id) {
    appendErrorMessage(`新建标签页失败: ${res.error || '未知错误'}`);
    return;
  }
  state.selectedScholarTabId = res.tab.id;
  state.lastRenderedSyncKey = '';
  await chrome.storage.local.set({ [SCHOLAR_TAB_KEY]: res.tab.id });
  await refreshScholarTabs({ autoLoad: true, activateInGui: true });
  showBannerNotice(`已新建并同步标签页「${res.tab.name}」`);
});

els.btnSyncWebCtx.addEventListener('click', async () => {
  await refreshSnapshot();
  const webContext = buildCurrentWebContext();
  if (!webContext) {
    showBannerNotice('当前标签页不是常规 http/https 网页，无可同步上下文');
    return;
  }
  if (!state.selectedScholarTabId) {
    const created = await sendBg({
      type: 'NAVIS_SCHOLAR_CREATE_TAB',
      settings: state.settings,
      name: suggestTabName(),
      webContext,
    });
    if (!created.ok || !created.tab?.id) {
      appendErrorMessage(`同步失败: ${created.error || '无法创建标签页'}`);
      return;
    }
    state.selectedScholarTabId = created.tab.id;
    await chrome.storage.local.set({ [SCHOLAR_TAB_KEY]: created.tab.id });
    await refreshScholarTabs({ autoLoad: true });
    showBannerNotice('已创建标签页并保存当前网页上下文');
    return;
  }

  const res = await sendBg({
    type: 'NAVIS_SCHOLAR_SYNC_WEB_CONTEXT',
    settings: state.settings,
    tabId: state.selectedScholarTabId,
    webContext,
  });
  if (res.ok) {
    showBannerNotice('已将当前网页菜单/表单/站点索引同步保存到 Scholar Navis 标签页');
    await refreshScholarTabs({ autoLoad: false });
  } else {
    appendErrorMessage(`同步网页上下文失败: ${res.error}`);
  }
});

els.chkScholarTools.addEventListener('change', async () => {
  state.useScholarTools = Boolean(els.chkScholarTools.checked);
  await chrome.storage.local.set({ [SCHOLAR_TOOLS_KEY]: state.useScholarTools });
});

els.btnIndexToggle.addEventListener('click', () => {
  els.indexDrawer.classList.toggle('hidden');
  renderIndexList();
});
els.btnCloseIndex.addEventListener('click', () => els.indexDrawer.classList.add('hidden'));
els.indexFilterInput.addEventListener('input', renderIndexList);

els.btnSettingsToggle.addEventListener('click', () => openSettingsView(true));
els.btnCloseSettings.addEventListener('click', () => openSettingsView(false));
els.cfgBackend.addEventListener('change', toggleBackendPanels);
els.cfgTheme?.addEventListener('change', async () => {
  const mode = els.cfgTheme.value || 'auto';
  applyTheme(mode);
  await chrome.storage.local.set({ [THEME_KEY]: state.theme });
});

els.btnTestConn.addEventListener('click', async () => {
  const cfg = readSettingsForm();
  els.settingsStatus.className = 'settings-status';
  els.settingsStatus.textContent = '正在测试连接...';

  const res = await sendBg({ type: 'NAVIS_LLM_TEST', settings: cfg });
  if (!res.ok) {
    els.settingsStatus.className = 'settings-status error';
    els.settingsStatus.textContent = res.error;
    return;
  }

  const info = res.result;
  els.settingsStatus.className = 'settings-status ok';
  els.settingsStatus.textContent = info.message;

  if (info.backend === 'scholar_navis' && Array.isArray(info.providers)) {
    els.cfgScholarProvider.replaceChildren();
    const defOpt = document.createElement('option');
    defOpt.value = '';
    defOpt.textContent = '默认激活配置源';
    els.cfgScholarProvider.appendChild(defOpt);

    for (const p of info.providers) {
      const opt = document.createElement('option');
      opt.value = p.id;
      opt.textContent = `${p.name}${p.is_active ? ' · 当前激活' : ''}`;
      els.cfgScholarProvider.appendChild(opt);
    }
    if (cfg.scholarProviderId) {
      els.cfgScholarProvider.value = cfg.scholarProviderId;
    }
    if (info.activeProvider && !els.cfgScholarModel.value.trim()) {
      els.cfgScholarModel.value = info.activeProvider.current_model || '';
    }
  } else if (Array.isArray(info.models) && info.models.length > 0) {
    if (info.backend === 'openai' && !els.cfgOpenaiModel.value.trim()) {
      els.cfgOpenaiModel.value = info.models[0];
    } else if (info.backend === 'gemini' && !els.cfgGeminiModel.value.trim()) {
      els.cfgGeminiModel.value = info.models[0];
    }
  }
});

els.btnSaveSettings.addEventListener('click', async () => {
  const cfg = readSettingsForm();
  const nextTheme = els.cfgTheme?.value || state.theme || 'auto';
  applyTheme(nextTheme);
  state.settings = cfg;
  await chrome.storage.local.set({
    [SETTINGS_KEY]: cfg,
    [THEME_KEY]: state.theme,
  });
  els.settingsStatus.className = 'settings-status ok';
  els.settingsStatus.textContent = '设置已保存。';
  updateScholarSyncUi();
  if (isScholarBackend()) {
    state.lastRenderedSyncKey = '';
    await refreshScholarTabs({ autoLoad: true });
  } else {
    renderStandaloneHistory();
  }
});

els.btnStopGuide.addEventListener('click', async () => {
  const res = await sendBg({ type: 'NAVIS_GUIDE_ACTION', action: 'stop' });
  if (res.ok) {
    state.guideState = res.state;
    renderGuideBar();
  }
});
els.btnGuidePrev.addEventListener('click', async () => {
  const res = await sendBg({ type: 'NAVIS_GUIDE_ACTION', action: 'prev' });
  if (res.ok) {
    state.guideState = res.state;
    renderGuideBar();
  }
});
els.btnGuideNext.addEventListener('click', async () => {
  const res = await sendBg({ type: 'NAVIS_GUIDE_ACTION', action: 'next' });
  if (res.ok) {
    state.guideState = res.state;
    renderGuideBar();
  }
});
els.btnGuideRelocate.addEventListener('click', async () => {
  const step = getCurrentStep(state.guideState);
  if (!step) return;
  await sendBg({
    type: 'NAVIS_HIGHLIGHT_SINGLE_STEP',
    step,
    stepIndex: state.guideState.currentIndex,
    totalSteps: state.guideState.steps.length,
  });
});

els.btnSend.addEventListener('click', () => handleSendQuery());
els.userInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    handleSendQuery();
  }
});

els.btnClearChat.addEventListener('click', async () => {
  if (isScholarBackend() && state.selectedScholarTabId) {
    const res = await sendBg({
      type: 'NAVIS_SCHOLAR_CLEAR_TAB',
      settings: state.settings,
      tabId: state.selectedScholarTabId,
    });
    if (!res.ok) {
      appendErrorMessage(`清空失败: ${res.error}`);
      return;
    }
    state.lastRenderedSyncKey = '';
    await refreshScholarTabs({ autoLoad: true });
    return;
  }

  state.history = [];
  await chrome.storage.local.remove(STANDALONE_HISTORY_KEY);
  clearChatMessagesDom();
  els.welcomeCard?.classList.remove('hidden');
});

document.querySelectorAll('.prompt-chip').forEach((btn) => {
  btn.addEventListener('click', () => {
    handleSendQuery(btn.dataset.prompt || btn.textContent);
  });
});

// Listen for background state / crawl / tab changes
chrome.runtime.onMessage.addListener((msg) => {
  if (!msg || typeof msg !== 'object') return;
  if (msg.type === 'NAVIS_GUIDE_STATE_UPDATED') {
    state.guideState = msg.state;
    renderGuideBar();
  } else if (msg.type === 'NAVIS_CRAWL_PROGRESS' && msg.progress) {
    const { fetchedCount, maxPages, indexedCount } = msg.progress;
    els.crawlProgressBar.classList.remove('hidden');
    els.crawlProgressBar.textContent = `正在扫描 (${fetchedCount}/${maxPages} 页)，已发现 ${indexedCount} 个入口...`;
  }
});

chrome.tabs.onActivated.addListener(() => {
  refreshSnapshot();
});
chrome.tabs.onUpdated.addListener((_tabId, changeInfo, tab) => {
  if (changeInfo.status === 'complete' && tab.active) {
    refreshSnapshot();
  }
});

// Initial load
(async () => {
  await loadSettings();
  await refreshSnapshot();
  if (isScholarBackend()) {
    await refreshScholarTabs({ autoLoad: true, activateInGui: false });
  }
  startPollingLoop();
})();
