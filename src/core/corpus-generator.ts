import { padIndex, sha256Hex } from './hash-utils.js';
import {
  buildGlyphs,
  createArtifactEnvelope,
  encodeArtifactEnvelope,
} from './artifact-format.js';
import type {
  CodepointRange,
  DependencyRef,
  ResourceKind,
  ResourceManifest,
  ResourceInput,
} from './types.js';

export interface GeneratedFile {
  relativePath: string;
  bytes: Buffer;
}

export interface CorpusCase {
  key: string;
  directoryName: string;
  manifest: ResourceManifest;
  files: GeneratedFile[];
}

interface RoleSpec {
  key: string;
  title: string;
  kind: ResourceKind;
  weight?: number;
  codepoints: number[];
  ranges?: CodepointRange[];
  dependencyKey?: string;
  sampleText: string;
}

function rangeCodes(start: number, end: number, step = 1): number[] {
  const codes: number[] = [];
  for (let code = start; code <= end; code += step) codes.push(code);
  return codes;
}

const ROLES: RoleSpec[] = [
  {
    key: 'glyph-latin-a',
    title: '拉丁字形卷 A',
    kind: 'glyph-volume',
    codepoints: rangeCodes(0x21, 0x7e),
    ranges: [{ start: 0x20, end: 0x7e, count: 95, block: 'Basic Latin' }],
    sampleText: 'ABCabc 永字 Aa 0123',
  },
  {
    key: 'glyph-latin-b',
    title: '拉丁字形卷 B',
    kind: 'glyph-volume',
    codepoints: rangeCodes(0xa0, 0xff),
    ranges: [{ start: 0xa0, end: 0xff, count: 96, block: 'Latin-1 Supplement' }],
    sampleText: 'ÀÁÂ Ã Ä Å Æ Ç È É',
  },
  {
    key: 'glyph-cjk-a',
    title: '中日韩字形卷 A',
    kind: 'glyph-volume',
    codepoints: [0x4e00, 0x4e8c, 0x4e09, 0x4e2d, 0x6587, 0x5b57, 0x4f53, 0x7248, 0x672c, 0x4ee3, 0x6392, 0x5370, 0x6821, 0x5bf9, 0x7801, 0x70b9],
    ranges: [{ start: 0x4e00, end: 0x9fff, count: 20992, block: 'CJK Unified Ideographs' }],
    sampleText: '字库换代 排印校对 码点覆盖',
  },
  {
    key: 'glyph-cjk-b',
    title: '中日韩字形卷 B',
    kind: 'glyph-volume',
    codepoints: [0x3042, 0x3044, 0x3046, 0x3048, 0x304a, 0x30a2, 0x30a4, 0x30a6, 0x30a8, 0x30aa, 0xac00, 0xac01, 0xac02],
    ranges: [
      { start: 0x3040, end: 0x309f, count: 96, block: 'Hiragana' },
      { start: 0x30a0, end: 0x30ff, count: 96, block: 'Katakana' },
      { start: 0xac00, end: 0xd7af, count: 11184, block: 'Hangul Syllables' },
    ],
    sampleText: 'あいうえお アイウエオ 가나다',
  },
  {
    key: 'glyph-symbols',
    title: '符号字形卷',
    kind: 'glyph-volume',
    codepoints: [0x2014, 0x2026, 0x2122, 0x00a9, 0x00ae, 0x2190, 0x2192, 0x2191, 0x2193, 0x25a0, 0x25cf, 0x2605, 0x2606, 0x2713, 0x2717],
    ranges: [{ start: 0x2000, end: 0x206f, count: 112, block: 'General Punctuation' }],
    sampleText: '— … ™ © ® ← → ↑ ↓ ■ ● ★ ✓',
  },
  { key: 'weight-thin', title: '超细字重文件 100', kind: 'weight-file', weight: 100, codepoints: rangeCodes(0x41, 0x5a), dependencyKey: 'glyph-latin-a', sampleText: 'Thin 100 字重' },
  { key: 'weight-light', title: '细字重文件 300', kind: 'weight-file', weight: 300, codepoints: rangeCodes(0x41, 0x5a), dependencyKey: 'glyph-latin-a', sampleText: 'Light 300 字重' },
  { key: 'weight-regular', title: '常规字重文件 400', kind: 'weight-file', weight: 400, codepoints: rangeCodes(0x41, 0x5a), dependencyKey: 'glyph-latin-a', sampleText: 'Regular 400 字重' },
  { key: 'weight-medium', title: '中等字重文件 500', kind: 'weight-file', weight: 500, codepoints: rangeCodes(0x41, 0x5a), dependencyKey: 'glyph-latin-b', sampleText: 'Medium 500 字重' },
  { key: 'weight-bold', title: '粗字重文件 700', kind: 'weight-file', weight: 700, codepoints: rangeCodes(0x41, 0x5a), dependencyKey: 'glyph-cjk-a', sampleText: 'Bold 700 字重' },
  { key: 'coverage-latin', title: '拉丁码点覆盖片段', kind: 'coverage-list', codepoints: rangeCodes(0x20, 0x7e), ranges: [{ start: 0x20, end: 0x7e, count: 95, block: 'Basic Latin' }], dependencyKey: 'glyph-latin-a', sampleText: 'U+0020..U+007E' },
  { key: 'coverage-cjk', title: '中文码点覆盖片段', kind: 'coverage-list', codepoints: [0x4e00, 0x4e8c, 0x4e09, 0x4e2d, 0x6587, 0x5b57, 0x4f53, 0x7248], ranges: [{ start: 0x4e00, end: 0x9fff, count: 20992, block: 'CJK Unified Ideographs' }], dependencyKey: 'glyph-cjk-a', sampleText: 'U+4E00..U+9FFF' },
  { key: 'coverage-symbols', title: '符号码点覆盖片段', kind: 'coverage-list', codepoints: [0x2014, 0x2026, 0x2122, 0x00a9, 0x00ae, 0x2190, 0x2192], ranges: [{ start: 0x2000, end: 0x206f, count: 112, block: 'General Punctuation' }], dependencyKey: 'glyph-symbols', sampleText: 'U+2000..U+206F' },
];

