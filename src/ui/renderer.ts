import type { SyncEngine } from "../core/sync-engine";
import type { Workbench } from "../core/workbench";
import type { SafetyAlert, TrailSummary } from "../types";
import { escapeHtml, formatClock, formatDurationMs, labelOf, nextAnimationFrames } from "../lib/format";

const LOG_KIND_LABELS: Record<string, string> = {
  success: "成功同步",
  "degraded-start": "降级开始",
  "degraded-end": "降级收束",
  error: "同步错误",
  compaction: "记录归并",
  info: "记录"
};

export interface InteractionSample {
  durationMs: number;
  visibleCount?: number;
  detailId?: string | null;
}

export interface ConsistencyReport {
  renderedTrailCount: number;
  canonicalTrailCount: number;
  trailMismatches: Array<{ id: string; rendered: string; canonical: string }>;
  renderedLiftCount: number;
  canonicalLiftCount: number;
  liftMismatches: Array<{ id: string; renderedWait: number; canonicalWait: number }>;
  detail: { id: string | null; renderedStatus: string | null; canonicalStatus: string | null; mismatch: boolean };
  domAlertCount: number;
  canonicalAlertCount: number;
  duplicateDomAlertIds: string[];
  missingDomAlertIds: string[];
  extraDomAlertIds: string[];
  attributionIssues: string[];
}

export class Renderer {
  private readonly kpiStrip = document.querySelector<HTMLElement>("#kpi-strip")!;
  private readonly connectionPill = document.querySelector<HTMLElement>("#connection-pill")!;
  private readonly connectionLabel = document.querySelector<HTMLElement>("#connection-label")!;
  private readonly lastSyncTime = document.querySelector<HTMLElement>("#last-sync-time")!;
  private readonly degradedBanner = document.querySelector<HTMLElement>("#degraded-banner")!;
  private readonly degradedTitle = document.querySelector<HTMLElement>("#degraded-title")!;
  private readonly degradedDetail = document.querySelector<HTMLElement>("#degraded-detail")!;
  private readonly degradedLastSuccess = document.querySelector<HTMLElement>("#degraded-last-success")!;
  private readonly degradedSince = document.querySelector<HTMLElement>("#degraded-since")!;
  private readonly syncLogCount = document.querySelector<HTMLElement>("#sync-log-count")!;
  private readonly trailCount = document.querySelector<HTMLElement>("#trail-count")!;
  private readonly trailList = document.querySelector<HTMLUListElement>("#trail-list")!;
  private readonly trailEmpty = document.querySelector<HTMLElement>("#trail-empty")!;
  private readonly trailDetail = document.querySelector<HTMLElement>("#trail-detail")!;
  private readonly liftCount = document.querySelector<HTMLElement>("#lift-count")!;
  private readonly liftList = document.querySelector<HTMLElement>("#lift-list")!;
  private readonly alertCount = document.querySelector<HTMLElement>("#alert-count")!;
  private readonly alertList = document.querySelector<HTMLElement>("#alert-list")!;
  private readonly syncLogList = document.querySelector<HTMLElement>("#sync-log-list")!;
  private readonly searchInput = document.querySelector<HTMLInputElement>("#trail-search")!;
  private readonly statusSelect = document.querySelector<HTMLSelectElement>("#filter-status")!;
  private readonly zoneSelect = document.querySelector<HTMLSelectElement>("#filter-zone")!;
  private readonly difficultySelect = document.querySelector<HTMLSelectElement>("#filter-difficulty")!;

  constructor(private readonly engine: SyncEngine, private readonly workbench: Workbench) {}

  initFilters(): void {
    const store = this.engine.store;
    const zoneMap = new Map<string, string>();
    for (const trail of store.getTrails()) {
      zoneMap.set(trail.zoneId, trail.zoneName);
    }
    const zoneOptions = ['<option value="all">全部区域</option>']
      .concat([...zoneMap.entries()].map(([zoneId, zoneName]) =>
        `<option value="${escapeHtml(zoneId)}">${escapeHtml(zoneName)}</option>`))
      .join("");
    this.zoneSelect.innerHTML = zoneOptions;
    this.searchInput.value = this.workbench.filters.query;
    this.statusSelect.value = this.workbench.filters.status;
    this.zoneSelect.value = this.workbench.filters.zone;
    this.difficultySelect.value = this.workbench.filters.difficulty;
  }

