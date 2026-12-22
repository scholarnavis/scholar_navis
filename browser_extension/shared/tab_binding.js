// Pure state & decision helpers for per-conversation Tab Mode (Pinned vs Follow)
// and multi-window isolation in Scholar Navis Web Guide.
//
// Rules enforced:
// 1. Two modes: 'pinned' (default) and 'follow'.
// 2. Each conversation tab is locked to a single mode once started; changing the
//    default mode in Settings only affects new / unstarted conversations.
// 3. Pinned mode locks a conversation to the initiating browser tab. Switching
//    foreground tabs does not change the target tab. Closing the pinned tab blocks
//    further conversation until that tab is reopened (via Reopen button or manual
//    reopen of the same URL in the same browser window).
// 4. Follow mode always targets the active tab of the extension's OWN browser
//    window; separate browser windows are completely independent.

export const TAB_MODE_PINNED = 'pinned';
export const TAB_MODE_FOLLOW = 'follow';
export const DEFAULT_TAB_MODE = TAB_MODE_PINNED;

export function normalizeTabMode(value) {
  return String(value || '').trim().toLowerCase() === TAB_MODE_FOLLOW
    ? TAB_MODE_FOLLOW
    : TAB_MODE_PINNED;
}

/**
 * Build a stable per-conversation binding key.
 * - Scholar Navis synced backend: keyed by Scholar tab id (each chat tab has one mode).
 * - Standalone backend (OpenAI / Gemini): keyed per browser window so two windows stay independent.
 */
export function buildConversationKey({ isScholar, scholarTabId, windowId }) {
  if (isScholar && scholarTabId) {
    return `scholar:${String(scholarTabId)}`;
  }
  const winPart = windowId != null ? String(windowId) : 'default';
  return `standalone:win:${winPart}`;
}

export function createConversationBinding(defaultMode = DEFAULT_TAB_MODE, windowId = null) {
  return {
    mode: normalizeTabMode(defaultMode),
    locked: false,
    windowId: windowId ?? null,
    boundTabId: null,
    boundTabUrl: '',
    boundTabTitle: '',
    boundTabClosed: false,
    updatedAt: Date.now(),
  };
}

export function normalizeBinding(raw, defaultMode = DEFAULT_TAB_MODE, windowId = null) {
  if (!raw || typeof raw !== 'object') {
    return createConversationBinding(defaultMode, windowId);
  }
  const mode = normalizeTabMode(raw.mode || defaultMode);
  return {
    mode,
    locked: Boolean(raw.locked),
    windowId: raw.windowId != null ? Number(raw.windowId) : (windowId ?? null),
    boundTabId: raw.boundTabId != null ? Number(raw.boundTabId) : null,
    boundTabUrl: String(raw.boundTabUrl || ''),
    boundTabTitle: String(raw.boundTabTitle || ''),
    boundTabClosed: Boolean(raw.boundTabClosed),
    updatedAt: Number(raw.updatedAt || Date.now()),
  };
}

/**
 * Lock an unstarted conversation to its mode when the user initiates dialogue.
 * If already locked, preserves the existing mode (one mode per conversation tab).
 */
export function lockConversationBinding(existing, { defaultMode, windowId, tab } = {}) {
  const cur = normalizeBinding(existing, defaultMode, windowId);
  if (cur.locked) {
    return cur;
  }
  const mode = normalizeTabMode(defaultMode || cur.mode);
  if (mode === TAB_MODE_PINNED) {
    return {
      mode: TAB_MODE_PINNED,
      locked: true,
      windowId: tab?.windowId ?? windowId ?? cur.windowId ?? null,
      boundTabId: tab?.id != null ? Number(tab.id) : null,
      boundTabUrl: String(tab?.url || ''),
      boundTabTitle: String(tab?.title || ''),
      boundTabClosed: false,
      updatedAt: Date.now(),
    };
  }
  return {
    mode: TAB_MODE_FOLLOW,
    locked: true,
    windowId: windowId ?? tab?.windowId ?? cur.windowId ?? null,
    boundTabId: null,
    boundTabUrl: '',
    boundTabTitle: '',
    boundTabClosed: false,
    updatedAt: Date.now(),
  };
}

/**
 * Apply a Settings default-mode change to a binding.
 * Only unlocked (not-yet-started) conversations adopt the new default mode.
 */
export function applyDefaultModeToBinding(binding, nextDefaultMode) {
  const cur = normalizeBinding(binding, nextDefaultMode);
  if (cur.locked) {
    return cur;
  }
  return {
    ...cur,
    mode: normalizeTabMode(nextDefaultMode),
    updatedAt: Date.now(),
  };
}

