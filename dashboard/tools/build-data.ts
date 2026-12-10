/**
 * 确定性生成看板所需的全部数据：
 *  - 两种规模：base（单部电梯 / 无维保记录 / 超多电梯 三种形态）与 scale3x（约三倍条目）
 *  - 楼层图层瓦片按索引切分（每栋楼按 TILE_FLOORS 个楼层一片）
 *  - 维保状态与故障记录 JSON（按楼栋、按楼层分片索引）
 * 生成结果写入 generated/data/<scale>/，供静态服务与跨源代理读取。
 */
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, '..');

// 每片瓦片包含的楼层数。小片 = 首屏可只取视口内范围，平移后易复用。
export const TILE_FLOORS = 6;
// 首屏状态接口一次聚合的楼层数，与瓦片对齐，保证读数与图层同批到达。
export const STATUS_FLOORS = TILE_FLOORS;

export const FAULT_CODES = ['E01', 'E02', 'E03', 'E12', 'E27', 'E33', 'E40', 'E51', 'E63', 'E77'];
export const BUILDING_NAME_WORDS = [
  '东苑', '西苑', '南苑', '北苑', '中环', '望江', '云栖', '松涛',
  '竹影', '梅林', '桂语', '兰亭', '梧桐', '枫华', '柳岸', '菊庭',
];

export interface Elevator {
  id: string;
  floorCode: string;
  state: 'running' | 'stopped' | 'maintenance';
  lastFault: { code: string; upgradedAt: string } | null;
  maintained: boolean;
}

export interface FloorRecord {
  floorCode: string;
  floorIndex: number;
  elevators: Elevator[];
  maintained: boolean;
  lastFault: { code: string; upgradedAt: string } | null;
}

export interface TilePayload {
  tileIndex: number;
  buildingId: string;
  buildingName: string;
  floorFrom: number;
  floorTo: number;
  floors: Array<{ floorCode: string; floorIndex: number; elevatorCount: number }>;
}

export interface StatusPayload {
  buildingId: string;
  floorFrom: number;
  floorTo: number;
  floors: FloorRecord[];
}

export interface BuildingMeta {
  id: string;
  name: string;
  floorCount: number;
  elevatorTotal: number;
  noMaintenance: boolean;
  tiles: number;
  statusShards: number;
}

export interface Manifest {
  scale: 'base' | 'scale3x';
  generatedAt: string;
  tileFloors: number;
  buildings: BuildingMeta[];
  tileIndex: Array<{ tileIndex: number; buildingId: string; floorFrom: number; floorTo: number }>;
}