  renderAll(): void {
    this.renderKpis();
    this.renderStatus();
    this.renderTrails();
    this.renderDetail();
    this.renderLifts();
    this.renderAlerts();
    this.renderSyncLog();
  }

  renderKpis(): void {
    const trails = this.engine.store.getTrails();
    const statusCount = (status: string) => trails.filter((trail) => trail.status === status).length;
    const lifts = this.engine.store.getLifts();
    const runningLifts = lifts.filter((lift) => lift.status === "running").length;
    const alerts = this.engine.store.getAlerts();
    const activeAlerts = alerts.filter((alert) => alert.status === "active").length;
    const concludedAlerts = alerts.length - activeAlerts;
    const averageWait = lifts.length === 0 ? 0 : Math.round(lifts.reduce((sum, lift) => sum + lift.waitMinutes, 0) / lifts.length);
    const cards = [
      { label: "雪道开放", value: `${statusCount("open")}/${trails.length}`, sub: `封闭 ${statusCount("closed")} · 维保 ${statusCount("maintenance")} · 天气 ${statusCount("weather")}`, tone: "trail" },
      { label: "缆车运行", value: `${runningLifts}/${lifts.length}`, sub: `平均等待 ${averageWait} 分钟`, tone: "lift" },
      { label: "安全告警", value: String(activeAlerts), sub: `处置中 ${activeAlerts} · 已收束 ${concludedAlerts}`, tone: "alert" },
      { label: "同步版本", value: `r${this.engine.status.revision}`, sub: `成功同步 ${formatClock(this.engine.status.lastSuccessAt)}`, tone: "sync" }
    ];
    this.kpiStrip.innerHTML = cards
      .map((card) => `<article class="kpi-card kpi-${card.tone}"><span class="kpi-label">${escapeHtml(card.label)}</span><strong class="kpi-value">${escapeHtml(card.value)}</strong><span class="kpi-sub">${escapeHtml(card.sub)}</span></article>`)
      .join("");
  }

  renderStatus(): void {
    const status = this.engine.status;
    this.connectionPill.dataset.state = status.state;
    const labels: Record<string, string> = {
      booting: "连接初始化",
      ready: "已对齐最近成功同步",
      degraded: "山间链路降级",
      syncing: "恢复同步中"
    };
    this.connectionLabel.textContent = labels[status.state] ?? status.state;
    this.lastSyncTime.textContent = formatClock(status.lastSuccessAt);
    this.syncLogCount.textContent = String(this.engine.logs.list().length);

    if (status.state === "ready" || status.state === "booting") {
      this.degradedBanner.hidden = true;
      return;
    }
    this.degradedBanner.hidden = false;
    this.degradedBanner.dataset.state = status.state;
    if (status.state === "degraded") {
      this.degradedTitle.textContent = "网络中断：看板保留上次成功同步口径";
      this.degradedDetail.textContent = `降级原因：${status.degradedReason ?? "网络不可达"}；断连期间新数据不会混入当前画面，恢复后将按稳定标识幂等对齐。`;
      this.degradedLastSuccess.textContent = formatClock(status.lastSuccessAt);
      this.degradedSince.textContent = formatClock(status.degradedStartedAt);
    } else {
      this.degradedTitle.textContent = "网络已恢复：正在对齐本次成功同步";
      this.degradedDetail.textContent = "正在应用雪道状态、缆车曲线与告警账本；当前筛选和展开位置不会重置。";
      this.degradedLastSuccess.textContent = formatClock(status.lastSuccessAt);
      this.degradedSince.textContent = formatClock(status.degradedStartedAt);
    }
  }

  renderTrails(): void {
    const store = this.engine.store;
    const visible = store.getTrails().filter((trail) => this.workbench.matches(trail));
    this.trailCount.textContent = `${visible.length} / ${store.trails.size} 条`;
    if (store.trails.size === 0) {
      this.trailList.innerHTML = "";
      this.trailEmpty.hidden = false;
      this.trailEmpty.textContent = "当前数据档为空看板：没有雪道记录，也不会产生归属不明条目。";
      this.trailList.dataset.renderedAt = String(performance.now());
      return;
    }
    if (visible.length === 0) {
      this.trailList.innerHTML = "";
      this.trailEmpty.hidden = false;
      this.trailEmpty.innerHTML = `<strong>没有符合当前筛选的雪道</strong><p>可重置筛选；已展开的详情仍保留在下方。</p><button type="button" class="btn btn-small" data-action="reset-filters">重置筛选</button>`;
      this.trailList.dataset.renderedAt = String(performance.now());
      return;
    }
    this.trailEmpty.hidden = true;
    this.trailList.innerHTML = visible.map((trail) => this.trailRowHtml(trail)).join("");
    this.trailList.dataset.renderedAt = String(performance.now());
  }

