import {
  runBatch,
  buildAuditRecords,
  auditRecordsToJsonl,
  buildShiftConclusions,
  verifyAgainstCriteria,
  renderSafeHtml,
  renderPlainAsHtml,
  escapeHtml,
  REASON_LABELS,
  CARRIER_LABELS,
  type BatchFile,
  type BatchRunResult,
  type PackageDecision,
  type AuditRecord,
  type ShiftConclusions,
  type AcceptanceCriteriaFile,
  type CriteriaVerification,
  type ExitConclusion,
  type Representation,
  type RenderOptions,
  type CarrierId,
} from '../core/index.js';

interface ExitManifest {
  exitId: 'note-delivery' | 'announcement-sync';
  title: string;
  createdAt: string;
  go: boolean;
  releasedPackageIds: string[];
  blockedEntries: ExitConclusion['blockedEntries'];
  statement: string;
}

interface DispatchMarkers {
  bootAt: number;
  noteInteractive: number;
  announcementRendered: number;
}

interface DispatchApi {
  ready: boolean;
  batchId: string;
  getDecisions: () => PackageDecision[];
  getBatch: () => BatchFile;
  getSelectedId: () => string;
  selectPackage: (id: string) => void;
  timedAdjudication: () => BatchRunResult;
  getAuditRecords: () => AuditRecord[];
  getAuditJsonl: () => string;
  getConclusions: () => ShiftConclusions;
  performExit: (exitId: 'note-delivery' | 'announcement-sync') => ExitManifest;
  getExitManifests: () => Record<string, ExitManifest>;
  verifyAgainstCriteria: (criteria: AcceptanceCriteriaFile) => CriteriaVerification;
  loadBatch: (batch: BatchFile) => Promise<void>;
  boardRendered: () => boolean;
}

declare global {
  interface Window {
    __DISPATCH__?: DispatchApi;
    __DISPATCH_MARKERS__?: DispatchMarkers;
  }
}

const markers: DispatchMarkers = { bootAt: performance.now(), noteInteractive: 0, announcementRendered: 0 };
window.__DISPATCH_MARKERS__ = markers;

function qs<T extends HTMLElement>(selector: string): T {
  const element = document.querySelector<T>(selector);
  if (!element) throw new Error(`missing element: ${selector}`);
  return element;
}

function qsa<T extends HTMLElement>(selector: string): T[] {
  return Array.from(document.querySelectorAll<T>(selector));
}

function percentile(values: number[], p: number): number {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const index = Math.min(sorted.length - 1, Math.ceil(sorted.length * p) - 1);
  return sorted[Math.max(0, index)];
}

function toast(message: string, isError = false): void {
  let host = document.querySelector<HTMLDivElement>('.toast');
  if (!host) {
    host = document.createElement('div');
    host.className = 'toast';
    document.body.appendChild(host);
  }
  host.textContent = message;
  host.classList.toggle('error', isError);
  requestAnimationFrame(() => host?.classList.add('show'));
  window.setTimeout(() => host?.classList.remove('show'), 3600);
}

interface AppState {
  batchUrl: URL;
  batch: BatchFile;
  run: BatchRunResult;
  conclusions: ShiftConclusions;
  audit: AuditRecord[];
  selectedId: string;
  runId: string;
  exitManifests: Record<string, ExitManifest>;
  boardDone: boolean;
  announceTimer: number | null;
}

let state: AppState | null = null;

function assetBaseUrl(batch: BatchFile, batchUrl: URL): URL {
  return new URL(batch.assetRoot ?? './', batchUrl);
}

function bitmapFigure(rep: Representation, assetBase: URL): string {
  const src = rep.localPath ? new URL(rep.localPath, assetBase).href : (rep.content ?? '');
  const size = rep.width && rep.height ? ` ${rep.width}×${rep.height}` : '';
  return `<figure class="bitmap-figure"><img src="${escapeHtml(src)}" alt="${escapeHtml(rep.fileName ?? rep.id)}" loading="lazy">`
    + `<figcaption>位图文件条目：${escapeHtml(rep.fileName ?? rep.id)}${size}${rep.sizeBytes ? ` · ${rep.sizeBytes} B` : ''}</figcaption></figure>`;
}

