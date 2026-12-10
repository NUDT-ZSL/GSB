import { createHash } from 'node:crypto';
import {
  cpSync,
  mkdirSync,
  rmSync,
  writeFileSync,
  statSync,
} from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const LEDGER_ROOT = join(ROOT, 'data', 'ledger');

const DATASETS = [
  { id: 'base', label: '原始量构件台账', total: 240, seed: 2026121001, edgeCount: 12 },
  { id: 'triple', label: '三倍量构件台账', total: 720, seed: 2026121003, edgeCount: 12 },
];

const BUILDINGS = [
  { letter: 'A', name: '1号楼（旧办公楼）' },
  { letter: 'B', name: '2号楼（住宅楼）' },
  { letter: 'C', name: '3号楼（教学楼）' },
  { letter: 'D', name: '4号楼（实验楼）' },
  { letter: 'E', name: '5号楼（宿舍楼）' },
  { letter: 'F', name: '6号楼（配套用房）' },
];

const FLOORS = [
  { code: 'B1', label: '地下一层' },
  { code: '1F', label: '一层' },
  { code: '2F', label: '二层' },
  { code: '3F', label: '三层' },
  { code: '4F', label: '四层' },
  { code: '5F', label: '五层' },
  { code: '6F', label: '六层' },
  { code: 'RF', label: '屋面' },
];

const ZONES = [
  { code: 'AX', label: 'A轴' },
  { code: 'BX', label: 'B轴' },
  { code: 'CX', label: 'C轴' },
  { code: 'DX', label: 'D轴' },
  { code: 'AT', label: '中庭' },
  { code: 'ST', label: '楼梯间' },
  { code: 'SH', label: '设备管井' },
  { code: 'RF', label: '屋面分区' },
];

const MATERIALS = [
  {
    code: 'RC-BEAM',
    label: '钢筋混凝土梁',
    color: '#94a3b8',
    dimensions: () => [2400 + Math.floor(rng() * 3600), 250 + Math.floor(rng() * 160), 400 + Math.floor(rng() * 420)],
  },
  {
    code: 'RC-COL',
    label: '钢筋混凝土柱',
    color: '#a8b3c2',
    dimensions: () => [400 + Math.floor(rng() * 520), 400 + Math.floor(rng() * 520), 2800 + Math.floor(rng() * 1500)],
  },
  {
    code: 'ST-BEAM',
    label: '钢结构钢梁',
    color: '#64748b',
    dimensions: () => [3000 + Math.floor(rng() * 6000), 180 + Math.floor(rng() * 240), 280 + Math.floor(rng() * 460)],
  },
  {
    code: 'ST-COL',
    label: '钢结构钢柱',
    color: '#475569',
    dimensions: () => [280 + Math.floor(rng() * 360), 280 + Math.floor(rng() * 360), 3000 + Math.floor(rng() * 1600)],
  },
  {
    code: 'MASONRY-WALL',
    label: '砌体墙段',
    color: '#c2a07a',
    dimensions: () => [1200 + Math.floor(rng() * 3800), 120 + Math.floor(rng() * 130), 1800 + Math.floor(rng() * 1900)],
  },
  {
    code: 'TIMBER-BEAM',
    label: '木梁木桁架',
    color: '#b07a45',
    dimensions: () => [1800 + Math.floor(rng() * 4200), 120 + Math.floor(rng() * 130), 180 + Math.floor(rng() * 220)],
  },
  {
    code: 'PRECAST-SLAB',
    label: '预制混凝土楼板',
    color: '#b6c0cc',
    dimensions: () => [2400 + Math.floor(rng() * 3600), 1200 + Math.floor(rng() * 1300), 120 + Math.floor(rng() * 90)],
  },
];

const CONCLUSIONS = [
  { code: 'reuse', label: '可直接再利用', grade: 'A', recommendation: '列入再利用清单', weight: 0.34 },
  { code: 'repair', label: '修复后可再利用', grade: 'B', recommendation: '修复验收后列入清单', weight: 0.28 },
  { code: 'downgrade', label: '降级用于临时工程', grade: 'C', recommendation: '限量列入临时利用清单', weight: 0.22 },
  { code: 'remove', label: '建议拆除废弃', grade: 'D', recommendation: '不列入再利用清单', weight: 0.16 },
];

