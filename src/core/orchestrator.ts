import { generationDirectory, parseGenerationMarker } from './generation.js';
import { canonicalJson, sha256Hex, shortDigest, slugify } from './hash-utils.js';
import type { NormalizedManifest } from './normalize.js';
import type {
  ConflictEntry,
  DependencyTrace,
  GenerationConclusionByType,
  GenerationSpec,
  ReleaseChecks,
  ResourceMapping,
  ResourceKind,
} from './types.js';

export interface ArtifactInfo {
  resourceId: string;
  buffer?: Buffer;
  digest: string;
  bytes: number;
  sourcePath?: string;
  synthetic?: boolean;
}

export interface OrchestrationOutput {
  manifestFingerprint: string;
  releaseKey: string;
  mappings: ResourceMapping[];
  conflicts: ConflictEntry[];
  pendingAdjudication: ResourceMapping[];
  conclusions: GenerationConclusionByType;
  checks: ReleaseChecks;
}

const KIND_DIRECTORIES: Record<ResourceKind, string> = {
  'glyph-volume': 'glyph-volumes',
  'weight-file': 'weight-files',
  'coverage-list': 'coverage-lists',
  'demo-page': 'demo-pages',
  other: 'other-resources',
};

const KIND_EXTENSIONS: Record<ResourceKind, string> = {
  'glyph-volume': '.glyph',
  'weight-file': '.weight',
  'coverage-list': '.coverage',
  'demo-page': '.js',
  other: '.bin',
};

const REVIEW_KIND_ORDER: ResourceKind[] = [
  'glyph-volume',
  'weight-file',
  'coverage-list',
  'demo-page',
  'other',
];

interface WorkingMapping extends ResourceMapping {
  digestGroupIds?: string[];
}

function extensionFromPath(sourcePath: string | undefined, kind: ResourceKind): string {
  if (sourcePath) {
    const match = sourcePath.split('?')[0]?.match(/\.[a-z0-9]{1,12}$/i);
    if (match) return match[0].toLowerCase();
  }
  return KIND_EXTENSIONS[kind];
}

