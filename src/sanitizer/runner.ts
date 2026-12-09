import type { AuditContext, RuntimeEvent, SanitizeResult, Snippet } from '../types';
import { AuditTrail } from './audit-trail';
import { renderContext } from './contexts';
import { browserDocument } from './dom-adapter';
import { sanitizeSnippet } from './sanitize';

export interface RunOptions {
  contexts?: AuditContext[];
  arrivalDelayMs?: number;
  trail?: AuditTrail;
  host?: HTMLElement;
}

const sleep = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));

export async function runSnippets(
  ordered: Snippet[],
  options: RunOptions = {},
): Promise<SanitizeResult[]> {
  const contexts = options.contexts ?? ['editor', 'attribute', 'text', 'export'];
  const host = options.host ?? document.createElement('div');
  if (!host.isConnected) document.body.append(host);
  const results: SanitizeResult[] = [];

  for (const snippet of ordered) {
    if (options.arrivalDelayMs) await sleep(options.arrivalDelayMs);
    const result = sanitizeSnippet(snippet, browserDocument());
    for (const context of contexts) {
      renderContext(host, snippet, result, context);
      options.trail?.record({
        kind: 'context-transition',
        at: Date.now(),
        detail: `${snippet.id}:${context}:${result.verdict}`,
      });
      await sleep(0);
    }
    results.push(result);
  }
  host.replaceChildren();
  return results;
}

export const collectRuntimeEvents = (): RuntimeEvent[] =>
  (window as unknown as { __runtimeEvents?: RuntimeEvent[] }).__runtimeEvents ?? [];
