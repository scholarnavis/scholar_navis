import { assertNotClaudeConfig } from '../shared/claude_guard.js';
import {
  computeTurnTopScrollY,
  findCurrentTurnJumpTarget,
  shouldShowScrollBottom,
} from '../shared/chat_nav.js';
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
import {
  DEFAULT_TAB_MODE,
  TAB_MODE_FOLLOW,
  TAB_MODE_PINNED,
  applyDefaultModeToBinding,
  buildConversationKey,
  buildPersistedTabBinding,
  createConversationBinding,
  handlePinnedTabRemoved,
  handleTabUpdatedForBinding,
  hydrateBindingFromWebContext,
  isConversationBlocked,
  lockConversationBinding,
  normalizeBinding,
  normalizeTabMode,
  rebindPinnedTab,
  resolveHttpOpenStrategy,
  resolveTargetParams,
  shouldRefreshOnTabActivated,
  shouldRefreshOnTabUpdated,
  urlsMatchForRebind,
} from '../shared/tab_binding.js';

const SETTINGS_KEY = 'navis_llm_settings';
const THEME_KEY = 'navis_theme';
const PRIVACY_ACCEPTED_KEY = 'navis_privacy_accepted_v1';
const SCHOLAR_TAB_KEY = 'navis_scholar_tab_id';
const SCHOLAR_TAB_BY_WIN_KEY = 'navis_scholar_tab_by_window_v1';
const CONV_BINDINGS_KEY = 'navis_conv_tab_bindings_v1';
const SCHOLAR_LIT_TOOLS_KEY = 'navis_scholar_use_literature';
const SCHOLAR_OTHER_TOOLS_KEY = 'navis_scholar_use_other';
const STANDALONE_HISTORY_KEY = 'navis_standalone_history';
const COMPOSER_HEIGHT_KEY = 'navis_composer_input_height';
const COMPOSER_MIN_HEIGHT = 44;
const COMPOSER_MAX_HEIGHT_ABS = 480;
const COMPOSER_MAX_HEIGHT_RATIO = 0.55;

const TAB_SCOPED_BG_TYPES = new Set([
  'NAVIS_GET_SNAPSHOT',
  'NAVIS_CRAWL_SITE',
  'NAVIS_CAPTURE_VISIBLE_TAB',
  'NAVIS_START_GUIDE',
  'NAVIS_GUIDE_ACTION',
  'NAVIS_HIGHLIGHT_SINGLE_STEP',
  'NAVIS_NAVIGATE_AND_GUIDE',
  'NAVIS_APPLY_VALUE',
  'NAVIS_SET_LANGUAGE',
  'NAVIS_LOCATE_SELECTOR',
  'NAVIS_EXTRACT_AND_IMPORT',
]);

const WINDOW_SCOPED_BG_TYPES = new Set([
  'NAVIS_OPEN_URL',
  'NAVIS_FULLTEXT_SUBMIT_CURRENT',
]);

const state = {
  privacyAccepted: false,
  privacyReturnView: 'chat',
  currentView: 'privacy',
  langPref: 'auto',
  resolvedLang: resolveLanguage('auto'),
  currentWindowId: null,
  activeBrowserTabId: null,
  lastResolvedTabMeta: null,
  convBindings: {},
  snapshot: null,
  siteIndex: null,
  guideState: null,
  theme: 'auto',
  settings: { ...DEFAULT_LLM_SETTINGS },
  history: [], // { role, content, ... }
  busy: false,
  remoteGenerating: false,
  stopRequested: false,
  stoppingInFlight: false,
  stopCooldownUntil: 0,
  activeQuerySeq: 0,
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
  dataDrawerTab: 'page',
  activePreview: null,
  activePreviewObjectUrl: null,
  lastRenderedSyncKey: '',
  lastTabState: null,
  lastPlan: null,
  pendingFulltext: [],
  submittingFulltext: false,
  pendingExternalRead: [],
  externalReadGrants: [],
  externalReadGrantsVersion: -1,
  respondingExternalRead: false,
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
  chipTabMode: document.getElementById('chipTabMode'),
  btnOpenBoundTab: document.getElementById('btnOpenBoundTab'),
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
  btnOpenOutputDir: document.getElementById('btnOpenOutputDir'),
  btnRefreshDom: document.getElementById('btnRefreshDom'),
  btnCloseData: document.getElementById('btnCloseData'),
  tabDataPage: document.getElementById('tabDataPage'),
  tabDataWorkspace: document.getElementById('tabDataWorkspace'),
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
  pinnedClosedBanner: document.getElementById('pinnedClosedBanner'),
  pinnedClosedTitle: document.getElementById('pinnedClosedTitle'),
  pinnedClosedUrl: document.getElementById('pinnedClosedUrl'),
  btnReopenPinnedTab: document.getElementById('btnReopenPinnedTab'),
  btnPinnedNewChat: document.getElementById('btnPinnedNewChat'),
  fulltextBanner: document.getElementById('fulltextBanner'),
  fulltextBadge: document.getElementById('fulltextBadge'),
  fulltextPaperTitle: document.getElementById('fulltextPaperTitle'),
  fulltextPaperMeta: document.getElementById('fulltextPaperMeta'),
  btnFulltextOpenPage: document.getElementById('btnFulltextOpenPage'),
  btnFulltextSubmit: document.getElementById('btnFulltextSubmit'),
  btnFulltextPickPdf: document.getElementById('btnFulltextPickPdf'),
  fulltextPdfInput: document.getElementById('fulltextPdfInput'),
  btnFulltextSkip: document.getElementById('btnFulltextSkip'),
  externalReadBanner: document.getElementById('externalReadBanner'),
  extReadBadge: document.getElementById('extReadBadge'),
  extReadPath: document.getElementById('extReadPath'),
  extReadMeta: document.getElementById('extReadMeta'),
  extReadReason: document.getElementById('extReadReason'),
  btnExtReadOnce: document.getElementById('btnExtReadOnce'),
  btnExtReadFile: document.getElementById('btnExtReadFile'),
  btnExtReadDir: document.getElementById('btnExtReadDir'),
  btnExtReadDeny: document.getElementById('btnExtReadDeny'),
  btnSettingsToggle: document.getElementById('btnSettingsToggle'),
  btnCloseSettings: document.getElementById('btnCloseSettings'),
  cfgLanguage: document.getElementById('cfgLanguage'),
  cfgTheme: document.getElementById('cfgTheme'),
  cfgTabMode: document.getElementById('cfgTabMode'),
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
  btnJumpTurnTop: document.getElementById('btnJumpTurnTop'),
  btnScrollBottom: document.getElementById('btnScrollBottom'),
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
  composerResizeHandle: document.getElementById('composerResizeHandle'),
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
  els.chipIndex?.classList.remove('active');
  els.guideBar?.classList.remove('guide-bar-compact');
}

function toggleDrawer(target) {
  const isData = target === 'data';
  const drawer = isData ? els.dataDrawer : els.indexDrawer;
  if (!drawer) return;
  const willOpen = drawer.classList.contains('hidden');
  closeAllDrawers();
  if (!willOpen) return;
  drawer.classList.remove('hidden');
  els.guideBar?.classList.add('guide-bar-compact');
  if (isData) {
    els.btnDataToggle?.classList.add('active');
    els.chipData?.classList.add('active');
    renderDataDrawer();
    syncWorkspaceFiles({ quiet: true });
  } else {
    els.btnIndexToggle?.classList.add('active');
    els.chipIndex?.classList.add('active');
    renderIndexList();
  }
}

