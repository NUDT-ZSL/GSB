const NAMED_ENTITIES: Record<string, string> = {
  amp: '&',
  lt: '<',
  gt: '>',
  quot: '"',
  apos: "'",
  nbsp: '\u00a0',
  colon: ':',
  sol: '/',
  bsol: '\\',
  lpar: '(',
  rpar: ')',
  period: '.',
  comma: ',',
  semi: ';',
  equals: '=',
  num: '#',
  percnt: '%',
  plus: '+',
  hyphen: '-',
  lowbar: '_',
  copy: '©',
  reg: '®',
  hellip: '…',
  mdash: '—',
  ndash: '–',
  rarr: '→',
  larr: '←',
  uarr: '↑',
  darr: '↓',
  middot: '·',
  laquo: '«',
  raquo: '»',
  ldquo: '“',
  rdquo: '”',
  lsquo: '‘',
  rsquo: '’',
};

const ENTITY_RE = /&(#x[0-9a-fA-F]{1,6}|#\d{1,7}|[a-zA-Z][a-zA-Z0-9]{1,31});/g;

export function decodeEntitiesOnce(input: string): string {
  return input.replace(ENTITY_RE, (whole, body: string) => {
    if (body[0] === '#') {
      const hex = body[1] === 'x' || body[1] === 'X';
      const value = Number.parseInt(hex ? body.slice(2) : body.slice(1), hex ? 16 : 10);
      if (!Number.isFinite(value) || value < 0 || value > 0x10ffff) return whole;
      try {
        return String.fromCodePoint(value);
      } catch {
        return whole;
      }
    }
    return NAMED_ENTITIES[body.toLowerCase()] ?? whole;
  });
}

export function decodeForScan(input: string, passes = 4): string {
  let view = input;
  for (let pass = 0; pass < passes; pass += 1) {
    const next = decodeEntitiesOnce(view)
      .replace(/\\u([0-9a-fA-F]{4})/g, (_, hex: string) => String.fromCodePoint(Number.parseInt(hex, 16)))
      .replace(/\\x([0-9a-fA-F]{2})/g, (_, hex: string) => String.fromCodePoint(Number.parseInt(hex, 16)))
      .replace(/%([0-9a-fA-F]{2})/g, (match, hex: string) => {
        try {
          return decodeURIComponent(match);
        } catch {
          return String.fromCodePoint(Number.parseInt(hex, 16));
        }
      });
    if (next === view) break;
    view = next;
  }
  return view;
}

export function hasEntityReference(input: string): boolean {
  ENTITY_RE.lastIndex = 0;
  return ENTITY_RE.test(input);
}

export function hasStackedEntityEncoding(input: string): boolean {
  return /&amp;(?:#x[0-9a-fA-F]+|#\d+|lt|gt|quot|apos|colon|sol|bsol|num|percnt)/i.test(input);
}

export function escapeText(input: string): string {
  return input
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

export function escapeAttr(input: string): string {
  return escapeText(input).replace(/"/g, '&quot;');
}

export function stableHash(input: string): string {
  let hash = 0x811c9dc5;
  for (let index = 0; index < input.length; index += 1) {
    hash ^= input.charCodeAt(index);
    hash = Math.imul(hash, 0x01000193);
  }
  return (hash >>> 0).toString(16).padStart(8, '0');
}

export function sourceSnippet(input: string, index: number, radius = 36): string {
  const start = Math.max(0, index - radius);
  const end = Math.min(input.length, index + radius);
  return input.slice(start, end).replace(/\s+/g, ' ').trim();
}

export function locate(input: string, index: number, field: string, token = ''): {
  start: number;
  end: number;
  line: number;
  column: number;
  field: string;
  token: string;
} {
  const safeIndex = Math.max(0, Math.min(index, input.length));
  let line = 1;
  let lineStart = 0;
  for (let cursor = 0; cursor < safeIndex; cursor += 1) {
    if (input.charCodeAt(cursor) === 10) {
      line += 1;
      lineStart = cursor + 1;
    }
  }
  return {
    start: safeIndex,
    end: Math.min(input.length, safeIndex + Math.max(1, token.length)),
    line,
    column: safeIndex - lineStart + 1,
    field,
    token,
  };
}
