import type { BlockCheck, CanvasCheck, PixelCheck } from '../types';

export function collectBlockChecks(root: ParentNode = document): BlockCheck[] {
  return Array.from(root.querySelectorAll<HTMLElement>('[data-content-block]')).map((element) => {
    const rect = element.getBoundingClientRect();
    const style = window.getComputedStyle(element);
    return {
      id: element.dataset.contentBlock ?? 'unknown',
      textLength: (element.textContent ?? '').trim().length,
      visible:
        rect.width > 0 &&
        rect.height > 0 &&
        style.display !== 'none' &&
        style.visibility !== 'hidden' &&
        Number(style.opacity) > 0,
      rect: {
        x: Math.round(rect.x * 100) / 100,
        y: Math.round(rect.y * 100) / 100,
        width: Math.round(rect.width * 100) / 100,
        height: Math.round(rect.height * 100) / 100,
      },
    };
  });
}

export function readCanvasCheck(canvas: HTMLCanvasElement): CanvasCheck {
  const rect = canvas.getBoundingClientRect();
  return {
    backingWidth: canvas.width,
    backingHeight: canvas.height,
    cssWidth: Math.round(rect.width * 100) / 100,
    cssHeight: Math.round(rect.height * 100) / 100,
  };
}

export function sampleCanvasPixels(canvas: HTMLCanvasElement, grid = 24): PixelCheck {
  const context = canvas.getContext('2d', { willReadFrequently: true });
  if (!context) {
    throw new Error('canvas 2d context unavailable');
  }
  const { width, height } = canvas;
  const pixels = context.getImageData(0, 0, width, height).data;
  const samples: Array<{ brightness: number; chroma: number }> = [];
  const stepX = Math.max(1, Math.floor(width / grid));
  const stepY = Math.max(1, Math.floor(height / grid));
  for (let y = 0; y < height; y += stepY) {
    for (let x = 0; x < width; x += stepX) {
      const offset = (y * width + x) * 4;
      const red = pixels[offset];
      const green = pixels[offset + 1];
      const blue = pixels[offset + 2];
      samples.push({
        brightness: (red * 0.2126 + green * 0.7152 + blue * 0.0722),
        chroma: Math.abs(red - green) + Math.abs(green - blue) + Math.abs(red - blue),
      });
    }
  }
  const mean = samples.reduce((sum, sample) => sum + sample.brightness, 0) / samples.length;
  const variance = samples.reduce((sum, sample) => sum + (sample.brightness - mean) ** 2, 0) / samples.length;
  const nonConstant = samples.filter((sample) => sample.chroma > 24 || Math.abs(sample.brightness - mean) > 10).length;
  let hash = 2166136261;
  for (const sample of samples) {
    hash ^= Math.round(sample.brightness * 10);
    hash = Math.imul(hash, 16777619);
  }
  return {
    sampledPixels: samples.length,
    meanBrightness: Math.round(mean * 100) / 100,
    brightnessVariance: Math.round(Math.sqrt(variance) * 100) / 100,
    nonConstantRatio: Math.round((nonConstant / samples.length) * 10000) / 10000,
    hash: hash >>> 0,
  };
}

export function hasReadableBlocks(blocks: BlockCheck[], expectedIds: readonly string[]): boolean {
  if (blocks.length !== expectedIds.length) return false;
  return expectedIds.every((id) => {
    const block = blocks.find((item) => item.id === id);
    return Boolean(block && block.visible && block.textLength >= 8);
  });
}
