const state = {
  data: null,
  tab: 'merged',
  mergedQuery: '',
  ledgerQuery: '',
  lineage: '',
  verdict: '',
  selectedId: null,
};

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

function escapeHtml(value) {
  return String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

function normalize(text) {
  return String(text ?? '').toLowerCase().replace(/\s+/g, '');
}

function badge(verdict) {
  return verdict === 'accept'
    ? '<span class="badge accept">可并入</span>'
    : '<span class="badge reject">需退回</span>';
}

function categoryTags(categories = []) {
  return `<div class="category-tags">${categories.map((category) => `<span class="category-tag">${escapeHtml(category)}</span>`).join('')}</div>`;
}

function renderStats(data) {
  const items = [
    [data.summary.total, '片段总数'],
    [data.summary.accepted, '可放行'],
    [data.summary.rejected, '需退回'],
    [data.summary.duplicateGroups, '重复世系组'],
  ];
  $('#stats').innerHTML = items.map(([value, label]) => `<div class="stat-chip"><b>${value}</b><span>${label}</span></div>`).join('');
}

function populateLineageFilter(data) {
  const select = $('#lineage-filter');
  const current = select.value;
  select.innerHTML = `<option value="">全部世系</option>${data.mergedLineages
    .map((lineage) => `<option value="${escapeHtml(lineage.lineageId)}">${escapeHtml(lineage.lineageId)} · ${escapeHtml(lineage.ancestorBranch)}</option>`)
    .join('')}`;
  select.value = current;
}

function filteredMergedLineages() {
  const query = normalize(state.mergedQuery);
  return state.data.mergedLineages.filter((lineage) => {
    if (state.lineage && lineage.lineageId !== state.lineage) return false;
    if (!query) return true;
    const haystack = normalize([
      lineage.lineageId,
      lineage.ancestorBranch,
      lineage.sourceFragmentIds.join(' '),
      lineage.pathAnnotations.join(' '),
      ...lineage.uniqueEntries.map((entry) => `${entry.text} ${entry.href ?? ''} ${entry.cellPath}`),
    ].join(' '));
    return haystack.includes(query);
  });
}

function renderMergedBoard() {
  const lineages = filteredMergedLineages();
  $('#merged-count').textContent = `显示 ${lineages.length} / ${state.data.mergedLineages.length} 个世系组`;
  const board = $('#merged-board');
  if (lineages.length === 0) {
    board.innerHTML = '<div class="empty-state">没有符合筛选条件的世系组。</div>';
    return;
  }
  board.innerHTML = lineages.map((lineage) => {
    const duplicate = lineage.sourceFragmentIds.length > 1;
    const sourceChips = lineage.sourceFragmentIds
      .map((id) => `<span class="chip">${escapeHtml(id)}</span>`)
      .join('');
    const pathItems = lineage.pathAnnotations.slice(0, 6)
      .map((path) => `<li>${escapeHtml(path)}</li>`)
      .join('');
    return `
      <article class="lineage-card" data-lineage-id="${escapeHtml(lineage.lineageId)}">
        <header class="lineage-card-header">
          <div>
            <h3>${escapeHtml(lineage.lineageId)}</h3>
            <p>祖先分支：${escapeHtml(lineage.ancestorBranch)}</p>
          </div>
          <div class="chip-row">
            ${duplicate ? '<span class="chip duplicate">重复提交已合并</span>' : '<span class="chip accept">单份提交</span>'}
            <span class="chip">唯一文字 ${lineage.uniqueTextCount}</span>
            ${sourceChips}
          </div>
        </header>
        <div class="annotation-bar">
          <strong>归属行段与单元路径：</strong>
          <ul class="path-list">${pathItems}</ul>
          ${lineage.pathAnnotations.length > 6 ? `<div>其余 ${lineage.pathAnnotations.length - 6} 条路径见片段台账与 Chromium 对账报告。</div>` : ''}
        </div>
        <div class="merged-table" aria-label="${escapeHtml(lineage.lineageId)} 合并世系表">
          ${lineage.mergedHtml || '<div class="empty-inline">该片段为空白行或仅含注释，无可见文字；其行段与单元路径保留在逐片段台账中。</div>'}
        </div>
      </article>`;
  }).join('');
}

function filteredLedger() {
  const query = normalize(state.ledgerQuery);
  return state.data.ledger.filter((entry) => {
    if (state.verdict && entry.verdict !== state.verdict) return false;
    if (!query) return true;
    const haystack = normalize([
      entry.id,
      entry.lineageId,
      entry.ancestorBranch,
      entry.form,
      entry.categories.join(' '),
      entry.cellPaths.join(' '),
      entry.issues.map((issue) => `${issue.category} ${issue.code} ${issue.path} ${issue.message}`).join(' '),
    ].join(' '));
    return haystack.includes(query);
  });
}

function renderLedger() {
  const entries = filteredLedger();
  $('#ledger-count').textContent = `显示 ${entries.length} / ${state.data.ledger.length} 个片段；可放行与退回之和等于本批总数 ${state.data.summary.total}`;
  const body = $('#ledger-body');
  if (entries.length === 0) {
    body.innerHTML = '<tr><td colspan="6"><div class="empty-state">没有符合筛选条件的片段。</div></td></tr>';
    return;
  }
  body.innerHTML = entries.map((entry) => {
    const paths = entry.cellPaths.slice(0, 2)
      .map((path) => `<div class="mono">${escapeHtml(path)}</div>`)
      .join('');
    const morePaths = entry.cellPaths.length > 2 ? `<div class="mono">+${entry.cellPaths.length - 2} 条路径</div>` : '';
    const evidence = entry.verdict === 'reject'
      ? `<span class="evidence-count">${entry.issueCount} 条依据</span>`
      : '<span class="chip accept">结构通过</span>';
    return `
      <tr class="ledger-row" data-fragment-id="${escapeHtml(entry.id)}" tabindex="0" role="button" aria-label="查看 ${escapeHtml(entry.id)} 详情">
        <td><strong>${escapeHtml(entry.id)}</strong><div class="mono">${escapeHtml(entry.form)}</div></td>
        <td><div>${escapeHtml(entry.lineageId)}</div><div class="muted">${escapeHtml(entry.ancestorBranch)}</div></td>
        <td>${categoryTags(entry.categories)}</td>
        <td>${badge(entry.verdict)}</td>
        <td class="path-cell">${paths}${morePaths}</td>
        <td>${evidence}</td>
      </tr>`;
  }).join('');
}

function issueCard(issue) {
  const range = issue.range ?? {};
  const bytes = `${range.byteStart ?? 0}–${range.byteEnd ?? 0}`;
  return `
    <article class="issue-card">
      <h4>${escapeHtml(issue.category)} · ${escapeHtml(issue.code)}</h4>
      <div>${escapeHtml(issue.message)}</div>
      <div class="issue-meta">
        <span>定位路径：<code>${escapeHtml(issue.path)}</code></span>
        <span>片段内 UTF-8 字节区间：<code>[${bytes})</code></span>
      </div>
      ${issue.excerpt ? `<code class="issue-excerpt">${escapeHtml(issue.excerpt)}</code>` : ''}
    </article>`;
}

function openDrawer(fragmentId) {
  const entry = state.data.ledger.find((item) => item.id === fragmentId);
  if (!entry) return;
  state.selectedId = fragmentId;
  $('#drawer-title').textContent = `片段 ${entry.id}`;
  $('#drawer-subtitle').textContent = `${entry.lineageId} · ${entry.ancestorBranch} · ${entry.form}`;
  const metadata = `
    <dl class="detail-grid">
      <dt>裁定</dt><dd>${badge(entry.verdict)}</dd>
      <dt>字节长度</dt><dd class="mono">${entry.byteLength} bytes</dd>
      <dt>形态类别</dt><dd>${categoryTags(entry.categories)}</dd>
      <dt>行段</dt><dd>${entry.rowSegments.map((item) => `<div class="mono">${escapeHtml(item)}</div>`).join('')}</dd>
      <dt>单元路径</dt><dd>${entry.cellPaths.map((item) => `<div class="mono">${escapeHtml(item)}</div>`).join('')}</dd>
    </dl>`;
  if (entry.verdict === 'reject') {
    $('#drawer-body').innerHTML = `${metadata}<h3>可定位退回依据（志愿者只需修改该片段）</h3>${entry.issues.map(issueCard).join('')}`;
  } else {
    $('#drawer-body').innerHTML = `${metadata}<h3>浏览器重排后的规范归属表格</h3><div class="preview-table">${entry.canonicalHtml ?? ''}</div>`;
  }
  const drawer = $('#drawer');
  drawer.hidden = false;
  drawer.setAttribute('aria-hidden', 'false');
  $('#drawer-close').focus();
}

function closeDrawer() {
  const drawer = $('#drawer');
  drawer.hidden = true;
  drawer.setAttribute('aria-hidden', 'true');
  state.selectedId = null;
}

function switchTab(tab) {
  state.tab = tab;
  $$('.tab-button').forEach((button) => button.classList.toggle('active', button.dataset.tab === tab));
  $('#tab-merged').classList.toggle('active', tab === 'merged');
  $('#tab-ledger').classList.toggle('active', tab === 'ledger');
  $('#tab-merged').hidden = tab !== 'merged';
  $('#tab-ledger').hidden = tab !== 'ledger';
  if (tab === 'ledger') renderLedger();
}

function bindEvents() {
  $$('.tab-button').forEach((button) => button.addEventListener('click', () => switchTab(button.dataset.tab)));
  $('#merged-search').addEventListener('input', (event) => {
    state.mergedQuery = event.target.value;
    renderMergedBoard();
  });
  $('#ledger-search').addEventListener('input', (event) => {
    state.ledgerQuery = event.target.value;
    renderLedger();
  });
  $('#lineage-filter').addEventListener('change', (event) => {
    state.lineage = event.target.value;
    renderMergedBoard();
  });
  $('#verdict-filter').addEventListener('change', (event) => {
    state.verdict = event.target.value;
    renderLedger();
  });
  $('#ledger-body').addEventListener('click', (event) => {
    const row = event.target.closest('.ledger-row');
    if (row) openDrawer(row.dataset.fragmentId);
  });
  $('#ledger-body').addEventListener('keydown', (event) => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    const row = event.target.closest('.ledger-row');
    if (row) {
      event.preventDefault();
      openDrawer(row.dataset.fragmentId);
    }
  });
  $('#drawer-close').addEventListener('click', closeDrawer);
  $$('[data-close-drawer]').forEach((mask) => mask.addEventListener('click', closeDrawer));
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !$('#drawer').hidden) closeDrawer();
  });
}

