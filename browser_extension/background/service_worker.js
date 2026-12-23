// MV3 Background Service Worker: multi-frame aggregation, universal crawl cache,
// cross-page / new-tab / iframe guide state machine, streaming port, and Scholar Navis tab sync

import { crawlSite } from '../shared/site_crawler.js';
import { mergeFrameSnapshots } from '../shared/form_analyzer.js';
import { urlsMatchForRebind } from '../shared/tab_binding.js';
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
  cancelScholarFulltext,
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
  cancelScholarTabGeneration,
  testBackendConnection,
} from '../shared/llm_client.js';

const SITE_INDEX_TTL_MS = 24 * 60 * 60 * 1000;
const GUIDE_STATE_KEY = 'navis_active_guide_state';
const SETTINGS_KEY = 'navis_llm_settings';
const MAX_WORKSPACE_IMPORT_BYTES = 24 * 1024 * 1024;

chrome.sidePanel
  .setPanelBehavior({ openPanelOnActionClick: true })
  .catch(() => {});

async function resolveTargetTab(msg = {}) {
  const pinnedMode = Boolean(msg?.pinnedMode);
  const hasTarget = msg?.targetTabId !== undefined && msg?.targetTabId !== null;
  if (pinnedMode || hasTarget) {
    const tid = Number(msg?.targetTabId);
    if (!Number.isInteger(tid) || tid < 0) {
      return { tab: null, closed: true };
    }
    try {
      const tab = await chrome.tabs.get(tid);
      if (tab?.id != null) return { tab, closed: false };
    } catch {
      // Pinned tab was closed
    }
    return { tab: null, closed: true };
  }
  const winId = msg?.windowId;
  if (winId !== undefined && winId !== null && Number.isInteger(Number(winId))) {
    const [tab] = await chrome.tabs.query({ active: true, windowId: Number(winId) });
    return { tab: tab || null, closed: false };
  }
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  return { tab: tab || null, closed: false };
}

async function getActiveTab(windowId = null) {
  const { tab } = await resolveTargetTab({ windowId });
  return tab;
}

function uint8ArrayToBase64(bytes) {
  let binary = '';
  const chunkSize = 0x8000;
  for (let i = 0; i < bytes.length; i += chunkSize) {
    const sub = bytes.subarray(i, i + chunkSize);
    binary += String.fromCharCode(...sub);
  }
  return btoa(binary);
}

