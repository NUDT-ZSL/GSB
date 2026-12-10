// 生成本批设备本地资料：面板清单 / 设备配置期望 / 首屏可见读数区范围。
// 资料为确定性内容，数据版本固定为 1，供应用、worker 与审计三方共享。
import { writeFileSync, mkdirSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
mkdirSync(join(root, 'materials'), { recursive: true });
mkdirSync(join(root, 'src', 'generated'), { recursive: true });

export const CATALOG_VERSION = '2026.12.10-b1';
export const DEVICE_CONFIG_VERSION = '2026.12.10-b1';
export const DATA_VERSION = 1;
export const BASELINE_PANEL_COUNT = 4;
export const SCALE3_PANEL_COUNT = 12;

// 四类仪器：类型 id -> 中文名、副标题、读数键定义。
const TYPES = {
  scope: {
    label: '示波通道',
    subtitle: '波形、幅值与采样时钟',
    readouts: [
      { key: 'vpp', label: '峰峰值', unit: 'V', decimals: 2 },
      { key: 'freq', label: '频率', unit: 'kHz', decimals: 2 },
      { key: 'rms', label: '有效值', unit: 'V', decimals: 2 },
      { key: 'sampleRate', label: '采样率', unit: 'GS/s', decimals: 1 },
    ],
  },
  spectrum: {
    label: '光谱采集',
    subtitle: '峰位、积分与信噪比',
    readouts: [
      { key: 'peak', label: '峰值波长', unit: 'nm', decimals: 3 },
      { key: 'integration', label: '积分时间', unit: 'ms', decimals: 0 },
      { key: 'snr', label: '信噪比', unit: 'dB', decimals: 1 },
      { key: 'grating', label: '光栅刻线', unit: 'g/mm', decimals: 0 },
    ],
  },
  thermal: {
    label: '温控',
    subtitle: '设定值、实时温度与稳定性',
    readouts: [
      { key: 'setpoint', label: '设定温度', unit: '°C', decimals: 1 },
      { key: 'current', label: '当前温度', unit: '°C', decimals: 1 },
      { key: 'stability', label: '稳定度', unit: '°C', decimals: 1 },
      { key: 'power', label: '加热功率', unit: 'W', decimals: 1 },
    ],
  },
  stage: {
    label: '样品台',
    subtitle: '三轴位移与倾角',
    readouts: [
      { key: 'x', label: 'X 轴位移', unit: 'mm', decimals: 3 },
      { key: 'y', label: 'Y 轴位移', unit: 'mm', decimals: 3 },
      { key: 'z', label: 'Z 轴位移', unit: 'mm', decimals: 3 },
      { key: 'tilt', label: '倾角', unit: '°', decimals: 2 },
    ],
  },
};

const TYPE_ORDER = ['scope', 'spectrum', 'thermal', 'stage'];
const GROUP_SUFFIX = ['A', 'B', 'C'];

// 12 块面板（基线取 A 组 4 块）的确定性期望数值。
const VALUES = {
  'scope-1': { vpp: 3.4, freq: 1.28, rms: 1.2020815280171306, sampleRate: 20 },
  'spectrum-1': { peak: 532.4, integration: 25, snr: 41.2, grating: 1200 },
  'thermal-1': { setpoint: 25, current: 24.8, stability: 0.2, power: 38 },
  'stage-1': { x: 12.34, y: 8.76, z: 4.12, tilt: 0 },
  'scope-2': { vpp: 2.5, freq: 2.45, rms: 0.88, sampleRate: 10 },
  'spectrum-2': { peak: 632.8, integration: 12, snr: 38.6, grating: 600 },
  'thermal-2': { setpoint: 37, current: 36.7, stability: 0.3, power: 51.2 },
  'stage-2': { x: 25.125, y: 14.5, z: 6.25, tilt: 0.15 },
  'scope-3': { vpp: 4.2, freq: 0.78, rms: 1.48, sampleRate: 40 },
  'spectrum-3': { peak: 785, integration: 50, snr: 44.1, grating: 1800 },
  'thermal-3': { setpoint: 4, current: 3.9, stability: 0.1, power: 22.4 },
  'stage-3': { x: 3.4, y: 19.875, z: 2.05, tilt: 0.08 },
};

export function buildPanels() {
  const panels = [];
  for (let group = 0; group < 3; group += 1) {
    TYPE_ORDER.forEach((type, typeIndex) => {
      const id = `${type}-${group + 1}`;
      const spec = TYPES[type];
      const values = VALUES[id];
      panels.push({
        id,
        type,
        name: `${spec.label} ${GROUP_SUFFIX[group]}`,
        subtitle: `${spec.subtitle} · CH${group + 1}`,
        group: group + 1,
        orderIndex: group * TYPE_ORDER.length + typeIndex,
        baseline: group === 0,
        readouts: spec.readouts.map((r) => {
          const numeric = values[r.key];
          const text = `${numeric.toFixed(r.decimals)} ${r.unit}`;
          return { ...r, numeric, text };
        }),
      });
    });
  }
  return panels;
}

function write(name, value) {
  writeFileSync(join(root, 'materials', name), `${JSON.stringify(value, null, 2)}\n`);
}

const panels = buildPanels();

// 1) 面板清单
const panelList = {
  catalogVersion: CATALOG_VERSION,
  dataVersion: DATA_VERSION,
  baselinePanelCount: BASELINE_PANEL_COUNT,
  scale3PanelCount: SCALE3_PANEL_COUNT,
  initialPanelId: 'scope-1',
  typeOrder: TYPE_ORDER,
  panels: panels.map((p) => ({
    id: p.id,
    type: p.type,
    name: p.name,
    subtitle: p.subtitle,
    group: p.group,
    orderIndex: p.orderIndex,
    baseline: p.baseline,
    readoutKeys: p.readouts.map((r) => r.key),
  })),
};
write('panel-list.json', panelList);

// 2) 设备配置期望（worker 据此产生读数，审计据此比对）
const deviceConfig = {
  deviceConfigVersion: DEVICE_CONFIG_VERSION,
  dataVersion: DATA_VERSION,
  panels: panels.map((p) => ({
    id: p.id,
    type: p.type,
    name: p.name,
    readouts: p.readouts,
  })),
};
write('device-config.json', deviceConfig);

// 3) 首屏必须可见的读数区范围（每块面板 4 个读数块，2×2 网格）
const firstScreenRanges = {
  catalogVersion: CATALOG_VERSION,
  dataVersion: DATA_VERSION,
  requiredVisibleReadoutBlocks: 4,
  grid: { columns: 2, rows: 2 },
  panels: panels.map((p) => ({
    panelId: p.id,
    requiredVisible: p.readouts.map((r, index) => ({
      key: r.key,
      label: r.label,
      expectedText: r.text,
      gridColumn: (index % 2) + 1,
      gridRow: Math.floor(index / 2) + 1,
    })),
  })),
};
write('first-screen-readout-ranges.json', firstScreenRanges);

const fingerprintSource = JSON.stringify({ panelList, deviceConfig, firstScreenRanges });
const configHash = createHash('sha256').update(fingerprintSource).digest('hex');
write('config-fingerprint.json', {
  configHash,
  catalogVersion: CATALOG_VERSION,
  deviceConfigVersion: DEVICE_CONFIG_VERSION,
  dataVersion: DATA_VERSION,
  baselinePanelCount: BASELINE_PANEL_COUNT,
  scale3PanelCount: SCALE3_PANEL_COUNT,
  materials: [
    'materials/panel-list.json',
    'materials/device-config.json',
    'materials/first-screen-readout-ranges.json',
  ],
});

// 供 Vite 直接打包的确定性数据模块（应用与 worker 共享，不产生运行期请求）。
const generated = [
  '// 本文件由 scripts/build-materials.mjs 自动生成，请勿手改。',
  `export const catalogVersion = ${JSON.stringify(CATALOG_VERSION)};`,
  `export const deviceConfigVersion = ${JSON.stringify(DEVICE_CONFIG_VERSION)};`,
  `export const dataVersion = ${DATA_VERSION};`,
  `export const baselinePanelCount = ${BASELINE_PANEL_COUNT};`,
  `export const scale3PanelCount = ${SCALE3_PANEL_COUNT};`,
  `export const configHash = ${JSON.stringify(configHash)};`,
  `export const panelList = ${JSON.stringify(panelList)} as const;`,
  `export const deviceConfig = ${JSON.stringify(deviceConfig)} as const;`,
  `export const firstScreenRanges = ${JSON.stringify(firstScreenRanges)} as const;`,
  '',
].join('\n');
writeFileSync(join(root, 'src', 'generated', 'materials.ts'), `${generated}\n`);

console.log(`materials written; configHash=${configHash}`);
