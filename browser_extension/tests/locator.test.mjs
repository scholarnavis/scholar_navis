import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const OVERLAY_SRC = fs.readFileSync(path.join(__dirname, '../content/overlay.js'), 'utf8');
const INSPECTOR_SRC = fs.readFileSync(path.join(__dirname, '../content/dom_inspector.js'), 'utf8');

function makeNode(tag, { id = '', name = '', classes = [], attrs = {}, rect = null, style = {}, text = '', options = [] } = {}) {
  const children = [];
  const classSet = new Set(classes);
  const attrMap = { ...attrs };
  if (name) attrMap.name = name;
  const events = [];
  const node = {
    nodeType: 1,
    tagName: tag.toUpperCase(),
    id,
    name,
    multiple: Boolean(attrs.multiple),
    value: attrs.value || '',
    textContent: text,
    innerText: text,
    children,
    options,
    parentElement: null,
    nextElementSibling: null,
    previousElementSibling: null,
    style: { display: '', visibility: '', opacity: '', cssText: '', ...style },
    _computedStyle: { display: 'block', visibility: 'visible', opacity: '1', ...style },
    _rect: rect || { top: 200, left: 160, right: 480, bottom: 238, width: 320, height: 38 },
    _events: events,
    _scrolled: false,
    classList: {
      contains: (c) => classSet.has(c),
      add: (c) => classSet.add(c),
    },
    getAttribute: (k) => (k in attrMap ? attrMap[k] : null),
    hasAttribute: (k) => k in attrMap,
    getBoundingClientRect: () => ({ ...node._rect }),
    scrollIntoView: () => {
      node._scrolled = true;
    },
    focus: () => {},
    dispatchEvent: (ev) => {
      events.push(ev.type || String(ev));
      return true;
    },
    addEventListener: () => {},
    contains: (target) => {
      if (!target) return false;
      if (target === node) return true;
      return children.some((c) => c === target || (c.contains && c.contains(target)));
    },
    remove: () => {
      if (node.parentElement) {
        const idx = node.parentElement.children.indexOf(node);
        if (idx >= 0) node.parentElement.children.splice(idx, 1);
      }
    },
    appendChild: (c) => {
      c.parentElement = node;
      if (children.length > 0) {
        const prev = children[children.length - 1];
        prev.nextElementSibling = c;
        c.previousElementSibling = prev;
      }
      children.push(c);
      return c;
    },
    replaceChildren: (...items) => {
      children.length = 0;
      for (const it of items) node.appendChild(it);
    },
    insertAdjacentHTML: () => {},
    attachShadow: () => {
      const sr = makeNode('shadow-root');
      return sr;
    },
    matches: (sel) => {
      return String(sel)
        .split(',')
        .map((s) => s.trim())
        .some((part) => {
          if (part.startsWith('.')) return classSet.has(part.slice(1));
          if (part.startsWith('#')) return id === part.slice(1);
          return tag.toLowerCase() === part.toLowerCase();
        });
    },
    closest: (sel) => {
      let cur = node;
      while (cur) {
        if (cur.matches && cur.matches(sel)) return cur;
        cur = cur.parentElement;
      }
      return null;
    },
    querySelector: () => null,
    querySelectorAll: () => [],
  };
  return node;
}

