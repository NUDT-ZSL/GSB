import type { GeometryItem, MarkRecord, Point, ProfileDocument, ScaleLevel } from './types';

export const PROFILE_IDS = ['single-segment', 'empty-profile', 'duplicate-marks'] as const;

export const PROFILE_TITLES: Record<string, string> = {
  'single-segment': '单线段剖面',
  'empty-profile': '空剖面',
  'duplicate-marks': '重复标记剖面',
};

export function pointsToPath(points: Point[], close = false): string {
  if (points.length === 0) return '';
  const body = points
    .map(([x, y], index) => `${index === 0 ? 'M' : 'L'} ${Number(x).toFixed(2)} ${Number(y).toFixed(2)}`)
    .join(' ');
  return close ? `${body} Z` : body;
}

export function zoomTransform(profile: ProfileDocument, scaleIndex: number): string {
  const level: ScaleLevel = profile.scaleLevels[scaleIndex] ?? profile.scaleLevels[0];
  const centerX = profile.extent.width / 2;
  const centerY = profile.extent.height / 2;
  return `translate(${centerX.toFixed(2)} ${centerY.toFixed(2)}) scale(${level.factor}) translate(${(-centerX).toFixed(2)} ${(-centerY).toFixed(2)})`;
}

export interface LaidMark {
  mark: MarkRecord;
  x: number;
  y: number;
  anchorX: number;
  anchorY: number;
  duplicated: boolean;
}

export function layoutMarks(marks: MarkRecord[]): LaidMark[] {
  const groups = new Map<string, MarkRecord[]>();
  for (const mark of marks) {
    const group = groups.get(mark.groupId) ?? [];
    group.push(mark);
    groups.set(mark.groupId, group);
  }

  const laid: LaidMark[] = [];
  for (const group of groups.values()) {
    const ordered = [...group].sort((left, right) => left.duplicateIndex - right.duplicateIndex || left.sequence - right.sequence);
    const count = ordered.length;
    ordered.forEach((mark, index) => {
      const spread = index - (count - 1) / 2;
      const offsetX = count > 1 ? spread * 96 : 0;
      const offsetY = count > 1 ? -58 - Math.abs(spread) * 10 : 0;
      laid.push({
        mark,
        x: mark.x + offsetX,
        y: mark.y + offsetY,
        anchorX: mark.x,
        anchorY: mark.y,
        duplicated: count > 1,
      });
    });
  }
  return laid;
}

export function captureGeometry(): GeometryItem[] {
  return Array.from(document.querySelectorAll<SVGElement>('[data-geometry-id]')).map((element) => {
    const rect = element.getBoundingClientRect();
    return {
      id: element.dataset.geometryId ?? 'unknown',
      tag: element.tagName.toLowerCase(),
      rect: { x: rect.x, y: rect.y, width: rect.width, height: rect.height },
      center: { x: rect.x + rect.width / 2, y: rect.y + rect.height / 2 },
      transform: element.getAttribute('transform'),
      d: element.getAttribute('d'),
      x: element.getAttribute('x'),
      y: element.getAttribute('y'),
    };
  });
}

export interface GeometryComparison {
  maxCenterDeltaPx: number;
  maxRectDeltaPx: number;
  attributeMismatches: string[];
  missingIds: string[];
}

export function compareGeometry(before: GeometryItem[], after: GeometryItem[]): GeometryComparison {
  const beforeById = new Map(before.map((item) => [item.id, item]));
  const afterById = new Map(after.map((item) => [item.id, item]));
  const missingIds: string[] = [];
  const attributeMismatches: string[] = [];
  let maxCenterDeltaPx = 0;
  let maxRectDeltaPx = 0;

  for (const [id, expected] of beforeById) {
    const actual = afterById.get(id);
    if (!actual) {
      missingIds.push(id);
      continue;
    }
    const centerDelta = Math.hypot(actual.center.x - expected.center.x, actual.center.y - expected.center.y);
    const rectDelta = Math.max(
      Math.abs(actual.rect.x - expected.rect.x),
      Math.abs(actual.rect.y - expected.rect.y),
      Math.abs(actual.rect.width - expected.rect.width),
      Math.abs(actual.rect.height - expected.rect.height),
    );
    maxCenterDeltaPx = Math.max(maxCenterDeltaPx, centerDelta);
    maxRectDeltaPx = Math.max(maxRectDeltaPx, rectDelta);
    for (const key of ['transform', 'd', 'x', 'y'] as const) {
      if (expected[key] !== actual[key]) attributeMismatches.push(`${id}:${key}`);
    }
  }
  for (const id of afterById.keys()) {
    if (!beforeById.has(id)) missingIds.push(`added:${id}`);
  }

  return { maxCenterDeltaPx, maxRectDeltaPx, attributeMismatches, missingIds };
}
