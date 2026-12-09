import type { AuditEntry } from '../types';

export const AUDIT_RECORD_CAP = 256;
export const AUDIT_SUBSET_SIZE = 12;

export class AuditTrail {
  private readonly records: AuditEntry[] = [];

  constructor(private readonly cap: number = AUDIT_RECORD_CAP) {}

  record(entry: AuditEntry): void {
    if (this.records.length >= this.cap) this.records.shift();
    this.records.push(entry);
  }

  snapshot(): { cap: number; size: number; records: AuditEntry[] } {
    return { cap: this.cap, size: this.records.length, records: [...this.records] };
  }

  get size(): number {
    return this.records.length;
  }
}

export const pickStableSubset = <T>(items: T[], size: number = AUDIT_SUBSET_SIZE): T[] => {
  if (items.length <= size) return [...items];
  const step = items.length / size;
  return Array.from({ length: size }, (_, idx) => items[Math.floor(idx * step)]!);
};
