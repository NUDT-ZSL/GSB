import type { Camera } from "./camera";
import { worldToScreen } from "./camera";
import type { ProjectManifest, ZoneSummary } from "../data/schema";

export class MapRenderer {
  private readonly ctx: CanvasRenderingContext2D;
  private width = 0;
  private height = 0;
  private dpr = 1;

  constructor(private readonly canvas: HTMLCanvasElement) {
    const ctx = canvas.getContext("2d", { alpha: false });
    if (!ctx) throw new Error("Canvas 2D context unavailable");
    this.ctx = ctx;
    this.resize();
  }

  resize(): void {
    const rect = this.canvas.getBoundingClientRect();
    this.width = Math.max(1, rect.width);
    this.height = Math.max(1, rect.height);
    this.dpr = Math.min(2, window.devicePixelRatio || 1);
    this.canvas.width = Math.round(this.width * this.dpr);
    this.canvas.height = Math.round(this.height * this.dpr);
  }

  get viewSize(): { width: number; height: number } {
    return { width: this.width, height: this.height };
  }

  draw(manifest: ProjectManifest, camera: Camera, loadedZoneIds: Set<string>): void {
    const ctx = this.ctx;
    const { width, height, dpr } = this;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = "#f4f1e7";
    ctx.fillRect(0, 0, width, height);

    this.drawGrid(camera, manifest.project.world.width, manifest.project.world.height);

    for (const zone of manifest.zones) {
      this.drawZone(zone, camera, loadedZoneIds.has(zone.id));
    }

    this.drawZoneNames(manifest.zones, camera);
  }

  private drawGrid(camera: Camera, worldWidth: number, worldHeight: number): void {
    const ctx = this.ctx;
    const step = 100;
    ctx.save();
    ctx.setTransform(this.dpr * camera.k, 0, 0, this.dpr * camera.k, this.dpr * camera.x, this.dpr * camera.y);
    ctx.lineWidth = 1 / camera.k;
    ctx.strokeStyle = "rgba(70, 96, 74, 0.10)";
    ctx.beginPath();
    for (let x = 0; x <= worldWidth; x += step) {
      ctx.moveTo(x, 0);
      ctx.lineTo(x, worldHeight);
    }
    for (let y = 0; y <= worldHeight; y += step) {
      ctx.moveTo(0, y);
      ctx.lineTo(worldWidth, y);
    }
    ctx.stroke();
    ctx.restore();
  }

  private tracePolygon(zone: ZoneSummary, camera: Camera): void {
    const ctx = this.ctx;
    ctx.beginPath();
    zone.polygon.forEach((point, index) => {
      const screen = worldToScreen(camera, point.x, point.y);
      if (index === 0) ctx.moveTo(screen.x, screen.y);
      else ctx.lineTo(screen.x, screen.y);
    });
    ctx.closePath();
  }

  private drawZone(zone: ZoneSummary, camera: Camera, loaded: boolean): void {
    const ctx = this.ctx;
    const failed = zone.failure !== null;

    this.tracePolygon(zone, camera);
    ctx.fillStyle = zone.fill;
    ctx.globalAlpha = loaded ? 0.92 : 0.62;
    ctx.fill();
    ctx.globalAlpha = 1;

    if (zone.archetype === "terrace") this.drawContours(zone, camera);
    if (zone.archetype === "sunlight") this.drawSunArcs(zone, camera);
    if (zone.archetype === "water") this.drawWaterLines(zone, camera);

    this.tracePolygon(zone, camera);
    ctx.lineJoin = "round";
    ctx.lineWidth = failed ? 3.2 : 2.2;
    ctx.strokeStyle = failed ? "#c0392b" : zone.color;
    if (failed) ctx.setLineDash([10, 6]);
    ctx.stroke();
    ctx.setLineDash([]);

    if (failed) this.drawFailureHatch(zone, camera);
  }

  private drawFailureHatch(zone: ZoneSummary, camera: Camera): void {
    const ctx = this.ctx;
    const { minX, minY, maxX, maxY } = zone.bbox;
    const a = worldToScreen(camera, minX, minY);
    const b = worldToScreen(camera, maxX, maxY);
    ctx.save();
    this.tracePolygon(zone, camera);
    ctx.clip();
    ctx.strokeStyle = "rgba(192, 57, 43, 0.28)";
    ctx.lineWidth = 2;
    const spacing = 16;
    for (let offset = -(b.y - a.y); offset < b.x - a.x + (b.y - a.y); offset += spacing) {
      ctx.beginPath();
      ctx.moveTo(a.x + offset, b.y);
      ctx.lineTo(a.x + offset + (b.y - a.y), a.y);
      ctx.stroke();
    }
    ctx.restore();
  }