function carrierBodyHtml(pkg: BatchFile['packages'][number], decision: PackageDecision, lazyImages = false): string {
  const rep = pkg.representations.find((item) => item.id === decision.selectedRepresentationId);
  if (!rep) return '';
  const base = state ? assetBaseUrl(state.batch, state.batchUrl) : new URL('.', window.location.href);
  const options: RenderOptions = {
    siteOrigin: state?.batch.siteOrigin ?? 'https://repair.example.gov.cn',
    baseUri: rep.baseUri,
    resourceMirror: pkg.resourceMirror,
    resolveAssetUrl: (mirrorPath) => new URL(mirrorPath, base).href,
    resolveAnchorHref: (link) => link.canonical,
    lazyImages,
  };
  let body: string;
  if (rep.kind === 'html') {
    body = renderSafeHtml(rep.content ?? '', rep.id, options);
  } else if (rep.kind === 'text') {
    body = renderPlainAsHtml(rep.content ?? '', options, rep.id);
  } else {
    body = bitmapFigure(rep, base);
  }
  if (rep.kind !== 'bitmap') {
    for (const bitmap of pkg.representations.filter((item) => item.kind === 'bitmap')) {
      body += bitmapFigure(bitmap, base);
    }
  }
  return body;
}

function sourceBadge(declared: boolean, label: string): string {
  const cls = declared ? 'badge-declared' : 'badge-undeclared';
  const text = declared ? '已声明协作系统' : '未声明来源';
  return `<span class="badge ${cls}" title="${escapeHtml(label)}">${text}</span>`;
}

function verdictBadge(verdict: PackageDecision['verdict']): string {
  return verdict === 'accept'
    ? '<span class="badge badge-accept">可采信</span>'
    : '<span class="badge badge-reject">需退回</span>';
}

function renderHeader(): void {
  if (!state) return;
  qs<HTMLSpanElement>('#shift-text').textContent = state.batch.shift;
  qs<HTMLSpanElement>('#operator-text').textContent = `值班员 ${state.batch.operator.replace('值班员·', '')}`;
  qs<HTMLSpanElement>('#batch-text').textContent = `批次 ${state.batch.batchId}`;
  qs<HTMLSpanElement>('#rule-version').textContent = state.run.ruleVersion;
}

function renderMetrics(): void {
  if (!state) return;
  const decisions = state.run.decisions;
  qs('#m-total').textContent = String(decisions.length);
  qs('#m-accept').textContent = String(decisions.filter((d) => d.verdict === 'accept').length);
  qs('#m-reject').textContent = String(decisions.filter((d) => d.verdict === 'reject').length);
  const leaked = decisions.filter((d) => d.verdict === 'accept' && !d.sourceDeclared).length;
  qs('#m-leak').textContent = String(leaked);
  const samples = state.run.samples.map((s) => s.ms);
  qs('#m-p95').textContent = `${percentile(samples, 0.95).toFixed(2)} ms`;
  qs('#m-max').textContent = `${Math.max(...samples).toFixed(2)} ms`;
}

function renderExitBars(): void {
  if (!state) return;
  const { noteDelivery, announcementSync } = state.conclusions;
  const renderCard = (exit: ExitConclusion, badgeId: string, statementId: string, countsId: string, blocksId: string, cardId: string): void => {
    const card = qs<HTMLElement>(`#${cardId}`);
    card.dataset.state = exit.go ? 'go' : 'no-go';
    const badge = qs<HTMLElement>(`#${badgeId}`);
    badge.dataset.state = exit.go ? 'go' : 'no-go';
    badge.textContent = exit.go ? '可放行' : '不予放行';
    qs(`#${statementId}`).textContent = exit.statement;
    qs(`#${countsId}`).textContent = `共 ${exit.total} 包 · 可采信 ${exit.accepted} · 需退回 ${exit.blocked}`;
    const blocks = qs<HTMLUListElement>(`#${blocksId}`);
    blocks.innerHTML = exit.blockedEntries
      .map((entry) => `<li><strong>${escapeHtml(entry.packageId)}</strong>（工单 ${escapeHtml(entry.workOrderId)}）<br>${escapeHtml(entry.summary)}</li>`)
      .join('');
  };
  renderCard(noteDelivery, 'exit-note-badge', 'exit-note-statement', 'exit-note-counts', 'exit-note-blocks', 'exit-note-card');
  renderCard(announcementSync, 'exit-announce-badge', 'exit-announce-statement', 'exit-announce-counts', 'exit-announce-blocks', 'exit-announce-card');
}