// 确定性伪随机，保证每次构建字节稳定。
function mulberry32(seed: number) {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function floorCode(floorIndex: number, floorCount: number): string {
  if (floorIndex === 0) return 'B2';
  if (floorIndex === 1) return 'B1';
  const above = floorIndex - 2;
  if (above === floorCount - 3) return 'RF';
  if (above === floorCount - 2) return 'PH';
  return `F${String(above + 1).padStart(2, '0')}`;
}

interface BuildingSpec {
  id: string;
  name: string;
  floors: number;
  elevatorsPerFloor: number | ((floorIndex: number, rnd: () => number) => number);
  noMaintenance?: boolean;
  seed: number;
}

const BASE_SPECS: BuildingSpec[] = [
  // 单部电梯楼栋：6 层，每层 1 部。
  { id: 'b-single', name: '东苑一号楼', floors: 6, elevatorsPerFloor: 1, seed: 101 },
  // 无维保记录楼栋：8 层，每层 2 部，全部无维保。
  { id: 'b-norec', name: '西苑二号楼', floors: 8, elevatorsPerFloor: 2, noMaintenance: true, seed: 202 },
  // 超多电梯楼栋：48 层，每层 6~9 部。
  {
    id: 'b-mega', name: '南苑三号综合楼', floors: 48, seed: 303,
    elevatorsPerFloor: (_f, rnd) => 6 + Math.floor(rnd() * 4),
  },
];

function scaleSpecs(): BuildingSpec[] {
  // 三倍条目：原三楼栋楼层/电梯约三倍，并补足额外楼栋使总条目约为 base 的 3 倍。
  const grown: BuildingSpec[] = [
    { id: 'b-single', name: '东苑一号楼', floors: 18, elevatorsPerFloor: 1, seed: 101 },
    { id: 'b-norec', name: '西苑二号楼', floors: 24, elevatorsPerFloor: 2, noMaintenance: true, seed: 202 },
    {
      id: 'b-mega', name: '南苑三号综合楼', floors: 144, seed: 303,
      elevatorsPerFloor: (_f, rnd) => 6 + Math.floor(rnd() * 4),
    },
  ];
  const extras: BuildingSpec[] = [];
  for (let i = 0; i < 6; i++) {
    const floors = 9 + ((i * 5) % 9);
    extras.push({
      id: `b-extra-${i + 1}`,
      name: `${BUILDING_NAME_WORDS[(i + 3) % BUILDING_NAME_WORDS.length]}${i + 4}号楼`,
      floors,
      seed: 400 + i * 17,
      elevatorsPerFloor: 1 + (i % 2),
    });
  }
  return [...grown, ...extras];
}

function buildSpec(scale: 'base' | 'scale3x'): BuildingSpec[] {
  return scale === 'base' ? BASE_SPECS : scaleSpecs();
}

function chunks(total: number, size: number): Array<[number, number]> {
  const out: Array<[number, number]> = [];
  for (let from = 0; from < total; from += size) {
    out.push([from, Math.min(from + size, total) - 1]);
  }
  return out;
}

function buildScale(scale: 'base' | 'scale3x') {
  const outDir = resolve(root, 'generated/data', scale);
  mkdirSync(outDir, { recursive: true });
  const specs = buildSpec(scale);
  const manifest: Manifest = {
    scale,
    generatedAt: new Date('2026-12-11T00:00:00Z').toISOString(),
    tileFloors: TILE_FLOORS,
    buildings: [],
    tileIndex: [],
  };

  let tileIndex = 0;
  for (const spec of specs) {
    const rnd = mulberry32(spec.seed);
    const allFloors: FloorRecord[] = [];
    let elevatorTotal = 0;

    for (let f = 0; f < spec.floors; f++) {
      const code = floorCode(f, spec.floors);
      const count = typeof spec.elevatorsPerFloor === 'function'
        ? spec.elevatorsPerFloor(f, rnd)
        : spec.elevatorsPerFloor;
      elevatorTotal += count;
      const elevators: Elevator[] = [];
      for (let e = 0; e < count; e++) {
        const roll = rnd();
        const state: Elevator['state'] = roll < 0.72 ? 'running' : roll < 0.88 ? 'stopped' : 'maintenance';
        const hasFault = !spec.noMaintenance && rnd() < 0.34;
        const fault = hasFault
          ? {
              code: FAULT_CODES[Math.floor(rnd() * FAULT_CODES.length)],
              upgradedAt: new Date(Date.UTC(2026, 11, 1 + (f % 9), 8 + (e % 10), (e * 7) % 60)).toISOString(),
            }
          : null;
        elevators.push({
          id: `${spec.id}-${code}-E${String(e + 1).padStart(2, '0')}`,
          floorCode: code,
          state,
          lastFault: fault,
          maintained: !spec.noMaintenance,
        });
      }
      const floorFault = elevators.find((el) => el.lastFault)?.lastFault ?? null;
      allFloors.push({
        floorCode: code,
        floorIndex: f,
        elevators,
        maintained: !spec.noMaintenance,
        lastFault: floorFault,
      });
    }

    const meta: BuildingMeta = {
      id: spec.id,
      name: spec.name,
      floorCount: spec.floors,
      elevatorTotal,
      noMaintenance: Boolean(spec.noMaintenance),
      tiles: 0,
      statusShards: 0,
    };

    const floorChunks = chunks(spec.floors, TILE_FLOORS);
    meta.tiles = floorChunks.length;
    meta.statusShards = chunks(spec.floors, STATUS_FLOORS).length;

    floorChunks.forEach(([from, to], chunkOrdinal) => {
      const thisTile = tileIndex++;
      manifest.tileIndex.push({ tileIndex: thisTile, buildingId: spec.id, floorFrom: from, floorTo: to });
      const tile: TilePayload = {
        tileIndex: thisTile,
        buildingId: spec.id,
        buildingName: spec.name,
        floorFrom: from,
        floorTo: to,
        floors: allFloors.slice(from, to + 1).map((fl) => ({
          floorCode: fl.floorCode,
          floorIndex: fl.floorIndex,
          elevatorCount: fl.elevators.length,
        })),
      };
      writeFileSync(resolve(outDir, `tile-${thisTile}.json`), JSON.stringify(tile));

      const status: StatusPayload = {
        buildingId: spec.id,
        floorFrom: from,
        floorTo: to,
        floors: allFloors.slice(from, to + 1),
      };
      writeFileSync(
        resolve(outDir, `status-${spec.id}-${chunkOrdinal}.json`),
        JSON.stringify(status),
      );
    });

    // 楼栋摘要（仅计数与名称，供首屏列表渲染，体积小）。
    writeFileSync(resolve(outDir, `summary-${spec.id}.json`), JSON.stringify(meta));
    manifest.buildings.push(meta);
  }

  writeFileSync(resolve(outDir, 'manifest.json'), JSON.stringify(manifest));

  const totalElevators = manifest.buildings.reduce((s, b) => s + b.elevatorTotal, 0);
  const totalFloors = manifest.buildings.reduce((s, b) => s + b.floorCount, 0);
  console.log(
    `[data:${scale}] buildings=${manifest.buildings.length} floors=${totalFloors} ` +
    `elevators=${totalElevators} tiles=${manifest.tileIndex.length}`,
  );
}

buildScale('base');
buildScale('scale3x');
