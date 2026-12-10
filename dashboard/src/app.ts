import { manifestUrl, statusShardUrl, tileUrl, ROW_HEIGHT } from './config.js';
import { getManifest, getStatus, getTile, setPhase } from './data-client.js';
import { loadFirstScreenFonts, fontStack, loadEnglishFonts } from './font-loader.js';
import { t, formatTime } from './i18n.js';
import type {
  BuildingMeta, FloorRecord, Lang, Manifest, StatusPayload, TilePayload,
} from './types.js';

interface FloorRow {
  buildingId: string;
  buildingName: string;
  floorIndex: number;
  floorCode: string;
  elevatorCount: number;
  shardOrdinal: number;
  tileIndex: number;
}

interface AppState {
  scale: string;
  lang: Lang;
  manifest: Manifest;
  rows: FloorRow[];
  // 每栋楼在 rows 中的起止下标。
  buildingRanges: Map<string, { from: number; to: number; meta: BuildingMeta }>;
  tiles: Map<number, TilePayload>;
  status: Map<string, StatusPayload>;
  // 已请求过的瓦片/状态分片，平移回到视口内不重复请求。
  requestedTiles: Set<number>;
  requestedStatus: Set<string>;
  ttiMarked: boolean;
}

declare global {
  interface Window {
    __ttiMs?: number;
    __appReady?: boolean;
    __dashboard?: { state: AppState };
  }
}

const params = new URLSearchParams(location.search);
const scale = params.get('scale') === 'scale3x' ? 'scale3x' : 'base';

const state: AppState = {
  scale,
  lang: 'zh',
  manifest: null as unknown as Manifest,
  rows: [],
  buildingRanges: new Map(),
  tiles: new Map(),
  status: new Map(),
  requestedTiles: new Set(),
  requestedStatus: new Set(),
  ttiMarked: false,
};

function shardOrdinalFor(floorIndex: number, tileFloors: number): number {
  return Math.floor(floorIndex / tileFloors);
}

function buildRows(manifest: Manifest): FloorRow[] {
  const rows: FloorRow[] = [];
  const tileByBuilding = new Map<string, number>();
  for (const entry of manifest.tileIndex) {
    tileByBuilding.set(`${entry.buildingId}:${entry.floorFrom}`, entry.tileIndex);
  }
  for (const meta of manifest.buildings) {
    const from = rows.length;
    for (let floorIndex = 0; floorIndex < meta.floorCount; floorIndex++) {
      const shardOrdinal = shardOrdinalFor(floorIndex, manifest.tileFloors);
      const floorFrom = shardOrdinal * manifest.tileFloors;
      const tileIndex = tileByBuilding.get(`${meta.id}:${floorFrom}`)!;
      rows.push({
        buildingId: meta.id,
        buildingName: meta.name,
        floorIndex,
        floorCode: '',
        elevatorCount: 0,
        shardOrdinal,
        tileIndex,
      });
    }
    state.buildingRanges.set(meta.id, { from, to: rows.length - 1, meta });
  }
  return rows;
}

/** 计算当前横向视口覆盖的楼栋（视口内 + overscan 一栋）。 */
function visibleBuildings(): BuildingMeta[] {
  const scroller = document.getElementById('pan-viewport')!;
  const left = scroller.scrollLeft;
  const right = left + scroller.clientWidth;
  const out: BuildingMeta[] = [];
  let cursor = 0;
  for (const meta of state.manifest.buildings) {
    const width = buildingWidth(meta);
    const colLeft = cursor;
    const colRight = cursor + width;
    // 与视口实际相交（含 24px 容差）的楼栋才纳入，保证大屏可见瓦片覆盖随宽度增长。
    if (colRight >= left - 24 && colLeft <= right + 24) out.push(meta);
    cursor += width;
  }
  return out;
}

function buildingWidth(meta: BuildingMeta): number {
  // 列宽固定 340px，保证大屏与笔记本同样的瓦片覆盖密度与读数可读宽度。
  void meta;
  return 340;
}

/**
 * 按楼栋加载分片。floorLimit 用于首屏垂直窗口化：
 * 超多电梯楼栋只提前取视口高度内的分片，其余在可交互后补齐，
 * 避免三倍规模下首屏分片数随总楼层数失控。
 */
