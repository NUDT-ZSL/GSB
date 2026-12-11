import type { ProjectManifest, ZoneShard } from "../data/schema";
import { validateManifest, validateShard } from "../data/schema";
import { AuditLedger, type InteractionSample } from "./audit";
import { IconLoader, type IconResult } from "./icons";
import { MapRenderer } from "./renderer";
import { LabelLayer } from "./labels";
import {
  clampCamera,
  fitCamera,
  panBy,
  pointInPolygon,
  worldToScreen,
  screenToWorld,
  centerOn,
  zoomAtPoint,
  type Camera
} from "./camera";
import { renderAuditDrawer, renderNurseryList, renderZoneDetail, renderZoneNav, updateZoneNavStatus } from "../ui/panels";

const DOUBLE_RAF = () => new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));

export interface GardenApi {
  version: string;
  scale: string;
  whenReady: () => Promise<void>;
  whenZoneSettled: (zoneId: string) => Promise<void>;
  getCamera: () => Camera;
  getStageRect: () => { left: number; top: number; width: number; height: number };
  projectWorldToScreen: (x: number, y: number) => { x: number; y: number };
  getManifest: () => ProjectManifest;
  getShard: (zoneId: string) => ZoneShard | undefined;
  getOverlaySnapshot: () => Array<{ id: string; zoneId: string; text: string }>;
  getDetailSnapshot: (zoneId: string) =>
    | { zoneId: string; failure: unknown; annotations: Array<{ id: string; text: string }>; components: Array<{ id: string; name: string; spec: string; quantity: number; unit: string }> }
    | null;
  getNurserySnapshot: () => ProjectManifest["nurseryList"];
  getAudit: () => ReturnType<AuditLedger["firstScreenBudget"]> & {
    cls: ReturnType<AuditLedger["clsReport"]>;
    stats: ReturnType<AuditLedger["interactionStats"]>;
    zoneLoads: AuditLedger["zoneLoads"];
  };
  getCls: () => ReturnType<AuditLedger["clsReport"]>;
  measureLayoutStability: () => { moved: number; total: number };
  recordInteraction: (sample: InteractionSample) => void;
  getMemory: () => { usedJSHeapSize: number; totalJSHeapSize: number; jsHeapSizeLimit: number } | null;
  selectZone: (zoneId: string) => Promise<void>;
}

declare global {
  interface Window {
    __GARDEN__?: GardenApi;
  }
}

export class Workbench {
  private readonly audit = new AuditLedger();
  private readonly icons = new IconLoader(this.audit);
  private readonly renderer: MapRenderer;
  private readonly labels: LabelLayer;
  private readonly stage: HTMLElement;
  private readonly canvas: HTMLCanvasElement;
  private readonly drawer: HTMLElement;
  private readonly detail: HTMLElement;

  private manifest: ProjectManifest | null = null;
  private camera: Camera = { k: 1, x: 0, y: 0 };
  private readonly shards = new Map<string, ZoneShard>();
  private readonly zonePromises = new Map<string, Promise<ZoneShard>>();
  private readonly iconMaps = new Map<string, Map<string, IconResult>>();
  private readonly statuses = new Map<string, { id: string; state: "idle" | "loading" | "ready" | "empty" | "failed" }>();
  private readyPromise: Promise<void>;
  private resolveReady!: () => void;
  private renderQueued = false;
  private dragState: { pointerId: number; lastX: number; lastY: number; moved: number } | null = null;
  private cameraTween: number | null = null;
  private resizeObserver: ResizeObserver | null = null;
  private scale: string;
  private lazyLoadingArmed = false;

  constructor(scale: string) {
    this.scale = scale;
    this.stage = document.getElementById("canvas-stage") as HTMLElement;
    this.canvas = document.getElementById("map-canvas") as HTMLCanvasElement;
    this.drawer = document.getElementById("audit-drawer") as HTMLElement;
    this.renderer = new MapRenderer(this.canvas);
    this.labels = new LabelLayer(document.getElementById("world-layer") as HTMLElement, this.audit);
    this.detail = document.createElement("div");
    this.detail.id = "zone-detail";
    this.detail.className = "zone-detail";
    this.detail.dataset.testid = "zone-detail";
    this.detail.hidden = true;
    this.stage.appendChild(this.detail);
    this.readyPromise = new Promise<void>((resolve) => {
      this.resolveReady = resolve;
    });
    this.bindChrome();
    this.bindPointer();
    this.bindWheel();
    this.observeResize();
    this.installApi();
  }

