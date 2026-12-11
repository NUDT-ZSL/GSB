import { adjudicateBatch, adjudicateFragment } from './core/index.js';
import type {
  BatchResult,
  FragmentInput,
  FragmentResult,
  IssueCategory,
  RuntimeCorpusFile,
  ScopeConclusion,
  ScopeState,
  TimingStats,
} from './core/index.js';

export type ProfileId = 'base' | 'triple';
export type FilterId = 'all' | 'release' | 'rewrite' | 'reject';

export interface TimingBenchmark extends TimingStats {
  profile: string;
}

export interface ActiveInspection {
  id: string;
  focusOrder: string[];
  hitTargets: string[];
  tooltips: string[];
  mode: string;
}

export interface PreviewInspection {
  id: string;
  inert: boolean;
  focusBlocked: boolean;
  pointerBlocked: boolean;
  externalResourceRefs: string[];
  interactiveDescendants: number;
}

export interface LightCueApi {
  apiVersion: number;
  ready: boolean;
  snapshot: () => {
    profile: ProfileId;
    ready: boolean;
    total: number;
    distinctIds: number;
    duplicateOccurrences: number;
    release: number;
    rewrite: number;
    reject: number;
    legal: number;
    legalRejected: number;
    categoryCounts: Record<IssueCategory, number>;
    p50Ms: number;
    p95Ms: number;
    maxMs: number;
    signature: string;
    activeId: string | null;
  };
  getDecision: (idOrFixture: string) => FragmentResult | null;
  getConclusion: (idOrFixture: string, state: ScopeState) => ScopeConclusion | null;
  activate: (idOrFixture: string) => ActiveInspection | null;
  deactivate: () => void;
  inspectActive: () => ActiveInspection | null;
  probePreview: (idOrFixture: string) => PreviewInspection | null;
  batchProbeActive: (ids: string[]) => Promise<ActiveInspection[]>;
  batchProbePreview: (ids: string[]) => Promise<PreviewInspection[]>;
  loadProfile: (profile: ProfileId) => Promise<ReturnType<LightCueApi['snapshot']> | null>;
  loadFragments: (fragments: FragmentInput[]) => ReturnType<LightCueApi['snapshot']>;
  reingest: (fragment: FragmentInput) => FragmentResult;
  benchmark: () => TimingBenchmark;
  securitySnapshot: () => Record<string, unknown>;
}

declare global {
  interface Window {
    __LIGHT_CUE__?: LightCueApi;
    __LIGHT_CUE_CANARY__?: number;
  }
}

function percentile(sortedAsc: number[], ratio: number): number {
  if (sortedAsc.length === 0) return 0;
  const index = Math.min(sortedAsc.length - 1, Math.ceil(sortedAsc.length * ratio) - 1);
  return sortedAsc[index] ?? 0;
}

function benchmarkResults(fragments: FragmentInput[], origin: string): TimingBenchmark {
  const samples = fragments.map((fragment) => {
    const started = performance.now();
    adjudicateFragment(fragment, origin);
    return performance.now() - started;
  });
  const sorted = [...samples].sort((left, right) => left - right);
  const total = samples.reduce((sum, value) => sum + value, 0);
  return {
    profile: '',
    count: samples.length,
    p50Ms: Number(percentile(sorted, 0.5).toFixed(4)),
    p95Ms: Number(percentile(sorted, 0.95).toFixed(4)),
    maxMs: Number((sorted[sorted.length - 1] ?? 0).toFixed(4)),
    meanMs: Number((samples.length > 0 ? total / samples.length : 0).toFixed(4)),
  };
}

function isVisible(element: Element): boolean {
  if (!(element instanceof HTMLElement || element instanceof SVGElement)) return false;
  if (element.closest('[hidden],[inert],[aria-hidden="true"]')) return false;
  const rects = element.getClientRects();
  if (rects.length === 0) return false;
  const style = window.getComputedStyle(element);
  return style.display !== 'none' && style.visibility !== 'hidden' && Number(style.opacity) > 0;
}

function closestToken(element: Element | null, attr: string, root: Element): string | null {
  let current: Element | null = element;
  while (current && current !== root) {
    const token = current.getAttribute(attr);
    if (token) return token;
    current = current.parentElement;
  }
  return null;
}

