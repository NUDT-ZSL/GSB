import type { AnnotationRecord } from '../data/core';

const STORAGE_KEY = `trail-patrol-annotations:${__EXPORT_CONDITION__}:scale-${__DATA_SCALE__}`;

interface StoredAnnotationState {
  version: 1;
  updates: Record<string, AnnotationRecord>;
  created: AnnotationRecord[];
  deletedIds: string[];
}

function emptyState(): StoredAnnotationState {
  return { version: 1, updates: {}, created: [], deletedIds: [] };
}

export function loadStoredAnnotationState(): StoredAnnotationState {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return emptyState();
    const parsed = JSON.parse(raw) as Partial<StoredAnnotationState>;
    return {
      version: 1,
      updates: parsed.updates ?? {},
      created: Array.isArray(parsed.created) ? parsed.created : [],
      deletedIds: Array.isArray(parsed.deletedIds) ? parsed.deletedIds : [],
    };
  } catch {
    return emptyState();
  }
}

function persist(state: StoredAnnotationState): void {
  window.localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
}

export function mergeAnnotations(seed: AnnotationRecord[], state: StoredAnnotationState): AnnotationRecord[] {
  const visibleSeed = seed
    .filter((annotation) => !state.deletedIds.includes(annotation.id))
    .map((annotation) => state.updates[annotation.id] ?? annotation);
  return [...visibleSeed, ...state.created];
}

export function upsertAnnotation(annotation: AnnotationRecord): StoredAnnotationState {
  const state = loadStoredAnnotationState();
  if (annotation.source === 'user' || annotation.id.startsWith('AN-NEW-')) {
    const normalized: AnnotationRecord = { ...annotation, source: 'user' };
    state.created = [normalized, ...state.created.filter((item) => item.id !== normalized.id)];
  } else {
    state.updates[annotation.id] = annotation;
    state.deletedIds = state.deletedIds.filter((id) => id !== annotation.id);
  }
  persist(state);
  return state;
}

export function annotationStorageKey(): string {
  return STORAGE_KEY;
}