  async start(): Promise<void> {
    const url = `/data/${this.scale}/project.json`;
    const manifest = await this.fetchJson<ProjectManifest>(url);
    const errors = validateManifest(manifest);
    if (errors.length > 0) throw new Error(`数据集校验失败: ${errors.join("；")}`);
    this.manifest = manifest;

    document.getElementById("project-title")?.replaceChildren(document.createTextNode(manifest.project.projectName));
    const subtitle = document.getElementById("project-subtitle");
    if (subtitle) subtitle.textContent =
      `${manifest.project.projectId} · ${manifest.project.stage} · ${manifest.zones.length} 个分区 · ${manifest.nurseryList.length} 条苗木清单`;
    const badge = document.getElementById("dataset-badge");
    if (badge) badge.textContent = `${manifest.scale === "triple" ? "三倍规模" : "基准规模"} · ${manifest.scaleFactor}×`;

    renderNurseryList(manifest);
    for (const zone of manifest.zones) {
      this.statuses.set(zone.id, { id: zone.id, state: zone.annotationCount === 0 ? "empty" : "idle" });
    }
    renderZoneNav(manifest, this.statuses, (zoneId) => void this.selectZone(zoneId));
    this.renderFailureLegend(manifest);

    this.renderer.resize();
    this.renderer.resize();
    const view = this.renderer.viewSize;
    const firstZone = manifest.zones.find((zone) => zone.id === manifest.firstScreenZoneId) ?? manifest.zones[0];
    if (firstZone) {
      const bboxWidth = Math.max(1, firstZone.bbox.maxX - firstZone.bbox.minX);
      const bboxHeight = Math.max(1, firstZone.bbox.maxY - firstZone.bbox.minY);
      const fitK = Math.min((view.width - 150) / bboxWidth, (view.height - 190) / bboxHeight);
      const initialK = Math.min(1.15, Math.max(0.82, fitK));
      this.camera = centerOn({ k: 1, x: 0, y: 0 }, firstZone.center.x, firstZone.center.y, view, initialK);
    } else {
      this.camera = fitCamera(manifest.project.world.width, manifest.project.world.height, view, 44);
    }
    this.applyCamera();
    this.requestRender();

    await this.loadZone(manifest.firstScreenZoneId);
    await DOUBLE_RAF();
    this.finishReady();
    this.scheduleInitialPrefetch();
    this.watchFontsStability();
  }

  private finishReady(): void {
    this.audit.markReady(performance.now());
    const skeleton = document.getElementById("canvas-skeleton");
    if (skeleton) skeleton.hidden = true;
    this.requestRender();
    this.resolveReady();
    window.dispatchEvent(new CustomEvent("garden-ready"));
  }

  private watchFontsStability(): void {
    const fonts = (document as Document & { fonts?: FontFaceSet }).fonts;
    if (fonts?.ready) {
      void fonts.ready.then(() => {
        window.setTimeout(() => this.labels.measureMoves(), 350);
      });
    }
    window.setTimeout(() => this.labels.measureMoves(), 1200);
  }

  private renderFailureLegend(manifest: ProjectManifest): void {
    const legend = document.getElementById("failure-legend");
    if (!legend) return;
    const failed = manifest.zones.filter((zone) => zone.failure);
    if (failed.length === 0) {
      legend.hidden = true;
      return;
    }
    legend.hidden = false;
    legend.innerHTML =
      `<span class="failure-legend-title">失败分区标识：</span>` +
      failed
        .map(
          (zone) =>
            `<span class="failure-legend-item" data-failure-legend="${zone.id}"><span class="fail-triangle" aria-hidden="true">!</span>${zone.name}（图标缺失 ${zone.failure?.refs.length ?? 0}）</span>`
        )
        .join("");
  }

  private async fetchJson<T>(url: string): Promise<T> {
    const startedAt = performance.now();
    const response = await fetch(url, { headers: { Accept: "application/json" } });
    const text = await response.text();
    const endedAt = performance.now();
    this.audit.recordResource({
      url,
      category: "data",
      initiator: "fetch",
      startedAt,
      endedAt,
      durationMs: endedAt - startedAt,
      bytes: new TextEncoder().encode(text).length,
      status: response.status,
      ok: response.ok
    });
    if (!response.ok) throw new Error(`数据请求失败 ${response.status}: ${url}`);
    return JSON.parse(text) as T;
  }

  async loadZone(zoneId: string): Promise<ZoneShard> {
    const cached = this.shards.get(zoneId);
    if (cached) return cached;
    const pending = this.zonePromises.get(zoneId);
    if (pending) return pending;

    const promise = this.loadZoneInternal(zoneId);
    this.zonePromises.set(zoneId, promise);
    return promise;
  }

