#!/usr/bin/env node
// 生成本地静态资源：
// - public/help/img/*.png：帮助页附图（规则列表示意、字段-单位映射、状态图例）
// - public/manuals/<category>-detail.pdf：五类设备详册（真实可解析 PDF，含矢量示意）
// 这些资源仅由帮助页/详册链接按需引用，不进入首屏下载。
import { mkdir, writeFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import zlib from 'node:zlib';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const HELP_IMG_DIR = join(ROOT, 'public', 'help', 'img');
const MANUAL_DIR = join(ROOT, 'public', 'manuals');
await mkdir(HELP_IMG_DIR, { recursive: true });
await mkdir(MANUAL_DIR, { recursive: true });

/* ---------------- PNG 编码（RGB，filter 0 + zlib） ---------------- */

const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let n = 0; n < 256; n += 1) {
    let c = n;
    for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    table[n] = c >>> 0;
  }
  return table;
})();

function crc32(buffer) {
  let crc = 0xffffffff;
  for (const byte of buffer) crc = CRC_TABLE[(crc ^ byte) & 0xff] ^ (crc >>> 8);
  return (crc ^ 0xffffffff) >>> 0;
}

function pngChunk(type, data) {
  const typeBuffer = Buffer.from(type, 'ascii');
  const body = Buffer.concat([typeBuffer, data]);
  const length = Buffer.alloc(4);
  length.writeUInt32BE(data.length, 0);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(body), 0);
  return Buffer.concat([length, body, crc]);
}

function encodePng(width, height, rgb) {
  const signature = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 2; // color type RGB
  ihdr[10] = 0;
  ihdr[11] = 0;
  ihdr[12] = 0;
  const stride = width * 3;
  const raw = Buffer.alloc((stride + 1) * height);
  for (let y = 0; y < height; y += 1) {
    raw[y * (stride + 1)] = 0;
    rgb.copy(raw, y * (stride + 1) + 1, y * stride, (y + 1) * stride);
  }
  const idat = zlib.deflateSync(raw, { level: 9 });
  return Buffer.concat([
    signature,
    pngChunk('IHDR', ihdr),
    pngChunk('IDAT', idat),
    pngChunk('IEND', Buffer.alloc(0)),
  ]);
}

function createCanvas(width, height, background) {
  const rgb = Buffer.alloc(width * height * 3);
  for (let i = 0; i < width * height; i += 1) {
    rgb[i * 3] = background[0];
    rgb[i * 3 + 1] = background[1];
    rgb[i * 3 + 2] = background[2];
  }
  const setPixel = (x, y, color) => {
    if (x < 0 || y < 0 || x >= width || y >= height) return;
    const i = (y * width + x) * 3;
    rgb[i] = color[0];
    rgb[i + 1] = color[1];
    rgb[i + 2] = color[2];
  };
  const fillRect = (x, y, w, h, color) => {
    for (let yy = y; yy < y + h; yy += 1) for (let xx = x; xx < x + w; xx += 1) setPixel(xx, yy, color);
  };
  const outlineRect = (x, y, w, h, color, thickness = 2) => {
    fillRect(x, y, w, thickness, color);
    fillRect(x, y + h - thickness, w, thickness, color);
    fillRect(x, y, thickness, h, color);
    fillRect(x + w - thickness, y, thickness, h, color);
  };
  const line = (x0, y0, x1, y1, color, thickness = 2) => {
    const dx = Math.abs(x1 - x0);
    const dy = -Math.abs(y1 - y0);
    const sx = x0 < x1 ? 1 : -1;
    const sy = y0 < y1 ? 1 : -1;
    let err = dx + dy;
    let x = x0;
    let y = y0;
    for (;;) {
      fillRect(x - Math.floor(thickness / 2), y - Math.floor(thickness / 2), thickness, thickness, color);
      if (x === x1 && y === y1) break;
      const e2 = 2 * err;
      if (e2 >= dy) { err += dy; x += sx; }
      if (e2 <= dx) { err += dx; y += sy; }
    }
  };
  return { width, height, rgb, setPixel, fillRect, outlineRect, line, encode: () => encodePng(width, height, rgb) };
}

