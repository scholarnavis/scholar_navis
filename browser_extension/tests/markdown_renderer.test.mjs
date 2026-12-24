import assert from 'node:assert/strict';
import test from 'node:test';

import {
  cleanSyncedText,
  renderMarkdownSafe,
  renderMathSegment,
  sanitizeHref,
} from '../shared/markdown_renderer.js';

function createMockDocument() {
  class MockClassList {
    constructor(el) {
      this.el = el;
      this.set = new Set();
    }
    add(...names) {
      for (const n of names) {
        if (n) this.set.add(n);
      }
    }
    remove(...names) {
      for (const n of names) this.set.delete(n);
    }
    toggle(name, force) {
      if (force === undefined) {
        if (this.set.has(name)) this.set.delete(name);
        else this.set.add(name);
      } else if (force) {
        this.set.add(name);
      } else {
        this.set.delete(name);
      }
    }
    contains(n) {
      return this.set.has(n);
    }
    toString() {
      return [...this.set].join(' ');
    }
  }

  class MockText {
    constructor(data) {
      this.nodeType = 3;
      this.data = String(data ?? '');
    }
    get textContent() {
      return this.data;
    }
  }

  class MockElement {
    constructor(tagName, ownerDocument) {
      this.nodeType = 1;
      this.tagName = String(tagName).toLowerCase();
      this.ownerDocument = ownerDocument;
      this.children = [];
      this.attrs = {};
      this.style = {};
      this.classList = new MockClassList(this);
      this.listeners = {};
    }
    set className(val) {
      this.classList.set = new Set(String(val || '').split(/\s+/).filter(Boolean));
    }
    get className() {
      return this.classList.toString();
    }
    set textContent(val) {
      this.children = [new MockText(val)];
    }
    get textContent() {
      return this.children.map((c) => c.textContent).join('');
    }
    setAttribute(k, v) {
      if (k === 'class') this.className = v;
      else this.attrs[k] = String(v);
    }
    getAttribute(k) {
      if (k === 'class') return this.className;
      return this.attrs[k] ?? null;
    }
    set href(val) {
      this.attrs.href = String(val);
    }
    get href() {
      return this.attrs.href || '';
    }
    appendChild(node) {
      this.children.push(node);
      return node;
    }
    replaceChildren(...nodes) {
      this.children = [...nodes];
    }
    addEventListener(type, fn) {
      (this.listeners[type] ||= []).push(fn);
    }
    dispatchEvent(evt) {
      for (const fn of this.listeners[evt?.type] || []) fn(evt);
    }
    queryAll(pred) {
      const out = [];
      for (const c of this.children) {
        if (c.nodeType === 1) {
          if (pred(c)) out.push(c);
          out.push(...c.queryAll(pred));
        }
      }
      return out;
    }
    querySelectorAll(selector) {
      if (selector.startsWith('.')) {
        const classes = selector.slice(1).split('.').filter(Boolean);
        return this.queryAll((el) => classes.every((c) => el.classList.contains(c)));
      }
      const tag = selector.toLowerCase();
      return this.queryAll((el) => el.tagName === tag);
    }
    querySelector(selector) {
      return this.querySelectorAll(selector)[0] || null;
    }
  }

  const doc = {
    createElement(tag) {
      return new MockElement(tag, doc);
    },
    createElementNS(_ns, tag) {
      return new MockElement(tag, doc);
    },
    createTextNode(text) {
      return new MockText(text);
    },
  };
  return doc;
}

test('renders horizontal rules (---, ***, ___) as <hr> instead of literal text', () => {
  const doc = createMockDocument();
  const root = doc.createElement('div');
  renderMarkdownSafe(
    root,
    ['最省时、省力的做法。', '', '---', '', '### 二、 网站上的两条实战路线对比', '***', '___'].join('\n'),
    { doc }
  );

  const hrs = root.querySelectorAll('hr');
  assert.equal(hrs.length, 3);
  assert.equal(root.querySelector('.md-h3')?.textContent, '二、 网站上的两条实战路线对比');
  assert.ok(!root.textContent.includes('---'));
});