  private async loadZoneInternal(zoneId: string): Promise<ZoneShard> {
    const manifest = this.manifest;
    if (!manifest) throw new Error("manifest 未加载");
    const summary = manifest.zones.find((zone) => zone.id === zoneId);
    if (!summary) throw new Error(`未知分区 ${zoneId}`);

    const startedAt = performance.now();
    const dataUrl = `/data/${this.scale}/zones/${encodeURIComponent(zoneId)}.json`;
    const shard = await this.fetchJson<ZoneShard>(dataUrl);
    const errors = validateShard(shard, zoneId);
    if (errors.length > 0) throw new Error(`分区数据校验失败 ${zoneId}: ${errors.slice(0, 3).join("；")}`);

    const refs = [
      ...shard.components.map((component) => component.iconRef),
      ...shard.annotations.map((note) => note.iconRef).filter((ref): ref is string => Boolean(ref))
    ];
    const iconMap = await this.icons.loadMany(refs);

    this.shards.set(zoneId, shard);
    this.iconMaps.set(zoneId, iconMap);
    this.labels.renderZone(shard, iconMap);
    const failedIconUrls = [...iconMap.values()].filter((result) => !result.ok).map((result) => result.url);
    this.audit.zoneLoads.push({
      zoneId,
      startedAt,
      endedAt: performance.now(),
      durationMs: performance.now() - startedAt,
      dataUrl,
      iconUrls: [...new Set(refs)],
      failedIconUrls
    });
    const state = summary.failure ? "failed" : "ready";
    this.statuses.set(zoneId, { id: zoneId, state });
    updateZoneNavStatus(zoneId, state, shard.annotations.length);
    this.requestRender();
    this.updateVisibleZones();
    return shard;
  }

  /**
   * 首屏可读之后延迟发起的有界预取：只取浏览顺序上紧随的两个分区，
   * 且刻意晚于首屏预算窗口，绝不批量拉取全部分区注记与图标。
   */
  private scheduleInitialPrefetch(): void {
    const manifest = this.manifest;
    if (!manifest) return;
    window.setTimeout(() => {
      this.lazyLoadingArmed = true;
      this.updateVisibleZones();
      for (const zone of manifest.zones.slice(1, 3)) {
        if (this.shards.has(zone.id) || this.zonePromises.has(zone.id)) continue;
        void this.loadZone(zone.id).catch(() => undefined);
      }
    }, 1200);
  }

  /** 首次用户手势后才启用按视口相交的懒加载，保证首屏资源范围严格收敛到首屏分区。 */
  private armLazyLoading(): void {
    if (this.lazyLoadingArmed) return;
    this.lazyLoadingArmed = true;
    this.updateVisibleZones();
  }

  private updateVisibleZones(): void {
    const manifest = this.manifest;
    if (!manifest) return;
    if (!this.lazyLoadingArmed) return;
    // 全图总览（缩放很小）时只绘制画布边界与分区名，不触发分区注记拉取；
    // 放大到可读档位后才按视口相交懒加载对应分区。
    if (this.camera.k < 0.8) return;
    const view = this.renderer.viewSize;
    for (const zone of manifest.zones) {
      if (this.shards.has(zone.id) || this.zonePromises.has(zone.id)) continue;
      const box = zone.bbox;
      const screenMin = worldToScreen(this.camera, box.minX, box.minY);
      const screenMax = worldToScreen(this.camera, box.maxX, box.maxY);
      const margin = 24;
      const intersects =
        screenMax.x >= -margin &&
        screenMin.x <= view.width + margin &&
        screenMax.y >= -margin &&
        screenMin.y <= view.height + margin;
      if (intersects) void this.loadZone(zone.id).catch(() => undefined);
    }
  }

  private bindChrome(): void {
    document.getElementById("btn-fit")?.addEventListener("click", () => {
      if (!this.manifest) return;
      this.armLazyLoading();
      const view = this.renderer.viewSize;
      this.tweenCamera(fitCamera(this.manifest.project.world.width, this.manifest.project.world.height, view, 44));
    });
    document.getElementById("btn-zoom-in")?.addEventListener("click", () => {
      this.armLazyLoading();
      this.zoomByCenter(1.3);
    });
    document.getElementById("btn-zoom-out")?.addEventListener("click", () => {
      this.armLazyLoading();
      this.zoomByCenter(1 / 1.3);
    });
    const auditButton = document.getElementById("btn-audit");
    auditButton?.addEventListener("click", () => this.toggleAudit());
    this.drawer.addEventListener("click", (event) => {
      if ((event.target as HTMLElement).closest("[data-audit-close]")) {
        this.drawer.hidden = true;
        auditButton?.setAttribute("aria-expanded", "false");
      }
    });
    this.detail.addEventListener("click", (event) => {
      if ((event.target as HTMLElement).closest("[data-testid='detail-close']")) this.closeDetail();
    });
  }