const INSPECTORS = ['周明远', '林砚秋', '陈桥生', '赵岚', '韩松', '许知衡'];
const PHOTO_SIZES = [
  [4032, 3024],
  [3024, 4032],
  [3840, 2160],
  [1920, 1080],
  [1280, 960],
  [1080, 1920],
];

let rng = Math.random;

function mulberry32(seed) {
  let state = seed >>> 0;
  return function random() {
    state += 0x6d2b79f5;
    let value = state;
    value = Math.imul(value ^ (value >>> 15), value | 1);
    value ^= value + Math.imul(value ^ (value >>> 7), value | 61);
    return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
  };
}

function pick(random, values) {
  return values[Math.floor(random() * values.length)];
}

function pad(value, length = 2) {
  return String(value).padStart(length, '0');
}

function round2(value) {
  return Math.round(value * 100) / 100;
}

function escapeXml(value) {
  return String(value).replace(/[<>&'"]/g, (character) => ({
    '<': '&lt;',
    '>': '&gt;',
    '&': '&amp;',
    "'": '&apos;',
    '"': '&quot;',
  })[character]);
}

function conclusionFor(random) {
  const value = random();
  let cursor = 0;
  for (const conclusion of CONCLUSIONS) {
    cursor += conclusion.weight;
    if (value <= cursor) return conclusion;
  }
  return CONCLUSIONS[CONCLUSIONS.length - 1];
}

function buildPhotoSvg(record) {
  const photo = record.photo;
  const width = photo.widthPx;
  const height = photo.heightPx;
  const localRandom = mulberry32(createHash('sha256').update(record.key).digest().readUInt32BE(0));
  const material = MATERIALS.find((item) => item.code === record.materialCode) ?? MATERIALS[0];
  const strokeWidth = Math.max(2, width / 420);
  const fontSize = Math.max(18, Math.round(width / 34));
  const orientation = width >= height ? 'landscape' : 'portrait';
  const shapeWidth = orientation === 'landscape' ? width * 0.66 : width * 0.72;
  const shapeHeight = orientation === 'landscape' ? height * 0.16 : height * 0.11;
  const shapeX = (width - shapeWidth) / 2;
  const shapeY = height * (orientation === 'landscape' ? 0.34 : 0.30);
  const gridStep = width / 18;
  const gridLines = Array.from({ length: 17 }, (_, index) => {
    const position = (index + 1) * gridStep;
    return `<line x1="${position}" y1="0" x2="${position}" y2="${height}" stroke="#ffffff" stroke-opacity="0.16" stroke-width="${strokeWidth * 0.45}"/>`
      + `<line x1="0" y1="${position}" x2="${width}" y2="${position}" stroke="#ffffff" stroke-opacity="0.16" stroke-width="${strokeWidth * 0.45}"/>`;
  }).join('');
  const rivets = Array.from({ length: 8 }, (_, index) => {
    const x = shapeX + shapeWidth * ((index % 4) + 0.5) / 4;
    const y = shapeY + shapeHeight * (index < 4 ? 0.28 : 0.72);
    const radius = Math.max(4, width / 260);
    return `<circle cx="${round2(x)}" cy="${round2(y)}" r="${round2(radius)}" fill="#e2e8f0" stroke="#334155" stroke-width="${strokeWidth * 0.5}"/>`;
  }).join('');
  const damageMark = localRandom() > 0.45
    ? `<path d="M ${shapeX + shapeWidth * 0.18} ${shapeY + shapeHeight * 0.18} l ${shapeWidth * 0.16} ${shapeHeight * 0.55} l ${shapeWidth * 0.12} ${-shapeHeight * 0.35}" fill="none" stroke="#7f1d1d" stroke-width="${strokeWidth}" stroke-linecap="round"/>`
    : '';
  return `<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" role="img" aria-label="${escapeXml(photo.caption)}">
  <defs>
    <linearGradient id="site-bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#dfe5ec"/>
      <stop offset="0.58" stop-color="#b9c3cf"/>
      <stop offset="1" stop-color="#8794a5"/>
    </linearGradient>
  </defs>
  <rect width="${width}" height="${height}" fill="url(#site-bg)"/>
  ${gridLines}
  <rect x="0" y="${height * 0.74}" width="${width}" height="${height * 0.26}" fill="#64748b" fill-opacity="0.55"/>
  <rect x="${round2(shapeX)}" y="${round2(shapeY)}" width="${round2(shapeWidth)}" height="${round2(shapeHeight)}" rx="${round2(height / 90)}" fill="${material.color}" stroke="#1e293b" stroke-width="${strokeWidth}"/>
  <rect x="${round2(shapeX)}" y="${round2(shapeY + shapeHeight * 0.18)}" width="${round2(shapeWidth)}" height="${round2(shapeHeight * 0.18)}" fill="#ffffff" fill-opacity="0.18"/>
  ${rivets}
  ${damageMark}
  <text x="${width * 0.035}" y="${height * 0.075}" font-family="WenQuanYi Micro Hei, Noto Sans CJK SC, sans-serif" font-size="${fontSize}" font-weight="700" fill="#0f172a">${escapeXml(record.componentId)} / ${escapeXml(record.locationCode)}</text>
  <text x="${width * 0.035}" y="${height * 0.955}" font-family="WenQuanYi Micro Hei, Noto Sans CJK SC, sans-serif" font-size="${Math.round(fontSize * 0.72)}" fill="#f8fafc">工地平板台账照片 · 原始像素 ${width}×${height}</text>
</svg>`;
}

