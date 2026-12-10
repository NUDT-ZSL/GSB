type ResourceGroup = "entry" | "controls" | "legend" | "annotation" | "profileLayer" | "manifest";
type ResourceKind = "html" | "css" | "js" | "svg" | "json" | "png";

interface BootstrapResource {
  id: string;
  businessId: string;
  group: ResourceGroup;
  kind: ResourceKind;
  url: string;
  version: string;
  contentVersion?: string;
  critical?: boolean;
  tileId?: string;
  row?: number;
  col?: number;
}

interface ReleaseBootstrap {
  schemaVersion: number;
  buildId: string;
  releaseVersion: string;
  profileVersion: string;
  legendVersion: string;
  manifestUrl: string;
  generatedAt: string;
  resources: BootstrapResource[];
}

interface ResourceObservation {
  id: string;
  businessId: string;
  url: string;
  group: ResourceGroup;
  kind: ResourceKind;
  version: string;
  critical: boolean;
  startedAtMs: number;
  loadMs?: number;
  availableMs?: number;
  decodedMs?: number;
  status: "loading" | "available" | "error";
  error?: string;
}

interface LegendItem {
  code: string;
  name: string;
  color: string;
  pattern: string;
}

interface LegendData {
  releaseVersion: string;
  legendVersion: string;
  revision: string;
  revisionLabel?: string;
  itemCount: number;
  items: LegendItem[];
}

interface LithologyAnnotation {
  id: string;
  tileId: string;
  x: number;
  y: number;
  code: string;
  name: string;
  depthTopM: number;
  depthBottomM: number;
  confidence: number;
}

interface AnnotationData {
  releaseVersion: string;
  annotationVersion: string;
  count: number;
  annotations: LithologyAnnotation[];
}

interface ManifestLike {
  buildId: string;
  release: { id: string };
  resources: Array<Pick<BootstrapResource, "id" | "url" | "businessId">>;
}

interface AuditSnapshot {
  ready: boolean;
  buildId: string;
  releaseVersion: string;
  profileVersion: string;
  legendVersion: string;
  marks: Record<string, number>;
  resources: ResourceObservation[];
  criticalReadyMs: number | null;
  errors: string[];
  manifestVerified: boolean;
  renderedTileCount: number;
  renderedMarkerCount: number;
  legendItemCount: number;
  controls: number;
}

const bootstrapElement = document.getElementById("release-bootstrap");
if (!bootstrapElement || !bootstrapElement.textContent) {
  throw new Error("Missing release bootstrap");
}
const bootstrap = JSON.parse(bootstrapElement.textContent) as ReleaseBootstrap;

const observations = new Map<string, ResourceObservation>();
const marks: Record<string, number> = {};
const errors: string[] = [];
let manifestVerified = false;
let legendItemCount = 0;
let renderedMarkerCount = 0;
let ready = false;

function mark(name: string): void {
  marks[name] = Number(performance.now().toFixed(3));
}

function recordStart(resource: BootstrapResource): ResourceObservation {
  const observation: ResourceObservation = {
    id: resource.id,
    businessId: resource.businessId,
    url: resource.url,
    group: resource.group,
    kind: resource.kind,
    version: resource.contentVersion ?? resource.version,
    critical: Boolean(resource.critical),
    startedAtMs: Number(performance.now().toFixed(3)),
    status: "loading",
  };
  observations.set(resource.id, observation);
  return observation;
}

function setText(id: string, value: string): void {
  const element = document.getElementById(id);
  if (element) element.textContent = value;
}

function setStatus(id: string, value: string): void {
  setText(id, value);
}

function attachImage(resource: BootstrapResource, image: HTMLImageElement): Promise<void> {
  const observation = recordStart(resource);
  image.setAttribute("src", resource.url);
  image.setAttribute("alt", `${resource.businessId} ${resource.version}`);
  image.width = resource.kind === "svg" ? 1200 : 256;
  image.height = resource.kind === "svg" ? 96 : 256;
  image.loading = "eager";
  image.decoding = "async";
  image.setAttribute("fetchpriority", resource.critical ? "high" : "low");

  return new Promise((resolve) => {
    image.addEventListener(
      "load",
      () => {
        observation.loadMs = Number(performance.now().toFixed(3));
        void image
          .decode()
          .then(() => {
            observation.decodedMs = Number(performance.now().toFixed(3));
            observation.availableMs = observation.decodedMs;
            observation.status = "available";
            resolve();
          })
          .catch(() => {
            observation.availableMs = observation.loadMs;
            observation.status = "available";
            resolve();
          });
      },
      { once: true },
    );
    image.addEventListener(
      "error",
      () => {
        observation.status = "error";
        observation.error = `image load failed: ${resource.url}`;
        errors.push(observation.error);
        resolve();
      },
      { once: true },
    );
  });
}

