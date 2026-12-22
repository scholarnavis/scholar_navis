import test from 'node:test';
import assert from 'node:assert/strict';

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
  normalizeTabMode,
  rebindPinnedTab,
  resolveHttpOpenStrategy,
  resolveTargetParams,
  shouldRefreshOnTabActivated,
  shouldRefreshOnTabUpdated,
  urlsMatchForRebind,
} from '../shared/tab_binding.js';
import { DEFAULT_LLM_SETTINGS } from '../shared/llm_client.js';

test('default tab mode is pinned and normalizes cleanly', () => {
  assert.equal(DEFAULT_TAB_MODE, TAB_MODE_PINNED);
  assert.equal(DEFAULT_LLM_SETTINGS.tabMode, TAB_MODE_PINNED);
  assert.equal(normalizeTabMode('follow'), TAB_MODE_FOLLOW);
  assert.equal(normalizeTabMode('FOLLOW'), TAB_MODE_FOLLOW);
  assert.equal(normalizeTabMode('pinned'), TAB_MODE_PINNED);
  assert.equal(normalizeTabMode('unknown'), TAB_MODE_PINNED);
  assert.equal(normalizeTabMode(''), TAB_MODE_PINNED);
});

test('pinned mode locks to initiating tab, ignores foreground switches, blocks on close, and resumes on reopen', () => {
  const initial = createConversationBinding(TAB_MODE_PINNED, 100);
  assert.equal(initial.locked, false);
  assert.equal(isConversationBlocked(initial), false);

  // User starts conversation on tab 42 in window 100
  const locked = lockConversationBinding(initial, {
    defaultMode: TAB_MODE_PINNED,
    windowId: 100,
    tab: { id: 42, windowId: 100, url: 'https://www.ncbi.nlm.nih.gov/gene/839334', title: 'NCBI Gene' },
  });
  assert.equal(locked.locked, true);
  assert.equal(locked.mode, TAB_MODE_PINNED);
  assert.equal(locked.boundTabId, 42);
  assert.equal(isConversationBlocked(locked), false);

  // Changing default Settings to Follow does NOT mutate this locked conversation (one mode per chat tab)
  const afterSettingsChange = applyDefaultModeToBinding(locked, TAB_MODE_FOLLOW);
  assert.equal(afterSettingsChange.mode, TAB_MODE_PINNED);
  assert.equal(afterSettingsChange.boundTabId, 42);

  // User switches foreground to another tab in the same window -> pinned chat does NOT retarget
  assert.equal(
    shouldRefreshOnTabActivated(locked, { activatedWindowId: 100, currentWindowId: 100 }),
    false
  );
  assert.deepEqual(resolveTargetParams(locked, 100), {
    pinnedMode: true,
    targetTabId: 42,
    windowId: 100,
  });

  // Other tab finishes loading -> ignored; pinned tab finishes loading -> refreshed
  assert.equal(
    shouldRefreshOnTabUpdated(locked, { tabId: 99, tabWindowId: 100, tabActive: true, currentWindowId: 100 }),
    false
  );
  assert.equal(
    shouldRefreshOnTabUpdated(locked, { tabId: 42, tabWindowId: 100, tabActive: false, currentWindowId: 100 }),
    true
  );

  // Closing an unrelated tab does nothing
  const remOther = handlePinnedTabRemoved(locked, 99);
  assert.equal(remOther.changed, false);

  // Closing the pinned tab marks it closed & blocks further conversation
  const remPinned = handlePinnedTabRemoved(locked, 42);
  assert.equal(remPinned.changed, true);
  assert.equal(remPinned.binding.boundTabClosed, true);
  assert.equal(remPinned.binding.boundTabId, null);
  assert.equal(isConversationBlocked(remPinned.binding), true);
  assert.equal(resolveTargetParams(remPinned.binding, 100).targetTabId, -1);

  // Opening the same URL in a DIFFERENT browser window does NOT rebind window 100's chat
  const otherWinReopen = handleTabUpdatedForBinding(
    remPinned.binding,
    { id: 300, windowId: 200, url: 'https://www.ncbi.nlm.nih.gov/gene/839334#summary', title: 'NCBI Gene' },
    100
  );
  assert.equal(otherWinReopen.rebound, false);
  assert.equal(isConversationBlocked(otherWinReopen.binding), true);

  // Reopening the same URL in window 100 (even with #hash fragment) automatically rebinds and unblocks
  assert.equal(
    urlsMatchForRebind('https://www.ncbi.nlm.nih.gov/gene/839334#summary', locked.boundTabUrl),
    true
  );
  const sameWinReopen = handleTabUpdatedForBinding(
    remPinned.binding,
    { id: 77, windowId: 100, url: 'https://www.ncbi.nlm.nih.gov/gene/839334#summary', title: 'NCBI Gene' },
    100
  );
  assert.equal(sameWinReopen.rebound, true);
  assert.equal(sameWinReopen.binding.boundTabId, 77);
  assert.equal(sameWinReopen.binding.boundTabClosed, false);
  assert.equal(isConversationBlocked(sameWinReopen.binding), false);

  // Explicit Reopen button also rebinds cleanly
  const explicitRebound = rebindPinnedTab(remPinned.binding, {
    id: 88,
    windowId: 100,
    url: 'https://www.ncbi.nlm.nih.gov/gene/839334',
    title: 'NCBI Gene',
  });
  assert.equal(explicitRebound.boundTabId, 88);
  assert.equal(isConversationBlocked(explicitRebound), false);
});

