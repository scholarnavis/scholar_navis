// Pure-JS DOM snapshot merger, prompt builder, and structured guide JSON parser

import { rankSiteTools } from './site_crawler.js';

export function mergeFrameSnapshots(frameResults = []) {
  const valid = frameResults.filter((f) => f && typeof f === 'object');
  valid.sort((a, b) => (a.frameId ?? 9999) - (b.frameId ?? 9999));

  const topFrame = valid.find((f) => f.isTopFrame || f.frameId === 0) || valid[0] || {};
  const menus = [];
  const forms = [];
  const controls = [];
  const headings = [];
  const downloads = [];
  const seenDownloadUrls = new Set();
  const tables = [];
  const sequences = [];
  const accessions = [];
  const seenAccKeys = new Set();

  for (const f of valid) {
    const frameId = f.frameId ?? 0;
    const frameUrl = f.url || '';
    for (const h of f.headings || []) {
      headings.push({ ...h, frameId });
    }
    for (const m of f.menus || []) {
      menus.push({ ...m, frameId, frameUrl });
    }
    for (const form of f.forms || []) {
      forms.push({ ...form, frameId, frameUrl });
    }
    for (const ctrl of f.controls || []) {
      controls.push({ ...ctrl, frameId, frameUrl });
    }
    for (const dl of f.downloads || []) {
      if (!dl?.url || seenDownloadUrls.has(dl.url)) continue;
      seenDownloadUrls.add(dl.url);
      downloads.push({ ...dl, frameId, frameUrl });
    }
    for (const tbl of f.tables || []) {
      tables.push({ ...tbl, frameId, frameUrl });
    }
    for (const seq of f.sequences || []) {
      sequences.push({ ...seq, frameId, frameUrl });
    }
    for (const acc of f.accessions || []) {
      if (!acc?.id) continue;
      const key = `${acc.type || ''}:${acc.id}`;
      if (seenAccKeys.has(key)) continue;
      seenAccKeys.add(key);
      accessions.push(acc);
    }
  }

  return {
    topUrl: topFrame.url || '',
    topTitle: topFrame.title || '',
    frameCount: valid.length,
    frames: valid.map((f) => ({
      frameId: f.frameId ?? 0,
      url: f.url || '',
      title: f.title || '',
      isTopFrame: Boolean(f.isTopFrame || f.frameId === 0),
    })),
    headings: headings.slice(0, 30),
    menus: menus.slice(0, 120),
    forms,
    controls: controls.slice(0, 60),
    downloads: downloads.slice(0, 50),
    tables: tables.slice(0, 15),
    sequences: sequences.slice(0, 12),
    accessions: accessions.slice(0, 30),
  };
}

export function buildDownloadsDigest(snapshot, maxItems = 20) {
  const downloads = snapshot?.downloads || [];
  if (downloads.length === 0) return '';
  return downloads
    .slice(0, maxItems)
    .map(
      (d, idx) =>
        `${idx + 1}. [${d.ext || 'file'}] ${d.label || d.filename} -> url="${d.url}" selector="${d.selector || ''}" frame_id=${d.frameId ?? 0}`
    )
    .join('\n');
}

export function buildTablesAndSequencesDigest(snapshot, maxTables = 6, maxSeqs = 4) {
  const lines = [];
  const tables = snapshot?.tables || [];
  for (const [idx, tbl] of tables.slice(0, maxTables).entries()) {
    const hdr = (tbl.headers || []).join(' | ');
    const title = tbl.caption ? ` "${tbl.caption}"` : '';
    lines.push(
      `Table #${idx + 1}${title} (${tbl.rowCount}x${tbl.colCount}, selector="${tbl.selector || ''}", frame_id=${tbl.frameId ?? 0}): [${hdr}]`
    );
  }
  const sequences = snapshot?.sequences || [];
  for (const [idx, seq] of sequences.slice(0, maxSeqs).entries()) {
    lines.push(
      `Block #${idx + 1} [${seq.kind || 'text'}] "${seq.label || ''}" (${seq.lineCount || 0} lines, ${seq.charCount || 0} chars, selector="${seq.selector || ''}", frame_id=${seq.frameId ?? 0}): ${seq.preview || ''}`
    );
  }
  return lines.join('\n');
}

