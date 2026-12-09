import type { BatchFile, PackageDecision } from './types.js';

export interface ExpectedLink {
  canonical: string;
  kind?: string;
  tag?: string;
}

export interface ExpectedLanding {
  representationId: string;
  primaryCarrier: string;
  carriers: string[];
  reasons: string[];
  offendingTypes?: string[];
}

export interface PackageExpectation {
  packageId: string;
  legal: boolean;
  verdict: 'accept' | 'reject';
  selectedRepresentationId: string | null;
  selectedMimeType?: string | null;
  sourceDeclared: boolean;
  fields?: {
    description?: string;
    locationCode?: string;
    appointmentSlot?: string;
  };
  expectedLinks?: ExpectedLink[];
  expectedImages?: ExpectedLink[];
  expectedContradictionFields?: string[];
  landing?: ExpectedLanding | null;
  note?: string;
}

export interface AcceptanceCriteriaFile {
  manifestVersion: string;
  ruleVersion: string;
  name: string;
  siteOrigin: string;
  platformPriority: string[];
  packages: PackageExpectation[];
}

export interface Mismatch {
  packageId: string;
  path: string;
  expected: unknown;
  actual: unknown;
}

export interface CriteriaVerification {
  total: number;
  legalTotal: number;
  mismatches: Mismatch[];
  mismatchCount: number;
  falseRejects: string[];
  falseRejectRate: number;
  illegalAccepted: string[];
  verdictAgreement: number;
}

function canonicalSet(links: Array<{ canonical: string; kind: string }>): Map<string, string> {
  const map = new Map<string, string>();
  for (const link of links) map.set(link.canonical, link.kind);
  return map;
}

