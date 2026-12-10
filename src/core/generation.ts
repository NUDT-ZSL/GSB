import type { GenerationRef, GenerationSpec, GenerationSpecInput } from './types.js';
import { padIndex } from './hash-utils.js';

export function parseGenerationToken(value: unknown): number | undefined {
  if (typeof value === 'number' && Number.isInteger(value) && value >= 1) return value;
  if (typeof value !== 'string') return undefined;
  const text = value.trim();
  if (!text) return undefined;

  const chineseGeneration = text.match(/第\s*(\d{1,3})\s*代/);
  if (chineseGeneration) return Number(chineseGeneration[1]);

  const yearSuffix = text.match(/(?:19|20)\d{2}[.\-_](\d{1,2})(?:\D|$)/);
  if (yearSuffix) return Number(yearSuffix[1]);

  const prefixed = text.match(/(?:^|[^a-z0-9])(?:gen(?:eration)?|g|v|ver(?:sion)?|release)[_\s.-]*0*(\d{1,3})(?:\D|$)/i);
  if (prefixed) return Number(prefixed[1]);

  const numeric = text.match(/\b0*(\d{1,3})\b/);
  if (numeric) return Number(numeric[1]);
  return undefined;
}

export function parseGenerationMarker(value: unknown): number | undefined {
  if (typeof value === 'number' && Number.isInteger(value) && value >= 1) return value;
  if (typeof value !== 'string') return undefined;
  const text = value.trim();
  if (!text) return undefined;

  const chineseGeneration = text.match(/第\s*(\d{1,3})\s*代/);
  if (chineseGeneration) return Number(chineseGeneration[1]);

  const yearSuffix = text.match(/(?:19|20)\d{2}[.\-_](\d{1,2})(?:\D|$)/);
  if (yearSuffix) return Number(yearSuffix[1]);

  const marked = text.match(/(?:^|[^a-z0-9])(?:gen(?:eration)?|g|v|ver(?:sion)?|release)[_\s.-]*0*(\d{1,3})(?=[^0-9]|$)/i);
  if (marked) return Number(marked[1]);

  return undefined;
}

export function specFromRef(ref: GenerationRef, position: number): GenerationSpec {
  if (typeof ref === 'object' && ref !== null) {
    const input = ref as GenerationSpecInput;
    const numericVersion = typeof input.version === 'number' ? input.version : parseGenerationToken(input.version);
    const index = input.index
      ?? numericVersion
      ?? parseGenerationToken(input.id ?? input.label ?? input.name)
      ?? position + 1;
    const id = typeof input.id === 'string' && input.id.trim() ? input.id.trim() : `gen-${padIndex(index)}`;
    const label = typeof input.label === 'string' && input.label.trim()
      ? input.label.trim()
      : typeof input.name === 'string' && input.name.trim()
        ? input.name.trim()
        : `第 ${index} 代`;
    return { index, id, label };
  }
  const index = parseGenerationToken(ref) ?? position + 1;
  const id = typeof ref === 'string' && /^[a-z0-9._-]+$/i.test(ref) && !/^\d+$/.test(ref)
    ? ref
    : `gen-${padIndex(index)}`;
  const label = typeof ref === 'string' ? ref : `第 ${index} 代`;
  return { index, id, label };
}

export function normalizeGenerations(raw: GenerationRef[] | undefined, fallbackCount?: number): GenerationSpec[] {
  const specs = (raw ?? []).map((ref, position) => specFromRef(ref, position));
  const maxFromSpecs = specs.reduce((max, spec) => Math.max(max, spec.index), 0);
  const count = Math.max(fallbackCount ?? 0, maxFromSpecs, specs.length);
  const byIndex = new Map<number, GenerationSpec>();

  for (const spec of specs) {
    const existing = byIndex.get(spec.index);
    if (!existing) {
      byIndex.set(spec.index, spec);
    } else {
      byIndex.set(spec.index, {
        index: spec.index,
        id: existing.id === `gen-${padIndex(spec.index)}` ? spec.id : existing.id,
        label: existing.label === `第 ${spec.index} 代` ? spec.label : existing.label,
      });
    }
  }

  for (let index = 1; index <= count; index += 1) {
    if (!byIndex.has(index)) {
      byIndex.set(index, { index, id: `gen-${padIndex(index)}`, label: `第 ${index} 代` });
    }
  }

  return [...byIndex.values()].sort((a, b) => a.index - b.index);
}

export function resolveGenerationRef(ref: GenerationRef | undefined, generations: GenerationSpec[]): GenerationSpec | undefined {
  if (ref === undefined || ref === null || ref === '') return undefined;
  if (typeof ref === 'object' && ref !== null) {
    const input = ref as GenerationSpecInput;
    const byIndex = input.index ?? (typeof input.version === 'number' ? input.version : parseGenerationToken(input.version));
    if (typeof byIndex === 'number') {
      const found = generations.find((generation) => generation.index === byIndex);
      if (found) return found;
    }
    for (const value of [input.id, input.label, input.name, typeof input.version === 'string' ? input.version : undefined]) {
      if (typeof value === 'string') {
        const normalized = value.trim().toLowerCase();
        const found = generations.find((generation) => generation.id.toLowerCase() === normalized || generation.label.toLowerCase() === normalized);
        if (found) return found;
        const index = parseGenerationToken(value);
        const byToken = index === undefined ? undefined : generations.find((generation) => generation.index === index);
        if (byToken) return byToken;
      }
    }
  }

  const tokenIndex = parseGenerationToken(ref);
  if (typeof tokenIndex === 'number') {
    const found = generations.find((generation) => generation.index === tokenIndex);
    if (found) return found;
  }
  if (typeof ref === 'string') {
    const normalized = ref.trim().toLowerCase();
    return generations.find((generation) => generation.id.toLowerCase() === normalized || generation.label.toLowerCase() === normalized);
  }
  return undefined;
}

export function generationDirectory(generation: GenerationSpec): string {
  return `gen-${padIndex(generation.index)}`;
}
