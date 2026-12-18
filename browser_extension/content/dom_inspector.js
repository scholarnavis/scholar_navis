// In-page & iframe DOM Inspector (runs in all_frames: true)

(function initNavisDomInspector() {
  if (window.__NAVIS_DOM_INSPECTOR_LOADED__) return;
  window.__NAVIS_DOM_INSPECTOR_LOADED__ = true;

  const IGNORED_TAGS = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'SVG', 'PATH', 'TEMPLATE']);
  const DOWNLOAD_EXT_RE =
    /\.(fasta|fa|fna|faa|ffn|fastq|fq|gff|gff3|gtf|vcf|bcf|bam|sam|bed|bigwig|bw|bedgraph|tsv|csv|txt|json|jsonl|xml|yaml|yml|nwk|newick|xls|xlsx|tar\.gz|tgz|tar\.bz2|gz|zip|bz2|pdf)(?:[?#]|$)/i;
  const DOWNLOAD_HINT_RE = /\b(download|export|fasta|gff|gff3|tsv|csv|vcf|bed|genbank|raw|supplementary)\b|下载|导出/i;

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
    if (rect.width <= 1 && rect.height <= 1) return true;
    return false;
  }

  function escapeAttrValue(str) {
    return String(str || '').replace(/\\/g, '\\\\').replace(/"/g, '\\"');
  }

  function findCustomControlWrapper(el) {
    if (!el || el.nodeType !== 1) return null;
    const next = el.nextElementSibling;
    if (
      next &&
      next.matches(
        '.select2, .select2-container, .chosen-container, .ts-wrapper, .nice-select, .selectize-control, .choices, .bootstrap-select'
      ) &&
      !isElementHidden(next)
    ) {
      return next;
    }
    if (el.id) {
      try {
        const chosen = document.getElementById(`${el.id}_chosen`);
        if (chosen && !isElementHidden(chosen)) return chosen;
        const s2 = document
          .querySelector(`[aria-labelledby="select2-${escapeAttrValue(el.id)}-container"]`)
          ?.closest('.select2-container');
        if (s2 && !isElementHidden(s2)) return s2;
        const lbl = document.querySelector(`label[for="${escapeAttrValue(el.id)}"]`);
        if (lbl && !isElementHidden(lbl) && el.tagName === 'INPUT') return lbl;
      } catch {
        // ignore
      }
    }
    const parentWrap = el.closest(
      '.bootstrap-select, .choices, .selectize-control, .ts-wrapper, .el-select, .ant-select, .v-select, .multiselect, .custom-control'
    );
    if (parentWrap && !isElementHidden(parentWrap)) return parentWrap;
    if (el.parentElement) {
      const siblingWrap = el.parentElement.querySelector(
        ':scope > .select2-container, :scope > .chosen-container, :scope > .ts-wrapper'
      );
      if (siblingWrap && !isElementHidden(siblingWrap)) return siblingWrap;
    }
    return null;
  }

  function isControlEffectivelyVisible(el) {
    if (!isElementHidden(el)) return true;
    return Boolean(findCustomControlWrapper(el));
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
      const nameSel = `${tag}[name="${escapeAttrValue(nameAttr)}"]`;
      if (isUniqueSelector(nameSel)) return nameSel;
    }

    const testId = el.getAttribute('data-testid') || el.getAttribute('data-test');
    if (testId) {
      const attrName = el.hasAttribute('data-testid') ? 'data-testid' : 'data-test';
      const testSel = `[${attrName}="${escapeAttrValue(testId)}"]`;
      if (isUniqueSelector(testSel)) return testSel;
    }

    if (tag === 'a') {
      const href = el.getAttribute('href');
      if (href && href !== '#' && !href.startsWith('javascript:') && href.length < 180) {
        const hrefSel = `a[href="${escapeAttrValue(href)}"]`;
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
        const lbl = document.querySelector(`label[for="${escapeAttrValue(el.id)}"]`);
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

    const wrapper = findCustomControlWrapper(el);
    if (wrapper) {
      const ph = wrapper.querySelector(
        '.select2-selection__placeholder, .select2-search__field[placeholder], .chosen-single span'
      );
      if (ph) {
        const t = cleanText(ph.getAttribute?.('placeholder') || ph.textContent, 80);
        if (t) return t;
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
      if (!isControlEffectivelyVisible(sel)) return;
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
      // Skip Select2's internal proxy search box inside a .select2-container (already captured via its <select>)
      if (inp.classList.contains('select2-search__field') && inp.closest('.select2-container')) return;
      if (!isControlEffectivelyVisible(inp)) return;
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
      if (isElementHidden(btn)) return;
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
    const orphanSelects = [];
    const orphanInputs = [];
    const orphanButtons = [];

    document.querySelectorAll('select').forEach((sel) => {
      if (
        !coveredElements.has(sel) &&
        !sel.closest('#navis-guide-shadow-host') &&
        isControlEffectivelyVisible(sel)
      ) {
        orphanSelects.push(sel);
      }
    });
    document.querySelectorAll('input[type="search"], input[type="text"], textarea').forEach((inp) => {
      if (
        !coveredElements.has(inp) &&
        !inp.closest('#navis-guide-shadow-host') &&
        !(inp.classList.contains('select2-search__field') && inp.closest('.select2-container')) &&
        isControlEffectivelyVisible(inp)
      ) {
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

  function inferFilenameFromUrl(urlStr, downloadAttr = '', label = '') {
    const dl = String(downloadAttr || '').trim();
    if (dl) return dl;
    try {
      const u = new URL(urlStr, window.location.href);
      const qFile = u.searchParams.get('filename') || u.searchParams.get('file') || '';
      if (qFile) return cleanText(qFile, 120);
      const seg = decodeURIComponent(u.pathname.split('/').filter(Boolean).pop() || '');
      if (seg && seg.includes('.')) return cleanText(seg, 120);
    } catch {
      // ignore
    }
    return cleanText(label || 'dataset', 80).replace(/[^\w.\-\u4e00-\u9fff]+/g, '_') || 'dataset';
  }

  function extractDownloadLinks() {
    const results = [];
    const seen = new Set();
    document.querySelectorAll('a[href]').forEach((a) => {
      if (results.length >= 40) return;
      if (a.closest('#navis-guide-shadow-host')) return;
      const raw = a.getAttribute('href') || '';
      if (!raw || raw.startsWith('#') || raw.startsWith('javascript:') || raw.startsWith('mailto:')) {
        return;
      }
      let resolvedHref = '';
      let parsedUrl = null;
      try {
        parsedUrl = new URL(raw, window.location.href);
        if (!/^https?:$/i.test(parsedUrl.protocol)) return;
        resolvedHref = parsedUrl.href;
      } catch {
        return;
      }

      const downloadAttr = a.getAttribute('download') || '';
      const label = cleanText(
        a.innerText || a.textContent || a.getAttribute('aria-label') || a.getAttribute('title') || '',
        100
      );
      const extMatch =
        DOWNLOAD_EXT_RE.exec(parsedUrl.pathname) ||
        DOWNLOAD_EXT_RE.exec(downloadAttr) ||
        DOWNLOAD_EXT_RE.exec(parsedUrl.search);

      const hasExportQuery = /[?&](format|export|download|output|retmode|rettype)=/i.test(parsedUrl.search);
      if (!extMatch && !a.hasAttribute('download') && !(hasExportQuery && DOWNLOAD_HINT_RE.test(`${label} ${resolvedHref}`))) {
        return;
      }
      if (seen.has(resolvedHref)) return;
      seen.add(resolvedHref);

      const ext = extMatch ? extMatch[1].toLowerCase() : '';
      const filename = inferFilenameFromUrl(resolvedHref, downloadAttr, label);
      results.push({
        url: resolvedHref,
        filename,
        label: label || filename,
        ext: ext || 'file',
        selector: buildUniqueSelector(a),
      });
    });
    return results;
  }

  function extractTableHeadersAndBody(tbl) {
    const allRows = Array.from(tbl.querySelectorAll('tr'));
    if (allRows.length === 0) return { headers: [], bodyRows: [], colCount: 0 };

    // Determine header rows: prefer <thead> rows, else leading rows composed mostly of <th>
    let headerTrs = Array.from(tbl.querySelectorAll(':scope > thead > tr, thead tr'));
    if (headerTrs.length === 0) {
      const firstCells = Array.from(allRows[0].querySelectorAll('th, td'));
      const thCount = allRows[0].querySelectorAll('th').length;
      if (firstCells.length > 0 && thCount >= Math.ceil(firstCells.length / 2)) {
        headerTrs = [allRows[0]];
      }
    }
    const headerRowSet = new Set(headerTrs);

    // Expand multi-row headers with colspan/rowspan into a clean 2D matrix
    const grid = [];
    headerTrs.forEach((tr, rIdx) => {
      if (!grid[rIdx]) grid[rIdx] = [];
      let col = 0;
      Array.from(tr.querySelectorAll('th, td')).forEach((cell) => {
        while (grid[rIdx][col] !== undefined) col += 1;
        const cs = Math.max(1, parseInt(cell.getAttribute('colspan') || '1', 10) || 1);
        const rs = Math.max(1, parseInt(cell.getAttribute('rowspan') || '1', 10) || 1);
        const txt = cleanText(cell.innerText || cell.textContent, 80);
        for (let dr = 0; dr < rs; dr += 1) {
          if (!grid[rIdx + dr]) grid[rIdx + dr] = [];
          for (let dc = 0; dc < cs; dc += 1) {
            grid[rIdx + dr][col + dc] = txt;
          }
        }
        col += cs;
      });
    });

    const headerCols = grid.reduce((m, row) => Math.max(m, row.length), 0);
    let headers = [];
    if (headerCols > 0) {
      for (let c = 0; c < headerCols; c += 1) {
        const parts = [];
        for (let r = 0; r < grid.length; r += 1) {
          const val = (grid[r] && grid[r][c]) ? String(grid[r][c]).trim() : '';
          if (val && parts[parts.length - 1] !== val) {
            parts.push(val);
          }
        }
        headers.push(parts.join(' - ') || `col_${c + 1}`);
      }
    }

    const tbodyTrs = Array.from(tbl.querySelectorAll(':scope > tbody > tr'));
    const rawBodyTrs = tbodyTrs.length > 0
      ? tbodyTrs.filter((tr) => !headerRowSet.has(tr))
      : allRows.filter((tr) => !headerRowSet.has(tr));

    const bodyRows = [];
    let maxBodyCols = headerCols;
    for (const tr of rawBodyTrs) {
      if (tr.querySelector('.dataTables_empty')) continue;
      const cells = Array.from(tr.querySelectorAll('th, td')).map((c) =>
        String(c.innerText || c.textContent || '').replace(/\r?\n/g, ' ').trim()
      );
      if (cells.length === 0) continue;
      maxBodyCols = Math.max(maxBodyCols, cells.length);
      bodyRows.push(cells);
    }

    if (headers.length === 0 && maxBodyCols > 0) {
      headers = Array.from({ length: maxBodyCols }, (_, idx) => `col_${idx + 1}`);
    }
    return { headers, bodyRows, colCount: maxBodyCols };
  }

  function isPagerButtonDisabled(el) {
    if (!el) return true;
    if (el.disabled) return true;
    const ariaDis = String(el.getAttribute('aria-disabled') || '').toLowerCase();
    if (ariaDis === 'true') return true;
    if (el.classList?.contains('disabled') || el.classList?.contains('is-disabled')) return true;
    const parentLi = el.closest?.('li, .paginate_button, .ant-pagination-next, .page-item');
    if (
      parentLi &&
      (parentLi.classList?.contains('disabled') ||
        parentLi.classList?.contains('ant-pagination-disabled') ||
        parentLi.classList?.contains('is-disabled') ||
        String(parentLi.getAttribute('aria-disabled') || '').toLowerCase() === 'true')
    ) {
      return true;
    }
    return false;
  }

  function findTablePagination(tbl) {
    const empty = { hasPagination: false, currentPage: 1, totalPages: null, hasNext: false, nextEl: null };
    if (!tbl) return empty;

    const scopes = [];
    const wrapper = tbl.closest(
      '.dataTables_wrapper, .bootstrap-table, .fixed-table-container, .table-responsive, .ant-table-wrapper, .el-table, .card, .panel, section, form'
    );
    if (wrapper) scopes.push(wrapper);
    if (tbl.parentElement && tbl.parentElement !== wrapper) scopes.push(tbl.parentElement);
    if (tbl.parentElement?.parentElement) scopes.push(tbl.parentElement.parentElement);

    let pagerRoot = null;
    const pagerSel =
      '.dataTables_paginate, .pagination, [role="navigation"], .ant-pagination, .el-pagination, .pager, .fixed-table-pagination, [class*="paginate"], [class*="pagination"]';
    for (const sc of scopes) {
      const found = sc.querySelector(pagerSel);
      if (found && !isElementHidden(found)) {
        pagerRoot = found;
        break;
      }
    }
    if (!pagerRoot) {
      // Check immediate following siblings of table or its wrapper
      let sib = (wrapper || tbl).nextElementSibling;
      for (let hops = 0; sib && hops < 4; hops += 1) {
        if (sib.matches?.(pagerSel) || sib.querySelector?.(pagerSel)) {
          const cand = sib.matches?.(pagerSel) ? sib : sib.querySelector(pagerSel);
          if (cand && !isElementHidden(cand)) {
            pagerRoot = cand;
            break;
          }
        }
        sib = sib.nextElementSibling;
      }
    }
    if (!pagerRoot) return empty;

    // Locate Next button inside pagerRoot
    let nextEl =
      pagerRoot.querySelector('.paginate_button.next a, .paginate_button.next') ||
      pagerRoot.querySelector('a[rel="next"], button[rel="next"]') ||
      pagerRoot.querySelector('.ant-pagination-next button, .ant-pagination-next') ||
      pagerRoot.querySelector('.btn-next') ||
      pagerRoot.querySelector('li.next a, li.next button, li.page-next a, li.page-next button') ||
      null;

    if (!nextEl) {
      const candidates = Array.from(pagerRoot.querySelectorAll('a, button, li, span[role="button"]'));
      for (const cand of candidates) {
        if (isElementHidden(cand)) continue;
        const txt = cleanText(cand.innerText || cand.textContent || cand.getAttribute('aria-label') || '', 30);
        if (/^(next|next\s*page|下一页|下页|›|»|>)$/i.test(txt)) {
          nextEl = cand.tagName === 'LI' ? (cand.querySelector('a, button') || cand) : cand;
          break;
        }
      }
    }

    // Parse current page & total pages
    let currentPage = 1;
    let totalPages = null;
    const activeEl = pagerRoot.querySelector(
      '.current, .active, [aria-current="page"], .ant-pagination-item-active, .is-active'
    );
    if (activeEl) {
      const m = String(activeEl.innerText || activeEl.textContent || '').match(/\d+/);
      if (m) currentPage = parseInt(m[0], 10) || 1;
    }

    const nums = [];
    pagerRoot.querySelectorAll('a, button, li').forEach((item) => {
      const t = cleanText(item.innerText || item.textContent || '', 12);
      if (/^\d{1,5}$/.test(t)) nums.push(parseInt(t, 10));
    });
    if (nums.length > 0) {
      totalPages = Math.max(...nums);
    }
    // Check DataTables info text e.g. "Showing 1 to 100 of 160 entries"
    const infoScope = wrapper || pagerRoot.parentElement;
    if (infoScope) {
      const infoText = cleanText(
        infoScope.querySelector('.dataTables_info, .pagination-info, .page-info')?.innerText || '',
        160
      );
      const dtMatch = infoText.match(/(\d[\d,]*)\s*(?:to|-)\s*(\d[\d,]*)\s*(?:of|\/)\s*(\d[\d,]*)/i);
      if (dtMatch) {
        const start = parseInt(dtMatch[1].replace(/,/g, ''), 10);
        const end = parseInt(dtMatch[2].replace(/,/g, ''), 10);
        const total = parseInt(dtMatch[3].replace(/,/g, ''), 10);
        const pageSize = Math.max(1, end - start + 1);
        if (total > 0 && pageSize > 0) {
          const estPages = Math.ceil(total / pageSize);
          if (!totalPages || estPages > totalPages) totalPages = estPages;
        }
      }
    }

    const hasNext = Boolean(nextEl && !isPagerButtonDisabled(nextEl));
    const hasPagination = Boolean(nextEl || (totalPages && totalPages > 1) || nums.length > 1);
    return { hasPagination, currentPage, totalPages, hasNext, nextEl };
  }

  function extractTables() {
    const tables = [];
    const list = Array.from(document.querySelectorAll('table'));
    list.forEach((tbl, idx) => {
      if (tables.length >= 12) return;
      if (tbl.closest('#navis-guide-shadow-host') || isElementHidden(tbl)) return;
      const rows = Array.from(tbl.querySelectorAll('tr'));
      if (rows.length < 2) return;

      const { headers, bodyRows, colCount } = extractTableHeadersAndBody(tbl);
      if (colCount < 2) return;

      const previewRows = bodyRows.slice(0, 4).map((r) => r.map((c) => cleanText(c, 60)));
      const captionEl = tbl.querySelector('caption');
      const caption = cleanText(captionEl?.innerText || tbl.getAttribute('aria-label') || '', 90);
      const pager = findTablePagination(tbl);

      tables.push({
        index: idx,
        selector: buildUniqueSelector(tbl),
        caption,
        headers,
        rowCount: bodyRows.length || rows.length,
        colCount,
        previewRows,
        pagination: {
          hasPagination: pager.hasPagination,
          currentPage: pager.currentPage,
          totalPages: pager.totalPages,
          hasNext: pager.hasNext,
        },
      });
    });
    return tables;
  }

  function csvCell(val) {
    const s = String(val ?? '').replace(/\r?\n/g, ' ').trim();
    if (/[",\n]/.test(s)) return `"${s.replaceAll('"', '""')}"`;
    return s;
  }

  function serializeRowsToCsv(headers, bodyRows, maxRows = 20000) {
    const lines = [];
    let colCount = headers.length;
    if (headers.length > 0) {
      lines.push(headers.map(csvCell).join(','));
    }
    const capped = bodyRows.slice(0, maxRows);
    for (const cells of capped) {
      if (!cells || cells.length === 0) continue;
      colCount = Math.max(colCount, cells.length);
      lines.push(cells.map(csvCell).join(','));
    }
    return {
      csvText: lines.join('\n'),
      rowCount: lines.length,
      dataRowCount: capped.length,
      colCount,
    };
  }

  function serializeTableAsCsv(tableEl, maxRows = 5000) {
    if (!tableEl) return null;
    const { headers, bodyRows } = extractTableHeadersAndBody(tableEl);
    if (headers.length === 0 && bodyRows.length === 0) return null;
    return serializeRowsToCsv(headers, bodyRows, maxRows);
  }

  function computeRowsFingerprint(bodyRows) {
    if (!bodyRows || bodyRows.length === 0) return 'empty';
    const head = bodyRows.slice(0, 2).map((r) => r.join('|')).join('\n');
    const tail = bodyRows[bodyRows.length - 1].join('|');
    return `${bodyRows.length}::${head}::${tail}`;
  }

  function waitForTableContentChange(resolveTableFn, prevFp, timeoutMs = 7000) {
    return new Promise((resolve) => {
      let done = false;
      const finish = (changed) => {
        if (done) return;
        done = true;
        clearInterval(pollTimer);
        clearTimeout(timeoutTimer);
        if (obs) obs.disconnect();
        resolve(changed);
      };

      const check = () => {
        const tbl = resolveTableFn();
        if (!tbl) return false;
        const { bodyRows } = extractTableHeadersAndBody(tbl);
        const fp = computeRowsFingerprint(bodyRows);
        if (fp !== prevFp && bodyRows.length > 0) {
          // Small settle window for multi-row DOM batch inserts
          setTimeout(() => finish(true), 180);
          return true;
        }
        return false;
      };

      let obs = null;
      try {
        const initialTbl = resolveTableFn();
        const obsRoot = initialTbl?.parentElement || document.body;
        if (obsRoot && typeof MutationObserver !== 'undefined') {
          obs = new MutationObserver(() => { check(); });
          obs.observe(obsRoot, { childList: true, subtree: true, characterData: true });
        }
      } catch {
        // fallback to polling only
      }

      const pollTimer = setInterval(() => { check(); }, 180);
      const timeoutTimer = setTimeout(() => finish(false), timeoutMs);
    });
  }

  let cancelMultiPageCapture = false;

  async function extractTableAllPages({ selector, index, maxPages = 30, maxRows = 20000 }) {
    cancelMultiPageCapture = false;
    const resolveTbl = () => {
      let el = selector ? document.querySelector(selector) : null;
      if (!el && Number.isInteger(index)) {
        el = document.querySelectorAll('table')[index] || null;
      }
      return el;
    };

    let tbl = resolveTbl();
    if (!tbl) {
      return { ok: false, error: 'Target table not found on page.' };
    }

    const first = extractTableHeadersAndBody(tbl);
    const headers = first.headers;
    const allRows = [];
    const seenFps = new Set();
    let pagesCaptured = 0;
    let truncatedByLimit = false;

    const addPageRows = (rows) => {
      const fp = computeRowsFingerprint(rows);
      if (rows.length === 0 || seenFps.has(fp)) return false;
      seenFps.add(fp);
      for (const r of rows) {
        if (allRows.length >= maxRows) {
          truncatedByLimit = true;
          break;
        }
        allRows.push(r);
      }
      pagesCaptured += 1;
      return fp;
    };

    let lastFp = addPageRows(first.bodyRows);
    if (!lastFp) {
      return { ok: false, error: 'Table contains no extractable rows.' };
    }

    const safeMaxPages = Math.max(1, Math.min(50, Number(maxPages) || 30));

    while (!cancelMultiPageCapture && pagesCaptured < safeMaxPages && !truncatedByLimit) {
      tbl = resolveTbl();
      if (!tbl) break;
      const pager = findTablePagination(tbl);
      if (!pager.hasNext || !pager.nextEl) break;

      try {
        pager.nextEl.click();
      } catch {
        break;
      }

      const changed = await waitForTableContentChange(resolveTbl, lastFp, 7000);
      if (!changed || cancelMultiPageCapture) break;

      tbl = resolveTbl();
      if (!tbl) break;
      const nextData = extractTableHeadersAndBody(tbl);
      const nextFp = addPageRows(nextData.bodyRows);
      if (!nextFp) break;
      lastFp = nextFp;
    }

    if (pagesCaptured >= safeMaxPages) {
      tbl = resolveTbl();
      if (tbl && findTablePagination(tbl).hasNext) {
        truncatedByLimit = true;
      }
    }

    const serialized = serializeRowsToCsv(headers, allRows, maxRows);
    return {
      ok: true,
      ...serialized,
      pagesCaptured,
      truncatedByLimit,
      cancelled: cancelMultiPageCapture,
    };
  }

  function extractSequenceBlocks() {
    const blocks = [];
    const seenSel = new Set();
    const els = Array.from(document.querySelectorAll('pre, textarea'));
    els.forEach((el, idx) => {
      if (blocks.length >= 8) return;
      if (el.closest('#navis-guide-shadow-host') || isElementHidden(el)) return;
      const raw = String(el.tagName === 'TEXTAREA' ? el.value : el.innerText || el.textContent || '').trim();
      if (raw.length < 40) return;

      let kind = '';
      if (/^>\S+/m.test(raw)) kind = 'fasta';
      else if (/^##gff-version/im.test(raw) || /^\S+\t\S+\t\S+\t\d+\t\d+/m.test(raw)) kind = 'gff';
      else if (/^##fileformat=VCF/im.test(raw)) kind = 'vcf';
      else if ((raw.startsWith('{') || raw.startsWith('[')) && raw.length >= 60) kind = 'json';
      else if (/^[ACGTUNRYKMSWBDHV\s\d*-]{60,}$/i.test(raw.slice(0, 300))) kind = 'sequence';
      else if (el.tagName === 'PRE' && raw.split(/\r?\n/).length >= 4) kind = 'text';
      if (!kind) return;

      const selector = buildUniqueSelector(el);
      if (!selector || seenSel.has(selector)) return;
      seenSel.add(selector);

      blocks.push({
        index: idx,
        selector,
        kind,
        label: resolveFieldLabel(el) || `${kind.toUpperCase()} #${blocks.length + 1}`,
        charCount: raw.length,
        lineCount: raw.split(/\r?\n/).length,
        preview: cleanText(raw, 180),
      });
    });
    return blocks;
  }

  function extractAccessions() {
    const bodyText = String(document.body?.innerText || '').slice(0, 60000);
    if (!bodyText) return [];
    const patterns = [
      { type: 'DOI', re: /\b(10\.\d{4,9}\/[-._;()/:A-Za-z0-9]+[A-Za-z0-9])\b/g },
      { type: 'GEO', re: /\b((?:GSE|GSM|GPL|GDS)\d{3,})\b/g },
      { type: 'SRA', re: /\b((?:SRR|SRX|SRS|SRP|ERR|DRR)\d{5,})\b/g },
      { type: 'BioProject', re: /\b(PRJ(?:NA|EB|DB)\d{4,})\b/g },
      { type: 'Assembly', re: /\b(GC[AF]_\d{9}(?:\.\d+)?)\b/g },
      { type: 'Ensembl', re: /\b(ENS[A-Z]*[GPT]\d{11}(?:\.\d+)?)\b/g },
      { type: 'PMID', re: /\bPMID[:\s]*(\d{6,9})\b/gi },
    ];
    const items = [];
    const seen = new Set();
    for (const { type, re } of patterns) {
      re.lastIndex = 0;
      let m;
      while ((m = re.exec(bodyText)) !== null) {
        const val = m[1];
        const key = `${type}:${val}`;
        if (seen.has(key)) continue;
        seen.add(key);
        items.push({ id: type === 'PMID' ? `PMID:${val}` : val, type });
        if (items.length >= 25) return items;
      }
    }
    return items;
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
      downloads: extractDownloadLinks(),
      tables: extractTables(),
      sequences: extractSequenceBlocks(),
      accessions: extractAccessions(),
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
    if (msg.type === 'NAVIS_CANCEL_TABLE_CAPTURE') {
      cancelMultiPageCapture = true;
      sendResponse({ ok: true });
      return false;
    }
    if (msg.type === 'NAVIS_EXTRACT_TABLE_ALL_PAGES') {
      extractTableAllPages({
        selector: msg.selector,
        index: msg.index,
        maxPages: msg.maxPages || 30,
        maxRows: msg.maxRows || 20000,
      })
        .then((res) => {
          if (!res?.ok) {
            sendResponse(res || { ok: false, error: 'Multi-page capture failed.' });
            return;
          }
          const baseName = msg.filename || `page_table_${(msg.index ?? 0) + 1}_all.csv`;
          sendResponse({
            ...res,
            filename: baseName,
          });
        })
        .catch((err) => {
          sendResponse({ ok: false, error: err?.message || String(err) });
        });
      return true;
    }
    if (msg.type === 'NAVIS_EXTRACT_TABLE') {
      try {
        let el = msg.selector ? document.querySelector(msg.selector) : null;
        if (!el && Number.isInteger(msg.index)) {
          el = document.querySelectorAll('table')[msg.index] || null;
        }
        if (!el) {
          sendResponse({ ok: false, error: 'Target table not found on page.' });
          return false;
        }
        const serialized = serializeTableAsCsv(el, msg.maxRows || 5000);
        if (!serialized || !serialized.csvText) {
          sendResponse({ ok: false, error: 'Table contains no extractable cells.' });
          return false;
        }
        sendResponse({
          ok: true,
          filename: msg.filename || `page_table_${(msg.index ?? 0) + 1}.csv`,
          ...serialized,
        });
      } catch (err) {
        sendResponse({ ok: false, error: err?.message || String(err) });
      }
      return false;
    }
    if (msg.type === 'NAVIS_EXTRACT_SEQUENCE') {
      try {
        let el = msg.selector ? document.querySelector(msg.selector) : null;
        if (!el && Number.isInteger(msg.index)) {
          el = document.querySelectorAll('pre, textarea')[msg.index] || null;
        }
        if (!el) {
          sendResponse({ ok: false, error: 'Target sequence/text block not found on page.' });
          return false;
        }
        const text = String(el.tagName === 'TEXTAREA' ? el.value : el.innerText || el.textContent || '');
        if (!text.trim()) {
          sendResponse({ ok: false, error: 'Block is empty.' });
          return false;
        }
        sendResponse({
          ok: true,
          filename: msg.filename || 'sequence_block.txt',
          text,
        });
      } catch (err) {
        sendResponse({ ok: false, error: err?.message || String(err) });
      }
      return false;
    }
    if (msg.type === 'NAVIS_GET_SELECTION') {
      try {
        const text = String(window.getSelection()?.toString() || '');
        sendResponse({ ok: true, text });
      } catch (err) {
        sendResponse({ ok: false, error: err?.message || String(err) });
      }
      return false;
    }
    if (msg.type === 'NAVIS_EXTRACT_PAGE_TEXT') {
      try {
        const root =
          document.querySelector('main, article, [role="main"], #content, .content, .main-content') ||
          document.body;
        if (!root) {
          sendResponse({ ok: false, error: 'Page has no readable content root.' });
          return false;
        }
        const skipTags = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'SVG', 'TEMPLATE', 'NAV', 'FOOTER']);
        const chunks = [];
        const walk = (node) => {
          if (!node) return;
          if (node.nodeType === 3) {
            const t = node.nodeValue.replace(/\s+/g, ' ').trim();
            if (t) chunks.push(t);
            return;
          }
          if (node.nodeType !== 1) return;
          if (node.id === 'navis-guide-shadow-host') return;
          const tag = node.tagName;
          if (skipTags.has(tag)) return;
          if (tag === 'ASIDE' && root !== document.body) return;
          if (isElementHidden(node)) return;

          if (/^H[1-6]$/.test(tag)) {
            const lvl = Number(tag.slice(1));
            const txt = cleanText(node.innerText || node.textContent, 300);
            if (txt) chunks.push(`\n${'#'.repeat(lvl)} ${txt}\n`);
            return;
          }
          if (tag === 'PRE') {
            const txt = String(node.innerText || node.textContent || '').trim();
            if (txt) chunks.push(`\n\`\`\`\n${txt.slice(0, 20000)}\n\`\`\`\n`);
            return;
          }
          if (tag === 'TABLE') {
            const rows = Array.from(node.querySelectorAll('tr')).slice(0, 120);
            if (rows.length > 0) {
              const mdRows = [];
              rows.forEach((tr, rIdx) => {
                const cells = Array.from(tr.querySelectorAll('th, td')).map((c) =>
                  cleanText(c.innerText || c.textContent, 120).replaceAll('|', '\\|')
                );
                if (cells.length === 0) return;
                mdRows.push(`| ${cells.join(' | ')} |`);
                if (rIdx === 0) {
                  mdRows.push(`| ${cells.map(() => '---').join(' | ')} |`);
                }
              });
              if (mdRows.length > 0) chunks.push(`\n${mdRows.join('\n')}\n`);
            }
            return;
          }
          if (tag === 'LI') {
            const txt = cleanText(node.innerText || node.textContent, 600);
            if (txt) chunks.push(`\n- ${txt}`);
            return;
          }
          if (tag === 'P' || tag === 'BLOCKQUOTE') {
            const txt = cleanText(node.innerText || node.textContent, 4000);
            if (txt) chunks.push(`\n${txt}\n`);
            return;
          }
          for (const child of node.childNodes) {
            walk(child);
          }
        };
        walk(root);

        const bodyMd = chunks.join(' ').replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim();
        const title = cleanText(document.title || window.location.hostname, 160);
        const header = `# ${title}\n\nSource URL: ${window.location.href}\n\n`;
        const maxChars = Math.max(1000, Number(msg.maxChars) || 180000);
        const fullMd = (header + bodyMd).slice(0, maxChars);
        if (!bodyMd) {
          sendResponse({ ok: false, error: 'No readable page text found.' });
          return false;
        }
        const hostSlug = String(window.location.hostname || 'page').replace(/[^\w.-]+/g, '_');
        sendResponse({
          ok: true,
          filename: msg.filename || `${hostSlug}_page.md`,
          markdown: fullMd,
          charCount: fullMd.length,
          title,
        });
      } catch (err) {
        sendResponse({ ok: false, error: err?.message || String(err) });
      }
      return false;
    }
    return false;
  });
})();