test('follow mode tracks only the active tab of its own browser window (multi-window isolation)', () => {
  const initial = createConversationBinding(TAB_MODE_FOLLOW, 101);
  const locked = lockConversationBinding(initial, {
    defaultMode: TAB_MODE_FOLLOW,
    windowId: 101,
    tab: { id: 10, windowId: 101, url: 'https://uniprot.org', title: 'UniProt' },
  });

  assert.equal(locked.locked, true);
  assert.equal(locked.mode, TAB_MODE_FOLLOW);
  assert.equal(locked.boundTabId, null);
  assert.equal(isConversationBlocked(locked), false);

  // Changing default Settings back to Pinned does NOT mutate this locked Follow conversation
  const afterSettings = applyDefaultModeToBinding(locked, TAB_MODE_PINNED);
  assert.equal(afterSettings.mode, TAB_MODE_FOLLOW);

  // Routing strictly pins windowId = 101, never another window
  assert.deepEqual(resolveTargetParams(locked, 101), {
    pinnedMode: false,
    targetTabId: null,
    windowId: 101,
  });

  // Tab switch in window 101 refreshes; tab switch in window 202 is ignored
  assert.equal(
    shouldRefreshOnTabActivated(locked, { activatedWindowId: 101, currentWindowId: 101 }),
    true
  );
  assert.equal(
    shouldRefreshOnTabActivated(locked, { activatedWindowId: 202, currentWindowId: 101 }),
    false
  );

  // Tab load in window 101 active tab refreshes; background tab or other window ignored
  assert.equal(
    shouldRefreshOnTabUpdated(locked, { tabId: 11, tabWindowId: 101, tabActive: true, currentWindowId: 101 }),
    true
  );
  assert.equal(
    shouldRefreshOnTabUpdated(locked, { tabId: 12, tabWindowId: 101, tabActive: false, currentWindowId: 101 }),
    false
  );
  assert.equal(
    shouldRefreshOnTabUpdated(locked, { tabId: 55, tabWindowId: 202, tabActive: true, currentWindowId: 101 }),
    false
  );

  // Two browser windows get distinct standalone conversation keys
  assert.notEqual(
    buildConversationKey({ isScholar: false, scholarTabId: null, windowId: 101 }),
    buildConversationKey({ isScholar: false, scholarTabId: null, windowId: 202 })
  );
  // Two Scholar tabs get distinct conversation keys (so each chat tab keeps its own mode)
  assert.notEqual(
    buildConversationKey({ isScholar: true, scholarTabId: 'tab-a', windowId: 101 }),
    buildConversationKey({ isScholar: true, scholarTabId: 'tab-b', windowId: 101 })
  );
});

