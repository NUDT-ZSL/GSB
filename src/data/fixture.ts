import type {
  Batch,
  BatchItem,
  Dataset,
  DockZoneStatus,
  PackageMaster,
  TraceEvent
} from "../types";
import { sortTraceEvents } from "./model";

export const DATA_SEED = 20261210;

export function mulberry32(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let value = state;
    value = Math.imul(value ^ (value >>> 15), value | 1);
    value ^= value + Math.imul(value ^ (value >>> 7), value | 61);
    return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
  };
}

function shanghaiIso(epochMs: number): string {
  return new Date(epochMs + 8 * 60 * 60 * 1000).toISOString().slice(0, 19) + "+08:00";
}

const CENTERS = [
  { centerId: "SC-PD-01", centerName: "上海浦东分拨中心", regionName: "华东枢纽群", code: "PD" },
  { centerId: "SC-HZ-02", centerName: "杭州萧山分拨中心", regionName: "华东枢纽群", code: "HZ" },
  { centerId: "SC-NJ-03", centerName: "南京禄口分拨中心", regionName: "华东枢纽群", code: "NJ" }
] as const;

const DESTINATIONS = [
  { code: "SH-PD", name: "上海浦东" },
  { code: "SH-MH", name: "上海闵行" },
  { code: "HZ-XS", name: "杭州萧山" },
  { code: "HZ-YH", name: "杭州余杭" },
  { code: "NJ-LK", name: "南京禄口" },
  { code: "NJ-JN", name: "南京江宁" },
  { code: "SZ-GX", name: "苏州高新" },
  { code: "NB-BL", name: "宁波北仑" },
  { code: "WX-XS", name: "无锡新吴" },
  { code: "JX-NC", name: "嘉兴南湖" }
] as const;

const CATEGORIES = ["标准件", "电商件", "服装", "生鲜", "图书", "家电配件", "医药冷链"];
const SERVICE_LEVELS = ["standard", "express", "fresh"] as const;
const TEAMS = ["分拣一班", "分拣二班", "装卸甲班", "装卸乙班", "夜间复核班"];
const SUPERVISORS = ["周岚", "陈屹", "林洲", "赵启明", "何昀"];
const OPERATORS = ["王敏", "李强", "张倩", "刘洋", "陈晨", "赵磊"];

const TRACE_STAGES = [
  { eventCode: "ACCEPT", eventName: "揽收扫描", locationCode: "ORIGIN-STATION", locationName: "始发营业网点" },
  { eventCode: "ORIGIN_SORT", eventName: "始发分拨扫描", locationCode: "ORIGIN-HUB", locationName: "始发分拨中心" },
  { eventCode: "LINE_DEPART", eventName: "干线发运", locationCode: "LINE-YARD", locationName: "干线发车场" },
  { eventCode: "HUB_ARRIVE", eventName: "到达分拨", locationCode: "SORT-HUB", locationName: "目的分拨中心" },
  { eventCode: "SORT_SCAN", eventName: "分拣下线扫描", locationCode: "SORT-LINE", locationName: "自动分拣线" },
  { eventCode: "LOAD_DEPART", eventName: "装车发运", locationCode: "DOCK", locationName: "装卸月台" },
  { eventCode: "STATION_ARRIVE", eventName: "到达派送网点", locationCode: "DEST-STATION", locationName: "目的营业网点" },
  { eventCode: "DELIVERED", eventName: "包裹签收", locationCode: "DELIVERY-POINT", locationName: "派送站点" }
] as const;

interface BatchSpec {
  date: string;
  ordinal: number;
  centerIndex: number;
  itemCount: number;
  empty: boolean;
  shift: Batch["attribution"]["shift"];
}

const BATCH_SPECS: BatchSpec[] = [
  { date: "2026-12-08", ordinal: 1, centerIndex: 0, itemCount: 14, empty: false, shift: "morning" },
  { date: "2026-12-08", ordinal: 2, centerIndex: 1, itemCount: 12, empty: false, shift: "afternoon" },
  { date: "2026-12-09", ordinal: 3, centerIndex: 2, itemCount: 0, empty: true, shift: "night" },
  { date: "2026-12-09", ordinal: 4, centerIndex: 0, itemCount: 16, empty: false, shift: "morning" },
  { date: "2026-12-09", ordinal: 5, centerIndex: 1, itemCount: 11, empty: false, shift: "afternoon" },
  { date: "2026-12-09", ordinal: 6, centerIndex: 2, itemCount: 15, empty: false, shift: "night" },
  { date: "2026-12-10", ordinal: 7, centerIndex: 0, itemCount: 0, empty: true, shift: "morning" },
  { date: "2026-12-10", ordinal: 8, centerIndex: 1, itemCount: 13, empty: false, shift: "afternoon" },
  { date: "2026-12-10", ordinal: 9, centerIndex: 2, itemCount: 17, empty: false, shift: "night" },
  { date: "2026-12-10", ordinal: 10, centerIndex: 0, itemCount: 10, empty: false, shift: "morning" },
  { date: "2026-12-10", ordinal: 11, centerIndex: 1, itemCount: 14, empty: false, shift: "afternoon" },
  { date: "2026-12-10", ordinal: 12, centerIndex: 2, itemCount: 12, empty: false, shift: "night" }
];

