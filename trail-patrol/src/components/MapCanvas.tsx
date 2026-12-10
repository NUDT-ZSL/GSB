import { useCallback, useEffect, useImperativeHandle, useRef, forwardRef, type Ref, type PointerEvent as ReactPointerEvent } from 'react';
import type { AnnotationRecord, SegmentInfo, TrailPoint } from '../data/core';
import { frameLatency } from '../lib/metrics';
import { clamp, fitTransform, screenToWorld, zoomAt, type ViewTransform } from '../lib/geometry';

export interface MapCanvasHandle {
  getView: () => ViewTransform | null;
  getCenterWorld: () => { x: number; y: number };
  resetView: () => void;
}

interface MapCanvasProps {
  points: TrailPoint[];
  segments: SegmentInfo[];
  annotations: AnnotationRecord[];
  selectedAnnotationId: string | null;
  addingAnnotation: boolean;
  exportCondition: 'lite' | 'full';
  onSelectAnnotation: (annotationId: string) => void;
  onCreateAt: (position: { x: number; y: number }) => void;
  onViewChange?: (view: ViewTransform, size: { width: number; height: number }) => void;
}

interface DragGesture {
  pointerId: number;
  mode: 'pan' | 'zoom';
  startX: number;
  startY: number;
  lastX: number;
  lastY: number;
  moved: boolean;
  startTransform: ViewTransform;
}

const SEGMENT_COLORS = ['#1f7a5a', '#2f8f6b', '#3f9b78', '#2470a8', '#b4792f', '#7a5aa6'];

