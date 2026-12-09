import type { BatchId } from './types';

export function resolveBatch(): BatchId {
  const requested = new URLSearchParams(window.location.search).get('batch');
  return requested === 'scale3' ? 'scale3' : 'original';
}

export function batchLabel(batch: BatchId): string {
  return batch === 'scale3' ? '三倍批（三厂区 ×3）' : '原始批（一期）';
}

// 入口切换链接携带当前批次，保证切换后两页仍对应同一配置批。
export function applyBatchToNav(batch: BatchId): void {
  const suffix = batch === 'scale3' ? '?batch=scale3' : '';
  document.querySelectorAll<HTMLAnchorElement>('[data-nav]').forEach((anchor) => {
    const target = anchor.dataset.nav === 'devices' ? 'devices.html' : 'index.html';
    const base = anchor.getAttribute('href')?.split('?')[0] ?? target;
    const normalized = base.endsWith(target) ? base : target;
    anchor.setAttribute('href', `${normalized}${suffix}`);
  });
}

export async function fetchBatchFile<T>(batch: BatchId, kind: 'rules' | 'devices'): Promise<T> {
  const url = `data/${batch}/${kind}.json`;
  const response = await fetch(url, { headers: { Accept: 'application/json' } });
  if (!response.ok) throw new Error(`配置加载失败：${url} -> ${response.status}`);
  return (await response.json()) as T;
}

export function renderBatchBadge(batch: BatchId): void {
  const badge = document.getElementById('batch-badge');
  const footer = document.getElementById('footer-batch');
  const text = batch === 'scale3' ? '配置批次：三倍批 scale3' : '配置批次：原始批 original';
  if (badge) badge.textContent = text;
  if (footer) footer.textContent = batch;
}

export function renderError(message: string): void {
  const list = document.getElementById('rule-list') ?? document.getElementById('device-list');
  if (!list) return;
  list.innerHTML = '';
  const banner = document.createElement('div');
  banner.className = 'error-banner';
  banner.setAttribute('role', 'alert');
  banner.textContent = message;
  list.append(banner);
}
