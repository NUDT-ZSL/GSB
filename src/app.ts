// 多面板仪器控制台外壳：
// - 单面板挂载（不一次性加载全部面板），进入即申请租约，离开即失效并交还。
// - 读数文本写入固定骨架，取值前后读数块矩形保持一致（CLS 与位移为 0）。
import './style.css';
import './build-id';
import { Telemetry } from './telemetry';
import { WorkerClient, type AcquireResult, type LeasedObject } from './worker-client';
import { loadPanel, panelsForScale, type PanelMeta } from './panel-registry';
import {
  baselinePanelCount,
  catalogVersion,
  configHash,
  deviceConfigVersion,
  dataVersion,
  panelList,
  scale3PanelCount,
} from './generated/materials';

declare global {
  interface Window {
    __AUDIT__?: AuditApi;
  }
}

type Scale = 'baseline' | 'scale3';

type AuditApi = {
  getEvents: () => unknown[];
  getBuild: () => Record<string, unknown>;
  flush: () => unknown[];
  releaseActive: () => Promise<void>;
  enterPanel: (panelId: string) => Promise<void>;
};

type ActiveLease = {
  panelId: string;
  leaseId: string;
  objects: LeasedObject[];
  result: AcquireResult;
};

const params = new URLSearchParams(window.location.search);
const scale: Scale = params.get('scale') === 'scale3' ? 'scale3' : 'baseline';
const scenarioId = params.get('audit') ?? 'interactive';

const telemetry = new Telemetry(scenarioId);
const client = new WorkerClient(telemetry);

const panels = panelsForScale(scale);
const visitCounts = new Map<string, number>();
let active: ActiveLease | null = null;
let activePanelId: string | null = null;
let switching = false;
let booted = false;
let requestCounter = 0;

function buildInfo() {
  return {
    buildId: window.__BUILD_ID__ ?? 'dev',
    configHash,
    gitHead: window.__GIT_HEAD__ ?? 'working',
    catalogVersion,
    deviceConfigVersion,
    dataVersion,
    baselinePanelCount,
    scale3PanelCount,
  };
}

type RectSnapshot = { key?: string; x: number; y: number; width: number; height: number; visible: boolean };

function rectOf(element: Element): Omit<RectSnapshot, 'key'> {
  const rect = element.getBoundingClientRect();
  return {
    x: Math.round(rect.x * 1000) / 1000,
    y: Math.round(rect.y * 1000) / 1000,
    width: Math.round(rect.width * 1000) / 1000,
    height: Math.round(rect.height * 1000) / 1000,
    visible: rect.width > 0 && rect.height > 0 && isVisible(element),
  };
}

function isVisible(element: Element): boolean {
  const node = element as HTMLElement;
  const style = window.getComputedStyle(node);
  if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) return false;
  const rect = node.getBoundingClientRect();
  return rect.bottom >= 0 && rect.right >= 0 && rect.top <= window.innerHeight && rect.left <= window.innerWidth;
}

function renderShell(): void {
  const app = document.querySelector('#app') as HTMLElement;
  app.innerHTML = `
    <header class="topbar">
      <div class="brand">
        <span class="brand-dot"></span>
        <div>
          <h1>展厅仪器控制平台</h1>
          <p class="subline">${catalogVersion} · ${scale === 'baseline' ? '基线 4 面板' : '三倍 12 面板'} · 数据版本 ${dataVersion}</p>
        </div>
      </div>
      <div class="build-meta" data-build-id></div>
    </header>
    <nav class="panel-tabs" aria-label="面板切换"></nav>
    <main class="panel-stage">
      <section class="panel-host" aria-live="polite"></section>
    </main>`;

  const nav = app.querySelector('.panel-tabs') as HTMLElement;
  for (const panel of panels) {
    const tab = document.createElement('button');
    tab.type = 'button';
    tab.className = 'panel-tab';
    tab.dataset.panelId = panel.id;
    tab.textContent = panel.name;
    tab.addEventListener('click', () => void switchPanel(panel.id));
    nav.append(tab);
  }
  const meta = app.querySelector('[data-build-id]') as HTMLElement;
  meta.textContent = `build ${window.__BUILD_ID__ ?? 'dev'}`;
}

function setActiveTab(panelId: string): void {
  document.querySelectorAll<HTMLElement>('.panel-tab').forEach((tab) => {
    tab.classList.toggle('is-active', tab.dataset.panelId === panelId);
    tab.setAttribute('aria-selected', tab.dataset.panelId === panelId ? 'true' : 'false');
  });
}

function readoutMap(host: HTMLElement): Map<string, HTMLElement> {
  const map = new Map<string, HTMLElement>();
  host.querySelectorAll<HTMLElement>('.readout-value').forEach((node) => map.set(node.dataset.key ?? '', node));
  return map;
}

