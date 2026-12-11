import type { Camera } from "./camera";
import type { Annotation, ComponentItem, ZoneShard } from "../data/schema";
import { fallbackIconMarkup, type IconResult } from "./icons";
import type { AuditLedger } from "./audit";

const KIND_COLORS: Record<string, string> = {
  planting: "#2f7d4f",
  elevation: "#8a7a55",
  sunlight: "#d99a2b",
  design: "#4a6b8a"
};

interface LayoutSnapshot {
  left: number;
  top: number;
  width: number;
  height: number;
}

export class LabelLayer {
  private readonly containers = new Map<string, HTMLDivElement>();
  private layoutBaseline = new Map<string, LayoutSnapshot>();

  constructor(private readonly layer: HTMLElement, private readonly audit: AuditLedger) {}

  applyCamera(camera: Camera): void {
    this.layer.style.transform = `translate3d(${camera.x}px, ${camera.y}px, 0) scale(${camera.k})`;
    this.layer.dataset.zoomK = camera.k.toFixed(4);
    this.layer.classList.toggle("is-deep-zoom", camera.k >= 1.05);
    this.layer.classList.toggle("is-far-zoom", camera.k < 0.55);
  }

  renderZone(shard: ZoneShard, icons: Map<string, IconResult>): void {
    const existing = this.containers.get(shard.zone.id);
    if (existing) existing.remove();

    const container = document.createElement("div");
    container.className = "zone-overlay";
    container.dataset.zoneOverlay = shard.zone.id;

    for (const annotation of shard.annotations) {
      container.appendChild(this.createAnnotationNode(annotation, icons, shard.zone.center.x));
    }
    for (const component of shard.components) {
      container.appendChild(this.createComponentNode(component, icons));
    }
    if (shard.zone.failure) {
      container.appendChild(this.createFailureBadge(shard));
    }

    this.layer.appendChild(container);
    this.containers.set(shard.zone.id, container);
    requestAnimationFrame(() => this.captureBaseline(shard.zone.id));
  }

  private createAnnotationNode(annotation: Annotation, icons: Map<string, IconResult>, zoneCenterX: number): HTMLElement {
    const node = document.createElement("div");
    node.className = `anno-label kind-${annotation.kind}`;
    node.dataset.annotationId = annotation.id;
    node.dataset.zoneId = annotation.zoneId;
    node.dataset.kind = annotation.kind;
    node.style.left = `${annotation.x}px`;
    node.style.top = `${annotation.y}px`;
    if (annotation.x >= zoneCenterX) node.classList.add("card-flip");

    const pin = document.createElement("span");
    pin.className = "anno-pin";
    pin.style.setProperty("--pin-color", KIND_COLORS[annotation.kind] ?? "#2f6b4f");
    node.appendChild(pin);

    const card = document.createElement("span");
    card.className = "anno-card";

    if (annotation.iconRef) {
      const slot = document.createElement("span");
      slot.className = "anno-icon";
      slot.dataset.iconSlot = annotation.iconRef;
      const result = icons.get(annotation.iconRef);
      slot.innerHTML = result?.ok && result.svg ? result.svg : fallbackIconMarkup();
      if (!result?.ok) slot.dataset.iconMissing = "true";
      card.appendChild(slot);
    }

    const text = document.createElement("span");
    text.className = "anno-text";
    text.dataset.annotationText = annotation.id;
    text.textContent = annotation.text;
    card.appendChild(text);

    node.appendChild(card);
    return node;
  }

  private createComponentNode(component: ComponentItem, icons: Map<string, IconResult>): HTMLElement {
    const node = document.createElement("div");
    node.className = "comp-marker";
    node.dataset.componentId = component.id;
    node.dataset.zoneId = component.zoneId;
    node.style.left = `${component.x}px`;
    node.style.top = `${component.y}px`;
    node.title = `${component.name}｜${component.spec}`;

    const icon = document.createElement("span");
    icon.className = "comp-icon";
    icon.dataset.iconRef = component.iconRef;
    const result = icons.get(component.iconRef);
    icon.innerHTML = result?.ok && result.svg ? result.svg : fallbackIconMarkup();
    if (!result?.ok) {
      icon.dataset.iconMissing = "true";
      node.classList.add("is-icon-failed");
    }
    node.appendChild(icon);

    const name = document.createElement("span");
    name.className = "comp-name";
    name.textContent = component.name;
    node.appendChild(name);
    return node;
  }

  private createFailureBadge(shard: ZoneShard): HTMLElement {
    const failure = shard.zone.failure;
    const badge = document.createElement("div");
    badge.className = "zone-fail-badge";
    badge.dataset.zoneFailed = shard.zone.id;
    badge.style.left = `${shard.zone.center.x}px`;
    badge.style.top = `${shard.zone.bbox.minY + 26}px`;
    badge.innerHTML =
      '<span class="fail-triangle" aria-hidden="true">!</span>' +
      `<span class="fail-text">失败分区 · 图标资源缺失（${failure?.refs.length ?? 0}）</span>`;
    badge.title = failure?.message ?? "图标资源未能取得";
    return badge;
  }

  private captureBaseline(zoneId: string): void {
    const container = this.containers.get(zoneId);
    if (!container) return;
    container.querySelectorAll<HTMLElement>("[data-annotation-id]").forEach((node) => {
      this.layoutBaseline.set(node.dataset.annotationId ?? "", {
        left: node.offsetLeft,
        top: node.offsetTop,
        width: node.offsetWidth,
        height: node.offsetHeight
      });
    });
  }

  /** 字体就绪与异步注入稳定后复核注记布局是否发生位移/尺寸变化。 */
  measureMoves(): number {
    let moved = 0;
    this.layer.querySelectorAll<HTMLElement>("[data-annotation-id]").forEach((node) => {
      const id = node.dataset.annotationId ?? "";
      const baseline = this.layoutBaseline.get(id);
      const current: LayoutSnapshot = {
        left: node.offsetLeft,
        top: node.offsetTop,
        width: node.offsetWidth,
        height: node.offsetHeight
      };
      if (!baseline) {
        this.layoutBaseline.set(id, current);
        return;
      }
      const movedPx = Math.max(
        Math.abs(current.left - baseline.left),
        Math.abs(current.top - baseline.top),
        Math.abs(current.width - baseline.width),
        Math.abs(current.height - baseline.height)
      );
      if (movedPx > 0.5) {
        moved += 1;
        this.audit.recordAnnotationMove(id, movedPx);
      }
    });
    return moved;
  }

  overlaySnapshot(): Array<{ id: string; zoneId: string; text: string }> {
    return [...this.layer.querySelectorAll<HTMLElement>("[data-annotation-id]")].map((node) => ({
      id: node.dataset.annotationId ?? "",
      zoneId: node.dataset.zoneId ?? "",
      text: node.querySelector<HTMLElement>("[data-annotation-text]")?.textContent ?? ""
    }));
  }

  mountedAnnotationCount(): number {
    return this.layer.querySelectorAll("[data-annotation-id]").length;
  }

  mountedComponentCount(): number {
    return this.layer.querySelectorAll("[data-component-id]").length;
  }

  failedZoneIds(): string[] {
    return [...this.layer.querySelectorAll<HTMLElement>("[data-zone-failed]")].map((node) => node.dataset.zoneFailed ?? "");
  }
}