export function buildAccessionsDigest(snapshot, maxItems = 20) {
  const accs = snapshot?.accessions || [];
  if (accs.length === 0) return '';
  return accs
    .slice(0, maxItems)
    .map((a) => `${a.type}: ${a.id}`)
    .join(' | ');
}

export function buildFormDigest(snapshot, maxForms = 10, maxOptionsPerSelect = 45) {
  const forms = snapshot?.forms || [];
  if (forms.length === 0) return '(当前页面及可访问 iframe 中未检测到交互式表单)';

  const lines = [];
  for (const [idx, form] of forms.slice(0, maxForms).entries()) {
    const frameTag = form.frameId ? ` [iframe#${form.frameId}: ${form.frameUrl}]` : ' [主页面]';
    lines.push(
      `Form #${idx + 1}${frameTag} action="${form.action || ''}" method=${form.method || 'GET'} selector="${form.selector || ''}"`
    );

    for (const sel of (form.selects || []).slice(0, 20)) {
      const label = sel.label || sel.name || sel.id || 'unnamed-select';
      const total = sel.totalOptions ?? (sel.options || []).length;
      const opts = (sel.options || []).slice(0, maxOptionsPerSelect).map((o) => {
        const prefix = o.group ? `[${o.group}] ` : '';
        const star = o.selected ? '*' : '';
        return `${star}${prefix}${o.text} (value="${o.value}")`;
      });
      lines.push(
        `  - <select> "${label}" selector="${sel.selector}" frame_id=${form.frameId ?? 0} current="${sel.currentValue || ''}" (${total} options): ${opts.join(' | ')}`
      );
    }

    for (const inp of (form.inputs || []).slice(0, 20)) {
      const label = inp.label || inp.placeholder || inp.name || inp.id || inp.type;
      lines.push(
        `  - <${inp.tag || 'input'} type=${inp.type || 'text'}> "${label}" selector="${inp.selector}" frame_id=${form.frameId ?? 0} value="${inp.value || ''}"`
      );
    }

    for (const btn of (form.buttons || []).slice(0, 8)) {
      lines.push(
        `  - <button> "${btn.text}" selector="${btn.selector}" frame_id=${form.frameId ?? 0}`
      );
    }
  }
  return lines.join('\n');
}

export function buildMenuDigest(snapshot, maxItems = 70) {
  const menus = snapshot?.menus || [];
  if (menus.length === 0) return '(未提取到明确导航菜单条目)';

  return menus
    .slice(0, maxItems)
    .map((m) => {
      const parents = (m.parentSelectors || []).length
        ? ` parents=${JSON.stringify(m.parentSelectors)}`
        : '';
      const hidden = m.isHidden ? ' [折叠/悬停项]' : '';
      return `- [${m.menuPath || m.label}]${hidden} url="${m.href || ''}" selector="${m.selector}" frame_id=${m.frameId ?? 0}${parents}`;
    })
    .join('\n');
}

export function buildSiteIndexDigest(siteIndex, userQuery, maxItems = 18) {
  if (!siteIndex || !siteIndex.tools?.length) {
    return '(全站工具索引尚未建立或为空，可先基于当前页导航推理，或提示用户点击“扫描站点”)';
  }
  const ranked = rankSiteTools(siteIndex, userQuery, maxItems);
  return ranked
    .map((t, i) => {
      const paths = (t.menuPaths || []).length ? `菜单路径: ${t.menuPaths.slice(0, 2).join(' / ')}` : '';
      const form = t.formHints ? `表单字段: ${t.formHints}` : '';
      return `${i + 1}. ${t.title || t.url} -> ${t.url}${paths ? ` | ${paths}` : ''}${form ? ` | ${form}` : ''}`;
    })
    .join('\n');
}