function makeRecord(datasetId, input) {
  const [lengthMm, widthMm, heightMm] = input.dimensions;
  const conclusion = input.conclusion ?? conclusionFor(rng);
  const [photoWidthPx, photoHeightPx] = input.photoSize ?? pick(rng, PHOTO_SIZES);
  const checkedMonth = input.checkedMonth ?? 11;
  const checkedDay = input.checkedDay ?? (1 + Math.floor(rng() * 28));
  const checkedHour = input.checkedHour ?? (8 + Math.floor(rng() * 10));
  const checkedMinute = input.checkedMinute ?? Math.floor(rng() * 60);
  const inspector = input.inspector ?? pick(rng, INSPECTORS);
  const summary = input.summary ?? `${input.materialLabel}外观与受力状态检查完成，${conclusion.label}；尺寸与现场量测记录一致。`;
  const remark = input.remark ?? `拆除前复核：${input.locationLabel}的${input.materialLabel}编号牌可读，照片含位置与尺寸参照；${conclusion.recommendation}。`;
  const key = input.key;
  const record = {
    schema: 'demolition-component-ledger/v1',
    dataset: datasetId,
    key,
    recordNo: input.recordNo,
    componentId: input.componentId,
    building: input.building,
    locationCode: input.locationCode,
    locationLabel: input.locationLabel,
    floorLabel: input.floorLabel,
    materialCode: input.materialCode,
    materialCategory: input.materialLabel,
    dimensions: {
      lengthMm,
      widthMm,
      heightMm,
      volumeM3: round2((lengthMm * widthMm * heightMm) / 1_000_000_000),
      text: `${lengthMm} × ${widthMm} × ${heightMm} mm`,
    },
    inspection: {
      conclusionCode: conclusion.code,
      conclusionLabel: conclusion.label,
      grade: input.grade ?? conclusion.grade,
      checkedAt: `2026-${pad(checkedMonth)}-${pad(checkedDay)} ${pad(checkedHour)}:${pad(checkedMinute)}`,
      inspector,
      summary,
    },
    photo: {
      widthPx: photoWidthPx,
      heightPx: photoHeightPx,
      caption: input.photoCaption ?? `${input.componentId} 现场照片（${input.locationLabel}）`,
      src: `/data/ledger/${datasetId}/photos/${key}.svg`,
    },
    remark,
    reuseRecommendation: input.reuseRecommendation ?? conclusion.recommendation,
  };
  return record;
}