test('renders inline LaTeX math inside bold text and list items', () => {
  const doc = createMockDocument();
  const root = doc.createElement('div');
  renderMarkdownSafe(
    root,
    '1. **路线 A：基因 $\\rightarrow$ SNP （推荐您当前继续走这条）**\n   - **操作顺序**：`Convergent Genes` ($P < 1 \\times 10^{-8}$, $\\alpha \\le 0.05$, $H_2O$)',
    { doc }
  );

  const ol = root.querySelector('ol');
  assert.ok(ol);
  const topLi = ol.children[0];
  const strong = topLi.querySelector('strong');
  assert.ok(strong);
  const mathSpan = strong.querySelector('.md-math-inline');
  assert.ok(mathSpan);
  assert.equal(mathSpan.textContent, '→');
  assert.ok(strong.textContent.includes('路线 A：基因 → SNP'));

  // Nested <ul> inside the <ol><li>
  const nestedUl = topLi.querySelector('ul');
  assert.ok(nestedUl);
  assert.equal(nestedUl.children.length, 1);
  const subLi = nestedUl.children[0];
  assert.equal(subLi.querySelector('code')?.textContent, 'Convergent Genes');
  assert.ok(subLi.textContent.includes('P < 1 × 10-8'));
  assert.equal(subLi.querySelector('sup')?.textContent, '-8');
  assert.equal(subLi.querySelector('sub')?.textContent, '2');
  assert.ok(subLi.textContent.includes('α ≤ 0.05'));
});

test('preserves currency amounts and bioinformatics underscore gene identifiers', () => {
  const doc = createMockDocument();
  const root = doc.createElement('div');
  renderMarkdownSafe(
    root,
    'Gene `Gh_A01G1234` and bare Ghir_D05G012340.1_v2 cost $50 to $100 with *italic* text and _underlined_ emphasis.',
    { doc }
  );

  const ems = root.querySelectorAll('em');
  assert.deepEqual(
    ems.map((e) => e.textContent),
    ['italic', 'underlined']
  );
  assert.ok(root.textContent.includes('Ghir_D05G012340.1_v2'));
  assert.ok(root.textContent.includes('$50 to $100'));
  assert.equal(root.querySelectorAll('.md-math-inline').length, 0);
});

test('renders fractions, square roots, parentheses math, and display math blocks', () => {
  const doc = createMockDocument();
  const root = doc.createElement('div');
  renderMarkdownSafe(
    root,
    ['Inline \\(x \\approx \\frac{a+b}{c} + \\sqrt{y^2}\\).', '', '$$', 'F_{ST} = \\frac{\\pi_{between} - \\pi_{within}}{\\pi_{between}}', '$$'].join('\n'),
    { doc }
  );

  const inlineMath = root.querySelector('.md-math-inline');
  assert.ok(inlineMath);
  assert.ok(inlineMath.querySelector('.md-frac'));
  assert.ok(inlineMath.querySelector('.md-sqrt'));
  assert.ok(inlineMath.textContent.includes('≈'));

  const blockMath = root.querySelector('.md-math-block');
  assert.ok(blockMath);
  assert.equal(blockMath.querySelector('.md-frac-den')?.textContent, 'πbetween');
});

test('renders GFM tables with alignments, escaped pipes, and inline formatting', () => {
  const doc = createMockDocument();
  const root = doc.createElement('div');
  renderMarkdownSafe(
    root,
    [
      '| Gene | Score | Expression |',
      '| :--- | :---: | ---: |',
      '| **Gh_A01** | $10^{-5}$ | `a | b` and c \\| d |',
      '| [CottonGen](https://www.cottongen.org) | ~~0.1~~ | High |',
    ].join('\n'),
    { doc }
  );

  const table = root.querySelector('table');
  assert.ok(table);
  const ths = table.querySelectorAll('th');
  assert.equal(ths.length, 3);
  assert.equal(ths[0].style.textAlign, 'left');
  assert.equal(ths[1].style.textAlign, 'center');
  assert.equal(ths[2].style.textAlign, 'right');

  const tds = table.querySelectorAll('td');
  assert.equal(tds.length, 6);
  assert.equal(tds[0].querySelector('strong')?.textContent, 'Gh_A01');
  assert.equal(tds[1].querySelector('sup')?.textContent, '-5');
  assert.equal(tds[2].querySelector('code')?.textContent, 'a | b');
  assert.ok(tds[2].textContent.includes('c | d'));
  assert.equal(tds[3].querySelector('a')?.href, 'https://www.cottongen.org');
  assert.equal(tds[4].querySelector('del')?.textContent, '0.1');
});