const DUPLICATE_PAIRS: Array<{ packageId: string; batchOrdinals: [number, number] }> = [
  { packageId: "PKG-00007", batchOrdinals: [4, 5] },
  { packageId: "PKG-00012", batchOrdinals: [8, 9] }
];
const TIE_PACKAGE_ID = "PKG-00007";
const TIE_TIMESTAMP = "2026-12-09T08:12:00+08:00";
const DEFAULT_BATCH_ID = "B-20261210-08";

function createPackages(): Record<string, PackageMaster> {
  const packages: Record<string, PackageMaster> = {};
  for (let index = 1; index <= 120; index += 1) {
    const packageId = `PKG-${String(index).padStart(5, "0")}`;
    const random = mulberry32(DATA_SEED + index * 7919);
    const destination = DESTINATIONS[Math.floor(random() * DESTINATIONS.length)];
    const serviceRoll = random();
    const serviceLevel = serviceRoll < 0.16 ? "fresh" : serviceRoll < 0.42 ? "express" : "standard";
    packages[packageId] = {
      packageId,
      barcode: `69${String(202612100000 + index).slice(-11)}`,
      destinationCode: destination.code,
      destinationName: destination.name,
      weightKg: Math.round((0.4 + random() * 18.5) * 10) / 10,
      serviceLevel,
      category: CATEGORIES[Math.floor(random() * CATEGORIES.length)]
    };
  }
  return packages;
}

function createDockStatus(spec: BatchSpec, centerCode: string): DockZoneStatus[] {
  const zones: DockZoneStatus[] = [];
  for (let zoneIndex = 0; zoneIndex < 6; zoneIndex += 1) {
    const zoneId = `DOCK-${centerCode}-A0${zoneIndex + 1}`;
    const pattern = (spec.ordinal + zoneIndex) % 5;
    const status = pattern === 4 ? "maintenance" : pattern === 1 || pattern === 3 ? "occupied" : "open";
    const capacity = 20 + zoneIndex * 4;
    const occupancy =
      status === "maintenance" ? 0 : status === "occupied" ? Math.min(capacity, 14 + ((spec.ordinal * 3 + zoneIndex * 5) % 12)) : 2 + ((spec.ordinal * 2 + zoneIndex * 3) % 10);
    const note =
      status === "maintenance"
        ? "月台卷帘检修，暂停装卸"
        : status === "occupied"
          ? "当前批次装卸作业中"
          : "月台空闲，可安排靠台";
    zones.push({
      zoneId,
      zoneName: `A0${zoneIndex + 1} 装卸月台`,
      status,
      occupancy,
      capacity,
      updatedAt: `${spec.date}T${String(10 + zoneIndex).padStart(2, "0")}:${String((spec.ordinal * 7 + zoneIndex * 11) % 60).padStart(2, "0")}:00+08:00`,
      note
    });
  }
  return zones;
}

function createBatch(spec: BatchSpec, packages: Record<string, PackageMaster>): Batch {
  const center = CENTERS[spec.centerIndex];
  const compactDate = spec.date.replaceAll("-", "");
  const batchId = `B-${compactDate}-${String(spec.ordinal).padStart(2, "0")}`;
  const random = mulberry32(DATA_SEED + spec.ordinal * 1009);
  const selectedIds: string[] = [];
  const forced = DUPLICATE_PAIRS.find((pair) => pair.batchOrdinals.includes(spec.ordinal));
  if (forced) selectedIds.push(forced.packageId);
  while (selectedIds.length < spec.itemCount) {
    const candidate = `PKG-${String(1 + Math.floor(random() * 120)).padStart(5, "0")}`;
    if (!selectedIds.includes(candidate)) selectedIds.push(candidate);
  }

  const items: BatchItem[] = selectedIds.slice(0, spec.itemCount).map((packageId, itemIndex) => {
    const master = packages[packageId];
    const hour = 6 + ((spec.ordinal + itemIndex) % 13);
    const minute = (itemIndex * 17 + spec.ordinal * 11) % 60;
    return {
      itemId: `${batchId}-I${String(itemIndex + 1).padStart(3, "0")}`,
      packageId,
      barcode: master.barcode,
      destinationCode: master.destinationCode,
      destinationName: master.destinationName,
      weightKg: master.weightKg,
      serviceLevel: master.serviceLevel,
      category: master.category,
      sortLineId: `LINE-${String(1 + ((spec.ordinal + itemIndex) % 8)).padStart(2, "0")}`,
      receivedAt: `${spec.date}T${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}:00+08:00`
    };
  });

  const status: Batch["status"] = spec.empty
    ? "empty"
    : spec.date === "2026-12-10" && spec.ordinal >= 8
      ? "sorting"
      : "closed";

  return {
    batchId,
    code: `FB${compactDate}${String(spec.ordinal).padStart(2, "0")}`,
    plannedAt: `${spec.date}T${spec.shift === "morning" ? "08:00" : spec.shift === "afternoon" ? "14:00" : "22:00"}:00+08:00`,
    status,
    attribution: {
      centerId: center.centerId,
      centerName: center.centerName,
      regionName: center.regionName,
      routeId: `RT-${center.code}-${String((spec.ordinal % 3) + 1).padStart(2, "0")}`,
      routeName: `${center.centerName.replace("分拨中心", "")}—${DESTINATIONS[(spec.ordinal + spec.centerIndex) % DESTINATIONS.length].name}干线`,
      shift: spec.shift,
      dutyTeam: TEAMS[spec.ordinal % TEAMS.length],
      supervisor: SUPERVISORS[spec.ordinal % SUPERVISORS.length]
    },
    items,
    dockStatus: createDockStatus(spec, center.code),
    dockRevision: `DOCK-REV-${DATA_SEED}-${String(spec.ordinal).padStart(2, "0")}`
  };
}

