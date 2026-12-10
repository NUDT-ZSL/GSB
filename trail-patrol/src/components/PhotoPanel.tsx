import { useEffect, useMemo, useRef, useState } from 'react';
import type { SegmentInfo } from '../data/core';
import { loadPhotoCatalog, type PhotoCatalog, type PhotoRecord } from '../data/catalogs';
import { frameLatency } from '../lib/metrics';
import { useFrameMark } from '../lib/useFrameMark';

const ROW_HEIGHT = 96;
const OVERSCAN = 5;

interface PhotoPanelProps {
  segments: SegmentInfo[];
  onClose: () => void;
}

export default function PhotoPanel({ segments, onClose }: PhotoPanelProps) {
  useFrameMark();
  const [catalog, setCatalog] = useState<PhotoCatalog | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [segmentFilter, setSegmentFilter] = useState('all');
  const [query, setQuery] = useState('');
  const [scrollTop, setScrollTop] = useState(0);
  const [viewportHeight, setViewportHeight] = useState(520);
  const [selectedIndex, setSelectedIndex] = useState<number | null>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    let cancelled = false;
    loadPhotoCatalog()
      .then((value) => {
        if (!cancelled) setCatalog(value);
      })
      .catch((cause: unknown) => {
        if (!cancelled) setError(cause instanceof Error ? cause.message : String(cause));
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    const element = scrollRef.current;
    if (!element) return;
    const updateHeight = () => setViewportHeight(element.clientHeight);
    updateHeight();
    const observer = new ResizeObserver(updateHeight);
    observer.observe(element);
    return () => observer.disconnect();
  }, [catalog]);

  const segmentName = useMemo(() => {
    const map = new Map(segments.map((segment) => [segment.id, segment.name]));
    return (id: string) => map.get(id) ?? id;
  }, [segments]);

  const filtered = useMemo<PhotoRecord[]>(() => {
    if (!catalog) return [];
    const keyword = query.trim().toLowerCase();
    return catalog.photos.filter((photo) => {
      if (segmentFilter !== 'all' && photo.segmentId !== segmentFilter) return false;
      if (!keyword) return true;
      return `${photo.id} ${photo.title} ${photo.conditionNote} ${segmentName(photo.segmentId)}`.toLowerCase().includes(keyword);
    });
  }, [catalog, segmentFilter, query, segmentName]);

  useEffect(() => {
    setSelectedIndex(null);
    setScrollTop(0);
    if (scrollRef.current) scrollRef.current.scrollTop = 0;
  }, [segmentFilter, query]);

  const startIndex = Math.max(0, Math.floor(scrollTop / ROW_HEIGHT) - OVERSCAN);
  const endIndex = Math.min(filtered.length, Math.ceil((scrollTop + viewportHeight) / ROW_HEIGHT) + OVERSCAN);
  const visiblePhotos = filtered.slice(startIndex, endIndex);
  const selectedPhoto = selectedIndex === null ? null : filtered[selectedIndex] ?? null;

  const openPhoto = (index: number) => {
    frameLatency.noteInput('photo-expand', performance.now());
    setSelectedIndex(index);
  };

  const moveLightbox = (delta: number) => {
    if (selectedIndex === null || filtered.length === 0) return;
    frameLatency.noteInput('photo-lightbox-next', performance.now());
    setSelectedIndex((current) => {
      if (current === null) return current;
      return (current + delta + filtered.length) % filtered.length;
    });
  };

  const closeLightbox = () => {
    frameLatency.noteInput('photo-lightbox-close', performance.now());
    setSelectedIndex(null);
  };

  return (
    <aside className="side-panel photo-panel" data-testid="photo-panel" aria-label="设施照片面板">
      <header className="panel-header">
        <div>
          <h2>设施照片</h2>
          <p data-testid="photo-count">{catalog ? `${filtered.length} / ${catalog.meta.count} 条记录` : '正在读取照片目录…'}</p>
        </div>
        <button type="button" className="icon-button" data-testid="panel-close" aria-label="关闭照片面板" onClick={onClose}>×</button>
      </header>

      <div className="panel-controls">
        <label className="field">
          <span>路段</span>
          <select
            data-testid="photo-segment-filter"
            value={segmentFilter}
            onChange={(event) => setSegmentFilter(event.target.value)}
          >
            <option value="all">全部路段</option>
            {segments.map((segment) => (
              <option key={segment.id} value={segment.id}>{segment.order}. {segment.name}</option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>检索</span>
          <input data-testid="photo-search" value={query} placeholder="设施 / 编号 / 路段" onChange={(event) => setQuery(event.target.value)} />
        </label>
      </div>

      {error && <p className="error-state" data-testid="photo-error">照片目录读取失败：{error}</p>}
      {!catalog && !error && <div className="loading-state" data-testid="photo-loading">正在加载本地照片目录…</div>}

      <div
        ref={scrollRef}
        className="photo-scroll"
        data-testid="photo-list"
        onScroll={(event) => setScrollTop(event.currentTarget.scrollTop)}
      >
        <div style={{ height: filtered.length * ROW_HEIGHT, position: 'relative' }}>
          <div style={{ transform: `translateY(${startIndex * ROW_HEIGHT}px)` }}>
            {visiblePhotos.map((photo, offset) => {
              const index = startIndex + offset;
              return (
                <button
                  type="button"
                  key={photo.id}
                  className="photo-row"
                  data-testid="photo-thumb"
                  data-photo-id={photo.id}
                  onClick={() => openPhoto(index)}
                >
                  <img src={photo.thumb} alt={photo.title} loading="lazy" decoding="async" width={96} height={64} />
                  <span className="photo-row-text">
                    <strong>{photo.title}</strong>
                    <small>{photo.id} · {segmentName(photo.segmentId)} · {photo.capturedAt.slice(0, 10)}</small>
                    <small>{photo.conditionNote}</small>
                  </span>
                </button>
              );
            })}
          </div>
        </div>
      </div>

      {selectedPhoto && (
        <div className="lightbox-backdrop" data-testid="photo-lightbox" role="dialog" aria-modal="true" aria-label={`${selectedPhoto.title}大图`}>
          <div className="lightbox-card">
            <button type="button" className="lightbox-nav lightbox-prev" data-testid="lightbox-prev" aria-label="上一张" onClick={() => moveLightbox(-1)}>‹</button>
            <div className="lightbox-image-wrap">
              <img data-testid="lightbox-image" src={selectedPhoto.src} alt={selectedPhoto.title} />
              <div className="lightbox-caption">
                <strong data-testid="lightbox-title">{selectedPhoto.title}</strong>
                <span>{selectedPhoto.id} · {segmentName(selectedPhoto.segmentId)} · {selectedPhoto.capturedAt}</span>
                <span>{selectedPhoto.conditionNote}</span>
              </div>
            </div>
            <button type="button" className="lightbox-nav lightbox-next" data-testid="lightbox-next" aria-label="下一张" onClick={() => moveLightbox(1)}>›</button>
            <button type="button" className="lightbox-close" data-testid="lightbox-close" aria-label="关闭灯箱" onClick={closeLightbox}>×</button>
          </div>
        </div>
      )}
    </aside>
  );
}
