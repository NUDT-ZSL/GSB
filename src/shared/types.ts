export type BatchId = 'original' | 'scale3';

export type DeviceStatus = 'normal' | 'watch' | 'alarm' | 'offline';

export interface RuleItem {
  id: string;
  code: string;
  itemName: string;
  categoryKey: string;
  categoryLabel: string;
  unit: string;
  rangeText: string;
  method: string;
  cycle: string;
  detail: string;
  helpUrl: string;
  helpLabel: string;
}

export interface RuleBatchFile {
  batchId: BatchId;
  scaleFactor: number;
  rules: RuleItem[];
}

export interface DeviceReading {
  value: number | string;
  unit: string;
}

export interface DeviceRecord {
  id: string;
  deviceCode: string;
  deviceName: string;
  categoryKey: string;
  categoryLabel: string;
  location: string;
  model: string;
  reading: DeviceReading;
  status: DeviceStatus;
  checkedAt: string;
  manualUrl: string;
  manualLabel: string;
  remark: string;
}

export interface DeviceBatchFile {
  batchId: BatchId;
  scaleFactor: number;
  devices: DeviceRecord[];
}

export interface InteractionSample {
  kind: string;
  ms: number;
  at: number;
}

export interface ConsoleState {
  page: 'rules' | 'devices';
  batch: BatchId;
  ready: boolean;
  readyAt: number;
  count: number;
  interactions: InteractionSample[];
  eventTimings: Array<{ name: string; duration: number; processing: number }>;
  cls: number;
  clsAfterReady: number;
  readyMarked: boolean;
  clsWindowStart: number;
}

declare global {
  interface Window {
    __INSPECTION_CONSOLE__?: ConsoleState;
  }
}