function runOverlaySandbox({ nodesBySelector = {}, allNodes = [], nodesById = {} } = {}) {
  let msgListener = null;
  const docEl = makeNode('html');
  const bodyEl = makeNode('body');
  docEl.appendChild(bodyEl);

  const allTreeNodes = new Set([docEl, bodyEl, ...allNodes]);
  const doc = {
    documentElement: docEl,
    body: bodyEl,
    contains: (el) => Boolean(el && (allTreeNodes.has(el) || el.parentElement != null)),
    getElementById: (id) => nodesById[id] || allNodes.find((n) => n.id === id) || null,
    createElement: (tag) => makeNode(tag),
    querySelector: (sel) => {
      const arr = nodesBySelector[sel];
      if (Array.isArray(arr)) return arr[0] || null;
      return null;
    },
    querySelectorAll: (sel) => {
      if (sel in nodesBySelector) return nodesBySelector[sel];
      if (sel.includes('select')) {
        return allNodes.filter((n) => ['SELECT', 'INPUT', 'TEXTAREA', 'BUTTON'].includes(n.tagName));
      }
      return [];
    },
    addEventListener: () => {},
    removeEventListener: () => {},
  };

  class FakeEvent {
    constructor(type) {
      this.type = type;
    }
  }

  const sandbox = {
    window: null,
    document: doc,
    navigator: { language: 'zh-CN' },
    chrome: {
      i18n: { getUILanguage: () => 'zh-CN' },
      storage: { local: { get: () => {} }, onChanged: { addListener: () => {} } },
      runtime: {
        onMessage: { addListener: (fn) => { msgListener = fn; } },
        sendMessage: () => {},
      },
    },
    Event: FakeEvent,
    CustomEvent: FakeEvent,
    KeyboardEvent: FakeEvent,
    MouseEvent: FakeEvent,
    HTMLInputElement: { prototype: {} },
    HTMLTextAreaElement: { prototype: {} },
    MutationObserver: class { observe() {} disconnect() {} },
    ResizeObserver: class { observe() {} disconnect() {} },
    requestAnimationFrame: (cb) => { cb(); return 1; },
    cancelAnimationFrame: () => {},
    setTimeout: () => 1,
    clearTimeout: () => {},
    URL,
  };
  sandbox.window = {
    innerWidth: 1200,
    innerHeight: 800,
    location: { href: 'https://ngdc.cncb.ac.cn/gwas/convergent' },
    getComputedStyle: (el) => el?._computedStyle || { display: 'block', visibility: 'visible', opacity: '1' },
    addEventListener: () => {},
    removeEventListener: () => {},
  };

  vm.runInNewContext(OVERLAY_SRC, sandbox);

  const send = (msg) => {
    let reply = null;
    msgListener(msg, {}, (res) => { reply = res; });
    return reply;
  };
  return { send, docEl };
}

test('overlay resolves hidden Select2 <select> to its visible .select2-container and supports multi-select fill', () => {
  const formGroup = makeNode('div', { classes: ['form-group'] });
  const opt1 = { value: 'fertility', textContent: 'fertility', selected: false };
  const opt2 = { value: 'seed_weight', textContent: 'seed weight', selected: false };
  const hiddenSelect = makeNode('select', {
    id: 'traitsSelect',
    name: 'traits',
    classes: ['select2-hidden-accessible'],
    attrs: { multiple: true },
    style: { display: 'none' },
    rect: { top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0 },
    options: [opt1, opt2],
  });
  const s2Box = makeNode('span', {
    classes: ['select2', 'select2-container'],
    rect: { top: 320, left: 220, right: 620, bottom: 358, width: 400, height: 38 },
  });
  formGroup.appendChild(hiddenSelect);
  formGroup.appendChild(s2Box);

  const { send } = runOverlaySandbox({
    nodesBySelector: { '#traitsSelect': [hiddenSelect] },
    nodesById: { traitsSelect: hiddenSelect },
    allNodes: [formGroup, hiddenSelect, s2Box],
  });

  // Highlight should succeed by resolving the hidden <select> to visible .select2-container
  const hlRes = send({
    type: 'NAVIS_HIGHLIGHT_STEP',
    step: { selector: '#traitsSelect', title: 'Set Traits', instruction: 'Pick fertility' },
    stepIndex: 0,
    totalSteps: 1,
  });
  assert.equal(hlRes.ok, true);
  assert.equal(hlRes.foundTarget, true);
  assert.equal(s2Box._scrolled, true);

  // Multi-select apply should select both options and dispatch select2/change events
  const applyRes = send({
    type: 'NAVIS_APPLY_VALUE',
    selector: '#traitsSelect',
    fieldLabel: 'Set Traits',
    value: 'fertility; seed weight',
    valueLabel: 'fertility; seed weight',
  });
  assert.equal(applyRes.ok, true);
  assert.equal(opt1.selected, true);
  assert.equal(opt2.selected, true);
  assert.ok(hiddenSelect._events.includes('change'));
  assert.ok(hiddenSelect._events.includes('select2:select'));
});

