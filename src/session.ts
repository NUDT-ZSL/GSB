import { processCsv } from './core';
import type { BatchResult } from './core';

export type FilterKind = 'all' | 'pass' | 'quarantine';
export type DatasetKind = '50' | '500';

export interface SessionState {
  batch: BatchResult | null;
  sourceText: string;
  sourceName: string;
  loadedAt: number | null;
  loading: boolean;
  error: string | null;
  filter: FilterKind;
  query: string;
  openIndex: number | null;
  specOpen: boolean;
  repeatCheck: { ok: boolean; compared: number; mismatches: number } | null;
  dragOver: boolean;
}

const initialState: SessionState = {
  batch: null,
  sourceText: '',
  sourceName: '',
  loadedAt: null,
  loading: false,
  error: null,
  filter: 'all',
  query: '',
  openIndex: null,
  specOpen: false,
  repeatCheck: null,
  dragOver: false,
};

type Listener = () => void;

class PreviewSession {
  private stateValue: SessionState = initialState;
  private listeners = new Set<Listener>();

  getSnapshot = (): SessionState => this.stateValue;

  subscribe = (listener: Listener): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  private patch(part: Partial<SessionState>): void {
    this.stateValue = { ...this.stateValue, ...part };
    for (const listener of this.listeners) listener();
  }

  async importText(name: string, text: string): Promise<BatchResult> {
    const batch = processCsv(text, name);
    this.patch({
      batch,
      sourceText: text,
      sourceName: name,
      loadedAt: Date.now(),
      loading: false,
      error: null,
      filter: 'all',
      query: '',
      openIndex: null,
      repeatCheck: null,
    });
    return batch;
  }

  async loadDataset(kind: DatasetKind): Promise<BatchResult> {
    this.patch({ loading: true, error: null });
    const url = `${import.meta.env.BASE_URL}data/tensile_records_${kind}.csv`;
    const response = await fetch(url, { cache: 'no-store' });
    if (!response.ok) throw new Error(`数据集 ${kind} 加载失败：HTTP ${response.status}`);
    const text = await response.text();
    return this.importText(`tensile_records_${kind}.csv`, text);
  }

  async reloadCurrent(): Promise<void> {
    if (!this.stateValue.sourceText) return;
    await this.importText(this.stateValue.sourceName, this.stateValue.sourceText);
  }

  setFilter(filter: FilterKind): void {
    this.patch({ filter });
  }

  setQuery(query: string): void {
    this.patch({ query });
  }

  openRecord(index: number): void {
    this.patch({ openIndex: index });
  }

  closeRecord(): void {
    this.patch({ openIndex: null });
  }

  setSpecOpen(specOpen: boolean): void {
    this.patch({ specOpen });
  }

  setDragOver(dragOver: boolean): void {
    this.patch({ dragOver });
  }

  runRepeatCheck(): void {
    const current = this.stateValue.batch;
    if (!current || !this.stateValue.sourceText) return;
    const again = processCsv(this.stateValue.sourceText, this.stateValue.sourceName);
    let mismatches = 0;
    const count = Math.min(current.records.length, again.records.length);
    for (let i = 0; i < count; i += 1) {
      const a = current.records[i];
      const b = again.records[i];
      if (a.index !== b.index || a.rowVerdict !== b.rowVerdict) {
        mismatches += 1;
        continue;
      }
      for (const header of current.headers) {
        if (a.cells[header] !== b.cells[header]) {
          mismatches += 1;
          break;
        }
      }
    }
    mismatches += Math.abs(current.records.length - again.records.length);
    this.patch({ repeatCheck: { ok: mismatches === 0, compared: current.records.length, mismatches } });
  }
}

export const session = new PreviewSession();
