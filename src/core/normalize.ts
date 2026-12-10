import { resolveGenerationRef, normalizeGenerations, parseGenerationToken } from './generation.js';
import { sanitizeDigest, slugify } from './hash-utils.js';
import type {
  CodepointRange,
  DependencyRef,
  GenerationSpec,
  NormalizedDependency,
  NormalizedResource,
  ResourceKind,
  ResourceInput,
  ResourceManifest,
} from './types.js';

export interface NormalizedManifest {
  manifest: ResourceManifest;
  manifestId: string;
  generations: GenerationSpec[];
  targetGeneration: GenerationSpec;
  resources: NormalizedResource[];
}

const KIND_ALIASES: Record<string, ResourceKind> = {
  'glyph-volume': 'glyph-volume',
  glyph_volume: 'glyph-volume',
  glyphvolume: 'glyph-volume',
  glyph: 'glyph-volume',
  glyphs: 'glyph-volume',
  字形卷: 'glyph-volume',
  字形卷资源: 'glyph-volume',
  字形资源: 'glyph-volume',
  'weight-file': 'weight-file',
  weight_file: 'weight-file',
  weightfile: 'weight-file',
  weight: 'weight-file',
  weights: 'weight-file',
  字重文件: 'weight-file',
  字重: 'weight-file',
  字重资源: 'weight-file',
  'coverage-list': 'coverage-list',
  coverage_list: 'coverage-list',
  coveragelist: 'coverage-list',
  coverage: 'coverage-list',
  codepoint: 'coverage-list',
  codepoints: 'coverage-list',
  'codepoint-coverage': 'coverage-list',
  'code-point-coverage': 'coverage-list',
  '码点覆盖清单': 'coverage-list',
  '码点覆盖': 'coverage-list',
  '覆盖清单': 'coverage-list',
  'coverage-fragment': 'coverage-list',
  'demo-page': 'demo-page',
  demo_page: 'demo-page',
  demopage: 'demo-page',
  page: 'demo-page',
  demo: 'demo-page',
  演示页: 'demo-page',
  网页演示页: 'demo-page',
};

export function normalizeKind(value: unknown): ResourceKind {
  if (typeof value !== 'string') return 'other';
  const normalized = value.trim().toLowerCase().replace(/\s+/g, '-');
  return KIND_ALIASES[normalized] ?? KIND_ALIASES[value.trim()] ?? 'other';
}

function firstString(...values: unknown[]): string | undefined {
  for (const value of values) {
    if (typeof value === 'string' && value.trim()) return value.trim();
  }
  return undefined;
}

function parseCodepoint(value: unknown): number | undefined {
  if (typeof value === 'number' && Number.isInteger(value) && value >= 0 && value <= 0x10ffff) return value;
  if (typeof value !== 'string') return undefined;
  const text = value.trim();
  if (!text) return undefined;
  if (/^U\+[0-9a-f]+$/i.test(text) || /^0x[0-9a-f]+$/i.test(text)) {
    const parsed = Number.parseInt(text.replace(/^U\+/i, '').replace(/^0x/i, ''), 16);
    return Number.isFinite(parsed) ? parsed : undefined;
  }
  if (/^\d+$/.test(text)) return Number(text);
  if (text.length === 1) return text.codePointAt(0);
  const parsed = Number.parseInt(text, 16);
  return Number.isFinite(parsed) && parsed >= 0 && parsed <= 0x10ffff ? parsed : undefined;
}

function parseRange(value: unknown): CodepointRange | undefined {
  if (Array.isArray(value) && value.length >= 2) {
    const start = parseCodepoint(value[0]);
    const end = parseCodepoint(value[1]);
    if (start !== undefined && end !== undefined) {
      return { start: Math.min(start, end), end: Math.max(start, end), count: Math.abs(end - start) + 1 };
    }
  }
  if (typeof value === 'object' && value !== null) {
    const record = value as Record<string, unknown>;
    const start = parseCodepoint(record.start ?? record.from ?? record.min ?? record.begin);
    const end = parseCodepoint(record.end ?? record.to ?? record.max ?? record.finish);
    if (start !== undefined && end !== undefined) {
      return {
        start: Math.min(start, end),
        end: Math.max(start, end),
        count: typeof record.count === 'number' ? record.count : Math.abs(end - start) + 1,
        block: typeof record.block === 'string' ? record.block : undefined,
      };
    }
  }
  if (typeof value === 'string') {
    const match = value.match(/(?:U\+|0x)?([0-9a-f]+)\s*(?:-|–|—|to)\s*(?:U\+|0x)?([0-9a-f]+)/i);
    if (match) {
      const start = Number.parseInt(match[1], 16);
      const end = Number.parseInt(match[2], 16);
      if (Number.isFinite(start) && Number.isFinite(end)) {
        return { start: Math.min(start, end), end: Math.max(start, end), count: Math.abs(end - start) + 1 };
      }
    }
  }
  return undefined;
}

