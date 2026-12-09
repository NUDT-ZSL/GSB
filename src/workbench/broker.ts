import type { CoreDataset } from "../types";
import { BUILD_ID } from "../build-info.generated";

const CHANNEL_NAME = "sorting-center-multitab-workbench-v3";
const CORE_LOCK_NAME = "sorting-center-core-short-lock-v3";
const CHART_LEADER_LOCK_NAME = "sorting-center-chart-leader-lock-v3";
const CORE_CACHE_KEY = `sorting-center:core:${BUILD_ID}`;

export const CHART_RENDERER_VERSION = "dispatch-chart-svg-v3";

export type ChartHandler = (request: { requestId: string; tabId: string; batchId: string }) => Promise<string>;
export type BrokerEventEmitter = (type: string, payload?: Record<string, unknown>) => void;

interface CoreCacheEnvelope {
  buildId: string;
  core: CoreDataset;
  cachedAt: string;
}

interface ChartRequestMessage {
  kind: "chart-request";
  requestId: string;
  tabId: string;
  batchId: string;
  buildId: string;
}

interface ChartResultMessage {
  kind: "chart-result";
  requestId: string;
  ok: boolean;
  svg?: string;
  error?: string;
  rendererVersion: string;
  buildId: string;
}

type BrokerMessage =
  | { kind: "core-data"; sourceTabId: string; core: CoreDataset; buildId: string }
  | { kind: "chart-leader-announce"; leaderTabId: string; buildId: string }
  | ChartRequestMessage
  | ChartResultMessage;

function readJsonCache<T>(key: string): T | null {
  try {
    const raw = window.localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : null;
  } catch {
    return null;
  }
}

function writeJsonCache(key: string, value: unknown): boolean {
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
    return true;
  } catch {
    return false;
  }
}

const wait = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));

interface PendingChart {
  resolve: (svg: string) => void;
  reject: (error: Error) => void;
  timer: ReturnType<typeof setTimeout>;
}

export class WorkbenchBroker {
  readonly tabId: string;
  readonly channel: BroadcastChannel;
  role: "candidate" | "leader" | "follower" | "cache" = "candidate";
  chartRole: "candidate" | "leader" | "follower" = "candidate";
  leaderTabId: string | null = null;
  chartLeaderTabId: string | null = null;
  core: CoreDataset | null = null;

  private readonly corePromise: Promise<CoreDataset>;
  private resolveCore!: (core: CoreDataset) => void;
  private rejectCore!: (error: Error) => void;
  private readonly pendingCharts = new Map<string, PendingChart>();
  private chartHandler: ChartHandler | null = null;
  private readonly emitEvent: BrokerEventEmitter;

  constructor(tabId: string, emitEvent: BrokerEventEmitter = () => undefined) {
    this.tabId = tabId;
    this.emitEvent = emitEvent;
    this.corePromise = new Promise<CoreDataset>((resolve, reject) => {
      this.resolveCore = resolve;
      this.rejectCore = reject;
    });
    this.channel = new BroadcastChannel(CHANNEL_NAME);
    this.channel.onmessage = (event: MessageEvent<BrokerMessage>) => this.handleMessage(event.data);

    const cached = readJsonCache<CoreCacheEnvelope>(CORE_CACHE_KEY);
    if (cached && cached.buildId === BUILD_ID && cached.core?.batches?.length > 0) {
      this.acceptCore(cached.core, "local-storage-cache", { cache: true });
      this.role = "cache";
      this.leaderTabId = "local-storage-cache";
      this.emitEvent("shared-core-cache-hit", { tabId, cacheKey: CORE_CACHE_KEY, batchCount: cached.core.batches.length });
    } else {
      void this.coordinateCore();
    }

    void this.electChartLeader();
  }

  setChartHandler(handler: ChartHandler): void {
    this.chartHandler = handler;
  }

  whenCore(): Promise<CoreDataset> {
    return this.corePromise;
  }

  private post(message: BrokerMessage): void {
    this.channel.postMessage(message);
  }

  private acceptCore(core: CoreDataset, sourceTabId: string, meta: Record<string, unknown>): void {
    this.core = core;
    this.leaderTabId = sourceTabId;
    this.resolveCore(core);
    this.emitEvent("shared-core-ready", { sourceTabId, ...meta, batchCount: core.batches.length });
  }

  private async coordinateCore(): Promise<void> {
    try {
      if (typeof navigator === "undefined" || !("locks" in navigator)) {
        this.role = "leader";
        this.leaderTabId = this.tabId;
        await this.fetchAndPublishCore("no-web-locks");
        return;
      }

      let electedLeader = false;
      await navigator.locks.request(CORE_LOCK_NAME, { ifAvailable: true }, async (lock) => {
        if (!lock) return;
        electedLeader = true;
        this.role = "leader";
        this.leaderTabId = this.tabId;
        this.emitEvent("broker-role", { role: "leader", leaderTabId: this.tabId, lock: "core-short" });
        await this.fetchAndPublishCore("web-lock-leader");
      });

      if (electedLeader) return;

      this.role = "follower";
      this.emitEvent("broker-role", { role: "follower", localTabId: this.tabId });
      const timeout = wait(4000).then(() => null);
      const core = await Promise.race([this.corePromise, timeout]);
      if (core) return;
      this.emitEvent("core-follower-timeout-fallback", { tabId: this.tabId });
      this.role = "leader";
      this.leaderTabId = this.tabId;
      await this.fetchAndPublishCore("follower-timeout");
    } catch (error) {
      this.emitEvent("broker-core-error", { error: error instanceof Error ? error.message : String(error) });
      this.rejectCore(error instanceof Error ? error : new Error(String(error)));
    }
  }