test('saved chats & legacy web contexts hydrate binding cleanly for restart / .schat import', () => {
  // 1. Portable serialization omits volatile tabId/windowId
  const livePinned = lockConversationBinding(createConversationBinding(TAB_MODE_PINNED, 10), {
    defaultMode: TAB_MODE_PINNED,
    windowId: 10,
    tab: { id: 99, windowId: 10, url: 'https://rice.uga.edu/locus', title: 'RGAP' },
  });
  const portable = buildPersistedTabBinding(livePinned);
  assert.deepEqual(portable, {
    mode: TAB_MODE_PINNED,
    locked: true,
    boundUrl: 'https://rice.uga.edu/locus',
    boundTitle: 'RGAP',
  });

  // 2. After restart or .schat import (no local binding), pinned tabBinding restores boundUrl & requests URL lookup
  const hydratedPinned = hydrateBindingFromWebContext(
    null,
    {
      id: 'imported-tab-1',
      messages: [{ role: 'user', content: 'hi' }],
      web_context: { url: 'https://rice.uga.edu/locus', title: 'RGAP', tabBinding: portable },
    },
    { defaultMode: TAB_MODE_FOLLOW, windowId: 50 }
  );
  // Even though user's current default is Follow, saved pinned mode is strictly preserved
  assert.equal(hydratedPinned.binding.mode, TAB_MODE_PINNED);
  assert.equal(hydratedPinned.binding.locked, true);
  assert.equal(hydratedPinned.binding.boundTabUrl, 'https://rice.uga.edu/locus');
  assert.equal(hydratedPinned.binding.boundTabClosed, true);
  assert.equal(hydratedPinned.needsUrlLookup, true);

  // 3. Saved Follow-mode chat restores as Follow even when default is Pinned
  const hydratedFollow = hydrateBindingFromWebContext(
    null,
    {
      id: 'imported-tab-2',
      messages: [{ role: 'user', content: 'hi' }],
      web_context: {
        url: 'https://uniprot.org',
        tabBinding: { mode: TAB_MODE_FOLLOW, locked: true, boundUrl: '', boundTitle: '' },
      },
    },
    { defaultMode: TAB_MODE_PINNED, windowId: 50 }
  );
  assert.equal(hydratedFollow.binding.mode, TAB_MODE_FOLLOW);
  assert.equal(hydratedFollow.binding.locked, true);
  assert.equal(hydratedFollow.needsUrlLookup, false);
  assert.equal(isConversationBlocked(hydratedFollow.binding), false);

  // 4. Legacy saved web chat (pre-tabBinding, only has url/title + messages) upgrades gracefully
  const legacyPinned = hydrateBindingFromWebContext(
    null,
    {
      id: 'legacy-tab-1',
      messages: [{ role: 'user', content: 'old question' }],
      web_context: { url: 'https://ensembl.org/Arabidopsis', title: 'Ensembl Plants' },
    },
    { defaultMode: TAB_MODE_PINNED, windowId: 50 }
  );
  assert.equal(legacyPinned.binding.mode, TAB_MODE_PINNED);
  assert.equal(legacyPinned.binding.locked, true);
  assert.equal(legacyPinned.binding.boundTabUrl, 'https://ensembl.org/Arabidopsis');
  assert.equal(legacyPinned.needsUrlLookup, true);

  // 5. Desktop-only saved chat (no web_context) stays unlocked and immediately usable
  const desktopOnly = hydrateBindingFromWebContext(
    null,
    { id: 'desktop-tab', messages: [{ role: 'user', content: 'desktop q' }], web_context: null },
    { defaultMode: TAB_MODE_PINNED, windowId: 50 }
  );
  assert.equal(desktopOnly.binding.locked, false);
  assert.equal(isConversationBlocked(desktopOnly.binding), false);
});

test('resolveHttpOpenStrategy opens in bound tab for pinned mode and new tab for follow mode', () => {
  // 1. Locked pinned conversation -> update the designated bound tab
  const pinnedLocked = lockConversationBinding(createConversationBinding(TAB_MODE_PINNED, 10), {
    defaultMode: TAB_MODE_PINNED,
    windowId: 10,
    tab: { id: 77, windowId: 10, url: 'https://www.ncbi.nlm.nih.gov/', title: 'NCBI' },
  });
  assert.deepEqual(resolveHttpOpenStrategy(pinnedLocked, { windowId: 10, activeTabId: 88 }), {
    mode: TAB_MODE_PINNED,
    action: 'update_tab',
    tabId: 77,
    windowId: 10,
  });

  // 2. Unlocked pinned conversation -> update current active tab in this window
  const pinnedUnlocked = createConversationBinding(TAB_MODE_PINNED, 10);
  assert.deepEqual(resolveHttpOpenStrategy(pinnedUnlocked, { windowId: 10, activeTabId: 88 }), {
    mode: TAB_MODE_PINNED,
    action: 'update_tab',
    tabId: 88,
    windowId: 10,
  });

  // 3. Pinned conversation whose bound tab was closed -> create new tab
  const { binding: pinnedClosed } = handlePinnedTabRemoved(pinnedLocked, 77);
  assert.deepEqual(resolveHttpOpenStrategy(pinnedClosed, { windowId: 10, activeTabId: 88 }), {
    mode: TAB_MODE_PINNED,
    action: 'create_tab',
    tabId: null,
    windowId: 10,
  });

  // 4. Follow mode -> ALWAYS create a new tab
  const followLocked = lockConversationBinding(createConversationBinding(TAB_MODE_FOLLOW, 20), {
    defaultMode: TAB_MODE_FOLLOW,
    windowId: 20,
    tab: { id: 99, windowId: 20, url: 'https://ensembl.org', title: 'Ensembl' },
  });
  assert.deepEqual(resolveHttpOpenStrategy(followLocked, { windowId: 20, activeTabId: 99 }), {
    mode: TAB_MODE_FOLLOW,
    action: 'create_tab',
    tabId: null,
    windowId: 20,
  });
});
