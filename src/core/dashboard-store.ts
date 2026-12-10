import type {
  ApplyRecoveryResult, BroadcastRecord, Lift, OverviewData, RecoveryBundle,
  SafetyAlert, TrailDetail, TrailEvent, TrailSummary
} from "../types";

export interface AnnouncementEvent {
  announcementId: string;
  alertId: string;
  at: string;
  text: string;
  occurrence: number;
}

export class DashboardStore {
  scenarioId: OverviewData["scenarioId"];
  revision = 0;
  serverTime = "";
  generatedAt = "";
  zones: string[] = [];
  trails = new Map<string, TrailSummary>();
  trailOrder: string[] = [];
  lifts = new Map<string, Lift>();
  liftOrder: string[] = [];
  alerts = new Map<string, SafetyAlert>();
  alertOrder: string[] = [];
  details = new Map<string, TrailDetail>();
  trailHistory = new Map<string, TrailEvent[]>();
  broadcasts: BroadcastRecord[] = [];
  announcements: AnnouncementEvent[] = [];
  appliedTrailEvents = new Set<string>();
  appliedLiftEvents = new Set<string>();
  appliedDeliveries = new Set<string>();
  lastBundle: RecoveryBundle | null = null;
  recoveryCount = 0;
  lastResult: ApplyRecoveryResult | null = null;

  constructor(scenarioId: OverviewData["scenarioId"]) {
    this.scenarioId = scenarioId;
  }

  loadOverview(overview: OverviewData): void {
    this.scenarioId = overview.scenarioId;
    this.revision = overview.revision;
    this.serverTime = overview.serverTime;
    this.generatedAt = overview.generatedAt;
    this.zones = [...overview.zones];
    this.trails = new Map(overview.trails.map((trail) => [trail.id, { ...trail }]));
    this.trailOrder = overview.trails.map((trail) => trail.id);
    this.lifts = new Map(overview.lifts.map((lift) => [lift.id, structuredClone(lift)]));
    this.liftOrder = overview.lifts.map((lift) => lift.id);
    this.alerts = new Map(overview.alerts.map((alert) => [alert.id, structuredClone(alert)]));
    this.alertOrder = overview.alerts.map((alert) => alert.id);
    this.trailHistory.clear();
  }

  loadDetails(details: TrailDetail[]): void {
    this.details = new Map(details.map((detail) => [detail.id, { ...detail }]));
  }

  getTrails(): TrailSummary[] {
    return this.trailOrder.map((id) => this.trails.get(id)).filter((trail): trail is TrailSummary => Boolean(trail));
  }

  getLifts(): Lift[] {
    return this.liftOrder.map((id) => this.lifts.get(id)).filter((lift): lift is Lift => Boolean(lift));
  }

  getAlerts(): SafetyAlert[] {
    return [...this.alerts.values()].sort((left, right) => right.issuedAt.localeCompare(left.issuedAt) || left.id.localeCompare(right.id));
  }

  getAlert(id: string): SafetyAlert | undefined {
    return this.alerts.get(id);
  }

  validateAttribution(): string[] {
    const issues: string[] = [];
    const zoneIds = new Set(this.getTrails().map((trail) => trail.zoneId));
    const zoneNames = new Set(this.zones);
    for (const alert of this.alerts.values()) {
      if (alert.targetType === "trail" && !this.trails.has(alert.targetId)) {
        issues.push(`${alert.id}: trail ${alert.targetId}`);
      } else if (alert.targetType === "lift" && !this.lifts.has(alert.targetId)) {
        issues.push(`${alert.id}: lift ${alert.targetId}`);
      } else if (alert.targetType === "zone" && !zoneIds.has(alert.targetId) && !zoneNames.has(alert.targetId)) {
        issues.push(`${alert.id}: zone ${alert.targetId}`);
      }
    }
    return issues;
  }

