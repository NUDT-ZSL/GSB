import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { gzipSync, brotliCompressSync, constants as zlibConstants } from "node:zlib";

const root = resolve(import.meta.dirname, "..");
const dataDir = resolve(root, "data");
const scenarioDir = resolve(dataDir, "scenarios");
const sourceFile = resolve(dataDir, "workspace.json");

const REGIONS = [
  "长江口外", "杭州湾北", "杭州湾南", "舟山群岛东", "象山港外",
  "台州湾外", "温州湾外", "洞头列岛", "闽东北外海", "闽江口外",
  "海坛岛东", "湄洲湾外", "泉州湾外", "厦门湾外", "东山岛外",
  "台湾海峡北", "台湾海峡中", "澎湖列岛西", "汕头外海", "珠江口东",
  "万山群岛", "粤西近岸", "琼州海峡东", "雷州半岛东", "北部湾北",
  "涠洲岛西", "海南岛东", "海南岛南", "西沙北礁", "中沙东缘",
  "东沙群岛", "巴士海峡西", "巴林塘西", "吕宋海峡北", "黑潮观测线",
  "冲绳海槽南", "东海陆架坡折", "舟山外海", "嵊泗东", "花鸟山东"
];

const ELEMENT_TEMPLATES = [
  { key: "sst", label: "表层水温", unit: "°C" },
  { key: "salinity", label: "表层盐度", unit: "PSU" },
  { key: "waveHeight", label: "有效波高", unit: "m" },
  { key: "wavePeriod", label: "波周期", unit: "s" },
  { key: "windSpeed", label: "风速", unit: "m/s" },
  { key: "windDirection", label: "风向", unit: "°" },
  { key: "airTemperature", label: "气温", unit: "°C" },
  { key: "pressure", label: "气压", unit: "hPa" }
];

function pad(n) {
  return String(n).padStart(3, "0");
}

function round(value, digits = 1) {
  const power = 10 ** digits;
  return Math.round(value * power) / power;
}

function makeElements(index, time) {
  const waveHeight = round(0.8 + ((index * 7) % 19) * 0.16, 1);
  return [
    ["sst", "表层水温", round(18.2 + ((index * 13) % 72) * 0.11, 1), "°C", "已校验"],
    ["salinity", "表层盐度", round(31.8 + ((index * 5) % 18) * 0.12, 2), "PSU", "已校验"],
    ["waveHeight", "有效波高", waveHeight, "m", index % 7 === 0 ? "人工复核" : "已校验"],
    ["wavePeriod", "波周期", round(4.1 + ((index * 3) % 9) * 0.38, 1), "s", "已校验"],
    ["windSpeed", "风速", round(5.2 + ((index * 11) % 14) * 0.62, 1), "m/s", "已校验"],
    ["windDirection", "风向", (index * 37 + 18) % 360, "°", "已校验"],
    ["airTemperature", "气温", round(17.1 + ((index * 9) % 58) * 0.12, 1), "°C", "已校验"],
    ["pressure", "气压", round(1009.6 + ((index * 3) % 13) * 0.18, 1), "hPa", "已校验"]
  ].map(([id, label, value, unit, quality]) => ({
    id,
    label,
    value,
    unit,
    quality,
    observedAt: time
  }));
}