function renderPackageList(): void {
  if (!state) return;
  const list = qs<HTMLUListElement>('#package-list');
  list.innerHTML = state.batch.packages.map((pkg) => {
    const decision = state!.run.decisions.find((d) => d.packageId === pkg.packageId);
    if (!decision) return '';
    const selectedRep = pkg.representations.find((r) => r.id === decision.selectedRepresentationId);
    const current = pkg.packageId === state!.selectedId;
    return `<li>
      <button type="button" class="pkg-row" data-package-id="${escapeHtml(pkg.packageId)}" aria-current="${current}">
        <span class="pkg-row-top">
          <span class="pkg-row-id">${escapeHtml(pkg.packageId)}</span>
          ${verdictBadge(decision.verdict)}
          <span class="pkg-row-badges">${sourceBadge(decision.sourceDeclared, decision.sourceLabel)}</span>
        </span>
        <span class="pkg-row-wo">${escapeHtml(pkg.workOrderId ?? pkg.packageId)} · ${escapeHtml(selectedRep?.mimeType ?? '—')}</span>
        <span class="pkg-row-title">${escapeHtml(pkg.title ?? '')}</span>
      </button>
    </li>`;
  }).join('');
  qs('#package-list-hint').textContent = `${state.batch.packages.length} 包 · 点击切换承载语境`;
}

function renderPkgHead(pkg: BatchFile['packages'][number], decision: PackageDecision): void {
  const head = qs<HTMLDivElement>('#pkg-head');
  const selectedRep = pkg.representations.find((r) => r.id === decision.selectedRepresentationId);
  const reasonsHtml = decision.reasons.map((code) => `<span class="reason-chip">${escapeHtml(code)}</span>${escapeHtml(REASON_LABELS[code] ?? code)}`).join('<br>');
  const contradictionsHtml = decision.contradictions.length > 0
    ? `<div class="contradiction-note"><strong>表示间矛盾已按平台优先级裁定：</strong>${decision.contradictions.map((c) =>
      `字段 ${c.field}：`
      + c.items.map((item) => `${item.repId}=${item.value}`).join('；')
      + ` → 采信 ${c.chosenRepId} 的「${c.resolvedValue}」`).join('<br>')}</div>`
    : '';
  head.innerHTML = `
    <div class="pkg-head-top">
      <div>
        <h2>${escapeHtml(pkg.packageId)} · ${escapeHtml(pkg.title ?? '')}</h2>
        <div class="pkg-head-meta">
          <span>工单 ${escapeHtml(pkg.workOrderId ?? pkg.packageId)}</span>
          <span>接收 ${escapeHtml(pkg.receivedAt)}</span>
          <span>来源：${escapeHtml(decision.sourceLabel)}</span>
        </div>
      </div>
      <div class="verdict-banner ${decision.verdict}">${decision.verdict === 'accept' ? '✓ 可采信' : '✕ 需退回'}</div>
    </div>
    <div class="decision-why">
      <div class="kv">平台优先级采信表示：<code>${escapeHtml(decision.selectedRepresentationId ?? '无')}</code>
        <span class="badge badge-mime">${escapeHtml(decision.selectedMimeType ?? '—')}</span>
        ${selectedRep ? `<span>表示标识 ${escapeHtml(selectedRep.id)}，优先级序位 ${decision.interpretations.find((i) => i.repId === selectedRep.id)?.rank ?? '—'}</span>` : ''}
      </div>
      ${decision.verdict === 'reject' ? `<div>${reasonsHtml}</div>` : '<div>选定表示通过来源闸门、内容完整性与链接协议检查，三处承载语境使用同一解释结果。</div>'}
      ${contradictionsHtml}
    </div>`;
}

