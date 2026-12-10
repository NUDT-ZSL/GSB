import type {
  GenerationConclusionByType,
  ResourceMapping,
  StepPlan,
  StepPlanRequest,
} from './types.js';

const KIND_ORDER = ['glyph-volume', 'weight-file', 'coverage-list', 'demo-page', 'other'] as const;

export function conclusionsForGeneration(mappings: ResourceMapping[], generationIndex: number): GenerationConclusionByType {
  const conclusions: GenerationConclusionByType = {};
  for (const kind of KIND_ORDER) {
    const entries = mappings.filter((mapping) => mapping.kind === kind && mapping.generation.index === generationIndex);
    if (entries.length === 0) continue;
    conclusions[kind] = {
      generationIndex,
      generationId: entries[0]?.generation.id ?? `gen-${String(generationIndex).padStart(2, '0')}`,
      resourceCount: entries.length,
      mappedCount: entries.filter((entry) => entry.status === 'mapped').length,
      pendingCount: entries.filter((entry) => entry.status === 'pending-adjudication').length,
    };
  }
  return conclusions;
}

export function buildStepPlan(params: {
  manifestId: string;
  manifestFingerprint: string;
  releaseKey: string;
  mappings: ResourceMapping[];
  targetGenerationIndex: number;
  fromGenerationIndex?: number;
}): StepPlan {
  const targetMappings = params.mappings.filter((mapping) => mapping.generation.index === params.targetGenerationIndex);
  const activatable = targetMappings.filter((mapping) => mapping.status === 'mapped');
  const pending = targetMappings.filter((mapping) => mapping.status === 'pending-adjudication');
  const requests: StepPlanRequest[] = activatable.map((mapping) => ({
    resourceId: mapping.resourceId,
    url: mapping.url,
    generationIndex: mapping.generation.index,
    kind: mapping.kind,
    bytes: mapping.bytes,
    digest: mapping.digest,
  }));
  const targetGeneration = targetMappings[0]?.generation ?? {
    index: params.targetGenerationIndex,
    id: `gen-${String(params.targetGenerationIndex).padStart(2, '0')}`,
    label: `第 ${params.targetGenerationIndex} 代`,
  };
  const fromGeneration = params.fromGenerationIndex === undefined
    ? undefined
    : params.mappings.find((mapping) => mapping.generation.index === params.fromGenerationIndex)?.generation
      ?? {
        index: params.fromGenerationIndex,
        id: `gen-${String(params.fromGenerationIndex).padStart(2, '0')}`,
        label: `第 ${params.fromGenerationIndex} 代`,
      };

  return {
    manifestId: params.manifestId,
    manifestFingerprint: params.manifestFingerprint,
    releaseKey: params.releaseKey,
    fromGeneration,
    targetGeneration,
    requests,
    pending,
    rewrites: activatable.flatMap((mapping) => mapping.dependencyTraces.filter((trace) => trace.rewrite)),
    totalBytes: requests.reduce((sum, request) => sum + request.bytes, 0),
    conclusions: conclusionsForGeneration(targetMappings, params.targetGenerationIndex),
  };
}

export function expectedActiveIds(plan: StepPlan): Set<string> {
  return new Set(plan.requests.map((request) => request.resourceId));
}
