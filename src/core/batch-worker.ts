import { parentPort } from 'node:worker_threads';
import { analyzeFragment } from './pipeline.js';
import type { FragmentAnalysis, FragmentInput } from './types.js';

interface WorkerMessage {
  type: 'process-chunk';
  taskId: number;
  fragments: FragmentInput[];
}

function toWire(analysis: FragmentAnalysis): Omit<FragmentAnalysis, 'parse'> {
  const { parse: _parse, ...wire } = analysis;
  return wire;
}

if (!parentPort) {
  throw new Error('batch-worker must be started as a worker thread');
}

parentPort.on('message', (message: WorkerMessage) => {
  if (message.type !== 'process-chunk') return;
  try {
    const analyses = message.fragments.map((fragment) => toWire(analyzeFragment(fragment)));
    parentPort?.postMessage({ type: 'chunk-result', taskId: message.taskId, analyses });
  } catch (error) {
    parentPort?.postMessage({
      type: 'chunk-error',
      taskId: message.taskId,
      error: error instanceof Error ? { name: error.name, message: error.message, stack: error.stack } : String(error),
    });
  }
});
