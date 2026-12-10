import './styles.css';
import { adjudicateBatch, measurePerFragmentLatency } from './core/admission.js';
import { buildPlacementAudit, countPlacementChanges } from './core/placement.js';
import { expandCorpusForScale } from './core/scale.js';
import { catalogEntries as baseCatalogEntries, baseFragments } from './generated/corpus.js';
import { renderFragmentTree } from './ui/safe-render.js';
import type {
  AdmissionResult,
  BatchAdmissionReport,
  CatalogEntry,
  FragmentRecord,
  IssueCategory,
  PlacementAudit,
} from './core/types.js';

interface ObservationAppApi {
  profile: 'base' | 'scale';
  records: FragmentRecord[];
  report: BatchAdmissionReport;
  catalogEntries: CatalogEntry[];
  placementAudit: PlacementAudit[];
  placementChanges: number;
  latency: ReturnType<typeof measurePerFragmentLatency>;
  getResult: (fragmentId: string) => AdmissionResult | undefined;
}

declare global {
  interface Window {
    __OBS__?: ObservationAppApi;
  }
}

type HtmlElementTag = keyof HTMLElementTagNameMap;

function createElement<K extends HtmlElementTag>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

const profile = new URLSearchParams(window.location.search).get('profile') === 'scale' ? 'scale' : 'base';
const corpus =
  profile === 'scale'
    ? expandCorpusForScale(baseFragments, baseCatalogEntries, 3)
    : { fragments: baseFragments, catalogEntries: baseCatalogEntries };

const report = adjudicateBatch(corpus.fragments, profile);
const recordById = new Map<FragmentRecord['id'], FragmentRecord>(corpus.fragments.map((record) => [record.id, record]));
const resultById = new Map<AdmissionResult['id'], AdmissionResult>(report.results.map((result) => [result.id, result]));
const placementAudit = buildPlacementAudit(corpus.fragments);
const placementChanges = countPlacementChanges(placementAudit);
const latency = measurePerFragmentLatency(corpus.fragments, 7);
const publicCatalogEntries = corpus.catalogEntries.filter((entry) => resultById.get(entry.fragmentId)?.decision === 'public');

const CATEGORY_LABELS: Record<IssueCategory, string> = {
  attribute: '属性上下文',
  element: '元素层级',
  text: '文本位置',
};

function appendSafeFragment(slot: HTMLElement, result: AdmissionResult): void {
  if (!result.safeTree) throw new Error(`Attempted to render rejected fragment ${result.id}`);
  slot.appendChild(renderFragmentTree(result.safeTree, document));
}

function renderCatalog(): void {
  const list = document.querySelector<HTMLUListElement>('#catalog-list');
  const count = document.querySelector<HTMLSpanElement>('#catalog-count');
  if (!list || !count) return;

  for (const entry of publicCatalogEntries) {
    const result = resultById.get(entry.fragmentId);
    if (!result) continue;

    const row = createElement('li', 'catalog-row');
    row.dataset.catalogId = entry.id;
    row.dataset.fragmentId = entry.fragmentId;

    const index = createElement('span', 'row-index', entry.id);
    const slot = createElement('div', 'catalog-fragment-slot');
    slot.dataset.context = 'catalog';
    appendSafeFragment(slot, result);

    const scope = createElement('span', 'scope-tag', '目录语境');
    row.append(index, slot, scope);
    list.appendChild(row);
  }
  count.textContent = `${publicCatalogEntries.length} 条目录`;
}

function chartHeightFor(order: number, bar: number): string {
  const wave = Math.abs(Math.sin((order + 1) * 0.73 + bar * 1.17));
  return `${Math.round(24 + wave * 62)}%`;
}