function renderRepStrip(pkg: BatchFile['packages'][number], decision: PackageDecision): void {
  const strip = qs<HTMLDivElement>('#rep-strip');
  strip.innerHTML = pkg.representations.map((rep) => {
    const interp = decision.interpretations.find((item) => item.repId === rep.id);
    const selected = rep.id === decision.selectedRepresentationId;
    let reason = '';
    if (selected) reason = '<div class="rep-reason">✔ 按平台优先级被选定为采信表示</div>';
    else if (interp && !interp.usable) reason = `<div class="rep-reason dim">未选用：${escapeHtml(interp.degradeReason ?? '不可用表示')}</div>`;
    else if (interp) reason = `<div class="rep-reason dim">未选用：平台优先级序位 ${interp.rank} 低于 ${decision.selectedRepresentationId}（序位 ${decision.interpretations.find((i) => i.repId === decision.selectedRepresentationId)?.rank ?? '?'}）</div>`;
    const detail = rep.kind === 'bitmap'
      ? `位图文件条目 ${rep.width ?? '?'}×${rep.height ?? '?'} · ${rep.fileName ?? rep.localPath ?? ''}`
      : `可见文字 ${interp?.textLength ?? 0} 字 · 链接 ${interp?.links.length ?? 0} · 图片引用 ${interp?.images.length ?? 0} · 最深嵌套 ${interp?.maxNestingDepth ?? 0}`;
    return `<article class="rep-card ${selected ? 'selected' : ''} ${decision.verdict === 'reject' && selected ? 'rejected-rep' : ''}">
      ${selected ? '<span class="rep-ribbon">平台采信</span>' : ''}
      <div class="rep-card-head">
        <span class="rep-id">${escapeHtml(rep.id)}</span>
        <span class="badge badge-mime">${escapeHtml(rep.mimeType)}</span>
        ${rep.source ? sourceBadge(rep.source.declared, rep.source.label) : ''}
      </div>
      <div class="rep-meta"><span>${escapeHtml(detail)}</span>${rep.note ? `<span>备注：${escapeHtml(rep.note)}</span>` : ''}</div>
      ${reason}
    </article>`;
  }).join('');
}

function renderNoteCarrier(pkg: BatchFile['packages'][number], decision: PackageDecision): void {
  const editor = qs<HTMLDivElement>('#note-editor');
  const quarantine = qs<HTMLDivElement>('#note-quarantine');
  const status = qs<HTMLSpanElement>('#note-status');
  editor.dataset.packageId = pkg.packageId;
  if (decision.verdict === 'accept') {
    editor.removeAttribute('data-quarantined');
    editor.innerHTML = carrierBodyHtml(pkg, decision);
    quarantine.hidden = true;
    quarantine.innerHTML = '';
    status.textContent = '已写入采信内容 · 可编辑';
    status.style.color = 'var(--ok)';
  } else {
    editor.setAttribute('data-quarantined', 'true');
    editor.innerHTML = '<p class="editor-placeholder">该粘贴包已裁定「需退回」，问题表示未写入备注编辑区。请按下方退回落点更正后重新粘贴。</p>';
    quarantine.hidden = false;
    const landing = decision.landing;
    quarantine.innerHTML = `
      <h4>退回定位（退回落点）</h4>
      <p>问题表示：<code>${escapeHtml(landing?.representationId ?? decision.selectedRepresentationId ?? '?')}</code>（${escapeHtml(landing?.mimeType ?? decision.selectedMimeType ?? '?')}）</p>
      <p>主要承载位置：<code>${escapeHtml(landing?.primaryCarrier ?? '?')}</code>（${CARRIER_LABELS[landing?.primaryCarrier ?? 'note-editor']}）；三处语境均不放行：${(landing?.carriers ?? []).map((c) => CARRIER_LABELS[c as CarrierId]).join('、')}</p>
      <p>问题原因：${decision.reasons.map((code) => `${escapeHtml(REASON_LABELS[code] ?? code)}`).join('；')}</p>
      ${landing?.offending.length ? `<p>越界值：${landing.offending.map((o) => `<code>${escapeHtml(o.value)}</code>`).join(' ')}` : ''}`;
    status.textContent = '已隔离 · 未写入';
    status.style.color = 'var(--bad)';
  }
}

