import { readFile, writeFile } from 'node:fs/promises';
import { linkSync, mkdirSync, rmSync, statSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { performance } from 'node:perf_hooks';
import { normalizeManifest } from './normalize.js';
import { orchestrate, type ArtifactInfo, type OrchestrationOutput } from './orchestrator.js';
import { sha256Hex } from './hash-utils.js';
import { createArtifactEnvelope, encodeArtifactEnvelope } from './artifact-format.js';
import type {
  PublishResult,
  PublishTiming,
  ReleaseDescriptor,
  ResourceManifest,
} from './types.js';

export interface PublishOptions {
  releaseRoot: string;
  baseDir?: string;
  manifestPath?: string;
  now?: () => Date;
}

export interface LoadedManifestFile {
  manifest: ResourceManifest;
  manifestPath: string;
  baseDir: string;
}

export async function loadManifestFile(manifestPath: string): Promise<LoadedManifestFile> {
  const absolutePath = path.resolve(manifestPath);
  const text = await readFile(absolutePath, 'utf8');
  const manifest = JSON.parse(text) as ResourceManifest;
  return { manifest, manifestPath: absolutePath, baseDir: path.dirname(absolutePath) };
}

async function resolveArtifact(
  resourceId: string,
  sourcePath: string | undefined,
  baseDir: string,
  manifest: ResourceManifest,
  resourceIndex: number,
  declaredDigest?: string,
): Promise<ArtifactInfo> {
  const resource = manifest.resources[resourceIndex];
  const candidates: string[] = [];
  if (sourcePath) {
    if (path.isAbsolute(sourcePath)) candidates.push(sourcePath);
    candidates.push(path.resolve(baseDir, sourcePath));
    candidates.push(path.resolve(process.cwd(), sourcePath));
  }
  if (resource?.url && /^file:\/\//.test(resource.url)) {
    candidates.push(fileUrlToPath(resource.url));
  }

  for (const candidate of candidates) {
    try {
      const stats = statSync(candidate);
      if (declaredDigest && /^[a-f0-9]{64}$/.test(declaredDigest)) {
        return { resourceId, digest: declaredDigest, bytes: stats.size, sourcePath: candidate };
      }
      const buffer = await readFile(candidate);
      return { resourceId, buffer, digest: sha256Hex(buffer), bytes: buffer.length, sourcePath: candidate };
    } catch {
      // Try the next local candidate.
    }
  }

  if (resource && (resource.content !== undefined || resource.data !== undefined || resource.payload !== undefined)) {
    const value = resource.content ?? resource.data ?? resource.payload;
    const buffer = typeof value === 'string' ? Buffer.from(value, 'utf8') : Buffer.from(JSON.stringify(value, null, 2), 'utf8');
    return { resourceId, buffer, digest: sha256Hex(buffer), bytes: buffer.length, synthetic: false };
  }

  const normalized = normalizeManifest(manifest).resources.find((entry) => entry.id === resourceId);
  const generationIndex = normalized?.claimedGenerationIndex ?? 1;
  const envelope = createArtifactEnvelope({
    resourceId,
    title: normalized?.title ?? resourceId,
    kind: normalized?.kind ?? 'other',
    generationIndex,
    generationId: `gen-${String(generationIndex).padStart(2, '0')}`,
    lineageId: normalized?.lineageId ?? resourceId,
    weight: normalized?.weight,
    codepoints: normalized?.codepoints ?? [],
    ranges: normalized?.ranges ?? [],
    sampleText: `${normalized?.title ?? resourceId} 字库换代核对`,
  });
  const buffer = encodeArtifactEnvelope(envelope);
  return { resourceId, buffer, digest: sha256Hex(buffer), bytes: buffer.length, synthetic: true };
}

function fileUrlToPath(url: string): string {
  const parsed = new URL(url);
  return decodeURIComponent(parsed.pathname);
}

function isLoadedManifestFile(value: ResourceManifest | LoadedManifestFile): value is LoadedManifestFile {
  return typeof value === 'object' && value !== null && 'manifest' in value && 'manifestPath' in value && 'baseDir' in value;
}

function serializeJson(value: unknown): string {
  return `${JSON.stringify(value, null, 2)}\n`;
}

export async function publishManifest(manifestInput: ResourceManifest | LoadedManifestFile, options: PublishOptions): Promise<PublishResult> {
  const started = performance.now();
  const loaded: LoadedManifestFile = isLoadedManifestFile(manifestInput)
    ? manifestInput
    : {
        manifest: manifestInput,
        manifestPath: options.manifestPath ?? path.resolve(options.baseDir ?? process.cwd(), 'manifest.json'),
        baseDir: options.baseDir ?? process.cwd(),
      };
  const manifest = loaded.manifest;
  const now = options.now?.() ?? new Date();

  const normalizeStart = performance.now();
  const normalized = normalizeManifest(manifest, path.basename(loaded.manifestPath).replace(/\.json$/i, ''));
  const normalizeMs = performance.now() - normalizeStart;

  const readStart = performance.now();
  const artifacts = new Map<string, ArtifactInfo>();
  await Promise.all(normalized.resources.map(async (resource, index) => {
    const artifact = await resolveArtifact(resource.id, resource.sourcePath, loaded.baseDir, manifest, index, resource.declaredDigest);
    artifacts.set(resource.id, artifact);
  }));
  const hashAndReadMs = performance.now() - readStart;

  const mapStart = performance.now();
  const output: OrchestrationOutput = orchestrate(normalized, artifacts);
  const mapMs = performance.now() - mapStart;

  const releaseDir = path.resolve(options.releaseRoot, output.releaseKey);
  mkdirSync(releaseDir, { recursive: true });

  const writeStart = performance.now();
  const artifactDirectories = new Set(
    output.mappings.map((mapping) => path.dirname(path.resolve(releaseDir, mapping.artifactPath))),
  );
  for (const directory of artifactDirectories) mkdirSync(directory, { recursive: true });
  for (const mapping of output.mappings) {
    const artifact = artifacts.get(mapping.resourceId)!;
    const targetPath = path.resolve(releaseDir, mapping.artifactPath);
    if (!targetPath.startsWith(`${releaseDir}${path.sep}`)) {
      throw new Error(`拒绝越界发布路径: ${mapping.artifactPath}`);
    }
    if (artifact.sourcePath) {
      try {
        linkSync(artifact.sourcePath, targetPath);
        continue;
      } catch (error) {
        const code = (error as NodeJS.ErrnoException).code;
        if (code === 'EEXIST') {
          const sourceStats = statSync(artifact.sourcePath);
          const targetStats = statSync(targetPath);
          if (targetStats.dev === sourceStats.dev && targetStats.ino === sourceStats.ino) continue;
          rmSync(targetPath, { force: true });
          linkSync(artifact.sourcePath, targetPath);
          continue;
        }
        if (code !== 'EXDEV' && code !== 'EPERM' && code !== 'EROFS' && code !== 'EACCES') throw error;
      }
    }
    if (!artifact.buffer) {
      throw new Error(`资源 ${mapping.resourceId} 没有可发布字节`);
    }
    writeFileSync(targetPath, artifact.buffer);
  }

  const totalBytes = output.mappings.reduce((sum, mapping) => sum + mapping.bytes, 0);
  const release: ReleaseDescriptor = {
    schemaVersion: 1,
    service: 'font-generation-release-orchestrator',
    manifestId: output.mappings[0] ? normalized.manifestId : normalized.manifestId,
    manifestName: manifest.name,
    manifestFingerprint: output.manifestFingerprint,
    releaseKey: output.releaseKey,
    releaseBaseUrl: `/releases/${output.releaseKey}`,
    publishedAt: now.toISOString(),
    generationCount: normalized.generations.length,
    targetGeneration: normalized.targetGeneration,
    generations: normalized.generations,
    mappingUrl: `/releases/${output.releaseKey}/mapping.json`,
    conflictsUrl: `/releases/${output.releaseKey}/conflicts.json`,
    reportUrl: `/releases/${output.releaseKey}/publish-report.json`,
    totalBytes,
    checks: output.checks,
    conclusions: output.conclusions,
  };

  await writeFile(path.join(releaseDir, 'release.json'), serializeJson(release));
  await writeFile(path.join(releaseDir, 'mapping.json'), serializeJson({
    schemaVersion: 1,
    manifestId: normalized.manifestId,
    manifestFingerprint: output.manifestFingerprint,
    releaseKey: output.releaseKey,
    publishedAt: release.publishedAt,
    mappings: output.mappings,
  }));
  await writeFile(path.join(releaseDir, 'conflicts.json'), serializeJson({
    schemaVersion: 1,
    manifestId: normalized.manifestId,
    manifestFingerprint: output.manifestFingerprint,
    releaseKey: output.releaseKey,
    count: output.conflicts.length,
    limit: output.checks.conflictLimit,
    entries: output.conflicts,
  }));
  await writeFile(path.join(releaseDir, 'pending.json'), serializeJson({
    schemaVersion: 1,
    count: output.pendingAdjudication.length,
    dependencyCompleteCount: output.pendingAdjudication.filter((entry) => entry.dependencyComplete).length,
    entries: output.pendingAdjudication,
  }));

  for (const generation of normalized.generations) {
    const entries = output.mappings.filter((mapping) => mapping.generation.index === generation.index);
    await writeFile(path.join(releaseDir, `generation-${generation.index}.json`), serializeJson({
      schemaVersion: 1,
      manifestId: normalized.manifestId,
      manifestFingerprint: output.manifestFingerprint,
      releaseKey: output.releaseKey,
      generation,
      mappingCount: entries.length,
      conclusions: buildGenerationConclusions(entries, generation),
      mappings: entries,
    }));
  }

  const writeMs = performance.now() - writeStart;
  const timing: PublishTiming = {
    normalizeMs: roundMs(normalizeMs),
    hashAndReadMs: roundMs(hashAndReadMs),
    mapMs: roundMs(mapMs),
    writeMs: roundMs(writeMs),
    totalMs: roundMs(performance.now() - started),
  };

  const report = {
    schemaVersion: 1,
    ok: output.checks.duplicateArtifactNameOwners === 0 && output.checks.mappingCount === normalized.resources.length,
    manifestPath: loaded.manifestPath,
    manifestId: normalized.manifestId,
    manifestFingerprint: output.manifestFingerprint,
    releaseKey: output.releaseKey,
    releaseDir,
    timing,
    bytes: { total: totalBytes, resourceCount: output.mappings.length },
    checks: output.checks,
    conclusions: output.conclusions,
    publishedAt: release.publishedAt,
  };
  await writeFile(path.join(releaseDir, 'publish-report.json'), serializeJson(report));

  return {
    ok: report.ok,
    manifestPath: loaded.manifestPath,
    manifestId: normalized.manifestId,
    manifestFingerprint: output.manifestFingerprint,
    releaseKey: output.releaseKey,
    releaseDir,
    releaseUrl: release.releaseBaseUrl,
    release,
    mappings: output.mappings,
    conflicts: output.conflicts,
    pendingAdjudication: output.pendingAdjudication,
    checks: output.checks,
    conclusions: output.conclusions,
    timing,
  };
}

function buildGenerationConclusions(mappings: ResourceMappingLike[], generation: { index: number; id: string }): ReleaseDescriptor['conclusions'] {
  const conclusions: ReleaseDescriptor['conclusions'] = {};
  const order = ['glyph-volume', 'weight-file', 'coverage-list', 'demo-page', 'other'] as const;
  for (const kind of order) {
    const entries = mappings.filter((mapping) => mapping.kind === kind);
    if (entries.length === 0) continue;
    conclusions[kind] = {
      generationIndex: generation.index,
      generationId: generation.id,
      resourceCount: entries.length,
      mappedCount: entries.filter((entry) => entry.status === 'mapped').length,
      pendingCount: entries.filter((entry) => entry.status === 'pending-adjudication').length,
    };
  }
  return conclusions;
}

type ResourceMappingLike = PublishResult['mappings'][number];

function roundMs(value: number): number {
  return Math.round(value * 1000) / 1000;
}
