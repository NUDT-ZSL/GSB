import type { ScenarioConfig } from "../scenario-config";
import type { OverviewData, RecoveryBundle } from "../types";
import { DashboardStore } from "./dashboard-store";
import { SyncLogStore } from "../lib/sync-log";
import { kvGet, kvSet } from "../lib/idb";

interface CachedSnapshot {
  savedAt: string;
  overview: OverviewData;
}

export type ConnectionState = "booting" | "ready" | "degraded" | "syncing";

export interface EngineStatus {
  state: ConnectionState;
  scenarioId: string;
  revision: number;
  lastSuccessAt: string | null;
  lastSuccessServerTime: string | null;
  degradedStartedAt: string | null;
  degradedReason: string | null;
  recoveryCount: number;
  lastRecoveryAppliedMs: number;
  lastRecoveryCutoffMs: number;
}

export interface RecoveryEventDetail {
  bundle: RecoveryBundle;
  outageMs: number;
  appliedMs: number;
  result: ReturnType<DashboardStore["applyRecovery"]>;
  completedAt: number;
}

export class SyncEngine {
  readonly store: DashboardStore;
  readonly logs = new SyncLogStore();
  status: EngineStatus;

  private recovering = false;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private pollTimer: ReturnType<typeof setInterval> | null = null;
  private detailsPromise: Promise<void> | null = null;
  private simulatedUntil = 0;
  private simulatedResolve: (() => void) | null = null;

  constructor(
    private readonly config: ScenarioConfig,
    private readonly emit: (event: "status" | "recovery", detail?: RecoveryEventDetail) => void
  ) {
    this.store = new DashboardStore(config.id);
    this.status = {
      state: "booting",
      scenarioId: config.id,
      revision: 0,
      lastSuccessAt: null,
      lastSuccessServerTime: null,
      degradedStartedAt: null,
      degradedReason: null,
      recoveryCount: 0,
      lastRecoveryAppliedMs: 0,
      lastRecoveryCutoffMs: 0
    };
  }