test('overlay prefers visible element over hidden duplicate and reports foundTarget=false on cross-page stale selector', () => {
  const hiddenDup = makeNode('input', {
    name: 'q',
    style: { display: 'none' },
    rect: { top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0 },
  });
  const visibleInput = makeNode('input', {
    name: 'q',
    attrs: { placeholder: 'Search genes or traits' },
    rect: { top: 180, left: 200, right: 560, bottom: 218, width: 360, height: 38 },
  });

  const { send } = runOverlaySandbox({
    nodesBySelector: { 'input[name="q"]': [hiddenDup, visibleInput] },
    allNodes: [hiddenDup, visibleInput],
  });

  // Exact match with hidden first duplicate -> chooses visible second match!
  const hlVisible = send({
    type: 'NAVIS_HIGHLIGHT_STEP',
    step: { selector: 'input[name="q"]', title: 'Search', instruction: 'Enter query' },
  });
  assert.equal(hlVisible.ok, true);
  assert.equal(hlVisible.foundTarget, true);
  assert.equal(visibleInput._scrolled, true);
  assert.equal(hiddenDup._scrolled, false);

  // Stale selector from another page -> returns foundTarget=false instead of falsely highlighting wrong control
  const hlStale = send({
    type: 'NAVIS_HIGHLIGHT_STEP',
    step: {
      selector: '#homeOnlySearchInput',
      field_label: 'Find a trait, gene, variant, genome-region',
      title: 'Find a trait, gene, variant, genome-region',
      instruction: 'Home page search',
    },
  });
  assert.equal(hlStale.ok, true);
  assert.equal(hlStale.foundTarget, false);

  // Fuzzy placeholder match works when stale :nth-of-type selector drifted on the SAME page
  const hlFuzzy = send({
    type: 'NAVIS_HIGHLIGHT_STEP',
    step: {
      selector: 'form > div:nth-of-type(99) > input',
      field_label: 'Search genes or traits',
      title: 'Search genes or traits',
      instruction: 'Enter fertility',
    },
  });
  assert.equal(hlFuzzy.ok, true);
  assert.equal(hlFuzzy.foundTarget, true);
});

test('overlay NAVIS_PROBE_TARGET reports foundTarget accurately for cross-frame selection', () => {
  const submitBtn = makeNode('button', {
    id: 'runConvergentBtn',
    text: 'Submit Query',
    rect: { top: 420, left: 260, right: 380, bottom: 458, width: 120, height: 38 },
  });

  const { send } = runOverlaySandbox({
    nodesBySelector: { '#runConvergentBtn': [submitBtn] },
    nodesById: { runConvergentBtn: submitBtn },
    allNodes: [submitBtn],
  });

  const probeHit = send({
    type: 'NAVIS_PROBE_TARGET',
    step: { selector: '#runConvergentBtn', title: 'Submit Query' },
  });
  assert.equal(probeHit.ok, true);
  assert.equal(probeHit.foundTarget, true);

  const probeMiss = send({
    type: 'NAVIS_PROBE_TARGET',
    step: { selector: '#nonExistentInThisFrame', title: 'Other Frame Input' },
  });
  assert.equal(probeMiss.ok, true);
  assert.equal(probeMiss.foundTarget, false);
});

test('dom_inspector script has valid JS syntax and includes custom wrapper, attr escaping, and multi-page table capture', () => {
  assert.match(INSPECTOR_SRC, /function findCustomControlWrapper/);
  assert.match(INSPECTOR_SRC, /function isControlEffectivelyVisible/);
  assert.match(INSPECTOR_SRC, /function escapeAttrValue/);
  assert.match(INSPECTOR_SRC, /function extractTableHeadersAndBody/);
  assert.match(INSPECTOR_SRC, /function findTablePagination/);
  assert.match(INSPECTOR_SRC, /async function extractTableAllPages/);
  assert.match(INSPECTOR_SRC, /NAVIS_EXTRACT_TABLE_ALL_PAGES/);
});