test('keeps loose numbered lists continuous and supports task lists and blockquotes', () => {
  const doc = createMockDocument();
  const root = doc.createElement('div');
  renderMarkdownSafe(
    root,
    [
      '1. First step',
      '',
      '2. Second step',
      '   - [x] Select genome',
      '   - [ ] Run BLAST',
      '',
      '> **Note**: Always check *E-value* $\\le 10^{-5}$.',
    ].join('\n'),
    { doc }
  );

  const topOls = root.children.filter((c) => c.tagName === 'ol');
  assert.equal(topOls.length, 1);
  assert.equal(topOls[0].children.length, 2);
  const tasks = topOls[0].querySelectorAll('.md-task-item');
  assert.equal(tasks.length, 2);
  assert.ok(tasks[0].querySelector('.md-task-box.checked'));
  assert.ok(!tasks[1].querySelector('.md-task-box.checked'));

  const bq = root.querySelector('blockquote');
  assert.ok(bq);
  assert.equal(bq.querySelector('strong')?.textContent, 'Note');
  assert.equal(bq.querySelector('em')?.textContent, 'E-value');
  assert.ok(bq.textContent.includes('≤ 10-5'));
});

test('renders code fences with language header, copy button, and streaming unclosed fences', () => {
  const doc = createMockDocument();
  const root = doc.createElement('div');
  renderMarkdownSafe(root, '```python\nprint("<div>hello</div>")\n```\n\n```bash\necho streaming', {
    doc,
    copyLabel: '复制',
    copiedLabel: '已复制',
  });

  const wraps = root.querySelectorAll('.md-code-block-wrap');
  assert.equal(wraps.length, 2);
  assert.equal(wraps[0].querySelector('.md-code-lang')?.textContent, 'python');
  assert.equal(wraps[0].querySelector('code')?.textContent, 'print("<div>hello</div>")');
  assert.ok(wraps[0].querySelector('.md-code-copy-btn')?.textContent.includes('复制'));
  assert.equal(wraps[1].querySelector('.md-code-lang')?.textContent, 'bash');
  assert.equal(wraps[1].querySelector('code')?.textContent, 'echo streaming');
});

test('blocks unsafe XSS links and supports bare URLs', () => {
  assert.equal(sanitizeHref('javascript:alert(1)'), '');
  assert.equal(sanitizeHref('data:text/html,<script>alert(1)</script>'), '');
  assert.equal(sanitizeHref('https://www.cottongen.org/blast'), 'https://www.cottongen.org/blast');

  const doc = createMockDocument();
  const root = doc.createElement('div');
  renderMarkdownSafe(
    root,
    'Bad [click](javascript:alert(1)) and good https://www.cottongen.org/search/snp.',
    { doc }
  );
  const links = root.querySelectorAll('a');
  assert.equal(links.length, 1);
  assert.equal(links[0].href, 'https://www.cottongen.org/search/snp');
  assert.ok(root.textContent.includes('click'));
});

test('tags file:// and workspace relative links with navis-local-file-link for host OS opening', () => {
  assert.equal(sanitizeHref('outputs/result.csv'), 'outputs/result.csv');
  assert.equal(sanitizeHref('outputs/../secret.txt'), '');

  const doc = createMockDocument();
  const root = doc.createElement('div');
  renderMarkdownSafe(
    root,
    'Saved [genes.csv](file:///tmp/scholar_workspace/outputs/tab/genes.csv) and [Open Output Folder](outputs/summary.md).',
    { doc }
  );
  const links = root.querySelectorAll('a');
  assert.equal(links.length, 2);
  assert.equal(links[0].className, 'navis-local-file-link');
  assert.equal(links[0].getAttribute('data-file-uri'), 'file:///tmp/scholar_workspace/outputs/tab/genes.csv');
  assert.equal(links[1].className, 'navis-local-file-link');
  assert.equal(links[1].getAttribute('data-workspace-path'), 'outputs/summary.md');
});