  private trailRowHtml(trail: TrailSummary): string {
    const expanded = this.workbench.expandedId === trail.id;
    return `<li class="trail-row${expanded ? " is-expanded" : ""}" data-trail-id="${escapeHtml(trail.id)}" data-status="${escapeHtml(trail.status)}">
      <button type="button" class="trail-row-button" data-action="expand-trail" data-trail-id="${escapeHtml(trail.id)}" aria-expanded="${expanded}" aria-controls="trail-detail">
        <span class="trail-row-main">
          <span class="trail-name-line"><span class="trail-name">${escapeHtml(trail.name)}</span><span class="trail-code">${escapeHtml(trail.code)}</span></span>
          <span class="trail-meta">${escapeHtml(trail.zoneName)} · ${escapeHtml(labelOf(trail.difficulty))} · ${trail.lengthM} m</span>
        </span>
        <span class="trail-status" data-status-badge data-status="${escapeHtml(trail.status)}">
          <span class="status-dot" aria-hidden="true"></span>${escapeHtml(labelOf(trail.status))}
        </span>
        <span class="trail-chevron" aria-hidden="true">${expanded ? "−" : "+"}</span>
      </button>
    </li>`;
  }

  renderDetail(): void {
    const detailId = this.workbench.expandedId;
    this.trailDetail.dataset.detailTrailId = detailId ?? "";
    if (!detailId) {
      this.trailDetail.dataset.detailState = "placeholder";
      this.trailDetail.innerHTML = `<div class="detail-placeholder"><span class="detail-placeholder-icon" aria-hidden="true">⌕</span><strong>选择一条雪道查看详情</strong><p>详情按雪道稳定 ID 绑定；断连恢复后仍保持当前展开归属。</p></div>`;
      return;
    }
    const trail = this.engine.store.trails.get(detailId);
    if (!trail) {
      this.trailDetail.dataset.detailState = "missing";
      this.trailDetail.innerHTML = `<div class="detail-placeholder"><strong>未找到雪道 ${escapeHtml(detailId)}</strong><p>该展开归属在当前数据档中不存在。</p></div>`;
      return;
    }
    const detail = this.engine.store.details.get(detailId);
    const history = this.engine.store.getTrailHistory(detailId);
    const relatedAlerts = this.engine.store.getAlerts().filter((alert) => alert.targetType === "trail" && alert.targetId === detailId);
    this.trailDetail.dataset.detailState = "ready";
    this.trailDetail.innerHTML = `
      <article class="detail-card" data-detail-trail-id="${escapeHtml(trail.id)}">
        <header class="detail-header">
          <div><h3>${escapeHtml(trail.name)}</h3><p>${escapeHtml(trail.code)} · ${escapeHtml(trail.zoneName)}</p></div>
          <span class="trail-status detail-status" data-detail-status="${escapeHtml(trail.status)}" data-status-badge data-status="${escapeHtml(trail.status)}"><span class="status-dot" aria-hidden="true"></span>${escapeHtml(labelOf(trail.status))}</span>
        </header>
        <dl class="detail-grid">
          <div><dt>难度</dt><dd>${escapeHtml(labelOf(trail.difficulty))}</dd></div>
          <div><dt>长度</dt><dd>${trail.lengthM} m</dd></div>
          <div><dt>落差</dt><dd>${trail.verticalDropM} m</dd></div>
          <div><dt>巡检间隔</dt><dd>${trail.patrolIntervalMin} 分钟</dd></div>
          <div><dt>最近口径更新</dt><dd>${escapeHtml(formatClock(trail.updatedAt))}</dd></div>
          <div><dt>压雪状态</dt><dd>${trail.groomed ? "已压雪" : "待压雪"}</dd></div>
        </dl>
        <p class="detail-description">${escapeHtml(trail.description)}</p>
        ${detail ? `<section class="detail-section"><h4>巡检与路线</h4><p>${escapeHtml(detail.safetyNote)}</p><p>${escapeHtml(detail.patrolRoute)}</p><ul class="checkpoint-list">${detail.checkpoints.map((checkpoint) => `<li><span class="checkpoint-code">${escapeHtml(checkpoint.code)}</span><span>${escapeHtml(checkpoint.label)} · ${escapeHtml(formatClock(checkpoint.checkedAt))}</span><span class="checkpoint-result ${checkpoint.result}">${checkpoint.result === "ok" ? "正常" : "拦截"}</span></li>`).join("")}</ul><p class="detail-team">${escapeHtml(detail.patrolTeam)} · ${detail.checkpointCount} 个检查点</p></section>` : `<p class="detail-loading">完整巡检资料正在按需加载；当前状态口径已可判读。</p>`}
        <section class="detail-section"><h4>断连期间状态变更（${history.length}）</h4>${history.length === 0 ? "<p>本次同步未记录该雪道的状态变更。</p>" : `<ol class="history-list">${history.map((event) => `<li><time>${escapeHtml(formatClock(event.at))}</time><span><strong>${escapeHtml(labelOf(event.from))} → ${escapeHtml(labelOf(event.to))}</strong> · ${escapeHtml(event.reason)} · ${escapeHtml(event.actor)}${event.note ? `；${escapeHtml(event.note)}` : ""}</span></li>`).join("")}</ol>`}</section>
        <section class="detail-section"><h4>关联告警（${relatedAlerts.length}）</h4>${relatedAlerts.length === 0 ? "<p>暂无关联告警。</p>" : `<ul class="related-alert-list">${relatedAlerts.map((alert) => `<li><button type="button" class="related-alert-button" data-action="open-alert" data-alert-id="${escapeHtml(alert.id)}"><span data-alert-status="${escapeHtml(alert.status)}">${escapeHtml(labelOf(alert.status))}</span>${escapeHtml(alert.title)}</button></li>`).join("")}</ul>`}</section>
      </article>`;
    this.trailDetail.dataset.renderedAt = String(performance.now());
  }

