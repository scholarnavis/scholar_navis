// Universal same-origin BFS crawler + relevance ranker (no site-specific hardcoding)

import { extractPageSummary, isLikelyHtmlUrl, parseSitemapXml, resolveUrl } from './html_parser.js';

// Cross-lingual & domain-agnostic bioinformatics query expansion map
const BIO_TERM_SYNONYMS = {
  序列: ['sequence', 'fasta', 'blast', 'alignment', 'nucleotide', 'protein'],
  比对: ['blast', 'alignment', 'blat', 'sequence', 'homology'],
  基因组: ['genome', 'assembly', 'jbrowse', 'browser', 'chromosome', 'gbrowse'],
  浏览器: ['jbrowse', 'gbrowse', 'browser', 'track', 'viewer'],
  共线性: ['synteny', 'collinearity', 'mcscan', 'dotplot', 'ortholog'],
  基因: ['gene', 'locus', 'transcript', 'mrna', 'feature', 'annotation'],
  搜索: ['search', 'query', 'lookup', 'find', 'filter', 'browse'],
  检索: ['search', 'query', 'lookup', 'retrieve'],
  引物: ['primer', 'pcr', 'primer3', 'marker', 'ssr'],
  标记: ['marker', 'qtl', 'snp', 'ssr', 'gwas', 'map'],
  表达: ['expression', 'rnaseq', 'transcriptome', 'fpkm', 'tpm', 'heatmap'],
  富集: ['enrichment', 'go', 'kegg', 'pathway', 'ontology'],
  通路: ['pathway', 'kegg', 'metabolic', 'network'],
  下载: ['download', 'ftp', 'bulk', 'export', 'data'],
  性状: ['trait', 'qtl', 'phenotype', 'germplasm', 'breeding'],
  种质: ['germplasm', 'accession', 'stock', 'variety', 'cultivar'],
  文献: ['literature', 'publication', 'paper', 'reference', 'pubmed'],
  blast: ['blast', 'sequence', 'alignment', 'nucleotide', 'protein', 'tblastn', 'blastn', 'blastp'],
  jbrowse: ['jbrowse', 'genome', 'browser', 'track'],
  qtl: ['qtl', 'trait', 'marker', 'map', 'linkage'],
  synteny: ['synteny', 'ortholog', 'paralog', 'comparative'],
  primer: ['primer', 'pcr', 'marker'],
};

export function canonicalizeUrl(rawUrl) {
  try {
    const u = new URL(rawUrl);
    u.hash = '';
    // Keep meaningful query params, strip tracking params
    const tracking = ['utm_source', 'utm_medium', 'utm_campaign', 'fbclid', 'gclid'];
    for (const k of tracking) u.searchParams.delete(k);
    if (u.pathname.length > 1 && u.pathname.endsWith('/')) {
      u.pathname = u.pathname.slice(0, -1);
    }
    return u.href;
  } catch {
    return null;
  }
}

export function sameOrigin(urlA, urlB) {
  try {
    return new URL(urlA).origin === new URL(urlB).origin;
  } catch {
    return false;
  }
}