/**
 * Normalize a URL for matching when a closed pinned tab is reopened.
 * Strips hash fragments so in-page anchors don't prevent re-binding.
 */
export function normalizeUrlForRebind(urlStr) {
  const raw = String(urlStr || '').trim();
  if (!raw) return '';
  try {
    const u = new URL(raw);
    u.hash = '';
    return u.toString().replace(/\/+$/, '');
  } catch {
    return raw.split('#')[0].replace(/\/+$/, '');
  }
}

export function urlsMatchForRebind(candidateUrl, boundUrl) {
  const a = normalizeUrlForRebind(candidateUrl);
  const b = normalizeUrlForRebind(boundUrl);
  return Boolean(a && b && a === b);
}

/**
 * Mark a pinned binding as closed if its bound tab was removed.
 * Returns { binding, changed }.
 */
export function handlePinnedTabRemoved(binding, removedTabId) {
  if (!binding || !binding.locked || binding.mode !== TAB_MODE_PINNED) {
    return { binding, changed: false };
  }
  if (binding.boundTabId == null || Number(binding.boundTabId) !== Number(removedTabId)) {
    return { binding, changed: false };
  }
  return {
    changed: true,
    binding: {
      ...binding,
      boundTabId: null,
      boundTabClosed: true,
      updatedAt: Date.now(),
    },
  };
}

/**
 * Update a pinned binding's URL/title when its bound tab navigates, OR re-bind
 * a closed pinned conversation when the user reopens the same URL in this window.
 * Returns { binding, changed, rebound }.
 */
export function handleTabUpdatedForBinding(binding, tab, currentWindowId) {
  if (!binding || !binding.locked || binding.mode !== TAB_MODE_PINNED || !tab) {
    return { binding, changed: false, rebound: false };
  }
  const tabId = tab.id != null ? Number(tab.id) : null;
  const tabWin = tab.windowId != null ? Number(tab.windowId) : null;

  // Case 1: The pinned tab itself navigated or updated title
  if (!binding.boundTabClosed && binding.boundTabId != null && tabId === Number(binding.boundTabId)) {
    const nextUrl = String(tab.url || binding.boundTabUrl || '');
    const nextTitle = String(tab.title || binding.boundTabTitle || '');
    const nextWin = tabWin != null ? tabWin : binding.windowId;
    if (
      nextUrl !== binding.boundTabUrl ||
      nextTitle !== binding.boundTabTitle ||
      nextWin !== binding.windowId
    ) {
      return {
        changed: true,
        rebound: false,
        binding: {
          ...binding,
          windowId: nextWin,
          boundTabUrl: nextUrl,
          boundTabTitle: nextTitle,
          updatedAt: Date.now(),
        },
      };
    }
    return { binding, changed: false, rebound: false };
  }

  // Case 2: Pinned tab was closed, and a matching URL was reopened in THIS browser window
  if (binding.boundTabClosed && tabId != null) {
    if (currentWindowId != null && tabWin != null && tabWin !== Number(currentWindowId)) {
      return { binding, changed: false, rebound: false };
    }
    if (urlsMatchForRebind(tab.url, binding.boundTabUrl)) {
      return {
        changed: true,
        rebound: true,
        binding: {
          ...binding,
          windowId: tabWin ?? currentWindowId ?? binding.windowId,
          boundTabId: tabId,
          boundTabUrl: String(tab.url || binding.boundTabUrl),
          boundTabTitle: String(tab.title || binding.boundTabTitle),
          boundTabClosed: false,
          updatedAt: Date.now(),
        },
      };
    }
  }

  return { binding, changed: false, rebound: false };
}

/**
 * Explicitly rebind a closed pinned conversation to a newly reopened tab.
 */
export function rebindPinnedTab(binding, tab) {
  if (!binding || !tab || tab.id == null) return binding;
  return {
    ...binding,
    mode: TAB_MODE_PINNED,
    locked: true,
    windowId: tab.windowId ?? binding.windowId ?? null,
    boundTabId: Number(tab.id),
    boundTabUrl: String(tab.url || binding.boundTabUrl || ''),
    boundTabTitle: String(tab.title || binding.boundTabTitle || ''),
    boundTabClosed: false,
    updatedAt: Date.now(),
  };
}

/**
 * Determine whether a side panel in `currentWindowId` should refresh its DOM snapshot
 * when `activatedTab` becomes active in `activatedWindowId`.
 */
