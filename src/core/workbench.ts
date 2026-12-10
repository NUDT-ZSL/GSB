import type { WorkbenchFilters } from "../types";
import { kvGet, kvSet } from "../lib/idb";

export const DEFAULT_FILTERS: WorkbenchFilters = {
  query: "",
  zone: "all",
  status: "all",
  difficulty: "all"
};

interface PersistedWorkbench {
  filters: WorkbenchFilters;
  expandedId: string | null;
  scrollPositions?: {
    trailList?: number;
    alertList?: number;
    liftList?: number;
  };
}

export class Workbench {
  filters: WorkbenchFilters = { ...DEFAULT_FILTERS };
  expandedId: string | null = null;
  private saveTimer: ReturnType<typeof setTimeout> | null = null;

  constructor(private readonly scenarioId: string) {}

  async restore(): Promise<void> {
    const persisted = await kvGet<PersistedWorkbench>(`workbench:${this.scenarioId}`);
    if (!persisted) return;
    this.filters = { ...DEFAULT_FILTERS, ...persisted.filters };
    this.expandedId = persisted.expandedId ?? null;
  }

  persist(): void {
    if (this.saveTimer) clearTimeout(this.saveTimer);
    this.saveTimer = setTimeout(() => {
      const payload: PersistedWorkbench = {
        filters: { ...this.filters },
        expandedId: this.expandedId
      };
      void kvSet(`workbench:${this.scenarioId}`, payload).catch(() => {
        // The in-memory workbench remains authoritative for the current session.
      });
    }, 80);
  }

  setFilter(patch: Partial<WorkbenchFilters>): WorkbenchFilters {
    this.filters = { ...this.filters, ...patch };
    this.persist();
    return { ...this.filters };
  }

  resetFilters(): WorkbenchFilters {
    this.filters = { ...DEFAULT_FILTERS };
    this.persist();
    return { ...this.filters };
  }

  expand(trailId: string | null): string | null {
    this.expandedId = trailId;
    this.persist();
    return this.expandedId;
  }

  toggle(trailId: string): string | null {
    this.expandedId = this.expandedId === trailId ? null : trailId;
    this.persist();
    return this.expandedId;
  }

  matches(trail: {
    id: string;
    code: string;
    name: string;
    zoneId: string;
    zoneName: string;
    status: string;
    difficulty: string;
  }): boolean {
    const query = this.filters.query.trim().toLowerCase();
    if (query) {
      const haystack = `${trail.id} ${trail.code} ${trail.name} ${trail.zoneName} ${trail.zoneId}`.toLowerCase();
      if (!haystack.includes(query)) return false;
    }
    if (this.filters.zone !== "all" && trail.zoneId !== this.filters.zone && trail.zoneName !== this.filters.zone) {
      return false;
    }
    if (this.filters.status !== "all" && trail.status !== this.filters.status) return false;
    if (this.filters.difficulty !== "all" && trail.difficulty !== this.filters.difficulty) return false;
    return true;
  }
}
