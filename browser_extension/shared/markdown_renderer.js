// XSS-Safe Research Markdown + LaTeX Math Renderer (DOM-only, zero innerHTML)

import { createSvgIcon } from './icons.js';

const LATEX_SYMBOLS = {
  // Arrows
  rightarrow: '→',
  to: '→',
  leftarrow: '←',
  gets: '←',
  leftrightarrow: '↔',
  Rightarrow: '⇒',
  implies: '⇒',
  Leftarrow: '⇐',
  Leftrightarrow: '⇔',
  iff: '⇔',
  uparrow: '↑',
  downarrow: '↓',
  updownarrow: '↕',
  Uparrow: '⇑',
  Downarrow: '⇓',
  mapsto: '↦',
  longrightarrow: '⟶',
  longleftarrow: '⟵',
  longleftrightarrow: '⟷',
  Longrightarrow: '⟹',
  Longleftarrow: '⟸',
  Longleftrightarrow: '⟺',
  nearrow: '↗',
  searrow: '↘',
  swarrow: '↙',
  nwarrow: '↖',

  // Relations & operators
  le: '≤',
  leq: '≤',
  ge: '≥',
  geq: '≥',
  neq: '≠',
  ne: '≠',
  approx: '≈',
  equiv: '≡',
  sim: '∼',
  simeq: '≃',
  cong: '≅',
  propto: '∝',
  ll: '≪',
  gg: '≫',
  prec: '≺',
  succ: '≻',
  pm: '±',
  mp: '∓',
  times: '×',
  div: '÷',
  cdot: '·',
  ast: '∗',
  star: '⋆',
  circ: '∘',
  bullet: '•',
  oplus: '⊕',
  otimes: '⊗',
  odot: '⊙',
  dagger: '†',
  ddagger: '‡',

  // Big operators, calculus, sets, logic
  sum: '∑',
  prod: '∏',
  coprod: '∐',
  int: '∫',
  iint: '∬',
  iiint: '∭',
  oint: '∮',
  partial: '∂',
  nabla: '∇',
  infty: '∞',
  forall: '∀',
  exists: '∃',
  nexists: '∄',
  in: '∈',
  notin: '∉',
  ni: '∋',
  subset: '⊂',
  subseteq: '⊆',
  nsubseteq: '⊈',
  supset: '⊃',
  supseteq: '⊇',
  cup: '∪',
  cap: '∩',
  bigcup: '⋃',
  bigcap: '⋂',
  setminus: '∖',
  emptyset: '∅',
  varnothing: '∅',
  land: '∧',
  wedge: '∧',
  lor: '∨',
  vee: '∨',
  neg: '¬',
  lnot: '¬',
  therefore: '∴',
  because: '∵',
  top: '⊤',
  bot: '⊥',
  vdash: '⊢',
  models: '⊨',
  parallel: '∥',
  perp: '⊥',
  angle: '∠',
  triangle: '△',
  square: '□',
  degree: '°',
  prime: '′',
  dots: '…',
  ldots: '…',
  cdots: '⋯',
  vdots: '⋮',
  ddots: '⋱',
  ell: 'ℓ',
  hbar: 'ℏ',
  Re: 'ℜ',
  Im: 'ℑ',
  aleph: 'ℵ',
  wp: '℘',
  checkmark: '\u2713',

  // Greek lowercase
  alpha: 'α',
  beta: 'β',
  gamma: 'γ',
  delta: 'δ',
  epsilon: 'ε',
  varepsilon: 'ε',
  zeta: 'ζ',
  eta: 'η',
  theta: 'θ',
  vartheta: 'ϑ',
  iota: 'ι',
  kappa: 'κ',
  lambda: 'λ',
  mu: 'μ',
  nu: 'ν',
  xi: 'ξ',
  pi: 'π',
  varpi: 'ϖ',
  rho: 'ρ',
  varrho: 'ϱ',
  sigma: 'σ',
  varsigma: 'ς',
  tau: 'τ',
  upsilon: 'υ',
  phi: 'φ',
  varphi: 'ϕ',
  chi: 'χ',
  psi: 'ψ',
  omega: 'ω',

  // Greek uppercase
  Gamma: 'Γ',
  Delta: 'Δ',
  Theta: 'Θ',
  Lambda: 'Λ',
  Xi: 'Ξ',
  Pi: 'Π',
  Sigma: 'Σ',
  Upsilon: 'Υ',
  Phi: 'Φ',
  Psi: 'Ψ',
  Omega: 'Ω',

  // Blackboard bold shortcuts
  mathbbR: 'ℝ',
  mathbbN: 'ℕ',
  mathbbZ: 'ℤ',
  mathbbQ: 'ℚ',
  mathbbC: 'ℂ',
  mathbbE: '𝔼',
  mathbbP: 'ℙ',
};

const UPRIGHT_FUNCTIONS = new Set([
  'log',
  'ln',
  'lg',
  'exp',
  'sin',
  'cos',
  'tan',
  'cot',
  'sec',
  'csc',
  'arcsin',
  'arccos',
  'arctan',
  'sinh',
  'cosh',
  'tanh',
  'max',
  'min',
  'sup',
  'inf',
  'lim',
  'limsup',
  'liminf',
  'arg',
  'det',
  'dim',
  'gcd',
  'hom',
  'ker',
  'mod',
  'Pr',
  'deg',
  'var',
  'cov',
]);

const MATH_DELIMITER_MAP = {
  '(': '(',
  ')': ')',
  '[': '[',
  ']': ']',
  '|': '|',
  '\\|': '‖',
  '\\{': '{',
  '\\}': '}',
  '\\langle': '⟨',
  '\\rangle': '⟩',
  '\\lfloor': '⌊',
  '\\rfloor': '⌋',
  '\\lceil': '⌈',
  '\\rceil': '⌉',
  '.': '',
};

const BLACKBOARD_MAP = {
  R: 'ℝ',
  N: 'ℕ',
  Z: 'ℤ',
  Q: 'ℚ',
  C: 'ℂ',
  E: '𝔼',
  P: 'ℙ',
  F: '𝔽',
  H: 'ℍ',
};

