import type { Decision } from '../cnote/types';

const STORAGE_KEY = 'cnote-admin-prefs/v1';

interface AdminPrefs {
  remarks: Record<string, string>;
  decisions: Record<string, Decision>;
}

function read(): AdminPrefs {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return { remarks: {}, decisions: {} };
    const parsed = JSON.parse(raw) as Partial<AdminPrefs>;
    return { remarks: parsed.remarks ?? {}, decisions: parsed.decisions ?? {} };
  } catch {
    return { remarks: {}, decisions: {} };
  }
}

function write(prefs: AdminPrefs): void {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(prefs));
  } catch {
    // 隐私模式等场景下静默降级为内存态。
  }
}

export function getRemark(corpusName: string, id: string): string {
  return read().remarks[`${corpusName}::${id}`] ?? '';
}

export function saveRemark(corpusName: string, id: string, text: string): void {
  const prefs = read();
  prefs.remarks[`${corpusName}::${id}`] = text;
  write(prefs);
}

export function getAdminDecision(corpusName: string, id: string): Decision | null {
  return read().decisions[`${corpusName}::${id}`] ?? null;
}

export function setAdminDecision(corpusName: string, id: string, decision: Decision): void {
  const prefs = read();
  prefs.decisions[`${corpusName}::${id}`] = decision;
  write(prefs);
}

export function clearAdminDecision(corpusName: string, id: string): void {
  const prefs = read();
  delete prefs.decisions[`${corpusName}::${id}`];
  write(prefs);
}
