import { Worker } from 'node:worker_threads';
import { availableParallelism } from 'node:os';
import type { BatchResult, FragmentAnalysis, FragmentBatch, FragmentInput } from './types.js';
import { assembleBatchResult } from './pipeline.js';

interface PendingTask {
  resolve: (analyses: FragmentAnalysis[]) => void;
  reject: (error: Error) => void;
  workerIndex: number;
}

interface WorkerResultMessage {
  type: 'chunk-result' | 'chunk-error';
  taskId: number;
  analyses?: FragmentAnalysis[];
  error?: { name: string; message: string; stack?: string };
}

export class ParallelBatchRunner {
  private readonly workers: Worker[] = [];
  private readonly pending = new Map<number, PendingTask>();
  private nextTaskId = 1;

  constructor(private readonly workerCount: number) {
    for (let index = 0; index < workerCount; index += 1) {
      const worker = new Worker(new URL('./batch-worker.js', import.meta.url));
      worker.on('message', (message: WorkerResultMessage) => {
        const pending = this.pending.get(message.taskId);
        if (!pending) return;
        this.pending.delete(message.taskId);
        if (message.type === 'chunk-result' && message.analyses) {
          pending.resolve(message.analyses);
        } else {
          pending.reject(new Error(message.error?.message ?? 'worker chunk failed'));
        }
      });
      worker.on('error', (error) => {
        for (const [taskId, pending] of this.pending) {
          if (pending.workerIndex === index) {
            this.pending.delete(taskId);
            pending.reject(error);
          }
        }
      });
      this.workers.push(worker);
    }
  }

  get size(): number {
    return this.workers.length;
  }

  async run(batch: FragmentBatch): Promise<BatchResult> {
    const workerCount = Math.min(this.workerCount, Math.max(1, batch.fragments.length));
    const chunks: FragmentInput[][] = Array.from({ length: workerCount }, () => []);
    batch.fragments.forEach((fragment, index) => {
      chunks[index % workerCount].push(fragment);
    });
    const chunkResults = await Promise.all(chunks.map((chunk, workerIndex) => this.send(workerIndex, chunk)));
    const analyses = chunkResults.flat();
    if (analyses.length !== batch.fragments.length) {
      throw new Error(`parallel batch returned ${analyses.length} analyses for ${batch.fragments.length} fragments`);
    }
    return assembleBatchResult(batch, analyses);
  }

  private send(workerIndex: number, fragments: FragmentInput[]): Promise<FragmentAnalysis[]> {
    const taskId = this.nextTaskId += 1;
    const worker = this.workers[workerIndex % this.workers.length];
    return new Promise<FragmentAnalysis[]>((resolve, reject) => {
      this.pending.set(taskId, { resolve, reject, workerIndex });
      worker.postMessage({ type: 'process-chunk', taskId, fragments });
    });
  }

  async close(): Promise<void> {
    await Promise.all(this.workers.map((worker) => worker.terminate()));
    this.pending.clear();
  }
}

export function recommendedWorkerCount(scale: 1 | 3): number {
  const cpu = availableParallelism();
  if (scale === 3) return Math.min(8, Math.max(2, cpu - 2));
  return Math.min(4, Math.max(2, cpu - 2));
}
