import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";

export const BASE_TIME = Date.parse("2026-12-11T08:00:00+08:00");
export const iso = (offsetMs = 0) => new Date(BASE_TIME + offsetMs).toISOString();

export const STATUS_LABEL = {
  open: "开放",
  closed: "封闭",
  maintenance: "维保",
  weather: "天气管控"
};

export const DIFFICULTY_LABEL = {
  beginner: "初级",
  intermediate: "中级",
  advanced: "高级",
  expert: "专家"
};

export const ZONES = [
  { id: "Z1", name: "松林谷" },
  { id: "Z2", name: "云杉坡" },
  { id: "Z3", name: "雪峰脊" },
  { id: "Z4", name: "北风口" },
  { id: "Z5", name: "麓溪坪" },
  { id: "Z6", name: "风铃原" }
];

export const NAME_POOL = [
  "松林", "云杉", "雪峰", "北脊", "麓溪", "风铃", "雪松", "雾凇",
  "冰川", "岩脊", "白桦", "朝阳", "望月", "乘风", "云海", "断崖",
  "银链", "星轨", "松涛", "霜桥", "鹿鸣", "鹰飞", "雪线", "暖泉"
];

export function mulberry32(seed) {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) | 0;
    let value = Math.imul(state ^ (state >>> 15), 1 | state);
    value = (value + Math.imul(value ^ (value >>> 7), 61 | value)) ^ value;
    return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
  };
}

export function curveValues(waitMinutes, seed, length = 24) {
  const random = mulberry32(seed);
  return Array.from({ length }, (_, index) => {
    const wave = Math.sin(index / 3.2 + (seed % 7)) * Math.max(2, waitMinutes * 0.22);
    const noise = (random() - 0.5) * 3.2;
    const ramp = index > length - 5 ? (index - (length - 5)) * (waitMinutes / 18) : 0;
    return Math.max(0, Math.round(waitMinutes * 0.72 + wave + noise + ramp));
  });
}

export function writeJson(dataRoot, relativePath, value) {
  const file = join(dataRoot, relativePath);
  mkdirSync(dirname(file), { recursive: true });
  writeFileSync(file, `${JSON.stringify(value)}\n`, "utf8");
}

export function makeTrails(count, prefix, seed, options = {}) {
  const random = mulberry32(seed);
  const trails = [];
  for (let index = 0; index < count; index += 1) {
    const ordinal = index + 1;
    const zone = ZONES[index % ZONES.length];
    const difficultyRoll = random();
    const difficulty =
      difficultyRoll < 0.28 ? "beginner" :
      difficultyRoll < 0.62 ? "intermediate" :
      difficultyRoll < 0.88 ? "advanced" : "expert";
    let status = "open";
    if (ordinal % 13 === 5) status = "closed";
    else if (ordinal % 17 === 9) status = "maintenance";
    else if (ordinal % 29 === 14) status = "weather";
    if (options.statusOverrides?.[index]) status = options.statusOverrides[index];
    const name = options.names?.[index] ?? `${NAME_POOL[index % NAME_POOL.length]}${ordinal}号道`;
    const id = `${prefix}-${String(ordinal).padStart(3, "0")}`;
    const lengthM = 620 + ((index * 137) % 1780);
    const patrolIntervalMin = status === "open" ? 30 + ((index * 7) % 30) : 15;
    trails.push({
      id,
      code: id,
      name,
      zoneId: zone.id,
      zoneName: zone.name,
      difficulty,
      status,
      updatedAt: iso(-(12 + ((index * 7) % 180)) * 60_000),
      lengthM,
      verticalDropM: 120 + ((index * 53) % 420),
      patrolIntervalMin,
      groomed: index % 3 !== 0,
      description: `${name}位于${zone.name}，${DIFFICULTY_LABEL[difficulty]}级雪道，全长约 ${lengthM} 米。当前口径为${STATUS_LABEL[status]}，巡检节奏为每 ${patrolIntervalMin} 分钟一次。`
    });
  }
  return trails;
}