function renderDescriptionCarrier(pkg: BatchFile['packages'][number], decision: PackageDecision): void {
  const textarea = qs<HTMLTextAreaElement>('#description-property');
  const host = qs<HTMLDivElement>('#description-attr-host');
  const ariaCell = qs<HTMLElement>('#attr-aria');
  const dataTextCell = qs<HTMLElement>('#attr-data-text');
  const linksJsonCell = qs<HTMLElement>('#attr-links-json');
  const titleCell = qs<HTMLElement>('#attr-title');
  const list = qs<HTMLUListElement>('#description-link-list');
  void pkg;

  if (decision.verdict === 'accept') {
    const text = decision.visibleText;
    textarea.value = text;
    host.title = text;
    host.setAttribute('data-remark-text', text);
    const aria = `工单说明：${decision.fields.description || '（无文字描述）'}；部位编号：${decision.fields.locationCode || '（无）'}；预约时段：${decision.fields.appointmentSlot || '（无）'}`;
    host.setAttribute('aria-description', aria);
    ariaCell.textContent = aria;
    titleCell.textContent = text.length > 120 ? `${text.slice(0, 120)}…` : text;
    dataTextCell.textContent = text.length > 160 ? `${text.slice(0, 160)}…（完整值见 textarea 与 data-remark-text）` : text;
    const allTargets = [...decision.links, ...decision.images];
    const json = JSON.stringify(allTargets.map((link) => ({ tag: link.tag, canonical: link.canonical, kind: link.kind, rounds: link.rounds })));
    host.setAttribute('data-resolved-links', json);
    linksJsonCell.textContent = json.length > 400 ? `${json.slice(0, 400)}…` : json;
    list.innerHTML = allTargets.length === 0
      ? '<li class="link-meta">本包采信表示不含链接或资源引用。</li>'
      : allTargets.map((link) => `<li>
          <span><span class="link-kind ${link.kind}">${link.kind}</span><span class="badge badge-mime">${link.tag}</span>
          <a href="${escapeHtml(link.canonical)}" target="_blank" rel="noopener noreferrer">${escapeHtml(link.canonical)}</a></span>
          <span class="link-meta">来自表示 ${escapeHtml(link.repId)} · 编码归一化 ${link.rounds} 轮${link.mirrorPath ? ` · 本地资源镜像 ${escapeHtml(link.mirrorPath)}` : ''}</span>
        </li>`).join('');
  } else {
    const statusText = `（需退回：${decision.reasons.map((code) => REASON_LABELS[code] ?? code).join('；')}。问题表示未写入说明属性。）`;
    textarea.value = statusText;
    host.title = statusText;
    host.setAttribute('data-remark-text', statusText);
    host.setAttribute('aria-description', '该粘贴包需退回，说明属性未承载原始内容');
    host.setAttribute('data-resolved-links', '[]');
    ariaCell.textContent = '该粘贴包需退回，说明属性未承载原始内容';
    titleCell.textContent = statusText;
    dataTextCell.textContent = statusText;
    linksJsonCell.textContent = '[]';
    list.innerHTML = '<li class="link-meta">该包未获采信，链接去向不写入说明属性；完整解释见核心裁定报告与取证检视。</li>';
  }
}

function announcementCardHtml(pkg: BatchFile['packages'][number], decision: PackageDecision, blocked: boolean, lazyImages = false): string {
  const sourceLine = `来源归属：${escapeHtml(decision.sourceLabel)}${decision.sourceDeclared ? '（已声明协作系统）' : '（未声明来源）'}`;
  if (blocked) {
    return `<article class="ann-card blocked" data-package-id="${escapeHtml(pkg.packageId)}" data-verdict="reject">
      <header class="ann-head"><span class="ann-badge">公告拦截</span><h4>该条目未通过采信</h4><span class="ann-wo">${escapeHtml(decision.workOrderId)}</span></header>
      <div class="ann-blocked-body">裁定：需退回（${decision.reasons.map((c) => escapeHtml(REASON_LABELS[c] ?? c)).join('；')}）。<br>退回落点：${escapeHtml(decision.landing?.representationId ?? '?')} @ ${escapeHtml(decision.landing?.primaryCarrier ?? '?')}；对外公告预览不呈现其文字与链接。</div>
      <footer class="ann-footer">${sourceLine}</footer></article>`;
  }
  const meta = [
    decision.fields.locationCode ? `<span>部位编号：${escapeHtml(decision.fields.locationCode)}</span>` : '',
    decision.fields.appointmentSlot ? `<span>预约时段：${escapeHtml(decision.fields.appointmentSlot)}</span>` : '',
  ].join('');
  return `<article class="ann-card" data-package-id="${escapeHtml(pkg.packageId)}" data-verdict="accept">
    <header class="ann-head"><span class="ann-badge">社区设施报修公告</span><h4>报修信息公示</h4><span class="ann-wo">${escapeHtml(decision.workOrderId)}</span></header>
    <div class="ann-meta">${meta}</div>
    <div class="ann-body">${carrierBodyHtml(pkg, decision, lazyImages)}</div>
    <footer class="ann-footer">发布单位：社区物业派单台 · ${sourceLine} · 内容与备注编辑区同源同去向</footer>
  </article>`;
}

