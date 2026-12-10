export type ScenarioId = "empty" | "single" | "edge" | "base" | "large";

export type TrailStatus = "open" | "closed" | "maintenance" | "weather";
export type Difficulty = "beginner" | "intermediate" | "advanced" | "expert";
export type LiftStatus = "running" | "stopped" | "maintenance";

export interface TrailSummary {
  id: string;
  code: string;
  name: string;
  zoneId: string;
  zoneName: string;
  difficulty: Difficulty;
  status: TrailStatus;
  updatedAt: string;
  lengthM: number;
  verticalDropM: number;
  patrolIntervalMin: number;
  groomed: boolean;
  description: string;
}

export interface TrailCheckpoint {
  code: string;
  label: string;
  checkedAt: string;
  result: "ok" | "blocked";
}

export interface TrailDetail {
  id: string;
  safetyNote: string;
  patrolRoute: string;
  patrolTeam: string;
  checkpointCount: number;
  checkpoints: TrailCheckpoint[];
}

export interface LiftSeries {
  stepMin: number;
  startAt: string;
  updatedAt: string;
  values: number[];
}

export interface Lift {
  id: string;
  code: string;
  name: string;
  zoneId: string;
  zoneName: string;
  status: LiftStatus;
  waitMinutes: number;
  capacityPerHour: number;
  series: LiftSeries;
}

export type AlertKind = "closure" | "safety" | "reopening" | "revocation" | "information";
export type AlertStatus = "active" | "resolved" | "revoked";
export type Severity = "info" | "warning" | "critical";
export type AttributionType = "trail" | "lift" | "zone";

export interface AlertResolution {
  kind: "reopened" | "resolved" | "revoked";
  at: string;
  actor: string;
  note: string;
}

export interface SafetyAlert {
  id: string;
  kind: AlertKind;
  severity: Severity;
  title: string;
  description: string;
  source: string;
  issuedAt: string;
  status: AlertStatus;
  version: number;
  targetType: AttributionType;
  targetId: string;
  targetLabel: string;
  relatedAlertId?: string;
  resolution?: AlertResolution;
}

export interface OverviewData {
  schemaVersion: number;
  scenarioId: ScenarioId;
  revision: number;
  generatedAt: string;
  serverTime: string;
  zones: string[];
  trails: TrailSummary[];
  lifts: Lift[];
  alerts: SafetyAlert[];
}

export interface TrailEvent {
  id: string;
  atOffsetMs: number;
  at: string;
  trailId: string;
  from: TrailStatus;
  to: TrailStatus;
  reason: string;
  actor: string;
  note: string;
}

export interface LiftEvent {
  id: string;
  atOffsetMs: number;
  at: string;
  liftId: string;
  waitMinutes: number;
  status?: LiftStatus;
  values?: number[];
}

export interface AlertDelivery {
  deliveryId: string;
  atOffsetMs: number;
  at: string;
  alert: SafetyAlert;
}

export interface RecoveryExpectationCutoff {
  revision: number;
  trailStatus: Record<string, TrailStatus>;
  liftWait: Record<string, number>;
  alertIds: string[];
  alertCount: number;
  broadcastIds: string[];
  broadcastCount: number;
  duplicateDeliveries: number;
  resolvedIds: string[];
  revokedIds: string[];
  attributionIssueCount: number;
}

export interface RecoveryBundle {
  schemaVersion: number;
  scenarioId: ScenarioId;
  fromRevision: number;
  revision: number;
  serverTime: string;
  horizonMs: number;
  trailEvents: TrailEvent[];
  liftEvents: LiftEvent[];
  alertDeliveries: AlertDelivery[];
  expectations?: Record<string, RecoveryExpectationCutoff>;
}

export interface WorkbenchFilters {
  query: string;
  zone: string;
  status: string;
  difficulty: string;
}

export interface BroadcastRecord {
  alertId: string;
  firstIssuedAt: string;
  deliveredAt: string;
  announcementCount: number;
}

export type SyncLogKind = "success" | "degraded-start" | "degraded-end" | "error" | "compaction" | "info";

export interface SyncLogEntry {
  id: string;
  seq: number;
  kind: SyncLogKind;
  at: string;
  message: string;
  intervalId?: string;
  durationMs?: number;
  protected?: boolean;
  anchor?: "last-success" | "last-recovery";
  data?: Record<string, unknown>;
}

export interface ApplyRecoveryResult {
  cutoffMs: number;
  appliedTrailEvents: number;
  appliedLiftEvents: number;
  appliedDeliveries: number;
  newAlertIds: string[];
  updatedAlertIds: string[];
  duplicateDeliveries: number;
  attributionIssues: string[];
}
