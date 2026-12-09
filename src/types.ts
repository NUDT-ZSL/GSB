export type Severity = 'danger' | 'stripped';

export type FindingCategory =
  | 'script-element'
  | 'event-handler-attribute'
  | 'javascript-uri'
  | 'dangerous-uri-scheme'
  | 'external-resource'
  | 'encoded-payload'
  | 'attribute-breakout'
  | 'disallowed-element'
  | 'disallowed-attribute'
  | 'disallowed-style'
  | 'html-comment'
  | 'processing-instruction';

export interface Finding {
  category: FindingCategory;
  severity: Severity;
  offset: number;
  length: number;
  path: string;
  detail: string;
  evidence: string;
}

export interface Snippet {
  id: string;
  room: string;
  label: string;
  expectSafe: boolean;
  html: string;
  mustRetain: string[];
}

export interface SanitizeResult {
  id: string;
  verdict: 'admit' | 'reject';
  safeHtml: string;
  findings: Finding[];
  retainedTags: string[];
  retainedText: string;
  durationMs: number;
}

export type AuditContext = 'editor' | 'attribute' | 'text' | 'export';

export interface RuntimeEvent {
  id: string;
  context: AuditContext;
  kind: 'script-execution' | 'outbound-request';
  detail: string;
  at: number;
}

export interface AuditEntry {
  kind: 'context-transition' | 'order-trial' | 'runtime-event' | 'verdict-snapshot';
  at: number;
  detail: string;
}
