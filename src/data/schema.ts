export type ScaleId = "base" | "triple";
export type AnnotationKind = "planting" | "elevation" | "sunlight" | "design";

export interface Vec {
  x: number;
  y: number;
}

export interface BBox {
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
}

export interface ZoneFailure {
  type: "icon-missing";
  refs: string[];
  message: string;
}

export interface ZoneSummary {
  id: string;
  code: string;
  name: string;
  archetype: string;
  kind: string;
  polygon: Vec[];
  center: Vec;
  bbox: BBox;
  color: string;
  fill: string;
  annotationCount: number;
  componentCount: number;
  iconRefs: string[];
  failure: ZoneFailure | null;
}

export interface NurseryItem {
  id: string;
  code: string;
  name: string;
  latin: string;
  category: string;
  spec: string;
  unit: string;
  quantity: number;
  unitPrice: number;
  batch?: number;
}

export interface ProjectManifest {
  schema: string;
  scale: ScaleId;
  scaleFactor: number;
  project: {
    projectId: string;
    projectName: string;
    client: string;
    stage: string;
    unit: string;
    generatedAt: string;
    world: { width: number; height: number };
  };
  firstScreenZoneId: string;
  nurseryList: NurseryItem[];
  zones: ZoneSummary[];
}

export interface Annotation {
  id: string;
  zoneId: string;
  kind: AnnotationKind;
  x: number;
  y: number;
  text: string;
  iconRef?: string;
}

export interface ComponentItem {
  id: string;
  zoneId: string;
  name: string;
  category: string;
  spec: string;
  quantity: number;
  unit: string;
  iconRef: string;
  x: number;
  y: number;
}

export interface ZoneShard {
  schema: string;
  zone: ZoneSummary;
  annotations: Annotation[];
  components: ComponentItem[];
}

export interface DatasetTotals {
  zones: number;
  annotations: number;
  components: number;
  nurseryItems: number;
  zonesWithoutNotes: number;
  zonesSingleNote: number;
  zonesDense: number;
  zonesWithMissingIcons: number;
}

export function countManifest(manifest: ProjectManifest, shards: Map<string, ZoneShard>): DatasetTotals {
  let annotations = 0;
  let components = 0;
  for (const zone of manifest.zones) {
    const shard = shards.get(zone.id);
    if (shard) {
      annotations += shard.annotations.length;
      components += shard.components.length;
    }
  }
  return {
    zones: manifest.zones.length,
    annotations,
    components,
    nurseryItems: manifest.nurseryList.length,
    zonesWithoutNotes: manifest.zones.filter((zone) => zone.annotationCount === 0).length,
    zonesSingleNote: manifest.zones.filter((zone) => zone.annotationCount === 1).length,
    zonesDense: manifest.zones.filter((zone) => zone.annotationCount >= 200).length,
    zonesWithMissingIcons: manifest.zones.filter((zone) => zone.failure !== null).length
  };
}

export function validateManifest(manifest: unknown): string[] {
  const errors: string[] = [];
  const m = manifest as Partial<ProjectManifest> | null;
  if (!m || typeof m !== "object") return ["project.json 不是对象"];
  if (m.schema !== "garden-plan-data/v1") errors.push(`schema 不符: ${String(m.schema)}`);
  if (!m.project?.projectId) errors.push("缺少 project.projectId");
  if (!Array.isArray(m.zones) || m.zones.length === 0) errors.push("缺少 zones");
  if (!Array.isArray(m.nurseryList)) errors.push("缺少 nurseryList");
  if (m.zones) {
    const ids = new Set<string>();
    for (const zone of m.zones) {
      if (!zone.id || ids.has(zone.id)) errors.push(`分区 id 缺失或重复: ${String(zone.id)}`);
      ids.add(zone.id);
      if (!Array.isArray(zone.polygon) || zone.polygon.length < 3) errors.push(`分区 ${zone.id} 多边形无效`);
      if (typeof zone.annotationCount !== "number") errors.push(`分区 ${zone.id} 缺 annotationCount`);
    }
    if (m.firstScreenZoneId && !ids.has(m.firstScreenZoneId)) errors.push("firstScreenZoneId 不在 zones 中");
  }
  return errors;
}

export function validateShard(shard: unknown, expectedZoneId: string): string[] {
  const errors: string[] = [];
  const s = shard as Partial<ZoneShard> | null;
  if (!s || typeof s !== "object") return [`分区 ${expectedZoneId} shard 不是对象`];
  if (s.schema !== "garden-zone/v1") errors.push(`分区 ${expectedZoneId} shard schema 不符`);
  if (s.zone?.id !== expectedZoneId) errors.push(`shard zone id 错配: ${String(s.zone?.id)} !== ${expectedZoneId}`);
  if (!Array.isArray(s.annotations)) errors.push(`分区 ${expectedZoneId} 缺 annotations`);
  if (!Array.isArray(s.components)) errors.push(`分区 ${expectedZoneId} 缺 components`);
  const annotationIds = new Set<string>();
  for (const note of s.annotations ?? []) {
    if (!note.id || annotationIds.has(note.id)) errors.push(`注记 id 缺失或重复: ${String(note.id)}`);
    annotationIds.add(note.id);
    if (note.zoneId !== expectedZoneId) errors.push(`注记 ${note.id} zoneId 错配`);
    if (typeof note.text !== "string" || note.text.length === 0) errors.push(`注记 ${note.id} 文本为空`);
  }
  for (const component of s.components ?? []) {
    if (!component.id || !component.name || typeof component.spec !== "string") {
      errors.push(`构件条目字段不完整: ${String(component?.id)}`);
    }
    if (component.zoneId !== expectedZoneId) errors.push(`构件 ${component.id} zoneId 错配`);
  }
  if (s.zone && s.annotations && s.zone.annotationCount !== s.annotations.length) {
    errors.push(`分区 ${expectedZoneId} annotationCount 与 shard 不一致`);
  }
  if (s.zone && s.components && s.zone.componentCount !== s.components.length) {
    errors.push(`分区 ${expectedZoneId} componentCount 与 shard 不一致`);
  }
  return errors;
}
