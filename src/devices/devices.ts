import type { DeviceBatchFile, DeviceRecord, DeviceStatus } from '../shared/types';
import { STATUS_META, STATUS_ORDER, formatReadingValue } from '../shared/format';
import { getConsoleState, instrumentHandler, markReady, nextAnimationFrame } from '../shared/perf';
import { clearNode, el, openModal, showToast } from '../shared/dom';
import {
  applyBatchToNav,
  fetchBatchFile,
  renderBatchBadge,
  renderError,
  resolveBatch,
} from '../shared/shell';

const STATUS_COLORS: Record<DeviceStatus, string> = {
  normal: '#1f9d57',
  watch: '#c07f0a',
  alarm: '#d23b3b',
  offline: '#6b7280',
};

const batch = resolveBatch();
getConsoleState('devices', batch);
applyBatchToNav(batch);
renderBatchBadge(batch);

const listEl = document.getElementById('device-list') as HTMLElement;
const chipsEl = document.getElementById('status-chips') as HTMLElement;
const legendEl = document.getElementById('status-legend') as HTMLElement;
const searchEl = document.getElementById('device-search') as HTMLInputElement;
const metaEl = document.getElementById('device-count-meta') as HTMLElement;

let devices: DeviceRecord[] = [];
let activeStatus: DeviceStatus | 'all' = 'all';
let query = '';
let selectedId: string | null = null;

function renderLegend(): void {
  clearNode(legendEl);
  for (const status of STATUS_ORDER) {
    const meta = STATUS_META[status];
    const swatch = el('span', {
      className: 'legend-swatch',
      attrs: { style: `background:${STATUS_COLORS[status]}` },
      aria: { hidden: 'true' },
    });
    legendEl.append(el('span', { className: 'legend-item' }, swatch, `${meta.label}：${meta.hint}`));
  }
}

function matchesQuery(device: DeviceRecord, keyword: string): boolean {
  if (!keyword) return true;
  const haystack = [
    device.deviceCode, device.deviceName, device.location, device.model,
    device.categoryLabel, STATUS_META[device.status].label,
  ].join(' ').toLowerCase();
  return haystack.includes(keyword);
}

function visibleDevices(): DeviceRecord[] {
  return devices.filter((device) =>
    (activeStatus === 'all' || device.status === activeStatus) && matchesQuery(device, query),
  );
}

function updateChipPressed(): void {
  chipsEl.querySelectorAll<HTMLButtonElement>('.chip').forEach((chip) => {
    chip.setAttribute('aria-pressed', String(chip.dataset.status === activeStatus));
  });
}

function renderChips(): void {
  clearNode(chipsEl);
  const countFor = (status: DeviceStatus) => devices.filter((d) => d.status === status).length;
  const allChip = el('button', {
    className: 'chip',
    text: `全部 ${devices.length}`,
    attrs: { type: 'button' },
    dataset: { status: 'all' },
    aria: { pressed: 'true' },
    on: {
      click: instrumentHandler('device-status-chip', () => {
        activeStatus = 'all';
        updateChipPressed();
        renderList();
      }),
    },
  });
  chipsEl.append(allChip);
  for (const status of STATUS_ORDER) {
    const chip = el('button', {
      className: 'chip',
      text: `${STATUS_META[status].label} ${countFor(status)}`,
      attrs: { type: 'button' },
      dataset: { status },
      aria: { pressed: 'false' },
      on: {
        click: instrumentHandler('device-status-chip', () => {
          activeStatus = status;
          updateChipPressed();
          renderList();
        }),
      },
    });
    chipsEl.append(chip);
  }
}

function statusBadge(device: DeviceRecord): HTMLElement {
  return el('span', {
    className: 'status-badge',
    dataset: { status: device.status, field: 'status' },
    attrs: { title: STATUS_META[device.status].hint },
  }, el('span', { className: 'status-dot', aria: { hidden: 'true' } }), STATUS_META[device.status].label);
}