export function summarizeWebContextForTab({
  pageSnapshot = null,
  siteIndex = null,
  guideState = null,
  lastPlan = null,
  userQuery = '',
} = {}) {
  const topUrl = pageSnapshot?.topUrl || '';
  let siteOrigin = siteIndex?.origin || '';
  if (!siteOrigin && topUrl) {
    try {
      siteOrigin = new URL(topUrl).origin;
    } catch {
      siteOrigin = '';
    }
  }

  return {
    topUrl,
    topTitle: pageSnapshot?.topTitle || '',
    siteOrigin,
    siteToolsDigest: buildSiteIndexDigest(siteIndex, userQuery, 24),
    menusDigest: buildMenuDigest(pageSnapshot, 70),
    formsDigest: buildFormDigest(pageSnapshot, 10, 45),
    downloadsDigest: buildDownloadsDigest(pageSnapshot, 20),
    tablesDigest: buildTablesAndSequencesDigest(pageSnapshot, 6, 4),
    accessionsDigest: buildAccessionsDigest(pageSnapshot, 20),
    activeGuide: guideState?.active
      ? {
          active: true,
          summary: guideState.summary || '',
          currentIndex: guideState.currentIndex || 0,
          steps: (guideState.steps || []).map((s) => ({
            step_number: s.step_number,
            title: s.title,
            target_url: s.target_url || '',
            selector: s.selector || '',
          })),
        }
      : null,
    lastPlanSummary: lastPlan?.summary || lastPlan?.recommended_tool?.title || '',
    updatedAt: Date.now(),
  };
}

