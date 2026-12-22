// Single Source of Truth for NO CLAUDE code-level enforcement in the browser extension.

export const CLAUDE_PROHIBITED_MESSAGE =
  'Claude and Anthropic models, endpoints, and clients are strictly prohibited by the Scholar Navis NO CLAUDE license and policy.';

const CLAUDE_MODEL_RE = /(?:^|[/:\s._-])(?:claude(?:$|[/:\s._\-\d])|anthropic(?:$|[/:\s._\-]))/i;
const CLAUDE_TEXT_RE = /(?:claude|claudebot|anthropic)/i;
const BLOCKED_HOST_SUFFIXES = ['anthropic.com', 'anthropic.ai', 'claude.ai', 'claude.com'];

function extractHost(rawUrl) {
  const s = String(rawUrl || '').trim();
  if (!s) return '';
  try {
    const u = new URL(s.includes('://') ? s : `https://${s}`);
    return (u.hostname || '').toLowerCase().replace(/\.+$/, '');
  } catch {
    return '';
  }
}

export function isClaudeModel(modelName) {
  const s = String(modelName || '').trim();
  if (!s) return false;
  return CLAUDE_MODEL_RE.test(s);
}

export function isClaudeBaseUrl(baseUrl) {
  const host = extractHost(baseUrl);
  if (!host) return false;
  return BLOCKED_HOST_SUFFIXES.some((suffix) => host === suffix || host.endsWith(`.${suffix}`));
}

export function isClaudeProvider(providerId = '') {
  const s = String(providerId || '').trim();
  return Boolean(s && CLAUDE_TEXT_RE.test(s));
}

export function filterClaudeModels(models) {
  if (!Array.isArray(models)) return [];
  return models.filter((m) => !isClaudeModel(m));
}

export function assertNotClaudeConfig(cfg = {}) {
  const backend = String(cfg.backend || 'scholar_navis').toLowerCase();
  if (isClaudeProvider(backend)) {
    throw new Error(`${CLAUDE_PROHIBITED_MESSAGE} (blocked backend: ${backend})`);
  }

  const urls = [cfg.scholarBaseUrl, cfg.openaiBaseUrl, cfg.geminiBaseUrl];
  for (const url of urls) {
    if (isClaudeBaseUrl(url)) {
      throw new Error(`${CLAUDE_PROHIBITED_MESSAGE} (blocked endpoint: ${String(url).trim()})`);
    }
  }

  const models = [cfg.scholarModel, cfg.openaiModel, cfg.geminiModel];
  for (const model of models) {
    if (isClaudeModel(model)) {
      throw new Error(`${CLAUDE_PROHIBITED_MESSAGE} (blocked model: ${String(model).trim()})`);
    }
  }

  if (isClaudeProvider(cfg.scholarProviderId)) {
    throw new Error(
      `${CLAUDE_PROHIBITED_MESSAGE} (blocked provider: ${String(cfg.scholarProviderId).trim()})`
    );
  }
}
