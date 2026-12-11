// MV3 Background Service Worker: multi-frame aggregation, universal crawl cache,
// cross-page / new-tab / iframe guide state machine, streaming port, and Scholar Navis tab sync

import { crawlSite } from '../shared/site_crawler.js';
import { mergeFrameSnapshots } from '../shared/form_analyzer.js';
import {
  advanceStep,
  createInitialGuideState,
  getCurrentStep,
  jumpToStep,
  prevStep,
  reconcileNavigation,
  resolveStepFrameId,
  startGuide,
  stopGuide,
} from '../shared/guide_state_machine.js';
import {
  activateScholarTab,
  clearScholarTab,
  createScholarTab,
  fetchScholarTabState,
  fetchScholarTabs,
  requestChatCompletion,
  requestChatCompletionStream,
  saveScholarWebContext,
  sendScholarTabMessage,
  sendScholarTabMessageStream,
  testBackendConnection,
} from '../shared/llm_client.js';

const SITE_INDEX_TTL_MS = 24 * 60 * 60 * 1000;
const GUIDE_STATE_KEY = 'navis_active_guide_state';
const SETTINGS_KEY = 'navis_llm_settings';

chrome.sidePanel
  .setPanelBehavior({ openPanelOnActionClick: true })
  .catch(() => {});

async function getActiveTab() {
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  return tab || null;
}

async function getSavedSettings(overrideSettings = null) {
  if (overrideSettings) return overrideSettings;
  const stored = await chrome.storage.local.get(SETTINGS_KEY);
  return stored[SETTINGS_KEY] || {};
}

async function ensureContentScripts(tabId) {
  try {
    const ping = await chrome.tabs.sendMessage(tabId, { type: 'NAVIS_PING' }, { frameId: 0 });
    if (ping?.ok) return true;
  } catch {
    // Inject scripts dynamically if tab existed before extension reload
  }
  try {
    await chrome.scripting.executeScript({
      target: { tabId, allFrames: true },
      files: ['content/dom_inspector.js', 'content/overlay.js'],
    });
    return true;
  } catch {
    return false;
  }
}

async function getAllFramesSafe(tabId) {
  try {
    const frames = await chrome.webNavigation.getAllFrames({ tabId });
    if (Array.isArray(frames) && frames.length > 0) {
      return frames.filter((f) => !f.errorOccurred && /^https?:/i.test(f.url || ''));
    }
  } catch {
    // fallback
  }
  return [{ frameId: 0, url: '' }];
}

async function collectMultiFrameSnapshot(tabId) {
  await ensureContentScripts(tabId);
  const frames = await getAllFramesSafe(tabId);

  const frameSnapshots = await Promise.all(
    frames.map(async (f) => {
      try {
        const res = await chrome.tabs.sendMessage(
          tabId,
          { type: 'NAVIS_INSPECT_DOM' },
          { frameId: f.frameId }
        );
        if (res?.ok && res.snapshot) {
          return {
            ...res.snapshot,
            frameId: f.frameId,
            isTopFrame: f.frameId === 0,
          };
        }
      } catch {
        // Cross-origin or sandboxed frame without permission
      }
      return null;
    })
  );

  const valid = frameSnapshots.filter(Boolean);
  const merged = mergeFrameSnapshots(valid);
  const allSeedLinks = [];
  const allSeedMenus = [];
  for (const f of valid) {
    for (const m of f.menus || []) allSeedMenus.push(m);
    for (const s of f.seedLinks || []) allSeedLinks.push(s);
  }
  return {
    snapshot: merged,
    seedMenuItems: allSeedMenus,
    seedLinks: allSeedLinks,
  };
}

async function getGuideState() {
  const res = await chrome.storage.session.get(GUIDE_STATE_KEY);
  return res[GUIDE_STATE_KEY] || createInitialGuideState();
}

async function saveGuideState(state) {
  await chrome.storage.session.set({ [GUIDE_STATE_KEY]: state });
  chrome.runtime.sendMessage({ type: 'NAVIS_GUIDE_STATE_UPDATED', state }).catch(() => {});
}

async function clearTabHighlights(tabId) {
  const frames = await getAllFramesSafe(tabId);
  await Promise.all(
    frames.map((f) =>
      chrome.tabs
        .sendMessage(tabId, { type: 'NAVIS_CLEAR_HIGHLIGHT' }, { frameId: f.frameId })
        .catch(() => {})
    )
  );
}

