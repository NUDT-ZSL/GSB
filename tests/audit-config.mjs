// 审计矩阵与浏览器/网络/视口/面板顺序的确定性定义。
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');

export const PROJECT_ROOT = root;
export const BASE_URL = 'http://127.0.0.1:4321';
export const ARTIFACT_DIR = join(root, 'artifacts');

export const CHROMIUM_PATH =
  process.env.CHROMIUM_PATH ??
  '/home/liang/.cache/ms-playwright/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell';

export const NETWORKS = {
  'tablet-weak': {
    id: 'tablet-weak',
    label: '平板弱网 1.5 Mbps / 200 ms RTT',
    // CDP 下行字节/秒；1.5 Mbps。延迟通过 route 兜底 + CDP RTT 共同模拟。
    downloadBytesPerSec: Math.round((1.5 * 1024 * 1024) / 8),
    uploadBytesPerSec: Math.round((0.75 * 1024 * 1024) / 8),
    latencyMs: 200,
  },
  normal: {
    id: 'normal',
    label: '常规网络 40 Mbps / 20 ms RTT',
    downloadBytesPerSec: Math.round((40 * 1024 * 1024) / 8),
    uploadBytesPerSec: Math.round((20 * 1024 * 1024) / 8),
    latencyMs: 20,
  },
};

export const VIEWPORTS = {
  tablet: { id: 'tablet', label: '平板 1024×768 DPR2', width: 1024, height: 768, deviceScaleFactor: 2 },
  large: { id: 'large', label: '大屏 1600×900 DPR1', width: 1600, height: 900, deviceScaleFactor: 1 },
};

export const SCALES = ['baseline', 'scale3'];
export const ORDER_IDS = ['declared', 'reverse', 'interleaved'];

const panelList = JSON.parse(readFileSync(join(root, 'materials', 'panel-list.json'), 'utf8'));
const deviceConfig = JSON.parse(readFileSync(join(root, 'materials', 'device-config.json'), 'utf8'));
export const MATERIALS = { panelList, deviceConfig };

export function panelsForScale(scale) {
  const all = [...panelList.panels].sort((a, b) => a.orderIndex - b.orderIndex);
  return scale === 'baseline' ? all.filter((panel) => panel.baseline) : all;
}

// 与参考实现一致的三类往返顺序（基于当前规模的面板集合）。
export function buildOrder(orderId, scale) {
  const panels = panelsForScale(scale).map((panel) => panel.id);
  const first = panels[0];
  const count = panels.length;
  // 基线三轮（12/13 次），三倍规模两轮（24/25 次），与观测样本量对齐。
  const fullRounds = scale === 'baseline' ? 3 : 2;
  if (orderId === 'declared') {
    return Array.from({ length: fullRounds }, () => panels).flat();
  }
  if (orderId === 'reverse') {
    // 首块固定、其余逆序，结束回到首块，比 declared 多 1 次访问。
    const reversed = [first, ...panels.slice(1).reverse()];
    return [...Array.from({ length: fullRounds }, () => reversed).flat(), first];
  }
  // interleaved：确定性交错，保证频繁往返且每块面板都被重访。
  const sequence = [];
  const rounds = fullRounds;
  for (let round = 0; round < rounds; round += 1) {
    for (let index = 0; index < count; index += 1) {
      const picked = panels[(index * 2 + round) % count];
      sequence.push(picked);
    }
  }
  sequence.unshift(first);
  const target = count * fullRounds + 1;
  while (sequence.length < target) sequence.push(panels[sequence.length % count]);
  if (sequence.length > target) sequence.length = target;
  return sequence;
}

export function scenarioId(scale, networkId, viewportId, orderId) {
  return `${scale}__${networkId}__${viewportId}__${orderId}`;
}

export function expectedTextFor(panelId) {
  const panel = deviceConfig.panels.find((candidate) => candidate.id === panelId);
  return Object.fromEntries(panel.readouts.map((readout) => [readout.key, readout.text]));
}
