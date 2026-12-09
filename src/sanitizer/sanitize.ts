import type { DomDocument, DomNode } from './dom-adapter';
import { COMMENT_NODE, ELEMENT_NODE, PROCESSING_INSTRUCTION_NODE, TEXT_NODE, browserDocument } from './dom-adapter';
import { ALLOWED_ATTRS, ALLOWED_TAGS, DROP_TAGS, URI_ATTRS } from './policy';
import { scanRawHtml } from './scan';
import type { Finding, FindingCategory, SanitizeResult, Snippet } from '../types';
import { checkUrl, sanitizeStyle } from './url';

const pathOf = (node: DomNode): string => {
  const chain: string[] = [];
  let current: DomNode | null = node;
  while (current && current.nodeType === ELEMENT_NODE) {
    const parent: DomNode | null = current.parentNode;
    if (parent) {
      const sameTag = Array.from(parent.childNodes).filter((sib) => sib.nodeName === current!.nodeName);
      const idx = sameTag.indexOf(current) + 1;
      chain.unshift(`${current.nodeName.toLowerCase()}[${idx}]`);
    }
    current = parent;
  }
  return chain.join(' > ') || 'root';
};

const addFinding = (
  findings: Finding[],
  category: FindingCategory,
  severity: Finding['severity'],
  node: DomNode,
  detail: string,
  evidence: string,
): void => {
  findings.push({
    category,
    severity,
    offset: -1,
    length: evidence.length,
    path: pathOf(node),
    detail,
    evidence: evidence.slice(0, 120),
  });
};

const unwrap = (node: DomNode): void => {
  const parent = node.parentNode;
  if (!parent || !parent.removeChild || !parent.insertBefore) return;
  for (const child of [...node.childNodes]) {
    parent.insertBefore(child, node);
  }
  parent.removeChild(node);
};

const removeNode = (node: DomNode): void => {
  const parent = node.parentNode;
  if (parent?.removeChild) parent.removeChild(node);
};

const collectText = (node: DomNode): string =>
  (node.nodeType === TEXT_NODE ? node.textContent : Array.from(node.childNodes).map(collectText).join('')) ?? '';

const collectTags = (node: DomNode, out: string[]): void => {
  for (const child of Array.from(node.childNodes)) {
    if (child.nodeType === ELEMENT_NODE) {
      out.push(child.nodeName.toLowerCase());
      collectTags(child, out);
    }
  }
};

export function sanitizeSnippet(snippet: Snippet, doc: DomDocument = browserDocument()): SanitizeResult {
  const started = performance.now();
  const findings: Finding[] = scanRawHtml(snippet.html);
  const root = doc.parse(snippet.html);

  const walk = (node: DomNode): void => {
    for (const child of [...node.childNodes]) {
      if (child.nodeType === COMMENT_NODE) {
        addFinding(findings, 'html-comment', 'danger', child, 'HTML 注释被移除', child.textContent);
        removeNode(child);
        continue;
      }
      if (child.nodeType === PROCESSING_INSTRUCTION_NODE) {
        addFinding(findings, 'processing-instruction', 'danger', child, '处理指令被移除', child.nodeName);
        removeNode(child);
        continue;
      }
      if (child.nodeType !== ELEMENT_NODE) {
        walk(child);
        continue;
      }

      const tag = child.nodeName.toLowerCase();
      if (DROP_TAGS.has(tag)) {
        addFinding(findings, 'script-element', 'danger', child, `危险元素 <${tag}> 被整体移除`, `<${tag}>`);
        removeNode(child);
        continue;
      }
      if (!ALLOWED_TAGS.has(tag)) {
        addFinding(findings, 'disallowed-element', 'stripped', child, `非白名单元素 <${tag}> 被拆解保留其子内容`, `<${tag}>`);
        walk(child);
        unwrap(child);
        continue;
      }

      if (child.attributes && child.removeAttribute && child.setAttribute) {
        for (const attr of [...child.attributes]) {
          const name = attr.name.toLowerCase();
          if (name.startsWith('on')) {
            addFinding(findings, 'event-handler-attribute', 'danger', child, `事件属性 ${name} 被移除`, `${name}="${attr.value.slice(0, 60)}"`);
            child.removeAttribute(attr.name);
            continue;
          }
          if (name === 'style') {
            const { css, dropped } = sanitizeStyle(attr.value);
            if (dropped.length > 0) {
              addFinding(findings, 'disallowed-style', 'stripped', child, `样式属性被剔除: ${dropped.join(', ')}`, attr.value.slice(0, 80));
            }
            if (css) child.setAttribute('style', css);
            else child.removeAttribute('style');
            continue;
          }
          if (URI_ATTRS.has(name)) {
            if (name === 'src') {
              addFinding(findings, 'external-resource', 'danger', child, '资源类属性 src 一律移除以杜绝外联', `${name}="${attr.value.slice(0, 80)}"`);
              child.removeAttribute(attr.name);
              continue;
            }
            const verdict = checkUrl(attr.value);
            if (!verdict.ok || verdict.value === null) {
              addFinding(
                findings,
                name === 'href' && /javascript/i.test(attr.value) ? 'javascript-uri' : 'dangerous-uri-scheme',
                'danger',
                child,
                `${name} 未通过 URL 策略: ${verdict.ok ? '空值' : verdict.reason}`,
                `${name}="${attr.value.slice(0, 80)}"`,
              );
              child.removeAttribute(attr.name);
              continue;
            }
            child.setAttribute(attr.name, verdict.value);
            continue;
          }
          if (!ALLOWED_ATTRS.has(name)) {
            addFinding(findings, 'disallowed-attribute', 'stripped', child, `非白名单属性 ${name} 被移除`, `${name}="${attr.value.slice(0, 60)}"`);
            child.removeAttribute(attr.name);
          }
        }
      }
      walk(child);
    }
  };

  walk(root);
  const safeHtml = doc.serialize(root);
  const retainedTags: string[] = [];
  collectTags(root, retainedTags);
  const retainedText = collectText(root);
  const hasDanger = findings.some((f) => f.severity === 'danger');

  return {
    id: snippet.id,
    verdict: hasDanger ? 'reject' : 'admit',
    safeHtml,
    findings,
    retainedTags,
    retainedText,
    durationMs: performance.now() - started,
  };
}
