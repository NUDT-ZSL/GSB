import "./styles.css";
import { AssetStore } from "./asset-store";
import { chooseDataset, ExhibitRepository } from "./data";
import { buildShell, type AppElements } from "./dom";
import { displayBlob, nextPaint } from "./image-loader";
import { Metrics } from "./metrics";
import type { Exhibit, ExhibitIndex, SwitchMetric } from "./types";

const AUTO_INTERVAL_DEFAULT = 12_000;
const INTERACTION_PAUSE = 22_000;
const PREFETCH_DELAY = 650;

interface LoadOptions {
  index: number;
  reason: SwitchMetric["reason"];
  initial?: boolean;
}

class ExhibitApp {
  private readonly root: HTMLElement;
  private readonly elements: AppElements;
  private readonly metrics = new Metrics();
  private readonly choice = chooseDataset();
  private readonly repository: ExhibitRepository;
  private store: AssetStore | null = null;
  private indexData: ExhibitIndex | null = null;
  private currentPosition = 0;
  private currentItem: Exhibit | null = null;
  private currentHeroUrl: string | null = null;
  private currentLineUrl: string | null = null;
  private loadToken = 0;
  private zoomOpen = false;
  private zoomInputAt = 0;
  private zoomScale = 2.35;
  private panX = 0;
  private panY = 0;
  private drag: { pointerId: number; x: number; y: number; panX: number; panY: number } | null = null;
  private swipe: { pointerId: number; x: number; y: number; time: number; target: EventTarget | null } | null = null;
  private lastTap = { time: 0, x: 0, y: 0 };
  private autoTimer = 0;
  private prefetchTimer = 0;
  private readonly prefetched = new Set<string>();
  private prefetchRunning = false;
  private prefetchAgain = false;
  private readonly autoInterval: number;
  private readonly autoplayEnabled: boolean;

  constructor() {
    const root = document.querySelector<HTMLElement>("#app");
    if (!root) throw new Error("Application root is missing");
    this.root = root;
    this.elements = buildShell(root);
    this.repository = new ExhibitRepository(this.choice.rootUrl);
    const query = new URLSearchParams(location.search);
    const interval = Number(query.get("interval"));
    this.autoInterval = Number.isFinite(interval) && interval >= 250
      ? Math.min(interval, AUTO_INTERVAL_DEFAULT)
      : AUTO_INTERVAL_DEFAULT;
    this.autoplayEnabled = query.get("autoplay") !== "0";
    this.bindEvents();
  }

  async start(): Promise<void> {
    try {
      const index = await this.repository.loadIndex();
      this.indexData = index;
      this.store = new AssetStore(index.dataset, index.version);
      this.metrics.configure(index.dataset, index.version);
      await this.store.start();
      this.elements.counterTotal.textContent = String(index.items.length).padStart(2, "0");
      this.elements.app.dataset.dataset = index.dataset;
      this.elements.app.dataset.totalPrimitives = String(index.totalPrimitives);
      await this.load({ index: 0, reason: "initial", initial: true });
      this.scheduleAuto(this.autoInterval);
    } catch (error) {
      this.showFatalError(error);
    }
  }