export function buildGuideMessages({
  userQuery,
  pageSnapshot,
  siteIndex,
  history = [],
  activeGuide = null,
  language = 'zh',
  images = [],
}) {
  const langRule =
    language === 'en'
      ? 'Respond in clear, helpful English for all user-facing text (`reply`, `summary`, `title`, `instruction`, `reason`).'
      : '请使用清晰、友好的简体中文撰写所有面向用户的文本（`reply`、`summary`、`title`、`instruction`、`reason`）。';

  const systemPrompt = `你是嵌入在浏览器右侧边栏中的“科研与生信网页操作引导助手”（Scholar Navis Web Guide）。
你的职责是帮助科研人员在陌生或复杂的生物信息学数据库与科研门户（如 CottonGen、TAIR、NCBI、Ensembl、Phytozome 等任意网站）中：
1. 根据【全站工具索引】和【当前页面导航菜单】，精准定位用户要找的工具入口、菜单层级路径或直达 URL；
2. 解析当前页面及嵌入 iframe 中的【表单与 <select> 下拉选项】，用通俗易懂的科研语言解释各个基因组版本、序列类型、数据库子集、算法参数应该如何选择；
3. 识别【页面可下载数据集、表格与序列块】，帮助用户定位需要下载的文件入口并生成分步可执行的高亮引导计划（guide_steps）。

严格约束：
- ${langRule}
- 只能使用下方上下文中真实存在的 selector、parent_selectors、frame_id、url 和 <select> option value；绝对不要编造不存在的 CSS 选择器或下拉值。
- 【关键可读性要求】对于所有 <select> 下拉框：\`recommended_label\` 和 \`value_label\` 必须填写界面上可见的选项文本（例如 "Gossypium hirsutum TM-1 v2.1"），绝不要填写内部枚举数字或后台编码（如 "14"、"tm1_v2"）；同时在 \`reply\`、\`instruction\`、\`reason\` 中也一律使用可读的选项文本，不要直接对用户展示内部枚举值！内部 value 仅放入 \`recommended_value\` / \`value\` 用于程序自动填入。
- 如果所需工具不在当前页面而在【全站工具索引】的其他 URL 中，第一步 action_type 设为 "navigate"（或先点击对应菜单项并设置 target_url），并告知用户跳转后助手会自动续接。
- 如果元素位于悬停/折叠下拉菜单中，请原样保留上下文提供的 parent_selectors 数组，插件会依次触发悬停/点击展开。
- 输出必须是单个合法 JSON 对象（不要用多余解释包裹），字段规范如下：
{
  "reply": "给出清晰的操作建议、菜单路径和参数含义解读（写可读选项名，不写枚举数值）",
  "summary": "简短的引导流程标题（不超过20字）",
  "recommended_tool": {
    "title": "推荐工具名（可选）",
    "url": "直达链接（可选）",
    "menu_path": "如 Tools > BLAST+（可选）"
  },
  "field_recommendations": [
    {
      "field_label": "表单字段名称",
      "selector": "准确 CSS selector",
      "frame_id": 0,
      "recommended_value": "精确匹配 <select> option 的 value，或建议填入的文本",
      "recommended_label": "用户可见的选项文本（必填，不要填枚举数值）",
      "reason": "通俗科研语言解释为什么推荐这一项"
    }
  ],
  "guide_steps": [
    {
      "step_number": 1,
      "title": "步骤标题",
      "instruction": "气泡里展示给用户的具体操作提示（写可读选项名，不写枚举数值）",
      "action_type": "hover|click|select|input|navigate|inspect",
      "selector": "准确 CSS selector（navigate 时可空）",
      "parent_selectors": ["祖先悬停菜单 selector"],
      "target_url": "若点击会跳转或需要直接打开的 URL（可选）",
      "url_pattern": "跳转后目标页 URL 包含的子串，用于跨页状态机匹配（可选）",
      "frame_id": 0,
      "frame_url_hint": "若在 iframe 内，填 iframe URL 子串（可选）",
      "value": "select/input 精确匹配值（可选）",
      "value_label": "若为 select，必填可见选项展示文本（可选）",
      "opens_new_tab": false
    }
  ]
}`;

  const frameList = (pageSnapshot?.frames || [])
    .map((f) => `- frame_id=${f.frameId} (${f.isTopFrame ? 'Top' : 'Iframe'}): ${f.url}`)
    .join('\n');

  const accessionsDigest = buildAccessionsDigest(pageSnapshot);
  const downloadsDigest = buildDownloadsDigest(pageSnapshot);
  const tablesDigest = buildTablesAndSequencesDigest(pageSnapshot);

  const activeGuideText = activeGuide?.active
    ? `\n【当前进行中的引导】${activeGuide.summary || ''}（当前第 ${(activeGuide.currentIndex || 0) + 1}/${activeGuide.steps?.length || 0} 步）`
    : '';

  const contextBlock = [
    `【当前页面】${pageSnapshot?.topTitle || '(无标题)'} | ${pageSnapshot?.topUrl || ''}`,
    frameList ? `【Frame 列表】\n${frameList}` : '',
    accessionsDigest ? `【页面识别到的编号/Accessions】\n${accessionsDigest}` : '',
    downloadsDigest ? `【页面可下载数据集与链接】\n${downloadsDigest}` : '',
    tablesDigest ? `【页面表格与序列文本块】\n${tablesDigest}` : '',
    `【全站工具索引（按相关性排序）】\n${buildSiteIndexDigest(siteIndex, userQuery)}`,
    `【当前页面菜单与导航元素】\n${buildMenuDigest(pageSnapshot)}`,
    `【当前页面表单与 <select> 选项】\n${buildFormDigest(pageSnapshot)}`,
    activeGuideText,
  ]
    .filter(Boolean)
    .join('\n\n');

  const trimmedHistory = (history || [])
    .slice(-6)
    .filter((m) => m && (m.role === 'user' || m.role === 'assistant') && m.content)
    .map((m) => ({ role: m.role, content: String(m.content).slice(0, 1200) }));

  const userText = `${contextBlock}\n\n【用户科研问题】\n${userQuery}`;
  const validImages = Array.isArray(images)
    ? images.filter((u) => typeof u === 'string' && u.startsWith('data:image/'))
    : [];
  const userContent = validImages.length > 0
    ? [
        { type: 'text', text: userText },
        ...validImages.map((url) => ({ type: 'image_url', image_url: { url } })),
      ]
    : userText;

  return [
    { role: 'system', content: systemPrompt },
    ...trimmedHistory,
    {
      role: 'user',
      content: userContent,
    },
  ];
}

function extractFirstJsonObject(text) {
  const start = text.indexOf('{');
  if (start === -1) return null;
  let depth = 0;
  let inString = false;
  let escaped = false;
  for (let i = start; i < text.length; i += 1) {
    const ch = text[i];
    if (inString) {
      if (escaped) escaped = false;
      else if (ch === '\\') escaped = true;
      else if (ch === '"') inString = false;
    } else {
      if (ch === '"') inString = true;
      else if (ch === '{') depth += 1;
      else if (ch === '}') {
        depth -= 1;
        if (depth === 0) return text.slice(start, i + 1);
      }
    }
  }
  return null;
}