function normalizeDependency(ref: DependencyRef): NormalizedDependency {
  if (typeof ref === 'string') {
    return { raw: { id: ref }, id: ref, complete: true, optional: false };
  }
  const record = ref as unknown as Record<string, unknown>;
  const id = firstString(ref.id, record.resourceId, record.targetId) ?? '';
  const claimedGeneration = resolveGenerationRef(
    ref.generation ?? (ref.generationIndex !== undefined ? ref.generationIndex : undefined),
    [],
  );
  return {
    raw: ref,
    id,
    claimedGenerationIndex: ref.generationIndex ?? parseGenerationToken(ref.generation) ?? claimedGeneration?.index,
    lineageId: firstString(ref.lineageId),
    complete: Boolean(id),
    optional: Boolean(ref.optional),
    reason: firstString(ref.reason),
  };
}

function inferLineage(resource: ResourceInput, kind: ResourceKind): string {
  const explicit = firstString(
    resource.lineageId,
    resource.familyId,
    resource.seriesId,
    resource.groupId,
    (resource.metadata?.lineageId as string | undefined),
    (resource.metadata?.familyId as string | undefined),
  );
  if (explicit) return slugify(explicit, 100);
  const base = slugify(resource.id, 100).replace(/-(?:gen|generation|g|v|ver|version)?-?\d{1,2}$/i, '');
  return `${kind}:${base}`;
}

export function normalizeManifest(input: ResourceManifest, fallbackManifestId?: string): NormalizedManifest {
  if (!input || typeof input !== 'object') throw new Error('资源清单必须是 JSON 对象');
  const resourcesInput = Array.isArray(input.resources) ? input.resources : [];
  const scannedGenerationRefs: Array<unknown> = resourcesInput.flatMap((resource) => [
    resource?.generation,
    resource?.generationIndex,
    resource?.generationId,
  ]);
  const scannedMax = scannedGenerationRefs.reduce<number>((max, ref) => {
    const index = parseGenerationToken(ref);
    return typeof index === 'number' ? Math.max(max, index) : max;
  }, 0);

  const generations = normalizeGenerations(input.generations, Math.max(input.generationCount ?? 0, scannedMax));
  const targetGeneration = resolveGenerationRef(input.targetGeneration, generations) ?? generations[generations.length - 1];
  const manifestId = firstString(input.manifestId, input.name) ?? fallbackManifestId ?? 'unnamed-manifest';

  const resources: NormalizedResource[] = resourcesInput.map((resource, position) => {
    if (!resource || typeof resource !== 'object') {
      throw new Error(`第 ${position + 1} 个资源不是对象`);
    }
    const id = firstString(resource.id, resource.resourceId) ?? `resource-${position + 1}`;
    const typeLabel = firstString(resource.type, resource.kind, resource.category, resource.resourceType) ?? 'resource';
    const kind = normalizeKind(typeLabel);
    const claimedRef = resource.generation
      ?? (resource.generationIndex !== undefined ? resource.generationIndex : resource.generationId)
      ?? resource.version;
    const claimedGeneration = resolveGenerationRef(claimedRef, generations);
    const codepoints = (resource.codepoints ?? [])
      .map(parseCodepoint)
      .filter((value): value is number => value !== undefined)
      .filter((value, index, all) => all.indexOf(value) === index)
      .sort((a, b) => a - b);
    const ranges = (resource.ranges ?? [])
      .map(parseRange)
      .filter((value): value is CodepointRange => value !== undefined);
    const dependencies = (resource.dependencies ?? []).map(normalizeDependency);
    const declaredDigest = sanitizeDigest(
      resource.digest ?? resource.contentDigest ?? resource.contentHash ?? resource.sha256 ?? resource.hash ?? resource.checksum,
    );
    const weightValue = typeof resource.weight === 'number'
      ? resource.weight
      : typeof resource.weight === 'string'
        ? Number.parseFloat(resource.weight.replace(/[^0-9.]/g, ''))
        : undefined;

    return {
      input: resource,
      id,
      kind,
      typeLabel,
      title: firstString(resource.title, resource.name) ?? id,
      claimedGenerationIndex: claimedGeneration?.index ?? (typeof claimedRef === 'number' ? claimedRef : parseGenerationToken(claimedRef)),
      declaredDigest,
      declaredBytes: typeof resource.bytes === 'number' ? resource.bytes : typeof resource.size === 'number' ? resource.size : undefined,
      sourcePath: firstString(resource.path, resource.sourcePath, resource.file, resource.artifactPath),
      url: firstString(resource.url),
      lineageId: inferLineage(resource, kind),
      weight: Number.isFinite(weightValue) ? weightValue : undefined,
      codepoints,
      ranges,
      dependencies,
      dependencyComplete: typeof resource.dependencyComplete === 'boolean'
        ? resource.dependencyComplete
        : dependencies.every((dependency) => dependency.complete),
    };
  });

  return { manifest: input, manifestId, generations, targetGeneration, resources };
}