function renderSchedule(): void {
  const list = document.querySelector<HTMLDivElement>('#schedule-list');
  const count = document.querySelector<HTMLSpanElement>('#schedule-count');
  if (!list || !count) return;

  for (const entry of publicCatalogEntries) {
    const result = resultById.get(entry.fragmentId);
    if (!result) continue;

    const card = createElement('article', 'schedule-card');
    card.dataset.catalogId = entry.id;
    card.dataset.fragmentId = entry.fragmentId;

    const chart = createElement('div', 'chart-container');
    chart.dataset.chartContainer = 'true';
    chart.dataset.context = 'schedule';

    const bars = createElement('div', 'chart-bars');
    bars.setAttribute('aria-hidden', 'true');
    for (let bar = 0; bar < 7; bar += 1) {
      const barElement = createElement('span', 'chart-bar');
      barElement.style.setProperty('--bar-height', chartHeightFor(entry.order, bar));
      bars.appendChild(barElement);
    }

    const annotation = createElement('div', 'chart-annotation-slot');
    annotation.dataset.context = 'schedule-annotation';
    appendSafeFragment(annotation, result);

    const caption = createElement(
      'div',
      'chart-caption',
      `排程槽位 ${entry.id} · ${entry.station} · ${entry.instrumentStatus}`,
    );

    chart.append(bars, annotation, caption);
    card.appendChild(chart);
    list.appendChild(card);
  }
  count.textContent = `${publicCatalogEntries.length} 个排程卡`;
}

function renderExport(): void {
  const sheet = document.querySelector<HTMLDivElement>('#export-sheet');
  const count = document.querySelector<HTMLSpanElement>('#export-count');
  if (!sheet || !count) return;

  const header = createElement('div', 'export-sheet-header');
  const title = createElement('h3', undefined, '下一轮排期导出预览');
  const meta = createElement('span', undefined, `${profile === 'scale' ? '三倍规模' : '基础批次'} · ${publicCatalogEntries.length} 个公开片段`);
  header.append(title, meta);
  sheet.appendChild(header);

  for (const entry of publicCatalogEntries) {
    const result = resultById.get(entry.fragmentId);
    if (!result) continue;

    const row = createElement('article', 'export-row');
    row.dataset.exportId = entry.id;
    row.dataset.fragmentId = entry.fragmentId;

    const head = createElement('div', 'export-row-head');
    const id = createElement('span', undefined, entry.id);
    const station = createElement('span', undefined, entry.station);
    head.append(id, station);

    const slot = createElement('div', 'export-fragment-slot');
    slot.dataset.context = 'export';
    appendSafeFragment(slot, result);

    row.append(head, slot);
    sheet.appendChild(row);
  }
  count.textContent = `${publicCatalogEntries.length} 个导出块`;
}

function renderSummaryAndFilters(): void {
  const summary = document.querySelector<HTMLDivElement>('#verdict-summary');
  const filters = document.querySelector<HTMLDivElement>('#review-filters');
  const profileBadge = document.querySelector<HTMLSpanElement>('#profile-badge');
  const readyBadge = document.querySelector<HTMLSpanElement>('#ready-badge');

  if (profileBadge) {
    profileBadge.textContent =
      `${profile === 'scale' ? '三倍规模' : '基础批次'} · ${report.total} 条片段 / ${corpus.catalogEntries.length} 目录条目`;
  }
  if (readyBadge) {
    readyBadge.dataset.state = 'ready';
    readyBadge.textContent = `准入完成：${report.publicCount} 可公开 · ${report.returnCount} 需退回`;
  }

  if (summary) {
    const chips: Array<[string, string, string]> = [
      ['total', `总数 ${report.total}`, 'chip-total'],
      ['public', `可公开 ${report.publicCount}`, 'chip-public'],
      ['return', `需退回 ${report.returnCount}`, 'chip-return'],
      ['legal', `合法误拒 ${report.legalRejected}`, report.legalRejected === 0 ? 'chip-good' : 'chip-bad'],
      ['attack', `可疑放行 ${report.suspiciousReleased}`, report.suspiciousReleased === 0 ? 'chip-good' : 'chip-bad'],
      ['placement', `位置迁移证据 ${placementChanges}`, 'chip-info'],
    ];
    for (const [, text, className] of chips) {
      summary.appendChild(createElement('span', `summary-chip ${className}`, text));
    }
  }

  if (filters) {
    const filterDefinitions = [
      { id: 'all', label: `全部 ${report.total}` },
      { id: 'public', label: `可公开 ${report.publicCount}` },
      { id: 'return', label: `需退回 ${report.returnCount}` },
    ];
    for (const definition of filterDefinitions) {
      const button = createElement('button', 'filter-button', definition.label) as HTMLButtonElement;
      button.type = 'button';
      button.dataset.filter = definition.id;
      button.setAttribute('aria-pressed', definition.id === 'all' ? 'true' : 'false');
      filters.appendChild(button);
    }
    filters.addEventListener('click', (event) => {
      const button = (event.target as HTMLElement).closest<HTMLButtonElement>('button[data-filter]');
      if (!button) return;
      const filter = button.dataset.filter ?? 'all';
      filters.querySelectorAll<HTMLButtonElement>('button[data-filter]').forEach((item) => {
        item.setAttribute('aria-pressed', item === button ? 'true' : 'false');
      });
      document.querySelectorAll<HTMLElement>('.review-card').forEach((card) => {
        card.hidden = filter !== 'all' && card.dataset.decision !== filter;
      });
    });
  }
}

