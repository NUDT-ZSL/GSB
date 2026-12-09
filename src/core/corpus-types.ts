export type CaseTarget = "config.attribute" | "media.fragment" | "media.manifest" | "kiosk.sandbox";
export type CasePage = "config" | "media" | "kiosk";
export type InteractionType = "panel_switch" | "status_refresh" | "media_playback";

export interface AdversarialCase {
  id: string;
  round: "baseline" | "scale";
  page: CasePage;
  target: CaseTarget;
  cls: string;
  boundary?: "empty" | "oversized" | "nested-depth" | "multibyte-cut" | "duplicate-ref";
  input: string;
  expectedVerdict: "accept" | "reject";
  expectedReasons: string[];
  canary: string;
  note: string;
  repeatLoad?: boolean;
  legitExpected?: string;
}

export interface InteractionStep {
  id: string;
  type: InteractionType;
  panel?: string;
  clip?: string;
}

export interface InteractionSequence {
  type: InteractionType;
  page: "config" | "media";
  steps: InteractionStep[];
}

export interface CorpusFile {
  generatedAt: string;
  seed: number;
  cases: AdversarialCase[];
  sequences: InteractionSequence[];
  counts: Record<string, number>;
}
