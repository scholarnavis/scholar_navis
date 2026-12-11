import test from 'node:test';
import assert from 'node:assert/strict';

import { crawlSite, rankSiteTools } from '../shared/site_crawler.js';

function createMockFetch(pages) {
  return async (url) => {
    const body = pages[url];
    if (!body) {
      return { ok: false, status: 404, headers: { get: () => 'text/html' }, text: async () => '' };
    }
    const isXml = url.endsWith('.xml');
    return {
      ok: true,
      status: 200,
      headers: { get: () => (isXml ? 'application/xml' : 'text/html; charset=utf-8') },
      text: async () => body,
    };
  };
}

test('crawlSite discovers same-origin tools from DOM seeds, BFS, and sitemap while ignoring external links', async () => {
  const pages = {
    'https://portal.org/': `
      <html><head><title>Portal Home</title></head>
      <body>
        <nav>
          <ul>
            <li><a href="/search/qtl">QTL Search</a></li>
            <li><a href="https://external.site.org/away">External</a></li>
          </ul>
        </nav>
      </body></html>
    `,
    'https://portal.org/search/qtl': `
      <html><head><title>QTL &amp; Marker Search</title></head>
      <body><form><label for="trait">Trait</label><select id="trait"><option value="yield">Yield</option></select></form></body></html>
    `,
    'https://portal.org/tools/blast': `
      <html><head><title>BLAST+ Sequence Alignment</title></head><body><h1>BLAST+</h1></body></html>
    `,
    'https://portal.org/sitemap.xml': `
      <urlset><url><loc>https://portal.org/tools/blast</loc></url></urlset>
    `,
  };

  const index = await crawlSite('https://portal.org/', {
    seedMenuItems: [{ url: 'https://portal.org/tools/synteny', label: 'Synteny Viewer', menuPath: 'Tools > Synteny' }],
    fetchImpl: createMockFetch(pages),
    maxPages: 10,
  });

  assert.equal(index.origin, 'https://portal.org');
  const urls = index.tools.map((t) => t.url);
  assert.ok(urls.includes('https://portal.org/search/qtl'));
  assert.ok(urls.includes('https://portal.org/tools/blast'));
  assert.ok(urls.includes('https://portal.org/tools/synteny'));
  assert.ok(!urls.some((u) => u.includes('external.site.org')));

  // Cross-lingual query ranking: Chinese "序列比对" should rank BLAST highest
  const rankedBlast = rankSiteTools(index, '我想做序列比对', 3);
  assert.equal(rankedBlast[0].url, 'https://portal.org/tools/blast');

  const rankedQtl = rankSiteTools(index, '查找性状 QTL', 3);
  assert.equal(rankedQtl[0].url, 'https://portal.org/search/qtl');
});