  private async fetchAndPublishCore(reason: string): Promise<void> {
    const startedAt = performance.now();
    const url = `/data/batches.core.json?build=${encodeURIComponent(BUILD_ID)}&sourceTab=${encodeURIComponent(this.tabId)}`;
    const response = await fetch(url, { headers: { "X-Tab-Id": this.tabId }, cache: "default" });
    if (!response.ok) throw new Error(`共享批次数据加载失败: HTTP ${response.status}`);
    const core = (await response.json()) as CoreDataset;
    const cacheEnvelope: CoreCacheEnvelope = { buildId: BUILD_ID, core, cachedAt: new Date().toISOString() };
    writeJsonCache(CORE_CACHE_KEY, cacheEnvelope);
    this.acceptCore(core, this.tabId, { fetchPerfMs: performance.now() - startedAt, network: reason });
    this.post({ kind: "core-data", sourceTabId: this.tabId, core, buildId: BUILD_ID });
  }

  private async electChartLeader(): Promise<void> {
    try {
      if (typeof navigator === "undefined" || !("locks" in navigator)) {
        this.chartRole = "leader";
        this.chartLeaderTabId = this.tabId;
        this.post({ kind: "chart-leader-announce", leaderTabId: this.tabId, buildId: BUILD_ID });
        return;
      }
      await navigator.locks.request(CHART_LEADER_LOCK_NAME, async () => {
        this.chartRole = "leader";
        this.chartLeaderTabId = this.tabId;
        this.emitEvent("chart-broker-role", { role: "chart-leader", leaderTabId: this.tabId });
        this.post({ kind: "chart-leader-announce", leaderTabId: this.tabId, buildId: BUILD_ID });
        await new Promise<void>((resolve) => {
          window.addEventListener("pagehide", () => resolve(), { once: true });
        });
      });
    } catch (error) {
      this.emitEvent("chart-broker-lock-error", { error: error instanceof Error ? error.message : String(error) });
    }
  }

  private handleMessage(message: BrokerMessage | null | undefined): void {
    if (!message || message.buildId !== BUILD_ID) return;
    if (message.kind === "core-data") {
      if (message.sourceTabId === this.tabId) return;
      this.role = "follower";
      writeJsonCache(CORE_CACHE_KEY, { buildId: BUILD_ID, core: message.core, cachedAt: new Date().toISOString() } satisfies CoreCacheEnvelope);
      this.acceptCore(message.core, message.sourceTabId, { network: "broadcast-channel" });
      return;
    }
    if (message.kind === "chart-leader-announce") {
      if (message.leaderTabId !== this.tabId && this.chartRole === "candidate") this.chartRole = "follower";
      this.chartLeaderTabId = message.leaderTabId;
      this.emitEvent("chart-leader-announced", { chartLeaderTabId: message.leaderTabId, localTabId: this.tabId });
      return;
    }
    if (message.kind === "chart-request") {
      if (this.chartRole === "leader" && this.chartHandler) void this.handleChartRequest(message);
      return;
    }
    if (message.kind === "chart-result") {
      const pending = this.pendingCharts.get(message.requestId);
      if (!pending) return;
      clearTimeout(pending.timer);
      this.pendingCharts.delete(message.requestId);
      if (message.ok && message.svg) pending.resolve(message.svg);
      else pending.reject(new Error(message.error ?? "图表共享渲染失败"));
    }
  }

  private async handleChartRequest(message: ChartRequestMessage): Promise<void> {
    try {
      const svg = await this.chartHandler!({
        requestId: message.requestId,
        tabId: message.tabId,
        batchId: message.batchId
      });
      this.post({
        kind: "chart-result",
        requestId: message.requestId,
        ok: true,
        svg,
        rendererVersion: CHART_RENDERER_VERSION,
        buildId: BUILD_ID
      });
    } catch (error) {
      this.post({
        kind: "chart-result",
        requestId: message.requestId,
        ok: false,
        error: error instanceof Error ? error.message : String(error),
        rendererVersion: CHART_RENDERER_VERSION,
        buildId: BUILD_ID
      });
    }
  }

  private async waitForChartLeader(): Promise<void> {
    const deadline = Date.now() + 1500;
    while (!this.chartLeaderTabId && Date.now() < deadline) await wait(20);
  }

  async requestChartSvg(batchId: string): Promise<string> {
    await this.waitForChartLeader();
    if (this.chartRole === "leader" && this.chartHandler) {
      return this.chartHandler({ requestId: "local-chart", tabId: this.tabId, batchId });
    }
    const requestId = crypto.randomUUID();
    return new Promise<string>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pendingCharts.delete(requestId);
        reject(new Error("图表跨标签共享请求超时"));
      }, 6000);
      this.pendingCharts.set(requestId, { resolve, reject, timer });
      this.post({ kind: "chart-request", requestId, tabId: this.tabId, batchId, buildId: BUILD_ID });
    });
  }

  close(): void {
    this.channel.close();
    for (const pending of this.pendingCharts.values()) clearTimeout(pending.timer);
    this.pendingCharts.clear();
  }
}