async function loadBuildingData(metas: BuildingMeta[], floorLimit = Number.POSITIVE_INFINITY): Promise<void> {
  const tileJobs: Promise<void>[] = [];
  const statusJobs: Promise<void>[] = [];

  for (const meta of metas) {
    const range = state.buildingRanges.get(meta.id)!;
    const tileOrdinals = new Set<number>();
    const shardOrdinals = new Set<number>();
    const limitFloor = Math.min(meta.floorCount, floorLimit);
    for (let floorIndex = 0; floorIndex < limitFloor; floorIndex++) {
      const i = range.from + floorIndex;
      tileOrdinals.add(state.rows[i].tileIndex);
      shardOrdinals.add(state.rows[i].shardOrdinal);
    }
    for (const tileIndex of tileOrdinals) {
      if (state.requestedTiles.has(tileIndex)) continue;
      state.requestedTiles.add(tileIndex);
      tileJobs.push(
        getTile<TilePayload>(tileUrl(tileIndex, state.scale)).then((tile) => {
          state.tiles.set(tileIndex, tile);
          for (const floor of tile.floors) {
            const row = state.rows[state.buildingRanges.get(meta.id)!.from + floor.floorIndex];
            row.floorCode = floor.floorCode;
            row.elevatorCount = floor.elevatorCount;
          }
        }),
      );
    }
    for (const shardOrdinal of shardOrdinals) {
      const key = `${meta.id}:${shardOrdinal}`;
      if (state.requestedStatus.has(key)) continue;
      state.requestedStatus.add(key);
      statusJobs.push(
        getStatus<StatusPayload>(statusShardUrl(meta.id, shardOrdinal, state.scale)).then((status) => {
          state.status.set(key, status);
        }),
      );
    }
  }

  await Promise.all([...tileJobs, ...statusJobs]);
}

function statusFor(row: FloorRow): FloorRecord | undefined {
  const status = state.status.get(`${row.buildingId}:${row.shardOrdinal}`);
  return status?.floors.find((floor) => floor.floorIndex === row.floorIndex);
}

function render(): void {
  const lang = state.lang;
  const labels = t(lang);
  document.documentElement.lang = lang;
  document.documentElement.style.fontFamily = fontStack(lang, false);

  const scroller = document.getElementById('pan-viewport')!;
  const visible = visibleBuildings();
  const visibleIds = new Set(visible.map((meta) => meta.id));

  for (const meta of state.manifest.buildings) {
    let column = scroller.querySelector<HTMLElement>(`section[data-building="${meta.id}"]`);
    if (!column) {
      column = document.createElement('section');
      column.className = 'building-col';
      column.dataset.building = meta.id;
      column.style.width = `${buildingWidth(meta)}px`;
      scroller.appendChild(column);
    }
    // 已挂载的列保持原样，平移只增不重建，scrollLeft 与滚动状态不丢失。
    if (column.dataset.mounted === '1') continue;
    if (!visibleIds.has(meta.id)) continue;
    column.dataset.mounted = '1';
    column.classList.remove('col-offscreen');

    const range = state.buildingRanges.get(meta.id)!;
    const head = document.createElement('header');
    head.className = 'building-head';
    head.innerHTML = `
      <h2 style="font-family:${fontStack(lang, true)}">${meta.name}</h2>
      <p class="meta-line">${meta.floorCount}${labels.floors} · ${meta.elevatorTotal}${labels.units}</p>`;
    column.appendChild(head);

    const list = document.createElement('div');
    list.className = 'floor-list';

    for (let floorIndex = 0; floorIndex < meta.floorCount; floorIndex++) {
      const row = state.rows[range.from + floorIndex];
      // 仅渲染已取得图层瓦片的楼层；视口外楼层在补齐后插入，不产生空代号。
      if (!row.floorCode) continue;
      list.appendChild(renderRow(row, labels, lang));
    }
    column.appendChild(list);
  }
}

function reRenderText(): void {
  const labels = t(state.lang);
  document.documentElement.lang = state.lang;
  document.documentElement.style.fontFamily = fontStack(state.lang, false);
  for (const meta of state.manifest.buildings) {
    const column = document.querySelector<HTMLElement>(`section[data-building="${meta.id}"]`);
    if (!column || column.dataset.mounted !== '1') continue;
    const range = state.buildingRanges.get(meta.id)!;
    const head = column.querySelector('.building-head')!;
    head.innerHTML = `
      <h2 style="font-family:${fontStack(state.lang, true)}">${meta.name}</h2>
      <p class="meta-line">${meta.floorCount}${labels.floors} · ${meta.elevatorTotal}${labels.units}</p>`;
    const rows = column.querySelectorAll<HTMLElement>('.floor-row');
    rows.forEach((el, floorIndex) => {
      const row = state.rows[range.from + floorIndex];
      const fresh = renderRow(row, labels, state.lang);
      el.replaceWith(fresh);
    });
  }
}

