import { WORLD_BOUNDS } from '../data/core';

export interface ViewTransform {
  scale: number;
  offsetX: number;
  offsetY: number;
}

export interface CanvasSize {
  width: number;
  height: number;
  dpr: number;
}

export const MIN_SCALE = 0.35;
export const MAX_SCALE = 9;

export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

export function fitTransform(width: number, height: number, padding = 28): ViewTransform {
  const worldWidth = WORLD_BOUNDS.maxX - WORLD_BOUNDS.minX;
  const worldHeight = WORLD_BOUNDS.maxY - WORLD_BOUNDS.minY;
  const scale = Math.min((width - padding * 2) / worldWidth, (height - padding * 2) / worldHeight);
  return {
    scale: clamp(scale, MIN_SCALE, MAX_SCALE),
    offsetX: (width - worldWidth * scale) / 2 - WORLD_BOUNDS.minX * scale,
    offsetY: (height - worldHeight * scale) / 2 - WORLD_BOUNDS.minY * scale,
  };
}

export function zoomAt(transform: ViewTransform, screenX: number, screenY: number, factor: number): ViewTransform {
  const nextScale = clamp(transform.scale * factor, MIN_SCALE, MAX_SCALE);
  const worldX = (screenX - transform.offsetX) / transform.scale;
  const worldY = (screenY - transform.offsetY) / transform.scale;
  return {
    scale: nextScale,
    offsetX: screenX - worldX * nextScale,
    offsetY: screenY - worldY * nextScale,
  };
}

export function screenToWorld(transform: ViewTransform, screenX: number, screenY: number): { x: number; y: number } {
  return {
    x: (screenX - transform.offsetX) / transform.scale,
    y: (screenY - transform.offsetY) / transform.scale,
  };
}

export function distanceToSegmentScreen(
  pointX: number,
  pointY: number,
  transform: ViewTransform,
  targetX: number,
  targetY: number,
): number {
  const x = pointX * transform.scale + transform.offsetX;
  const y = pointY * transform.scale + transform.offsetY;
  return Math.hypot(x - targetX, y - targetY);
}
