import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { processBatch, assertPartition } from './pipeline.js';
import { compareBatchToReference } from './compare.js';
import type { BatchResult, FragmentBatch, ReferenceFile, CorpusManifest } from './types.js';

export interface PublicLedgerEntry {
  id: string;
  lineageId: string;
  ancestorBranch: string;
  form: string;
  verdict: 'accept' | 'reject';
  categories: string[];
  byteLength: number;
  rowSegments: string[];
  cellPaths: string[];
  issueCount: number;
  issues: BatchResult['analyses'][number]['issues'];
  canonicalHtml?: string;
}

export interface PublicState {
  schema: 'genealogy-public-state-v1';
  batchId: string;
  generatedAt: string;
  summary: {
    total: number;
    accepted: number;
    rejected: number;
    duplicateGroups: number;
  };
  ledger: PublicLedgerEntry[];
  mergedLineages: BatchResult['mergedLineages'];
  duplicateGroups: BatchResult['duplicateGroups'];
  countsByCategory: Record<string, number>;
}

export interface LabState {
  schema: 'genealogy-lab-state-v1';
  batchId: string;
  count: number;
  fragments: Array<{ id: string; lineageId: string; ancestorBranch: string; form: string; html: string }>;
}

function readJson<T>(path: string): T {
  return JSON.parse(readFileSync(path, 'utf8')) as T;
}

function writeJson(path: string, value: unknown): void {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, `${JSON.stringify(value, null, 2)}\n`, 'utf8');
}

export function buildViewArtifacts(root: string): {
  baseResult: BatchResult;
  scaleResult: BatchResult;
  baseReport: ReturnType<typeof compareBatchToReference>;
  scaleReport: ReturnType<typeof compareBatchToReference>;
} {
  const baseBatch = readJson<FragmentBatch>(resolve(root, 'corpus/genealogy-batch-400.json'));
  const baseReference = readJson<ReferenceFile>(resolve(root, 'corpus/genealogy-reference-400.json'));
  const baseManifest = readJson<CorpusManifest>(resolve(root, 'corpus/genealogy-manifest-400.json'));
  const scaleBatch = readJson<FragmentBatch>(resolve(root, 'corpus/genealogy-batch-1200.json'));
  const scaleReference = readJson<ReferenceFile>(resolve(root, 'corpus/genealogy-reference-1200.json'));
  const scaleManifest = readJson<CorpusManifest>(resolve(root, 'corpus/genealogy-manifest-1200.json'));

  const baseResult = processBatch(baseBatch);
  const scaleResult = processBatch(scaleBatch);
  assertPartition(baseResult);
  assertPartition(scaleResult);
  const baseReport = compareBatchToReference(baseResult, baseReference, baseManifest);
  const scaleReport = compareBatchToReference(scaleResult, scaleReference, scaleManifest);

  const publicState: PublicState = {
    schema: 'genealogy-public-state-v1',
    batchId: baseResult.batchId,
    generatedAt: new Date().toISOString(),
    summary: {
      total: baseResult.total,
      accepted: baseResult.acceptedCount,
      rejected: baseResult.rejectedCount,
      duplicateGroups: baseResult.duplicateGroups.length,
    },
    ledger: baseResult.analyses.map((analysis): PublicLedgerEntry => ({
      id: analysis.input.id,
      lineageId: analysis.input.lineageId,
      ancestorBranch: analysis.input.ancestorBranch,
      form: analysis.input.form,
      verdict: analysis.verdict,
      categories: analysis.categories,
      byteLength: analysis.byteLength,
      rowSegments: [...new Set(analysis.attribution.rows.map((row) => row.rowSegment))],
      cellPaths: analysis.attribution.rows.flatMap((row) => row.cells.map((cell) => cell.cellPath)),
      issueCount: analysis.issues.length,
      issues: analysis.issues,
      canonicalHtml: analysis.verdict === 'accept' ? analysis.canonicalHtml : undefined,
    })),
    mergedLineages: baseResult.mergedLineages,
    duplicateGroups: baseResult.duplicateGroups,
    countsByCategory: baseResult.countsByCategory,
  };

  const baseLab: LabState = {
    schema: 'genealogy-lab-state-v1',
    batchId: baseResult.batchId,
    count: baseResult.acceptedCount,
    fragments: baseResult.accepted.map((analysis) => ({
      id: analysis.input.id,
      lineageId: analysis.input.lineageId,
      ancestorBranch: analysis.input.ancestorBranch,
      form: analysis.input.form,
      html: analysis.canonicalHtml,
    })),
  };
  const scaleLab: LabState = {
    schema: 'genealogy-lab-state-v1',
    batchId: scaleResult.batchId,
    count: scaleResult.acceptedCount,
    fragments: scaleResult.accepted.map((analysis) => ({
      id: analysis.input.id,
      lineageId: analysis.input.lineageId,
      ancestorBranch: analysis.input.ancestorBranch,
      form: analysis.input.form,
      html: analysis.canonicalHtml,
    })),
  };

  writeJson(resolve(root, 'web/generated/public-state.json'), publicState);
  writeJson(resolve(root, 'web/generated/lab-state-400.json'), baseLab);
  writeJson(resolve(root, 'web/generated/lab-state-1200.json'), scaleLab);
  writeJson(resolve(root, 'artifacts/core-comparison-400.json'), baseReport);
  writeJson(resolve(root, 'artifacts/core-comparison-1200.json'), scaleReport);
  return { baseResult, scaleResult, baseReport, scaleReport };
}