test('decodes <error_panel> base64 markers into localized error cards and hides incomplete streaming tags', () => {
  const payload = {
    title: 'Rate Limit Exceeded',
    body: 'Too many requests were sent in a short time, or your account has reached its rate or quota limit.\n\nHow to fix:\n1. Wait a moment and retry;\n2. Check your API quota, balance, or concurrency limits on the provider dashboard;\n3. Or switch to another model or provider.\n\n{provider_block}',
    details: 'HTTP 429: quota exhausted for model gemini-2.5-pro',
    i18n: {
      title_key: 'Rate Limit Exceeded',
      body_key:
        'Too many requests were sent in a short time, or your account has reached its rate or quota limit.\n\nHow to fix:\n1. Wait a moment and retry;\n2. Check your API quota, balance, or concurrency limits on the provider dashboard;\n3. Or switch to another model or provider.\n\n{provider_block}',
      body_args: {
        provider_block: {
          key: 'Provider message: {provider}',
          args: { provider: 'Quota exceeded' },
        },
      },
    },
  };
  const b64 = Buffer.from(JSON.stringify(payload), 'utf8').toString('base64');
  const marker = `<error_panel data="${b64}"></error_panel>`;

  const doc = createMockDocument();
  const root = doc.createElement('div');
  // Duplicate marker + partial streaming tail
  renderMarkdownSafe(
    root,
    `Intro text.\n\n${marker}\n${marker}\n<error_panel data="eyJ0aXRsZSI6`,
    { doc, lang: 'zh', errorDetailsLabel: '查看技术详情' }
  );

  const panels = root.querySelectorAll('.md-error-panel');
  assert.equal(panels.length, 1);
  assert.ok(panels[0].querySelector('.md-error-panel-title')?.textContent.includes('触发速率限制'));
  assert.ok(panels[0].querySelector('.md-error-panel-body')?.textContent.includes('短时间内发送了过多请求'));
  assert.ok(panels[0].querySelector('.md-error-panel-body')?.textContent.includes('服务端返回：Quota exceeded'));
  assert.equal(panels[0].querySelector('.md-error-details-summary')?.textContent, '查看技术详情');
  assert.ok(panels[0].querySelector('.md-error-details-pre')?.textContent.includes('HTTP 429'));
  assert.ok(!root.textContent.includes('eyJ0aXRs'));

  // Standalone cleanSyncedText also strips raw base64
  const cleaned = cleanSyncedText(`Hello ${marker}`);
  assert.ok(cleaned.includes('触发速率限制'));
  assert.ok(!cleaned.includes(b64));
});

test('cleanSyncedText strips think blocks, desktop citation footer, and unwraps ref:// links safely', () => {
  const cleaned = cleanSyncedText(
    '<think>secret</think><mcp_process>Checking workspace files</mcp_process>\n[mcp_process]trace[/mcp_process]\n' +
      '<b>结果</b>：参考 <a href="ref://1">[1]</a><br>' +
      '```html\n<div>keep inside code</div>\n```' +
      '<br><hr style="color:gray"><footer>refs</footer>'
  );
  assert.ok(!cleaned.includes('secret'));
  assert.ok(!cleaned.includes('mcp_process'));
  assert.ok(!cleaned.includes('Checking workspace files'));
  assert.ok(!cleaned.includes('<footer>'));
  assert.ok(cleaned.includes('**结果**：参考 [1]'));
  assert.ok(cleaned.includes('<div>keep inside code</div>'));

  const streamingCleaned = cleanSyncedText('Hello\n<mcp_process>Checking workspace files');
  assert.equal(streamingCleaned, 'Hello');
});

test('renderMathSegment produces upright function spans and Greek symbols', () => {
  const doc = createMockDocument();
  const el = renderMathSegment('\\log_2(\\Delta + \\Omega)', false, doc);
  assert.equal(el.querySelector('.md-math-fn')?.textContent, 'log');
  assert.equal(el.querySelector('sub')?.textContent, '2');
  assert.ok(el.textContent.includes('Δ + Ω'));
});

test('renders diff code fences with +N/-M stats badge and colored diff rows', () => {
  const doc = createMockDocument();
  const root = doc.createElement('div');
  renderMarkdownSafe(
    root,
    [
      '```diff',
      '--- a/plan.md',
      '+++ b/plan.md',
      '@@ -1,2 +1,3 @@',
      '-old line',
      '+new line 1',
      '+new line 2',
      ' context line',
      '```',
    ].join('\n'),
    { doc }
  );

  assert.equal(root.querySelector('.md-diff-stat-add')?.textContent, '+2');
  assert.equal(root.querySelector('.md-diff-stat-del')?.textContent, '-1');
  assert.equal(root.querySelectorAll('.md-diff-add').length, 2);
  assert.equal(root.querySelectorAll('.md-diff-del').length, 1);
  assert.equal(root.querySelectorAll('.md-diff-hunk').length, 1);
  assert.equal(root.querySelectorAll('.md-diff-file').length, 2);
});