function makeEdgeRecords(dataset) {
  const prefix = dataset === 'base' ? 'BASE' : 'TRIPLE';
  const edge = (key, values) => makeRecord(dataset, {
    key: `r-${dataset}-${key}`,
    ...values,
  });
  return [
    edge('edge-single', {
      recordNo: `TZ-${prefix}-E001`,
      componentId: 'GJ-SINGLE-01',
      building: '1号楼（旧办公楼）',
      locationCode: 'LOC-SINGLE-01',
      locationLabel: '1号楼 一层 专设样品位 S-01',
      floorLabel: '一层',
      materialCode: 'RC-BEAM',
      materialLabel: '预制钢筋混凝土梁',
      dimensions: [3600, 300, 500],
      conclusion: CONCLUSIONS[0],
      grade: 'A',
      inspector: '周明远',
      checkedMonth: 11,
      checkedDay: 18,
      checkedHour: 10,
      checkedMinute: 24,
      photoSize: [4032, 3024],
      summary: '梁体完整，可见裂缝宽度小于 0.2 mm，两端支承与预埋件无破损。',
      remark: '该位置台账仅登记此一根构件；现场编号牌与台账一致，可直接转入再利用清单。',
    }),
    edge('dup-a-1', {
      recordNo: `TZ-${prefix}-D001`,
      componentId: 'GJ-DUP-A01',
      building: '2号楼（住宅楼）',
      locationCode: 'B-2F-AX-07',
      locationLabel: '2号楼 二层 A轴 07号构件位',
      floorLabel: '二层',
      materialCode: 'ST-BEAM',
      materialLabel: '钢结构钢梁',
      dimensions: [5200, 240, 460],
      conclusion: CONCLUSIONS[0],
      grade: 'A',
      inspector: '林砚秋',
      checkedMonth: 11,
      checkedDay: 21,
      checkedHour: 9,
      checkedMinute: 12,
      photoSize: [4032, 3024],
      summary: '编号牌清晰，翼缘平直，螺栓孔无变形，涂装基本完好。',
      remark: '重复编号 GJ-DUP-A01 的第 1 条台账记录，位置为 2号楼二层 A轴；面板必须显示本行检测结论。',
    }),
    edge('dup-a-2', {
      recordNo: `TZ-${prefix}-D002`,
      componentId: 'GJ-DUP-A01',
      building: '3号楼（教学楼）',
      locationCode: 'C-3F-CX-11',
      locationLabel: '3号楼 三层 C轴 11号构件位',
      floorLabel: '三层',
      materialCode: 'ST-BEAM',
      materialLabel: '钢结构钢梁',
      dimensions: [4800, 220, 420],
      conclusion: CONCLUSIONS[1],
      grade: 'B',
      inspector: '陈桥生',
      checkedMonth: 11,
      checkedDay: 22,
      checkedHour: 14,
      checkedMinute: 35,
      photoSize: [3024, 4032],
      summary: '腹板局部锈蚀，打磨并补涂防锈漆后可恢复承载能力。',
      remark: '重复编号 GJ-DUP-A01 的第 2 条台账记录，位置为 3号楼三层 C轴；不得复用第 1 条结论。',
    }),
    edge('dup-a-3', {
      recordNo: `TZ-${prefix}-D003`,
      componentId: 'GJ-DUP-A01',
      building: '4号楼（实验楼）',
      locationCode: 'D-1F-AT-02',
      locationLabel: '4号楼 一层 中庭 02号构件位',
      floorLabel: '一层',
      materialCode: 'ST-BEAM',
      materialLabel: '钢结构钢梁',
      dimensions: [6100, 260, 520],
      conclusion: CONCLUSIONS[3],
      grade: 'D',
      inspector: '赵岚',
      checkedMonth: 11,
      checkedDay: 23,
      checkedHour: 16,
      checkedMinute: 48,
      photoSize: [1920, 1080],
      summary: '腹板局部屈曲，连接孔明显变形，矫正成本高于再利用价值。',
      remark: '重复编号 GJ-DUP-A01 的第 3 条台账记录；同一编号存在三条互相冲突结论，验收以当前行 recordNo 为准。',
    }),
    edge('dup-b-1', {
      recordNo: `TZ-${prefix}-D004`,
      componentId: 'GJ-DUP-B02',
      building: '5号楼（宿舍楼）',
      locationCode: 'E-4F-BX-03',
      locationLabel: '5号楼 四层 B轴 03号构件位',
      floorLabel: '四层',
      materialCode: 'RC-COL',
      materialLabel: '钢筋混凝土柱',
      dimensions: [500, 500, 3200],
      conclusion: CONCLUSIONS[2],
      grade: 'C',
      inspector: '韩松',
      checkedMonth: 11,
      checkedDay: 25,
      checkedHour: 11,
      checkedMinute: 5,
      photoSize: [1280, 960],
      summary: '柱角有浅表层剥落，钢筋未见外露，可降级用于临时支撑。',
      remark: '重复编号 GJ-DUP-B02 的第 1 条记录，照片为横拍；降级使用需补充临时荷载验算。',
    }),
    edge('dup-b-2', {
      recordNo: `TZ-${prefix}-D005`,
      componentId: 'GJ-DUP-B02',
      building: '6号楼（配套用房）',
      locationCode: 'F-B1-DX-09',
      locationLabel: '6号楼 地下一层 D轴 09号构件位',
      floorLabel: '地下一层',
      materialCode: 'RC-COL',
      materialLabel: '钢筋混凝土柱',
      dimensions: [600, 600, 2800],
      conclusion: CONCLUSIONS[0],
      grade: 'B',
      inspector: '许知衡',
      checkedMonth: 11,
      checkedDay: 26,
      checkedHour: 15,
      checkedMinute: 20,
      photoSize: [3840, 2160],
      summary: '柱身完整，回弹强度满足原设计要求，防潮处理后可再利用。',
      remark: '重复编号 GJ-DUP-B02 的第 2 条记录，照片为 4K 横拍；结论与上一条降级记录不同。',
    }),
    edge('dup-c-1', {
      recordNo: `TZ-${prefix}-D006`,
      componentId: 'GJ-DUP-C03',
      building: '1号楼（旧办公楼）',
      locationCode: 'A-2F-ST-04',
      locationLabel: '1号楼 二层 楼梯间 04号构件位',
      floorLabel: '二层',
      materialCode: 'TIMBER-BEAM',
      materialLabel: '木梁木桁架',
      dimensions: [4200, 180, 260],
      conclusion: CONCLUSIONS[1],
      grade: 'C',
      inspector: '周明远',
      checkedMonth: 11,
      checkedDay: 27,
      checkedHour: 9,
      checkedMinute: 40,
      photoSize: [4032, 3024],
      summary: '局部虫蛀与表层开裂，剔除缺损并防虫处理后可用于装饰构架。',
      remark: 'GJ-DUP-C03 初检登记，照片含编号牌与梁端裂纹；与复检记录同编号但行号不同。',
    }),
    edge('dup-c-2', {
      recordNo: `TZ-${prefix}-D007`,
      componentId: 'GJ-DUP-C03',
      building: '1号楼（旧办公楼）',
      locationCode: 'A-2F-ST-04',
      locationLabel: '1号楼 二层 楼梯间 04号构件位',
      floorLabel: '二层',
      materialCode: 'TIMBER-BEAM',
      materialLabel: '木梁木桁架',
      dimensions: [4200, 180, 260],
      conclusion: CONCLUSIONS[1],
      grade: 'B',
      inspector: '林砚秋',
      checkedMonth: 11,
      checkedDay: 29,
      checkedHour: 10,
      checkedMinute: 18,
      photoSize: [3024, 4032],
      summary: '复检确认虫蛀范围小于截面 8%，处理后可达到修复再利用条件。',
      remark: 'GJ-DUP-C03 复检登记；尺寸与位置相同，但检测等级、照片方向和备注不同，仍须按本行展示。',
    }),
    edge('special-text', {
      recordNo: `TZ-${prefix}-E008`,
      componentId: 'GJ-SPECIAL-<>&-08',
      building: '2号楼（住宅楼）',
      locationCode: 'B-5F-SH-06',
      locationLabel: '2号楼 五层 设备管井 06号构件位',
      floorLabel: '五层',
      materialCode: 'MASONRY-WALL',
      materialLabel: '砌体墙段',
      dimensions: [2600, 200, 2400],
      conclusion: CONCLUSIONS[2],
      grade: 'C',
      inspector: '陈桥生',
      checkedMonth: 12,
      checkedDay: 1,
      checkedHour: 8,
      checkedMinute: 5,
      photoSize: [1080, 1920],
      summary: '墙段含旧管线洞口，封堵并验算后可降级用于临时隔墙。',
      remark: '备注保留台账原始符号：照片名 GJ< DUP >&"08".jpg；文本必须原样显示且不得注入标签。',
    }),
    edge('wide-photo', {
      recordNo: `TZ-${prefix}-E009`,
      componentId: 'GJ-WIDE-PHOTO-09',
      building: '3号楼（教学楼）',
      locationCode: 'C-RF-RF-01',
      locationLabel: '3号楼 屋面 屋面分区 01号构件位',
      floorLabel: '屋面',
      materialCode: 'PRECAST-SLAB',
      materialLabel: '预制混凝土楼板',
      dimensions: [6000, 2400, 180],
      conclusion: CONCLUSIONS[0],
      grade: 'A',
      inspector: '赵岚',
      checkedMonth: 12,
      checkedDay: 2,
      checkedHour: 13,
      checkedMinute: 30,
      photoSize: [7680, 4320],
      summary: '屋面板无贯通裂缝，板底平整，吊装预埋件完好。',
      remark: '附件为 8K 横拍尺寸信息；页面按比例缩放，不阻塞检测结论与尺寸文本。',
    }),
    edge('last-review', {
      recordNo: `TZ-${prefix}-E010`,
      componentId: 'GJ-LAST-REVIEW-10',
      building: '6号楼（配套用房）',
      locationCode: 'F-6F-AT-18',
      locationLabel: '6号楼 六层 中庭 18号构件位',
      floorLabel: '六层',
      materialCode: 'ST-COL',
      materialLabel: '钢结构钢柱',
      dimensions: [450, 450, 4200],
      conclusion: CONCLUSIONS[1],
      grade: 'B',
      inspector: '许知衡',
      checkedMonth: 12,
      checkedDay: 8,
      checkedHour: 17,
      checkedMinute: 42,
      photoSize: [2560, 1440],
      summary: '防火涂层局部脱落，除锈补涂并复检合格后可再利用。',
      remark: '本批最后一条边界复核记录；用于验证列表末尾条目、详情字段与收起后再次展开一致性。',
    }),
  ];
}

