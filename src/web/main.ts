interface TextStyle {
  content: string;
  fontFamily: string;
  fontSize: number;
  fontWeight: number;
  color: string;
  lineHeight: number;
  align: "left" | "center" | "right";
  maxLines: number;
}

interface SvgSpec {
  kind: string;
  color: string;
  accent: string;
  strokeWidth: number;
  markup: string;
}

interface UsageTarget {
  role: string;
  ordinal: number;
}

interface Fragment {
  id: string;
  kind: "text" | "svg";
  type: "text" | "svg";
  role: string;
  x: number;
  y: number;
  w: number;
  h: number;
  z: number;
  text?: TextStyle;
  svg?: SvgSpec;
  usageTarget?: UsageTarget;
}

interface CameraState {
  zoom: number;
  panX: number;
  panY: number;
}

interface PosterDocument {
  schema: string;
  tier?: string;
  buildId?: string;
  poster: { width: number; height: number; background: string };
  fragments: Fragment[];
  layerOrder: string[];
  sequenceId?: string;
  camera?: CameraState;
  mode?: "edit" | "share";
}

interface PolicyDocument {
  policyVersion: string;
  thresholds: {
    firstScreenReadyMs: number;
    baseInteractionP95Ms: number;
    baseInteractionMaxMs: number;
    stutterLatencyMs: number;
    stutterRatioMax: number;
    tripleInteractionP95Ms: number;
    tripleFirstScreenGrowthRatioMax: number;
    bufferPixelsToCssViewportMax: number;
    minReadableTextCssPx: number;
    minVisibleLineWidthCssPx: number;
    clarityEdgeTransitionPxMax: number;
    clarityEdgeContrastMin: number;
    browserPeakRssMiBMax: number;
    memoryRoundRssGrowthMiBMax: number;
    memoryHeapGrowthRatioMax: number;
    sessionMismatchCountMax: number;
    recordCaps: {
      bufferAccounts: number;
      drawRecords: number;
      sessionComparisonRows: number;
      serverRequestEvents: number;
      screenshotsPerScenario: number;
    };
  };
  render: {
    posterWidth: number;
    posterHeight: number;
    backingScaleByDpr: Record<string, number>;
    maxBufferToCssViewport: number;
    antialias: boolean;
  };
}

interface BufferAccount {
  seq: number;
  at: number;
  scenario: string;
  reason: string;
  trigger: string;
  width: number;
  height: number;
  pixels: number;
  cssWidth: number;
  cssHeight: number;
  dpr: number;
  backingScale: number;
  viewportCssPixels: number;
  stageCssPixels: number;
  bufferToViewportCssRatio: number;
  bufferToStageCssRatio: number;
  maxAllowedPixels: number;
  withinBudget: boolean;
  zoom: number;
  visibleFragmentCount: number;
  layerCachePixels: number;
}

interface PhaseTiming {
  textMs: number;
  svgMs: number;
  compositeMs: number;
  totalMs: number;
}

interface InputSample {
  inputAt: number;
  trigger: string;
  action: string;
  fragmentId?: string;
  fragmentType?: "text" | "svg";
}

interface DrawRecord {
  id: number;
  at: number;
  frameAt: number;
  scenario: string;
  trigger: string;
  action: string;
  fragmentId?: string;
  fragmentType?: "text" | "svg";
  inputAt?: number;
  latencyMs?: number;
  slow: boolean;
  phases: PhaseTiming;
  buffer: { width: number; height: number; pixels: number; scale: number };
  visibleCount: number;
}

interface ClarityMetrics {
  id: string;
  type: "text" | "svg";
  applicable: boolean;
  cssFontSize?: number;
  lineWidthCss?: number;
  effectiveScale: number;
  inkCoverage: number;
  edgeContrast: number;
  edgeTransitionPx: number;
  score: number;
  pass: boolean;
  reasons: string[];
}

interface FragmentSnapshot {
  id: string;
  type: "text" | "svg";
  role: string;
  usageTarget: UsageTarget | null;
  orderIndex: number;
  z: number;
  x: number;
  y: number;
  w: number;
  h: number;
  screen: { x: number; y: number; width: number; height: number; cx: number; cy: number; visible: boolean; fullyVisible: boolean };
  style: { fontSize?: number; fontFamily?: string; strokeWidth?: number; lineWidthCss?: number };
  clarity: ClarityMetrics;
  pixelHash: string | null;
}

interface ComparisonSnapshot {
  buildId: string;
  mode: "edit" | "share";
  url: string;
  scenario: string;
  readyAt: number | null;
  viewport: { cssWidth: number; cssHeight: number; innerWidth: number; innerHeight: number; dpr: number };
  camera: CameraState;
  backing: { width: number; height: number; pixels: number; scale: number };
  layerOrder: string[];
  fragments: FragmentSnapshot[];
  claritySummary: { assessed: number; passed: number; allPass: boolean };
}

interface ReadyInfo {
  ready: boolean;
  at: number;
  buildId: string;
  mode: "edit" | "share";
  scenario: string;
  firstScreen: { totalFragments: number; visibleFragments: number; visibleShare: number; readyMsSinceNavigation: number };
  clarity: { assessed: number; passed: number; allPass: boolean };
}

interface LayerCache {
  canvas: HTMLCanvasElement;
  ctx: CanvasRenderingContext2D;
  key: string;
}

interface DragState {
  id: string;
  pointerId: number;
  lastClientX: number;
  lastClientY: number;
}

interface LabApi {
  ready: boolean;
  getReady(): ReadyInfo | null;
  waitForSettled(): Promise<{ phases: PhaseTiming; records: number }>;
  findTarget(role: string, ordinal: number): string | null;
  getFragmentScreenRect(id: string): FragmentSnapshot["screen"] | null;
  getCurrentCamera(): CameraState & { dpr: number; backingScale: number; cssWidth: number; cssHeight: number };
  drainDrawRecords(): DrawRecord[];
  getBufferAccounts(): BufferAccount[];
  drainBufferAccounts(): BufferAccount[];
  getComparisonSnapshot(): ComparisonSnapshot;
  exportShareDocument(): PosterDocument;
  getMemoryTelemetry(): { jsHeap: { usedJSHeapSize: number; totalJSHeapSize: number; jsHeapSizeLimit: number } | null; layerCacheCount: number; drawRecordBuffer: number; bufferAccountCount: number };
  syncViewport(reason?: string): void;
}

