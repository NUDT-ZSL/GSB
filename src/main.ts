import "./styles.css";
import { BUILD_ID, SOURCE_FINGERPRINT } from "./build-info.generated";
import { createAuditHooks, getTabId, nextPaint, currentRoute } from "./audit";
import { WorkbenchBroker } from "./workbench/broker";
import {
  checkCriticalReadability,
  getBatch,
  sortTraceEvents,
  summarizeBatch
} from "./data/model";
import type { Batch, CoreDataset, RouteRole, TraceEvent } from "./types";

const ROLE_LABELS: Record<RouteRole, string> = {
  dashboard: "批次看板",
  track: "包裹轨迹",
  dock: "装卸区状态"
};

const waitForFrame = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));

const SHIFT_LABELS: Record<Batch["attribution"]["shift"], string> = {
  morning: "早班",
  afternoon: "中班",
  night: "夜班"
};

const BATCH_STATUS_LABELS: Record<Batch["status"], string> = {
  planned: "计划中",
  sorting: "分拣中",
  closed: "已闭合",
  empty: "空批次"
};

const DOCK_STATUS_LABELS = {
  open: "空闲",
  occupied: "作业中",
  maintenance: "检修"
} as const;

function escapeHtml(value: string | number): string {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function shortId(value: string, length = 10): string {
  return value.length <= length ? value : `${value.slice(0, length)}…`;
}

const tabId = getTabId();
const initialRole = currentRoute();
const audit = createAuditHooks(tabId, initialRole);
const app = document.querySelector<HTMLDivElement>("#app");
if (!app) throw new Error("缺少 #app 挂载节点");

let dataset: CoreDataset | null = null;
let currentBatchId = new URLSearchParams(window.location.search).get("batch") ?? "";
let chartRequestInFlight = false;
let trackRequestSequence = 0;

const broker = new WorkbenchBroker(tabId, (type, payload) => audit.event(type, payload ?? {}));
broker.setChartHandler(async ({ batchId }) => {
  if (!dataset) throw new Error("共享批次数据尚未就绪");
  const batch = getBatch(dataset.batches, batchId);
  if (!batch) throw new Error(`未知批次 ${batchId}`);
  const chartModule = await import("./charts/dispatch-chart");
  audit.event("chart-module-imported", {
    batchId,
    rendererVersion: chartModule.CHART_RENDERER_VERSION,
    sourceTabId: tabId
  });
  return chartModule.renderDispatchChartSvg(batch);
});

function routeFromHash(): RouteRole {
  return currentRoute();
}

function shellHtml(): string {
  const route = routeFromHash();
  const nav = (role: RouteRole, href: string): string =>
    `<a class="nav-link ${route === role ? "active" : ""}" href="${href}" data-role="${role}">${ROLE_LABELS[role]}</a>`;
  return `
    <div class="app-shell">
      <header class="topbar">
        <div class="brand">
          <div class="brand-mark" aria-hidden="true">拨</div>
          <div>
            <div class="brand-title">分拨中心多标签值班工作台</div>
            <div class="brand-subtitle">固定种子批次 · 真实构建产物 · 跨标签共享观测</div>
          </div>
        </div>
        <nav class="topnav" aria-label="工作台视图">
          ${nav("dashboard", "#/dashboard")}
          ${nav("track", "#/track")}
          ${nav("dock", "#/dock")}
        </nav>
        <div class="top-meta">
          <span class="pill">标签 <strong title="${escapeHtml(tabId)}">${escapeHtml(shortId(tabId, 14))}</strong></span>
          <span class="pill">视图 <strong>${ROLE_LABELS[route]}</strong></span>
          <span class="pill good">构建 <strong data-testid="build-id">${escapeHtml(BUILD_ID)}</strong></span>
        </div>
      </header>
      <main class="main">
        <section class="control-bar" aria-label="批次控制">
          <div class="field">
            <label for="batch-select">当前分拨批次</label>
            <select id="batch-select" data-testid="batch-select" disabled>
              <option>正在装载批次目录…</option>
            </select>
          </div>
          <div class="field" style="min-width: 260px; flex: 1 1 260px;">
            <label>组织口径</label>
            <div class="notice info" style="padding: 9px 12px;">批次 → 包裹条目为一对多引用；空批次、相邻批次重复包裹与并列时间戳均保留。</div>
          </div>
        </section>
        <section id="critical-host" aria-live="polite">
          <article class="panel">
            <div class="panel-body">
              <span class="skeleton"><span class="spinner" aria-hidden="true"></span>正在通过跨标签 Broker 获取共享批次数据，首屏摘要即将可读…</span>
            </div>
          </article>
        </section>
        <section id="route-host"></section>
      </main>
      <footer class="footer">
        <span>TypeScript/Vite 构建标识：<code>${escapeHtml(BUILD_ID)}</code></span>
        <span>源码指纹：<code>${escapeHtml(SOURCE_FINGERPRINT.slice(0, 24))}</code></span>
        <span>数据种子：<code>20261210</code></span>
        <span>共享通道：BroadcastChannel + Web Locks 选举</span>
      </footer>
    </div>`;
}

app.innerHTML = shellHtml();

const batchSelect = document.querySelector<HTMLSelectElement>("#batch-select")!;
const criticalHost = document.querySelector<HTMLElement>("#critical-host")!;
const routeHost = document.querySelector<HTMLElement>("#route-host")!;

function renderCritical(): void {
  if (!dataset) return;
  const batch = getBatch(dataset.batches, currentBatchId);
  if (!batch) return;
  const summary = summarizeBatch(batch);
  const isEmpty = batch.items.length === 0;
  const duplicateInfo = dataset.boundaries.duplicateBatchPairs.find((pair) => pair.batchIds.includes(batch.batchId));

  const itemRows = batch.items
    .map(
      (item) => `
      <tr data-testid="batch-item-row">
        <td class="mono">${escapeHtml(item.packageId)}</td>
        <td class="mono">${escapeHtml(item.barcode)}</td>
        <td>${escapeHtml(item.destinationName)}<br><span class="mono" style="color:var(--muted)">${escapeHtml(item.destinationCode)}</span></td>
        <td>${escapeHtml(item.category)}<br><span style="color:var(--muted)">${escapeHtml(item.serviceLevel)}</span></td>
        <td class="mono">${escapeHtml(item.sortLineId)}</td>
        <td>${item.weightKg.toFixed(1)} kg</td>
      </tr>`
    )
    .join("");

  const dockRows = batch.dockStatus
    .map((zone) => {
      const ratio = zone.capacity > 0 ? Math.round((zone.occupancy / zone.capacity) * 100) : 0;
      return `
        <div class="dock-row ${escapeHtml(zone.status)}" data-testid="dock-zone-row">
          <div class="dock-name">${escapeHtml(zone.zoneName)} <span class="mono" style="color:var(--muted);font-size:11px">${escapeHtml(zone.zoneId)}</span></div>
          <span class="status-dot status-${escapeHtml(zone.status)}">${DOCK_STATUS_LABELS[zone.status]}</span>
          <div class="meter" aria-label="占用 ${ratio}%"><span style="width:${ratio}%"></span></div>
          <div class="dock-note" title="${escapeHtml(zone.updatedAt)}">${escapeHtml(zone.note)} · ${zone.occupancy}/${zone.capacity} · 更新 ${escapeHtml(zone.updatedAt.slice(11, 16))}</div>
        </div>`;
    })
    .join("");

  criticalHost.innerHTML = `
    <div class="critical-grid" data-testid="critical-overview" data-ready="true">
      <article class="panel" data-testid="attribution-panel">
        <div class="panel-head">
          <div>
            <div class="panel-kicker">Batch Attribution</div>
            <h2 class="panel-title">批次归属关系</h2>
          </div>
          <span class="badge status-${batch.status}">${BATCH_STATUS_LABELS[batch.status]}</span>
        </div>
        <div class="panel-body">
          <div class="batch-hero">
            <div>
              <div class="batch-id" data-testid="batch-id">${escapeHtml(batch.batchId)}</div>
              <div class="batch-code">批次号 ${escapeHtml(batch.code)} · 计划时间 ${escapeHtml(batch.plannedAt)}</div>
            </div>
            <div class="badge-row">
              <span class="badge">${SHIFT_LABELS[batch.attribution.shift]}</span>
              <span class="badge">${escapeHtml(batch.attribution.regionName)}</span>
              ${duplicateInfo ? `<span class="badge status-sorting">重复包裹 ${escapeHtml(duplicateInfo.packageId)}</span>` : ""}
              ${isEmpty ? `<span class="badge status-empty">边界：空批次</span>` : ""}
            </div>
            <dl class="kv-list">
              <dt>归属中心</dt>
              <dd data-testid="batch-attribution">${escapeHtml(batch.attribution.centerName)}（${escapeHtml(batch.attribution.centerId)}）</dd>
              <dt>归属线路</dt>
              <dd>${escapeHtml(batch.attribution.routeId)} · ${escapeHtml(batch.attribution.routeName)}</dd>
              <dt>值班归属</dt>
              <dd>${escapeHtml(batch.attribution.dutyTeam)} / 值班长 ${escapeHtml(batch.attribution.supervisor)}</dd>
            </dl>
          </div>
        </div>
        <div class="panel-foot">批次作为组织单位，持有本批全部条目引用；归属关系与装卸区记录随同一核心数据返回。</div>
      </article>

      <article class="panel" data-testid="item-summary">
        <div class="panel-head">
          <div>
            <div class="panel-kicker">Package Summary</div>
            <h2 class="panel-title">当前批次包裹条目摘要</h2>
          </div>
        </div>
        <div class="panel-body">
          <div class="summary-stats">
            <div class="stat"><span class="stat-value" data-testid="item-count">${batch.items.length}</span><span class="stat-label">批次条目引用</span></div>
            <div class="stat"><span class="stat-value">${summary.uniquePackages}</span><span class="stat-label">唯一包裹</span></div>
            <div class="stat"><span class="stat-value">${summary.destinations.length}</span><span class="stat-label">目的地</span></div>
          </div>
          ${
            isEmpty
              ? `<div data-testid="empty-batch-state" class="empty-state">空批次：${escapeHtml(batch.batchId)} 包含 0 个包裹条目；批次归属与装卸区状态仍完整可读。</div>`
              : `<div class="item-table-wrap">
                   <table class="data-table" aria-label="当前批次包裹条目摘要">
                     <thead><tr><th>包裹号</th><th>条码</th><th>目的地</th><th>品类/服务</th><th>分拣线</th><th>重量</th></tr></thead>
                     <tbody>${itemRows}</tbody>
                   </table>
                 </div>`
          }
        </div>
        <div class="panel-foot">${isEmpty ? "空批次为固定边界，不渲染伪造条目。" : `摘要列出全部 ${batch.items.length} 条批次引用；轨迹详情仅在检索后按需请求。`}</div>
      </article>

      <article class="panel" data-testid="dock-panel">
        <div class="panel-head">
          <div>
            <div class="panel-kicker">Loading / Unloading</div>
            <h2 class="panel-title">装卸区状态记录</h2>
          </div>
          <span class="pill">${batch.dockStatus.length} 个区</span>
        </div>
        <div class="panel-body">
          <div class="dock-list" data-testid="dock-status-summary">${dockRows}</div>
        </div>
        <div class="panel-foot">状态修订号 <code>${escapeHtml(batch.dockRevision)}</code>；刷新操作走独立交互接口。</div>
      </article>
    </div>`;
}

function renderDashboardRoute(): void {
  routeHost.innerHTML = `
    <section class="route-grid single" aria-label="看板图表区">
      <article class="panel">
        <div class="panel-head">
          <div>
            <div class="panel-kicker">Lazy Chart Resource</div>
            <h2 class="panel-title">批次吞吐与月台图表</h2>
          </div>
          <span id="chart-status" class="pill warn">首屏可读后加载</span>
        </div>
        <div class="panel-body">
          <div id="chart-frame" class="chart-frame" data-testid="chart-frame">
            <span class="skeleton"><span class="spinner" aria-hidden="true"></span>图表资源未进入首屏下载，等待首屏确认后由共享 Broker 加载…</span>
          </div>
        </div>
        <div class="panel-foot">图表渲染模块为独立懒加载 chunk；同一浏览器内只由选举出的来源标签请求一次，其他标签接收共享 SVG。</div>
      </article>
    </section>`;
}

function renderTrackRoute(): void {
  routeHost.innerHTML = `
    <section class="route-grid" aria-label="包裹轨迹检索">
      <article class="panel">
        <div class="panel-head">
          <div>
            <div class="panel-kicker">Trace Search</div>
            <h2 class="panel-title">包裹轨迹检索结果</h2>
          </div>
        </div>
        <div class="panel-body">
          <form id="track-form" class="search-row" autocomplete="off">
            <label class="sr-only" for="track-package-input">包裹号</label>
            <input id="track-package-input" data-testid="track-package-input" type="text" placeholder="输入包裹号，例如 PKG-00007" value="PKG-00007" />
            <button class="button" type="submit" data-testid="track-search">查询轨迹</button>
          </form>
          <div class="chips" aria-label="边界样例">
            <button class="chip" type="button" data-package-id="PKG-00007">并列时间戳 PKG-00007</button>
            <button class="chip" type="button" data-package-id="PKG-00012">相邻重复 PKG-00012</button>
            <button class="chip" type="button" data-package-id="PKG-00001">普通包裹 PKG-00001</button>
          </div>
          <div id="track-result" data-testid="track-result" aria-live="polite" style="margin-top:12px">
            <div class="notice info">轨迹检索结果与轨迹文件不属于首屏字节；提交查询后才请求对应包裹资源。</div>
          </div>
        </div>
      </article>
      <article class="panel">
        <div class="panel-head"><h2 class="panel-title">排序与边界口径</h2></div>
        <div class="panel-body">
          <dl class="kv-list">
            <dt>排序</dt><dd>时间戳倒序；同一时间戳按事件序号倒序，保证并列结果稳定。</dd>
            <dt>空批次</dt><dd>空批次仍展示 0 条摘要、归属和装卸区记录。</dd>
            <dt>重复包裹</dt><dd>同一 packageId 可被相邻批次的不同 BatchItem 引用，轨迹按包裹号固定返回。</dd>
            <dt>验收样例</dt><dd><code>PKG-00007</code> 在 <code>${escapeHtml(dataset?.boundaries.duplicateBatchPairs[0]?.batchIds.join(" / ") ?? "")}</code> 相邻出现，并含 <code>${escapeHtml(dataset?.boundaries.tieTimestamp ?? "")}</code> 并列事件。</dd>
          </dl>
        </div>
      </article>
    </section>`;

  const form = document.querySelector<HTMLFormElement>("#track-form")!;
  const input = document.querySelector<HTMLInputElement>("#track-package-input")!;
  const result = document.querySelector<HTMLElement>("#track-result")!;
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const edgePerfMs = performance.now();
    const packageId = input.value.trim();
    void runTrackQuery(packageId, edgePerfMs);
  });
  routeHost.querySelectorAll<HTMLButtonElement>("button.chip[data-package-id]").forEach((chip) => {
    chip.addEventListener("click", () => {
      const edgePerfMs = performance.now();
      const packageId = chip.dataset.packageId ?? "";
      input.value = packageId;
      void runTrackQuery(packageId, edgePerfMs);
    });
  });
  if (new URLSearchParams(window.location.search).get("autoTrack") === "1") {
    void runTrackQuery(input.value.trim(), performance.now());
  }
}