function renderAnnouncementSelected(): void {
  if (!state) return;
  const preview = qs<HTMLDivElement>('#announcement-preview');
  const pkg = state.batch.packages.find((p) => p.packageId === state!.selectedId);
  const decision = state.run.decisions.find((d) => d.packageId === state!.selectedId);
  if (!pkg || !decision) return;
  preview.dataset.pending = 'false';
  preview.innerHTML = announcementCardHtml(pkg, decision, decision.verdict === 'reject');
  markers.announcementRendered = performance.now();
  const status = qs<HTMLSpanElement>('#announce-status');
  status.textContent = decision.verdict === 'accept' ? '已延迟呈现 · 与备注同源' : '已拦截 · 不呈现越界内容';
}

function scheduleAnnouncement(): void {
  if (!state) return;
  const preview = qs<HTMLDivElement>('#announcement-preview');
  preview.dataset.pending = 'true';
  preview.innerHTML = '<div class="skeleton">公告预览为非首屏内容，备注区可交互后再延迟呈现…</div>';
  qs<HTMLSpanElement>('#announce-status').textContent = '非首屏 · 延迟呈现';
  if (state.announceTimer !== null) window.clearTimeout(state.announceTimer);
  const deferred = new URLSearchParams(location.search).get('announce') === 'defer';
  const delay = deferred ? 900 : 0;
  const schedule = (): void => {
    state!.announceTimer = window.setTimeout(() => {
      state!.announceTimer = null;
      renderAnnouncementSelected();
    }, delay);
  };
  if (delay > 0) {
    schedule();
  } else if (typeof requestIdleCallback === 'function') {
    requestIdleCallback(schedule, { timeout: 250 });
  } else {
    window.setTimeout(schedule, 40);
  }
}

function renderBoard(): void {
  if (!state || state.boardDone) return;
  const board = qs<HTMLDivElement>('#announcement-board');
  const accepted = state.batch.packages.filter((pkg) => {
    const decision = state!.run.decisions.find((d) => d.packageId === pkg.packageId);
    return decision?.verdict === 'accept';
  });
  board.innerHTML = accepted.map((pkg) => {
    const decision = state!.run.decisions.find((d) => d.packageId === pkg.packageId)!;
    return announcementCardHtml(pkg, decision, false, true);
  }).join('');
  state.boardDone = true;
}

function renderRawInspector(pkg: BatchFile['packages'][number]): void {
  const host = qs<HTMLDivElement>('#raw-inspector');
  host.innerHTML = pkg.representations.map((rep) => {
    if (rep.kind === 'bitmap') {
      const base = state ? assetBaseUrl(state.batch, state.batchUrl) : new URL('.', window.location.href);
      const src = rep.localPath ? new URL(rep.localPath, base).href : '';
      return `<details class="raw-details" open><summary>${escapeHtml(rep.id)} · ${escapeHtml(rep.mimeType)} · 位图条目</summary>
        <div class="raw-bitmap"><img src="${escapeHtml(src)}" alt="${escapeHtml(rep.fileName ?? rep.id)}"></div></details>`;
    }
    const body = rep.content ?? '';
    return `<details class="raw-details" ${rep.id === state?.selectedId ? '' : ''}>
      <summary>${escapeHtml(rep.id)} · ${escapeHtml(rep.mimeType)} · ${body.length} 字符</summary>
      <pre class="raw-pre"></pre></details>`;
  }).join('');
  const details = host.querySelectorAll<HTMLDetailsElement>('.raw-details');
  pkg.representations.forEach((rep, index) => {
    if (rep.kind !== 'bitmap') {
      const pre = details[index]?.querySelector<HTMLPreElement>('.raw-pre');
      if (pre) pre.textContent = rep.content ?? '';
    }
  });
}

