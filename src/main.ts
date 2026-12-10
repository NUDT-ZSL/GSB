import "./styles.css";
import { resolveScenarioId, SCENARIOS } from "./scenario-config";
import { ResourceAudit } from "./lib/resource-audit";
import { SyncEngine } from "./core/sync-engine";
import { Workbench } from "./core/workbench";
import { Renderer } from "./ui/renderer";

const searchParams = new URLSearchParams(window.location.search);
const scenarioId = resolveScenarioId(searchParams.get("scenario"));
const config = SCENARIOS[scenarioId];
document.documentElement.lang = "zh-CN";
document.title = `${config.label} · 雪场运营调度看板`;

const audit = new ResourceAudit(new Set([config.overviewUrl]));
audit.start();

const workbench = new Workbench(scenarioId);
let renderer: Renderer | null = null;
let bootstrapPromise: Promise<void> = Promise.resolve();

const announcer = document.querySelector<HTMLDivElement>("#announcer")!;
const drawer = document.querySelector<HTMLElement>("#sync-drawer")!;

function openSyncDrawer(): void {
  drawer.hidden = false;
  renderer?.renderSyncLog();
  const summary = document.querySelector<HTMLElement>("#sync-log-summary");
  if (summary) {
    const report = engine.logs.report();
    summary.textContent = `留存 ${report.count}/${report.maxEntries} 条 · ${(report.bytes / 1024).toFixed(1)} KiB / 8 MiB · 最近成功同步${report.latestSuccessId ? "已保留" : "缺失"} · 最近恢复${report.latestRecoveryId ? "已保留" : "暂无"}`;
  }
}

function closeSyncDrawer(): void {
  drawer.hidden = true;
}

const engine = new SyncEngine(config, (event, detail) => {
  if (!renderer) return;
  if (event === "recovery" && detail) {
    const recoveryRenderStartedAt = performance.now();
    renderer.renderAll();
    const recoveryRenderMs = performance.now() - recoveryRenderStartedAt;
    const html = document.documentElement;
    html.dataset.recoveryReady = "true";
    html.dataset.recoveryCount = String(engine.status.recoveryCount);
    html.dataset.recoveryCompletedAt = new Date().toISOString();
    html.dataset.recoveryRenderMs = recoveryRenderMs.toFixed(2);
    const newTitles = detail.result.newAlertIds
      .map((id) => engine.store.getAlert(id)?.title ?? id)
      .filter(Boolean)
      .join("；");
    if (newTitles) announcer.textContent = `恢复同步后新增告警 ${detail.result.newAlertIds.length} 条：${newTitles}`;
    window.dispatchEvent(new CustomEvent("ski:recovery-applied", { detail }));
  } else {
    renderer.renderStatus();
    renderer.renderSyncLog();
  }
});

renderer = new Renderer(engine, workbench);

const scenarioSelect = document.querySelector<HTMLSelectElement>("#scenario-select")!;
scenarioSelect.value = scenarioId;
scenarioSelect.addEventListener("change", () => {
  window.location.assign(`/?scenario=${encodeURIComponent(scenarioSelect.value)}`);
});

const searchInput = document.querySelector<HTMLInputElement>("#trail-search")!;
searchInput.addEventListener("input", () => {
  workbench.setFilter({ query: searchInput.value });
  renderer?.renderTrails();
});

const statusSelect = document.querySelector<HTMLSelectElement>("#filter-status")!;
statusSelect.addEventListener("change", () => {
  workbench.setFilter({ status: statusSelect.value });
  renderer?.renderTrails();
});

const zoneSelect = document.querySelector<HTMLSelectElement>("#filter-zone")!;
zoneSelect.addEventListener("change", () => {
  workbench.setFilter({ zone: zoneSelect.value });
  renderer?.renderTrails();
});

const difficultySelect = document.querySelector<HTMLSelectElement>("#filter-difficulty")!;
difficultySelect.addEventListener("change", () => {
  workbench.setFilter({ difficulty: difficultySelect.value });
  renderer?.renderTrails();
});

document.querySelector("#filter-reset")!.addEventListener("click", () => {
  workbench.resetFilters();
  searchInput.value = "";
  statusSelect.value = "all";
  zoneSelect.value = "all";
  difficultySelect.value = "all";
  renderer?.renderTrails();
});

document.querySelector("#sync-log-open")!.addEventListener("click", openSyncDrawer);
document.querySelector("#sync-log-close")!.addEventListener("click", closeSyncDrawer);
document.querySelector("#sync-drawer-backdrop")!.addEventListener("click", closeSyncDrawer);
window.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !drawer.hidden) closeSyncDrawer();
});

document.querySelector("#sync-now")!.addEventListener("click", async (event) => {
  const button = event.currentTarget as HTMLButtonElement;
  button.disabled = true;
  try {
    await engine.manualSync();
  } catch {
    // The engine records the failure in the sync ledger and keeps the current snapshot.
  } finally {
    button.disabled = false;
  }
});

