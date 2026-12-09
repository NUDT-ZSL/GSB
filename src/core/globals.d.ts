import type { JudgeResult, SafeMediaEntry } from "./judge";

export interface AuditBootPayload {
  caseId: string;
  target: string;
  input: string;
}

export interface ConfigPageBridge {
  handleConfigAttribute: (input: unknown) => JudgeResult;
  getState: () => {
    ready: boolean;
    activePanel: string;
    refreshSeq: number;
    devicesLoaded: number;
    lastVerdict: JudgeResult | null;
  };
}

export interface MediaPageBridge {
  handleMediaFragment: (input: unknown) => JudgeResult;
  handleMediaManifest: (input: unknown) => JudgeResult;
  getState: () => {
    ready: boolean;
    currentClip: string | null;
    playing: boolean;
    currentTime: number;
    playlistSize: number;
    lastVerdict: JudgeResult | null;
    events: string[];
  };
  playClip: (clipId: string) => Promise<{ ok: boolean; reason?: string }>;
  play: () => Promise<{ ok: boolean; reason?: string }>;
  pause: () => void;
}

export interface KioskBridge {
  show: (page: "config" | "media") => void;
  current: () => "config" | "media";
  judgeSandboxMarkup: (input: unknown) => JudgeResult;
  getState: () => { current: "config" | "media"; rotationEnabled: boolean };
}

declare global {
  interface Window {
    // 配置页与媒体页暴露不同的桥方法集，核验脚本按 target 调用对应方法。
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    __GSB_PAGE__?: any;
    __GSB_KIOSK__?: KioskBridge;
    __GSB_AUDIT_BOOT__?: AuditBootPayload;
    __GSB_AUDIT_RESULT__?: JudgeResult;
    __GSB_EXEC_CANARY__?: string | null;
    __GSB_AUDIT_INSTR__?: { errors: string[]; canarySignals: string[] };
    __KIOSK_OBS__?: {
      accesses: { key: string; t: number }[];
      messages: { origin: string; data: unknown; t: number }[];
      drain: (cursor: { a: number; m: number }) => { accesses: unknown[]; messages: unknown[] };
    };
  }
}

export type { SafeMediaEntry };
