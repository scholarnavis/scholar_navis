// Pure-JS HTML & Sitemap parser (runs in MV3 Service Worker & Node.js without DOMParser)

const VOID_TAGS = new Set([
  'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
  'link', 'meta', 'param', 'source', 'track', 'wbr',
]);

const SKIP_CONTENT_TAGS = new Set(['script', 'style', 'noscript', 'template']);

const SKIP_EXTENSIONS_RE = /\.(?:pdf|png|jpe?g|gif|webp|svg|ico|zip|tar|gz|bz2|xz|7z|rar|mp4|mp3|wav|avi|mov|css|js|mjs|json|woff2?|ttf|eot|fasta|fa|fna|faa|fastq|fq|gff3?|gtf|vcf|bcf|bam|sam|bed|bigwig|bw|csv|tsv|xlsx?|docx?)$/i;

const NAMED_ENTITIES = {
  amp: '&',
  lt: '<',
  gt: '>',
  quot: '"',
  apos: "'",
  nbsp: ' ',
  ndash: '-',
  mdash: '-',
  hellip: '...',
  raquo: '>',
  laquo: '<',
  rsaquo: '>',
  lsaquo: '<',
};

export function decodeHtmlEntities(input) {
  if (!input) return '';
  return String(input).replace(/&(#x?[0-9a-fA-F]+|[a-zA-Z]+);/g, (full, entity) => {
    if (entity[0] === '#') {
      const isHex = entity[1] === 'x' || entity[1] === 'X';
      const code = parseInt(entity.slice(isHex ? 2 : 1), isHex ? 16 : 10);
      if (Number.isFinite(code) && code > 0 && code <= 0x10ffff) {
        try {
          return String.fromCodePoint(code);
        } catch {
          return full;
        }
      }
      return full;
    }
    const lower = entity.toLowerCase();
    return Object.prototype.hasOwnProperty.call(NAMED_ENTITIES, lower)
      ? NAMED_ENTITIES[lower]
      : full;
  });
}

export function normalizeText(text) {
  return decodeHtmlEntities(String(text || ''))
    .replace(/\s+/g, ' ')
    .trim();
}