function MapCanvasComponent(
  {
    points,
    segments,
    annotations,
    selectedAnnotationId,
    addingAnnotation,
    exportCondition,
    onSelectAnnotation,
    onCreateAt,
    onViewChange,
  }: MapCanvasProps,
  ref: Ref<MapCanvasHandle>,
) {
  const stageRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const transformRef = useRef<ViewTransform>({ scale: 1, offsetX: 0, offsetY: 0 });
  const sizeRef = useRef({ width: 0, height: 0, dpr: 1 });
  const gestureRef = useRef<DragGesture | null>(null);
  const terrainImageRef = useRef<HTMLImageElement | null>(null);
  const terrainLoadedRef = useRef(false);
  const firstFrameReportedRef = useRef(false);
  const propsRef = useRef({ annotations, selectedAnnotationId, addingAnnotation, onSelectAnnotation, onCreateAt, onViewChange });
  propsRef.current = { annotations, selectedAnnotationId, addingAnnotation, onSelectAnnotation, onCreateAt, onViewChange };

  useImperativeHandle(ref, () => ({
    getView: () => transformRef.current,
    getCenterWorld: () => {
      const size = sizeRef.current;
      return screenToWorld(transformRef.current, size.width / 2, size.height / 2);
    },
    resetView: () => {
      const size = sizeRef.current;
      transformRef.current = fitTransform(size.width, size.height);
      scheduleRender();
    },
  }));

  const draw = useCallback(() => {
    const canvas = canvasRef.current;
    const stage = stageRef.current;
    if (!canvas || !stage) return;
    const context = canvas.getContext('2d');
    if (!context) return;
    const { width, height, dpr } = sizeRef.current;
    const transform = transformRef.current;

    context.setTransform(dpr, 0, 0, dpr, 0, 0);
    context.clearRect(0, 0, width, height);

    if (exportCondition === 'full' && terrainImageRef.current && terrainLoadedRef.current) {
      context.save();
      context.globalAlpha = 0.92;
      context.drawImage(terrainImageRef.current, 0, 0, 1000, 800);
      context.restore();
    } else {
      drawVectorBase(context, width, height);
    }

    context.save();
    context.translate(transform.offsetX, transform.offsetY);
    context.scale(transform.scale, transform.scale);

    drawTrail(context, points, segments, transform.scale);
    drawAnnotations(context, propsRef.current.annotations, propsRef.current.selectedAnnotationId, transform.scale);

    context.restore();

    if (window.__TRAIL_STATE__) {
      window.__TRAIL_STATE__.renderedPoints = points.length;
      window.__TRAIL_STATE__.renderedAnnotations = propsRef.current.annotations.length;
      window.__TRAIL_STATE__.view = { ...transform, width, height };
    }
    propsRef.current.onViewChange?.(transform, { width, height });
    frameLatency.noteFrame(performance.now());

    if (!firstFrameReportedRef.current) {
      firstFrameReportedRef.current = true;
      const state = window.__TRAIL_STATE__;
      if (state) {
        state.ready = true;
        state.readyAtMs = performance.now();
      }
    }
  }, [exportCondition, points, segments]);

  const scheduleRender = useCallback(() => {
    requestAnimationFrame(() => draw());
  }, [draw]);

  useEffect(() => {
    const stage = stageRef.current;
    const canvas = canvasRef.current;
    if (!stage || !canvas) return;

    const resize = () => {
      const rect = stage.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      sizeRef.current = { width: rect.width, height: rect.height, dpr };
      canvas.width = Math.max(1, Math.round(rect.width * dpr));
      canvas.height = Math.max(1, Math.round(rect.height * dpr));
      canvas.style.width = `${rect.width}px`;
      canvas.style.height = `${rect.height}px`;
      if (!firstFrameReportedRef.current) {
        transformRef.current = fitTransform(rect.width, rect.height);
      }
      scheduleRender();
    };

    resize();
    const observer = new ResizeObserver(resize);
    observer.observe(stage);

    if (exportCondition === 'full') {
      const image = new Image();
      image.decoding = 'async';
      image.onload = () => {
        terrainLoadedRef.current = true;
        scheduleRender();
      };
      image.src = `${import.meta.env.BASE_URL}map/terrain-full.svg`;
      terrainImageRef.current = image;
    }

    const wheelHandler = (event: WheelEvent) => {
      event.preventDefault();
      const rect = canvas.getBoundingClientRect();
      const x = event.clientX - rect.left;
      const y = event.clientY - rect.top;
      const factor = Math.exp(-event.deltaY * 0.0016);
      frameLatency.noteInput('wheel-zoom', event.timeStamp);
      transformRef.current = zoomAt(transformRef.current, x, y, factor);
      scheduleRender();
    };
    canvas.addEventListener('wheel', wheelHandler, { passive: false });

    return () => {
      observer.disconnect();
      canvas.removeEventListener('wheel', wheelHandler);
    };
  }, [exportCondition, scheduleRender]);

  useEffect(() => {
    scheduleRender();
  }, [annotations, selectedAnnotationId, scheduleRender]);

  const findAnnotationAt = useCallback((clientX: number, clientY: number): string | null => {
    const canvas = canvasRef.current;
    if (!canvas) return null;
    const rect = canvas.getBoundingClientRect();
    const x = clientX - rect.left;
    const y = clientY - rect.top;
    const transform = transformRef.current;
    let bestId: string | null = null;
    let bestDistance = 16;
    for (const annotation of propsRef.current.annotations) {
      const screenX = annotation.x * transform.scale + transform.offsetX;
      const screenY = annotation.y * transform.scale + transform.offsetY;
      const distance = Math.hypot(screenX - x, screenY - y);
      if (distance < bestDistance) {
        bestDistance = distance;
        bestId = annotation.id;
      }
    }
    return bestId;
  }, []);

  const handlePointerDown = (event: ReactPointerEvent<HTMLCanvasElement>) => {
    if (event.button !== 0 && event.pointerType === 'mouse') return;
    const rect = canvasRef.current?.getBoundingClientRect();
    if (!rect) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    gestureRef.current = {
      pointerId: event.pointerId,
      mode: event.shiftKey ? 'zoom' : 'pan',
      startX: event.clientX,
      startY: event.clientY,
      lastX: event.clientX,
      lastY: event.clientY,
      moved: false,
      startTransform: { ...transformRef.current },
    };
    frameLatency.noteInput(event.shiftKey ? 'drag-zoom-down' : 'drag-pan-down', event.timeStamp);
    scheduleRender();
  };

  const handlePointerMove = (event: ReactPointerEvent<HTMLCanvasElement>) => {
    const gesture = gestureRef.current;
    const rect = canvasRef.current?.getBoundingClientRect();
    if (!rect) return;

    if (!gesture || gesture.pointerId !== event.pointerId) {
      const hit = findAnnotationAt(event.clientX, event.clientY);
      event.currentTarget.style.cursor = propsRef.current.addingAnnotation ? 'crosshair' : hit ? 'pointer' : 'grab';
      return;
    }

    const totalMove = Math.hypot(event.clientX - gesture.startX, event.clientY - gesture.startY);
    if (totalMove > 4) gesture.moved = true;
    frameLatency.noteInput(gesture.mode === 'zoom' ? 'drag-zoom-move' : 'drag-pan-move', event.timeStamp);

    if (gesture.mode === 'zoom' && event.shiftKey) {
      const centerX = rect.width / 2;
      const centerY = rect.height / 2;
      const factor = clamp(Math.exp((gesture.startY - event.clientY) * 0.012), 0.55, 1.8);
      transformRef.current = zoomAt(gesture.startTransform, centerX, centerY, factor);
    } else {
      const dx = event.clientX - gesture.lastX;
      const dy = event.clientY - gesture.lastY;
      transformRef.current = {
        ...transformRef.current,
        offsetX: transformRef.current.offsetX + dx,
        offsetY: transformRef.current.offsetY + dy,
      };
    }
    gesture.lastX = event.clientX;
    gesture.lastY = event.clientY;
    event.currentTarget.style.cursor = 'grabbing';
    scheduleRender();
  };

  const finishPointer = (event: ReactPointerEvent<HTMLCanvasElement>) => {
    const gesture = gestureRef.current;
    if (!gesture || gesture.pointerId !== event.pointerId) return;
    frameLatency.noteInput('pointer-up', event.timeStamp);
    if (!gesture.moved) {
      const hitId = findAnnotationAt(event.clientX, event.clientY);
      if (hitId) {
        propsRef.current.onSelectAnnotation(hitId);
      } else if (propsRef.current.addingAnnotation) {
        const rect = canvasRef.current?.getBoundingClientRect();
        if (rect) {
          const position = screenToWorld(
            transformRef.current,
            event.clientX - rect.left,
            event.clientY - rect.top,
          );
          propsRef.current.onCreateAt({ x: Math.round(position.x * 10) / 10, y: Math.round(position.y * 10) / 10 });
        }
      }
    }
    gestureRef.current = null;
    event.currentTarget.style.cursor = propsRef.current.addingAnnotation ? 'crosshair' : 'grab';
    scheduleRender();
  };

  return (
    <div ref={stageRef} className="map-stage" data-testid="map-stage" data-export={exportCondition}>
      <canvas
        ref={canvasRef}
        className="map-canvas"
        data-testid="map-canvas"
        aria-label="步道轨迹与离线标注地图"
        role="img"
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={finishPointer}
        onPointerCancel={finishPointer}
      />
      <div className="map-hud map-zoom-hud">
        <button type="button" data-testid="zoom-in" aria-label="放大地图" onClick={() => {
          const size = sizeRef.current;
          frameLatency.noteInput('zoom-button', performance.now());
          transformRef.current = zoomAt(transformRef.current, size.width / 2, size.height / 2, 1.25);
          scheduleRender();
        }}>＋</button>
        <button type="button" data-testid="zoom-out" aria-label="缩小地图" onClick={() => {
          const size = sizeRef.current;
          frameLatency.noteInput('zoom-button', performance.now());
          transformRef.current = zoomAt(transformRef.current, size.width / 2, size.height / 2, 0.8);
          scheduleRender();
        }}>－</button>
        <button type="button" data-testid="map-reset" aria-label="重置视图" onClick={() => {
          transformRef.current = fitTransform(sizeRef.current.width, sizeRef.current.height);
          frameLatency.noteInput('map-reset', performance.now());
          scheduleRender();
        }}>复位</button>
      </div>
      <div className="map-hud map-meta-hud" data-testid="map-meta">
        <span><strong>{points.length}</strong> 轨迹点</span>
        <span><strong>{annotations.length}</strong> 标注</span>
        <span className="map-gesture-hint">拖动平移 · Shift+拖动缩放 · 滚轮缩放</span>
      </div>
    </div>
  );
}

