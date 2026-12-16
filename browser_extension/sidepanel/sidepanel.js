import {
  buildGuideMessages,
  parseGuideResponse,
  resolveSelectLabelsInPlan,
  summarizeWebContextForTab,
} from '../shared/form_analyzer.js';
import { getCurrentStep } from '../shared/guide_state_machine.js';
import {
  LANG_KEY,
  formatFriendlyError,
  nextLanguagePref,
  normalizeLanguagePref,
  resolveLanguage,
  t,
} from '../shared/i18n.js';
import { createSvgIcon } from '../shared/icons.js';
import { DEFAULT_LLM_SETTINGS } from '../shared/llm_client.js';
import { renderMarkdownSafe } from '../shared/markdown_renderer.js';

const SETTINGS_KEY = 'navis_llm_settings';
const THEME_KEY = 'navis_theme';
const PRIVACY_ACCEPTED_KEY = 'navis_privacy_accepted_v1';
const SCHOLAR_TAB_KEY = 'navis_scholar_tab_id';
const SCHOLAR_LIT_TOOLS_KEY = 'navis_scholar_use_literature';
const SCHOLAR_OTHER_TOOLS_KEY = 'navis_scholar_use_other';
const STANDALONE_HISTORY_KEY = 'navis_standalone_history';

const state = {
  privacyAccepted: false,
  privacyReturnView: 'chat',
  currentView: 'privacy',
  langPref: 'auto',
  resolvedLang: resolveLanguage('auto'),
  snapshot: null,
  siteIndex: null,
  guideState: null,
  theme: 'auto',
  settings: { ...DEFAULT_LLM_SETTINGS },
  history: [], // { role, content, ... }
  busy: false,
  activeStreamPort: null,
  attachedImages: [], // [{ name, dataUrl }]
  selectedScholarTabId: null,
  scholarTabs: [],
  scholarConnected: false,
  guiAttached: false,
  useLiteratureTools: false, // Default OFF for speed
  useOtherTools: true, // Default ON for accuracy
  importedFiles: [],
  workspaceScratchFiles: [],
  workspaceOutputFiles: [],
  workspaceSyncKey: '',
  activePreview: null,
  activePreviewObjectUrl: null,
  lastRenderedSyncKey: '',
  lastTabState: null,
  lastPlan: null,
  pendingFulltext: [],
  submittingFulltext: false,
  pollTimer: null,
};

const els = {
  privacyView: document.getElementById('privacyView'),
  btnPrivacyBack: document.getElementById('btnPrivacyBack'),
  privacyLangSelect: document.getElementById('privacyLangSelect'),
  btnAcceptPrivacy: document.getElementById('btnAcceptPrivacy'),
  chatView: document.getElementById('chatView'),
  settingsView: document.getElementById('settingsView'),
  aboutView: document.getElementById('aboutView'),
  pageDomain: document.getElementById('pageDomain'),
  chipMenus: document.getElementById('chipMenus'),
  chipForms: document.getElementById('chipForms'),
  chipFrames: document.getElementById('chipFrames'),
  chipData: document.getElementById('chipData'),
  chipIndex: document.getElementById('chipIndex'),
  crawlProgressBar: document.getElementById('crawlProgressBar'),
  scholarSyncBar: document.getElementById('scholarSyncBar'),
  scholarSyncBadge: document.getElementById('scholarSyncBadge'),
  scholarTabSelect: document.getElementById('scholarTabSelect'),
  btnNewScholarTab: document.getElementById('btnNewScholarTab'),
  btnSyncWebCtx: document.getElementById('btnSyncWebCtx'),
  btnCrawlSite: document.getElementById('btnCrawlSite'),
  btnRefreshDom: document.getElementById('btnRefreshDom'),
  btnCloseData: document.getElementById('btnCloseData'),
  btnImportPageText: document.getElementById('btnImportPageText'),
  btnImportSelection: document.getElementById('btnImportSelection'),
  dataFilterInput: document.getElementById('dataFilterInput'),
  dataPreviewBox: document.getElementById('dataPreviewBox'),
  dataPreviewTitle: document.getElementById('dataPreviewTitle'),
  btnSavePreview: document.getElementById('btnSavePreview'),
  btnClosePreview: document.getElementById('btnClosePreview'),
  dataPreviewImgWrap: document.getElementById('dataPreviewImgWrap'),
  dataPreviewBody: document.getElementById('dataPreviewBody'),
  dataDrawer: document.getElementById('dataDrawer'),
  dataDrawerBody: document.getElementById('dataDrawerBody'),
  btnCloseIndex: document.getElementById('btnCloseIndex'),
  indexDrawer: document.getElementById('indexDrawer'),
  indexFilterInput: document.getElementById('indexFilterInput'),
  indexList: document.getElementById('indexList'),
  fulltextBanner: document.getElementById('fulltextBanner'),
  fulltextBadge: document.getElementById('fulltextBadge'),
  fulltextPaperTitle: document.getElementById('fulltextPaperTitle'),
  fulltextPaperMeta: document.getElementById('fulltextPaperMeta'),
  btnFulltextOpenPage: document.getElementById('btnFulltextOpenPage'),
  btnFulltextSubmit: document.getElementById('btnFulltextSubmit'),
  btnFulltextPickPdf: document.getElementById('btnFulltextPickPdf'),
  fulltextPdfInput: document.getElementById('fulltextPdfInput'),
  btnFulltextSkip: document.getElementById('btnFulltextSkip'),
  btnSettingsToggle: document.getElementById('btnSettingsToggle'),
  btnCloseSettings: document.getElementById('btnCloseSettings'),
  cfgLanguage: document.getElementById('cfgLanguage'),
  cfgTheme: document.getElementById('cfgTheme'),
  cfgBackend: document.getElementById('cfgBackend'),
  panelScholar: document.getElementById('panelScholar'),
  panelOpenai: document.getElementById('panelOpenai'),
  panelGemini: document.getElementById('panelGemini'),
  cfgScholarUrl: document.getElementById('cfgScholarUrl'),
  cfgScholarKey: document.getElementById('cfgScholarKey'),
  cfgOpenaiUrl: document.getElementById('cfgOpenaiUrl'),
  cfgOpenaiKey: document.getElementById('cfgOpenaiKey'),
  cfgOpenaiModel: document.getElementById('cfgOpenaiModel'),
  cfgGeminiUrl: document.getElementById('cfgGeminiUrl'),
  cfgGeminiKey: document.getElementById('cfgGeminiKey'),
  cfgGeminiModel: document.getElementById('cfgGeminiModel'),
  btnOpenAbout: document.getElementById('btnOpenAbout'),
  btnCloseAbout: document.getElementById('btnCloseAbout'),
  btnViewPrivacy: document.getElementById('btnViewPrivacy'),
  btnViewPrivacyFromAbout: document.getElementById('btnViewPrivacyFromAbout'),
  aboutVersion: document.getElementById('aboutVersion'),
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
  scholarLitToggleWrap: document.getElementById('scholarLitToggleWrap'),
  scholarOtherToggleWrap: document.getElementById('scholarOtherToggleWrap'),
  chkScholarLiterature: document.getElementById('chkScholarLiterature'),
  chkScholarOtherTools: document.getElementById('chkScholarOtherTools'),
  scholarToolsHint: document.getElementById('scholarToolsHint'),
  imagePreviewStrip: document.getElementById('imagePreviewStrip'),
  btnCaptureScreen: document.getElementById('btnCaptureScreen'),
  btnUploadImage: document.getElementById('btnUploadImage'),
  imageFileInput: document.getElementById('imageFileInput'),
  btnStopGeneration: document.getElementById('btnStopGeneration'),
  userInput: document.getElementById('userInput'),
  btnSend: document.getElementById('btnSend'),
  btnClearChat: document.getElementById('btnClearChat'),
};

function msg(key, vars = null) {
  return t(state.resolvedLang, key, vars);
}

function isScholarBackend() {
  return (state.settings?.backend || 'scholar_navis') === 'scholar_navis';
}

function getBackendBaseUrl(cfg = state.settings) {
  const c = cfg || state.settings || DEFAULT_LLM_SETTINGS;
  if (c.backend === 'openai') return c.openaiBaseUrl || DEFAULT_LLM_SETTINGS.openaiBaseUrl;
  if (c.backend === 'gemini') return c.geminiBaseUrl || DEFAULT_LLM_SETTINGS.geminiBaseUrl;
  return c.scholarBaseUrl || DEFAULT_LLM_SETTINGS.scholarBaseUrl;
}

function resolveFriendlyError(rawErr, overrideSettings = null) {
  const cfg = overrideSettings || state.settings || DEFAULT_LLM_SETTINGS;
  return formatFriendlyError(rawErr, {
    lang: state.resolvedLang,
    backend: cfg.backend || 'scholar_navis',
    baseUrl: getBackendBaseUrl(cfg),
  });
}

function showFriendlyActionError(prefixKey, rawErr, overrideSettings = null) {
  const cfg = overrideSettings || state.settings || DEFAULT_LLM_SETTINGS;
  const info = resolveFriendlyError(rawErr, cfg);
  if (info.isConnectionError && (cfg.backend || 'scholar_navis') === 'scholar_navis') {
    state.scholarConnected = false;
    state.guiAttached = false;
    updateScholarSyncUi();
  }
  const text = prefixKey ? msg(prefixKey, { err: info.text }) : info.text;
  appendErrorMessage(text, {
    showSettings: info.isConnectionError || info.isAuthError,
    showRetry: info.isConnectionError && (cfg.backend || 'scholar_navis') === 'scholar_navis',
  });
}

function closeAllDrawers() {
  els.indexDrawer?.classList.add('hidden');
  els.dataDrawer?.classList.add('hidden');
  els.btnIndexToggle?.classList.remove('active');
  els.btnDataToggle?.classList.remove('active');
  els.chipData?.classList.remove('active');
}

function toggleDrawer(target) {
  const isData = target === 'data';
  const drawer = isData ? els.dataDrawer : els.indexDrawer;
  if (!drawer) return;
  const willOpen = drawer.classList.contains('hidden');
  closeAllDrawers();
  if (!willOpen) return;
  drawer.classList.remove('hidden');
  if (isData) {
    els.btnDataToggle?.classList.add('active');
    els.chipData?.classList.add('active');
    renderDataDrawer();
    syncWorkspaceFiles({ quiet: true });
  } else {
    els.btnIndexToggle?.classList.add('active');
    renderIndexList();
  }
}