export function parseAttributes(rawAttr) {
  const attrs = {};
  if (!rawAttr) return attrs;
  const re = /([^\s=/>"']+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;
  let match;
  while ((match = re.exec(rawAttr)) !== null) {
    const key = match[1].toLowerCase();
    const val = match[2] ?? match[3] ?? match[4] ?? '';
    attrs[key] = decodeHtmlEntities(val);
  }
  return attrs;
}

export function resolveUrl(href, baseUrl) {
  if (!href) return null;
  const trimmed = String(href).trim();
  if (
    !trimmed ||
    trimmed.startsWith('#') ||
    /^(?:javascript|mailto|tel|data|blob|about):/i.test(trimmed)
  ) {
    return null;
  }
  try {
    const u = new URL(trimmed, baseUrl);
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return null;
    u.hash = '';
    return u.href;
  } catch {
    return null;
  }
}

export function isLikelyHtmlUrl(url) {
  try {
    const u = new URL(url);
    return !SKIP_EXTENSIONS_RE.test(u.pathname);
  } catch {
    return false;
  }
}

/**
 * Single-pass lightweight HTML tokenizer.
 * Skips comments and raw text inside <script>/<style>/<noscript>/<template>.
 */
export function tokenizeHtml(html) {
  const tokens = [];
  const src = String(html || '');
  const len = src.length;
  let i = 0;

  while (i < len) {
    const lt = src.indexOf('<', i);
    if (lt === -1) {
      const tail = src.slice(i);
      if (tail) tokens.push({ type: 'text', text: tail });
      break;
    }
    if (lt > i) {
      tokens.push({ type: 'text', text: src.slice(i, lt) });
    }

    // Comment
    if (src.startsWith('<!--', lt)) {
      const endComment = src.indexOf('-->', lt + 4);
      i = endComment === -1 ? len : endComment + 3;
      continue;
    }
    // Doctype / PI
    if (src[lt + 1] === '!' || src[lt + 1] === '?') {
      const gt = src.indexOf('>', lt + 2);
      i = gt === -1 ? len : gt + 1;
      continue;
    }

    // Find tag end respecting quotes
    let j = lt + 1;
    let quote = null;
    while (j < len) {
      const ch = src[j];
      if (quote) {
        if (ch === quote) quote = null;
      } else {
        if (ch === '"' || ch === "'") quote = ch;
        else if (ch === '>') break;
      }
      j += 1;
    }
    if (j >= len) break;

    const rawTag = src.slice(lt + 1, j).trim();
    i = j + 1;
    if (!rawTag) continue;

    if (rawTag[0] === '/') {
      const tagName = rawTag.slice(1).trim().split(/\s+/)[0].toLowerCase();
      if (tagName) tokens.push({ type: 'close', tag: tagName });
      continue;
    }

    const selfClosing = rawTag.endsWith('/');
    const cleanRaw = selfClosing ? rawTag.slice(0, -1).trim() : rawTag;
    const spaceIdx = cleanRaw.search(/\s/);
    const tagName = (spaceIdx === -1 ? cleanRaw : cleanRaw.slice(0, spaceIdx)).toLowerCase();
    const attrStr = spaceIdx === -1 ? '' : cleanRaw.slice(spaceIdx + 1);
    const attrs = parseAttributes(attrStr);

    if (SKIP_CONTENT_TAGS.has(tagName) && !selfClosing) {
      const closeRe = new RegExp(`</${tagName}\\s*>`, 'i');
      const rest = src.slice(i);
      const m = closeRe.exec(rest);
      i = m ? i + m.index + m[0].length : len;
      continue;
    }

    tokens.push({
      type: selfClosing || VOID_TAGS.has(tagName) ? 'self' : 'open',
      tag: tagName,
      attrs,
    });
  }

  return tokens;
}

function looksLikeNavContainer(tag, attrs) {
  if (tag === 'nav' || tag === 'header' || tag === 'menu') return true;
  const role = (attrs.role || '').toLowerCase();
  if (role === 'navigation' || role === 'menubar' || role === 'menu') return true;
  const sig = `${attrs.class || ''} ${attrs.id || ''}`.toLowerCase();
  return /\b(nav|navbar|menu|menubar|dropdown|toolbar|sidebar|subnav|megamenu|sitemap)\b/.test(sig);
}

/**
 * Extract structured page summary (title, description, headings, links,
 * multi-level menu items, forms with <select> options, and <iframe> refs).
 */
export function extractPageSummary(html, baseUrl) {
  const tokens = tokenizeHtml(html);

  let title = '';
  let inTitle = false;
  let description = '';
  const headings = [];
  const iframes = [];
  const linksMap = new Map();
  const menuItemsMap = new Map();
  const forms = [];

  // Stack tracking for nested containers
  const navDepthStack = [];
  const listStack = []; // each entry: { liStack: [ { labelParts: [], ownUrl: null } ] }
  const anchorStack = []; // { href, textParts, navContext, menuTrail }
  const headingStack = []; // { tag, textParts }
  let currentForm = null;
  let currentSelect = null;
  let currentOptgroup = '';
  let currentOption = null;
  let currentLabel = null;
  const labelForMap = new Map();

  for (const tok of tokens) {
    if (tok.type === 'text') {
      const t = tok.text;
      if (inTitle) title += t;
      if (anchorStack.length > 0) anchorStack[anchorStack.length - 1].textParts.push(t);
      if (headingStack.length > 0) headingStack[headingStack.length - 1].textParts.push(t);
      if (currentOption) currentOption.textParts.push(t);
      if (currentLabel) currentLabel.textParts.push(t);
      // Capture parent list-item label before nested <ul>/<ol>
      if (listStack.length > 0 && anchorStack.length === 0) {
        const topList = listStack[listStack.length - 1];
        if (topList.liStack.length > 0 && !topList.liStack[topList.liStack.length - 1].hasNestedList) {
          topList.liStack[topList.liStack.length - 1].textParts.push(t);
        }
      }
      continue;
    }

    const { type, tag, attrs } = tok;

    if (type === 'open' || type === 'self') {
      if (tag === 'title' && type === 'open') {
        inTitle = true;
      } else if (tag === 'meta') {
        const name = (attrs.name || attrs.property || '').toLowerCase();
        if ((name === 'description' || name === 'og:description') && attrs.content && !description) {
          description = normalizeText(attrs.content);
        }
      } else if (tag === 'iframe' && attrs.src) {
        const src = resolveUrl(attrs.src, baseUrl);
        if (src) {
          iframes.push({
            src,
            title: normalizeText(attrs.title || attrs.name || attrs.id || ''),
          });
        }
      } else if ((tag === 'h1' || tag === 'h2' || tag === 'h3') && type === 'open') {
        headingStack.push({ tag, textParts: [] });
      }

      if (type === 'open') {
        if (looksLikeNavContainer(tag, attrs)) {
          navDepthStack.push(tag);
        }
        if (tag === 'ul' || tag === 'ol') {
          if (listStack.length > 0) {
            const parentList = listStack[listStack.length - 1];
            if (parentList.liStack.length > 0) {
              parentList.liStack[parentList.liStack.length - 1].hasNestedList = true;
            }
          }
          listStack.push({ tag, liStack: [] });
        } else if (tag === 'li' && listStack.length > 0) {
          listStack[listStack.length - 1].liStack.push({
            textParts: [],
            anchorText: '',
            hasNestedList: false,
          });
        } else if (tag === 'a') {
          const href = resolveUrl(attrs.href, baseUrl);
          // Snapshot parent list breadcrumbs
          const trail = [];
          for (let k = 0; k < listStack.length - 1; k += 1) {
            const l = listStack[k];
            if (l.liStack.length > 0) {
              const li = l.liStack[l.liStack.length - 1];
              const lbl = normalizeText(li.anchorText || li.textParts.join(' '));
              if (lbl && lbl.length <= 60) trail.push(lbl);
            }
          }
          anchorStack.push({
            href,
            titleAttr: normalizeText(attrs.title || attrs['aria-label'] || ''),
            textParts: [],
            inNav: navDepthStack.length > 0,
            trail,
          });
        }

        // Forms
        if (tag === 'form') {
          currentForm = {
            action: resolveUrl(attrs.action || '', baseUrl) || baseUrl,
            method: (attrs.method || 'GET').toUpperCase(),
            id: attrs.id || '',
            name: attrs.name || '',
            selects: [],
            inputs: [],
            buttons: [],
          };
        } else if (tag === 'label') {
          currentLabel = { forId: attrs.for || '', textParts: [] };
        } else if (currentForm && tag === 'select') {
          currentSelect = {
            name: attrs.name || '',
            id: attrs.id || '',
            label: labelForMap.get(attrs.id) || '',
            multiple: Object.prototype.hasOwnProperty.call(attrs, 'multiple'),
            options: [],
          };
          currentOptgroup = '';
        } else if (currentSelect && tag === 'optgroup') {
          currentOptgroup = normalizeText(attrs.label || '');
        } else if (currentSelect && tag === 'option') {
          currentOption = {
            value: attrs.value ?? '',
            selected: Object.prototype.hasOwnProperty.call(attrs, 'selected'),
            group: currentOptgroup,
            textParts: [],
          };
        } else if (currentForm && tag === 'button') {
          const bText = normalizeText(attrs['aria-label'] || attrs.title || attrs.value || '');
          if (bText) currentForm.buttons.push(bText);
        }
      }

      // Self-closing form controls
      if (currentForm && tag === 'input') {
        const inputType = (attrs.type || 'text').toLowerCase();
        if (inputType === 'submit' || inputType === 'button') {
          const val = normalizeText(attrs.value || attrs['aria-label'] || 'Submit');
          if (val) currentForm.buttons.push(val);
        } else if (inputType !== 'hidden') {
          currentForm.inputs.push({
            type: inputType,
            name: attrs.name || '',
            id: attrs.id || '',
            label: labelForMap.get(attrs.id) || '',
            placeholder: normalizeText(attrs.placeholder || ''),
          });
        }
      }
      continue;
    }

    // Close tags
    if (type === 'close') {
      if (tag === 'title') {
        inTitle = false;
      } else if ((tag === 'h1' || tag === 'h2' || tag === 'h3') && headingStack.length > 0) {
        const h = headingStack.pop();
        const txt = normalizeText(h.textParts.join(' '));
        if (txt && headings.length < 30) {
          headings.push({ level: h.tag, text: txt });
        }
      } else if (tag === 'a' && anchorStack.length > 0) {
        const a = anchorStack.pop();
        const label = normalizeText(a.textParts.join(' ')) || a.titleAttr;
        // Record in current <li> if top-level text of that <li>
        if (listStack.length > 0) {
          const topList = listStack[listStack.length - 1];
          if (topList.liStack.length > 0) {
            const topLi = topList.liStack[topList.liStack.length - 1];
            if (!topLi.anchorText && !topLi.hasNestedList && label) {
              topLi.anchorText = label;
            }
          }
        }
        if (a.href && label && label.length <= 140) {
          const fullTrail = [...a.trail, label];
          const menuPath = fullTrail.join(' > ');
          if (!linksMap.has(a.href)) {
            linksMap.set(a.href, { url: a.href, text: label, inNav: a.inNav });
          } else if (a.inNav) {
            linksMap.get(a.href).inNav = true;
          }
          if (a.inNav || a.trail.length > 0) {
            const existing = menuItemsMap.get(a.href);
            if (!existing) {
              menuItemsMap.set(a.href, {
                url: a.href,
                label,
                menuPath,
              });
            } else if (menuPath.length > existing.menuPath.length) {
              existing.menuPath = menuPath;
            }
          }
        }
      } else if (tag === 'li' && listStack.length > 0) {
        listStack[listStack.length - 1].liStack.pop();
      } else if ((tag === 'ul' || tag === 'ol') && listStack.length > 0) {
        listStack.pop();
      } else if (navDepthStack.length > 0 && navDepthStack[navDepthStack.length - 1] === tag) {
        navDepthStack.pop();
      }

      if (tag === 'label' && currentLabel) {
        const lText = normalizeText(currentLabel.textParts.join(' '));
        if (currentLabel.forId && lText) {
          labelForMap.set(currentLabel.forId, lText);
          if (currentForm) {
            for (const s of currentForm.selects) {
              if (s.id === currentLabel.forId && !s.label) s.label = lText;
            }
            for (const inp of currentForm.inputs) {
              if (inp.id === currentLabel.forId && !inp.label) inp.label = lText;
            }
          }
        }
        currentLabel = null;
      } else if (tag === 'option' && currentOption && currentSelect) {
        const text = normalizeText(currentOption.textParts.join(' '));
        if (currentSelect.options.length < 80) {
          currentSelect.options.push({
            value: currentOption.value || text,
            text: text || currentOption.value,
            selected: currentOption.selected,
            group: currentOption.group || undefined,
          });
        }
        currentOption = null;
      } else if (tag === 'optgroup') {
        currentOptgroup = '';
      } else if (tag === 'select' && currentSelect && currentForm) {
        currentForm.selects.push(currentSelect);
        currentSelect = null;
      } else if (tag === 'form' && currentForm) {
        if (
          currentForm.selects.length > 0 ||
          currentForm.inputs.length > 0 ||
          currentForm.buttons.length > 0
        ) {
          forms.push(currentForm);
        }
        currentForm = null;
      }
    }
  }

  return {
    url: baseUrl,
    title: normalizeText(title),
    description,
    headings,
    links: Array.from(linksMap.values()),
    menuItems: Array.from(menuItemsMap.values()),
    forms,
    iframes,
  };
}

export function parseSitemapXml(xml, baseUrl) {
  const urls = [];
  const locs = [];
  const re = /<loc[^>]*>([\s\S]*?)<\/loc>/gi;
  let m;
  while ((m = re.exec(String(xml || ''))) !== null) {
    const resolved = resolveUrl(decodeHtmlEntities(m[1].trim()), baseUrl);
    if (resolved) locs.push(resolved);
  }
  const isIndex = /<sitemapindex\b/i.test(String(xml || ''));
  for (const loc of locs) {
    if (!isIndex && isLikelyHtmlUrl(loc)) {
      urls.push(loc);
    }
  }
  return { isIndex, locs, pageUrls: urls };
}