function renderAuditTable(): void {
  if (!state) return;
  const tbody = qs<HTMLTableSectionElement>('#audit-tbody');
  tbody.innerHTML = state.audit.map((record) => `<tr>
    <td><code>${escapeHtml(record.packageId)}</code><br><span class="pkg-row-wo">${escapeHtml(record.workOrderId)}</span></td>
    <td>${verdictBadge(record.verdict)}</td>
    <td><code>${escapeHtml(record.acceptedRepresentationId ?? '—')}</code><br><span class="badge badge-mime">${escapeHtml(record.acceptedMimeType ?? '—')}</span></td>
    <td>${sourceBadge(record.sourceDeclared, record.sourceLabel)}<br><span class="link-meta">${escapeHtml(record.sourceSystemId || '无系统标识')}</span></td>
    <td>${escapeHtml(record.locationCode || '—')}<br><span class="link-meta">${escapeHtml(record.appointmentSlot || '')}</span></td>
    <td>${record.linkDestinations.length + record.imageDestinations.length} 条<br><span class="link-meta">${escapeHtml(record.linkDestinations[0] ?? record.imageDestinations[0] ?? '无')}</span></td>
    <td><code>${escapeHtml(record.contentHash)}</code></td>
  </tr>`).join('');
}

function renderWorkbench(): void {
  if (!state) return;
  const pkg = state.batch.packages.find((p) => p.packageId === state!.selectedId) ?? state.batch.packages[0];
  if (!pkg) return;
  state.selectedId = pkg.packageId;
  const decision = state.run.decisions.find((d) => d.packageId === pkg.packageId);
  if (!decision) return;
  renderPackageList();
  renderPkgHead(pkg, decision);
  renderRepStrip(pkg, decision);
  renderNoteCarrier(pkg, decision);
  renderDescriptionCarrier(pkg, decision);
  renderRawInspector(pkg);
  scheduleAnnouncement();
}

function performExit(exitId: 'note-delivery' | 'announcement-sync'): ExitManifest {
  if (!state) throw new Error('app not ready');
  const conclusion: ExitConclusion = exitId === 'note-delivery'
    ? state.conclusions.noteDelivery
    : state.conclusions.announcementSync;
  const manifest: ExitManifest = {
    exitId,
    title: conclusion.title,
    createdAt: new Date().toISOString(),
    go: conclusion.go,
    releasedPackageIds: conclusion.releasedPackageIds,
    blockedEntries: conclusion.blockedEntries,
    statement: conclusion.statement,
  };
  state.exitManifests[exitId] = manifest;
  const host = qs<HTMLDivElement>(exitId === 'note-delivery' ? '#manifest-note' : '#manifest-announcement');
  host.hidden = false;
  host.classList.toggle('blocked-attempt', !manifest.go);
  host.innerHTML = manifest.go
    ? `✔ 已生成${escapeHtml(manifest.title)}清单：放行 <code>${manifest.releasedPackageIds.length}</code> 单（${manifest.releasedPackageIds.slice(0, 8).map((id) => `<code>${escapeHtml(id)}</code>`).join(' ')}${manifest.releasedPackageIds.length > 8 ? ' …' : ''}）。清单与留痕同步写入。`
    : `✕ ${escapeHtml(manifest.statement)}<br>出口动作已拦截：${manifest.blockedEntries.length} 个需退回包未进入交付清单；可采信 ${manifest.releasedPackageIds.length} 包保持可放行状态。`;
  toast(manifest.go ? `${manifest.title}：已生成 ${manifest.releasedPackageIds.length} 单清单` : `${manifest.title}：存在 ${manifest.blockedEntries.length} 个越界条目，已拦截`, !manifest.go);
  return manifest;
}

