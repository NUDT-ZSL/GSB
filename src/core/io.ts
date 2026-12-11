import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import type { StyleBatchFile, StyleReferenceFile } from './types.js';

export function projectRoot(): string {
  return resolve(dirname(fileURLToPath(import.meta.url)), '../..');
}

export function readJson<T>(path: string): T {
  return JSON.parse(readFileSync(path, 'utf8')) as T;
}

export type BatchName = 'base' | 'release' | 'triple' | 'edge-whitespace' | 'edge-single-valid' | 'edge-single-bad';

export function batchFilePath(name: BatchName | string): string {
  const root = projectRoot();
  if (name.startsWith('edge-')) return resolve(root, `corpus/edge/${name}.json`);
  return resolve(root, `corpus/batches/style-batch-${name}.json`);
}

export function referenceFilePath(name: 'base' | 'release' | 'edge-whitespace' | 'edge-single-valid' | 'edge-single-bad'): string {
  const root = projectRoot();
  if (name.startsWith('edge-')) return resolve(root, `corpus/edge/edge-reference-${name.replace('edge-', '')}.json`);
  return resolve(root, `corpus/references/style-reference-${name}.json`);
}

export function sheetFilePath(name: 'base' | 'release' | 'triple'): string {
  return resolve(projectRoot(), `corpus/sheets/style-sheet-${name}.css`);
}

export function loadBatch(name: BatchName | string): StyleBatchFile {
  return readJson<StyleBatchFile>(batchFilePath(name));
}

export function loadReference(name: string): StyleReferenceFile {
  return readJson<StyleReferenceFile>(referenceFilePath(name as never));
}