function createTraceEvents(packageId: string, packageIndex: number): TraceEvent[] {
  const random = mulberry32(DATA_SEED + packageIndex * 104729);
  const baseEpoch = Date.parse("2026-12-08T01:20:00+08:00") + (packageIndex % 12) * 17 * 60_000;
  const events: TraceEvent[] = TRACE_STAGES.map((stage, index) => {
    const seq = index + 1;
    let epochMs = baseEpoch + seq * 38 * 60_000 + Math.floor(random() * 6) * 60_000;
    if (packageId === TIE_PACKAGE_ID && (seq === 4 || seq === 5)) {
      epochMs = Date.parse(TIE_TIMESTAMP);
    }
    return {
      seq,
      packageId,
      epochMs,
      timestamp: shanghaiIso(epochMs),
      locationCode: stage.locationCode,
      locationName: stage.locationName,
      eventCode: stage.eventCode,
      eventName: stage.eventName,
      operator: OPERATORS[(packageIndex + index) % OPERATORS.length]
    };
  });
  return sortTraceEvents(events);
}

export function createDataset(seed: number = DATA_SEED): Dataset {
  if (seed !== DATA_SEED) {
    throw new Error("本工作台验收固定使用种子 20261210，以保证跨轮结果一致");
  }
  const packages = createPackages();
  const batches = BATCH_SPECS.map((spec) => createBatch(spec, packages));
  const traces: Dataset["traces"] = {};
  Object.keys(packages).forEach((packageId, index) => {
    traces[packageId] = createTraceEvents(packageId, index + 1);
  });

  const duplicateBatchPairs = DUPLICATE_PAIRS.map((pair) => ({
    packageId: pair.packageId,
    batchIds: [
      batches.find((batch) => batch.code.endsWith(String(pair.batchOrdinals[0]).padStart(2, "0")))!.batchId,
      batches.find((batch) => batch.code.endsWith(String(pair.batchOrdinals[1]).padStart(2, "0")))!.batchId
    ] as [string, string]
  }));

  const batchItemRefs = batches.reduce((sum, batch) => sum + batch.items.length, 0);
  const traceEvents = Object.values(traces).reduce((sum, events) => sum + events.length, 0);

  return {
    schema: "sorting-batch-dataset/v1",
    seed,
    generatedAt: "2026-12-10T03:00:00+08:00",
    centers: CENTERS.map(({ centerId, centerName, regionName }) => ({ centerId, centerName, regionName })),
    zones: CENTERS.flatMap((center) =>
      Array.from({ length: 6 }, (_, index) => ({
        zoneId: `DOCK-${center.code}-A0${index + 1}`,
        zoneName: `A0${index + 1} 装卸月台`,
        centerId: center.centerId,
        capacity: 20 + index * 4
      }))
    ),
    packages,
    batches,
    traces,
    boundaries: {
      emptyBatchIds: BATCH_SPECS.filter((spec) => spec.empty).map(
        (spec) => `B-${spec.date.replaceAll("-", "")}-${String(spec.ordinal).padStart(2, "0")}`
      ),
      duplicatePackageIds: DUPLICATE_PAIRS.map((pair) => pair.packageId),
      duplicateBatchPairs,
      tieTimestampPackageId: TIE_PACKAGE_ID,
      tieTimestamp: TIE_TIMESTAMP,
      tieEventSeqsDescending: [5, 4],
      defaultBatchId: DEFAULT_BATCH_ID
    },
    counts: {
      batches: batches.length,
      batchItemRefs,
      uniquePackages: Object.keys(packages).length,
      tracePackages: Object.keys(traces).length,
      traceEvents
    }
  };
}