  private drawContours(zone: ZoneSummary, camera: Camera): void {
    const ctx = this.ctx;
    const { center } = zone;
    ctx.save();
    ctx.strokeStyle = "rgba(138, 122, 85, 0.55)";
    ctx.lineWidth = 1.4;
    for (let ring = 0; ring < 4; ring += 1) {
      const radiusX = 70 + ring * 46;
      const radiusY = 46 + ring * 30;
      const screen = worldToScreen(camera, center.x, center.y);
      ctx.beginPath();
      ctx.ellipse(screen.x, screen.y, radiusX * camera.k, radiusY * camera.k, -0.25, 0, Math.PI * 2);
      ctx.stroke();
    }
    ctx.restore();
  }

  private drawSunArcs(zone: ZoneSummary, camera: Camera): void {
    const ctx = this.ctx;
    const screen = worldToScreen(camera, zone.center.x, zone.center.y - 60);
    ctx.save();
    ctx.strokeStyle = "rgba(217, 154, 43, 0.5)";
    ctx.lineWidth = 2;
    for (let arc = 0; arc < 3; arc += 1) {
      ctx.beginPath();
      ctx.arc(screen.x, screen.y + 40 * camera.k, (46 + arc * 26) * camera.k, Math.PI * 1.15, Math.PI * 1.85);
      ctx.stroke();
    }
    ctx.restore();
  }

  private drawWaterLines(zone: ZoneSummary, camera: Camera): void {
    const ctx = this.ctx;
    ctx.save();
    ctx.strokeStyle = "rgba(47, 125, 153, 0.4)";
    ctx.lineWidth = 1.6;
    const { minX, minY, maxX } = zone.bbox;
    for (let line = 0; line < 5; line += 1) {
      const y = minY + 40 + line * ((zone.bbox.maxY - minY - 80) / 4);
      const start = worldToScreen(camera, minX + 30, y);
      const end = worldToScreen(camera, maxX - 30, y);
      ctx.beginPath();
      ctx.moveTo(start.x, start.y);
      const segments = 6;
      for (let i = 1; i <= segments; i += 1) {
        const t = i / segments;
        const x = start.x + (end.x - start.x) * t;
        const yy = start.y + Math.sin(i * 1.7 + line) * 4 * camera.k;
        ctx.lineTo(x, yy);
      }
      ctx.stroke();
    }
    ctx.restore();
  }

  private drawZoneNames(zones: ZoneSummary[], camera: Camera): void {
    const ctx = this.ctx;
    ctx.save();
    ctx.font = '600 13px "Noto Sans SC", "WenQuanYi Micro Hei", "Microsoft YaHei", sans-serif';
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (const zone of zones) {
      const screen = worldToScreen(camera, zone.center.x, zone.center.y - (zone.archetype === "sunlight" ? 90 : 0));
      const label = zone.name;
      const metrics = ctx.measureText(label);
      const padX = 9;
      const boxWidth = metrics.width + padX * 2;
      const boxHeight = 22;
      const x = screen.x - boxWidth / 2;
      const y = screen.y - boxHeight / 2;
      ctx.fillStyle = "rgba(255, 255, 255, 0.82)";
      ctx.strokeStyle = zone.failure ? "rgba(192,57,43,0.9)" : zone.color;
      ctx.lineWidth = 1.2;
      roundRect(ctx, x, y, boxWidth, boxHeight, 6);
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = zone.failure ? "#a93226" : "#26382c";
      ctx.fillText(label, screen.x, screen.y + 0.5);
    }
    ctx.restore();
  }
}

function roundRect(ctx: CanvasRenderingContext2D, x: number, y: number, width: number, height: number, radius: number): void {
  const r = Math.min(radius, width / 2, height / 2);
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + width, y, x + width, y + height, r);
  ctx.arcTo(x + width, y + height, x, y + height, r);
  ctx.arcTo(x, y + height, x, y, r);
  ctx.arcTo(x, y, x + width, y, r);
  ctx.closePath();
}