function isGuidePayloadObject(obj) {
  return Boolean(
    obj &&
      typeof obj === 'object' &&
      !Array.isArray(obj) &&
      ('guide_steps' in obj || 'field_recommendations' in obj || 'recommended_tool' in obj || 'reply' in obj)
  );
}

export function parseGuideResponse(rawText) {
  const cleaned = String(rawText || '')
    .replace(/<think>[\s\S]*?<\/think>/gi, '')
    .trim();

  let parsed = null;
  let proseOutside = '';

  // 1. Check fenced ```json blocks from last to first (supports Markdown + trailing guide JSON)
  const fences = Array.from(cleaned.matchAll(/```(?:json)?\s*([\s\S]*?)```/gi));
  for (let i = fences.length - 1; i >= 0; i -= 1) {
    const match = fences[i];
    try {
      const candidate = JSON.parse(match[1].trim());
      if (isGuidePayloadObject(candidate)) {
        parsed = candidate;
        proseOutside = (cleaned.slice(0, match.index) + cleaned.slice(match.index + match[0].length)).trim();
        break;
      }
    } catch {
      // Ignore non-JSON or unrelated code blocks
    }
  }

  // 2. Fall back to raw JSON or first JSON object in text
  if (!parsed) {
    try {
      const direct = JSON.parse(cleaned);
      if (isGuidePayloadObject(direct)) parsed = direct;
    } catch {
      const candidate = extractFirstJsonObject(cleaned);
      if (candidate) {
        try {
          const obj = JSON.parse(candidate);
          if (isGuidePayloadObject(obj)) parsed = obj;
        } catch {
          parsed = null;
        }
      }
    }
  }

  if (!parsed) {
    return {
      reply: cleaned || '未收到有效回复。',
      summary: '',
      recommended_tool: null,
      field_recommendations: [],
      guide_steps: [],
    };
  }

  const guideSteps = Array.isArray(parsed.guide_steps)
    ? parsed.guide_steps
        .filter((s) => s && typeof s === 'object')
        .map((s, idx) => ({
          step_number: Number(s.step_number) || idx + 1,
          title: String(s.title || `步骤 ${idx + 1}`),
          instruction: String(s.instruction || s.reason || ''),
          action_type: String(s.action_type || 'inspect'),
          selector: s.selector ? String(s.selector) : '',
          parent_selectors: Array.isArray(s.parent_selectors)
            ? s.parent_selectors.map(String).filter(Boolean)
            : [],
          target_url: s.target_url ? String(s.target_url) : '',
          url_pattern: s.url_pattern ? String(s.url_pattern) : '',
          frame_id: Number.isFinite(Number(s.frame_id)) ? Number(s.frame_id) : 0,
          frame_url_hint: s.frame_url_hint ? String(s.frame_url_hint) : '',
          value: s.value !== undefined && s.value !== null ? String(s.value) : '',
          value_label:
            s.value_label !== undefined && s.value_label !== null
              ? String(s.value_label)
              : s.valueLabel !== undefined && s.valueLabel !== null
                ? String(s.valueLabel)
                : '',
          opens_new_tab: Boolean(s.opens_new_tab),
        }))
    : [];

  const fieldRecs = Array.isArray(parsed.field_recommendations)
    ? parsed.field_recommendations
        .filter((r) => r && typeof r === 'object')
        .map((r) => ({
          field_label: String(r.field_label || ''),
          selector: r.selector ? String(r.selector) : '',
          frame_id: Number.isFinite(Number(r.frame_id)) ? Number(r.frame_id) : 0,
          recommended_value:
            r.recommended_value !== undefined && r.recommended_value !== null
              ? String(r.recommended_value)
              : '',
          recommended_label: String(r.recommended_label || r.recommended_value || ''),
          reason: String(r.reason || ''),
        }))
    : [];

  const replyText = proseOutside
    ? proseOutside
    : String(parsed.reply || parsed.summary || '已生成操作引导。');

  return {
    reply: replyText,
    summary: String(parsed.summary || ''),
    recommended_tool:
      parsed.recommended_tool && typeof parsed.recommended_tool === 'object'
        ? {
            title: String(parsed.recommended_tool.title || ''),
            url: String(parsed.recommended_tool.url || ''),
            menu_path: String(parsed.recommended_tool.menu_path || ''),
          }
        : null,
    field_recommendations: fieldRecs,
    guide_steps: guideSteps,
  };
}

