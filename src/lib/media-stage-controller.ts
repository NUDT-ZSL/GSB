import type { Exhibit } from '../types';

const STAGE_WIDTH = 1280;
const STAGE_HEIGHT = 720;

function rgba(hex: string, alpha: number): string {
  const value = hex.replace('#', '');
  const red = Number.parseInt(value.slice(0, 2), 16);
  const green = Number.parseInt(value.slice(2, 4), 16);
  const blue = Number.parseInt(value.slice(4, 6), 16);
  return `rgba(${red}, ${green}, ${blue}, ${alpha})`;
}

export class MediaStageController {
  private rafId = 0;
  private image: HTMLImageElement | null = null;
  private disposed = false;
  private frame = 0;
  tickCount = 0;

  constructor(
    private readonly canvas: HTMLCanvasElement,
    private readonly exhibit: Exhibit,
  ) {}

  get isActive(): boolean {
    return !this.disposed;
  }

  get retainedImageCount(): number {
    return this.image && this.image.complete ? 1 : 0;
  }

  async start(): Promise<void> {
    const context = this.canvas.getContext('2d', { willReadFrequently: true });
    if (!context) {
      throw new Error('媒体画布 2D 上下文不可用');
    }

    const image = new Image();
    image.decoding = 'async';
    this.image = image;
    await new Promise<void>((resolve, reject) => {
      image.onload = () => resolve();
      image.onerror = () => reject(new Error(`媒体样例加载失败：${this.exhibit.poster}`));
      image.src = this.exhibit.poster;
    });
    if (this.disposed) return;

    await image.decode().catch(() => undefined);
    if (this.disposed) return;

    this.renderFrame(context, image, performance.now());
    const loop = (now: number) => {
      if (this.disposed) return;
      this.frame += 1;
      this.tickCount += 1;
      this.renderFrame(context, image, now);
      this.rafId = requestAnimationFrame(loop);
    };
    this.rafId = requestAnimationFrame(loop);
  }

  dispose(): void {
    this.disposed = true;
    cancelAnimationFrame(this.rafId);
    if (this.image) {
      this.image.onload = null;
      this.image.onerror = null;
      this.image.src = '';
    }
    this.image = null;
  }

  private renderFrame(context: CanvasRenderingContext2D, image: HTMLImageElement, now: number): void {
    context.clearRect(0, 0, STAGE_WIDTH, STAGE_HEIGHT);
    const sourceWidth = image.naturalWidth || 960;
    const sourceHeight = image.naturalHeight || 540;
    const scale = Math.max(STAGE_WIDTH / sourceWidth, STAGE_HEIGHT / sourceHeight);
    const drawWidth = sourceWidth * scale;
    const drawHeight = sourceHeight * scale;
    context.drawImage(
      image,
      (STAGE_WIDTH - drawWidth) / 2,
      (STAGE_HEIGHT - drawHeight) / 2,
      drawWidth,
      drawHeight,
    );

    const density = Math.max(1, this.exhibit.animationDensity);
    const time = now / 1000;
    context.save();
    context.globalCompositeOperation = 'screen';
    for (let layer = 0; layer < this.exhibit.animationLayers; layer += 1) {
      const baseY = 560 + layer * 34;
      context.beginPath();
      for (let x = 0; x <= STAGE_WIDTH; x += 16) {
        const y = baseY + Math.sin(x / 78 + time * (0.7 + layer * 0.18) + layer) * (10 + layer * 4);
        if (x === 0) context.moveTo(x, y);
        else context.lineTo(x, y);
      }
      context.strokeStyle = rgba(this.exhibit.palette.glow, 0.16 + layer * 0.05);
      context.lineWidth = 2 + layer;
      context.stroke();
    }

    const particleCount = 24 * density;
    for (let index = 0; index < particleCount; index += 1) {
      const seed = index * 97 + this.exhibit.ordinal * 131;
      const x = (seed * 37 + time * (18 + (index % 5) * 7)) % STAGE_WIDTH;
      const y = 120 + ((seed * 53) % 470) + Math.sin(time * 1.4 + index) * 12;
      const radius = 1.5 + (index % 3);
      context.beginPath();
      context.arc(x, y, radius, 0, Math.PI * 2);
      context.fillStyle = rgba(index % 4 === 0 ? this.exhibit.palette.window : this.exhibit.palette.glow, 0.55);
      context.fill();
    }

    const scanY = (time * 90) % (STAGE_HEIGHT + 120) - 60;
    const scan = context.createLinearGradient(0, scanY - 42, 0, scanY + 42);
    scan.addColorStop(0, 'rgba(103, 232, 249, 0)');
    scan.addColorStop(0.5, rgba(this.exhibit.palette.glow, 0.10));
    scan.addColorStop(1, 'rgba(103, 232, 249, 0)');
    context.fillStyle = scan;
    context.fillRect(0, scanY - 42, STAGE_WIDTH, 84);
    context.restore();

    const vignette = context.createRadialGradient(
      STAGE_WIDTH / 2,
      STAGE_HEIGHT / 2,
      STAGE_HEIGHT * 0.35,
      STAGE_WIDTH / 2,
      STAGE_HEIGHT / 2,
      STAGE_WIDTH * 0.72,
    );
    vignette.addColorStop(0, 'rgba(2, 6, 23, 0)');
    vignette.addColorStop(1, 'rgba(2, 6, 23, 0.34)');
    context.fillStyle = vignette;
    context.fillRect(0, 0, STAGE_WIDTH, STAGE_HEIGHT);
  }
}
