import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import MapCanvas, { type MapCanvasHandle } from './components/MapCanvas';
import AnnotationPanel from './components/AnnotationPanel';
import { seedAnnotations, segments, trailPoints, type AnnotationRecord } from './data/core';
import { frameLatency } from './lib/metrics';
import { loadStoredAnnotationState, mergeAnnotations, upsertAnnotation } from './lib/storage';
import { useFrameMark } from './lib/useFrameMark';

const PhotoPanel = lazy(() => import('./components/PhotoPanel'));
const ClimatePanel = lazy(() => import('./components/ClimatePanel'));

type PanelName = 'annotations' | 'photos' | 'climate' | null;

function PanelLoading({ testId }: { testId: string }) {
  useFrameMark();
  return (
    <aside className="side-panel panel-loading" data-testid={testId} aria-label="面板加载中">
      <div className="loading-state">正在加载按需功能包…</div>
    </aside>
  );
}

export default function App() {
  const mapRef = useRef<MapCanvasHandle | null>(null);
  const [storedState] = useState(() => loadStoredAnnotationState());
  const [annotations, setAnnotations] = useState<AnnotationRecord[]>(() => mergeAnnotations(seedAnnotations, storedState));
  const [panel, setPanel] = useState<PanelName>(null);
  const [selectedAnnotationId, setSelectedAnnotationId] = useState<string | null>(null);
  const [editor, setEditor] = useState<AnnotationRecord | null>(null);
  const [addingAnnotation, setAddingAnnotation] = useState(false);
  const [online, setOnline] = useState(() => navigator.onLine);

  useEffect(() => {
    const updateOnline = () => setOnline(navigator.onLine);
    window.addEventListener('online', updateOnline);
    window.addEventListener('offline', updateOnline);
    return () => {
      window.removeEventListener('online', updateOnline);
      window.removeEventListener('offline', updateOnline);
    };
  }, []);

  useEffect(() => {
    if (window.__TRAIL_STATE__) {
      window.__TRAIL_STATE__.panel = panel;
      window.__TRAIL_STATE__.online = online;
    }
  }, [panel, online]);

  const togglePanel = useCallback((name: Exclude<PanelName, null>) => {
    frameLatency.noteInput(`dock-${name}`, performance.now());
    setPanel((current) => (current === name ? null : name));
    setAddingAnnotation(false);
  }, []);

  const closePanel = useCallback(() => {
    setPanel(null);
    setEditor(null);
    setAddingAnnotation(false);
  }, []);

  const selectAnnotation = useCallback((annotationId: string) => {
    const annotation = annotations.find((item) => item.id === annotationId) ?? null;
    setSelectedAnnotationId(annotationId);
    setEditor(annotation);
    setPanel('annotations');
    setAddingAnnotation(false);
  }, [annotations]);

  const createAnnotation = useCallback(() => {
    const anchorPoint = trailPoints[Math.floor(trailPoints.length / 2)] ?? trailPoints[0];
    const draft: AnnotationRecord = {
      id: `AN-NEW-${Date.now()}`,
      segmentId: anchorPoint.segmentId,
      pointOrder: anchorPoint.order,
      x: Math.round((anchorPoint.x + (Math.random() - 0.5) * 18) * 10) / 10,
      y: Math.round((anchorPoint.y + (Math.random() - 0.5) * 18) * 10) / 10,
      title: '',
      body: '',
      author: '巡护员（本机）',
      createdAt: new Date().toISOString(),
      updatedAt: new Date().toISOString(),
      source: 'user',
    };
    setSelectedAnnotationId(null);
    setEditor(draft);
    setPanel('annotations');
    setAddingAnnotation(true);
  }, []);

  const createAtMapPosition = useCallback((position: { x: number; y: number }) => {
    let nearest = trailPoints[0];
    let nearestDistance = Number.POSITIVE_INFINITY;
    for (const point of trailPoints) {
      const distance = (point.x - position.x) ** 2 + (point.y - position.y) ** 2;
      if (distance < nearestDistance) {
        nearestDistance = distance;
        nearest = point;
      }
    }
    const draft: AnnotationRecord = {
      id: `AN-NEW-${Date.now()}`,
      segmentId: nearest.segmentId,
      pointOrder: nearest.order,
      x: position.x,
      y: position.y,
      title: '',
      body: '',
      author: '巡护员（本机）',
      createdAt: new Date().toISOString(),
      updatedAt: new Date().toISOString(),
      source: 'user',
    };
    setSelectedAnnotationId(null);
    setEditor(draft);
    setPanel('annotations');
    setAddingAnnotation(false);
  }, []);

  const saveAnnotation = useCallback((annotation: AnnotationRecord) => {
    const nextState = upsertAnnotation(annotation);
    const merged = mergeAnnotations(seedAnnotations, nextState);
    setAnnotations(merged);
    setEditor(annotation);
    setSelectedAnnotationId(annotation.id);
    if (window.__TRAIL_STATE__) {
      window.__TRAIL_STATE__.renderedAnnotations = merged.length;
    }
  }, []);

  return (
    <div className="app-shell" data-export={__EXPORT_CONDITION__} data-scale={__DATA_SCALE__}>
      <header className="app-header">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">山</span>
          <div className="brand-text">
            <h1>步道巡查地图页</h1>
            <p>巡护轨迹 · 设施照片 · 气候分面 · 离线标注</p>
          </div>
        </div>
        <div className="header-meta">
          <span className={`online-indicator ${online ? 'is-online' : 'is-offline'}`} data-testid="online-status">
            {online ? '在线' : '离线可读'}
          </span>
          <span
            className="build-badge"
            data-testid="build-badge"
            data-build-id={__BUILD_ID__}
            data-condition={__EXPORT_CONDITION__}
            data-scale={__DATA_SCALE__}
          >
            <strong>{__EXPORT_CONDITION__ === 'lite' ? '精简导出' : '完整导出'}</strong>
            <code>{__BUILD_ID__}</code>
            <em>×{__DATA_SCALE__}</em>
          </span>
        </div>
      </header>

      <main className="app-main" data-testid="app-main">
        <MapCanvas
          ref={mapRef}
          points={trailPoints}
          segments={segments}
          annotations={annotations}
          selectedAnnotationId={selectedAnnotationId}
          addingAnnotation={addingAnnotation}
          exportCondition={__EXPORT_CONDITION__}
          onSelectAnnotation={selectAnnotation}
          onCreateAt={createAtMapPosition}
        />

        <section className="route-summary" data-testid="route-summary" aria-label="首个可见轨迹视图摘要">
          <h2>首个可见轨迹视图</h2>
          <p>{segments.length} 个路段 · {trailPoints.length} 个轨迹点 · {annotations.length} 条标注</p>
          <ul className="segment-list">
            {segments.map((segment) => (
              <li key={segment.id}>
                <span className="segment-dot" style={{ background: ['#1f7a5a', '#2f8f6b', '#3f9b78', '#2470a8', '#b4792f', '#7a5aa6'][segment.order - 1] }} />
                {segment.order}. {segment.name}
                <small>{segment.lengthM}m</small>
              </li>
            ))}
          </ul>
          {addingAnnotation && <p className="map-pick-hint" data-testid="map-pick-hint">请在地图上点击标注落点</p>}
        </section>

        <nav className="bottom-dock" aria-label="巡护功能入口">
          <button
            type="button"
            className={`dock-button ${panel === 'annotations' ? 'is-active' : ''}`}
            data-testid="dock-annotations"
            onClick={() => togglePanel('annotations')}
          >
            <span className="dock-icon">注</span>
            <span>标注 {annotations.length}</span>
          </button>
          <button
            type="button"
            className={`dock-button ${panel === 'photos' ? 'is-active' : ''}`}
            data-testid="dock-photos"
            onClick={() => togglePanel('photos')}
          >
            <span className="dock-icon">照</span>
            <span>设施照片</span>
          </button>
          <button
            type="button"
            className={`dock-button ${panel === 'climate' ? 'is-active' : ''}`}
            data-testid="dock-climate"
            onClick={() => togglePanel('climate')}
          >
            <span className="dock-icon">候</span>
            <span>气候分面</span>
          </button>
          <button
            type="button"
            className="dock-button"
            data-testid="dock-reset-view"
            onClick={() => {
              frameLatency.noteInput('dock-reset-view', performance.now());
              mapRef.current?.resetView();
            }}
          >
            <span className="dock-icon">位</span>
            <span>复位视图</span>
          </button>
        </nav>

        {panel === 'annotations' && (
          <AnnotationPanel
            annotations={annotations}
            segments={segments}
            selectedId={selectedAnnotationId}
            editor={editor}
            onSelect={selectAnnotation}
            onNew={createAnnotation}
            onSave={saveAnnotation}
            onClose={closePanel}
          />
        )}

        {panel === 'photos' && (
          <Suspense fallback={<PanelLoading testId="photo-lazy-loading" />}>
            <PhotoPanel segments={segments} onClose={closePanel} />
          </Suspense>
        )}

        {panel === 'climate' && (
          <Suspense fallback={<PanelLoading testId="climate-lazy-loading" />}>
            <ClimatePanel segments={segments} onClose={closePanel} />
          </Suspense>
        )}
      </main>
    </div>
  );
}