const round = (value: number, digits = 3): number => Number(value.toFixed(digits));

async function fetchJson<T>(url: string): Promise<T> {
  const response = await fetch(url, { cache: "no-store" });
  if (!response.ok) throw new Error(`Failed to fetch ${url}: ${response.status}`);
  return (await response.json()) as T;
}

function waitFrames(count = 2): Promise<void> {
  return new Promise((resolve) => {
    let remaining = count;
    const tick = (): void => {
      remaining -= 1;
      if (remaining <= 0) resolve();
      else requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  });
}

class PosterLab implements LabApi {
  readonly ready = false;
  private readonly canvas = document.getElementById("poster-canvas") as HTMLCanvasElement;
  private readonly ctx = this.canvas.getContext("2d", { alpha: false }) as CanvasRenderingContext2D;
  private readonly stage = document.getElementById("canvas-stage") as HTMLElement;
  private readonly toolbar = document.querySelector(".toolbar") as HTMLElement;
  private readonly statusReady = document.getElementById("status-ready") as HTMLSpanElement;
  private readonly statusScale = document.getElementById("status-scale") as HTMLSpanElement;
  private readonly statusZoom = document.getElementById("status-zoom") as HTMLSpanElement;
  private readonly statusDpr = document.getElementById("status-dpr") as HTMLSpanElement;
  private readonly statusBuffer = document.getElementById("status-buffer") as HTMLSpanElement;
  private readonly statusVisible = document.getElementById("status-visible") as HTMLSpanElement;
  private readonly statusSelected = document.getElementById("status-selected") as HTMLSpanElement;
  private readonly statusFrame = document.getElementById("status-frame") as HTMLSpanElement;
  private readonly ledgerPanel = document.getElementById("ledger-panel") as HTMLElement;
  private readonly ledgerLatest = document.getElementById("ledger-latest") as HTMLDivElement;
  private readonly ledgerList = document.getElementById("ledger-list") as HTMLPreElement;
  private readonly modeBadge = document.getElementById("mode-badge") as HTMLDivElement;
  private readonly fingerprintCanvas = document.createElement("canvas");

  private policy!: PolicyDocument;
  private doc!: PosterDocument;
  private buildId = "unknown";
  private scenario = "manual";
  private mode: "edit" | "share" = "edit";
  private order: string[] = [];
  private camera: CameraState = { zoom: 1, panX: 0, panY: 0 };
  private cssWidth = 1;
  private cssHeight = 1;
  private dpr = 1;
  private backingScale = 1;
  private backingKey = "";
  private visibleCount = 0;
  private selectedId: string | null = null;
  private drag: DragState | null = null;
  private renderScheduled = false;
  private pendingTrigger = "frame";
  private lastPhases: PhaseTiming = { textMs: 0, svgMs: 0, compositeMs: 0, totalMs: 0 };
  private readyInfo: ReadyInfo | null = null;
  private initError: string | null = null;
  private initialized = false;
  private readonly pendingInputs: InputSample[] = [];
  private readonly drawRecords: DrawRecord[] = [];
  private readonly bufferAccounts: BufferAccount[] = [];
  private drawSeq = 0;
  private bufferSeq = 0;
  private readonly layerCaches = new Map<string, LayerCache>();
  private readonly svgImages = new Map<string, HTMLImageElement>();
  private readonly resizeObserver = new ResizeObserver(() => this.syncViewport("stage-resize"));

  constructor() {
    this.canvas.addEventListener("pointerdown", this.onPointerDown, { passive: false });
    this.canvas.addEventListener("pointermove", this.onPointerMove, { passive: false });
    this.canvas.addEventListener("pointerup", this.onPointerUp, { passive: false });
    this.canvas.addEventListener("pointercancel", this.onPointerUp, { passive: false });
    this.canvas.addEventListener("wheel", this.onWheel, { passive: false });
    this.toolbar.addEventListener("click", this.onToolbarClick);
    window.addEventListener("resize", this.onWindowResize);
    this.resizeObserver.observe(this.stage);
    const toggle = document.getElementById("toggle-ledger");
    toggle?.addEventListener("click", () => {
      const hidden = !this.ledgerPanel.hidden;
      this.ledgerPanel.hidden = hidden;
      toggle.setAttribute("aria-expanded", String(!hidden));
    });
  }

  async start(): Promise<void> {
    try {
      const params = new URLSearchParams(window.location.search);
      this.scenario = params.get("scenario") ?? "manual";
      this.buildId = document.documentElement.dataset.buildId || "unknown";
      this.policy = await fetchJson<PolicyDocument>("./policy/evaluation-policy.json");

      const shareId = params.get("share");
      if (shareId) {
        this.mode = "share";
        this.doc = await fetchJson<PosterDocument>(`./share/${encodeURIComponent(shareId)}.json`);
        this.doc.mode = "share";
        this.modeBadge.textContent = "共享会话";
        this.modeBadge.classList.add("share");
      } else {
        const scale = params.get("scale") === "triple" ? "triple" : "base";
        const bundle = await fetchJson<{ tiers: Record<string, PosterDocument> }>("./data/poster-corpus.json");
        this.doc = bundle.tiers[scale];
        this.doc.mode = "edit";
      }

      this.order = this.sortOrder();
      this.measureStage();
      if (this.mode === "share" && this.doc.camera) {
        this.camera = { ...this.doc.camera };
      } else {
        this.camera = this.fitCamera();
      }
      this.configureBacking("initial-load", "navigation");
      await this.prepareFonts();
      await this.preloadSvgImages();
      this.renderFrame(performance.now(), "initial-load");
      await waitFrames(2);
      const clarity = this.assessOverallClarity();
      const visibleShare = this.doc.fragments.length > 0 ? this.visibleCount / this.doc.fragments.length : 0;
      this.readyInfo = {
        ready: true,
        at: performance.now(),
        buildId: this.buildId,
        mode: this.mode,
        scenario: this.scenario,
        firstScreen: {
          totalFragments: this.doc.fragments.length,
          visibleFragments: this.visibleCount,
          visibleShare: round(visibleShare, 4),
          readyMsSinceNavigation: round(performance.now(), 2)
        },
        clarity
      };
      (this as { ready: boolean }).ready = true;
      this.statusReady.textContent = `首屏可辨 ${this.readyInfo.firstScreen.readyMsSinceNavigation.toFixed(0)} ms`;
      this.statusReady.classList.add("ok");
      this.statusScale.textContent = `语料 ${this.doc.tier ?? this.scenario} ${this.doc.fragments.length}`;
      this.updateStatus();
      this.updateLedgerPanel();
      this.initialized = true;
    } catch (error) {
      this.initError = error instanceof Error ? error.message : String(error);
      this.statusReady.textContent = `初始化失败：${this.initError}`;
      this.statusReady.classList.add("warn");
      console.error("[poster-lab] initialization failed", error);
    }
  }

  getReady(): ReadyInfo | null {
    return this.readyInfo;
  }

  async waitForSettled(): Promise<{ phases: PhaseTiming; records: number }> {
    await waitFrames(2);
    return { phases: { ...this.lastPhases }, records: this.drawRecords.length };
  }

  findTarget(role: string, ordinal: number): string | null {
    const target = this.doc.fragments.find((fragment) => fragment.usageTarget?.role === role && fragment.usageTarget.ordinal === ordinal);
    return target?.id ?? null;
  }

  getFragmentScreenRect(id: string): FragmentSnapshot["screen"] | null {
    const fragment = this.getFragment(id);
    if (!fragment) return null;
    return this.toScreenRect(fragment);
  }

  getCurrentCamera(): CameraState & { dpr: number; backingScale: number; cssWidth: number; cssHeight: number } {
    return { ...this.camera, dpr: this.dpr, backingScale: this.backingScale, cssWidth: this.cssWidth, cssHeight: this.cssHeight };
  }

  drainDrawRecords(): DrawRecord[] {
    return this.drawRecords.splice(0, this.drawRecords.length);
  }

  getBufferAccounts(): BufferAccount[] {
    return this.bufferAccounts.map((account) => ({ ...account }));
  }

  drainBufferAccounts(): BufferAccount[] {
    return this.bufferAccounts.splice(0, this.bufferAccounts.length);
  }

  getMemoryTelemetry(): LabApi["getMemoryTelemetry"] extends () => infer T ? T : never {
    const memory = (performance as unknown as { memory?: { usedJSHeapSize: number; totalJSHeapSize: number; jsHeapSizeLimit: number } }).memory;
    return {
      jsHeap: memory ? { ...memory } : null,
      layerCacheCount: this.layerCaches.size,
      drawRecordBuffer: this.drawRecords.length,
      bufferAccountCount: this.bufferAccounts.length
    };
  }

  syncViewport(reason = "external-sync"): void {
    if (!this.policy || !this.initialized) return;
    this.measureStage();
    this.configureBacking(reason, reason);
    this.updateStatus();
    this.requestRender(reason);
  }

  getComparisonSnapshot(): ComparisonSnapshot {
    this.renderFrame(performance.now(), "comparison-snapshot");
    const claritySummary = this.assessOverallClarity();
    const fragments: FragmentSnapshot[] = this.order.map((id) => {
      const fragment = this.getFragment(id)!;
      const screen = this.toScreenRect(fragment);
      const clarity = this.assessFragmentClarity(fragment);
      return {
        id: fragment.id,
        type: fragment.type,
        role: fragment.role,
        usageTarget: fragment.usageTarget ? { ...fragment.usageTarget } : null,
        orderIndex: this.order.indexOf(id),
        z: fragment.z,
        x: round(fragment.x, 3),
        y: round(fragment.y, 3),
        w: round(fragment.w, 3),
        h: round(fragment.h, 3),
        screen,
        style: {
          fontSize: fragment.text?.fontSize,
          fontFamily: fragment.text?.fontFamily,
          strokeWidth: fragment.svg?.strokeWidth,
          lineWidthCss: fragment.svg ? round((fragment.svg.strokeWidth * Math.min(fragment.w, fragment.h)) / 100, 3) : undefined
        },
        clarity,
        pixelHash: this.hashLayer(fragment)
      };
    });
    return {
      buildId: this.buildId,
      mode: this.mode,
      url: window.location.href,
      scenario: this.scenario,
      readyAt: this.readyInfo?.at ?? null,
      viewport: {
        cssWidth: round(this.cssWidth, 2),
        cssHeight: round(this.cssHeight, 2),
        innerWidth: window.innerWidth,
        innerHeight: window.innerHeight,
        dpr: this.dpr
      },
      camera: { ...this.camera },
      backing: { width: this.canvas.width, height: this.canvas.height, pixels: this.canvas.width * this.canvas.height, scale: round(this.backingScale, 5) },
      layerOrder: [...this.order],
      fragments,
      claritySummary
    };
  }

  exportShareDocument(): PosterDocument {
    return {
      schema: "poster-share-document/v1",
      tier: this.doc.tier,
      buildId: this.buildId,
      poster: { ...this.doc.poster },
      fragments: this.doc.fragments.map((fragment) => ({ ...fragment, text: fragment.text ? { ...fragment.text } : undefined, svg: fragment.svg ? { ...fragment.svg } : undefined, usageTarget: fragment.usageTarget ? { ...fragment.usageTarget } : undefined })),
      layerOrder: [...this.order],
      sequenceId: this.doc.sequenceId,
      camera: { ...this.camera },
      mode: "share"
    };
  }

  private getFragment(id: string): Fragment | undefined {
    return this.doc.fragments.find((fragment) => fragment.id === id);
  }

  private sortedFragments(): Fragment[] {
    return [...this.doc.fragments].sort((a, b) => a.z - b.z || a.id.localeCompare(b.id));
  }

  private sortOrder(): string[] {
    return this.sortedFragments().map((fragment) => fragment.id);
  }

  private measureStage(): void {
    this.cssWidth = Math.max(1, this.stage.clientWidth);
    this.cssHeight = Math.max(1, this.stage.clientHeight);
  }

  private fitCamera(): CameraState {
    const scale = Math.min(this.cssWidth / this.doc.poster.width, this.cssHeight / this.doc.poster.height);
    return {
      zoom: round(scale, 6),
      panX: round((this.cssWidth - this.doc.poster.width * scale) / 2, 3),
      panY: round((this.cssHeight - this.doc.poster.height * scale) / 2, 3)
    };
  }

  private clampZoom(zoom: number): number {
    return Math.min(2.25, Math.max(0.5, zoom));
  }

  private configureBacking(reason: string, trigger: string): void {
    if (!this.policy) return;
    this.measureStage();
    const dpr = Math.max(1, Number(window.devicePixelRatio) || 1);
    const table = this.policy.render.backingScaleByDpr;
    const budgetFactor = this.policy.thresholds.bufferPixelsToCssViewportMax;
    let scale = Number(table[String(dpr)] ?? Math.min(dpr, Math.sqrt(budgetFactor)));
    scale = Math.min(scale, Math.sqrt(budgetFactor) - 0.000001);
    let width = Math.max(1, Math.round(this.cssWidth * scale));
    let height = Math.max(1, Math.round(this.cssHeight * scale));
    const maxStagePixels = Math.floor(budgetFactor * this.cssWidth * this.cssHeight);
    if (width * height > maxStagePixels) {
      const shrink = Math.sqrt(maxStagePixels / (width * height));
      width = Math.max(1, Math.floor(width * shrink));
      height = Math.max(1, Math.floor(height * shrink));
    }
    const key = `${width}x${height}@${dpr}`;
    this.dpr = dpr;
    this.backingScale = width / this.cssWidth;
    if (this.backingKey === key) return;
    this.backingKey = key;
    this.canvas.width = width;
    this.canvas.height = height;
    this.recordBufferAccount(reason, trigger);
  }

  private recordBufferAccount(reason: string, trigger: string): void {
    if (!this.policy) return;
    const width = this.canvas.width;
    const height = this.canvas.height;
    const pixels = width * height;
    const viewportCssPixels = window.innerWidth * window.innerHeight;
    const stageCssPixels = this.cssWidth * this.cssHeight;
    const maxAllowedPixels = Math.floor(this.policy.thresholds.bufferPixelsToCssViewportMax * viewportCssPixels);
    const layerCachePixels = [...this.layerCaches.values()].reduce((sum, cache) => sum + cache.canvas.width * cache.canvas.height, 0);
    const account: BufferAccount = {
      seq: (this.bufferSeq += 1),
      at: round(performance.now(), 2),
      scenario: this.scenario,
      reason,
      trigger,
      width,
      height,
      pixels,
      cssWidth: Math.round(this.cssWidth),
      cssHeight: Math.round(this.cssHeight),
      dpr: this.dpr,
      backingScale: round(this.backingScale, 5),
      viewportCssPixels,
      stageCssPixels: Math.round(stageCssPixels),
      bufferToViewportCssRatio: round(pixels / viewportCssPixels, 6),
      bufferToStageCssRatio: round(pixels / stageCssPixels, 6),
      maxAllowedPixels,
      withinBudget: pixels <= maxAllowedPixels && pixels <= Math.floor(this.policy.thresholds.bufferPixelsToCssViewportMax * stageCssPixels),
      zoom: round(this.camera.zoom, 4),
      visibleFragmentCount: this.countVisibleFragments(),
      layerCachePixels
    };
    this.bufferAccounts.push(account);
    const cap = this.policy.thresholds.recordCaps.bufferAccounts;
    if (this.bufferAccounts.length > cap) this.bufferAccounts.splice(0, this.bufferAccounts.length - cap);
    this.updateLedgerPanel();
  }

  private async prepareFonts(): Promise<void> {
    try {
      await Promise.all([
        document.fonts.load('16px "Noto Sans SC"'),
        document.fonts.load('40px "Noto Serif SC"'),
        document.fonts.ready
      ]);
    } catch (error) {
      console.warn("[poster-lab] font preparation warning", error);
    }
  }

  private async preloadSvgImages(): Promise<void> {
    await Promise.all(
      this.doc.fragments
        .filter((fragment): fragment is Fragment & { svg: SvgSpec } => fragment.type === "svg" && Boolean(fragment.svg))
        .map(
          (fragment) =>
            new Promise<void>((resolve) => {
              const image = new Image();
              image.decoding = "async";
              image.onload = () => {
                this.svgImages.set(fragment.id, image);
                resolve();
              };
              image.onerror = () => {
                this.svgImages.set(fragment.id, image);
                resolve();
              };
              image.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(fragment.svg.markup)}`;
            })
        )
    );
  }

  private enqueueInput(input: Omit<InputSample, "inputAt"> & { inputAt?: number }): void {
    this.pendingInputs.push({ inputAt: input.inputAt ?? performance.now(), trigger: input.trigger, action: input.action, fragmentId: input.fragmentId, fragmentType: input.fragmentType });
  }

  private requestRender(trigger: string): void {
    this.pendingTrigger = trigger;
    if (this.renderScheduled) return;
    this.renderScheduled = true;
    requestAnimationFrame((timestamp) => {
      this.renderScheduled = false;
      this.renderFrame(timestamp, this.pendingTrigger);
    });
  }

  private onWindowResize = (): void => {
    this.syncViewport("window-resize");
  };

  private onToolbarClick = (event: MouseEvent): void => {
    const button = (event.target as HTMLElement).closest("button") as HTMLButtonElement | null;
    if (!button) return;
    if (button.dataset.zoom !== undefined) {
      const zoom = Number(button.dataset.zoom);
      this.enqueueInput({ inputAt: event.timeStamp, trigger: "zoom-button", action: "zoom" });
      this.setZoom(zoom, undefined, "toolbar-button");
      return;
    }
    if (button.id === "zoom-in") {
      this.enqueueInput({ inputAt: event.timeStamp, trigger: "zoom-button", action: "zoom-in" });
      this.setZoom(this.clampZoom(this.camera.zoom * 1.12), undefined, "toolbar-zoom-in");
      return;
    }
    if (button.id === "zoom-out") {
      this.enqueueInput({ inputAt: event.timeStamp, trigger: "zoom-button", action: "zoom-out" });
      this.setZoom(this.clampZoom(this.camera.zoom / 1.12), undefined, "toolbar-zoom-out");
      return;
    }
    const action = button.dataset.action;
    if (action) {
      this.enqueueInput({ inputAt: event.timeStamp, trigger: "layer-button", action });
      this.applyLayerAction(action);
    }
  };

  private setZoom(nextZoom: number, focal?: { x: number; y: number } | undefined, trigger = "zoom"): void {
    const zoom = this.clampZoom(nextZoom);
    const rect = this.canvas.getBoundingClientRect();
    const focalX = focal === undefined ? rect.width / 2 : focal.x - rect.left;
    const focalY = focal === undefined ? rect.height / 2 : focal.y - rect.top;
    const worldX = (focalX - this.camera.panX) / this.camera.zoom;
    const worldY = (focalY - this.camera.panY) / this.camera.zoom;
    this.camera.zoom = zoom;
    this.camera.panX = focalX - worldX * zoom;
    this.camera.panY = focalY - worldY * zoom;
    this.updateZoomButtons();
    this.recordBufferAccount("zoom", trigger);
    this.requestRender(trigger);
  }

  private onWheel = (event: WheelEvent): void => {
    event.preventDefault();
    const factor = Math.exp(-event.deltaY * 0.0016);
    this.enqueueInput({ inputAt: event.timeStamp, trigger: "wheel", action: "wheel-zoom" });
    this.setZoom(this.clampZoom(this.camera.zoom * factor), { x: event.clientX, y: event.clientY }, "wheel");
  };

  private hitTest(clientX: number, clientY: number): Fragment | null {
    const rect = this.canvas.getBoundingClientRect();
    const screenX = clientX - rect.left;
    const screenY = clientY - rect.top;
    const worldX = (screenX - this.camera.panX) / this.camera.zoom;
    const worldY = (screenY - this.camera.panY) / this.camera.zoom;
    for (let index = this.order.length - 1; index >= 0; index -= 1) {
      const fragment = this.getFragment(this.order[index]);
      if (!fragment) continue;
      if (worldX >= fragment.x && worldX <= fragment.x + fragment.w && worldY >= fragment.y && worldY <= fragment.y + fragment.h) {
        return fragment;
      }
    }
    return null;
  }

  private onPointerDown = (event: PointerEvent): void => {
    if (event.button !== 0) return;
    event.preventDefault();
    const fragment = this.hitTest(event.clientX, event.clientY);
    if (!fragment) {
      this.selectedId = null;
      this.updateStatus();
      return;
    }
    this.selectedId = fragment.id;
    this.drag = { id: fragment.id, pointerId: event.pointerId, lastClientX: event.clientX, lastClientY: event.clientY };
    this.canvas.setPointerCapture(event.pointerId);
    this.canvas.classList.add("dragging");
    this.updateStatus();
    this.enqueueInput({ inputAt: event.timeStamp, trigger: "pointerdown", action: "drag-start", fragmentId: fragment.id, fragmentType: fragment.type });
    this.requestRender("drag-start");
  };

  private onPointerMove = (event: PointerEvent): void => {
    if (!this.drag) return;
    event.preventDefault();
    const fragment = this.getFragment(this.drag.id);
    if (!fragment) return;
    const deltaX = event.clientX - this.drag.lastClientX;
    const deltaY = event.clientY - this.drag.lastClientY;
    this.drag.lastClientX = event.clientX;
    this.drag.lastClientY = event.clientY;
    fragment.x += deltaX / this.camera.zoom;
    fragment.y += deltaY / this.camera.zoom;
    this.enqueueInput({ inputAt: event.timeStamp, trigger: "pointermove", action: "drag-move", fragmentId: fragment.id, fragmentType: fragment.type });
    this.requestRender("drag-move");
  };

  private onPointerUp = (event: PointerEvent): void => {
    if (!this.drag) return;
    event.preventDefault();
    const fragmentId = this.drag.id;
    try {
      this.canvas.releasePointerCapture(this.drag.pointerId);
    } catch {
      // Pointer capture may already be released by the browser.
    }
    this.drag = null;
    this.canvas.classList.remove("dragging");
    this.enqueueInput({ inputAt: event.timeStamp, trigger: "pointerup", action: "drag-end", fragmentId, fragmentType: this.getFragment(fragmentId)?.type });
    this.updateStatus();
    this.requestRender("drag-end");
  };

  private applyLayerAction(action: string): void {
    const fragment = this.getSelected();
    if (!fragment) {
      this.statusSelected.textContent = "请先在画布选择片段";
      return;
    }
    const sorted = this.sortedFragments();
    const index = sorted.findIndex((item) => item.id === fragment.id);
    if (action === "bring-to-front") {
      fragment.z = Math.max(...sorted.map((item) => item.z)) + 1;
    } else if (action === "send-to-back") {
      fragment.z = Math.min(...sorted.map((item) => item.z)) - 1;
    } else if (action === "move-forward" && index >= 0 && index < sorted.length - 1) {
      const next = sorted[index + 1];
      const currentZ = fragment.z;
      fragment.z = next.z;
      next.z = currentZ;
    } else if (action === "move-backward" && index > 0) {
      const previous = sorted[index - 1];
      const currentZ = fragment.z;
      fragment.z = previous.z;
      previous.z = currentZ;
    }
    this.order = this.sortOrder();
    this.updateStatus();
    this.requestRender(`layer-${action}`);
  }

  private getSelected(): Fragment | null {
    return this.selectedId ? this.getFragment(this.selectedId) ?? null : null;
  }

  private countVisibleFragments(): number {
    let count = 0;
    for (const id of this.order) {
      const fragment = this.getFragment(id);
      if (fragment && this.isFragmentVisible(fragment)) count += 1;
    }
    return count;
  }

  private visibleWorldBounds() {
    return {
      left: -this.camera.panX / this.camera.zoom,
      top: -this.camera.panY / this.camera.zoom,
      right: this.cssWidth / this.camera.zoom - this.camera.panX / this.camera.zoom,
      bottom: this.cssHeight / this.camera.zoom - this.camera.panY / this.camera.zoom
    };
  }

  private isFragmentVisible(fragment: Fragment): boolean {
    const bounds = this.visibleWorldBounds();
    return fragment.x <= bounds.right && fragment.x + fragment.w >= bounds.left && fragment.y <= bounds.bottom && fragment.y + fragment.h >= bounds.top;
  }

  private toScreenRect(fragment: Fragment): FragmentSnapshot["screen"] {
    const x = fragment.x * this.camera.zoom + this.camera.panX;
    const y = fragment.y * this.camera.zoom + this.camera.panY;
    const width = fragment.w * this.camera.zoom;
    const height = fragment.h * this.camera.zoom;
    const visible = this.isFragmentVisible(fragment);
    const fullyVisible = x >= 0 && y >= 0 && x + width <= this.cssWidth && y + height <= this.cssHeight;
    return { x: round(x, 2), y: round(y, 2), width: round(width, 2), height: round(height, 2), cx: round(x + width / 2, 2), cy: round(y + height / 2, 2), visible, fullyVisible };
  }

  private renderFrame(now: number, trigger: string): PhaseTiming {
    const frameStart = performance.now();
    const ctx = this.ctx;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.fillStyle = "#dfe5ef";
    ctx.fillRect(0, 0, this.canvas.width, this.canvas.height);

    ctx.setTransform(this.backingScale, 0, 0, this.backingScale, 0, 0);
    ctx.fillStyle = "#dfe5ef";
    ctx.fillRect(0, 0, this.cssWidth, this.cssHeight);

    ctx.translate(this.camera.panX, this.camera.panY);
    ctx.scale(this.camera.zoom, this.camera.zoom);

    const poster = this.doc.poster;
    ctx.save();
    ctx.shadowColor = "rgba(15, 23, 42, 0.22)";
    ctx.shadowBlur = 22;
    ctx.shadowOffsetY = 10;
    ctx.fillStyle = poster.background;
    this.roundRectPath(ctx, 0, 0, poster.width, poster.height, 18);
    ctx.fill();
    ctx.restore();

    ctx.save();
    ctx.strokeStyle = "rgba(15, 76, 129, 0.075)";
    ctx.lineWidth = 1 / this.camera.zoom;
    ctx.beginPath();
    for (let x = 0; x <= poster.width; x += 40) {
      ctx.moveTo(x, 0);
      ctx.lineTo(x, poster.height);
    }
    for (let y = 0; y <= poster.height; y += 40) {
      ctx.moveTo(0, y);
      ctx.lineTo(poster.width, y);
    }
    ctx.stroke();
    ctx.strokeStyle = "rgba(15, 76, 129, 0.20)";
    ctx.lineWidth = 2 / this.camera.zoom;
    this.roundRectPath(ctx, 1, 1, poster.width - 2, poster.height - 2, 18);
    ctx.stroke();
    ctx.restore();

    const visibleFragments: Fragment[] = [];
    for (const id of this.order) {
      const fragment = this.getFragment(id);
      if (fragment && this.isFragmentVisible(fragment)) visibleFragments.push(fragment);
    }
    this.visibleCount = visibleFragments.length;
    let textMs = 0;
    let svgMs = 0;
    for (const fragment of visibleFragments) {
      const prepareStart = performance.now();
      const layer = this.prepareLayer(fragment);
      const prepareMs = performance.now() - prepareStart;
      ctx.drawImage(layer.canvas, fragment.x, fragment.y, fragment.w, fragment.h);
      if (fragment.type === "text") textMs += prepareMs;
      else svgMs += prepareMs;
    }

    const selected = this.getSelected();
    if (selected && this.isFragmentVisible(selected)) {
      ctx.save();
      ctx.strokeStyle = "#f97316";
      ctx.lineWidth = 2.5 / this.camera.zoom;
      ctx.setLineDash([8 / this.camera.zoom, 5 / this.camera.zoom]);
      this.roundRectPath(ctx, selected.x - 5, selected.y - 5, selected.w + 10, selected.h + 10, 9);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = "#f97316";
      const handle = 5 / this.camera.zoom;
      for (const [hx, hy] of [[selected.x - 5, selected.y - 5], [selected.x + selected.w + 5, selected.y - 5], [selected.x - 5, selected.y + selected.h + 5], [selected.x + selected.w + 5, selected.y + selected.h + 5]]) {
        ctx.fillRect(hx - handle / 2, hy - handle / 2, handle, handle);
      }
      ctx.restore();
    }

    const totalMs = performance.now() - frameStart;
    const phases: PhaseTiming = {
      textMs: round(textMs, 3),
      svgMs: round(svgMs, 3),
      compositeMs: round(Math.max(0, totalMs - textMs - svgMs), 3),
      totalMs: round(totalMs, 3)
    };
    this.lastPhases = phases;
    this.updateStatus();

    const buffer = { width: this.canvas.width, height: this.canvas.height, pixels: this.canvas.width * this.canvas.height, scale: round(this.backingScale, 5) };
    const inputs = this.pendingInputs.splice(0, this.pendingInputs.length);
    if (inputs.length === 0) {
      this.pushDrawRecord({ at: performance.now(), frameAt: now, scenario: this.scenario, trigger, action: trigger, slow: false, phases, buffer, visibleCount: this.visibleCount });
    } else {
      for (const input of inputs) {
        const latencyMs = Math.max(0, now - input.inputAt);
        this.pushDrawRecord({
          at: performance.now(),
          frameAt: now,
          scenario: this.scenario,
          trigger: input.trigger,
          action: input.action,
          fragmentId: input.fragmentId,
          fragmentType: input.fragmentType,
          inputAt: input.inputAt,
          latencyMs: round(latencyMs, 3),
          slow: latencyMs > this.policy.thresholds.stutterLatencyMs,
          phases,
          buffer,
          visibleCount: this.visibleCount
        });
      }
    }
    return phases;
  }

  private pushDrawRecord(record: Omit<DrawRecord, "id">): void {
    this.drawSeq += 1;
    this.drawRecords.push({ id: this.drawSeq, ...record });
    const cap = this.policy?.thresholds.recordCaps.drawRecords ?? 1800;
    if (this.drawRecords.length > cap) this.drawRecords.splice(0, this.drawRecords.length - cap);
  }

  private prepareLayer(fragment: Fragment): LayerCache {
    const layerScale = this.backingScale * this.camera.zoom;
    const key = layerScale.toFixed(4);
    let cache = this.layerCaches.get(fragment.id);
    if (!cache) {
      const canvas = document.createElement("canvas");
      const layerCtx = canvas.getContext("2d", { willReadFrequently: true }) as CanvasRenderingContext2D;
      cache = { canvas, ctx: layerCtx, key: "" };
      this.layerCaches.set(fragment.id, cache);
    }
    if (cache.key !== key) {
      cache.key = key;
      cache.canvas.width = Math.max(1, Math.round(fragment.w * layerScale));
      cache.canvas.height = Math.max(1, Math.round(fragment.h * layerScale));
      const layerCtx = cache.ctx;
      layerCtx.setTransform(1, 0, 0, 1, 0, 0);
      layerCtx.clearRect(0, 0, cache.canvas.width, cache.canvas.height);
      layerCtx.setTransform(layerScale, 0, 0, layerScale, 0, 0);
      layerCtx.imageSmoothingEnabled = true;
      layerCtx.imageSmoothingQuality = "high";
      if (fragment.type === "text" && fragment.text) this.paintText(layerCtx, fragment);
      if (fragment.type === "svg" && fragment.svg) this.paintSvg(layerCtx, fragment);
    }
    return cache;
  }

  private paintText(ctx: CanvasRenderingContext2D, fragment: Fragment): void {
    const style = fragment.text as TextStyle;
    ctx.font = `${style.fontWeight} ${style.fontSize}px "${style.fontFamily}", "Noto Sans SC", "WenQuanYi Micro Hei", sans-serif`;
    ctx.fillStyle = style.color;
    ctx.textBaseline = "top";
    ctx.textAlign = style.align === "center" ? "center" : "left";
    const lines = this.wrapText(ctx, style.content, fragment.w, style.maxLines);
    const lineHeight = style.fontSize * style.lineHeight;
    let y = 0;
    for (const line of lines) {
      ctx.fillText(line, style.align === "center" ? fragment.w / 2 : 0, y);
      y += lineHeight;
    }
  }

  private wrapText(ctx: CanvasRenderingContext2D, content: string, maxWidth: number, maxLines: number): string[] {
    const characters = Array.from(content);
    const lines: string[] = [];
    let current = "";
    for (const character of characters) {
      if (character === "\n") {
        lines.push(current);
        current = "";
        continue;
      }
      const candidate = current + character;
      if (current.length > 0 && ctx.measureText(candidate).width > maxWidth) {
        lines.push(current);
        current = character;
      } else {
        current = candidate;
      }
    }
    if (current.length > 0) lines.push(current);
    if (lines.length <= maxLines) return lines;
    const kept = lines.slice(0, maxLines);
    let last = kept[maxLines - 1] ?? "";
    while (last.length > 1 && ctx.measureText(`${last}…`).width > maxWidth) {
      last = Array.from(last).slice(0, -1).join("");
    }
    kept[maxLines - 1] = `${last}…`;
    return kept;
  }

  private paintSvg(ctx: CanvasRenderingContext2D, fragment: Fragment): void {
    const image = this.svgImages.get(fragment.id);
    if (image && image.complete && image.naturalWidth > 0) {
      ctx.drawImage(image, 0, 0, fragment.w, fragment.h);
    } else {
      ctx.fillStyle = "#cbd5e1";
      ctx.fillRect(0, 0, fragment.w, fragment.h);
    }
  }

  private roundRectPath(ctx: CanvasRenderingContext2D, x: number, y: number, width: number, height: number, radius: number): void {
    const r = Math.min(radius, width / 2, height / 2);
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + width, y, x + width, y + height, r);
    ctx.arcTo(x + width, y + height, x, y + height, r);
    ctx.arcTo(x, y + height, x, y, r);
    ctx.arcTo(x, y, x + width, y, r);
    ctx.closePath();
  }

  private assessOverallClarity(): { assessed: number; passed: number; allPass: boolean } {
    let assessed = 0;
    let passed = 0;
    for (const id of this.order) {
      const fragment = this.getFragment(id);
      if (!fragment || !this.isFragmentVisible(fragment)) continue;
      const metrics = this.assessFragmentClarity(fragment);
      if (metrics.applicable) {
        assessed += 1;
        if (metrics.pass) passed += 1;
      }
    }
    return { assessed, passed, allPass: assessed === passed };
  }

  private assessFragmentClarity(fragment: Fragment): ClarityMetrics {
    const cache = this.layerCaches.get(fragment.id) ?? this.prepareLayer(fragment);
    const canvas = cache.canvas;
    const context = cache.ctx;
    const imageData = context.getImageData(0, 0, canvas.width, canvas.height);
    const { data, width, height } = imageData;
    const coverage = new Float32Array(width * height);
    let inkPixels = 0;
    for (let index = 0; index < width * height; index += 1) {
      const alpha = data[index * 4 + 3] / 255;
      coverage[index] = alpha;
      if (alpha > 0.09) inkPixels += 1;
    }
    let strongGradientSum = 0;
    let strongGradientCount = 0;
    for (let y = 1; y < height - 1; y += 1) {
      for (let x = 1; x < width - 1; x += 1) {
        const index = y * width + x;
        const gradientX = (coverage[index + 1] - coverage[index - 1]) / 2;
        const gradientY = (coverage[index + width] - coverage[index - width]) / 2;
        const gradient = Math.hypot(gradientX, gradientY);
        if (gradient > 0.18) {
          strongGradientSum += gradient;
          strongGradientCount += 1;
        }
      }
    }
    const meanGradient = strongGradientCount > 0 ? strongGradientSum / strongGradientCount : 0;
    const edgeContrast = round(Math.min(1, meanGradient), 4);
    const edgeTransitionPx = strongGradientCount > 0 ? round(1 / Math.max(0.12, meanGradient), 2) : 99;
    const inkCoverage = round(inkPixels / (width * height), 5);
    const effectiveScale = round(canvas.width / fragment.w, 3);
    const fontSize = fragment.text?.fontSize;
    const lineWidthCss = fragment.svg ? round((fragment.svg.strokeWidth * Math.min(fragment.w, fragment.h)) / 100, 3) : undefined;
    const minText = this.policy?.thresholds.minReadableTextCssPx ?? 12;
    const minLine = this.policy?.thresholds.minVisibleLineWidthCssPx ?? 1.25;
    const maxTransition = this.policy?.thresholds.clarityEdgeTransitionPxMax ?? 2.25;
    const minContrast = this.policy?.thresholds.clarityEdgeContrastMin ?? 0.18;
    const applicable = fragment.type === "text" ? (fontSize ?? 0) >= minText : (lineWidthCss ?? 0) >= minLine;
    const reasons: string[] = [];
    if (inkCoverage <= 0.002) reasons.push("ink-coverage-too-low");
    if (edgeContrast < minContrast) reasons.push("edge-contrast-low");
    if (edgeTransitionPx > maxTransition) reasons.push("edge-transition-too-wide");
    const score = round(Math.max(0, Math.min(1, inkCoverage * 8 + edgeContrast * 0.7 + Math.max(0, 1 - edgeTransitionPx / (maxTransition * 2)) * 0.3)), 4);
    return {
      id: fragment.id,
      type: fragment.type,
      applicable,
      cssFontSize: fontSize,
      lineWidthCss,
      effectiveScale,
      inkCoverage,
      edgeContrast,
      edgeTransitionPx,
      score,
      pass: applicable ? reasons.length === 0 : true,
      reasons
    };
  }

  private hashLayer(fragment: Fragment): string | null {
    const cache = this.layerCaches.get(fragment.id);
    if (!cache) return null;
    const hashCanvas = this.fingerprintCanvas;
    hashCanvas.width = 32;
    hashCanvas.height = 32;
    const context = hashCanvas.getContext("2d", { willReadFrequently: true }) as CanvasRenderingContext2D;
    context.clearRect(0, 0, 32, 32);
    context.drawImage(cache.canvas, 0, 0, 32, 32);
    const data = context.getImageData(0, 0, 32, 32).data;
    let hash = 0x811c9dc5;
    for (let index = 0; index < data.length; index += 1) {
      hash ^= data[index];
      hash = Math.imul(hash, 0x01000193) >>> 0;
    }
    return hash.toString(16).padStart(8, "0");
  }

  private updateZoomButtons(): void {
    this.toolbar.querySelectorAll<HTMLButtonElement>("button[data-zoom]").forEach((button) => {
      const value = Number(button.dataset.zoom);
      button.classList.toggle("active", Math.abs(value - this.camera.zoom) < 0.001);
    });
    this.statusZoom.textContent = `缩放 ${Math.round(this.camera.zoom * 100)}%`;
  }

  private updateStatus(): void {
    if (!this.policy) return;
    this.updateZoomButtons();
    this.statusDpr.textContent = `DPR ${this.dpr}`;
    this.statusBuffer.textContent = `缓冲 ${this.canvas.width}×${this.canvas.height} (${(this.canvas.width * this.canvas.height / 1_000_000).toFixed(2)}MP)`;
    this.statusVisible.textContent = `可见 ${this.visibleCount}/${this.doc?.fragments.length ?? 0}`;
    const selected = this.getSelected();
    this.statusSelected.textContent = selected ? `已选 ${selected.id} · ${selected.type}` : "未选择片段";
    this.statusFrame.textContent = `last draw ${this.lastPhases.totalMs.toFixed(2)}ms`;
  }

  private updateLedgerPanel(): void {
    const latest = this.bufferAccounts[this.bufferAccounts.length - 1];
    if (!latest) return;
    this.ledgerLatest.textContent = `${latest.reason}/${latest.trigger}\n${latest.width}×${latest.height} = ${latest.pixels}px; ratio viewport=${latest.bufferToViewportCssRatio}; stage=${latest.bufferToStageCssRatio}; budget=${latest.withinBudget ? "OK" : "BREACH"}; zoom=${latest.zoom}`;
    this.ledgerList.textContent = this.bufferAccounts
      .slice(-8)
      .reverse()
      .map((account) => `#${String(account.seq).padStart(3, "0")} ${account.at.toFixed(0)}ms ${account.reason.padEnd(16)} ${account.width}x${account.height} ${account.pixels}px r=${account.bufferToViewportCssRatio} ${account.withinBudget ? "OK" : "BREACH"}`)
      .join("\n");
  }
}

const posterLab = new PosterLab();
(window as unknown as { __posterLab: LabApi }).__posterLab = posterLab;
void posterLab.start();