async function loadJsonResource<T>(resource: BootstrapResource): Promise<T | null> {
  const observation = recordStart(resource);
  try {
    const response = await fetch(resource.url, { cache: "default" });
    if (!response.ok) throw new Error(`HTTP ${response.status} for ${resource.url}`);
    const data = (await response.json()) as T;
    observation.availableMs = Number(performance.now().toFixed(3));
    observation.status = "available";
    return data;
  } catch (error) {
    observation.status = "error";
    observation.error = error instanceof Error ? error.message : String(error);
    errors.push(observation.error);
    return null;
  }
}

function renderLegendData(data: LegendData | null): void {
  if (!data) {
    setStatus("legend-status", "图例数据不可用");
    return;
  }
  legendItemCount = data.items.length;
  setStatus(
    "legend-status",
    `图例 ${data.legendVersion} · ${data.itemCount} 类岩性 · ${data.revisionLabel ?? data.revision}`,
  );
  const accessible = document.getElementById("legend-items");
  if (accessible) {
    accessible.textContent = data.items
      .map((item) => `${item.code} ${item.name}`)
      .join("；");
  }
}

function renderAnnotations(data: AnnotationData | null): void {
  const grid = document.getElementById("tile-grid");
  if (!data || !grid) {
    setText("annotation-count", "岩性标注 0 条");
    return;
  }
  for (const annotation of data.annotations) {
    const cell = grid.querySelector<HTMLElement>(
      `[data-tile-id="${CSS.escape(annotation.tileId)}"]`,
    );
    if (!cell) continue;
    const marker = document.createElement("span");
    marker.className = "lith-marker";
    marker.style.left = `${(annotation.x * 100).toFixed(2)}%`;
    marker.style.top = `${(annotation.y * 100).toFixed(2)}%`;
    marker.title = `${annotation.id} ${annotation.code} ${annotation.name} ${annotation.depthTopM}-${annotation.depthBottomM}m`;
    marker.dataset.annotationId = annotation.id;
    cell.appendChild(marker);
    renderedMarkerCount += 1;
  }
  setText("annotation-count", `岩性标注 ${data.count} 条`);
}

function buildTileCells(): Map<string, HTMLImageElement> {
  const grid = document.getElementById("tile-grid");
  if (!grid) throw new Error("Missing tile grid");
  const images = new Map<string, HTMLImageElement>();
  const tiles = bootstrap.resources
    .filter((resource) => resource.group === "profileLayer")
    .sort((a, b) => (a.row ?? 0) - (b.row ?? 0) || (a.col ?? 0) - (b.col ?? 0));

  for (const tile of tiles) {
    const cell = document.createElement("figure");
    cell.className = "tile-cell";
    cell.dataset.resourceId = tile.id;
    cell.dataset.tileId = tile.tileId ?? tile.businessId;
    const image = document.createElement("img");
    image.className = "tile-image";
    cell.appendChild(image);
    const overlay = document.createElement("span");
    overlay.className = "tile-overlay";
    overlay.textContent = `${tile.tileId ?? tile.businessId} · ${tile.contentVersion ?? tile.version}`;
    cell.appendChild(overlay);
    grid.appendChild(cell);
    images.set(tile.id, image);
  }
  return images;
}

function bindControls(): void {
  const stage = document.getElementById("map-stage");
  const grid = document.getElementById("tile-grid");
  const coordinateReadout = document.getElementById("coordinate-readout");
  let zoom = 1;

  document.getElementById("zoom-in")?.addEventListener("click", () => {
    zoom = Math.min(1.4, Number((zoom + 0.08).toFixed(2)));
    stage?.classList.toggle("is-zoomed", zoom > 1);
  });
  document.getElementById("zoom-out")?.addEventListener("click", () => {
    zoom = Math.max(0.92, Number((zoom - 0.08).toFixed(2)));
    stage?.classList.toggle("is-zoomed", zoom > 1);
  });
  document.getElementById("zoom-reset")?.addEventListener("click", () => {
    zoom = 1;
    stage?.classList.remove("is-zoomed");
  });
  document.getElementById("toggle-annotations")?.addEventListener("click", (event) => {
    const button = event.currentTarget as HTMLButtonElement;
    const hidden = grid?.classList.toggle("annotations-hidden") ?? false;
    button.setAttribute("aria-pressed", String(!hidden));
  });
  document.getElementById("map-stage")?.addEventListener("mousemove", (event) => {
    if (!coordinateReadout) return;
    const rect = (event.currentTarget as HTMLElement).getBoundingClientRect();
    const x = ((event.clientX - rect.left) / rect.width) * 4;
    const y = ((event.clientY - rect.top) / rect.height) * 3;
    coordinateReadout.textContent = `剖面坐标 X ${x.toFixed(2)} / Y ${y.toFixed(2)}`;
  });
}