function openDeviceDetail(device: DeviceRecord): void {
  selectedId = device.id;
  listEl.querySelectorAll<HTMLElement>('.row').forEach((row) => {
    row.setAttribute('aria-selected', String(row.dataset.deviceId === device.id));
  });

  const modal = el('div', { className: 'modal' });
  const head = el('div', { className: 'modal-head' },
    el('div', {},
      el('h2', { className: 'modal-title', text: device.deviceName }),
      el('div', { className: 'modal-code', text: `${device.deviceCode} · ${device.categoryLabel}` }),
    ),
    el('button', {
      className: 'modal-close',
      text: '×',
      attrs: { type: 'button', 'data-modal-close': 'true', 'aria-label': '关闭详情' },
      on: { click: instrumentHandler('device-modal-close', () => close()) },
    }),
  );
  modal.append(head);

  const grid = el('dl', { className: 'detail-grid' });
  grid.append(
    el('dt', { text: '安装位置' }), el('dd', { text: device.location, dataset: { field: 'location' } }),
    el('dt', { text: '型号规格' }), el('dd', { text: device.model, dataset: { field: 'model' } }),
    el('dt', { text: '当前读数' }), el('dd', { text: formatReadingValue(device), dataset: { field: 'reading' } }),
    el('dt', { text: '读数状态' }), el('dd', { text: STATUS_META[device.status].label, dataset: { field: 'status' } }),
    el('dt', { text: '读数时间' }), el('dd', { text: device.checkedAt, dataset: { field: 'checkedAt' } }),
  );
  modal.append(grid);
  modal.append(el('p', { className: 'modal-note', text: device.remark }));

  const actions = el('div', { className: 'modal-actions' },
    el('a', {
      className: 'btn',
      text: device.manualLabel,
      dataset: { field: 'manualLabel' },
      attrs: { href: device.manualUrl, target: '_blank', rel: 'noopener noreferrer' },
    }),
    el('button', {
      className: 'btn secondary',
      text: '关闭',
      attrs: { type: 'button' },
      on: { click: instrumentHandler('device-modal-close', () => close()) },
    }),
  );
  modal.append(actions);

  const close = openModal(modal);
  showToast(`已选择设备 ${device.deviceCode}`);
}

function renderList(): void {
  const items = visibleDevices();
  clearNode(listEl);

  if (items.length === 0) {
    listEl.append(el('div', {
      className: 'empty-state',
      text: `没有匹配“${query}”或所选状态的设备记录，请调整筛选条件。`,
    }));
  } else {
    for (const device of items) {
      const reading = el('span', { className: 'reading', dataset: { field: 'reading' } },
        el('span', { className: 'reading-value', text: String(device.reading.value) }),
        device.reading.unit === ''
          ? null
          : el('span', { className: 'reading-unit', text: device.reading.unit }),
      );
      const manualLink = el('a', {
        className: 'manual-link',
        text: device.manualLabel,
        dataset: { field: 'manualLabel' },
        attrs: { href: device.manualUrl, target: '_blank', rel: 'noopener noreferrer' },
        on: { click: (event) => event.stopPropagation() },
      });
      const timeCell = el('span', { className: 'cell-time-link' },
        el('span', { className: 'cell-time', dataset: { field: 'checkedAt' }, text: device.checkedAt }),
        manualLink,
      );
      const locationModel = el('span', {
        className: 'cell-method',
        dataset: { field: 'locationModel' },
        text: `${device.location} · ${device.model}`,
      });
      const row = el('div', {
        className: 'row device-row',
        attrs: {
          role: 'listitem',
          tabindex: '0',
          'aria-selected': String(selectedId === device.id),
          'aria-label': `${device.deviceCode} ${device.deviceName} ${STATUS_META[device.status].label}`,
        },
        dataset: { deviceId: device.id },
        on: {
          click: instrumentHandler('device-row-click', () => openDeviceDetail(device)),
          keydown: instrumentHandler('device-row-keydown', (event: Event) => {
            const keyEvent = event as KeyboardEvent;
            if (keyEvent.key === 'Enter' || keyEvent.key === ' ') {
              event.preventDefault();
              openDeviceDetail(device);
            }
          }),
        },
      },
        el('span', { className: 'cell-code', dataset: { field: 'deviceCode' }, text: device.deviceCode }),
        el('span', { className: 'cell-name', dataset: { field: 'deviceName' }, text: device.deviceName }),
        el('span', { className: 'cell-reading' }, reading),
        el('span', { className: 'cell-status' }, statusBadge(device)),
        locationModel,
        timeCell,
      );
      listEl.append(row);
    }
  }

  const statusText = activeStatus === 'all' ? '全部状态' : STATUS_META[activeStatus].label;
  metaEl.innerHTML = '';
  metaEl.append(
    document.createTextNode('显示 '),
    el('strong', { text: String(items.length) }),
    document.createTextNode(` / ${devices.length} 台设备（${statusText}${query ? `，搜索“${query}”` : ''}）`),
  );
}

searchEl.addEventListener('input', instrumentHandler<Event>('device-search-input', (event) => {
  query = (event.target as HTMLInputElement).value.trim().toLowerCase();
  renderList();
}));

renderLegend();

async function bootstrap(): Promise<void> {
  try {
    const file = await fetchBatchFile<DeviceBatchFile>(batch, 'devices');
    devices = file.devices;
    renderChips();
    renderList();
    await nextAnimationFrame();
    markReady(devices.length);
  } catch (error) {
    renderError(error instanceof Error ? error.message : '设备配置加载失败');
    throw error;
  }
}

void bootstrap();