const COLORS = {
  ink: [31, 41, 55],
  muted: [148, 163, 184],
  border: [214, 224, 234],
  blue: [31, 78, 121],
  blueSoft: [234, 241, 250],
  blueLine: [157, 184, 220],
  green: [31, 157, 87],
  greenSoft: [231, 246, 236],
  greenLine: [143, 201, 166],
  amber: [217, 147, 13],
  amberSoft: [255, 244, 224],
  amberLine: [230, 194, 132],
  red: [214, 69, 69],
  redSoft: [253, 235, 235],
  gray: [107, 114, 128],
  white: [255, 255, 255],
  bg: [244, 247, 251],
};

function drawRulesOverview() {
  const c = createCanvas(960, 540, COLORS.bg);
  c.fillRect(40, 40, 880, 460, COLORS.white);
  c.outlineRect(40, 40, 880, 460, COLORS.border, 2);
  c.fillRect(40, 40, 880, 76, COLORS.blue);
  c.fillRect(72, 66, 300, 22, [207, 224, 242]);
  c.fillRect(700, 62, 150, 30, [58, 108, 158]);
  // 工具条：搜索框 + 类别筛选
  c.outlineRect(72, 132, 260, 38, COLORS.blueLine, 2);
  c.fillRect(88, 146, 120, 10, COLORS.muted);
  const chips = ['全部', '电气', '暖通', '消防'];
  chips.forEach((_, i) => {
    const x = 356 + i * 118;
    c.fillRect(x, 132, 104, 38, i === 0 ? COLORS.blue : COLORS.blueSoft);
    c.outlineRect(x, 132, 104, 38, COLORS.blueLine, 1);
    c.fillRect(x + 28, 146, 48, 10, i === 0 ? COLORS.white : COLORS.blue);
  });
  // 表头（六列，边界 88..872）
  c.fillRect(72, 196, 816, 40, [234, 241, 248]);
  const colBounds = [88, 178, 378, 458, 628, 748, 872];
  const headerBarWidths = [64, 150, 48, 120, 84, 72];
  headerBarWidths.forEach((w, i) => { c.fillRect(colBounds[i] + 10, 210, w, 12, COLORS.ink); });
  // 六行规则
  for (let row = 0; row < 6; row += 1) {
    const y = 236 + row * 46;
    if (row % 2 === 1) c.fillRect(72, y, 816, 46, [248, 251, 254]);
    c.fillRect(96, y + 16, 72, 14, [201, 216, 234]);
    c.fillRect(190, y + 16, 160, 14, [201, 216, 234]);
    c.fillRect(388, y + 13, 60, 20, COLORS.greenSoft);
    c.outlineRect(388, y + 13, 60, 20, COLORS.greenLine, 1);
    c.fillRect(400, y + 20, 36, 6, COLORS.green);
    c.fillRect(470, y + 16, 130, 14, [201, 216, 234]);
    c.fillRect(640, y + 16, 96, 14, [201, 216, 234]);
    c.fillRect(760, y + 12, 88, 22, COLORS.amberSoft);
    c.outlineRect(760, y + 12, 88, 22, COLORS.amberLine, 1);
    c.fillRect(776, y + 20, 56, 6, COLORS.amber);
  }
  // 列分隔线
  [178, 378, 458, 628, 748].forEach((x) => c.line(x, 196, x, 512, COLORS.border, 1));
  c.line(72, 236, 888, 236, COLORS.border, 1);
  return c.encode();
}