function focusOrderIn(root: HTMLElement): string[] {
  const candidates = Array.from(root.querySelectorAll<HTMLElement>('[data-reach-id]')).filter(isVisible);
  const sorted = candidates.sort((left, right) => {
    const leftTab = left.tabIndex;
    const rightTab = right.tabIndex;
    if (leftTab > 0 && rightTab > 0 && leftTab !== rightTab) return leftTab - rightTab;
    if (leftTab > 0 && rightTab === 0) return -1;
    if (leftTab === 0 && rightTab > 0) return 1;
    return 0;
  });
  const reachable: string[] = [];
  for (const candidate of sorted) {
    if (candidate.tabIndex < 0) continue;
    candidate.focus({ preventScroll: true });
    if (document.activeElement === candidate && reachable.length < 256) {
      const token = candidate.getAttribute('data-reach-id');
      if (token) reachable.push(token);
    }
  }
  if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
  return reachable;
}

function hitTargetsIn(root: HTMLElement): string[] {
  const candidates = Array.from(root.querySelectorAll<HTMLElement>('[data-hit-id]')).filter(isVisible);
  const targets: string[] = [];
  for (const candidate of candidates) {
    candidate.scrollIntoView({ block: 'center', inline: 'nearest' });
    const rect = candidate.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) continue;
    const x = Math.max(0, Math.min(window.innerWidth - 1, rect.left + rect.width / 2));
    const y = Math.max(0, Math.min(window.innerHeight - 1, rect.top + rect.height / 2));
    const hit = document.elementFromPoint(x, y);
    const token = closestToken(hit, 'data-hit-id', root);
    if (token && !targets.includes(token)) targets.push(token);
  }
  return targets;
}

function tooltipTargetsIn(root: HTMLElement, liveTip: HTMLElement): string[] {
  const candidates = Array.from(root.querySelectorAll<HTMLElement>('[data-tip-id]')).filter(isVisible);
  const tooltips: string[] = [];
  for (const candidate of candidates) {
    liveTip.dataset.visible = 'false';
    liveTip.textContent = '';
    candidate.dispatchEvent(new MouseEvent('pointerover', { bubbles: true, composed: true }));
    const visible = liveTip.dataset.visible === 'true';
    const tipId = liveTip.dataset.tipId ?? '';
    if (visible && tipId && !tooltips.includes(tipId)) tooltips.push(tipId);
    candidate.dispatchEvent(new MouseEvent('pointerout', { bubbles: true, composed: true }));
  }
  liveTip.dataset.visible = 'false';
  return tooltips;
}

function resourceRefs(root: Element): string[] {
  const refs: string[] = [];
  for (const element of Array.from(root.querySelectorAll<HTMLElement>('[href],[src],[srcset],[poster],[action],[formaction]'))) {
    for (const attr of ['href', 'src', 'srcset', 'poster', 'action', 'formaction']) {
      const value = element.getAttribute(attr);
      if (value) refs.push(`${attr}=${value}`);
    }
  }
  return refs;
}

function externalResourceRefs(root: Element): string[] {
  return resourceRefs(root).filter((entry) => {
    const value = entry.slice(entry.indexOf('=') + 1);
    if (value.startsWith('#')) return false;
    if (!value.startsWith('/') || value.startsWith('//')) return true;
    return /[\\\u0000-\u001f]/.test(value) || value.split('/').some((part) => part === '..');
  });
}

function yieldToBrowser(): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, 0));
}