  renderLifts(): void {
    const lifts = this.engine.store.getLifts();
    this.liftCount.textContent = `${lifts.length} 部缆车`;
    if (lifts.length === 0) {
      this.liftList.innerHTML = `<div class="empty-state">当前数据档没有缆车等待曲线。</div>`;
      return;
    }
    this.liftList.innerHTML = lifts.map((lift) => {
      const values = lift.series.values;
      const width = 120;
      const height = 36;
      const padding = 2;
      const maximum = Math.max(12, ...values, lift.waitMinutes);
      const points = values.map((value, index) => {
        const x = padding + (index * (width - padding * 2)) / Math.max(1, values.length - 1);
        const y = height - padding - (value / maximum) * (height - padding * 2);
        return [x, y] as const;
      });
      const pointString = points.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
      const firstX = points[0]?.[0] ?? padding;
      const areaPath = `M${firstX.toFixed(1)},${height - padding} L${pointString} L${width - padding},${height - padding} Z`;
      return `<article class="lift-card" data-lift-id="${escapeHtml(lift.id)}" data-lift-status="${escapeHtml(lift.status)}" data-wait-minutes="${lift.waitMinutes}">
        <header class="lift-header">
          <div><h3>${escapeHtml(lift.name)}</h3><p>${escapeHtml(lift.code)} · ${escapeHtml(lift.zoneName)} · ${lift.capacityPerHour} 人/时</p></div>
          <div class="wait-badge wait-${escapeHtml(lift.status)}"><strong data-wait-value>${lift.waitMinutes}</strong><span>分钟</span></div>
        </header>
        <svg class="spark" viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" role="img" aria-label="${escapeHtml(lift.name)}等待时长曲线，当前等待 ${lift.waitMinutes} 分钟">
          <title>${escapeHtml(lift.name)}：当前 ${lift.waitMinutes} 分钟，${values.length} 个曲线采样</title>
          <path class="spark-area" d="${areaPath}"></path>
          <polyline class="spark-line" points="${pointString}"></polyline>
        </svg>
        <div class="spark-axis"><span>${escapeHtml(formatClock(lift.series.startAt, false))}</span><span>${lift.series.stepMin} 分钟/点</span><span>现在</span></div>
        <p class="lift-status-line"><span class="status-dot" aria-hidden="true"></span>${escapeHtml(labelOf(lift.status))} · 曲线更新 ${escapeHtml(formatClock(lift.series.updatedAt, false))}</p>
      </article>`;
    }).join("");
    this.liftList.dataset.renderedAt = String(performance.now());
  }