function installAuditApi(): void {
  const api: AuditSnapshot & { getSnapshot: () => AuditSnapshot } = {
    get ready() {
      return ready;
    },
    get buildId() {
      return bootstrap.buildId;
    },
    get releaseVersion() {
      return bootstrap.releaseVersion;
    },
    get profileVersion() {
      return bootstrap.profileVersion;
    },
    get legendVersion() {
      return bootstrap.legendVersion;
    },
    get marks() {
      return { ...marks };
    },
    get resources() {
      return [...observations.values()];
    },
    get criticalReadyMs() {
      const critical = [...observations.values()].filter((item) => item.critical);
      const available = critical.map((item) => item.availableMs).filter((v): v is number => typeof v === "number");
      return available.length === critical.length && available.length > 0
        ? Math.max(...available)
        : null;
    },
    get errors() {
      return [...errors];
    },
    get manifestVerified() {
      return manifestVerified;
    },
    get renderedTileCount() {
      return document.querySelectorAll<HTMLElement>(".tile-cell").length;
    },
    get renderedMarkerCount() {
      return renderedMarkerCount;
    },
    get legendItemCount() {
      return legendItemCount;
    },
    get controls() {
      return document.querySelectorAll<HTMLButtonElement>(".toolbar button").length;
    },
    getSnapshot() {
      return {
        ready,
        buildId: bootstrap.buildId,
        releaseVersion: bootstrap.releaseVersion,
        profileVersion: bootstrap.profileVersion,
        legendVersion: bootstrap.legendVersion,
        marks: { ...marks },
        resources: [...observations.values()],
        criticalReadyMs: api.criticalReadyMs,
        errors: [...errors],
        manifestVerified,
        renderedTileCount: document.querySelectorAll<HTMLElement>(".tile-cell").length,
        renderedMarkerCount: renderedMarkerCount,
        legendItemCount: legendItemCount,
        controls: document.querySelectorAll<HTMLButtonElement>(".toolbar button").length,
      };
    },
  };
  (window as unknown as { __PROFILE_AUDIT__: typeof api }).__PROFILE_AUDIT__ = api;
}

async function verifyManifest(): Promise<void> {
  try {
    const response = await fetch(bootstrap.manifestUrl, { cache: "default" });
    if (!response.ok) throw new Error(`manifest HTTP ${response.status}`);
    const manifest = (await response.json()) as ManifestLike;
    const bootstrapUrls = new Set(bootstrap.resources.map((resource) => resource.url));
    const manifestUrls = new Set(manifest.resources.map((resource) => resource.url));
    const missingInManifest = [...bootstrapUrls].filter((url) => !manifestUrls.has(url));
    const missingInBootstrap = [...manifestUrls].filter((url) => !bootstrapUrls.has(url));
    if (manifest.buildId !== bootstrap.buildId || manifest.release.id !== bootstrap.releaseVersion) {
      throw new Error("manifest build/version mismatch");
    }
    if (missingInManifest.length > 0 || missingInBootstrap.length > 0) {
      throw new Error(`manifest URL correspondence mismatch: ${JSON.stringify({ missingInManifest, missingInBootstrap })}`);
    }
    manifestVerified = true;
    mark("manifest-verified");
  } catch (error) {
    errors.push(error instanceof Error ? error.message : String(error));
  }
}

async function main(): Promise<void> {
  mark("app-start");
  setText("profile-version", `v${bootstrap.profileVersion}`);
  setText("legend-version", `v${bootstrap.legendVersion}`);
  document.documentElement.dataset.releaseVersion = bootstrap.releaseVersion;
  installAuditApi();
  bindControls();

  const tileImages = buildTileCells();
  const imageJobs: Array<Promise<void>> = [];
  for (const resource of bootstrap.resources) {
    if (resource.kind === "png") {
      const image = tileImages.get(resource.id);
      if (image) imageJobs.push(attachImage(resource, image));
    } else if (resource.kind === "svg" && resource.group === "legend") {
      const legendImage = document.getElementById("legend-strip");
      if (legendImage instanceof HTMLImageElement) {
        imageJobs.push(attachImage(resource, legendImage));
      }
    }
  }

  const legendResource = bootstrap.resources.find((resource) => resource.id === "legend:data");
  const annotationResource = bootstrap.resources.find((resource) => resource.id === "annotation:lithology");
  const legendPromise = legendResource
    ? loadJsonResource<LegendData>(legendResource).then(renderLegendData)
    : Promise.resolve();
  const annotationPromise = annotationResource
    ? loadJsonResource<AnnotationData>(annotationResource).then(renderAnnotations)
    : Promise.resolve();
  const manifestPromise = verifyManifest();

  await Promise.allSettled([...imageJobs, legendPromise, annotationPromise, manifestPromise]);
  mark("resources-settled");
  await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve(undefined))));
  if (document.fonts && document.fonts.ready) await document.fonts.ready.catch(() => undefined);
  mark("ready");
  ready = true;
}

void main();
