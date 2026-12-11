import { describe, expect, it } from "vitest";
import {
  centerOn,
  fitCamera,
  panBy,
  pointInPolygon,
  worldToScreen,
  zoomAtPoint
} from "../src/engine/camera";

describe("camera math", () => {
  it("fitCamera 把整个世界居中并留出边距", () => {
    const camera = fitCamera(2000, 1000, { width: 1000, height: 800 }, 50);
    expect(camera.k).toBeCloseTo(0.45, 6);
    const center = worldToScreen(camera, 1000, 500);
    expect(center.x).toBeCloseTo(500, 6);
    expect(center.y).toBeCloseTo(400, 6);
  });

  it("zoomAtPoint 保持光标下的世界点不动", () => {
    const initial = fitCamera(2000, 1200, { width: 1200, height: 800 }, 0);
    const anchor = { x: 420, y: 310 };
    const before = {
      x: (anchor.x - initial.x) / initial.k,
      y: (anchor.y - initial.y) / initial.k
    };
    const zoomed = zoomAtPoint(initial, anchor.x, anchor.y, 2.2);
    const after = worldToScreen(zoomed, before.x, before.y);
    expect(after.x).toBeCloseTo(anchor.x, 4);
    expect(after.y).toBeCloseTo(anchor.y, 4);
    expect(zoomed.k).toBeGreaterThan(initial.k);
  });

  it("panBy 仅平移不改变缩放", () => {
    const camera = { k: 1.2, x: 10, y: 20 };
    const moved = panBy(camera, -30, 40);
    expect(moved.k).toBe(1.2);
    expect(moved.x).toBe(-20);
    expect(moved.y).toBe(60);
  });

  it("centerOn 把指定世界点放到视口中心", () => {
    const camera = centerOn({ k: 0.5, x: 0, y: 0 }, 500, 600, { width: 800, height: 900 }, 1.5);
    const screen = worldToScreen(camera, 500, 600);
    expect(screen.x).toBeCloseTo(400, 6);
    expect(screen.y).toBeCloseTo(450, 6);
    expect(camera.k).toBe(1.5);
  });

  it("pointInPolygon 判定矩形分区内外", () => {
    const polygon = [
      { x: 0, y: 0 },
      { x: 100, y: 0 },
      { x: 100, y: 100 },
      { x: 0, y: 100 }
    ];
    expect(pointInPolygon({ x: 50, y: 50 }, polygon)).toBe(true);
    expect(pointInPolygon({ x: 150, y: 50 }, polygon)).toBe(false);
    expect(pointInPolygon({ x: -1, y: 50 }, polygon)).toBe(false);
  });
});
