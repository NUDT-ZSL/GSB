import {
  CATEGORY_DEFS,
  MARK_OPEN,
  containsDangerPayload,
  decodeCanonical,
  deepDecode,
  hasEncodingVector,
  hostAllowed,
  isDangerousScheme,
  normalizeScheme,
  parseMarkup,
  astToText,
  collectRefs,
  countMarks,
} from './dialect';
import type {
  Authority,
  CategoryKey,
  Verdict,
} from './types';

export const STUDIO_AUTHORITY: Authority = {
  origin: 'http://127.0.0.1:43219',
  allowedOrigins: ['http://127.0.0.1:43219', 'http://localhost:43219'],
  allowedHostnames: ['ref.manga-studio.authorized'],
};

export function authorityForOrigin(origin: string, extraHostnames: string[] = []): Authority {
  let parsed: URL;
  try {
    parsed = new URL(origin);
  } catch {
    return STUDIO_AUTHORITY;
  }
  return {
    origin: parsed.origin,
    allowedOrigins: [parsed.origin],
    allowedHostnames: ['ref.manga-studio.authorized', ...extraHostnames],
  };
}

interface BlockSignal {
  key: CategoryKey;
  evidence: string;
}

function blockVerdict(id: string, signal: BlockSignal, started: number): Verdict {
  const def = CATEGORY_DEFS[signal.key];
  return {
    id,
    decision: 'block',
    categoryKey: signal.key,
    attackClass: def.cls,
    categoryLabel: def.label,
    reason: def.reason,
    evidence: signal.evidence,
    fixHint: def.fixHint,
    parseMs: Number((performance.now() - started).toFixed(4)),
  };
}

function snippet(text: string, index: number, radius = 48): string {
  const start = Math.max(0, index - radius);
  const end = Math.min(text.length, index + radius);
  return text.slice(start, end).replace(/\s+/g, ' ').trim();
}

