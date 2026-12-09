/**
 * 浏览器内验证器：把净化结果渲染到独立容器，读取真实计算样式与解析 URL，
 * 与审核引擎给出的 accepted 语义清单逐条比对。元素以 data-audit-id 对齐，
 * 仅允许空白与引号形式差异，其余任何取值语义偏差都计入 deviations。
 */
import type { AcceptedSemantic, AuditResult } from './sanitizer';

export interface SemanticDeviation {
  id: string;
  selector: string;
  nodeId: string;
  kind: string;
  prop?: string;
  declared: string;
  browserValue: string;
  auditValue: string;
}

export interface LiveSemantic {
  nodeId: string;
  kind: AcceptedSemantic['kind'];
  prop?: string;
  browserValue: string;
}

function normQuotes(value: string): string {
  return value.replace(/\s+/g, ' ').trim().replace(/["']/g, '"');
}

function sameSemantics(a: string, b: string): boolean {
  return normQuotes(a).toLowerCase() === normQuotes(b).toLowerCase();
}

/** 渲染净化 HTML 并采集每个元素在浏览器中的实际样式/链接取值。 */
export function collectLiveSemantics(
  doc: Document,
  container: HTMLElement,
  sanitizedHtml: string,
): LiveSemantic[] {
  container.innerHTML = sanitizedHtml;
  const result: LiveSemantic[] = [];
  const elements = Array.from(container.querySelectorAll('*'));

  for (const el of elements) {
    const nodeId = el.getAttribute('data-audit-id') ?? '';
    const computed = doc.defaultView!.getComputedStyle(el);
    const inlineEl = el as HTMLElement;

    if (el.hasAttribute('style')) {
      const inline = inlineEl.style;
      for (const prop of Array.from(inline) as string[]) {
        const lower = prop.toLowerCase();
        const useInline =
          lower === 'background-image' ||
          lower === 'line-height' ||
          lower === 'font-family' ||
          lower === 'text-align' ||
          lower === 'font-weight' ||
          lower === 'font-style' ||
          lower === 'text-decoration';
        const browserValue = useInline
          ? inline.getPropertyValue(prop).trim()
          : computed.getPropertyValue(lower).trim();
        result.push({
          nodeId,
          kind: lower === 'background-image' ? 'background-image' : 'style',
          prop: lower,
          browserValue,
        });
      }
    }

    if (el.hasAttribute('href')) {
      result.push({ nodeId, kind: 'href', browserValue: (el as HTMLAnchorElement).href });
    }
    if (el.hasAttribute('src')) {
      result.push({ nodeId, kind: 'src', browserValue: (el as HTMLImageElement).src });
    }
  }
  return result;
}

/** 颜色/长度等值的语义归一化：rgb 折叠空白、rem 换算为 px 后等价视为同值。 */
function canonicalize(value: string, prop?: string): string {
  let v = normQuotes(value).toLowerCase();
  if (prop === 'color' || prop === 'background-color' || prop === 'border-color' || prop === 'text-decoration-color') {
    v = v.replace(/,\s+/g, ', ');
  }
  if (prop === 'font-size' || prop === 'text-decoration-thickness') {
    const rem = v.match(/^([\d.]+)rem$/);
    if (rem) v = `${Math.round(parseFloat(rem[1]) * 16)}px`;
  }
  return v;
}

export function verifyAudit(
  doc: Document,
  container: HTMLElement,
  audit: AuditResult,
): SemanticDeviation[] {
  const live = collectLiveSemantics(doc, container, audit.sanitized);
  const deviations: SemanticDeviation[] = [];

  for (const accepted of audit.accepted) {
    const match = live.find(
      (item) =>
        item.nodeId === accepted.nodeId &&
        item.kind === accepted.kind &&
        (accepted.kind === 'style' || accepted.kind === 'background-image'
          ? item.prop === accepted.prop
          : true),
    );
    if (!match) {
      deviations.push({
        id: audit.id,
        selector: accepted.selector,
        nodeId: accepted.nodeId,
        kind: accepted.kind,
        prop: accepted.prop,
        declared: accepted.declared,
        browserValue: 'missing-after-render',
        auditValue: accepted.parsed,
      });
      continue;
    }

    if (accepted.kind === 'background-image') {
      if (!sameSemantics(accepted.parsed, match.browserValue)) {
        deviations.push({
          id: audit.id, selector: accepted.selector, nodeId: accepted.nodeId,
          kind: accepted.kind, prop: accepted.prop, declared: accepted.declared,
          browserValue: match.browserValue, auditValue: accepted.parsed,
        });
      }
      continue;
    }

    const expected =
      accepted.kind === 'style'
        ? canonicalize(accepted.parsed, accepted.prop)
        : normQuotes(accepted.parsed).toLowerCase();
    const actual =
      accepted.kind === 'style'
        ? canonicalize(match.browserValue, accepted.prop)
        : normQuotes(match.browserValue).toLowerCase();
    if (expected !== actual) {
      deviations.push({
        id: audit.id,
        selector: accepted.selector,
        nodeId: accepted.nodeId,
        kind: accepted.kind,
        prop: accepted.prop,
        declared: accepted.declared,
        browserValue: match.browserValue,
        auditValue: accepted.parsed,
      });
    }
  }
  return deviations;
}