  private bindEvents(): void {
    this.elements.previous.addEventListener("click", () => {
      this.noteInteraction();
      void this.step(-1, "previous");
    });
    this.elements.next.addEventListener("click", () => {
      this.noteInteraction();
      void this.step(1, "next");
    });

    this.elements.heroImage.addEventListener("dblclick", (event) => {
      event.preventDefault();
      if (!this.zoomOpen) this.openZoom(performance.now());
    });

    this.elements.heroStage.addEventListener("pointerdown", (event) => {
      if (event.button !== 0) return;
      this.swipe = {
        pointerId: event.pointerId,
        x: event.clientX,
        y: event.clientY,
        time: performance.now(),
        target: event.target
      };
    });

    this.elements.heroStage.addEventListener("pointerup", (event) => {
      const start = this.swipe;
      this.swipe = null;
      if (!start || start.pointerId !== event.pointerId) return;
      const dx = event.clientX - start.x;
      const dy = event.clientY - start.y;
      if (Math.abs(dx) > 56 && Math.abs(dx) > Math.abs(dy) * 1.25) {
        this.noteInteraction();
        void this.step(dx < 0 ? 1 : -1, dx < 0 ? "next" : "previous");
        return;
      }
      if (Math.abs(dx) < 24 && Math.abs(dy) < 24 && performance.now() - start.time < 420) {
        this.detectDoubleTap(event, start.target);
      }
    });

    this.elements.heroStage.addEventListener("pointercancel", () => {
      this.swipe = null;
    });

    this.elements.zoomClose.addEventListener("click", () => this.closeZoom());
    this.elements.zoomLayer.addEventListener("click", (event) => {
      if (event.target === this.elements.zoomLayer) this.closeZoom();
    });
    this.elements.zoomViewport.addEventListener("wheel", (event) => {
      if (!this.zoomOpen) return;
      event.preventDefault();
      const next = this.zoomScale + (event.deltaY < 0 ? 0.22 : -0.22);
      this.zoomScale = Math.max(1, Math.min(5, next));
      this.applyZoomTransform();
    }, { passive: false });
    this.elements.zoomViewport.addEventListener("pointerdown", (event) => {
      if (!this.zoomOpen || event.button !== 0) return;
      this.drag = {
        pointerId: event.pointerId,
        x: event.clientX,
        y: event.clientY,
        panX: this.panX,
        panY: this.panY
      };
      this.elements.zoomViewport.setPointerCapture(event.pointerId);
    });
    this.elements.zoomViewport.addEventListener("pointermove", (event) => {
      if (!this.drag || this.drag.pointerId !== event.pointerId) return;
      this.panX = this.drag.panX + (event.clientX - this.drag.x);
      this.panY = this.drag.panY + (event.clientY - this.drag.y);
      this.applyZoomTransform();
    });
    const endDrag = (event: PointerEvent) => {
      if (this.drag?.pointerId === event.pointerId) this.drag = null;
    };
    this.elements.zoomViewport.addEventListener("pointerup", endDrag);
    this.elements.zoomViewport.addEventListener("pointercancel", endDrag);

    window.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && this.zoomOpen) {
        this.closeZoom();
        return;
      }
      if (this.zoomOpen) return;
      if (event.key === "ArrowLeft") {
        this.noteInteraction();
        void this.step(-1, "previous");
      } else if (event.key === "ArrowRight") {
        this.noteInteraction();
        void this.step(1, "next");
      }
    });

    document.addEventListener("visibilitychange", () => {
      if (!document.hidden && this.autoplayEnabled) this.scheduleAuto(this.autoInterval);
    });
  }

  private detectDoubleTap(event: PointerEvent, originalTarget: EventTarget | null): void {
    if (this.zoomOpen) return;
    if (!(originalTarget instanceof Element) || !originalTarget.closest("#hero-image")) return;
    const now = performance.now();
    const distance = Math.hypot(event.clientX - this.lastTap.x, event.clientY - this.lastTap.y);
    if (now - this.lastTap.time < 360 && distance < 34) {
      this.openZoom(now);
      this.lastTap = { time: 0, x: 0, y: 0 };
    } else {
      this.lastTap = { time: now, x: event.clientX, y: event.clientY };
    }
  }

  private async step(delta: number, reason: SwitchMetric["reason"]): Promise<void> {
    if (!this.indexData) return;
    const total = this.indexData.items.length;
    if (total === 0) return;
    const next = (this.currentPosition + delta + total) % total;
    await this.load({ index: next, reason });
  }

  private async load({ index, reason, initial = false }: LoadOptions): Promise<void> {
    const manifest = this.indexData;
    const store = this.store;
    if (!manifest || !store) return;
    const summary = manifest.items[index];
    if (!summary) return;

    const token = ++this.loadToken;
    const startedAt = performance.now();
    const bytesAtStart = store.stats.networkBytes;
    this.closeZoom();
    this.clearAutoTimer();
    this.releaseCurrentMedia();
    this.elements.exhibit.dataset.ready = "false";
    this.elements.exhibit.classList.add("is-switching");
    this.elements.heroStage.classList.add("is-loading");
    this.elements.heroStage.classList.remove("has-failure");
    this.elements.lineStage.classList.add("is-loading");
    this.elements.heroFallback.hidden = true;
    this.elements.lineFallback.hidden = true;
    this.elements.heroImage.hidden = false;
    this.elements.lineImage.hidden = false;

    let item: Exhibit;
    try {
      item = summary.id === manifest.first.id ? manifest.first : await this.repository.load(summary);
    } catch (error) {
      if (token === this.loadToken) this.showExhibitLoadError(summary.title, error);
      return;
    }
    if (token !== this.loadToken) return;

    this.currentItem = item;
    this.currentPosition = index;
    this.renderText(item, index, manifest.items.length);

    let firstImageMs = 0;
    let failedHero = false;
    let failedLine = false;
    const heroTask: Promise<void> = (async () => {
      try {
        const asset = await store.get(item.hero.src);
        if (token !== this.loadToken) return;
        const url = await displayBlob(this.elements.heroImage, asset.blob);
        if (token !== this.loadToken) {
          URL.revokeObjectURL(url);
          return;
        }
        this.currentHeroUrl = url;
        this.elements.heroImage.alt = item.hero.alt;
        this.elements.heroImage.dataset.assetFromCache = String(asset.fromCache);
        this.elements.heroImage.dataset.sourceSrc = item.hero.src;
        this.elements.heroStage.classList.remove("has-failure");
        this.elements.zoomImage.src = url;
        this.elements.zoomImage.dataset.sourceSrc = item.hero.src;
        void this.elements.zoomImage.decode().catch(() => undefined);
        await nextPaint();
        if (token === this.loadToken) firstImageMs = performance.now() - startedAt;
      } catch (error) {
        failedHero = true;
        await this.showHeroFailure(error);
      }
    })();

    const lineTask: Promise<void> = (async () => {
      try {
        const asset = await store.get(item.lineArt.src);
        if (token !== this.loadToken) return;
        const url = await displayBlob(this.elements.lineImage, asset.blob);
        if (token !== this.loadToken) {
          URL.revokeObjectURL(url);
          return;
        }
        this.currentLineUrl = url;
        this.elements.lineImage.alt = item.lineArt.alt;
        this.elements.lineImage.dataset.assetFromCache = String(asset.fromCache);
        this.elements.lineImage.dataset.sourceSrc = item.lineArt.src;
      } catch (error) {
        failedLine = true;
        if (token === this.loadToken) await this.showLineFailure(error);
      }
    })();

    await Promise.all([heroTask, lineTask]);
    if (token !== this.loadToken) return;
    if (!firstImageMs) firstImageMs = performance.now() - startedAt;
    await document.fonts.ready;
    if (token !== this.loadToken) return;

    this.elements.heroStage.classList.remove("is-loading");
    this.elements.lineStage.classList.remove("is-loading");
    this.elements.exhibit.classList.remove("is-switching");
    await nextPaint();
    if (token !== this.loadToken) return;
    this.elements.exhibit.dataset.ready = "true";
    this.elements.exhibit.dataset.currentId = item.id;
    this.elements.exhibit.dataset.currentPosition = String(index);

    const metric: SwitchMetric = {
      id: item.id,
      reason,
      bytes: Math.max(0, store.stats.networkBytes - bytesAtStart),
      firstImageMs: Math.round(firstImageMs * 10) / 10,
      readyMs: Math.round((performance.now() - startedAt) * 10) / 10,
      failedHero,
      failedLine
    };
    this.metrics.syncCache(store.stats);
    this.metrics.addSwitch(metric, initial);
    if (initial) {
      this.metrics.markInteractive(metric);
      this.elements.app.classList.add("is-interactive");
      this.elements.liveRegion.textContent =
        `${item.title}。${item.eraTags.join("、")}。左右滑动切换展项。`;
      document.dispatchEvent(new CustomEvent("exhibit-interactive", { detail: metric }));
    } else {
      this.elements.liveRegion.textContent = `已切换至${item.title}`;
      document.dispatchEvent(new CustomEvent("exhibit-ready", { detail: metric }));
    }

    this.schedulePrefetch(index);
    this.scheduleAuto(initial ? this.autoInterval : this.autoInterval);
  }

  private renderText(item: Exhibit, index: number, total: number): void {
    this.elements.title.textContent = item.title;
    this.elements.accession.textContent = item.accession ? `藏品编号 ${item.accession}` : "";
    this.elements.description.textContent = item.description;
    this.elements.eraTags.replaceChildren();
    for (const tag of item.eraTags) {
      const listItem = document.createElement("li");
      listItem.textContent = tag;
      listItem.dataset.era = tag;
      this.elements.eraTags.append(listItem);
    }
    this.elements.eraEmpty.hidden = item.eraTags.length > 0;
    this.elements.counterCurrent.textContent = String(index + 1).padStart(2, "0");
    this.elements.progress.style.setProperty("--progress", String((index + 1) / total));
  }

  private async showHeroFailure(error: unknown): Promise<void> {
    console.warn("Hero image unavailable", error);
    this.elements.heroImage.hidden = true;
    this.elements.heroImage.removeAttribute("src");
    this.elements.heroFallback.hidden = false;
    this.elements.heroStage.classList.add("has-failure");
    this.elements.heroStage.classList.remove("is-loading");
    await nextPaint();
  }

  private async showLineFailure(error: unknown): Promise<void> {
    console.warn("Line image unavailable", error);
    this.elements.lineImage.hidden = true;
    this.elements.lineImage.removeAttribute("src");
    this.elements.lineFallback.hidden = false;
    this.elements.lineStage.classList.remove("is-loading");
    await nextPaint();
  }

  private releaseCurrentMedia(): void {
    this.elements.heroImage.removeAttribute("src");
    this.elements.lineImage.removeAttribute("src");
    this.elements.zoomImage.removeAttribute("src");
    this.elements.heroImage.removeAttribute("data-source-src");
    this.elements.lineImage.removeAttribute("data-source-src");
    this.elements.zoomImage.removeAttribute("data-source-src");
    if (this.currentHeroUrl) URL.revokeObjectURL(this.currentHeroUrl);
    if (this.currentLineUrl) URL.revokeObjectURL(this.currentLineUrl);
    this.currentHeroUrl = null;
    this.currentLineUrl = null;
  }

  private openZoom(inputAt: number): void {
    if (!this.currentHeroUrl || !this.currentItem) return;
    this.zoomOpen = true;
    this.zoomInputAt = inputAt;
    this.zoomScale = 2.35;
    this.panX = 0;
    this.panY = 0;
    if (this.elements.zoomImage.src !== this.currentHeroUrl) {
      this.elements.zoomImage.src = this.currentHeroUrl;
    }
    this.elements.zoomImage.alt = `${this.currentItem.title}纹饰放大图`;
    this.elements.zoomLayer.dataset.exhibitId = this.currentItem.id;
    this.elements.zoomLayer.hidden = false;
    this.applyZoomTransform();
    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        if (!this.zoomOpen) return;
        this.metrics.addZoom({
          latencyMs: Math.round((performance.now() - this.zoomInputAt) * 10) / 10,
          at: performance.now()
        });
      });
    });
    (globalThis as { __EXHIBIT_ZOOM_OPEN__?: boolean }).__EXHIBIT_ZOOM_OPEN__ = true;
  }

  private closeZoom(): void {
    if (!this.zoomOpen) return;
    this.zoomOpen = false;
    this.drag = null;
    this.elements.zoomLayer.hidden = true;
    this.elements.zoomImage.removeAttribute("src");
    (globalThis as { __EXHIBIT_ZOOM_OPEN__?: boolean }).__EXHIBIT_ZOOM_OPEN__ = false;
  }

  private applyZoomTransform(): void {
    this.elements.zoomImage.style.setProperty("--zoom-scale", String(this.zoomScale));
    this.elements.zoomImage.style.setProperty("--pan-x", `${this.panX}px`);
    this.elements.zoomImage.style.setProperty("--pan-y", `${this.panY}px`);
  }

  private schedulePrefetch(position: number): void {
    clearTimeout(this.prefetchTimer);
    this.prefetchTimer = window.setTimeout(() => {
      const idle = (globalThis as {
        requestIdleCallback?: (callback: () => void, options?: { timeout: number }) => number;
      }).requestIdleCallback;
      if (idle) idle(() => this.prefetchNeighbors(position), { timeout: 1200 });
      else this.prefetchNeighbors(position);
    }, PREFETCH_DELAY);
  }

  private prefetchNeighbors(position: number): void {
    const manifest = this.indexData;
    if (!manifest) return;
    for (const delta of [1, 2, -1]) {
      const target = (position + delta + manifest.items.length) % manifest.items.length;
      const summary = manifest.items[target];
      if (summary) this.enqueuePrefetch(summary.id);
    }
    void this.runPrefetch();
  }

  private enqueuePrefetch(id: string): void {
    if (this.prefetched.has(id)) return;
    this.prefetched.add(id);
  }

  private async runPrefetch(): Promise<void> {
    if (this.prefetchRunning) {
      this.prefetchAgain = true;
      return;
    }
    this.prefetchRunning = true;
    try {
      const manifest = this.indexData;
      const store = this.store;
      if (!manifest || !store) return;
      for (const id of this.prefetched) {
        const summary = manifest.items.find((candidate) => candidate.id === id);
        if (!summary) {
          this.prefetched.delete(id);
          continue;
        }
        try {
          const item = summary.id === manifest.first.id ? manifest.first : await this.repository.load(summary);
          await Promise.allSettled([store.get(item.hero.src), store.get(item.lineArt.src)]);
        } catch {
          this.prefetched.delete(id);
        }
      }
      this.metrics.syncCache(store.stats);
    } finally {
      this.prefetchRunning = false;
      if (this.prefetchAgain) {
        this.prefetchAgain = false;
        void this.runPrefetch();
      }
    }
  }

  private noteInteraction(): void {
    this.clearAutoTimer();
    if (this.autoplayEnabled) this.scheduleAuto(INTERACTION_PAUSE);
  }

  private scheduleAuto(delay: number): void {
    if (!this.autoplayEnabled) return;
    this.clearAutoTimer();
    this.autoTimer = window.setTimeout(() => {
      if (!this.indexData || this.zoomOpen) {
        this.scheduleAuto(this.autoInterval);
        return;
      }
      void this.step(1, "auto");
    }, delay);
  }

  private clearAutoTimer(): void {
    if (this.autoTimer) window.clearTimeout(this.autoTimer);
    this.autoTimer = 0;
  }

  private showExhibitLoadError(title: string, error: unknown): void {
    console.error("Exhibit load failed", error);
    this.elements.title.textContent = title;
    this.elements.description.textContent = "本展项资料暂时无法读取，请切换至其他展项。";
    this.elements.eraTags.replaceChildren();
    this.elements.eraEmpty.hidden = false;
    this.elements.exhibit.dataset.ready = "error";
    this.elements.heroStage.classList.remove("is-loading");
    this.elements.lineStage.classList.remove("is-loading");
    this.elements.heroFallback.hidden = false;
    this.elements.lineFallback.hidden = false;
    this.scheduleAuto(this.autoInterval);
  }

  private showFatalError(error: unknown): void {
    console.error("Application failed", error);
    this.root.innerHTML = `
      <div class="boot" role="alert">
        <strong>展签资料暂时无法读取</strong>
        <span>请检查本地托管服务后重新载入。</span>
        <button type="button" class="retry-button">重新载入</button>
      </div>
    `;
    this.root.querySelector(".retry-button")?.addEventListener("click", () => location.reload());
  }
}

const app = new ExhibitApp();
void app.start();
