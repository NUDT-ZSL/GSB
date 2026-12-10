import { captureGeometry, compareGeometry, PROFILE_IDS, type GeometryComparison } from './geometry';
import type {
  ConsistencyReport,
  LegendBundle,
  LegendManifest,
  ProfileDocument,
  ProfileId,
  RouteId,
  WorkbenchState,
  ZoomTiming,
} from './types';

const STORAGE_KEY = 'gsb-profile-workbench-state-v1';
const LEGEND_ASSET_CACHE_KEY = 'gsb-legend-asset-text-v1';

interface PersistedState {
  profileId: ProfileId;
  scaleIndex: number;
  legendEnabled: boolean;
}

interface LegendAssetCacheEntry {
  hash: string;
  text: string;
}

function readPersistedState(): Partial<PersistedState> {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY);
    return raw ? (JSON.parse(raw) as Partial<PersistedState>) : {};
  } catch {
    return {};
  }
}

function readLegendAssetCache(): Record<string, LegendAssetCacheEntry> {
  try {
    const raw = sessionStorage.getItem(LEGEND_ASSET_CACHE_KEY);
    return raw ? (JSON.parse(raw) as Record<string, LegendAssetCacheEntry>) : {};
  } catch {
    return {};
  }
}

function writeLegendAssetCache(cache: Record<string, LegendAssetCacheEntry>): void {
  try {
    sessionStorage.setItem(LEGEND_ASSET_CACHE_KEY, JSON.stringify(cache));
  } catch {
    // 会话存储配额不足时退化为本次页面内内存缓存，不影响一致性。
  }
}

async function sha256Hex(text: string): Promise<string> {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest))
    .map((byte) => byte.toString(16).padStart(2, '0'))
    .join('');
}

function initialRoute(): RouteId {
  return window.location.pathname.startsWith('/legend') ? 'legend' : 'profile';
}

function initialProfileId(): ProfileId {
  const params = new URLSearchParams(window.location.search);
  const requested = params.get('profile') ?? params.get('dataset') ?? params.get('shape');
  if (requested && (PROFILE_IDS as readonly string[]).includes(requested)) return requested as ProfileId;
  const persisted = readPersistedState().profileId;
  if (persisted && (PROFILE_IDS as readonly string[]).includes(persisted)) return persisted;
  return 'single-segment';
}

function initialScaleIndex(): number {
  const params = new URLSearchParams(window.location.search);
  const requested = Number(params.get('scale') ?? params.get('zoom'));
  if (Number.isInteger(requested) && requested >= 0 && requested <= 4) return requested;
  const persisted = readPersistedState().scaleIndex;
  if (typeof persisted === 'number' && Number.isInteger(persisted) && persisted >= 0 && persisted <= 4) return persisted;
  return 2;
}

function initialLegendEnabled(): boolean {
  const params = new URLSearchParams(window.location.search);
  const requested = params.get('legend');
  if (requested === '0' || requested === 'false' || requested === 'off') return false;
  if (requested === '1' || requested === 'true' || requested === 'on') return true;
  return readPersistedState().legendEnabled ?? true;
}

export class WorkbenchController {
  private state: WorkbenchState = {
    route: initialRoute(),
    profileId: initialProfileId(),
    scaleIndex: initialScaleIndex(),
    legendEnabled: initialLegendEnabled(),
    profile: null,
    profileStatus: 'loading',
    profileError: null,
    legend: null,
    legendStatus: 'loading',
    legendError: null,
    ready: false,
    readyAtMs: null,
    zoomRevision: 0,
    returnCount: 0,
  };

  private listeners = new Set<() => void>();
  private profileRequestId = 0;
  private legendRequestId = 0;
  private zoomStartAt: number | null = null;
  private pendingLayoutMs: number | null = null;
  private lastRecordedZoomRevision = -1;
  private savedProfileScrollY = 0;
  readonly zoomTimings: ZoomTiming[] = [];

