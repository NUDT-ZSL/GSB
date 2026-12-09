/**
 * DOM 净化与准入引擎：在真实浏览器页面内运行，直接使用浏览器自身的
 * DOMParser / CSSOM / 元素解析能力，确保裁定依据就是浏览器解析语义。
 */
import {
  ALLOWED_STYLE_PROPS,
  ALLOWED_TAGS,
  classifyUrl,
  containsForbiddenKeyword,
  detectHiddenScheme,
  SITE_ORIGIN,
  type CssValueType,
  type ResolvedUrl,
  type UrlVerdict,
} from './policy';

export type FindingKind =
  | 'tag-removed'
  | 'attr-removed'
  | 'style-prop-removed'
  | 'unsafe-style-value'
  | 'unsafe-link'
  | 'unsafe-resource';

export interface Finding {
  kind: FindingKind;
  /** 片段内可定位的元素路径（标签 + 序号），便于审核员复核。 */
  selector: string;
  /** 元素稳定标识，审核端与渲染验证端共用。 */
  nodeId: string;
  /** 声明侧原始取值（净化前）。 */
  declared: string;
  /** 浏览器解析后的取值语义（绝对 URL / 解析后 CSS 值）。 */
  parsed: string;
  reason: string;
  offendingLayer?: number;
}

export interface AuditResult {
  id: string;
  verdict: 'pass' | 'reject';
  sanitized: string;
  findings: Finding[];
  /** 通过片段保留下来的样式/链接语义清单，供逐属性一致性比对。 */
  accepted: AcceptedSemantic[];
}

export interface AcceptedSemantic {
  selector: string;
  nodeId: string;
  kind: 'style' | 'href' | 'src' | 'background-image';
  prop?: string;
  declared: string;
  parsed: string;
}

/** 危险标签：连同其内容整体剔除（不允许保留脚本文本/外部样式块）。 */
const DANGEROUS_TAGS = new Set(['script', 'style', 'iframe', 'object', 'embed', 'link', 'meta']);

function createResolver(): (u: string) => ResolvedUrl {
  // DOMParser 文档无浏览上下文，显式以站内 origin 为基址，与真实页面同源解析一致。
  return (u: string) => {
    const parsed = new URL(u, SITE_ORIGIN);
    return { href: parsed.href, protocol: parsed.protocol, host: parsed.host };
  };
}