/** 补齐分片到达后，把新增楼层行增量挂到对应楼栋（不重建已有列）。 */
function appendLoadedRows(): void {
  const labels = t(state.lang);
  for (const meta of state.manifest.buildings) {
    const column = document.querySelector<HTMLElement>(`section[data-building="${meta.id}"]`);
    if (!column || column.dataset.mounted !== '1') continue;
    const range = state.buildingRanges.get(meta.id)!;
    let list = column.querySelector<HTMLElement>('.floor-list');
    if (!list) {
      list = document.createElement('div');
      list.className = 'floor-list';
      column.appendChild(list);
    }
    const existing = list.querySelectorAll('.floor-row').length;
    for (let floorIndex = existing; floorIndex < meta.floorCount; floorIndex++) {
      const row = state.rows[range.from + floorIndex];
      if (!row.floorCode) break;
      list.appendChild(renderRow(row, labels, state.lang));
    }
  }
}

function renderRow(
  row: FloorRow,
  labels: ReturnType<typeof t>,
  lang: Lang,
): HTMLElement {
  const el = document.createElement('article');
  el.className = 'floor-row';
  el.dataset.floor = row.floorCode;
  el.style.height = `${ROW_HEIGHT}px`;

  const record = statusFor(row);
  const fault = record?.lastFault;
  const noRecord = record ? !record.maintained : true;

  el.innerHTML = `
    <div class="cell floor-code" style="font-family:${fontStack(lang, true)}">${row.floorCode}</div>
    <div class="cell elevator-count">${row.elevatorCount}${labels.units}</div>
    <div class="cell fault ${fault ? 'has-fault' : ''}">${
      fault ? fault.code : `<span class="muted">—</span>`
    }</div>
    <div class="cell upgraded">${
      fault ? formatTime(fault.upgradedAt, lang) :
      noRecord ? `<span class="no-record">${labels.noRecord}</span>` :
      `<span class="muted">—</span>`
    }</div>`;
  return el;
}

function markTti(): void {
  if (state.ttiMarked) return;
  state.ttiMarked = true;
  window.__ttiMs = performance.now();
  window.__appReady = true;
  document.documentElement.dataset.tti = '1';
  document.getElementById('skeleton')?.setAttribute('hidden', '');
  setPhase('interactive');
}

async function bootstrap(): Promise<void> {
  setPhase('first-screen-manifest');
  const [manifest] = await Promise.all([
    getManifest<Manifest>(manifestUrl(state.scale)),
    loadFirstScreenFonts(),
  ]);
  state.manifest = manifest;
  state.rows = buildRows(manifest);

  // 首屏：加载初始视口覆盖的楼栋（含相邻楼栋 overscan，换取平移零重复取片）。
  setPhase('first-screen-tiles');
  // 垂直视口窗口化：按笔记本最小视口高度（约 10 行）加 overscan 限制首屏分片。
  const firstScreenFloors = 18;
  await loadBuildingData(visibleBuildings(), firstScreenFloors);

  render();
  // 读数必须在可交互前完整可读：等待下一帧确保 DOM 提交后再标记 TTI。
  requestAnimationFrame(() => requestAnimationFrame(markTti));

  const scroller = document.getElementById('pan-viewport')!;
  let raf = 0;
  scroller.addEventListener('scroll', () => {
    if (raf) return;
    raf = requestAnimationFrame(async () => {
      raf = 0;
      setPhase('pan');
      await loadBuildingData(visibleBuildings(), firstScreenFloors);
      render();
      appendLoadedRows();
    });
  }, { passive: true });

  document.addEventListener('click', async (event) => {
    const toggle = (event.target as HTMLElement).closest('#lang-toggle');
    if (!toggle) return;
    state.lang = state.lang === 'zh' ? 'en' : 'zh';
    if (state.lang === 'en') await loadEnglishFonts();
    reRenderText();
  });

  window.__dashboard = { state };

  // 超多电梯楼栋：首屏后补齐视口外楼层的状态分片（不影响首屏字节与 TTI）。
  setTimeout(() => {
    setPhase('background-fill');
    void loadBuildingData(state.manifest.buildings).then(() => {
      render();
      appendLoadedRows();
    });
  }, 1200);
}

bootstrap().catch((err) => {
  console.error(err);
  document.getElementById('skeleton')!.textContent = `加载失败: ${String(err)}`;
});
