import zlib from "node:zlib";

export const TILE_GRID = { cols: 4, rows: 3, tileSize: 256 };

export const LEGEND_ITEMS = [
  { code: "Q", name: "第四系松散层", color: "#c9a66b", pattern: "dots" },
  { code: "N", name: "新近系砂岩", color: "#d9b36c", pattern: "horizontal" },
  { code: "K", name: "白垩系页岩", color: "#7d8794", pattern: "lines" },
  { code: "J", name: "侏罗系灰岩", color: "#9fb3c8", pattern: "blocks" },
  { code: "T", name: "三叠系花岗岩", color: "#b08968", pattern: "cross" },
  { code: "F", name: "断层破碎带", color: "#a63d2f", pattern: "diagonal" },
];

export function mulberry32(seed) {
  let state = seed >>> 0;
  return function random() {
    state = (state + 0x6d2b79f5) >>> 0;
    let value = state;
    value = Math.imul(value ^ (value >>> 15), value | 1);
    value ^= value + Math.imul(value ^ (value >>> 7), value | 61);
    return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
  };
}

const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let index = 0; index < 256; index += 1) {
    let value = index;
    for (let bit = 0; bit < 8; bit += 1) {
      value = value & 1 ? 0xedb88320 ^ (value >>> 1) : value >>> 1;
    }
    table[index] = value >>> 0;
  }
  return table;
})();

function crc32(buffer) {
  let crc = 0xffffffff;
  for (let index = 0; index < buffer.length; index += 1) {
    crc = CRC_TABLE[(crc ^ buffer[index]) & 0xff] ^ (crc >>> 8);
  }
  return (crc ^ 0xffffffff) >>> 0;
}

function pngChunk(type, data) {
  const length = Buffer.alloc(4);
  length.writeUInt32BE(data.length, 0);
  const typeBuffer = Buffer.from(type, "ascii");
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(Buffer.concat([typeBuffer, data])), 0);
  return Buffer.concat([length, typeBuffer, data, crc]);
}

export function encodePng(width, height, rgba) {
  const signature = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8;
  ihdr[9] = 6;
  const stride = width * 4;
  const raw = Buffer.alloc((stride + 1) * height);
  for (let row = 0; row < height; row += 1) {
    const rowStart = row * (stride + 1);
    raw[rowStart] = 0;
    rgba.copy(raw, rowStart + 1, row * stride, (row + 1) * stride);
  }
  const idat = zlib.deflateSync(raw, { level: 9, memLevel: 9 });
  return Buffer.concat([
    signature,
    pngChunk("IHDR", ihdr),
    pngChunk("IDAT", idat),
    pngChunk("IEND", Buffer.alloc(0)),
  ]);
}

class Raster {
  constructor(width, height) {
    this.width = width;
    this.height = height;
    this.data = Buffer.alloc(width * height * 4);
  }

  setPixel(x, y, color) {
    const px = Math.round(x);
    const py = Math.round(y);
    if (px < 0 || py < 0 || px >= this.width || py >= this.height) return;
    const offset = (py * this.width + px) * 4;
    const alpha = color[3] ?? 255;
    if (alpha === 255) {
      this.data[offset] = color[0];
      this.data[offset + 1] = color[1];
      this.data[offset + 2] = color[2];
      this.data[offset + 3] = 255;
      return;
    }
    const sourceAlpha = alpha / 255;
    const destinationAlpha = this.data[offset + 3] / 255;
    const outAlpha = sourceAlpha + destinationAlpha * (1 - sourceAlpha);
    for (let channel = 0; channel < 3; channel += 1) {
      const source = color[channel];
      const destination = this.data[offset + channel];
      this.data[offset + channel] = Math.round(
        (source * sourceAlpha + destination * destinationAlpha * (1 - sourceAlpha)) /
          outAlpha,
      );
    }
    this.data[offset + 3] = Math.round(outAlpha * 255);
  }

  fillRect(x, y, width, height, color) {
    for (let py = y; py < y + height; py += 1) {
      for (let px = x; px < x + width; px += 1) this.setPixel(px, py, color);
    }
  }

  polygon(points, color) {
    const ys = points.map((point) => point[1]);
    const minY = Math.max(0, Math.floor(Math.min(...ys)));
    const maxY = Math.min(this.height - 1, Math.ceil(Math.max(...ys)));
    for (let y = minY; y <= maxY; y += 1) {
      const scanY = y + 0.5;
      const intersections = [];
      for (let index = 0; index < points.length; index += 1) {
        const [x1, y1] = points[index];
        const [x2, y2] = points[(index + 1) % points.length];
        if ((y1 <= scanY && y2 > scanY) || (y2 <= scanY && y1 > scanY)) {
          const ratio = (scanY - y1) / (y2 - y1);
          intersections.push(x1 + ratio * (x2 - x1));
        }
      }
      intersections.sort((a, b) => a - b);
      for (let index = 0; index + 1 < intersections.length; index += 2) {
        const left = Math.max(0, Math.floor(intersections[index]));
        const right = Math.min(this.width - 1, Math.ceil(intersections[index + 1]));
        for (let x = left; x <= right; x += 1) this.setPixel(x, y, color);
      }
    }
  }