function parseContentDispositionFilename(headerVal) {
  const raw = String(headerVal || '');
  const starMatch = /filename\*=([^;]+)/i.exec(raw);
  if (starMatch) {
    const val = starMatch[1].trim().replace(/^UTF-8''/i, '').replace(/^['"]|['"]$/g, '');
    try {
      return decodeURIComponent(val);
    } catch {
      return val;
    }
  }
  const plainMatch = /filename=([^;]+)/i.exec(raw);
  if (plainMatch) {
    return plainMatch[1].trim().replace(/^['"]|['"]$/g, '');
  }
  return '';
}

function inferDownloadFilename(urlStr, contentDisposition, fallbackName, contentType = '') {
  const cdName = parseContentDispositionFilename(contentDisposition);
  let name = String(cdName || fallbackName || '').trim();
  if (!name) {
    try {
      const u = new URL(urlStr);
      name =
        u.searchParams.get('filename') ||
        u.searchParams.get('file') ||
        decodeURIComponent(u.pathname.split('/').filter(Boolean).pop() || '') ||
        'dataset';
    } catch {
      name = 'dataset';
    }
  }
  if (!/\.[a-z0-9]{1,8}$/i.test(name)) {
    const ct = String(contentType || '').toLowerCase();
    if (ct.includes('csv')) name += '.csv';
    else if (ct.includes('tab-separated') || ct.includes('tsv')) name += '.tsv';
    else if (ct.includes('json')) name += '.json';
    else if (ct.includes('text/plain')) name += '.txt';
  }
  return name.slice(0, 180);
}

async function ensureSyncedScholarTab(settings, tabId, suggestedName = 'Web Guide', webContext = null) {
  if (tabId) {
    return { tabId, createdTab: null };
  }
  const created = await createScholarTab(settings, {
    name: suggestedName || 'Web Guide',
    webContext: webContext || null,
  });
  if (!created?.id) {
    throw new Error('无法创建 Scholar Navis 同步标签页');
  }
  return { tabId: created.id, createdTab: created };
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

async function broadcastLanguageToActiveTab(language, msg = {}) {
  const { tab } = await resolveTargetTab(msg);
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

async function highlightStepAcrossFrames(tabId, step, { stepIndex = 0, totalSteps = 1, preferredFrameId = null } = {}) {
  if (!tabId || !step) return { ok: false, foundTarget: false };
  await clearTabHighlights(tabId);
  await ensureContentScripts(tabId);
  const frames = await getAllFramesSafe(tabId);
  const resolvedPref =
    preferredFrameId != null && Number.isInteger(Number(preferredFrameId))
      ? Number(preferredFrameId)
      : resolveStepFrameId(step, frames);

  const orderedFrameIds = [];
  for (const fid of [resolvedPref, 0, ...frames.map((f) => f.frameId)]) {
    if (Number.isInteger(fid) && !orderedFrameIds.includes(fid)) {
      orderedFrameIds.push(fid);
    }
  }

  let chosenFrameId = orderedFrameIds[0] ?? 0;
  if (orderedFrameIds.length > 1) {
    for (const fid of orderedFrameIds) {
      try {
        const probe = await chrome.tabs.sendMessage(
          tabId,
          { type: 'NAVIS_PROBE_TARGET', step },
          { frameId: fid }
        );
        if (probe?.ok && probe.foundTarget) {
          chosenFrameId = fid;
          break;
        }
      } catch {
        // unreachable cross-origin frame
      }
    }
  }

  try {
    return await chrome.tabs.sendMessage(
      tabId,
      {
        type: 'NAVIS_HIGHLIGHT_STEP',
        step,
        stepIndex,
        totalSteps,
      },
      { frameId: chosenFrameId }
    );
  } catch {
    return await chrome.tabs
      .sendMessage(
        tabId,
        {
          type: 'NAVIS_HIGHLIGHT_STEP',
          step,
          stepIndex,
          totalSteps,
        },
        { frameId: 0 }
      )
      .catch(() => ({ ok: false, foundTarget: false }));
  }
}

async function highlightCurrentStepOnTab(tabId, state) {
  if (!tabId) return { ok: false };
  if (!state?.active) {
    await clearTabHighlights(tabId);
    return { ok: true };
  }

  const step = getCurrentStep(state);
  if (!step) {
    await clearTabHighlights(tabId);
    return { ok: false };
  }

  return await highlightStepAcrossFrames(tabId, step, {
    stepIndex: state.currentIndex || 0,
    totalSteps: state.steps.length,
  });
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
  let activeController = null;
  let activeScholarInfo = null;
  let abortRequested = false;
  let cancelSent = false;

  const abortActive = async (overrideSettings = null, overrideTabId = null) => {
    abortRequested = true;
    if (activeController && !activeController.signal.aborted) {
      activeController.abort();
    }
    const info = activeScholarInfo;
    activeScholarInfo = null;
    if (cancelSent) return;
    const cancelTabId = info?.tabId || overrideTabId || null;
    const cancelSettings = info?.settings || (overrideSettings ? await getSavedSettings(overrideSettings) : null);
    if (cancelTabId && cancelSettings) {
      cancelSent = true;
      await cancelScholarTabGeneration(cancelSettings, cancelTabId).catch(() => {});
    }
  };

  port.onDisconnect.addListener(() => {
    disconnected = true;
    abortActive().catch(() => {});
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
    if (msg.type === 'NAVIS_ABORT_STREAM') {
      abortRequested = true;
      if (activeController && !activeController.signal.aborted) {
        activeController.abort();
      }
      // Notify sidepanel immediately so Stop never stalls behind backend cancel latency,
      // while still cancelling the backend tab generation in parallel.
      safePost({ type: 'aborted' });
      await abortActive(msg.settings || null, msg.tabId || null);
      return;
    }
    try {
      if (msg.type === 'NAVIS_LLM_CHAT_STREAM') {
        abortRequested = false;
        cancelSent = false;
        activeController = new AbortController();
        activeScholarInfo = null;
        const settings = await getSavedSettings(msg.settings);
        const content = await requestChatCompletionStream(
          settings,
          msg.messages,
          { ...(msg.options || {}), signal: activeController.signal },
          (chunk) => {
            if (abortRequested) return;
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
        if (abortRequested || activeController?.signal?.aborted) {
          safePost({ type: 'aborted' });
        } else {
          safePost({ type: 'done', content });
        }
        return;
      }

      if (msg.type === 'NAVIS_SCHOLAR_SEND_IN_TAB_STREAM') {
        abortRequested = false;
        cancelSent = false;
        activeController = new AbortController();
        const settings = await getSavedSettings(msg.settings);
        activeScholarInfo = { settings, tabId: msg.tabId };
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
            images: Array.isArray(msg.images) ? msg.images : undefined,
          },
          (chunk) => {
            if (abortRequested) return;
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
          },
          fetch,
          activeController.signal
        );
        activeScholarInfo = null;
        if (abortRequested || activeController?.signal?.aborted) {
          safePost({ type: 'aborted' });
        } else {
          safePost({ type: 'done', result });
        }
        return;
      }

      safePost({ type: 'error', error: `Unknown stream message type: ${msg.type}` });
    } catch (err) {
      if (abortRequested || err?.name === 'AbortError' || activeController?.signal?.aborted) {
        safePost({ type: 'aborted' });
      } else {
        safePost({ type: 'error', error: err?.message || String(err) });
      }
    } finally {
      activeController = null;
      activeScholarInfo = null;
    }
  });
});

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (!msg || typeof msg !== 'object') return false;

  (async () => {
    switch (msg.type) {
      case 'NAVIS_CHECK_TAB_EXISTS': {
        const tid = Number(msg.tabId);
        if (!Number.isInteger(tid) || tid < 0) {
          sendResponse({ ok: true, exists: false });
          return;
        }
        try {
          const tab = await chrome.tabs.get(tid);
          sendResponse({
            ok: true,
            exists: Boolean(tab?.id != null),
            tab: tab
              ? {
                  id: tab.id,
                  url: tab.url || '',
                  title: tab.title || '',
                  windowId: tab.windowId ?? null,
                  active: Boolean(tab.active),
                }
              : null,
          });
        } catch {
          sendResponse({ ok: true, exists: false });
        }
        return;
      }

      case 'NAVIS_REOPEN_PINNED_TAB': {
        const url = String(msg.url || '').trim();
        if (!url) {
          sendResponse({ ok: false, error: '缺少原标签页地址' });
          return;
        }
        const createOpts = { url, active: true };
        if (msg.windowId != null && Number.isInteger(Number(msg.windowId))) {
          createOpts.windowId = Number(msg.windowId);
        }
        const created = await chrome.tabs.create(createOpts);
        sendResponse({
          ok: true,
          tab: {
            id: created.id,
            url: created.url || created.pendingUrl || url,
            title: created.title || '',
            windowId: created.windowId ?? null,
            active: Boolean(created.active),
          },
        });
        return;
      }

      case 'NAVIS_FOCUS_TAB': {
        const tid = Number(msg.tabId);
        if (!Number.isInteger(tid) || tid < 0) {
          sendResponse({ ok: false, tabClosed: true, error: '原绑定标签页已关闭' });
          return;
        }
        try {
          const tab = await chrome.tabs.update(tid, { active: true });
          if (tab?.windowId != null) {
            await chrome.windows.update(tab.windowId, { focused: true }).catch(() => {});
          }
          sendResponse({ ok: true, tab: { id: tab.id, windowId: tab.windowId, url: tab.url || '' } });
        } catch {
          sendResponse({ ok: false, tabClosed: true, error: '原绑定标签页已关闭' });
        }
        return;
      }

      case 'NAVIS_FIND_TAB_BY_URL': {
        const targetUrl = String(msg.url || '').trim();
        if (!targetUrl) {
          sendResponse({ ok: true, found: false, tab: null });
          return;
        }
        const queryOpts = {};
        if (msg.windowId != null && Number.isInteger(Number(msg.windowId))) {
          queryOpts.windowId = Number(msg.windowId);
        }
        const tabs = await chrome.tabs.query(queryOpts);
        const matches = (tabs || []).filter((t) => urlsMatchForRebind(t.url, targetUrl));
        const picked = matches.find((t) => t.active) || matches[0] || null;
        sendResponse({
          ok: true,
          found: Boolean(picked?.id != null),
          tab: picked
            ? {
                id: picked.id,
                url: picked.url || '',
                title: picked.title || '',
                windowId: picked.windowId ?? null,
                active: Boolean(picked.active),
              }
            : null,
        });
        return;
      }

      case 'NAVIS_OPEN_OR_FOCUS_BOUND_TAB': {
        const rawTid = msg.tabId;
        const targetUrl = String(msg.url || '').trim();
        const winId =
          msg.windowId != null && Number.isInteger(Number(msg.windowId))
            ? Number(msg.windowId)
            : null;

        // 1. Focus existing bound tabId if still alive
        if (rawTid != null && Number.isInteger(Number(rawTid)) && Number(rawTid) >= 0) {
          try {
            const existing = await chrome.tabs.update(Number(rawTid), { active: true });
            if (existing?.windowId != null) {
              await chrome.windows.update(existing.windowId, { focused: true }).catch(() => {});
            }
            sendResponse({
              ok: true,
              action: 'focused',
              tab: {
                id: existing.id,
                url: existing.url || '',
                title: existing.title || '',
                windowId: existing.windowId ?? null,
                active: true,
              },
            });
            return;
          } catch {
            // Fall through to URL match or reopen
          }
        }

        // 2. If a tab with matching URL is already open in THIS browser window, focus and rebind it
        if (targetUrl) {
          const tabs = await chrome.tabs.query(winId != null ? { windowId: winId } : {});
          const matches = (tabs || []).filter((t) => urlsMatchForRebind(t.url, targetUrl));
          const picked = matches.find((t) => t.active) || matches[0] || null;
          if (picked?.id != null) {
            const focused = await chrome.tabs.update(picked.id, { active: true });
            if (focused?.windowId != null) {
              await chrome.windows.update(focused.windowId, { focused: true }).catch(() => {});
            }
            sendResponse({
              ok: true,
              action: 'focused',
              tab: {
                id: focused.id,
                url: focused.url || targetUrl,
                title: focused.title || '',
                windowId: focused.windowId ?? null,
                active: true,
              },
            });
            return;
          }

          // 3. Otherwise open the bound URL in THIS browser window and return the new tab
          const createOpts = { url: targetUrl, active: true };
          if (winId != null) createOpts.windowId = winId;
          const created = await chrome.tabs.create(createOpts);
          sendResponse({
            ok: true,
            action: 'opened',
            tab: {
              id: created.id,
              url: created.url || created.pendingUrl || targetUrl,
              title: created.title || '',
              windowId: created.windowId ?? null,
              active: Boolean(created.active),
            },
          });
          return;
        }

        sendResponse({ ok: false, error: '缺少原绑定标签页地址' });
        return;
      }

      case 'NAVIS_GET_SNAPSHOT': {
        const { tab, closed } = await resolveTargetTab(msg);
        if (closed) {
          sendResponse({ ok: false, tabClosed: true, error: '原绑定标签页已关闭' });
          return;
        }
        if (!tab?.id) {
          sendResponse({ ok: false, error: '未找到目标标签页' });
          return;
        }
        const tabMeta = {
          tabId: tab.id,
          tabUrl: tab.url || '',
          tabTitle: tab.title || '',
          tabWindowId: tab.windowId ?? null,
          tabActive: Boolean(tab.active),
        };
        if (!/^https?:/i.test(tab.url || '')) {
          sendResponse({
            ok: false,
            ...tabMeta,
            error: '请切换到常规网页标签页（http/https）',
          });
          return;
        }
        const { snapshot } = await collectMultiFrameSnapshot(tab.id);
        const origin = new URL(tab.url).origin;
        const cachedIndex = await getCachedSiteIndex(origin);
        const guideState = await getGuideState();
        sendResponse({ ok: true, ...tabMeta, snapshot, siteIndex: cachedIndex, guideState });
        return;
      }

      case 'NAVIS_CRAWL_SITE': {
        const { tab, closed } = await resolveTargetTab(msg);
        if (closed) {
          sendResponse({ ok: false, tabClosed: true, error: '原绑定标签页已关闭' });
          return;
        }
        if (!tab?.id || !/^https?:/i.test(tab.url || '')) {
          sendResponse({ ok: false, error: '当前标签页不支持站点扫描' });
          return;
        }
        const { index, snapshot } = await crawlAndCacheSite(tab.id, tab.url);
        sendResponse({ ok: true, siteIndex: index, snapshot });
        return;
      }

      case 'NAVIS_CAPTURE_VISIBLE_TAB': {
        const { tab, closed } = await resolveTargetTab(msg);
        if (closed) {
          sendResponse({ ok: false, tabClosed: true, error: '原绑定标签页已关闭' });
          return;
        }
        if (!tab?.id || tab.windowId == null) {
          sendResponse({ ok: false, error: '未找到活动标签页' });
          return;
        }
        if (msg.pinnedMode && !tab.active) {
          await chrome.tabs.update(tab.id, { active: true });
          await new Promise((r) => setTimeout(r, 120));
        }
        const dataUrl = await chrome.tabs.captureVisibleTab(tab.windowId, { format: 'png' });
        sendResponse({ ok: true, dataUrl });
        return;
      }

      case 'NAVIS_START_GUIDE': {
        const { tab, closed } = await resolveTargetTab(msg);
        if (closed) {
          sendResponse({ ok: false, tabClosed: true, error: '原绑定标签页已关闭' });
          return;
        }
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
        const { tab, closed } = await resolveTargetTab(msg);
        let state = await getGuideState();
        if (msg.action === 'next') state = advanceStep(state);
        else if (msg.action === 'prev') state = prevStep(state);
        else if (msg.action === 'jump') state = jumpToStep(state, msg.index);
        else if (msg.action === 'stop') state = stopGuide(state);

        await saveGuideState(state);
        if (!closed && tab?.id) {
          if (state.active) await highlightCurrentStepOnTab(tab.id, state);
          else await clearTabHighlights(tab.id);
        }
        sendResponse({ ok: true, state });
        return;
      }

      case 'NAVIS_HIGHLIGHT_SINGLE_STEP': {
        const { tab, closed } = await resolveTargetTab(msg);
        if (closed) {
          sendResponse({ ok: false, tabClosed: true, error: '原绑定标签页已关闭' });
          return;
        }
        if (!tab?.id) {
          sendResponse({ ok: false, error: '未找到活动标签页' });
          return;
        }
        const res = await highlightStepAcrossFrames(tab.id, msg.step, {
          stepIndex: msg.stepIndex ?? 0,
          totalSteps: msg.totalSteps ?? 1,
          preferredFrameId: msg.step?.frame_id ?? null,
        });
        sendResponse({ ok: true, highlight: res, foundTarget: Boolean(res?.foundTarget) });
        return;
      }

      case 'NAVIS_NAVIGATE_AND_GUIDE': {
        const { tab, closed } = await resolveTargetTab(msg);
        if (closed) {
          sendResponse({ ok: false, tabClosed: true, error: '原绑定标签页已关闭' });
          return;
        }
        if (!tab?.id || !msg.url) {
          sendResponse({ ok: false, error: '无效的导航目标' });
          return;
        }
        await clearTabHighlights(tab.id);
        if (msg.plan && Array.isArray(msg.plan.guide_steps)) {
          const curIdx = Math.max(0, Number(msg.stepIndex ?? 0));
          const nextIdx = curIdx + 1;
          if (nextIdx < msg.plan.guide_steps.length) {
            const baseState = startGuide(msg.plan, tab.id, msg.url);
            const nextState = {
              ...baseState,
              currentIndex: nextIdx,
              completedIndices: Array.from({ length: nextIdx }, (_, i) => i),
              lastUrl: String(msg.url),
            };
            await saveGuideState(nextState);
          } else {
            const curState = await getGuideState();
            await saveGuideState(stopGuide(curState));
          }
        } else {
          const state = await getGuideState();
          if (state?.active) {
            const tracked = new Set(state.tabIds || []);
            tracked.add(tab.id);
            await saveGuideState({ ...state, tabIds: Array.from(tracked) });
          }
        }
        await chrome.tabs.update(tab.id, { url: msg.url });
        sendResponse({ ok: true });
        return;
      }

      case 'NAVIS_APPLY_VALUE': {
        const { tab, closed } = await resolveTargetTab(msg);
        if (closed) {
          sendResponse({ ok: false, tabClosed: true, error: '原绑定标签页已关闭' });
          return;
        }
        if (!tab?.id) {
          sendResponse({ ok: false, error: '未找到活动标签页' });
          return;
        }
        await ensureContentScripts(tab.id);
        const frames = await getAllFramesSafe(tab.id);
        const pref = Number.isInteger(Number(msg.frameId)) ? Number(msg.frameId) : 0;
        const frameOrder = [];
        for (const fid of [pref, 0, ...frames.map((f) => f.frameId)]) {
          if (Number.isInteger(fid) && !frameOrder.includes(fid)) frameOrder.push(fid);
        }
        let lastRes = { ok: false, error: '未找到目标表单元素' };
        for (const fid of frameOrder) {
          try {
            const res = await chrome.tabs.sendMessage(
              tab.id,
              {
                type: 'NAVIS_APPLY_VALUE',
                selector: msg.selector,
                fieldLabel: msg.fieldLabel || msg.title || '',
                value: msg.value,
                valueLabel: msg.valueLabel || '',
              },
              { frameId: fid }
            );
            if (res?.ok) {
              sendResponse(res);
              return;
            }
            if (res) lastRes = res;
          } catch {
            // unreachable frame
          }
        }
        sendResponse(lastRes);
        return;
      }

      case 'NAVIS_SET_LANGUAGE': {
        await broadcastLanguageToActiveTab(msg.language, msg);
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

      case 'NAVIS_SCHOLAR_CANCEL_TAB': {
        const settings = await getSavedSettings(msg.settings);
        const res = await cancelScholarTabGeneration(settings, msg.tabId);
        sendResponse({
          ok: Boolean(res?.ok),
          cancelled: Boolean(res?.cancelled),
          status: res?.status || 0,
          error: res?.error || undefined,
        });
        return;
      }

      case 'NAVIS_SCHOLAR_SYNC_WEB_CONTEXT': {
        const settings = await getSavedSettings(msg.settings);
        const res = await saveScholarWebContext(settings, msg.tabId, msg.webContext || {});
        sendResponse({ ok: true, ...res });
        return;
      }

      case 'NAVIS_LOCATE_SELECTOR': {
        const { tab, closed } = await resolveTargetTab(msg);
        if (closed) {
          sendResponse({ ok: false, tabClosed: true, error: '原绑定标签页已关闭' });
          return;
        }
        if (!tab?.id || !/^https?:/i.test(tab.url || '')) {
          sendResponse({ ok: false, error: '当前标签页不支持元素定位' });
          return;
        }
        const targetFrameId = Number.isInteger(msg.frameId) ? msg.frameId : 0;
        const stepPayload = {
          title: msg.title || 'Locate Resource',
          field_label: msg.fieldLabel || msg.title || '',
          instruction: msg.instruction || '',
          selector: msg.selector,
          frame_id: targetFrameId,
          action_type: 'inspect',
        };
        const hl = await highlightStepAcrossFrames(tab.id, stepPayload, {
          stepIndex: 0,
          totalSteps: 1,
          preferredFrameId: targetFrameId,
        });
        sendResponse({ ok: Boolean(hl?.ok ?? true), highlight: hl, foundTarget: Boolean(hl?.foundTarget) });
        return;
      }

      case 'NAVIS_IMPORT_DOWNLOAD_URL': {
        if (!msg.url || !/^https?:/i.test(msg.url)) {
          sendResponse({ ok: false, error: '无效的下载链接（仅支持 http/https）' });
          return;
        }
        let dlRes;
        try {
          dlRes = await fetch(msg.url, { credentials: 'include' });
        } catch {
          sendResponse({
            ok: false,
            error: '目标网页资源下载失败：无法访问该下载链接，请检查网络连接或在网页中手动下载后重试',
          });
          return;
        }
        if (!dlRes.ok) {
          if (dlRes.status === 401 || dlRes.status === 403) {
            sendResponse({
              ok: false,
              error: `下载失败 (HTTP ${dlRes.status})：该资源需要登录权限，请先在当前标签页登录后重试`,
            });
            return;
          }
          sendResponse({ ok: false, error: `下载失败 (HTTP ${dlRes.status})` });
          return;
        }
        const contentLen = Number(dlRes.headers.get('content-length') || 0);
        if (contentLen > MAX_WORKSPACE_IMPORT_BYTES) {
          sendResponse({
            ok: false,
            error: `文件过大（超过单次导入上限 ${Math.round(MAX_WORKSPACE_IMPORT_BYTES / 1024 / 1024)} MB）`,
          });
          return;
        }
        const buf = await dlRes.arrayBuffer();
        if (buf.byteLength === 0) {
          sendResponse({ ok: false, error: '下载内容为空' });
          return;
        }
        if (buf.byteLength > MAX_WORKSPACE_IMPORT_BYTES) {
          sendResponse({
            ok: false,
            error: `文件过大（超过单次导入上限 ${Math.round(MAX_WORKSPACE_IMPORT_BYTES / 1024 / 1024)} MB）`,
          });
          return;
        }
        const contentType = String(dlRes.headers.get('content-type') || '')
          .split(';')[0]
          .trim();
        const filename = inferDownloadFilename(
          msg.url,
          dlRes.headers.get('content-disposition'),
          msg.filename,
          contentType
        );
        const contentBase64 = uint8ArrayToBase64(new Uint8Array(buf));
        const settings = await getSavedSettings(msg.settings);
        const { tabId: targetTabId, createdTab } = await ensureSyncedScholarTab(
          settings,
          msg.tabId,
          msg.tabName,
          msg.webContext
        );
        const imported = await importScholarWorkspaceFile(settings, targetTabId, {
          filename,
          contentBase64,
          sourceUrl: msg.url,
          contentType,
          scope: msg.scope || 'scratch',
        });
        sendResponse({ ok: true, tabId: targetTabId, createdTab, ...imported });
        return;
      }

      case 'NAVIS_EXTRACT_AND_IMPORT': {
        const { tab, closed } = await resolveTargetTab(msg);
        if (closed) {
          sendResponse({ ok: false, tabClosed: true, error: '原绑定标签页已关闭' });
          return;
        }
        if (!tab?.id || !/^https?:/i.test(tab.url || '')) {
          sendResponse({ ok: false, error: '请切换到常规网页标签页（http/https）' });
          return;
        }
        await ensureContentScripts(tab.id);
        const frameId = Number.isInteger(msg.frameId) ? msg.frameId : 0;
        let filename = msg.filename || '';
        let contentText = '';
        let contentType = 'text/plain';

        let pagesCaptured = 0;
        let dataRowCount = 0;
        let truncatedByLimit = false;

        if (msg.kind === 'table' || msg.kind === 'table_all_pages') {
          const isAllPages = msg.kind === 'table_all_pages';
          const ext = await chrome.tabs.sendMessage(
            tab.id,
            {
              type: isAllPages ? 'NAVIS_EXTRACT_TABLE_ALL_PAGES' : 'NAVIS_EXTRACT_TABLE',
              selector: msg.selector,
              index: msg.index,
              filename: msg.filename,
              maxPages: msg.maxPages || 30,
              maxRows: msg.maxRows || (isAllPages ? 20000 : 5000),
            },
            { frameId }
          );
          if (!ext?.ok || !ext.csvText) {
            sendResponse({ ok: false, error: ext?.error || '未能从页面提取表格数据' });
            return;
          }
          filename = ext.filename || filename || 'page_table.csv';
          contentText = ext.csvText;
          contentType = 'text/csv';
          pagesCaptured = Number(ext.pagesCaptured || 1);
          dataRowCount = Number(ext.dataRowCount || ext.rowCount || 0);
          truncatedByLimit = Boolean(ext.truncatedByLimit);
        } else if (msg.kind === 'sequence') {
          const ext = await chrome.tabs.sendMessage(
            tab.id,
            {
              type: 'NAVIS_EXTRACT_SEQUENCE',
              selector: msg.selector,
              index: msg.index,
              filename: msg.filename,
            },
            { frameId }
          );
          if (!ext?.ok || !ext.text) {
            sendResponse({ ok: false, error: ext?.error || '未能从页面提取序列或数据块' });
            return;
          }
          filename = ext.filename || filename || 'sequence_block.txt';
          contentText = ext.text;
          contentType = 'text/plain';
        } else if (msg.kind === 'selection') {
          const frames = await getAllFramesSafe(tab.id);
          const candidateFrames = [frameId, ...frames.map((f) => f.frameId).filter((id) => id !== frameId)];
          for (const fid of candidateFrames) {
            try {
              const selRes = await chrome.tabs.sendMessage(
                tab.id,
                { type: 'NAVIS_GET_SELECTION' },
                { frameId: fid }
              );
              if (selRes?.ok && selRes.text && selRes.text.trim()) {
                contentText = selRes.text;
                break;
              }
            } catch {
              // ignore unreachable frame
            }
          }
          if (!contentText.trim()) {
            sendResponse({ ok: false, error: '当前页面没有选中的文本，请先在网页上划选数据后再试' });
            return;
          }
          const stamp = new Date().toISOString().slice(11, 19).replace(/:/g, '');
          filename = msg.filename || `selection_${stamp}.txt`;
          contentType = 'text/plain';
        } else if (msg.kind === 'page_text') {
          const ext = await chrome.tabs.sendMessage(
            tab.id,
            {
              type: 'NAVIS_EXTRACT_PAGE_TEXT',
              filename: msg.filename,
              maxChars: msg.maxChars || 180000,
            },
            { frameId: 0 }
          );
          if (!ext?.ok || !ext.markdown) {
            sendResponse({ ok: false, error: ext?.error || '未能提取页面正文内容' });
            return;
          }
          filename = ext.filename || msg.filename || 'captured_page.md';
          contentText = ext.markdown;
          contentType = 'text/markdown';
        } else {
          sendResponse({ ok: false, error: `未知提取类型: ${msg.kind}` });
          return;
        }

        const byteLen = new TextEncoder().encode(contentText).byteLength;
        if (byteLen > MAX_WORKSPACE_IMPORT_BYTES) {
          sendResponse({
            ok: false,
            error: `提取内容过大（超过上限 ${Math.round(MAX_WORKSPACE_IMPORT_BYTES / 1024 / 1024)} MB）`,
          });
          return;
        }

        const settings = await getSavedSettings(msg.settings);
        const { tabId: targetTabId, createdTab } = await ensureSyncedScholarTab(
          settings,
          msg.tabId,
          msg.tabName,
          msg.webContext
        );
        const imported = await importScholarWorkspaceFile(settings, targetTabId, {
          filename,
          contentText,
          sourceUrl: msg.sourceUrl || tab.url || '',
          contentType,
          scope: msg.scope || 'scratch',
          mode: msg.mode || 'overwrite',
        });
        sendResponse({
          ok: true,
          tabId: targetTabId,
          createdTab,
          pagesCaptured,
          dataRowCount,
          truncatedByLimit,
          ...imported,
        });
        return;
      }

      case 'NAVIS_SCHOLAR_OPEN_WORKSPACE_PATH': {
        const settings = await getSavedSettings(msg.settings);
        const res = await openScholarWorkspacePath(settings, msg.tabId, {
          scope: msg.scope || 'output',
          relativePath: msg.relativePath || '',
          fileUri: msg.fileUri || '',
          reveal: Boolean(msg.reveal),
        });
        sendResponse({ ok: true, ...res });
        return;
      }

      case 'NAVIS_SCHOLAR_LIST_WORKSPACE_FILES': {
        const settings = await getSavedSettings(msg.settings);
        const res = await fetchScholarWorkspaceFiles(settings, msg.tabId, {
          scope: msg.scope || 'all',
        });
        sendResponse({ ok: true, ...res });
        return;
      }

      case 'NAVIS_SCHOLAR_READ_WORKSPACE_FILE': {
        const settings = await getSavedSettings(msg.settings);
        const res = await fetchScholarWorkspaceFile(settings, msg.tabId, {
          scope: msg.scope || 'output',
          relativePath: msg.relativePath,
        });
        sendResponse({ ok: true, ...res });
        return;
      }

      case 'NAVIS_SCHOLAR_FETCH_LOCAL_MEDIA': {
        const settings = await getSavedSettings(msg.settings);
        const res = await fetchScholarLocalMedia(settings, {
          fileUri: msg.fileUri || '',
        });
        sendResponse({ ok: true, ...res });
        return;
      }

      // ---------------------------------------------------------------
      // External Read-Only File Authorization Bridge (Desktop <-> Browser)
      // ---------------------------------------------------------------
      case 'NAVIS_EXT_READ_PENDING': {
        const settings = await getSavedSettings(msg.settings);
        const data = await fetchPendingExternalRead(settings, msg.tabId || null);
        sendResponse({ ok: true, ...data });
        return;
      }

      case 'NAVIS_EXT_READ_RESPOND': {
        const settings = await getSavedSettings(msg.settings);
        const targetTabId = String(msg.tabId || '').trim();
        if (!targetTabId) {
          sendResponse({ ok: false, error: '缺少目标对话标签页 ID' });
          return;
        }
        const data = await respondExternalRead(settings, targetTabId, {
          requestId: msg.requestId || null,
          approved: Boolean(msg.approved),
          scope: msg.scope || (msg.approved ? 'once' : 'denied'),
        });
        sendResponse({ ok: true, ...data });
        return;
      }

      case 'NAVIS_EXT_READ_REVOKE': {
        const settings = await getSavedSettings(msg.settings);
        const targetTabId = String(msg.tabId || '').trim();
        if (!targetTabId) {
          sendResponse({ ok: false, error: '缺少目标对话标签页 ID' });
          return;
        }
        const data = await revokeExternalReadGrant(settings, targetTabId, {
          grantId: msg.grantId || null,
        });
        sendResponse({ ok: true, ...data });
        return;
      }

      // ---------------------------------------------------------------
      // Non-OA Full-Text Bridge (Authenticated Browser -> Paused Turn)
      // ---------------------------------------------------------------
      case 'NAVIS_FULLTEXT_PENDING': {
        const settings = await getSavedSettings(msg.settings);
        const data = await fetchPendingFulltext(settings, msg.tabId || null);
        sendResponse({ ok: true, ...data });
        return;
      }

      case 'NAVIS_FULLTEXT_CANCEL': {
        const settings = await getSavedSettings(msg.settings);
        const data = await cancelScholarFulltext(settings, msg.tabId, {
          requestId: msg.requestId || null,
          skipAll: Boolean(msg.skipAll),
          reason: msg.reason || 'skipped from browser extension',
        });
        sendResponse({ ok: true, ...data });
        return;
      }

      case 'NAVIS_OPEN_URL': {
        if (!msg.url || !/^https?:/i.test(msg.url)) {
          sendResponse({ ok: false, error: '无效的 HTTP 链接（仅支持 http/https）' });
          return;
        }
        const winId =
          msg.windowId != null && Number.isInteger(Number(msg.windowId))
            ? Number(msg.windowId)
            : null;
        const targetTabId =
          msg.targetTabId != null && Number.isInteger(Number(msg.targetTabId)) && Number(msg.targetTabId) >= 0
            ? Number(msg.targetTabId)
            : null;
        const openMode = String(msg.openMode || '').toLowerCase();
        const boundTabUrl = String(msg.boundTabUrl || '').trim();

        const updateAndRespond = async (tid) => {
          const updated = await chrome.tabs.update(tid, {
            url: msg.url,
            active: true,
          });
          if (updated?.windowId != null) {
            await chrome.windows.update(updated.windowId, { focused: true }).catch(() => {});
          }
          sendResponse({
            ok: true,
            action: 'updated',
            tab: {
              id: updated?.id ?? tid,
              url: updated?.url || updated?.pendingUrl || msg.url,
              title: updated?.title || '',
              windowId: updated?.windowId ?? winId,
            },
          });
        };

        if (openMode === 'pinned') {
          if (targetTabId != null) {
            try {
              await updateAndRespond(targetTabId);
              return;
            } catch {
              // Stale boundTabId (e.g. after restart or tab reopen); try matching by boundTabUrl next.
            }
          }
          if (boundTabUrl) {
            try {
              const allTabs = await chrome.tabs.query({});
              const matches = (allTabs || []).filter((t) => urlsMatchForRebind(t.url, boundTabUrl));
              const picked =
                (winId != null ? matches.find((t) => t.windowId === winId) : null) ||
                matches[0] ||
                null;
              if (picked?.id != null) {
                await updateAndRespond(picked.id);
                return;
              }
            } catch {
              // Fall through to creating a new tab.
            }
          }
        }

        const openOpts = { url: msg.url, active: true };
        if (winId != null) {
          openOpts.windowId = winId;
        }
        const created = await chrome.tabs.create(openOpts);
        if (created?.windowId != null) {
          await chrome.windows.update(created.windowId, { focused: true }).catch(() => {});
        }
        sendResponse({
          ok: true,
          action: 'created',
          tab: {
            id: created?.id ?? null,
            url: created?.url || created?.pendingUrl || msg.url,
            title: created?.title || '',
            windowId: created?.windowId ?? winId,
          },
        });
        return;
      }

      case 'NAVIS_FULLTEXT_SUBMIT_FILE': {
        const settings = await getSavedSettings(msg.settings);
        const targetTabId = String(msg.tabId || '').trim();
        if (!targetTabId) {
          sendResponse({ ok: false, error: '缺少目标对话标签页 ID' });
          return;
        }
        if (!msg.contentBase64) {
          sendResponse({ ok: false, error: '缺少 PDF 文件内容' });
          return;
        }
        const submitted = await submitScholarFulltext(settings, targetTabId, {
          requestId: msg.requestId || null,
          doi: msg.doi || '',
          title: msg.title || '',
          sourceUrl: msg.sourceUrl || '',
          filename: msg.filename || 'paper.pdf',
          contentBase64: msg.contentBase64,
        });
        sendResponse({ ok: true, ...submitted });
        return;
      }

      case 'NAVIS_FULLTEXT_SUBMIT_CURRENT': {
        // Non-OA fulltext submission always targets the active tab in THIS extension window
        // (even when the chat is pinned to another database tab).
        const { tab } = await resolveTargetTab({ windowId: msg.windowId });
        if (!tab?.id || !/^https?:/i.test(tab.url || '')) {
          sendResponse({ ok: false, error: '请先切换到包含论文 PDF 或全文的网页标签页（http/https）' });
          return;
        }
        const settings = await getSavedSettings(msg.settings);
        const targetTabId = String(msg.tabId || '').trim();
        if (!targetTabId) {
          sendResponse({ ok: false, error: '缺少目标对话标签页 ID' });
          return;
        }

        const tryFetchAuthenticatedPdf = async (candidateUrl) => {
          if (!candidateUrl || !/^https?:/i.test(candidateUrl)) return null;
          try {
            const resp = await fetch(candidateUrl, { credentials: 'include' });
            if (!resp.ok) return null;
            const clen = Number(resp.headers.get('content-length') || 0);
            if (clen > 50 * 1024 * 1024) return null;
            const buf = await resp.arrayBuffer();
            if (!buf || buf.byteLength < 100 || buf.byteLength > 50 * 1024 * 1024) return null;
            const bytes = new Uint8Array(buf);
            let offset = 0;
            while (offset < Math.min(16, bytes.length) && bytes[offset] <= 0x20) offset += 1;
            const isPdfMagic =
              bytes.length >= offset + 5 &&
              bytes[offset] === 0x25 &&
              bytes[offset + 1] === 0x50 &&
              bytes[offset + 2] === 0x44 &&
              bytes[offset + 3] === 0x46 &&
              bytes[offset + 4] === 0x2d;
            if (!isPdfMagic) return null;
            return {
              contentBase64: uint8ArrayToBase64(bytes),
              filename: inferDownloadFilename(
                candidateUrl,
                resp.headers.get('content-disposition'),
                'paper.pdf',
                'application/pdf'
              ),
              sourceUrl: candidateUrl,
            };
          } catch {
            return null;
          }
        };

        const pdfCandidates = [];
        if (msg.pdfUrl && /^https?:/i.test(msg.pdfUrl)) {
          pdfCandidates.push(msg.pdfUrl);
        }
        if (/\.pdf(?:[?#]|$)|\/pdf\b/i.test(tab.url || '')) {
          pdfCandidates.push(tab.url);
        }
        if (Array.isArray(msg.pagePdfUrls)) {
          for (const u of msg.pagePdfUrls) {
            if (u && /^https?:/i.test(u) && !pdfCandidates.includes(u)) {
              pdfCandidates.push(u);
            }
          }
        }

        let pdfPayload = null;
        for (const cand of pdfCandidates.slice(0, 3)) {
          pdfPayload = await tryFetchAuthenticatedPdf(cand);
          if (pdfPayload) break;
        }

        if (pdfPayload) {
          try {
            const submitted = await submitScholarFulltext(settings, targetTabId, {
              requestId: msg.requestId || null,
              doi: msg.doi || '',
              title: msg.title || tab.title || '',
              sourceUrl: pdfPayload.sourceUrl,
              filename: pdfPayload.filename,
              contentBase64: pdfPayload.contentBase64,
            });
            sendResponse({ ok: true, ...submitted });
            return;
          } catch (pdfSubmitErr) {
            if (/\.pdf(?:[?#]|$)/i.test(tab.url || '')) {
              sendResponse({ ok: false, error: pdfSubmitErr?.message || String(pdfSubmitErr) });
              return;
            }
          }
        }

        await ensureContentScripts(tab.id);
        const ext = await chrome.tabs.sendMessage(
          tab.id,
          {
            type: 'NAVIS_EXTRACT_PAGE_TEXT',
            filename: 'paper_fulltext.md',
            maxChars: 220000,
          },
          { frameId: 0 }
        );
        const articleText = String(ext?.text || '').trim();
        if (!ext?.ok || articleText.length < 200) {
          sendResponse({
            ok: false,
            error: '未能从当前标签页获取可用 PDF 或完整正文（请确认已打开完整论文页或 PDF 页面）',
          });
          return;
        }
        const submitted = await submitScholarFulltext(settings, targetTabId, {
          requestId: msg.requestId || null,
          doi: msg.doi || '',
          title: msg.title || tab.title || '',
          sourceUrl: tab.url || '',
          filename: 'paper_fulltext.md',
          contentText: articleText,
        });
        sendResponse({ ok: true, ...submitted });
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