export function makeDetails(trails, seed) {
  const random = mulberry32(seed);
  return trails.map((trail, index) => ({
    id: trail.id,
    safetyNote: `${trail.name}：出入口、汇流点与变坡点须双人复核；${trail.status === "open" ? "保持限速标识与防护网完好。" : "在入口设置硬质拦截与封道广播，禁止游客进入。"}`,
    patrolRoute: `由${trail.zoneName}缆站出发，经${["上站平台", "中段汇流区", "变坡观察点", "终点集散区"][index % 4]}完成往返巡检，全程约 ${18 + (index % 24)} 分钟。`,
    patrolTeam: `雪道安全员第 ${(index % 4) + 1} 巡检组`,
    checkpointCount: 4 + (index % 3),
    checkpoints: ["入口拦截点", "雪面与冰壳观察点", "防护网/标识复核点", "终点疏散点"].map((label, point) => ({
      code: `${trail.id}-CP${point + 1}`,
      label,
      checkedAt: iso(-(8 + Math.floor(random() * 90)) * 60_000),
      result: trail.status === "closed" && point === 0 ? "blocked" : "ok"
    }))
  }));
}

export function makeLifts(count, prefix, seed) {
  const lifts = [];
  for (let index = 0; index < count; index += 1) {
    const zone = ZONES[index % ZONES.length];
    const id = `${prefix}-L${String(index + 1).padStart(2, "0")}`;
    const waitMinutes = 3 + ((index * 5) % 18);
    let status = "running";
    if (index === 8 && count > 8) status = "maintenance";
    else if (index === 5 && count > 5) status = "stopped";
    const values = curveValues(waitMinutes, seed + index * 31);
    lifts.push({
      id,
      code: id,
      name: `${zone.name}${index % 2 === 0 ? "一号" : "二号"}缆车`,
      zoneId: zone.id,
      zoneName: zone.name,
      status,
      waitMinutes: status === "running" ? waitMinutes : 0,
      capacityPerHour: 1200 + ((index * 137) % 900),
      series: {
        stepMin: 5,
        startAt: iso(-120 * 60_000),
        updatedAt: iso(-2 * 60_000),
        values
      }
    });
  }
  return lifts;
}

export function alert(input) {
  return {
    version: 1,
    source: "雪道安全员·巡检终端",
    issuedAt: iso(-30 * 60_000),
    status: "active",
    ...input
  };
}

export function trailEvent(id, atOffsetMs, trailId, from, to, reason, actor, note = "") {
  return { id, atOffsetMs, at: iso(atOffsetMs), trailId, from, to, reason, actor, note };
}

export function liftEvent(id, atOffsetMs, liftId, waitMinutes, seed) {
  return {
    id,
    atOffsetMs,
    at: iso(atOffsetMs),
    liftId,
    waitMinutes,
    status: "running",
    values: curveValues(waitMinutes, seed)
  };
}

export function delivery(deliveryId, atOffsetMs, alertValue) {
  return { deliveryId, atOffsetMs, at: iso(atOffsetMs), alert: structuredClone(alertValue) };
}

