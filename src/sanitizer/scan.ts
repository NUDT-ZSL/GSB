import type { Finding, FindingCategory } from '../types';
import { FORBIDDEN_URI_SCHEMES, OUTBOUND_HOST_HINT, STYLE_FORBIDDEN } from './policy';

const decodeLayers = (raw: string): string[] => {
  const layers: string[] = [];
  let current = raw;
  for (let layer = 0; layer < 4; layer += 1) {
    let next: string;
    try {
      next = decodeURIComponent(current.replace(/&(#x?[0-9a-f]+|[a-z]+);/gi, (entity) => {
        const named: Record<string, string> = {
          colon: ':', slash: '/', backslash: '\\', lt: '<', gt: '>', amp: '&',
          quot: '"', apos: "'", equals: '=', tab: '\t', newline: '\n',
        };
        const name = entity.slice(1, -1).toLowerCase();
        if (named[name] !== undefined) return named[name];
        if (name[0] === '#') {
          const hex = name[1]?.toLowerCase() === 'x';
          const code = Number.parseInt(name.slice(hex ? 2 : 1), hex ? 16 : 10);
          if (Number.isFinite(code)) return String.fromCodePoint(code);
        }
        return entity;
      }));
    } catch {
      next = current;
    }
    if (next === current) break;
    layers.push(next);
    current = next;
  }
  return layers;
};

const pushFinding = (
  findings: Finding[],
  category: FindingCategory,
  offset: number,
  length: number,
  path: string,
  detail: string,
  evidence: string,
): void => {
  if (!findings.some((f) => f.category === category && f.offset === offset)) {
    findings.push({ category, severity: 'danger', offset, length, path, detail, evidence: evidence.slice(0, 120) });
  }
};

export function scanRawHtml(html: string): Finding[] {
  const findings: Finding[] = [];
  const report = (
    category: FindingCategory,
    needle: string,
    detail: string,
    from = 0,
  ): void => {
    const idx = html.toLowerCase().indexOf(needle.toLowerCase(), from);
    if (idx >= 0) {
      pushFinding(findings, category, idx, needle.length, `raw[${idx}]`, detail, html.slice(idx, idx + needle.length));
    }
  };

  for (const scheme of FORBIDDEN_URI_SCHEMES) report('dangerous-uri-scheme', scheme, `发现禁用协议 ${scheme}`);

  const attrEvent = /\bon[a-z]+\s*=/gi;
  let match: RegExpExecArray | null;
  while ((match = attrEvent.exec(html)) !== null) {
    pushFinding(findings, 'event-handler-attribute', match.index, match[0].length, `raw[${match.index}]`, '发现事件处理属性', match[0]);
  }

  const breakout = /\b(?:tabindex|autofocus|formaction|srcdoc)\s*=|["'][^"'>]*\s+(?:on[a-z]+|formaction|srcdoc|style)\s*=/gi;
  while ((match = breakout.exec(html)) !== null) {
    pushFinding(findings, 'attribute-breakout', match.index, match[0].length, `raw[${match.index}]`, '属性分隔/突破尝试', match[0]);
  }

  const layers = decodeLayers(html);
  layers.forEach((layer, depth) => {
    const lower = layer.toLowerCase();
    const markers: Array<[RegExp, FindingCategory, string]> = [
      [/<script[\s>]/g, 'script-element', '解码层中出现 script 元素'],
      [/\bon[a-z]+\s*=/g, 'event-handler-attribute', '解码层中出现事件处理属性'],
      [/javascript\s*:/g, 'javascript-uri', '解码层中出现 javascript: 协议'],
      [/<iframe[\s>]/g, 'script-element', '解码层中出现 iframe 元素'],
      [/url\s*\(|expression|@import/gi, 'encoded-payload', `第 ${depth + 1} 层解码出现可执行 CSS 载荷`],
    ];
    for (const [re, category, detail] of markers) {
      let m: RegExpExecArray | null;
      while ((m = re.exec(layer)) !== null) {
        pushFinding(findings, category, m.index, m[0].length, `decode-l${depth + 1}[${m.index}]`, detail, m[0]);
      }
    }
    if (lower.includes('script')) {
      const idx = lower.indexOf('script');
      pushFinding(findings, 'encoded-payload', idx, 6, `decode-l${depth + 1}[${idx}]`, `第 ${depth + 1} 层解码还原出 script 关键字`, layer.slice(idx, idx + 12));
    }
  });

  const outbound = new RegExp(OUTBOUND_HOST_HINT.source, 'gi');
  while ((match = outbound.exec(html)) !== null) {
    pushFinding(findings, 'external-resource', match.index, match[0].length, `raw[${match.index}]`, '片段内出现外部主机/协议引用', match[0]);
  }

  const styleBlocks = /style\s*=\s*("([^"]*)"|'([^']*)')/gi;
  while ((match = styleBlocks.exec(html)) !== null) {
    const body = match[2] ?? match[3] ?? '';
    if (STYLE_FORBIDDEN.test(body)) {
      pushFinding(findings, 'disallowed-style', match.index, match[0].length, `raw[${match.index}]`, '内联样式包含可执行或外联内容', match[0]);
    }
  }

  return findings;
}