  renderAlerts(): void {
    const alerts = this.engine.store.getAlerts();
    const active = alerts.filter((alert) => alert.status === "active").length;
    this.alertCount.textContent = `${alerts.length} 条 · 活跃 ${active}`;
    if (alerts.length === 0) {
      this.alertList.innerHTML = `<div class="empty-state alert-empty"><strong>当前无安全告警</strong><p>断连期间的告警会在恢复同步后按 ID 幂等呈现。</p></div>`;
      this.alertList.dataset.renderedAt = String(performance.now());
      return;
    }
    this.alertList.innerHTML = alerts.map((alert) => this.alertCardHtml(alert)).join("");
    this.alertList.dataset.renderedAt = String(performance.now());
  }

  private alertCardHtml(alert: SafetyAlert): string {
    const targetAction = alert.targetType === "trail"
      ? `data-action="open-trail" data-trail-id="${escapeHtml(alert.targetId)}"`
      : alert.targetType === "lift"
        ? `data-action="focus-lift" data-lift-id="${escapeHtml(alert.targetId)}"`
        : `data-action="filter-zone" data-zone="${escapeHtml(alert.targetId)}"`;
    const conclusion = alert.resolution ?? (alert.status === "active" ? undefined : {
      kind: alert.status,
      at: alert.issuedAt,
      actor: alert.source,
      note: alert.status === "revoked" ? "该通告已撤销。" : "该告警已解除。"
    });
    return `<article class="alert-card severity-${escapeHtml(alert.severity)} status-${escapeHtml(alert.status)}" data-alert-id="${escapeHtml(alert.id)}" data-alert-status="${escapeHtml(alert.status)}" data-alert-version="${alert.version}" data-severity="${escapeHtml(alert.severity)}">
      <header class="alert-card-header">
        <span class="alert-kind-badge kind-${escapeHtml(alert.kind)}">${escapeHtml(labelOf(alert.kind))}</span>
        <span class="alert-status-badge" data-alert-status-value="${escapeHtml(alert.status)}">${escapeHtml(labelOf(alert.status))}</span>
      </header>
      <h3 class="alert-title">${escapeHtml(alert.title)}</h3>
      <div class="alert-meta"><time datetime="${escapeHtml(alert.issuedAt)}">${escapeHtml(formatClock(alert.issuedAt))}</time><span>${escapeHtml(alert.source)}</span></div>
      <p class="alert-description">${escapeHtml(alert.description)}</p>
      <button type="button" class="attribution-chip" ${targetAction}>归属：${escapeHtml(alert.targetLabel)} · ${escapeHtml(labelOf(alert.targetType))}</button>
      ${conclusion ? `<div class="conclusion conclusion-${escapeHtml(alert.status)}" data-conclusion="${escapeHtml(alert.status)}" data-resolution-kind="${escapeHtml(conclusion.kind)}">
        <span class="conclusion-icon" aria-hidden="true">${alert.status === "revoked" ? "⊘" : "✓"}</span>
        <div class="conclusion-body"><strong>收束结论：${escapeHtml(labelOf(conclusion.kind))}</strong><p>${escapeHtml(conclusion.note)}</p><span>${escapeHtml(conclusion.actor)} · ${escapeHtml(formatClock(conclusion.at))}</span></div>
      </div>` : ""}
    </article>`;
  }

  renderSyncLog(): void {
    const entries = this.engine.logs.newestFirst(180);
    if (entries.length === 0) {
      this.syncLogList.innerHTML = `<li class="empty-state">暂无同步记录。</li>`;
      return;
    }
    this.syncLogList.innerHTML = entries.map((entry) => `<li class="log-entry log-${escapeHtml(entry.kind)}" data-log-id="${escapeHtml(entry.id)}" data-log-kind="${escapeHtml(entry.kind)}">
      <div class="log-head"><time>${escapeHtml(formatClock(entry.at))}</time><span class="log-kind">${escapeHtml(LOG_KIND_LABELS[entry.kind] ?? entry.kind)}</span>${typeof entry.durationMs === "number" ? `<span class="log-duration">${escapeHtml(formatDurationMs(entry.durationMs))}</span>` : ""}</div>
      <p>${escapeHtml(entry.message)}</p>
    </li>`).join("");
  }

