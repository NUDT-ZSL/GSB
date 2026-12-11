export type Scenario = "empty" | "single" | "base" | "scale3x";
export type Status = "待装船" | "已放行" | "查验中" | "已装船";

export interface ZoneMeta {
  id: string;
  name: string;
  berth: string;
  ownerCode: string;
  accent: string;
}

export interface SlotRow {
  id: string;
  zoneId: string;
  zoneName: string;
  zoneIndex: number;
  rowNo: number;
  containerNo: string;
  shipVoyage: string;
  status: Status;
  slot: string;
  documentNo: string;
  gate: string;
}

export interface StatusGroup {
  status: Status;
  count: number;
  firstContainerNo: string | null;
  lastContainerNo: string | null;
  ids: string[];
}

export interface ZoneGroup {
  id: string;
  name: string;
  total: number;
  statusSum: number;
  empty: boolean;
  statuses: StatusGroup[];
}

export const STATUS_ORDER: readonly Status[] = ["待装船", "已放行", "查验中", "已装船"];

export const STATUS_META: Record<Status, { tone: string; short: string }> = {
  待装船: { tone: "waiting", short: "待" },
  已放行: { tone: "released", short: "放" },
  查验中: { tone: "checking", short: "查" },
  已装船: { tone: "loaded", short: "装" }
};

export const ZONE_CATALOG: readonly ZoneMeta[] = [
  { id: "A01", name: "东堆场 · 一号泊位", berth: "01#", ownerCode: "CSLU", accent: "#e5b454" },
  { id: "B02", name: "东堆场 · 二号泊位", berth: "02#", ownerCode: "MSCU", accent: "#74c8b6" },
  { id: "C03", name: "西堆场 · 空箱区", berth: "03#", ownerCode: "COSU", accent: "#8ca4aa" },
  { id: "D04", name: "西堆场 · 四号泊位", berth: "04#", ownerCode: "OOLU", accent: "#e88b64" }
];

export const WEIGHT_PRESETS = [
  { value: 400, label: "常规", aliases: ["regular", "normal"] },
  { value: 500, label: "中等", aliases: ["medium"] },
  { value: 600, label: "半粗", aliases: ["semibold"] },
  { value: 700, label: "粗体", aliases: ["bold"] }
] as const;

export const WIDTH_PRESETS = [
  { value: 75, label: "紧缩", aliases: ["condensed"] },
  { value: 85, label: "偏窄", aliases: ["narrow"] },
  { value: 100, label: "常规", aliases: ["regular", "normal"] },
  { value: 115, label: "舒展", aliases: ["extended"] }
] as const;

const SHIPS = [
  { name: "远洋之星", voyage: "V.2612E" },
  { name: "海丰领航", voyage: "V.2612W" },
  { name: "东方荣耀", voyage: "V.2609E" },
  { name: "新丝路快航", voyage: "V.2611S" },
  { name: "长江之翼", voyage: "V.2612N" },
  { name: "港湾曙光", voyage: "V.2608W" }
] as const;

const SCENARIO_COUNTS: Record<Scenario, readonly number[]> = {
  empty: [0, 0, 0, 0],
  single: [0, 1, 0, 0],
  base: [1740, 1, 0, 259],
  scale3x: [5220, 1, 0, 777]
};

const SCENARIO_ALIASES: Record<string, Scenario> = {
  empty: "empty",
  zero: "empty",
  none: "empty",
  single: "single",
  one: "single",
  base: "base",
  default: "base",
  full: "base",
  scale3x: "scale3x",
  triple: "scale3x",
  "3x": "scale3x",
  three: "scale3x"
};

export function normalizeScenario(value: string | null | undefined): Scenario {
  return SCENARIO_ALIASES[(value ?? "base").toLowerCase()] ?? "base";
}

export function countsForScenario(scenario: Scenario): readonly number[] {
  return SCENARIO_COUNTS[scenario];
}

