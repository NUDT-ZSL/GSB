import { PNG } from "pngjs";
import type { PixelMetrics } from "./types.js";
import { sha256 } from "./util.js";

interface Rect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface Raster {
  width: number;
  height: number;
  data: Buffer;
}

const WHITE: [number, number, number] = [255, 255, 255];

export function decodePng(buffer: Buffer): Raster {
  const png = PNG.sync.read(buffer);
  return {
    width: png.width,
    height: png.height,
    data: Buffer.from(png.data),
  };
}

function pixelDistance(
  data: Buffer,
  index: number,
  background: [number, number, number],
): number {
  const red = data[index] ?? 0;
  const green = data[index + 1] ?? 0;
  const blue = data[index + 2] ?? 0;
  return Math.max(
    Math.abs(red - background[0]),
    Math.abs(green - background[1]),
    Math.abs(blue - background[2]),
  );
}

function isContent(
  data: Buffer,
  index: number,
  background: [number, number, number],
  threshold: number,
): boolean {
  return pixelDistance(data, index, background) > threshold;
}

function inRect(x: number, y: number, rect: Rect): boolean {
  return (
    x >= rect.x &&
    y >= rect.y &&
    x < rect.x + rect.width &&
    y < rect.y + rect.height
  );
}

export function maskAgreement(
  actual: Raster,
  reference: Raster,
  rect: Rect,
  threshold = 8,
  background: [number, number, number] = WHITE,
): number {
  const width = Math.min(actual.width, reference.width, rect.width);
  const height = Math.min(actual.height, reference.height, rect.height);
  let intersection = 0;
  let union = 0;
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const pixelX = rect.x + x;
      const pixelY = rect.y + y;
      const index = (pixelY * actual.width + pixelX) * 4;
      const actualInk = isContent(actual.data, index, background, threshold);
      const referenceInk = isContent(
        reference.data,
        index,
        background,
        threshold,
      );
      if (actualInk || referenceInk) {
        union += 1;
        if (actualInk && referenceInk) {
          intersection += 1;
        }
      }
    }
  }
  if (union === 0) {
    return 1;
  }
  return intersection / union;
}

function dominantColor(
  raster: Raster,
  rect: Rect,
): [number, number, number] {
  const counts = new Map<string, number>();
  const width = Math.min(raster.width, rect.width);
  const height = Math.min(raster.height, rect.height);
  for (let y = 0; y < height; y += 1) {
    for (let x = 0; x < width; x += 1) {
      const pixelX = rect.x + x;
      const pixelY = rect.y + y;
      if (
        pixelX < 0 ||
        pixelY < 0 ||
        pixelX >= raster.width ||
        pixelY >= raster.height
      ) {
        continue;
      }
      const index = (pixelY * raster.width + pixelX) * 4;
      const red = raster.data[index] ?? 0;
      const green = raster.data[index + 1] ?? 0;
      const blue = raster.data[index + 2] ?? 0;
      const key = `${red},${green},${blue}`;
      counts.set(key, (counts.get(key) ?? 0) + 1);
    }
  }
  let bestKey = "255,255,255";
  let bestCount = -1;
  for (const [key, count] of counts) {
    if (count > bestCount) {
      bestKey = key;
      bestCount = count;
    }
  }
  const [red, green, blue] = bestKey.split(",").map(Number);
  return [red ?? 255, green ?? 255, blue ?? 255];
}

export function contentBBox(
  raster: Raster,
  threshold = 8,
): { x: number; y: number; width: number; height: number } | null {
  let minX = raster.width;
  let minY = raster.height;
  let maxX = -1;
  let maxY = -1;
  for (let y = 0; y < raster.height; y += 1) {
    for (let x = 0; x < raster.width; x += 1) {
      const index = (y * raster.width + x) * 4;
      if (isContent(raster.data, index, WHITE, threshold)) {
        minX = Math.min(minX, x);
        minY = Math.min(minY, y);
        maxX = Math.max(maxX, x);
        maxY = Math.max(maxY, y);
      }
    }
  }
  if (maxX < minX || maxY < minY) {
    return null;
  }
  return {
    x: minX,
    y: minY,
    width: maxX - minX + 1,
    height: maxY - minY + 1,
  };
}

export function rectMaxDelta(
  left: Rect | null,
  right: Rect | null,
): number {
  if (!left || !right) {
    return Number.POSITIVE_INFINITY;
  }
  return Math.max(
    Math.abs(left.x - right.x),
    Math.abs(left.y - right.y),
    Math.abs(left.x + left.width - (right.x + right.width)),
    Math.abs(left.y + left.height - (right.y + right.height)),
  );
}

export function compareScreenshots(
  actualBuffer: Buffer,
  referenceBuffer: Buffer,
  legendRegion: Rect,
): PixelMetrics {
  const actual = decodePng(actualBuffer);
  const reference = decodePng(referenceBuffer);
  return compareRasters(actual, reference, legendRegion);
}

export function compareRasters(
  actual: Raster,
  reference: Raster,
  legendRegion: Rect,
): PixelMetrics {
  const outlineRegion: Rect = {
    x: 0,
    y: 0,
    width: Math.min(actual.width, reference.width),
    height: Math.min(218, actual.height, reference.height),
  };
  return {
    outlineConsistency: roundMetric(
      maskAgreement(actual, reference, outlineRegion, 9),
    ),
    legendConsistency: roundMetric(
      maskAgreement(
        actual,
        reference,
        legendRegion,
        7,
        dominantColor(reference, legendRegion),
      ),
    ),
    contentBBox: contentBBox(actual),
    screenshotSha256: sha256(actual.data),
  };
}

export function cropRaster(
  raster: Raster,
  x: number,
  y: number,
  width: number,
  height: number,
): Raster {
  const data = Buffer.alloc(width * height * 4);
  for (let row = 0; row < height; row += 1) {
    const sourceStart = ((y + row) * raster.width + x) * 4;
    const sourceEnd = sourceStart + width * 4;
    raster.data.copy(data, row * width * 4, sourceStart, sourceEnd);
  }
  return { width, height, data };
}

function roundMetric(value: number): number {
  return Math.round(value * 10_000) / 10_000;
}

export function isBlankScreenshot(buffer: Buffer): boolean {
  return contentBBox(decodePng(buffer), 8) === null;
}
