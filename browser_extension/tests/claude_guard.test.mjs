import test from 'node:test';
import assert from 'node:assert/strict';

import {
  assertNotClaudeConfig,
  filterClaudeModels,
  isClaudeBaseUrl,
  isClaudeModel,
} from '../shared/claude_guard.js';
import {
  requestChatCompletion,
  requestChatCompletionStream,
  testBackendConnection,
} from '../shared/llm_client.js';

test('claude_guard detects Claude/Anthropic models and endpoints without false-positiving MiniMax', () => {
  assert.equal(isClaudeModel('claude-3-5-sonnet-20241022'), true);
  assert.equal(isClaudeModel('anthropic/claude-opus-4'), true);
  assert.equal(isClaudeModel('gpt-4o-mini'), false);
  assert.equal(isClaudeModel('MiniMax-M2.5'), false);

  assert.equal(isClaudeBaseUrl('https://api.anthropic.com/v1'), true);
  assert.equal(isClaudeBaseUrl('https://claude.ai'), true);
  assert.equal(isClaudeBaseUrl('https://api.minimaxi.com/anthropic'), false);
  assert.equal(isClaudeBaseUrl('https://api.openai.com/v1'), false);

  assert.deepEqual(
    filterClaudeModels(['gpt-4o', 'claude-3-7-sonnet', 'deepseek-chat', 'anthropic/claude-haiku']),
    ['gpt-4o', 'deepseek-chat']
  );

  assert.throws(() => assertNotClaudeConfig({ backend: 'openai', openaiModel: 'claude-opus-4' }), /NO CLAUDE/);
  assert.throws(
    () => assertNotClaudeConfig({ backend: 'openai', openaiBaseUrl: 'https://api.anthropic.com/v1' }),
    /NO CLAUDE/
  );
  assert.doesNotThrow(() =>
    assertNotClaudeConfig({ backend: 'openai', openaiBaseUrl: 'https://api.openai.com/v1', openaiModel: 'gpt-4o' })
  );
});

test('llm_client blocks Claude models and Anthropic endpoints before any network fetch', async () => {
  let fetched = false;
  const failFetch = async () => {
    fetched = true;
    throw new Error('fetch should not be called');
  };

  await assert.rejects(
    () =>
      requestChatCompletion(
        { backend: 'openai', openaiBaseUrl: 'https://openrouter.ai/api/v1', openaiModel: 'anthropic/claude-3.5-sonnet' },
        [{ role: 'user', content: 'hi' }],
        {},
        failFetch
      ),
    /NO CLAUDE/
  );

  await assert.rejects(
    () =>
      requestChatCompletionStream(
        { backend: 'openai', openaiBaseUrl: 'https://api.anthropic.com/v1', openaiModel: 'gpt-4o' },
        [{ role: 'user', content: 'hi' }],
        {},
        () => {},
        failFetch
      ),
    /NO CLAUDE/
  );

  await assert.rejects(
    () =>
      testBackendConnection(
        { backend: 'openai', openaiBaseUrl: 'https://api.anthropic.com/v1', openaiModel: 'claude-3-5-sonnet' },
        failFetch
      ),
    /NO CLAUDE/
  );

  assert.equal(fetched, false);
});