function renderDockRoute(): void {
  routeHost.innerHTML = `
    <section class="route-grid single" aria-label="装卸区状态刷新">
      <article class="panel">
        <div class="panel-head">
          <div>
            <div class="panel-kicker">Dock Refresh</div>
            <h2 class="panel-title">装卸区状态交互刷新</h2>
          </div>
          <span id="dock-refresh-state" class="pill">等待刷新</span>
        </div>
        <div class="panel-body">
          <div class="search-row">
            <button id="dock-refresh" class="button" type="button" data-testid="dock-refresh">刷新当前批次装卸区状态</button>
            <span style="color:var(--muted);font-weight:700">接口：<code>/api/dock-status?batchId=...</code></span>
          </div>
          <div id="dock-refresh-result" data-testid="dock-refresh-result" style="margin-top:12px">
            <div class="notice info">首屏已渲染输入数据中的装卸区记录；点击刷新后发起独立交互请求，并逐字段核对固定种子结果。</div>
          </div>
        </div>
      </article>
    </section>`;
  document.querySelector<HTMLButtonElement>("#dock-refresh")!.addEventListener("click", () => {
    const edgePerfMs = performance.now();
    void runDockRefresh(edgePerfMs);
  });
}

function renderRoute(): void {
  const route = routeFromHash();
  document.querySelectorAll<HTMLAnchorElement>(".nav-link").forEach((link) => {
    link.classList.toggle("active", link.dataset.role === route);
  });
  if (route === "track") renderTrackRoute();
  else if (route === "dock") renderDockRoute();
  else renderDashboardRoute();
}

