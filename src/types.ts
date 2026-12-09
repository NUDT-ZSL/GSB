export type RouteRole = "dashboard" | "track" | "dock";

export type BatchStatus = "planned" | "sorting" | "closed" | "empty";

export type DockStatusValue = "open" | "occupied" | "maintenance";

export type ServiceLevel = "standard" | "express" | "fresh";

export interface PackageMaster {
  packageId: string;
  barcode: string;
  destinationCode: string;
  destinationName: string;
  weightKg: number;
  serviceLevel: ServiceLevel;
  category: string;
}

export interface BatchItem {
  itemId: string;
  packageId: string;
  barcode: string;
  destinationCode: string;
  destinationName: string;
  weightKg: number;
  serviceLevel: ServiceLevel;
  category: string;
  sortLineId: string;
  receivedAt: string;
}

export interface BatchAttribution {
  centerId: string;
  centerName: string;
  regionName: string;
  routeId: string;
  routeName: string;
  shift: "morning" | "afternoon" | "night";
  dutyTeam: string;
  supervisor: string;
}

export interface DockZoneStatus {
  zoneId: string;
  zoneName: string;
  status: DockStatusValue;
  occupancy: number;
  capacity: number;
  updatedAt: string;
  note: string;
}

export interface Batch {
  batchId: string;
  code: string;
  plannedAt: string;
  status: BatchStatus;
  attribution: BatchAttribution;
  items: BatchItem[];
  dockStatus: DockZoneStatus[];
  dockRevision: string;
}

export interface TraceEvent {
  seq: number;
  packageId: string;
  epochMs: number;
  timestamp: string;
  locationCode: string;
  locationName: string;
  eventCode: string;
  eventName: string;
  operator: string;
}

export interface BoundaryExpectations {
  emptyBatchIds: string[];
  duplicatePackageIds: string[];
  duplicateBatchPairs: Array<{ packageId: string; batchIds: [string, string] }>;
  tieTimestampPackageId: string;
  tieTimestamp: string;
  tieEventSeqsDescending: [number, number];
  defaultBatchId: string;
}

export interface Dataset {
  schema: string;
  seed: number;
  generatedAt: string;
  centers: Array<{ centerId: string; centerName: string; regionName: string }>;
  zones: Array<{ zoneId: string; zoneName: string; centerId: string; capacity: number }>;
  packages: Record<string, PackageMaster>;
  batches: Batch[];
  traces: Record<string, TraceEvent[]>;
  boundaries: BoundaryExpectations;
  counts: {
    batches: number;
    batchItemRefs: number;
    uniquePackages: number;
    tracePackages: number;
    traceEvents: number;
  };
}

export type CoreDataset = Omit<Dataset, "traces">;

export interface CriticalReadability {
  ready: boolean;
  missing: string[];
  itemCount: number;
  dockCount: number;
}

export interface InteractionSample {
  kind: "batch-switch" | "track-query" | "dock-refresh";
  tabId: string;
  role: RouteRole;
  targetId: string;
  edgePerfMs: number;
  visiblePerfMs: number;
  durationMs: number;
  ok: boolean;
  detail?: string;
}

export interface AuditHooks {
  tabId: string;
  role: RouteRole;
  events: Array<{ atPerfMs: number; type: string; [key: string]: unknown }>;
  samples: InteractionSample[];
  firstReadableMs: number | null;
  firstReadableAtIso: string | null;
  markFirstReadable: (criteria: CriticalReadability) => void;
  recordSample: (sample: Omit<InteractionSample, "durationMs">) => void;
  event: (type: string, payload?: Record<string, unknown>) => void;
}