  private toggleAudit(): void {
    const button = document.getElementById("btn-audit");
    if (this.drawer.hidden) {
      this.drawer.innerHTML = renderAuditDrawer(this.audit, this.audit.readyAtPerf);
      this.drawer.hidden = false;
      button?.setAttribute("aria-expanded", "true");
    } else {
      this.drawer.hidden = true;
      button?.setAttribute("aria-expanded", "false");
    }
  }

  private bindWheel(): void {
    this.stage.addEventListener(
      "wheel",
      (event) => {
        event.preventDefault();
        this.armLazyLoading();
        const rect = this.canvas.getBoundingClientRect();
        const factor = Math.exp(-event.deltaY * 0.0014);
        this.camera = zoomAtPoint(this.camera, event.clientX - rect.left, event.clientY - rect.top, factor);
        this.applyCamera();
      },
      { passive: false }
    );
  }

  private bindPointer(): void {
    this.stage.addEventListener("pointerdown", (event) => {
      if (event.button !== 0 && event.pointerType === "mouse") return;
      this.cancelTween();
      this.armLazyLoading();
      this.dragState = { pointerId: event.pointerId, lastX: event.clientX, lastY: event.clientY, moved: 0 };
      this.stage.setPointerCapture(event.pointerId);
      this.stage.classList.add("is-dragging");
    });
    this.stage.addEventListener("pointermove", (event) => {
      const drag = this.dragState;
      if (!drag || drag.pointerId !== event.pointerId) return;
      const dx = event.clientX - drag.lastX;
      const dy = event.clientY - drag.lastY;
      drag.lastX = event.clientX;
      drag.lastY = event.clientY;
      drag.moved += Math.abs(dx) + Math.abs(dy);
      this.camera = panBy(this.camera, dx, dy);
      this.applyCamera();
    });
    const endDrag = (event: PointerEvent): void => {
      const drag = this.dragState;
      if (!drag || drag.pointerId !== event.pointerId) return;
      this.dragState = null;
      this.stage.classList.remove("is-dragging");
      try {
        this.stage.releasePointerCapture(event.pointerId);
      } catch {
        // 指针捕获可能已释放。
      }
      if (drag.moved < 7) this.handleCanvasClick(event.clientX, event.clientY);
    };
    this.stage.addEventListener("pointerup", endDrag);
    this.stage.addEventListener("pointercancel", endDrag);
  }

  private handleCanvasClick(clientX: number, clientY: number): void {
    const manifest = this.manifest;
    if (!manifest) return;
    const rect = this.canvas.getBoundingClientRect();
    const world = screenToWorld(this.camera, clientX - rect.left, clientY - rect.top);
    const zone = manifest.zones.find((candidate) => pointInPolygon(world, candidate.polygon));
    if (zone) void this.selectZone(zone.id);
  }

  private zoomByCenter(factor: number): void {
    const view = this.renderer.viewSize;
    this.cancelTween();
    this.camera = zoomAtPoint(this.camera, view.width / 2, view.height / 2, factor);
    this.applyCamera();
  }

  private applyCamera(): void {
    const manifest = this.manifest;
    if (manifest) {
      this.camera = clampCamera(this.camera, manifest.project.world.width, manifest.project.world.height, this.renderer.viewSize);
    }
    this.labels.applyCamera(this.camera);
    const readout = document.getElementById("zoom-readout");
    if (readout) readout.textContent = `${Math.round(this.camera.k * 100)}%`;
    this.requestRender();
    this.updateVisibleZones();
  }

  private tweenCamera(target: Camera): void {
    this.cancelTween();
    const from = { ...this.camera };
    const started = performance.now();
    const duration = 260;
    const step = (now: number): void => {
      const t = Math.min(1, (now - started) / duration);
      const eased = 1 - Math.pow(1 - t, 3);
      this.camera = {
        k: from.k + (target.k - from.k) * eased,
        x: from.x + (target.x - from.x) * eased,
        y: from.y + (target.y - from.y) * eased
      };
      this.applyCamera();
      if (t < 1) this.cameraTween = requestAnimationFrame(step);
      else this.cameraTween = null;
    };
    this.cameraTween = requestAnimationFrame(step);
  }