test('renders synced HTML <img> tags and Markdown images without leaking raw HTML or file:// src', () => {
  const doc = createMockDocument();
  const root = doc.createElement('div');
  const assetUri =
    'file:///home/shiyora/apps/scholar_navis/scholar_workspace/assets/d4/d4c6cd0c60f9081d752125c65bd39fee95cc62dbf2b3249f043c7a74ec46ea0a.png';
  const raw = [
    `<img\nsrc="${assetUri}"\nalt="rice_fgn_full_gwas_manhattan.png" />`,
    '',
    '![Workspace Plot](outputs/plot.png)',
    '',
    '![Remote](https://example.org/fig.png)',
    '',
    "<img src='file:///app/Assets/Icons/pause_circle.svg' width='14' height='14' />",
    '',
    '<img src="javascript:alert(1)" alt="xss" />',
    '',
    '```html',
    `<img src="${assetUri}" alt="literal-code" />`,
    '```',
  ].join('\n');

  renderMarkdownSafe(root, raw, {
    doc,
    imageLoadingLabel: 'Loading...',
    resolveLocalImageSrc: (ref) =>
      ref === 'outputs/plot.png' ? 'data:image/png;base64,AAAA' : '',
  });

  const imgs = root.querySelectorAll('img');
  // 3 real images (assetUri, outputs/plot.png, remote); desktop icon & javascript: blocked; code block untouched
  assert.equal(imgs.length, 3);

  // 1. file:// image does NOT set unsafe file:// src directly; defers to API hydration
  assert.equal(imgs[0].getAttribute('data-local-file-uri'), assetUri);
  assert.equal(imgs[0].getAttribute('src'), null);
  assert.equal(imgs[0].getAttribute('alt'), 'rice_fgn_full_gwas_manhattan.png');

  // 2. Cached relative workspace image resolves synchronously
  assert.equal(imgs[1].getAttribute('data-local-workspace-path'), 'outputs/plot.png');
  assert.equal(imgs[1].getAttribute('src'), 'data:image/png;base64,AAAA');

  // 3. Remote https image sets src directly
  assert.equal(imgs[2].getAttribute('src'), 'https://example.org/fig.png');

  // 4. Raw <img> tag inside fenced code block stays literal text
  const codeText = root.querySelector('code')?.textContent || '';
  assert.ok(codeText.includes('literal-code'));

  // 5. No leaked raw <img> text in paragraphs
  const paraText = root
    .querySelectorAll('p')
    .map((p) => p.textContent)
    .join('\n');
  assert.ok(!paraText.includes('<img'));
  assert.ok(!paraText.includes('javascript:'));
});

test('renders HTTP links (HTML <a>, bare URLs, www, backtick URLs, Markdown) with navis-http-link for tab-mode routing', () => {
  const doc = createMockDocument();
  const root = doc.createElement('div');
  const raw = [
    'HTML link: <a href="https://www.ncbi.nlm.nih.gov/gene/819292">AT2G46340</a>',
    'Bare uppercase: HTTPS://rice.uga.edu/index.shtml and www.arabidopsis.org/index.jsp',
    'Code URL: `https://blast.ncbi.nlm.nih.gov/Blast.cgi` and normal code `foo_bar()`.',
    'Markdown: [Ensembl Plants](https://plants.ensembl.org/)',
  ].join('\n\n');

  renderMarkdownSafe(root, raw, { doc });
  const httpLinks = root.querySelectorAll('.navis-http-link');
  const urls = httpLinks.map((a) => a.getAttribute('data-http-url'));
  assert.deepEqual(urls, [
    'https://www.ncbi.nlm.nih.gov/gene/819292',
    'HTTPS://rice.uga.edu/index.shtml',
    'https://www.arabidopsis.org/index.jsp',
    'https://blast.ncbi.nlm.nih.gov/Blast.cgi',
    'https://plants.ensembl.org/',
  ]);
  assert.equal(httpLinks[0].textContent, 'AT2G46340');
  assert.equal(httpLinks[2].textContent, 'www.arabidopsis.org/index.jsp');
  // Normal non-URL inline code remains plain <code>
  const codes = root.querySelectorAll('code').map((c) => c.textContent);
  assert.ok(codes.includes('foo_bar()'));

  // Transient desktop status-msg banners never leak into rendered prose
  const cleaned = cleanSyncedText(
    "<div class='status-msg' style='color:#05B8CC;'>📄 Loading 1 attached file(s) into memory...</div>\n\nActual reply."
  );
  assert.equal(cleaned, 'Actual reply.');
});