function exportAuditJsonl(): void {
  if (!state) return;
  const jsonl = auditRecordsToJsonl(state.audit);
  const blob = new Blob([jsonl], { type: 'application/x-jsonlines;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = `audit-${state.batch.batchId}.jsonl`;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
  toast(`已导出 ${state.audit.length} 条业务留痕`);
}

function applyBatch(batch: BatchFile, batchUrl: URL): void {
  const run = runBatch(batch);
  const conclusions = buildShiftConclusions(run.decisions);
  const runId = `RUN-WEB-${new Date().toISOString().replace(/[-:T.Z]/g, '').slice(0, 14)}`;
  const audit = buildAuditRecords(batch, run, runId, new Date().toISOString());
  state = {
    batchUrl, batch, run, conclusions, audit,
    selectedId: batch.packages[0]?.packageId ?? '',
    runId, exitManifests: {}, boardDone: false, announceTimer: null,
  };
  markers.noteInteractive = 0;
  renderHeader();
  renderMetrics();
  renderExitBars();
  renderAuditTable();
  renderWorkbench();
  window.setTimeout(() => {
    if (typeof requestIdleCallback === 'function') requestIdleCallback(renderBoard, { timeout: 1200 });
    else window.setTimeout(renderBoard, 120);
  }, 0);
  // 备注编辑区可交互时刻：首屏三语境中的备注+属性已同步渲染，编辑器可编辑。
  const editor = qs<HTMLDivElement>('#note-editor');
  if (editor.isContentEditable) {
    markers.noteInteractive = performance.now();
    document.body.dataset.noteReady = 'true';
    editor.dataset.interactiveAt = String(markers.noteInteractive);
  }
}

async function loadBatch(batch: BatchFile): Promise<void> {
  const batchUrl = new URL(`./data/batch/${batch.batchId}.json`, window.location.href);
  applyBatch(batch, batchUrl);
}

function bindEvents(batchParam: string): void {
  qs<HTMLUListElement>('#package-list').addEventListener('click', (event) => {
    const button = (event.target as HTMLElement).closest<HTMLButtonElement>('button.pkg-row[data-package-id]');
    if (!button || !state) return;
    state.selectedId = button.dataset.packageId ?? '';
    renderWorkbench();
  });
  qs<HTMLButtonElement>('#btn-rerun').addEventListener('click', () => {
    if (!state) return;
    applyBatch(state.batch, state.batchUrl);
    toast('已按同一规则重新采信本班，逐包结果确定');
  });
  qs<HTMLButtonElement>('#btn-export-audit').addEventListener('click', exportAuditJsonl);
  qs<HTMLButtonElement>('#btn-deliver-note').addEventListener('click', () => performExit('note-delivery'));
  qs<HTMLButtonElement>('#btn-sync-announcement').addEventListener('click', () => performExit('announcement-sync'));
  void batchParam;
}

async function init(): Promise<void> {
  try {
    const params = new URLSearchParams(window.location.search);
    const batchParam = params.get('batch') ?? './data/batch/batch.json';
    const batchUrl = new URL(batchParam, window.location.href);
    const response = await fetch(batchUrl, { cache: 'no-store' });
    if (!response.ok) throw new Error(`批次资料加载失败：${response.status}`);
    const batch = (await response.json()) as BatchFile;
    bindEvents(batchParam);
    applyBatch(batch, batchUrl);

    const api: DispatchApi = {
      ready: true,
      batchId: batch.batchId,
      getDecisions: () => state?.run.decisions ?? [],
      getBatch: () => state!.batch,
      getSelectedId: () => state?.selectedId ?? '',
      selectPackage: (id: string) => {
        if (!state) return;
        state.selectedId = id;
        renderWorkbench();
      },
      timedAdjudication: () => runBatch(state!.batch),
      getAuditRecords: () => state?.audit ?? [],
      getAuditJsonl: () => (state ? auditRecordsToJsonl(state.audit) : ''),
      getConclusions: () => state!.conclusions,
      performExit: (exitId) => performExit(exitId),
      getExitManifests: () => state?.exitManifests ?? {},
      verifyAgainstCriteria: (criteria) => verifyAgainstCriteria(state!.batch, criteria, state!.run.decisions),
      loadBatch,
      boardRendered: () => state?.boardDone ?? false,
    };
    window.__DISPATCH__ = api;
    document.documentElement.dataset.appReady = 'true';
  } catch (error) {
    console.error(error);
    qs<HTMLDivElement>('#note-editor').innerHTML = `<p class="editor-placeholder">批次资料加载或裁定失败：${escapeHtml(String(error))}</p>`;
    toast(`初始化失败：${String(error)}`, true);
  }
}

void init();