async function broadcastLanguageToActiveTab(language) {
  const tab = await getActiveTab();
  if (!tab?.id || !/^https?:/i.test(tab.url || '')) return;
  const frames = await getAllFramesSafe(tab.id);
  await Promise.all(
    frames.map((f) =>
      chrome.tabs
        .sendMessage(tab.id, { type: 'NAVIS_SET_LANGUAGE', language }, { frameId: f.frameId })
        .catch(() => {})
    )
  );
}

async function highlightCurrentStepOnTab(tabId, state) {
  if (!tabId) return { ok: false };
  await clearTabHighlights(tabId);
  if (!state?.active) return { ok: true };

  const step = getCurrentStep(state);
  if (!step) return { ok: false };

  await ensureContentScripts(tabId);
  const frames = await getAllFramesSafe(tabId);
  const targetFrameId = resolveStepFrameId(step, frames);

  try {
    return await chrome.tabs.sendMessage(
      tabId,
      {
        type: 'NAVIS_HIGHLIGHT_STEP',
        step,
        stepIndex: state.currentIndex || 0,
        totalSteps: state.steps.length,
      },
      { frameId: targetFrameId }
    );
  } catch {
    return await chrome.tabs
      .sendMessage(
        tabId,
        {
          type: 'NAVIS_HIGHLIGHT_STEP',
          step,
          stepIndex: state.currentIndex || 0,
          totalSteps: state.steps.length,
        },
        { frameId: 0 }
      )
      .catch(() => ({ ok: false }));
  }
}

async function getCachedSiteIndex(origin) {
  const key = `site_index:${origin}`;
  const stored = await chrome.storage.local.get(key);
  const entry = stored[key];
  if (!entry) return null;
  const expired = Date.now() - (entry.crawledAt || 0) > SITE_INDEX_TTL_MS;
  return { ...entry, expired };
}

async function crawlAndCacheSite(tabId, url) {
  const { snapshot, seedMenuItems, seedLinks } = await collectMultiFrameSnapshot(tabId);
  const targetUrl = url || snapshot.topUrl;
  if (!targetUrl || !/^https?:/i.test(targetUrl)) {
    throw new Error('当前页面不是 HTTP/HTTPS 网页，无法建立站点索引');
  }

  const index = await crawlSite(targetUrl, {
    seedMenuItems,
    seedLinks,
    maxPages: 24,
    maxDepth: 2,
    concurrency: 4,
    onProgress: (progress) => {
      chrome.runtime.sendMessage({ type: 'NAVIS_CRAWL_PROGRESS', progress }).catch(() => {});
    },
  });

  await chrome.storage.local.set({ [`site_index:${index.origin}`]: index });
  return { index, snapshot };
}

// Track new tabs spawned by tracked tabs (e.g. target="_blank" links)
chrome.tabs.onCreated.addListener(async (tab) => {
  if (tab.openerTabId == null) return;
  const state = await getGuideState();
  if (!state?.active) return;
  const tracked = new Set(state.tabIds || []);
  if (!tracked.has(tab.openerTabId)) return;
  tracked.add(tab.id);
  await saveGuideState({ ...state, tabIds: Array.from(tracked), updatedAt: Date.now() });
});

// Track cross-page navigation & frame loads to keep multi-step guide alive
chrome.tabs.onUpdated.addListener(async (tabId, changeInfo, tab) => {
  if (changeInfo.status !== 'complete' || !tab.url || !/^https?:/i.test(tab.url)) return;
  const state = await getGuideState();
  if (!state?.active) return;

  const frames = await getAllFramesSafe(tabId);
  const res = reconcileNavigation(state, {
    tabId,
    url: tab.url,
    openerTabId: tab.openerTabId ?? null,
    availableFrames: frames,
  });

  if (!res.tracked) return;
  await saveGuideState(res.state);
  setTimeout(() => {
    highlightCurrentStepOnTab(tabId, res.state).catch(() => {});
  }, 350);
});