export function verifyAgainstCriteria(batch: BatchFile, criteria: AcceptanceCriteriaFile, decisions?: PackageDecision[]): CriteriaVerification {
  const decisionById = new Map<string, PackageDecision>();
  if (decisions) for (const decision of decisions) decisionById.set(decision.packageId, decision);
  const mismatchList: Mismatch[] = [];
  const falseRejects: string[] = [];
  const illegalAccepted: string[] = [];
  let verdictAgreement = 0;
  let legalTotal = 0;

  for (const expected of criteria.packages) {
    const pkg = batch.packages.find((item) => item.packageId === expected.packageId);
    const decision = decisionById.get(expected.packageId);
    if (!pkg) {
      mismatchList.push({ packageId: expected.packageId, path: 'package', expected: 'present in batch', actual: 'missing' });
      continue;
    }
    if (!decision) {
      mismatchList.push({ packageId: expected.packageId, path: 'decision', expected: 'computed', actual: 'missing' });
      continue;
    }

    if (expected.legal) legalTotal += 1;
    if (decision.verdict === expected.verdict) verdictAgreement += 1;
    else mismatchList.push({ packageId: expected.packageId, path: 'verdict', expected: expected.verdict, actual: decision.verdict });

    if (expected.legal && decision.verdict === 'reject') falseRejects.push(expected.packageId);
    if (!expected.legal && decision.verdict === 'accept') illegalAccepted.push(expected.packageId);

    if (decision.selectedRepresentationId !== expected.selectedRepresentationId) {
      mismatchList.push({
        packageId: expected.packageId, path: 'selectedRepresentationId',
        expected: expected.selectedRepresentationId, actual: decision.selectedRepresentationId,
      });
    }
    if (expected.selectedMimeType !== undefined && decision.selectedMimeType !== expected.selectedMimeType) {
      mismatchList.push({
        packageId: expected.packageId, path: 'selectedMimeType',
        expected: expected.selectedMimeType, actual: decision.selectedMimeType,
      });
    }
    if (decision.sourceDeclared !== expected.sourceDeclared) {
      mismatchList.push({
        packageId: expected.packageId, path: 'sourceDeclared',
        expected: expected.sourceDeclared, actual: decision.sourceDeclared,
      });
    }

    if (expected.fields) {
      const checks: Array<['description' | 'locationCode' | 'appointmentSlot', string | undefined, string]> = [
        ['description', expected.fields.description, decision.fields.description],
        ['locationCode', expected.fields.locationCode, decision.fields.locationCode],
        ['appointmentSlot', expected.fields.appointmentSlot, decision.fields.appointmentSlot],
      ];
      for (const [field, expectedValue, actualValue] of checks) {
        if (expectedValue !== undefined && expectedValue !== '' && actualValue !== expectedValue) {
          mismatchList.push({ packageId: expected.packageId, path: `fields.${field}`, expected: expectedValue, actual: actualValue });
        }
      }
    }

    if (expected.expectedLinks) {
      const actual = canonicalSet(decision.links);
      for (const expectedLink of expected.expectedLinks) {
        if (!actual.has(expectedLink.canonical)) {
          mismatchList.push({ packageId: expected.packageId, path: 'links.canonical', expected: expectedLink.canonical, actual: [...actual.keys()] });
        } else if (expectedLink.kind && actual.get(expectedLink.canonical) !== expectedLink.kind) {
          mismatchList.push({
            packageId: expected.packageId, path: 'links.kind',
            expected: expectedLink.kind, actual: actual.get(expectedLink.canonical),
          });
        }
      }
      if (expected.expectedLinks.length !== decision.links.length) {
        mismatchList.push({
          packageId: expected.packageId, path: 'links.count',
          expected: expected.expectedLinks.length, actual: decision.links.length,
        });
      }
    }

    if (expected.expectedImages) {
      const actual = canonicalSet(decision.images);
      for (const expectedImage of expected.expectedImages) {
        if (!actual.has(expectedImage.canonical)) {
          mismatchList.push({ packageId: expected.packageId, path: 'images.canonical', expected: expectedImage.canonical, actual: [...actual.keys()] });
        }
      }
    }

    if (expected.expectedContradictionFields) {
      const actualFields = decision.contradictions.map((item) => item.field).sort();
      const expectedFields = [...expected.expectedContradictionFields].sort();
      if (JSON.stringify(actualFields) !== JSON.stringify(expectedFields)) {
        mismatchList.push({ packageId: expected.packageId, path: 'contradictions', expected: expectedFields, actual: actualFields });
      }
    }

    if (expected.landing) {
      const landing = decision.landing;
      if (!landing) {
        mismatchList.push({ packageId: expected.packageId, path: 'landing', expected: expected.landing, actual: null });
      } else {
        if (landing.representationId !== expected.landing.representationId) {
          mismatchList.push({ packageId: expected.packageId, path: 'landing.representationId', expected: expected.landing.representationId, actual: landing.representationId });
        }
        if (landing.primaryCarrier !== expected.landing.primaryCarrier) {
          mismatchList.push({ packageId: expected.packageId, path: 'landing.primaryCarrier', expected: expected.landing.primaryCarrier, actual: landing.primaryCarrier });
        }
        const carriersMatch = JSON.stringify([...landing.carriers].sort()) === JSON.stringify([...expected.landing.carriers].sort());
        if (!carriersMatch) {
          mismatchList.push({ packageId: expected.packageId, path: 'landing.carriers', expected: expected.landing.carriers, actual: landing.carriers });
        }
        const reasonsMatch = JSON.stringify([...landing.reasons].sort()) === JSON.stringify([...expected.landing.reasons].sort());
        if (!reasonsMatch) {
          mismatchList.push({ packageId: expected.packageId, path: 'landing.reasons', expected: expected.landing.reasons, actual: landing.reasons });
        }
        if (expected.landing.offendingTypes) {
          const actualTypes = [...new Set(landing.offending.map((entry) => entry.type))].sort();
          const expectedTypes = [...expected.landing.offendingTypes].sort();
          if (JSON.stringify(actualTypes) !== JSON.stringify(expectedTypes)) {
            mismatchList.push({ packageId: expected.packageId, path: 'landing.offendingTypes', expected: expectedTypes, actual: actualTypes });
          }
        }
      }
    } else if (decision.landing) {
      mismatchList.push({ packageId: expected.packageId, path: 'landing', expected: null, actual: decision.landing });
    }
  }

  return {
    total: criteria.packages.length,
    legalTotal,
    mismatches: mismatchList,
    mismatchCount: mismatchList.length,
    falseRejects,
    falseRejectRate: legalTotal > 0 ? falseRejects.length / legalTotal : 0,
    illegalAccepted,
    verdictAgreement,
  };
}