interface Occurrence {
  generation: number;
  occurrenceIndex: number;
  role: RoleSpec;
  lineageId: string;
  resourceId: string;
  relativePath: string;
  bytes: Buffer;
}

const ROLE_SLOT_INDICES = [0, 7, 10, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12];

function roleForOccurrence(occurrenceIndex: number): RoleSpec {
  return ROLES[ROLE_SLOT_INDICES[occurrenceIndex % ROLE_SLOT_INDICES.length]];
}

export interface CorpusOptions {
  resources: number;
  generations: number;
  crossGenerationDependencies?: boolean;
}

export function createCorpusCase(key: string, options: CorpusOptions): CorpusCase {
  const generationCount = Math.max(1, options.generations);
  const resourceCount = Math.max(0, options.resources);
  const basePerGeneration = Math.floor(resourceCount / generationCount);
  const remainder = resourceCount % generationCount;
  const occurrences: Occurrence[] = [];
  const files: GeneratedFile[] = [];

  for (let generation = 1; generation <= generationCount; generation += 1) {
    const count = basePerGeneration + (generation === generationCount ? remainder : 0);
    for (let occurrenceIndex = 0; occurrenceIndex < count; occurrenceIndex += 1) {
      const role = roleForOccurrence(occurrenceIndex);
      const lineageId = `${role.key}-slot-${padIndex(occurrenceIndex + 1, 3)}`;
      const resourceId = `${lineageId}-g${padIndex(generation)}-${padIndex(occurrenceIndex + 1, 2)}`;
      const relativePath = `resources/${resourceId}.gfr`;
      const envelope = createArtifactEnvelope({
        resourceId,
        title: `${role.title}（第 ${generation} 代）`,
        kind: role.kind,
        generationIndex: generation,
        generationId: `gen-${padIndex(generation)}`,
        lineageId,
        weight: role.weight,
        codepoints: role.codepoints,
        ranges: role.ranges ?? [],
        glyphs: buildGlyphs(role.codepoints, role.kind === 'coverage-list' ? 24 : 40),
        sampleText: `${role.sampleText} · generation ${generation}`,
      });
      const bytes = encodeArtifactEnvelope(envelope);
      occurrences.push({ generation, occurrenceIndex, role, lineageId, resourceId, relativePath, bytes });
      files.push({ relativePath, bytes });
    }
  }

  const resources: ResourceInput[] = occurrences.map((occurrence) => {
    const dependencies: DependencyRef[] = [];
    if (options.crossGenerationDependencies !== false && occurrence.generation > 1 && occurrence.role.dependencyKey) {
      const previous = occurrences.find((candidate) =>
        candidate.generation === occurrence.generation - 1
        && candidate.role.key === occurrence.role.dependencyKey
      );
      if (previous) {
        dependencies.push({
          id: previous.resourceId,
          generation: previous.generation,
          lineageId: previous.lineageId,
          reason: `${occurrence.role.key} 跨代依赖 ${previous.role.key}`,
        });
      }
    }

    const digest = sha256Hex(occurrence.bytes);
    return {
      id: occurrence.resourceId,
      type: occurrence.role.kind,
      title: occurrence.role.title,
      generation: occurrence.generation,
      lineageId: occurrence.lineageId,
      weight: occurrence.role.weight,
      codepoints: occurrence.role.codepoints,
      ranges: occurrence.role.ranges,
      path: `./${occurrence.relativePath}`,
      bytes: occurrence.bytes.length,
      digest,
      dependencies,
      metadata: {
        roleKey: occurrence.role.key,
        occurrenceIndex: occurrence.occurrenceIndex,
      },
    };
  });

  const manifest: ResourceManifest = {
    schemaVersion: 1,
    manifestId: `gsb-font-${key}`,
    name: `GSB 字库换代清单 ${key}`,
    description: '确定性生成的字形卷、字重文件与码点覆盖清单',
    generations: Array.from({ length: generationCount }, (_, index) => ({
      index: index + 1,
      id: `gen-${padIndex(index + 1)}`,
      label: `第 ${index + 1} 代`,
    })),
    targetGeneration: generationCount,
    resources,
  };

  return { key, directoryName: key, manifest, files };
}

