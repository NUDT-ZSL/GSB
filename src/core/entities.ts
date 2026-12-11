export interface DecodedText {
  value: string;
  rawStart: number[];
  rawEnd: number[];
  layers: number;
  residual: boolean;
}

const NAMED_ENTITIES: Record<string, string> = {
  amp: '&',
  lt: '<',
  gt: '>',
  quot: '"',
  apos: "'",
  nbsp: '\u00a0',
  copy: '\u00a9',
  reg: '\u00ae',
  trade: '\u2122',
  hellip: '\u2026',
  mdash: '\u2014',
  ndash: '\u2013',
  lsquo: '\u2018',
  rsquo: '\u2019',
  ldquo: '\u201c',
  rdquo: '\u201d',
  laquo: '\u00ab',
  raquo: '\u00bb',
  middot: '\u00b7',
  bull: '\u2022',
  deg: '\u00b0',
  plusmn: '\u00b1',
  times: '\u00d7',
  divide: '\u00f7',
  frac12: '\u00bd',
  frac14: '\u00bc',
  frac34: '\u00be',
  sup1: '\u00b9',
  sup2: '\u00b2',
  sup3: '\u00b3',
  micro: '\u00b5',
  para: '\u00b6',
  sect: '\u00a7',
  euro: '\u20ac',
  pound: '\u00a3',
  yen: '\u00a5',
  cent: '\u00a2',
  larr: '\u2190',
  uarr: '\u2191',
  rarr: '\u2192',
  darr: '\u2193',
  harr: '\u2194',
  prime: '\u2032',
  Prime: '\u2033',
  permil: '\u2030',
  infin: '\u221e',
  ne: '\u2260',
  le: '\u2264',
  ge: '\u2265',
  minus: '\u2212',
  shy: '\u00ad',
  ensp: '\u2002',
  emsp: '\u2003',
  thinsp: '\u2009',
  zwnj: '\u200c',
  zwj: '\u200d',
  colon: ':',
  semi: ';',
  sol: '/',
  bsol: '\\',
  num: '#',
  percnt: '%',
  quest: '?',
  commat: '@',
  period: '.',
  plus: '+',
  equals: '=',
  lpar: '(',
  rpar: ')',
  tab: '\t',
  newline: '\n',
};

const ENTITY_PATTERN = /&(#x[0-9a-fA-F]+|#\d+|[A-Za-z][A-Za-z0-9]+);/g;

function decodeEntityToken(token: string): string | null {
  const body = token.slice(1, -1);
  if (body.startsWith('#x') || body.startsWith('#X')) {
    const value = Number.parseInt(body.slice(2), 16);
    return safeCodePoint(value);
  }
  if (body.startsWith('#')) {
    const value = Number.parseInt(body.slice(1), 10);
    return safeCodePoint(value);
  }
  return NAMED_ENTITIES[body] ?? NAMED_ENTITIES[body.toLowerCase()] ?? null;
}

function safeCodePoint(value: number): string {
  if (!Number.isFinite(value) || value < 0 || value > 0x10ffff) return '\ufffd';
  if (value === 0 || (value >= 0xd800 && value <= 0xdfff)) return '\ufffd';
  try {
    return String.fromCodePoint(value);
  } catch {
    return '\ufffd';
  }
}

export function decodeEntitiesDeep(raw: string, maxLayers = 12): DecodedText {
  let current = raw;
  let starts = Array.from({ length: raw.length }, (_, index) => index);
  let ends = Array.from({ length: raw.length }, (_, index) => index + 1);
  let layers = 0;

  for (let layer = 0; layer < maxLayers; layer += 1) {
    ENTITY_PATTERN.lastIndex = 0;
    let changed = false;
    let cursor = 0;
    let match: RegExpExecArray | null;
    const nextParts: string[] = [];
    const nextStarts: number[] = [];
    const nextEnds: number[] = [];

    while ((match = ENTITY_PATTERN.exec(current)) !== null) {
      const decoded = decodeEntityToken(match[0]);
      if (decoded === null || decoded === match[0]) continue;
      changed = true;
      const matchStart = match.index;
      const matchEnd = matchStart + match[0].length;
      if (matchStart > cursor) {
        const keep = current.slice(cursor, matchStart);
        nextParts.push(keep);
        for (let index = cursor; index < matchStart; index += 1) {
          nextStarts.push(starts[index]);
          nextEnds.push(ends[index]);
        }
      }
      nextParts.push(decoded);
      const rawStart = starts[matchStart];
      const rawEnd = ends[matchEnd - 1];
      for (let index = 0; index < decoded.length; index += 1) {
        nextStarts.push(rawStart);
        nextEnds.push(rawEnd);
      }
      cursor = matchEnd;
    }

    if (!changed) break;
    if (cursor < current.length) {
      const keep = current.slice(cursor);
      nextParts.push(keep);
      for (let index = cursor; index < current.length; index += 1) {
        nextStarts.push(starts[index]);
        nextEnds.push(ends[index]);
      }
    }
    current = nextParts.join('');
    starts = nextStarts;
    ends = nextEnds;
    layers += 1;
  }

  ENTITY_PATTERN.lastIndex = 0;
  const residual = layers >= maxLayers && ENTITY_PATTERN.test(current);
  ENTITY_PATTERN.lastIndex = 0;
  return { value: current, rawStart: starts, rawEnd: ends, layers, residual };
}

export function decodeEntities(value: string): string {
  return decodeEntitiesDeep(value).value;
}

export function rawRangeForSpan(decoded: DecodedText, start: number, end: number): { start: number; end: number } {
  if (decoded.value.length === 0) return { start: 0, end: 0 };
  const safeStart = Math.max(0, Math.min(start, decoded.value.length - 1));
  const safeEnd = Math.max(safeStart + 1, Math.min(end, decoded.value.length));
  return {
    start: decoded.rawStart[safeStart] ?? 0,
    end: decoded.rawEnd[safeEnd - 1] ?? decoded.value.length,
  };
}