export function longDescription(label, minimum = 1700) {
  const sentences = [
    "安全员到达现场后先确认入口拦截、广播提示与对讲机通道均已生效，再沿雪道边缘检查雪层、冰壳、倒伏物和防护网状态。",
    "山间风速在五分钟内出现多次跳变，手持终端信号断续，现场记录必须与调度看板的同步版本逐项对齐，避免封道口径滞后。",
    "巡检组对变坡点、汇流点和缆车下站进行了重复复核，发现局部雪面存在硬质冰壳，需要压雪车处理后才能恢复开放。",
    "处置过程中已通知缆车站暂缓放行该雪道入口客流，并在相邻岔路设置临时引导员，防止游客误入封闭区段。",
    "复测包含雪深、坡度、能见度、护栏固定件和应急通道五项，所有检查点均留有时间戳、巡检组编号和处置结论。",
    "若风速继续超过阈值或出现新的倒伏树木，本通告将延续并升级为 critical；若现场复核合格，则由同一告警标识承载收束结论。",
    "该描述用于验证超长文本完整换行、卡片高度随内容增长，以及告警区滚动时不会截断、不会挤占同区其他告警。",
    "调度员可依据本记录向安全员说明数据陈旧起点：最近一次成功同步、降级区间和恢复同步均保存在同步记录中。"
  ];
  let text = `【${label}】`;
  let cursor = 0;
  while ([...text].length < minimum) {
    text += `${sentences[cursor % sentences.length]}（复核节点 ${cursor + 1}，${iso(15_000 + cursor * 1_000)}）`;
    cursor += 1;
  }
  return text;
}

export function buildOverview(scenarioId, revision, trails, lifts, alerts, generatedOffset = 0) {
  return {
    schemaVersion: 1,
    scenarioId,
    revision,
    generatedAt: iso(generatedOffset),
    serverTime: iso(generatedOffset),
    zones: ZONES.map((zone) => zone.name),
    trails,
    lifts,
    alerts
  };
}

export function reduceExpectations(overview, bundle, cutoffs) {
  const trailById = new Map(overview.trails.map((trail) => [trail.id, { ...trail }]));
  const liftById = new Map(overview.lifts.map((lift) => [lift.id, { ...lift, series: { ...lift.series, values: [...lift.series.values] } }]));
  const result = {};
  for (const cutoff of cutoffs) {
    for (const event of [...bundle.trailEvents].sort((a, b) => a.atOffsetMs - b.atOffsetMs)) {
      if (event.atOffsetMs > cutoff) continue;
      const trail = trailById.get(event.trailId);
      if (trail) trail.status = event.to;
    }
    for (const event of [...bundle.liftEvents].sort((a, b) => a.atOffsetMs - b.atOffsetMs)) {
      if (event.atOffsetMs > cutoff) continue;
      const lift = liftById.get(event.liftId);
      if (!lift) continue;
      lift.waitMinutes = event.waitMinutes;
      if (Array.isArray(event.values)) lift.series.values = [...event.values];
      lift.status = event.status ?? lift.status;
    }
    const alertById = new Map();
    let duplicateDeliveries = 0;
    for (const item of [...bundle.alertDeliveries].sort((a, b) => a.atOffsetMs - b.atOffsetMs)) {
      if (item.atOffsetMs > cutoff) continue;
      const previous = alertById.get(item.alert.id);
      if (previous && previous.version === item.alert.version) duplicateDeliveries += 1;
      alertById.set(item.alert.id, item.alert);
    }
    const alerts = [...alertById.values()].sort((a, b) => b.issuedAt.localeCompare(a.issuedAt));
    const attributionIssues = alerts.filter((item) => {
      if (item.targetType === "trail") return !trailById.has(item.targetId);
      if (item.targetType === "lift") return !liftById.has(item.targetId);
      return !ZONES.some((zone) => zone.name === item.targetId || zone.id === item.targetId);
    });
    result[String(cutoff)] = {
      revision: bundle.revision,
      trailStatus: Object.fromEntries([...trailById.values()].map((trail) => [trail.id, trail.status])),
      liftWait: Object.fromEntries([...liftById.values()].map((lift) => [lift.id, lift.waitMinutes])),
      alertIds: alerts.map((item) => item.id),
      alertCount: alerts.length,
      broadcastIds: [...alertById.keys()],
      broadcastCount: alertById.size,
      duplicateDeliveries,
      resolvedIds: alerts.filter((item) => item.status === "resolved").map((item) => item.id),
      revokedIds: alerts.filter((item) => item.status === "revoked").map((item) => item.id),
      attributionIssueCount: attributionIssues.length
    };
  }
  return result;
}