function setDataDrawerTab(tab) {
  state.dataDrawerTab = tab === 'workspace' ? 'workspace' : 'page';
  els.tabDataPage?.classList.toggle('active', state.dataDrawerTab === 'page');
  els.tabDataPage?.setAttribute('aria-selected', state.dataDrawerTab === 'page' ? 'true' : 'false');
  els.tabDataWorkspace?.classList.toggle('active', state.dataDrawerTab === 'workspace');
  els.tabDataWorkspace?.setAttribute('aria-selected', state.dataDrawerTab === 'workspace' ? 'true' : 'false');
  renderDataDrawer();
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
  renderTabModeUi();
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
  const isGenerating = isBusy || Boolean(state.remoteGenerating);
  const blocked = isConversationBlocked(getCurrentBinding());
  els.btnSend.disabled = isGenerating || blocked;
  els.btnSend.classList.toggle('hidden', isGenerating);
  els.btnStopGeneration?.classList.toggle('hidden', !isGenerating);
  if (els.btnStopGeneration) {
    els.btnStopGeneration.disabled = isGenerating ? Boolean(state.stoppingInFlight) : false;
  }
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

async function abortActiveStream() {
  state.stopRequested = true;
  state.stoppingInFlight = true;
  state.stopCooldownUntil = Date.now() + 1800;
  state.activeQuerySeq += 1;
  if (els.btnStopGeneration) {
    els.btnStopGeneration.disabled = true;
  }
  const port = state.activeStreamPort;
  const tabId = isScholarBackend() ? state.selectedScholarTabId : null;

  // Always issue an explicit backend cancel in parallel for Scholar Navis tabs
  // so cancellation never depends solely on port liveness or SSE disconnect detection.
  const directCancelPromise = tabId
    ? sendBg({
        type: 'NAVIS_SCHOLAR_CANCEL_TAB',
        settings: state.settings,
        tabId,
      }).catch(() => null)
    : Promise.resolve(null);

  if (port) {
    port._abortRequested = true;
    try {
      port.postMessage({
        type: 'NAVIS_ABORT_STREAM',
        tabId,
        settings: state.settings,
      });
    } catch {
      port._forceAbort?.();
    }
    // Fast safety net: if the MV3 service worker doesn't reply 'aborted' within 400ms,
    // settle the stream promise locally so UI immediately unlocks and never hangs.
    setTimeout(() => {
      if (state.activeStreamPort === port) {
        port._forceAbort?.();
      }
    }, 400);
    await directCancelPromise;
    state.stoppingInFlight = false;
    setSendButtonState(state.busy, state.busy ? msg('btn_send_syncing') : msg('btn_send'));
    return;
  }

  // Either pre-stream (snapshot/create_tab in flight) or desktop-initiated generation:
  await directCancelPromise;
  state.stoppingInFlight = false;
  state.remoteGenerating = false;
  if (!state.busy) {
    setSendButtonState(false, msg('btn_send'));
    if (tabId) {
      await new Promise((r) => setTimeout(r, 150));
      let tabState = await loadScholarTab(tabId, { forceRender: true }).catch(() => null);
      if (tabState?.is_generating) {
        await new Promise((r) => setTimeout(r, 350));
        tabState = await loadScholarTab(tabId, { forceRender: true }).catch(() => null);
      }
      await refreshScholarTabs({ autoLoad: false }).catch(() => {});
      showBannerNotice(msg('notice_generation_stopped'), 2500);
    }
  } else {
    setSendButtonState(true, msg('btn_send_syncing'));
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

function getDefaultTabMode() {
  return normalizeTabMode(state.settings?.tabMode || DEFAULT_TAB_MODE);
}

function getCurrentConvKey() {
  return buildConversationKey({
    isScholar: isScholarBackend(),
    scholarTabId: state.selectedScholarTabId,
    windowId: state.currentWindowId,
  });
}

function getStandaloneHistoryKey() {
  return state.currentWindowId != null
    ? `${STANDALONE_HISTORY_KEY}:win:${state.currentWindowId}`
    : STANDALONE_HISTORY_KEY;
}

function getCurrentBinding() {
  const key = getCurrentConvKey();
  const raw = state.convBindings?.[key];
  if (raw) {
    return normalizeBinding(raw, getDefaultTabMode(), state.currentWindowId);
  }
  return createConversationBinding(getDefaultTabMode(), state.currentWindowId);
}

async function persistConvBindings() {
  await chrome.storage.local.set({ [CONV_BINDINGS_KEY]: state.convBindings || {} });
}

async function saveCurrentBinding(binding, overrideKey = null) {
  const key = overrideKey || getCurrentConvKey();
  state.convBindings = { ...(state.convBindings || {}), [key]: binding };
  await persistConvBindings();
  return binding;
}

async function saveSelectedScholarTabForWindow(tabId) {
  const stored = await chrome.storage.local.get(SCHOLAR_TAB_BY_WIN_KEY);
  const map = { ...(stored[SCHOLAR_TAB_BY_WIN_KEY] || {}) };
  if (state.currentWindowId != null) {
    if (tabId) map[String(state.currentWindowId)] = tabId;
    else delete map[String(state.currentWindowId)];
  }
  await chrome.storage.local.set({
    [SCHOLAR_TAB_BY_WIN_KEY]: map,
    [SCHOLAR_TAB_KEY]: tabId || '',
  });
}

function formatShortHost(urlStr, fallbackTitle = '') {
  try {
    const u = new URL(String(urlStr || ''));
    if (u.hostname) return u.hostname;
  } catch {
    // ignore
  }
  const clean = String(fallbackTitle || urlStr || '').trim();
  return clean.length > 18 ? `${clean.slice(0, 18)}…` : clean || 'Tab';
}

function renderTabModeUi() {
  const binding = getCurrentBinding();
  const blocked = isConversationBlocked(binding);

  if (els.chipTabMode) {
    els.chipTabMode.className = 'chip chip-mode';
    if (binding.mode === TAB_MODE_FOLLOW) {
      els.chipTabMode.classList.add('mode-follow');
      els.chipTabMode.textContent = msg('tab_mode_chip_follow');
      els.chipTabMode.title = msg('tab_mode_chip_follow_title');
    } else if (blocked) {
      els.chipTabMode.classList.add('mode-closed');
      els.chipTabMode.textContent = msg('tab_mode_chip_pinned_closed');
      els.chipTabMode.title = msg('tab_mode_chip_pinned_closed_title');
    } else if (binding.locked && binding.boundTabId != null) {
      const host = formatShortHost(binding.boundTabUrl, binding.boundTabTitle);
      const isInBackground =
        state.activeBrowserTabId != null && Number(state.activeBrowserTabId) !== Number(binding.boundTabId);
      els.chipTabMode.classList.add('mode-pinned', 'clickable');
      els.chipTabMode.textContent = msg(
        isInBackground ? 'tab_mode_chip_pinned_bg' : 'tab_mode_chip_pinned_active',
        { host }
      );
      els.chipTabMode.title = msg('tab_mode_chip_pinned_locked_title', {
        title: binding.boundTabTitle || host,
        url: binding.boundTabUrl || '',
      });
    } else {
      els.chipTabMode.classList.add('mode-pinned');
      els.chipTabMode.textContent = msg('tab_mode_chip_pinned_idle');
      els.chipTabMode.title = msg('tab_mode_chip_pinned_title');
    }
  }

  if (els.btnOpenBoundTab) {
    const canOpenBound = Boolean(
      binding.locked && binding.mode === TAB_MODE_PINNED && binding.boundTabUrl
    );
    els.btnOpenBoundTab.classList.toggle('hidden', !canOpenBound);
    if (canOpenBound) {
      const isInBackground =
        !blocked &&
        binding.boundTabId != null &&
        state.activeBrowserTabId != null &&
        Number(state.activeBrowserTabId) !== Number(binding.boundTabId);
      els.btnOpenBoundTab.textContent = msg(
        blocked ? 'btn_open_bound_tab' : isInBackground ? 'btn_focus_bound_tab' : 'btn_open_bound_tab'
      );
      els.btnOpenBoundTab.classList.toggle('mini-btn-primary', blocked || isInBackground);
      els.btnOpenBoundTab.title = msg('btn_open_bound_tab_title');
    }
  }

  if (els.pinnedClosedBanner) {
    els.pinnedClosedBanner.classList.toggle('hidden', !blocked);
    if (blocked) {
      if (els.pinnedClosedTitle) {
        els.pinnedClosedTitle.textContent =
          binding.boundTabTitle || formatShortHost(binding.boundTabUrl, '');
      }
      if (els.pinnedClosedUrl) {
        els.pinnedClosedUrl.textContent = binding.boundTabUrl || '';
      }
      if (els.btnReopenPinnedTab) {
        els.btnReopenPinnedTab.disabled = !binding.boundTabUrl;
      }
    }
  }

  if (els.userInput) {
    els.userInput.disabled = blocked;
    els.userInput.placeholder = blocked ? msg('ph_input_pinned_closed') : msg('composer_placeholder');
  }
  if (els.btnSend && !state.busy) {
    els.btnSend.disabled = blocked;
  }
  if (els.btnCaptureScreen) els.btnCaptureScreen.disabled = blocked;
  if (els.btnCrawlSite) els.btnCrawlSite.disabled = blocked;
  if (els.btnSyncWebCtx) els.btnSyncWebCtx.disabled = blocked;
}

async function verifyActivePinnedBinding() {
  const binding = getCurrentBinding();
  if (!binding.locked || binding.mode !== TAB_MODE_PINNED) {
    renderTabModeUi();
    return binding;
  }
  if (binding.boundTabClosed || binding.boundTabId == null) {
    renderTabModeUi();
    return binding;
  }
  const check = await sendBg({ type: 'NAVIS_CHECK_TAB_EXISTS', tabId: binding.boundTabId });
  if (check?.ok && !check.exists) {
    const updated = {
      ...binding,
      boundTabId: null,
      boundTabClosed: true,
      updatedAt: Date.now(),
    };
    await saveCurrentBinding(updated);
    state.snapshot = null;
    updateStatusChips();
    renderTabModeUi();
    return updated;
  }
  if (check?.ok && check.tab) {
    const { binding: nextB, changed } = handleTabUpdatedForBinding(
      binding,
      check.tab,
      state.currentWindowId
    );
    if (changed) {
      await saveCurrentBinding(nextB);
    }
    renderTabModeUi();
    return nextB;
  }
  renderTabModeUi();
  return binding;
}

async function openOrFocusBoundTabDirect({ tabId = null, url = '', windowId = null }) {
  const winId = windowId != null && Number.isInteger(Number(windowId)) ? Number(windowId) : null;
  if (tabId != null && Number.isInteger(Number(tabId)) && Number(tabId) >= 0) {
    try {
      const existing = await chrome.tabs.update(Number(tabId), { active: true });
      if (existing?.windowId != null) {
        await chrome.windows.update(existing.windowId, { focused: true }).catch(() => {});
      }
      return {
        ok: true,
        action: 'focused',
        tab: {
          id: existing.id,
          url: existing.url || '',
          title: existing.title || '',
          windowId: existing.windowId ?? null,
          active: true,
        },
      };
    } catch {
      // fall through to URL lookup / reopen
    }
  }
  const targetUrl = String(url || '').trim();
  if (!targetUrl) return { ok: false, error: 'Missing bound tab URL' };
  const tabs = await chrome.tabs.query(winId != null ? { windowId: winId } : {});
  const matches = (tabs || []).filter((t) => urlsMatchForRebind(t.url, targetUrl));
  const picked = matches.find((t) => t.active) || matches[0] || null;
  if (picked?.id != null) {
    const focused = await chrome.tabs.update(picked.id, { active: true });
    if (focused?.windowId != null) {
      await chrome.windows.update(focused.windowId, { focused: true }).catch(() => {});
    }
    return {
      ok: true,
      action: 'focused',
      tab: {
        id: focused.id,
        url: focused.url || targetUrl,
        title: focused.title || '',
        windowId: focused.windowId ?? null,
        active: true,
      },
    };
  }
  const createOpts = { url: targetUrl, active: true };
  if (winId != null) createOpts.windowId = winId;
  const created = await chrome.tabs.create(createOpts);
  return {
    ok: true,
    action: 'opened',
    tab: {
      id: created.id,
      url: created.url || created.pendingUrl || targetUrl,
      title: created.title || '',
      windowId: created.windowId ?? null,
      active: Boolean(created.active),
    },
  };
}

async function handleReopenPinnedTab() {
  const binding = getCurrentBinding();
  if (!binding.locked || binding.mode !== TAB_MODE_PINNED || !binding.boundTabUrl) return;
  const payload = {
    tabId: binding.boundTabClosed ? null : binding.boundTabId,
    url: binding.boundTabUrl,
    windowId: state.currentWindowId,
  };
  let res = await sendBg({
    type: 'NAVIS_OPEN_OR_FOCUS_BOUND_TAB',
    ...payload,
  });
  // Fallback if an older MV3 Service Worker is still cached before user clicks Reload in chrome://extensions
  if (!res?.ok && /Unknown message type/i.test(String(res?.error || '')) && chrome?.tabs?.create) {
    try {
      res = await openOrFocusBoundTabDirect(payload);
    } catch (err) {
      res = { ok: false, error: err?.message || String(err) };
    }
  }
  if (!res?.ok || !res.tab?.id) {
    showBannerNotice(msg('err_reopen_pinned_failed', { err: res?.error || 'Unknown error' }), 4000);
    return;
  }
  const wasClosed = binding.boundTabClosed || binding.boundTabId == null;
  const updated = rebindPinnedTab(binding, res.tab);
  await saveCurrentBinding(updated);
  state.activeBrowserTabId = res.tab.id;
  renderTabModeUi();
  showBannerNotice(
    msg(res.action === 'opened' || wasClosed ? 'notice_pinned_tab_reopened' : 'notice_pinned_tab_focused'),
    2600
  );
  setTimeout(() => {
    refreshSnapshot().catch(() => {});
  }, res.action === 'opened' ? 500 : 120);
}

async function hydrateBindingFromSavedTabState(tabState) {
  if (!tabState || !tabState.id) return;
  const key = buildConversationKey({
    isScholar: true,
    scholarTabId: tabState.id,
    windowId: state.currentWindowId,
  });
  const existing = state.convBindings?.[key] || null;
  const { binding: nextB, changed, needsUrlLookup } = hydrateBindingFromWebContext(existing, tabState, {
    defaultMode: getDefaultTabMode(),
    windowId: state.currentWindowId,
  });
  let finalBinding = nextB;
  if (changed) {
    await saveCurrentBinding(finalBinding, key);
  }
  if (needsUrlLookup && finalBinding.boundTabUrl) {
    const found = await sendBg({
      type: 'NAVIS_FIND_TAB_BY_URL',
      url: finalBinding.boundTabUrl,
      windowId: state.currentWindowId,
    });
    if (found?.ok && found.found && found.tab?.id != null) {
      finalBinding = rebindPinnedTab(finalBinding, found.tab);
      await saveCurrentBinding(finalBinding, key);
      if (tabState.id === state.selectedScholarTabId) {
        renderTabModeUi();
        await refreshSnapshot();
        return;
      }
    }
  }
  if (tabState.id === state.selectedScholarTabId) {
    renderTabModeUi();
  }
}

function sendBg(msgPayload) {
  let payload = msgPayload;
  if (msgPayload && typeof msgPayload === 'object') {
    if (TAB_SCOPED_BG_TYPES.has(msgPayload.type)) {
      const routing = resolveTargetParams(getCurrentBinding(), state.currentWindowId);
      payload = {
        ...routing,
        ...msgPayload,
      };
    } else if (WINDOW_SCOPED_BG_TYPES.has(msgPayload.type) && msgPayload.windowId == null) {
      payload = {
        ...msgPayload,
        windowId: state.currentWindowId,
      };
    }
  }
  return new Promise((resolve) => {
    chrome.runtime.sendMessage(payload, (res) => {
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
    port._forceAbort = () => {
      port._abortRequested = true;
      finish(resolve, { aborted: true });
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
        if (port._abortRequested) {
          finish(resolve, { aborted: true });
          return;
        }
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

function buildCurrentWebContext(userQuery = '', bindingOverride = null) {
  const binding = bindingOverride || getCurrentBinding();
  const persistedBinding = buildPersistedTabBinding(binding);
  if (!state.snapshot && !state.siteIndex) {
    if (!persistedBinding) return null;
    return {
      url: persistedBinding.boundUrl || '',
      title: persistedBinding.boundTitle || '',
      tabBinding: persistedBinding,
      updatedAt: new Date().toISOString(),
    };
  }
  const ctx = summarizeWebContextForTab({
    pageSnapshot: state.snapshot,
    siteIndex: state.siteIndex,
    guideState: state.guideState,
    lastPlan: state.lastPlan,
    userQuery,
  });
  if (ctx && persistedBinding) {
    ctx.tabBinding = persistedBinding;
  }
  return ctx;
}

// =========================================================================
// XSS-Safe Markdown Renderer & Local Image Hydration via Scholar Navis API
// =========================================================================
const LOCAL_IMAGE_CACHE_MAX = 64;
const localImageDataUrlCache = new Map();
const localImageInflight = new Map();

function getLocalImageCacheKey(ref) {
  const s = String(ref || '').trim();
  if (!s) return '';
  if (/^file:/i.test(s)) return s;
  return `ws:${state.selectedScholarTabId || ''}:${s}`;
}

function getCachedLocalImageSrc(ref) {
  const key = getLocalImageCacheKey(ref);
  if (!key || !localImageDataUrlCache.has(key)) return '';
  const val = localImageDataUrlCache.get(key);
  localImageDataUrlCache.delete(key);
  localImageDataUrlCache.set(key, val);
  return val;
}

function setCachedLocalImageSrc(key, dataUrl) {
  if (!key || !dataUrl) return;
  if (localImageDataUrlCache.has(key)) {
    localImageDataUrlCache.delete(key);
  }
  localImageDataUrlCache.set(key, dataUrl);
  while (localImageDataUrlCache.size > LOCAL_IMAGE_CACHE_MAX) {
    const oldestKey = localImageDataUrlCache.keys().next().value;
    localImageDataUrlCache.delete(oldestKey);
  }
}

function applyResolvedLocalImageToDom(attrName, attrVal, dataUrl, failed) {
  const root = els.chatContainer || document;
  const imgs = root.querySelectorAll('img.navis-local-image');
  for (const img of imgs) {
    if (img.getAttribute(attrName) !== attrVal) continue;
    const wrap = img.closest('.md-image-wrap');
    const status = wrap?.querySelector('.md-image-status');
    if (dataUrl) {
      if (img.src !== dataUrl) img.src = dataUrl;
      wrap?.setAttribute('data-img-state', 'loaded');
      status?.remove();
    } else if (failed) {
      wrap?.setAttribute('data-img-state', 'error');
      if (status) {
        status.textContent = msg('md_image_load_failed');
      } else if (wrap) {
        const s = document.createElement('span');
        s.className = 'md-image-status';
        s.textContent = msg('md_image_load_failed');
        wrap.insertBefore(s, img);
      }
    }
  }
}

function hydrateLocalImages(container) {
  if (!container) return;
  const imgs = container.querySelectorAll('img.navis-local-image');
  if (!imgs.length) return;

  for (const img of imgs) {
    if (img.getAttribute('src')) continue;
    const fileUri = img.getAttribute('data-local-file-uri') || '';
    const wsPath = img.getAttribute('data-local-workspace-path') || '';
    const ref = fileUri || wsPath;
    if (!ref) continue;

    const attrName = fileUri ? 'data-local-file-uri' : 'data-local-workspace-path';
    const cached = getCachedLocalImageSrc(ref);
    if (cached) {
      applyResolvedLocalImageToDom(attrName, ref, cached, false);
      continue;
    }

    const cacheKey = getLocalImageCacheKey(ref);
    if (localImageInflight.has(cacheKey)) continue;

    const task = (async () => {
      try {
        let dataUrl = '';
        if (fileUri) {
          const res = await sendBg({
            type: 'NAVIS_SCHOLAR_FETCH_LOCAL_MEDIA',
            settings: state.settings,
            fileUri,
          });
          if (res?.ok) {
            dataUrl =
              res.data_url ||
              (res.content_base64 && res.content_type
                ? `data:${res.content_type};base64,${res.content_base64}`
                : '');
          }
        } else if (wsPath && state.selectedScholarTabId) {
          const isScratch = /^(inputs|scratch)\//i.test(wsPath);
          const res = await sendBg({
            type: 'NAVIS_SCHOLAR_READ_WORKSPACE_FILE',
            settings: state.settings,
            tabId: state.selectedScholarTabId,
            scope: isScratch ? 'scratch' : 'output',
            relativePath: wsPath,
          });
          if (res?.ok && res.content_base64 && res.content_type) {
            dataUrl = `data:${res.content_type};base64,${res.content_base64}`;
          }
        }
        if (dataUrl) {
          setCachedLocalImageSrc(cacheKey, dataUrl);
          applyResolvedLocalImageToDom(attrName, ref, dataUrl, false);
          scrollChatToBottomIfNear();
        } else {
          applyResolvedLocalImageToDom(attrName, ref, '', true);
        }
      } catch {
        applyResolvedLocalImageToDom(attrName, ref, '', true);
      } finally {
        localImageInflight.delete(cacheKey);
      }
    })();
    localImageInflight.set(cacheKey, task);
  }
}

function renderFormattedMarkdown(container, rawText) {
  renderMarkdownSafe(container, rawText, {
    copyLabel: msg('btn_copy_code'),
    copiedLabel: msg('btn_copied_code'),
    lang: state.resolvedLang,
    errorDetailsLabel: msg('error_panel_details'),
    imageLoadingLabel: msg('md_image_loading'),
    resolveLocalImageSrc: getCachedLocalImageSrc,
    onAskUserSubmit: (answer) => {
      if (!answer || state.remoteGenerating || els.btnSend.disabled) return;
      els.userInput.value = answer;
      handleSendQuery();
    },
    onDeepPlanAction: (action, payload) => {
      if (state.remoteGenerating || els.btnSend.disabled) return;
      if (action === 'skip' && payload?.query) {
        els.userInput.value = `[DEEP_PLAN_SKIPPED] ${payload.query}`;
        handleSendQuery();
      } else if (action === 'confirm' && Array.isArray(payload?.subTasks) && payload.subTasks.length > 0) {
        const lines = payload.subTasks.map((st, idx) => `${idx + 1}. ${st.query}`).join('\n');
        els.userInput.value = `[DEEP_PLAN_CONFIRMED]\n${lines}`;
        handleSendQuery();
      }
    },
  });
  hydrateLocalImages(container);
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
  if (els.tabDataPage) {
    els.tabDataPage.textContent = msg('data_tab_page', { n: pageDataCount });
  }
  if (els.tabDataWorkspace) {
    els.tabDataWorkspace.textContent = msg('data_tab_workspace', { n: wsCount });
  }

  if (!snap) {
    els.pageDomain.textContent = msg('page_unreadable');
    if (els.chipMenus) els.chipMenus.textContent = msg('chip_menus', { n: 0 });
    if (els.chipForms) els.chipForms.textContent = msg('chip_forms', { n: 0 });
    if (els.chipFrames) els.chipFrames.textContent = msg('chip_frames', { n: 0 });
    if (els.chipIndex) els.chipIndex.textContent = msg('chip_index_unknown');
    if (els.btnRefreshDom) els.btnRefreshDom.title = msg('btn_refresh_title');
    return;
  }

  try {
    const u = new URL(snap.topUrl);
    els.pageDomain.textContent = `${u.host} · ${snap.topTitle || u.pathname}`;
  } catch {
    els.pageDomain.textContent = snap.topTitle || snap.topUrl || '';
  }

  const menuN = (snap.menus || []).length;
  const formN = (snap.forms || []).length;
  const frameN = snap.frameCount || 0;
  if (els.chipMenus) els.chipMenus.textContent = msg('chip_menus', { n: menuN });
  if (els.chipForms) els.chipForms.textContent = msg('chip_forms', { n: formN });
  if (els.chipFrames) els.chipFrames.textContent = msg('chip_frames', { n: frameN });
  if (els.btnRefreshDom) {
    els.btnRefreshDom.title = `${msg('btn_refresh_title')} (${msg('chip_menus', { n: menuN })} · ${msg('chip_forms', { n: formN })} · ${msg('chip_frames', { n: frameN })})`;
  }

  if (state.siteIndex?.toolCount) {
    const expiredTag = state.siteIndex.expired ? msg('chip_index_expired_suffix') : '';
    if (els.chipIndex) {
      els.chipIndex.textContent = `${msg('chip_index_count', { n: state.siteIndex.toolCount })}${expiredTag}`;
    }
  } else if (els.chipIndex) {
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
    els.btnOpenOutputDir?.classList.add('hidden');
    renderDataDrawer();
    return;
  }

  els.btnOpenOutputDir?.classList.toggle('hidden', !state.scholarConnected);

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

async function openLocalWorkspaceTarget({
  scope = 'output',
  relativePath = '',
  fileUri = '',
  reveal = false,
  displayName = '',
} = {}) {
  if (!isScholarBackend() || !state.scholarConnected) {
    showBannerNotice(msg('err_open_requires_scholar'), 4000);
    return;
  }
  const tabId = state.selectedScholarTabId;
  if (!tabId) {
    showBannerNotice(msg('err_open_requires_scholar'), 4000);
    return;
  }
  const res = await sendBg({
    type: 'NAVIS_SCHOLAR_OPEN_WORKSPACE_PATH',
    settings: state.settings,
    tabId,
    scope,
    relativePath,
    fileUri,
    reveal,
  });
  if (!res?.ok) {
    const rawErr = String(res?.error || 'Unknown error');
    const errMsg = /Unknown message type/i.test(rawErr)
      ? `${rawErr}（扩展后台需重载：请在浏览器扩展管理页点击刷新 Scholar Navis 后重试）`
      : rawErr;
    showBannerNotice(msg('err_open_local_failed', { err: errMsg }), 5500);
    return;
  }
  const label = displayName || relativePath || (scope === 'scratch' ? 'scratch/' : 'outputs/');
  showBannerNotice(msg('notice_opened_local', { name: label }), 3000);
}

async function applyImportSuccess(res, bgPayload = {}) {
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
  const targetPath = res.file?.relative_path || res.file?.filename || '';
  if (bgPayload.kind === 'table_all_pages' && Number(res.pagesCaptured || 0) > 1) {
    showBannerNotice(
      msg('data_imported_pages_notice', {
        pages: res.pagesCaptured,
        rows: res.dataRowCount || res.file?.line_count || 0,
        path: targetPath,
      }),
      5000
    );
  } else if (bgPayload.mode === 'append') {
    showBannerNotice(msg('data_appended_notice', { path: targetPath }), 4000);
  } else {
    showBannerNotice(msg('data_imported_notice', { path: targetPath }), 4000);
  }
}

async function runWorkspaceImport(btnEl, bgPayload) {
  if (!isScholarBackend()) {
    showBannerNotice(msg('data_backend_required'), 3500);
    return;
  }
  const origNodes = btnEl ? Array.from(btnEl.childNodes).map((n) => n.cloneNode(true)) : null;
  if (btnEl) {
    btnEl.disabled = true;
    btnEl.textContent =
      bgPayload.kind === 'table_all_pages' ? msg('btn_importing_pages') : msg('btn_importing');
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
    await applyImportSuccess(res, bgPayload);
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

  const activeTab = state.dataDrawerTab === 'workspace' ? 'workspace' : 'page';
  let matchedTotal = 0;

  const makeSectionHeaderWithFolder = (iconName, label, scopeName) => {
    const head = document.createElement('div');
    head.className = 'data-section-head';
    head.appendChild(createSectionTitle(iconName, label));
    if (scholarOn && state.scholarConnected && state.selectedScholarTabId) {
      const openDirBtn = document.createElement('button');
      openDirBtn.type = 'button';
      openDirBtn.className = 'text-btn';
      openDirBtn.textContent = msg('btn_open_folder');
      openDirBtn.addEventListener('click', () =>
        openLocalWorkspaceTarget({
          scope: scopeName,
          relativePath: '',
          displayName: scopeName === 'output' ? 'outputs/' : 'scratch/',
        })
      );
      head.appendChild(openDirBtn);
    }
    return head;
  };

  const scratchAll = getMergedScratchFiles();
  const existingScratchPaths = new Set(
    scratchAll.map((f) => String(f.relative_path || f.filename || '').trim())
  );

  // =========================================================================
  // Tab A: Workspace Files (outputs/ & scratch/)
  // =========================================================================
  if (activeTab === 'workspace') {
    const outputFiles = (state.workspaceOutputFiles || []).filter((f) =>
      matchesFilter(f.relative_path, f.filename, f.format)
    );
    if (scholarOn && outputFiles.length > 0) {
      matchedTotal += outputFiles.length;
      const outSec = document.createElement('div');
      outSec.className = 'data-section';
      outSec.appendChild(
        makeSectionHeaderWithFolder('bar-chart', msg('data_sec_outputs', { n: outputFiles.length }), 'output')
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
        if (state.scholarConnected && state.selectedScholarTabId) {
          const openBtn = document.createElement('button');
          openBtn.className = 'mini-btn';
          openBtn.textContent = msg('btn_open_local');
          openBtn.addEventListener('click', () =>
            openLocalWorkspaceTarget({
              scope: 'output',
              relativePath: file.relative_path || file.filename || '',
              fileUri: file.file_uri || '',
              displayName: file.relative_path || file.filename || '',
            })
          );
          actions.appendChild(openBtn);
        }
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

    const scratchFiles = scratchAll.filter((f) =>
      matchesFilter(f.relative_path, f.filename, f.format, f.source_url)
    );
    if (scholarOn && (!q || scratchFiles.length > 0)) {
      matchedTotal += scratchFiles.length;
      const wsSec = document.createElement('div');
      wsSec.className = 'data-section';
      wsSec.appendChild(
        makeSectionHeaderWithFolder('database', msg('data_sec_workspace', { n: scratchFiles.length }), 'scratch')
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

    // Active synchronized external read-only grants for this conversation
    const activeGrants = (state.externalReadGrants || []).filter((g) => {
      if (state.selectedScholarTabId && g.conversation_id && g.conversation_id !== state.selectedScholarTabId) {
        return false;
      }
      return matchesFilter(g.path, g.name, g.scope);
    });
    if (scholarOn && activeGrants.length > 0) {
      matchedTotal += activeGrants.length;
      const grantSec = document.createElement('div');
      grantSec.className = 'data-section';
      grantSec.appendChild(
        createSectionTitle('code', msg('data_sec_ext_grants', { n: activeGrants.length }))
      );
      for (const g of activeGrants) {
        const row = document.createElement('div');
        row.className = 'data-item';

        const info = document.createElement('div');
        info.className = 'data-item-info';
        const title = document.createElement('div');
        title.className = 'data-item-title';
        title.textContent = g.path || g.name || '';
        const meta = document.createElement('div');
        meta.className = 'data-item-meta';
        meta.textContent =
          g.scope === 'session_dir' ? msg('ext_grant_scope_dir') : msg('ext_grant_scope_file');
        info.appendChild(title);
        info.appendChild(meta);

        const actions = document.createElement('div');
        actions.className = 'data-item-actions';
        const revBtn = document.createElement('button');
        revBtn.className = 'mini-btn';
        revBtn.textContent = msg('btn_revoke_grant');
        revBtn.addEventListener('click', () => handleRevokeExternalReadGrant(g));
        actions.appendChild(revBtn);

        row.appendChild(info);
        row.appendChild(actions);
        grantSec.appendChild(row);
      }
      els.dataDrawerBody.appendChild(grantSec);
    }

    if (q && matchedTotal === 0) {
      const emptyFiltered = document.createElement('div');
      emptyFiltered.className = 'data-empty';
      emptyFiltered.textContent = msg('data_empty_filtered');
      els.dataDrawerBody.appendChild(emptyFiltered);
    }
    return;
  }

  // =========================================================================
  // Tab B: Page Resources (Downloads, Tables & Sequences, Accessions)
  // =========================================================================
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
      const pager = tbl.pagination || {};
      if (pager.hasPagination && pager.totalPages) {
        meta.textContent = msg('data_table_pages_meta', {
          rows: tbl.rowCount || 0,
          cols: tbl.colCount || 0,
          cur: pager.currentPage || 1,
          total: pager.totalPages,
        });
      } else if (pager.hasPagination) {
        meta.textContent = msg('data_table_paginated_meta', {
          rows: tbl.rowCount || 0,
          cols: tbl.colCount || 0,
        });
      } else {
        meta.textContent = msg('data_table_meta', { rows: tbl.rowCount || 0, cols: tbl.colCount || 0 });
      }
      info.appendChild(title);
      info.appendChild(meta);

      const defaultCsvName = `page_table_${(tbl.index ?? 0) + 1}.csv`;
      const alreadyExists =
        existingScratchPaths.has(`inputs/${defaultCsvName}`) ||
        existingScratchPaths.has(defaultCsvName);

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

      if (pager.hasPagination) {
        const allPagesBtn = document.createElement('button');
        allPagesBtn.className = 'mini-btn mini-btn-teal';
        allPagesBtn.textContent = msg('btn_import_all_pages');
        allPagesBtn.disabled = !scholarOn;
        allPagesBtn.addEventListener('click', () => {
          runWorkspaceImport(allPagesBtn, {
            type: 'NAVIS_EXTRACT_AND_IMPORT',
            kind: 'table_all_pages',
            selector: tbl.selector,
            index: tbl.index,
            frameId: tbl.frameId ?? 0,
            filename: `page_table_${(tbl.index ?? 0) + 1}_all.csv`,
          });
        });
        actions.appendChild(allPagesBtn);
      }

      if (alreadyExists) {
        const appendBtn = document.createElement('button');
        appendBtn.className = 'mini-btn';
        appendBtn.textContent = msg('btn_append_page');
        appendBtn.disabled = !scholarOn;
        appendBtn.addEventListener('click', () => {
          runWorkspaceImport(appendBtn, {
            type: 'NAVIS_EXTRACT_AND_IMPORT',
            kind: 'table',
            mode: 'append',
            selector: tbl.selector,
            index: tbl.index,
            frameId: tbl.frameId ?? 0,
            filename: defaultCsvName,
          });
        });
        actions.appendChild(appendBtn);
      }

      const impBtn = document.createElement('button');
      impBtn.className = 'mini-btn mini-btn-primary';
      impBtn.textContent = msg('btn_import_workspace');
      impBtn.disabled = !scholarOn;
      impBtn.addEventListener('click', () => {
        runWorkspaceImport(impBtn, {
          type: 'NAVIS_EXTRACT_AND_IMPORT',
          kind: 'table',
          mode: 'overwrite',
          selector: tbl.selector,
          index: tbl.index,
          frameId: tbl.frameId ?? 0,
          filename: defaultCsvName,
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

function getActivePendingExternalReadItem() {
  const list = Array.isArray(state.pendingExternalRead) ? state.pendingExternalRead : [];
  if (list.length === 0) return null;
  if (state.selectedScholarTabId) {
    const matched = list.find((it) => it.conversation_id === state.selectedScholarTabId);
    if (matched) return matched;
  }
  return list[0];
}

function renderExternalReadBanner() {
  if (!els.externalReadBanner) return;
  const list = Array.isArray(state.pendingExternalRead) ? state.pendingExternalRead : [];
  const item = getActivePendingExternalReadItem();
  if (!item || !isScholarBackend()) {
    els.externalReadBanner.classList.add('hidden');
    return;
  }
  els.externalReadBanner.classList.remove('hidden');
  if (els.extReadBadge) {
    els.extReadBadge.textContent = msg('ext_read_badge', { n: list.length });
  }
  if (els.extReadPath) {
    els.extReadPath.textContent = item.path || item.name || '-';
  }
  const isDir = String(item.target_type || '').toLowerCase() === 'directory';
  const metaParts = [isDir ? msg('ext_read_meta_dir') : msg('ext_read_meta_file')];
  if (!isDir && Number(item.size_bytes || 0) > 0) {
    metaParts.push(formatBytesHuman(item.size_bytes));
  }
  if (els.extReadMeta) {
    els.extReadMeta.textContent = metaParts.join(' · ');
  }
  if (els.extReadReason) {
    const r = String(item.reason || '').trim();
    els.extReadReason.textContent = r ? msg('ext_read_reason', { reason: r }) : '';
    els.extReadReason.classList.toggle('hidden', !r);
  }
  if (els.btnExtReadFile) {
    els.btnExtReadFile.classList.toggle('hidden', isDir);
    els.btnExtReadFile.disabled = state.respondingExternalRead;
  }
  if (els.btnExtReadOnce) {
    els.btnExtReadOnce.disabled = state.respondingExternalRead;
  }
  if (els.btnExtReadDir) {
    els.btnExtReadDir.disabled = state.respondingExternalRead;
  }
  if (els.btnExtReadDeny) {
    els.btnExtReadDeny.disabled = state.respondingExternalRead;
  }
}

async function pollPendingExternalRead() {
  if (!state.privacyAccepted || !isScholarBackend()) {
    if (state.pendingExternalRead.length > 0 || state.externalReadGrants.length > 0) {
      state.pendingExternalRead = [];
      state.externalReadGrants = [];
      renderExternalReadBanner();
    }
    return;
  }
  try {
    const res = await sendBg({
      type: 'NAVIS_EXT_READ_PENDING',
      settings: state.settings,
      tabId: null,
    });
    if (res?.ok) {
      if (Array.isArray(res.pending)) {
        state.pendingExternalRead = res.pending;
        renderExternalReadBanner();
      }
      if (Array.isArray(res.grants)) {
        const nextVer = Number(res.grants_version ?? -1);
        const changed = nextVer !== state.externalReadGrantsVersion;
        state.externalReadGrants = res.grants;
        state.externalReadGrantsVersion = nextVer;
        if (changed && els.dataDrawer && !els.dataDrawer.classList.contains('hidden')) {
          renderDataDrawer();
        }
      }
    }
  } catch {
    // quiet on offline polling
  }
}

async function handleRespondExternalRead(approved, scope) {
  const item = getActivePendingExternalReadItem();
  if (!item || state.respondingExternalRead) return;
  state.respondingExternalRead = true;
  renderExternalReadBanner();
  try {
    const res = await sendBg({
      type: 'NAVIS_EXT_READ_RESPOND',
      settings: state.settings,
      tabId: item.conversation_id,
      requestId: item.request_id,
      approved: Boolean(approved),
      scope: approved ? scope : 'denied',
    });
    if (!res?.ok) {
      showFriendlyActionError('err_ext_read_failed', res?.error || 'unknown error');
      return;
    }
    const label = item.name || item.path || item.request_id;
    showBannerNotice(
      approved
        ? msg('ext_read_approved_notice', { name: label })
        : msg('ext_read_denied_notice', { name: label }),
      4000
    );
    await pollPendingExternalRead();
  } catch (err) {
    showFriendlyActionError('err_ext_read_failed', err?.message || String(err));
  } finally {
    state.respondingExternalRead = false;
    renderExternalReadBanner();
  }
}

async function handleRevokeExternalReadGrant(grant) {
  if (!grant || !isScholarBackend()) return;
  const tabId = grant.conversation_id || state.selectedScholarTabId;
  if (!tabId) return;
  try {
    const res = await sendBg({
      type: 'NAVIS_EXT_READ_REVOKE',
      settings: state.settings,
      tabId,
      grantId: grant.grant_id || null,
    });
    if (res?.ok) {
      showBannerNotice(msg('ext_grant_revoked_notice'), 3500);
      await pollPendingExternalRead();
      renderDataDrawer();
    }
  } catch {
    // ignore
  }
}

async function pollPendingFulltext() {
  if (!state.privacyAccepted || !isScholarBackend()) {
    if (state.pendingFulltext.length > 0) {
      state.pendingFulltext = [];
      renderFulltextBanner();
    }
    if (state.pendingExternalRead.length > 0) {
      state.pendingExternalRead = [];
      renderExternalReadBanner();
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
  await pollPendingExternalRead();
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
  const binding = getCurrentBinding();
  if (isConversationBlocked(binding)) {
    state.snapshot = null;
    state.lastResolvedTabMeta = null;
    updateStatusChips();
    renderTabModeUi();
    return;
  }
  const res = await sendBg({ type: 'NAVIS_GET_SNAPSHOT' });
  if (res?.tabClosed && binding.locked && binding.mode === TAB_MODE_PINNED) {
    const closedBinding = {
      ...binding,
      boundTabId: null,
      boundTabClosed: true,
      updatedAt: Date.now(),
    };
    await saveCurrentBinding(closedBinding);
    state.snapshot = null;
    state.lastResolvedTabMeta = null;
    updateStatusChips();
    renderTabModeUi();
    return;
  }
  if (res?.tabId != null) {
    state.lastResolvedTabMeta = {
      id: res.tabId,
      url: res.tabUrl || res.snapshot?.topUrl || '',
      title: res.tabTitle || res.snapshot?.topTitle || '',
      windowId: res.tabWindowId ?? state.currentWindowId,
      active: Boolean(res.tabActive),
    };
    if (res.tabActive && (res.tabWindowId == null || res.tabWindowId === state.currentWindowId)) {
      state.activeBrowserTabId = res.tabId;
    }
  }
  if (res.ok) {
    state.snapshot = res.snapshot;
    state.siteIndex = res.siteIndex || null;
    state.guideState = res.guideState || null;
    if (binding.locked && binding.mode === TAB_MODE_PINNED && state.lastResolvedTabMeta) {
      const { binding: nextB, changed } = handleTabUpdatedForBinding(
        binding,
        state.lastResolvedTabMeta,
        state.currentWindowId
      );
      if (changed) {
        await saveCurrentBinding(nextB);
      }
    }
  } else {
    state.snapshot = null;
  }
  updateStatusChips();
  renderTabModeUi();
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
    tabMode: normalizeTabMode(els.cfgTabMode?.value || state.settings?.tabMode || DEFAULT_TAB_MODE),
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
  if (els.cfgTabMode) {
    els.cfgTabMode.value = normalizeTabMode(cfg.tabMode || DEFAULT_TAB_MODE);
  }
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
  try {
    const win = await chrome.windows.getCurrent();
    state.currentWindowId = win?.id ?? null;
  } catch {
    state.currentWindowId = null;
  }
  try {
    const activeTabs = await chrome.tabs.query(
      state.currentWindowId != null
        ? { active: true, windowId: state.currentWindowId }
        : { active: true, currentWindow: true }
    );
    if (activeTabs?.[0]?.id != null) {
      state.activeBrowserTabId = activeTabs[0].id;
    }
  } catch {
    // ignore
  }

  const standaloneWinKey = getStandaloneHistoryKey();
  const res = await chrome.storage.local.get([
    PRIVACY_ACCEPTED_KEY,
    LANG_KEY,
    SETTINGS_KEY,
    THEME_KEY,
    SCHOLAR_TAB_KEY,
    SCHOLAR_TAB_BY_WIN_KEY,
    CONV_BINDINGS_KEY,
    SCHOLAR_LIT_TOOLS_KEY,
    SCHOLAR_OTHER_TOOLS_KEY,
    STANDALONE_HISTORY_KEY,
    COMPOSER_HEIGHT_KEY,
    standaloneWinKey,
  ]);

  state.privacyAccepted = res[PRIVACY_ACCEPTED_KEY] === true;
  state.langPref = normalizeLanguagePref(res[LANG_KEY] || 'auto');
  state.resolvedLang = resolveLanguage(state.langPref);

  const savedTheme = res[THEME_KEY] || 'auto';
  applyTheme(savedTheme);
  if (els.cfgTheme) {
    els.cfgTheme.value = state.theme;
  }

  state.settings = {
    ...DEFAULT_LLM_SETTINGS,
    ...(res[SETTINGS_KEY] || {}),
    tabMode: normalizeTabMode(res[SETTINGS_KEY]?.tabMode || DEFAULT_TAB_MODE),
  };
  state.convBindings =
    res[CONV_BINDINGS_KEY] && typeof res[CONV_BINDINGS_KEY] === 'object'
      ? { ...res[CONV_BINDINGS_KEY] }
      : {};

  const winTabMap = res[SCHOLAR_TAB_BY_WIN_KEY] || {};
  const winScopedTab =
    state.currentWindowId != null ? winTabMap[String(state.currentWindowId)] : null;
  state.selectedScholarTabId = winScopedTab || res[SCHOLAR_TAB_KEY] || null;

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
  applyComposerInputHeight(res[COMPOSER_HEIGHT_KEY]);

  populateSettingsForm(state.settings);
  applyStaticI18nToDom();
  updateScholarSyncUi();
  renderTabModeUi();

  const savedStandalone = Array.isArray(res[standaloneWinKey])
    ? res[standaloneWinKey]
    : Array.isArray(res[STANDALONE_HISTORY_KEY])
      ? res[STANDALONE_HISTORY_KEY]
      : null;
  if (!isScholarBackend() && Array.isArray(savedStandalone)) {
    state.history = savedStandalone;
    renderStandaloneHistory();
  }
}

// =========================================================================
// Chat Rendering & Streaming Card
// =========================================================================
function clearChatMessagesDom() {
  els.chatContainer.querySelectorAll('.msg').forEach((n) => n.remove());
  scheduleChatNavUpdate();
}

function scrollChatToBottomIfNear() {
  const c = els.chatContainer;
  const distFromBottom = c.scrollHeight - c.scrollTop - c.clientHeight;
  if (distFromBottom < 120) {
    c.scrollTop = c.scrollHeight;
  }
  scheduleChatNavUpdate();
}

let chatNavUpdateRaf = null;

function collectVisibleChatMessageMetrics() {
  const c = els.chatContainer;
  if (!c) return [];
  const containerTop = c.getBoundingClientRect().top;
  const scrollTop = c.scrollTop;
  const nodes = c.querySelectorAll(':scope > .msg');
  const metrics = [];
  for (const el of nodes) {
    if (el.classList.contains('hidden')) continue;
    const rect = el.getBoundingClientRect();
    if (rect.height <= 0) continue;
    metrics.push({
      el,
      top: rect.top - containerTop + scrollTop,
      height: rect.height,
      isUser: el.classList.contains('msg-user'),
    });
  }
  return metrics;
}

function updateChatNavOverlay() {
  chatNavUpdateRaf = null;
  const c = els.chatContainer;
  if (!c) return;
  const metrics = collectVisibleChatMessageMetrics();
  const jump = findCurrentTurnJumpTarget(metrics, c.scrollTop, c.clientHeight);
  const showBottom = shouldShowScrollBottom(c.scrollTop, c.clientHeight, c.scrollHeight);

  if (els.btnJumpTurnTop) {
    els.btnJumpTurnTop.classList.toggle('hidden', !jump.shouldShow);
    els.btnJumpTurnTop.setAttribute('aria-label', msg('btn_jump_turn_top_title'));
  }
  if (els.btnScrollBottom) {
    els.btnScrollBottom.classList.toggle('hidden', !showBottom);
    els.btnScrollBottom.setAttribute('aria-label', msg('btn_scroll_bottom_title'));
  }
}

function scheduleChatNavUpdate() {
  if (chatNavUpdateRaf !== null) return;
  chatNavUpdateRaf = requestAnimationFrame(updateChatNavOverlay);
}

function jumpToCurrentTurnQuestion() {
  const c = els.chatContainer;
  if (!c) return;
  const metrics = collectVisibleChatMessageMetrics();
  const jump = findCurrentTurnJumpTarget(metrics, c.scrollTop, c.clientHeight);
  if (jump.targetIndex < 0) return;
  c.scrollTo({
    top: computeTurnTopScrollY(jump.targetTop),
    behavior: 'smooth',
  });
}

function setupChatNavOverlay() {
  const c = els.chatContainer;
  if (!c) return;
  c.addEventListener('scroll', scheduleChatNavUpdate, { passive: true });
  els.btnJumpTurnTop?.addEventListener('click', jumpToCurrentTurnQuestion);
  els.btnScrollBottom?.addEventListener('click', () => {
    c.scrollTo({ top: c.scrollHeight, behavior: 'smooth' });
  });
  if (typeof MutationObserver === 'function') {
    const mo = new MutationObserver(scheduleChatNavUpdate);
    mo.observe(c, { childList: true, subtree: true });
  }
  if (typeof ResizeObserver === 'function') {
    const ro = new ResizeObserver(scheduleChatNavUpdate);
    ro.observe(c);
  }
  window.addEventListener('resize', scheduleChatNavUpdate);
  scheduleChatNavUpdate();
}

setupChatNavOverlay();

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
      let cleanReasoning = String(reasoning || '');
      let extraContent = '';
      if (cleanReasoning.includes('<error_panel')) {
        cleanReasoning = cleanReasoning.replace(
          /<error_panel\s+data=["'][^"']+["']\s*>\s*<\/error_panel>/gi,
          (match) => {
            extraContent += `\n\n${match}\n\n`;
            return '';
          }
        );
        cleanReasoning = cleanReasoning.replace(/<error_panel\b[^>]*$/gi, '');
      }
      if (cleanReasoning) {
        accReasoning += cleanReasoning;
        thinkPanel.classList.remove('hidden');
        thinkBody.textContent = accReasoning;
        thinkBody.scrollTop = thinkBody.scrollHeight;
        if (!userClickedThink && !accContent.trim()) {
          thinkPanel.open = true;
        }
        statusText.textContent = msg('stream_thinking_deep');
      }
      const mergedContent = `${content || ''}${extraContent}`;
      if (mergedContent) {
        accContent += mergedContent;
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

async function openHttpUrlByTabMode(url) {
  const cleanUrl = String(url || '').trim();
  if (!/^https?:\/\//i.test(cleanUrl)) return false;
  const binding = getCurrentBinding();
  const strategy = resolveHttpOpenStrategy(binding, {
    windowId: state.currentWindowId,
    activeTabId: state.activeBrowserTabId,
  });
  const res = await sendBg({
    type: 'NAVIS_OPEN_URL',
    url: cleanUrl,
    openMode: strategy.mode,
    targetTabId: strategy.tabId,
    boundTabUrl: binding?.boundTabUrl || '',
    windowId: strategy.windowId,
  });
  if (res?.ok && strategy.mode === TAB_MODE_PINNED && res.tab?.id != null) {
    const cur = getCurrentBinding();
    if (cur.mode === TAB_MODE_PINNED) {
      const next = {
        ...cur,
        boundTabId: Number(res.tab.id),
        boundTabUrl: String(res.tab.url || cleanUrl),
        boundTabTitle: String(res.tab.title || cur.boundTabTitle || ''),
        boundTabClosed: false,
        windowId: res.tab.windowId ?? cur.windowId ?? state.currentWindowId,
        updatedAt: Date.now(),
      };
      await saveCurrentBinding(next);
      renderTabModeUi();
    }
  }
  return Boolean(res?.ok);
}

function appendCitedSourcesSection(card, citedSources) {
  if (!Array.isArray(citedSources) || citedSources.length === 0) return;
  const sec = document.createElement('div');
  sec.className = 'card-section';
  sec.appendChild(createSectionTitle('book', msg('card_cited_sources', { n: citedSources.length })));

  const row = document.createElement('div');
  row.className = 'cited-sources-row';
  for (const [idx, src] of citedSources.slice(0, 12).entries()) {
    const raw = String(src || '');
    const urlMatch = /https?:\/\/[^\s<>"')\]）]+/i.exec(raw);
    const doiMatch = !urlMatch ? /\b10\.\d{4,9}\/[-._;()/:A-Za-z0-9]+/i.exec(raw) : null;
    const href = urlMatch
      ? urlMatch[0].replace(/[.,;:!?]+$/, '')
      : doiMatch
        ? `https://doi.org/${doiMatch[0].replace(/[.,;:!?]+$/, '')}`
        : '';
    if (href) {
      const chip = document.createElement('a');
      chip.className = 'cited-chip navis-http-link';
      chip.href = href;
      chip.setAttribute('data-http-url', href);
      chip.setAttribute('title', href);
      chip.target = '_blank';
      chip.rel = 'noopener noreferrer';
      chip.textContent = `[${idx + 1}] ${raw}`;
      row.appendChild(chip);
    } else {
      const chip = document.createElement('span');
      chip.className = 'cited-chip';
      chip.textContent = `[${idx + 1}] ${raw}`;
      row.appendChild(chip);
    }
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
        locBtn.addEventListener('click', async () => {
          const hlRes = await sendBg({
            type: 'NAVIS_HIGHLIGHT_SINGLE_STEP',
            step: {
              title: rec.field_label || msg('field_param_fallback'),
              field_label: rec.field_label || '',
              instruction: rec.reason || msg('field_suggest_instr', { val: displayLabel }),
              selector: rec.selector,
              frame_id: rec.frame_id ?? 0,
              value: rec.recommended_value,
              value_label: displayLabel,
              target_url: rec.target_url || plan?.recommended_tool?.url || '',
            },
            stepIndex: 0,
            totalSteps: 1,
          });
          if (hlRes?.ok && hlRes.foundTarget === false) {
            showBannerNotice(msg('notice_locate_not_found'), 3800);
          }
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
              fieldLabel: rec.field_label || '',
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
        hlBtn.addEventListener('click', async () => {
          const hlRes = await sendBg({
            type: 'NAVIS_HIGHLIGHT_SINGLE_STEP',
            step,
            stepIndex: idx,
            totalSteps: plan.guide_steps.length,
          });
          if (hlRes?.ok && hlRes.foundTarget === false) {
            showBannerNotice(msg('notice_locate_not_found'), 3800);
          }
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
  const rawRemoteGen = Boolean(tabState?.is_generating);
  // Ignore transient stale is_generating=true right after user clicked Stop while desktop finalizes
  const isRemoteGen = rawRemoteGen && Date.now() >= (state.stopCooldownUntil || 0);
  if (state.remoteGenerating !== isRemoteGen) {
    state.remoteGenerating = isRemoteGen;
    if (!state.busy) {
      setSendButtonState(false, msg('btn_send'));
    }
  }
  const syncKey = `${tabState?.id || ''}:${tabState?.sync_version || 0}:${msgs.length}:${isRemoteGen}:${
    tabState?.web_context?.updatedAt || ''
  }:${nextImports.length}`;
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
  await hydrateBindingFromSavedTabState(res.tabState);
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
    await saveSelectedScholarTabForWindow(targetId || '');
    await verifyActivePinnedBinding();
    await refreshSnapshot();
  }

  renderScholarTabOptions();
  updateScholarSyncUi();
  renderTabModeUi();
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

  // Enforce Pinned Mode guard before appending user message or dispatching to LLM
  const activeBinding = await verifyActivePinnedBinding();
  if (isConversationBlocked(activeBinding)) {
    showBannerNotice(msg('notice_pinned_tab_closed'), 4000);
    return;
  }

  if (!overrideQuery) els.userInput.value = '';
  state.attachedImages = [];
  renderImagePreviews();
  const querySeq = ++state.activeQuerySeq;
  state.stopRequested = false;
  state.stoppingInFlight = false;
  state.busy = true;
  setSendButtonState(true, msg(isScholarBackend() ? 'btn_send_syncing' : 'btn_send_analyzing'));

  const isQueryAborted = () => state.stopRequested || querySeq !== state.activeQuerySeq;

  appendUserMessage(query || msg('quick_vision_label'));
  const streamCard = createStreamingAssistantCard(
    msg(isScholarBackend() ? 'stream_connecting_scholar' : 'stream_analyzing_page')
  );

  try {
    await refreshSnapshot();
    if (isQueryAborted()) {
      streamCard.remove();
      showBannerNotice(msg('notice_generation_stopped'), 2500);
      return;
    }

    // Re-check in case the pinned tab closed right during snapshot refresh
    if (isConversationBlocked(getCurrentBinding())) {
      streamCard.remove();
      showBannerNotice(msg('notice_pinned_tab_closed'), 4000);
      return;
    }

    const initTabMeta = state.lastResolvedTabMeta;

    if (isScholarBackend()) {
      let webContext = buildCurrentWebContext(query);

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
        await saveSelectedScholarTabForWindow(state.selectedScholarTabId);
        await refreshScholarTabs({ autoLoad: false });
      }
      if (isQueryAborted()) {
        streamCard.remove();
        showBannerNotice(msg('notice_generation_stopped'), 2500);
        return;
      }

      // Lock this Scholar conversation tab to a single mode (Pinned or Follow) on first turn
      // and persist tabBinding inside web_guide_context so saved chats / .schat archives keep it.
      let curBinding = getCurrentBinding();
      if (!curBinding.locked) {
        curBinding = lockConversationBinding(curBinding, {
          defaultMode: getDefaultTabMode(),
          windowId: state.currentWindowId,
          tab: initTabMeta,
        });
        await saveCurrentBinding(curBinding);
        renderTabModeUi();
      }
      webContext = buildCurrentWebContext(query, curBinding);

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
        state.remoteGenerating = false;
        // Wait briefly for desktop cancel_generation() to finalize bubble & sync state
        let afterState = await loadScholarTab(state.selectedScholarTabId, { forceRender: true }).catch(
          () => null
        );
        if (afterState?.is_generating) {
          await new Promise((r) => setTimeout(r, 280));
          afterState = await loadScholarTab(state.selectedScholarTabId, { forceRender: true }).catch(
            () => null
          );
        }
        await refreshScholarTabs({ autoLoad: false }).catch(() => {});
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

    const standaloneBinding = getCurrentBinding();
    if (!standaloneBinding.locked) {
      const locked = lockConversationBinding(standaloneBinding, {
        defaultMode: getDefaultTabMode(),
        windowId: state.currentWindowId,
        tab: initTabMeta,
      });
      await saveCurrentBinding(locked);
      renderTabModeUi();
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
    await chrome.storage.local.set({ [getStandaloneHistoryKey()]: state.history.slice(-40) });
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
    state.stopRequested = false;
    state.stoppingInFlight = false;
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
  await verifyActivePinnedBinding();
  await refreshSnapshot();
  if (isScholarBackend()) {
    await refreshScholarTabs({ autoLoad: true, activateInGui: false });
    await verifyActivePinnedBinding();
    await refreshSnapshot();
    await pollPendingFulltext();
  }
  renderTabModeUi();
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
  await saveSelectedScholarTabForWindow(nextId);
  await verifyActivePinnedBinding();
  await refreshSnapshot();
  updateStatusChips();
  renderTabModeUi();
  await loadScholarTab(nextId, { activateInGui: true, forceRender: true });
});

async function createNewScholarTabAndSelect() {
  if (!state.privacyAccepted) return;
  // Query the current window's active tab directly for the new conversation tab
  const snap = await sendBg({
    type: 'NAVIS_GET_SNAPSHOT',
    pinnedMode: false,
    targetTabId: null,
    windowId: state.currentWindowId,
  });
  if (snap?.ok) {
    state.snapshot = snap.snapshot;
    state.siteIndex = snap.siteIndex || null;
  }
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
  await saveSelectedScholarTabForWindow(res.tab.id);
  await saveCurrentBinding(createConversationBinding(getDefaultTabMode(), state.currentWindowId));
  await refreshSnapshot();
  renderTabModeUi();
  await refreshScholarTabs({ autoLoad: true, activateInGui: true });
  showBannerNotice(msg('notice_tab_created', { name: res.tab.name }));
}

els.btnNewScholarTab.addEventListener('click', () => createNewScholarTabAndSelect());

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
els.chipIndex?.addEventListener('click', () => toggleDrawer('index'));
els.tabDataPage?.addEventListener('click', () => setDataDrawerTab('page'));
els.tabDataWorkspace?.addEventListener('click', () => setDataDrawerTab('workspace'));
els.btnOpenOutputDir?.addEventListener('click', () =>
  openLocalWorkspaceTarget({ scope: 'output', relativePath: '', displayName: 'outputs/' })
);
els.chatContainer?.addEventListener('click', (e) => {
  const localImg = e.target?.closest?.('img.navis-local-image');
  if (localImg) {
    const fileUri = localImg.getAttribute('data-local-file-uri') || '';
    const wsPath = localImg.getAttribute('data-local-workspace-path') || '';
    const label = (localImg.getAttribute('alt') || '').trim();
    if (fileUri) {
      e.preventDefault();
      openLocalWorkspaceTarget({ fileUri, displayName: label });
      return;
    }
    if (wsPath) {
      e.preventDefault();
      const isScratch = /^(inputs|scratch)\//i.test(wsPath);
      openLocalWorkspaceTarget({
        scope: isScratch ? 'scratch' : 'output',
        relativePath: wsPath,
        displayName: label || wsPath,
      });
      return;
    }
  }
  const httpLink =
    e.target?.closest?.('a.navis-http-link') ||
    (() => {
      const anyAnchor = e.target?.closest?.('a[href]');
      if (!anyAnchor || anyAnchor.classList.contains('navis-local-file-link')) return null;
      const hrefVal = anyAnchor.getAttribute('href') || '';
      return /^https?:\/\//i.test(hrefVal) ? anyAnchor : null;
    })();
  if (httpLink) {
    // Allow Ctrl/Cmd/Shift-click or non-primary button to fall back to native browser behavior
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
    const targetUrl = httpLink.getAttribute('data-http-url') || httpLink.getAttribute('href') || '';
    if (/^https?:\/\//i.test(targetUrl)) {
      e.preventDefault();
      openHttpUrlByTabMode(targetUrl).catch(() => {});
      return;
    }
  }
  const link = e.target?.closest?.('a.navis-local-file-link');
  if (!link) return;
  e.preventDefault();
  const fileUri = link.getAttribute('data-file-uri') || '';
  const wsPath = link.getAttribute('data-workspace-path') || '';
  const label = (link.textContent || '').trim();
  if (fileUri) {
    openLocalWorkspaceTarget({ fileUri, displayName: label });
  } else if (wsPath) {
    const isScratch = /^(inputs|scratch)\//i.test(wsPath);
    openLocalWorkspaceTarget({
      scope: isScratch ? 'scratch' : 'output',
      relativePath: wsPath,
      displayName: label || wsPath,
    });
  }
});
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
  try {
    assertNotClaudeConfig(cfg);
  } catch {
    els.settingsStatus.className = 'settings-status err';
    els.settingsStatus.textContent = msg('err_claude_prohibited');
    return;
  }
  const nextTheme = els.cfgTheme?.value || state.theme || 'auto';
  const nextLang = els.cfgLanguage?.value || state.langPref || 'auto';
  applyTheme(nextTheme);
  state.settings = cfg;
  // Changing default mode only updates unlocked (unstarted) conversations;
  // every started conversation keeps its own locked mode.
  const curKey = getCurrentConvKey();
  const curBinding = getCurrentBinding();
  if (!curBinding.locked) {
    state.convBindings = {
      ...(state.convBindings || {}),
      [curKey]: applyDefaultModeToBinding(curBinding, cfg.tabMode),
    };
  }
  await chrome.storage.local.set({
    [SETTINGS_KEY]: cfg,
    [THEME_KEY]: state.theme,
    [CONV_BINDINGS_KEY]: state.convBindings || {},
  });
  await applyLanguage(nextLang, { persist: true, notifyOverlay: true });
  els.settingsStatus.className = 'settings-status ok';
  els.settingsStatus.textContent = msg('status_settings_saved');
  updateScholarSyncUi();
  renderTabModeUi();
  if (isScholarBackend()) {
    state.lastRenderedSyncKey = '';
    await refreshScholarTabs({ autoLoad: true });
  } else {
    renderStandaloneHistory();
  }
  if (!getCurrentBinding().locked) {
    await refreshSnapshot();
  }
});

els.chipTabMode?.addEventListener('click', () => handleReopenPinnedTab());
els.btnOpenBoundTab?.addEventListener('click', () => handleReopenPinnedTab());
els.btnReopenPinnedTab?.addEventListener('click', () => handleReopenPinnedTab());

els.btnPinnedNewChat?.addEventListener('click', async () => {
  if (isScholarBackend()) {
    await createNewScholarTabAndSelect();
  } else {
    els.btnClearChat?.click();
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
  await openHttpUrlByTabMode(targetUrl);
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
els.btnExtReadOnce?.addEventListener('click', () => handleRespondExternalRead(true, 'once'));
els.btnExtReadFile?.addEventListener('click', () => handleRespondExternalRead(true, 'session_file'));
els.btnExtReadDir?.addEventListener('click', () => handleRespondExternalRead(true, 'session_dir'));
els.btnExtReadDeny?.addEventListener('click', () => handleRespondExternalRead(false, 'denied'));
els.btnStopGeneration?.addEventListener('click', () => abortActiveStream());
els.btnCaptureScreen?.addEventListener('click', () => captureVisibleTabImage());
els.btnUploadImage?.addEventListener('click', () => els.imageFileInput?.click());
async function attachImageBlobs(files, { announcePaste = false } = {}) {
  const imageFiles = Array.from(files || []).filter((f) => f && String(f.type || '').startsWith('image/'));
  if (imageFiles.length === 0) return 0;

  let added = 0;
  for (let i = 0; i < imageFiles.length; i++) {
    const file = imageFiles[i];
    const dataUrl = await new Promise((resolve) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ''));
      reader.onerror = () => resolve('');
      reader.readAsDataURL(file);
    });
    if (!dataUrl) continue;
    const ext = (String(file.type || '').split('/')[1] || 'png').replace(/[^a-z0-9]/gi, '') || 'png';
    const name = file.name && String(file.name).trim()
      ? String(file.name).trim()
      : `pasted-image-${Date.now()}-${i + 1}.${ext}`;
    if (state.attachedImages.length >= 6) state.attachedImages.shift();
    state.attachedImages.push({ name, dataUrl });
    added += 1;
  }

  if (added > 0) {
    renderImagePreviews();
    if (announcePaste) {
      showBannerNotice(msg('notice_image_pasted', { n: added }), 2400);
    }
  }
  return added;
}

function extractClipboardImageFiles(clipboardData) {
  if (!clipboardData) return [];
  const out = [];
  const seen = new Set();
  const pushFile = (f) => {
    if (!f || !String(f.type || '').startsWith('image/')) return;
    const key = `${f.name || ''}:${f.size || 0}:${f.type || ''}:${f.lastModified || 0}`;
    if (seen.has(key)) return;
    seen.add(key);
    out.push(f);
  };
  for (const item of Array.from(clipboardData.items || [])) {
    if (item && item.kind === 'file' && String(item.type || '').startsWith('image/')) {
      const file = item.getAsFile?.();
      if (file) pushFile(file);
    }
  }
  for (const file of Array.from(clipboardData.files || [])) {
    pushFile(file);
  }
  return out;
}

els.imageFileInput?.addEventListener('change', async (e) => {
  await attachImageBlobs(e.target?.files || []);
  if (els.imageFileInput) els.imageFileInput.value = '';
});

async function handleChatImagePaste(e) {
  if (!state.privacyAccepted || state.currentView !== 'chat') return;
  if (els.userInput?.disabled) return;
  const cd = e.clipboardData;
  if (!cd) return;
  const imageFiles = extractClipboardImageFiles(cd);
  if (imageFiles.length === 0) return;

  // Match desktop behavior: if clipboard has pure image (no plain text), prevent raw paste noise;
  // if plain text is also present (e.g. rich copy), let text paste naturally while attaching image files.
  const plainText = String(cd.getData?.('text/plain') || '');
  if (!plainText) {
    e.preventDefault();
  }
  await attachImageBlobs(imageFiles, { announcePaste: true });
}

els.userInput?.addEventListener('paste', (e) => {
  handleChatImagePaste(e).catch(() => {});
});

document.addEventListener('paste', (e) => {
  if (e.target === els.userInput) return;
  const tag = String(e.target?.tagName || '').toLowerCase();
  if (tag === 'input' || tag === 'textarea' || e.target?.isContentEditable) return;
  handleChatImagePaste(e).catch(() => {});
});
function clampComposerInputHeight(heightPx) {
  const viewportH = window.innerHeight || 600;
  const maxH = Math.min(
    COMPOSER_MAX_HEIGHT_ABS,
    Math.max(140, Math.floor(viewportH * COMPOSER_MAX_HEIGHT_RATIO)),
  );
  return Math.max(COMPOSER_MIN_HEIGHT, Math.min(Math.round(heightPx), maxH));
}

function applyComposerInputHeight(heightPx) {
  if (!els.userInput) return null;
  const num = Number(heightPx);
  if (Number.isFinite(num) && num > 0) {
    const clamped = clampComposerInputHeight(num);
    els.userInput.style.height = `${clamped}px`;
    state.composerInputHeight = clamped;
    return clamped;
  }
  els.userInput.style.height = '';
  state.composerInputHeight = null;
  return null;
}

function setupComposerResizeHandle() {
  const handle = els.composerResizeHandle;
  const input = els.userInput;
  if (!handle || !input) return;

  let dragging = false;
  let activePointerId = null;
  let startY = 0;
  let startHeight = 0;

  const endDrag = (persist) => {
    if (!dragging) return;
    dragging = false;
    handle.classList.remove('dragging');
    document.body.style.cursor = '';
    if (activePointerId != null) {
      try {
        handle.releasePointerCapture(activePointerId);
      } catch {
        // ignore if capture already released
      }
      activePointerId = null;
    }
    if (persist && state.composerInputHeight != null) {
      chrome.storage.local.set({ [COMPOSER_HEIGHT_KEY]: state.composerInputHeight }).catch(() => {});
    }
  };

  handle.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    dragging = true;
    activePointerId = e.pointerId;
    startY = e.clientY;
    startHeight = input.getBoundingClientRect().height;
    handle.classList.add('dragging');
    document.body.style.cursor = 'ns-resize';
    try {
      handle.setPointerCapture(e.pointerId);
    } catch {
      // ignore
    }
  });

  handle.addEventListener('pointermove', (e) => {
    if (!dragging) return;
    const deltaY = startY - e.clientY;
    applyComposerInputHeight(startHeight + deltaY);
  });

  handle.addEventListener('pointerup', () => endDrag(true));
  handle.addEventListener('pointercancel', () => endDrag(false));

  handle.addEventListener('dblclick', (e) => {
    e.preventDefault();
    applyComposerInputHeight(null);
    chrome.storage.local.remove(COMPOSER_HEIGHT_KEY).catch(() => {});
  });

  handle.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
      e.preventDefault();
      const base = input.getBoundingClientRect().height;
      const step = e.key === 'ArrowUp' ? 16 : -16;
      const next = applyComposerInputHeight(base + step);
      if (next != null) {
        chrome.storage.local.set({ [COMPOSER_HEIGHT_KEY]: next }).catch(() => {});
      }
    } else if (e.key === 'Home' || e.key === 'Escape') {
      e.preventDefault();
      applyComposerInputHeight(null);
      chrome.storage.local.remove(COMPOSER_HEIGHT_KEY).catch(() => {});
    }
  });

  window.addEventListener('resize', () => {
    if (state.composerInputHeight != null) {
      applyComposerInputHeight(state.composerInputHeight);
    }
  });
}

setupComposerResizeHandle();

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
    await saveCurrentBinding(createConversationBinding(getDefaultTabMode(), state.currentWindowId));
    await refreshSnapshot();
    updateStatusChips();
    renderTabModeUi();
    renderDataDrawer();
    await refreshScholarTabs({ autoLoad: true });
    return;
  }

  state.history = [];
  await chrome.storage.local.remove([getStandaloneHistoryKey(), STANDALONE_HISTORY_KEY]);
  await saveCurrentBinding(createConversationBinding(getDefaultTabMode(), state.currentWindowId));
  clearChatMessagesDom();
  els.welcomeCard?.classList.remove('hidden');
  await refreshSnapshot();
  renderTabModeUi();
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
    const nextGuide = msgPayload.state;
    const binding = getCurrentBinding();
    const myTargetTabId =
      binding.locked && binding.mode === TAB_MODE_PINNED
        ? binding.boundTabId
        : state.activeBrowserTabId;
    const guideTabIds = Array.isArray(nextGuide?.tabIds) ? nextGuide.tabIds : [];
    if (
      nextGuide?.active &&
      myTargetTabId != null &&
      guideTabIds.length > 0 &&
      !guideTabIds.includes(myTargetTabId)
    ) {
      return;
    }
    state.guideState = nextGuide;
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

chrome.tabs.onActivated.addListener((activeInfo) => {
  if (!state.privacyAccepted) return;
  // Multi-window isolation: ignore tab switches in other browser windows completely.
  if (
    state.currentWindowId != null &&
    activeInfo?.windowId != null &&
    Number(activeInfo.windowId) !== Number(state.currentWindowId)
  ) {
    return;
  }
  state.activeBrowserTabId = activeInfo?.tabId ?? null;
  const binding = getCurrentBinding();
  renderTabModeUi();
  if (
    shouldRefreshOnTabActivated(binding, {
      activatedWindowId: activeInfo?.windowId,
      currentWindowId: state.currentWindowId,
    })
  ) {
    refreshSnapshot();
  }
});

chrome.tabs.onUpdated.addListener(async (tabId, changeInfo, tab) => {
  if (!state.privacyAccepted) return;
  const binding = getCurrentBinding();
  const { binding: nextB, changed, rebound } = handleTabUpdatedForBinding(
    binding,
    tab,
    state.currentWindowId
  );
  if (changed) {
    await saveCurrentBinding(nextB);
    renderTabModeUi();
    if (rebound) {
      showBannerNotice(msg('notice_pinned_tab_reopened'), 3000);
      if (changeInfo.status === 'complete') {
        refreshSnapshot();
      }
      return;
    }
  }
  if (
    changeInfo.status === 'complete' &&
    shouldRefreshOnTabUpdated(nextB, {
      tabId,
      tabWindowId: tab?.windowId,
      tabActive: Boolean(tab?.active),
      currentWindowId: state.currentWindowId,
    })
  ) {
    refreshSnapshot();
  }
});

chrome.tabs.onRemoved.addListener(async (removedTabId) => {
  if (!state.privacyAccepted) return;
  const currentKey = getCurrentConvKey();
  let anyChanged = false;
  let activeWasClosed = false;
  const nextMap = { ...(state.convBindings || {}) };
  for (const [k, raw] of Object.entries(nextMap)) {
    const normalized = normalizeBinding(raw, getDefaultTabMode(), state.currentWindowId);
    const { binding: nextB, changed } = handlePinnedTabRemoved(normalized, removedTabId);
    if (changed) {
      nextMap[k] = nextB;
      anyChanged = true;
      if (k === currentKey) {
        activeWasClosed = true;
      }
    }
  }
  if (anyChanged) {
    state.convBindings = nextMap;
    await persistConvBindings();
  }
  if (activeWasClosed) {
    state.snapshot = null;
    state.lastResolvedTabMeta = null;
    updateStatusChips();
    renderTabModeUi();
    showBannerNotice(msg('notice_pinned_tab_closed'), 4500);
  }
});

chrome.storage.onChanged.addListener((changes, areaName) => {
  if (areaName !== 'local') return;
  if (changes[SETTINGS_KEY]?.newValue) {
    state.settings = {
      ...DEFAULT_LLM_SETTINGS,
      ...changes[SETTINGS_KEY].newValue,
      tabMode: normalizeTabMode(changes[SETTINGS_KEY].newValue.tabMode || DEFAULT_TAB_MODE),
    };
    const curBinding = getCurrentBinding();
    if (!curBinding.locked) {
      state.convBindings = {
        ...(state.convBindings || {}),
        [getCurrentConvKey()]: applyDefaultModeToBinding(curBinding, state.settings.tabMode),
      };
      renderTabModeUi();
    }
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
  await verifyActivePinnedBinding();
  await refreshSnapshot();
  if (isScholarBackend()) {
    await refreshScholarTabs({ autoLoad: true, activateInGui: false });
    await verifyActivePinnedBinding();
    await refreshSnapshot();
    await pollPendingFulltext();
  }
  renderTabModeUi();
  startPollingLoop();
})();
