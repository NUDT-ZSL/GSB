import { h } from './dom';
import type { AppState } from './state';

function kv(rows: Array<[string, string]>): HTMLElement {
  return h('dl', { class: 'kv' }, rows.flatMap(([key, value]) => [h('dt', {}, [key]), h('dd', {}, [value])]));
}

export function mountAboutView(root: HTMLElement, state: AppState): () => void {
  const meta = __BUILD_META__;

  root.appendChild(h('div', { class: 'page-head' }, [
    h('h1', { class: 'page-title' }, ['交付对应关系与产物线索核对']),
    h('p', { class: 'page-desc' }, [
      '本页证明浏览器实际访问的托管产物、本批语料与当前工程构建三者归属于同一份发布内容；所有验收观测由 scripts/acceptance.mjs 在同一构建上执行。',
    ]),
  ]));

  const grid = h('div', { class: 'about-grid' });
  root.appendChild(grid);

  grid.appendChild(h('section', { class: 'info-card' }, [
    h('h3', {}, ['同一构建标识']),
    kv([
      ['buildId', meta.buildId],
      ['gitCommit', meta.gitCommit],
      ['builtAt', meta.builtAt],
      ['generator', meta.generator],
      ['页面地址', window.location.href.split('#')[0]],
      ['托管方式', 'scripts/static-server.mjs 静态托管 dist/（无后端、无外部资源）'],
    ]),
  ]));

  grid.appendChild(h('section', { class: 'info-card' }, [
    h('h3', {}, ['同一批语料指纹']),
    kv([
      ['浏览器加载', state.corpus.sourceName],
      ['请求 URL', state.corpus.sourceUrl],
      ['浏览器 SHA-256', state.corpus.sha256],
      ['构建时记录', meta.corpus[state.corpus.sourceName] ?? '（未记录）'],
      ['片段 / 编辑', `${state.corpus.fragments.length} / ${state.corpus.edits.length}`],
      ['裁定合计', `${state.report.publishCount} 可发布 + ${state.report.returnCount} 需退回 = ${state.report.total}`],
    ]),
    h('p', { class: 'check-detail', style: 'margin-top:10px' }, [
      '验收脚本会另行比对 corpus 源文件、dist 副本与 HTTP 响应体三者的 SHA-256，全部一致才通过。',
    ]),
  ]));

  const clueCard = h('section', { class: 'info-card', dataset: { testid: 'about-clues' } }, [
    h('h3', {}, ['产物线索检查清单（HTTP 实测报告）']),
    h('p', { class: 'check-detail', dataset: { testid: 'clue-summary' } }, ['运行 npm run verify 后由 scripts/clue-check.mjs 经本地静态服务逐条核对并写入 clue-report.json。']),
    h('div', { dataset: { testid: 'clue-list' } }, []),
  ]);
  grid.appendChild(clueCard);

  const reportCard = h('section', { class: 'info-card' }, [
    h('h3', {}, ['最近一次验收报告']),
    h('div', { dataset: { testid: 'about-report' } }, [h('p', { class: 'check-detail' }, ['未发现 dist/acceptance-report.json；运行 npm run verify 后刷新本页。'])]),
  ]);
  grid.appendChild(reportCard);

  grid.appendChild(h('section', { class: 'info-card' }, [
    h('h3', {}, ['复现与验收命令']),
    h('pre', { class: 'payload', style: 'max-height:none' }, [
      [
        'npm install',
        'npm run gen:corpus     # 确定性生成 500 / 1500 条语料',
        'npm run build          # tsc 无关的 Vite 生产构建（无 sourcemap）',
        'npm run verify         # 生成语料 + 构建 + Playwright 真实 Chromium 验收',
        'npm run serve          # 仅托管 dist（默认 127.0.0.1:8123）',
        'npm run clues          # 仅对静态产物执行线索清单 HTTP 核对',
      ].join('\n'),
    ]),
    h('p', { class: 'check-detail', style: 'margin-top:8px' }, [
      '验收报告写入 artifacts/acceptance-report.json 与 artifacts/acceptance-summary.md，逐片段裁定写入 artifacts/verdicts.json，截图在 artifacts/screenshots/。',
    ]),
  ]));

  void fetch('clue-report.json', { cache: 'no-store' })
    .then((response) => (response.ok ? response.json() : null))
    .then((report: { obtainableCount?: number; checklistSize?: number; items?: Array<{ id: string; title: string; obtainable: boolean; probes?: unknown[] }> } | null) => {
      const summary = clueCard.querySelector<HTMLElement>('[data-testid="clue-summary"]');
      const list = clueCard.querySelector<HTMLElement>('[data-testid="clue-list"]');
      if (!report || !summary || !list) return;
      summary.textContent = `可取得线索条目数：${report.obtainableCount ?? '?'}（清单 ${report.checklistSize ?? report.items?.length ?? 0} 项，经静态服务真实响应核对）`;
      summary.className = `check-detail ${report.obtainableCount === 0 ? 'pass-text' : 'fail-text'}`;
      list.innerHTML = '';
      for (const item of report.items ?? []) {
        list.appendChild(h('div', { class: 'checklist-line' }, [
          h('span', { class: item.obtainable ? 'dot-bad' : 'dot-ok' }, [item.obtainable ? '●' : '✓']),
          h('span', {}, [`${item.id} · ${item.title}`]),
        ]));
      }
    })
    .catch(() => undefined);

  void fetch('acceptance-report.json', { cache: 'no-store' })
    .then((response) => (response.ok ? response.json() : null))
    .then((report: { overallPass?: boolean; gates?: Record<string, { pass: boolean; summary?: string }> } | null) => {
      const slot = reportCard.querySelector<HTMLElement>('[data-testid="about-report"]');
      if (!slot || !report) return;
      slot.innerHTML = '';
      slot.appendChild(h('p', { class: report.overallPass ? 'pass-text' : 'fail-text', style: 'font-weight:700' }, [
        report.overallPass ? '✓ 同一构建/语料/会话全部闸门通过' : '✗ 存在未通过闸门，见 artifacts/acceptance-report.json',
      ]));
      const lines = Object.entries(report.gates ?? {}).map(([id, gate]) =>
        h('div', { class: 'checklist-line' }, [
          h('span', { class: gate.pass ? 'dot-ok' : 'dot-bad' }, [gate.pass ? '✓' : '●']),
          h('span', {}, [`${id}：${gate.summary ?? (gate.pass ? '通过' : '未通过')}`]),
        ]));
      slot.appendChild(h('div', {}, lines));
    })
    .catch(() => undefined);

  return () => undefined;
}