function drawFieldUnitMap() {
  const c = createCanvas(960, 540, [247, 249, 252]);
  c.fillRect(0, 0, 960, 96, COLORS.blue);
  c.fillRect(60, 36, 320, 24, [207, 224, 242]);
  c.fillRect(60, 70, 180, 10, [157, 184, 220]);
  const rows = [130, 232, 334, 436];
  rows.forEach((y, i) => {
    c.fillRect(60, y, 230, 72, COLORS.blueSoft);
    c.outlineRect(60, y, 230, 72, COLORS.blueLine, 2);
    c.fillRect(84, y + 26, 150 - i * 12, 14, COLORS.blue);
    c.line(290, y + 36, 356, y + 36, COLORS.muted, 3);
    c.fillRect(356, y + 20, 150, 32, COLORS.greenSoft);
    c.outlineRect(356, y + 20, 150, 32, COLORS.greenLine, 2);
    c.fillRect(386, y + 33, 90, 7, COLORS.green);
    c.line(506, y + 36, 572, y + 36, COLORS.muted, 3);
    c.fillRect(572, y, 328, 72, COLORS.amberSoft);
    c.outlineRect(572, y, 328, 72, COLORS.amberLine, 2);
    c.fillRect(596, y + 22, 200 - i * 16, 12, COLORS.amber);
    c.fillRect(596, y + 44, 260, 8, [224, 201, 158]);
  });
  return c.encode();
}

function drawStatusLegend() {
  const c = createCanvas(720, 380, COLORS.white);
  c.fillRect(0, 0, 720, 64, [248, 250, 252]);
  c.fillRect(40, 26, 220, 14, COLORS.ink);
  const items = [
    [COLORS.green, '正常', '读数位于标准区间'],
    [COLORS.amber, '关注', '接近阈值需加强巡检'],
    [COLORS.red, '异常', '超出阈值已触发处置'],
    [COLORS.gray, '离线', '采集链路中断待核实'],
  ];
  items.forEach(([color, ,], i) => {
    const y = 92 + i * 68;
    c.fillRect(40, y, 640, 52, [250, 252, 254]);
    c.outlineRect(40, y, 640, 52, COLORS.border, 1);
    c.fillRect(64, y + 12, 28, 28, color);
    c.fillRect(116, y + 18, 120, 16, COLORS.ink);
    c.fillRect(260, y + 20, 300 - i * 24, 12, COLORS.muted);
  });
  return c.encode();
}

await writeFile(join(HELP_IMG_DIR, 'rules-overview.png'), drawRulesOverview());
await writeFile(join(HELP_IMG_DIR, 'field-unit-map.png'), drawFieldUnitMap());
await writeFile(join(HELP_IMG_DIR, 'status-legend.png'), drawStatusLegend());
console.log('[gen-assets] help images written');

/* ---------------- 极简 PDF 生成（单页，Helvetica + 矢量示意） ---------------- */

function escapePdfText(text) {
  return String(text).replaceAll('\\', '\\\\').replaceAll('(', '\\(').replaceAll(')', '\\)');
}