  line(x0, y0, x1, y1, color, thickness = 1) {
    const steps = Math.max(Math.abs(x1 - x0), Math.abs(y1 - y0), 1);
    const radius = Math.floor(thickness / 2);
    for (let step = 0; step <= steps; step += 1) {
      const ratio = step / steps;
      const x = x0 + (x1 - x0) * ratio;
      const y = y0 + (y1 - y0) * ratio;
      this.fillRect(Math.round(x - radius), Math.round(y - radius), thickness, thickness, color);
    }
  }

  circle(cx, cy, radius, color) {
    for (let y = -radius; y <= radius; y += 1) {
      for (let x = -radius; x <= radius; x += 1) {
        if (x * x + y * y <= radius * radius) this.setPixel(cx + x, cy + y, color);
      }
    }
  }

  copyRegion(source, x, y, width, height) {
    for (let row = 0; row < height; row += 1) {
      const sourceStart = ((y + row) * source.width + x) * 4;
      const targetStart = row * width * 4;
      source.data.copy(this.data, targetStart, sourceStart, sourceStart + width * 4);
    }
    return this;
  }
}

function wave(x, seed) {
  return Math.sin(x * 0.012 + seed) * 10 + Math.sin(x * 0.031 + seed * 2.1) * 5;
}

function boundaryY(index, x, revision) {
  const bases = [78, 168, 270, 382, 500, 626, 768];
  let y = bases[index] + wave(x, index * 1.7 + 0.4) * (index === 6 ? 0 : 1);
  if (revision === 1 && x < 520 && (index === 2 || index === 3)) {
    const influence = Math.exp(-((x - 250) ** 2) / (2 * 170 ** 2));
    y += (index === 2 ? 24 : 18) * influence;
  }
  return y;
}

const STRATA = [
  { color: [122, 92, 58], label: "Q" },
  { color: [201, 166, 107], label: "N" },
  { color: [217, 179, 108], label: "K" },
  { color: [125, 135, 148], label: "K2" },
  { color: [159, 179, 200], label: "J" },
  { color: [176, 137, 104], label: "T" },
];

const FAULT_OLD = [
  [96, 70],
  [170, 210],
  [246, 360],
  [330, 500],
  [420, 768],
];

const FAULT_NEW = [
  [96, 70],
  [150, 220],
  [286, 330],
  [330, 500],
  [420, 768],
];

export function renderProfile(revision) {
  const { cols, rows, tileSize } = TILE_GRID;
  const width = cols * tileSize;
  const height = rows * tileSize;
  const raster = new Raster(width, height);
  raster.fillRect(0, 0, width, height, [235, 231, 220]);

  for (let layer = 0; layer < STRATA.length; layer += 1) {
    const top = [];
    const bottom = [];
    for (let x = 0; x <= width; x += 4) {
      top.push([x, boundaryY(layer, x, revision)]);
      bottom.push([x, boundaryY(layer + 1, x, revision)]);
    }
    raster.polygon([...top, ...bottom.reverse()], STRATA[layer].color);
  }

  const textureRandom = mulberry32(0x51a7);
  for (let index = 0; index < 2400; index += 1) {
    const x = Math.floor(textureRandom() * width);
    const y = Math.floor(textureRandom() * height);
    const dark = textureRandom() > 0.5;
    raster.setPixel(x, y, dark ? [45, 38, 30, 22] : [255, 250, 235, 18]);
  }

  const fault = revision === 1 ? FAULT_NEW : FAULT_OLD;
  for (let index = 0; index < fault.length - 1; index += 1) {
    raster.line(...fault[index], ...fault[index + 1], [74, 45, 38], 8);
  }
  for (let index = 0; index < fault.length - 1; index += 1) {
    raster.line(...fault[index], ...fault[index + 1], [166, 61, 47], 3);
  }

  for (let row = 0; row < rows; row += 1) {
    for (let col = 0; col < cols; col += 1) {
      const centerX = col * tileSize + tileSize / 2;
      const centerY = row * tileSize + tileSize / 2;
      const columnColors = [
        STRATA[(row + col) % STRATA.length].color,
        STRATA[(row + col + 1) % STRATA.length].color,
        STRATA[(row + col + 2) % STRATA.length].color,
        STRATA[(row + col + 3) % STRATA.length].color,
      ];
      for (let segment = 0; segment < 4; segment += 1) {
        raster.fillRect(centerX - 5, centerY - 34 + segment * 17, 10, 17, columnColors[segment]);
        raster.fillRect(centerX - 5, centerY - 34 + segment * 17, 10, 1, [31, 41, 55]);
      }
      raster.fillRect(centerX - 6, centerY - 35, 12, 68, [31, 41, 55, 0]);
      raster.circle(centerX, centerY - 42, 6, [31, 41, 55]);
      raster.circle(centerX, centerY - 42, 3, [248, 250, 252]);
    }
  }

  return { width, height, data: raster.data };
}