async function main() {
  try {
    const response = await fetch('./generated/public-state.json', { cache: 'no-store' });
    if (!response.ok) throw new Error(`public-state.json HTTP ${response.status}`);
    state.data = await response.json();
    renderStats(state.data);
    populateLineageFilter(state.data);
    renderMergedBoard();
    renderLedger();
    bindEvents();
    window.__publicReady = true;
    window.__publicState = state.data;
  } catch (error) {
    $('#merged-board').innerHTML = `<div class="empty-state">公开视图数据尚未生成：${escapeHtml(error.message)}<br/>请先运行 <code>npm run generate &amp;&amp; npm run build-view</code> 或 <code>./scripts/run-acceptance.sh</code>。</div>`;
    window.__publicError = String(error);
  }
}

window.__extractPublicAudit = () => {
  const cards = Array.from(document.querySelectorAll('#merged-board .lineage-card')).map((card) => {
    const table = card.querySelector('.merged-table table');
    const textNodes = [];
    if (table) {
      const walker = document.createTreeWalker(table, NodeFilter.SHOW_TEXT);
      let node;
      while ((node = walker.nextNode())) {
        if ((node.nodeValue ?? '').trim()) textNodes.push(node.nodeValue ?? '');
      }
    }
    return {
      id: card.getAttribute('data-lineage-id') ?? '',
      textNodes,
      html: card.querySelector('.merged-table')?.innerHTML ?? '',
    };
  });
  const ledgerIds = Array.from(document.querySelectorAll('#ledger-body .ledger-row')).map((row) => row.getAttribute('data-fragment-id') ?? '');
  const boardHtml = document.querySelector('#merged-board')?.innerHTML ?? '';
  return {
    cards,
    ledgerIds,
    dangerous: /<script|onerror\s*=|javascript:/i.test(boardHtml),
    ready: window.__publicReady === true,
  };
};

void main();
