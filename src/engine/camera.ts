export interface Camera {
  /** 世界坐标 -> 屏幕坐标：screen = world * k + translate */
  k: number;
  x: number;
  y: number;
}

export interface Size {
  width: number;
  height: number;
}

export const MIN_K = 0.06;
export const MAX_K = 6;

export function clampK(k: number): number {
  return Math.min(MAX_K, Math.max(MIN_K, k));
}

export function fitCamera(worldWidth: number, worldHeight: number, view: Size, padding = 56): Camera {
  const availableWidth = Math.max(120, view.width - padding * 2);
  const availableHeight = Math.max(120, view.height - padding * 2);
  const k = clampK(Math.min(availableWidth / worldWidth, availableHeight / worldHeight));
  return {
    k,
    x: (view.width - worldWidth * k) / 2,
    y: (view.height - worldHeight * k) / 2
  };
}

export function zoomAtPoint(camera: Camera, screenX: number, screenY: number, factor: number): Camera {
  const nextK = clampK(camera.k * factor);
  const worldX = (screenX - camera.x) / camera.k;
  const worldY = (screenY - camera.y) / camera.k;
  return {
    k: nextK,
    x: screenX - worldX * nextK,
    y: screenY - worldY * nextK
  };
}

export function panBy(camera: Camera, dx: number, dy: number): Camera {
  return { k: camera.k, x: camera.x + dx, y: camera.y + dy };
}

export function worldToScreen(camera: Camera, x: number, y: number): { x: number; y: number } {
  return { x: x * camera.k + camera.x, y: y * camera.k + camera.y };
}

export function screenToWorld(camera: Camera, x: number, y: number): { x: number; y: number } {
  return { x: (x - camera.x) / camera.k, y: (y - camera.y) / camera.k };
}

export function centerOn(camera: Camera, worldX: number, worldY: number, view: Size, targetK?: number): Camera {
  const k = targetK ?? camera.k;
  return {
    k,
    x: view.width / 2 - worldX * k,
    y: view.height / 2 - worldY * k
  };
}

/** 限制平移范围，避免把图纸完全拖出视口；保留半个视口的余量。 */
export function clampCamera(camera: Camera, worldWidth: number, worldHeight: number, view: Size): Camera {
  const marginX = view.width * 0.35;
  const marginY = view.height * 0.35;
  const minX = -worldWidth * camera.k - marginX;
  const maxX = view.width + marginX;
  const minY = -worldHeight * camera.k - marginY;
  const maxY = view.height + marginY;
  return {
    k: camera.k,
    x: Math.min(maxX, Math.max(minX, camera.x)),
    y: Math.min(maxY, Math.max(minY, camera.y))
  };
}

export function pointInPolygon(point: { x: number; y: number }, polygon: Array<{ x: number; y: number }>): boolean {
  let inside = false;
  for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i, i += 1) {
    const xi = polygon[i].x;
    const yi = polygon[i].y;
    const xj = polygon[j].x;
    const yj = polygon[j].y;
    const intersect = yi > point.y !== yj > point.y && point.x < ((xj - xi) * (point.y - yi)) / (yj - yi + Number.EPSILON) + xi;
    if (intersect) inside = !inside;
  }
  return inside;
}