function pad(value: number, length: number): string {
  return String(value).padStart(length, "0");
}

function sourceNumber(zoneIndex: number, index: number): string {
  const owner = ZONE_CATALOG[zoneIndex]?.ownerCode ?? "CSLU";
  const serial = ((index * 7919 + zoneIndex * 104729) % 9_000_000) + 1_000_000;
  const check = (index * 3 + zoneIndex * 7 + 5) % 10;
  return `${owner} ${String(serial).padStart(7, "0")} ${check}`;
}

export function rowsForScenario(scenario: Scenario): SlotRow[] {
  const counts = countsForScenario(scenario);
  const rows: SlotRow[] = [];
  let rowNo = 0;

  for (let zoneIndex = 0; zoneIndex < ZONE_CATALOG.length; zoneIndex += 1) {
    const zone = ZONE_CATALOG[zoneIndex];
    const count = counts[zoneIndex] ?? 0;
    for (let index = 1; index <= count; index += 1) {
      rowNo += 1;
      const block = Math.floor((index - 1) / 120);
      const ship = SHIPS[(zoneIndex * 2 + block) % SHIPS.length];
      const bay = Math.floor((index - 1) / 20) + 1;
      const lane = ((index - 1) % 7) + 1;
      const tier = ((index - 1) % 5) + 1;
      const status = STATUS_ORDER[(Math.floor((index - 1) / 11) + zoneIndex) % STATUS_ORDER.length];
      rows.push({
        id: `${zone.id}-${pad(index, 4)}`,
        zoneId: zone.id,
        zoneName: zone.name,
        zoneIndex,
        rowNo,
        containerNo: sourceNumber(zoneIndex, index),
        shipVoyage: `${ship.name} / ${ship.voyage}`,
        status,
        slot: `${zone.id}-${pad(bay, 2)}-${pad(lane, 2)}-${tier}`,
        documentNo: `BL-${zone.id}-${pad(index, 4)}`,
        gate: `${zone.berth} 闸口`
      });
    }
  }

  return rows;
}

export function groupByZone(rows: readonly SlotRow[]): ZoneGroup[] {
  const buckets = new Map<string, SlotRow[]>();
  for (const zone of ZONE_CATALOG) buckets.set(zone.id, []);
  for (const row of rows) {
    const bucket = buckets.get(row.zoneId);
    if (bucket) bucket.push(row);
  }

  return ZONE_CATALOG.map((zone) => {
    const zoneRows = buckets.get(zone.id) ?? [];
    const statuses = STATUS_ORDER.map((status) => {
      const statusRows = zoneRows.filter((row) => row.status === status);
      return {
        status,
        count: statusRows.length,
        firstContainerNo: statusRows[0]?.containerNo ?? null,
        lastContainerNo: statusRows[statusRows.length - 1]?.containerNo ?? null,
        ids: statusRows.map((row) => row.id)
      };
    });
    return {
      id: zone.id,
      name: zone.name,
      total: zoneRows.length,
      statusSum: statuses.reduce((sum, item) => sum + item.count, 0),
      empty: zoneRows.length === 0,
      statuses
    };
  });
}

export function findRow(rows: readonly SlotRow[], id: string): SlotRow | undefined {
  return rows.find((row) => row.id === id || row.containerNo === id);
}

export function matchesQuery(row: SlotRow, rawQuery: string): boolean {
  const query = rawQuery.trim().toLowerCase();
  if (!query) return true;
  return [row.id, row.containerNo, row.shipVoyage, row.status, row.slot, row.documentNo]
    .some((value) => value.toLowerCase().includes(query));
}

export function dataSummary(rows: readonly SlotRow[]) {
  const byZone = groupByZone(rows);
  return {
    total: rows.length,
    zones: byZone,
    statuses: STATUS_ORDER.map((status) => ({
      status,
      count: rows.filter((row) => row.status === status).length
    }))
  };
}