function makeSection(index, options = {}) {
  const observationCount = options.observationCount ?? 14;
  const region = REGIONS[index % REGIONS.length];
  const cycle = Math.floor(index / REGIONS.length);
  const id = `SD-${pad(index + 1)}`;
  const lon = 122.65 - (index % 20) * 0.14 + Math.floor(index / 20) * 0.45;
  const lat = 31.35 - (index % 20) * 0.34 + (cycle % 2) * 0.18;
  const date = "2026-12-11";
  const firstTime = `${date}T00:00:00+08:00`;
  const elements = makeElements(index, firstTime);
  const observations = [];

  for (let n = 0; n < observationCount; n += 1) {
    const hour = n % 24;
    const minute = n < 24 ? 0 : Math.floor((n % 6) * 10);
    const time = `${date}T${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}:00+08:00`;
    const wave = round(Number(elements[2].value) + ((n * 5) % 9 - 4) * 0.08, 1);
    const sst = round(Number(elements[0].value) + ((n * 7) % 11 - 5) * 0.06, 1);
    observations.push({
      id: `${id}-R${pad(n + 1)}`,
      time,
      source: "浮标自动站",
      station: `YB-${pad(index + 1)}`,
      note: n % 37 === 0 ? "本时段数据已完成人工复核" : "",
      status: "已核对",
      items: [
        ["表层水温", sst, "°C", "已校验"],
        ["表层盐度", round(Number(elements[1].value) + ((n * 3) % 7 - 3) * 0.03, 2), "PSU", "已校验"],
        ["有效波高", wave, "m", "已校验"],
        ["风速", round(Number(elements[4].value) + ((n * 11) % 9 - 4) * 0.18, 1), "m/s", "已校验"]
      ].map(([label, value, unit, quality], itemIndex) => ({
        id: `${id}-R${pad(n + 1)}-${itemIndex + 1}`,
        label,
        value,
        unit,
        quality
      }))
    });
  }

  return {
    id,
    name: `${region}${cycle > 0 ? ` ${cycle + 1} 线` : ""}断面`,
    region,
    geometry: [
      [round(lon - 0.31, 3), round(lat - 0.12, 3)],
      [round(lon - 0.14, 3), round(lat - 0.06, 3)],
      [round(lon + 0.01, 3), round(lat + 0.01, 3)],
      [round(lon + 0.17, 3), round(lat + 0.08, 3)],
      [round(lon + 0.35, 3), round(lat + 0.15, 3)]
    ],
    buoy: {
      id: `YB-${pad(index + 1)}`,
      name: `${region}浮标`,
      model: index % 3 === 0 ? "10 m 大型观测浮标" : "3 m 波浪观测浮标",
      deployedAt: `2026-${String((index % 9) + 1).padStart(2, "0")}-18`,
      lat: round(lat + 0.02, 3),
      lon: round(lon + 0.02, 3),
      elements
    },
    observations,
    verification: {
      status: "complete",
      reason: "",
      checkedRecords: observations.length,
      updatedAt: "2026-12-11T13:42:00+08:00"
    }
  };
}

function createWorkspace() {
  return {
    schemaVersion: 1,
    workspace: {
      id: "east-sea-daily",
      name: "东海浮标断面日核工作区",
      station: "岸基海洋观测中心 · 二站",
      operator: "海图作业席",
      date: "2026-12-11",
      shift: "当日 08:00—20:00",
      description: "按断面编号定位浮标要素与观测记录，完成当日读数核对。"
    },
    sections: Array.from({ length: 40 }, (_, index) => makeSection(index))
  };
}

function scenarioBundle(source, mode) {
  if (mode === "empty") {
    return {
      ...source,
      workspace: { ...source.workspace, name: "零断面工作区", description: "当前工作区还没有可用的断面数据。" },
      sections: []
    };
  }
  if (mode === "single") {
    return {
      ...source,
      workspace: { ...source.workspace, name: "单断面核对工作区" },
      sections: [source.sections[0]]
    };
  }
  if (mode === "scale240") {
    return {
      ...source,
      workspace: { ...source.workspace, name: "240 断面规模验收工作区" },
      sections: Array.from({ length: 240 }, (_, index) => makeSection(index, { observationCount: 6 }))
    };
  }
  if (mode === "long") {
    const sections = source.sections.map((section, index) => {
      if (index !== 0) return section;
      return {
        ...section,
        name: `${section.name} · 超长记录`,
        observations: Array.from({ length: 3200 }, (_, n) => {
          const base = section.observations[n % section.observations.length];
          return {
            ...base,
            id: `${section.id}-L${String(n + 1).padStart(4, "0")}`,
            time: `2026-12-${String(1 + (n % 11)).padStart(2, "0")}T${String(n % 24).padStart(2, "0")}:${String((n * 7) % 60).padStart(2, "0")}:00+08:00`,
            note: n % 211 === 0 ? "长序列复核样本" : "",
            items: base.items.map((item, itemIndex) => ({
              ...item,
              id: `${section.id}-L${String(n + 1).padStart(4, "0")}-${itemIndex + 1}`
            }))
          };
        }),
        verification: {
          ...section.verification,
          checkedRecords: 3200
        }
      };
    });
    return { ...source, workspace: { ...source.workspace, name: "超长观测记录验收工作区" }, sections };
  }
  return source;
}

