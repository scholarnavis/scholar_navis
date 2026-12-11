import test from 'node:test';
import assert from 'node:assert/strict';

import { extractPageSummary, parseSitemapXml } from '../shared/html_parser.js';

test('extractPageSummary parses nested menus, forms with optgroups, and iframes', () => {
  const html = `
    <!doctype html>
    <html>
      <head>
        <title>Plant Bio Portal &amp; Database</title>
        <meta name="description" content="Comparative genomics &amp; breeding portal" />
      </head>
      <body>
        <nav class="main-nav">
          <ul>
            <li>
              <a href="#">Tools</a>
              <ul>
                <li><a href="/tools/blast">BLAST+ Search</a></li>
                <li><a href="/tools/jbrowse">JBrowse Genome Browser</a></li>
              </ul>
            </li>
            <li><a href="/files/genome.fasta.gz">Download FASTA</a></li>
            <li><a href="javascript:void(0)">Noop</a></li>
          </ul>
        </nav>
        <h1>Search Sequences</h1>
        <form id="blast-form" action="/tools/blast/run" method="POST">
          <label for="db-sel">Target Genome Assembly</label>
          <select id="db-sel" name="database">
            <optgroup label="Diploid">
              <option value="G_raimondii_v2">G. raimondii v2.1</option>
            </optgroup>
            <optgroup label="Tetraploid">
              <option value="G_hirsutum_TM1_v3" selected>G. hirsutum TM-1 v3.1</option>
            </optgroup>
          </select>
          <input type="text" name="query_seq" placeholder="Paste FASTA" />
          <input type="submit" value="Run BLAST" />
        </form>
        <iframe src="/embed/jbrowse/?loc=Chr01" title="JBrowse View"></iframe>
      </body>
    </html>
  `;

  const summary = extractPageSummary(html, 'https://example.org/home');
  assert.equal(summary.title, 'Plant Bio Portal & Database');
  assert.equal(summary.description, 'Comparative genomics & breeding portal');
  assert.deepEqual(summary.headings, [{ level: 'h1', text: 'Search Sequences' }]);

  const blastMenu = summary.menuItems.find((m) => m.url === 'https://example.org/tools/blast');
  assert.ok(blastMenu);
  assert.equal(blastMenu.menuPath, 'Tools > BLAST+ Search');

  assert.equal(summary.forms.length, 1);
  assert.equal(summary.forms[0].selects[0].label, 'Target Genome Assembly');
  assert.equal(summary.forms[0].selects[0].options.length, 2);
  assert.equal(summary.forms[0].selects[0].options[1].group, 'Tetraploid');
  assert.equal(summary.forms[0].selects[0].options[1].selected, true);
  assert.deepEqual(summary.forms[0].buttons, ['Run BLAST']);

  assert.equal(summary.iframes.length, 1);
  assert.equal(summary.iframes[0].src, 'https://example.org/embed/jbrowse/?loc=Chr01');
});

test('parseSitemapXml filters binary URLs and resolves relative/absolute locs', () => {
  const xml = `
    <?xml version="1.0" encoding="UTF-8"?>
    <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <url><loc>https://bio.example.org/tools/qtl</loc></url>
      <url><loc>/tools/synteny</loc></url>
      <url><loc>https://bio.example.org/data/dump.zip</loc></url>
    </urlset>
  `;
  const parsed = parseSitemapXml(xml, 'https://bio.example.org');
  assert.equal(parsed.isIndex, false);
  assert.deepEqual(parsed.pageUrls, [
    'https://bio.example.org/tools/qtl',
    'https://bio.example.org/tools/synteny',
  ]);
});