async function fetchTextWithTimeout(url, timeoutMs, fetchImpl) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetchImpl(url, {
      method: 'GET',
      credentials: 'include',
      signal: controller.signal,
      headers: { Accept: 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8' },
    });
    if (!res.ok) return null;
    const contentType = (res.headers?.get?.('content-type') || '').toLowerCase();
    if (
      contentType &&
      !contentType.includes('html') &&
      !contentType.includes('xml') &&
      !contentType.includes('text')
    ) {
      return null;
    }
    return await res.text();
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

function summarizeFormsForIndex(forms) {
  if (!Array.isArray(forms) || forms.length === 0) return '';
  const parts = [];
  for (const f of forms.slice(0, 3)) {
    const selectLabels = (f.selects || [])
      .map((s) => s.label || s.name || s.id)
      .filter(Boolean)
      .slice(0, 5);
    const inputLabels = (f.inputs || [])
      .map((i) => i.label || i.placeholder || i.name)
      .filter(Boolean)
      .slice(0, 4);
    const btns = (f.buttons || []).slice(0, 2);
    const segs = [...selectLabels, ...inputLabels, ...btns];
    if (segs.length > 0) parts.push(segs.join(', '));
  }
  return parts.join(' | ');
}

function upsertToolEntry(toolMap, entry) {
  const key = canonicalizeUrl(entry.url);
  if (!key) return;
  const existing = toolMap.get(key);
  if (!existing) {
    toolMap.set(key, {
      url: key,
      title: entry.title || entry.label || key,
      menuPaths: entry.menuPath ? [entry.menuPath] : [],
      description: entry.description || '',
      headings: entry.headings || [],
      formHints: entry.formHints || '',
      hasForm: Boolean(entry.hasForm),
      hasIframe: Boolean(entry.hasIframe),
      depth: entry.depth ?? 1,
    });
    return;
  }
  if (entry.title && (!existing.title || existing.title === existing.url)) {
    existing.title = entry.title;
  }
  if (entry.menuPath && !existing.menuPaths.includes(entry.menuPath)) {
    existing.menuPaths.push(entry.menuPath);
  }
  if (entry.description && entry.description.length > existing.description.length) {
    existing.description = entry.description;
  }
  if (entry.headings?.length && existing.headings.length === 0) {
    existing.headings = entry.headings;
  }
  if (entry.formHints && entry.formHints.length > existing.formHints.length) {
    existing.formHints = entry.formHints;
  }
  existing.hasForm = existing.hasForm || Boolean(entry.hasForm);
  existing.hasIframe = existing.hasIframe || Boolean(entry.hasIframe);
  existing.depth = Math.min(existing.depth, entry.depth ?? existing.depth);
}

/**
 * Crawl a site starting from `startUrl` and optional live DOM seed links/menus.
 */
export async function crawlSite(startUrl, options = {}) {
  const {
    seedMenuItems = [],
    seedLinks = [],
    maxPages = 24,
    maxDepth = 2,
    concurrency = 4,
    timeoutMs = 5500,
    trySitemap = true,
    fetchImpl = fetch,
    onProgress = null,
  } = options;

  const startCanon = canonicalizeUrl(startUrl);
  if (!startCanon) {
    throw new Error(`Invalid start URL: ${startUrl}`);
  }
  const origin = new URL(startCanon).origin;
  const toolMap = new Map();

  // 1. Seed directly from live DOM menus/links (captures JS/SPA/authenticated menus immediately)
  for (const item of seedMenuItems) {
    const resolved = resolveUrl(item.url || item.href, startCanon);
    if (resolved && sameOrigin(resolved, origin) && isLikelyHtmlUrl(resolved)) {
      upsertToolEntry(toolMap, {
        url: resolved,
        title: item.label || item.text || '',
        menuPath: item.menuPath || item.label || '',
        depth: 0,
      });
    }
  }
  for (const link of seedLinks) {
    const urlStr = typeof link === 'string' ? link : link.url || link.href;
    const resolved = resolveUrl(urlStr, startCanon);
    if (resolved && sameOrigin(resolved, origin) && isLikelyHtmlUrl(resolved)) {
      upsertToolEntry(toolMap, {
        url: resolved,
        title: typeof link === 'object' ? link.text || '' : '',
        menuPath: typeof link === 'object' && link.inNav ? link.text || '' : '',
        depth: 1,
      });
    }
  }

  // BFS queue: prefer origin root + startUrl + nav links first
  const visited = new Set();
  const queued = new Set();
  const queue = [];

  const enqueue = (url, depth, priority = false) => {
    const canon = canonicalizeUrl(url);
    if (!canon || !sameOrigin(canon, origin) || !isLikelyHtmlUrl(canon)) return;
    if (depth > maxDepth || visited.has(canon) || queued.has(canon)) return;
    queued.add(canon);
    if (priority) queue.unshift({ url: canon, depth });
    else queue.push({ url: canon, depth });
  };

  enqueue(startCanon, 0, true);
  if (startCanon !== origin) enqueue(`${origin}/`, 0, true);

  for (const item of seedMenuItems) {
    if (item?.url || item?.href) enqueue(resolveUrl(item.url || item.href, startCanon), 1);
  }
  for (const link of seedLinks) {
    const urlStr = typeof link === 'string' ? link : link.url || link.href;
    if (urlStr) enqueue(resolveUrl(urlStr, startCanon), 1);
  }

  // 2. Optional lightweight sitemap discovery
  if (trySitemap) {
    const sitemapText = await fetchTextWithTimeout(`${origin}/sitemap.xml`, Math.min(timeoutMs, 3000), fetchImpl);
    if (sitemapText && /<urlset|<sitemapindex/i.test(sitemapText)) {
      const parsed = parseSitemapXml(sitemapText, origin);
      for (const pageUrl of parsed.pageUrls.slice(0, 60)) {
        upsertToolEntry(toolMap, { url: pageUrl, depth: 1 });
        enqueue(pageUrl, 1);
      }
    }
  }

  let fetchedCount = 0;

  const processUrl = async (item) => {
    if (visited.has(item.url) || fetchedCount >= maxPages) return;
    visited.add(item.url);
    fetchedCount += 1;

    const html = await fetchTextWithTimeout(item.url, timeoutMs, fetchImpl);
    if (!html) return;

    const summary = extractPageSummary(html, item.url);
    upsertToolEntry(toolMap, {
      url: item.url,
      title: summary.title,
      description: summary.description,
      headings: summary.headings.slice(0, 8).map((h) => h.text),
      formHints: summarizeFormsForIndex(summary.forms),
      hasForm: summary.forms.length > 0,
      hasIframe: summary.iframes.length > 0,
      depth: item.depth,
    });

    for (const mi of summary.menuItems) {
      if (sameOrigin(mi.url, origin) && isLikelyHtmlUrl(mi.url)) {
        upsertToolEntry(toolMap, {
          url: mi.url,
          title: mi.label,
          menuPath: mi.menuPath,
          depth: item.depth + 1,
        });
        enqueue(mi.url, item.depth + 1);
      }
    }

    for (const lk of summary.links) {
      if (sameOrigin(lk.url, origin) && isLikelyHtmlUrl(lk.url)) {
        if (lk.inNav || item.depth === 0) {
          upsertToolEntry(toolMap, {
            url: lk.url,
            title: lk.text,
            menuPath: lk.inNav ? lk.text : '',
            depth: item.depth + 1,
          });
        }
        if (lk.inNav && item.depth < maxDepth) {
          enqueue(lk.url, item.depth + 1);
        }
      }
    }

    if (onProgress) {
      onProgress({ fetchedCount, maxPages, indexedCount: toolMap.size, currentUrl: item.url });
    }
  };

  while (queue.length > 0 && fetchedCount < maxPages) {
    const batch = queue.splice(0, Math.min(concurrency, maxPages - fetchedCount));
    await Promise.all(batch.map(processUrl));
  }

  const tools = Array.from(toolMap.values())
    .sort((a, b) => (a.depth - b.depth) || (b.menuPaths.length - a.menuPaths.length))
    .slice(0, 300);

  return {
    origin,
    startUrl: startCanon,
    crawledAt: Date.now(),
    fetchedPages: fetchedCount,
    toolCount: tools.length,
    tools,
  };
}

export function extractQueryTokens(query) {
  const lower = String(query || '').toLowerCase();
  const tokens = new Set();

  // Latin/alphanumeric words
  for (const w of lower.match(/[a-z0-9_+.-]{2,}/g) || []) {
    tokens.add(w);
    if (BIO_TERM_SYNONYMS[w]) {
      for (const syn of BIO_TERM_SYNONYMS[w]) tokens.add(syn);
    }
  }

  // CJK characters & bigrams + synonym expansion
  const cjkRuns = lower.match(/[\u4e00-\u9fff]+/g) || [];
  for (const run of cjkRuns) {
    for (const [key, syns] of Object.entries(BIO_TERM_SYNONYMS)) {
      if (/[\u4e00-\u9fff]/.test(key) && run.includes(key)) {
        tokens.add(key);
        for (const s of syns) tokens.add(s);
      }
    }
    for (let i = 0; i < run.length - 1; i += 1) {
      tokens.add(run.slice(i, i + 2));
    }
    if (run.length === 1) tokens.add(run);
  }

  return Array.from(tokens);
}

export function rankSiteTools(siteIndex, query, limit = 18) {
  const tools = siteIndex?.tools || [];
  if (tools.length === 0) return [];

  const tokens = extractQueryTokens(query);
  const scored = tools.map((tool) => {
    const title = (tool.title || '').toLowerCase();
    const menu = (tool.menuPaths || []).join(' ').toLowerCase();
    const url = (tool.url || '').toLowerCase();
    const desc = (tool.description || '').toLowerCase();
    const headings = (tool.headings || []).join(' ').toLowerCase();
    const formHints = (tool.formHints || '').toLowerCase();

    let score = 0;
    for (const tok of tokens) {
      if (title.includes(tok)) score += 6;
      if (menu.includes(tok)) score += 5;
      if (url.includes(tok)) score += 4;
      if (headings.includes(tok)) score += 3;
      if (formHints.includes(tok)) score += 3;
      if (desc.includes(tok)) score += 2;
    }

    // Structural priors
    if ((tool.menuPaths || []).length > 0) score += 1.5;
    if (tool.hasForm) score += 1.0;
    if (tool.hasIframe) score += 0.5;
    score += Math.max(0, 1.5 - (tool.depth || 0) * 0.5);

    return { ...tool, score };
  });

  scored.sort((a, b) => b.score - a.score);
  return scored.slice(0, limit);
}