  applyRecovery(bundle: RecoveryBundle, outageDurationMs: number): ApplyRecoveryResult {
    const cutoffMs = Number.isFinite(outageDurationMs)
      ? Math.max(0, Math.min(bundle.horizonMs, Math.round(outageDurationMs)))
      : bundle.horizonMs;
    const result: ApplyRecoveryResult = {
      cutoffMs,
      appliedTrailEvents: 0,
      appliedLiftEvents: 0,
      appliedDeliveries: 0,
      newAlertIds: [],
      updatedAlertIds: [],
      duplicateDeliveries: 0,
      attributionIssues: []
    };

    const trailEvents = [...bundle.trailEvents]
      .filter((event) => event.atOffsetMs <= cutoffMs)
      .sort((left, right) => left.atOffsetMs - right.atOffsetMs || left.id.localeCompare(right.id));
    for (const event of trailEvents) {
      if (this.appliedTrailEvents.has(event.id)) continue;
      this.appliedTrailEvents.add(event.id);
      const trail = this.trails.get(event.trailId);
      if (!trail) {
        result.attributionIssues.push(`trail-event ${event.id}: missing ${event.trailId}`);
        continue;
      }
      trail.status = event.to;
      trail.updatedAt = event.at;
      const history = this.trailHistory.get(event.trailId) ?? [];
      history.push({ ...event });
      this.trailHistory.set(event.trailId, history);
      result.appliedTrailEvents += 1;
    }

    const liftEvents = [...bundle.liftEvents]
      .filter((event) => event.atOffsetMs <= cutoffMs)
      .sort((left, right) => left.atOffsetMs - right.atOffsetMs || left.id.localeCompare(right.id));
    for (const event of liftEvents) {
      if (this.appliedLiftEvents.has(event.id)) continue;
      this.appliedLiftEvents.add(event.id);
      const lift = this.lifts.get(event.liftId);
      if (!lift) {
        result.attributionIssues.push(`lift-event ${event.id}: missing ${event.liftId}`);
        continue;
      }
      lift.waitMinutes = event.waitMinutes;
      if (event.status) lift.status = event.status;
      if (Array.isArray(event.values) && event.values.length > 0) {
        lift.series.values = [...event.values];
        lift.series.updatedAt = event.at;
      }
      result.appliedLiftEvents += 1;
    }

    const deliveries = [...bundle.alertDeliveries]
      .filter((delivery) => delivery.atOffsetMs <= cutoffMs)
      .sort((left, right) => left.atOffsetMs - right.atOffsetMs || left.deliveryId.localeCompare(right.deliveryId));
    for (const delivery of deliveries) {
      if (this.appliedDeliveries.has(delivery.deliveryId)) continue;
      this.appliedDeliveries.add(delivery.deliveryId);
      result.appliedDeliveries += 1;

      const incoming = structuredClone(delivery.alert);
      const previous = this.alerts.get(incoming.id);
      if (previous && previous.version === incoming.version && previous.status === incoming.status) {
        result.duplicateDeliveries += 1;
      }
      this.alerts.set(incoming.id, incoming);
      if (!previous) {
        result.newAlertIds.push(incoming.id);
        this.alertOrder.push(incoming.id);
        this.broadcasts.push({
          alertId: incoming.id,
          firstIssuedAt: incoming.issuedAt,
          deliveredAt: new Date().toISOString(),
          announcementCount: 1
        });
        this.announcements.push({
          announcementId: `ann-${incoming.id}`,
          alertId: incoming.id,
          at: new Date().toISOString(),
          occurrence: 1,
          text: `${incoming.title}：${incoming.description.slice(0, 80)}`
        });
      } else if (previous.version < incoming.version) {
        result.updatedAlertIds.push(incoming.id);
      }
    }

    result.attributionIssues.push(...this.validateAttribution());
    this.revision = bundle.revision;
    this.serverTime = bundle.serverTime;
    this.lastBundle = bundle;
    this.lastResult = result;
    this.recoveryCount += 1;
    return result;
  }

  getTrailHistory(trailId: string): TrailEvent[] {
    return [...(this.trailHistory.get(trailId) ?? [])].sort((left, right) => left.atOffsetMs - right.atOffsetMs);
  }

  snapshot() {
    return {
      scenarioId: this.scenarioId,
      revision: this.revision,
      serverTime: this.serverTime,
      trails: this.getTrails().map((trail) => ({ ...trail })),
      lifts: this.getLifts().map((lift) => structuredClone(lift)),
      alerts: this.getAlerts().map((alert) => structuredClone(alert)),
      broadcasts: this.broadcasts.map((item) => ({ ...item })),
      announcements: this.announcements.map((item) => ({ ...item })),
      attributionIssues: this.validateAttribution(),
      recoveryCount: this.recoveryCount
    };
  }
}