export function sanitizeHref(rawUrl) {
  const s = String(rawUrl || '').trim();
  if (/^(https?:|file:)/i.test(s)) return s;
  // Allow safe relative workspace links (outputs/..., inputs/..., scratch/...)
  if (/^(outputs|inputs|scratch)\/[^\s<>'"]+$/i.test(s) && !s.includes('..')) {
    return s;
  }
  return '';
}

export function sanitizeImageSrc(rawUrl) {
  const s = String(rawUrl || '').trim();
  if (!s) return '';
  if (/^data:image\/(?:png|jpe?g|gif|webp|bmp|svg\+xml);base64,[A-Za-z0-9+/=\s]+$/i.test(s)) {
    return s.replace(/\s+/g, '');
  }
  return sanitizeHref(s);
}

function decodeHtmlAttrEntities(value) {
  return String(value || '')
    .replace(/&quot;/gi, '"')
    .replace(/&#39;|&apos;/gi, "'")
    .replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>')
    .replace(/&amp;/gi, '&');
}

function parseHtmlImgTag(tagText) {
  const attrs = {};
  const attrRe = /([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))/g;
  let m;
  while ((m = attrRe.exec(tagText)) !== null) {
    const key = m[1].toLowerCase();
    const val = m[2] ?? m[3] ?? m[4] ?? '';
    attrs[key] = decodeHtmlAttrEntities(val).trim();
  }
  const src = attrs.src || '';
  const alt = attrs.alt || '';
  const w = Number.parseInt(attrs.width || '', 10);
  const h = Number.parseInt(attrs.height || '', 10);
  const isDesktopIcon =
    /(?:^|[\\/])assets[\\/]icons[\\/]/i.test(src) ||
    (Number.isFinite(w) && w > 0 && w <= 20 && Number.isFinite(h) && h > 0 && h <= 20);
  return { src, alt, isDesktopIcon };
}

function imageDisplayNameFromSrc(src) {
  const cleaned = String(src || '').split(/[?#]/)[0];
  const seg = cleaned.split(/[\\/]/).filter(Boolean).pop() || 'Image';
  try {
    return decodeURIComponent(seg);
  } catch {
    return seg;
  }
}

function normalizeHtmlOutsideCode(segment) {
  let out = String(segment || '');
  out = out.replace(/<a\b[^>]*href=["']ref:\/\/[^"']*["'][^>]*>([\s\S]*?)<\/a>/gi, '$1');
  out = out.replace(/<a\b([^>]*)>([\s\S]*?)<\/a>/gi, (full, attrStr, inner) => {
    const hrefMatch = /\bhref\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+))/i.exec(attrStr || '');
    const rawHref = decodeHtmlAttrEntities(
      (hrefMatch && (hrefMatch[1] ?? hrefMatch[2] ?? hrefMatch[3])) || ''
    ).trim();
    const safeHref = sanitizeHref(rawHref);
    if (!safeHref) return inner;
    const label = String(inner || '')
      .replace(/<[^>]+>/g, '')
      .replace(/\r?\n/g, ' ')
      .trim() || safeHref;
    const safeLabel = label
      .replace(/\\/g, '\\\\')
      .replace(/\[/g, '\\[')
      .replace(/\]/g, '\\]');
    const safeDest = safeHref.replace(/\s+/g, '%20').replace(/>/g, '%3E');
    return `[${safeLabel}](<${safeDest}>)`;
  });
  out = out.replace(/<img\b[^>]*\/?>/gi, (tag) => {
    const { src, alt, isDesktopIcon } = parseHtmlImgTag(tag);
    if (isDesktopIcon) return '';
    const safeSrc = sanitizeImageSrc(src);
    if (!safeSrc) return '';
    const safeAlt = (alt || imageDisplayNameFromSrc(safeSrc))
      .replace(/\r?\n/g, ' ')
      .replace(/\\/g, '\\\\')
      .replace(/\[/g, '\\[')
      .replace(/\]/g, '\\]');
    const safeDest = safeSrc.replace(/\s+/g, '%20').replace(/>/g, '%3E');
    return `![${safeAlt}](<${safeDest}>)`;
  });
  out = out.replace(/<br\s*\/?>/gi, '\n');
  out = out.replace(/<(b|strong)\b[^>]*>([\s\S]*?)<\/\1>/gi, (_, _tag, inner) =>
    inner.trim() ? `**${inner}**` : inner
  );
  out = out.replace(/<(em|i)\b[^>]*>([\s\S]*?)<\/\1>/gi, (_, _tag, inner) =>
    inner.trim() ? `*${inner}*` : inner
  );
  out = out.replace(/<(del|s)\b[^>]*>([\s\S]*?)<\/\1>/gi, (_, _tag, inner) =>
    inner.trim() ? `~~${inner}~~` : inner
  );
  out = out.replace(/<code\b[^>]*>([\s\S]*?)<\/code>/gi, (_, inner) => `\`${inner}\``);
  out = out.replace(/<\/p>/gi, '\n\n');
  out = out.replace(/<\/?(?:sup|sub|span|div|p|b|strong|em|i|del|s|code)\b[^>]*>/gi, '');
  return out;
}

const THINK_BLOCK_RE = /<(?:think|thinking)>([\s\S]*?)<\/(?:think|thinking)>/gi;
const THINK_OPEN_UNCLOSED_RE = /<(?:think|thinking)>([\s\S]*)$/i;
const ERROR_PANEL_RE = /<error_panel\s+data=["']([^"']+)["']\s*>\s*<\/error_panel>/gi;
const ERROR_PANEL_PARTIAL_RE = /<error_panel\b[^>]*$/gi;
const ASK_USER_RE = /<ask_user\s+data=["']([^"']+)["']\s*>\s*<\/ask_user>/gi;
const ASK_USER_PARTIAL_RE = /<ask_user\b[^>]*$/gi;
const DEEP_PLAN_RE = /<deep_plan\s+data=["']([^"']+)["']\s*>\s*<\/deep_plan>/gi;
const DEEP_PLAN_PARTIAL_RE = /<deep_plan\b[^>]*$/gi;
const DESKTOP_CARD_CLEANUP_RE = /<(?:rplot_card|plot_plan)\s+data=["'][^"']*["']\s*>\s*<\/(?:rplot_card|plot_plan)>/gi;

const ERROR_PANEL_ZH_MAP = {
  'Generation Error': '生成出错',
  'Generation Terminated': '生成已终止',
  'Provider message: {provider}': '服务端返回：{provider}',
  'API Key Missing': '缺少 API Key',
  'Authentication Failed (HTTP 401)': '认证失败（HTTP 401）',
  'Permission Denied (HTTP 403)': '权限不足（HTTP 403）',
  'Model Not Found (HTTP 404)': '未找到模型或接口（HTTP 404）',
  'Request Timeout': '请求超时',
  'Request Timeout (HTTP 408)': '请求超时（HTTP 408）',
  'Rate Limit (HTTP 429)': '请求频率或额度受限（HTTP 429）',
  'Rate Limit Exceeded': '触发速率限制',
  'Service Unavailable (HTTP 503)': '服务暂不可用（HTTP 503）',
  'Connection Failed': '网络连接失败',
  'Context Window Exceeded': '超出上下文长度上限',
  'Content Blocked by Safety Filter': '内容未通过安全审查',
  'Model Does Not Support Chat (HTTP 400)': '当前模型不支持对话模式（HTTP 400）',
  'Tool Calling Not Supported (HTTP 400)': '当前模型不支持工具调用（HTTP 400）',
  'Image Format Not Accepted': '图片格式不被支持',
  'Model Cannot Read Images': '当前模型不支持读取图片',
  'Image Reading Failed': '图片识别失败',
  'No Model Configured': '未配置主模型',
  'Translation Failed': '查询翻译失败',
  'Provider Error': '服务商返回错误',
  'Provider Server Error': '服务商服务端错误',
  'System Error': '系统错误',
  'Provider Error (HTTP {code})': '服务商请求错误（HTTP {code}）',
  'Provider Server Error (HTTP {code})': '服务商服务端错误（HTTP {code}）',
  'The request could not be completed. See Technical Details for the raw error.':
    '请求未能完成，请展开下方「查看技术详情」查看原始报错。',
  'Too many requests were sent in a short time, or your account has reached its rate or quota limit.\n\nHow to fix:\n1. Wait a moment and retry;\n2. Check your API quota, balance, or concurrency limits on the provider dashboard;\n3. Or switch to another model or provider.\n\n{provider_block}':
    '短时间内发送了过多请求，或账号已达到速率/配额上限。\n\n解决方法：\n1. 稍等片刻后重试；\n2. 前往服务商控制台检查 API 配额、账户余额或并发限制；\n3. 或切换其他模型/服务商。\n\n{provider_block}',
  'The provider rejected your API key (HTTP 401 Unauthorized).\n\nHow to fix:\n1. Open Global Settings > LLM and verify the API key was copied completely without extra spaces;\n2. Confirm the key belongs to this provider/endpoint and has not expired or been revoked;\n3. Save and retry.\n\n{provider_block}':
    '服务商拒绝了你的 API Key（HTTP 401 未授权）。\n\n解决方法：\n1. 打开「全局设置 > LLM」，检查 API Key 是否复制完整且前后无多余空格；\n2. 确认该 Key 属于当前服务商/端点，且未过期或被吊销；\n3. 保存设置后重试。\n\n{provider_block}',
  'Your API key is recognized, but access to this model or endpoint was denied (HTTP 403 Forbidden).\n\nHow to fix:\n1. Confirm the selected model is enabled for your account and billing/quota is active;\n2. Check whether your region or IP is supported by this provider;\n3. Or switch to another model or provider.\n\n{provider_block}':
    'API Key 有效，但当前账号无权访问该模型或接口（HTTP 403 拒绝访问）。\n\n解决方法：\n1. 确认账号已开通所选模型，且计费/额度状态正常；\n2. 检查当前网络出口地区或 IP 是否在服务商支持范围内；\n3. 或切换其他模型/服务商。\n\n{provider_block}',
  'The requested model or API endpoint could not be found (HTTP 404 Not Found).\n\nHow to fix:\n1. Open Global Settings > LLM and check the API Base URL (including \'/v1\' if required);\n2. Click Fetch to refresh available models and pick a valid Model ID;\n3. Save and retry.\n\n{provider_block}':
    '找不到指定的模型或 API 端点（HTTP 404 Not Found）。\n\n解决方法：\n1. 打开「全局设置 > LLM」，检查 API Base URL 是否正确（部分服务商需包含 /v1 后缀）；\n2. 点击获取（Fetch）刷新可用模型列表，重新选择有效的 Model ID；\n3. 保存设置后重试。\n\n{provider_block}',
  'The model provider did not respond before the request timed out.\n\nHow to fix:\n1. Check your network connection or proxy settings;\n2. Retry, shorten a very large prompt/attachment, or switch to a faster model in Global Settings > LLM.\n\n{provider_block}':
    '模型服务商在超时时间内未返回响应。\n\n解决方法：\n1. 检查当前网络连接与代理配置是否稳定；\n2. 稍后重试、精简过长的输入/附件，或在「全局设置 > LLM」中换用响应更快的模型。\n\n{provider_block}',
  'The provider service is currently overloaded, under maintenance, or temporarily unavailable (HTTP 503).\n\nHow to fix:\n1. Wait a few moments and retry;\n2. Or switch to another model or provider in Global Settings > LLM.\n\n{provider_block}':
    '服务商当前负载过高、正在维护或暂时不可用（HTTP 503）。\n\n解决方法：\n1. 稍等片刻后重试；\n2. 或前往「全局设置 > LLM」切换其他模型/服务商。\n\n{provider_block}',
  'The upstream model provider or proxy gateway encountered an internal error (HTTP {code}).\n\nHow to fix:\n1. Wait a moment and retry — upstream 5xx errors are usually temporary;\n2. If using a third-party relay or local proxy, verify that the gateway and upstream service are healthy;\n3. Or switch to an alternative model or provider.\n\n{provider_block}':
    '上游模型服务商或中转网关发生内部错误（HTTP {code}）。\n\n解决方法：\n1. 稍等片刻后重试（上游 5xx 错误通常为临时故障）；\n2. 若使用了第三方中转站或本地代理，请确认网关与上游服务状态正常；\n3. 或切换为备用模型/服务商。\n\n{provider_block}',
  'Failed to establish a network connection to the API endpoint.\n\nHow to fix:\n1. Check your internet connection and verify the API Base URL in Global Settings > LLM;\n2. Check Proxy Settings (System Proxy / Custom Proxy / Off) — if using a local endpoint such as Ollama, make sure the service is running;\n3. Expand Technical Details below for the underlying network/TLS error.\n\n{provider_block}':
    '无法连接到 API 服务端点。\n\n解决方法：\n1. 检查网络连接，并在「全局设置 > LLM」中核对 API Base URL；\n2. 检查网络代理设置（系统代理 / 自定义代理 / 关闭）——若连接 Ollama 等本地服务，请确认服务已启动；\n3. 展开下方「查看技术详情」查看底层网络/TLS 报错。\n\n{provider_block}',
  'The conversation history, attachments, or retrieved evidence exceed this model\'s maximum context window.\n\nHow to fix:\n1. Start a new chat or shorten your prompt;\n2. Remove large attachments, or switch to a model with a larger context window in Global Settings > LLM.\n\n{provider_block}':
    '当前对话历史、附件或检索到的证据文本超出了该模型的最大上下文窗口。\n\n解决方法：\n1. 新建对话或精简当前提问内容；\n2. 移除体积较大的附件，或在「全局设置 > LLM」中切换为上下文窗口更大的模型。\n\n{provider_block}',
  'The provider rejected this request under its safety or content policy. If retrieved context was attached, the app already retried once with it removed.\n\nHow to fix:\n1. Rephrase the prompt or remove sensitive excerpts from attachments or chat history;\n2. Start a new chat if earlier turns contain flagged content;\n3. Or switch to another model or provider.\n\n{provider_block}':
    '服务商依据安全或内容审核策略拒绝了本次请求。若附带了检索上下文，程序已自动剥离并重试过一次。\n\n解决方法：\n1. 调整提问措辞，或移除附件与历史记录中可能触发敏感词的内容；\n2. 若早期对话轮次触发了风控，请新建对话后重试；\n3. 或切换其他模型/服务商。\n\n{provider_block}',
  'The provider rejected the request (HTTP 400 Bad Request). This usually means the selected model rejected a parameter, message format, or account setting.\n\nHow to fix:\n1. Verify the Model ID and API Base URL in Global Settings > LLM;\n2. Check whether this model supports chat and tool calling, or switch to another model;\n3. Inspect Technical Details below for the provider\'s full error payload.\n\n{provider_block}':
    '服务商拒绝了本次请求（HTTP 400 Bad Request），通常是因为所选模型不接受当前参数、消息格式或账号配置。\n\n解决方法：\n1. 前往「全局设置 > LLM」核对模型名称（Model ID）与 API Base URL；\n2. 确认该模型支持常规对话与工具调用，或尝试切换其他模型；\n3. 展开下方「查看技术详情」查看服务商返回的完整错误信息。\n\n{provider_block}',
  'The model provider rejected the request because the selected model does not support image input.\n\nHow to fix (choose one):\n1. Switch the Main Model to a model that accepts images, or configure a Vision Fallback under Global Settings > LLM;\n2. Or remove the image attachments and retry with plain text.\n\n{provider_block}':
    '服务商拒绝了本次请求，因为当前所选模型不支持图片输入。\n\n解决方法（任选其一）：\n1. 前往「全局设置 > LLM」，切换为支持图片输入的主模型，或在「识图回退」中配置辅助识图模型；\n2. 或移除图片附件，仅用纯文本重新发送。\n\n{provider_block}',
  'The selected model or endpoint rejected the tool/function-calling parameters sent by the agent.\n\nHow to fix:\n1. Switch to a model that supports function/tool calling in Global Settings > LLM;\n2. Or disable external MCP / local tools if this endpoint only supports plain chat.\n\n{provider_block}':
    '当前模型或接口拒绝了 Agent 发送的工具/函数调用（tool calling）参数。\n\n解决方法：\n1. 在「全局设置 > LLM」中切换为支持函数/工具调用的模型；\n2. 或若该接口仅支持纯文本对话，请先停用外部 MCP / 本地工具后再试。\n\n{provider_block}',
  'No API key is configured for the selected provider.\n\nHow to fix:\n1. Open Global Settings > LLM;\n2. Enter a valid API key for the active provider (or switch to a local provider such as Ollama);\n3. Save and resend your question.':
    '当前所选服务商尚未配置 API Key。\n\n解决方法：\n1. 打开「全局设置 > LLM」；\n2. 为当前启用的服务商填写有效的 API Key（或切换为 Ollama 等本地模型）；\n3. 保存设置后重新发送问题。',
  'The provider returned HTTP {code} and could not complete the request.\n\nHow to fix:\n1. Verify the API Base URL, Model ID, and parameters in Global Settings > LLM;\n2. Expand Technical Details below for the provider\'s raw response.\n\n{provider_block}':
    '服务商返回了 HTTP {code}，未能完成请求。\n\n解决方法：\n1. 前往「全局设置 > LLM」核对 API Base URL、模型名称与请求参数；\n2. 展开下方「查看技术详情」查看服务商原始返回。\n\n{provider_block}',
};

function decodeBase64Utf8(b64) {
  try {
    const clean = String(b64 || '').replace(/\s+/g, '');
    if (typeof Buffer !== 'undefined') {
      return Buffer.from(clean, 'base64').toString('utf8');
    }
    const bin = atob(clean);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return new TextDecoder('utf-8').decode(bytes);
  } catch {
    return null;
  }
}

function renderI18nErrorText(key, args, fallback, isZh) {
  if (!key) return fallback || '';
  const tpl = (isZh && ERROR_PANEL_ZH_MAP[key]) ? ERROR_PANEL_ZH_MAP[key] : key;
  let out = tpl;
  if (args && typeof args === 'object') {
    for (const [k, v] of Object.entries(args)) {
      let val = '';
      if (v && typeof v === 'object' && 'key' in v) {
        val = renderI18nErrorText(v.key, v.args, v.fallback || '', isZh);
      } else if (Array.isArray(v)) {
        val = v
          .map((item) =>
            item && typeof item === 'object' && 'key' in item
              ? renderI18nErrorText(item.key, item.args, item.fallback || '', isZh)
              : String(item ?? '')
          )
          .join('\n');
      } else {
        val = String(v ?? '');
      }
      out = out.replaceAll(`{${k}}`, val);
    }
  }
  return out.replace(/\n{3,}/g, '\n\n').trim() || fallback || '';
}

export function decodeErrorPanelPayload(b64, lang = 'zh') {
  const jsonStr = decodeBase64Utf8(b64);
  if (!jsonStr) return null;
  try {
    const raw = JSON.parse(jsonStr);
    if (!raw || typeof raw !== 'object') return null;
    const isZh = String(lang || 'zh').toLowerCase().startsWith('zh');
    const i18nSpec = raw.i18n && typeof raw.i18n === 'object' ? raw.i18n : null;

    let title = String(raw.title || (isZh ? '生成出错' : 'Generation Error'));
    let body = String(raw.body || '');
    const details = String(raw.details || '');

    if (i18nSpec) {
      if (i18nSpec.title_key) {
        title = renderI18nErrorText(i18nSpec.title_key, i18nSpec.title_args, title, isZh);
      }
      if (i18nSpec.body_key) {
        body = renderI18nErrorText(i18nSpec.body_key, i18nSpec.body_args, body, isZh);
      }
    } else if (isZh) {
      if (ERROR_PANEL_ZH_MAP[title]) title = ERROR_PANEL_ZH_MAP[title];
      if (ERROR_PANEL_ZH_MAP[body]) body = ERROR_PANEL_ZH_MAP[body];
    }

    return { title: title.trim(), body: body.trim(), details: details.trim() };
  } catch {
    return null;
  }
}

function buildErrorPanelNode(payload, doc, options = {}) {
  const card = doc.createElement('div');
  card.className = 'md-error-panel';

  const titleRow = doc.createElement('div');
  titleRow.className = 'md-error-panel-title';
  titleRow.textContent = `⚠ ${payload.title || 'Error'}`;
  card.appendChild(titleRow);

  if (payload.body) {
    const bodyEl = doc.createElement('div');
    bodyEl.className = 'md-error-panel-body';
    bodyEl.textContent = payload.body;
    card.appendChild(bodyEl);
  }

  if (payload.details) {
    const detailsEl = doc.createElement('details');
    detailsEl.className = 'md-error-details';
    const summaryEl = doc.createElement('summary');
    summaryEl.className = 'md-error-details-summary';
    const isZh = String(options.lang || 'zh').toLowerCase().startsWith('zh');
    summaryEl.textContent =
      options.errorDetailsLabel || (isZh ? '查看技术详情' : 'Show Technical Details');
    detailsEl.appendChild(summaryEl);

    const pre = doc.createElement('pre');
    pre.className = 'md-error-details-pre';
    pre.textContent = payload.details;
    detailsEl.appendChild(pre);
    card.appendChild(detailsEl);
  }

  return card;
}

function decodeAskUserPayload(b64) {
  const jsonStr = decodeBase64Utf8(b64);
  if (!jsonStr) return null;
  let obj;
  try {
    obj = JSON.parse(jsonStr);
  } catch {
    return null;
  }
  if (!obj || typeof obj !== 'object') return null;
  const question = String(obj.question || '').trim();
  const context = String(obj.context || '').trim();
  const rawOptions = Array.isArray(obj.options) ? obj.options : [];
  const options = rawOptions.map((o) => String(o || '').trim()).filter(Boolean);
  const allowCustom = obj.allow_custom !== false;
  if (!question && options.length === 0) return null;
  return { question, context, options, allowCustom };
}

function decodeDeepPlanPayload(b64) {
  const jsonStr = decodeBase64Utf8(b64);
  if (!jsonStr) return null;
  let obj;
  try {
    obj = JSON.parse(jsonStr);
  } catch {
    return null;
  }
  if (!obj || typeof obj !== 'object') return null;
  const query = String(obj.query || '').trim();
  const rawSubs = Array.isArray(obj.sub_tasks) ? obj.sub_tasks : [];
  const subTasks = rawSubs
    .map((st) => ({
      query: String(st?.query || '').trim(),
      rationale: String(st?.rationale || '').trim(),
    }))
    .filter((st) => st.query);
  if (!query && subTasks.length === 0) return null;
  return { query, subTasks };
}

function buildAskUserCardNode(payload, doc, options = {}) {
  const isZh = String(options.lang || 'zh').toLowerCase().startsWith('zh');
  const card = doc.createElement('div');
  card.className = 'md-ask-user-card';

  const titleEl = doc.createElement('div');
  titleEl.className = 'md-ask-user-title';
  titleEl.textContent = `${isZh ? '问题：' : 'Question: '}${payload.question}`;
  card.appendChild(titleEl);

  if (payload.context) {
    const ctxEl = doc.createElement('div');
    ctxEl.className = 'md-ask-user-context';
    ctxEl.textContent = payload.context;
    card.appendChild(ctxEl);
  }

  let selectedOption = '';
  const optionButtons = [];
  if (payload.options.length > 0) {
    const listEl = doc.createElement('div');
    listEl.className = 'md-ask-user-options';
    for (const optText of payload.options) {
      const btn = doc.createElement('button');
      btn.type = 'button';
      btn.className = 'md-ask-user-option';
      btn.textContent = optText;
      btn.addEventListener('click', () => {
        selectedOption = optText;
        for (const b of optionButtons) {
          b.classList.toggle('is-selected', b === btn);
        }
        if (customInput) customInput.value = '';
      });
      optionButtons.push(btn);
      listEl.appendChild(btn);
    }
    card.appendChild(listEl);
  }

  let customInput = null;
  if (payload.allowCustom) {
    customInput = doc.createElement('input');
    customInput.type = 'text';
    customInput.className = 'md-ask-user-input';
    customInput.placeholder = isZh ? '在此输入你自己的答案…' : 'Type your own answer…';
    customInput.addEventListener('input', () => {
      if (customInput.value.trim()) {
        selectedOption = '';
        for (const b of optionButtons) b.classList.remove('is-selected');
      }
    });
    card.appendChild(customInput);
  }

  if (typeof options.onAskUserSubmit === 'function') {
    const actions = doc.createElement('div');
    actions.className = 'md-ask-user-actions';
    const submitBtn = doc.createElement('button');
    submitBtn.type = 'button';
    submitBtn.className = 'md-ask-user-submit';
    submitBtn.textContent = isZh ? '提交答案' : 'Submit Answer';
    submitBtn.addEventListener('click', () => {
      const customVal = customInput ? customInput.value.trim() : '';
      const answer = customVal || selectedOption;
      if (!answer) return;
      submitBtn.disabled = true;
      submitBtn.textContent = isZh ? '已提交' : 'Submitted';
      for (const b of optionButtons) b.disabled = true;
      if (customInput) customInput.disabled = true;
      options.onAskUserSubmit(answer);
    });
    actions.appendChild(submitBtn);
    card.appendChild(actions);
  }

  return card;
}

function buildDeepPlanCardNode(payload, doc, options = {}) {
  const isZh = String(options.lang || 'zh').toLowerCase().startsWith('zh');
  const card = doc.createElement('div');
  card.className = 'md-deep-plan-card';

  const header = doc.createElement('div');
  header.className = 'md-deep-plan-header';
  const badge = doc.createElement('span');
  badge.className = 'md-deep-plan-badge';
  badge.textContent = 'DEEP';
  const title = doc.createElement('span');
  title.className = 'md-deep-plan-title';
  title.textContent = isZh ? '深度研究计划（待确认）' : 'Proposed Deep-Research Plan';
  header.appendChild(badge);
  header.appendChild(title);
  card.appendChild(header);

  if (payload.query) {
    const qEl = doc.createElement('div');
    qEl.className = 'md-deep-plan-query';
    qEl.textContent = `${isZh ? '原始问题：' : 'Query: '}${payload.query}`;
    card.appendChild(qEl);
  }

  if (payload.subTasks.length > 0) {
    const list = doc.createElement('ol');
    list.className = 'md-deep-plan-list';
    for (const st of payload.subTasks) {
      const li = doc.createElement('li');
      const qSpan = doc.createElement('div');
      qSpan.className = 'md-deep-plan-subq';
      qSpan.textContent = st.query;
      li.appendChild(qSpan);
      if (st.rationale) {
        const rSpan = doc.createElement('div');
        rSpan.className = 'md-deep-plan-rationale';
        rSpan.textContent = st.rationale;
        li.appendChild(rSpan);
      }
      list.appendChild(li);
    }
    card.appendChild(list);
  }

  if (typeof options.onDeepPlanAction === 'function') {
    const actions = doc.createElement('div');
    actions.className = 'md-deep-plan-actions';

    const skipBtn = doc.createElement('button');
    skipBtn.type = 'button';
    skipBtn.className = 'md-deep-plan-skip';
    skipBtn.textContent = isZh ? '直接作答' : 'Answer Directly';

    const confirmBtn = doc.createElement('button');
    confirmBtn.type = 'button';
    confirmBtn.className = 'md-deep-plan-confirm';
    confirmBtn.textContent = isZh ? '确认并执行' : 'Confirm & Execute';

    const lock = () => {
      skipBtn.disabled = true;
      confirmBtn.disabled = true;
    };
    skipBtn.addEventListener('click', () => {
      lock();
      options.onDeepPlanAction('skip', payload);
    });
    confirmBtn.addEventListener('click', () => {
      lock();
      options.onDeepPlanAction('confirm', payload);
    });
    actions.appendChild(skipBtn);
    actions.appendChild(confirmBtn);
    card.appendChild(actions);
  }

  return card;
}

function buildThinkBlockNode(payload, doc, options = {}) {
  const isZh = String(options.lang || 'zh').toLowerCase().startsWith('zh');
  const details = doc.createElement('details');
  details.className = 'think-panel md-think-panel';
  if (payload.unclosed) {
    details.open = true;
  }

  const summary = doc.createElement('summary');
  summary.className = 'md-think-summary';
  const label = payload.unclosed
    ? (isZh ? '思考过程（进行中…）' : 'Thinking…')
    : (isZh ? '思考过程' : 'Thinking Process');
  summary.textContent = label;
  details.appendChild(summary);

  const body = doc.createElement('div');
  body.className = 'think-body md-think-body';
  body.textContent = payload.text;
  details.appendChild(body);
  return details;
}

function extractErrorPanelsToSentinels(rawText, lang = 'zh') {
  const panels = [];
  const askUserCards = [];
  const deepPlanCards = [];
  const thinkBlocks = [];
  const seenKeys = new Set();
  let txt = String(rawText || '');
  txt = txt.replace(DESKTOP_CARD_CLEANUP_RE, '');

  // Merge all <think>...</think> and <thinking>...</thinking> blocks in one message
  // into a single collapsible, height-capped scrollable panel at the top (matching desktop UX).
  const thinkParts = [];
  let hasUnclosedThink = false;
  txt = txt.replace(THINK_BLOCK_RE, (_, inner) => {
    const clean = String(inner || '').trim();
    if (clean) thinkParts.push(clean);
    return '\n';
  });
  txt = txt.replace(THINK_OPEN_UNCLOSED_RE, (_, inner) => {
    const clean = String(inner || '').trim();
    if (clean) {
      thinkParts.push(clean);
      hasUnclosedThink = true;
    }
    return '\n';
  });
  if (thinkParts.length > 0) {
    thinkBlocks.push({
      text: thinkParts.join('\n\n'),
      unclosed: hasUnclosedThink,
    });
    txt = `\u0000THINK_BLOCK_0\u0000\n\n${txt.trimStart()}`;
  }

  txt = txt.replace(ERROR_PANEL_RE, (_, b64) => {
    const decoded = decodeErrorPanelPayload(b64, lang);
    if (!decoded) return '';
    const dedupKey = `err|${decoded.title}|${decoded.details.slice(0, 128)}`;
    if (seenKeys.has(dedupKey)) return '';
    seenKeys.add(dedupKey);
    const idx = panels.length;
    panels.push(decoded);
    return `\n\n\u0000ERROR_PANEL_${idx}\u0000\n\n`;
  });
  txt = txt.replace(ASK_USER_RE, (_, b64) => {
    const decoded = decodeAskUserPayload(b64);
    if (!decoded) return '';
    const dedupKey = `ask|${decoded.question}`;
    if (seenKeys.has(dedupKey)) return '';
    seenKeys.add(dedupKey);
    const idx = askUserCards.length;
    askUserCards.push(decoded);
    return `\n\n\u0000ASK_USER_CARD_${idx}\u0000\n\n`;
  });
  txt = txt.replace(DEEP_PLAN_RE, (_, b64) => {
    const decoded = decodeDeepPlanPayload(b64);
    if (!decoded) return '';
    const dedupKey = `plan|${decoded.query}`;
    if (seenKeys.has(dedupKey)) return '';
    seenKeys.add(dedupKey);
    const idx = deepPlanCards.length;
    deepPlanCards.push(decoded);
    return `\n\n\u0000DEEP_PLAN_CARD_${idx}\u0000\n\n`;
  });
  // Hide incomplete streaming card tags until they close
  txt = txt.replace(ERROR_PANEL_PARTIAL_RE, '');
  txt = txt.replace(ASK_USER_PARTIAL_RE, '');
  txt = txt.replace(DEEP_PLAN_PARTIAL_RE, '');
  return { text: txt, panels, askUserCards, deepPlanCards, thinkBlocks };
}

export function cleanSyncedText(rawText) {
  let txt = String(rawText || '');
  txt = txt.replace(/<think>[\s\S]*?<\/think>/gi, '');
  txt = txt.replace(/<thinking>[\s\S]*?<\/thinking>/gi, '');
  // Strip orphan unclosed <think> tags (e.g. when a provider error interrupted mid-thought)
  txt = txt.replace(/<\/?(?:think|thinking)>/gi, '');
  txt = txt.replace(/<mcp_process\b[^>]*>[\s\S]*?<\/mcp_process>\n*/gi, '');
  txt = txt.replace(/<mcp_process\b[^>]*>[\s\S]*$/gi, '');
  txt = txt.replace(/\[mcp_process\][\s\S]*?\[\/mcp_process\]\n*/gi, '');
  txt = txt.replace(/<div\b[^>]*class=["'][^"']*\bstatus-msg\b[^"']*["'][^>]*>[\s\S]*?<\/div>\s*/gi, '');
  txt = txt.replace(DESKTOP_CARD_CLEANUP_RE, '');
  txt = txt.replace(ERROR_PANEL_RE, (_, b64) => {
    const decoded = decodeErrorPanelPayload(b64, 'zh');
    if (!decoded) return '';
    return `\n\n⚠ ${decoded.title}${decoded.body ? `\n${decoded.body}` : ''}\n\n`;
  });
  txt = txt.replace(ASK_USER_RE, (_, b64) => {
    const decoded = decodeAskUserPayload(b64);
    if (!decoded) return '';
    const opts = decoded.options.map((o) => `- ${o}`).join('\n');
    return `\n\n问题：${decoded.question}${decoded.context ? `\n${decoded.context}` : ''}${opts ? `\n${opts}` : ''}\n\n`;
  });
  txt = txt.replace(DEEP_PLAN_RE, (_, b64) => {
    const decoded = decodeDeepPlanPayload(b64);
    if (!decoded) return '';
    const lines = decoded.subTasks.map((st, idx) => `${idx + 1}. ${st.query}`).join('\n');
    return `\n\n深度研究计划：${decoded.query}${lines ? `\n${lines}` : ''}\n\n`;
  });
  txt = txt.replace(ERROR_PANEL_PARTIAL_RE, '');
  txt = txt.replace(ASK_USER_PARTIAL_RE, '');
  txt = txt.replace(DEEP_PLAN_PARTIAL_RE, '');
  txt = txt.replace(/<br\s*\/?>\s*<hr\b[\s\S]*$/i, '');

  // Protect fenced code blocks & inline code spans before stripping/converting synced HTML tags
  const codePlaceholders = [];
  const mask = (s) => {
    const id = `\u0000CODE_MASK_${codePlaceholders.length}\u0000`;
    codePlaceholders.push(s);
    return id;
  };

  txt = txt.replace(/<br\s*\/?>\s*(?=(?:```|~~~))/gi, '\n');
  txt = txt.replace(/(^|\n)[ \t]*(```+|~~~+)[^\n]*\n[\s\S]*?\n[ \t]*\2[ \t]*(?=\n|<br\b|$)/gi, mask);
  txt = txt.replace(/(`+)([^`\n]+)\1/g, mask);

  txt = normalizeHtmlOutsideCode(txt);

  txt = txt.replace(/\u0000CODE_MASK_(\d+)\u0000/g, (_, idx) => codePlaceholders[Number(idx)] ?? '');
  return txt.trim();
}

// =========================================================================
// Pure-DOM LaTeX Math Renderer
// =========================================================================

function skipMathWhitespace(src, pos) {
  let i = pos;
  while (i < src.length && /\s/.test(src[i])) i++;
  return i;
}

function readBracedGroup(src, startPos) {
  // src[startPos] === '{'
  let depth = 0;
  let i = startPos;
  while (i < src.length) {
    const ch = src[i];
    if (ch === '\\' && i + 1 < src.length) {
      i += 2;
      continue;
    }
    if (ch === '{') {
      depth++;
    } else if (ch === '}') {
      depth--;
      if (depth === 0) {
        return { content: src.slice(startPos + 1, i), nextPos: i + 1 };
      }
    }
    i++;
  }
  return { content: src.slice(startPos + 1), nextPos: src.length };
}

function readBracketGroup(src, startPos) {
  let i = startPos + 1;
  let depth = 0;
  while (i < src.length) {
    const ch = src[i];
    if (ch === '\\' && i + 1 < src.length) {
      i += 2;
      continue;
    }
    if (ch === '{') depth++;
    else if (ch === '}') depth = Math.max(0, depth - 1);
    else if (ch === ']' && depth === 0) {
      return { content: src.slice(startPos + 1, i), nextPos: i + 1 };
    }
    i++;
  }
  return null;
}

function readMathArg(src, pos) {
  const i = skipMathWhitespace(src, pos);
  if (i >= src.length) return { arg: '', nextPos: i };
  if (src[i] === '{') {
    const grp = readBracedGroup(src, i);
    return { arg: grp.content, nextPos: grp.nextPos };
  }
  if (src[i] === '\\') {
    const m = /^\\([A-Za-z]+|.)/.exec(src.slice(i));
    if (m) {
      return { arg: m[0], nextPos: i + m[0].length };
    }
  }
  return { arg: src[i], nextPos: i + 1 };
}

function decodeTextCommand(raw) {
  return String(raw || '')
    .replace(/\\([_{}$%&#])/g, '$1')
    .replace(/\\,/g, ' ')
    .replace(/\\quad/g, '  ')
    .replace(/\\qquad/g, '    ');
}

function preprocessMathTex(rawTex) {
  let tex = String(rawTex || '').trim();
  // Clean common matrix/aligned environments gracefully
  tex = tex.replace(/\\begin\{([a-zA-Z*]+)\}/g, (_, env) => {
    if (env === 'pmatrix') return '(';
    if (env === 'bmatrix') return '[';
    if (env === 'vmatrix') return '|';
    if (env === 'cases') return '{ ';
    return '';
  });
  tex = tex.replace(/\\end\{([a-zA-Z*]+)\}/g, (_, env) => {
    if (env === 'pmatrix') return ')';
    if (env === 'bmatrix') return ']';
    if (env === 'vmatrix') return '|';
    return '';
  });
  return tex.trim();
}

function parseMathInto(src, parent, doc, displayMode = false) {
  let i = 0;
  let textBuf = '';

  const flushText = () => {
    if (textBuf) {
      parent.appendChild(doc.createTextNode(textBuf));
      textBuf = '';
    }
  };

  while (i < src.length) {
    const ch = src[i];

    if (ch === '{') {
      flushText();
      const grp = readBracedGroup(src, i);
      parseMathInto(grp.content, parent, doc, displayMode);
      i = grp.nextPos;
      continue;
    }

    if (ch === '}') {
      i++;
      continue;
    }

    if (ch === '^' || ch === '_') {
      flushText();
      const tag = ch === '^' ? 'sup' : 'sub';
      const { arg, nextPos } = readMathArg(src, i + 1);
      const scriptEl = doc.createElement(tag);
      parseMathInto(arg, scriptEl, doc, false);
      parent.appendChild(scriptEl);
      i = nextPos;
      continue;
    }

    if (ch === '&') {
      textBuf += '  ';
      i++;
      continue;
    }

    if (ch === '\\') {
      if (i + 1 >= src.length) {
        i++;
        continue;
      }

      const nextCh = src[i + 1];
      // Escaped line break \\
      if (nextCh === '\\') {
        flushText();
        if (displayMode) {
          parent.appendChild(doc.createElement('br'));
        } else {
          textBuf += ' ';
        }
        i += 2;
        continue;
      }

      // Spacing / punctuation escapes
      if (nextCh === ',' || nextCh === ':' || nextCh === ';') {
        textBuf += '\u2009';
        i += 2;
        continue;
      }
      if (nextCh === '!' || nextCh === ' ') {
        if (nextCh === ' ') textBuf += ' ';
        i += 2;
        continue;
      }
      if (nextCh === '{' || nextCh === '}' || nextCh === '%' || nextCh === '$' || nextCh === '_' || nextCh === '&' || nextCh === '#') {
        textBuf += nextCh;
        i += 2;
        continue;
      }
      if (nextCh === '|') {
        textBuf += '‖';
        i += 2;
        continue;
      }

      const cmdMatch = /^\\([A-Za-z]+)/.exec(src.slice(i));
      if (!cmdMatch) {
        textBuf += nextCh;
        i += 2;
        continue;
      }

      const cmd = cmdMatch[1];
      let nextIdx = i + 1 + cmd.length;

      // Delimiter sizing \left / \right
      if (cmd === 'left' || cmd === 'right' || cmd === 'big' || cmd === 'Big' || cmd === 'bigg' || cmd === 'Bigg') {
        const dPos = skipMathWhitespace(src, nextIdx);
        let matched = false;
        for (const [k, v] of Object.entries(MATH_DELIMITER_MAP)) {
          if (src.startsWith(k, dPos)) {
            textBuf += v;
            i = dPos + k.length;
            matched = true;
            break;
          }
        }
        if (!matched) i = dPos;
        continue;
      }

      if (cmd === 'quad') {
        textBuf += '\u2003';
        i = nextIdx;
        continue;
      }
      if (cmd === 'qquad') {
        textBuf += '\u2003\u2003';
        i = nextIdx;
        continue;
      }

      // Fractions & Binomials
      if (cmd === 'frac' || cmd === 'dfrac' || cmd === 'tfrac' || cmd === 'cfrac') {
        flushText();
        const num = readMathArg(src, nextIdx);
        const den = readMathArg(src, num.nextPos);
        const frac = doc.createElement('span');
        frac.className = 'md-frac';
        const numEl = doc.createElement('span');
        numEl.className = 'md-frac-num';
        parseMathInto(num.arg, numEl, doc, false);
        const denEl = doc.createElement('span');
        denEl.className = 'md-frac-den';
        parseMathInto(den.arg, denEl, doc, false);
        frac.appendChild(numEl);
        frac.appendChild(denEl);
        parent.appendChild(frac);
        i = den.nextPos;
        continue;
      }

      if (cmd === 'binom' || cmd === 'dbinom' || cmd === 'tbinom') {
        flushText();
        const top = readMathArg(src, nextIdx);
        const bot = readMathArg(src, top.nextPos);
        textBuf += '(';
        flushText();
        const frac = doc.createElement('span');
        frac.className = 'md-frac md-binom';
        const topEl = doc.createElement('span');
        topEl.className = 'md-frac-num';
        parseMathInto(top.arg, topEl, doc, false);
        const botEl = doc.createElement('span');
        botEl.className = 'md-frac-den';
        parseMathInto(bot.arg, botEl, doc, false);
        frac.appendChild(topEl);
        frac.appendChild(botEl);
        parent.appendChild(frac);
        textBuf += ')';
        i = bot.nextPos;
        continue;
      }

      // Square root \sqrt[n]{x}
      if (cmd === 'sqrt') {
        flushText();
        let scanPos = skipMathWhitespace(src, nextIdx);
        if (src[scanPos] === '[') {
          const rootIdx = readBracketGroup(src, scanPos);
          if (rootIdx) {
            const sup = doc.createElement('sup');
            parseMathInto(rootIdx.content, sup, doc, false);
            parent.appendChild(sup);
            scanPos = rootIdx.nextPos;
          }
        }
        const body = readMathArg(src, scanPos);
        const sqrtWrap = doc.createElement('span');
        sqrtWrap.className = 'md-sqrt';
        const rad = doc.createElement('span');
        rad.className = 'md-sqrt-sign';
        rad.textContent = '√';
        const inner = doc.createElement('span');
        inner.className = 'md-sqrt-body';
        parseMathInto(body.arg, inner, doc, false);
        sqrtWrap.appendChild(rad);
        sqrtWrap.appendChild(inner);
        parent.appendChild(sqrtWrap);
        i = body.nextPos;
        continue;
      }

      // Text / font wrappers
      if (cmd === 'text' || cmd === 'mathrm' || cmd === 'mbox' || cmd === 'mathsf' || cmd === 'operatorname') {
        flushText();
        const arg = readMathArg(src, nextIdx);
        const span = doc.createElement('span');
        span.className = cmd === 'operatorname' ? 'md-math-fn' : 'md-math-text';
        span.textContent = decodeTextCommand(arg.arg);
        parent.appendChild(span);
        i = arg.nextPos;
        continue;
      }

      if (cmd === 'textbf' || cmd === 'mathbf' || cmd === 'boldsymbol' || cmd === 'bm') {
        flushText();
        const arg = readMathArg(src, nextIdx);
        const strong = doc.createElement('strong');
        parseMathInto(arg.arg, strong, doc, false);
        parent.appendChild(strong);
        i = arg.nextPos;
        continue;
      }

      if (cmd === 'mathit' || cmd === 'mathcal') {
        flushText();
        const arg = readMathArg(src, nextIdx);
        const em = doc.createElement('em');
        parseMathInto(arg.arg, em, doc, false);
        parent.appendChild(em);
        i = arg.nextPos;
        continue;
      }

      if (cmd === 'mathbb') {
        const arg = readMathArg(src, nextIdx);
        const trimmed = arg.arg.trim();
        if (BLACKBOARD_MAP[trimmed]) {
          textBuf += BLACKBOARD_MAP[trimmed];
        } else {
          textBuf += trimmed;
        }
        i = arg.nextPos;
        continue;
      }

      // Accents: \hat, \bar, \tilde, \vec, \overline
      if (cmd === 'hat' || cmd === 'widehat' || cmd === 'bar' || cmd === 'tilde' || cmd === 'widetilde' || cmd === 'vec' || cmd === 'overline') {
        const arg = readMathArg(src, nextIdx);
        const inner = arg.arg.trim();
        const combining = {
          hat: '\u0302',
          widehat: '\u0302',
          bar: '\u0304',
          tilde: '\u0303',
          widetilde: '\u0303',
          vec: '\u20D7',
        };
        if (cmd !== 'overline' && /^[A-Za-z0-9]$/.test(inner)) {
          textBuf += inner + combining[cmd];
        } else if (cmd === 'overline' || cmd === 'bar') {
          flushText();
          const span = doc.createElement('span');
          span.className = 'md-math-overline';
          parseMathInto(inner, span, doc, false);
          parent.appendChild(span);
        } else {
          flushText();
          const span = doc.createElement('span');
          parseMathInto(inner, span, doc, false);
          parent.appendChild(span);
          textBuf += combining[cmd] || '';
        }
        i = arg.nextPos;
        continue;
      }

      if (UPRIGHT_FUNCTIONS.has(cmd)) {
        flushText();
        const fn = doc.createElement('span');
        fn.className = 'md-math-fn';
        fn.textContent = cmd;
        parent.appendChild(fn);
        // Consume single space after function name only if followed by another word/delimiter cleanly
        i = nextIdx;
        continue;
      }

      if (Object.prototype.hasOwnProperty.call(LATEX_SYMBOLS, cmd)) {
        textBuf += LATEX_SYMBOLS[cmd];
        i = nextIdx;
        continue;
      }

      // Fallback: keep readable command
      textBuf += `\\${cmd}`;
      i = nextIdx;
      continue;
    }

    textBuf += ch;
    i++;
  }

  flushText();
}

export function renderMathSegment(tex, displayMode = false, doc = globalThis.document) {
  const el = doc.createElement(displayMode ? 'div' : 'span');
  el.className = displayMode ? 'md-math-block' : 'md-math-inline';
  const cleaned = preprocessMathTex(tex);
  if (cleaned) {
    parseMathInto(cleaned, el, doc, displayMode);
  }
  return el;
}

// =========================================================================
// Inline Tokenizer & Recursive Formatter
// =========================================================================

function findMatchingCodeSpan(text, startIdx) {
  let tickLen = 0;
  while (startIdx + tickLen < text.length && text[startIdx + tickLen] === '`') {
    tickLen++;
  }
  let j = startIdx + tickLen;
  while (j < text.length) {
    if (text[j] === '`') {
      let run = 0;
      while (j + run < text.length && text[j + run] === '`') {
        run++;
      }
      if (run === tickLen) {
        let codeText = text.slice(startIdx + tickLen, j);
        if (
          codeText.length >= 2 &&
          codeText.startsWith(' ') &&
          codeText.endsWith(' ') &&
          !/^ +$/.test(codeText)
        ) {
          codeText = codeText.slice(1, -1);
        }
        return { codeText, nextPos: j + run };
      }
      j += run;
      continue;
    }
    j++;
  }
  return null;
}

function findInlineDollarMath(text, startIdx) {
  if (text.startsWith('$$', startIdx)) {
    let j = startIdx + 2;
    while (j < text.length && text[j] !== '\n') {
      if (text[j] === '\\' && j + 1 < text.length) {
        j += 2;
        continue;
      }
      if (text.startsWith('$$', j)) {
        const inner = text.slice(startIdx + 2, j).trim();
        if (inner) {
          return { tex: inner, nextPos: j + 2 };
        }
      }
      j++;
    }
    return null;
  }

  if (text[startIdx] !== '$') return null;
  if (startIdx + 1 >= text.length || /\s/.test(text[startIdx + 1]) || text[startIdx + 1] === '$') {
    return null;
  }

  let j = startIdx + 1;
  while (j < text.length && text[j] !== '\n') {
    if (text[j] === '\\' && j + 1 < text.length) {
      j += 2;
      continue;
    }
    if (text[j] === '$') {
      const prevChar = text[j - 1];
      const afterChar = text[j + 1] || '';
      if (j > startIdx + 1 && !/\s/.test(prevChar) && !/[0-9]/.test(afterChar)) {
        return { tex: text.slice(startIdx + 1, j), nextPos: j + 1 };
      }
      return null;
    }
    j++;
  }
  return null;
}

function findDelimitedInline(text, startIdx, delim, requireWordBoundary = false) {
  const openEnd = startIdx + delim.length;
  if (openEnd >= text.length || /\s/.test(text[openEnd])) return null;
  if (requireWordBoundary && startIdx > 0 && /[A-Za-z0-9_]/.test(text[startIdx - 1])) {
    return null;
  }

  let j = openEnd;
  while (j <= text.length - delim.length) {
    if (text[j] === '\\' && j + 1 < text.length) {
      j += 2;
      continue;
    }
    if (text[j] === '`') {
      const codeMatch = findMatchingCodeSpan(text, j);
      if (codeMatch) {
        j = codeMatch.nextPos;
        continue;
      }
    }
    if (text[j] === '$') {
      const mathMatch = findInlineDollarMath(text, j);
      if (mathMatch) {
        j = mathMatch.nextPos;
        continue;
      }
    }
    if (text.startsWith('\\(', j)) {
      const endParen = text.indexOf('\\)', j + 2);
      if (endParen !== -1 && !text.slice(j + 2, endParen).includes('\n')) {
        j = endParen + 2;
        continue;
      }
    }

    if (text.startsWith(delim, j)) {
      const prev = text[j - 1];
      const next = text[j + delim.length] || '';
      if (delim.length === 1 && (prev === delim || next === delim)) {
        // Skip '**' / '__' runs when looking for closing single '*' / '_'
        while (j < text.length && text[j] === delim) j++;
        continue;
      }
      if (!/\s/.test(prev)) {
        if (requireWordBoundary && next && /[A-Za-z0-9_]/.test(next)) {
          j += delim.length;
          continue;
        }
        return { inner: text.slice(openEnd, j), nextPos: j + delim.length };
      }
    }
    j++;
  }
  return null;
}

function findMarkdownLink(text, startIdx) {
  if (text[startIdx] !== '[') return null;
  let j = startIdx + 1;
  let bracketDepth = 1;

  while (j < text.length && bracketDepth > 0) {
    if (text[j] === '\\' && j + 1 < text.length) {
      j += 2;
      continue;
    }
    if (text[j] === '`') {
      const codeMatch = findMatchingCodeSpan(text, j);
      if (codeMatch) {
        j = codeMatch.nextPos;
        continue;
      }
    }
    if (text[j] === '[') bracketDepth++;
    else if (text[j] === ']') bracketDepth--;
    if (bracketDepth === 0) break;
    j++;
  }

  if (bracketDepth !== 0 || text[j + 1] !== '(') return null;

  const label = text.slice(startIdx + 1, j);
  let k = j + 2;
  let parenDepth = 1;
  while (k < text.length && parenDepth > 0) {
    if (text[k] === '\\' && k + 1 < text.length) {
      k += 2;
      continue;
    }
    if (text[k] === '(') parenDepth++;
    else if (text[k] === ')') parenDepth--;
    if (parenDepth === 0) break;
    k++;
  }

  if (parenDepth !== 0) return null;
  let rawDest = text.slice(j + 2, k).trim();
  // Strip optional link title like: https://example.com "Title"
  const titleMatch = /^(\S+)\s+["'][^"']*["']$/.exec(rawDest);
  if (titleMatch) rawDest = titleMatch[1];
  if (rawDest.startsWith('<') && rawDest.endsWith('>')) {
    rawDest = rawDest.slice(1, -1);
  }
  return { label, rawUrl: rawDest, nextPos: k + 1 };
}

function matchBareUrl(text, startIdx) {
  const slice = text.slice(startIdx);
  const isHttp = /^https?:\/\//i.test(slice);
  const isWww = !isHttp && /^www\.[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+/i.test(slice);
  if (!isHttp && !isWww) {
    return null;
  }
  if (startIdx > 0 && /[A-Za-z0-9./:@_-]/.test(text[startIdx - 1])) {
    return null;
  }
  const m = isHttp
    ? /^https?:\/\/[^\s<>"'`\u3000-\u303f\uff00-\uffef]+/i.exec(slice)
    : /^www\.[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+(?:\/[^\s<>"'`\u3000-\u303f\uff00-\uffef]*)?/i.exec(slice);
  if (!m) return null;
  let display = m[0];
  while (display.length > 0 && /[.,;:!?'"\]]$/.test(display)) {
    display = display.slice(0, -1);
  }
  while (display.endsWith(')')) {
    const opens = (display.match(/\(/g) || []).length;
    const closes = (display.match(/\)/g) || []).length;
    if (closes > opens) {
      display = display.slice(0, -1);
    } else {
      break;
    }
  }
  if (!display) return null;
  const url = isHttp ? display : `https://${display}`;
  return { url, display, nextPos: startIdx + display.length };
}

function buildImageNode(safeSrc, rawAlt, doc, options = {}) {
  const altText = String(rawAlt || '')
    .replace(/\\([\\[\]])/g, '$1')
    .trim();
  const displayName = altText || imageDisplayNameFromSrc(safeSrc);

  const wrap = doc.createElement('span');
  wrap.className = 'md-image-wrap';

  const img = doc.createElement('img');
  img.setAttribute('alt', displayName);
  img.setAttribute('title', displayName);

  const isLocalFile = /^file:/i.test(safeSrc);
  const isWorkspaceRel = /^(outputs|inputs|scratch)\//i.test(safeSrc);

  if (isLocalFile || isWorkspaceRel) {
    img.className = 'md-inline-img navis-local-image';
    if (isLocalFile) {
      img.setAttribute('data-local-file-uri', safeSrc);
    } else {
      img.setAttribute('data-local-workspace-path', safeSrc);
    }

    const resolved =
      typeof options.resolveLocalImageSrc === 'function'
        ? String(options.resolveLocalImageSrc(safeSrc) || '')
        : '';

    if (resolved) {
      img.setAttribute('src', resolved);
      wrap.setAttribute('data-img-state', 'loaded');
    } else {
      wrap.setAttribute('data-img-state', 'loading');
      const status = doc.createElement('span');
      status.className = 'md-image-status';
      status.textContent = options.imageLoadingLabel || 'Loading image...';
      wrap.appendChild(status);
    }
    wrap.appendChild(img);

    const caption = doc.createElement('a');
    caption.className = 'md-image-caption navis-local-file-link';
    if (isLocalFile) {
      caption.href = safeSrc;
      caption.setAttribute('data-file-uri', safeSrc);
    } else {
      caption.href = '#navis-workspace-file';
      caption.setAttribute('data-workspace-path', safeSrc);
    }
    caption.setAttribute('title', safeSrc);
    caption.textContent = displayName;
    wrap.appendChild(caption);
    return wrap;
  }

  img.className = 'md-inline-img';
  img.setAttribute('src', safeSrc);
  img.setAttribute('loading', 'lazy');
  wrap.setAttribute('data-img-state', 'loaded');
  wrap.appendChild(img);

  if (altText) {
    const caption = doc.createElement('span');
    caption.className = 'md-image-caption';
    caption.textContent = altText;
    wrap.appendChild(caption);
  }
  return wrap;
}

export function appendInlineFormatted(parent, rawText, doc = globalThis.document, options = {}) {
  const text = String(rawText || '');
  let i = 0;
  let textBuf = '';

  const flushText = () => {
    if (textBuf) {
      parent.appendChild(doc.createTextNode(textBuf));
      textBuf = '';
    }
  };

  while (i < text.length) {
    const ch = text[i];

    // Newline inside paragraph -> soft line break <br>
    if (ch === '\n') {
      flushText();
      parent.appendChild(doc.createElement('br'));
      i++;
      continue;
    }

    // Backslash escapes & \(...\) / \[...\] inline math
    if (ch === '\\' && i + 1 < text.length) {
      const nxt = text[i + 1];
      if (nxt === '(') {
        const endIdx = text.indexOf('\\)', i + 2);
        if (endIdx !== -1 && !text.slice(i + 2, endIdx).includes('\n')) {
          flushText();
          parent.appendChild(renderMathSegment(text.slice(i + 2, endIdx), false, doc));
          i = endIdx + 2;
          continue;
        }
      }
      if (nxt === '[') {
        const endIdx = text.indexOf('\\]', i + 2);
        if (endIdx !== -1 && !text.slice(i + 2, endIdx).includes('\n')) {
          flushText();
          parent.appendChild(renderMathSegment(text.slice(i + 2, endIdx), false, doc));
          i = endIdx + 2;
          continue;
        }
      }
      if ('\\*_`~$[]()#+-.!|<>'.includes(nxt)) {
        textBuf += nxt;
        i += 2;
        continue;
      }
    }

    // Inline code span (if the entire span is a bare http(s) URL, make it directly clickable)
    if (ch === '`') {
      const codeMatch = findMatchingCodeSpan(text, i);
      if (codeMatch) {
        flushText();
        const trimmedCode = String(codeMatch.codeText || '').trim();
        const codeHref = /^https?:\/\/\S+$/i.test(trimmedCode) ? sanitizeHref(trimmedCode) : '';
        if (codeHref) {
          const a = doc.createElement('a');
          a.href = codeHref;
          a.className = 'navis-http-link md-code-link';
          a.setAttribute('data-http-url', codeHref);
          a.setAttribute('title', codeHref);
          a.target = '_blank';
          a.rel = 'noopener noreferrer';
          const code = doc.createElement('code');
          code.textContent = codeMatch.codeText;
          a.appendChild(code);
          parent.appendChild(a);
        } else {
          const code = doc.createElement('code');
          code.textContent = codeMatch.codeText;
          parent.appendChild(code);
        }
        i = codeMatch.nextPos;
        continue;
      }
      let ticks = '';
      while (i < text.length && text[i] === '`') {
        ticks += '`';
        i++;
      }
      textBuf += ticks;
      continue;
    }

    // Inline math $...$ or $$...$$
    if (ch === '$') {
      const mathMatch = findInlineDollarMath(text, i);
      if (mathMatch) {
        flushText();
        parent.appendChild(renderMathSegment(mathMatch.tex, false, doc));
        i = mathMatch.nextPos;
        continue;
      }
      textBuf += '$';
      i++;
      continue;
    }

    // Markdown image ![alt](url)
    if (ch === '!' && text[i + 1] === '[') {
      const imgMatch = findMarkdownLink(text, i + 1);
      if (imgMatch) {
        const safeSrc = sanitizeImageSrc(imgMatch.rawUrl);
        if (safeSrc) {
          flushText();
          parent.appendChild(buildImageNode(safeSrc, imgMatch.label, doc, options));
          i = imgMatch.nextPos;
          continue;
        }
      }
    }

    // Markdown link [label](url)
    if (ch === '[') {
      const linkMatch = findMarkdownLink(text, i);
      if (linkMatch) {
        flushText();
        const href = sanitizeHref(linkMatch.rawUrl);
        if (href) {
          const a = doc.createElement('a');
          if (/^file:/i.test(href)) {
            a.href = href;
            a.className = 'navis-local-file-link';
            a.setAttribute('data-file-uri', href);
            a.setAttribute('title', href);
          } else if (/^(outputs|inputs|scratch)\//i.test(href)) {
            a.href = '#navis-workspace-file';
            a.className = 'navis-local-file-link';
            a.setAttribute('data-workspace-path', href);
            a.setAttribute('title', href);
          } else {
            a.href = href;
            a.className = 'navis-http-link';
            a.setAttribute('data-http-url', href);
            a.setAttribute('title', href);
            a.target = '_blank';
            a.rel = 'noopener noreferrer';
          }
          appendInlineFormatted(a, linkMatch.label, doc, options);
          parent.appendChild(a);
        } else {
          appendInlineFormatted(parent, linkMatch.label, doc, options);
        }
        i = linkMatch.nextPos;
        continue;
      }
    }

    // Strikethrough ~~...~~
    if (ch === '~' && text.startsWith('~~', i)) {
      const delMatch = findDelimitedInline(text, i, '~~', false);
      if (delMatch) {
        flushText();
        const del = doc.createElement('del');
        appendInlineFormatted(del, delMatch.inner, doc, options);
        parent.appendChild(del);
        i = delMatch.nextPos;
        continue;
      }
    }

    // Bold + Italic / Bold / Italic (* or _)
    if (ch === '*' || ch === '_') {
      const isUnderscore = ch === '_';
      const triple = ch.repeat(3);
      const dbl = ch.repeat(2);

      if (text.startsWith(triple, i)) {
        const m3 = findDelimitedInline(text, i, triple, isUnderscore);
        if (m3) {
          flushText();
          const strong = doc.createElement('strong');
          const em = doc.createElement('em');
          appendInlineFormatted(em, m3.inner, doc, options);
          strong.appendChild(em);
          parent.appendChild(strong);
          i = m3.nextPos;
          continue;
        }
      }

      if (text.startsWith(dbl, i)) {
        const m2 = findDelimitedInline(text, i, dbl, isUnderscore);
        if (m2) {
          flushText();
          const strong = doc.createElement('strong');
          appendInlineFormatted(strong, m2.inner, doc, options);
          parent.appendChild(strong);
          i = m2.nextPos;
          continue;
        }
      }

      const m1 = findDelimitedInline(text, i, ch, isUnderscore);
      if (m1) {
        flushText();
        const em = doc.createElement('em');
        appendInlineFormatted(em, m1.inner, doc, options);
        parent.appendChild(em);
        i = m1.nextPos;
        continue;
      }
    }

    // Bare URL https://... / http://... / www....
    if (ch === 'h' || ch === 'H' || ch === 'w' || ch === 'W') {
      const bare = matchBareUrl(text, i);
      if (bare) {
        const href = sanitizeHref(bare.url);
        if (href) {
          flushText();
          const a = doc.createElement('a');
          a.href = href;
          a.className = 'navis-http-link';
          a.setAttribute('data-http-url', href);
          a.setAttribute('title', href);
          a.target = '_blank';
          a.rel = 'noopener noreferrer';
          a.textContent = bare.display || bare.url;
          parent.appendChild(a);
          i = bare.nextPos;
          continue;
        }
      }
    }

    textBuf += ch;
    i++;
  }

  flushText();
}

// =========================================================================
// Block Parser
// =========================================================================

const HR_RE = /^\s*(?:(?:-\s*){3,}|(?:\*\s*){3,}|(?:_\s*){3,})$/;
const FENCE_OPEN_RE = /^\s*(```+|~~~+)\s*([A-Za-z0-9_+\-.*]*)\s*$/;
const HEADING_RE = /^(#{1,6})\s+(.+?)(?:\s+#+\s*)?$/;
const UL_RE = /^([ \t]*)([-*+•])\s+(.*)$/;
const OL_RE = /^([ \t]*)(\d+)[.)]\s+(.*)$/;
const QUOTE_RE = /^\s*>\s?(.*)$/;
const TABLE_SEP_RE = /^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$|^\s*\|\s*:?-{2,}:?\s*\|\s*$/;

function measureIndent(indentStr) {
  return String(indentStr || '').replace(/\t/g, '  ').length;
}

function isListItemLine(line) {
  return !HR_RE.test(line) && (UL_RE.test(line) || OL_RE.test(line));
}

function splitTableRow(line) {
  let s = String(line || '').trim();
  if (s.startsWith('|')) s = s.slice(1);
  if (s.endsWith('|') && !s.endsWith('\\|')) s = s.slice(0, -1);

  const cells = [];
  let cur = '';
  let inCode = false;
  for (let i = 0; i < s.length; i++) {
    const ch = s[i];
    if (ch === '\\' && i + 1 < s.length && s[i + 1] === '|') {
      cur += '|';
      i++;
      continue;
    }
    if (ch === '`') {
      inCode = !inCode;
      cur += ch;
      continue;
    }
    if (ch === '|' && !inCode) {
      cells.push(cur.trim());
      cur = '';
      continue;
    }
    cur += ch;
  }
  cells.push(cur.trim());
  return cells;
}

function parseTableAlignments(sepLine) {
  return splitTableRow(sepLine).map((cell) => {
    const c = cell.trim();
    const left = c.startsWith(':');
    const right = c.endsWith(':');
    if (left && right) return 'center';
    if (right) return 'right';
    if (left) return 'left';
    return '';
  });
}

const DIFF_CODE_LANGS = new Set(['diff', 'patch', 'udiff', 'unified']);

function classifyDiffLine(line) {
  if (
    line.startsWith('diff --git ') ||
    line.startsWith('index ') ||
    line.startsWith('new file mode') ||
    line.startsWith('deleted file mode') ||
    line.startsWith('\\ No newline')
  ) {
    return 'meta';
  }
  if (line.startsWith('--- ') || line.startsWith('+++ ')) return 'file';
  if (line.startsWith('@@') && (line.indexOf('@@', 2) !== -1 || line.startsWith('@@ '))) return 'hunk';
  if (line.startsWith('-') && !line.startsWith('---')) return 'del';
  if (line.startsWith('+') && !line.startsWith('+++')) return 'add';
  return 'ctx';
}

function createCodeBlockNode(codeText, lang, doc, options) {
  const normLang = String(lang || '').trim().toLowerCase();
  const isDiff = DIFF_CODE_LANGS.has(normLang);

  const wrap = doc.createElement('div');
  wrap.className = isDiff ? 'md-code-block-wrap md-code-diff-wrap' : 'md-code-block-wrap';

  const header = doc.createElement('div');
  header.className = 'md-code-header';

  const leftGroup = doc.createElement('div');
  leftGroup.className = 'md-code-header-left';

  const langSpan = doc.createElement('span');
  langSpan.className = 'md-code-lang';
  langSpan.textContent = lang || 'code';
  leftGroup.appendChild(langSpan);

  let diffLines = null;
  if (isDiff) {
    diffLines = String(codeText || '').split(/\r?\n/);
    let added = 0;
    let removed = 0;
    for (const ln of diffLines) {
      const k = classifyDiffLine(ln);
      if (k === 'add') added += 1;
      else if (k === 'del') removed += 1;
    }
    if (added || removed) {
      const stats = doc.createElement('span');
      stats.className = 'md-diff-stats';
      const addEl = doc.createElement('span');
      addEl.className = 'md-diff-stat-add';
      addEl.textContent = `+${added}`;
      const delEl = doc.createElement('span');
      delEl.className = 'md-diff-stat-del';
      delEl.textContent = `-${removed}`;
      stats.appendChild(addEl);
      stats.appendChild(delEl);
      leftGroup.appendChild(stats);
    }
  }
  header.appendChild(leftGroup);

  const copyLabel = options?.copyLabel || 'Copy';
  const copiedLabel = options?.copiedLabel || 'Copied';
  const copyBtn = doc.createElement('button');
  copyBtn.type = 'button';
  copyBtn.className = 'md-code-copy-btn';
  copyBtn.setAttribute('aria-label', copyLabel);

  const setBtnContent = (iconName, labelText) => {
    copyBtn.replaceChildren();
    copyBtn.appendChild(createSvgIcon(iconName, { size: 12, doc }));
    const lbl = doc.createElement('span');
    lbl.textContent = labelText;
    copyBtn.appendChild(lbl);
  };
  setBtnContent('copy', copyLabel);

  copyBtn.addEventListener('click', async () => {
    try {
      await globalThis.navigator?.clipboard?.writeText?.(codeText);
      copyBtn.classList.add('copied');
      setBtnContent('check', copiedLabel);
      setTimeout(() => {
        copyBtn.classList.remove('copied');
        setBtnContent('copy', copyLabel);
      }, 1400);
    } catch {
      // Clipboard may be restricted in non-focused contexts
    }
  });

  header.appendChild(copyBtn);
  wrap.appendChild(header);

  const pre = doc.createElement('pre');
  pre.className = isDiff ? 'md-code-block md-code-diff' : 'md-code-block';
  const code = doc.createElement('code');
  if (lang) {
    code.className = `language-${normLang}`;
  }
  if (isDiff && diffLines) {
    for (const ln of diffLines) {
      const kind = classifyDiffLine(ln);
      const row = doc.createElement('span');
      row.className = `md-diff-line md-diff-${kind}`;
      row.textContent = ln.length ? ln : ' ';
      code.appendChild(row);
    }
  } else {
    code.textContent = codeText;
  }
  pre.appendChild(code);
  wrap.appendChild(pre);

  return wrap;
}

function renderBlocks(container, lines, doc, options) {
  let paraLines = [];
  let listStack = []; // [{ indent, type, listEl, lastLi }]

  const flushPara = () => {
    if (!paraLines.length) return;
    const p = doc.createElement('p');
    appendInlineFormatted(p, paraLines.join('\n'), doc, options);
    container.appendChild(p);
    paraLines = [];
  };

  const flushLists = () => {
    if (!listStack.length) return;
    container.appendChild(listStack[0].listEl);
    listStack = [];
  };

  const pushListItem = (indent, type, startNum, rawContent) => {
    while (listStack.length > 0 && listStack[listStack.length - 1].indent > indent) {
      listStack.pop();
    }
    if (
      listStack.length > 0 &&
      listStack[listStack.length - 1].indent === indent &&
      listStack[listStack.length - 1].type !== type
    ) {
      if (listStack.length === 1) {
        container.appendChild(listStack[0].listEl);
        listStack = [];
      } else {
        listStack.pop();
      }
    }

    if (listStack.length === 0 || indent > listStack[listStack.length - 1].indent) {
      const listEl = doc.createElement(type);
      if (type === 'ol' && startNum && startNum !== 1) {
        listEl.setAttribute('start', String(startNum));
      }
      if (listStack.length > 0 && listStack[listStack.length - 1].lastLi) {
        listStack[listStack.length - 1].lastLi.appendChild(listEl);
      }
      listStack.push({ indent, type, listEl, lastLi: null });
    }

    const curLevel = listStack[listStack.length - 1];
    const li = doc.createElement('li');
    const taskMatch = /^\[([ xX])\]\s+(.*)$/.exec(rawContent);
    if (taskMatch) {
      const checked = taskMatch[1].toLowerCase() === 'x';
      li.className = 'md-task-item';
      const box = doc.createElement('span');
      box.className = checked ? 'md-task-box checked' : 'md-task-box';
      box.setAttribute('aria-hidden', 'true');
      if (checked) {
        box.appendChild(createSvgIcon('check', { size: 11, doc }));
      }
      li.appendChild(box);
      const textWrap = doc.createElement('span');
      textWrap.className = 'md-task-text';
      appendInlineFormatted(textWrap, taskMatch[2], doc, options);
      li.appendChild(textWrap);
    } else {
      appendInlineFormatted(li, rawContent, doc, options);
    }
    curLevel.listEl.appendChild(li);
    curLevel.lastLi = li;
  };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const trimmed = line.trim();

    // 1. Fenced code block (``` or ~~~)
    const fenceMatch = FENCE_OPEN_RE.exec(line);
    if (fenceMatch) {
      flushPara();
      flushLists();
      const fenceMarker = fenceMatch[1];
      const fenceChar = fenceMarker[0];
      const fenceLen = fenceMarker.length;
      const lang = fenceMatch[2] || '';
      const closeRe = new RegExp(`^\\s*${fenceChar === '`' ? '`' : '~'}{${fenceLen},}\\s*$`);
      const codeLines = [];
      let j = i + 1;
      while (j < lines.length && !closeRe.test(lines[j])) {
        codeLines.push(lines[j]);
        j++;
      }
      container.appendChild(createCodeBlockNode(codeLines.join('\n'), lang, doc, options));
      i = j;
      continue;
    }

    // 2. Display math block ($$...$$ or \[...\])
    if (/^\s*\$\$/.test(line)) {
      flushPara();
      flushLists();
      const singleLineMatch = /^\s*\$\$(.+)\$\$\s*$/.exec(line);
      if (singleLineMatch) {
        container.appendChild(renderMathSegment(singleLineMatch[1], true, doc));
        continue;
      }
      const mathLines = [];
      const firstAfter = trimmed.slice(2).trim();
      if (firstAfter) mathLines.push(firstAfter);
      let j = i + 1;
      while (j < lines.length) {
        const curTrim = lines[j].trim();
        if (curTrim.endsWith('$$')) {
          const beforeClose = curTrim.slice(0, -2).trim();
          if (beforeClose) mathLines.push(beforeClose);
          break;
        }
        mathLines.push(lines[j]);
        j++;
      }
      container.appendChild(renderMathSegment(mathLines.join('\n'), true, doc));
      i = j;
      continue;
    }

    if (/^\s*\\\[/.test(line)) {
      flushPara();
      flushLists();
      const singleBracketMatch = /^\s*\\\[(.+)\\\]\s*$/.exec(line);
      if (singleBracketMatch) {
        container.appendChild(renderMathSegment(singleBracketMatch[1], true, doc));
        continue;
      }
      const mathLines = [];
      const firstAfter = trimmed.slice(2).trim();
      if (firstAfter) mathLines.push(firstAfter);
      let j = i + 1;
      while (j < lines.length) {
        const curTrim = lines[j].trim();
        if (curTrim.endsWith('\\]')) {
          const beforeClose = curTrim.slice(0, -2).trim();
          if (beforeClose) mathLines.push(beforeClose);
          break;
        }
        mathLines.push(lines[j]);
        j++;
      }
      container.appendChild(renderMathSegment(mathLines.join('\n'), true, doc));
      i = j;
      continue;
    }

    // 3. Blank line
    if (!trimmed) {
      flushPara();
      if (listStack.length > 0) {
        // Peek ahead past blank lines: keep loose lists unbroken if same list continues
        let k = i + 1;
        while (k < lines.length && !lines[k].trim()) k++;
        const nextLine = k < lines.length ? lines[k] : '';
        if (nextLine && isListItemLine(nextLine)) {
          const nextOl = OL_RE.exec(nextLine);
          const nextUl = UL_RE.exec(nextLine);
          const nextIndent = measureIndent((nextOl || nextUl)[1]);
          const nextType = nextOl ? 'ol' : 'ul';
          if (
            nextIndent > listStack[0].indent ||
            (nextIndent === listStack[0].indent && nextType === listStack[0].type)
          ) {
            continue;
          }
        }
        flushLists();
      }
      continue;
    }

    // 4. GFM Table (header row containing | + separator row)
    if (line.includes('|') && i + 1 < lines.length && TABLE_SEP_RE.test(lines[i + 1])) {
      flushPara();
      flushLists();
      const headers = splitTableRow(line);
      const aligns = parseTableAlignments(lines[i + 1]);

      const wrap = doc.createElement('div');
      wrap.className = 'md-table-wrap';
      const table = doc.createElement('table');
      table.className = 'md-table';

      const thead = doc.createElement('thead');
      const headTr = doc.createElement('tr');
      headers.forEach((cellText, colIdx) => {
        const th = doc.createElement('th');
        if (aligns[colIdx]) th.style.textAlign = aligns[colIdx];
        appendInlineFormatted(th, cellText, doc, options);
        headTr.appendChild(th);
      });
      thead.appendChild(headTr);
      table.appendChild(thead);

      const tbody = doc.createElement('tbody');
      let j = i + 2;
      while (j < lines.length) {
        const rowLine = lines[j];
        const rowTrim = rowLine.trim();
        if (
          !rowTrim ||
          !rowLine.includes('|') ||
          FENCE_OPEN_RE.test(rowLine) ||
          HEADING_RE.test(rowTrim) ||
          HR_RE.test(rowLine) ||
          QUOTE_RE.test(rowLine)
        ) {
          break;
        }
        const cells = splitTableRow(rowLine);
        const tr = doc.createElement('tr');
        for (let colIdx = 0; colIdx < headers.length; colIdx++) {
          const td = doc.createElement('td');
          if (aligns[colIdx]) td.style.textAlign = aligns[colIdx];
          appendInlineFormatted(td, cells[colIdx] ?? '', doc, options);
          tr.appendChild(td);
        }
        tbody.appendChild(tr);
        j++;
      }
      table.appendChild(tbody);
      wrap.appendChild(table);
      container.appendChild(wrap);
      i = j - 1;
      continue;
    }

    // 5. Horizontal Rule (--- / *** / ___)
    if (HR_RE.test(line)) {
      flushPara();
      flushLists();
      const hr = doc.createElement('hr');
      hr.className = 'md-hr';
      container.appendChild(hr);
      continue;
    }

    // 0. Embedded desktop card sentinel lines (<error_panel>, <ask_user>, <deep_plan>)
    const errSentinel = /^\u0000ERROR_PANEL_(\d+)\u0000$/.exec(trimmed);
    if (errSentinel && Array.isArray(options._errorPanels)) {
      flushPara();
      flushLists();
      const payload = options._errorPanels[Number(errSentinel[1])];
      if (payload) {
        container.appendChild(buildErrorPanelNode(payload, doc, options));
      }
      continue;
    }

    const askSentinel = /^\u0000ASK_USER_CARD_(\d+)\u0000$/.exec(trimmed);
    if (askSentinel && Array.isArray(options._askUserCards)) {
      flushPara();
      flushLists();
      const payload = options._askUserCards[Number(askSentinel[1])];
      if (payload) {
        container.appendChild(buildAskUserCardNode(payload, doc, options));
      }
      continue;
    }

    const planSentinel = /^\u0000DEEP_PLAN_CARD_(\d+)\u0000$/.exec(trimmed);
    if (planSentinel && Array.isArray(options._deepPlanCards)) {
      flushPara();
      flushLists();
      const payload = options._deepPlanCards[Number(planSentinel[1])];
      if (payload) {
        container.appendChild(buildDeepPlanCardNode(payload, doc, options));
      }
      continue;
    }

    const thinkSentinel = /^\u0000THINK_BLOCK_(\d+)\u0000$/.exec(trimmed);
    if (thinkSentinel && Array.isArray(options._thinkBlocks)) {
      flushPara();
      flushLists();
      const payload = options._thinkBlocks[Number(thinkSentinel[1])];
      if (payload) {
        container.appendChild(buildThinkBlockNode(payload, doc, options));
      }
      continue;
    }

    // 6. ATX Headings (# - ######)
    const headingMatch = HEADING_RE.exec(trimmed);
    if (headingMatch) {
      flushPara();
      flushLists();
      const level = headingMatch[1].length;
      const h = doc.createElement('div');
      h.className = `md-heading md-h${level}`;
      appendInlineFormatted(h, headingMatch[2], doc, options);
      container.appendChild(h);
      continue;
    }

    // 7. Blockquote (grouped consecutive > lines, recursively rendered)
    if (QUOTE_RE.test(line)) {
      flushPara();
      flushLists();
      const quoteLines = [];
      let j = i;
      while (j < lines.length) {
        const qm = QUOTE_RE.exec(lines[j]);
        if (!qm) break;
        quoteLines.push(qm[1]);
        j++;
      }
      const bq = doc.createElement('blockquote');
      renderBlocks(bq, quoteLines, doc, options);
      container.appendChild(bq);
      i = j - 1;
      continue;
    }

    // 8. Lists (unordered & ordered with indent stack)
    const ulMatch = UL_RE.exec(line);
    if (ulMatch) {
      flushPara();
      pushListItem(measureIndent(ulMatch[1]), 'ul', 1, ulMatch[3]);
      continue;
    }

    const olMatch = OL_RE.exec(line);
    if (olMatch) {
      flushPara();
      pushListItem(measureIndent(olMatch[1]), 'ol', Number(olMatch[2]) || 1, olMatch[3]);
      continue;
    }

    // Indented continuation line inside an active list item
    if (listStack.length > 0 && /^[ \t]{2,}\S/.test(line)) {
      const targetLi = listStack[listStack.length - 1].lastLi;
      if (targetLi) {
        targetLi.appendChild(doc.createElement('br'));
        appendInlineFormatted(targetLi, trimmed, doc, options);
        continue;
      }
    }

    // 9. Paragraph line
    flushLists();
    paraLines.push(line);
  }

  flushPara();
  flushLists();
}

export function renderMarkdownSafe(container, rawText, options = {}) {
  const doc = options.doc || container?.ownerDocument || globalThis.document;
  container.replaceChildren();
  const { text: withSentinels, panels, askUserCards, deepPlanCards, thinkBlocks } =
    extractErrorPanelsToSentinels(rawText, options.lang || 'zh');
  const text = cleanSyncedText(withSentinels);
  if (!text) return;
  const lines = text.split(/\r?\n/);
  renderBlocks(container, lines, doc, {
    ...options,
    _errorPanels: panels,
    _askUserCards: askUserCards,
    _deepPlanCards: deepPlanCards,
    _thinkBlocks: thinkBlocks,
  });
}
