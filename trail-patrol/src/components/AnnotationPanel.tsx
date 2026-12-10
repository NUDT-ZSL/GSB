import { useEffect, useMemo, useState } from 'react';
import type { AnnotationRecord, SegmentInfo } from '../data/core';
import { frameLatency } from '../lib/metrics';
import { useFrameMark } from '../lib/useFrameMark';

interface AnnotationPanelProps {
  annotations: AnnotationRecord[];
  segments: SegmentInfo[];
  selectedId: string | null;
  editor: AnnotationRecord | null;
  onSelect: (annotationId: string) => void;
  onNew: () => void;
  onSave: (annotation: AnnotationRecord) => void;
  onClose: () => void;
}

export default function AnnotationPanel({
  annotations,
  segments,
  selectedId,
  editor,
  onSelect,
  onNew,
  onSave,
  onClose,
}: AnnotationPanelProps) {
  useFrameMark();
  const [segmentFilter, setSegmentFilter] = useState('all');
  const [query, setQuery] = useState('');
  const [title, setTitle] = useState('');
  const [body, setBody] = useState('');
  const [author, setAuthor] = useState('巡护员（本机）');

  useEffect(() => {
    if (editor) {
      setTitle(editor.title);
      setBody(editor.body);
      setAuthor(editor.author);
    } else {
      setTitle('');
      setBody('');
      setAuthor('巡护员（本机）');
    }
  }, [editor]);

  const segmentName = useMemo(() => {
    const map = new Map(segments.map((segment) => [segment.id, segment.name]));
    return (id: string) => map.get(id) ?? id;
  }, [segments]);

  const filtered = useMemo(() => {
    const keyword = query.trim().toLowerCase();
    return annotations.filter((annotation) => {
      if (segmentFilter !== 'all' && annotation.segmentId !== segmentFilter) return false;
      if (!keyword) return true;
      return `${annotation.title} ${annotation.body} ${annotation.author} ${segmentName(annotation.segmentId)}`.toLowerCase().includes(keyword);
    });
  }, [annotations, segmentFilter, query, segmentName]);

  const handleSave = () => {
    if (!editor || !title.trim() || !body.trim()) return;
    frameLatency.noteInput('annotation-save', performance.now());
    onSave({
      ...editor,
      title: title.trim(),
      body: body.trim(),
      author: author.trim() || '巡护员（本机）',
      updatedAt: new Date().toISOString(),
      source: editor.id.startsWith('AN-NEW-') ? 'user' : editor.source,
    });
  };

  return (
    <aside className="side-panel annotation-panel" data-testid="annotation-panel" aria-label="离线标注面板">
      <header className="panel-header">
        <div>
          <h2>离线标注</h2>
          <p>{annotations.length} 条 · 本机存储 · 断网可读</p>
        </div>
        <button type="button" className="icon-button" data-testid="panel-close" aria-label="关闭标注面板" onClick={onClose}>×</button>
      </header>

      <div className="panel-controls">
        <button
          type="button"
          className="primary-button"
          data-testid="annotation-new"
          onClick={() => {
            frameLatency.noteInput('annotation-new', performance.now());
            onNew();
          }}
        >
          新建标注
        </button>
        <label className="field">
          <span>路段筛选</span>
          <select
            data-testid="annotation-segment-filter"
            value={segmentFilter}
            onChange={(event) => setSegmentFilter(event.target.value)}
          >
            <option value="all">全部路段（{annotations.length}）</option>
            {segments.map((segment) => (
              <option key={segment.id} value={segment.id}>
                {segment.order}. {segment.name}（上一段巡查可在此检索）
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>关键词</span>
          <input
            data-testid="annotation-search"
            value={query}
            placeholder="如：护栏、照片、西岭"
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
      </div>

      {editor && (
        <section className="editor-card" data-testid="annotation-editor">
          <h3>{editor.id.startsWith('AN-NEW-') ? '新增标注' : `编辑 ${editor.id}`}</h3>
          <label className="field">
            <span>标题</span>
            <input data-testid="annotation-title-input" value={title} onChange={(event) => setTitle(event.target.value)} />
          </label>
          <label className="field">
            <span>巡查内容</span>
            <textarea data-testid="annotation-body-input" rows={3} value={body} onChange={(event) => setBody(event.target.value)} />
          </label>
          <label className="field">
            <span>记录人</span>
            <input data-testid="annotation-author-input" value={author} onChange={(event) => setAuthor(event.target.value)} />
          </label>
          <div className="editor-actions">
            <button type="button" className="primary-button" data-testid="annotation-save" onClick={handleSave} disabled={!title.trim() || !body.trim()}>
              保存到本机
            </button>
            <button type="button" className="ghost-button" data-testid="annotation-cancel" onClick={onClose}>关闭</button>
          </div>
        </section>
      )}

      <div className="panel-list" data-testid="annotation-list" aria-live="polite">
        {filtered.length === 0 && <p className="empty-state" data-testid="annotation-empty">没有匹配的标注</p>}
        {filtered.map((annotation) => (
          <button
            type="button"
            key={annotation.id}
            className={`annotation-item ${selectedId === annotation.id ? 'is-selected' : ''}`}
            data-testid="annotation-item"
            data-annotation-id={annotation.id}
            onClick={() => {
              frameLatency.noteInput('annotation-select', performance.now());
              onSelect(annotation.id);
            }}
          >
            <span className="item-title">{annotation.title}</span>
            <span className="item-meta">{segmentName(annotation.segmentId)} · {annotation.author} · {annotation.id}</span>
            <span className="item-body">{annotation.body}</span>
          </button>
        ))}
      </div>
    </aside>
  );
}
