import type { ScenarioId } from "./types";

export interface ScenarioConfig {
  id: ScenarioId;
  label: string;
  overviewUrl: string;
  detailsUrl: string;
  recoveryUrl: string;
}

export const SCENARIOS: Record<ScenarioId, ScenarioConfig> = {
  empty: {
    id: "empty",
    label: "空看板",
    overviewUrl: "/data/empty/overview.json",
    detailsUrl: "/data/empty/details.json",
    recoveryUrl: "/data/empty/recovery.json"
  },
  single: {
    id: "single",
    label: "单雪道",
    overviewUrl: "/data/single/overview.json",
    detailsUrl: "/data/single/details.json",
    recoveryUrl: "/data/single/recovery.json"
  },
  edge: {
    id: "edge",
    label: "边界全集",
    overviewUrl: "/data/edge/overview.json",
    detailsUrl: "/data/edge/details.json",
    recoveryUrl: "/data/edge/recovery.json"
  },
  base: {
    id: "base",
    label: "基准 60 条",
    overviewUrl: "/data/base/overview.json",
    detailsUrl: "/data/base/details.json",
    recoveryUrl: "/data/base/recovery.json"
  },
  large: {
    id: "large",
    label: "三倍约 180 条",
    overviewUrl: "/data/large/overview.json",
    detailsUrl: "/data/large/details.json",
    recoveryUrl: "/data/large/recovery.json"
  }
};

export const SCENARIO_ORDER: ScenarioId[] = ["base", "large", "edge", "single", "empty"];

export function resolveScenarioId(value: string | null): ScenarioId {
  if (value && Object.prototype.hasOwnProperty.call(SCENARIOS, value)) {
    return value as ScenarioId;
  }
  return "base";
}
