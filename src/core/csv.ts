export interface CsvField {
  value: string;
  tokenStart: number;
  tokenEnd: number;
}

export interface CsvRecord {
  fields: CsvField[];
  startLine: number;
}

export interface CsvDocument {
  headers: string[];
  records: CsvRecord[];
  hasBom: boolean;
}

function isLineBreak(ch: string | undefined): boolean {
  return ch === '\n' || ch === '\r';
}

// 单遍 RFC 4180 风格扫描：引号字段内的换行、制表与控制字符原样保留，
// 双引号转义为单个引号；同时记录每个字段在源文本中的精确片段区间。
export function parseCsv(source: string): CsvDocument {
  const text = source;
  let hasBom = false;
  let index = 0;
  if (text.charCodeAt(0) === 0xfeff) {
    hasBom = true;
    index = 1;
  }

  const records: CsvRecord[] = [];
  let line = 1;
  const length = text.length;

  const parseField = (): CsvField => {
    const tokenStart = index;
    if (text[index] === '"') {
      index += 1;
      let value = '';
      let closed = false;
      while (index < length) {
        const ch = text[index];
        if (ch === '"') {
          if (text[index + 1] === '"') {
            value += '"';
            index += 2;
            continue;
          }
          index += 1;
          closed = true;
          break;
        }
        if (ch === '\n') line += 1;
        value += ch;
        index += 1;
      }
      if (!closed) {
        return { value, tokenStart, tokenEnd: index };
      }
      let tail = '';
      while (index < length && text[index] !== ',' && !isLineBreak(text[index])) {
        tail += text[index];
        index += 1;
      }
      return { value: value + tail, tokenStart, tokenEnd: index - tail.length };
    }

    let value = '';
    while (index < length && text[index] !== ',' && !isLineBreak(text[index])) {
      value += text[index];
      index += 1;
    }
    return { value, tokenStart, tokenEnd: index };
  };

  const consumeLineBreak = (): void => {
    if (text[index] === '\r' && text[index + 1] === '\n') {
      index += 2;
    } else if (isLineBreak(text[index])) {
      index += 1;
    }
    line += 1;
  };

  while (index < length) {
    const startLine = line;
    const fields: CsvField[] = [];
    for (;;) {
      fields.push(parseField());
      if (text[index] === ',') {
        index += 1;
        continue;
      }
      break;
    }
    records.push({ fields, startLine });
    if (isLineBreak(text[index])) {
      consumeLineBreak();
      continue;
    }
    if (index >= length) break;
    // 字段后出现非分隔符（理论上不会发生在合规 CSV 中），跳过到行尾以保持扫描推进。
    while (index < length && !isLineBreak(text[index])) index += 1;
    if (isLineBreak(text[index])) consumeLineBreak();
  }

  const headerRecord = records[0];
  const headers = headerRecord ? headerRecord.fields.map((field) => field.value) : [];
  const dataRecords = records.slice(1);
  return { headers, records: dataRecords, hasBom };
}

export function sourceFragment(source: string, field: CsvField): string {
  return source.slice(field.tokenStart, field.tokenEnd);
}

// 与解析器互逆的 CSV 序列化：含逗号、引号、换行或首尾空白的字段按规则加引号并翻倍引号。
export function serializeCsv(headers: string[], rows: Record<string, string>[]): string {
  const escapeField = (value: string): string => {
    const needsQuote =
      value.includes(',') ||
      value.includes('"') ||
      value.includes('\n') ||
      value.includes('\r') ||
      value !== value.trim() ||
      value.includes('\t');
    if (!needsQuote) return value;
    return `"${value.replace(/"/g, '""')}"`;
  };
  const lines = [headers.map(escapeField).join(',')];
  for (const row of rows) {
    lines.push(headers.map((header) => escapeField(row[header] ?? '')).join(','));
  }
  return lines.join('\n') + '\n';
}

export function withBom(text: string): string {
  return '﻿' + text;
}
