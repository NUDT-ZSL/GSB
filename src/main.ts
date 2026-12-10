import './styles.css';
import { installAcceptanceApi } from './acceptance-api';
import { auditCorpus } from './cnote/audit';
import { corpusNameFromLocation, loadCorpus } from './cnote/store';
import { mountApp } from './ui/app';
import { h } from './ui/dom';
import type { AppState } from './ui/state';

function renderFatal(error: unknown): void {
  const root = document.getElementById('app');
  if (!root) return;
  root.innerHTML = '';
  root.appendChild(h('div', { class: 'error-panel', role: 'alert' }, [
    h('h2', {}, ['语料或构建加载失败']),
    h('p', {}, ['请确认通过本地静态服务访问 dist/，且 corpus JSON 与构建产物同源可用。']),
    h('pre', { class: 'payload' }, [error instanceof Error ? error.stack ?? error.message : String(error)]),
  ]));
}

async function boot(): Promise<void> {
  const root = document.getElementById('app');
  if (root) {
    root.appendChild(h('div', { class: 'boot-loading' }, [
      h('div', { class: 'spinner', 'aria-hidden': 'true' }),
      h('div', {}, ['正在载入注释语料并执行逐片段保真裁定…']),
    ]));
  }
  try {
    const corpusName = corpusNameFromLocation();
    const corpus = await loadCorpus(corpusName);
    const report = auditCorpus(corpus, corpusName, corpus.sha256);
    const state: AppState = { corpus, report };
    window.__CNOTE_APP__ = { state, readyAt: new Date().toISOString() };
    mountApp(state);
    installAcceptanceApi(state);
    window.__APP_READY__ = true;
  } catch (error) {
    renderFatal(error);
    throw error;
  }
}

void boot();