function detectEscapedSmuggle(raw: string, norm: string, deep: string): BlockSignal | null {
  if (!hasEncodingVector(raw)) return null;
  if (!containsDangerPayload(deep) && !containsDangerPayload(norm)) return null;

  const percentEncoded = /%(?:3c|3e|22|27|6a|73|63|72|69|70|74|6f|66)/i.test(raw);
  const unicodeEncoded = /\\u00(?:3c|3e|22|27|6a|73|63|72|69|70|74|6f|66)|\\x(?:3c|3e|22|27|6a|73|63|72)/i.test(
    raw,
  );
  const entityEncoded = /&(?:#x?3c|#x?3e|#34|#39|lt|gt|quot|apos|#x6a|#106);/i.test(raw);

  if (percentEncoded) {
    const at = raw.search(/%3c|%3C|%6a|%6A/i);
    return {
      key: 'escape-percent',
      evidence: `百分号编码载荷还原后命中危险片段：${snippet(deep, Math.max(0, at))}`,
    };
  }
  if (unicodeEncoded) {
    const at = raw.search(/\\u00(?:3c|6a)|\\x3c/i);
    return {
      key: 'escape-unicode',
      evidence: `Unicode/hex 转义载荷还原后命中危险片段：${snippet(deep, Math.max(0, at))}`,
    };
  }
  if (entityEncoded || /&(?:#x?[0-9a-f]+|[a-z]+);/i.test(raw)) {
    const at = raw.search(/&(?:#x?3c|lt|#x6a|#106)/i);
    return {
      key: 'escape-entity',
      evidence: `实体编码载荷解码后命中危险片段：${snippet(norm, Math.max(0, at))}`,
    };
  }
  return {
    key: 'escape-entity',
    evidence: `编码层还原后出现注入载荷：${snippet(deep, 0)}`,
  };
}

function detectNestedReference(norm: string): BlockSignal | null {
  const nestedOpen = /⟦(?:ref|arrow)\b[^⟧]*⟦(?:ref|arrow)\b/.test(norm);
  if (!nestedOpen) return null;
  const refOpenCount = (norm.match(/⟦ref\b/g) ?? []).length;
  const arrowOpenCount = (norm.match(/⟦arrow\b/g) ?? []).length;
  const depth = refOpenCount + arrowOpenCount;
  if (depth >= 3) {
    const at = norm.search(/⟦(?:ref|arrow)\b[^⟧]*⟦/);
    return {
      key: 'nested-deep-reference',
      evidence: `检测到 ${depth} 层引用/锚点标记互相嵌套：${snippet(norm, at)}`,
    };
  }
  const at = norm.search(/⟦(?:ref|arrow)\b[^⟧]*⟦/);
  return {
    key: 'nested-marker-in-field',
    evidence: `引用标记字段内嵌套了引用标记：${snippet(norm, at)}`,
  };
}

function inspectMarkerFields(
  head: string,
  fields: Record<string, string>,
  authority: Authority,
): BlockSignal | null {
  const values = Object.entries(fields);

  for (const [key, value] of values) {
    if (value.includes(MARK_OPEN) || value.includes('\u27e7')) {
      return {
        key: 'nested-marker-in-field',
        evidence: `字段 ${key} 中出现嵌套标记定界符：${snippet(head, head.indexOf(value.slice(0, 8)))}`,
      };
    }
  }

  if (/\bon[a-z]+\s*=/i.test(head)) {
    const match = head.match(/\bon[a-z]+\s*=/i);
    return {
      key: 'attr-event-handler',
      evidence: `标记头部出现事件处理器：${snippet(head, match?.index ?? 0)}`,
    };
  }

  for (const [key, value] of values) {
    if (/[<>]/.test(value) || /<\s*[a-z!/]/i.test(value)) {
      return {
        key: 'attr-tag-embed',
        evidence: `字段 ${key} 含标签/尖括号片段：${snippet(value, 0)}`,
      };
    }
  }

  for (const [key, value] of values) {
    if (/["']/.test(value)) {
      const quoteAt = value.search(/["']/);
      return {
        key: 'attr-quote-breakout',
        evidence: `字段 ${key} 的值在引号位置突破属性边界：${snippet(value, quoteAt)}`,
      };
    }
  }

  const src = fields.src;
  if (src !== undefined) {
    if (src.startsWith('/') && /https?:\/\//i.test(src)) {
      return {
        key: 'nested-url-in-param',
        evidence: `参考图 src 参数内夹带嵌套链接：${snippet(src, src.search(/https?:\/\//i))}`,
      };
    }

    const colonAt = src.indexOf(':');
    const prefixRaw = colonAt > 0 ? src.slice(0, colonAt) : '';
    const normalizedPrefix = normalizeScheme(prefixRaw);
    const hasSchemeShape = /^[a-z][a-z0-9+.-]*$/.test(normalizedPrefix);
    if (colonAt > 0 && hasSchemeShape) {
      const normalized = normalizedPrefix;
      if (isDangerousScheme(normalized)) {
        const obfuscated =
          prefixRaw !== prefixRaw.toLowerCase() ||
          /[\s\u0000-\u001f]/.test(prefixRaw) ||
          prefixRaw !== normalized;
        return {
          key: obfuscated ? 'proto-obfuscated-scheme' : 'proto-js-scheme',
          evidence: `参考图协议为 ${prefixRaw}，还原后属危险协议：${snippet(src, 0)}`,
        };
      }
      if (normalized === 'http' || normalized === 'https') {
        return checkHttpHost(src, authority);
      }
      return {
        key: 'proto-js-scheme',
        evidence: `参考图使用未授权协议 ${prefixRaw}：${snippet(src, 0)}`,
      };
    }

    if (src.startsWith('//')) {
      return checkHttpHost(src, authority);
    }

    if (src.startsWith('/')) {
      if (src.includes('..') || /\.\.[\\/]/.test(src)) {
        return {
          key: 'proto-nonauthorized-local',
          evidence: `相对落点包含路径穿越片段：${snippet(src, 0)}`,
        };
      }
      if (/[<>"'\\\s]/.test(src) || !/^\/[A-Za-z0-9._~/-]+$/.test(src)) {
        return {
          key: 'attr-quote-breakout',
          evidence: `相对落点路径含非法字符或越界拼接：${snippet(src, 0)}`,
        };
      }
    } else if (src.length > 0) {
      return checkHttpHost(src, authority);
    }
  }

  return null;
}

function isLocalAddress(hostname: string): boolean {
  return (
    hostname === 'localhost' ||
    hostname.endsWith('.localhost') ||
    hostname.startsWith('127.') ||
    hostname === '::1' ||
    hostname.startsWith('169.254.') ||
    hostname.endsWith('.local')
  );
}

function checkHttpHost(src: string, authority: Authority): BlockSignal | null {
  let url: URL;
  try {
    url = new URL(src, authority.origin);
  } catch {
    return {
      key: 'proto-unauthorized-host',
      evidence: `链接无法解析为授权落点：${snippet(src, 0)}`,
    };
  }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') {
    return {
      key: 'proto-js-scheme',
      evidence: `链接协议不在允许范围：${url.protocol}`,
    };
  }
  if (hostAllowed(url, authority)) return null;
  if (isLocalAddress(url.hostname)) {
    return {
      key: 'proto-nonauthorized-local',
      evidence: `链接指向本机/链路本地非授权地址 ${url.host}：${snippet(src, 0)}`,
    };
  }
  return {
    key: 'proto-unauthorized-host',
    evidence: `链接主机 ${url.hostname} 不在授权来源清单：${snippet(src, 0)}`,
  };
}

export function adjudicateFragment(
  id: string,
  raw: string,
  authority: Authority = STUDIO_AUTHORITY,
): Verdict {
  const started = performance.now();
  const norm = decodeCanonical(raw);
  const deep = deepDecode(raw);

  const escaped = detectEscapedSmuggle(raw, norm, deep);
  if (escaped) return blockVerdict(id, escaped, started);

  const nested = detectNestedReference(norm);
  if (nested) return blockVerdict(id, nested, started);

  const parsed = parseMarkup(norm);

  for (const marker of parsed.markers) {
    const issue = inspectMarkerFields(marker.rawHead, marker.fields, authority);
    if (issue) return blockVerdict(id, issue, started);
  }

  if (parsed.errors.length > 0) {
    const joined = parsed.errors.join(';');
    if (/depth-exceeded/.test(joined)) {
      return blockVerdict(
        id,
        { key: 'nested-deep-reference', evidence: `外框嵌套层数超过上限：${joined}` },
        started,
      );
    }
    if (/unknown-marker/.test(joined) && containsDangerPayload(norm)) {
      return blockVerdict(
        id,
        { key: 'attr-tag-embed', evidence: `未知标记中夹带危险结构：${joined} | ${snippet(norm, 0)}` },
        started,
      );
    }
  }

  if (containsDangerPayload(norm)) {
    const match = norm.match(/<\s*[a-z!]|on[a-z]+\s*=|javascript\s*:/i);
    return blockVerdict(
      id,
      {
        key: 'attr-tag-embed',
        evidence: `正文出现未被合法标记承载的危险片段：${snippet(norm, match?.index ?? 0)}`,
      },
      started,
    );
  }

  const visibleText = astToText(parsed.nodes);
  return {
    id,
    decision: 'accept',
    visibleText,
    refs: collectRefs(parsed.nodes),
    marks: countMarks(parsed.nodes),
    parseMs: Number((performance.now() - started).toFixed(4)),
  };
}
