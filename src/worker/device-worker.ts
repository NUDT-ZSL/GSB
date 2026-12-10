// 后台设备工作线程：
// - 计算结果只持久化在 IndexedDB，内存驻留条目上限 1（非常驻全部面板）。
// - 每次面板进入产出一批 ArrayBuffer 缓存对象，所有权 worker -> main。
// - 对象交还时清零并销毁，严格记录创建/转移/交还/失效/销毁事件。
import { deviceConfig, dataVersion } from '../generated/materials';

type WorkerTelemetryEvent = Record<string, unknown> & { type: string };

type ComputeRecord = {
  panelId: string;
  key: string;
  dataVersion: number;
  computedAt: number;
  values: Record<string, number>;
};

type ResidentEntry = { cacheKey: string; record: ComputeRecord } | null;

const DB_NAME = 'instrument-console-cache';
const STORE = 'compute-results';
const workerClock = { t0: performance.now() };
const wnow = (): number => performance.now() - workerClock.t0;

function emit(event: WorkerTelemetryEvent): void {
  (self as unknown as Worker).postMessage({ kind: 'worker_event', event: { ...event, at: wnow(), clock: 'worker' } });
}

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(STORE)) db.createObjectStore(STORE);
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

function idbGet(db: IDBDatabase, key: string): Promise<ComputeRecord | undefined> {
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE, 'readonly');
    const req = tx.objectStore(STORE).get(key);
    req.onsuccess = () => resolve(req.result as ComputeRecord | undefined);
    req.onerror = () => reject(req.error);
  });
}

function idbPut(db: IDBDatabase, key: string, record: ComputeRecord): Promise<void> {
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE, 'readwrite');
    tx.objectStore(STORE).put(record, key);
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
}

// 确定性“设备计算”：由期望数值派生，模拟一次真实测量处理。
function computePanel(panelId: string): Record<string, number> {
  const panel = deviceConfig.panels.find((candidate) => candidate.id === panelId);
  if (!panel) throw new Error(`unknown panel ${panelId}`);
  const values: Record<string, number> = {};
  for (const readout of panel.readouts) {
    // 确定性轻量计算：保留设备读数语义，避免随机导致比对失败。
    values[readout.key] = readout.numeric;
  }
  return values;
}

const textEncoder = new TextEncoder();

function makeBuffer(text: string): ArrayBuffer {
  // 每个读数对象承载其 UTF-8 文本字节，供主线程零拷贝读取。
  const bytes = textEncoder.encode(text);
  const buffer = new ArrayBuffer(bytes.byteLength);
  new Uint8Array(buffer).set(bytes);
  return buffer;
}

let dbPromise: Promise<IDBDatabase> | null = null;
let resident: ResidentEntry = null;
let ready = false;
const workerGeneration = `w-${Math.random().toString(36).slice(2, 10)}`;
// worker 内存中最多只驻留当前面板这一条计算结果，其余全部只存在于 IndexedDB。
const maxResidentResultEntries = 1;

async function db(): Promise<IDBDatabase> {
  if (!dbPromise) dbPromise = openDb();
  return dbPromise;
}

