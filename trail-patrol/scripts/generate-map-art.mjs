import { createHash } from 'node:crypto';
import { mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

function mulberry32(seed) {
  return function random() {
    let value = (seed += 0x6d2b79f5);
    value = Math.imul(value ^ (value >>> 15), value | 1);
    value ^= value + Math.imul(value ^ (value >>> 7), value | 61);
    return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
  };
}

function round(value, digits = 1) {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
}

export function generateMapArt() {
  const rng = mulberry32(20261210);
  const outputDir = path.join(ROOT, 'public', 'map');
  mkdirSync(outputDir, { recursive: true });

  const parts = [
    `<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="800" viewBox="0 0 1000 800" role="img" aria-label="完整版高精度地形底图">`,
    `<defs>
      <linearGradient id="terrain-base" x1="0" y1="0" x2="1" y2="1">
        <stop offset="0" stop-color="#eef4e8"/>
        <stop offset="0.55" stop-color="#e2eddf"/>
        <stop offset="1" stop-color="#d4e3d2"/>
      </linearGradient>
      <radialGradient id="peak-wash" cx="50%" cy="50%" r="50%">
        <stop offset="0" stop-color="#b9cfb4" stop-opacity="0.55"/>
        <stop offset="1" stop-color="#b9cfb4" stop-opacity="0"/>
      </radialGradient>
    </defs>`,
    `<rect width="1000" height="800" fill="url(#terrain-base)"/>`,
  ];

  for (const [cx, cy, rx, ry] of [
    [210, 205, 190, 120],
    [625, 175, 230, 145],
    [835, 515, 210, 135],
    [390, 610, 250, 150],
    [115, 520, 170, 115],
  ]) {
    parts.push(`<ellipse cx="${cx}" cy="${cy}" rx="${rx}" ry="${ry}" fill="url(#peak-wash)"/>`);
  }

  for (let x = 100; x < 1000; x += 100) {
    parts.push(`<line x1="${x}" y1="0" x2="${x}" y2="800" stroke="#78947a" stroke-width="0.7" opacity="0.16"/>`);
  }
  for (let y = 100; y < 800; y += 100) {
    parts.push(`<line x1="0" y1="${y}" x2="1000" y2="${y}" stroke="#78947a" stroke-width="0.7" opacity="0.16"/>`);
  }

  for (let row = 0; row < 42; row += 1) {
    const baseY = 14 + row * 19.5;
    let d = '';
    for (let x = 0; x <= 1000; x += 8) {
      const y =
        baseY +
        Math.sin(x * 0.0105 + row * 0.52) * 21 +
        Math.sin(x * 0.026 + row * 1.37) * 7 +
        Math.sin(x * 0.061 + row * 0.21) * 2.5;
      d += `${x === 0 ? 'M' : 'L'}${x} ${round(y)} `;
    }
    const opacity = 0.16 + (row % 5) * 0.035;
    parts.push(`<path d="${d.trim()}" fill="none" stroke="#55785d" stroke-width="${row % 5 === 0 ? 1.25 : 0.75}" opacity="${round(opacity, 2)}"/>`);
  }

  const peaks = [
    [210, 205, 150, 88],
    [625, 175, 185, 112],
    [835, 515, 165, 102],
    [390, 610, 205, 122],
    [115, 520, 132, 82],
  ];
  peaks.forEach(([cx, cy, rx, ry], peakIndex) => {
    for (let ring = 1; ring <= 10; ring += 1) {
      const factor = ring / 10;
      let d = '';
      const steps = 84;
      for (let step = 0; step <= steps; step += 1) {
        const angle = (step / steps) * Math.PI * 2;
        const wobble = 1 + Math.sin(angle * 3 + peakIndex + ring * 0.4) * 0.055 + Math.sin(angle * 7 + ring) * 0.025;
        const x = cx + Math.cos(angle) * rx * factor * wobble;
        const y = cy + Math.sin(angle) * ry * factor * wobble;
        d += `${step === 0 ? 'M' : 'L'}${round(x)} ${round(y)} `;
      }
      parts.push(`<path d="${d.trim()}Z" fill="none" stroke="#4f7357" stroke-width="${ring % 3 === 0 ? 1.1 : 0.7}" opacity="${round(0.22 + ring * 0.018, 2)}"/>`);
    }
    parts.push(`<text x="${cx + 8}" y="${cy - 8}" font-family="sans-serif" font-size="13" fill="#496b50" opacity="0.72">${String(1180 + peakIndex * 120)}m</text>`);
  });

  let river = 'M -20 690 C 150 640, 250 735, 410 680 S 650 590, 760 650 S 930 720, 1020 650';
  parts.push(`<path d="${river}" fill="none" stroke="#6fa8c8" stroke-width="7" stroke-linecap="round" opacity="0.55"/>`);
  parts.push(`<path d="${river}" fill="none" stroke="#bfe2f2" stroke-width="2.5" stroke-linecap="round" opacity="0.9"/>`);

  for (let index = 0; index < 260; index += 1) {
    const x = round(rng() * 1000);
    const y = round(rng() * 800);
    const radius = round(1.4 + rng() * 2.6, 1);
    parts.push(`<circle cx="${x}" cy="${y}" r="${radius}" fill="#3f6b4d" opacity="${round(0.18 + rng() * 0.22, 2)}"/>`);
  }

  parts.push(`<g transform="translate(930 70)" opacity="0.78">
    <path d="M0 -28 L8 8 L0 2 L-8 8 Z" fill="#31564b"/>
    <text x="0" y="-36" text-anchor="middle" font-family="sans-serif" font-size="16" font-weight="700" fill="#31564b">N</text>
  </g>`);
  parts.push(`<g transform="translate(40 760)" opacity="0.78">
    <rect x="0" y="0" width="120" height="6" fill="#31564b"/>
    <rect x="60" y="0" width="60" height="6" fill="#f4f8f1" stroke="#31564b" stroke-width="1"/>
    <text x="0" y="-8" font-family="sans-serif" font-size="13" fill="#31564b">0</text>
    <text x="108" y="-8" font-family="sans-serif" font-size="13" fill="#31564b">500m</text>
  </g>`);
  parts.push('</svg>');

  const content = parts.join('\n');
  const file = path.join(outputDir, 'terrain-full.svg');
  writeFileSync(file, content, 'utf8');
  return {
    file: path.relative(ROOT, file),
    bytes: Buffer.byteLength(content),
    sha256: createHash('sha256').update(content).digest('hex'),
  };
}

if (fileURLToPath(import.meta.url) === path.resolve(process.argv[1] || '')) {
  console.log(JSON.stringify(generateMapArt(), null, 2));
}