function buildManualPdf({ categoryKey, categoryLabel, code, title }) {
  const content = [];
  content.push('0.96 0.97 0.99 rg');
  content.push('0 0 595 842 re f');
  content.push('0.12 0.31 0.48 rg');
  content.push('0 760 595 82 re f');
  content.push('1 1 1 rg');
  content.push(`BT /F1 22 Tf 56 792 Td (${escapePdfText(title[0])}) Tj ET`);
  content.push(`BT /F1 11 Tf 56 772 Td (${escapePdfText(title[1])}) Tj ET`);
  // 信息行
  content.push('0.12 0.16 0.22 rg');
  title.slice(2).forEach((line, i) => {
    content.push(`BT /F1 12 Tf 56 ${700 - i * 22} Td (${escapePdfText(line)}) Tj ET`);
  });
  // 矢量设备示意：柜体 + 仪表 + 管线
  const diagramY = 470;
  content.push('0.85 0.89 0.93 RG 2 w');
  content.push(`56 ${diagramY} 483 180 re S`);
  content.push('0.12 0.31 0.48 RG 2 w');
  content.push(`96 ${diagramY + 40} 120 100 re S`);
  content.push(`260 ${diagramY + 40} 120 100 re S`);
  content.push(`424 ${diagramY + 40} 70 100 re S`);
  content.push('0.12 0.31 0.48 RG 3 w');
  content.push(`216 ${diagramY + 90} m 260 ${diagramY + 90} l S`);
  content.push(`380 ${diagramY + 90} m 424 ${diagramY + 90} l S`);
  // 仪表圆点
  content.push('0.12 0.62 0.34 rg');
  content.push(`156 ${diagramY + 92} 18 18 re f`);
  content.push('0.85 0.58 0.05 rg');
  content.push(`320 ${diagramY + 92} 18 18 re f`);
  content.push('0.84 0.27 0.27 rg');
  content.push(`449 ${diagramY + 92} 18 18 re f`);
  content.push('0.35 0.41 0.49 rg');
  content.push(`BT /F1 10 Tf 56 ${diagramY - 24} Td (${escapePdfText(`SCHEMATIC / ${code} / ${categoryKey}`)}) Tj ET`);
  // 说明段落
  const paragraphs = [
    'This document is the device detail booklet for the inspection console.',
    `Category: ${categoryLabel} (${categoryKey}). Asset prefix: ${code}.`,
    'It is opened on demand from the device inventory page and is not part',
    'of the first-screen payload. Readings and statuses are rendered from',
    'the same inspection configuration batch used by the console.',
  ];
  paragraphs.forEach((line, i) => {
    content.push(`BT /F1 11 Tf 56 ${360 - i * 20} Td (${escapePdfText(line)}) Tj ET`);
  });
  content.push('0.6 0.65 0.72 RG');
  content.push('56 60 483 1 re S');
  content.push(`BT /F1 9 Tf 56 44 Td (Inspection Console - local static delivery - ${code}) Tj ET`);
  const stream = content.join('\n') + '\n';
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    `<< /Length ${Buffer.byteLength(stream, 'latin1')} >>\nstream\n${stream}endstream`,
  ];
  let pdf = '%PDF-1.4\n';
  const offsets = [];
  objects.forEach((body, i) => {
    offsets.push(Buffer.byteLength(pdf, 'latin1'));
    pdf += `${i + 1} 0 obj\n${body}\nendobj\n`;
  });
  const xrefStart = Buffer.byteLength(pdf, 'latin1');
  pdf += `xref\n0 ${objects.length + 1}\n`;
  pdf += '0000000000 65535 f \n';
  offsets.forEach((offset) => {
    pdf += `${String(offset).padStart(10, '0')} 00000 n \n`;
  });
  pdf += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xrefStart}\n%%EOF\n`;
  return Buffer.from(pdf, 'latin1');
}

const MANUALS = [
  { key: 'electrical-primary', label: '电气一次设备', code: 'DQ', title: ['DEVICE DETAIL MANUAL', 'Electrical Primary Equipment', 'Scope: transformers, switchgear, breakers, arresters'] },
  { key: 'electrical-secondary', label: '电气二次设备', code: 'EC', title: ['DEVICE DETAIL MANUAL', 'Electrical Secondary Equipment', 'Scope: protection panels, DC power, gateways, workstations'] },
  { key: 'hvac-power', label: '暖通动力设备', code: 'NT', title: ['DEVICE DETAIL MANUAL', 'HVAC and Power Equipment', 'Scope: chillers, pumps, AHUs, compressors, towers'] },
  { key: 'water-supply', label: '给排水设备', code: 'PS', title: ['DEVICE DETAIL MANUAL', 'Water Supply and Drainage', 'Scope: tanks, pumps, meters, valves, level wells'] },
  { key: 'fire-safety', label: '消防安保设备', code: 'FA', title: ['DEVICE DETAIL MANUAL', 'Fire and Security Equipment', 'Scope: fire pumps, hydrants, detectors, lighting, cameras'] },
  { key: 'instrumentation', label: '仪表自动化设备', code: 'IA', title: ['DEVICE DETAIL MANUAL', 'Instrumentation and Automation', 'Scope: transmitters, PLC, valves, meters, gateways'] },
];

for (const manual of MANUALS) {
  const pdf = buildManualPdf(manual);
  await writeFile(join(MANUAL_DIR, `${manual.key}-detail.pdf`), pdf);
  console.log(`[gen-assets] manual ${manual.key}-detail.pdf ${pdf.length} bytes`);
}