function renderReview(): void {
  const list = document.querySelector<HTMLDivElement>('#review-list');
  if (!list) return;

  for (const result of report.results) {
    const record = recordById.get(result.id);
    const card = createElement(
      'article',
      `review-card ${result.decision === 'public' ? 'is-public' : 'is-return'}`,
    );
    card.dataset.resultId = result.id;
    card.dataset.decision = result.decision;

    const head = createElement('div', 'review-head');
    const title = createElement('h3', 'review-id', result.id);
    const badge = createElement(
      'span',
      `decision-badge decision-${result.decision}`,
      result.decision === 'public' ? '可公开' : '需退回',
    );
    head.append(title, badge);

    const kindLabel = record?.kind === 'legal-reference' ? '合法对照片段' : '可疑变异片段';
    const meta = createElement(
      'p',
      'review-meta',
      `${kindLabel} · ${record?.station ?? '未标注站点'} · ${result.issues.length} 条定位 · 裁定 ${result.durationMs.toFixed(2)} ms`,
    );
    card.append(head, meta);

    if (result.issues.length > 0) {
      const issueList = createElement('ol', 'issue-list');
      for (const issue of result.issues) {
        const item = createElement('li', `issue-item issue-${issue.category}`);
        const issueHead = createElement('div', 'issue-head');
        const category = createElement('span', `issue-category category-${issue.category}`, CATEGORY_LABELS[issue.category]);
        const code = createElement('span', 'issue-code', issue.code);
        issueHead.append(category, code);
        const message = createElement('p', 'issue-message', issue.message);
        const location = createElement('div', 'issue-location');
        location.appendChild(createElement('span', undefined, `定位：${issue.position.approximate}`));
        const evidence = createElement('code', 'location-token', issue.evidence);
        const hint = createElement('p', 'repair-hint', `修复建议：${issue.repairHint}`);
        item.append(issueHead, message, location, evidence, hint);
        issueList.appendChild(item);
      }
      card.appendChild(issueList);
    } else {
      card.appendChild(
        createElement(
          'p',
          'admission-ok',
          `通过槽位、属性白名单、元素层级与文本保真检查；可见文本 ${result.visibleText.length} 个字符，边界签名 ${result.boundarySignature.length} 个字符。`,
        ),
      );
    }

    const details = createElement('details', 'raw-details');
    const summary = createElement('summary', undefined, '查看替换后原始片段（仅以 textContent 安全转义展示）');
    const raw = createElement('pre', 'raw-source', result.raw);
    details.append(summary, raw);
    card.appendChild(details);
    list.appendChild(card);
  }
}

renderSummaryAndFilters();
renderCatalog();
renderSchedule();
renderExport();
renderReview();

const api: ObservationAppApi = {
  profile,
  records: corpus.fragments,
  report,
  catalogEntries: corpus.catalogEntries,
  placementAudit,
  placementChanges,
  latency,
  getResult: (fragmentId) => resultById.get(fragmentId),
};
window.__OBS__ = api;

document.documentElement.dataset.appReady = 'true';
document.documentElement.dataset.profile = profile;
document.documentElement.dataset.interactiveAt = String(performance.now());