export function shouldRefreshOnTabActivated(binding, { activatedWindowId, currentWindowId }) {
  // Multi-window isolation: ignore tab activations in other browser windows completely.
  if (
    currentWindowId != null &&
    activatedWindowId != null &&
    Number(activatedWindowId) !== Number(currentWindowId)
  ) {
    return false;
  }
  // Locked pinned conversation stays glued to its pinned tab; foreground switches do NOT retarget it.
  if (binding && binding.locked && binding.mode === TAB_MODE_PINNED) {
    return false;
  }
  return true;
}

/**
 * Determine whether a side panel in `currentWindowId` should refresh its DOM snapshot
 * when `tab` finishes loading (`status === 'complete'`).
 */
export function shouldRefreshOnTabUpdated(binding, { tabId, tabWindowId, tabActive, currentWindowId }) {
  if (binding && binding.locked && binding.mode === TAB_MODE_PINNED) {
    if (binding.boundTabClosed || binding.boundTabId == null) return false;
    return Number(tabId) === Number(binding.boundTabId);
  }
  if (
    currentWindowId != null &&
    tabWindowId != null &&
    Number(tabWindowId) !== Number(currentWindowId)
  ) {
    return false;
  }
  return Boolean(tabActive);
}

/**
 * Build background request routing parameters for the current conversation binding.
 */
export function resolveTargetParams(binding, currentWindowId) {
  if (binding && binding.locked && binding.mode === TAB_MODE_PINNED) {
    return {
      pinnedMode: true,
      targetTabId: binding.boundTabClosed ? -1 : (binding.boundTabId ?? -1),
      windowId: currentWindowId ?? binding.windowId ?? null,
    };
  }
  return {
    pinnedMode: false,
    targetTabId: null,
    windowId: currentWindowId ?? null,
  };
}

/**
 * Check whether the user is currently blocked from sending messages because the
 * conversation is locked in Pinned Mode and its bound tab was closed.
 */
export function isConversationBlocked(binding) {
  return Boolean(
    binding &&
    binding.locked &&
    binding.mode === TAB_MODE_PINNED &&
    (binding.boundTabClosed || binding.boundTabId == null)
  );
}

/**
 * Serialize a conversation's tab binding into a portable object suitable for
 * persisting inside Scholar Navis ``web_guide_context`` and ``.schat`` archives.
 * Volatile numeric Chrome tab/window IDs are intentionally excluded.
 */
export function buildPersistedTabBinding(binding) {
  if (!binding || !binding.locked) return null;
  const mode = normalizeTabMode(binding.mode);
  if (mode === TAB_MODE_PINNED) {
    return {
      mode: TAB_MODE_PINNED,
      locked: true,
      boundUrl: String(binding.boundTabUrl || '').trim(),
      boundTitle: String(binding.boundTabTitle || '').trim(),
    };
  }
  return {
    mode: TAB_MODE_FOLLOW,
    locked: true,
    boundUrl: '',
    boundTitle: '',
  };
}

/**
 * Hydrate or upgrade a conversation's local tab binding from a saved Scholar Navis
 * ``tabState`` (across browser restarts, ``.schat`` imports, and legacy web chats
 * saved before ``tabBinding`` existed).
 *
 * Returns ``{ binding, changed, needsUrlLookup }``.
 */
