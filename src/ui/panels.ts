import type { ProjectManifest, ZoneShard } from "../data/schema";
import { fallbackIconMarkup, type IconResult } from "../engine/icons";
import type { AuditLedger } from "../engine/audit";

export interface ZoneStatus {
  id: string;
  state: "idle" | "loading" | "ready" | "empty" | "failed";
}

export function renderNurseryList(manifest: ProjectManifest): { totalQuantity: number } {
  const list = document.getElementById("nursery-list");
  const count = document.getElementById("nursery-count");
  const total = document.getElementById("nursery-total");
  if (!list || !count || !total) return { totalQuantity: 0 };
  const items = manifest.nurseryList;
  count.textContent = `${items.length} 条`;
  const totalQuantity = items.reduce((sum, item) => sum + item.quantity, 0);
  total.textContent = `共 ${items.length} 个苗木条目 · 合计数量 ${totalQuantity.toLocaleString("zh-CN")} · 单价单位见行内`;
  const fragment = document.createDocumentFragment();
  for (const item of items) {
    const row = document.createElement("div");
    row.className = "nursery-row";
    row.dataset.listItemId = item.id;
    row.setAttribute("role", "listitem");
    row.innerHTML =
      `<div class="nursery-row-head">` +
      `<span class="nursery-name" data-list-name="${item.id}"></span>` +
      `<span class="nursery-qty"><span data-list-quantity="${item.id}"></span> ${item.unit}</span>` +
      `</div>` +
      `<div class="nursery-meta"><span class="nursery-code">${item.code}</span><span class="nursery-latin">${item.latin}</span><span class="nursery-cat">${item.category}</span></div>` +
      `<div class="nursery-spec" data-list-spec="${item.id}"></div>`;
    row.querySelector<HTMLElement>(`[data-list-name="${item.id}"]`)!.textContent = item.name;
    row.querySelector<HTMLElement>(`[data-list-quantity="${item.id}"]`)!.textContent = String(item.quantity);
    row.querySelector<HTMLElement>(`[data-list-spec="${item.id}"]`)!.textContent = item.spec;
    fragment.appendChild(row);
  }
  list.replaceChildren(fragment);
  return { totalQuantity };
}

export function renderZoneNav(
  manifest: ProjectManifest,
  statuses: Map<string, ZoneStatus>,
  onSelect: (zoneId: string) => void
): void {
  const nav = document.getElementById("zone-list");
  const count = document.getElementById("zone-count");
  if (!nav || !count) return;
  count.textContent = `${manifest.zones.length} 区`;
  const fragment = document.createDocumentFragment();
  for (const zone of manifest.zones) {
    const status = statuses.get(zone.id)?.state ?? (zone.annotationCount === 0 ? "empty" : "idle");
    const button = document.createElement("button");
    button.type = "button";
    button.className = `zone-row status-${status}${zone.failure ? " has-failure" : ""}`;
    button.dataset.zoneRow = zone.id;
    button.setAttribute("aria-label", `分区 ${zone.name}，${zone.annotationCount} 条注记，${zone.componentCount} 个构件`);
    button.innerHTML =
      `<span class="zone-dot" data-zone-dot="${zone.id}"></span>` +
      `<span class="zone-row-body">` +
      `<span class="zone-row-name">${escapeHtml(zone.name)}</span>` +
      `<span class="zone-row-meta">${zone.code} · 注记 ${zone.annotationCount} · 构件 ${zone.componentCount}` +
      (zone.failure ? `<span class="zone-row-fail">图标缺失</span>` : "") +
      `</span>` +
      `<span class="zone-state" data-zone-state="${zone.id}">${stateLabel(status, zone.annotationCount)}</span>`;
    button.addEventListener("click", () => onSelect(zone.id));
    fragment.appendChild(button);
  }
  nav.replaceChildren(fragment);
}

export function updateZoneNavStatus(zoneId: string, status: ZoneStatus["state"], annotationCount: number): void {
  const row = document.querySelector<HTMLElement>(`[data-zone-row="${cssEscape(zoneId)}"]`);
  if (!row) return;
  row.classList.remove("status-idle", "status-loading", "status-ready", "status-empty", "status-failed");
  row.classList.add(`status-${status}`);
  const state = row.querySelector<HTMLElement>(`[data-zone-state="${cssEscape(zoneId)}"]`);
  if (state) state.textContent = stateLabel(status, annotationCount);
}

function stateLabel(status: ZoneStatus["state"], annotationCount: number): string {
  switch (status) {
    case "idle":
      return "待查看";
    case "ready":
      return annotationCount === 0 ? "仅图纸" : "可阅读";
    case "empty":
      return "仅图纸";
    case "failed":
      return "失败标识";
    default:
      return "加载中";
  }
}

