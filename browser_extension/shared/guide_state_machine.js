// Pure-JS cross-page, new-tab (openerTabId), and iframe guide state machine

export function createInitialGuideState() {
  return {
    active: false,
    summary: '',
    steps: [],
    currentIndex: 0,
    completedIndices: [],
    originTabId: null,
    tabIds: [],
    lastUrl: '',
    updatedAt: 0,
  };
}

export function startGuide(plan, originTabId, currentUrl = '') {
  const steps = Array.isArray(plan?.guide_steps) ? plan.guide_steps : [];
  return {
    active: steps.length > 0,
    summary: String(plan?.summary || plan?.recommended_tool?.title || '操作引导'),
    steps,
    currentIndex: 0,
    completedIndices: [],
    originTabId: originTabId ?? null,
    tabIds: originTabId != null ? [originTabId] : [],
    lastUrl: String(currentUrl || ''),
    updatedAt: Date.now(),
  };
}

export function getCurrentStep(state) {
  if (!state?.active || !Array.isArray(state.steps) || state.steps.length === 0) {
    return null;
  }
  const idx = Math.max(0, Math.min(state.currentIndex || 0, state.steps.length - 1));
  return state.steps[idx] || null;
}

export function advanceStep(state) {
  if (!state?.active || !state.steps?.length) return state;
  const idx = state.currentIndex || 0;
  const completed = Array.from(new Set([...(state.completedIndices || []), idx]));
  if (idx + 1 >= state.steps.length) {
    return {
      ...state,
      active: false,
      currentIndex: state.steps.length - 1,
      completedIndices: completed,
      updatedAt: Date.now(),
    };
  }
  return {
    ...state,
    currentIndex: idx + 1,
    completedIndices: completed,
    updatedAt: Date.now(),
  };
}

export function prevStep(state) {
  if (!state?.active || !state.steps?.length) return state;
  return {
    ...state,
    currentIndex: Math.max(0, (state.currentIndex || 0) - 1),
    updatedAt: Date.now(),
  };
}

export function jumpToStep(state, index) {
  if (!state?.steps?.length) return state;
  const idx = Math.max(0, Math.min(Number(index) || 0, state.steps.length - 1));
  return {
    ...state,
    active: true,
    currentIndex: idx,
    updatedAt: Date.now(),
  };
}

export function stopGuide(state) {
  return {
    ...(state || createInitialGuideState()),
    active: false,
    updatedAt: Date.now(),
  };
}

function normalizeComparableUrl(url) {
  try {
    const u = new URL(url);
    u.hash = '';
    return u.href.toLowerCase();
  } catch {
    return String(url || '').toLowerCase();
  }
}

function stepMatchesUrl(step, url) {
  if (!step || !url) return false;
  const normUrl = normalizeComparableUrl(url);
  if (step.url_pattern && normUrl.includes(String(step.url_pattern).toLowerCase())) {
    return true;
  }
  if (step.target_url) {
    try {
      const target = new URL(step.target_url);
      const current = new URL(url);
      if (
        target.origin === current.origin &&
        target.pathname.replace(/\/+$/, '') === current.pathname.replace(/\/+$/, '')
      ) {
        return true;
      }
    } catch {
      if (normUrl.includes(String(step.target_url).toLowerCase())) return true;
    }
  }
  return false;
}

export function resolveStepFrameId(step, availableFrames = []) {
  if (!step) return 0;
  if (!Array.isArray(availableFrames) || availableFrames.length === 0) {
    return step.frame_id ?? 0;
  }
  if (step.frame_url_hint) {
    const hint = String(step.frame_url_hint).toLowerCase();
    const matched = availableFrames.find((f) => (f.url || '').toLowerCase().includes(hint));
    if (matched) return matched.frameId;
  }
  const byId = availableFrames.find((f) => f.frameId === (step.frame_id ?? 0));
  return byId ? byId.frameId : 0;
}

/**
 * Reconcile guide state when a page navigates or a child tab opens from a tracked tab.
 */
export function reconcileNavigation(state, { tabId, url, openerTabId = null, availableFrames = [] }) {
  if (!state?.active || !Array.isArray(state.steps) || state.steps.length === 0) {
    return { state, tracked: false, advanced: false, matchedStep: null };
  }

  const trackedTabs = new Set(state.tabIds || []);
  const isTracked =
    trackedTabs.has(tabId) || (openerTabId != null && trackedTabs.has(openerTabId));
  if (!isTracked) {
    return { state, tracked: false, advanced: false, matchedStep: null };
  }
  if (tabId != null) trackedTabs.add(tabId);

  const normUrl = normalizeComparableUrl(url);
  const urlChanged = Boolean(normUrl && normUrl !== normalizeComparableUrl(state.lastUrl));
  let nextIndex = state.currentIndex || 0;
  const completed = new Set(state.completedIndices || []);
  let advanced = false;

  const curStep = state.steps[nextIndex];
  const nextStep = state.steps[nextIndex + 1];

  // If current step navigated/clicked to a new page, advance automatically to the next step
  if (urlChanged && curStep) {
    if (nextStep && stepMatchesUrl(nextStep, url)) {
      completed.add(nextIndex);
      nextIndex += 1;
      advanced = true;
    } else if (
      (curStep.action_type === 'navigate' || curStep.opens_new_tab || curStep.target_url) &&
      (stepMatchesUrl(curStep, url) || (curStep.action_type === 'navigate' && nextStep))
    ) {
      if (nextStep) {
        completed.add(nextIndex);
        nextIndex += 1;
        advanced = true;
      }
    } else {
      // Look ahead if user jumped straight to a later step's URL
      for (let i = nextIndex + 1; i < state.steps.length; i += 1) {
        if (stepMatchesUrl(state.steps[i], url)) {
          for (let j = nextIndex; j < i; j += 1) completed.add(j);
          nextIndex = i;
          advanced = true;
          break;
        }
      }
    }
  }

  const rawStep = state.steps[nextIndex] || null;
  const resolvedFrameId = resolveStepFrameId(rawStep, availableFrames);
  const matchedStep = rawStep ? { ...rawStep, frame_id: resolvedFrameId } : null;

  const nextState = {
    ...state,
    currentIndex: nextIndex,
    completedIndices: Array.from(completed).sort((a, b) => a - b),
    tabIds: Array.from(trackedTabs),
    lastUrl: url || state.lastUrl,
    updatedAt: Date.now(),
  };

  return {
    state: nextState,
    tracked: true,
    advanced,
    matchedStep,
  };
}