function byteSize(value) {
  return Buffer.byteLength(JSON.stringify(value));
}

function compactWorkspace(source) {
  if (!source || !Array.isArray(source.sections)) return source;
  const compatible = source.sections.every((section) =>
    section
    && section.id
    && section.buoy
    && Array.isArray(section.buoy.elements)
    && Array.isArray(section.observations)
    && section.verification
  );
  if (!compatible) return source;
  const workspace = source.workspace || {};
  return {
    v: 1,
    w: [
      workspace.id,
      workspace.name,
      workspace.station,
      workspace.operator,
      workspace.date,
      workspace.shift,
      workspace.description
    ],
    s: (source.sections || []).map((section) => [
      section.id,
      section.name,
      section.region,
      section.geometry,
      [
        section.buoy.id,
        section.buoy.name,
        section.buoy.model,
        section.buoy.deployedAt,
        section.buoy.lat,
        section.buoy.lon,
        section.buoy.elements.map((element) => [
          element.id,
          element.label,
          element.value,
          element.unit,
          element.quality,
          element.observedAt
        ])
      ],
      section.observations.map((record) => [
        record.id,
        record.time,
        record.source,
        record.station,
        record.note,
        record.status,
        record.items.map((item) => [item.label, item.value, item.unit, item.quality])
      ]),
      [
        section.verification.status,
        section.verification.reason,
        section.verification.checkedRecords,
        section.verification.updatedAt
      ]
    ])
  };
}

function writeBundle(name, bundle) {
  const compact = compactWorkspace(bundle);
  const json = JSON.stringify(compact);
  const out = resolve(scenarioDir, `${name}.json`);
  writeFileSync(out, json);
  const gzip = gzipSync(json, { level: 9 });
  const br = brotliCompressSync(json, {
    params: {
      [zlibConstants.BROTLI_PARAM_QUALITY]: 9,
      [zlibConstants.BROTLI_PARAM_SIZE_HINT]: json.length
    }
  });
  console.log(
    `${name.padEnd(10)} sections=${String(bundle.sections.length).padStart(3)} ` +
    `raw=${(Buffer.byteLength(json) / 1024).toFixed(1)}KiB gzip=${(gzip.length / 1024).toFixed(1)}KiB br=${(br.length / 1024).toFixed(1)}KiB`
  );
}

mkdirSync(scenarioDir, { recursive: true });
const parsedSource = existsSync(sourceFile) ? JSON.parse(readFileSync(sourceFile, "utf8")) : createWorkspace();
const source = Array.isArray(parsedSource)
  ? {
      schemaVersion: 1,
      workspace: { name: "用户断面工作区", station: "岸基海洋观测中心", date: "" },
      sections: parsedSource
    }
  : parsedSource;
if (!source || !Array.isArray(source.sections)) {
  throw new Error("data/workspace.json 缺少 sections 数组");
}
if (!existsSync(sourceFile)) {
  writeFileSync(sourceFile, `${JSON.stringify(source, null, 2)}\n`);
  console.log(`已生成结构化断面数据: ${sourceFile}`);
}

for (const mode of ["default", "empty", "single", "scale240", "long"]) {
  writeBundle(mode, scenarioBundle(source, mode));
}

writeFileSync(
  resolve(dataDir, "catalog.json"),
  `${JSON.stringify({
    default: "default",
    scenarios: [
      { id: "default", label: "综合断面 · 40", description: "当日常规断面与观测记录" },
      { id: "scale240", label: "规模验收 · 240", description: "验证检索与渲染规模增幅" },
      { id: "single", label: "单断面", description: "单条断面边界形态" },
      { id: "long", label: "超长记录", description: "首断面含 3200 条观测记录" },
      { id: "empty", label: "零断面", description: "空工作区与继续检索入口" }
    ]
  }, null, 2)}\n`
);

console.log("构建完成。");
