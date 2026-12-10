import "./styles.css";

type ScaleId = "base" | "triple";
type SwitchDirection = "open" | "next" | "prev";

interface AssetInfo {
  url: string;
  width: number;
  height: number;
  bytes: number;
  sha256: string;
  quality: number;
}

interface Drink {
  id: string;
  name: string;
  priceFen: number;
  priceText: string;
  sizeLabel: string;
  volumeMl: number;
  color: number[];
  accent: number[];
  ingredients: string[];
  caloriesKcal: number;
  sugar: string;
  caffeineMg: number;
  tags: string[];
  image: Record<"thumb" | "card" | "hero", AssetInfo>;
}

interface ScaleProfile {
  label: string;
  drinkCount: number;
  orderIds: string[];
  recommendedIds: string[];
}

interface DrinkPayload {
  schema: string;
  seed: number;
  generatedAt: string;
  font: { family: string; url: string; sha256: string };
  scales: Record<ScaleId, ScaleProfile>;
  drinks: Drink[];
}

interface ImageTelemetry {
  drinkId: string;
  tier: string;
  url: string;
  currentSrc: string;
  boundId: string;
  requestStartMs: number;
  loadEndMs: number | null;
  decodeStartMs: number | null;
  decodeMs: number | null;
  decodeEndMs: number | null;
  paintMs: number | null;
  complete: boolean;
  naturalWidth: number;
  error: string | null;
}

interface SwitchRecord {
  seq: number;
  direction: SwitchDirection;
  fromIndex: number | null;
  toIndex: number;
  fromId: string | null;
  toId: string;
  clickStartMs: number;
  readyMs: number | null;
  readableMs: number | null;
  transitionMs: number;
  imageUrl: string;
  actualImageSrc: string;
  imageBoundId: string;
  status: "pending" | "ready" | "error";
  error?: string;
}

interface FrameSample {
  t: number;
  dt: number;
}

interface ElementTimingLike extends PerformanceEntry {
  renderTime?: number;
  loadTime?: number;
  identifier?: string;
}

interface CardSnapshot {
  id: string;
  name: string;
  priceText: string;
  priceFen: number;
  cardRect: RectSnapshot;
  imageRect: RectSnapshot;
  priceRect: RectSnapshot;
  image: ImageTelemetry;
  priceTextContent: string;
}

interface KioskApi {
  buildId: string;
  scale: ScaleId;
  appStartMs: number;
  domRenderedMs: number | null;
  fontReadyMs: number | null;
  firstScreenReadyMs: number | null;
  state: {
    phase: "boot" | "recommend" | "detail";
    index: number;
    activeId: string | null;
    orderIds: string[];
    detailOpen: boolean;
  };
  switches: SwitchRecord[];
  lastSwitch: SwitchRecord | null;
  imageTelemetry: ImageTelemetry[];
  elementEntries: PerformanceEntry[];
  beginFrameWindow: () => void;
  endFrameWindow: () => FrameSample[];
  getFirstScreenSnapshot: () => CardSnapshot[];
  getSession: () => Record<string, unknown>;
}

declare global {
  interface Window {
    __teaKiosk?: KioskApi;
  }
}

interface RectSnapshot {
  x: number;
  y: number;
  width: number;
  height: number;
  top: number;
  left: number;
  right: number;
  bottom: number;
}

const BUILD_ID = "tea-kiosk-20261210-r1";
const TRANSITION_MS = 300;
const FRAME_CAP = 20000;

const appRoot = document.querySelector<HTMLDivElement>("#app");
const urlParams = new URLSearchParams(window.location.search);
const requestedScale = urlParams.get("scale") === "triple" ? "triple" : "base";

const appStartMs = performance.now();
const imageTelemetry: ImageTelemetry[] = [];
const switches: SwitchRecord[] = [];
const elementEntries: PerformanceEntry[] = [];
const frameSamples: FrameSample[] = [];
let frameWindow: FrameSample[] | null = null;
let lastFrameTime = performance.now();
let frameWindowStart = 0;

