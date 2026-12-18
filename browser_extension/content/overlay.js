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
      notFoundWarn: '当前页面未找到目标元素（可能已切换页面或需先展开对应区域）',
      openTargetPageBtn: '前往对应页面',
      scrollToTargetBtn: '滚回目标位置',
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
      notFoundWarn: 'Target element not found on this page (you may have navigated away or need to expand a section)',
      openTargetPageBtn: 'Go to Target Page',
      scrollToTargetBtn: 'Scroll to Target',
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

  let activeTargetEl = null; // underlying control / element for interaction & value fill
  let activeVisualEl = null; // visible on-screen element (e.g. Select2/Chosen wrapper) for spotlight
  let activeStepData = null;
  let activeTotalSteps = 0;
  let activeStepIndex = 0;
  let trackingRaf = null;
  let mutationObserver = null;
  let resizeObserver = null;
  let settleTimers = [];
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
      .warn-box {
        background: #fef3c7;
        border: 1px solid #f59e0b;
        color: #92400e;
        border-radius: 8px;
        padding: 6px 8px;
        margin-bottom: 10px;
        font-size: 12px;
        line-height: 1.45;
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
        .warn-box {
          background: rgba(245, 158, 11, 0.16);
          border-color: rgba(245, 158, 11, 0.5);
          color: #fcd34d;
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
    for (const tid of settleTimers) {
      clearTimeout(tid);
    }
    settleTimers = [];
    if (mutationObserver) {
      mutationObserver.disconnect();
      mutationObserver = null;
    }
    if (resizeObserver) {
      resizeObserver.disconnect();
      resizeObserver = null;
    }
    window.removeEventListener('scroll', scheduleReposition, true);
    window.removeEventListener('resize', scheduleReposition, true);
    document.removeEventListener('click', handleTargetInteraction, true);
    document.removeEventListener('change', handleTargetInteraction, true);

    activeTargetEl = null;
    activeVisualEl = null;
    activeStepData = null;
    restoreExpandedAncestors();

    if (hostEl) {
      hostEl.remove();
      hostEl = null;
      shadowRoot = null;
    }
  }

  function escapeAttrVal(str) {
    return String(str || '').replace(/\\/g, '\\\\').replace(/"/g, '\\"');
  }

  function isVisiblyRendered(el) {
    if (!el || el.nodeType !== 1 || !document.contains(el)) return false;
    if (el.closest && el.closest(`#${HOST_ID}`)) return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
      return false;
    }
    const rect = el.getBoundingClientRect();
    return rect.width > 2 && rect.height > 2;
  }

  /**
   * Resolve the on-screen visual box for an element.
   * For hidden underlying controls (Select2, Chosen, Bootstrap-Select, TomSelect,
   * ElementUI, AntD, custom checkbox/radio/file inputs), returns the visible UI wrapper
   * while keeping `activeTargetEl` pointed at the real form control for value filling.
   */
  function resolveVisualTarget(el) {
    if (!el || el.nodeType !== 1 || !document.contains(el)) return null;
    if (isVisiblyRendered(el) && !el.classList?.contains('select2-hidden-accessible')) {
      return el;
    }

    // 1. Direct sibling wrappers (Select2, Chosen, TomSelect, NiceSelect, Selectize, Choices)
    const wrapperSelector =
      '.select2, .select2-container, .chosen-container, .ts-wrapper, .nice-select, .selectize-control, .choices, .bootstrap-select';
    let sib = el.nextElementSibling;
    for (let i = 0; i < 3 && sib; i++, sib = sib.nextElementSibling) {
      if (sib.matches?.(wrapperSelector) && isVisiblyRendered(sib)) {
        return sib;
      }
    }

    // 2. ID-based Select2 / Chosen / <label for="..."> links
    if (el.id) {
      try {
        const chosen = document.getElementById(`${el.id}_chosen`);
        if (isVisiblyRendered(chosen)) return chosen;

        const s2 = document
          .querySelector(`[aria-labelledby="select2-${escapeAttrVal(el.id)}-container"]`)
          ?.closest('.select2-container');
        if (isVisiblyRendered(s2)) return s2;

        const lbl = document.querySelector(`label[for="${escapeAttrVal(el.id)}"]`);
        if (isVisiblyRendered(lbl)) return lbl;
      } catch {
        // ignore
      }
    }

    // 3. Ancestor component wrappers (Bootstrap-Select, ElementUI, AntD, Vue-Select, custom checkbox)
    const ancWrap = el.closest?.(
      '.bootstrap-select, .choices, .selectize-control, .ts-wrapper, .el-select, .ant-select, .v-select, .multiselect, .el-checkbox, .ant-checkbox-wrapper, .custom-control, .form-check'
    );
    if (isVisiblyRendered(ancWrap)) return ancWrap;

    // 4. Parent-scoped Select2/Chosen sibling wrapper
    if (el.parentElement) {
      const siblingWrap = el.parentElement.querySelector(
        ':scope > .select2-container, :scope > .chosen-container, :scope > .ts-wrapper, :scope > .dropdown-toggle'
      );
      if (isVisiblyRendered(siblingWrap)) return siblingWrap;
    }

    // 5. Reasonable visible form field container (never a full-page wrapper)
    const fieldWrap = el.closest?.('.input-group, .form-group, .form-item, .field, label');
    if (isVisiblyRendered(fieldWrap)) {
      const r = fieldWrap.getBoundingClientRect();
      if (r.width <= window.innerWidth * 0.75 && r.height <= window.innerHeight * 0.45) {
        return fieldWrap;
      }
    }

    return null;
  }

  function normText(s) {
    return String(s || '')
      .replace(/\s+/g, ' ')
      .trim()
      .toLowerCase();
  }

  function getLabelTextForControl(el) {
    if (!el) return '';
    const parts = [];
    if (el.id) {
      try {
        const lbl = document.querySelector(`label[for="${escapeAttrVal(el.id)}"]`);
        if (lbl) parts.push(lbl.textContent || '');
      } catch {
        // ignore
      }
    }
    const wrapLbl = el.closest?.('label');
    if (wrapLbl) parts.push(wrapLbl.textContent || '');
    parts.push(el.getAttribute?.('aria-label') || '');
    parts.push(el.getAttribute?.('placeholder') || '');
    parts.push(el.getAttribute?.('title') || '');
    parts.push(el.getAttribute?.('name') || '');
    parts.push(el.id || '');
    const td = el.closest?.('td');
    if (td?.previousElementSibling) parts.push(td.previousElementSibling.textContent || '');
    const fg = el.closest?.('.form-group, .form-item, .field');
    const fgLbl = fg?.querySelector?.('label, .control-label, .field-label');
    if (fgLbl) parts.push(fgLbl.textContent || '');
    return normText(parts.join(' '));
  }

  function extractSelectorHints(selector) {
    const raw = String(selector || '');
    const hints = { id: '', name: '', testId: '', href: '', tag: '' };
    const idMatch = /#([A-Za-z0-9_\\:-]+)/.exec(raw);
    if (idMatch) hints.id = idMatch[1].replace(/\\/g, '');
    const nameMatch = /\[name=["']?([^"'\]]+)["']?\]/i.exec(raw);
    if (nameMatch) hints.name = nameMatch[1].replace(/\\/g, '');
    const testMatch = /\[data-test(?:id)?=["']?([^"'\]]+)["']?\]/i.exec(raw);
    if (testMatch) hints.testId = testMatch[1].replace(/\\/g, '');
    const hrefMatch = /\[href=["']?([^"'\]]+)["']?\]/i.exec(raw);
    if (hrefMatch) hints.href = hrefMatch[1].replace(/\\/g, '');
    const tagMatch = /(?:^|[\s>+~])(select|input|textarea|button|a)(?=[#.\[:\s]|$)/i.exec(raw);
    if (tagMatch) hints.tag = tagMatch[1].toLowerCase();
    return hints;
  }

  /**
   * Multi-stage target element resolver:
   * 1) Exact CSS selector via querySelectorAll -> prefers visibly rendered match over hidden mobile/modal duplicates.
   * 2) Attribute & label/placeholder/option/href fuzzy scoring across visible elements.
   * Returns { controlEl, visualEl }.
   */
  function resolveElementSmart(step) {
    if (!step || typeof step !== 'object') return { controlEl: null, visualEl: null };
    const selector = String(step.selector || '').trim();

    // Stage 1: Exact CSS selector (prefer visible match if multiple elements match)
    if (selector) {
      try {
        const matches = Array.from(document.querySelectorAll(selector)).filter(
          (el) => !el.closest?.(`#${HOST_ID}`)
        );
        if (matches.length > 0) {
          for (const cand of matches) {
            const vis = resolveVisualTarget(cand);
            if (vis) return { controlEl: cand, visualEl: vis };
          }
          // Matched only hidden element(s): return first so expandAncestors can reveal dropdown menus
          return { controlEl: matches[0], visualEl: null };
        }
      } catch {
        // Invalid CSS selector -> proceed to Stage 2
      }
    }

    // Stage 2: Structured hints from selector + step metadata (field_label / title / value_label / href)
    const hints = extractSelectorHints(selector);
    const labelHint = normText(step.field_label || step.title || '');
    const valHint = normText(step.value_label || step.value || '');
    const targetUrl = String(step.target_url || step.url || hints.href || '').trim();

    // Direct ID / name / testid lookup (even if selector chain had stale :nth-of-type)
    if (hints.id) {
      const byId = document.getElementById(hints.id);
      const vis = resolveVisualTarget(byId);
      if (byId && vis) return { controlEl: byId, visualEl: vis };
    }
    if (hints.name) {
      try {
        const byName = Array.from(
          document.querySelectorAll(`[name="${escapeAttrVal(hints.name)}"]`)
        ).filter((el) => !el.closest?.(`#${HOST_ID}`));
        for (const cand of byName) {
          const vis = resolveVisualTarget(cand);
          if (vis) return { controlEl: cand, visualEl: vis };
        }
      } catch {
        // ignore
      }
    }

    // Fuzzy candidate scoring among visible interactive controls/links
    const isNavAction =
      ['click', 'navigate'].includes(String(step.action_type || '').toLowerCase()) ||
      hints.tag === 'a' ||
      Boolean(targetUrl);
    const candidateSel = isNavAction
      ? 'a[href], button, [role="menuitem"], [role="button"], summary'
      : 'select, input:not([type="hidden"]), textarea, button';

    const candidates = Array.from(document.querySelectorAll(candidateSel)).filter(
      (el) => !el.closest?.(`#${HOST_ID}`)
    );

    let best = null;
    let bestScore = 0;
    for (const cand of candidates) {
      const vis = resolveVisualTarget(cand);
      if (!vis) continue;
      let score = 0;
      const tag = cand.tagName.toLowerCase();
      if (hints.tag && tag === hints.tag) score += 15;

      if (isNavAction) {
        const href = cand.getAttribute('href') || '';
        const text = normText(cand.innerText || cand.textContent || cand.getAttribute('aria-label'));
        if (targetUrl && href) {
          try {
            const aPath = new URL(href, window.location.href).pathname.replace(/\/+$/, '');
            const bPath = new URL(targetUrl, window.location.href).pathname.replace(/\/+$/, '');
            if (aPath && bPath && aPath === bPath) score += 90;
          } catch {
            if (href === targetUrl) score += 85;
          }
        }
        if (labelHint && text) {
          if (text === labelHint) score += 75;
          else if (labelHint.length >= 3 && (text.includes(labelHint) || labelHint.includes(text))) {
            score += 45;
          }
        }
      } else {
        const candLabel = getLabelTextForControl(cand);
        const ph = normText(cand.getAttribute('placeholder'));
        const nm = normText(cand.getAttribute('name') || cand.id);
        if (labelHint) {
          if (ph && (ph === labelHint || (labelHint.length >= 4 && ph.includes(labelHint)))) score += 80;
          if (nm && (nm === labelHint || (labelHint.length >= 4 && nm.includes(labelHint)))) score += 75;
          if (candLabel && labelHint.length >= 3 && candLabel.includes(labelHint)) score += 60;
        }
        if (tag === 'select' && valHint) {
          const matchedOpt = findSelectOption(cand, step.value, step.value_label);
          if (matchedOpt) score += 45;
        }
      }

      if (score > bestScore) {
        bestScore = score;
        best = { controlEl: cand, visualEl: vis };
      }
    }

    // Require strong confidence (>= 60) so we never highlight a wrong element on a different page
    if (best && bestScore >= 60) {
      return best;
    }

    return { controlEl: null, visualEl: null };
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
      if (el.multiple) {
        const rawTokens = String(valueLabel || value || '')
          .split(/[;,\n]+/)
          .map((s) => s.trim())
          .filter(Boolean);
        const tokens = rawTokens.length > 0 ? rawTokens : [String(value || '').trim()].filter(Boolean);
        const matchedLabels = [];
        for (const tok of tokens) {
          const m = findSelectOption(el, tok, tok);
          if (m) {
            m.selected = true;
            matchedLabels.push(m.textContent.trim() || m.value);
          }
        }
        if (matchedLabels.length === 0) {
          return { ok: false, error: ot('errOptionNotFound', { val: String(valueLabel || value || '') }) };
        }
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
        el.dispatchEvent(new CustomEvent('select2:select', { bubbles: true }));
        el.dispatchEvent(new CustomEvent('chosen:updated', { bubbles: true }));
        const label = matchedLabels.join(', ');
        showToast(ot('toastSelected', { label }));
        return { ok: true, applied: matchedLabels, label };
      }

      const matched = findSelectOption(el, value, valueLabel);
      if (!matched) {
        return { ok: false, error: ot('errOptionNotFound', { val: String(valueLabel || value || '') }) };
      }
      el.value = matched.value;
      matched.selected = true;
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
      el.dispatchEvent(new CustomEvent('select2:select', { bubbles: true }));
      el.dispatchEvent(new CustomEvent('chosen:updated', { bubbles: true }));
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
      try {
        el.focus();
      } catch {
        // ignore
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
      el.dispatchEvent(new KeyboardEvent('keyup', { bubbles: true, key: 'Enter' }));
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

    if (!activeVisualEl || !document.contains(activeVisualEl)) {
      const warnBox = document.createElement('div');
      warnBox.className = 'warn-box';
      warnBox.textContent = ot('notFoundWarn');
      const targetUrl = String(activeStepData.target_url || activeStepData.url || '').trim();
      if (targetUrl && /^https?:/i.test(targetUrl)) {
        const goBtn = document.createElement('button');
        goBtn.className = 'btn btn-primary';
        goBtn.style.marginTop = '6px';
        goBtn.style.display = 'inline-block';
        goBtn.textContent = ot('openTargetPageBtn');
        goBtn.addEventListener('click', () => {
          window.location.href = targetUrl;
        });
        warnBox.appendChild(document.createElement('br'));
        warnBox.appendChild(goBtn);
      }
      bubbleEl.appendChild(warnBox);
    }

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

  function computeBubblePosition(rect, vw, vh, bw, bh, margin = 12) {
    const candidates = [
      // Below target
      { top: rect.bottom + margin, left: Math.min(Math.max(margin, rect.left), Math.max(margin, vw - bw - margin)) },
      // Above target
      { top: rect.top - bh - margin, left: Math.min(Math.max(margin, rect.left), Math.max(margin, vw - bw - margin)) },
      // Right of target
      { top: Math.min(Math.max(margin, rect.top), Math.max(margin, vh - bh - margin)), left: rect.right + margin },
      // Left of target
      { top: Math.min(Math.max(margin, rect.top), Math.max(margin, vh - bh - margin)), left: rect.left - bw - margin },
    ];

    const fitsViewport = (c) =>
      c.top >= margin && c.left >= margin && c.top + bh <= vh - margin && c.left + bw <= vw - margin;
    const overlapArea = (c) => {
      const ix = Math.max(0, Math.min(c.left + bw, rect.right) - Math.max(c.left, rect.left));
      const iy = Math.max(0, Math.min(c.top + bh, rect.bottom) - Math.max(c.top, rect.top));
      return ix * iy;
    };

    for (const c of candidates) {
      if (fitsViewport(c) && overlapArea(c) === 0) {
        return c;
      }
    }

    // Fallback: clamp candidates inside viewport and pick least overlap with target
    let best = null;
    let bestOverlap = Infinity;
    for (const c of candidates) {
      const clamped = {
        top: Math.min(Math.max(margin, c.top), Math.max(margin, vh - bh - margin)),
        left: Math.min(Math.max(margin, c.left), Math.max(margin, vw - bw - margin)),
      };
      const ov = overlapArea(clamped);
      if (ov < bestOverlap) {
        bestOverlap = ov;
        best = clamped;
      }
    }
    return best || { top: margin, left: Math.max(margin, vw - bw - margin) };
  }

  function positionOverlay() {
    if (!hostEl || !spotlightRing || !bubbleEl) return;

    const vw = window.innerWidth;
    const vh = window.innerHeight;

    // Re-resolve visual target if DOM dynamically wrapped/re-rendered the control
    if (activeTargetEl && (!activeVisualEl || !isVisiblyRendered(activeVisualEl))) {
      activeVisualEl = resolveVisualTarget(activeTargetEl);
    }

    const visualEl = activeVisualEl;
    if (!visualEl || !document.contains(visualEl)) {
      [backdropTop, backdropBottom, backdropLeft, backdropRight].forEach((p) => {
        p.style.display = 'none';
      });
      spotlightRing.style.display = 'none';
      bubbleEl.style.top = '18px';
      bubbleEl.style.left = `${Math.max(12, vw - 344)}px`;
      return;
    }

    const rect = visualEl.getBoundingClientRect();
    const outOfView =
      rect.width <= 2 ||
      rect.height <= 2 ||
      rect.bottom <= 4 ||
      rect.top >= vh - 4 ||
      rect.right <= 4 ||
      rect.left >= vw - 4;

    if (outOfView) {
      spotlightRing.style.display = 'none';
      [backdropTop, backdropBottom, backdropLeft, backdropRight].forEach((p) => {
        p.style.display = 'none';
      });
      const bubbleRect = bubbleEl.getBoundingClientRect();
      const bw = bubbleRect.width || 320;
      const bh = bubbleRect.height || 170;
      bubbleEl.style.top = `${Math.max(12, vh - bh - 18)}px`;
      bubbleEl.style.left = `${Math.max(12, vw - bw - 18)}px`;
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

    const bubbleRect = bubbleEl.getBoundingClientRect();
    const bw = bubbleRect.width || 320;
    const bh = bubbleRect.height || 170;
    const pos = computeBubblePosition({ top, left, right, bottom }, vw, vh, bw, bh, 12);
    bubbleEl.style.top = `${pos.top}px`;
    bubbleEl.style.left = `${pos.left}px`;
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

    let { controlEl, visualEl } = resolveElementSmart(step);

    if (step?.parent_selectors?.length || (controlEl && !visualEl)) {
      expandAncestors(step.parent_selectors || [], controlEl);
      const retried = resolveElementSmart(step);
      if (retried.visualEl) {
        controlEl = retried.controlEl;
        visualEl = retried.visualEl;
      } else if (controlEl) {
        visualEl = resolveVisualTarget(controlEl);
      }
    }

    activeTargetEl = controlEl;
    activeVisualEl = visualEl;
    if (activeVisualEl) {
      try {
        activeVisualEl.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'nearest' });
      } catch {
        // ignore
      }
    }

    renderBubbleContent();
    positionOverlay();
    // Multiple settle ticks track smooth-scroll deceleration & async widget layout
    settleTimers = [120, 350, 680].map((ms) => setTimeout(positionOverlay, ms));

    window.addEventListener('scroll', scheduleReposition, true);
    window.addEventListener('resize', scheduleReposition, true);
    document.addEventListener('click', handleTargetInteraction, true);
    document.addEventListener('change', handleTargetInteraction, true);

    if (typeof ResizeObserver !== 'undefined' && activeVisualEl) {
      try {
        resizeObserver = new ResizeObserver(scheduleReposition);
        resizeObserver.observe(activeVisualEl);
      } catch {
        // ignore
      }
    }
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

    if (msg.type === 'NAVIS_PROBE_TARGET') {
      try {
        const res = resolveElementSmart(msg.step || {});
        sendResponse({ ok: true, foundTarget: Boolean(res.visualEl || res.controlEl) });
      } catch {
        sendResponse({ ok: false, foundTarget: false });
      }
      return false;
    }

    if (msg.type === 'NAVIS_HIGHLIGHT_STEP') {
      try {
        highlightStep(msg.step, msg.stepIndex ?? 0, msg.totalSteps ?? 1);
        sendResponse({ ok: true, foundTarget: Boolean(activeVisualEl) });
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
        const { controlEl, visualEl } = resolveElementSmart({
          selector: msg.selector,
          field_label: msg.fieldLabel || msg.title || '',
          value: msg.value,
          value_label: msg.valueLabel || '',
        });
        const scrollTarget = visualEl || controlEl;
        if (scrollTarget) {
          scrollTarget.scrollIntoView({ behavior: 'smooth', block: 'center' });
        }
        sendResponse(applyValueToElement(controlEl, msg.value, msg.valueLabel));
      } catch (err) {
        sendResponse({ ok: false, error: err?.message || String(err) });
      }
      return false;
    }

    return false;
  });
})();