  constructor() {
    document.documentElement.dataset.gsbRoute = this.state.route;
    document.documentElement.dataset.gsbReady = 'false';
    window.addEventListener('popstate', this.handlePopState);
    void this.bootstrap();
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getSnapshot = (): WorkbenchState => this.state;

  private setState(patch: Partial<WorkbenchState>): void {
    this.state = { ...this.state, ...patch };
    this.persist();
    for (const listener of this.listeners) listener();
  }

  private persist(): void {
    const persisted: PersistedState = {
      profileId: this.state.profileId,
      scaleIndex: this.state.scaleIndex,
      legendEnabled: this.state.legendEnabled,
    };
    try {
      sessionStorage.setItem(STORAGE_KEY, JSON.stringify(persisted));
    } catch {
      // sessionStorage may be unavailable in restricted privacy modes; in-memory state still works.
    }
  }

  private handlePopState = (): void => {
    const route: RouteId = window.location.pathname.startsWith('/legend') ? 'legend' : 'profile';
    this.setState({ route });
    document.documentElement.dataset.gsbRoute = route;
    if (route === 'profile') this.restoreProfileScroll();
  };

  private async bootstrap(): Promise<void> {
    await Promise.all([this.loadProfile(this.state.profileId), this.loadLegend('initial')]);
  }

  async loadProfile(profileId: ProfileId): Promise<void> {
    const requestId = ++this.profileRequestId;
    this.setState({
      profileId,
      profileStatus: 'loading',
      profileError: null,
      ready: false,
      readyAtMs: null,
    });
    document.documentElement.dataset.gsbReady = 'false';

    try {
      const response = await fetch(`/data/profiles/${profileId}.json`, { cache: 'no-cache' });
      if (!response.ok) throw new Error(`剖面资料请求失败：${response.status}`);
      const profile = (await response.json()) as ProfileDocument;
      if (requestId !== this.profileRequestId) return;
      this.setState({ profile, profileStatus: 'ready', profileError: null });
      this.notifyProfileDomRendered();
    } catch (error) {
      if (requestId !== this.profileRequestId) return;
      const message = error instanceof Error ? error.message : String(error);
      this.setState({ profileStatus: 'error', profileError: message });
    }
  }

  async loadLegend(mode: 'initial' | 'reload' = 'initial'): Promise<void> {
    const requestId = ++this.legendRequestId;
    const previousBundle = this.state.legend;
    this.setState({
      legendStatus: mode === 'reload' ? 'syncing' : 'loading',
      legendError: null,
      legend: mode === 'reload' ? null : this.state.legend,
      ready: false,
      readyAtMs: null,
    });
    document.documentElement.dataset.gsbReady = 'false';

    try {
      const manifestResponse = await fetch('/legend/legend-map.json', { cache: 'no-cache' });
      if (!manifestResponse.ok) throw new Error(`图例映射请求失败：${manifestResponse.status}`);
      const manifestText = await manifestResponse.text();
      const manifest = JSON.parse(manifestText) as LegendManifest;
      if (!manifest.entries?.length || !manifest.sheetPath) throw new Error('图例清单缺少条目或图版路径');

      const paths = [manifest.sheetPath, ...manifest.entries.map((entry) => entry.symbolPath)];
      const assetCache = readLegendAssetCache();
      const assetEntries = await Promise.all(
        paths.map(async (path) => {
          const expectedHash = manifest.assetHashes?.[path];
          const cached = assetCache[path];
          if (expectedHash && cached && cached.hash === expectedHash) {
            const cachedBlobUrl = URL.createObjectURL(
              new Blob([cached.text], { type: 'image/svg+xml;charset=utf-8' }),
            );
            return [path, { path, hash: expectedHash, text: cached.text, blobUrl: cachedBlobUrl }] as const;
          }

          const response = await fetch(`/legend/${path}`, { cache: 'no-cache' });
          if (!response.ok) throw new Error(`图例资源请求失败：${path} ${response.status}`);
          const text = await response.text();
          const hash = await sha256Hex(text);
          const blob = new Blob([text], { type: 'image/svg+xml;charset=utf-8' });
          const blobUrl = URL.createObjectURL(blob);
          return [path, { path, hash, text, blobUrl }] as const;
        }),
      );

      if (requestId !== this.legendRequestId) {
        for (const [, asset] of assetEntries) URL.revokeObjectURL(asset.blobUrl);
        return;
      }

      const assets = new Map(assetEntries);
      const manifestHash = await sha256Hex(manifestText);
      const bundle: LegendBundle = {
        manifest,
        manifestHash,
        assets,
        sheetAsset: assets.get(manifest.sheetPath) ?? assetEntries[0][1],
      };
      for (const [path, asset] of assets) {
        assetCache[path] = { hash: asset.hash, text: asset.text };
      }
      writeLegendAssetCache(assetCache);

      this.setState({ legend: bundle, legendStatus: 'ready', legendError: null });
      if (previousBundle) {
        window.setTimeout(() => {
          for (const asset of previousBundle.assets.values()) URL.revokeObjectURL(asset.blobUrl);
        }, 800);
      }
      this.notifyProfileDomRendered();
    } catch (error) {
      if (requestId !== this.legendRequestId) return;
      const message = error instanceof Error ? error.message : String(error);
      this.setState({ legendStatus: 'error', legendError: message });
    }
  }

  setProfile(profileId: ProfileId): void {
    if (profileId === this.state.profileId && this.state.profileStatus === 'ready') return;
    void this.loadProfile(profileId);
  }

  setScaleIndex(scaleIndex: number): void {
    if (scaleIndex === this.state.scaleIndex) return;
    this.zoomStartAt = performance.now();
    this.pendingLayoutMs = null;
    this.setState({ scaleIndex, zoomRevision: this.state.zoomRevision + 1 });
  }

  toggleLegend(): void {
    this.setState({ legendEnabled: !this.state.legendEnabled });
  }

  navigate(route: RouteId): void {
    if (route === 'legend') this.savedProfileScrollY = window.scrollY;
    const path = route === 'legend' ? '/legend' : '/profile';
    if (window.location.pathname !== path) window.history.pushState({}, '', path);
    this.setState({ route, returnCount: route === 'profile' ? this.state.returnCount + 1 : this.state.returnCount });
    document.documentElement.dataset.gsbRoute = route;
    if (route === 'profile') window.requestAnimationFrame(() => this.restoreProfileScroll());
  }

  restoreProfileScroll(): void {
    window.scrollTo(0, this.savedProfileScrollY);
  }

  recordZoomFrame(phase: 'layout' | 'paint'): void {
    const revision = this.state.zoomRevision;
    if (this.zoomStartAt === null || revision === this.lastRecordedZoomRevision) return;
    const elapsed = performance.now() - this.zoomStartAt;
    if (phase === 'layout') {
      this.pendingLayoutMs = elapsed;
      return;
    }
    this.zoomTimings.push({
      revision,
      layoutMs: this.pendingLayoutMs ?? elapsed,
      paintMs: elapsed,
    });
    this.lastRecordedZoomRevision = revision;
    this.zoomStartAt = null;
    this.pendingLayoutMs = null;
  }

  notifyProfileDomRendered(): void {
    if (
      this.state.profileStatus === 'ready' &&
      this.state.legendStatus === 'ready' &&
      !this.state.ready
    ) {
      const readyAtMs = performance.now();
      this.setState({ ready: true, readyAtMs });
      document.documentElement.dataset.gsbReady = 'true';
    }
  }

  getReadyTiming(): { readyAtMs: number | null; nowMs: number } {
    return { readyAtMs: this.state.readyAtMs, nowMs: performance.now() };
  }

  getGeometrySignature(): ReturnType<typeof captureGeometry> {
    return captureGeometry();
  }

  compareGeometrySignature(before: ReturnType<typeof captureGeometry>, after: ReturnType<typeof captureGeometry>): GeometryComparison {
    return compareGeometry(before, after);
  }

  getConsistencyReport(): ConsistencyReport {
    const { profile, legend, legendEnabled } = this.state;
    if (!profile || !legend) {
      return {
        ok: false,
        version: legend?.manifest.version ?? null,
        contentId: legend?.manifest.contentId ?? null,
        layerCount: 0,
        mismatchCount: 999,
        staleHitCount: 0,
        mismatches: ['剖面或图例 Bundle 尚未就绪'],
      };
    }

    const entriesByKey = new Map(legend.manifest.entries.map((entry) => [entry.key, entry]));
    const mismatches: string[] = [];
    let staleHitCount = 0;

    for (const layer of profile.layers) {
      const mappedKey = legend.manifest.mappings[layer.lithologyKey] ?? layer.lithologyKey;
      const entry = entriesByKey.get(mappedKey);
      if (!entry) {
        mismatches.push(`${layer.id}: 缺少映射条目 ${mappedKey}`);
        continue;
      }
      const asset = legend.assets.get(entry.symbolPath);
      const layerPath = document.querySelector<SVGPathElement>(`[data-layer-path="${layer.id}"]`);
      if (layerPath?.dataset.mappedEntryKey !== entry.key) {
        mismatches.push(`${layer.id}: 图层映射 ${layerPath?.dataset.mappedEntryKey ?? 'missing'} !== ${entry.key}`);
      }

      const legendItem = document.querySelector<HTMLLIElement>(`[data-legend-item="${entry.key}"]`);
      if (legendItem?.dataset.unitCode !== entry.code) {
        mismatches.push(`${entry.key}: 图例条目编码 ${legendItem?.dataset.unitCode ?? 'missing'} !== ${entry.code}`);
      }
      const legendSymbol = legendItem?.querySelector<HTMLImageElement>('img[data-legend-symbol]');
      if (legendSymbol?.dataset.contentHash !== asset?.hash) {
        mismatches.push(`${entry.key}: 图例符号哈希不一致`);
      }
      if (legendSymbol?.dataset.legendContentId !== legend.manifest.contentId) staleHitCount += 1;

      if (legendEnabled) {
        const profileSymbol = document.querySelector<SVGImageElement>(`[data-profile-symbol][data-layer-id="${layer.id}"]`);
        if (!profileSymbol) {
          mismatches.push(`${layer.id}: 剖面缺少当前图例符号`);
        } else {
          if (profileSymbol.dataset.contentHash !== asset?.hash) {
            mismatches.push(`${layer.id}: 剖面符号哈希与当前图例不一致`);
          }
          if (profileSymbol.dataset.legendContentId !== legend.manifest.contentId) staleHitCount += 1;
        }
      }
    }

    document.querySelectorAll<HTMLElement>('[data-legend-content-id]').forEach((element) => {
      if (element.dataset.legendContentId !== legend.manifest.contentId) staleHitCount += 1;
    });

    return {
      ok: mismatches.length === 0 && staleHitCount === 0,
      version: legend.manifest.version,
      contentId: legend.manifest.contentId,
      layerCount: profile.layers.length,
      mismatchCount: mismatches.length,
      staleHitCount,
      mismatches: mismatches.slice(0, 30),
    };
  }

  getMarkerReport() {
    const profile = this.state.profile;
    const rows = Array.from(document.querySelectorAll<HTMLElement>('[data-marker-row]')).map((element) => ({
      occurrenceId: element.dataset.markerRow ?? '',
      groupId: element.dataset.markerGroup ?? '',
      recordNo: element.dataset.recordNo ?? '',
    }));
    const domGroups = Array.from(document.querySelectorAll<SVGGElement>('[data-marker-occurrence]')).map((element) => {
      const dot = element.querySelector<SVGCircleElement>('[data-marker-dot]');
      const rect = dot?.getBoundingClientRect();
      return {
        occurrenceId: element.dataset.markerOccurrence ?? '',
        groupId: element.dataset.markerGroup ?? '',
        x: rect ? rect.x + rect.width / 2 : 0,
        y: rect ? rect.y + rect.height / 2 : 0,
      };
    });
    return {
      expected: profile?.marks.length ?? 0,
      rowCount: rows.length,
      domGroupCount: domGroups.length,
      rows,
      domGroups,
    };
  }

  getStateSignature() {
    const state = this.state;
    return {
      route: state.route,
      profileId: state.profileId,
      scaleIndex: state.scaleIndex,
      legendEnabled: state.legendEnabled,
      ready: state.ready,
      scaleLabel: state.profile?.scaleLevels[state.scaleIndex]?.label ?? null,
      legendVersion: state.legend?.manifest.version ?? null,
      legendContentId: state.legend?.manifest.contentId ?? null,
      togglePressed: document.querySelector<HTMLButtonElement>('[data-testid="legend-toggle"]')?.getAttribute('aria-pressed') ?? null,
      routeAttribute: document.documentElement.dataset.gsbRoute ?? null,
      mapTransform: document.querySelector<SVGGElement>('[data-zoom-group]')?.getAttribute('transform') ?? null,
      geometry: captureGeometry(),
    };
  }
}

export const workbench = new WorkbenchController();