test('decodes <ask_user> and <deep_plan> base64 markers into interactive cards and hides incomplete streaming tags', () => {
  const doc = createMockDocument();
  const root = doc.createElement('div');
  const askPayload = {
    question: '你刚才把文件放到哪里了？',
    context: '这决定下一步解析哪个数据源。',
    options: ['已下载到本地电脑', '已上传到存储桶'],
    allow_custom: true,
  };
  const askB64 = Buffer.from(JSON.stringify(askPayload), 'utf8').toString('base64');
  const askMarker = `<ask_user data="${askB64}"></ask_user>`;

  const planPayload = {
    query: '分析拟南芥基因表型',
    sub_tasks: [
      { query: '子调查 1：花药表达模式', rationale: '定位组织特异性' },
      { query: '子调查 2：敲除突变体表型', rationale: '确认雄性不育机制' },
    ],
  };
  const planB64 = Buffer.from(JSON.stringify(planPayload), 'utf8').toString('base64');
  const planMarker = `<deep_plan data="${planB64}"></deep_plan>`;

  const submitted = [];
  const planActions = [];
  renderMarkdownSafe(
    root,
    `${askMarker}\n\n${planMarker}\n\n<ask_user data="eyJxdWVzdGlvbiI6`,
    {
      doc,
      lang: 'zh',
      onAskUserSubmit: (ans) => submitted.push(ans),
      onDeepPlanAction: (act, pl) => planActions.push([act, pl.subTasks.length]),
    }
  );

  // Never leaks raw base64
  assert.ok(!root.textContent.includes('eyJxdWVzdGlvbiI6'));
  assert.ok(!root.textContent.includes(askB64));
  assert.ok(!root.textContent.includes(planB64));

  const askCards = root.querySelectorAll('.md-ask-user-card');
  assert.equal(askCards.length, 1);
  assert.ok(askCards[0].querySelector('.md-ask-user-title')?.textContent.includes('你刚才把文件放到哪里了？'));
  const optBtns = askCards[0].querySelectorAll('.md-ask-user-option');
  assert.equal(optBtns.length, 2);
  // Select option 1 & submit
  optBtns[0].dispatchEvent({ type: 'click' });
  askCards[0].querySelector('.md-ask-user-submit').dispatchEvent({ type: 'click' });
  assert.deepEqual(submitted, ['已下载到本地电脑']);

  const planCards = root.querySelectorAll('.md-deep-plan-card');
  assert.equal(planCards.length, 1);
  assert.equal(planCards[0].querySelectorAll('.md-deep-plan-subq').length, 2);
  planCards[0].querySelector('.md-deep-plan-confirm').dispatchEvent({ type: 'click' });
  assert.deepEqual(planActions, [['confirm', 2]]);

  // cleanSyncedText also converts both markers into readable text without raw base64
  const plain = cleanSyncedText(`${askMarker}\n${planMarker}`);
  assert.ok(plain.includes('你刚才把文件放到哪里了？'));
  assert.ok(plain.includes('子调查 1：花药表达模式'));
  assert.ok(!plain.includes(askB64));
  assert.ok(!plain.includes(planB64));
});

test('renders <think> blocks as a single merged scrollable panel while cleanSyncedText strips them for copy', () => {
  const doc = createMockDocument();
  const root = doc.createElement('div');
  const raw =
    '<think>Step 1: check WRKY33.</think>\n\n' +
    '<think>Step 2: verify DOI.</think>\n\n' +
    '<thinking>Step 3: synthesize.</thinking>\n\n' +
    'Final answer text.';
  renderMarkdownSafe(root, raw, { doc, lang: 'zh' });

  const panels = root.querySelectorAll('.md-think-panel');
  assert.equal(panels.length, 1);
  assert.equal(panels[0].querySelector('.md-think-summary')?.textContent, '思考过程');
  const thinkBodyText = panels[0].querySelector('.md-think-body')?.textContent || '';
  assert.ok(thinkBodyText.includes('Step 1: check WRKY33.'));
  assert.ok(thinkBodyText.includes('Step 2: verify DOI.'));
  assert.ok(thinkBodyText.includes('Step 3: synthesize.'));
  assert.ok(root.textContent.includes('Final answer text.'));

  // Streaming unclosed <think> renders expanded
  const streamRoot = doc.createElement('div');
  renderMarkdownSafe(streamRoot, '<think>Still reasoning...', { doc, lang: 'zh' });
  const openPanel = streamRoot.querySelector('.md-think-panel');
  assert.ok(openPanel);
  assert.equal(openPanel.open, true);

  // Plain-text cleaner still strips <think> blocks for clipboard copy
  assert.equal(cleanSyncedText(raw), 'Final answer text.');
});