function showView(viewName) {
  state.currentView = viewName;
  closeAllDrawers();
  els.privacyView?.classList.toggle('hidden', viewName !== 'privacy');
  els.chatView?.classList.toggle('hidden', viewName !== 'chat');
  els.settingsView?.classList.toggle('hidden', viewName !== 'settings');
  els.aboutView?.classList.toggle('hidden', viewName !== 'about');
  if (els.btnPrivacyBack) {
    els.btnPrivacyBack.classList.toggle('hidden', !state.privacyAccepted);
  }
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

function applyStaticI18nToDom() {
  document.documentElement.lang = state.resolvedLang === 'zh' ? 'zh-CN' : 'en';

  document.querySelectorAll('[data-i18n]').forEach((el) => {
    const key = el.getAttribute('data-i18n');
    if (key) el.textContent = msg(key);
  });
  document.querySelectorAll('[data-i18n-placeholder]').forEach((el) => {
    const key = el.getAttribute('data-i18n-placeholder');
    if (key) el.setAttribute('placeholder', msg(key));
  });
  document.querySelectorAll('[data-i18n-title]').forEach((el) => {
    const key = el.getAttribute('data-i18n-title');
    if (key) el.setAttribute('title', msg(key));
  });
  document.querySelectorAll('[data-i18n-aria]').forEach((el) => {
    const key = el.getAttribute('data-i18n-aria');
    if (key) el.setAttribute('aria-label', msg(key));
  });
  document.querySelectorAll('[data-i18n-prompt]').forEach((el) => {
    const key = el.getAttribute('data-i18n-prompt');
    if (key) el.setAttribute('data-prompt', msg(key));
  });

  if (els.quickLangBadge) {
    els.quickLangBadge.textContent = msg(`lang_badge_${state.langPref}`);
  }
  if (els.cfgLanguage) {
    els.cfgLanguage.value = state.langPref;
  }
  if (els.privacyLangSelect) {
    els.privacyLangSelect.value = state.langPref;
  }
}

async function applyLanguage(pref, { persist = true, notifyOverlay = true } = {}) {
  state.langPref = normalizeLanguagePref(pref);
  state.resolvedLang = resolveLanguage(state.langPref);

  applyStaticI18nToDom();
  updateStatusChips();
  updateScholarSyncUi();
  renderScholarTabOptions();
  renderIndexList();
  renderDataDrawer();
  renderGuideBar();
  setSendButtonState(
    state.busy,
    state.busy ? msg(isScholarBackend() ? 'btn_send_syncing' : 'btn_send_analyzing') : msg('btn_send')
  );

  if (isScholarBackend() && state.lastTabState) {
    state.lastRenderedSyncKey = '';
    renderSyncedMessages(state.lastTabState);
  } else if (!isScholarBackend()) {
    renderStandaloneHistory();
  }

  if (persist) {
    await chrome.storage.local.set({ [LANG_KEY]: state.langPref });
  }
  if (notifyOverlay) {
    sendBg({ type: 'NAVIS_SET_LANGUAGE', language: state.langPref }).catch(() => {});
  }
}

function setSendButtonState(busy, label = null) {
  const isBusy = Boolean(busy);
  els.btnSend.disabled = isBusy;
  els.btnSend.classList.toggle('hidden', isBusy);
  els.btnStopGeneration?.classList.toggle('hidden', !isBusy);
  const icon = createSvgIcon(isBusy ? 'loader' : 'send', {
    size: 13,
    className: isBusy ? 'svg-spin' : '',
  });
  const span = document.createElement('span');
  span.textContent = label || msg('btn_send');
  els.btnSend.replaceChildren(icon, span);
}

function renderImagePreviews() {
  if (!els.imagePreviewStrip) return;
  const imgs = state.attachedImages || [];
  els.imagePreviewStrip.replaceChildren();
  if (imgs.length === 0) {
    els.imagePreviewStrip.classList.add('hidden');
    return;
  }
  els.imagePreviewStrip.classList.remove('hidden');
  imgs.forEach((item, idx) => {
    const wrap = document.createElement('div');
    wrap.className = 'image-preview-item';
    const img = document.createElement('img');
    img.src = item.dataUrl;
    img.alt = item.name || `image-${idx + 1}`;
    const rm = document.createElement('button');
    rm.type = 'button';
    rm.className = 'image-preview-remove';
    rm.textContent = '×';
    rm.addEventListener('click', () => {
      state.attachedImages.splice(idx, 1);
      renderImagePreviews();
    });
    wrap.append(img, rm);
    els.imagePreviewStrip.appendChild(wrap);
  });
}

async function captureVisibleTabImage() {
  const res = await sendBg({ type: 'NAVIS_CAPTURE_VISIBLE_TAB' });
  if (!res?.ok || !res.dataUrl) {
    showBannerNotice(msg('notice_screenshot_failed', { err: res?.error || 'Unknown' }), 3500);
    return false;
  }
  if (state.attachedImages.length >= 6) {
    state.attachedImages.shift();
  }
  state.attachedImages.push({
    name: `screenshot-${Date.now()}.png`,
    dataUrl: res.dataUrl,
  });
  renderImagePreviews();
  showBannerNotice(msg('notice_screenshot_added'), 2600);
  return true;
}

function abortActiveStream() {
  const port = state.activeStreamPort;
  if (!port) return;
  try {
    port.postMessage({ type: 'NAVIS_ABORT_STREAM' });
  } catch {
    try {
      port.disconnect();
    } catch {
      // ignore
    }
  }
}

function openSettingsView(open) {
  if (!state.privacyAccepted) {
    showView('privacy');
    return;
  }
  const showSettings = Boolean(open);
  if (showSettings) {
    populateSettingsForm(state.settings);
    if (els.cfgTheme) els.cfgTheme.value = state.theme || 'auto';
    if (els.cfgLanguage) els.cfgLanguage.value = state.langPref || 'auto';
    showView('settings');
  } else {
    showView('chat');
  }
}

function sendBg(msgPayload) {
  return new Promise((resolve) => {
    chrome.runtime.sendMessage(msgPayload, (res) => {
      if (chrome.runtime.lastError) {
        resolve({ ok: false, error: chrome.runtime.lastError.message });
      } else {
        resolve(res || { ok: false, error: 'Empty response' });
      }
    });
  });
}

function sendBgStream(msgPayload, { onStatus, onClearStatus, onChunk } = {}) {
  return new Promise((resolve, reject) => {
    let port;
    try {
      port = chrome.runtime.connect({ name: 'navis_stream' });
    } catch (err) {
      reject(err);
      return;
    }

    let settled = false;
    state.activeStreamPort = port;
    const finish = (fn, value) => {
      if (settled) return;
      settled = true;
      if (state.activeStreamPort === port) {
        state.activeStreamPort = null;
      }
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
      } else if (ev.type === 'aborted') {
        finish(resolve, { aborted: true });
      } else if (ev.type === 'error') {
        finish(reject, new Error(ev.error || msg('err_scholar_gen_failed')));
      }
    });

    port.onDisconnect.addListener(() => {
      if (!settled) {
        const errMsg = chrome.runtime.lastError?.message || 'Stream disconnected';
        finish(reject, new Error(errMsg));
      }
    });

    port.postMessage(msgPayload);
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
  const title = String(snap.topTitle || '').replace(/\s+/g, ' ').trim();
  if (title) return title.slice(0, 48);
  try {
    const u = new URL(snap.topUrl || '');
    return u.host || 'Web Guide';
  } catch {
    return 'Web Guide';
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
function renderFormattedMarkdown(container, rawText) {
  renderMarkdownSafe(container, rawText, {
    copyLabel: msg('btn_copy_code'),
    copiedLabel: msg('btn_copied_code'),
  });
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
  const wsCount = isScholarBackend()
    ? getMergedScratchFiles().length + (state.workspaceOutputFiles || []).length
    : 0;
  const pageDataCount = snap
    ? (snap.downloads || []).length +
      (snap.tables || []).length +
      (snap.sequences || []).length +
      (snap.accessions || []).length
    : 0;
  if (els.chipData) {
    els.chipData.textContent = msg('chip_data', { n: pageDataCount + wsCount });
  }

  if (!snap) {
    els.pageDomain.textContent = msg('page_unreadable');
    els.chipMenus.textContent = msg('chip_menus', { n: 0 });
    els.chipForms.textContent = msg('chip_forms', { n: 0 });
    els.chipFrames.textContent = msg('chip_frames', { n: 0 });
    els.chipIndex.textContent = msg('chip_index_unknown');
    return;
  }

  try {
    const u = new URL(snap.topUrl);
    els.pageDomain.textContent = `${u.host} · ${snap.topTitle || u.pathname}`;
  } catch {
    els.pageDomain.textContent = snap.topTitle || snap.topUrl || '';
  }

  els.chipMenus.textContent = msg('chip_menus', { n: (snap.menus || []).length });
  els.chipForms.textContent = msg('chip_forms', { n: (snap.forms || []).length });
  els.chipFrames.textContent = msg('chip_frames', { n: snap.frameCount || 0 });

  if (state.siteIndex?.toolCount) {
    const expiredTag = state.siteIndex.expired ? msg('chip_index_expired_suffix') : '';
    els.chipIndex.textContent = `${msg('chip_index_count', { n: state.siteIndex.toolCount })}${expiredTag}`;
  } else {
    els.chipIndex.textContent = msg('chip_index_unscanned');
  }
}

function updateScholarSyncUi() {
  const isScholar = isScholarBackend();
  els.scholarSyncBar.classList.toggle('hidden', !isScholar);

  // Keep both split tool switches visible in UI; disable without erasing user checked state
  els.composerOpts.classList.remove('hidden');
  if (els.chkScholarLiterature) {
    els.chkScholarLiterature.disabled = !isScholar;
  }
  if (els.chkScholarOtherTools) {
    els.chkScholarOtherTools.disabled = !isScholar;
  }
  els.scholarLitToggleWrap?.classList.toggle('disabled', !isScholar);
  els.scholarOtherToggleWrap?.classList.toggle('disabled', !isScholar);
  els.scholarToolsHint?.classList.toggle('hidden', isScholar);

  if (!isScholar) {
    renderDataDrawer();
    return;
  }

  if (!state.scholarConnected) {
    els.scholarSyncBadge.className = 'sync-badge disconnected';
    els.scholarSyncBadge.textContent = msg('sync_disconnected');
  } else if (state.guiAttached) {
    els.scholarSyncBadge.className = 'sync-badge connected-gui';
    els.scholarSyncBadge.textContent = msg('sync_connected_gui');
  } else {
    els.scholarSyncBadge.className = 'sync-badge connected-headless';
    els.scholarSyncBadge.textContent = msg('sync_connected_headless');
  }
  if (els.dataDrawer && !els.dataDrawer.classList.contains('hidden')) {
    renderDataDrawer();
  }
}

function renderScholarTabOptions() {
  if (!els.scholarTabSelect) return;
  const tabs = state.scholarTabs || [];
  const prevTarget = state.selectedScholarTabId;
  els.scholarTabSelect.replaceChildren();
  if (tabs.length === 0) {
    const emptyOpt = document.createElement('option');
    emptyOpt.value = '';
    emptyOpt.textContent = msg('sync_tab_empty_option');
    els.scholarTabSelect.appendChild(emptyOpt);
  } else {
    for (const tabItem of tabs) {
      const opt = document.createElement('option');
      opt.value = tabItem.id;
      const tags = [];
      if (tabItem.has_web_context) tags.push(msg('sync_tab_tag_web'));
      if (tabItem.is_generating) tags.push(msg('sync_tab_tag_gen'));
      const suffix = tags.length ? ` · ${tags.join('/')}` : '';
      opt.textContent = `${tabItem.name} [${tabItem.message_count}]${suffix}`;
      els.scholarTabSelect.appendChild(opt);
    }
  }
  if (prevTarget && tabs.some((tItem) => tItem.id === prevTarget)) {
    els.scholarTabSelect.value = prevTarget;
  }
}

function renderIndexList() {
  const tools = state.siteIndex?.tools || [];
  const q = (els.indexFilterInput.value || '').trim().toLowerCase();
  const filtered = q
    ? tools.filter(
        (item) =>
          (item.title || '').toLowerCase().includes(q) ||
          (item.url || '').toLowerCase().includes(q) ||
          (item.menuPaths || []).join(' ').toLowerCase().includes(q)
      )
    : tools;

  els.indexList.replaceChildren();
  if (filtered.length === 0) {
    const empty = document.createElement('div');
    empty.className = 'index-item-meta';
    empty.textContent = tools.length ? msg('index_empty_filtered') : msg('index_empty_unscanned');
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
    goBtn.textContent = msg('btn_open');
    goBtn.addEventListener('click', async () => {
      await sendBg({ type: 'NAVIS_NAVIGATE_AND_GUIDE', url: item.url });
    });

    row.appendChild(info);
    row.appendChild(goBtn);
    els.indexList.appendChild(row);
  }
}

function formatBytesHuman(bytes) {
  const n = Number(bytes || 0);
  if (!Number.isFinite(n) || n < 1024) return `${Math.max(0, n)} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}

function defaultSeqFilename(seq) {
  const kind = String(seq?.kind || 'text').toLowerCase();
  const extMap = { fasta: 'fasta', gff: 'gff', vcf: 'vcf', json: 'json', sequence: 'txt', text: 'txt' };
  const ext = extMap[kind] || 'txt';
  return `${kind}_block_${(seq?.index ?? 0) + 1}.${ext}`;
}

function base64ToBlob(b64, contentType = 'application/octet-stream') {
  const bin = atob(String(b64 || ''));
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) {
    bytes[i] = bin.charCodeAt(i);
  }
  return new Blob([bytes], { type: contentType || 'application/octet-stream' });
}

function inferExtFromFile(file) {
  const rel = String(file?.relative_path || file?.filename || '').toLowerCase();
  const idx = rel.lastIndexOf('.');
  return idx >= 0 ? rel.slice(idx) : '';
}

function isImageExtension(ext) {
  return ['.png', '.jpg', '.jpeg', '.webp', '.gif', '.svg'].includes(ext);
}

function isPlotCapableFile(file) {
  const fmt = String(file?.format || '').toLowerCase();
  const ext = inferExtFromFile(file);
  return (
    ['csv', 'tsv', 'json', 'text'].includes(fmt) ||
    ['.csv', '.tsv', '.txt', '.json'].includes(ext)
  );
}

function isPreviewableFile(file) {
  const ext = inferExtFromFile(file);
  if (isImageExtension(ext)) return true;
  if (file?.is_text === false) return false;
  return ![
    '.pdf',
    '.gz',
    '.zip',
    '.bz2',
    '.bam',
    '.xls',
    '.xlsx',
    '.bin',
  ].includes(ext);
}

function getMergedScratchFiles() {
  const byPath = new Map();
  for (const f of state.workspaceScratchFiles || []) {
    if (f?.relative_path) byPath.set(f.relative_path, { ...f });
  }
  for (const imp of state.importedFiles || []) {
    if (!imp?.relative_path) continue;
    const prev = byPath.get(imp.relative_path) || {};
    byPath.set(imp.relative_path, { ...prev, ...imp });
  }
  return Array.from(byPath.values());
}

function closeDataPreview() {
  if (state.activePreviewObjectUrl) {
    try {
      URL.revokeObjectURL(state.activePreviewObjectUrl);
    } catch {
      // ignore
    }
    state.activePreviewObjectUrl = null;
  }
  state.activePreview = null;
  if (els.dataPreviewBox) els.dataPreviewBox.classList.add('hidden');
  if (els.dataPreviewImgWrap) {
    els.dataPreviewImgWrap.replaceChildren();
    els.dataPreviewImgWrap.classList.add('hidden');
  }
  if (els.dataPreviewBody) els.dataPreviewBody.textContent = '';
}

async function syncWorkspaceFiles({ quiet = true } = {}) {
  if (!isScholarBackend() || !state.selectedScholarTabId) return;
  try {
    const res = await sendBg({
      type: 'NAVIS_SCHOLAR_LIST_WORKSPACE_FILES',
      settings: state.settings,
      tabId: state.selectedScholarTabId,
      scope: 'all',
    });
    if (!res?.ok) {
      if (!quiet && res?.error) {
        showFriendlyActionError('err_read_file_failed', res.error);
      }
      return;
    }
    state.workspaceScratchFiles = Array.isArray(res.files?.scratch) ? res.files.scratch : [];
    state.workspaceOutputFiles = Array.isArray(res.files?.output) ? res.files.output : [];
    if (Array.isArray(res.imported_files)) {
      state.importedFiles = res.imported_files;
    }
    updateStatusChips();
    if (els.dataDrawer && !els.dataDrawer.classList.contains('hidden')) {
      renderDataDrawer();
    }
  } catch (err) {
    if (!quiet) {
      showFriendlyActionError('err_read_file_failed', err);
    }
  }
}

async function downloadWorkspaceFile(file, scope, cachedData = null) {
  if (!isScholarBackend() || !state.selectedScholarTabId) return;
  let data = cachedData;
  if (!data?.content_base64) {
    const res = await sendBg({
      type: 'NAVIS_SCHOLAR_READ_WORKSPACE_FILE',
      settings: state.settings,
      tabId: state.selectedScholarTabId,
      scope,
      relativePath: file.relative_path,
    });
    if (!res?.ok || !res.content_base64) {
      showFriendlyActionError('err_read_file_failed', res?.error || 'Empty response');
      return;
    }
    data = res;
  }
  const blob = base64ToBlob(data.content_base64, data.content_type || 'application/octet-stream');
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = data.filename || file.filename || String(file.relative_path || 'download').split('/').pop();
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
  showBannerNotice(msg('data_saved_notice', { name: a.download }), 3000);
}

async function openWorkspaceFilePreview(file, scope) {
  if (!isScholarBackend() || !state.selectedScholarTabId) return;
  const res = await sendBg({
    type: 'NAVIS_SCHOLAR_READ_WORKSPACE_FILE',
    settings: state.settings,
    tabId: state.selectedScholarTabId,
    scope,
    relativePath: file.relative_path,
  });
  if (!res?.ok) {
    showFriendlyActionError('err_read_file_failed', res?.error || 'Unknown error');
    return;
  }
  closeDataPreview();
  state.activePreview = { file, scope, data: res };
  if (els.dataPreviewTitle) {
    els.dataPreviewTitle.textContent = msg('data_preview_title', {
      name: res.filename || file.relative_path,
    });
  }

  const ext = inferExtFromFile(res);
  if (isImageExtension(ext) && res.content_base64 && els.dataPreviewImgWrap) {
    const blob = base64ToBlob(res.content_base64, res.content_type || 'image/png');
    const objUrl = URL.createObjectURL(blob);
    state.activePreviewObjectUrl = objUrl;
    const img = document.createElement('img');
    img.className = 'data-preview-img';
    img.src = objUrl;
    img.alt = res.filename || 'preview';
    els.dataPreviewImgWrap.replaceChildren(img);
    els.dataPreviewImgWrap.classList.remove('hidden');
  }

  if (els.dataPreviewBody) {
    if (res.is_text && typeof res.content_text === 'string') {
      els.dataPreviewBody.textContent = res.text_truncated
        ? `${res.content_text}\n\n${msg('data_preview_truncated')}`
        : res.content_text;
    } else if (!isImageExtension(ext)) {
      els.dataPreviewBody.textContent = msg('data_preview_binary', {
        format: res.format || 'binary',
        size: formatBytesHuman(res.size_bytes),
      });
    } else {
      els.dataPreviewBody.textContent = `${res.relative_path} · ${formatBytesHuman(res.size_bytes)}`;
    }
  }
  els.dataPreviewBox?.classList.remove('hidden');
}

async function dispatchWorkspaceToolQuery(promptKey, targetPath) {
  closeAllDrawers();
  if (!state.useOtherTools) {
    state.useOtherTools = true;
    if (els.chkScholarOtherTools) els.chkScholarOtherTools.checked = true;
    await chrome.storage.local.set({ [SCHOLAR_OTHER_TOOLS_KEY]: true });
  }
  handleSendQuery(msg(promptKey, { path: targetPath }));
}

async function applyImportSuccess(res) {
  if (res.createdTab?.id) {
    state.selectedScholarTabId = res.createdTab.id;
    await chrome.storage.local.set({ [SCHOLAR_TAB_KEY]: res.createdTab.id });
    await refreshScholarTabs({ autoLoad: false });
  }
  if (Array.isArray(res.imported_files)) {
    state.importedFiles = res.imported_files;
  }
  updateStatusChips();
  renderDataDrawer();
  await syncWorkspaceFiles({ quiet: true });
  showBannerNotice(
    msg('data_imported_notice', { path: res.file?.relative_path || res.file?.filename || '' }),
    4000
  );
}

async function runWorkspaceImport(btnEl, bgPayload) {
  if (!isScholarBackend()) {
    showBannerNotice(msg('data_backend_required'), 3500);
    return;
  }
  const origNodes = btnEl ? Array.from(btnEl.childNodes).map((n) => n.cloneNode(true)) : null;
  if (btnEl) {
    btnEl.disabled = true;
    btnEl.textContent = msg('btn_importing');
  }
  try {
    const res = await sendBg({
      ...bgPayload,
      settings: state.settings,
      tabId: state.selectedScholarTabId || '',
      tabName: suggestTabName(),
      webContext: buildCurrentWebContext(),
    });
    if (!res?.ok) {
      showFriendlyActionError('err_import_failed', res?.error || 'Unknown error');
      return;
    }
    await applyImportSuccess(res);
  } finally {
    if (btnEl) {
      btnEl.disabled = !isScholarBackend();
      if (origNodes && origNodes.length > 0) {
        btnEl.replaceChildren(...origNodes);
      }
    }
  }
}

function renderDataDrawer() {
  if (!els.dataDrawerBody) return;
  const scholarOn = isScholarBackend();
  if (els.btnImportSelection) {
    els.btnImportSelection.disabled = !scholarOn;
  }
  if (els.btnImportPageText) {
    els.btnImportPageText.disabled = !scholarOn;
  }
  els.dataDrawerBody.replaceChildren();

  const q = (els.dataFilterInput?.value || '').trim().toLowerCase();
  const matchesFilter = (...parts) => {
    if (!q) return true;
    return parts.some((p) => String(p || '').toLowerCase().includes(q));
  };

  if (!scholarOn) {
    const notice = document.createElement('div');
    notice.className = 'data-notice';
    notice.textContent = msg('data_backend_required');
    els.dataDrawerBody.appendChild(notice);
  } else if (!state.scholarConnected) {
    const notice = document.createElement('div');
    notice.className = 'data-notice';
    notice.textContent = msg('data_scholar_disconnected', { url: getBackendBaseUrl() });
    els.dataDrawerBody.appendChild(notice);
  }

  let matchedTotal = 0;

  // 0. Generated Workspace Outputs (outputs/)
  const outputFiles = (state.workspaceOutputFiles || []).filter((f) =>
    matchesFilter(f.relative_path, f.filename, f.format)
  );
  if (scholarOn && outputFiles.length > 0) {
    matchedTotal += outputFiles.length;
    const outSec = document.createElement('div');
    outSec.className = 'data-section';
    outSec.appendChild(
      createSectionTitle('bar-chart', msg('data_sec_outputs', { n: outputFiles.length }))
    );

    for (const file of [...outputFiles].reverse()) {
      const row = document.createElement('div');
      row.className = 'data-item data-item-output';

      const info = document.createElement('div');
      info.className = 'data-item-info';
      const title = document.createElement('div');
      title.className = 'data-item-title';
      title.textContent = file.relative_path || '';
      const meta = document.createElement('div');
      meta.className = 'data-item-meta';
      meta.textContent = formatBytesHuman(file.size_bytes);
      info.appendChild(title);
      info.appendChild(meta);

      const actions = document.createElement('div');
      actions.className = 'data-item-actions';
      if (isPreviewableFile(file)) {
        const prevBtn = document.createElement('button');
        prevBtn.className = 'mini-btn';
        prevBtn.textContent = msg('btn_preview');
        prevBtn.addEventListener('click', () => openWorkspaceFilePreview(file, 'output'));
        actions.appendChild(prevBtn);
      }
      const saveBtn = document.createElement('button');
      saveBtn.className = 'mini-btn mini-btn-primary';
      saveBtn.textContent = msg('btn_save_file');
      saveBtn.addEventListener('click', () => downloadWorkspaceFile(file, 'output'));
      actions.appendChild(saveBtn);

      row.appendChild(info);
      row.appendChild(actions);
      outSec.appendChild(row);
    }
    els.dataDrawerBody.appendChild(outSec);
  }

  // 1. Imported Workspace Inputs & Scratch Files (scratch/)
  const scratchAll = getMergedScratchFiles();
  const scratchFiles = scratchAll.filter((f) =>
    matchesFilter(f.relative_path, f.filename, f.format, f.source_url)
  );
  if (scholarOn && (!q || scratchFiles.length > 0)) {
    matchedTotal += scratchFiles.length;
    const wsSec = document.createElement('div');
    wsSec.className = 'data-section';
    wsSec.appendChild(
      createSectionTitle('database', msg('data_sec_workspace', { n: scratchFiles.length }))
    );

    if (scratchFiles.length === 0) {
      const emptyWs = document.createElement('div');
      emptyWs.className = 'data-empty';
      emptyWs.textContent = msg('data_empty_workspace');
      wsSec.appendChild(emptyWs);
    } else {
      for (const file of [...scratchFiles].reverse()) {
        const row = document.createElement('div');
        row.className = 'data-item';

        const info = document.createElement('div');
        info.className = 'data-item-info';
        const title = document.createElement('div');
        title.className = 'data-item-title';
        title.textContent = file.relative_path || file.filename || '';
        const meta = document.createElement('div');
        meta.className = 'data-item-meta';
        const parts = [file.format || inferExtFromFile(file).replace('.', '') || 'file', formatBytesHuman(file.size_bytes)];
        if (file.line_count != null) parts.push(`${file.line_count} L`);
        meta.textContent = parts.join(' · ');
        info.appendChild(title);
        info.appendChild(meta);

        const targetPath = file.relative_path || file.filename || '';
        const actions = document.createElement('div');
        actions.className = 'data-item-actions';

        if (isPreviewableFile(file)) {
          const prevBtn = document.createElement('button');
          prevBtn.className = 'mini-btn';
          prevBtn.textContent = msg('btn_preview');
          prevBtn.addEventListener('click', () => openWorkspaceFilePreview(file, 'scratch'));
          actions.appendChild(prevBtn);
        }

        const pyBtn = document.createElement('button');
        pyBtn.className = 'mini-btn mini-btn-teal';
        pyBtn.textContent = msg('btn_analyze_python');
        pyBtn.addEventListener('click', () =>
          dispatchWorkspaceToolQuery('prompt_analyze_workspace_file', targetPath)
        );
        actions.appendChild(pyBtn);

        if (isPlotCapableFile(file)) {
          const plotBtn = document.createElement('button');
          plotBtn.className = 'mini-btn';
          plotBtn.textContent = msg('btn_plot_python');
          plotBtn.addEventListener('click', () =>
            dispatchWorkspaceToolQuery('prompt_plot_workspace_file', targetPath)
          );
          actions.appendChild(plotBtn);
        }

        const saveBtn = document.createElement('button');
        saveBtn.className = 'mini-btn';
        saveBtn.textContent = msg('btn_save_file');
        saveBtn.addEventListener('click', () => downloadWorkspaceFile(file, 'scratch'));
        actions.appendChild(saveBtn);

        row.appendChild(info);
        row.appendChild(actions);
        wsSec.appendChild(row);
      }
    }
    els.dataDrawerBody.appendChild(wsSec);
  }

  const snap = state.snapshot;
  const downloads = (snap?.downloads || []).filter((dl) =>
    matchesFilter(dl.label, dl.filename, dl.url, dl.ext)
  );
  const tables = (snap?.tables || []).filter((tbl) =>
    matchesFilter(tbl.caption, Array.isArray(tbl.headers) ? tbl.headers.join(' ') : '')
  );
  const sequences = (snap?.sequences || []).filter((seq) =>
    matchesFilter(seq.label, seq.kind, seq.preview)
  );
  const accessions = (snap?.accessions || []).filter((acc) =>
    matchesFilter(acc.id, acc.type)
  );

  // 2. Downloadable Datasets
  if (downloads.length > 0) {
    matchedTotal += downloads.length;
    const dlSec = document.createElement('div');
    dlSec.className = 'data-section';
    dlSec.appendChild(createSectionTitle('download', msg('data_sec_downloads', { n: downloads.length })));

    for (const dl of downloads.slice(0, 25)) {
      const row = document.createElement('div');
      row.className = 'data-item';

      const info = document.createElement('div');
      info.className = 'data-item-info';
      const title = document.createElement('div');
      title.className = 'data-item-title';
      title.textContent = dl.label || dl.filename || dl.url;
      const meta = document.createElement('div');
      meta.className = 'data-item-meta';
      meta.textContent = `${(dl.ext || 'file').toUpperCase()} · ${dl.filename || dl.url}`;
      info.appendChild(title);
      info.appendChild(meta);

      const actions = document.createElement('div');
      actions.className = 'data-item-actions';
      if (dl.selector) {
        const locBtn = document.createElement('button');
        locBtn.className = 'mini-btn';
        locBtn.textContent = msg('btn_locate');
        locBtn.addEventListener('click', () => {
          sendBg({
            type: 'NAVIS_LOCATE_SELECTOR',
            selector: dl.selector,
            frameId: dl.frameId ?? 0,
            title: dl.label || dl.filename,
            instruction: dl.url,
          });
        });
        actions.appendChild(locBtn);
      }
      const impBtn = document.createElement('button');
      impBtn.className = 'mini-btn mini-btn-primary';
      impBtn.textContent = msg('btn_import_workspace');
      impBtn.disabled = !scholarOn;
      impBtn.addEventListener('click', () => {
        runWorkspaceImport(impBtn, {
          type: 'NAVIS_IMPORT_DOWNLOAD_URL',
          url: dl.url,
          filename: dl.filename,
        });
      });
      actions.appendChild(impBtn);

      row.appendChild(info);
      row.appendChild(actions);
      dlSec.appendChild(row);
    }
    els.dataDrawerBody.appendChild(dlSec);
  }

  // 3. Page Tables & Sequence Blocks
  if (tables.length + sequences.length > 0) {
    matchedTotal += tables.length + sequences.length;
    const tblSec = document.createElement('div');
    tblSec.className = 'data-section';
    tblSec.appendChild(
      createSectionTitle('table', msg('data_sec_tables_seqs', { n: tables.length + sequences.length }))
    );

    for (const tbl of tables.slice(0, 12)) {
      const row = document.createElement('div');
      row.className = 'data-item';

      const info = document.createElement('div');
      info.className = 'data-item-info';
      const title = document.createElement('div');
      title.className = 'data-item-title';
      title.textContent =
        tbl.caption ||
        (Array.isArray(tbl.headers) && tbl.headers.length
          ? tbl.headers.slice(0, 4).join(' | ')
          : `Table #${(tbl.index ?? 0) + 1}`);
      const meta = document.createElement('div');
      meta.className = 'data-item-meta';
      meta.textContent = msg('data_table_meta', { rows: tbl.rowCount || 0, cols: tbl.colCount || 0 });
      info.appendChild(title);
      info.appendChild(meta);

      const actions = document.createElement('div');
      actions.className = 'data-item-actions';
      if (tbl.selector) {
        const locBtn = document.createElement('button');
        locBtn.className = 'mini-btn';
        locBtn.textContent = msg('btn_locate');
        locBtn.addEventListener('click', () => {
          sendBg({
            type: 'NAVIS_LOCATE_SELECTOR',
            selector: tbl.selector,
            frameId: tbl.frameId ?? 0,
            title: title.textContent,
            instruction: meta.textContent,
          });
        });
        actions.appendChild(locBtn);
      }
      const impBtn = document.createElement('button');
      impBtn.className = 'mini-btn mini-btn-primary';
      impBtn.textContent = msg('btn_import_workspace');
      impBtn.disabled = !scholarOn;
      impBtn.addEventListener('click', () => {
        runWorkspaceImport(impBtn, {
          type: 'NAVIS_EXTRACT_AND_IMPORT',
          kind: 'table',
          selector: tbl.selector,
          index: tbl.index,
          frameId: tbl.frameId ?? 0,
          filename: `page_table_${(tbl.index ?? 0) + 1}.csv`,
        });
      });
      actions.appendChild(impBtn);

      row.appendChild(info);
      row.appendChild(actions);
      tblSec.appendChild(row);
    }

    for (const seq of sequences.slice(0, 10)) {
      const row = document.createElement('div');
      row.className = 'data-item';

      const info = document.createElement('div');
      info.className = 'data-item-info';
      const title = document.createElement('div');
      title.className = 'data-item-title';
      title.textContent = seq.label || `${String(seq.kind || 'text').toUpperCase()} #${(seq.index ?? 0) + 1}`;
      const meta = document.createElement('div');
      meta.className = 'data-item-meta';
      meta.textContent = msg('data_seq_meta', {
        kind: String(seq.kind || 'text').toUpperCase(),
        lines: seq.lineCount || 0,
        chars: seq.charCount || 0,
      });
      info.appendChild(title);
      info.appendChild(meta);

      const actions = document.createElement('div');
      actions.className = 'data-item-actions';
      if (seq.selector) {
        const locBtn = document.createElement('button');
        locBtn.className = 'mini-btn';
        locBtn.textContent = msg('btn_locate');
        locBtn.addEventListener('click', () => {
          sendBg({
            type: 'NAVIS_LOCATE_SELECTOR',
            selector: seq.selector,
            frameId: seq.frameId ?? 0,
            title: title.textContent,
            instruction: meta.textContent,
          });
        });
        actions.appendChild(locBtn);
      }
      const impBtn = document.createElement('button');
      impBtn.className = 'mini-btn mini-btn-primary';
      impBtn.textContent = msg('btn_import_workspace');
      impBtn.disabled = !scholarOn;
      impBtn.addEventListener('click', () => {
        runWorkspaceImport(impBtn, {
          type: 'NAVIS_EXTRACT_AND_IMPORT',
          kind: 'sequence',
          selector: seq.selector,
          index: seq.index,
          frameId: seq.frameId ?? 0,
          filename: defaultSeqFilename(seq),
        });
      });
      actions.appendChild(impBtn);

      row.appendChild(info);
      row.appendChild(actions);
      tblSec.appendChild(row);
    }

    els.dataDrawerBody.appendChild(tblSec);
  }

  // 4. Detected Accessions
  if (accessions.length > 0) {
    matchedTotal += accessions.length;
    const accSec = document.createElement('div');
    accSec.className = 'data-section';
    accSec.appendChild(createSectionTitle('code', msg('data_sec_accessions', { n: accessions.length })));

    const wrap = document.createElement('div');
    wrap.className = 'accession-chips';
    for (const acc of accessions) {
      const chip = document.createElement('button');
      chip.type = 'button';
      chip.className = 'accession-chip';
      const idSpan = document.createElement('span');
      idSpan.textContent = acc.id;
      const typeSpan = document.createElement('span');
      typeSpan.className = 'accession-chip-type';
      typeSpan.textContent = acc.type;
      chip.appendChild(idSpan);
      chip.appendChild(typeSpan);
      chip.addEventListener('click', () => {
        closeAllDrawers();
        const cur = (els.userInput.value || '').trim();
        els.userInput.value = cur
          ? `${cur} ${acc.id}`
          : msg('prompt_lookup_accession', { id: acc.id, type: acc.type });
        els.userInput.focus();
      });
      wrap.appendChild(chip);
    }
    accSec.appendChild(wrap);
    els.dataDrawerBody.appendChild(accSec);
  }

  if (q && matchedTotal === 0) {
    const emptyFiltered = document.createElement('div');
    emptyFiltered.className = 'data-empty';
    emptyFiltered.textContent = msg('data_empty_filtered');
    els.dataDrawerBody.appendChild(emptyFiltered);
  } else if (
    !q &&
    (snap?.downloads || []).length +
      (snap?.tables || []).length +
      (snap?.sequences || []).length +
      (snap?.accessions || []).length ===
      0
  ) {
    const emptyAll = document.createElement('div');
    emptyAll.className = 'data-empty';
    emptyAll.textContent = msg('data_empty_all');
    els.dataDrawerBody.appendChild(emptyAll);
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
  els.guideStepBadge.textContent = msg('guide_step_badge', {
    cur: (gs.currentIndex || 0) + 1,
    total: gs.steps.length,
  });
  els.guideSummaryText.textContent = gs.summary || msg('guide_summary_default');
  els.guideStepTitle.textContent = step.title || '';
  els.guideStepInst.textContent = step.instruction || '';
  els.btnGuidePrev.disabled = (gs.currentIndex || 0) <= 0;
  els.btnGuideNext.textContent =
    (gs.currentIndex || 0) + 1 >= gs.steps.length ? msg('btn_guide_finish') : msg('btn_guide_next');
}

function getActivePendingFulltextItem() {
  const list = Array.isArray(state.pendingFulltext) ? state.pendingFulltext : [];
  if (list.length === 0) return null;
  if (state.selectedScholarTabId) {
    const matched = list.find((it) => it.conversation_id === state.selectedScholarTabId);
    if (matched) return matched;
  }
  return list[0];
}

function renderFulltextBanner() {
  if (!els.fulltextBanner) return;
  const list = Array.isArray(state.pendingFulltext) ? state.pendingFulltext : [];
  const item = getActivePendingFulltextItem();
  if (!item || !isScholarBackend()) {
    els.fulltextBanner.classList.add('hidden');
    return;
  }
  els.fulltextBanner.classList.remove('hidden');
  els.fulltextBadge.textContent = msg('ft_banner_badge', { n: list.length });
  els.fulltextPaperTitle.textContent = item.title || item.doi || item.url || '(Untitled Paper)';
  const metaParts = [];
  if (item.doi) metaParts.push(`DOI: ${item.doi}`);
  if (item.reason) metaParts.push(item.reason);
  else if (item.note) metaParts.push(item.note);
  els.fulltextPaperMeta.textContent = metaParts.join(' · ');

  const targetUrl = item.url || (item.doi ? `https://doi.org/${item.doi}` : '');
  if (els.btnFulltextOpenPage) {
    els.btnFulltextOpenPage.disabled = !targetUrl;
  }
  if (els.btnFulltextSubmit) {
    els.btnFulltextSubmit.disabled = state.submittingFulltext;
    els.btnFulltextSubmit.textContent = msg(
      state.submittingFulltext ? 'btn_ft_submitting' : 'btn_ft_submit_page'
    );
  }
  if (els.btnFulltextPickPdf) {
    els.btnFulltextPickPdf.disabled = state.submittingFulltext;
  }
}

async function pollPendingFulltext() {
  if (!state.privacyAccepted || !isScholarBackend()) {
    if (state.pendingFulltext.length > 0) {
      state.pendingFulltext = [];
      renderFulltextBanner();
    }
    return;
  }
  try {
    const res = await sendBg({
      type: 'NAVIS_FULLTEXT_PENDING',
      settings: state.settings,
      tabId: null,
    });
    if (res?.ok && Array.isArray(res.pending)) {
      state.pendingFulltext = res.pending;
      renderFulltextBanner();
    }
  } catch {
    // quiet on offline polling
  }
}

async function handleSubmitCurrentPageFulltext() {
  const item = getActivePendingFulltextItem();
  if (!item || state.submittingFulltext) return;
  state.submittingFulltext = true;
  renderFulltextBanner();
  try {
    await refreshSnapshot();
    const pagePdfUrls = (state.snapshot?.downloads || [])
      .filter((d) => d?.url && (/\.pdf(?:[?#]|$)/i.test(d.url) || String(d.ext || '').toLowerCase() === 'pdf'))
      .map((d) => d.url);

    const res = await sendBg({
      type: 'NAVIS_FULLTEXT_SUBMIT_CURRENT',
      settings: state.settings,
      tabId: item.conversation_id,
      requestId: item.request_id,
      doi: item.doi || '',
      title: item.title || '',
      pagePdfUrls,
    });
    if (!res?.ok) {
      showFriendlyActionError('err_ft_submit_failed', res?.error || 'unknown error');
      return;
    }
    const fmtLabel = res.format === 'pdf' ? 'PDF' : 'Markdown';
    appendSystemNotice(
      msg('ft_submitted_notice', {
        format: fmtLabel,
        title: item.title || item.doi || item.request_id,
      })
    );
    await pollPendingFulltext();
  } catch (err) {
    showFriendlyActionError('err_ft_submit_failed', err?.message || String(err));
  } finally {
    state.submittingFulltext = false;
    renderFulltextBanner();
  }
}

function arrayBufferToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  const chunkSize = 0x8000;
  let binary = '';
  for (let i = 0; i < bytes.length; i += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunkSize));
  }
  return btoa(binary);
}

async function handleSubmitLocalPdfFile(file) {
  const item = getActivePendingFulltextItem();
  if (!item || !file || state.submittingFulltext) return;
  if (file.size <= 0 || file.size > 50 * 1024 * 1024) {
    showFriendlyActionError('err_ft_submit_failed', msg('err_ft_invalid_pdf'));
    return;
  }
  state.submittingFulltext = true;
  renderFulltextBanner();
  try {
    const buf = await file.arrayBuffer();
    const head = new Uint8Array(buf.slice(0, 16));
    let off = 0;
    while (off < head.length && head[off] <= 0x20) off += 1;
    const isPdf =
      head.length >= off + 5 &&
      head[off] === 0x25 &&
      head[off + 1] === 0x50 &&
      head[off + 2] === 0x44 &&
      head[off + 3] === 0x46 &&
      head[off + 4] === 0x2d;
    if (!isPdf) {
      showFriendlyActionError('err_ft_submit_failed', msg('err_ft_invalid_pdf'));
      return;
    }
    const contentBase64 = arrayBufferToBase64(buf);
    const res = await sendBg({
      type: 'NAVIS_FULLTEXT_SUBMIT_FILE',
      settings: state.settings,
      tabId: item.conversation_id,
      requestId: item.request_id,
      doi: item.doi || '',
      title: item.title || '',
      filename: file.name || 'paper.pdf',
      contentBase64,
    });
    if (!res?.ok) {
      showFriendlyActionError('err_ft_submit_failed', res?.error || 'unknown error');
      return;
    }
    appendSystemNotice(
      msg('ft_submitted_notice', {
        format: 'PDF',
        title: item.title || item.doi || file.name,
      })
    );
    await pollPendingFulltext();
  } catch (err) {
    showFriendlyActionError('err_ft_submit_failed', err?.message || String(err));
  } finally {
    state.submittingFulltext = false;
    renderFulltextBanner();
  }
}

async function handleSkipPendingFulltext() {
  const item = getActivePendingFulltextItem();
  if (!item) return;
  try {
    await sendBg({
      type: 'NAVIS_FULLTEXT_CANCEL',
      settings: state.settings,
      tabId: item.conversation_id,
      requestId: item.request_id,
      skipAll: false,
    });
    appendSystemNotice(msg('ft_skipped_notice'));
    await pollPendingFulltext();
  } catch (err) {
    showFriendlyActionError('err_ft_submit_failed', err?.message || String(err));
  }
}

async function refreshSnapshot() {
  if (!state.privacyAccepted) return;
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
  if (els.dataDrawer && !els.dataDrawer.classList.contains('hidden')) {
    renderDataDrawer();
  }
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
    scholarProviderId: '',
    scholarModel: '',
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
    PRIVACY_ACCEPTED_KEY,
    LANG_KEY,
    SETTINGS_KEY,
    THEME_KEY,
    SCHOLAR_TAB_KEY,
    SCHOLAR_LIT_TOOLS_KEY,
    SCHOLAR_OTHER_TOOLS_KEY,
    STANDALONE_HISTORY_KEY,
  ]);

  state.privacyAccepted = res[PRIVACY_ACCEPTED_KEY] === true;
  state.langPref = normalizeLanguagePref(res[LANG_KEY] || 'auto');
  state.resolvedLang = resolveLanguage(state.langPref);

  const savedTheme = res[THEME_KEY] || 'auto';
  applyTheme(savedTheme);
  if (els.cfgTheme) {
    els.cfgTheme.value = state.theme;
  }

  state.settings = { ...DEFAULT_LLM_SETTINGS, ...(res[SETTINGS_KEY] || {}) };
  state.selectedScholarTabId = res[SCHOLAR_TAB_KEY] || null;

  state.useLiteratureTools =
    typeof res[SCHOLAR_LIT_TOOLS_KEY] === 'boolean' ? res[SCHOLAR_LIT_TOOLS_KEY] : false;
  state.useOtherTools =
    typeof res[SCHOLAR_OTHER_TOOLS_KEY] === 'boolean' ? res[SCHOLAR_OTHER_TOOLS_KEY] : true;

  if (els.chkScholarLiterature) {
    els.chkScholarLiterature.checked = state.useLiteratureTools;
  }
  if (els.chkScholarOtherTools) {
    els.chkScholarOtherTools.checked = state.useOtherTools;
  }

  populateSettingsForm(state.settings);
  applyStaticI18nToDom();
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

function appendErrorMessage(text, { showSettings = false, showRetry = false } = {}) {
  els.welcomeCard?.classList.add('hidden');
  const div = document.createElement('div');
  div.className = 'msg msg-assistant msg-error';

  const body = document.createElement('div');
  body.className = 'msg-error-text';
  body.textContent = text;
  div.appendChild(body);

  if (showSettings || showRetry) {
    const actions = document.createElement('div');
    actions.className = 'msg-error-actions';
    if (showRetry) {
      const retryBtn = document.createElement('button');
      retryBtn.type = 'button';
      retryBtn.className = 'mini-btn';
      retryBtn.textContent = msg('btn_retry_connect');
      retryBtn.addEventListener('click', async () => {
        retryBtn.disabled = true;
        await refreshScholarTabs({ autoLoad: true, activateInGui: false });
        retryBtn.disabled = false;
        showBannerNotice(
          state.scholarConnected ? msg('notice_reconnected') : msg('notice_still_disconnected'),
          3500
        );
      });
      actions.appendChild(retryBtn);
    }
    if (showSettings) {
      const setBtn = document.createElement('button');
      setBtn.type = 'button';
      setBtn.className = 'mini-btn';
      setBtn.textContent = msg('btn_open_settings');
      setBtn.addEventListener('click', () => openSettingsView(true));
      actions.appendChild(setBtn);
    }
    div.appendChild(actions);
  }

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

function createStreamingAssistantCard(initialStatusText = null) {
  els.welcomeCard?.classList.add('hidden');
  const card = document.createElement('div');
  card.className = 'msg msg-assistant';

  const thinkingBar = document.createElement('div');
  thinkingBar.className = 'stream-thinking-bar';
  thinkingBar.appendChild(createSvgIcon('loader', { size: 13, className: 'svg-spin' }));

  const statusText = document.createElement('span');
  statusText.textContent = initialStatusText || msg('stream_analyzing_page');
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
  thinkLabel.textContent = msg('think_process_label');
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
  guideHintText.textContent = msg('stream_generating_guide');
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
      renderFormattedMarkdown(mdBody, prose);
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
        statusText.textContent =
          phase === 'tool' ? msg('stream_phase_tool_detail', { detail }) : detail;
        return;
      }
      const phaseMap = {
        connecting: msg('stream_phase_connecting'),
        thinking: msg('stream_phase_thinking'),
        tool: msg('stream_phase_tool'),
        awaiting_user_input: msg('stream_phase_awaiting'),
        answering: msg('stream_answering'),
      };
      statusText.textContent = phaseMap[phase] || msg('stream_answering');
    },
    clearStatus() {
      statusText.textContent = msg('stream_answering');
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
        statusText.textContent = msg('stream_thinking_deep');
      }
      if (content) {
        accContent += content;
        if (!userClickedThink && !autoCollapsedThink) {
          thinkPanel.open = false;
          autoCollapsedThink = true;
        }
        statusText.textContent = msg('stream_answering');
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
  sec.appendChild(createSectionTitle('book', msg('card_cited_sources', { n: citedSources.length })));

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
  renderFormattedMarkdown(body, text);
  card.appendChild(body);

  appendCitedSourcesSection(card, citedSources);
  els.chatContainer.appendChild(card);
  els.chatContainer.scrollTop = els.chatContainer.scrollHeight;
}

function appendAssistantPlan(rawPlan, citedSources = [], reasoning = '') {
  const plan = resolveSelectLabelsInPlan(rawPlan, state.snapshot);
  els.welcomeCard?.classList.add('hidden');
  const card = document.createElement('div');
  card.className = 'msg msg-assistant';

  if (reasoning && reasoning.trim()) {
    const thinkPanel = document.createElement('details');
    thinkPanel.className = 'think-panel';
    const summary = document.createElement('summary');
    summary.appendChild(createSvgIcon('sparkles', { size: 12 }));
    const lbl = document.createElement('span');
    lbl.textContent = msg('think_process_label');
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
  renderFormattedMarkdown(reply, plan.reply || '');
  card.appendChild(reply);

  // Recommended tool section
  if (plan.recommended_tool && (plan.recommended_tool.url || plan.recommended_tool.title)) {
    const sec = document.createElement('div');
    sec.className = 'card-section';
    sec.appendChild(createSectionTitle('target', msg('card_recommended_tool')));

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
      openBtn.textContent = msg('btn_go_to_entry');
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
    sec.appendChild(createSectionTitle('flask', msg('card_field_recs')));

    for (const rec of plan.field_recommendations) {
      const displayLabel = rec.recommended_label || rec.recommended_value || '';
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
        locBtn.textContent = msg('btn_locate');
        locBtn.addEventListener('click', () => {
          sendBg({
            type: 'NAVIS_HIGHLIGHT_SINGLE_STEP',
            step: {
              title: rec.field_label || msg('field_param_fallback'),
              instruction: rec.reason || msg('field_suggest_instr', { val: displayLabel }),
              selector: rec.selector,
              frame_id: rec.frame_id ?? 0,
              value: rec.recommended_value,
              value_label: displayLabel,
            },
          });
        });
        btnGroup.appendChild(locBtn);

        if (rec.recommended_value !== '') {
          const applyBtn = document.createElement('button');
          applyBtn.className = 'mini-btn mini-btn-teal';
          applyBtn.textContent = msg('btn_apply');
          applyBtn.addEventListener('click', async () => {
            const res = await sendBg({
              type: 'NAVIS_APPLY_VALUE',
              selector: rec.selector,
              frameId: rec.frame_id ?? 0,
              value: rec.recommended_value,
              valueLabel: displayLabel,
            });
            if (!res.ok) {
              appendErrorMessage(res.error || msg('err_apply_failed'));
            }
          });
          btnGroup.appendChild(applyBtn);
        }
      }

      head.appendChild(btnGroup);
      item.appendChild(head);

      if (displayLabel) {
        const val = document.createElement('div');
        val.className = 'field-rec-val';
        val.textContent = msg('field_suggest_prefix', { val: displayLabel });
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

    const title = createSectionTitle(
      'sparkles',
      msg('card_guide_steps', { n: plan.guide_steps.length })
    );
    title.style.marginBottom = '0';

    const startAllBtn = document.createElement('button');
    startAllBtn.className = 'mini-btn mini-btn-primary';
    startAllBtn.textContent = msg('btn_start_full_guide');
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

      stepEl.appendChild(sTitle);
      stepEl.appendChild(sInst);

      const stepDisplayVal = step.value_label || step.value;
      if (stepDisplayVal) {
        const valChip = document.createElement('div');
        valChip.className = 'step-value-chip';
        valChip.textContent = msg('step_suggested_value', { val: stepDisplayVal });
        stepEl.appendChild(valChip);
      }

      const sBtns = document.createElement('div');
      sBtns.className = 'step-card-btns';

      if (step.selector) {
        const hlBtn = document.createElement('button');
        hlBtn.className = 'mini-btn';
        hlBtn.textContent = msg('btn_highlight_step');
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
        navBtn.textContent = msg('btn_jump_continue');
        navBtn.addEventListener('click', async () => {
          await sendBg({
            type: 'NAVIS_NAVIGATE_AND_GUIDE',
            url: step.target_url,
            plan,
            stepIndex: idx,
          });
        });
        sBtns.appendChild(navBtn);
      }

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
  state.lastTabState = tabState || null;
  const nextImports = Array.isArray(tabState?.web_context?.importedFiles)
    ? tabState.web_context.importedFiles
    : [];
  const importsChanged = nextImports.length !== state.importedFiles.length ||
    JSON.stringify(nextImports.map((f) => f.relative_path)) !==
      JSON.stringify(state.importedFiles.map((f) => f.relative_path));
  state.importedFiles = nextImports;
  if (importsChanged) {
    updateStatusChips();
    if (els.dataDrawer && !els.dataDrawer.classList.contains('hidden')) {
      renderDataDrawer();
    }
  }

  const msgs = Array.isArray(tabState?.messages) ? tabState.messages : [];
  const syncKey = `${tabState?.id || ''}:${tabState?.sync_version || 0}:${msgs.length}:${Boolean(
    tabState?.is_generating
  )}:${tabState?.web_context?.updatedAt || ''}:${nextImports.length}`;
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
        const mergedPlan = resolveSelectLabelsInPlan(
          {
            ...m.web_guide_plan,
            reply: m.content || m.web_guide_plan.reply || '',
          },
          state.snapshot
        );
        state.lastPlan = mergedPlan;
        appendAssistantPlan(mergedPlan, cited);
      } else {
        const parsed = resolveSelectLabelsInPlan(parseGuideResponse(m.content || ''), state.snapshot);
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
    appendPendingMessage(msg('pending_scholar_gen'));
  }
}

async function loadScholarTab(tabId, { activateInGui = false, forceRender = false } = {}) {
  if (!state.privacyAccepted || !tabId) return null;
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
  const wsKey = `${res.tabState.id || ''}:${res.tabState.sync_version || 0}`;
  if (forceRender || wsKey !== state.workspaceSyncKey) {
    state.workspaceSyncKey = wsKey;
    syncWorkspaceFiles({ quiet: true });
  }
  return res.tabState;
}

async function refreshScholarTabs({ autoLoad = true, activateInGui = false } = {}) {
  if (!state.privacyAccepted) return;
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

  const exists = (id) => state.scholarTabs.some((tItem) => tItem.id === id);
  let targetId = state.selectedScholarTabId;
  if (!targetId || !exists(targetId)) {
    targetId = exists(res.active_tab_id) ? res.active_tab_id : state.scholarTabs[0]?.id || null;
  }

  if (targetId !== state.selectedScholarTabId) {
    state.selectedScholarTabId = targetId;
    state.lastRenderedSyncKey = '';
    await chrome.storage.local.set({ [SCHOLAR_TAB_KEY]: targetId || '' });
  }

  renderScholarTabOptions();
  updateScholarSyncUi();
  if (autoLoad && targetId) {
    await loadScholarTab(targetId, { activateInGui });
  }
}

function startPollingLoop() {
  if (state.pollTimer) clearInterval(state.pollTimer);
  state.pollTimer = setInterval(() => {
    if (
      !state.privacyAccepted ||
      document.hidden ||
      !isScholarBackend() ||
      state.currentView !== 'chat'
    ) {
      return;
    }
    // Always poll pending non-OA full-text requests even while streaming (state.busy === true)
    // because request_fulltext pauses mid-turn waiting for authenticated browser delivery.
    pollPendingFulltext().catch(() => {});
    if (!state.busy) {
      refreshScholarTabs({ autoLoad: true, activateInGui: false }).catch(() => {});
    }
  }, 2200);
}

// =========================================================================
// Sending Queries (Streaming in Both Synced & Standalone Modes)
// =========================================================================
async function handleSendQuery(overrideQuery = null) {
  if (!state.privacyAccepted) {
    showView('privacy');
    return;
  }
  if (state.busy) return;
  const query = (overrideQuery ?? els.userInput.value).trim();
  const attachedImages = [...(state.attachedImages || [])];
  if (!query && attachedImages.length === 0) return;

  if (!overrideQuery) els.userInput.value = '';
  state.attachedImages = [];
  renderImagePreviews();
  state.busy = true;
  setSendButtonState(true, msg(isScholarBackend() ? 'btn_send_syncing' : 'btn_send_analyzing'));

  appendUserMessage(query || msg('quick_vision_label'));
  const streamCard = createStreamingAssistantCard(
    msg(isScholarBackend() ? 'stream_connecting_scholar' : 'stream_analyzing_page')
  );

  try {
    await refreshSnapshot();

    if (isScholarBackend()) {
      const webContext = buildCurrentWebContext(query);

      if (
        !state.selectedScholarTabId ||
        !state.scholarTabs.some((tItem) => tItem.id === state.selectedScholarTabId)
      ) {
        const created = await sendBg({
          type: 'NAVIS_SCHOLAR_CREATE_TAB',
          settings: state.settings,
          name: suggestTabName(),
          webContext,
        });
        if (!created.ok || !created.tab?.id) {
          throw new Error(created.error || msg('err_create_sync_tab'));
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
          prompt: query || msg('quick_vision_prompt'),
          displayText: query || msg('quick_vision_label'),
          webContext,
          useAcademicAgent: state.useLiteratureTools || state.useOtherTools,
          useLiteratureTools: state.useLiteratureTools,
          useOtherTools: state.useOtherTools,
          useExternalTools: false,
          language: state.resolvedLang,
          images: attachedImages.map((img) => img.dataUrl),
        },
        {
          onStatus: (phase, detail) => streamCard.setStatus(phase, detail),
          onClearStatus: () => streamCard.clearStatus(),
          onChunk: (reasoning, content) => streamCard.appendChunk(reasoning, content),
        }
      );

      if (streamRes?.aborted) {
        streamCard.remove();
        await loadScholarTab(state.selectedScholarTabId, { forceRender: true }).catch(() => {});
        showBannerNotice(msg('notice_generation_stopped'), 2500);
        return;
      }

      if (!streamRes?.result) {
        throw new Error(msg('err_scholar_gen_failed'));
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
        plan = resolveSelectLabelsInPlan(plan, state.snapshot);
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
      throw new Error(msg('err_not_http_dom'));
    }

    const messages = buildGuideMessages({
      userQuery: query || msg('quick_vision_prompt'),
      pageSnapshot: state.snapshot,
      siteIndex: state.siteIndex,
      history: state.history,
      activeGuide: state.guideState,
      language: state.resolvedLang,
      images: attachedImages.map((img) => img.dataUrl),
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

    if (streamRes?.aborted) {
      const partial = streamCard.getAccumulated();
      streamCard.remove();
      if (partial.content || partial.reasoning) {
        appendAssistantPlan(
          { reply: partial.content, guide_steps: [], field_recommendations: [] },
          [],
          partial.reasoning
        );
      }
      showBannerNotice(msg('notice_generation_stopped'), 2500);
      return;
    }

    const acc = streamCard.getAccumulated();
    const rawContent = streamRes?.content || acc.content;
    if (!rawContent) {
      throw new Error(msg('err_empty_response'));
    }

    streamCard.remove();
    const plan = resolveSelectLabelsInPlan(parseGuideResponse(rawContent), state.snapshot);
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
    showFriendlyActionError('err_request_failed', err);
  } finally {
    state.busy = false;
    setSendButtonState(false, msg('btn_send'));
  }
}

// =========================================================================
// Privacy Gate & Event Bindings
// =========================================================================
async function acceptPrivacyAndActivate() {
  const wasAccepted = state.privacyAccepted;
  state.privacyAccepted = true;
  await chrome.storage.local.set({ [PRIVACY_ACCEPTED_KEY]: true });

  if (wasAccepted && state.privacyReturnView === 'settings') {
    showView('settings');
    return;
  }

  showView('chat');
  await refreshSnapshot();
  if (isScholarBackend()) {
    await refreshScholarTabs({ autoLoad: true, activateInGui: false });
    await pollPendingFulltext();
  }
  startPollingLoop();
}

els.btnAcceptPrivacy?.addEventListener('click', acceptPrivacyAndActivate);
els.btnPrivacyBack?.addEventListener('click', () => {
  if (state.privacyAccepted) {
    showView(state.privacyReturnView || 'chat');
  }
});
els.privacyLangSelect?.addEventListener('change', () => {
  applyLanguage(els.privacyLangSelect.value);
});
els.btnQuickLang?.addEventListener('click', () => {
  applyLanguage(nextLanguagePref(state.langPref));
});
els.cfgLanguage?.addEventListener('change', () => {
  applyLanguage(els.cfgLanguage.value);
});
els.btnOpenAbout?.addEventListener('click', () => {
  showView('about');
});
els.btnCloseAbout?.addEventListener('click', () => {
  showView('settings');
});
els.btnViewPrivacy?.addEventListener('click', () => {
  state.privacyReturnView = 'settings';
  showView('privacy');
});
els.btnViewPrivacyFromAbout?.addEventListener('click', () => {
  state.privacyReturnView = 'about';
  showView('privacy');
});

els.btnRefreshDom.addEventListener('click', async () => {
  els.btnRefreshDom.classList.add('is-refreshing');
  els.btnRefreshDom.disabled = true;
  try {
    await refreshSnapshot();
    const snap = state.snapshot;
    if (snap) {
      const menus = snap.menuItems?.length || 0;
      const forms = snap.forms?.length || 0;
      const data =
        (snap.datasets?.length || 0) +
        (snap.tables?.length || 0) +
        (snap.accessions?.length || 0);
      showBannerNotice(msg('notice_refresh_done', { menus, forms, data }), 2800);
      els.btnRefreshDom.classList.add('is-refreshed');
      setTimeout(() => els.btnRefreshDom.classList.remove('is-refreshed'), 1200);
    } else {
      showBannerNotice(msg('notice_refresh_empty'), 2800);
    }
  } finally {
    els.btnRefreshDom.classList.remove('is-refreshing');
    els.btnRefreshDom.disabled = false;
  }
});

els.btnCrawlSite.addEventListener('click', async () => {
  if (!state.privacyAccepted) return;
  els.btnCrawlSite.disabled = true;
  els.btnCrawlSite.textContent = msg('btn_crawl_scanning');
  els.crawlProgressBar.classList.remove('hidden');
  els.crawlProgressBar.textContent = msg('crawl_scanning_notice');
  const res = await sendBg({ type: 'NAVIS_CRAWL_SITE' });
  els.btnCrawlSite.disabled = false;
  els.btnCrawlSite.textContent = msg('btn_crawl_site');
  if (res.ok) {
    state.siteIndex = res.siteIndex;
    state.snapshot = res.snapshot;
    updateStatusChips();
    renderIndexList();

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
      msg('crawl_done', {
        fetched: res.siteIndex.fetchedPages,
        count: res.siteIndex.toolCount,
      }),
      3500
    );
  } else {
    const errInfo = resolveFriendlyError(res.error);
    els.crawlProgressBar.textContent = msg('crawl_failed', { err: errInfo.text });
  }
});

els.scholarTabSelect.addEventListener('change', async () => {
  const nextId = els.scholarTabSelect.value;
  if (!nextId) return;
  state.selectedScholarTabId = nextId;
  state.importedFiles = [];
  state.workspaceScratchFiles = [];
  state.workspaceOutputFiles = [];
  state.workspaceSyncKey = '';
  closeDataPreview();
  state.lastRenderedSyncKey = '';
  updateStatusChips();
  await chrome.storage.local.set({ [SCHOLAR_TAB_KEY]: nextId });
  await loadScholarTab(nextId, { activateInGui: true, forceRender: true });
});

els.btnNewScholarTab.addEventListener('click', async () => {
  if (!state.privacyAccepted) return;
  await refreshSnapshot();
  const webContext = buildCurrentWebContext();
  const res = await sendBg({
    type: 'NAVIS_SCHOLAR_CREATE_TAB',
    settings: state.settings,
    name: suggestTabName(),
    webContext,
  });
  if (!res.ok || !res.tab?.id) {
    showFriendlyActionError('err_new_tab_failed', res.error || 'Unknown error');
    return;
  }
  state.selectedScholarTabId = res.tab.id;
  state.lastRenderedSyncKey = '';
  await chrome.storage.local.set({ [SCHOLAR_TAB_KEY]: res.tab.id });
  await refreshScholarTabs({ autoLoad: true, activateInGui: true });
  showBannerNotice(msg('notice_tab_created', { name: res.tab.name }));
});

els.btnSyncWebCtx.addEventListener('click', async () => {
  if (!state.privacyAccepted) return;
  await refreshSnapshot();
  const webContext = buildCurrentWebContext();
  if (!webContext) {
    showBannerNotice(msg('notice_not_http'));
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
      showFriendlyActionError('err_sync_create_failed', created.error || 'Unknown error');
      return;
    }
    state.selectedScholarTabId = created.tab.id;
    await chrome.storage.local.set({ [SCHOLAR_TAB_KEY]: created.tab.id });
    await refreshScholarTabs({ autoLoad: true });
    showBannerNotice(msg('notice_ctx_synced_new'));
    return;
  }

  const res = await sendBg({
    type: 'NAVIS_SCHOLAR_SYNC_WEB_CONTEXT',
    settings: state.settings,
    tabId: state.selectedScholarTabId,
    webContext,
  });
  if (res.ok) {
    showBannerNotice(msg('notice_ctx_synced'));
    await refreshScholarTabs({ autoLoad: false });
  } else {
    showFriendlyActionError('err_sync_failed', res.error);
  }
});

els.chkScholarLiterature?.addEventListener('change', async () => {
  state.useLiteratureTools = Boolean(els.chkScholarLiterature.checked);
  await chrome.storage.local.set({ [SCHOLAR_LIT_TOOLS_KEY]: state.useLiteratureTools });
});

els.chkScholarOtherTools?.addEventListener('change', async () => {
  state.useOtherTools = Boolean(els.chkScholarOtherTools.checked);
  await chrome.storage.local.set({ [SCHOLAR_OTHER_TOOLS_KEY]: state.useOtherTools });
});

els.btnDataToggle?.addEventListener('click', () => toggleDrawer('data'));
els.chipData?.addEventListener('click', () => toggleDrawer('data'));
els.btnCloseData?.addEventListener('click', () => closeAllDrawers());
els.dataFilterInput?.addEventListener('input', renderDataDrawer);
els.btnClosePreview?.addEventListener('click', closeDataPreview);
els.btnSavePreview?.addEventListener('click', () => {
  if (state.activePreview) {
    const { file, scope, data } = state.activePreview;
    downloadWorkspaceFile(file, scope, data);
  }
});
els.btnImportPageText?.addEventListener('click', () => {
  runWorkspaceImport(els.btnImportPageText, {
    type: 'NAVIS_EXTRACT_AND_IMPORT',
    kind: 'page_text',
  });
});
els.btnImportSelection?.addEventListener('click', () => {
  runWorkspaceImport(els.btnImportSelection, {
    type: 'NAVIS_EXTRACT_AND_IMPORT',
    kind: 'selection',
  });
});

els.btnCloseIndex?.addEventListener('click', () => closeAllDrawers());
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
  els.settingsStatus.textContent = msg('status_testing_conn');

  const res = await sendBg({ type: 'NAVIS_LLM_TEST', settings: cfg });
  if (!res.ok) {
    els.settingsStatus.className = 'settings-status error';
    els.settingsStatus.textContent = resolveFriendlyError(res.error, cfg).text;
    return;
  }

  const info = res.result;
  els.settingsStatus.className = 'settings-status ok';
  els.settingsStatus.textContent = info.message;

  if (info.backend !== 'scholar_navis' && Array.isArray(info.models) && info.models.length > 0) {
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
  const nextLang = els.cfgLanguage?.value || state.langPref || 'auto';
  applyTheme(nextTheme);
  state.settings = cfg;
  await chrome.storage.local.set({
    [SETTINGS_KEY]: cfg,
    [THEME_KEY]: state.theme,
  });
  await applyLanguage(nextLang, { persist: true, notifyOverlay: true });
  els.settingsStatus.className = 'settings-status ok';
  els.settingsStatus.textContent = msg('status_settings_saved');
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
els.btnFulltextOpenPage?.addEventListener('click', async () => {
  const item = getActivePendingFulltextItem();
  if (!item) return;
  const targetUrl = item.url || (item.doi ? `https://doi.org/${item.doi}` : '');
  if (!targetUrl) return;
  await sendBg({ type: 'NAVIS_OPEN_URL', url: targetUrl });
});
els.btnFulltextSubmit?.addEventListener('click', () => handleSubmitCurrentPageFulltext());
els.btnFulltextPickPdf?.addEventListener('click', () => els.fulltextPdfInput?.click());
els.fulltextPdfInput?.addEventListener('change', async (e) => {
  const file = e.target?.files?.[0];
  if (els.fulltextPdfInput) els.fulltextPdfInput.value = '';
  if (file) await handleSubmitLocalPdfFile(file);
});
if (els.fulltextBanner) {
  els.fulltextBanner.addEventListener('dragover', (e) => {
    e.preventDefault();
    els.fulltextBanner.classList.add('drag-over');
  });
  els.fulltextBanner.addEventListener('dragleave', () => {
    els.fulltextBanner.classList.remove('drag-over');
  });
  els.fulltextBanner.addEventListener('drop', async (e) => {
    e.preventDefault();
    els.fulltextBanner.classList.remove('drag-over');
    const file = e.dataTransfer?.files?.[0];
    if (file) await handleSubmitLocalPdfFile(file);
  });
}
els.btnFulltextSkip?.addEventListener('click', () => handleSkipPendingFulltext());
els.btnStopGeneration?.addEventListener('click', () => abortActiveStream());
els.btnCaptureScreen?.addEventListener('click', () => captureVisibleTabImage());
els.btnUploadImage?.addEventListener('click', () => els.imageFileInput?.click());
els.imageFileInput?.addEventListener('change', async (e) => {
  const files = Array.from(e.target?.files || []);
  for (const file of files) {
    if (!file.type.startsWith('image/')) continue;
    const dataUrl = await new Promise((resolve) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ''));
      reader.onerror = () => resolve('');
      reader.readAsDataURL(file);
    });
    if (dataUrl) {
      if (state.attachedImages.length >= 6) state.attachedImages.shift();
      state.attachedImages.push({ name: file.name, dataUrl });
    }
  }
  if (els.imageFileInput) els.imageFileInput.value = '';
  renderImagePreviews();
});
els.userInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    handleSendQuery();
  }
});