export function renderZoneDetail(
  shard: ZoneShard,
  icons: Map<string, IconResult>,
  container: HTMLElement,
  onClose: () => void
): void {
  const zone = shard.zone;
  container.dataset.detailZone = zone.id;
  container.hidden = false;
  const failBanner = zone.failure
    ? `<div class="detail-fail" data-detail-fail="${zone.id}">` +
      `<span class="fail-triangle" aria-hidden="true">!</span>` +
      `<div><strong>该分区存在未能取得的图标资源</strong><p>${escapeHtml(zone.failure.message)}</p>` +
      `<ul>${zone.failure.refs.map((ref) => `<li>${escapeHtml(ref)}</li>`).join("")}</ul></div></div>`
    : "";

  const componentsHtml = shard.components
    .map((component) => {
      const result = icons.get(component.iconRef);
      const icon = result?.ok && result.svg ? result.svg : fallbackIconMarkup();
      const missing = result && !result.ok ? ' data-icon-missing="true"' : "";
      return `<li class="detail-component" data-component-id="${component.id}">` +
        `<span class="detail-icon"${missing}>${icon}</span>` +
        `<span class="detail-component-body">` +
        `<span class="detail-component-name">${escapeHtml(component.name)} <em>${escapeHtml(component.category)}</em></span>` +
        `<span class="detail-component-spec" data-component-spec="${component.id}">${escapeHtml(component.spec)}</span>` +
        `<span class="detail-component-qty">数量 ${component.quantity} ${escapeHtml(component.unit)}</span>` +
        `</span></li>`;
    })
    .join("");

  const annotationsHtml = shard.annotations
    .map((note) => {
      const icon = note.iconRef ? icons.get(note.iconRef) : undefined;
      const iconHtml = note.iconRef
        ? `<span class="detail-note-icon">${icon?.ok && icon.svg ? icon.svg : fallbackIconMarkup()}</span>`
        : "";
      return `<li class="detail-note kind-${note.kind}" data-zone-annotation="${note.id}">` +
        `<span class="detail-note-kind">${kindLabel(note.kind)}</span>` +
        iconHtml +
        `<span class="detail-note-text" data-annotation-text="${note.id}">${escapeHtml(note.text)}</span></li>`;
    })
    .join("");

  container.innerHTML =
    `<div class="detail-head">` +
    `<div><h2>${escapeHtml(zone.name)}</h2><p>${escapeHtml(zone.code)} · ${escapeHtml(zone.kind)} · 注记 ${shard.annotations.length} · 构件 ${shard.components.length}</p></div>` +
    `<button type="button" class="detail-close" data-testid="detail-close" aria-label="关闭分区详情">×</button>` +
    `</div>` +
    failBanner +
    `<div class="detail-section"><h3>构件条目与规格（${shard.components.length}）</h3><ul class="detail-component-list">${componentsHtml}</ul></div>` +
    `<div class="detail-section"><h3>分区注记（${shard.annotations.length}）</h3><ul class="detail-note-list">${annotationsHtml}</ul></div>`;
  container.querySelector<HTMLButtonElement>(".detail-close")?.addEventListener("click", onClose, { once: true });
}

export function renderAuditDrawer(audit: AuditLedger, readyAtMs: number | null): string {
  const budget = audit.firstScreenBudget(readyAtMs ?? undefined);
  const cls = audit.clsReport();
  const stats = audit.interactionStats();
  const categoryRows = (Object.keys(budget.byCategory) as Array<keyof typeof budget.byCategory>)
    .map((category) => {
      const item = budget.byCategory[category];
      return `<tr><td>${category}</td><td>${item.requests}</td><td>${(item.bytes / 1024).toFixed(1)} KiB</td></tr>`;
    })
    .join("");
  const zoneRows = audit.zoneLoads
    .map(
      (load) =>
        `<tr><td>${escapeHtml(load.zoneId)}</td><td>${load.durationMs.toFixed(0)}ms</td><td>${load.iconUrls.length}</td><td>${load.failedIconUrls.length}</td></tr>`
    )
    .join("");
  return (
    `<div class="audit-head"><h2>资源归属与呈现账目</h2><button type="button" class="detail-close" data-audit-close aria-label="关闭账目">×</button></div>` +
    `<div class="audit-grid">` +
    `<section><h3>首屏脚本/样式/图标/字体预算</h3>` +
    `<table class="audit-table"><thead><tr><th>类别</th><th>请求</th><th>字节</th></tr></thead><tbody>${categoryRows}</tbody></table>` +
    `<p class="audit-total">合计 <strong>${budget.requests}</strong> 条 / <strong>${(budget.bytes / 1024).toFixed(1)} KiB</strong>；图标+字体请求 ${budget.iconFontRequests} 条（上限 24 条 / 400 KiB / 图标字体 ≤12）</p></section>` +
    `<section><h3>布局位移</h3><p>累计 CLS <strong>${cls.cumulative.toFixed(4)}</strong>（上限 0.02）；layout-shift 事件 ${cls.shifts}；位移注记 ${cls.movedAnnotations} 条</p></section>` +
    `<section><h3>拖动缩放呈现时延</h3><p>样本 ${stats.samples.length}；p95 <strong>${stats.p95Ms}ms</strong>（≤500）；最长 ${stats.maxMs}ms（≤1800）；&gt;900ms 停顿 ${stats.stalls} 次（≤5%）</p></section>` +
    `<section><h3>分区加载时序</h3><table class="audit-table"><thead><tr><th>分区</th><th>耗时</th><th>图标</th><th>缺失</th></tr></thead><tbody>${zoneRows}</tbody></table></section>` +
    `</div>`
  );
}

function kindLabel(kind: string): string {
  switch (kind) {
    case "planting":
      return "植被配置";
    case "elevation":
      return "地形标高";
    case "sunlight":
      return "日照条件";
    default:
      return "设计交底";
  }
}

export function escapeHtml(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function cssEscape(value: string): string {
  return typeof CSS !== "undefined" && CSS.escape ? CSS.escape(value) : value.replace(/(["\\])/g, "\\$1");
}
