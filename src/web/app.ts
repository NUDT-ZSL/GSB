import { buildStepPlan } from '../core/plan.js';
import type { ArtifactEnvelope } from '../core/artifact-format.js';
import type {
  ActiveResourceSnapshot,
  BrowserAudit,
  GenerationConclusionByType,
  ReleaseDescriptor,
  ResourceMapping,
  StepPlan,
  StepPlanRequest,
} from '../core/types.js';

interface FontAuditStore {
  ready: boolean;
  bootId: string;
  initial?: BrowserAudit;
  lastStep?: BrowserAudit;
  history: BrowserAudit[];
}

declare global {
  interface Window {
    __BOOT_ID__?: string;
    __FONT_DEMO_READY__?: boolean;
    __FONT_RELEASE_AUDIT__?: FontAuditStore;
    __FONT_RELEASE_CLIENT__?: FontDemoController;
  }
}

interface LoadedArtifact {
  request: StepPlanRequest;
  buffer: ArrayBuffer;
  digestOk: boolean;
  envelope?: ArtifactEnvelope;
  fetchMs: number;
}

const KIND_LABELS: Record<string, string> = {
  'glyph-volume': '字形卷',
  'weight-file': '字重文件',
  'coverage-list': '码点覆盖清单',
  'demo-page': '演示页',
  other: '其他资源',
};

const KIND_ORDER = ['glyph-volume', 'weight-file', 'coverage-list', 'demo-page', 'other'];

const bootId = globalThis.crypto?.randomUUID?.() ?? `boot-${Date.now()}-${Math.random().toString(36).slice(2)}`;
window.__BOOT_ID__ = bootId;
const auditStore: FontAuditStore = { ready: false, bootId, history: [] };
window.__FONT_RELEASE_AUDIT__ = auditStore;
window.__FONT_DEMO_READY__ = false;

function $(id: string): HTMLElement {
  const element = document.getElementById(id);
  if (!element) throw new Error(`缺少页面元素 #${id}`);
  return element;
}