export function createStressCase(): CorpusCase {
  const base = createCorpusCase('stress-400-g12', { resources: 392, generations: 12 });
  const manifest = base.manifest;
  const sharedEnvelope = createArtifactEnvelope({
    resourceId: 'collision-shared-payload',
    title: '摘要碰撞共享码点覆盖片段',
    kind: 'coverage-list',
    generationIndex: 12,
    generationId: 'gen-12',
    lineageId: 'collision-coverage-shared',
    codepoints: [0x4e00, 0x5b57, 0x5e93, 0x4ee3],
    ranges: [{ start: 0x4e00, end: 0x4e03, count: 4 }],
    sampleText: '同一摘要的四个资源标识',
  });
  const sharedBytes = encodeArtifactEnvelope(sharedEnvelope);

  for (let index = 1; index <= 4; index += 1) {
    const resourceId = `collision-digest-coverage-${padIndex(index)}`;
    const relativePath = `resources/${resourceId}.gfr`;
    base.files.push({ relativePath, bytes: sharedBytes });
    manifest.resources.push({
      id: resourceId,
      type: 'coverage-list',
      title: `摘要碰撞码点覆盖 ${index}`,
      generation: 12,
      lineageId: 'collision-coverage-shared',
      codepoints: [0x4e00, 0x5b57, 0x5e93, 0x4ee3],
      ranges: [{ start: 0x4e00, end: 0x4e03, count: 4 }],
      path: `./${relativePath}`,
      bytes: sharedBytes.length,
      digest: sha256Hex(sharedBytes),
      dependencies: [],
      metadata: { scenario: 'digest-collision', collisionGroup: 'shared-coverage' },
    });
  }

  for (let index = 1; index <= 4; index += 1) {
    const resourceId = `pending-cross-dep-coverage-${padIndex(index)}`;
    const envelope = createArtifactEnvelope({
      resourceId,
      title: `待裁定跨代覆盖片段 ${index}`,
      kind: 'coverage-list',
      generationIndex: 12,
      generationId: 'gen-12',
      lineageId: `pending-cross-lineage-${index}`,
      codepoints: [0x6392, 0x5370, index],
      ranges: [{ start: 0x6392, end: 0x6394, count: 3 }],
      sampleText: '依赖信息不完整，等待人工裁定',
    });
    const bytes = encodeArtifactEnvelope(envelope);
    const relativePath = `resources/${resourceId}.gfr`;
    base.files.push({ relativePath, bytes });
    manifest.resources.push({
      id: resourceId,
      type: 'coverage-list',
      title: `待裁定跨代覆盖片段 ${index}`,
      lineageId: `pending-cross-lineage-${index}`,
      codepoints: [0x6392, 0x5370, index],
      ranges: [{ start: 0x6392, end: 0x6394, count: 3 }],
      path: `./${relativePath}`,
      bytes: bytes.length,
      digest: sha256Hex(bytes),
      dependencies: [{
        id: `missing-cross-gen-glyph-${index}`,
        generation: 11,
        lineageId: `missing-glyph-lineage-${index}`,
        reason: '上游旧代字形卷标识缺失，无法核对跨代闭包',
      }],
      metadata: { scenario: 'incomplete-cross-generation-dependency' },
    });
  }

  return base;
}