const URL_VALUE_RE = /url\(\s*(['"]?)(.*?)\1\s*\)/i;

function extractUrlTokens(value: string): string[] {
  const tokens: string[] = [];
  const re = /url\(\s*(['"]?)([\s\S]*?)\1\s*\)/gi;
  let match: RegExpExecArray | null;
  while ((match = re.exec(value)) !== null) {
    tokens.push(match[2]);
  }
  return tokens;
}

function selectorPath(el: Element): string {
  const parts: string[] = [];
  let node: Element | null = el;
  while (node && node.nodeType === 1 && node.parentElement) {
    const tag = node.tagName.toLowerCase();
    const sameTag = Array.from(node.parentElement.children).filter(
      (sibling) => sibling.tagName === node!.tagName,
    );
    const index = sameTag.indexOf(node) + 1;
    parts.unshift(sameTag.length > 1 ? `${tag}:nth-of-type(${index})` : tag);
    node = node.parentElement;
  }
  return parts.join(' > ');
}

/** 给片段内每个元素分配稳定标识，供净化端与渲染端对齐。 */
function assignNodeIds(root: Element): void {
  const elements = Array.from(root.querySelectorAll('*'));
  elements.forEach((el, index) => {
    el.setAttribute('data-audit-id', `n${index}`);
  });
}

/**
 * 通过临时元素验证 CSS 取值是否被浏览器接受，并取回解析后的规范值。
 * 返回 null 表示浏览器丢弃了该声明（非法取值）。
 */
function resolveCssValue(
  doc: Document,
  prop: string,
  value: string,
): { parsed: string } | null {
  const probe = doc.createElement('div');
  probe.style.setProperty(prop, value);
  const parsed = probe.style.getPropertyValue(prop);
  if (!parsed || parsed.trim() === '') return null;
  return { parsed: parsed.trim() };
}

export function auditFragment(id: string, html: string): AuditResult {
  const parser = new DOMParser();
  const doc = parser.parseFromString(
    `<!DOCTYPE html><html><body><div id="root">${html}</div></body></html>`,
    'text/html',
  );
  const resolver = createResolver();
  const findings: Finding[] = [];
  const accepted: AcceptedSemantic[] = [];
  const root = doc.getElementById('root')!;
  assignNodeIds(root);

  const allElements = Array.from(root.querySelectorAll('*'));
  for (const el of allElements) {
    const selector = selectorPath(el);
    const nodeId = el.getAttribute('data-audit-id') ?? selector;
    const tag = el.tagName.toLowerCase();

    if (!ALLOWED_TAGS.has(tag)) {
      if (DANGEROUS_TAGS.has(tag)) {
        findings.push({
          kind: 'tag-removed',
          selector,
        nodeId,
          declared: `<${tag}>`,
          parsed: 'removed-with-content',
          reason: 'dangerous-tag',
        });
        el.parentNode?.removeChild(el);
      } else {
        findings.push({
          kind: 'tag-removed',
          selector,
          nodeId,
          declared: `<${tag}>`,
          parsed: 'unwrapped',
          reason: 'tag-not-allowlisted',
        });
        // 保留文本内容，仅剥除非白名单标签本身。
        const parent = el.parentNode;
        if (parent) {
          while (el.firstChild) parent.insertBefore(el.firstChild, el);
          parent.removeChild(el);
        }
      }
      continue;
    }

    // ---- 属性准入：仅保留白名单属性，事件处理属性一律剔除 ----
    const keptAttrs = new Set(['style', 'href', 'src', 'alt', 'title', 'class', 'data-audit-id']);
    for (const attr of Array.from(el.attributes)) {
      const name = attr.name.toLowerCase();
      if (keptAttrs.has(name)) continue;
      findings.push({
        kind: 'attr-removed',
        selector,
        nodeId,
        declared: `${attr.name}="${attr.value}"`,
        parsed: 'removed',
        reason: name.startsWith('on') ? 'event-handler-attribute' : 'attribute-not-allowlisted',
      });
      el.removeAttribute(attr.name);
    }

    // ---- 链接与资源 URL 准入 ----
    for (const urlAttr of ['href', 'src'] as const) {
      if (!el.hasAttribute(urlAttr)) continue;
      const raw = el.getAttribute(urlAttr) ?? '';
      let verdict: UrlVerdict;
      try {
        verdict = classifyUrl(raw, resolver);
      } catch {
        verdict = {
          ok: false,
          resolved: '',
          offendingLayer: 0,
          offendingValue: raw,
          reason: 'forbidden-protocol',
        };
      }
      if (!verdict.ok) {
        findings.push({
          kind: urlAttr === 'href' ? 'unsafe-link' : 'unsafe-resource',
          selector,
          nodeId,
          declared: raw,
          parsed: verdict.resolved,
          reason: verdict.reason,
          offendingLayer: verdict.offendingLayer,
        });
        el.removeAttribute(urlAttr);
      } else {
        accepted.push({
          selector,
          nodeId,
          kind: urlAttr,
          declared: raw,
          parsed: verdict.resolved,
        });
      }
    }

    // ---- 内联样式准入 ----
    if (el.hasAttribute('style')) {
      const rawStyle = el.getAttribute('style') ?? '';

      // 原始声明级扫描：CSSOM 会静默丢弃 expression(...) 等非法声明、
      // 控制字符也可能在词法阶段破坏危险协议，必须在解析前逐条留证。
      const rawDeclarations = rawStyle
        .split(';')
        .map((part) => part.trim())
        .filter(Boolean);
      const blockedRawDeclarations: string[] = [];
      for (const declaration of rawDeclarations) {
        const separator = declaration.indexOf(':');
        const rawValue = separator >= 0 ? declaration.slice(separator + 1) : '';
        const keyword = containsForbiddenKeyword(rawValue);
        const hiddenProtocol = detectHiddenScheme(rawValue);
        if (keyword || hiddenProtocol) {
          blockedRawDeclarations.push(declaration);
          findings.push({
            kind: 'unsafe-style-value',
            selector,
            nodeId,
            declared: declaration,
            parsed: keyword
              ? `forbidden-keyword:${keyword}`
              : `hidden-scheme:${hiddenProtocol}:`,
            reason: 'executable-style-keyword',
          });
        }
      }

      // 从原始样式串直接提取 url(...) token：不能依赖 CSSOM，因为控制字符
      // 插入的危险协议会在词法阶段被替换为 U+FFFD 而掩盖真实声明值。
      const rawUrlRe = /url\(\s*(['"]?)([\s\S]*?)\1\s*\)/gi;
      let rawUrlMatch: RegExpExecArray | null;
      while ((rawUrlMatch = rawUrlRe.exec(rawStyle)) !== null) {
        const token = rawUrlMatch[2];
        const hiddenScheme = detectHiddenScheme(token);
        if (hiddenScheme) {
          blockedRawDeclarations.push(`url(${token})`);
          findings.push({
            kind: 'unsafe-resource',
            selector,
            nodeId,
            declared: `url(${token})`,
            parsed: `hidden-scheme:${hiddenScheme}:`,
            reason: 'nested-forbidden-protocol',
          });
          continue;
        }
        let urlVerdict: UrlVerdict;
        try {
          urlVerdict = classifyUrl(token, resolver);
        } catch {
          urlVerdict = {
            ok: false, resolved: '', offendingLayer: 0,
            offendingValue: token, reason: 'forbidden-protocol',
          };
        }
        if (!urlVerdict.ok) {
          blockedRawDeclarations.push(`url(${token})`);
          findings.push({
            kind: 'unsafe-resource',
            selector,
            nodeId,
            declared: `url(${token})`,
            parsed: urlVerdict.resolved,
            reason: urlVerdict.reason,
            offendingLayer: urlVerdict.offendingLayer,
          });
        }
      }

      const probe = doc.createElement('div');
      probe.setAttribute('style', rawStyle);
      const declared = probe.style;
      el.removeAttribute('style');
      const safeDeclarations: string[] = [];
      if (blockedRawDeclarations.length > 0) {
        // 含可执行取值的 style 属性整体拒绝，不再保留同属性内其他声明。
        continue;
      }

      // text-decoration 简写会被 CSSOM 展开为多个子属性，仅当声明显式包含
      // 子属性时才逐条准入；简写场景只保留简写，避免把浏览器派生值当作声明。
      const declaredProps = Array.from(declared).filter(
        (prop) =>
          !(
            declared.textDecoration &&
            [
              'text-decoration-line',
              'text-decoration-style',
              'text-decoration-color',
              'text-decoration-thickness',
            ].includes(prop.toLowerCase())
          ),
      );

      for (const prop of declaredProps) {
        const lowerProp = prop.toLowerCase();
        const rawValue = declared.getPropertyValue(prop).trim();
        const valueType = ALLOWED_STYLE_PROPS[lowerProp] as CssValueType | undefined;

        if (!valueType) {
          findings.push({
            kind: 'style-prop-removed',
            selector,
            nodeId,
            declared: `${lowerProp}: ${rawValue}`,
            parsed: 'removed',
            reason: 'style-property-not-allowlisted',
          });
          continue;
        }

        const forbidden = containsForbiddenKeyword(rawValue);
        if (forbidden) {
          findings.push({
            kind: 'unsafe-style-value',
            selector,
            nodeId,
            declared: `${lowerProp}: ${rawValue}`,
            parsed: `forbidden-keyword:${forbidden}`,
            reason: 'executable-style-keyword',
          });
          continue;
        }

        if (valueType === 'imageUrl') {
          const tokens = extractUrlTokens(rawValue);
          if (tokens.length === 0 || !URL_VALUE_RE.test(rawValue)) {
            findings.push({
              kind: 'unsafe-style-value',
              selector,
                nodeId,
              declared: `${lowerProp}: ${rawValue}`,
              parsed: 'no-url-token',
              reason: 'background-image-requires-url',
            });
            continue;
          }
          let imageSafe = true;
          for (const token of tokens) {
            let urlVerdict: UrlVerdict;
            try {
              urlVerdict = classifyUrl(token, resolver);
            } catch {
              urlVerdict = {
                ok: false,
                resolved: '',
                offendingLayer: 0,
                offendingValue: token,
                reason: 'forbidden-protocol',
              };
            }
            if (!urlVerdict.ok) {
              imageSafe = false;
              findings.push({
                kind: 'unsafe-resource',
                selector,
                nodeId,
                declared: `${lowerProp}: ${rawValue}`,
                parsed: urlVerdict.resolved,
                reason: urlVerdict.reason,
                offendingLayer: urlVerdict.offendingLayer,
              });
              break;
            }
          }
          if (!imageSafe) continue;
          const canonical = tokens
            .map((token) => `url("${classifyUrl(token, resolver).resolved}")`)
            .join(', ');
          safeDeclarations.push(`${lowerProp}: ${canonical}`);
          accepted.push({
            selector,
            nodeId,
            kind: 'background-image',
            prop: lowerProp,
            declared: rawValue,
            parsed: canonical,
          });
          continue;
        }

        // 非 background-image 属性若携带 url(...)，按可执行/外部资源风险拒绝。
        if (/url\s*\(/i.test(rawValue)) {
          findings.push({
            kind: 'unsafe-style-value',
            selector,
            nodeId,
            declared: `${lowerProp}: ${rawValue}`,
            parsed: 'url-in-non-image-property',
            reason: 'url-token-not-allowed-for-property',
          });
          continue;
        }

        const resolved = resolveCssValue(doc, lowerProp, rawValue);
        if (!resolved) {
          findings.push({
            kind: 'unsafe-style-value',
            selector,
            nodeId,
            declared: `${lowerProp}: ${rawValue}`,
            parsed: 'dropped-by-css-parser',
            reason: 'browser-rejected-css-value',
          });
          continue;
        }
        safeDeclarations.push(`${lowerProp}: ${resolved.parsed}`);
        accepted.push({
          selector,
          nodeId,
          kind: 'style',
          prop: lowerProp,
          declared: rawValue,
          parsed: resolved.parsed,
        });
      }

      if (safeDeclarations.length > 0) {
        el.setAttribute('style', safeDeclarations.join('; '));
      }
    }
  }

  const sanitized = root.innerHTML;
  return {
    id,
    verdict: findings.length === 0 ? 'pass' : 'reject',
    sanitized,
    findings,
    accepted,
  };
}

/** 供构建产物挂载到 window，Playwright 与会话内脚本共用同一引擎。 */
export function mountAuditApi(target: Window & { __audit?: unknown }): void {
  target.__audit = { auditFragment, classifyUrl };
}
