import type { FieldExtraction } from './types.js';
import { collapseWhitespace } from './encoding.js';

const LOCATION_PATTERN = /(?:部位编号|位置编号|点位编号|设施编号|编号)\s*[:：]\s*([A-Za-z0-9][A-Za-z0-9]*(?:-[A-Za-z0-9]+){1,3})/g;

const SLOT_PATTERN = /(?:预约时段|预约时间|上门时段|上门时间|约定时段|服务时段|时段)\s*[:：]\s*(\d{4}\s*[-/年]\s*\d{1,2}\s*[-/月]\s*\d{1,2}\s*日?\s*\d{1,2}\s*[:：]\s*\d{2}\s*(?:\s*[-~～至到]\s*\d{1,2}\s*[:：]\s*\d{2})?)/g;

const DESCRIPTION_PATTERN = /(?:故障描述|故障情况|故障现象|故障内容|问题描述|报修内容|故障|问题)\s*[:：]\s*([^\n\r；;]+)/g;

export function extractAll(pattern: RegExp, text: string): string[] {
  const flags = pattern.flags.includes('g') ? pattern.flags : `${pattern.flags}g`;
  const re = new RegExp(pattern.source, flags);
  const values: string[] = [];
  let match: RegExpExecArray | null;
  while ((match = re.exec(text)) !== null) {
    const value = collapseWhitespace(match[1] ?? '').replace(/[。.\s]+$/, '');
    if (value && !values.includes(value)) values.push(value);
  }
  return values;
}

export function normalizeSlot(value: string): string {
  return collapseWhitespace(value)
    .replace(/年/g, '-')
    .replace(/月/g, '-')
    .replace(/日/g, '')
    .replace(/\s+/g, ' ')
    .replace(/(\d{4})-(\d{1,2})-(\d{1,2})/, (_, y: string, m: string, d: string) =>
      `${y}-${m.padStart(2, '0')}-${d.padStart(2, '0')}`)
    .replace(/(\d{1,2}):(\d{2})/g, (_, h: string, min: string) => `${h.padStart(2, '0')}:${min}`)
    .replace(/\s*[-~～至到]\s*/g, '-');
}

export function extractFields(text: string): FieldExtraction {
  const compact = collapseWhitespace(text);
  const rawCodes = extractAll(LOCATION_PATTERN, text);
  const rawSlots = extractAll(SLOT_PATTERN, text).map(normalizeSlot);
  const descriptions = extractAll(DESCRIPTION_PATTERN, text).map((item) =>
    collapseWhitespace(item).replace(/[，,。；;]+$/, ''));
  const locationCodes = [...new Set(rawCodes)];
  const slots = [...new Set(rawSlots)];
  return {
    description: descriptions[0] ?? '',
    locationCode: locationCodes[0] ?? '',
    appointmentSlot: slots[0] ?? '',
    allLocationCodes: locationCodes,
    allSlots: slots,
    allDescriptions: descriptions,
  };
}

export function textContainsFieldValue(text: string, value: string): boolean {
  if (!value) return true;
  return text.includes(value);
}
