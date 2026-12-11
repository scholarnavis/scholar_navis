// In-page & iframe DOM Inspector (runs in all_frames: true)

(function initNavisDomInspector() {
  if (window.__NAVIS_DOM_INSPECTOR_LOADED__) return;
  window.__NAVIS_DOM_INSPECTOR_LOADED__ = true;

  const IGNORED_TAGS = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'SVG', 'PATH', 'TEMPLATE']);

  function cleanText(str, maxLen = 140) {
    const s = String(str || '').replace(/\s+/g, ' ').trim();
    return s.length > maxLen ? `${s.slice(0, maxLen - 1)}…` : s;
  }

  function isElementHidden(el) {
    if (!el || el.nodeType !== 1) return true;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
      return true;
    }
    const rect = el.getBoundingClientRect();
    return rect.width === 0 && rect.height === 0;
  }

  function cssEscape(str) {
    if (typeof CSS !== 'undefined' && typeof CSS.escape === 'function') {
      return CSS.escape(str);
    }
    return String(str).replace(/([^\w-])/g, '\\$1');
  }

  function isUniqueSelector(selector) {
    try {
      return document.querySelectorAll(selector).length === 1;
    } catch {
      return false;
    }
  }

  function buildUniqueSelector(el) {
    if (!el || el.nodeType !== 1) return '';
    if (el.id) {
      const idSel = `#${cssEscape(el.id)}`;
      if (isUniqueSelector(idSel)) return idSel;
    }

    const tag = el.tagName.toLowerCase();
    const nameAttr = el.getAttribute('name');
    if (nameAttr) {
      const nameSel = `${tag}[name="${cssEscape(nameAttr)}"]`;
      if (isUniqueSelector(nameSel)) return nameSel;
    }

    const testId = el.getAttribute('data-testid') || el.getAttribute('data-test');
    if (testId) {
      const testSel = `[data-testid="${cssEscape(testId)}"]`;
      if (isUniqueSelector(testSel)) return testSel;
    }

    if (tag === 'a') {
      const href = el.getAttribute('href');
      if (href && href !== '#' && !href.startsWith('javascript:') && href.length < 180) {
        const safeHref = href.replace(/\\/g, '\\\\').replace(/"/g, '\\"');
        const hrefSel = `a[href="${safeHref}"]`;
        if (isUniqueSelector(hrefSel)) return hrefSel;
      }
    }

    const parts = [];
    let cur = el;
    while (cur && cur.nodeType === 1 && cur !== document.documentElement) {
      let part = cur.tagName.toLowerCase();
      if (cur.id && cur !== el) {
        const anchorSel = `#${cssEscape(cur.id)}`;
        if (isUniqueSelector(anchorSel)) {
          parts.unshift(anchorSel);
          break;
        }
      }
      const parent = cur.parentElement;
      if (parent) {
        const sameTagSiblings = Array.from(parent.children).filter(
          (child) => child.tagName === cur.tagName
        );
        if (sameTagSiblings.length > 1) {
          const idx = sameTagSiblings.indexOf(cur) + 1;
          part += `:nth-of-type(${idx})`;
        }
      }
      parts.unshift(part);
      const joined = parts.join(' > ');
      if (isUniqueSelector(joined)) return joined;
      cur = parent;
    }
    return parts.join(' > ');
  }

  function resolveFieldLabel(el) {
    if (!el) return '';
    if (el.id) {
      try {
        const lbl = document.querySelector(`label[for="${cssEscape(el.id)}"]`);
        if (lbl) {
          const t = cleanText(lbl.innerText || lbl.textContent);
          if (t) return t;
        }
      } catch {
        // ignore invalid escape
      }
    }

    const wrapLabel = el.closest('label');
    if (wrapLabel) {
      const clone = wrapLabel.cloneNode(true);
      clone.querySelectorAll('select, input, textarea').forEach((n) => n.remove());
      const t = cleanText(clone.textContent);
      if (t) return t;
    }

    const aria = el.getAttribute('aria-label') || el.getAttribute('title');
    if (aria) return cleanText(aria);

    const labelledBy = el.getAttribute('aria-labelledby');
    if (labelledBy) {
      const ref = document.getElementById(labelledBy.split(/\s+/)[0]);
      if (ref) {
        const t = cleanText(ref.innerText || ref.textContent);
        if (t) return t;
      }
    }

    // Bioinformatics table/Drupal/Tripal layouts: check preceding cell or sibling label
    const td = el.closest('td');
    if (td) {
      const prevCell = td.previousElementSibling;
      if (prevCell) {
        const t = cleanText(prevCell.innerText || prevCell.textContent);
        if (t && t.length <= 80) return t;
      }
    }

    const prev = el.previousElementSibling;
    if (prev && ['LABEL', 'SPAN', 'STRONG', 'B', 'DIV', 'P'].includes(prev.tagName)) {
      const t = cleanText(prev.innerText || prev.textContent);
      if (t && t.length <= 80) return t;
    }

    const parentWrapper = el.closest('.form-item, .form-group, .field, .control-group');
    if (parentWrapper) {
      const lbl = parentWrapper.querySelector('label, .control-label, .field-label');
      if (lbl) {
        const t = cleanText(lbl.innerText || lbl.textContent);
        if (t && t.length <= 80) return t;
      }
    }

    return cleanText(el.getAttribute('placeholder') || el.getAttribute('name') || el.id || '');
  }

  function findAncestorMenuTriggers(linkEl) {
    const triggers = [];
    let li = linkEl.closest('li');
    while (li) {
      const parentLi = li.parentElement?.closest('li');
      if (parentLi) {
        const trigger =
          parentLi.querySelector(':scope > a, :scope > button, :scope > [role="menuitem"], :scope > span') ||
          parentLi;
        if (trigger && trigger !== linkEl) {
          const sel = buildUniqueSelector(trigger);
          const label = cleanText(trigger.innerText || trigger.textContent, 50);
          if (sel) triggers.unshift({ selector: sel, label });
        }
      }
      li = parentLi;
    }

    // Also handle <details> / Bootstrap dropdown ancestors
    const details = linkEl.closest('details');
    if (details && !details.open) {
      const summary = details.querySelector(':scope > summary');
      if (summary) {
        const sel = buildUniqueSelector(summary);
        if (sel) triggers.unshift({ selector: sel, label: cleanText(summary.textContent, 50) });
      }
    }

    const dropdownMenu = linkEl.closest('.dropdown-menu, [role="menu"]');
    if (dropdownMenu && dropdownMenu.parentElement) {
      const toggle = dropdownMenu.parentElement.querySelector(
        '[data-toggle="dropdown"], [data-bs-toggle="dropdown"], .dropdown-toggle, [aria-expanded]'
      );
      if (toggle && toggle !== linkEl) {
        const sel = buildUniqueSelector(toggle);
        if (sel && !triggers.some((t) => t.selector === sel)) {
          triggers.unshift({ selector: sel, label: cleanText(toggle.textContent, 50) });
        }
      }
    }

    return triggers;
  }

  function extractMenus() {
    const containerSelectors = [
      'nav',
      'header',
      '[role="navigation"]',
      '[role="menubar"]',
      '[role="menu"]',
      '.navbar',
      '.nav',
      '.menu',
      '.menubar',
      '.sidebar',
      '.toolbar',
      '#nav',
      '#navbar',
      '#menu',
      '#main-menu',
    ];
    const containers = Array.from(document.querySelectorAll(containerSelectors.join(',')));
    // Deduplicate nested containers and fall back to top-level <ul> with nested <ul> if no explicit nav
    const anchors = new Set();
    for (const c of containers) {
      if (c.closest('#navis-guide-shadow-host')) continue;
      c.querySelectorAll('a[href], button[aria-expanded], [role="menuitem"]').forEach((el) =>
        anchors.add(el)
      );
    }

    if (anchors.size < 5) {
      document.querySelectorAll('ul ul a[href]').forEach((a) => anchors.add(a));
    }

    const seen = new Set();
    const menuItems = [];
    const seedLinks = [];

    for (const el of anchors) {
      if (IGNORED_TAGS.has(el.tagName)) continue;
      const label = cleanText(
        el.innerText || el.textContent || el.getAttribute('aria-label') || el.getAttribute('title'),
        100
      );
      if (!label) continue;

      let href = '';
      if (el.tagName === 'A') {
        const rawHref = el.getAttribute('href') || '';
        if (rawHref && !rawHref.startsWith('#') && !rawHref.startsWith('javascript:')) {
          try {
            const resolved = new URL(rawHref, window.location.href);
            resolved.hash = '';
            href = resolved.href;
          } catch {
            href = '';
          }
        }
      }

      const ancestorTriggers = findAncestorMenuTriggers(el);
      const trailLabels = ancestorTriggers.map((t) => t.label).filter(Boolean);
      if (!trailLabels.includes(label)) trailLabels.push(label);
      const menuPath = trailLabels.join(' > ');
      const selector = buildUniqueSelector(el);
      if (!selector) continue;

      const dedupeKey = `${selector}::${href}`;
      if (seen.has(dedupeKey)) continue;
      seen.add(dedupeKey);

      const isHidden = isElementHidden(el);
      menuItems.push({
        label,
        menuPath,
        href,
        selector,
        parentSelectors: ancestorTriggers.map((t) => t.selector),
        isHidden,
      });

      if (href) {
        seedLinks.push({ url: href, text: label, menuPath, inNav: true });
      }
      if (menuItems.length >= 140) break;
    }

    return { menuItems, seedLinks };
  }

  function serializeFormControls(rootEl) {
    const selects = [];
    const inputs = [];
    const buttons = [];

    rootEl.querySelectorAll('select').forEach((sel) => {
      const options = Array.from(sel.options || [])
        .slice(0, 80)
        .map((opt) => ({
          value: opt.value,
          text: cleanText(opt.textContent, 120),
          selected: opt.selected,
          group:
            opt.parentElement?.tagName === 'OPTGROUP'
              ? cleanText(opt.parentElement.label, 60)
              : undefined,
        }));
      selects.push({
        label: resolveFieldLabel(sel),
        name: sel.name || '',
        id: sel.id || '',
        selector: buildUniqueSelector(sel),
        multiple: Boolean(sel.multiple),
        currentValue: sel.value || '',
        totalOptions: sel.options ? sel.options.length : options.length,
        options,
      });
    });

    rootEl.querySelectorAll('input, textarea').forEach((inp) => {
      const type = (inp.getAttribute('type') || inp.tagName).toLowerCase();
      if (type === 'hidden') return;
      if (type === 'submit' || type === 'button' || type === 'reset') {
        buttons.push({
          text: cleanText(inp.value || inp.getAttribute('aria-label') || type, 60),
          selector: buildUniqueSelector(inp),
        });
        return;
      }
      inputs.push({
        tag: inp.tagName.toLowerCase(),
        type,
        label: resolveFieldLabel(inp),
        name: inp.name || '',
        id: inp.id || '',
        placeholder: cleanText(inp.getAttribute('placeholder'), 80),
        value: type === 'password' ? '' : cleanText(inp.value, 80),
        checked: type === 'checkbox' || type === 'radio' ? Boolean(inp.checked) : undefined,
        selector: buildUniqueSelector(inp),
      });
    });

    rootEl.querySelectorAll('button').forEach((btn) => {
      const txt = cleanText(
        btn.innerText || btn.textContent || btn.getAttribute('aria-label') || btn.getAttribute('title'),
        60
      );
      if (txt) {
        buttons.push({
          text: txt,
          selector: buildUniqueSelector(btn),
        });
      }
    });

    return { selects, inputs, buttons };
  }

  function extractForms() {
    const forms = [];
    const coveredElements = new Set();

    document.querySelectorAll('form').forEach((formEl) => {
      if (formEl.closest('#navis-guide-shadow-host')) return;
      const serialized = serializeFormControls(formEl);
      formEl.querySelectorAll('select, input, textarea, button').forEach((el) => coveredElements.add(el));
      if (
        serialized.selects.length === 0 &&
        serialized.inputs.length === 0 &&
        serialized.buttons.length === 0
      ) {
        return;
      }
      forms.push({
        action: formEl.action || window.location.href,
        method: (formEl.method || 'GET').toUpperCase(),
        id: formEl.id || '',
        selector: buildUniqueSelector(formEl),
        ...serialized,
      });
    });

    // Capture standalone <select> / search <input> elements outside <form> (common in React/Vue apps)
    const orphanRoot = document.createElement('div');
    const orphanSelects = [];
    const orphanInputs = [];
    const orphanButtons = [];

    document.querySelectorAll('select').forEach((sel) => {
      if (!coveredElements.has(sel) && !sel.closest('#navis-guide-shadow-host')) {
        orphanSelects.push(sel);
      }
    });
    document.querySelectorAll('input[type="search"], input[type="text"], textarea').forEach((inp) => {
      if (!coveredElements.has(inp) && !inp.closest('#navis-guide-shadow-host') && !isElementHidden(inp)) {
        orphanInputs.push(inp);
      }
    });
    if (orphanSelects.length > 0 || orphanInputs.length > 0) {
      const selects = orphanSelects.slice(0, 20).map((sel) => ({
        label: resolveFieldLabel(sel),
        name: sel.name || '',
        id: sel.id || '',
        selector: buildUniqueSelector(sel),
        multiple: Boolean(sel.multiple),
        currentValue: sel.value || '',
        totalOptions: sel.options ? sel.options.length : 0,
        options: Array.from(sel.options || [])
          .slice(0, 80)
          .map((opt) => ({
            value: opt.value,
            text: cleanText(opt.textContent, 120),
            selected: opt.selected,
          })),
      }));
      const inputs = orphanInputs.slice(0, 15).map((inp) => ({
        tag: inp.tagName.toLowerCase(),
        type: (inp.getAttribute('type') || inp.tagName).toLowerCase(),
        label: resolveFieldLabel(inp),
        name: inp.name || '',
        id: inp.id || '',
        placeholder: cleanText(inp.getAttribute('placeholder'), 80),
        value: cleanText(inp.value, 80),
        selector: buildUniqueSelector(inp),
      }));
      forms.push({
        action: window.location.href,
        method: 'GET',
        id: 'standalone-controls',
        selector: 'body',
        selects,
        inputs,
        buttons: orphanButtons,
      });
    }
    orphanRoot.remove();

    return forms;
  }

  function extractHeadings() {
    const res = [];
    document.querySelectorAll('h1, h2, h3').forEach((h) => {
      if (h.closest('#navis-guide-shadow-host')) return;
      const text = cleanText(h.innerText || h.textContent, 120);
      if (text) {
        res.push({
          level: h.tagName.toLowerCase(),
          text,
          selector: buildUniqueSelector(h),
        });
      }
    });
    return res.slice(0, 25);
  }

  function extractStandaloneControls() {
    const controls = [];
    const seen = new Set();
    document
      .querySelectorAll('[role="tab"], .nav-tabs a, .tabs a, button, a.btn, input[type="submit"]')
      .forEach((el) => {
        if (el.closest('#navis-guide-shadow-host') || el.closest('form') || isElementHidden(el)) return;
        const text = cleanText(el.innerText || el.textContent || el.value || el.getAttribute('aria-label'), 70);
        if (!text) return;
        const selector = buildUniqueSelector(el);
        if (!selector || seen.has(selector)) return;
        seen.add(selector);
        controls.push({
          tag: el.tagName.toLowerCase(),
          text,
          href: el.tagName === 'A' ? el.href || '' : '',
          selector,
        });
      });
    return controls.slice(0, 40);
  }

  function collectSnapshot() {
    const { menuItems, seedLinks } = extractMenus();
    // Collect any same-origin visible links if nav was sparse
    if (seedLinks.length < 15) {
      document.querySelectorAll('a[href]').forEach((a) => {
        if (seedLinks.length >= 60 || a.closest('#navis-guide-shadow-host')) return;
        const raw = a.getAttribute('href') || '';
        if (!raw || raw.startsWith('#') || raw.startsWith('javascript:')) return;
        try {
          const u = new URL(raw, window.location.href);
          u.hash = '';
          if (u.origin === window.location.origin) {
            const text = cleanText(a.innerText || a.textContent || a.title, 90);
            if (text && !seedLinks.some((s) => s.url === u.href)) {
              seedLinks.push({ url: u.href, text, inNav: false });
            }
          }
        } catch {
          // ignore
        }
      });
    }

    return {
      url: window.location.href,
      title: cleanText(document.title, 150),
      isTopFrame: window.top === window,
      headings: extractHeadings(),
      menus: menuItems,
      forms: extractForms(),
      controls: extractStandaloneControls(),
      seedLinks,
    };
  }

  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (!msg || typeof msg !== 'object') return false;
    if (msg.type === 'NAVIS_PING') {
      sendResponse({ ok: true, url: window.location.href });
      return false;
    }
    if (msg.type === 'NAVIS_INSPECT_DOM') {
      try {
        sendResponse({ ok: true, snapshot: collectSnapshot() });
      } catch (err) {
        sendResponse({ ok: false, error: err?.message || String(err) });
      }
      return false;
    }
    return false;
  });
})();