function findMatchingSelectInSnapshot(snapshot, selector, frameId = 0) {
  if (!snapshot || !selector || !Array.isArray(snapshot.forms)) return null;
  let fallback = null;
  for (const form of snapshot.forms) {
    const fId = Number.isFinite(Number(form.frameId)) ? Number(form.frameId) : 0;
    for (const sel of form.selects || []) {
      if (sel.selector === selector) {
        if (fId === Number(frameId ?? 0)) return sel;
        if (!fallback) fallback = sel;
      }
    }
  }
  return fallback;
}

function matchSelectOption(selectObj, rawValue, rawLabel = '') {
  const opts = Array.isArray(selectObj?.options) ? selectObj.options : [];
  if (opts.length === 0) return null;

  const valStr = rawValue !== undefined && rawValue !== null ? String(rawValue).trim() : '';
  const lblStr = rawLabel !== undefined && rawLabel !== null ? String(rawLabel).trim() : '';

  if (valStr) {
    const exactVal = opts.find((o) => String(o.value ?? '') === valStr);
    if (exactVal) return exactVal;
    const lowVal = valStr.toLowerCase();
    const ciVal = opts.find((o) => String(o.value ?? '').toLowerCase() === lowVal);
    if (ciVal) return ciVal;
  }

  for (const cand of [lblStr, valStr]) {
    if (!cand) continue;
    const low = cand.toLowerCase();
    const exactText = opts.find((o) => String(o.text || '').trim().toLowerCase() === low);
    if (exactText) return exactText;
  }

  for (const cand of [lblStr, valStr]) {
    if (!cand || cand.length < 2) continue;
    const low = cand.toLowerCase();
    const partial = opts.find((o) => String(o.text || '').trim().toLowerCase().includes(low));
    if (partial) return partial;
  }

  return null;
}

/**
 * Resolve human-readable <option> labels from the live DOM snapshot for all
 * `field_recommendations` and `guide_steps`, ensuring internal enum IDs/numbers
 * never leak into visible cards or spotlight bubbles.
 */
export function resolveSelectLabelsInPlan(plan, pageSnapshot) {
  if (!plan || typeof plan !== 'object') return plan;
  if (!pageSnapshot || !Array.isArray(pageSnapshot.forms)) return plan;

  const fieldRecs = Array.isArray(plan.field_recommendations)
    ? plan.field_recommendations.map((rec) => {
        if (!rec || !rec.selector) return rec;
        const sel = findMatchingSelectInSnapshot(pageSnapshot, rec.selector, rec.frame_id);
        if (!sel) return rec;
        const opt = matchSelectOption(sel, rec.recommended_value, rec.recommended_label);
        if (!opt) return rec;
        const text = String(opt.text || '').trim();
        return {
          ...rec,
          recommended_value: opt.value !== undefined && opt.value !== null ? String(opt.value) : rec.recommended_value,
          recommended_label: text || rec.recommended_label || rec.recommended_value,
        };
      })
    : [];

  const guideSteps = Array.isArray(plan.guide_steps)
    ? plan.guide_steps.map((step) => {
        if (!step || !step.selector) return step;
        const sel = findMatchingSelectInSnapshot(pageSnapshot, step.selector, step.frame_id);
        if (!sel) return step;
        const opt = matchSelectOption(sel, step.value, step.value_label);
        if (!opt) return step;
        const text = String(opt.text || '').trim();
        return {
          ...step,
          value: opt.value !== undefined && opt.value !== null ? String(opt.value) : step.value,
          value_label: text || step.value_label || step.value,
        };
      })
    : [];

  return {
    ...plan,
    field_recommendations: fieldRecs,
    guide_steps: guideSteps,
  };
}