function drawVectorBase(context: CanvasRenderingContext2D, width: number, height: number): void {
  const gradient = context.createLinearGradient(0, 0, width, height);
  gradient.addColorStop(0, '#edf4e9');
  gradient.addColorStop(1, '#dcead8');
  context.fillStyle = gradient;
  context.fillRect(0, 0, width, height);
  context.save();
  context.strokeStyle = 'rgba(83, 116, 88, 0.16)';
  context.lineWidth = 1;
  for (let x = 0; x <= 1000; x += 100) {
    context.beginPath();
    context.moveTo(x, 0);
    context.lineTo(x, 800);
    context.stroke();
  }
  for (let y = 0; y <= 800; y += 100) {
    context.beginPath();
    context.moveTo(0, y);
    context.lineTo(1000, y);
    context.stroke();
  }
  context.restore();
}

function drawTrail(
  context: CanvasRenderingContext2D,
  points: TrailPoint[],
  segments: SegmentInfo[],
  scale: number,
): void {
  const bySegment = new Map<string, TrailPoint[]>();
  for (const point of points) {
    const list = bySegment.get(point.segmentId) ?? [];
    list.push(point);
    bySegment.set(point.segmentId, list);
  }

  context.lineJoin = 'round';
  context.lineCap = 'round';
  for (const segment of segments) {
    const segmentPoints = bySegment.get(segment.id) ?? [];
    if (segmentPoints.length < 2) continue;
    context.beginPath();
    segmentPoints.forEach((point, index) => {
      if (index === 0) context.moveTo(point.x, point.y);
      else context.lineTo(point.x, point.y);
    });
    context.strokeStyle = 'rgba(255,255,255,0.92)';
    context.lineWidth = 9 / scale;
    context.stroke();

    const colorIndex = segment.order - 1;
    context.strokeStyle = SEGMENT_COLORS[colorIndex % SEGMENT_COLORS.length];
    context.lineWidth = 4.2 / scale;
    context.stroke();
  }

  context.fillStyle = 'rgba(20, 74, 55, 0.72)';
  const dotRadius = clamp(1.25 / scale, 0.7, 3.2);
  for (const point of points) {
    context.beginPath();
    context.arc(point.x, point.y, dotRadius, 0, Math.PI * 2);
    context.fill();
  }

  context.font = `${13 / scale}px sans-serif`;
  context.textAlign = 'center';
  context.textBaseline = 'bottom';
  for (const segment of segments) {
    const middle = bySegment.get(segment.id)?.[Math.floor((bySegment.get(segment.id)?.length ?? 1) / 2)];
    if (!middle) continue;
    context.fillStyle = 'rgba(23, 53, 44, 0.82)';
    context.fillText(segment.name, middle.x, middle.y - 12 / scale);
  }
}

function drawAnnotations(
  context: CanvasRenderingContext2D,
  annotations: AnnotationRecord[],
  selectedId: string | null,
  scale: number,
): void {
  for (const annotation of annotations) {
    const selected = annotation.id === selectedId;
    const radius = (selected ? 9 : 6.5) / scale;
    context.beginPath();
    context.arc(annotation.x, annotation.y, radius + 2.2 / scale, 0, Math.PI * 2);
    context.fillStyle = 'rgba(255,255,255,0.95)';
    context.fill();
    context.beginPath();
    context.arc(annotation.x, annotation.y, radius, 0, Math.PI * 2);
    context.fillStyle = selected ? '#d9480f' : '#f59f00';
    context.fill();
    context.lineWidth = 1.4 / scale;
    context.strokeStyle = selected ? '#a61e0d' : '#b06a00';
    context.stroke();
    if (selected) {
      context.beginPath();
      context.arc(annotation.x, annotation.y, radius + 5 / scale, 0, Math.PI * 2);
      context.strokeStyle = 'rgba(217,72,15,0.45)';
      context.lineWidth = 2 / scale;
      context.stroke();
    }
  }
}

const MapCanvas = forwardRef(MapCanvasComponent);
export default MapCanvas;