function buildConclusions(mappings: ResourceMapping[], generation: GenerationSpec): GenerationConclusionByType {
  const conclusions: GenerationConclusionByType = {};
  for (const kind of REVIEW_KIND_ORDER) {
    const entries = mappings.filter((mapping) => mapping.kind === kind && mapping.generation.index === generation.index);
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

export function orchestrate(normalized: NormalizedManifest, artifacts: Map<string, ArtifactInfo>): OrchestrationOutput {
  const { generations, targetGeneration, resources, manifestId } = normalized;
  const resourceById = new Map(resources.map((resource) => [resource.id, resource]));
  const generationByIdIndex = new Map(generations.map((generation) => [generation.index, generation]));

  const assignedGeneration = new Map<string, GenerationSpec>();
  const generationSource = new Map<string, ResourceMapping['generationSource']>();
  for (const resource of resources) {
    const claimed = resource.claimedGenerationIndex === undefined
      ? undefined
      : generationByIdIndex.get(resource.claimedGenerationIndex);
    if (claimed) {
      assignedGeneration.set(resource.id, claimed);
      generationSource.set(resource.id, 'declared');
    } else {
      const markerIndex = [resource.id, resource.sourcePath, resource.url]
        .map((ref) => (ref ? parseGenerationMarker(ref) : undefined))
        .find((index): index is number => typeof index === 'number');
      const markerGeneration = markerIndex === undefined
        ? undefined
        : generations.find((generation) => generation.index === markerIndex);
      if (markerGeneration) {
        assignedGeneration.set(resource.id, markerGeneration);
        generationSource.set(resource.id, 'path-marker');
      } else {
        assignedGeneration.set(resource.id, generations[generations.length - 1]);
        generationSource.set(resource.id, 'target-fallback');
      }
    }
  }

  const digestGroups = new Map<string, string[]>();
  for (const resource of resources) {
    const artifact = artifacts.get(resource.id);
    if (!artifact) throw new Error(`缺少资源 ${resource.id} 的发布产物字节`);
    const group = digestGroups.get(artifact.digest) ?? [];
    group.push(resource.id);
    digestGroups.set(artifact.digest, group);
  }

  const working = new Map<string, WorkingMapping>();
  const artifactNameOwners = new Map<string, string>();

  for (const resource of resources) {
    const artifact = artifacts.get(resource.id)!;
    const generation = assignedGeneration.get(resource.id)!;
    const digest = artifact.digest;
    const extension = extensionFromPath(resource.sourcePath, resource.kind);
    const idSlug = slugify(resource.id);
    const digestStem = shortDigest(digest);
    let artifactName = `${idSlug}-${digestStem}${extension}`;
    if (artifactNameOwners.has(artifactName) && artifactNameOwners.get(artifactName) !== resource.id) {
      artifactName = `${idSlug}-${digestStem}-${sha256Hex(resource.id).slice(0, 8)}${extension}`;
    }
    artifactNameOwners.set(artifactName, resource.id);

    const kindDirectory = KIND_DIRECTORIES[resource.kind];
    const artifactPath = `artifacts/${generationDirectory(generation)}/${kindDirectory}/${artifactName}`;
    const digestGroupIds = digestGroups.get(digest) ?? [resource.id];
    const collisionCategories = digestGroupIds.length > 1 ? (['digest-collision'] as const) : [];
    const declaredMatches = !resource.declaredDigest || resource.declaredDigest.toLowerCase() === digest.toLowerCase();

    const mapping: WorkingMapping = {
      resourceId: resource.id,
      title: resource.title,
      kind: resource.kind,
      typeLabel: resource.typeLabel,
      artifactName,
      artifactPath,
      url: '',
      digest,
      declaredDigest: resource.declaredDigest,
      digestMatchesDeclared: declaredMatches,
      bytes: artifact.bytes,
      generation,
      generationSource: generationSource.get(resource.id) ?? 'target-fallback',
      status: 'mapped',
      conflictClassification: collisionCategories[0] ?? null,
      conflictCategories: [...collisionCategories],
      conflictStatus: collisionCategories.length > 0 ? 'needs-review' : 'none',
      conflictReasons: collisionCategories.length > 0
        ? [`内容摘要 ${digest.slice(0, 16)} 被 ${digestGroupIds.length} 个资源标识共用`]
        : [],
      lineageId: resource.lineageId,
      weight: resource.weight,
      codepointCount: resource.codepoints.length + resource.ranges.reduce((sum, range) => sum + (range.count ?? range.end - range.start + 1), 0),
      dependencyCount: resource.dependencies.length,
      dependencyComplete: resource.dependencyComplete,
      dependencyTraces: [],
      requestedArtifactName: resource.input.artifactPath && typeof resource.input.artifactPath === 'string'
        ? resource.input.artifactPath
        : undefined,
      digestGroupIds: [...digestGroupIds],
    };
    working.set(resource.id, mapping);
  }

  const allTraces: DependencyTrace[] = [];
  let crossEdgeCount = 0;
  let rewrittenCount = 0;
  let unresolvedCount = 0;

  for (const resource of resources) {
    const mapping = working.get(resource.id)!;
    const currentGeneration = mapping.generation;

    for (const dependency of resource.dependencies) {
      const trace: DependencyTrace = {
        dependencyId: dependency.id,
        requestedGenerationIndex: dependency.claimedGenerationIndex,
        lineageId: dependency.lineageId,
        relation: 'unresolved',
        rewrite: false,
        complete: false,
        reason: '',
      };

      const targetResource = dependency.id ? resourceById.get(dependency.id) : undefined;
      if (!targetResource) {
        unresolvedCount += 1;
        trace.reason = `依赖资源标识 ${dependency.id || '<empty>'} 不在清单中，跨代闭包无法收束`;
        mapping.dependencyComplete = false;
        mapping.conflictCategories.push('cross-generation-dependency');
        if (!mapping.conflictClassification) mapping.conflictClassification = 'cross-generation-dependency';
        mapping.conflictStatus = 'needs-review';
        mapping.conflictReasons.push(trace.reason);
        mapping.status = 'pending-adjudication';
        mapping.dependencyTraces.push(trace);
        allTraces.push(trace);
        continue;
      }

      const targetMapping = working.get(targetResource.id)!;
      trace.resolvedResourceId = targetResource.id;
      trace.resolvedGenerationIndex = targetMapping.generation.index;
      trace.resolvedGenerationId = targetMapping.generation.id;
      trace.requestedGenerationIndex ??= targetMapping.generation.index;
      trace.requestedGenerationId = generationByIdIndex.get(trace.requestedGenerationIndex ?? targetMapping.generation.index)?.id ?? targetMapping.generation.id;
      trace.lineageId ??= targetResource.lineageId;
      trace.complete = true;

      if (targetMapping.generation.index === currentGeneration.index) {
        trace.relation = 'same-generation';
        trace.reason = '依赖与当前资源属于同一代';
      } else {
        crossEdgeCount += 1;
        const counterpart = resources.find((candidate) => {
          if (candidate.id === targetResource.id) return false;
          if (candidate.lineageId !== targetResource.lineageId || candidate.kind !== targetResource.kind) return false;
          return assignedGeneration.get(candidate.id)?.index === currentGeneration.index;
        });

        if (counterpart) {
          const counterpartMapping = working.get(counterpart.id)!;
          trace.relation = 'cross-generation-rewritten';
          trace.rewrite = true;
          trace.resolvedResourceId = counterpart.id;
          trace.resolvedGenerationIndex = counterpartMapping.generation.index;
          trace.resolvedGenerationId = counterpartMapping.generation.id;
          trace.reason = `跨代依赖 ${targetResource.id}@g${targetMapping.generation.index} 已按血缘 ${targetResource.lineageId} 重写到 ${counterpart.id}@g${currentGeneration.index}`;
          rewrittenCount += 1;
        } else {
          trace.relation = 'cross-generation-retained';
          trace.reason = `跨代依赖 ${targetResource.id}@g${targetMapping.generation.index} 缺少第 ${currentGeneration.index} 代同血缘产物`;
          mapping.conflictCategories.push('cross-generation-dependency');
          if (!mapping.conflictClassification) mapping.conflictClassification = 'cross-generation-dependency';
          mapping.conflictStatus = 'needs-review';
          mapping.conflictReasons.push(trace.reason);
        }
      }

      mapping.dependencyTraces.push(trace);
      allTraces.push(trace);
    }

    if (!resource.dependencyComplete) {
      mapping.dependencyComplete = false;
      if (mapping.status === 'mapped') mapping.status = 'pending-adjudication';
    }
    mapping.dependencyComplete = mapping.dependencyComplete && mapping.dependencyTraces.every((trace) => trace.complete);
    if (!mapping.dependencyComplete) mapping.status = 'pending-adjudication';
    if (mapping.conflictCategories.includes('cross-generation-dependency') && mapping.conflictStatus !== 'needs-review') {
      mapping.conflictStatus = 'resolved';
    }
    if (mapping.conflictCategories.length > 0 && mapping.conflictStatus === 'none') {
      mapping.conflictStatus = 'resolved';
    }
  }

  const stableMappings = [...working.values()]
    .map(({ digestGroupIds: _digestGroupIds, ...mapping }) => mapping)
    .sort((a, b) =>
      a.generation.index - b.generation.index
      || REVIEW_KIND_ORDER.indexOf(a.kind) - REVIEW_KIND_ORDER.indexOf(b.kind)
      || a.resourceId.localeCompare(b.resourceId),
    );

  const manifestFingerprint = sha256Hex(canonicalJson({
    schema: 'font-generation-release-fingerprint/v1',
    manifestId,
    generations: generations.map((generation) => ({ index: generation.index, id: generation.id, label: generation.label })),
    targetGeneration: { index: targetGeneration.index, id: targetGeneration.id },
    resources: stableMappings.map((mapping) => ({
      resourceId: mapping.resourceId,
      kind: mapping.kind,
      digest: mapping.digest,
      bytes: mapping.bytes,
      generationIndex: mapping.generation.index,
      lineageId: mapping.lineageId,
      artifactName: mapping.artifactName,
      dependencies: mapping.dependencyTraces.map((trace) => ({
        dependencyId: trace.dependencyId,
        resolvedResourceId: trace.resolvedResourceId,
        relation: trace.relation,
        rewrite: trace.rewrite,
      })),
    })),
  }));
  const releaseKey = `${slugify(manifestId, 48)}-${manifestFingerprint.slice(0, 12)}`;

  for (const mapping of stableMappings) {
    mapping.url = `/releases/${releaseKey}/${mapping.artifactPath}`;
  }

  const duplicateGroups = new Map<string, string[]>();
  for (const mapping of stableMappings) {
    const owners = duplicateGroups.get(mapping.artifactName) ?? [];
    owners.push(mapping.resourceId);
    duplicateGroups.set(mapping.artifactName, owners);
  }
  const duplicateArtifactNameEntries = [...duplicateGroups.entries()]
    .filter(([, owners]) => owners.length > 1)
    .map(([artifactName, resourceIds]) => ({ artifactName, resourceIds }));

  const conflicts: ConflictEntry[] = [];
  for (const mapping of stableMappings) {
    if (mapping.conflictCategories.includes('digest-collision')) {
      const group = digestGroups.get(mapping.digest) ?? [mapping.resourceId];
      conflicts.push({
        resourceId: mapping.resourceId,
        kind: mapping.kind,
        classification: 'digest-collision',
        generationIndex: mapping.generation.index,
        generationId: mapping.generation.id,
        status: mapping.status,
        reason: mapping.conflictReasons.find((reason) => reason.includes('内容摘要')) ?? '内容摘要碰撞',
        evidence: {
          digest: mapping.digest,
          groupResourceIds: group,
          groupGenerationIndexes: group.map((id) => working.get(id)?.generation.index),
          artifactName: mapping.artifactName,
        },
        dependencyComplete: mapping.dependencyComplete,
        candidateArtifactName: mapping.artifactName,
        candidateUrl: mapping.url,
      });
    }

    const unresolvedTraces = mapping.dependencyTraces.filter((trace) => !trace.complete || trace.relation === 'cross-generation-retained');
    if (unresolvedTraces.length > 0) {
      conflicts.push({
        resourceId: mapping.resourceId,
        kind: mapping.kind,
        classification: 'cross-generation-dependency',
        generationIndex: mapping.generation.index,
        generationId: mapping.generation.id,
        status: mapping.status,
        reason: unresolvedTraces.map((trace) => trace.reason).join('；'),
        evidence: { traces: unresolvedTraces, lineageId: mapping.lineageId },
        dependencyComplete: mapping.dependencyComplete,
        candidateArtifactName: mapping.artifactName,
        candidateUrl: mapping.url,
      });
    }
  }
  conflicts.sort((a, b) => a.resourceId.localeCompare(b.resourceId) || a.classification.localeCompare(b.classification));

  const pendingAdjudication = stableMappings.filter((mapping) => mapping.status === 'pending-adjudication');
  const conflictLimit = Math.floor(resources.length * 0.02);
  const checks: ReleaseChecks = {
    resourceCount: resources.length,
    mappingCount: stableMappings.length,
    uniqueArtifactNames: duplicateGroups.size,
    duplicateArtifactNameOwners: duplicateArtifactNameEntries.reduce((sum, group) => sum + group.resourceIds.length, 0),
    duplicateArtifactNameEntries,
    conflictCount: conflicts.length,
    conflictLimit,
    conflictRatioWithinLimit: conflicts.length <= resources.length * 0.02 + Number.EPSILON,
    pendingCount: pendingAdjudication.length,
    pendingWithCompleteDependencies: pendingAdjudication.filter((mapping) => mapping.dependencyComplete).length,
    crossGenerationEdgeCount: crossEdgeCount,
    rewrittenCrossGenerationEdgeCount: rewrittenCount,
    unresolvedDependencyCount: unresolvedCount,
    deterministic: duplicateArtifactNameEntries.length === 0
      && stableMappings.every((mapping) => Boolean(mapping.artifactName) && Boolean(mapping.digest) && Boolean(mapping.generation)),
  };

  return {
    manifestFingerprint,
    releaseKey,
    mappings: stableMappings,
    conflicts,
    pendingAdjudication,
    conclusions: buildConclusions(stableMappings, targetGeneration),
    checks,
  };
}
