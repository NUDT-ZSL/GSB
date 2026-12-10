import { useState } from 'react';
import { CATEGORY_META } from '../core';
import type { FieldResult, RecordResult } from '../core';

interface DetailDrawerProps {
  record: RecordResult;
  sourceText: string;
  onClose: () => void;
}

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = document.createElement('textarea');
    area.value = text;
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.select();
    let ok = false;
    try {
      ok = document.execCommand('copy');
    } catch {
      ok = false;
    }
    document.body.removeChild(area);
    return ok;
  }
}

function RawFieldBlock({ field, sourceText }: { field: FieldResult; sourceText: string }) {
  const [copied, setCopied] = useState(false);
  const sourceFragment = sourceText.slice(field.tokenStart, field.tokenEnd);
  return (
    <div className="raw-block">
      <h4>
        <span>字段「{field.field}」还原文本（与期望文本逐字符一致）</span>
        <button
          type="button"
          className="copy-btn"
          onClick={async () => {
            const ok = await copyText(field.value);
            if (ok) {
              setCopied(true);
              window.setTimeout(() => setCopied(false), 1500);
            }
          }}
        >
          {copied ? '已复制' : '复制还原文本'}
        </button>
      </h4>
      <textarea readOnly value={field.value} aria-label={`${field.field}还原文本`} />
      <h4 style={{ marginTop: 8 }}>CSV 源片段（含原始引号区间）</h4>
      <textarea className="source-fragment" readOnly value={sourceFragment} aria-label={`${field.field}CSV源片段`} />
    </div>
  );
}

export default function DetailDrawer({ record, sourceText, onClose }: DetailDrawerProps) {
  const quarantinedFields = record.fields.filter((field) => field.verdict === 'quarantine');
  return (
    <>
      <div className="drawer-backdrop" onClick={onClose} aria-hidden="true" />
      <aside className="drawer" role="dialog" aria-modal="true" aria-label={`记录 ${record.index} 的隔离依据与原始内容`}>
        <div className="drawer-header">
          <div>
            <h2>
              记录 #{record.index} · {record.recordNo}
              <span className={`verdict-badge ${record.rowVerdict}`} style={{ marginLeft: 8 }}>
                {record.rowVerdict === 'pass' ? '可预览' : '需隔离'}
              </span>
            </h2>
            <div className="drawer-meta">
              <span>CSV 数据行号：{record.index}</span>
              <span>起始源行：{record.recordLine}</span>
              <span>命中字段：{quarantinedFields.length}</span>
              <span>依据条数：{record.reasons.length}</span>
            </div>
          </div>
          <button type="button" onClick={onClose} aria-label="关闭详情">关闭</button>
        </div>
        <div className="drawer-body">
          {record.reasons.length === 0 ? (
            <div className="reason-card" style={{ borderLeftColor: 'var(--pass)' }}>
              <h3>该记录全部字段符合字段格式说明，可并入试验台账。</h3>
              <p>各单元格可见文本与 CSV 还原期望文本逐字符一致，未命中任何隔离类别。</p>
            </div>
          ) : (
            record.reasons.map((reason, position) => (
              <div className="reason-card" key={`${reason.category}-${reason.field}-${position}`}>
                <h3>
                  <span className={`category-tag cat-${reason.category}`}>
                    {CATEGORY_META[reason.category].label}（{reason.category}）
                  </span>
                  <span>字段名：{reason.field}</span>
                </h3>
                <p>{reason.message}</p>
                <div className="audit-evidence">证据片段：{reason.evidence}</div>
              </div>
            ))
          )}
          {quarantinedFields.map((field) => (
            <RawFieldBlock key={field.field} field={field} sourceText={sourceText} />
          ))}
          {record.rowVerdict === 'quarantine' && (
            <p className="audit-message">
              试验员可按记录序号 #{record.index} 定位上述字段，复制还原文本后只对该字段返工重录，无需整批退回。
            </p>
          )}
        </div>
      </aside>
    </>
  );
}