// Persistent Port bridge for real-time streaming (keeps MV3 worker alive during SSE)
chrome.runtime.onConnect.addListener((port) => {
  if (port.name !== 'navis_stream') return;
  let disconnected = false;
  port.onDisconnect.addListener(() => {
    disconnected = true;
  });

  const safePost = (payload) => {
    if (disconnected) return;
    try {
      port.postMessage(payload);
    } catch {
      disconnected = true;
    }
  };

  port.onMessage.addListener(async (msg) => {
    if (!msg || typeof msg !== 'object') return;
    try {
      if (msg.type === 'NAVIS_LLM_CHAT_STREAM') {
        const settings = await getSavedSettings(msg.settings);
        const content = await requestChatCompletionStream(
          settings,
          msg.messages,
          msg.options || {},
          (chunk) => {
            if (chunk.type === 'status') {
              safePost({ type: 'status', phase: chunk.phase, detail: chunk.detail });
            } else if (chunk.type === 'delta') {
              safePost({
                type: 'chunk',
                reasoning: chunk.reasoning || '',
                content: chunk.content || '',
              });
            }
          }
        );
        safePost({ type: 'done', content });
        return;
      }

      if (msg.type === 'NAVIS_SCHOLAR_SEND_IN_TAB_STREAM') {
        const settings = await getSavedSettings(msg.settings);
        const result = await sendScholarTabMessageStream(
          settings,
          msg.tabId,
          {
            prompt: msg.prompt,
            displayText: msg.displayText,
            webContext: msg.webContext || null,
            useAcademicAgent: msg.useAcademicAgent,
            useLiteratureTools: msg.useLiteratureTools,
            useOtherTools: msg.useOtherTools,
            useExternalTools: Boolean(msg.useExternalTools),
            language: msg.language,
          },
          (chunk) => {
            if (chunk.type === 'status') {
              safePost({ type: 'status', phase: chunk.phase, detail: chunk.detail });
            } else if (chunk.type === 'clear_status') {
              safePost({ type: 'clear_status' });
            } else if (chunk.type === 'delta') {
              safePost({
                type: 'chunk',
                reasoning: chunk.reasoning || '',
                content: chunk.content || '',
              });
            }
          }
        );
        safePost({ type: 'done', result });
        return;
      }

      safePost({ type: 'error', error: `Unknown stream message type: ${msg.type}` });
    } catch (err) {
      safePost({ type: 'error', error: err?.message || String(err) });
    }
  });
});

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (!msg || typeof msg !== 'object') return false;

  (async () => {
    switch (msg.type) {
      case 'NAVIS_GET_SNAPSHOT': {
        const tab = await getActiveTab();
        if (!tab?.id || !/^https?:/i.test(tab.url || '')) {
          sendResponse({ ok: false, error: '请切换到常规网页标签页（http/https）' });
          return;
        }
        const { snapshot } = await collectMultiFrameSnapshot(tab.id);
        const origin = new URL(tab.url).origin;
        const cachedIndex = await getCachedSiteIndex(origin);
        const guideState = await getGuideState();
        sendResponse({ ok: true, tabId: tab.id, snapshot, siteIndex: cachedIndex, guideState });
        return;
      }

      case 'NAVIS_CRAWL_SITE': {
        const tab = await getActiveTab();
        if (!tab?.id || !/^https?:/i.test(tab.url || '')) {
          sendResponse({ ok: false, error: '当前标签页不支持站点扫描' });
          return;
        }
        const { index, snapshot } = await crawlAndCacheSite(tab.id, tab.url);
        sendResponse({ ok: true, siteIndex: index, snapshot });
        return;
      }

      case 'NAVIS_START_GUIDE': {
        const tab = await getActiveTab();
        if (!tab?.id) {
          sendResponse({ ok: false, error: '未找到活动标签页' });
          return;
        }
        const nextState = startGuide(msg.plan, tab.id, tab.url || '');
        await saveGuideState(nextState);
        const hl = await highlightCurrentStepOnTab(tab.id, nextState);
        sendResponse({ ok: true, state: nextState, highlight: hl });
        return;
      }

      case 'NAVIS_GUIDE_ACTION': {
        const tab = await getActiveTab();
        let state = await getGuideState();
        if (msg.action === 'next') state = advanceStep(state);
        else if (msg.action === 'prev') state = prevStep(state);
        else if (msg.action === 'jump') state = jumpToStep(state, msg.index);
        else if (msg.action === 'stop') state = stopGuide(state);

        await saveGuideState(state);
        if (tab?.id) {
          if (state.active) await highlightCurrentStepOnTab(tab.id, state);
          else await clearTabHighlights(tab.id);
        }
        sendResponse({ ok: true, state });
        return;
      }

      case 'NAVIS_HIGHLIGHT_SINGLE_STEP': {
        const tab = await getActiveTab();
        if (!tab?.id) {
          sendResponse({ ok: false, error: '未找到活动标签页' });
          return;
        }
        await ensureContentScripts(tab.id);
        const frames = await getAllFramesSafe(tab.id);
        const targetFrameId = resolveStepFrameId(msg.step, frames);
        const res = await chrome.tabs.sendMessage(
          tab.id,
          {
            type: 'NAVIS_HIGHLIGHT_STEP',
            step: msg.step,
            stepIndex: msg.stepIndex ?? 0,
            totalSteps: msg.totalSteps ?? 1,
          },
          { frameId: targetFrameId }
        );
        sendResponse({ ok: true, highlight: res });
        return;
      }

      case 'NAVIS_NAVIGATE_AND_GUIDE': {
        const tab = await getActiveTab();
        if (!tab?.id || !msg.url) {
          sendResponse({ ok: false, error: '无效的导航目标' });
          return;
        }
        const state = await getGuideState();
        if (state?.active) {
          const tracked = new Set(state.tabIds || []);
          tracked.add(tab.id);
          await saveGuideState({ ...state, tabIds: Array.from(tracked) });
        }
        await chrome.tabs.update(tab.id, { url: msg.url });
        sendResponse({ ok: true });
        return;
      }

      case 'NAVIS_APPLY_VALUE': {
        const tab = await getActiveTab();
        if (!tab?.id) {
          sendResponse({ ok: false, error: '未找到活动标签页' });
          return;
        }
        await ensureContentScripts(tab.id);
        const res = await chrome.tabs.sendMessage(
          tab.id,
          {
            type: 'NAVIS_APPLY_VALUE',
            selector: msg.selector,
            value: msg.value,
            valueLabel: msg.valueLabel || '',
          },
          { frameId: msg.frameId ?? 0 }
        );
        sendResponse(res);
        return;
      }

      case 'NAVIS_SET_LANGUAGE': {
        await broadcastLanguageToActiveTab(msg.language);
        sendResponse({ ok: true });
        return;
      }

      case 'NAVIS_TARGET_INTERACTED': {
        chrome.runtime.sendMessage({ type: 'NAVIS_STEP_INTERACTED', selector: msg.selector }).catch(() => {});
        sendResponse({ ok: true });
        return;
      }

      case 'NAVIS_LLM_TEST': {
        const result = await testBackendConnection(msg.settings);
        sendResponse({ ok: true, result });
        return;
      }

      case 'NAVIS_LLM_CHAT': {
        const settings = await getSavedSettings(msg.settings);
        const content = await requestChatCompletion(settings, msg.messages, msg.options || {});
        sendResponse({ ok: true, content });
        return;
      }

      // ---------------------------------------------------------------
      // Scholar Navis Two-Way Tab Sync
      // ---------------------------------------------------------------
      case 'NAVIS_SCHOLAR_LIST_TABS': {
        const settings = await getSavedSettings(msg.settings);
        const data = await fetchScholarTabs(settings);
        sendResponse({ ok: true, ...data });
        return;
      }

      case 'NAVIS_SCHOLAR_CREATE_TAB': {
        const settings = await getSavedSettings(msg.settings);
        const tab = await createScholarTab(settings, {
          name: msg.name || null,
          webContext: msg.webContext || null,
        });
        sendResponse({ ok: true, tab });
        return;
      }

      case 'NAVIS_SCHOLAR_LOAD_TAB': {
        const settings = await getSavedSettings(msg.settings);
        const tabState = await fetchScholarTabState(settings, msg.tabId);
        sendResponse({ ok: true, tabState });
        return;
      }

      case 'NAVIS_SCHOLAR_ACTIVATE_TAB': {
        const settings = await getSavedSettings(msg.settings);
        const res = await activateScholarTab(settings, msg.tabId);
        sendResponse({ ok: true, ...res });
        return;
      }

      case 'NAVIS_SCHOLAR_CLEAR_TAB': {
        const settings = await getSavedSettings(msg.settings);
        const res = await clearScholarTab(settings, msg.tabId);
        sendResponse({ ok: true, ...res });
        return;
      }

      case 'NAVIS_SCHOLAR_SYNC_WEB_CONTEXT': {
        const settings = await getSavedSettings(msg.settings);
        const res = await saveScholarWebContext(settings, msg.tabId, msg.webContext || {});
        sendResponse({ ok: true, ...res });
        return;
      }

      case 'NAVIS_SCHOLAR_SEND_IN_TAB': {
        const settings = await getSavedSettings(msg.settings);
        const res = await sendScholarTabMessage(settings, msg.tabId, {
          prompt: msg.prompt,
          displayText: msg.displayText,
          webContext: msg.webContext || null,
          useAcademicAgent: msg.useAcademicAgent,
          useLiteratureTools: msg.useLiteratureTools,
          useOtherTools: msg.useOtherTools,
          useExternalTools: Boolean(msg.useExternalTools),
          language: msg.language,
        });
        sendResponse({ ok: true, result: res });
        return;
      }

      default:
        sendResponse({ ok: false, error: `Unknown message type: ${msg.type}` });
    }
  })().catch((err) => {
    sendResponse({ ok: false, error: err?.message || String(err) });
  });

  return true;
});