export function hydrateBindingFromWebContext(
  existingLocal,
  tabState,
  { defaultMode = DEFAULT_TAB_MODE, windowId = null } = {}
) {
  const local = existingLocal
    ? normalizeBinding(existingLocal, defaultMode, windowId)
    : createConversationBinding(defaultMode, windowId);

  const webCtx =
    tabState && typeof tabState.web_context === 'object' && tabState.web_context
      ? tabState.web_context
      : null;
  const msgs = Array.isArray(tabState?.messages) ? tabState.messages : [];
  if (!webCtx) {
    return { binding: local, changed: false, needsUrlLookup: false };
  }

  const persisted =
    webCtx.tabBinding && typeof webCtx.tabBinding === 'object' ? webCtx.tabBinding : null;

  // Case 1: Saved conversation carries explicit locked tabBinding (restart / .schat import)
  if (persisted && persisted.locked) {
    const mode = normalizeTabMode(persisted.mode);
    if (mode === TAB_MODE_FOLLOW) {
      const next = {
        mode: TAB_MODE_FOLLOW,
        locked: true,
        windowId: windowId ?? local.windowId ?? null,
        boundTabId: null,
        boundTabUrl: '',
        boundTabTitle: '',
        boundTabClosed: false,
        updatedAt: Date.now(),
      };
      const changed = !local.locked || local.mode !== TAB_MODE_FOLLOW || local.boundTabClosed;
      return { binding: next, changed, needsUrlLookup: false };
    }

    const boundUrl = String(persisted.boundUrl || webCtx.url || local.boundTabUrl || '').trim();
    const boundTitle = String(persisted.boundTitle || webCtx.title || local.boundTabTitle || '').trim();

    // Keep live local boundTabId if already attached to a matching open tab in this session
    if (local.locked && local.mode === TAB_MODE_PINNED && local.boundTabId != null && !local.boundTabClosed) {
      const changed = boundUrl !== local.boundTabUrl || boundTitle !== local.boundTabTitle;
      return {
        binding: changed
          ? { ...local, boundTabUrl: boundUrl, boundTabTitle: boundTitle, updatedAt: Date.now() }
          : local,
        changed,
        needsUrlLookup: false,
      };
    }

    const next = {
      mode: TAB_MODE_PINNED,
      locked: true,
      windowId: windowId ?? local.windowId ?? null,
      boundTabId: null,
      boundTabUrl: boundUrl,
      boundTabTitle: boundTitle,
      boundTabClosed: Boolean(boundUrl),
      updatedAt: Date.now(),
    };
    const changed =
      !local.locked ||
      local.mode !== TAB_MODE_PINNED ||
      local.boundTabUrl !== boundUrl ||
      local.boundTabClosed !== next.boundTabClosed;
    return { binding: next, changed, needsUrlLookup: Boolean(boundUrl) };
  }

  // Case 2: Legacy saved web conversation (pre-tabBinding) with saved URL + message history
  const legacyUrl = String(webCtx.url || '').trim();
  const legacyTitle = String(webCtx.title || '').trim();
  if (!local.locked && legacyUrl && /^https?:/i.test(legacyUrl) && msgs.length > 0) {
    const mode = normalizeTabMode(defaultMode);
    if (mode === TAB_MODE_FOLLOW) {
      return {
        binding: {
          mode: TAB_MODE_FOLLOW,
          locked: true,
          windowId: windowId ?? local.windowId ?? null,
          boundTabId: null,
          boundTabUrl: '',
          boundTabTitle: '',
          boundTabClosed: false,
          updatedAt: Date.now(),
        },
        changed: true,
        needsUrlLookup: false,
      };
    }
    return {
      binding: {
        mode: TAB_MODE_PINNED,
        locked: true,
        windowId: windowId ?? local.windowId ?? null,
        boundTabId: null,
        boundTabUrl: legacyUrl,
        boundTabTitle: legacyTitle,
        boundTabClosed: true,
        updatedAt: Date.now(),
      },
      changed: true,
      needsUrlLookup: true,
    };
  }

  return { binding: local, changed: false, needsUrlLookup: false };
}

/**
 * Decide how to open an HTTP(S) URL clicked inside the extension side panel:
 * - Pinned mode: open directly inside the designated/bound tab (or current active tab if unlocked),
 *   falling back to creating a new tab only if no live bound tab exists.
 * - Follow mode: always open in a new tab inside the current browser window.
 */
export function resolveHttpOpenStrategy(
  binding,
  { windowId = null, activeTabId = null } = {}
) {
  const cur = normalizeBinding(binding, DEFAULT_TAB_MODE, windowId);
  const winId =
    windowId != null && Number.isInteger(Number(windowId))
      ? Number(windowId)
      : cur.windowId != null && Number.isInteger(Number(cur.windowId))
        ? Number(cur.windowId)
        : null;

  if (cur.mode === TAB_MODE_FOLLOW) {
    return {
      mode: TAB_MODE_FOLLOW,
      action: 'create_tab',
      tabId: null,
      windowId: winId,
    };
  }

  if (cur.boundTabId != null && !cur.boundTabClosed) {
    return {
      mode: TAB_MODE_PINNED,
      action: 'update_tab',
      tabId: Number(cur.boundTabId),
      windowId: winId,
    };
  }

  if (!cur.locked && activeTabId != null && Number.isInteger(Number(activeTabId))) {
    return {
      mode: TAB_MODE_PINNED,
      action: 'update_tab',
      tabId: Number(activeTabId),
      windowId: winId,
    };
  }

  return {
    mode: TAB_MODE_PINNED,
    action: 'create_tab',
    tabId: null,
    windowId: winId,
  };
}
