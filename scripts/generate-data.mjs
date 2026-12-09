#!/usr/bin/env node
// 确定性生成排程样例数据：观测窗口(JSONL 流)、目标目录全量(JSON)、约束条目、路由清单与网络档位。
// 固定种子 => 同一参数在任意工作目录重复运行产出逐字节一致的文件。
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const DATA_DIR = resolve(ROOT, "public", "data");
mkdirSync(DATA_DIR, { recursive: true });

function mulberry32(seed) {
  let a = seed >>> 0;
  return function random() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const pad2 = (n) => String(n).padStart(2, "0");
const fmtClock = (minuteOfDay) => {
  const m = ((Math.round(minuteOfDay) % 1440) + 1440) % 1440;
  return `${pad2(Math.floor(m / 60))}:${pad2(m % 60)}`;
};

// 真实感深空天体池（前若干个作为当晚窗口目标，其余进入全量目录）。
const NAMED_OBJECTS = [
  ["M42", "猎户座大星云", "NGC 1976", "发射星云", "猎户座", 5.5, "05h35m17s", "-05°23′28″"],
  ["M31", "仙女座大星系", "NGC 224", "旋涡星系", "仙女座", 3.4, "00h42m44s", "+41°16′09″"],
  ["M45", "昴星团", "NGC 4932", "疏散星团", "金牛座", 1.6, "03h47m24s", "+24°07′00″"],
  ["M13", "武仙座大球状星团", "NGC 6205", "球状星团", "武仙座", 5.8, "16h41m41s", "+36°27′37″"],
  ["M51", "涡状星系", "NGC 5194", "旋涡星系", "猎犬座", 8.4, "13h29m53s", "+47°11′43″"],
  ["M8", "礁湖星云", "NGC 6523", "发射星云", "人马座", 6.0, "18h03m37s", "-24°23′12″"],
  ["M20", "三裂星云", "NGC 6514", "发射星云", "人马座", 6.3, "18h02m23s", "-23°02′48″"],
  ["M16", "鹰状星云", "NGC 6611", "发射星云", "巨蛇座", 6.0, "18h18m48s", "-13°47′00″"],
  ["M27", "哑铃星云", "NGC 6853", "行星状星云", "狐狸座", 7.5, "19h59m36s", "+22°43′16″"],
  ["M57", "环状星云", "NGC 6720", "行星状星云", "天琴座", 8.8, "18h53m35s", "+33°01′45″"],
  ["M22", "人马座球状星团", "NGC 6656", "球状星团", "人马座", 5.1, "18h36m24s", "-23°54′17″"],
  ["M15", "飞马座球状星团", "NGC 7078", "球状星团", "飞马座", 6.2, "21h29m58s", "+12°10′01″"],
  ["NGC7000", "北美星云", "NGC 7000", "发射星云", "天鹅座", 4.0, "20h58m48s", "+44°20′00″"],
  ["IC1396", "象鼻星云", "IC 1396", "发射星云", "仙王座", 3.5, "21h40m40s", "+57°30′00″"],
  ["M33", "三角座星系", "NGC 598", "旋涡星系", "三角座", 5.7, "01h33m51s", "+30°39′37″"],
  ["M81", "波德星系", "NGC 3031", "旋涡星系", "大熊座", 6.9, "09h55m33s", "+69°03′55″"],
  ["M82", "雪茄星系", "NGC 3034", "星暴星系", "大熊座", 8.4, "09h55m52s", "+69°40′47″"],
  ["M104", "草帽星系", "NGC 4594", "旋涡星系", "室女座", 8.0, "12h39m59s", "-11°37′23″"],
  ["M101", "风车星系", "NGC 5457", "旋涡星系", "大熊座", 7.9, "14h03m13s", "+54°20′57″"],
  ["M97", "猫头鹰星云", "NGC 3587", "行星状星云", "大熊座", 9.9, "11h14m48s", "+55°01′09″"],
  ["M78", "反射星云", "NGC 2068", "反射星云", "猎户座", 8.0, "05h46m46s", "+00°00′50″"],
  ["M44", "蜂巢星团", "NGC 2632", "疏散星团", "巨蟹座", 3.1, "08h40m24s", "+19°40′00″"],
  ["M35", "双子座星团", "NGC 2168", "疏散星团", "双子座", 5.1, "06h08m54s", "+24°20′00″"],
  ["M67", "巨蟹座老年星团", "NGC 2682", "疏散星团", "巨蟹座", 6.1, "08h51m23s", "+11°49′02″"],
  ["M3", "猎犬座球状星团", "NGC 5272", "球状星团", "猎犬座", 6.2, "13h42m12s", "+28°22′38″"],
  ["M5", "巨蛇座球状星团", "NGC 5904", "球状星团", "巨蛇座", 5.6, "15h18m34s", "+02°04′58″"],
  ["M92", "武仙座球状星团", "NGC 6341", "球状星团", "武仙座", 6.4, "17h17m07s", "+43°08′11″"],
  ["M10", "蛇夫座球状星团", "NGC 6254", "球状星团", "蛇夫座", 6.6, "16h57m09s", "-04°05′58″"],
  ["M11", "野鸭星团", "NGC 6705", "疏散星团", "盾牌座", 5.8, "18h51m05s", "-06°16′12″"],
  ["M17", "欧米伽星云", "NGC 6618", "发射星云", "人马座", 6.0, "18h20m26s", "-16°10′36″"],
  ["M6", "蝴蝶星团", "NGC 6405", "疏散星团", "天蝎座", 4.2, "17h40m42s", "-32°12′00″"],
  ["M7", "托勒密星团", "NGC 6475", "疏散星团", "天蝎座", 3.3, "17h53m51s", "-34°47′36″"],
  ["M39", "天鹅座星团", "NGC 7092", "疏散星团", "天鹅座", 4.6, "21h31m42s", "+48°26′00″"],
  ["双星团", "英仙座双星团", "NGC 869/884", "疏散星团", "英仙座", 4.3, "02h19m00s", "+57°08′00″"],
  ["M106", "猎犬座星系", "NGC 4258", "旋涡星系", "猎犬座", 8.4, "12h18m57s", "+47°18′14″"],
  ["M63", "向日葵星系", "NGC 5055", "旋涡星系", "猎犬座", 8.6, "13h15m49s", "+42°01′45″"],
  ["M64", "黑眼星系", "NGC 4826", "旋涡星系", "后发座", 8.5, "12h56m44s", "+21°40′58″"],
  ["M77", "鲸鱼座赛弗特星系", "NGC 1068", "赛弗特星系", "鲸鱼座", 8.9, "02h42m41s", "-00°00′48″"],
  ["M79", "天兔座球状星团", "NGC 1904", "球状星团", "天兔座", 7.7, "05h24m11s", "-24°31′27″"],
  ["M80", "天蝎座球状星团", "NGC 6093", "球状星团", "天蝎座", 7.3, "16h17m02s", "-22°58′34″"],
  ["M94", "鳄鱼星系", "NGC 4736", "旋涡星系", "猎犬座", 8.2, "12h50m54s", "+41°07′14″"],
  ["M95", "狮子座 barred 星系", "NGC 3351", "旋涡星系", "狮子座", 9.7, "10h43m58s", "+11°42′14″"],
  ["M96", "狮子座星系", "NGC 3368", "旋涡星系", "狮子座", 9.2, "10h46m46s", "+11°49′12″"],
  ["M105", "狮子座椭圆星系", "NGC 3379", "椭圆星系", "狮子座", 9.3, "10h47m49s", "+12°34′54″"],
  ["M2", "宝瓶座球状星团", "NGC 7089", "球状星团", "宝瓶座", 6.5, "21h33m27s", "-00°49′24″"],
  ["M4", "天蝎座球状星团", "NGC 6121", "球状星团", "天蝎座", 7.4, "16h23m36s", "-26°31′32″"],
  ["M12", "蛇夫座星团", "NGC 6218", "球状星团", "蛇夫座", 6.7, "16h47m14s", "-01°56′52″"],
  ["M28", "人马座球状星团", "NGC 6626", "球状星团", "人马座", 6.9, "18h24m32s", "-24°52′12″"],
  ["M54", "人马座矮星系核球", "NGC 6715", "球状星团", "人马座", 7.6, "18h55m04s", "-30°28′42″"],
  ["M57b", "天琴座延展环区", "NGC 6720-E", "行星状星云", "天琴座", 10.1, "18h53m36s", "+33°01′50″"],
  ["M76", "小哑铃星云", "NGC 650", "行星状星云", "英仙座", 10.1, "01h42m19s", "+51°34′32″"],
  ["M103", "仙后座星团", "NGC 581", "疏散星团", "仙后座", 7.4, "01h33m24s", "+60°39′00″"],
  ["M29", "天鹅座星团", "NGC 6913", "疏散星团", "天鹅座", 6.6, "20h23m56s", "+38°31′00″"],
  ["M23", "人马座星团", "NGC 6494", "疏散星团", "人马座", 6.9, "17h56m52s", "-19°00′00″"],
  ["M25", "人马座星团", "IC 4725", "疏散星团", "人马座", 4.6, "18h31m46s", "-19°15′00″"],
  ["M18", "人马座星团", "NGC 6613", "疏散星团", "人马座", 6.9, "18h19m58s", "-17°08′00″"],
  ["M21", "人马座星团", "NGC 6531", "疏散星团", "人马座", 5.9, "18h04m14s", "-22°30′00″"],
];

const CONSTELLATIONS = ["仙女座", "御夫座", "牧夫座", "巨蟹座", "大犬座", "小犬座", "仙后座", "半人马座", "仙王座", "鲸鱼座", "天鸽座", "后发座", "南冕座", "北冕座", "乌鸦座", "巨爵座", "天鹅座", "海豚座", "天龙座", "小马座", "波江座", "双子座", "天鹤座", "武仙座", "长蛇座", "蝎虎座", "狮子座", "天兔座", "天秤座", "豺狼座", "天琴座", "显微镜座", "麒麟座", "猎户座", "飞马座", "英仙座", "凤凰座", "双鱼座", "船尾座", "罗盘座", "金牛座", "望远镜座", "大熊座", "小熊座", "船帆座", "室女座", "狐狸座"];
const TYPES = ["旋涡星系", "椭圆星系", "透镜星系", "发射星云", "反射星云", "行星状星云", "超新星遗迹", "疏散星团", "球状星团", "双星系统", "变星", "星协"];
const INSTRUMENTS = [
  "SAT-01 40cm 折反射望远镜",
  "SAT-02 60cm 卡塞格林望远镜",
  "SAT-03 35cm 施密特望远镜",
  "SAT-04 80cm 里奇-克雷蒂安",
  "ALL-SKY 广角监测相机",
];
const CONSTRAINT_DEFS = [
  { code: "ALT_MIN", label: "最低地平高度", good: () => `≥${[35, 40, 45, 50][Math.floor(rng() * 4)]}°`, bad: () => `≥${[20, 25, 30][Math.floor(rng() * 3)]}°` },
  { code: "MOON_SEP", label: "月球角距", good: () => `≥${[25, 30, 35, 40][Math.floor(rng() * 4)]}°`, bad: () => `≥15°` },
  { code: "SEEING", label: "视宁度上限", good: () => `≤${(1.0 + rng() * 0.6).toFixed(1)}″`, bad: () => `≤${(2.0 + rng() * 0.6).toFixed(1)}″` },
  { code: "CLOUD", label: "云量上限", good: () => `≤${[10, 20, 30][Math.floor(rng() * 3)]}%`, bad: () => `≤45%` },
  { code: "WIND", label: "风速上限", good: () => `≤${[6, 8, 10][Math.floor(rng() * 3)]} m/s`, bad: () => `≤14 m/s` },
];
const PRIORITIES = ["P1 最高优先级", "P2 高优先级", "P3 常规排队"];
const SCHEDULE_DATE = "2026-12-10";
const SITE = "凤凰岭台站";

let rng = mulberry32(0x5eed1239);

function raString(r) {
  const h = Math.floor(r * 24);
  const m = Math.floor((r * 24 - h) * 60);
  const s = Math.floor((((r * 24 - h) * 60 - m) * 60));
  return `${pad2(h)}h${pad2(m)}m${pad2(s)}s`;
}
function decString(r) {
  const sign = r >= 0 ? "+" : "-";
  const a = Math.abs(r);
  const d = Math.floor(a * 90);
  const m = Math.floor((a * 90 - d) * 60);
  return `${sign}${pad2(d)}°${pad2(m)}′`;
}

function buildCatalog(count, seed) {
  const local = mulberry32(seed);
  const targets = [];
  for (let i = 0; i < count; i += 1) {
    const id = `T-${String(i + 1).padStart(4, "0")}`;
    const named = NAMED_OBJECTS[i % NAMED_OBJECTS.length];
    if (i < NAMED_OBJECTS.length) {
      const [catalog, name, designation, type, constellation, mag, ra, dec] = named;
      targets.push({
        id,
        name,
        catalog,
        designation,
        ra,
        dec,
        mag: Number((mag + (local() - 0.5) * 0.4).toFixed(1)),
        type,
        constellation,
        tags: [type, constellation, i < 24 ? "当晚窗口" : "目录"],
        note: `${name}（${designation}），${constellation}${type}，适合台站当晚观测窗口。`,
      });
    } else {
      const constellation = CONSTELLATIONS[Math.floor(local() * CONSTELLATIONS.length)];
      const type = TYPES[Math.floor(local() * TYPES.length)];
      const ngc = 1000 + Math.floor(local() * 7800);
      const catalog = local() > 0.5 ? `NGC ${ngc}` : `IC ${100 + Math.floor(local() * 5000)}`;
      targets.push({
        id,
        name: `${constellation}${type} ${catalog}`,
        catalog: catalog.replace(" ", ""),
        designation: catalog,
        ra: raString(local()),
        dec: decString((local() * 2 - 1) * 0.92),
        mag: Number((6.5 + local() * 6.5).toFixed(1)),
        type,
        constellation,
        tags: [type, constellation],
        note: `目标目录条目 ${id}：${catalog}，${constellation}${type}，等待排入观测窗口。`,
      });
    }
  }
  return targets;
}

function buildWindows(count, catalog, seed, scale) {
  const local = mulberry32(seed);
  const records = [];
  const axisStart = 18 * 60; // 18:00
  const axisEnd = 30 * 60; // 次日 06:00（以 1440+ 表示）
  for (let i = 0; i < count; i += 1) {
    const target = catalog[i % catalog.length];
    const durationMin = scale ? 12 + Math.floor(local() * 30) : 28 + Math.floor(local() * 42);
    const startMin = axisStart + 40 + Math.floor(local() * (axisEnd - axisStart - 120 - durationMin));
    const endMin = startMin + durationMin;
    const constrainedCount = 3 + Math.floor(local() * 2);
    const constraints = CONSTRAINT_DEFS.slice(0, constrainedCount).map((def) => {
      const stressed = local() < (scale ? 0.12 : 0.08);
      const value = stressed ? def.bad() : def.good();
      return { code: def.code, label: def.label, requirement: value, pass: !stressed };
    });
    const failed = constraints.some((c) => !c.pass);
    const near = !failed && endMin > 26 * 60 && local() < 0.35;
    const status = failed ? "受限" : near ? "窗口临近" : "可排";
    records.push({
      id: `W-${String(i + 1).padStart(3, "0")}`,
      date: SCHEDULE_DATE,
      dayIndex: 0,
      index: i + 1,
      startMin,
      endMin,
      startLabel: fmtClock(startMin),
      endLabel: fmtClock(endMin),
      durationMin,
      site: SITE,
      instrument: INSTRUMENTS[Math.floor(local() * INSTRUMENTS.length)],
      priority: PRIORITIES[Math.floor(local() * PRIORITIES.length)],
      status,
      target: {
        id: target.id,
        name: target.name,
        catalog: target.catalog,
        designation: target.designation,
        ra: target.ra,
        dec: target.dec,
        mag: target.mag,
        type: target.type,
        constellation: target.constellation,
      },
      constraints,
    });
  }
  // 按开始时间排序，保证首屏行序即时间序。
  records.sort((a, b) => a.startMin - b.startMin || a.id.localeCompare(b.id));
  records.forEach((record, i) => { record.index = i + 1; });
  return records;
}

function writeJsonl(path, records) {
  const body = records.map((r) => JSON.stringify(r)).join("\n") + "\n";
  writeFileSync(path, body, "utf8");
  return Buffer.byteLength(body, "utf8");
}

const baselineCatalog = buildCatalog(120, 0x1234aaaa);
const scaleCatalog = buildCatalog(360, 0x1234bbbb);
const baselineWindows = buildWindows(24, baselineCatalog, 0x77771239, false);
const scaleWindows = buildWindows(72, scaleCatalog, 0x77779999, true);

const bytes = {
  "windows.baseline.jsonl": writeJsonl(resolve(DATA_DIR, "windows.baseline.jsonl"), baselineWindows),
  "windows.scale3.jsonl": writeJsonl(resolve(DATA_DIR, "windows.scale3.jsonl"), scaleWindows),
  "targets-full.baseline.json": (() => {
    const body = JSON.stringify({ scheduleDate: SCHEDULE_DATE, dataset: "baseline", seed: 0x1234aaaa, count: baselineCatalog.length, generatedBy: "scripts/generate-data.mjs", targets: baselineCatalog }, null, 2);
    writeFileSync(resolve(DATA_DIR, "targets-full.baseline.json"), body, "utf8");
    return Buffer.byteLength(body, "utf8");
  })(),
  "targets-full.scale3.json": (() => {
    const body = JSON.stringify({ scheduleDate: SCHEDULE_DATE, dataset: "scale3", seed: 0x1234bbbb, count: scaleCatalog.length, generatedBy: "scripts/generate-data.mjs", targets: scaleCatalog }, null, 2);
    writeFileSync(resolve(DATA_DIR, "targets-full.scale3.json"), body, "utf8");
    return Buffer.byteLength(body, "utf8");
  })(),
};

const routesManifest = {
  schema: "observatory-routes/v1",
  app: "observatory-schedule-console",
  scheduleDate: SCHEDULE_DATE,
  site: SITE,
  firstRoute: "/windows",
  datasets: {
    baseline: { windows: 24, targets: 120, label: "基线" },
    scale3: { windows: 72, targets: 360, label: "三倍规模+突发分块" },
  },
  gates: {
    readableMaxMs: 1800,
    readableHardMaxMs: 2200,
    criticalScriptStyleBytes: 260 * 1024,
    hardScriptStyleBytes: 300 * 1024,
    rowCoverageRatio: 0.95,
    switchMaxNewRequests: 2,
    switchReadableMaxMs: 1200,
    controlResponseMaxMs: 400,
    clsMaxColdWarm: 0.05,
    clsMaxScale: 0.07,
    scaleReadableRatio: 1.4,
  },
  routes: [
    {
      id: "windows",
      path: "/windows",
      title: "观测窗口表",
      navLabel: "观测窗口",
      order: 1,
      entry: "eager",
      contentSelector: "#window-view",
      rowSelector: "#window-tbody tr[data-window-id]",
      requiredFieldAttrs: ["time", "target", "constraints"],
      rowDataKey: "windowId",
      firstScreenWindowRows: { baseline: 24, scale3: 72 },
      minReadableRows: { baseline: 23, scale3: 69 },
      interaction: {
        clickSelector: "[data-window-chip]",
        clickIndex: 3,
        fallbackClickSelector: "#next-window-btn",
        feedbackSelector: "#window-tbody tr.is-selected",
        feedbackDataAttr: "data-window-id",
      },
      lateResources: ["chart-area-script", "catalog-full-data"],
    },
    {
      id: "targets",
      path: "/targets",
      title: "目标目录条目",
      navLabel: "目标目录",
      order: 2,
      entry: "lazy",
      contentSelector: "#targets-view",
      rowSelector: "#target-tbody tr[data-target-id]",
      requiredFieldAttrs: ["name", "coords", "window"],
      rowDataKey: "targetId",
      firstScreenWindowRows: { baseline: 24, scale3: 72 },
      minReadableRows: { baseline: 23, scale3: 69 },
      interaction: null,
      lateResources: ["chart-area-script", "catalog-full-data"],
    },
    {
      id: "charts",
      path: "/charts",
      title: "图表区",
      navLabel: "图表区",
      order: 3,
      entry: "lazy",
      contentSelector: "#charts-view",
      rowSelector: "#chart-legend-body tr[data-chart-row]",
      requiredFieldAttrs: ["time", "target"],
      rowDataKey: "windowId",
      firstScreenWindowRows: { baseline: 24, scale3: 72 },
      minReadableRows: { baseline: 12, scale3: 24 },
      interaction: null,
      lateResources: ["chart-area-script", "catalog-full-data"],
    },
    {
      id: "controls",
      path: "/controls",
      title: "交互控件台",
      navLabel: "控件台",
      order: 4,
      entry: "lazy",
      contentSelector: "#controls-view",
      rowSelector: "#control-window-body tr[data-window-id]",
      requiredFieldAttrs: ["time", "target", "constraints"],
      rowDataKey: "windowId",
      minReadableRows: { baseline: 12, scale3: 24 },
      interaction: {
        clickSelector: "#controls-next-btn",
        clickIndex: 0,
        fallbackClickSelector: "#controls-next-btn",
        feedbackSelector: "#controls-detail[data-selected-id]",
        feedbackDataAttr: "data-selected-id",
      },
      lateResources: ["chart-area-script", "catalog-full-data"],
    },
  ],
};
writeFileSync(resolve(DATA_DIR, "routes.json"), JSON.stringify(routesManifest, null, 2) + "\n", "utf8");

const tiersManifest = {
  schema: "network-tiers/v1",
  note: "CDP Network.emulateNetworkConditions  throughput 单位为字节/秒；档位由题面‘可切换带宽与往返时延档位’要求在工作区内显式声明，station-low 为最低给定档。",
  gateTierId: "station-low",
  tiers: [
    { id: "station-low", label: "台站低带宽档 512kbps / RTT300ms", rank: 0, kbpsDown: 512, kbpsUp: 256, latencyMs: 300, downloadBytesPerSec: 65536, uploadBytesPerSec: 32768 },
    { id: "station-mid", label: "台站中档 2Mbps / RTT120ms", rank: 1, kbpsDown: 2048, kbpsUp: 512, latencyMs: 120, downloadBytesPerSec: 262144, uploadBytesPerSec: 65536 },
    { id: "campus-high", label: "市区链路档 10Mbps / RTT40ms", rank: 2, kbpsDown: 10240, kbpsUp: 2048, latencyMs: 40, downloadBytesPerSec: 1310720, uploadBytesPerSec: 262144 },
  ],
  viewports: [
    { id: "desktop", label: "桌面 1440×900", width: 1440, height: 900 },
    { id: "tablet", label: "台站平板 768×1024", width: 768, height: 1024 },
  ],
  gateViewportId: "desktop",
};
writeFileSync(resolve(DATA_DIR, "network-tiers.json"), JSON.stringify(tiersManifest, null, 2) + "\n", "utf8");

// 基线关键窗口计划内联进首屏入口脚本：低带宽下省去一条串行 JSONL 请求与 RTT；
// 三倍规模场景仍走 public/data/windows.scale3.jsonl 的突发分块流。
const GEN_TS_DIR = resolve(ROOT, "src", "data", "generated");
mkdirSync(GEN_TS_DIR, { recursive: true });
const planTs = [
  "// 自动生成 by scripts/generate-data.mjs —— 请勿手工编辑。",
  'import type { WindowRecord } from "../types";',
  "",
  "export const BASELINE_WINDOWS: WindowRecord[] = " + JSON.stringify(baselineWindows, null, 2) + ";",
  "",
].join("\n");
writeFileSync(resolve(GEN_TS_DIR, "plan-data.ts"), planTs, "utf8");

console.log("[generate-data] written to", DATA_DIR);
for (const [name, size] of Object.entries(bytes)) console.log(`  ${name}  ${(size / 1024).toFixed(1)} KiB`);
console.log(`  routes.json  ${Buffer.byteLength(JSON.stringify(routesManifest)).length} B`);
console.log(`  network-tiers.json  ${Buffer.byteLength(JSON.stringify(tiersManifest)).length} B`);
console.log(`  windows baseline=${baselineWindows.length} scale3=${scaleWindows.length} catalog baseline=${baselineCatalog.length} scale3=${scaleCatalog.length}`);
