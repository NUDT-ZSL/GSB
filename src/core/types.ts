export const SAMPLE_PROFILES = ["empty", "single", "base", "triple"] as const;

export type SampleProfile = (typeof SAMPLE_PROFILES)[number];

export const SAMPLE_COUNTS: Record<SampleProfile, number> = {
  empty: 0,
  single: 1,
  base: 3000,
  triple: 9000,
};

export const SAMPLE_LABELS: Record<SampleProfile, string> = {
  empty: "空表格",
  single: "仅一批次",
  base: "数千批次",
  triple: "三倍规模",
};

export const REVIEW_STATUSES = ["pending", "approved", "review", "returned"] as const;

export type ReviewStatus = (typeof REVIEW_STATUSES)[number];

export const REVIEW_STATUS_LABELS: Record<ReviewStatus, string> = {
  pending: "未核对",
  approved: "核对通过",
  review: "需要复核",
  returned: "异常退回",
};

export type StatusFilter = ReviewStatus | "all";

export interface RoastBatch {
  id: string;
  date: string;
  beanName: string;
  origin: string;
  process: string;
  shift: string;
  operator: string;
  greenWeightKg: number;
  roastedWeightKg: number;
  dehydrationRatePct: number;
  flavorScore: number;
  flavorNotes: string[];
  curveTemperatures: number[];
  peakRiseCpm: number;
  crackMinute: number;
  crackTemperatureC: number;
  developmentSeconds: number;
  curveSummary: string;
  note: string;
  longNote: boolean;
}

export interface BeanOption {
  name: string;
  origin: string;
  process: string;
  flavors: string[];
}

export interface SampleDataset {
  profile: SampleProfile;
  seed: number;
  count: number;
  dates: string[];
  beanOptions: BeanOption[];
  processOptions: string[];
  batches: RoastBatch[];
  longNoteCount: number;
}

export interface FilterState {
  date: string;
  bean: string;
  process: string;
  status: StatusFilter;
}

export const ALL_FILTER_VALUE = "all";

export function createDefaultFilters(): FilterState {
  return {
    date: ALL_FILTER_VALUE,
    bean: ALL_FILTER_VALUE,
    process: ALL_FILTER_VALUE,
    status: ALL_FILTER_VALUE,
  };
}