function startFrameLoop(): void {
  const tick = (now: number): void => {
    const delta = now - lastFrameTime;
    lastFrameTime = now;
    const sample: FrameSample = { t: now, dt: delta };
    if (frameSamples.length < FRAME_CAP) frameSamples.push(sample);
    if (frameWindow) frameWindow.push(sample);
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}

startFrameLoop();

try {
  const observer = new PerformanceObserver((list) => {
    for (const entry of list.getEntries()) elementEntries.push(entry);
  });
  observer.observe({ entryTypes: ["element"] });
} catch {
  elementEntries.length = 0;
}

function escapeHtml(value: string | number): string {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function rectInit(element: Element): RectSnapshot {
  const rect = element.getBoundingClientRect();
  return { x: rect.x, y: rect.y, width: rect.width, height: rect.height, top: rect.top, left: rect.left, right: rect.right, bottom: rect.bottom };
}

function waitForDoubleRaf(): Promise<void> {
  return new Promise((resolve) => {
    requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
  });
}

function waitForTimeout(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

function findImageTelemetry(img: HTMLImageElement): ImageTelemetry | undefined {
  return imageTelemetry.find((item) => item.url === img.dataset.url && item.drinkId === img.dataset.boundId);
}

function bindImage(img: HTMLImageElement, drink: Drink, tier: keyof Drink["image"], options: { responsive?: boolean; priority?: boolean } = {}): ImageTelemetry {
  const asset = drink.image[tier];
  const existing = findImageTelemetry(img);
  if (existing && img.dataset.boundId === drink.id && img.dataset.tier === tier) return existing;

  const record: ImageTelemetry = {
    drinkId: drink.id,
    tier,
    url: asset.url,
    currentSrc: "",
    boundId: drink.id,
    requestStartMs: performance.now(),
    loadEndMs: null,
    decodeStartMs: null,
    decodeMs: null,
    decodeEndMs: null,
    paintMs: null,
    complete: false,
    naturalWidth: 0,
    error: null,
  };
  imageTelemetry.push(record);
  img.dataset.boundId = drink.id;
  img.dataset.tier = tier;
  img.dataset.url = asset.url;
  img.setAttribute("elementtiming", `tea-${tier}-${drink.id}`);
  if (options.priority) img.setAttribute("fetchpriority", "high");

  img.addEventListener("load", () => {
    record.loadEndMs = performance.now();
    record.complete = img.complete;
    record.naturalWidth = img.naturalWidth;
    record.currentSrc = img.currentSrc || asset.url;
    const decodeStart = performance.now();
    record.decodeStartMs = decodeStart;
    Promise.resolve(img.decode ? img.decode() : Promise.resolve())
      .then(async () => {
        record.decodeMs = performance.now() - decodeStart;
        record.decodeEndMs = performance.now();
        await waitForDoubleRaf();
        record.paintMs = performance.now();
        record.currentSrc = img.currentSrc || asset.url;
      })
      .catch((error: unknown) => {
        record.error = error instanceof Error ? error.message : String(error);
      });
  }, { once: true });

  img.addEventListener("error", () => {
    record.error = "image-load-error";
  }, { once: true });

  if (options.responsive && tier === "card") {
    img.srcset = `${drink.image.thumb.url} 480w, ${drink.image.card.url} 800w, ${drink.image.hero.url} 1200w`;
    img.sizes = "(max-width: 900px) 640px, 520px";
    img.src = drink.image.card.url;
  } else {
    img.src = asset.url;
  }
  return record;
}

async function imageReadable(img: HTMLImageElement, timeoutMs = 1800): Promise<ImageTelemetry> {
  const record = findImageTelemetry(img) ?? imageTelemetry.at(-1);
  const started = performance.now();
  while (performance.now() - started < timeoutMs) {
    const current = findImageTelemetry(img);
    if (current && img.complete && img.naturalWidth > 0 && current.paintMs !== null && !current.error) {
      current.currentSrc = img.currentSrc || current.currentSrc;
      return current;
    }
    if (record?.error) throw new Error(record.error);
    await waitForTimeout(16);
  }
  throw new Error(`image-not-readable:${img.dataset.boundId}:${img.dataset.tier}`);
}

function renderRecommendation(payload: DrinkPayload, scale: ScaleId): { grid: HTMLElement; cards: Map<string, HTMLElement> } {
  const profile = payload.scales[scale];
  const byId = new Map(payload.drinks.map((drink) => [drink.id, drink]));
  const grid = document.createElement("section");
  grid.className = "recommend-section";
  grid.setAttribute("aria-labelledby", "recommend-title");
  grid.innerHTML = `
    <div class="section-meta">
      <h2 class="section-title" id="recommend-title">今日推荐 · 到店必点</h2>
      <p class="section-hint">点击卡片查看配料与热量，左右切换连续浏览</p>
    </div>
    <div class="rec-grid" data-rec-grid></div>
  `;
  const cardGrid = grid.querySelector<HTMLElement>("[data-rec-grid]")!;
  const cards = new Map<string, HTMLElement>();

  for (const drinkId of profile.recommendedIds) {
    const drink = byId.get(drinkId);
    if (!drink) throw new Error(`Missing recommended drink ${drinkId}`);
    const card = document.createElement("article");
    card.className = "rec-card";
    card.dataset.drinkId = drink.id;
    card.dataset.position = String(profile.recommendedIds.indexOf(drinkId));
    card.setAttribute("aria-label", `${drink.name}，价格${drink.priceText}`);
    card.innerHTML = `
      <div class="rec-media">
        <img class="cup-thumb" width="480" height="480" alt="${escapeHtml(`${drink.name}杯型缩略图`)}" decoding="async" loading="eager" />
        <span class="size-badge">${escapeHtml(drink.sizeLabel)}</span>
      </div>
      <h3 class="rec-name">${escapeHtml(drink.name)}</h3>
      <div class="rec-tags">${drink.tags.slice(0, 3).map((tag) => `<span class="rec-tag">${escapeHtml(tag)}</span>`).join("")}</div>
      <div class="price-row">
        <div class="price-tag" data-price-tag>
          <span class="price-currency">¥</span><span class="price-value" data-price-value>${escapeHtml(drink.priceFen / 100)}</span>
        </div>
        <span class="price-unit">/ 杯</span>
      </div>
      <button class="open-detail" type="button" data-open-detail aria-label="查看${escapeHtml(drink.name)}配料与热量">查看配料与热量</button>
    `;
    const image = card.querySelector<HTMLImageElement>(".cup-thumb")!;
    const priceValue = card.querySelector<HTMLElement>("[data-price-value]")!;
    priceValue.setAttribute("elementtiming", `price-${drink.id}`);
    bindImage(image, drink, "thumb", { priority: true });
    card.querySelector<HTMLButtonElement>("[data-open-detail]")!.addEventListener("click", () => {
      void kiosk.openDetail(drink.id);
    });
    cardGrid.appendChild(card);
    cards.set(drink.id, card);
  }
  return { grid, cards };
}

function detailCardHtml(drink: Drink): string {
  return `
    <article class="detail-card">
      <div class="detail-media">
        <img class="detail-cup" width="800" height="800" alt="${escapeHtml(`${drink.name}杯型图`)}" decoding="async" />
      </div>
      <div class="detail-info">
        <p class="detail-kicker">${escapeHtml(drink.id)} · ${escapeHtml(drink.tags[0] ?? "推荐")}</p>
        <h2 class="detail-name">${escapeHtml(drink.name)}</h2>
        <div class="detail-price" data-detail-price>
          <span class="price-currency">¥</span><span class="price-value" data-detail-price-value>${escapeHtml(drink.priceText.replace("¥", ""))}</span>
          <span class="detail-size">${escapeHtml(drink.sizeLabel)}</span>
        </div>
        <h3 class="ingredient-title">配料</h3>
        <ul class="ingredient-list">${drink.ingredients.map((ingredient) => `<li>${escapeHtml(ingredient)}</li>`).join("")}</ul>
        <h3 class="nutrition-title">热量与口味</h3>
        <div class="nutrition-row">
          <span class="nutrition-chip">热量 ${drink.caloriesKcal} kcal</span>
          <span class="nutrition-chip">${escapeHtml(drink.sugar)}</span>
          <span class="nutrition-chip">咖啡因 ${drink.caffeineMg} mg</span>
        </div>
      </div>
    </article>
  `;
}

function renderDetailOverlay(payload: DrinkPayload, scale: ScaleId): { overlay: HTMLElement; viewport: HTMLElement; slots: HTMLElement[] } {
  const profile = payload.scales[scale];
  const overlay = document.createElement("div");
  overlay.className = "detail-overlay";
  overlay.dataset.detailOverlay = "";
  overlay.setAttribute("role", "dialog");
  overlay.setAttribute("aria-modal", "true");
  overlay.setAttribute("aria-label", "饮品配料与热量横向切换");
  overlay.innerHTML = `
    <section class="detail-panel" role="document">
      <header class="detail-topbar">
        <div class="detail-title-group">
          <p>配料与热量说明</p>
          <strong data-detail-current-title>选择一杯查看</strong>
        </div>
        <button class="icon-button" type="button" data-close-detail aria-label="关闭详情">×</button>
      </header>
      <div class="carousel-viewport">
      </div>
      <footer class="carousel-controls">
        <button class="nav-button" type="button" data-prev aria-label="上一张饮品卡片">‹</button>
        <div class="position-readout" data-position-readout>
          <span data-position-current>0 / ${profile.orderIds.length}</span>
          <small data-position-id>未选择</small>
        </div>
        <button class="nav-button" type="button" data-next aria-label="下一张饮品卡片">›</button>
      </footer>
    </section>
  `;
  const viewport = overlay.querySelector<HTMLElement>(".carousel-viewport")!;
  const stage = document.createElement("div");
  stage.className = "carousel-stage";
  const slots = [0, 1].map((slotIndex) => {
    const slot = document.createElement("section");
    slot.className = "detail-slide";
    slot.dataset.slot = slotIndex === 0 ? "A" : "B";
    slot.setAttribute("aria-hidden", "true");
    stage.appendChild(slot);
    return slot;
  });
  viewport.appendChild(stage);

  overlay.querySelector<HTMLButtonElement>("[data-close-detail]")!.addEventListener("click", () => kiosk.closeDetail());
  overlay.querySelector<HTMLButtonElement>("[data-prev]")!.addEventListener("click", () => void kiosk.switchByDirection("prev"));
  overlay.querySelector<HTMLButtonElement>("[data-next]")!.addEventListener("click", () => void kiosk.switchByDirection("next"));
  window.addEventListener("keydown", (event) => {
    if (!kiosk.isDetailOpen()) return;
    if (event.key === "ArrowLeft") void kiosk.switchByDirection("prev");
    if (event.key === "ArrowRight") void kiosk.switchByDirection("next");
    if (event.key === "Escape") kiosk.closeDetail();
  });
  return { overlay, viewport, slots };
}

class TeaKiosk {
  readonly buildId = BUILD_ID;
  readonly scale: ScaleId = requestedScale;
  private byId = new Map<string, Drink>();
  private orderIds: string[] = [];
  private overlay!: HTMLElement;
  private slots: HTMLElement[] = [];
  private activeSlotIndex = 0;
  private preloadedImageUrls = new Set<string>();
  private positionReadout!: HTMLElement;
  private positionId!: HTMLElement;
  private currentTitle!: HTMLElement;
  private index = 0;
  private activeId: string | null = null;
  private phase: KioskApi["state"]["phase"] = "boot";
  private domRenderedMs: number | null = null;
  private fontReadyMs: number | null = null;
  private firstScreenReadyMs: number | null = null;
  private switchSeq = 0;
  private busy = false;

  async init(payload: DrinkPayload): Promise<void> {
    this.byId = new Map(payload.drinks.map((drink) => [drink.id, drink]));
    this.orderIds = payload.scales[this.scale].orderIds.slice();

    const shell = document.createElement("div");
    shell.className = "app-shell";
    shell.innerHTML = `
      <header class="topbar">
        <div class="brand">
          <div class="brand-mark" aria-hidden="true">岚</div>
          <div class="brand-text">
            <p class="brand-title">青岚茶事</p>
            <p class="brand-subtitle">门店自助点单大屏 · 当日推荐</p>
          </div>
        </div>
        <div class="store-meta">
          <strong>开店推荐版</strong><br />
          竖屏终端 · 本地托管构建
        </div>
      </header>
      <section class="hero-heading">
        <h1>今天想喝一杯<em>新鲜茶</em>？</h1>
        <p class="heading-note">四张推荐卡片先呈现杯型与价格；点击任意卡片，横向查看配料、热量与口味说明。</p>
      </section>
    `;
    const recommendation = renderRecommendation(payload, this.scale);
    shell.appendChild(recommendation.grid);
    const footer = document.createElement("footer");
    footer.className = "app-footer";
    footer.innerHTML = `<span>饮品数据、杯型素材与字体均来自本次固定观测批次</span><span class="build-badge">${BUILD_ID} · ${this.scale}</span>`;
    shell.appendChild(footer);
    appRoot!.replaceChildren(shell);

    const detail = renderDetailOverlay(payload, this.scale);
    document.body.appendChild(detail.overlay);
    this.overlay = detail.overlay;
    this.slots = detail.slots;
    this.positionReadout = this.overlay.querySelector("[data-position-current]")!;
    this.positionId = this.overlay.querySelector("[data-position-id]")!;
    this.currentTitle = this.overlay.querySelector("[data-detail-current-title]")!;
    this.domRenderedMs = performance.now() - appStartMs;
    this.phase = "recommend";

    const fontText = "青岚茶事门店自助点单大屏当日推荐饮品卡片杯型缩略图价格标签点击横向切换查看配料与热量说明元大中小杯标准糖少糖无糖温热咖啡因";
    const fontLoads = [
      document.fonts.load("900 58px KioskCN", "¥18"),
      document.fonts.load("800 36px KioskCN", fontText),
      document.fonts.load("700 24px KioskCN", "配料热量"),
    ];
    Promise.allSettled(fontLoads).then(() => {
      this.fontReadyMs = performance.now() - appStartMs;
    });

    await this.waitFirstScreenReadable(recommendation.cards);
  }

  private async waitFirstScreenReadable(cards: Map<string, HTMLElement>): Promise<void> {
    const started = performance.now();
    while (performance.now() - started < 5000) {
      const checks = [...cards.values()].map((card) => {
        const image = card.querySelector<HTMLImageElement>(".cup-thumb")!;
        const telemetry = findImageTelemetry(image);
        return Boolean(telemetry?.paintMs !== null && image.complete && image.naturalWidth > 0);
      });
      const fontOk = document.fonts.check("800 34px KioskCN", "¥18") || document.fonts.check("800 34px", "¥18");
      if (checks.every(Boolean) && fontOk) {
        await waitForDoubleRaf();
        this.firstScreenReadyMs = performance.now() - appStartMs;
        return;
      }
      await waitForTimeout(20);
    }
    this.firstScreenReadyMs = performance.now() - appStartMs;
  }

  isDetailOpen(): boolean {
    return this.overlay?.classList.contains("is-open") ?? false;
  }

  private renderSlot(slot: HTMLElement, drink: Drink): HTMLImageElement {
    slot.dataset.drinkId = drink.id;
    slot.dataset.index = String(this.orderIds.indexOf(drink.id));
    slot.innerHTML = detailCardHtml(drink);
    const image = slot.querySelector<HTMLImageElement>(".detail-cup")!;
    bindImage(image, drink, "card", { priority: true });
    return image;
  }

  private preloadNeighbors(index: number): void {
    for (const neighborIndex of [index - 1, index + 1]) {
      if (neighborIndex < 0 || neighborIndex >= this.orderIds.length) continue;
      const drink = this.byId.get(this.orderIds[neighborIndex]);
      if (!drink) continue;
      const url = drink.image.card.url;
      if (this.preloadedImageUrls.has(url)) continue;
      this.preloadedImageUrls.add(url);
      const preload = new Image();
      preload.decoding = "async";
      preload.src = url;
    }
  }

  private clearSlotAnimationClasses(slot: HTMLElement): void {
    slot.classList.remove("is-entering-next", "is-leaving-next", "is-entering-prev", "is-leaving-prev");
  }

  private waitForSlotAnimation(slot: HTMLElement): Promise<void> {
    return new Promise((resolve) => {
      let settled = false;
      const finish = (): void => {
        if (settled) return;
        settled = true;
        slot.removeEventListener("animationend", onAnimationEnd);
        window.clearTimeout(timer);
        resolve();
      };
      const onAnimationEnd = (event: AnimationEvent): void => {
        if (event.target === slot && event.animationName.startsWith("tea-")) finish();
      };
      slot.addEventListener("animationend", onAnimationEnd);
      const timer = window.setTimeout(finish, TRANSITION_MS + 100);
    });
  }

  private updateReadout(): void {
    const id = this.orderIds[this.index];
    const drink = this.byId.get(id);
    this.positionReadout.textContent = `${this.index + 1} / ${this.orderIds.length}`;
    this.positionId.textContent = `${id} · ${drink?.name ?? ""} · ${drink?.priceText ?? ""}`;
    this.currentTitle.textContent = `${drink?.name ?? ""} ${drink?.priceText ?? ""}`;
  }

  async openDetail(drinkId: string): Promise<void> {
    const index = this.orderIds.indexOf(drinkId);
    if (index < 0) throw new Error(`Unknown drink ${drinkId}`);
    this.overlay.classList.add("is-open");
    this.overlay.style.display = "flex";
    this.phase = "detail";
    await this.runSwitch("open", null, index);
  }

  async closeDetail(): Promise<void> {
    this.overlay.classList.remove("is-open");
    this.overlay.style.display = "";
    this.phase = "recommend";
  }

  async switchByDirection(direction: "next" | "prev"): Promise<void> {
    if (this.busy || !this.isDetailOpen()) return;
    const nextIndex = direction === "next" ? this.index + 1 : this.index - 1;
    if (nextIndex < 0 || nextIndex >= this.orderIds.length) return;
    await this.runSwitch(direction, this.index, nextIndex);
  }

  private async runSwitch(direction: SwitchDirection, fromIndex: number | null, toIndex: number): Promise<SwitchRecord> {
    this.busy = true;
    const toId = this.orderIds[toIndex];
    const fromId = fromIndex === null ? null : this.orderIds[fromIndex];
    const clickStartMs = performance.now() - appStartMs;
    const record: SwitchRecord = {
      seq: ++this.switchSeq,
      direction,
      fromIndex,
      toIndex,
      fromId,
      toId,
      clickStartMs,
      readyMs: null,
      readableMs: null,
      transitionMs: TRANSITION_MS,
      imageUrl: this.byId.get(toId)!.image.card.url,
      actualImageSrc: "",
      imageBoundId: toId,
      status: "pending",
    };
    switches.push(record);

    let activeImage: HTMLImageElement | null = null;
    let imageRecord: ImageTelemetry | null = null;

    try {
      this.index = toIndex;
      this.activeId = toId;
      this.updateReadout();

      if (direction === "open") {
        this.activeSlotIndex = 0;
        const activeSlot = this.slots[0];
        const idleSlot = this.slots[1];
        this.clearSlotAnimationClasses(activeSlot);
        this.clearSlotAnimationClasses(idleSlot);
        idleSlot.classList.remove("is-active");
        idleSlot.setAttribute("aria-hidden", "true");
        idleSlot.innerHTML = "";
        delete idleSlot.dataset.drinkId;
        activeSlot.classList.add("is-active");
        activeSlot.setAttribute("aria-hidden", "false");
        activeImage = this.renderSlot(activeSlot, this.byId.get(toId)!);
        this.preloadNeighbors(toIndex);
        imageRecord = await imageReadable(activeImage);
        await waitForDoubleRaf();
      } else {
        const outgoingSlot = this.slots[this.activeSlotIndex];
        const incomingSlot = this.slots[1 - this.activeSlotIndex];
        this.clearSlotAnimationClasses(outgoingSlot);
        this.clearSlotAnimationClasses(incomingSlot);
        outgoingSlot.classList.remove("is-active");
        outgoingSlot.setAttribute("aria-hidden", "true");
        outgoingSlot.classList.add(direction === "next" ? "is-leaving-next" : "is-leaving-prev");
        incomingSlot.innerHTML = "";
        activeImage = this.renderSlot(incomingSlot, this.byId.get(toId)!);
        incomingSlot.classList.add(direction === "next" ? "is-entering-next" : "is-entering-prev");
        incomingSlot.setAttribute("aria-hidden", "false");
        this.preloadNeighbors(toIndex);
        [imageRecord] = await Promise.all([
          imageReadable(activeImage),
          this.waitForSlotAnimation(incomingSlot),
        ]);
        await waitForDoubleRaf();

        this.clearSlotAnimationClasses(outgoingSlot);
        this.clearSlotAnimationClasses(incomingSlot);
        outgoingSlot.classList.remove("is-active");
        outgoingSlot.setAttribute("aria-hidden", "true");
        incomingSlot.classList.add("is-active");
        incomingSlot.setAttribute("aria-hidden", "false");
        this.activeSlotIndex = 1 - this.activeSlotIndex;
      }

      const activeSlot = this.slots[this.activeSlotIndex];
      const actualId = activeSlot.dataset.drinkId ?? "";
      const actualImage = activeSlot.querySelector<HTMLImageElement>(".detail-cup")!;
      const actualImageBound = actualImage.dataset.boundId ?? "";
      const expectedPrice = this.byId.get(toId)!.priceText;
      const actualPrice = activeSlot.querySelector<HTMLElement>("[data-detail-price-value]")?.textContent?.trim() ?? "";
      const ingredientText = activeSlot.querySelector(".ingredient-list")?.textContent?.replaceAll(/\s+/g, " ").trim() ?? "";
      const ingredientMatches = this.byId.get(toId)?.ingredients.every((ingredient) => ingredientText.includes(ingredient)) ?? false;
      if (actualId !== toId || actualImageBound !== toId || actualPrice !== expectedPrice.replace("¥", "") || !ingredientMatches) {
        throw new Error(`binding mismatch expected=${toId} actualSlide=${actualId} image=${actualImageBound} price=${actualPrice} ingredientsOk=${ingredientMatches}`);
      }

      record.actualImageSrc = imageRecord?.currentSrc ?? "";
      record.imageBoundId = actualImageBound;
      record.readyMs = performance.now() - appStartMs;
      record.readableMs = record.readyMs - clickStartMs;
      record.status = "ready";
    } catch (error) {
      record.status = "error";
      record.error = error instanceof Error ? error.message : String(error);
    } finally {
      this.busy = false;
    }
    return record;
  }

  beginFrameWindow(): void {
    frameWindow = [];
    frameWindowStart = performance.now();
  }

  endFrameWindow(): FrameSample[] {
    const samples = frameWindow ?? [];
    frameWindow = null;
    return samples.map((sample) => ({ ...sample }));
  }

  getFirstScreenSnapshot(): CardSnapshot[] {
    return [...document.querySelectorAll<HTMLElement>(".rec-card")].map((card) => {
      const id = card.dataset.drinkId!;
      const image = card.querySelector<HTMLImageElement>(".cup-thumb")!;
      const telemetry = findImageTelemetry(image) ?? imageTelemetry.find((item) => item.drinkId === id);
      return {
        id,
        name: card.querySelector(".rec-name")?.textContent?.trim() ?? "",
        priceText: card.querySelector("[data-price-value]")?.textContent?.trim() ?? "",
        priceFen: this.byId.get(id)?.priceFen ?? 0,
        cardRect: rectInit(card),
        imageRect: rectInit(image),
        priceRect: rectInit(card.querySelector("[data-price-tag]")!),
        image: telemetry ?? {
          drinkId: id, tier: "thumb", url: image.dataset.url ?? "", currentSrc: image.currentSrc, boundId: image.dataset.boundId ?? "",
          requestStartMs: 0, loadEndMs: null, decodeStartMs: null, decodeMs: null, decodeEndMs: null, paintMs: null,
          complete: image.complete, naturalWidth: image.naturalWidth, error: null,
        },
        priceTextContent: card.querySelector("[data-price-tag]")?.textContent?.replaceAll(/\s+/g, " ").trim() ?? "",
      };
    });
  }

  getSession(): Record<string, unknown> {
    return {
      buildId: BUILD_ID,
      scale: this.scale,
      appStartMs,
      domRenderedMs: this.domRenderedMs,
      fontReadyMs: this.fontReadyMs,
      firstScreenReadyMs: this.firstScreenReadyMs,
      state: {
        phase: this.phase,
        index: this.index,
        activeId: this.activeId,
        orderIds: this.orderIds,
        detailOpen: this.isDetailOpen(),
      },
      switches: switches.map((record) => ({ ...record })),
      imageTelemetry: imageTelemetry.map((record) => ({ ...record })),
      elementEntries: elementEntries.map((entry) => {
        const timing = entry as ElementTimingLike;
        return {
        name: entry.name,
        entryType: entry.entryType,
        startTime: entry.startTime,
        duration: entry.duration,
        renderTime: timing.renderTime ?? null,
        loadTime: timing.loadTime ?? null,
        identifier: timing.identifier ?? null,
        };
      }),
      frameWindowStart,
    };
  }
}

const kiosk = new TeaKiosk();

const api: KioskApi = {
  buildId: BUILD_ID,
  scale: requestedScale,
  appStartMs,
  get domRenderedMs() { return kiosk.getSession().domRenderedMs as number | null; },
  get fontReadyMs() { return kiosk.getSession().fontReadyMs as number | null; },
  get firstScreenReadyMs() { return kiosk.getSession().firstScreenReadyMs as number | null; },
  state: new Proxy({} as KioskApi["state"], {
    get: (_target, property) => (kiosk.getSession().state as Record<string, unknown>)[property as string],
  }),
  switches,
  get lastSwitch() { return switches.at(-1) ?? null; },
  imageTelemetry,
  elementEntries,
  beginFrameWindow: () => kiosk.beginFrameWindow(),
  endFrameWindow: () => kiosk.endFrameWindow(),
  getFirstScreenSnapshot: () => kiosk.getFirstScreenSnapshot(),
  getSession: () => kiosk.getSession(),
};

window.__teaKiosk = api;

async function bootstrap(): Promise<void> {
  try {
    const response = await fetch(`./data/drinks.json?scale=${requestedScale}&build=${BUILD_ID}`, { cache: "no-cache" });
    if (!response.ok) throw new Error(`drinks.json HTTP ${response.status}`);
    const payload = (await response.json()) as DrinkPayload;
    await kiosk.init(payload);
  } catch (error) {
    appRoot!.innerHTML = `<main class="boot-screen" role="alert"><p>点单数据加载失败，请联系督导检查本地托管产物。</p><pre>${escapeHtml(error instanceof Error ? error.message : String(error))}</pre></main>`;
    throw error;
  }
}

void bootstrap();