function generateDataset(dataset) {
  rng = mulberry32(dataset.seed);
  const datasetDir = join(LEDGER_ROOT, dataset.id);
  const detailsDir = join(datasetDir, 'details');
  const photosDir = join(datasetDir, 'photos');
  rmSync(datasetDir, { recursive: true, force: true });
  mkdirSync(detailsDir, { recursive: true });
  mkdirSync(photosDir, { recursive: true });

  const edgeRecords = makeEdgeRecords(dataset.id);
  const ordinaryCount = dataset.total - edgeRecords.length;
  const ordinaryRecords = [];
  for (let index = 0; index < ordinaryCount; index += 1) {
    const building = BUILDINGS[index % BUILDINGS.length];
    const floor = FLOORS[(index * 5 + 2) % FLOORS.length];
    const zone = ZONES[index % ZONES.length];
    const positionSeq = 8 + (index % 18);
    const locationCode = `${building.letter}-${floor.code}-${zone.code}-${pad(positionSeq)}`;
    const locationLabel = `${building.name} ${floor.label} ${zone.label} ${positionSeq}号构件位`;
    const material = MATERIALS[index % MATERIALS.length];
    const dimensions = material.dimensions();
    const recordNumber = index + 1;
    const key = `r-${dataset.id}-ordinary-${pad(recordNumber, 5)}`;
    ordinaryRecords.push(makeRecord(dataset.id, {
      key,
      recordNo: `TZ-${dataset.id.toUpperCase()}-${pad(recordNumber, 5)}`,
      componentId: `GJ-${dataset.id.toUpperCase()}-${pad(10000 + recordNumber, 5)}`,
      building: building.name,
      locationCode,
      locationLabel,
      floorLabel: floor.label,
      materialCode: material.code,
      materialLabel: material.label,
      dimensions,
    }));
  }

  const records = [...ordinaryRecords, ...edgeRecords];
  const indexItems = records.map((record) => ({
    k: record.key,
    no: record.recordNo,
    id: record.componentId,
    b: record.building,
    code: record.locationCode,
    loc: record.locationLabel,
    floor: record.floorLabel,
    matCode: record.materialCode,
    mat: record.materialCategory,
    dims: [record.dimensions.lengthMm, record.dimensions.widthMm, record.dimensions.heightMm],
    conclusionCode: record.inspection.conclusionCode,
    conclusion: record.inspection.conclusionLabel,
  }));

  const locationMap = new Map();
  for (const record of records) {
    const existing = locationMap.get(record.locationCode);
    if (existing) existing.count += 1;
    else {
      locationMap.set(record.locationCode, {
        code: record.locationCode,
        label: record.locationLabel,
        building: record.building,
        floor: record.floorLabel,
        count: 1,
      });
    }
  }
  const locations = [...locationMap.values()].sort((a, b) => a.code.localeCompare(b.code));

  for (const record of records) {
    writeFileSync(join(detailsDir, `${record.key}.json`), `${JSON.stringify(record, null, 2)}\n`, 'utf8');
    writeFileSync(join(photosDir, `${record.key}.svg`), buildPhotoSvg(record), 'utf8');
  }
  writeFileSync(join(datasetDir, 'ledger.json'), `${JSON.stringify({
    schema: 'demolition-component-ledger-bundle/v1',
    dataset: dataset.id,
    label: dataset.label,
    generatedBy: 'scripts/generate-data.mjs',
    count: records.length,
    records,
  }, null, 2)}\n`, 'utf8');
  const index = {
    schema: 'demolition-component-index/v1',
    dataset: dataset.id,
    label: dataset.label,
    count: records.length,
    generatedAt: '2026-12-10T01:00:00+08:00',
    locations,
    items: indexItems,
  };
  writeFileSync(join(datasetDir, 'index.json'), JSON.stringify(index), 'utf8');

  const single = edgeRecords.find((record) => record.key.endsWith('edge-single'));
  const duplicateGroups = [
    ['dup-a-1', 'dup-a-2', 'dup-a-3'],
    ['dup-b-1', 'dup-b-2'],
    ['dup-c-1', 'dup-c-2'],
  ].map((suffixes) => {
    const groupRecords = suffixes.map((suffix) => edgeRecords.find((record) => record.key.endsWith(suffix)));
    return {
      componentId: groupRecords[0].componentId,
      keys: groupRecords.map((record) => record.key),
      recordNos: groupRecords.map((record) => record.recordNo),
      conclusions: groupRecords.map((record) => record.inspection.conclusionLabel),
      locationCodes: groupRecords.map((record) => record.locationCode),
    };
  });
  const specialText = edgeRecords.find((record) => record.key.endsWith('special-text'));
  const manifest = {
    id: dataset.id,
    label: dataset.label,
    targetCount: dataset.total,
    count: records.length,
    indexBytes: Buffer.byteLength(JSON.stringify(index), 'utf8'),
    ledgerBytes: statSafe(join(datasetDir, 'ledger.json')),
    detailCount: records.length,
    photoCount: records.length,
    edges: {
      emptyQuery: 'ZZ-EMPTY-NO-MATCH-2026',
      single: {
        key: single.key,
        recordNo: single.recordNo,
        componentId: single.componentId,
        locationCode: single.locationCode,
        expectedCount: 1,
      },
      duplicateGroups,
      specialTextKey: specialText.key,
    },
  };
  writeFileSync(join(datasetDir, 'manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`, 'utf8');
  return manifest;
}

function statSafe(path) {
  try {
    return statSync(path).size;
  } catch {
    return 0;
  }
}

function main() {
  rmSync(LEDGER_ROOT, { recursive: true, force: true });
  mkdirSync(LEDGER_ROOT, { recursive: true });
  const manifests = DATASETS.map(generateDataset);
  const rootManifest = {
    schema: 'demolition-ledger-manifest/v1',
    generatedAt: new Date().toISOString(),
    generator: 'scripts/generate-data.mjs',
    datasets: manifests,
    search: {
      locationFields: ['locationLabel', 'locationCode', 'building', 'floorLabel'],
      identifierFields: ['componentId', 'recordNo', 'key'],
    },
  };
  writeFileSync(join(LEDGER_ROOT, 'manifest.json'), `${JSON.stringify(rootManifest, null, 2)}\n`, 'utf8');
  for (const manifest of manifests) {
    console.log(`[data] ${manifest.id}: ${manifest.count} records, index ${manifest.indexBytes} B, ledger ${manifest.ledgerBytes} B`);
  }
}

main();