els.btnClearChat.addEventListener('click', async () => {
  if (!state.privacyAccepted) return;
  if (isScholarBackend() && state.selectedScholarTabId) {
    const res = await sendBg({
      type: 'NAVIS_SCHOLAR_CLEAR_TAB',
      settings: state.settings,
      tabId: state.selectedScholarTabId,
    });
    if (!res.ok) {
      showFriendlyActionError('err_clear_failed', res.error);
      return;
    }
    state.lastRenderedSyncKey = '';
    state.lastTabState = null;
    state.importedFiles = [];
    state.workspaceScratchFiles = [];
    state.workspaceOutputFiles = [];
    state.workspaceSyncKey = '';
    closeDataPreview();
    updateStatusChips();
    renderDataDrawer();
    await refreshScholarTabs({ autoLoad: true });
    return;
  }

  state.history = [];
  await chrome.storage.local.remove(STANDALONE_HISTORY_KEY);
  clearChatMessagesDom();
  els.welcomeCard?.classList.remove('hidden');
});

document.querySelectorAll('.prompt-chip').forEach((btn) => {
  btn.addEventListener('click', async () => {
    if (btn.dataset.capture === '1') {
      const captured = await captureVisibleTabImage();
      if (!captured) return;
    }
    handleSendQuery(btn.dataset.prompt || btn.textContent);
  });
});