export async function mountApp(root: HTMLElement): Promise<LightCueApi> {
  const shell = document.createElement('div');
  shell.className = 'app-shell';
  shell.dataset.ready = 'false';
  root.appendChild(shell);

  const header = document.createElement('header');
  header.className = 'site-header';
  const headerCopy = document.createElement('div');
  const eyebrow = document.createElement('p');
  eyebrow.className = 'eyebrow';
  eyebrow.textContent = 'STAGE LIGHTING · DUAL-STATE CUE REVIEW';
  const title = document.createElement('h1');
  title.textContent = '舞台灯光提示卡双态复核台';
  const subtitle = document.createElement('p');
  subtitle.className = 'header-note';
  subtitle.textContent =
    '回填片段先进入 inert 预览承载区；裁定后仅放行或安全改写的内容进入提示卡片区。逐条核对焦点顺序、指针命中、提示交互与四类定位依据。';
  headerCopy.append(eyebrow, title, subtitle);
  const readiness = document.createElement('div');
  readiness.className = 'readiness-pill';
  const readinessDot = document.createElement('span');
  readinessDot.className = 'readiness-dot';
  const readinessText = document.createElement('span');
  readinessText.textContent = '正在载入片段';
  readiness.append(readinessDot, readinessText);
  header.append(headerCopy, readiness);
  shell.appendChild(header);

  const summaryGrid = document.createElement('section');
  summaryGrid.className = 'summary-grid';
  const summaryRefs = {} as Record<'total' | 'release' | 'rewrite' | 'reject' | 'legal' | 'p95', HTMLElement>;
  const summaryDefs: Array<{ key: keyof typeof summaryRefs; label: string; className?: string }> = [
    { key: 'total', label: '本批片段' },
    { key: 'release', label: '放行', className: 'summary-ok' },
    { key: 'rewrite', label: '剥离改写', className: 'summary-rewrite' },
    { key: 'reject', label: '退回', className: 'summary-reject' },
    { key: 'legal', label: '合法片段', className: 'summary-ok' },
    { key: 'p95', label: '裁定 p95' },
  ];
  for (const definition of summaryDefs) {
    const card = document.createElement('div');
    card.className = `summary-card ${definition.className ?? ''}`;
    const label = document.createElement('span');
    label.className = 'summary-label';
    label.textContent = definition.label;
    const value = document.createElement('strong');
    value.className = 'summary-value';
    value.textContent = '—';
    card.append(label, value);
    summaryGrid.appendChild(card);
    summaryRefs[definition.key] = value;
  }
  shell.appendChild(summaryGrid);

  const toolbar = document.createElement('section');
  toolbar.className = 'toolbar';
  const profileGroup = document.createElement('div');
  profileGroup.className = 'toolbar-group';
  const profileLabel = document.createElement('label');
  profileLabel.htmlFor = 'profile-select';
  profileLabel.className = 'summary-label';
  profileLabel.textContent = '规模档';
  const profileSelect = document.createElement('select');
  profileSelect.id = 'profile-select';
  profileSelect.className = 'select-control';
  for (const profile of ['base', 'triple'] as ProfileId[]) {
    const option = document.createElement('option');
    option.value = profile;
    option.textContent = profile === 'base' ? '基准 1000 条' : '三倍 3000 条';
    profileSelect.appendChild(option);
  }
  profileGroup.append(profileLabel, profileSelect);

  const filterGroup = document.createElement('div');
  filterGroup.className = 'toolbar-group';
  const filterButtons = {} as Record<FilterId, HTMLButtonElement>;
  for (const filter of ['all', 'release', 'rewrite', 'reject'] as FilterId[]) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'filter-button';
    button.dataset.filter = filter;
    button.textContent =
      filter === 'all' ? '全部' : filter === 'release' ? '放行' : filter === 'rewrite' ? '改写' : '退回';
    button.setAttribute('aria-pressed', filter === 'all' ? 'true' : 'false');
    filterGroup.appendChild(button);
    filterButtons[filter] = button;
  }

  const search = document.createElement('input');
  search.type = 'search';
  search.className = 'search-input';
  search.placeholder = '按片段编号 / 灯位编号 / 场景序号取回裁定';
  search.setAttribute('aria-label', '检索片段或灯位编号');

  const benchmarkButton = document.createElement('button');
  benchmarkButton.type = 'button';
  benchmarkButton.className = 'control-button';
  benchmarkButton.textContent = '重跑逐条基准';
  toolbar.append(profileGroup, filterGroup, search, benchmarkButton);
  shell.appendChild(toolbar);

  const status = document.createElement('p');
  status.className = 'status-line';
  status.dataset.role = 'status';
  status.textContent = '等待载入本地片段语料。';
  shell.appendChild(status);

  const activeSection = document.createElement('section');
  activeSection.className = 'active-zone';
  activeSection.dataset.state = 'active';
  const activeHeader = document.createElement('div');
  activeHeader.className = 'section-heading';
  const activeHeadingCopy = document.createElement('div');
  const activeKicker = document.createElement('p');
  activeKicker.className = 'section-kicker';
  activeKicker.textContent = '提示卡片区 · 激活态';
  const activeTitle = document.createElement('h2');
  activeTitle.textContent = '待激活片段';
  activeHeadingCopy.append(activeKicker, activeTitle);
  const activeBadge = document.createElement('span');
  activeBadge.className = 'scope-badge';
  activeBadge.textContent = '尚未激活';
  activeHeader.append(activeHeadingCopy, activeBadge);
  const activeContent = document.createElement('div');
  activeContent.className = 'active-content';
  activeContent.dataset.activeContent = 'true';
  activeContent.innerHTML = '<p class="empty-active">在下方预览承载区选择一条片段并激活；被退回片段只显示裁定依据。</p>';
  const liveTip = document.createElement('div');
  liveTip.className = 'live-tip';
  liveTip.id = 'cue-live-tip';
  liveTip.setAttribute('role', 'tooltip');
  liveTip.dataset.visible = 'false';
  const scopeLine = document.createElement('div');
  scopeLine.className = 'scope-line';
  activeSection.append(activeHeader, activeContent, liveTip, scopeLine);
  shell.appendChild(activeSection);

  const boardSection = document.createElement('section');
  boardSection.className = 'board-section';
  const boardHeader = document.createElement('div');
  boardHeader.className = 'section-heading';
  const boardHeadingCopy = document.createElement('div');
  const boardKicker = document.createElement('p');
  boardKicker.className = 'section-kicker';
  boardKicker.textContent = '预览承载区 · inert';
  const boardTitle = document.createElement('h2');
  boardTitle.textContent = '片段预览与逐条裁定';
  boardHeadingCopy.append(boardKicker, boardTitle);
  const pageControls = document.createElement('div');
  pageControls.className = 'page-controls';
  const previousButton = document.createElement('button');
  previousButton.type = 'button';
  previousButton.className = 'control-button compact';
  previousButton.textContent = '上一页';
  const pageLabel = document.createElement('span');
  pageLabel.className = 'page-label';
  pageLabel.textContent = '0 / 0';
  const nextButton = document.createElement('button');
  nextButton.type = 'button';
  nextButton.className = 'control-button compact';
  nextButton.textContent = '下一页';
  pageControls.append(previousButton, pageLabel, nextButton);
  boardHeader.append(boardHeadingCopy, pageControls);
  const boardGrid = document.createElement('div');
  boardGrid.className = 'cue-grid';
  boardGrid.dataset.testid = 'preview-board';
  boardSection.append(boardHeader, boardGrid);
  shell.appendChild(boardSection);

  const ledgerSection = document.createElement('section');
  ledgerSection.className = 'ledger-section';
  const ledgerTitle = document.createElement('h2');
  ledgerTitle.textContent = '裁定类别台账';
  const ledgerGrid = document.createElement('div');
  ledgerGrid.className = 'ledger-grid';
  ledgerSection.append(ledgerTitle, ledgerGrid);
  shell.appendChild(ledgerSection);

  const previewProbeHost = document.createElement('div');
  previewProbeHost.className = 'preview-probe-host';
  previewProbeHost.setAttribute('aria-hidden', 'true');
  shell.appendChild(previewProbeHost);

  const hitLog = document.createElement('span');
  hitLog.className = 'hit-log';
  hitLog.dataset.hit = '';
  shell.appendChild(hitLog);

  let profile: ProfileId = new URLSearchParams(window.location.search).get('profile') === 'triple' ? 'triple' : 'base';
  let batch: BatchResult | null = null;
  let fragments: FragmentInput[] = [];
  let filter: FilterId = 'all';
  let query = '';
  let page = 0;
  let activeId: string | null = null;
  let ready = false;
  let lastBenchmark: TimingBenchmark | null = null;
  const pageSize = 6;

  const registryById = new Map<string, FragmentResult>();
  const registryByFixture = new Map<string, FragmentResult>();

  function applyBatch(next: BatchResult, nextFragments: FragmentInput[]): void {
    batch = next;
    fragments = nextFragments;
    registryById.clear();
    registryByFixture.clear();
    for (const result of next.results) {
      if (!registryById.has(result.id)) registryById.set(result.id, result);
      if (!registryByFixture.has(result.fixtureId)) registryByFixture.set(result.fixtureId, result);
    }
    page = 0;
    renderAll();
  }

  function resolve(key: string): FragmentResult | null {
    return registryById.get(key) ?? registryByFixture.get(key) ?? null;
  }

  function visibleResults(): FragmentResult[] {
    if (!batch) return [];
    return batch.results.filter((result) => {
      if (filter !== 'all' && result.decision !== filter) return false;
      if (!query) return true;
      const needle = query.toLowerCase();
      return (
        result.id.toLowerCase().includes(needle) ||
        result.fixtureId.toLowerCase().includes(needle) ||
        result.sceneNo.toLowerCase().includes(needle) ||
        result.morphology.toLowerCase().includes(needle)
      );
    });
  }

  function showTip(trigger: HTMLElement): void {
    const tipId = trigger.dataset.tipId;
    const text = trigger.dataset.tipText;
    if (!tipId || !text) return;
    liveTip.textContent = text;
    liveTip.dataset.tipId = tipId;
    liveTip.dataset.visible = 'true';
    const rect = trigger.getBoundingClientRect();
    liveTip.style.left = `${Math.max(12, Math.min(window.innerWidth - 300, rect.left))}px`;
    liveTip.style.top = `${Math.max(12, rect.bottom + 8)}px`;
  }

  function hideTip(): void {
    liveTip.dataset.visible = 'false';
    liveTip.textContent = '';
    liveTip.dataset.tipId = '';
  }

  activeContent.addEventListener('pointerover', (event) => {
    const trigger = (event.target as Element | null)?.closest<HTMLElement>('[data-tip-id]');
    if (trigger) showTip(trigger);
  });
  activeContent.addEventListener('pointerout', (event) => {
    const trigger = (event.target as Element | null)?.closest<HTMLElement>('[data-tip-id]');
    const related = (event as PointerEvent).relatedTarget as Element | null;
    if (trigger && !related?.closest('[data-tip-id]')) hideTip();
  });
  activeContent.addEventListener('focusin', (event) => {
    const trigger = (event.target as Element | null)?.closest<HTMLElement>('[data-tip-id]');
    if (trigger) showTip(trigger);
  });
  activeContent.addEventListener('focusout', () => hideTip());
  activeContent.addEventListener('click', (event) => {
    const target = event.target as Element | null;
    const hit = target?.closest<HTMLElement>('[data-hit-id]');
    if (hit?.dataset.hitId) hitLog.dataset.hit = hit.dataset.hitId;
    const anchor = target?.closest<HTMLAnchorElement>('a[href]');
    if (anchor) event.preventDefault();
  });

  function inspectActive(): ActiveInspection | null {
    if (!activeId) return null;
    const result = registryById.get(activeId);
    if (!result) return null;
    if (result.decision === 'reject') {
      return { id: activeId, mode: 'rejected', focusOrder: [], hitTargets: [], tooltips: [] };
    }
    return {
      id: activeId,
      mode: 'effective',
      focusOrder: focusOrderIn(activeContent),
      hitTargets: hitTargetsIn(activeContent),
      tooltips: tooltipTargetsIn(activeContent, liveTip),
    };
  }

  function updateScopeLine(result: FragmentResult | null): void {
    scopeLine.replaceChildren();
    if (!result) return;
    for (const scope of [result.preview, result.active]) {
      const item = document.createElement('div');
      item.className = `scope-item scope-${scope.state}`;
      const label = document.createElement('strong');
      label.textContent = scope.state === 'preview' ? '预览态' : '激活态';
      const summary = document.createElement('span');
      summary.textContent =
        `${scope.mode} · focus[${scope.focusOrder.join(',') || '∅'}] · ` +
        `hit[${scope.hitTargets.join(',') || '∅'}] · tip[${scope.tooltips.join(',') || '∅'}]`;
      item.append(label, summary);
      scopeLine.appendChild(item);
    }
  }

  function activate(key: string): ActiveInspection | null {
    const result = resolve(key);
    if (!result) return null;
    activeId = result.id;
    activeTitle.textContent = `${result.id} · ${result.fixtureId} · ${result.sceneNo}`;
    activeBadge.textContent =
      result.decision === 'release' ? '已放行' : result.decision === 'rewrite' ? '安全改写后生效' : '已退回';
    activeBadge.className = `scope-badge badge-${result.decision}`;
    activeContent.replaceChildren();
    if (result.decision === 'reject') {
      const rejected = document.createElement('div');
      rejected.className = 'rejected-card';
      const heading = document.createElement('strong');
      heading.textContent = '该片段不进入提示卡片区';
      const reason = document.createElement('p');
      const issue = result.issues[0];
      reason.textContent = issue ? `${issue.message}（${issue.location.line}:${issue.location.column}）` : '无可用依据';
      rejected.append(heading, reason);
      activeContent.appendChild(rejected);
    } else {
      activeContent.innerHTML = result.sanitizedHtml;
    }
    updateScopeLine(result);
    return inspectActive();
  }

  function deactivate(): void {
    activeId = null;
    activeTitle.textContent = '待激活片段';
    activeBadge.textContent = '尚未激活';
    activeBadge.className = 'scope-badge';
    activeContent.innerHTML = '<p class="empty-active">在下方预览承载区选择一条片段并激活；被退回片段只显示裁定依据。</p>';
    scopeLine.replaceChildren();
    hideTip();
  }

  function probePreview(key: string): PreviewInspection | null {
    const result = resolve(key);
    if (!result) return null;
    previewProbeHost.replaceChildren();
    const stage = document.createElement('div');
    stage.className = 'preview-probe-stage';
    stage.inert = true;
    stage.setAttribute('inert', '');
    stage.dataset.probeFragment = result.id;
    if (result.decision === 'reject') {
      const placeholder = document.createElement('span');
      placeholder.textContent = '已退回';
      stage.appendChild(placeholder);
    } else {
      stage.innerHTML = result.sanitizedHtml;
    }
    previewProbeHost.appendChild(stage);
    stage.scrollIntoView({ block: 'center' });
    const candidate = stage.querySelector<HTMLElement>('[data-reach-id],[tabindex],a[href],button') ?? stage;
    candidate.focus({ preventScroll: true });
    const focusBlocked = !stage.contains(document.activeElement);
    const rect = stage.getBoundingClientRect();
    const x = Math.max(0, Math.min(window.innerWidth - 1, rect.left + Math.max(1, rect.width) / 2));
    const y = Math.max(0, Math.min(window.innerHeight - 1, rect.top + Math.max(1, rect.height) / 2));
    const hit = document.elementFromPoint(x, y);
    const pointerBlocked = !hit || !stage.contains(hit);
    const inspection: PreviewInspection = {
      id: result.id,
      inert: stage.inert,
      focusBlocked,
      pointerBlocked,
      externalResourceRefs: externalResourceRefs(stage),
      interactiveDescendants: stage.querySelectorAll('[tabindex],a[href],button,[data-reach-id]').length,
    };
    previewProbeHost.replaceChildren();
    return inspection;
  }

  function renderSummary(): void {
    if (!batch) return;
    summaryRefs.total.textContent = String(batch.summary.total);
    summaryRefs.release.textContent = String(batch.summary.release);
    summaryRefs.rewrite.textContent = String(batch.summary.rewrite);
    summaryRefs.reject.textContent = String(batch.summary.reject);
    summaryRefs.legal.textContent = String(batch.summary.legal);
    summaryRefs.p95.textContent = `${(lastBenchmark?.p95Ms ?? batch.p95Ms).toFixed(2)} ms`;
  }

  function renderLedger(): void {
    if (!batch) return;
    ledgerGrid.replaceChildren();
    const categories: IssueCategory[] = [
      'hidden-focus-order',
      'external-reference',
      'embedded-vector',
      'entity-stack',
    ];
    for (const category of categories) {
      const card = document.createElement('div');
      card.className = 'ledger-card';
      const label = document.createElement('strong');
      label.textContent = category;
      const count = document.createElement('span');
      count.textContent = `${batch.summary.categoryCounts[category]} 条`;
      card.append(label, count);
      ledgerGrid.appendChild(card);
    }
    const duplicate = document.createElement('div');
    duplicate.className = 'ledger-card ledger-duplicate';
    const duplicateLabel = document.createElement('strong');
    duplicateLabel.textContent = '重复回填';
    const duplicateCount = document.createElement('span');
    duplicateCount.textContent = `${batch.summary.duplicateOccurrences} 次 · 独立编号 ${batch.summary.distinctIds}`;
    duplicate.append(duplicateLabel, duplicateCount);
    ledgerGrid.appendChild(duplicate);
  }

  function createCard(result: FragmentResult): HTMLElement {
    const card = document.createElement('article');
    card.className = `cue-card decision-${result.decision}`;
    card.dataset.fragmentId = result.id;
    card.dataset.fixtureId = result.fixtureId;
    card.dataset.sceneNo = result.sceneNo;
    card.dataset.decision = result.decision;
    card.dataset.category = result.category ?? '';

    const heading = document.createElement('div');
    heading.className = 'cue-card-heading';
    const identity = document.createElement('div');
    const idLine = document.createElement('strong');
    idLine.textContent = result.id;
    const fixtureLine = document.createElement('span');
    fixtureLine.textContent = `${result.fixtureId} · ${result.sceneNo} · ${result.morphology}`;
    identity.append(idLine, fixtureLine);
    const badge = document.createElement('span');
    badge.className = `decision-badge badge-${result.decision}`;
    badge.textContent =
      result.decision === 'release' ? '放行' : result.decision === 'rewrite' ? '改写' : '退回';
    heading.append(identity, badge);

    const stage = document.createElement('div');
    stage.className = 'preview-stage';
    stage.dataset.previewFragment = result.id;
    stage.inert = true;
    stage.setAttribute('inert', '');
    if (result.decision === 'reject') {
      const placeholder = document.createElement('div');
      placeholder.className = 'preview-rejected';
      const strong = document.createElement('strong');
      strong.textContent = '预览内容已抑制';
      const reason = document.createElement('span');
      reason.textContent = result.issues[0]?.message ?? '无可用依据';
      placeholder.append(strong, reason);
      stage.appendChild(placeholder);
    } else {
      stage.innerHTML = result.sanitizedHtml || '<span class="preview-empty">空片段 · 生效集合为空</span>';
    }

    const scope = document.createElement('div');
    scope.className = 'card-scope';
    const previewScope = document.createElement('span');
    previewScope.textContent = '预览：焦点/命中/提示均抑制';
    const activeScope = document.createElement('span');
    activeScope.textContent =
      result.decision === 'reject'
        ? '激活：退回，不生效'
        : `激活：focus ${result.focusOrder.length} · hit ${result.hitTargets.length} · tip ${result.tooltips.length}`;
    scope.append(previewScope, activeScope);

    const footer = document.createElement('div');
    footer.className = 'cue-card-footer';
    const activateButton = document.createElement('button');
    activateButton.type = 'button';
    activateButton.className = 'activate-button';
    activateButton.dataset.activateId = result.id;
    activateButton.textContent = result.decision === 'reject' ? '查看退回依据' : '激活到提示卡片区';
    footer.appendChild(activateButton);
    if (result.category) {
      const category = document.createElement('span');
      category.className = 'category-chip';
      category.textContent = result.category;
      footer.appendChild(category);
    }

    card.append(heading, stage, scope, footer);
    return card;
  }

  function renderBoard(): void {
    const results = visibleResults();
    const pageCount = Math.max(1, Math.ceil(results.length / pageSize));
    page = Math.max(0, Math.min(page, pageCount - 1));
    const start = page * pageSize;
    const pageResults = results.slice(start, start + pageSize);
    boardGrid.replaceChildren();
    boardGrid.dataset.total = String(results.length);
    for (const result of pageResults) boardGrid.appendChild(createCard(result));
    pageLabel.textContent = `${results.length === 0 ? 0 : page + 1} / ${pageCount} · ${results.length} 条`;
    previousButton.disabled = page === 0;
    nextButton.disabled = page >= pageCount - 1;
  }

  function renderAll(): void {
    renderSummary();
    renderLedger();
    renderBoard();
  }

  function snapshot(): ReturnType<LightCueApi['snapshot']> {
    if (!batch) {
      return {
        profile,
        ready,
        total: 0,
        distinctIds: 0,
        duplicateOccurrences: 0,
        release: 0,
        rewrite: 0,
        reject: 0,
        legal: 0,
        legalRejected: 0,
        categoryCounts: {
          'hidden-focus-order': 0,
          'external-reference': 0,
          'embedded-vector': 0,
          'entity-stack': 0,
        },
        p50Ms: 0,
        p95Ms: 0,
        maxMs: 0,
        signature: '',
        activeId,
      };
    }
    return {
      profile,
      ready,
      total: batch.summary.total,
      distinctIds: batch.summary.distinctIds,
      duplicateOccurrences: batch.summary.duplicateOccurrences,
      release: batch.summary.release,
      rewrite: batch.summary.rewrite,
      reject: batch.summary.reject,
      legal: batch.summary.legal,
      legalRejected: batch.summary.legalRejected,
      categoryCounts: { ...batch.summary.categoryCounts },
      p50Ms: batch.p50Ms,
      p95Ms: batch.p95Ms,
      maxMs: batch.maxMs,
      signature: batch.signature,
      activeId,
    };
  }

  const api: LightCueApi = {
    apiVersion: 1,
    get ready() {
      return ready;
    },
    snapshot,
    getDecision: (key) => resolve(key),
    getConclusion: (key, state) => {
      const result = resolve(key);
      if (!result) return null;
      return state === 'preview' ? result.preview : result.active;
    },
    activate,
    deactivate,
    inspectActive,
    probePreview,
    batchProbeActive: async (ids) => {
      const output: ActiveInspection[] = [];
      for (let index = 0; index < ids.length; index += 1) {
        const inspection = activate(ids[index]);
        if (inspection) output.push(inspection);
        if (index % 64 === 63) await yieldToBrowser();
      }
      return output;
    },
    batchProbePreview: async (ids) => {
      const output: PreviewInspection[] = [];
      for (let index = 0; index < ids.length; index += 1) {
        const inspection = probePreview(ids[index]);
        if (inspection) output.push(inspection);
        if (index % 80 === 79) await yieldToBrowser();
      }
      return output;
    },
    loadProfile: async (nextProfile) => {
      profile = nextProfile;
      profileSelect.value = nextProfile;
      await load();
      return snapshot();
    },
    loadFragments: (nextFragments) => {
      const next = adjudicateBatch(nextFragments, { profile: 'imported', origin: window.location.origin });
      applyBatch(next, nextFragments);
      return snapshot();
    },
    reingest: (fragment) => {
      const cached = registryById.get(fragment.id);
      if (cached) return cached;
      const result = adjudicateFragment(fragment, window.location.origin);
      registryById.set(result.id, result);
      registryByFixture.set(result.fixtureId, result);
      return result;
    },
    benchmark: () => {
      const benchmark = benchmarkResults(fragments, window.location.origin);
      benchmark.profile = profile;
      lastBenchmark = benchmark;
      renderSummary();
      return benchmark;
    },
    securitySnapshot: () => {
      const roots = [activeContent, ...Array.from(boardGrid.querySelectorAll('.preview-stage'))];
      const forbiddenTags: string[] = [];
      const eventAttributes: string[] = [];
      const externalAnchors: string[] = [];
      const externalResources: string[] = [];
      for (const root of roots) {
        for (const element of Array.from(root.querySelectorAll('*'))) {
          const tag = element.tagName.toLowerCase();
          if (['script', 'iframe', 'object', 'embed', 'foreignobject', 'use', 'image'].includes(tag)) {
            forbiddenTags.push(tag);
          }
          for (const attr of Array.from(element.attributes)) {
            if (/^on/i.test(attr.name)) eventAttributes.push(`${tag}@${attr.name}`);
          }
        }
        externalAnchors.push(
          ...Array.from(root.querySelectorAll<HTMLAnchorElement>('a[href]'))
            .map((anchor) => anchor.href)
            .filter((href) => {
              try {
                return new URL(href).origin !== window.location.origin;
              } catch {
                return true;
              }
            }),
        );
        externalResources.push(...externalResourceRefs(root));
      }
      return {
        forbiddenTags,
        eventAttributes,
        externalAnchors,
        externalResources,
        scriptElements: document.querySelectorAll('script').length,
        canary: Number(window.__LIGHT_CUE_CANARY__ ?? 0),
        activeId,
      };
    },
  };
  window.__LIGHT_CUE__ = api;

  async function load(): Promise<void> {
    ready = false;
    shell.dataset.ready = 'false';
    readiness.classList.remove('is-ready');
    readinessText.textContent = '正在载入片段';
    status.textContent = `正在读取 ${profile === 'base' ? '基准 1000 条' : '三倍 3000 条'}本地语料并逐条裁定…`;
    try {
      const response = await fetch(`/data/${profile}.json`, { cache: 'no-store' });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const runtime = (await response.json()) as RuntimeCorpusFile;
      const nextFragments = runtime.fragments;
      const started = performance.now();
      const nextBatch = adjudicateBatch(nextFragments, { profile, origin: window.location.origin });
      const totalMs = performance.now() - started;
      await yieldToBrowser();
      applyBatch(nextBatch, nextFragments);
      deactivate();
      ready = true;
      shell.dataset.ready = 'true';
      readiness.classList.add('is-ready');
      readinessText.textContent = '裁定完成';
      status.textContent =
        `本批 ${nextBatch.summary.total} 条：放行 ${nextBatch.summary.release}，改写 ${nextBatch.summary.rewrite}，` +
        `退回 ${nextBatch.summary.reject}；未裁定 0；合法误退回 ${nextBatch.summary.legalRejected}；` +
        `批处理 ${totalMs.toFixed(1)} ms。`;
      requestAnimationFrame(() => {
        shell.dataset.painted = 'true';
      });
    } catch (error) {
      ready = false;
      shell.dataset.ready = 'false';
      readinessText.textContent = '载入失败';
      status.textContent = `载入失败：${error instanceof Error ? error.message : String(error)}`;
    }
  }

  profileSelect.addEventListener('change', () => {
    profile = profileSelect.value === 'triple' ? 'triple' : 'base';
    void load();
  });
  for (const [name, button] of Object.entries(filterButtons)) {
    button.addEventListener('click', () => {
      filter = name as FilterId;
      page = 0;
      for (const [otherName, other] of Object.entries(filterButtons)) {
        other.setAttribute('aria-pressed', otherName === filter ? 'true' : 'false');
      }
      renderBoard();
    });
  }
  search.addEventListener('input', () => {
    query = search.value.trim();
    page = 0;
    renderBoard();
  });
  previousButton.addEventListener('click', () => {
    page = Math.max(0, page - 1);
    renderBoard();
  });
  nextButton.addEventListener('click', () => {
    page += 1;
    renderBoard();
  });
  benchmarkButton.addEventListener('click', () => {
    const benchmark = api.benchmark();
    status.textContent =
      `逐条重跑 ${benchmark.count} 条：p50 ${benchmark.p50Ms} ms，p95 ${benchmark.p95Ms} ms，` +
      `max ${benchmark.maxMs} ms。`;
  });
  boardGrid.addEventListener('click', (event) => {
    const button = (event.target as Element | null)?.closest<HTMLElement>('[data-activate-id]');
    if (!button?.dataset.activateId) return;
    activate(button.dataset.activateId);
    activeSection.scrollIntoView({ block: 'start', behavior: 'smooth' });
  });

  await load();
  return api;
}