  async start(): Promise<OverviewData> {
    await this.logs.load();
    let overview: OverviewData;
    let cachedSavedAt: string | null = null;
    try {
      overview = await this.fetchJson<OverviewData>(this.config.overviewUrl, "initial");
    } catch (error) {
      const cached = await kvGet<CachedSnapshot>(`snapshot:${this.config.id}`);
      if (!cached?.overview) throw error;
      overview = cached.overview;
      cachedSavedAt = cached.savedAt;
      await this.logs.append({
        kind: "info",
        at: new Date().toISOString(),
        message: "首次拉取失败，改用 IndexedDB 中最近一次成功同步快照启动"
      });
    }
    this.store.loadOverview(overview);
    this.status.revision = overview.revision;
    this.status.lastSuccessAt = cachedSavedAt ?? new Date().toISOString();
    this.status.lastSuccessServerTime = overview.serverTime;
    if (!cachedSavedAt) {
      await this.logs.append({
        kind: "success",
        at: this.status.lastSuccessAt,
        message: `首次成功同步 ${overview.scenarioId} 快照 revision ${overview.revision}`,
        anchor: "last-success",
        data: { trails: overview.trails.length, lifts: overview.lifts.length, alerts: overview.alerts.length }
      });
      this.persistSnapshot(overview.revision, overview.serverTime);
    }
    this.setState(cachedSavedAt ? "degraded" : "ready");

    window.addEventListener("offline", () => this.markDegraded("browser-offline"));
    window.addEventListener("online", () => {
      if (this.status.state === "degraded") void this.recoverFromOutage("browser-online");
    });
    this.pollTimer = setInterval(() => {
      if (typeof navigator !== "undefined" && navigator.onLine === false) {
        this.markDegraded("navigator-offline-poll");
      } else if (this.status.state === "degraded" && Date.now() > this.simulatedUntil) {
        void this.recoverFromOutage("connectivity-poll");
      }
    }, 200);
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible" && this.status.state === "degraded") {
        void this.recoverFromOutage("visibility-visible");
      }
    });

    if (cachedSavedAt) {
      this.status.degradedStartedAt = new Date().toISOString();
      this.status.degradedReason = "offline-bootstrap-indexeddb";
      await this.logs.append({
        kind: "degraded-start",
        at: this.status.degradedStartedAt,
        intervalId: this.intervalId(),
        message: "页面在断连状态下启动，保留 IndexedDB 最近成功同步口径",
        data: { lastSuccessAt: cachedSavedAt }
      });
      this.emit("status");
    }

    return overview;
  }

  private persistSnapshot(revision: number, serverTime: string): void {
    const overview: OverviewData = {
      schemaVersion: 1,
      scenarioId: this.config.id,
      revision,
      generatedAt: serverTime,
      serverTime,
      zones: this.store.zones,
      trails: this.store.getTrails(),
      lifts: this.store.getLifts(),
      alerts: this.store.getAlerts()
    };
    void kvSet(`snapshot:${this.config.id}`, { savedAt: new Date().toISOString(), overview } satisfies CachedSnapshot).catch(() => undefined);
  }

  loadDetails(): Promise<void> {
    if (this.detailsPromise) return this.detailsPromise;
    this.detailsPromise = this.fetchJson<{ details: Parameters<DashboardStore["loadDetails"]>[0] }>(this.config.detailsUrl, "details")
      .then((payload) => {
        this.store.loadDetails(payload.details);
      })
      .catch(() => {
        this.detailsPromise = null;
      });
    return this.detailsPromise;
  }

  markDegraded(reason: string): void {
    if (this.status.state === "degraded" || this.status.state === "syncing") return;
    this.setState("degraded");
    this.status.degradedStartedAt = new Date().toISOString();
    this.status.degradedReason = reason;
    void this.logs.append({
      kind: "degraded-start",
      at: this.status.degradedStartedAt,
      intervalId: this.intervalId(),
      message: `链路降级开始：${reason}；画面保留上次成功同步口径`,
      data: { lastSuccessAt: this.status.lastSuccessAt, reason }
    });
    this.emit("status");
  }

  async recoverFromOutage(reason: string): Promise<RecoveryEventDetail | null> {
    if (this.recovering) return null;
    if (this.status.state !== "degraded" && Date.now() <= this.simulatedUntil) {
      this.markDegraded("simulated-outage");
    }
    if (this.status.state !== "degraded") return null;

    this.recovering = true;
    this.setState("syncing");
    const startedAt = this.status.degradedStartedAt ? Date.parse(this.status.degradedStartedAt) : Date.now();
    const recoveryStartedAt = performance.now();
    const intervalId = this.intervalId();
    try {
      const outageMs = Math.max(0, Date.now() - startedAt);
      const url = `${this.config.recoveryUrl}?since=${this.status.revision}&outageMs=${Math.round(outageMs)}`;
      const bundle = await this.fetchJson<RecoveryBundle>(url, "recovery");
      const applyStartedAt = performance.now();
      const result = this.store.applyRecovery(bundle, outageMs);
      const appliedMs = performance.now() - applyStartedAt;
      const completedAt = performance.now();

      this.status.revision = bundle.revision;
      this.status.lastSuccessAt = new Date().toISOString();
      this.status.lastSuccessServerTime = bundle.serverTime;
      this.status.lastRecoveryAppliedMs = appliedMs;
      this.status.lastRecoveryCutoffMs = result.cutoffMs;
      this.status.recoveryCount = this.store.recoveryCount;
      this.status.degradedStartedAt = null;
      this.status.degradedReason = null;
      this.setState("ready");
      this.persistSnapshot(bundle.revision, bundle.serverTime);

      void this.logs.append({
        kind: "success",
        at: this.status.lastSuccessAt,
        intervalId,
        message: `恢复后成功同步 revision ${bundle.revision}：新增告警 ${result.newAlertIds.length}，重复投递 ${result.duplicateDeliveries}`,
        anchor: "last-success",
        data: {
          reason,
          outageMs: Math.round(outageMs),
          appliedMs: Math.round(appliedMs),
          recovery: result
        }
      }).catch(() => undefined);
      void this.logs.append({
        kind: "degraded-end",
        at: new Date().toISOString(),
        intervalId,
        durationMs: Math.round(outageMs),
        message: `降级区间收束，持续 ${Math.round(outageMs)} ms，恢复原因：${reason}`,
        anchor: "last-recovery",
        data: { recoveryAppliedMs: Math.round(appliedMs), recoveryWallMs: Math.round(performance.now() - recoveryStartedAt) }
      }).then(() => this.emit("status")).catch(() => undefined);

      const detail: RecoveryEventDetail = { bundle, outageMs, appliedMs, result, completedAt };
      this.emit("recovery", detail);
      if (this.simulatedResolve) {
        const resolve = this.simulatedResolve;
        this.simulatedResolve = null;
        resolve();
      }
      return detail;
    } catch (error) {
      await this.logs.append({
        kind: "error",
        at: new Date().toISOString(),
        intervalId,
        message: `恢复同步失败：${error instanceof Error ? error.message : String(error)}`,
        data: { reason }
      });
      this.setState("degraded");
      this.scheduleRetry();
      this.emit("status");
      return null;
    } finally {
      this.recovering = false;
    }
  }

  async manualSync(): Promise<RecoveryEventDetail | null> {
    if (this.status.state === "degraded") return this.recoverFromOutage("manual-button");
    this.setState("syncing");
    try {
      const bundle = await this.fetchJson<RecoveryBundle>(this.config.recoveryUrl, "recovery");
      const result = this.store.applyRecovery(bundle, bundle.horizonMs);
      this.status.revision = bundle.revision;
      this.status.lastSuccessAt = new Date().toISOString();
      this.status.lastSuccessServerTime = bundle.serverTime;
      this.status.recoveryCount = this.store.recoveryCount;
      this.setState("ready");
      this.persistSnapshot(bundle.revision, bundle.serverTime);
      await this.logs.append({
        kind: "success", at: new Date().toISOString(),
        message: `手动同步 revision ${bundle.revision}`, anchor: "last-success", data: { recovery: result }
      });
      const detail: RecoveryEventDetail = { bundle, outageMs: 0, appliedMs: 0, result, completedAt: performance.now() };
      this.emit("recovery", detail);
      this.emit("status");
      return detail;
    } catch (error) {
      this.setState("ready");
      await this.logs.append({ kind: "error", at: new Date().toISOString(), message: `手动同步失败：${String(error)}` });
      this.emit("status");
      throw error;
    }
  }

  simulateOutage(durationMs: number): Promise<void> {
    if (this.status.state === "degraded") return Promise.resolve();
    this.simulatedUntil = Date.now() + durationMs;
    this.markDegraded("page-simulation");
    return new Promise((resolve) => {
      this.simulatedResolve = resolve;
      setTimeout(() => {
        if (this.status.state === "degraded") void this.recoverFromOutage("simulation-timer");
        else {
          this.simulatedResolve = null;
          resolve();
        }
      }, durationMs);
    });
  }

  dispose(): void {
    if (this.pollTimer) clearInterval(this.pollTimer);
    if (this.retryTimer) clearTimeout(this.retryTimer);
  }

  private scheduleRetry(): void {
    if (this.retryTimer) clearTimeout(this.retryTimer);
    this.retryTimer = setTimeout(() => {
      if (navigator.onLine) void this.recoverFromOutage("retry-backoff");
    }, 250);
  }

  private setState(state: ConnectionState): void {
    this.status.state = state;
    document.documentElement.dataset.connectionState = state;
  }

  private intervalId(): string {
    return `interval-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
  }

  private async fetchJson<T>(url: string, kind: "initial" | "details" | "recovery"): Promise<T> {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), kind === "recovery" ? 8_000 : 10_000);
    try {
      const response = await fetch(url, {
        signal: controller.signal,
        cache: "no-cache",
        headers: { "X-Ski-Request": kind }
      });
      if (!response.ok) throw new Error(`HTTP ${response.status} for ${url}`);
      return (await response.json()) as T;
    } finally {
      clearTimeout(timeout);
    }
  }
}
