import type { CodepointRange, ResourceKind } from './types.js';

export const ARTIFACT_FORMAT = 'gsb-font-release-artifact';
export const ARTIFACT_SCHEMA_VERSION = 1;

export interface ArtifactGlyph {
  codepoint: number;
  char: string;
  width?: number;
  label?: string;
}

export interface ArtifactEnvelope {
  format: typeof ARTIFACT_FORMAT;
  schemaVersion: typeof ARTIFACT_SCHEMA_VERSION;
  resourceId: string;
  title: string;
  kind: ResourceKind;
  generationIndex: number;
  generationId: string;
  lineageId: string;
  weight?: number;
  codepoints: number[];
  ranges: CodepointRange[];
  glyphs: ArtifactGlyph[];
  sampleText?: string;
  publishedAt?: string;
}

export function codePointToChar(codepoint: number): string {
  try {
    return String.fromCodePoint(codepoint);
  } catch {
    return '?';
  }
}

export function buildGlyphs(codepoints: number[], limit = 48): ArtifactGlyph[] {
  return codepoints.slice(0, limit).map((codepoint, index) => ({
    codepoint,
    char: codePointToChar(codepoint),
    width: 500 + ((codepoint * 17 + index * 31) % 300),
    label: `U+${codepoint.toString(16).toUpperCase().padStart(4, '0')}`,
  }));
}

export function createArtifactEnvelope(init: Omit<ArtifactEnvelope, 'format' | 'schemaVersion' | 'glyphs'> & {
  glyphs?: ArtifactGlyph[];
}): ArtifactEnvelope {
  return {
    format: ARTIFACT_FORMAT,
    schemaVersion: ARTIFACT_SCHEMA_VERSION,
    glyphs: init.glyphs ?? buildGlyphs(init.codepoints),
    ...init,
  };
}

export function encodeArtifactEnvelope(envelope: ArtifactEnvelope): Buffer {
  return Buffer.from(`${JSON.stringify(envelope, null, 2)}\n`, 'utf8');
}

export function decodeArtifactBuffer(buffer: Buffer): ArtifactEnvelope | undefined {
  try {
    const parsed = JSON.parse(buffer.toString('utf8')) as Partial<ArtifactEnvelope>;
    if (parsed?.format === ARTIFACT_FORMAT && parsed.schemaVersion === ARTIFACT_SCHEMA_VERSION) {
      return parsed as ArtifactEnvelope;
    }
  } catch {
    return undefined;
  }
  return undefined;
}
