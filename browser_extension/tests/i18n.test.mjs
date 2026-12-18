import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

import {
  SUPPORTED_LANG_PREFS,
  TRANSLATIONS,
  formatFriendlyError,
  nextLanguagePref,
  normalizeLanguagePref,
  resolveLanguage,
  t,
} from '../shared/i18n.js';

test('TRANSLATIONS.zh and TRANSLATIONS.en have identical key sets', () => {
  const zhKeys = Object.keys(TRANSLATIONS.zh).sort();
  const enKeys = Object.keys(TRANSLATIONS.en).sort();
  assert.deepEqual(zhKeys, enKeys);
  assert.ok(zhKeys.length > 50);
});

test('language preference resolution, cycling, and variable interpolation work properly', () => {
  assert.deepEqual(SUPPORTED_LANG_PREFS, ['auto', 'zh', 'en']);
  assert.equal(normalizeLanguagePref('EN'), 'en');
  assert.equal(normalizeLanguagePref('unknown'), 'auto');

  assert.equal(resolveLanguage('zh', 'en-US'), 'zh');
  assert.equal(resolveLanguage('en', 'zh-CN'), 'en');
  assert.equal(resolveLanguage('auto', 'zh-CN'), 'zh');
  assert.equal(resolveLanguage('auto', 'en-GB'), 'en');

  assert.equal(nextLanguagePref('auto'), 'zh');
  assert.equal(nextLanguagePref('zh'), 'en');
  assert.equal(nextLanguagePref('en'), 'auto');

  assert.equal(t('zh', 'guide_step_badge', { cur: 2, total: 5 }), '步骤 2 / 5');
  assert.equal(t('en', 'guide_step_badge', { cur: 2, total: 5 }), 'Step 2 / 5');
});

test('formatFriendlyError turns raw fetch/network/auth/timeout/tab errors into actionable guidance', () => {
  // 1. Scholar Navis disconnected (Failed to fetch / Stream disconnected)
  const zhConn = formatFriendlyError('Failed to fetch', {
    lang: 'zh',
    backend: 'scholar_navis',
    baseUrl: 'http://127.0.0.1:48600/',
  });
  assert.equal(zhConn.isConnectionError, true);
  assert.equal(zhConn.isAuthError, false);
  assert.match(zhConn.text, /未连接到 Scholar Navis/);
  assert.match(zhConn.text, /127\.0\.0\.1:48600/);
  assert.doesNotMatch(zhConn.text, /Failed to fetch/i);

  const enConn = formatFriendlyError(new TypeError('Stream disconnected'), {
    lang: 'en',
    backend: 'scholar_navis',
    baseUrl: 'http://127.0.0.1:48600',
  });
  assert.equal(enConn.isConnectionError, true);
  assert.match(enConn.text, /Cannot connect to Scholar Navis/);

  // 2. Remote OpenAI / Gemini unreachable
  const remoteConn = formatFriendlyError('ERR_CONNECTION_REFUSED', {
    lang: 'zh',
    backend: 'openai',
    baseUrl: 'https://api.example.com/v1',
  });
  assert.equal(remoteConn.isConnectionError, true);
  assert.match(remoteConn.text, /无法连接到 AI 服务端点/);

  // 3. Auth 401/403
  const authErr = formatFriendlyError('Scholar Navis 连接失败 (401): Invalid or missing API Key', {
    lang: 'zh',
    backend: 'scholar_navis',
  });
  assert.equal(authErr.isAuthError, true);
  assert.match(authErr.text, /鉴权失败/);

  // 4. Timeout & restricted browser tab
  const timeoutErr = formatFriendlyError('Request timed out after 30s', { lang: 'en' });
  assert.match(timeoutErr.text, /timed out/i);

  const tabErr = formatFriendlyError('Cannot access a chrome:// URL', { lang: 'zh' });
  assert.match(tabErr.text, /浏览器内置页或受限页面/);

  // 5. Already-friendly error passes through untouched
  const customErr = formatFriendlyError('当前页面没有选中的文本', { lang: 'zh' });
  assert.equal(customErr.isConnectionError, false);
  assert.equal(customErr.text, '当前页面没有选中的文本');
});

test('all msg() calls in sidepanel.js and data-i18n* attributes in sidepanel.html exist in zh & en', () => {
  const js = fs.readFileSync(path.join(__dirname, '../sidepanel/sidepanel.js'), 'utf8');
  const html = fs.readFileSync(path.join(__dirname, '../sidepanel/sidepanel.html'), 'utf8');
  const missing = [];
  for (const m of js.matchAll(/\bmsg\(\s*["']([a-zA-Z0-9_]+)["']/g)) {
    const key = m[1];
    if (!(key in TRANSLATIONS.zh) || !(key in TRANSLATIONS.en)) missing.push(`js:${key}`);
  }
  for (const m of html.matchAll(/data-i18n(?:-[a-z]+)?=["']([a-zA-Z0-9_]+)["']/g)) {
    const key = m[1];
    if (!(key in TRANSLATIONS.zh) || !(key in TRANSLATIONS.en)) missing.push(`html:${key}`);
  }
  assert.deepEqual(missing, []);
});
