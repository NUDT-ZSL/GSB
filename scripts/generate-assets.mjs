import { createHash } from 'node:crypto';
import { mkdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const scriptDir = dirname(fileURLToPath(import.meta.url));
const root = join(scriptDir, '..');
const resourcesRoot = join(root, 'resources');

function writeFile(relativePath, content) {
  const absolute = join(resourcesRoot, relativePath);
  mkdirSync(dirname(absolute), { recursive: true });
  writeFileSync(absolute, content, 'utf8');
  return absolute;
}

function sha256(text) {
  return createHash('sha256').update(text, 'utf8').digest('hex');
}

const EXTENT = { width: 1200, height: 690 };
const X_KNOTS = [70, 220, 380, 540, 700, 860, 1000, 1130];
const SURFACE_Y = [154, 132, 170, 142, 181, 151, 136, 162];

const LAYER_KEYS = ['Qal', 'K', 'J', 'T', 'P', 'G'];
const LAYER_PROFILE_NAMES = {
  Qal: '第四系冲洪积层',
  K: '白垩系砂岩层',
  J: '侏罗系页岩层',
  T: '三叠系灰岩层',
  P: '二叠系含煤地层',
  G: '燕山期花岗岩',
};
const THICKNESS = [
  [58, 54, 66, 60, 70, 62, 56, 64],
  [72, 66, 80, 72, 84, 74, 68, 80],
  [78, 84, 72, 82, 76, 88, 78, 74],
  [82, 76, 88, 78, 82, 74, 86, 80],
  [70, 78, 68, 80, 74, 82, 72, 78],
  [76, 82, 74, 80, 78, 86, 76, 82],
];

const interfaces = [SURFACE_Y.map((y, index) => [X_KNOTS[index], y])];
for (const thickness of THICKNESS) {
  const previous = interfaces[interfaces.length - 1];
  interfaces.push(previous.map(([x, y], index) => [x, y + thickness[index]]));
}

function polygonFromInterfaces(upper, lower) {
  return [...upper, ...[...lower].reverse()].map(([x, y]) => [Number(x.toFixed(2)), Number(y.toFixed(2))]);
}

function midpointAt(lowerIndex, upperIndex, knotIndex) {
  const upper = interfaces[upperIndex][knotIndex];
  const lower = interfaces[lowerIndex][knotIndex];
  return {
    x: Number(((upper[0] + lower[0]) / 2).toFixed(2)),
    y: Number(((upper[1] + lower[1]) / 2).toFixed(2)),
  };
}

const symbolKnotByLayer = [1, 2, 3, 4, 5, 6];
const labelKnotByLayer = [3, 4, 2, 5, 3, 1];

function buildSectionLayers() {
  return LAYER_KEYS.map((key, index) => {
    const symbolPoint = midpointAt(index + 1, index, symbolKnotByLayer[index]);
    const labelPoint = midpointAt(index + 1, index, labelKnotByLayer[index]);
    return {
      id: `L-${key}`,
      lithologyKey: key,
      name: LAYER_PROFILE_NAMES[key],
      polygon: polygonFromInterfaces(interfaces[index], interfaces[index + 1]),
      symbolPosition: symbolPoint,
      label: {
        id: `LABEL-${key}`,
        layerId: `L-${key}`,
        lithologyKey: key,
        x: labelPoint.x,
        y: labelPoint.y,
        role: 'unit-label',
        fallbackText: key,
      },
    };
  });
}

function buildBoundaries() {
  return interfaces.map((points, index) => ({
    id: `BD-${String(index + 1).padStart(2, '0')}`,
    kind: index === 0 ? 'ground-surface' : index === interfaces.length - 1 ? 'section-bottom' : 'lithology-boundary',
    points: points.map(([x, y]) => [Number(x.toFixed(2)), Number(y.toFixed(2))]),
    fromLayer: index > 0 ? `L-${LAYER_KEYS[index - 1]}` : null,
    toLayer: index < LAYER_KEYS.length ? `L-${LAYER_KEYS[index]}` : null,
  }));
}

const duplicateGroups = [
  { groupId: 'MG-01', markerCode: 'ZK-07', x: 250, y: 260, count: 3 },
  { groupId: 'MG-02', markerCode: 'ZK-12', x: 560, y: 365, count: 2 },
  { groupId: 'MG-03', markerCode: 'ZK-18', x: 850, y: 285, count: 2 },
  { groupId: 'MG-04', markerCode: 'ZK-21', x: 1040, y: 470, count: 1 },
];

function buildMarks() {
  const marks = [];
  let sequence = 0;
  for (const group of duplicateGroups) {
    for (let duplicateIndex = 0; duplicateIndex < group.count; duplicateIndex += 1) {
      sequence += 1;
      marks.push({
        recordNo: `DM-${String(sequence).padStart(3, '0')}`,
        occurrenceId: `${group.markerCode}-R${String(duplicateIndex + 1).padStart(2, '0')}`,
        groupId: group.groupId,
        markerCode: group.markerCode,
        sequence,
        duplicateIndex,
        duplicateCount: group.count,
        x: group.x,
        y: group.y,
        sourceBatch: `SURVEY-2026-12-${String(sequence).padStart(2, '0')}`,
        note: group.count > 1 ? '同源重复提交标记，按发生记录逐条保留' : '独立测量标记',
      });
    }
  }
  return marks;
}

function buildProfile(kind) {
  const layers = buildSectionLayers();
  const labels = layers.map((layer) => layer.label);
  const base = {
    schema: 'gsb-profile/1',
    coordinateSystem: 'local-section-cartesian',
    extent: EXTENT,
    scaleLevels: [
      { index: 0, id: 'scale-1-50000', label: '1:50000', factor: 0.78 },
      { index: 1, id: 'scale-1-25000', label: '1:25000', factor: 0.9 },
      { index: 2, id: 'scale-1-10000', label: '1:10000', factor: 1 },
      { index: 3, id: 'scale-1-5000', label: '1:5000', factor: 1.12 },
      { index: 4, id: 'scale-1-2000', label: '1:2000', factor: 1.24 },
    ],
    stationLine: {
      id: 'SEG-01',
      kind: 'single-profile-segment',
      points: [[60, 625], [1140, 625]],
      label: '单线段剖面主线 SE-01',
    },
    layers,
    boundaries: buildBoundaries(),
    labels,
    marks: [],
  };
  if (kind === 'single-segment') {
    return {
      ...base,
      id: 'single-segment',
      title: '单线段剖面 SE-01',
      boundaryForm: 'single-segment',
      description: '一条连续剖面主线，含六层岩性、七条界线与完整标注。',
    };
  }
  if (kind === 'duplicate-marks') {
    return {
      ...base,
      id: 'duplicate-marks',
      title: '重复标记剖面 DM-2026-12',
      boundaryForm: 'duplicate-marks',
      description: '同一剖面几何上叠加三组重复标记与一组独立标记，所有发生记录逐条保留。',
      marks: buildMarks(),
    };
  }
  return {
    schema: 'gsb-profile/1',
    id: 'empty-profile',
    title: '空剖面 EMPTY-00',
    boundaryForm: 'empty',
    description: '当前图幅没有岩性线段；图框、坐标与图例工作台仍保持可用。',
    coordinateSystem: 'local-section-cartesian',
    extent: EXTENT,
    scaleLevels: base.scaleLevels,
    stationLine: null,
    layers: [],
    boundaries: [],
    labels: [],
    marks: [],
  };
}

for (const kind of ['single-segment', 'empty-profile', 'duplicate-marks']) {
  const profile = buildProfile(kind);
  writeFile(`profiles/${kind}.json`, `${JSON.stringify(profile, null, 2)}\n`);
}

function symbolMarkup(entry, version) {
  const common = `xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48" width="48" height="48" role="img" aria-label="${entry.code} 岩性符号"`;
  const stroke = '#18323d';
  const text = `<text x="24" y="30" text-anchor="middle" font-family="Arial, sans-serif" font-size="13" font-weight="700" fill="${stroke}">${entry.code}</text>`;
  let shape = '';
  if (entry.shape === 'circle') {
    shape = `<circle cx="24" cy="24" r="16" fill="${entry.color}" stroke="${stroke}" stroke-width="3"/>`;
  } else if (entry.shape === 'triangle') {
    shape = `<polygon points="24,7 41,40 7,40" fill="${entry.color}" stroke="${stroke}" stroke-width="3" stroke-linejoin="round"/>`;
  } else if (entry.shape === 'square') {
    shape = `<rect x="8" y="8" width="32" height="32" rx="3" fill="${entry.color}" stroke="${stroke}" stroke-width="3"/>`;
  } else if (entry.shape === 'diamond') {
    shape = `<polygon points="24,6 42,24 24,42 6,24" fill="${entry.color}" stroke="${stroke}" stroke-width="3" stroke-linejoin="round"/>`;
  } else if (entry.shape === 'hexagon') {
    shape = `<polygon points="15,7 33,7 42,24 33,41 15,41 6,24" fill="${entry.color}" stroke="${stroke}" stroke-width="3" stroke-linejoin="round"/>`;
  } else if (entry.shape === 'pentagon') {
    shape = `<polygon points="24,6 42,20 35,42 13,42 6,20" fill="${entry.color}" stroke="${stroke}" stroke-width="3" stroke-linejoin="round"/>`;
  } else {
    shape = `<path d="M24 7 V41 M7 24 H41" stroke="${entry.color}" stroke-width="10" stroke-linecap="round"/><path d="M24 7 V41 M7 24 H41" stroke="${stroke}" stroke-width="3" stroke-linecap="round"/>`;
  }
  const replacementMark = version === 'v2' && entry.replaced ? '<circle cx="40" cy="8" r="4" fill="#d62828"/>' : '';
  return `<svg ${common}>${shape}${replacementMark}${text}</svg>`;
}

function symbolFile(entry, version) {
  return `<?xml version="1.0" encoding="UTF-8"?>\n${symbolMarkup(entry, version)}\n`;
}

function sheetSvg(manifest) {
  const columns = 3;
  const rowHeight = 150;
  const width = 760;
  const height = 150 + Math.ceil(manifest.entries.length / columns) * rowHeight;
  const cards = manifest.entries
    .map((entry, index) => {
      const column = index % columns;
      const row = Math.floor(index / columns);
      const x = 36 + column * 230;
      const y = 118 + row * rowHeight;
      return `
  <g transform="translate(${x},${y})">
    <rect width="200" height="122" rx="12" fill="#ffffff" stroke="#b8c7cc" stroke-width="2"/>
    <image href="data:image/svg+xml,${encodeURIComponent(symbolMarkup(entry, manifest.version === 'LEGEND-2026.2' ? 'v2' : 'v1'))}" x="18" y="28" width="58" height="58"/>
    <text x="88" y="52" font-family="Noto Sans CJK SC, Microsoft YaHei, sans-serif" font-size="20" font-weight="700" fill="#17323d">${entry.code}</text>
    <text x="88" y="80" font-family="Noto Sans CJK SC, Microsoft YaHei, sans-serif" font-size="15" fill="#314a55">${entry.name}</text>
    <rect x="18" y="96" width="164" height="10" rx="5" fill="${entry.color}" stroke="#8aa0a8"/>
  </g>`;
    })
    .join('\n');
  return `<?xml version="1.0" encoding="UTF-8"?>\n<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 ${width} ${height}" width="${width}" height="${height}" role="img" aria-label="地质图例图版 ${manifest.version}">
  <rect width="${width}" height="${height}" rx="18" fill="#f7faf9"/>
  <text x="36" y="52" font-family="Noto Sans CJK SC, Microsoft YaHei, sans-serif" font-size="28" font-weight="800" fill="#123846">区域地质图例说明图版</text>
  <text x="36" y="84" font-family="Arial, sans-serif" font-size="17" fill="#526b75">${manifest.version} · content ${manifest.contentId}</text>
${cards}
</svg>\n`;
}

function buildLegendVersion(version) {
  const entriesV1 = [
    { key: 'Qal', code: 'Qal', name: '第四系冲洪积层', color: '#e8d8a8', shape: 'circle', symbolPath: 'symbols/Qal.svg' },
    { key: 'K', code: 'K1', name: '白垩系下统砂岩', color: '#7fb3d5', shape: 'triangle', symbolPath: 'symbols/K.svg' },
    { key: 'J', code: 'J3', name: '侏罗系上统页岩', color: '#9bbf8a', shape: 'square', symbolPath: 'symbols/J.svg' },
    { key: 'T', code: 'T2', name: '三叠系中统灰岩', color: '#d9a441', shape: 'diamond', symbolPath: 'symbols/T.svg' },
    { key: 'P', code: 'P2', name: '二叠系上统含煤地层', color: '#8e7cc3', shape: 'hexagon', symbolPath: 'symbols/P.svg' },
    { key: 'G', code: 'γ5', name: '燕山期花岗岩', color: '#e08a7a', shape: 'cross', symbolPath: 'symbols/G.svg' },
  ];
  const entriesV2 = [
    { key: 'Qal', code: 'Qal', name: '第四系冲洪积层', color: '#e8d8a8', shape: 'circle', symbolPath: 'symbols/Qal.svg' },
    { key: 'K', code: 'K2', name: '白垩系上统砂砾岩', color: '#4fa3d1', shape: 'pentagon', symbolPath: 'symbols/K.svg', replaced: true },
    { key: 'J', code: 'J2', name: '侏罗系中统泥岩', color: '#48b57a', shape: 'square', symbolPath: 'symbols/J.svg', replaced: true },
    { key: 'T', code: 'T3', name: '三叠系上统白云岩', color: '#f28c28', shape: 'diamond', symbolPath: 'symbols/T.svg', replaced: true },
    { key: 'P', code: 'P2', name: '二叠系上统含煤地层', color: '#8e7cc3', shape: 'hexagon', symbolPath: 'symbols/P.svg' },
    { key: 'G', code: 'γ5', name: '燕山期花岗岩', color: '#e08a7a', shape: 'cross', symbolPath: 'symbols/G.svg' },
  ];
  const entries = version === 'v1' ? entriesV1 : entriesV2;
  const manifest = {
    schema: 'gsb-legend/1',
    version: version === 'v1' ? 'LEGEND-2025.1' : 'LEGEND-2026.2',
    contentId: version === 'v1' ? 'lg-v1-base-8bb224' : 'lg-v2-replaced-reczz',
    title: version === 'v1' ? '第一版区域岩性图例' : '第二版区域岩性图例',
    sheetPath: 'legend-sheet.svg',
    entries,
    mappings: Object.fromEntries(entries.map((entry) => [entry.key, entry.key])),
    replacementNote: version === 'v1' ? '初始同名资源版本' : '同名文件替换 K/J/T 图片与映射编码，Qal/P/G 字节保持不变',
  };
  const directory = join(resourcesRoot, `legend-${version}`);
  rmSync(directory, { recursive: true, force: true });
  const sheetText = sheetSvg(manifest);
  writeFile(`legend-${version}/legend-sheet.svg`, sheetText);
  manifest.assetHashes = { 'legend-sheet.svg': sha256(sheetText) };
  for (const entry of entries) {
    const svg = symbolFile(entry, version);
    writeFile(`legend-${version}/${entry.symbolPath}`, svg);
    manifest.assetHashes[entry.symbolPath] = sha256(svg);
  }
  writeFile(`legend-${version}/legend-map.json`, `${JSON.stringify(manifest, null, 2)}\n`);
}

buildLegendVersion('v1');
buildLegendVersion('v2');

console.log('[generate-assets] profiles and two same-filename legend versions generated under resources/');
