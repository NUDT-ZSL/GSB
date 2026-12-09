import type { AuditHooks, CriticalReadability, InteractionSample, RouteRole } from "./types";

declare global {
  interface Window {
    __WORKBENCH_AUDIT__?: AuditHooks;
  }
}

export function createAuditHooks(tabId: string, role: RouteRole): AuditHooks {
  const hooks: AuditHooks = {
    tabId,
    role,
    events: [],
    samples: [],
    firstReadableMs: null,
    firstReadableAtIso: null,
    markFirstReadable(criteria: CriticalReadability): void {
      if (hooks.firstReadableMs !== null || !criteria.ready) return;
      hooks.firstReadableMs = performance.now();
      hooks.firstReadableAtIso = new Date().toISOString();
      hooks.event("first-readable", {
        readablePerfMs: hooks.firstReadableMs,
        itemCount: criteria.itemCount,
        dockCount: criteria.dockCount,
        missing: criteria.missing
      });
    },
    recordSample(sample: Omit<InteractionSample, "durationMs">): void {
      const full: InteractionSample = {
        ...sample,
        durationMs: sample.visiblePerfMs - sample.edgePerfMs
      };
      hooks.samples.push(full);
      hooks.event("interaction-sample", full as unknown as Record<string, unknown>);
    },
    event(type: string, payload: Record<string, unknown> = {}): void {
      hooks.events.push({ atPerfMs: performance.now(), type, ...payload });
    }
  };
  window.__WORKBENCH_AUDIT__ = hooks;
  return hooks;
}

export function nextPaint(): Promise<void> {
  return new Promise((resolve) => {
    requestAnimationFrame(() => {
      requestAnimationFrame(() => resolve());
    });
  });
}

export function currentRoute(): RouteRole {
  const hash = window.location.hash.replace(/^#\/?/, "");
  if (hash === "track") return "track";
  if (hash === "dock") return "dock";
  return "dashboard";
}

export function getTabId(): string {
  const url = new URL(window.location.href);
  return url.searchParams.get("tabId") || `tab-${crypto.randomUUID()}`;
}