  async measureFilter(patch: Partial<Workbench["filters"]>): Promise<InteractionSample> {
    const startedAt = performance.now();
    this.workbench.setFilter(patch);
    this.searchInput.value = this.workbench.filters.query;
    this.statusSelect.value = this.workbench.filters.status;
    this.zoneSelect.value = this.workbench.filters.zone;
    this.difficultySelect.value = this.workbench.filters.difficulty;
    this.renderTrails();
    await nextAnimationFrames(2);
    return { durationMs: performance.now() - startedAt, visibleCount: this.engine.store.getTrails().filter((trail) => this.workbench.matches(trail)).length };
  }

  async measureExpand(trailId: string): Promise<InteractionSample> {
    const startedAt = performance.now();
    this.workbench.expand(trailId);
    this.renderTrails();
    this.renderDetail();
    await nextAnimationFrames(2);
    return { durationMs: performance.now() - startedAt, detailId: this.workbench.expandedId };
  }

  focusLift(liftId: string): void {
    const card = this.liftList.querySelector<HTMLElement>(`[data-lift-id="${CSS.escape(liftId)}"]`);
    if (!card) return;
    card.classList.add("is-highlighted");
    card.scrollIntoView({ behavior: "smooth", block: "center" });
    window.setTimeout(() => card.classList.remove("is-highlighted"), 1400);
  }

  getConsistencyReport(): ConsistencyReport {
    const store = this.engine.store;
    const renderedTrailElements = [...document.querySelectorAll<HTMLElement>(".trail-row[data-trail-id]")];
    const trailMismatches = renderedTrailElements.flatMap((element) => {
      const id = element.dataset.trailId ?? "";
      const rendered = element.querySelector<HTMLElement>("[data-status-badge]")?.dataset.status ?? "";
      const canonical = store.trails.get(id)?.status ?? "";
      return rendered && canonical && rendered !== canonical ? [{ id, rendered, canonical }] : [];
    });

    const detailId = this.trailDetail.dataset.detailTrailId || null;
    const renderedDetailStatus = this.trailDetail.querySelector<HTMLElement>("[data-detail-status]")?.dataset.detailStatus ?? null;
    const canonicalDetailStatus = detailId ? store.trails.get(detailId)?.status ?? null : null;

    const renderedLiftElements = [...document.querySelectorAll<HTMLElement>(".lift-card[data-lift-id]")];
    const liftMismatches = renderedLiftElements.flatMap((element) => {
      const id = element.dataset.liftId ?? "";
      const renderedWait = Number(element.querySelector<HTMLElement>("[data-wait-value]")?.textContent ?? Number.NaN);
      const canonicalWait = store.lifts.get(id)?.waitMinutes;
      return Number.isFinite(renderedWait) && typeof canonicalWait === "number" && renderedWait !== canonicalWait
        ? [{ id, renderedWait, canonicalWait }]
        : [];
    });

    const domAlertIds = [...document.querySelectorAll<HTMLElement>(".alert-card[data-alert-id]")].map((element) => element.dataset.alertId ?? "");
    const domAlertSet = new Set(domAlertIds);
    const canonicalAlertIds = [...store.alerts.keys()];
    return {
      renderedTrailCount: renderedTrailElements.length,
      canonicalTrailCount: store.trails.size,
      trailMismatches,
      renderedLiftCount: renderedLiftElements.length,
      canonicalLiftCount: store.lifts.size,
      liftMismatches,
      detail: {
        id: detailId,
        renderedStatus: renderedDetailStatus,
        canonicalStatus: canonicalDetailStatus,
        mismatch: Boolean(detailId && renderedDetailStatus && canonicalDetailStatus && renderedDetailStatus !== canonicalDetailStatus)
      },
      domAlertCount: domAlertIds.length,
      canonicalAlertCount: canonicalAlertIds.length,
      duplicateDomAlertIds: domAlertIds.filter((id, index) => domAlertIds.indexOf(id) !== index),
      missingDomAlertIds: canonicalAlertIds.filter((id) => !domAlertSet.has(id)),
      extraDomAlertIds: domAlertIds.filter((id) => !store.alerts.has(id)),
      attributionIssues: store.validateAttribution()
    };
  }
}
