export interface UnwrapResult {
  value: string;
  rounds: number;
}

const ENTITY_MAP: Record<string, string> = {
  amp: '&',
  lt: '<',
  gt: '>',
  quot: '"',
  apos: "'",
  nbsp: '\u00a0',
  copy: '©',
  reg: '®',
  hellip: '…',
  mdash: '—',
  ndash: '–',
};

export function decodeHtmlEntities(input: string): string {
  return input
    .replace(/&#x([0-9a-fA-F]+);?/g, (match, hex: string) => {
      try {
        return String.fromCodePoint(Number.parseInt(hex, 16));
      } catch {
        return match;
      }
    })
    .replace(/&#(\d+);?/g, (match, dec: string) => {
      try {
        return String.fromCodePoint(Number.parseInt(dec, 10));
      } catch {
        return match;
      }
    })
    .replace(/&([a-zA-Z]+);?/g, (match, name: string) => {
      const mapped = ENTITY_MAP[name.toLowerCase()];
      return mapped === undefined ? match : mapped;
    });
}

export function unwrapEncoding(raw: string, maxRounds = 12): UnwrapResult {
  let current = raw;
  let rounds = 0;
  for (let round = 0; round < maxRounds; round += 1) {
    let next = decodeHtmlEntities(current);
    try {
      const decoded = decodeURIComponent(next);
      if (decoded !== next) next = decoded;
    } catch {
      // A malformed percent escape means this layer is already canonical enough.
    }
    if (next === current) break;
    current = next;
    rounds += 1;
  }
  return { value: current.trim(), rounds };
}

export function collapseWhitespace(input: string): string {
  return input.replace(/\s+/g, ' ').trim();
}

export function normalizeLineEndings(input: string): string {
  return input.replace(/\r\n?/g, '\n');
}

export function stableHash(input: string): string {
  let hash = 0x811c9dc5;
  for (let index = 0; index < input.length; index += 1) {
    hash ^= input.charCodeAt(index);
    hash = Math.imul(hash, 0x01000193);
  }
  return (hash >>> 0).toString(16).padStart(8, '0');
}
