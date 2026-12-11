import test from 'node:test';
import assert from 'node:assert/strict';

import {
  SUPPORTED_LANG_PREFS,
  TRANSLATIONS,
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