async function switchPanel(
  panelId: string,
  reason: 'panel_leave' | 'session_flush' = 'panel_leave',
  force = false,
): Promise<void> {
  if (switching || (panelId === activePanelId && !force)) return;
  switching = true;
  const previousPanelId = activePanelId;
  const order = visitCounts.get(panelId) ?? 0;
  const roundTrip = order;
  telemetry.record('panel_enter', { panelId, order, roundTrip, previousPanelId });
  visitCounts.set(panelId, order + 1);

  // 先交还上一块面板（失效 -> 转移回 worker -> 销毁），再挂载新面板。
  if (active) {
    const previous = active;
    active = null;
    await client.release(previous.panelId, previous.leaseId, previous.objects, reason);
  }

  const meta: PanelMeta = panels.find((panel) => panel.id === panelId) ?? panels[0];
  const host = document.querySelector('.panel-host') as HTMLElement;
  telemetry.record('panel_render_start', { panelId, order });
  const module = await loadPanel(meta.id);
  module.render(host);

  // 骨架先布局，记录取值前矩形；固定网格保证取值后矩形不变。
  const before: RectSnapshot[] = [...host.querySelectorAll('.readout-block')].map((block) => ({
    key: (block as HTMLElement).dataset.key ?? '',
    ...rectOf(block),
  }));

  requestCounter += 1;
  const result = await client.acquire(panelId, `acquire-${requestCounter}`);
  const values = new Map<string, string>();
  for (const object of result.objects) {
    const text = client.readObject(object);
    if (text !== null) values.set(object.key, text);
  }

  const valueNodes = readoutMap(host);
  const readouts: Record<string, string> = {};
  for (const [key, node] of valueNodes) {
    const text = values.get(key) ?? '';
    node.textContent = text;
    readouts[key] = text;
  }

  const after: RectSnapshot[] = [...host.querySelectorAll('.readout-block')].map((block) => ({
    key: (block as HTMLElement).dataset.key ?? '',
    ...rectOf(block),
  }));
  const rectDeltaPx = maxRectDelta(before, after);

  const latencyMs = telemetry.now() - (findEnterAt(panelId));
  telemetry.record('panel_ready', {
    panelId,
    order,
    latencyMs,
    source: 'worker_object',
    fromCache: !result.cold,
    readouts,
    rectsBefore: before,
    rectsAfter: after,
    rectDeltaPx,
  });

  active = { panelId, leaseId: result.leaseId, objects: result.objects, result };
  activePanelId = panelId;
  setActiveTab(panelId);
  document.title = `${meta.name} · 展厅仪器控制平台`;

  if (!booted) {
    booted = true;
    telemetry.record('boot_ready', { bootAt: telemetry.now(), activePanel: panelId });
  }
  switching = false;
}

const enterTimes = new Map<string, number>();
function findEnterAt(panelId: string): number {
  const events = telemetry.snapshot();
  for (let index = events.length - 1; index >= 0; index -= 1) {
    const event = events[index];
    if (event.type === 'panel_enter' && event.panelId === panelId) return event.at as number;
  }
  return enterTimes.get(panelId) ?? telemetry.now();
}

function maxRectDelta(
  before: RectSnapshot[],
  after: RectSnapshot[],
): number {
  let max = 0;
  const afterByKey = new Map(after.map((rect) => [rect.key, rect]));
  for (const rectBefore of before) {
    const rectAfter = afterByKey.get(rectBefore.key);
    if (!rectAfter) continue;
    for (const dim of ['x', 'y', 'width', 'height'] as const) {
      max = Math.max(max, Math.abs((rectBefore[dim] as number) - (rectAfter[dim] as number)));
    }
  }
  return Math.round(max * 1000) / 1000;
}

async function boot(): Promise<void> {
  telemetry.record('session_boot', {
    scale,
    panelIds: panels.map((panel) => panel.id),
    ...buildInfo(),
  });
  renderShell();
  await client.start();
  await switchPanel(panelList.initialPanelId);
  window.__AUDIT__ = {
    getEvents: () => telemetry.snapshot(),
    getBuild: () => buildInfo(),
    flush: () => telemetry.flush(),
    releaseActive: () => releaseActiveForFlush(),
    enterPanel: (panelId: string) => switchPanel(panelId, 'panel_leave', true),
  };
  window.dispatchEvent(new CustomEvent('app:audit-ready'));
}

async function releaseActiveForFlush(): Promise<void> {
  if (!active) return;
  const current = active;
  active = null;
  await client.release(current.panelId, current.leaseId, current.objects, 'session_flush');
}

window.addEventListener('pagehide', () => {
  if (active) telemetry.record('session_flush', { panelId: active.panelId });
});

void boot();