// Listen for background state / crawl / tab changes
chrome.runtime.onMessage.addListener((msgPayload) => {
  if (!state.privacyAccepted || !msgPayload || typeof msgPayload !== 'object') return;
  if (msgPayload.type === 'NAVIS_GUIDE_STATE_UPDATED') {
    state.guideState = msgPayload.state;
    renderGuideBar();
  } else if (msgPayload.type === 'NAVIS_CRAWL_PROGRESS' && msgPayload.progress) {
    const { fetchedCount, maxPages, indexedCount } = msgPayload.progress;
    els.crawlProgressBar.classList.remove('hidden');
    els.crawlProgressBar.textContent = msg('crawl_progress', {
      fetched: fetchedCount,
      max: maxPages,
      indexed: indexedCount,
    });
  }
});

chrome.tabs.onActivated.addListener(() => {
  if (!state.privacyAccepted) return;
  refreshSnapshot();
});
chrome.tabs.onUpdated.addListener((_tabId, changeInfo, tab) => {
  if (!state.privacyAccepted) return;
  if (changeInfo.status === 'complete' && tab.active) {
    refreshSnapshot();
  }
});

// Initial load: enforce Privacy Gate before any DOM inspection or backend traffic
(async () => {
  if (els.aboutVersion) {
    try {
      const ver = chrome.runtime.getManifest?.()?.version || '1.0.0';
      els.aboutVersion.textContent = `v${ver}`;
    } catch {
      els.aboutVersion.textContent = 'v1.0.0';
    }
  }
  await loadSettings();
  if (!state.privacyAccepted) {
    state.privacyReturnView = 'chat';
    showView('privacy');
    return;
  }
  showView('chat');
  await refreshSnapshot();
  if (isScholarBackend()) {
    await refreshScholarTabs({ autoLoad: true, activateInGui: false });
    await pollPendingFulltext();
  }
  startPollingLoop();
})();