function renderBatchOptions(): void {
  if (!dataset) return;
  batchSelect.disabled = false;
  batchSelect.innerHTML = dataset.batches
    .map(
      (batch) =>
        `<option value="${escapeHtml(batch.batchId)}" ${batch.batchId === currentBatchId ? "selected" : ""}>${escapeHtml(batch.batchId)} · ${escapeHtml(batch.code)} · ${batch.items.length} 条 · ${BATCH_STATUS_LABELS[batch.status]}</option>`
    )
    .join("");
}

async function paintCriticalAndMeasureSwitch(targetBatchId: string, edgePerfMs: number): Promise<void> {
  currentBatchId = targetBatchId;
  renderCritical();
  renderRoute();
  await nextPaint();
  const criteria = checkCriticalReadability();
  const visiblePerfMs = performance.now();
  audit.recordSample({
    kind: "batch-switch",
    tabId,
    role: routeFromHash(),
    targetId: targetBatchId,
    edgePerfMs,
    visiblePerfMs,
    ok: criteria.ready,
    detail: `items=${criteria.itemCount},dock=${criteria.dockCount},missing=${criteria.missing.join("|")}`
  });
  if (!criteria.ready) audit.event("batch-switch-readability-failed", { targetBatchId, missing: criteria.missing });
  if (routeFromHash() === "dashboard") void loadChart({ preserveStatus: true });
}