  private cancelTween(): void {
    if (this.cameraTween !== null) {
      cancelAnimationFrame(this.cameraTween);
      this.cameraTween = null;
    }
  }

  async selectZone(zoneId: string): Promise<void> {
    const manifest = this.manifest;
    if (!manifest) return;
    const zone = manifest.zones.find((candidate) => candidate.id === zoneId);
    if (!zone) return;
    this.armLazyLoading();
    const shard = await this.loadZone(zoneId);
    const view = this.renderer.viewSize;
    const fitK = Math.min(
      (view.width * 0.62) / Math.max(1, zone.bbox.maxX - zone.bbox.minX),
      (view.height * 0.66) / Math.max(1, zone.bbox.maxY - zone.bbox.minY)
    );
    const targetK = Math.min(2.4, Math.max(1.05, fitK));
    this.tweenCamera(centerOn(this.camera, zone.center.x, zone.center.y, view, targetK));
    const iconMap = this.iconMaps.get(zoneId) ?? new Map<string, IconResult>();
    renderZoneDetail(shard, iconMap, this.detail, () => this.closeDetail());
    this.detail.hidden = false;
  }

  private closeDetail(): void {
    this.detail.hidden = true;
    this.detail.innerHTML = "";
  }

  private observeResize(): void {
    this.resizeObserver = new ResizeObserver(() => {
      this.renderer.resize();
      this.requestRender();
    });
    this.resizeObserver.observe(this.stage);
  }

  private requestRender(): void {
    if (this.renderQueued) return;
    this.renderQueued = true;
    requestAnimationFrame(() => {
      this.renderQueued = false;
      if (this.manifest) this.renderer.draw(this.manifest, this.camera, new Set(this.shards.keys()));
    });
  }

  private installApi(): void {
    const api: GardenApi = {
      version: "1.0.0",
      scale: this.scale,
      whenReady: () => this.readyPromise,
      whenZoneSettled: async (zoneId: string) => {
        await this.loadZone(zoneId);
        await DOUBLE_RAF();
      },
      getCamera: () => ({ ...this.camera }),
      getStageRect: () => {
        const rect = this.canvas.getBoundingClientRect();
        return { left: rect.left, top: rect.top, width: rect.width, height: rect.height };
      },
      projectWorldToScreen: (x, y) => {
        const rect = this.canvas.getBoundingClientRect();
        return { x: x * this.camera.k + this.camera.x + rect.left, y: y * this.camera.k + this.camera.y + rect.top };
      },
      getManifest: () => {
        if (!this.manifest) throw new Error("manifest 未加载");
        return this.manifest;
      },
      getShard: (zoneId) => this.shards.get(zoneId),
      getOverlaySnapshot: () => this.labels.overlaySnapshot(),
      getDetailSnapshot: (zoneId) => {
        const shard = this.shards.get(zoneId);
        if (!shard) return null;
        return {
          zoneId,
          failure: shard.zone.failure,
          annotations: shard.annotations.map((note) => ({ id: note.id, text: note.text })),
          components: shard.components.map((component) => ({
            id: component.id,
            name: component.name,
            spec: component.spec,
            quantity: component.quantity,
            unit: component.unit
          }))
        };
      },
      getNurserySnapshot: () => this.manifest?.nurseryList ?? [],
      getAudit: () => ({
        ...this.audit.firstScreenBudget(this.audit.readyAtPerf ?? undefined),
        cls: this.audit.clsReport(),
        stats: this.audit.interactionStats(),
        zoneLoads: this.audit.zoneLoads
      }),
      getCls: () => this.audit.clsReport(),
      measureLayoutStability: () => ({
        moved: this.labels.measureMoves(),
        total: this.labels.mountedAnnotationCount()
      }),
      recordInteraction: (sample) => this.audit.recordInteraction(sample),
      getMemory: () => {
        const memory = (performance as Performance & { memory?: { usedJSHeapSize: number; totalJSHeapSize: number; jsHeapSizeLimit: number } }).memory;
        return memory
          ? {
              usedJSHeapSize: memory.usedJSHeapSize,
              totalJSHeapSize: memory.totalJSHeapSize,
              jsHeapSizeLimit: memory.jsHeapSizeLimit
            }
          : null;
      },
      selectZone: (zoneId) => this.selectZone(zoneId)
    };
    window.__GARDEN__ = api;
  }

  dispose(): void {
    this.resizeObserver?.disconnect();
    this.cancelTween();
  }
}
