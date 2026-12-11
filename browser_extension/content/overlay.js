// Shadow-DOM Spotlight Overlay, Hover Menu Auto-Expander, and One-Click Form Applier (all_frames: true)

(function initNavisOverlay() {
  if (window.__NAVIS_OVERLAY_LOADED__) return;
  window.__NAVIS_OVERLAY_LOADED__ = true;

  const HOST_ID = 'navis-guide-shadow-host';
  const LANG_KEY = 'navis_language';

  const OVERLAY_I18N = {
    zh: {
      stepBadge: '步骤 {cur} / {total}',
      closeTitle: '关闭高亮',
      defaultTitle: '操作引导',
      suggestedValue: '建议值: {val}',
      applyBtn: '一键填入',
      prevBtn: '上一步',
      nextBtn: '下一步',
      finishBtn: '完成引导',
      errNoEl: '未找到目标表单元素',
      errOptionNotFound: '下拉框中未找到匹配选项: {val}',
      errUnsupportedEl: '元素 <{tag}> 不支持自动填值',
      toastSelected: '已选择: {label}',
      toastCheckboxUpdated: '已更新选项状态',
      toastAppliedValue: '已填入建议值',
    },
    en: {
      stepBadge: 'Step {cur} / {total}',
      closeTitle: 'Close spotlight',
      defaultTitle: 'Guide Step',
      suggestedValue: 'Suggested: {val}',
      applyBtn: 'Apply',
      prevBtn: 'Prev',
      nextBtn: 'Next',
      finishBtn: 'Finish',
      errNoEl: 'Target form element not found',
      errOptionNotFound: 'Matching option not found in dropdown: {val}',
      errUnsupportedEl: 'Element <{tag}> does not support auto-fill',
      toastSelected: 'Selected: {label}',
      toastCheckboxUpdated: 'Updated option state',
      toastAppliedValue: 'Applied suggested value',
    },
  };

  function resolveOverlayLang(pref) {
    const norm = String(pref || 'auto').toLowerCase();
    if (norm === 'zh' || norm === 'en') return norm;
    let raw = 'en';
    try {
      raw = chrome?.i18n?.getUILanguage?.() || navigator.language || 'en';
    } catch {
      raw = navigator.language || 'en';
    }
    return String(raw).toLowerCase().startsWith('zh') ? 'zh' : 'en';
  }

  let currentLang = resolveOverlayLang('auto');

  function ot(key, vars = null) {
    const dict = OVERLAY_I18N[currentLang] || OVERLAY_I18N.en;
    let tpl = dict[key] ?? OVERLAY_I18N.en[key] ?? key;
    if (vars && typeof vars === 'object') {
      for (const [k, v] of Object.entries(vars)) {
        tpl = tpl.replaceAll(`{${k}}`, String(v ?? ''));
      }
    }
    return tpl;
  }

  let shadowRoot = null;
  let hostEl = null;
  let backdropTop = null;
  let backdropBottom = null;
  let backdropLeft = null;
  let backdropRight = null;
  let spotlightRing = null;
  let bubbleEl = null;

  let activeTargetEl = null;
  let activeStepData = null;
  let activeTotalSteps = 0;
  let activeStepIndex = 0;
  let trackingRaf = null;
  let mutationObserver = null;
  let expandedElements = [];

  try {
    chrome.storage?.local?.get?.(LANG_KEY, (res) => {
      if (res && res[LANG_KEY]) {
        currentLang = resolveOverlayLang(res[LANG_KEY]);
      }
    });
    chrome.storage?.onChanged?.addListener?.((changes, areaName) => {
      if (areaName === 'local' && changes[LANG_KEY]) {
        currentLang = resolveOverlayLang(changes[LANG_KEY].newValue);
        if (activeStepData && bubbleEl) {
          renderBubbleContent();
          positionOverlay();
        }
      }
    });
  } catch {
    // ignore storage access issues in restricted frames
  }

  function ensureShadowOverlay() {
    if (hostEl && document.documentElement.contains(hostEl)) return;

    hostEl = document.createElement('div');
    hostEl.id = HOST_ID;
    hostEl.style.cssText =
      'position: fixed; inset: 0; width: 100vw; height: 100vh; z-index: 2147483647; pointer-events: none; margin: 0; padding: 0; border: 0;';

    shadowRoot = hostEl.attachShadow({ mode: 'open' });
    const style = document.createElement('style');
    style.textContent = `
      :host {
        all: initial;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
      }
      .backdrop-pane {
        position: fixed;
        background: rgba(15, 23, 42, 0.42);
        pointer-events: none;
        transition: opacity 0.18s ease;
      }
      .spotlight-ring {
        position: fixed;
        border: 2.5px solid #2563eb;
        border-radius: 8px;
        box-shadow: 0 0 0 4px rgba(37, 99, 235, 0.25), 0 8px 24px rgba(15, 23, 42, 0.28);
        pointer-events: none;
        box-sizing: border-box;
        animation: navisPulse 1.8s ease-in-out infinite;
      }
      @keyframes navisPulse {
        0%, 100% { box-shadow: 0 0 0 4px rgba(37, 99, 235, 0.26), 0 8px 24px rgba(15, 23, 42, 0.25); }
        50% { box-shadow: 0 0 0 8px rgba(59, 130, 246, 0.36), 0 8px 28px rgba(37, 99, 235, 0.35); }
      }
      .bubble {
        position: fixed;
        width: 320px;
        max-width: calc(100vw - 24px);
        background: #ffffff;
        color: #0f172a;
        border: 1px solid #cbd5e1;
        border-radius: 12px;
        box-shadow: 0 14px 36px rgba(15, 23, 42, 0.24);
        padding: 12px 14px;
        pointer-events: auto;
        font-size: 13px;
        line-height: 1.5;
      }
      .bubble-header {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 8px;
        margin-bottom: 6px;
      }
      .badge {
        display: inline-flex;
        align-items: center;
        background: #eff6ff;
        color: #1d4ed8;
        font-weight: 600;
        font-size: 11px;
        padding: 2px 8px;
        border-radius: 999px;
        border: 1px solid #bfdbfe;
      }
      .close-btn {
        border: none;
        background: transparent;
        color: #64748b;
        cursor: pointer;
        font-size: 16px;
        line-height: 1;
        padding: 2px 6px;
        border-radius: 6px;
      }
      .close-btn:hover {
        background: #f1f5f9;
        color: #0f172a;
      }
      .title {
        font-weight: 700;
        font-size: 14px;
        color: #0f172a;
        margin: 0 0 4px 0;
      }
      .instruction {
        color: #334155;
        margin: 0 0 10px 0;
        word-break: break-word;
      }
      .value-box {
        background: #f8fafc;
        border: 1px dashed #93c5fd;
        border-radius: 8px;
        padding: 6px 8px;
        margin-bottom: 10px;
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 8px;
        font-size: 12px;
      }
      .value-text {
        color: #1e40af;
        font-weight: 600;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
      }
      .actions {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 6px;
      }
      .btn {
        border: 1px solid #cbd5e1;
        background: #ffffff;
        color: #1e293b;
        border-radius: 7px;
        padding: 5px 10px;
        font-size: 12px;
        font-weight: 600;
        cursor: pointer;
      }
      .btn:hover:not(:disabled) {
        background: #f1f5f9;
      }
      .btn:disabled {
        opacity: 0.45;
        cursor: not-allowed;
      }
      .btn-primary {
        background: #2563eb;
        border-color: #2563eb;
        color: #ffffff;
      }
      .btn-primary:hover:not(:disabled) {
        background: #1d4ed8;
      }
      .btn-apply {
        background: #0f766e;
        border-color: #0f766e;
        color: #ffffff;
        flex-shrink: 0;
      }
      .btn-apply:hover {
        background: #115e59;
      }
      .toast {
        position: fixed;
        bottom: 18px;
        right: 18px;
        background: #0f172a;
        color: #f8fafc;
        padding: 8px 14px;
        border-radius: 8px;
        font-size: 12px;
        box-shadow: 0 8px 20px rgba(0,0,0,0.22);
        pointer-events: none;
      }
      @media (prefers-color-scheme: dark) {
        .bubble {
          background: #1e293b;
          color: #f1f5f9;
          border-color: #334155;
          box-shadow: 0 14px 36px rgba(0, 0, 0, 0.5);
        }
        .badge {
          background: rgba(59, 130, 246, 0.18);
          color: #93c5fd;
          border-color: rgba(59, 130, 246, 0.35);
        }
        .close-btn {
          color: #94a3b8;
        }
        .close-btn:hover {
          background: #334155;
          color: #f8fafc;
        }
        .title {
          color: #f8fafc;
        }
        .instruction {
          color: #cbd5e1;
        }
        .value-box {
          background: #0f172a;
          border-color: #3b82f6;
        }
        .value-text {
          color: #93c5fd;
        }
        .btn {
          background: #0f172a;
          border-color: #475569;
          color: #e2e8f0;
        }
        .btn:hover:not(:disabled) {
          background: #334155;
        }
        .toast {
          background: #f1f5f9;
          color: #0f172a;
        }
      }
    `;

    backdropTop = document.createElement('div');
    backdropBottom = document.createElement('div');
    backdropLeft = document.createElement('div');
    backdropRight = document.createElement('div');
    [backdropTop, backdropBottom, backdropLeft, backdropRight].forEach((p) => {
      p.className = 'backdrop-pane';
      shadowRoot.appendChild(p);
    });

    spotlightRing = document.createElement('div');
    spotlightRing.className = 'spotlight-ring';
    shadowRoot.appendChild(spotlightRing);

    bubbleEl = document.createElement('div');
    bubbleEl.className = 'bubble';
    shadowRoot.appendChild(bubbleEl);

    shadowRoot.appendChild(style);
    document.documentElement.appendChild(hostEl);
  }

  function showToast(text) {
    ensureShadowOverlay();
    const toast = document.createElement('div');
    toast.className = 'toast';
    toast.textContent = text;
    shadowRoot.appendChild(toast);
    setTimeout(() => toast.remove(), 2200);
  }

  function restoreExpandedAncestors() {
    for (const item of expandedElements) {
      try {
        if (item.type === 'style') {
          item.el.style.display = item.prevDisplay;
          item.el.style.visibility = item.prevVisibility;
          item.el.style.opacity = item.prevOpacity;
        }
      } catch {
        // ignore detached nodes
      }
    }
    expandedElements = [];
  }

  function clearOverlay() {
    if (trackingRaf) {
      cancelAnimationFrame(trackingRaf);
      trackingRaf = null;
    }
    if (mutationObserver) {
      mutationObserver.disconnect();
      mutationObserver = null;
    }
    window.removeEventListener('scroll', scheduleReposition, true);
    window.removeEventListener('resize', scheduleReposition, true);
    document.removeEventListener('click', handleTargetInteraction, true);
    document.removeEventListener('change', handleTargetInteraction, true);

    activeTargetEl = null;
    activeStepData = null;
    restoreExpandedAncestors();

    if (hostEl) {
      hostEl.remove();
      hostEl = null;
      shadowRoot = null;
    }
  }

  function dispatchHoverChain(el) {
    const events = ['pointerover', 'pointerenter', 'mouseover', 'mouseenter'];
    for (const evtName of events) {
      try {
        el.dispatchEvent(new MouseEvent(evtName, { bubbles: true, cancelable: true, view: window }));
      } catch {
        // ignore
      }
    }
  }

  function expandAncestors(parentSelectors = [], targetEl = null) {
    restoreExpandedAncestors();

    for (const sel of parentSelectors || []) {
      try {
        const parentEl = document.querySelector(sel);
        if (!parentEl) continue;
        dispatchHoverChain(parentEl);

        const details = parentEl.closest('details');
        if (details && !details.open) details.open = true;

        const isToggle =
          parentEl.hasAttribute('aria-expanded') ||
          parentEl.matches('.dropdown-toggle, [data-toggle="dropdown"], [data-bs-toggle="dropdown"], summary');
        if (isToggle && parentEl.getAttribute('aria-expanded') !== 'true') {
          parentEl.click();
        }
      } catch {
        // ignore invalid selector
      }
    }

    // Fallback: if target is inside a CSS-hover hidden <ul>/.dropdown-menu, reveal ancestor menus cleanly
    if (targetEl) {
      let cur = targetEl.parentElement;
      while (cur && cur !== document.body) {
        const style = window.getComputedStyle(cur);
        if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
          expandedElements.push({
            type: 'style',
            el: cur,
            prevDisplay: cur.style.display,
            prevVisibility: cur.style.visibility,
            prevOpacity: cur.style.opacity,
          });
          if (style.display === 'none') cur.style.display = 'block';
          if (style.visibility === 'hidden') cur.style.visibility = 'visible';
          if (style.opacity === '0') cur.style.opacity = '1';
        }
        cur = cur.parentElement;
      }
    }
  }

  function findSelectOption(selectEl, rawValue, rawLabel = '') {
    const opts = Array.from(selectEl?.options || []);
    if (opts.length === 0) return null;

    const valStr = rawValue !== undefined && rawValue !== null ? String(rawValue).trim() : '';
    const lblStr = rawLabel !== undefined && rawLabel !== null ? String(rawLabel).trim() : '';

    if (valStr) {
      const exactVal = opts.find((o) => o.value === valStr);
      if (exactVal) return exactVal;
      const lowVal = valStr.toLowerCase();
      const ciVal = opts.find((o) => o.value.toLowerCase() === lowVal);
      if (ciVal) return ciVal;
    }

    for (const cand of [lblStr, valStr]) {
      if (!cand) continue;
      const lower = cand.toLowerCase();
      const exactText = opts.find((o) => o.textContent.trim().toLowerCase() === lower);
      if (exactText) return exactText;
    }

    for (const cand of [lblStr, valStr]) {
      if (!cand || cand.length < 2) continue;
      const lower = cand.toLowerCase();
      const partial = opts.find((o) => o.textContent.trim().toLowerCase().includes(lower));
      if (partial) return partial;
    }

    return null;
  }

  function applyValueToElement(el, value, valueLabel = '') {
    if (!el) return { ok: false, error: ot('errNoEl') };
    const tag = el.tagName.toUpperCase();

    if (tag === 'SELECT') {
      const matched = findSelectOption(el, value, valueLabel);
      if (!matched) {
        return { ok: false, error: ot('errOptionNotFound', { val: String(valueLabel || value || '') }) };
      }
      el.value = matched.value;
      matched.selected = true;
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
      const label = matched.textContent.trim() || String(valueLabel || matched.value);
      showToast(ot('toastSelected', { label }));
      return { ok: true, applied: matched.value, label };
    }

    if (tag === 'INPUT' || tag === 'TEXTAREA') {
      const type = (el.getAttribute('type') || 'text').toLowerCase();
      if (type === 'checkbox' || type === 'radio') {
        el.checked = value === undefined ? true : Boolean(value) && value !== 'false';
        el.dispatchEvent(new Event('change', { bubbles: true }));
        showToast(ot('toastCheckboxUpdated'));
        return { ok: true, applied: el.checked };
      }
      const proto = tag === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      const descriptor = Object.getOwnPropertyDescriptor(proto, 'value');
      if (descriptor && descriptor.set) {
        descriptor.set.call(el, String(value ?? ''));
      } else {
        el.value = String(value ?? '');
      }
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
      showToast(ot('toastAppliedValue'));
      return { ok: true, applied: el.value };
    }

    return { ok: false, error: ot('errUnsupportedEl', { tag }) };
  }

  function resolveDisplayValue(step, targetEl) {
    if (!step) return '';
    if (targetEl && targetEl.tagName?.toUpperCase() === 'SELECT') {
      const matched = findSelectOption(targetEl, step.value, step.value_label);
      if (matched) {
        const text = matched.textContent.trim();
        if (text) return text;
      }
    }
    return String(step.value_label || step.value || '').trim();
  }

  function renderBubbleContent() {
    if (!bubbleEl || !activeStepData) return;
    bubbleEl.replaceChildren();

    const header = document.createElement('div');
    header.className = 'bubble-header';

    const badge = document.createElement('span');
    badge.className = 'badge';
    badge.textContent = ot('stepBadge', {
      cur: activeStepIndex + 1,
      total: activeTotalSteps || 1,
    });

    const closeBtn = document.createElement('button');
    closeBtn.className = 'close-btn';
    closeBtn.style.display = 'inline-flex';
    closeBtn.style.alignItems = 'center';
    closeBtn.style.justifyContent = 'center';
    closeBtn.innerHTML =
      '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg>';
    closeBtn.title = ot('closeTitle');
    closeBtn.addEventListener('click', () => {
      chrome.runtime.sendMessage({ type: 'NAVIS_GUIDE_ACTION', action: 'stop' });
      clearOverlay();
    });

    header.appendChild(badge);
    header.appendChild(closeBtn);
    bubbleEl.appendChild(header);

    const title = document.createElement('div');
    title.className = 'title';
    title.textContent = activeStepData.title || ot('defaultTitle');
    bubbleEl.appendChild(title);

    const inst = document.createElement('div');
    inst.className = 'instruction';
    inst.textContent = activeStepData.instruction || '';
    bubbleEl.appendChild(inst);

    const hasSuggested =
      (activeStepData.value !== undefined && activeStepData.value !== null && String(activeStepData.value) !== '') ||
      Boolean(activeStepData.value_label);
    if (
      hasSuggested &&
      activeTargetEl &&
      ['SELECT', 'INPUT', 'TEXTAREA'].includes(activeTargetEl.tagName.toUpperCase())
    ) {
      const displayVal = resolveDisplayValue(activeStepData, activeTargetEl);
      const valueBox = document.createElement('div');
      valueBox.className = 'value-box';

      const valText = document.createElement('span');
      valText.className = 'value-text';
      valText.title = displayVal;
      valText.textContent = ot('suggestedValue', { val: displayVal });

      const applyBtn = document.createElement('button');
      applyBtn.className = 'btn btn-apply';
      applyBtn.textContent = ot('applyBtn');
      applyBtn.addEventListener('click', () => {
        const res = applyValueToElement(
          activeTargetEl,
          activeStepData.value,
          activeStepData.value_label
        );
        if (!res.ok) showToast(res.error);
      });

      valueBox.appendChild(valText);
      valueBox.appendChild(applyBtn);
      bubbleEl.appendChild(valueBox);
    }

    const actions = document.createElement('div');
    actions.className = 'actions';

    const prevBtn = document.createElement('button');
    prevBtn.className = 'btn';
    prevBtn.textContent = ot('prevBtn');
    prevBtn.disabled = activeStepIndex <= 0;
    prevBtn.addEventListener('click', () => {
      chrome.runtime.sendMessage({ type: 'NAVIS_GUIDE_ACTION', action: 'prev' });
    });

    const nextBtn = document.createElement('button');
    nextBtn.className = 'btn btn-primary';
    const isLast = activeStepIndex + 1 >= (activeTotalSteps || 1);
    nextBtn.style.display = 'inline-flex';
    nextBtn.style.alignItems = 'center';
    nextBtn.style.gap = '4px';
    if (isLast) {
      nextBtn.textContent = ot('finishBtn');
    } else {
      const nextSpan = document.createElement('span');
      nextSpan.textContent = ot('nextBtn');
      nextBtn.appendChild(nextSpan);
      nextBtn.insertAdjacentHTML(
        'beforeend',
        '<svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14"/><path d="m12 5 7 7-7 7"/></svg>'
      );
    }
    nextBtn.addEventListener('click', () => {
      chrome.runtime.sendMessage({ type: 'NAVIS_GUIDE_ACTION', action: 'next' });
    });

    actions.appendChild(prevBtn);
    actions.appendChild(nextBtn);
    bubbleEl.appendChild(actions);
  }

  function positionOverlay() {
    if (!hostEl || !spotlightRing || !bubbleEl) return;

    const vw = window.innerWidth;
    const vh = window.innerHeight;

    if (!activeTargetEl || !document.contains(activeTargetEl)) {
      [backdropTop, backdropBottom, backdropLeft, backdropRight].forEach((p) => {
        p.style.display = 'none';
      });
      spotlightRing.style.display = 'none';
      bubbleEl.style.top = '18px';
      bubbleEl.style.left = `${Math.max(12, vw - 344)}px`;
      return;
    }

    const rect = activeTargetEl.getBoundingClientRect();
    if (rect.width === 0 && rect.height === 0) {
      spotlightRing.style.display = 'none';
      [backdropTop, backdropBottom, backdropLeft, backdropRight].forEach((p) => {
        p.style.display = 'none';
      });
      bubbleEl.style.top = '18px';
      bubbleEl.style.left = `${Math.max(12, vw - 344)}px`;
      return;
    }

    const pad = 6;
    const top = Math.max(0, rect.top - pad);
    const left = Math.max(0, rect.left - pad);
    const right = Math.min(vw, rect.right + pad);
    const bottom = Math.min(vh, rect.bottom + pad);
    const width = Math.max(0, right - left);
    const height = Math.max(0, bottom - top);

    [backdropTop, backdropBottom, backdropLeft, backdropRight].forEach((p) => {
      p.style.display = 'block';
    });

    backdropTop.style.cssText = `top:0; left:0; width:${vw}px; height:${top}px;`;
    backdropBottom.style.cssText = `top:${bottom}px; left:0; width:${vw}px; height:${Math.max(0, vh - bottom)}px;`;
    backdropLeft.style.cssText = `top:${top}px; left:0; width:${left}px; height:${height}px;`;
    backdropRight.style.cssText = `top:${top}px; left:${right}px; width:${Math.max(0, vw - right)}px; height:${height}px;`;

    spotlightRing.style.display = 'block';
    spotlightRing.style.top = `${top}px`;
    spotlightRing.style.left = `${left}px`;
    spotlightRing.style.width = `${width}px`;
    spotlightRing.style.height = `${height}px`;

    // Position floating bubble avoiding viewport clipping
    const bubbleRect = bubbleEl.getBoundingClientRect();
    const bw = bubbleRect.width || 320;
    const bh = bubbleRect.height || 170;
    const margin = 12;

    let bTop = bottom + margin;
    if (bTop + bh > vh - margin) {
      const aboveTop = top - bh - margin;
      bTop = aboveTop >= margin ? aboveTop : Math.max(margin, vh - bh - margin);
    }
    let bLeft = left;
    if (bLeft + bw > vw - margin) {
      bLeft = Math.max(margin, vw - bw - margin);
    }
    bubbleEl.style.top = `${bTop}px`;
    bubbleEl.style.left = `${bLeft}px`;
  }

  function scheduleReposition() {
    if (trackingRaf) return;
    trackingRaf = requestAnimationFrame(() => {
      trackingRaf = null;
      positionOverlay();
    });
  }

  function handleTargetInteraction(evt) {
    if (!activeTargetEl || !activeStepData) return;
    if (hostEl && evt.composedPath().includes(hostEl)) return;
    if (evt.target === activeTargetEl || activeTargetEl.contains(evt.target)) {
      if (evt.type === 'change' && ['select', 'input'].includes(activeStepData.action_type)) {
        chrome.runtime.sendMessage({ type: 'NAVIS_TARGET_INTERACTED', selector: activeStepData.selector });
      }
    }
  }

  function highlightStep(step, stepIndex = 0, totalSteps = 1) {
    clearOverlay();
    ensureShadowOverlay();

    activeStepData = step;
    activeStepIndex = stepIndex;
    activeTotalSteps = totalSteps;

    let targetEl = null;
    if (step?.selector) {
      try {
        targetEl = document.querySelector(step.selector);
      } catch {
        targetEl = null;
      }
    }

    if (step?.parent_selectors?.length || targetEl) {
      expandAncestors(step.parent_selectors || [], targetEl);
      if (!targetEl && step?.selector) {
        try {
          targetEl = document.querySelector(step.selector);
        } catch {
          targetEl = null;
        }
      }
    }

    activeTargetEl = targetEl;
    if (activeTargetEl) {
      try {
        activeTargetEl.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'nearest' });
      } catch {
        // ignore
      }
    }

    renderBubbleContent();
    positionOverlay();
    setTimeout(positionOverlay, 280);

    window.addEventListener('scroll', scheduleReposition, true);
    window.addEventListener('resize', scheduleReposition, true);
    document.addEventListener('click', handleTargetInteraction, true);
    document.addEventListener('change', handleTargetInteraction, true);

    if (document.body) {
      mutationObserver = new MutationObserver(scheduleReposition);
      mutationObserver.observe(document.body, { childList: true, subtree: true, attributes: true });
    }
  }

  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (!msg || typeof msg !== 'object') return false;

    if (msg.type === 'NAVIS_SET_LANGUAGE') {
      currentLang = resolveOverlayLang(msg.language);
      if (activeStepData && bubbleEl) {
        renderBubbleContent();
        positionOverlay();
      }
      sendResponse({ ok: true });
      return false;
    }

    if (msg.type === 'NAVIS_HIGHLIGHT_STEP') {
      try {
        highlightStep(msg.step, msg.stepIndex ?? 0, msg.totalSteps ?? 1);
        sendResponse({ ok: true, foundTarget: Boolean(activeTargetEl) });
      } catch (err) {
        sendResponse({ ok: false, error: err?.message || String(err) });
      }
      return false;
    }

    if (msg.type === 'NAVIS_CLEAR_HIGHLIGHT') {
      clearOverlay();
      sendResponse({ ok: true });
      return false;
    }

    if (msg.type === 'NAVIS_APPLY_VALUE') {
      try {
        const el = msg.selector ? document.querySelector(msg.selector) : null;
        if (el) {
          el.scrollIntoView({ behavior: 'smooth', block: 'center' });
        }
        sendResponse(applyValueToElement(el, msg.value, msg.valueLabel));
      } catch (err) {
        sendResponse({ ok: false, error: err?.message || String(err) });
      }
      return false;
    }

    return false;
  });
})();
