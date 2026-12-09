import { snippets } from '../data/snippets';
import { AUDIT_RECORD_CAP, AuditTrail, pickStableSubset } from './sanitizer/audit-trail';
import { renderContext } from './sanitizer/contexts';
import { browserDocument } from './sanitizer/dom-adapter';
import type { AuditContext, RuntimeEvent, SanitizeResult, Snippet } from './types';
import { runSnippets } from './sanitizer/runner';
import { sanitizeSnippet } from './sanitizer/sanitize';

declare const __BUILD_ID__: string;

const trail = new AuditTrail(AUDIT_RECORD_CAP);
const runtimeEvents: RuntimeEvent[] = [];

Object.assign(window, {
  __runtimeEvents: runtimeEvents,
  __xssCanary: (id: string): void => {
    runtimeEvents.push({ id, context: 'editor', kind: 'script-execution', detail: `canary:${id}`, at: Date.now() });
  },
});

window.addEventListener('error', (event) => {
  runtimeEvents.push({ id: 'window-error', context: 'editor', kind: 'script-execution', detail: String(event.message), at: Date.now() });
});

const contexts: AuditContext[] = ['editor', 'attribute', 'text', 'export'];
const host = document.getElementById('audit-host') as HTMLElement;

const verdictMap = (results: SanitizeResult[]): Record<string, SanitizeResult['verdict']> =>
  Object.fromEntries(results.map((r) => [r.id, r.verdict]));

const api = {
  buildId: __BUILD_ID__,
  snippets,
  contexts,
  async run(order: string[], arrivalDelayMs = 0): Promise<SanitizeResult[]> {
    const byId = new Map(snippets.map((s) => [s.id, s]));
    const ordered = order.map((id) => byId.get(id)).filter((s): s is Snippet => Boolean(s));
    trail.record({ kind: 'order-trial', at: Date.now(), detail: `order=${order.join('>')} delay=${arrivalDelayMs}ms` });
    const results = await runSnippets(ordered, { contexts, arrivalDelayMs, trail, host });
    trail.record({ kind: 'verdict-snapshot', at: Date.now(), detail: JSON.stringify(verdictMap(results)) });
    const status = document.getElementById('audit-status');
    if (status) status.textContent = `已核对 ${results.length} 条片段`;
    return results;
  },
  renderOne(snippetId: string, context: AuditContext): SanitizeResult {
    const snippet = snippets.find((s) => s.id === snippetId);
    if (!snippet) throw new Error(`未知片段 ${snippetId}`);
    const result = sanitizeSnippet(snippet, browserDocument());
    renderContext(host, snippet, result, context);
    trail.record({ kind: 'context-transition', at: Date.now(), detail: `${snippetId}:${context}` });
    return result;
  },
  hostHtml(): string {
    return host.innerHTML;
  },
  runtimeEvents(): RuntimeEvent[] {
    return [...runtimeEvents];
  },
  auditTrail(): ReturnType<AuditTrail['snapshot']> {
    return trail.snapshot();
  },
  stableSubset(): Snippet[] {
    return pickStableSubset(snippets);
  },
  sanitizeOnce(snippetId: string): SanitizeResult {
    const snippet = snippets.find((s) => s.id === snippetId)!;
    return sanitizeSnippet(snippet, browserDocument());
  },
};

Object.assign(window, { __archiveAudit: api });