export function createBoundaryCases(): CorpusCase[] {
  const empty: CorpusCase = {
    key: 'boundary-empty',
    directoryName: 'boundary-empty',
    manifest: {
      schemaVersion: 1,
      manifestId: 'gsb-font-boundary-empty',
      name: '空清单边界',
      generations: [
        { index: 1, id: 'gen-01', label: '第 1 代' },
        { index: 2, id: 'gen-02', label: '第 2 代' },
      ],
      targetGeneration: 2,
      resources: [],
    },
    files: [],
  };

  const singleBytes = encodeArtifactEnvelope(createArtifactEnvelope({
    resourceId: 'single-coverage',
    title: '单资源码点覆盖清单',
    kind: 'coverage-list',
    generationIndex: 1,
    generationId: 'gen-01',
    lineageId: 'single-coverage',
    codepoints: [0x41, 0x42, 0x43],
    ranges: [{ start: 0x41, end: 0x43, count: 3 }],
    sampleText: 'ABC',
  }));
  const single: CorpusCase = {
    key: 'boundary-single',
    directoryName: 'boundary-single',
    manifest: {
      schemaVersion: 1,
      manifestId: 'gsb-font-boundary-single',
      name: '单资源清单边界',
      generations: [{ index: 1, id: 'gen-01', label: '第 1 代' }],
      targetGeneration: 1,
      resources: [{
        id: 'single-coverage',
        type: 'coverage-list',
        title: '单资源码点覆盖清单',
        generation: 1,
        lineageId: 'single-coverage',
        codepoints: [0x41, 0x42, 0x43],
        ranges: [{ start: 0x41, end: 0x43, count: 3 }],
        path: './resources/single-coverage.gfr',
        bytes: singleBytes.length,
        digest: sha256Hex(singleBytes),
        dependencies: [],
      }],
    },
    files: [{ relativePath: 'resources/single-coverage.gfr', bytes: singleBytes }],
  };

  const sharedBytes = encodeArtifactEnvelope(createArtifactEnvelope({
    resourceId: 'same-digest-shared',
    title: '全部资源同一摘要',
    kind: 'coverage-list',
    generationIndex: 1,
    generationId: 'gen-01',
    lineageId: 'same-digest-all',
    codepoints: [0x20, 0x41, 0x42, 0x43],
    ranges: [{ start: 0x20, end: 0x43, count: 36 }],
    sampleText: 'SAME DIGEST',
  }));
  const sameDigestResources: ResourceInput[] = Array.from({ length: 6 }, (_, index) => {
    const id = `same-digest-resource-${padIndex(index + 1)}`;
    const generation = (index % 3) + 1;
    return {
      id,
      type: 'coverage-list',
      title: `同摘要资源 ${index + 1}`,
      generation,
      lineageId: 'same-digest-all',
      codepoints: [0x20, 0x41, 0x42, 0x43],
      ranges: [{ start: 0x20, end: 0x43, count: 36 }],
      path: `./resources/${id}.gfr`,
      bytes: sharedBytes.length,
      digest: sha256Hex(sharedBytes),
      dependencies: [],
    };
  });
  const sameDigest: CorpusCase = {
    key: 'boundary-same-digest',
    directoryName: 'boundary-same-digest',
    manifest: {
      schemaVersion: 1,
      manifestId: 'gsb-font-boundary-same-digest',
      name: '全部资源同一摘要边界',
      generations: [
        { index: 1, id: 'gen-01', label: '第 1 代' },
        { index: 2, id: 'gen-02', label: '第 2 代' },
        { index: 3, id: 'gen-03', label: '第 3 代' },
      ],
      targetGeneration: 3,
      resources: sameDigestResources,
    },
    files: sameDigestResources.map((resource) => ({
      relativePath: `resources/${resource.id}.gfr`,
      bytes: sharedBytes,
    })),
  };

  return [empty, single, sameDigest];
}

export function createStandardCorpora(): CorpusCase[] {
  return [
    createCorpusCase('scale-40-g2', { resources: 40, generations: 2 }),
    createCorpusCase('scale-40-g12', { resources: 40, generations: 12 }),
    createCorpusCase('matrix-100-g6', { resources: 100, generations: 6 }),
    createCorpusCase('matrix-200-g12', { resources: 200, generations: 12 }),
    createCorpusCase('scale-400-g12', { resources: 400, generations: 12 }),
    createStressCase(),
    ...createBoundaryCases(),
  ];
}