document.querySelector("#trail-list")!.addEventListener("click", (event) => {
  const target = event.target as Element;
  const button = target.closest<HTMLElement>('[data-action="expand-trail"]');
  if (!button || !button.dataset.trailId) return;
  workbench.toggle(button.dataset.trailId);
  renderer?.renderTrails();
  renderer?.renderDetail();
});

document.addEventListener("click", (event) => {
  const target = event.target as Element;
  const resetButton = target.closest<HTMLElement>('[data-action="reset-filters"]');
  if (resetButton) {
    workbench.resetFilters();
    searchInput.value = "";
    statusSelect.value = "all";
    zoneSelect.value = "all";
    difficultySelect.value = "all";
    renderer?.renderTrails();
    return;
  }

  const trailAction = target.closest<HTMLElement>('[data-action="open-trail"]');
  if (trailAction?.dataset.trailId) {
    workbench.expand(trailAction.dataset.trailId);
    renderer?.renderTrails();
    renderer?.renderDetail();
    document.querySelector("#trail-detail")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
    return;
  }

  const liftAction = target.closest<HTMLElement>('[data-action="focus-lift"]');
  if (liftAction?.dataset.liftId) {
    renderer?.focusLift(liftAction.dataset.liftId);
    return;
  }

  const zoneAction = target.closest<HTMLElement>('[data-action="filter-zone"]');
  if (zoneAction?.dataset.zone) {
    workbench.setFilter({ zone: zoneAction.dataset.zone });
    zoneSelect.value = zoneAction.dataset.zone;
    renderer?.renderTrails();
    document.querySelector("#trail-list-scroll")?.scrollIntoView({ behavior: "smooth", block: "start" });
    return;
  }

  const alertAction = target.closest<HTMLElement>('[data-action="open-alert"]');
  if (alertAction?.dataset.alertId) {
    const card = document.querySelector<HTMLElement>(`[data-alert-id="${CSS.escape(alertAction.dataset.alertId)}"]`);
    card?.classList.add("is-highlighted");
    card?.scrollIntoView({ behavior: "smooth", block: "center" });
    window.setTimeout(() => card?.classList.remove("is-highlighted"), 1400);
  }
});

const api = {
  scenarioId,
  ready: () => bootstrapPromise,
  getState: () => ({
    ...engine.status,
    filters: { ...workbench.filters },
    expandedId: workbench.expandedId,
    store: engine.store.snapshot(),
      lastApplyResult: engine.store.lastResult,
    logs: engine.logs.list(),
    logReport: engine.logs.report()
  }),
  getAudit: () => audit.report(),
  getConsistency: () => renderer?.getConsistencyReport() ?? null,
  applyFilter: (patch: Partial<Workbench["filters"]>) => renderer?.measureFilter(patch),
  expandTrail: (trailId: string) => renderer?.measureExpand(trailId),
  waitForDetails: async () => {
    await engine.loadDetails();
    renderer?.renderDetail();
  },
  simulateOutage: (durationMs: number) => engine.simulateOutage(durationMs),
  seedSyncLogs: (count: number) => engine.logs.seedRetention(count),
  openSyncDrawer,
  closeSyncDrawer,
  getServiceWorker: async () => (navigator.serviceWorker ? navigator.serviceWorker.getRegistration() : null)
};

(window as unknown as { __SKI__: typeof api }).__SKI__ = api;

async function bootstrap(): Promise<void> {
  try {
    await workbench.restore();
    renderer?.initFilters();
    await engine.start();
    renderer?.initFilters();
    renderer?.renderAll();
    audit.markReady(performance.now());
    const html = document.documentElement;
    html.dataset.appReady = "true";
    html.dataset.firstRenderAt = String(performance.now());
    html.dataset.skiApiReady = "true";

    const summary = document.querySelector<HTMLElement>("#sync-log-summary");
    if (summary) {
      const report = engine.logs.report();
      summary.textContent = `留存 ${report.count}/${report.maxEntries} 条 · ${(report.bytes / 1024).toFixed(1)} KiB / 8 MiB · 锚点 ${report.latestSuccessId ? "已保留最近成功同步" : "暂无"}、${report.latestRecoveryId ? "最近恢复" : "暂无恢复区间"}`;
    }

    if ("serviceWorker" in navigator) {
      window.setTimeout(() => {
        navigator.serviceWorker.register("/sw.js").then(() => {
          document.documentElement.dataset.swRegistered = "true";
        }).catch(() => {
          document.documentElement.dataset.swRegistered = "failed";
        });
      }, 250);
    }

    void engine.loadDetails().then(() => {
      renderer?.renderDetail();
      const currentSummary = document.querySelector<HTMLElement>("#sync-log-summary");
      if (currentSummary) {
        const report = engine.logs.report();
        currentSummary.textContent = `留存 ${report.count}/${report.maxEntries} 条 · ${(report.bytes / 1024).toFixed(1)} KiB / 8 MiB`;
      }
    });
  } catch (error) {
    document.documentElement.dataset.appReady = "error";
    const list = document.querySelector<HTMLElement>("#trail-list");
    if (list) list.innerHTML = `<li class="empty-state">看板初始化失败：${String(error)}</li>`;
    throw error;
  }
}

bootstrapPromise = bootstrap();
