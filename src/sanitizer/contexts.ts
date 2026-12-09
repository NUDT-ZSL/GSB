import type { AuditContext, SanitizeResult, Snippet } from '../types';
import { browserDocument } from './dom-adapter';
import { sanitizeSnippet } from './sanitize';

const escapeAttr = (value: string): string => value.replace(/&/g, '&amp;').replace(/"/g, '&quot;');
const escapeText = (value: string): string => new Text(value).textContent ?? '';

export interface RenderedContext {
  context: AuditContext;
  container: HTMLElement;
}

export function renderContext(
  host: HTMLElement,
  snippet: Snippet,
  result: SanitizeResult,
  context: AuditContext,
): void {
  host.replaceChildren();
  if (context === 'editor') {
    host.innerHTML = result.safeHtml;
  } else if (context === 'attribute') {
    const anchor = document.createElement('a');
    anchor.setAttribute('title', escapeAttr(result.safeHtml));
    anchor.setAttribute('data-raw', escapeAttr(snippet.html));
    anchor.textContent = '属性上下文探针';
    host.append(anchor);
  } else if (context === 'text') {
    const pre = document.createElement('pre');
    pre.textContent = escapeText(result.safeHtml);
    host.append(pre);
  } else {
    const exported = new XMLSerializer().serializeToString(
      new DOMParser().parseFromString(`<section>${result.safeHtml}</section>`, 'text/html'),
    );
    const reparsed = new DOMParser().parseFromString(exported, 'text/html');
    const section = reparsed.querySelector('section');
    if (section) host.append(document.importNode(section, true));
  }
}

export const runAllContexts = (snippet: Snippet): SanitizeResult => {
  const result = sanitizeSnippet(snippet, browserDocument());
  const host = document.createElement('div');
  document.body.append(host);
  (['editor', 'attribute', 'text', 'export'] as AuditContext[]).forEach((context) => {
    renderContext(host, snippet, result, context);
  });
  host.remove();
  return result;
};
