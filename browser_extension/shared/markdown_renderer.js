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
  return '';
}

function normalizeHtmlOutsideCode(segment) {
  let out = String(segment || '');
  out = out.replace(/<a\b[^>]*href=["']ref:\/\/[^"']*["'][^>]*>([\s\S]*?)<\/a>/gi, '$1');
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

export function cleanSyncedText(rawText) {
  let txt = String(rawText || '');
  txt = txt.replace(/<think>[\s\S]*?<\/think>/gi, '');
  txt = txt.replace(/<thinking>[\s\S]*?<\/thinking>/gi, '');
  txt = txt.replace(/<mcp_process\b[^>]*>[\s\S]*?<\/mcp_process>\n*/gi, '');
  txt = txt.replace(/<mcp_process\b[^>]*>[\s\S]*$/gi, '');
  txt = txt.replace(/\[mcp_process\][\s\S]*?\[\/mcp_process\]\n*/gi, '');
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
  if (!(text.startsWith('https://', startIdx) || text.startsWith('http://', startIdx))) {
    return null;
  }
  if (startIdx > 0 && /[A-Za-z0-9]/.test(text[startIdx - 1])) {
    return null;
  }
  const slice = text.slice(startIdx);
  const m = /^https?:\/\/[^\s<>"'`\u3000-\u303f\uff00-\uffef]+/.exec(slice);
  if (!m) return null;
  let url = m[0];
  while (url.length > 0 && /[.,;:!?'"\]]$/.test(url)) {
    url = url.slice(0, -1);
  }
  while (url.endsWith(')')) {
    const opens = (url.match(/\(/g) || []).length;
    const closes = (url.match(/\)/g) || []).length;
    if (closes > opens) {
      url = url.slice(0, -1);
    } else {
      break;
    }
  }
  return url ? { url, nextPos: startIdx + url.length } : null;
}

export function appendInlineFormatted(parent, rawText, doc = globalThis.document) {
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

    // Inline code span
    if (ch === '`') {
      const codeMatch = findMatchingCodeSpan(text, i);
      if (codeMatch) {
        flushText();
        const code = doc.createElement('code');
        code.textContent = codeMatch.codeText;
        parent.appendChild(code);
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

    // Markdown link [label](url)
    if (ch === '[') {
      const linkMatch = findMarkdownLink(text, i);
      if (linkMatch) {
        flushText();
        const href = sanitizeHref(linkMatch.rawUrl);
        if (href) {
          const a = doc.createElement('a');
          a.href = href;
          a.target = '_blank';
          a.rel = 'noopener noreferrer';
          appendInlineFormatted(a, linkMatch.label, doc);
          parent.appendChild(a);
        } else {
          appendInlineFormatted(parent, linkMatch.label, doc);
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
        appendInlineFormatted(del, delMatch.inner, doc);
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
          appendInlineFormatted(em, m3.inner, doc);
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
          appendInlineFormatted(strong, m2.inner, doc);
          parent.appendChild(strong);
          i = m2.nextPos;
          continue;
        }
      }

      const m1 = findDelimitedInline(text, i, ch, isUnderscore);
      if (m1) {
        flushText();
        const em = doc.createElement('em');
        appendInlineFormatted(em, m1.inner, doc);
        parent.appendChild(em);
        i = m1.nextPos;
        continue;
      }
    }

    // Bare URL https://...
    if (ch === 'h') {
      const bare = matchBareUrl(text, i);
      if (bare) {
        const href = sanitizeHref(bare.url);
        if (href) {
          flushText();
          const a = doc.createElement('a');
          a.href = href;
          a.target = '_blank';
          a.rel = 'noopener noreferrer';
          a.textContent = bare.url;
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

function createCodeBlockNode(codeText, lang, doc, options) {
  const wrap = doc.createElement('div');
  wrap.className = 'md-code-block-wrap';

  const header = doc.createElement('div');
  header.className = 'md-code-header';

  const langSpan = doc.createElement('span');
  langSpan.className = 'md-code-lang';
  langSpan.textContent = lang || 'code';
  header.appendChild(langSpan);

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
  pre.className = 'md-code-block';
  const code = doc.createElement('code');
  if (lang) {
    code.className = `language-${lang.toLowerCase()}`;
  }
  code.textContent = codeText;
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
    appendInlineFormatted(p, paraLines.join('\n'), doc);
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
      appendInlineFormatted(textWrap, taskMatch[2], doc);
      li.appendChild(textWrap);
    } else {
      appendInlineFormatted(li, rawContent, doc);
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
        appendInlineFormatted(th, cellText, doc);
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
          appendInlineFormatted(td, cells[colIdx] ?? '', doc);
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

    // 6. ATX Headings (# - ######)
    const headingMatch = HEADING_RE.exec(trimmed);
    if (headingMatch) {
      flushPara();
      flushLists();
      const level = headingMatch[1].length;
      const h = doc.createElement('div');
      h.className = `md-heading md-h${level}`;
      appendInlineFormatted(h, headingMatch[2], doc);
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
        appendInlineFormatted(targetLi, trimmed, doc);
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
  const text = cleanSyncedText(rawText);
  if (!text) return;
  const lines = text.split(/\r?\n/);
  renderBlocks(container, lines, doc, options);
}
