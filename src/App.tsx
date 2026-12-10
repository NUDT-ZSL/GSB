import { useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { CATEGORY_META, serializeCsv, withBom } from './core';
import type { CategoryCode, RecordResult } from './core';
import { session } from './session';
import DetailDrawer from './components/DetailDrawer';
import SpecDialog from './components/SpecDialog';

const CATEGORY_ORDER: CategoryCode[] = [
  'control-character',
  'markup-structure',
  'event-handler',
  'script-protocol',
  'template-marker',
];

function formatMb(bytes: number): string {
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

function browserHeapMb(): string | null {
  const memory = (performance as Performance & { memory?: { usedJSHeapSize?: number } }).memory;
  return memory?.usedJSHeapSize ? formatMb(memory.usedJSHeapSize) : null;
}

export default function App() {
  const state = useSyncExternalStore(session.subscribe, session.getSnapshot);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [flashIndex, setFlashIndex] = useState<number | null>(null);

  const batch = state.batch;

  const visibleRecords = useMemo(() => {
    if (!batch) return [];
    const keyword = state.query.trim().toLowerCase();
    return batch.records.filter((record) => {
      if (state.filter !== 'all' && record.rowVerdict !== state.filter) return false;
      if (!keyword) return true;
      const haystack = [
        record.recordNo,
        ...batch.headers.map((header) => record.cells[header] ?? ''),
      ].join('\n').toLowerCase();
      return haystack.includes(keyword);
    });
  }, [batch, state.filter, state.query]);

  const openRecord: RecordResult | null = batch && state.openIndex !== null
    ? batch.records.find((record) => record.index === state.openIndex) ?? null
    : null;

  const handleFile = async (file: File | undefined) => {
    if (!file) return;
    const text = await file.text();
    await session.importText(file.name, text);
  };

  const locateRecord = (index: number) => {
    session.setFilter('all');
    session.setQuery('');
    session.openRecord(index);
    setFlashIndex(index);
    window.setTimeout(() => {
      document
        .querySelector(`tr[data-row-index="${index}"]`)
        ?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }, 80);
    window.setTimeout(() => setFlashIndex(null), 1800);
  };

  const exportLedger = () => {
    if (!batch) return;
    const passRecords = batch.records.filter((record) => record.rowVerdict === 'pass');
    const csv = withBom(serializeCsv(batch.headers, passRecords.map((record) => record.cells)));
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = `拉伸试验通过台账_${passRecords.length}条.csv`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(url);
  };

  const handleDrop = (event: React.DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    session.setDragOver(false);
    const file = event.dataTransfer.files?.[0];
    void handleFile(file);
  };

  const heapMb = browserHeapMb();

  return (
    <div
      className="app"
      onDragOver={(event) => {
        event.preventDefault();
        if (!state.dragOver) session.setDragOver(true);
      }}
      onDragLeave={(event) => {
        if (event.currentTarget === event.target) session.setDragOver(false);
      }}
      onDrop={handleDrop}
    >
      {state.dragOver && <div className="drop-overlay">松开以导入 CSV 文件</div>}

      <header className="app-header">
        <div>
          <h1>拉伸试验记录上传预览台</h1>
          <p className="subtitle">
            CSV 字段按同源格式说明逐字符还原 · 字段级两档裁定 · 隔离依据可按记录序号回读
          </p>
        </div>
        <div className="header-actions">
          <button type="button" data-testid="open-spec" onClick={() => session.setSpecOpen(true)}>
            字段格式说明
          </button>
          <button
            type="button"
            className="primary"
            data-testid="export-ledger"
            onClick={exportLedger}
            disabled={!batch || batch.passCount === 0}
          >
            导出通过台账（{batch?.passCount ?? 0}）
          </button>
        </div>
      </header>

      <section className="card toolbar" aria-label="导入与批次控制">
        <div className="dataset-buttons">
          <button
            type="button"
            data-testid="load-50"
            onClick={() => void session.loadDataset('50')}
            disabled={state.loading}
          >
            载入 50 条样例
          </button>
          <button
            type="button"
            className="primary"
            data-testid="load-500"
            onClick={() => void session.loadDataset('500')}
            disabled={state.loading}
          >
            {state.loading ? '处理中…' : '载入 500 条样例'}
          </button>
          <label className="file-button">
            导入本地 CSV
            <input
              ref={fileInputRef}
              type="file"
              accept=".csv,text/csv"
              data-testid="file-input"
              onChange={(event) => {
                void handleFile(event.target.files?.[0]);
                event.target.value = '';
              }}
            />
          </label>
          <button
            type="button"
            data-testid="reload-current"
            onClick={() => void session.reloadCurrent()}
            disabled={!batch}
          >
            重新导入当前批次
          </button>
          <button
            type="button"
            data-testid="repeat-check"
            onClick={() => session.runRepeatCheck()}
            disabled={!batch}
          >
            重复导入一致性校验
          </button>
          {state.repeatCheck && (
            <span className={state.repeatCheck.ok ? 'repeat-ok' : 'repeat-bad'} data-testid="repeat-check-result">
              {state.repeatCheck.ok
                ? `重复处理 ${state.repeatCheck.compared} 条，结论与文本全部一致`
                : `发现 ${state.repeatCheck.mismatches} 处不一致`}
            </span>
          )}
        </div>

        <div className="toolbar-meta" data-testid="batch-meta">
          {batch ? (
            <>
              <span>来源：<strong>{state.sourceName}</strong></span>
              <span>记录数：<strong>{batch.records.length}</strong></span>
              <span>逐记录裁定时延 p95：<strong>{batch.timing.p95Ms.toFixed(3)} ms</strong>（界限 12 ms）</span>
              <span>最长：<strong>{batch.timing.maxMs.toFixed(3)} ms</strong>（界限 40 ms）</span>
              {heapMb && <span>页面 JS 堆已用：<strong>{heapMb}</strong></span>}
              <span>调试接口：<code>window.__TENSILE_PREVIEW__</code></span>
            </>
          ) : (
            <span>尚未导入数据：可点击上方样例按钮，或选择/拖入符合字段格式说明的本地 CSV。</span>
          )}
        </div>

        <div className="filters-row">
          <div className="filter-group" role="group" aria-label="按结论筛选">
            {([
              ['all', `全部 ${batch?.records.length ?? 0}`],
              ['pass', `可预览 ${batch?.passCount ?? 0}`],
              ['quarantine', `需隔离 ${batch?.quarantineCount ?? 0}`],
            ] as const).map(([value, label]) => (
              <button
                key={value}
                type="button"
                className={state.filter === value ? 'active' : ''}
                data-filter={value}
                data-testid={`filter-${value}`}
                onClick={() => session.setFilter(value)}
              >
                {label}
              </button>
            ))}
          </div>
          <input
            className="search-input"
            type="search"
            placeholder="按记录序号、样品名或备注内容定位"
            aria-label="关键字定位"
            value={state.query}
            onChange={(event) => session.setQuery(event.target.value)}
          />
          <span className="chip" data-testid="visible-count">当前显示 {visibleRecords.length} 条</span>
        </div>
      </section>

      {state.error && <div className="error-banner" role="alert">{state.error}</div>}

      {batch && (
        <section className="summary-strip" aria-label="批次结论统计">
          <div className="stat-card">
            <div className="stat-label">记录总数</div>
            <div className="stat-value">{batch.records.length}</div>
          </div>
          <div className="stat-card pass">
            <div className="stat-label">可预览（进入台账）</div>
            <div className="stat-value" data-testid="count-pass">{batch.passCount}</div>
          </div>
          <div className="stat-card quarantine">
            <div className="stat-label">需隔离（字段返工）</div>
            <div className="stat-value" data-testid="count-quarantine">{batch.quarantineCount}</div>
          </div>
          <div className="stat-card">
            <div className="stat-label">命中字段数</div>
            <div className="stat-value">{batch.fieldViolationCount}</div>
          </div>
          <div className="stat-card" style={{ minWidth: 260 }}>
            <div className="stat-label">判定类别分布（依据条数）</div>
            <div className="category-breakdown" style={{ marginTop: 6 }}>
              {CATEGORY_ORDER.map((category) => (
                <span key={category} className={`category-tag cat-${category}`} data-category={category}>
                  {CATEGORY_META[category].label} {batch.categoryCounts[category] ?? 0}
                </span>
              ))}
            </div>
          </div>
        </section>
      )}

      <section className="card table-card" aria-label="试验记录预览表">
        <div className="table-scroll" id="table-scroll">
          <table id="preview-table">
            <thead>
              <tr>
                <th className="col-ord">#</th>
                {batch?.headers.map((header) => <th key={header} data-header={header}>{header}</th>)}
                <th className="col-verdict">两档结论</th>
                <th className="col-actions">依据/回读</th>
              </tr>
            </thead>
            <tbody>
              {visibleRecords.map((record) => (
                <tr
                  key={record.index}
                  data-row-index={record.index}
                  className={`${record.rowVerdict === 'quarantine' ? 'row-quarantined' : 'row-pass'}${flashIndex === record.index ? ' row-flash' : ''}`}
                >
                  <td className="col-ord">{record.index}</td>
                  {batch?.headers.map((header) => {
                    const field = record.fields.find((item) => item.field === header);
                    const quarantined = field?.verdict === 'quarantine';
                    return (
                      <td
                        key={header}
                        className={`field-cell${quarantined ? ' field-quarantined' : ''}`}
                        data-field={header}
                      >
                        <span className="cell-text" data-cell-text>{record.cells[header] ?? ''}</span>
                      </td>
                    );
                  })}
                  <td className="col-verdict">
                    <span className={`verdict-badge ${record.rowVerdict}`} data-verdict={record.rowVerdict}>
                      {record.rowVerdict === 'pass' ? '可预览' : '需隔离'}
                    </span>
                  </td>
                  <td className="col-actions">
                    <button
                      type="button"
                      data-testid={`detail-open-${record.index}`}
                      onClick={() => session.openRecord(record.index)}
                    >
                      {record.reasons.length > 0 ? `依据 ${record.reasons.length}` : '查看'}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {!batch && (
            <div className="empty-state">
              <p>预览台就绪。请载入 50 条或 500 条同源样例，也可以直接选择本地拉伸试验记录 CSV。</p>
              <p>所有单元格均以纯文本逐字符渲染，字段值不会形成任何页面元素或脚本。</p>
            </div>
          )}
          {batch && visibleRecords.length === 0 && (
            <div className="empty-state">当前筛选/关键字下没有记录。</div>
          )}
        </div>
      </section>

      {batch && (
        <section className="card audit-panel" aria-label="隔离依据回读摘要">
          <h2>
            隔离依据回读摘要
            <span className="audit-count" data-testid="audit-summary">
              共 {batch.auditTotal} 条依据；回读页上限 {batch.auditCap} 条/页，当前回读 {batch.auditEntries.length} 条；
              每条记录的完整依据可在表格行内按记录序号查看
            </span>
          </h2>
          <ul className="audit-list">
            {batch.auditEntries.map((entry) => (
              <li className="audit-item" key={entry.cursor} data-audit-cursor={entry.cursor}>
                <button type="button" data-testid={`audit-locate-${entry.index}`} onClick={() => locateRecord(entry.index)}>
                  #{entry.index} · {entry.recordNo} · {entry.field} · {CATEGORY_META[entry.category].label}
                </button>
                <span className="audit-message">{entry.message}</span>
                <code className="audit-evidence">{entry.evidence}</code>
              </li>
            ))}
          </ul>
        </section>
      )}

      <footer className="app-footer">
        处理内核为纯 TypeScript 实现（`src/core`），与页面共用同一解析与裁定逻辑；
        验收脚本见 `tests/app.spec.ts`、`tests/core.test.ts` 与 `scripts/bench.mjs`。
      </footer>

      {state.specOpen && <SpecDialog onClose={() => session.setSpecOpen(false)} />}
      {openRecord && batch && (
        <DetailDrawer record={openRecord} sourceText={state.sourceText} onClose={() => session.closeRecord()} />
      )}
    </div>
  );
}
