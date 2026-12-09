export interface ConstraintEntry {
  code: string;
  label: string;
  requirement: string;
  pass: boolean;
}

export interface TargetRef {
  id: string;
  name: string;
  catalog: string;
  designation: string;
  ra: string;
  dec: string;
  mag: number;
  type: string;
  constellation: string;
}

export type WindowStatus = "可排" | "窗口临近" | "受限";

export interface WindowRecord {
  id: string;
  date: string;
  dayIndex: number;
  index: number;
  startMin: number;
  endMin: number;
  startLabel: string;
  endLabel: string;
  durationMin: number;
  site: string;
  instrument: string;
  priority: string;
  status: WindowStatus;
  target: TargetRef;
  constraints: ConstraintEntry[];
}

export interface CatalogTarget extends TargetRef {
  tags: string[];
  note: string;
}

export interface CatalogFile {
  scheduleDate: string;
  dataset: string;
  seed: number;
  count: number;
  generatedBy: string;
  targets: CatalogTarget[];
}

export type DatasetId = "baseline" | "scale3";

export interface RuntimeConfig {
  dataset: DatasetId;
  burst: "off" | "large";
  feed: "embedded" | "stream";
}

export interface RouteManifestEntry {
  id: string;
  path: string;
  title: string;
  navLabel: string;
  order: number;
  entry: "eager" | "lazy";
  contentSelector: string;
  rowSelector: string;
  requiredFieldAttrs: string[];
  rowDataKey: string;
  firstScreenWindowRows: Record<DatasetId, number>;
  minReadableRows: Record<DatasetId, number>;
  interaction: {
    clickSelector: string;
    clickIndex: number;
    fallbackClickSelector: string;
    feedbackSelector: string;
    feedbackDataAttr: string;
  } | null;
  lateResources: string[];
}

export interface RoutesManifest {
  schema: string;
  app: string;
  scheduleDate: string;
  site: string;
  firstRoute: string;
  gates: Record<string, number>;
  routes: RouteManifestEntry[];
}