function createElement<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MiB`;
}

function roundMs(value: number): number {
  return Math.round(value * 1000) / 1000;
}

async function fetchJson<T>(url: string): Promise<T> {
  const response = await fetch(url, { cache: 'no-store' });
  if (!response.ok) throw new Error(`${url} 返回 HTTP ${response.status}`);
  return (await response.json()) as T;
}

async function sha256Hex(buffer: ArrayBuffer): Promise<string> {
  const digest = await globalThis.crypto.subtle.digest('SHA-256', buffer);
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('');
}

function decodeEnvelope(buffer: ArrayBuffer): ArtifactEnvelope | undefined {
  try {
    const parsed = JSON.parse(new TextDecoder().decode(buffer)) as Partial<ArtifactEnvelope>;
    if (parsed.format === 'gsb-font-release-artifact' && parsed.schemaVersion === 1) return parsed as ArtifactEnvelope;
  } catch {
    return undefined;
  }
  return undefined;
}

async function mapLimit<T, R>(items: T[], limit: number, worker: (item: T, index: number) => Promise<R>): Promise<R[]> {
  const results = new Array<R>(items.length);
  let nextIndex = 0;
  const runners = Array.from({ length: Math.min(limit, items.length) }, async () => {
    while (true) {
      const index = nextIndex;
      nextIndex += 1;
      if (index >= items.length) break;
      results[index] = await worker(items[index], index);
    }
  });
  await Promise.all(runners);
  return results;
}

function kindLabel(kind: string): string {
  return KIND_LABELS[kind] ?? kind;
}

export class FontDemoController {
  readonly release: ReleaseDescriptor;
  readonly mappings: ResourceMapping[];
  private readonly mappingsById = new Map<string, ResourceMapping>();
  private currentGenerationIndex: number;
  private readonly active = new Map<string, ActiveResourceSnapshot>();
  private readonly envelopes = new Map<string, ArtifactEnvelope>();

  private constructor(release: ReleaseDescriptor, mappings: ResourceMapping[], initialGenerationIndex: number) {
    this.release = release;
    this.mappings = mappings;
    this.currentGenerationIndex = initialGenerationIndex;
    for (const mapping of mappings) this.mappingsById.set(mapping.resourceId, mapping);
  }

  static async create(releaseKey: string, initialGenerationIndex: number): Promise<FontDemoController> {
    const [release, mappingBundle] = await Promise.all([
      fetchJson<ReleaseDescriptor>(`/releases/${encodeURIComponent(releaseKey)}/release.json`),
      fetchJson<{ mappings: ResourceMapping[] }>(`/releases/${encodeURIComponent(releaseKey)}/mapping.json`),
    ]);
    return new FontDemoController(release, mappingBundle.mappings, initialGenerationIndex);
  }

  get currentGeneration(): number {
    return this.currentGenerationIndex;
  }

  get activeSnapshots(): ActiveResourceSnapshot[] {
    return [...this.active.values()];
  }

  async runTransition(targetGenerationIndex: number, phase: BrowserAudit['phase'], fromGenerationIndex?: number): Promise<BrowserAudit> {
    const startedAt = performance.now();
    const auditStartedAt = new Date().toISOString();
    const fromIndex = fromGenerationIndex ?? this.currentGenerationIndex;
    const plan: StepPlan = buildStepPlan({
      manifestId: this.release.manifestId,
      manifestFingerprint: this.release.manifestFingerprint,
      releaseKey: this.release.releaseKey,
      mappings: this.mappings,
      targetGenerationIndex,
      fromGenerationIndex: fromIndex,
    });

    setStatus('loading', phase === 'initial' ? '正在载入初始整代资源…' : `正在预载第 ${targetGenerationIndex} 代目标产物…`);
    $('step-progress').textContent = `计划载入 ${plan.requests.length} 个资源，预计 ${formatBytes(plan.totalBytes)}；跨代重写 ${plan.rewrites.length} 条`;
    $('byte-meter').textContent = `计划字节 ${formatBytes(plan.totalBytes)}`;

    const requestRecords: BrowserAudit['requests'] = [];
    const errors: string[] = [];
    const loaded = new Map<string, LoadedArtifact>();

    await mapLimit(plan.requests, 8, async (request) => {
      const fetchStarted = performance.now();
      try {
        const response = await fetch(request.url, { cache: 'no-store' });
        if (!response.ok) throw new Error(`HTTP ${response.status} ${request.url}`);
        const buffer = await response.arrayBuffer();
        const digest = await sha256Hex(buffer);
        const durationMs = roundMs(performance.now() - fetchStarted);
        requestRecords.push({
          resourceId: request.resourceId,
          url: request.url,
          generationIndex: request.generationIndex,
          bytes: buffer.byteLength,
          durationMs,
          phase,
        });
        if (digest !== request.digest) {
          errors.push(`${request.resourceId} 摘要校验失败: expected ${request.digest.slice(0, 16)}, actual ${digest.slice(0, 16)}`);
        }
        loaded.set(request.resourceId, {
          request,
          buffer,
          digestOk: digest === request.digest,
          envelope: decodeEnvelope(buffer),
          fetchMs: durationMs,
        });
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        errors.push(message);
        requestRecords.push({
          url: request.url,
          generationIndex: request.generationIndex,
          bytes: 0,
          durationMs: roundMs(performance.now() - fetchStarted),
          phase,
        });
      }
    });
    requestRecords.sort((a, b) => (a.resourceId ?? a.url).localeCompare(b.resourceId ?? b.url));

    this.active.clear();
    this.envelopes.clear();
    const mismatches: BrowserAudit['mismatches'] = [];
    for (const request of plan.requests) {
      const item = loaded.get(request.resourceId);
      if (!item?.digestOk) {
        mismatches.push({ resourceId: request.resourceId, field: 'artifact-bytes-or-digest', expected: request.digest, actual: item?.digestOk ? 'unknown' : 'missing-or-invalid' });
        continue;
      }
      this.active.set(request.resourceId, {
        resourceId: request.resourceId,
        artifactName: this.mappingsById.get(request.resourceId)?.artifactName ?? request.url.split('/').pop() ?? request.resourceId,
        url: request.url,
        generationIndex: request.generationIndex,
        generationId: `gen-${String(request.generationIndex).padStart(2, '0')}`,
        kind: request.kind,
        digest: request.digest,
        bytes: request.bytes,
        status: 'mapped',
      });
      if (item.envelope) this.envelopes.set(request.resourceId, item.envelope);
    }

    this.renderView(plan, loaded);
    this.currentGenerationIndex = targetGenerationIndex;
    document.documentElement.dataset.activeGeneration = String(targetGenerationIndex);

    await new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
    const domAudit = this.collectDomAudit(targetGenerationIndex);

    for (const snapshot of this.active.values()) {
      const mapping = this.mappingsById.get(snapshot.resourceId);
      if (!mapping) {
        mismatches.push({ resourceId: snapshot.resourceId, field: 'mapping', expected: 'mapping entry', actual: 'missing' });
        continue;
      }
      if (mapping.generation.index !== snapshot.generationIndex) {
        mismatches.push({ resourceId: snapshot.resourceId, field: 'generationIndex', expected: mapping.generation.index, actual: snapshot.generationIndex });
      }
      if (mapping.url !== snapshot.url) {
        mismatches.push({ resourceId: snapshot.resourceId, field: 'url', expected: mapping.url, actual: snapshot.url });
      }
      if (mapping.digest !== snapshot.digest) {
        mismatches.push({ resourceId: snapshot.resourceId, field: 'digest', expected: mapping.digest, actual: snapshot.digest });
      }
      if (mapping.artifactName !== snapshot.artifactName) {
        mismatches.push({ resourceId: snapshot.resourceId, field: 'artifactName', expected: mapping.artifactName, actual: snapshot.artifactName });
      }
    }

    const mixedGenerationEntries = this.activeSnapshots
      .filter((snapshot) => snapshot.generationIndex !== targetGenerationIndex)
      .map((snapshot) => ({
        resourceId: snapshot.resourceId,
        generationIndex: snapshot.generationIndex,
        expectedGenerationIndex: targetGenerationIndex,
      }));

    const generationsByType = this.collectGenerationsByType();
    const loadedBytes = requestRecords.reduce((sum, record) => sum + record.bytes, 0);
    const audit: BrowserAudit = {
      schemaVersion: 1,
      ok: errors.length === 0
        && mismatches.length === 0
        && mixedGenerationEntries.length === 0
        && domAudit.staleReferences.length === 0
        && domAudit.hiddenActiveCards.length === 0
        && this.active.size === plan.requests.length,
      phase,
      bootId,
      manifestId: this.release.manifestId,
      manifestFingerprint: this.release.manifestFingerprint,
      releaseKey: this.release.releaseKey,
      fromGenerationIndex: fromIndex,
      targetGenerationIndex,
      startedAt: auditStartedAt,
      settledAt: new Date().toISOString(),
      durationMs: roundMs(performance.now() - startedAt),
      activeResources: this.activeSnapshots,
      activeCount: this.active.size,
      generationsByType,
      mixedGenerationEntries,
      staleReferences: domAudit.staleReferences,
      mismatches,
      hiddenActiveCards: domAudit.hiddenActiveCards,
      failedRequests: errors.map((message) => ({ url: message })),
      requests: requestRecords,
      loadedBytes,
      rewriteCount: plan.rewrites.length,
      pendingResourceIds: plan.pending.map((mapping) => mapping.resourceId),
      errors,
    };

    this.renderAudit(audit);
    this.renderVerdict(audit, plan);
    window.dispatchEvent(new CustomEvent('font-release:settled', { detail: audit }));
    return audit;
  }

  private collectGenerationsByType(): GenerationConclusionByType {
    const result: GenerationConclusionByType = {};
    for (const kind of KIND_ORDER) {
      const entries = this.activeSnapshots.filter((snapshot) => snapshot.kind === kind);
      if (entries.length === 0) continue;
      const generationIndex = entries[0]?.generationIndex ?? null;
      result[kind] = {
        generationIndex,
        generationId: entries[0]?.generationId ?? null,
        resourceCount: entries.length,
        mappedCount: entries.length,
        pendingCount: 0,
      };
    }
    return result;
  }

  private collectDomAudit(targetGenerationIndex: number): {
    hiddenActiveCards: string[];
    staleReferences: BrowserAudit['staleReferences'];
  } {
    const hiddenActiveCards: string[] = [];
    const staleReferences: BrowserAudit['staleReferences'] = [];
    document.querySelectorAll<HTMLElement>('[data-active-resource-id]').forEach((card) => {
      const resourceId = card.dataset.activeResourceId ?? '';
      const generationIndex = Number(card.dataset.generationIndex);
      const url = card.dataset.url ?? '';
      if (generationIndex !== targetGenerationIndex) {
        staleReferences.push({ resourceId, url, generationIndex, expectedGenerationIndex: targetGenerationIndex });
      }
      const visible = typeof card.checkVisibility === 'function'
        ? card.checkVisibility()
        : card.offsetParent !== null;
      if (!visible) hiddenActiveCards.push(resourceId);
    });
    return { hiddenActiveCards, staleReferences };
  }

  private renderView(plan: StepPlan, loaded: Map<string, LoadedArtifact>): void {
    this.renderSummary(plan);
    this.renderConclusionCards(plan);
    for (const kind of KIND_ORDER) {
      const gridId = `grid-${kind}`;
      const grid = document.getElementById(gridId);
      const count = document.getElementById(`count-${kind}`);
      if (!grid || !count) continue;
      const requests = plan.requests.filter((request) => request.kind === kind);
      count.textContent = String(requests.length);
      const fragment = document.createDocumentFragment();
      for (const request of requests) {
        const mapping = this.mappingsById.get(request.resourceId);
        const item = loaded.get(request.resourceId);
        fragment.appendChild(this.createResourceCard(request, mapping, item?.envelope));
      }
      grid.replaceChildren(fragment);
      if (requests.length === 0) {
        grid.replaceChildren(createElement('div', 'empty-note', '目标代没有该类型的在用资源'));
      }
    }
    this.renderTraces(plan);
  }

  private renderSummary(plan: StepPlan): void {
    for (const kind of KIND_ORDER) {
      const badge = document.getElementById(`gen-${kind}`);
      const text = document.getElementById(`summary-${kind}-text`);
      const conclusion = plan.conclusions[kind];
      if (badge) badge.textContent = conclusion ? `G${conclusion.generationIndex}` : '—';
      if (text) {
        text.textContent = conclusion
          ? `第 ${conclusion.generationIndex} 代在用 ${conclusion.resourceCount} 个资源；映射已确认 ${conclusion.mappedCount} 个，待裁定 ${conclusion.pendingCount} 个。`
          : '目标代无此类型资源';
      }
    }
  }

  private renderConclusionCards(plan: StepPlan): void {
    const container = $('type-conclusions');
    const fragment = document.createDocumentFragment();
    for (const kind of KIND_ORDER) {
      const conclusion = plan.conclusions[kind];
      if (!conclusion) continue;
      const card = createElement('article', 'conclusion-card');
      card.appendChild(createElement('div', 'kind', kindLabel(kind)));
      card.appendChild(createElement('div', 'generation', `第 ${conclusion.generationIndex} 代`));
      card.appendChild(createElement('div', 'detail', `在用 ${conclusion.resourceCount} · 已映射 ${conclusion.mappedCount} · 待裁定 ${conclusion.pendingCount}`));
      fragment.appendChild(card);
    }
    container.replaceChildren(fragment);

    const scope = $('delivery-verdict');
    scope.className = 'verdict verdict-pending';
    scope.textContent = '整代收敛完成，正在采集浏览器审计…';
  }

  private createResourceCard(request: StepPlanRequest, mapping: ResourceMapping | undefined, envelope?: ArtifactEnvelope): HTMLElement {
    const card = createElement('article', 'resource-card');
    card.dataset.activeResourceId = request.resourceId;
    card.dataset.generationIndex = String(request.generationIndex);
    card.dataset.url = request.url;

    const top = createElement('div', 'card-top');
    top.appendChild(createElement('span', 'resource-id', request.resourceId));
    top.appendChild(createElement('span', 'card-gen', `G${request.generationIndex}`));
    card.appendChild(top);
    card.appendChild(createElement('h3', undefined, mapping?.title ?? request.resourceId));

    const meta = createElement('div', 'card-meta');
    meta.appendChild(createElement('span', 'meta-chip', `SHA256 ${request.digest.slice(0, 12)}`));
    meta.appendChild(createElement('span', 'meta-chip', formatBytes(request.bytes)));
    meta.appendChild(createElement('span', 'meta-chip', mapping?.artifactName ?? request.url.split('/').pop() ?? ''));
    card.appendChild(meta);

    if (envelope?.kind === 'glyph-volume') {
      const chips = createElement('div', 'glyph-chips');
      for (const glyph of envelope.glyphs.slice(0, 24)) {
        const chip = createElement('span', 'glyph-chip', glyph.char);
        chip.title = glyph.label ?? `U+${glyph.codepoint.toString(16).toUpperCase()}`;
        chips.appendChild(chip);
      }
      card.appendChild(chips);
      card.appendChild(createElement('p', 'trace-reason', `字形卷含 ${envelope.codepoints.length} 个码点与 ${envelope.glyphs.length} 个字形记录`));
    } else if (envelope?.kind === 'weight-file') {
      const sample = createElement('p', 'weight-sample', envelope.sampleText ?? mapping?.title ?? '字重样例');
      sample.style.fontWeight = String(envelope.weight ?? mapping?.weight ?? 400);
      card.appendChild(sample);
      const track = createElement('div', 'weight-track');
      const fill = createElement('div', 'weight-fill');
      const weight = envelope.weight ?? mapping?.weight ?? 400;
      fill.style.width = `${Math.min(100, Math.max(12, ((weight - 100) / 800) * 100))}%`;
      track.appendChild(fill);
      card.appendChild(track);
      card.appendChild(createElement('p', 'trace-reason', `CSS font-weight: ${weight}`));
    } else if (envelope?.kind === 'coverage-list') {
      const ranges = createElement('div', 'range-list');
      for (const range of envelope.ranges.slice(0, 4)) {
        const row = createElement('div', 'range-row');
        row.appendChild(createElement('span', undefined, range.block ?? '码点区间'));
        row.appendChild(createElement('span', undefined, `U+${range.start.toString(16).toUpperCase().padStart(4, '0')}–U+${range.end.toString(16).toUpperCase().padStart(4, '0')} · ${range.count ?? range.end - range.start + 1}`));
        ranges.appendChild(row);
      }
      card.appendChild(ranges);
      const chips = createElement('div', 'coverage-chips');
      for (const codepoint of envelope.codepoints.slice(0, 24)) {
        chips.appendChild(createElement('span', 'coverage-chip', `U+${codepoint.toString(16).toUpperCase().padStart(4, '0')}`));
      }
      card.appendChild(chips);
      card.appendChild(createElement('p', 'trace-reason', `覆盖 ${envelope.codepoints.length} 个抽样码点、${envelope.ranges.length} 个区间`));
    } else {
      card.appendChild(createElement('p', 'trace-reason', '已完成 SHA-256 校验的本地发布产物'));
      const link = createElement('a', 'meta-chip', '打开产物');
      link.href = request.url;
      link.target = '_blank';
      link.rel = 'noreferrer';
      card.appendChild(link);
    }

    if (mapping?.conflictClassification) {
      const label = mapping.conflictClassification === 'digest-collision' ? '摘要碰撞' : '跨代依赖';
      const tag = createElement('span', 'conflict-tag', `${label} · ${mapping.conflictStatus === 'resolved' ? '已由编排解析' : '需复核'}`);
      card.appendChild(tag);
    }
    return card;
  }

  private renderTraces(plan: StepPlan): void {
    const container = $('trace-list');
    container.style.maxHeight = '480px';
    container.style.overflow = 'auto';
    const fragment = document.createDocumentFragment();

    for (const trace of plan.rewrites) {
      const item = createElement('div', 'trace-item cross');
      item.appendChild(createElement('div', 'trace-path', `${trace.dependencyId} @G${trace.requestedGenerationIndex ?? '?'} → ${trace.resolvedResourceId} @G${trace.resolvedGenerationIndex ?? '?'}`));
      item.appendChild(createElement('div', 'trace-reason', trace.reason));
      fragment.appendChild(item);
    }

    for (const pending of plan.pending) {
      const item = createElement('div', 'trace-item pending');
      item.appendChild(createElement('div', 'trace-path', `待裁定 ${pending.resourceId} · ${kindLabel(pending.kind)} · 候选 G${pending.generation.index}`));
      item.appendChild(createElement('div', 'trace-reason', pending.conflictReasons.join('；') || '依赖信息不完整，未加入在用集合'));
      fragment.appendChild(item);
    }

    if (fragment.childNodes.length === 0) {
      fragment.appendChild(createElement('div', 'empty-note', '目标代没有跨代重写或待裁定依赖。'));
    }
    container.replaceChildren(fragment);
  }

  private renderAudit(audit: BrowserAudit): void {
    $('audit-json').textContent = JSON.stringify(audit, null, 2);
  }

  private renderVerdict(audit: BrowserAudit, plan: StepPlan): void {
    const verdict = $('delivery-verdict');
    const requiredKinds = ['glyph-volume', 'coverage-list'] as const;
    const allRequiredAligned = requiredKinds.every((kind) => {
      const conclusion = audit.generationsByType[kind];
      return !conclusion || conclusion.generationIndex === audit.targetGenerationIndex;
    });
    const hasPending = audit.pendingResourceIds.length > 0;
    if (!audit.ok || !allRequiredAligned) {
      verdict.className = 'verdict verdict-bad';
      verdict.textContent = '发现混代、陈旧引用或逐项错配';
      return;
    }
    if (hasPending) {
      verdict.className = 'verdict verdict-warn';
      verdict.textContent = `整代收敛通过；${audit.pendingResourceIds.length} 个资源待裁定`;
    } else {
      verdict.className = 'verdict verdict-ok';
      verdict.textContent = `第 ${audit.targetGenerationIndex} 代可交付排印核对`;
    }

    const panel = document.querySelector('.delivery-panel');
    const existingScope = panel?.querySelector('.delivery-scope');
    existingScope?.remove();
    const scope = createElement('div', 'delivery-scope');
    for (const kind of KIND_ORDER) {
      const conclusion = plan.conclusions[kind];
      if (!conclusion) continue;
      const line = createElement('div', 'scope-line');
      const pending = conclusion.pendingCount > 0;
      const icon = createElement('span', `scope-icon ${pending ? 'warn' : 'ok'}`, pending ? '!' : '✓');
      const message = createElement('span', undefined, `${kindLabel(kind)}：在用第 ${conclusion.generationIndex} 代，${conclusion.mappedCount} 个已映射资源${pending ? `；${conclusion.pendingCount} 个待裁定且未计入在用` : '，逐项与发布映射一致'}`);
      line.append(icon, message);
      scope.appendChild(line);
    }
    panel?.appendChild(scope);
  }
}

function setStatus(kind: 'loading' | 'ok' | 'warn' | 'bad', text: string): void {
  const pill = $('status-pill');
  pill.className = `status-pill status-${kind === 'loading' ? 'loading' : kind}`;
  pill.textContent = text;
}

function populateGenerationSelects(release: ReleaseDescriptor, fromIndex: number, toIndex: number): void {
  const fromSelect = $('from-generation-select') as HTMLSelectElement;
  const toSelect = $('to-generation-select') as HTMLSelectElement;
  for (const generation of release.generations) {
    const label = `第 ${generation.index} 代 · ${generation.id}`;
    fromSelect.add(new Option(label, String(generation.index)));
    toSelect.add(new Option(label, String(generation.index)));
  }
  fromSelect.value = String(fromIndex);
  toSelect.value = String(toIndex);
}

async function bootstrap(): Promise<void> {
  const bootBanner = $('boot-banner');
  const stepButton = $('step-button') as HTMLButtonElement;
  const exportButton = $('export-audit-button') as HTMLButtonElement;
  try {
    const params = new URLSearchParams(location.search);
    let releaseKey = params.get('manifest');
    if (!releaseKey) {
      const releases = await fetchJson<{ releases: Array<{ releaseKey: string; publishedAt: string }> }>('/api/releases');
      const latest = [...releases.releases].sort((a, b) => Date.parse(b.publishedAt) - Date.parse(a.publishedAt))[0];
      if (!latest) throw new Error('本地服务中没有已发布清单，请先运行 npm run generate && npm run publish');
      releaseKey = latest.releaseKey;
    }

    const prefetchRelease = await fetchJson<ReleaseDescriptor>(`/releases/${encodeURIComponent(releaseKey)}/release.json`);
    const urlTo = Number(params.get('to') ?? prefetchRelease.targetGeneration.index);
    const urlFrom = Number(params.get('from') ?? Math.max(1, urlTo - 1));
    populateGenerationSelects(prefetchRelease, urlFrom, urlTo);
    $('manifest-meta').textContent = `${prefetchRelease.manifestId} · 指纹 ${prefetchRelease.manifestFingerprint.slice(0, 16)} · 批次 ${prefetchRelease.releaseKey}`;

    const controller = await FontDemoController.create(releaseKey, urlFrom);
    window.__FONT_RELEASE_CLIENT__ = controller;
    const initialAudit = await controller.runTransition(urlFrom, 'initial', urlFrom);
    auditStore.initial = initialAudit;
    auditStore.lastStep = initialAudit;
    auditStore.history.push(initialAudit);
    auditStore.ready = true;
    window.__FONT_DEMO_READY__ = true;
    bootBanner.style.display = 'none';
    stepButton.disabled = false;
    exportButton.disabled = false;
    setStatus(initialAudit.ok ? 'ok' : 'bad', initialAudit.ok ? `初始第 ${urlFrom} 代已就绪` : '初始审计存在异常');

    stepButton.addEventListener('click', async () => {
      if (stepButton.disabled) return;
      const targetIndex = Number(($('to-generation-select') as HTMLSelectElement).value);
      const fromIndex = Number(($('from-generation-select') as HTMLSelectElement).value);
      stepButton.disabled = true;
      try {
        const audit = await controller.runTransition(targetIndex, 'step-preload', fromIndex);
        auditStore.lastStep = audit;
        auditStore.history.push(audit);
        setStatus(audit.ok ? 'ok' : 'bad', audit.ok
          ? `第 ${targetIndex} 代整代收敛完成 · ${audit.durationMs?.toFixed(1)} ms`
          : '步进审计未通过');
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        setStatus('bad', `步进失败: ${message}`);
        console.error(error);
      } finally {
        stepButton.disabled = false;
      }
    });

    exportButton.addEventListener('click', () => {
      const audit = auditStore.lastStep;
      if (!audit) return;
      const blob = new Blob([JSON.stringify(audit, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = `font-generation-audit-${audit.releaseKey}-g${audit.targetGenerationIndex}.json`;
      anchor.click();
      URL.revokeObjectURL(url);
    });
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    console.error(error);
    $('manifest-meta').textContent = `启动失败: ${message}`;
    setStatus('bad', '演示客户端启动失败');
    $('audit-json').textContent = JSON.stringify({ ok: false, error: message }, null, 2);
    auditStore.ready = true;
    window.__FONT_DEMO_READY__ = true;
  }
}

void bootstrap();