batchSelect.addEventListener("change", () => {
  const edgePerfMs = performance.now();
  void paintCriticalAndMeasureSwitch(batchSelect.value, edgePerfMs);
});

async function runTrackQuery(packageId: string, edgePerfMs: number): Promise<void> {
  const result = document.querySelector<HTMLElement>("#track-result");
  const button = document.querySelector<HTMLButtonElement>("[data-testid='track-search']");
  if (!packageId) {
    if (result) result.innerHTML = `<div class="notice error">请输入包裹号后再查询。</div>`;
    return;
  }
  const sequence = ++trackRequestSequence;
  if (button) button.disabled = true;
  if (result) {
    result.innerHTML = `<div class="notice info"><span class="skeleton"><span class="spinner"></span>正在检索 ${escapeHtml(packageId)} 的轨迹…</span></div>`;
  }
  try {
    const response = await fetch(
      `/data/traces/${encodeURIComponent(packageId)}.json?tabId=${encodeURIComponent(tabId)}&seq=${sequence}`,
      { headers: { "X-Tab-Id": tabId }, cache: "no-store" }
    );
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const payload = (await response.json()) as { packageId: string; events: TraceEvent[] };
    if (sequence !== trackRequestSequence) return;
    const events = sortTraceEvents(payload.events);
    const tieSeq = dataset?.boundaries.tieEventSeqsDescending ?? [5, 4];
    const rows = events
      .map((event, index) => {
        const isTie =
          packageId === dataset?.boundaries.tieTimestampPackageId &&
          event.timestamp === dataset.boundaries.tieTimestamp &&
          tieSeq.includes(event.seq);
        return `
        <li class="timeline-event" data-testid="trace-event" data-seq="${event.seq}">
          <div class="timeline-time">${escapeHtml(event.timestamp)}${isTie ? `<span class="tie-flag">并列时间戳 #${index + 1}</span>` : ""}</div>
          <div>
            <div class="timeline-title">${escapeHtml(event.eventName)} <span class="mono" style="color:var(--muted);font-size:12px">${escapeHtml(event.eventCode)}</span></div>
            <div class="timeline-location">${escapeHtml(event.locationName)}（${escapeHtml(event.locationCode)}） · 操作员 ${escapeHtml(event.operator)} · 序号 ${event.seq}</div>
          </div>
        </li>`;
      })
      .join("");
    if (result) {
      result.innerHTML = `
        <div class="result-meta">
          <span class="badge status-sorting" data-testid="track-result-package">${escapeHtml(payload.packageId)}</span>
          <span class="badge">${events.length} 条轨迹</span>
          <span class="badge">已按时间倒序 + 并列序号稳定排序</span>
        </div>
        <ol class="timeline" data-testid="track-timeline">${rows}</ol>`;
    }
    await nextPaint();
    const visiblePerfMs = performance.now();
    audit.recordSample({
      kind: "track-query",
      tabId,
      role: routeFromHash(),
      targetId: packageId,
      edgePerfMs,
      visiblePerfMs,
      ok: events.length > 0,
      detail: `events=${events.length};firstSeq=${events[0]?.seq ?? -1};firstTime=${events[0]?.timestamp ?? ""}`
    });
    audit.event("track-result-rendered", { packageId, eventCount: events.length, firstSeq: events[0]?.seq });
  } catch (error) {
    if (sequence === trackRequestSequence && result) {
      result.innerHTML = `<div class="notice error" data-testid="track-error">轨迹查询失败：${escapeHtml(error instanceof Error ? error.message : String(error))}</div>`;
    }
    const visiblePerfMs = performance.now();
    audit.recordSample({
      kind: "track-query",
      tabId,
      role: routeFromHash(),
      targetId: packageId,
      edgePerfMs,
      visiblePerfMs,
      ok: false,
      detail: error instanceof Error ? error.message : String(error)
    });
  } finally {
    if (button) button.disabled = false;
  }
}

async function runDockRefresh(edgePerfMs: number): Promise<void> {
  const result = document.querySelector<HTMLElement>("#dock-refresh-result");
  const state = document.querySelector<HTMLElement>("#dock-refresh-state");
  const button = document.querySelector<HTMLButtonElement>("#dock-refresh");
  if (!dataset || !currentBatchId) return;
  const batch = getBatch(dataset.batches, currentBatchId);
  if (!batch) return;
  if (button) button.disabled = true;
  if (state) {
    state.className = "pill warn";
    state.textContent = "刷新中…";
  }
  if (result) result.innerHTML = `<div class="notice info"><span class="skeleton"><span class="spinner"></span>正在刷新 ${escapeHtml(currentBatchId)} 装卸区状态…</span></div>`;
  try {
    const response = await fetch(
      `/api/dock-status?batchId=${encodeURIComponent(currentBatchId)}&tabId=${encodeURIComponent(tabId)}&nonce=${Date.now()}`,
      { headers: { "X-Tab-Id": tabId }, cache: "no-store" }
    );
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const payload = (await response.json()) as {
      ok: boolean;
      batchId: string;
      dockRevision: string;
      refreshedAt: string;
      dockStatus: Batch["dockStatus"];
    };
    const expectedById = new Map(batch.dockStatus.map((zone) => [zone.zoneId, zone]));
    const mismatches = payload.dockStatus.filter((zone) => {
      const expected = expectedById.get(zone.zoneId);
      return !expected || expected.status !== zone.status || expected.occupancy !== zone.occupancy || expected.capacity !== zone.capacity;
    });
    const rows = payload.dockStatus
      .map(
        (zone) => `
        <tr data-testid="dock-refresh-row">
          <td class="mono">${escapeHtml(zone.zoneId)}</td>
          <td>${escapeHtml(zone.zoneName)}</td>
          <td><span class="status-dot status-${escapeHtml(zone.status)}">${DOCK_STATUS_LABELS[zone.status]}</span></td>
          <td class="mono">${zone.occupancy}/${zone.capacity}</td>
        </tr>`
      )
      .join("");
    if (result) {
      result.innerHTML = `
        <div class="notice ${mismatches.length === 0 ? "success" : "error"}" data-testid="dock-refresh-output">
          ${mismatches.length === 0 ? "刷新成功：返回装卸区记录与输入种子逐字段一致。" : `刷新结果存在 ${mismatches.length} 条不一致。`}
          服务端时间 ${escapeHtml(payload.refreshedAt)} · 修订号 ${escapeHtml(payload.dockRevision)}
        </div>
        <div class="item-table-wrap" style="margin-top:10px;max-height:220px">
          <table class="data-table"><thead><tr><th>区域</th><th>名称</th><th>状态</th><th>占用</th></tr></thead><tbody>${rows}</tbody></table>
        </div>`;
    }
    if (state) {
      state.className = mismatches.length === 0 ? "pill good" : "pill warn";
      state.textContent = mismatches.length === 0 ? "一致" : "不一致";
    }
    await nextPaint();
    const visiblePerfMs = performance.now();
    audit.recordSample({
      kind: "dock-refresh",
      tabId,
      role: routeFromHash(),
      targetId: currentBatchId,
      edgePerfMs,
      visiblePerfMs,
      ok: mismatches.length === 0 && payload.batchId === currentBatchId,
      detail: `zones=${payload.dockStatus.length};mismatches=${mismatches.length};refreshedAt=${payload.refreshedAt}`
    });
    audit.event("dock-refresh-rendered", { batchId: currentBatchId, zones: payload.dockStatus.length, mismatches: mismatches.length });
  } catch (error) {
    if (result) result.innerHTML = `<div class="notice error" data-testid="dock-refresh-error">装卸刷新失败：${escapeHtml(error instanceof Error ? error.message : String(error))}</div>`;
    if (state) {
      state.className = "pill warn";
      state.textContent = "失败";
    }
    const visiblePerfMs = performance.now();
    audit.recordSample({
      kind: "dock-refresh",
      tabId,
      role: routeFromHash(),
      targetId: currentBatchId,
      edgePerfMs,
      visiblePerfMs,
      ok: false,
      detail: error instanceof Error ? error.message : String(error)
    });
  } finally {
    if (button) button.disabled = false;
  }
}

async function loadChart(options: { preserveStatus?: boolean } = {}): Promise<void> {
  if (chartRequestInFlight || routeFromHash() !== "dashboard" || !dataset) return;
  chartRequestInFlight = true;
  const frame = document.querySelector<HTMLElement>("[data-testid='chart-frame']");
  const status = document.querySelector<HTMLElement>("#chart-status");
  if (!options.preserveStatus && frame) {
    frame.innerHTML = `<span class="skeleton"><span class="spinner"></span>正在通过共享 Broker 加载图表资源…</span>`;
  }
  if (status) {
    status.className = "pill warn";
    status.textContent = "图表加载中";
  }
  const startedAt = performance.now();
  try {
    const svg = await broker.requestChartSvg(currentBatchId);
    if (frame) {
      frame.innerHTML = svg;
      frame.setAttribute("data-chart-ready", "true");
    }
    if (status) {
      status.className = "pill good";
      status.textContent = `共享图表已渲染 · ${broker.role === "leader" ? "本标签为来源" : "Broker 接收"}`;
    }
    audit.event("chart-visible", {
      batchId: currentBatchId,
      svgBytes: new Blob([svg]).size,
      elapsedPerfMs: performance.now() - startedAt,
      brokerRole: broker.role,
      leaderTabId: broker.leaderTabId,
      chartRole: broker.chartRole,
      chartLeaderTabId: broker.chartLeaderTabId,
      localTabId: tabId
    });
  } catch (error) {
    if (frame) frame.innerHTML = `<div class="notice error">图表加载失败：${escapeHtml(error instanceof Error ? error.message : String(error))}</div>`;
    if (status) {
      status.className = "pill warn";
      status.textContent = "图表失败";
    }
    audit.event("chart-error", { error: error instanceof Error ? error.message : String(error) });
  } finally {
    chartRequestInFlight = false;
  }
}

window.addEventListener("hashchange", () => {
  renderRoute();
  if (routeFromHash() === "dashboard") void loadChart();
});

async function bootstrap(): Promise<void> {
  try {
    const core = await broker.whenCore();
    dataset = core;
    const requestedBatch = new URLSearchParams(window.location.search).get("batch");
    currentBatchId =
      requestedBatch && core.batches.some((batch) => batch.batchId === requestedBatch)
        ? requestedBatch
        : core.boundaries.defaultBatchId;
    renderBatchOptions();
    renderCritical();
    renderRoute();
    await nextPaint();
    let criteria = checkCriticalReadability();
    for (let attempt = 0; attempt < 12 && !criteria.ready; attempt += 1) {
      await waitForFrame(40);
      criteria = checkCriticalReadability();
    }
    audit.markFirstReadable(criteria);
    if (!criteria.ready) audit.event("first-readable-criteria-failed", { missing: criteria.missing });
    audit.event("bootstrap-complete", {
      currentBatchId,
      firstReadableMs: audit.firstReadableMs,
      criteria,
      brokerRole: broker.role,
      leaderTabId: broker.leaderTabId
    });
    void loadChart();
  } catch (error) {
    criticalHost.innerHTML = `<div class="notice error" data-testid="bootstrap-error">工作台初始化失败：${escapeHtml(error instanceof Error ? error.message : String(error))}</div>`;
    audit.event("bootstrap-fatal", { error: error instanceof Error ? error.message : String(error) });
  }
}

void bootstrap();