export function renderTilePng(scene, row, col) {
  const { tileSize } = TILE_GRID;
  const crop = new Raster(tileSize, tileSize);
  crop.copyRegion(scene, col * tileSize, row * tileSize, tileSize, tileSize);
  crop.fillRect(0, 0, tileSize, 3, [15, 23, 42, 235]);
  crop.fillRect(0, tileSize - 3, tileSize, 3, [15, 23, 42, 235]);
  crop.fillRect(0, 0, 3, tileSize, [15, 23, 42, 235]);
  crop.fillRect(tileSize - 3, 0, 3, tileSize, [15, 23, 42, 235]);
  return encodePng(tileSize, tileSize, crop.data);
}

export function cropTilePixels(scene, row, col) {
  const { tileSize } = TILE_GRID;
  const crop = new Raster(tileSize, tileSize);
  crop.copyRegion(scene, col * tileSize, row * tileSize, tileSize, tileSize);
  return crop.data;
}

function escapeXml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&apos;");
}

export function createLegend(release) {
  const revision = release.revision === 1;
  const items = LEGEND_ITEMS.map((item, index) =>
    revision && item.code === "K"
      ? { ...item, color: "#66788a", name: "白垩系页岩（修订界线）" }
      : { ...item, color: item.color, pattern: item.pattern + (revision && index === 5 ? "-rev" : "") },
  );
  const revisionText = revision ? "v1.1 修订：K 层界线与 F1 断层" : "v1.0 初始解释";
  const swatchY = 25;
  const svg = `<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="96" viewBox="0 0 1200 96" role="img" aria-label="地质图例 ${release.id}">
  <rect x="0" y="0" width="1200" height="96" fill="#ffffff"/>
  <rect x="0.5" y="0.5" width="1199" height="95" fill="none" stroke="#cbd5e1"/>
  <text x="16" y="29" font-family="system-ui, sans-serif" font-size="18" font-weight="700" fill="#0f2742">地质图例 · ${escapeXml(release.id)}</text>
  <text x="16" y="55" font-family="system-ui, sans-serif" font-size="13" fill="#475569">${escapeXml(revisionText)}</text>
  <text x="16" y="76" font-family="system-ui, sans-serif" font-size="11" fill="#64748b">GSB-P07 剖面 · 颜色与岩性编码一一对应</text>
  ${items
    .map((item, index) => {
      const x = 238 + index * 158;
      return `  <g transform="translate(${x}, 18)">
    <rect x="0" y="0" width="30" height="22" rx="3" fill="${item.color}" stroke="#334155" stroke-width="1"/>
    <text x="40" y="15" font-family="system-ui, sans-serif" font-size="14" font-weight="700" fill="#0f172a">${escapeXml(item.code)}</text>
    <text x="40" y="34" font-family="system-ui, sans-serif" font-size="11" fill="#475569">${escapeXml(item.name)}</text>
  </g>`;
    })
    .join("\n")}
</svg>
`;
  const data = {
    schemaVersion: 1,
    releaseVersion: release.id,
    legendVersion: release.id,
    revision: revision ? "northwest-boundary-fault-revision" : "initial-interpretation",
    revisionLabel: revision ? "西北区块 K 层界线与 F1 断层修订" : "初始解释",
    itemCount: items.length,
    items,
  };
  return { svg: Buffer.from(svg, "utf8"), data };
}

export function createAnnotations() {
  const random = mulberry32(0x1234abcd);
  const names = [
    { code: "Q", name: "第四系松散层" },
    { code: "N", name: "新近系砂岩" },
    { code: "K", name: "白垩系页岩" },
    { code: "J", name: "侏罗系灰岩" },
    { code: "T", name: "三叠系花岗岩" },
    { code: "F", name: "断层破碎带" },
  ];
  const annotations = [];
  let sequence = 0;
  for (let row = 0; row < TILE_GRID.rows; row += 1) {
    for (let col = 0; col < TILE_GRID.cols; col += 1) {
      const tileId = `tile-r${row}-c${col}`;
      for (let marker = 0; marker < 2; marker += 1) {
        sequence += 1;
        const lithology = names[(row * TILE_GRID.cols + col + marker) % names.length];
        const depthTop = Number((marker * 8.5 + random() * 4).toFixed(1));
        annotations.push({
          id: `lith-${String(sequence).padStart(3, "0")}`,
          tileId,
          x: Number((0.22 + random() * 0.56).toFixed(4)),
          y: Number((0.24 + random() * 0.52).toFixed(4)),
          code: lithology.code,
          name: lithology.name,
          depthTopM: depthTop,
          depthBottomM: Number((depthTop + 6 + random() * 18).toFixed(1)),
          confidence: Number((0.82 + random() * 0.16).toFixed(3)),
          source: "field-log-gsb-p07-2026-12",
        });
      }
    }
  }
  return {
    schemaVersion: 1,
    releaseVersion: "1.0.0",
    annotationVersion: "1.0.0",
    count: annotations.length,
    annotations,
  };
}

export function tileBusinessId(row, col) {
  return `tile-r${row}-c${col}`;
}