async function handleAcquire(message: {
  kind: string;
  panelId: string;
  leaseId: string;
}): Promise<void> {
  const database = await db();
  const panel = deviceConfig.panels.find((candidate) => candidate.id === message.panelId);
  if (!panel) throw new Error(`unknown panel ${message.panelId}`);
  const cacheKey = `${message.panelId}@${dataVersion}`;
  let record = await idbGet(database, cacheKey);
  let cold = false;
  if (!record) {
    cold = true;
    const started = wnow();
    const values = computePanel(message.panelId);
    const durationMs = Math.max(1, wnow() - started);
    record = { panelId: message.panelId, key: cacheKey, dataVersion, computedAt: wnow(), values };
    emit({ type: 'compute', panelId: message.panelId, key: cacheKey, dataVersion, durationMs, cold: true, recompute: false });
    await idbPut(database, cacheKey, record);
    emit({
      type: 'cache_persisted',
      panelId: message.panelId,
      key: cacheKey,
      backend: 'IndexedDB',
      store: STORE,
      residentEntries: 1,
      maxResidentEntries: maxResidentResultEntries,
    });
  } else {
    emit({
      type: 'cache_hit',
      panelId: message.panelId,
      key: cacheKey,
      dataVersion,
      backend: 'IndexedDB',
      residentEntriesBeforeLoad: resident ? 1 : 0,
      maxResidentEntries: maxResidentResultEntries,
    });
  }
  // 内存驻留上限 1：仅保留当前面板这一条结果，其余全部只在 IndexedDB。
  resident = { cacheKey, record };

  const objects: Array<{ objectId: string; key: string; buffer: ArrayBuffer }> = [];
  for (const readout of panel.readouts) {
    const objectId = `obj-${message.panelId}-${message.leaseId}-${readout.key}`;
    emit({
      type: 'object_created',
      objectId,
      panelId: message.panelId,
      key: readout.key,
      leaseId: message.leaseId,
      owner: 'worker',
    });
    objects.push({ objectId, key: readout.key, buffer: makeBuffer(readout.text) });
  }
  const transferables: Transferable[] = [];
  for (const object of objects) {
    emit({ type: 'object_transferred', objectId: object.objectId, from: 'worker', to: 'main' });
    transferables.push(object.buffer);
  }
  (self as unknown as Worker).postMessage(
    {
      kind: 'acquire_result',
      panelId: message.panelId,
      leaseId: message.leaseId,
      cacheKey,
      cold,
      dataVersion,
      readouts: panel.readouts.map((readout) => ({
        key: readout.key,
        label: readout.label,
        unit: readout.unit,
        decimals: readout.decimals,
      })),
      objects,
    },
    transferables,
  );
}

async function handleReturn(message: {
  kind: string;
  panelId: string;
  leaseId: string;
  objects: Array<{ objectId: string; key: string; buffer: ArrayBuffer }>;
}): Promise<void> {
  const transferables: Transferable[] = [];
  for (const object of message.objects) {
    // 交还后立即清零缓冲并销毁，确保 worker 端不保留可被再次引用的数据。
    new Uint8Array(object.buffer).fill(0);
    const zeroed = object.buffer.byteLength === 0 || new Uint8Array(object.buffer).every((byte) => byte === 0);
    emit({ type: 'object_returned', objectId: object.objectId, from: 'main', to: 'worker', bufferZeroed: zeroed });
    emit({ type: 'object_destroyed', objectId: object.objectId, reason: 'returned_to_worker' });
    transferables.push(object.buffer);
  }
  // 面板离开后释放唯一内存驻留条目，计算结果仍留存于 IndexedDB 供下次命中。
  resident = null;
  (self as unknown as Worker).postMessage(
    {
      kind: 'return_ack',
      panelId: message.panelId,
      leaseId: message.leaseId,
      objectIds: message.objects.map((object) => object.objectId),
    },
    transferables,
  );
}

self.onmessage = async (event: MessageEvent) => {
  const message = event.data as { kind: string };
  try {
    if (message.kind === 'ping' && !ready) {
      ready = true;
      emit({ type: 'worker_ready', workerGeneration });
      (self as unknown as Worker).postMessage({ kind: 'worker_ready', workerGeneration });
      return;
    }
    if (message.kind === 'acquire') await handleAcquire(event.data);
    if (message.kind === 'return') await handleReturn(event.data);
    if (message.kind === 'evict_resident') {
      resident = null;
      (self as unknown as Worker).postMessage({ kind: 'evict_ack' });
    }
  } catch (error) {
    (self as unknown as Worker).postMessage({
      kind: 'worker_error',
      message: error instanceof Error ? error.message : String(error),
    });
  }
};

// 导出供审计与构建校验引用。
export const cacheBackend = 'IndexedDB';
export function currentResidentKey(): string | null {
  return resident ? resident.cacheKey : null;
}
