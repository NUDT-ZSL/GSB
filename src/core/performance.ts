import { median, round } from "../util.js";
import type { CorpusFile } from "./corpus.js";
import { processBatch, processBatchBaseline } from "./process.js";
import { processReferenceBatch } from "./reference-baseline.js";

export interface BatchTiming {
  batchId: string;
  fragmentCount: number;
  enhancedMedianMs: number;
  baselineMedianMs: number;
  ratio: number;
}

export interface ProcessingBenchmark {
  repeats: number;
  batchCount: number;
  fragmentCount: number;
  pooledEnhancedMedianMs: number;
  pooledBaselineMedianMs: number;
  pooledRatio: number;
  medianRoundRatio: number;
  maxBatchRatio: number;
  rounds: Array<{
    round: number;
    enhancedMedianMs: number;
    baselineMedianMs: number;
    ratio: number;
  }>;
  batches: BatchTiming[];
  thresholdRatio: number;
  pass: boolean;
}

function timed<T>(operation: () => T): number {
  const start = performance.now();
  operation();
  return performance.now() - start;
}

export function measureProcessingBenchmark(corpus: CorpusFile, repeats = 21): ProcessingBenchmark {
  const groups = corpus.batches.map((batch) => ({
    batchId: batch.id,
    fragments: corpus.fragments.filter((fragment) => fragment.batchId === batch.id),
  }));

  for (let warmup = 0; warmup < 3; warmup += 1) {
    for (const group of groups) {
      processBatch(group.fragments);
      processReferenceBatch(group.fragments);
    }
  }

  const enhancedSamplesByBatch = new Map<string, number[]>();
  const baselineSamplesByBatch = new Map<string, number[]>();
  const allEnhanced: number[] = [];
  const allBaseline: number[] = [];
  const rounds: ProcessingBenchmark["rounds"] = [];

  for (let repeat = 1; repeat <= repeats; repeat += 1) {
    const roundEnhanced: number[] = [];
    const roundBaseline: number[] = [];
    for (const group of groups) {
      const enhancedMs = timed(() => processBatch(group.fragments));
      const baselineMs = timed(() => processReferenceBatch(group.fragments));

      const enhancedList = enhancedSamplesByBatch.get(group.batchId) ?? [];
      enhancedList.push(enhancedMs);
      enhancedSamplesByBatch.set(group.batchId, enhancedList);
      const baselineList = baselineSamplesByBatch.get(group.batchId) ?? [];
      baselineList.push(baselineMs);
      baselineSamplesByBatch.set(group.batchId, baselineList);

      allEnhanced.push(enhancedMs);
      allBaseline.push(baselineMs);
      roundEnhanced.push(enhancedMs);
      roundBaseline.push(baselineMs);
    }

    const enhancedMedianMs = median(roundEnhanced);
    const baselineMedianMs = median(roundBaseline);
    rounds.push({
      round: repeat,
      enhancedMedianMs: round(enhancedMedianMs, 6),
      baselineMedianMs: round(baselineMedianMs, 6),
      ratio: round(enhancedMedianMs / Math.max(baselineMedianMs, 1e-9), 4),
    });
  }

  const batches: BatchTiming[] = groups.map((group) => {
    const enhancedMedianMs = median(enhancedSamplesByBatch.get(group.batchId) ?? []);
    const baselineMedianMs = median(baselineSamplesByBatch.get(group.batchId) ?? []);
    return {
      batchId: group.batchId,
      fragmentCount: group.fragments.length,
      enhancedMedianMs: round(enhancedMedianMs, 6),
      baselineMedianMs: round(baselineMedianMs, 6),
      ratio: round(enhancedMedianMs / Math.max(baselineMedianMs, 1e-9), 4),
    };
  });

  const pooledEnhancedMedianMs = median(allEnhanced);
  const pooledBaselineMedianMs = median(allBaseline);
  const pooledRatio = pooledEnhancedMedianMs / Math.max(pooledBaselineMedianMs, 1e-9);
  const medianRoundRatio = median(rounds.map((item) => item.ratio));
  const maxBatchRatio = Math.max(...batches.map((item) => item.ratio));
  const thresholdRatio = 2;

  return {
    repeats,
    batchCount: groups.length,
    fragmentCount: corpus.fragments.length,
    pooledEnhancedMedianMs: round(pooledEnhancedMedianMs, 6),
    pooledBaselineMedianMs: round(pooledBaselineMedianMs, 6),
    pooledRatio: round(pooledRatio, 4),
    medianRoundRatio: round(medianRoundRatio, 4),
    maxBatchRatio,
    rounds,
    batches,
    thresholdRatio,
    pass: pooledRatio <= thresholdRatio && medianRoundRatio <= thresholdRatio,
  };
}
