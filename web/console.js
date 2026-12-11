const REASON_LABELS = {
  'property-name-escape': '属性名转义无法归并',
  'unit-out-of-range': '单位越界或非法单位',
  'duplicate-covered': '被同类重复声明覆盖',
  'var-fallback-missing': '变量回退缺失',
  'empty-value': '声明取值为空',
  'invalid-value': '非法取值无法解析',
  'unknown-property': '未登记的注记属性',
  'syntax-error': '声明语法残缺',
};

const PREVIEW_SHEET_BY_BATCH = {
  base: 'base',
  release: 'release',
};

const state = {
  mode: 'batch',
  batchName: 'base',
  result: null,
  comparison: null,
  filterStatus: 'all',
  filterReason: 'all',
  query: '',
  selectedId: null,
};

const $ = (id) => document.getElementById(id);

function escapeHtml(value) {
  return String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

function shortHash(hash) {
  return hash ? `${hash.slice(0, 12)}…${hash.slice(-8)}` : '—';
}

function previewLinks(sheetId) {
  const dense = $('open-preview-dense');
  const sparse = $('open-preview-sparse');
  if (sheetId) {
    dense.href = `preview.html?sheet=${encodeURIComponent(sheetId)}&density=dense`;
    sparse.href = `preview.html?sheet=${encodeURIComponent(sheetId)}&density=sparse`;
    dense.removeAttribute('aria-disabled');
    sparse.removeAttribute('aria-disabled');
    dense.style.opacity = '1';
    sparse.style.opacity = '1';
  } else {
    dense.href = '#';
    sparse.href = '#';
    dense.setAttribute('aria-disabled', 'true');
    sparse.setAttribute('aria-disabled', 'true');
    dense.style.opacity = '.45';
    sparse.style.opacity = '.45';
  }
}

function renderVerdict() {
  const result = state.result;
  const card = $('verdict-card');
  if (!result) {
    card.dataset.verdict = 'loading';
    $('verdict-badge').textContent = '等待裁定';
    $('verdict-title').textContent = '尚未加载批次';
    $('verdict-sheet').textContent = '';
    $('verdict-reasons').innerHTML = '';
    $('stat-grid').innerHTML = '';
    $('gate-row').innerHTML = '';
    return;
  }
  card.dataset.verdict = result.verdict;
  const badgeText = result.verdict === 'releasable'
    ? '可批量下发'
    : result.verdict === 'needs-revision'
      ? '需要修订'
      : '无法裁定';
  $('verdict-badge').textContent = badgeText;
  $('verdict-title').textContent = `${result.title}（${result.batchId}）`;
  $('verdict-sheet').textContent = `样式表 ${result.sheetId} · 版本 ${result.version} · SHA-256 ${shortHash(result.sourceSha256)} · 引擎 ${result.engineVersion}`;
  $('verdict-reasons').innerHTML = result.verdictReasons.map((reason) => `<li>${escapeHtml(reason)}</li>`).join('');

  const stats = [
    { num: result.total, lbl: '声明总数', cls: '' },
    { num: result.effectiveCount, lbl: '判定生效', cls: 'ok' },
    { num: result.ineffectiveCount, lbl: '未生效', cls: result.ineffectiveCount > 0 ? 'bad' : 'ok' },
    { num: result.escapedNameCount, lbl: '转义属性名', cls: 'warn' },
    { num: result.shorthandCount, lbl: '简写声明', cls: '' },
    { num: result.varReplacementCount, lbl: '变量替换', cls: '' },
    { num: result.tracedCount, lbl: '含追溯条目', cls: 'ok' },
    { num: result.untraceableCount, lbl: '追溯缺失', cls: result.untraceableCount > 0 ? 'bad' : 'ok' },
    { num: `${result.drawCostTier}`, lbl: `绘制代价档（score ${result.costScore}）`, cls: result.drawCostTier === 'heavy' ? 'bad' : 'warn' },
  ];
  $('stat-grid').innerHTML = stats.map((stat) => `
    <div class="stat ${stat.cls}"><div class="num">${escapeHtml(stat.num)}</div><div class="lbl">${escapeHtml(stat.lbl)}</div></div>
  `).join('');

  const comparison = state.comparison;
  const gates = [];
  if (comparison) {
    gates.push({ pass: comparison.normalizationMismatchCount === 0, text: `归一取值对照参照：不一致 ${comparison.normalizationMismatchCount}（覆盖 ${comparison.coveredCount} / 未覆盖单列 ${comparison.uncoveredIds.length}）` });
    const missed = result.decisions.filter((d) => d.referenceCoverage === 'covered' && d.status === 'effective' && comparison.statusMismatches.some((m) => m.id === d.id && m.field === 'status' && m.expected === 'ineffective')).length;
    gates.push({ pass: comparison.statusMismatches.length === 0, text: `裁定状态与参照一致：状态差异 ${comparison.statusMismatches.length}` });
    gates.push({ pass: comparison.reasonMismatches.length === 0, text: `原因类别与参照一致：差异 ${comparison.reasonMismatches.length}` });
    gates.push({ pass: comparison.traceMismatches.length === 0, text: `替换追溯完整：差异 ${comparison.traceMismatches.length}` });
    gates.push({ pass: comparison.uncoveredIds.length >= 0, text: `参照未覆盖声明 ${comparison.uncoveredIds.length} 条单列，不计入一致率分母` });
  } else if (state.mode === 'paste') {
    gates.push({ pass: true, text: '粘贴文本模式：未挂载独立参照，仅输出引擎裁定' });
  }
  gates.push({ pass: result.untraceableCount === 0, text: `简写/变量追溯无法溯源条数：${result.untraceableCount}` });
  $('gate-row').innerHTML = gates.map((gate) => `<span class="gate ${gate.pass ? 'pass' : 'fail'}">${gate.pass ? '✓' : '✕'} ${escapeHtml(gate.text)}</span>`).join('');

  renderReasonChips();
  previewLinks(PREVIEW_SHEET_BY_BATCH[state.batchName] ?? null);
}

function renderReasonChips() {
  const counts = state.result?.reasonCounts ?? {};
  const entries = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  const chips = [`<button type="button" class="chip ${state.filterReason === 'all' ? 'active' : ''}" data-reason="all">全部原因<span class="count">${state.result?.ineffectiveCount ?? 0}</span></button>`];
  for (const [code, count] of entries) {
    chips.push(`<button type="button" class="chip ${state.filterReason === code ? 'active' : ''}" data-reason="${code}"><span class="dot"></span>${REASON_LABELS[code] ?? code}<span class="count">${count}</span></button>`);
  }
  $('reason-chips').innerHTML = chips.join('');
  document.querySelectorAll('#reason-chips .chip').forEach((chip) => {
    chip.addEventListener('click', () => {
      state.filterReason = chip.dataset.reason;
      renderRows();
      renderReasonChips();
    });
  });
}

function traceSummary(decision) {
  const parts = [];
  const variables = [...new Set(decision.trace.filter((step) => step.name.startsWith('--')).map((step) => step.name))];
  const subs = [...new Set(decision.trace.filter((step) => step.kind === 'shorthand-subproperty').map((step) => step.name))];
  const sources = [...new Set(decision.trace.map((step) => step.sourceDeclarationId).filter(Boolean))];
  if (variables.length) parts.push(`变量 ${variables.map(escapeHtml).join('、')}`);
  if (subs.length) parts.push(`子属性 ${subs.length} 项`);
  if (sources.length) parts.push(`来源 ${sources.map((id) => `<span class="badge-mini src">${escapeHtml(id)}</span>`).join('')}`);
  if (decision.cascade.winnerId && decision.cascade.role === 'covered') {
    parts.push(`覆盖者 <span class="badge-mini src">${escapeHtml(decision.cascade.winnerId)}</span>`);
  }
  return parts.join('<br>') || '<span style="color:var(--muted)">—</span>';
}

function rowMatches(decision) {
  if (state.filterStatus !== 'all' && decision.status !== state.filterStatus) return false;
  if (state.filterReason !== 'all' && decision.reasonCode !== state.filterReason) return false;
  if (state.query) {
    const haystack = [
      decision.id, decision.name, decision.rawText, decision.rawName, decision.rawValue,
      decision.reasonLabel ?? '', decision.reasonDetail ?? '', decision.selector,
      decision.normalizedValue ?? '', decision.cascade.winnerId ?? '',
      ...decision.trace.map((step) => `${step.name} ${step.sourceDeclarationId ?? ''}`),
    ].join(' ').toLowerCase();
    if (!haystack.includes(state.query.toLowerCase())) return false;
  }
  return true;
}

function renderRows() {
  const result = state.result;
  const tbody = $('rows');
  if (!result) {
    tbody.innerHTML = '';
    $('row-count').textContent = '';
    return;
  }
  const visible = result.decisions.filter(rowMatches);
  const fragment = document.createDocumentFragment();
  for (const decision of visible) {
    const tr = document.createElement('tr');
    tr.dataset.id = decision.id;
    tr.dataset.status = decision.status;
    tr.dataset.reason = decision.reasonCode ?? '';
    if (state.selectedId === decision.id) tr.classList.add('selected');
    const valueCell = decision.normalizedValue === null
      ? '<span style="color:var(--muted)">—</span>'
      : escapeHtml(decision.normalizedValue);
    const expandBadge = decision.expansions.length > 0
      ? `<div><span class="badge-mini">展开 ${decision.expansions.length} 子属性</span></div>`
      : '';
    const coverageTag = decision.referenceCoverage === 'uncovered'
      ? '<span class="uncovered-tag">参照未覆盖</span>'
      : '';
    tr.innerHTML = `
      <td class="col-id">${escapeHtml(decision.id)}${coverageTag}</td>
      <td class="col-pos">${decision.position.line}:${decision.position.column}<br><span class="mono" style="color:var(--muted)">off ${decision.position.offset}</span></td>
      <td class="col-selector">${escapeHtml(decision.selector)}</td>
      <td class="col-raw" title="${escapeHtml(decision.rawText)}">${escapeHtml(decision.rawText)}</td>
      <td class="col-name">${escapeHtml(decision.name || '（无法归一）')}${decision.nameEscaped ? '<div><span class="badge-mini">含转义</span></div>' : ''}</td>
      <td class="col-value">${valueCell}${expandBadge}</td>
      <td class="col-status"><span class="pill ${decision.status}">${decision.status === 'effective' ? '生效' : '未生效'}</span></td>
      <td class="col-reason">${decision.reasonCode ? `<span class="reason-tag r-${decision.reasonCode}">${escapeHtml(decision.reasonLabel ?? decision.reasonCode)}</span><div style="color:var(--muted);font-size:11px;margin-top:3px">${escapeHtml(decision.reasonDetail ?? '')}</div>` : '<span style="color:var(--muted)">—</span>'}</td>
      <td class="col-trace">${traceSummary(decision)}</td>
    `;
    tr.addEventListener('click', () => openDrawer(decision.id));
    fragment.appendChild(tr);
  }
  tbody.replaceChildren(fragment);
  $('empty-hint').classList.toggle('hidden', visible.length > 0);
  $('row-count').textContent = `显示 ${visible.length} / ${result.total} 条`;
}

function openDrawer(id) {
  const decision = state.result?.decisions.find((item) => item.id === id);
  if (!decision) return;
  state.selectedId = id;
  document.querySelectorAll('#rows tr.selected').forEach((tr) => tr.classList.remove('selected'));
  const row = document.querySelector(`#rows tr[data-id="${CSS.escape(id)}"]`);
  row?.classList.add('selected');
  $('drawer-title').textContent = `声明 ${decision.id} · ${decision.selector}`;

  const expansionsHtml = decision.expansions.length
    ? `<table class="expand-table"><thead><tr><th>展开子属性</th><th>归一取值</th><th>来源声明</th><th>层叠结果</th></tr></thead><tbody>${
      decision.expansions.map((exp) => `<tr><td class="mono">${escapeHtml(exp.name)}</td><td class="mono">${escapeHtml(exp.value)}</td><td><span class="badge-mini src">${escapeHtml(exp.sourceDeclarationId)}</span></td><td>${exp.won ? '<span class="pill effective">最终生效</span>' : '<span class="pill ineffective">被后续覆盖</span>'}</td></tr>`).join('')
    }</tbody></table>`
    : '<p style="color:var(--muted)">本条未发生简写展开。</p>';

  const traceHtml = decision.trace.length
    ? decision.trace.map((step) => {
      const kindClass = step.kind === 'fallback' ? 'fallback' : step.kind === 'shorthand-subproperty' ? 'sub' : '';
      const kindLabel = step.kind === 'custom-property' ? '变量替换' : step.kind === 'fallback' ? '回退取值' : step.kind === 'shorthand-subproperty' ? '简写子属性' : '字面量';
      return `<div class="trace-step"><span class="kind ${kindClass}">${kindLabel}</span><div><code>${escapeHtml(step.name)}</code> = ${escapeHtml(step.value)}${step.sourceDeclarationId ? ` <span class="badge-mini src">来源 ${escapeHtml(step.sourceDeclarationId)}</span>` : '<span class="badge-mini">无来源编号</span>'}${step.viaFallback ? ' <span class="badge-mini">via fallback</span>' : ''}</div></div>`;
    }).join('')
    : '<p style="color:var(--muted)">本条未发生简写展开或变量替换。</p>';

  const cascadeText = decision.cascade.role === 'winner'
    ? `本条为 "${decision.name}" 在该选择器规则内的最终胜出声明`
    : decision.cascade.role === 'covered'
      ? `本条被 ${decision.cascade.winnerId ?? '?'} 覆盖（${decision.cascade.coverKind === 'shorthand-expansion' ? '后续简写展开的同名子属性' : '同类重复声明'}）`
      : '本条未进入层叠胜出（自身裁定未生效）';

  $('drawer-body').innerHTML = `
    <section class="detail-section">
      <h3>样式文本中的位置</h3>
      <div class="kv">
        <div class="k">行列</div><div class="v mono">第 ${decision.position.line} 行 · 第 ${decision.position.column} 列</div>
        <div class="k">字符区间</div><div class="v mono">[${decision.position.offset}, ${decision.position.endOffset})</div>
        <div class="k">选择器</div><div class="v mono">${escapeHtml(decision.selector)}</div>
      </div>
    </section>
    <section class="detail-section">
      <h3>声明原文（不得用替换值替代原文）</h3>
      <div class="raw-box">${escapeHtml(decision.rawText || '（空）')}</div>
    </section>
    <section class="detail-section">
      <h3>归一结果</h3>
      <div class="kv">
        <div class="k">归一属性名</div><div class="v mono">${escapeHtml(decision.name || '（无法归一）')} ${decision.nameEscaped ? '（原始名含 CSS 转义，已解码）' : ''}</div>
        <div class="k">归一取值</div><div class="v mono">${escapeHtml(decision.normalizedValue ?? 'null（未生效/无归一值）')}</div>
        <div class="k">裁定</div><div class="v"><span class="pill ${decision.status}">${decision.status === 'effective' ? '生效' : '未生效'}</span> ${decision.reasonCode ? `<span class="reason-tag r-${decision.reasonCode}">${escapeHtml(decision.reasonLabel ?? decision.reasonCode)}</span>` : ''}</div>
        ${decision.reasonDetail ? `<div class="k">原因说明</div><div class="v">${escapeHtml(decision.reasonDetail)}</div>` : ''}
        <div class="k">层叠归属</div><div class="v">${escapeHtml(cascadeText)}</div>
      </div>
    </section>
    <section class="detail-section">
      <h3>简写展开</h3>${expansionsHtml}
    </section>
    <section class="detail-section">
      <h3>变量回退与替换追溯</h3>${traceHtml}
    </section>
    ${decision.fixHint ? `<section class="detail-section"><h3>制图员修订建议（只改本条即可重提）</h3><div class="fix-box">${escapeHtml(decision.fixHint)}</div></section>` : ''}
  `;
  $('drawer').classList.remove('hidden');
  $('drawer').setAttribute('aria-hidden', 'false');
}

function closeDrawer() {
  $('drawer').classList.add('hidden');
  $('drawer').setAttribute('aria-hidden', 'true');
  state.selectedId = null;
  document.querySelectorAll('#rows tr.selected').forEach((tr) => tr.classList.remove('selected'));
}

async function adjudicatePayload(payload, { mode, batchName } = { mode: 'batch', batchName: state.batchName }) {
  const status = $('load-status');
  status.textContent = '裁定中…';
  try {
    const response = await fetch('/api/adjudicate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({}));
      throw new Error(error.error ?? `HTTP ${response.status}`);
    }
    const data = await response.json();
    state.mode = mode;
    state.batchName = batchName ?? state.batchName;
    state.result = data.result;
    state.comparison = data.comparison ?? null;
    state.filterStatus = 'all';
    state.filterReason = 'all';
    state.query = '';
    $('search').value = '';
    document.querySelectorAll('#status-seg button').forEach((btn) => btn.classList.toggle('active', btn.dataset.status === 'all'));
    renderVerdict();
    renderRows();
    status.textContent = `完成：${data.result.total} 条，耗时由本地引擎执行`;
  } catch (error) {
    status.textContent = `裁定失败：${error.message}`;
  }
}

$('run-btn').addEventListener('click', () => {
  const name = $('batch-select').value;
  state.batchName = name;
  adjudicatePayload({ batch: name }, { mode: 'batch', batchName: name });
});
$('batch-select').addEventListener('change', () => {
  const name = $('batch-select').value;
  state.batchName = name;
  adjudicatePayload({ batch: name }, { mode: 'batch', batchName: name });
});
$('search').addEventListener('input', (event) => {
  state.query = event.target.value;
  renderRows();
});
document.querySelectorAll('#status-seg button').forEach((button) => {
  button.addEventListener('click', () => {
    state.filterStatus = button.dataset.status;
    document.querySelectorAll('#status-seg button').forEach((btn) => btn.classList.toggle('active', btn === button));
    renderRows();
  });
});
$('drawer-close').addEventListener('click', closeDrawer);
$('drawer-mask').addEventListener('click', closeDrawer);
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape') closeDrawer();
});

$('paste-toggle-btn').addEventListener('click', () => {
  $('paste-panel').classList.toggle('hidden');
});
$('paste-close').addEventListener('click', () => {
  $('paste-panel').classList.add('hidden');
  $('batch-select').value = state.batchName === 'base' || state.batchName === 'release' || state.batchName.startsWith('edge-') ? state.batchName : 'base';
  adjudicatePayload({ batch: $('batch-select').value }, { mode: 'batch', batchName: $('batch-select').value });
});
$('paste-run').addEventListener('click', () => {
  const css = $('paste-text').value;
  if (!css.trim()) {
    $('load-status').textContent = '请先粘贴样式文本';
    return;
  }
  adjudicatePayload({ css }, { mode: 'paste', batchName: null });
});

adjudicatePayload({ batch: 'base' }, { mode: 'batch', batchName: 'base' });
