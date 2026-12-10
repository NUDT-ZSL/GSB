import { createHash } from 'node:crypto';

export function sha256Hex(data: Buffer | string): string {
  return createHash('sha256').update(data).digest('hex');
}

export function shortDigest(digest: string, length = 12): string {
  return digest.replace(/[^a-f0-9]/gi, '').slice(0, length).toLowerCase();
}

export function canonicalJson(value: unknown): string {
  return JSON.stringify(sortCanonical(value), null, 2);
}

function sortCanonical(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(sortCanonical);
  if (value !== null && typeof value === 'object') {
    return Object.keys(value as Record<string, unknown>)
      .sort()
      .reduce<Record<string, unknown>>((acc, key) => {
        acc[key] = sortCanonical((value as Record<string, unknown>)[key]);
        return acc;
      }, {});
  }
  return value;
}

export function slugify(input: string, maxLength = 80): string {
  const slug = input
    .normalize('NFKD')
    .toLowerCase()
    .replace(/[*_]+/g, '-')
    .replace(/[^a-z0-9\u4e00-\u9fff]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, maxLength)
    .replace(/-+$/g, '');
  return slug || 'resource';
}

export function padIndex(index: number, width = 2): string {
  return String(index).padStart(width, '0');
}

export function sanitizeDigest(value: unknown): string | undefined {
  if (typeof value !== 'string' && typeof value !== 'number') return undefined;
  const text = String(value).trim().toLowerCase().replace(/^sha256:/, '');
  return text || undefined;
}
