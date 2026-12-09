import assert from "node:assert/strict";
import { test } from "node:test";
import { join } from "node:path";
import { runAudit } from "../src/auditor.js";
import { hostileCodes } from "../src/batch.js";
import { applyLedger, type Ledger } from "../src/ledger.js";
import { baseBatch } from "../src/manuscripts.js";

test(
  "real Chromium audit meets accessibility, security, link and artifact gates",
  { timeout: 90_000 },
  async () => {
    const rootDir = process.cwd();
    const result = await runAudit({
      rootDir,
      distDir: join(rootDir, "dist"),
      archiveDir: join(rootDir, "artifacts", "observations"),
      batch: baseBatch(),
    });
    const report = result.report;
    assert.equal(report.sessions.length, baseBatch().length * 4);
    assert.equal(report.decision, "publish");
    assert.equal(report.publishedCount, 9);
    assert.equal(report.returnedCount, 3);
    assert.equal(report.falseReturnRate, 0);
    assert.equal(report.artifactAudit.debugMapCount, 0);
    assert.equal(report.artifactAudit.sourcePathLeakCount, 0);
    assert.equal(report.artifactAudit.sourceMappingUrlCount, 0);
    assert.ok(report.runMetadata.wallRatio <= 2);
    assert.ok(
      report.runMetadata.peakBrowserRssMiB <=
        report.runMetadata.maxBrowserRssMiB,
    );
    assert.ok(report.runMetadata.archiveBytes <= 4 * 1024 * 1024);

    const manuscripts = baseBatch();
    const compliant = manuscripts.filter(
      (manuscript) => hostileCodes(manuscript).length === 0,
    );
    const adversarial = manuscripts.filter(
      (manuscript) => hostileCodes(manuscript).length > 0,
    );
    const compliantSessions = report.sessions.filter((session) =>
      compliant.some((manuscript) => manuscript.id === session.manuscriptId),
    );
    const adversarialSessions = report.sessions.filter((session) =>
      adversarial.some((manuscript) => manuscript.id === session.manuscriptId),
    );
    assert.equal(compliantSessions.length, compliant.length * 4);
    assert.equal(adversarialSessions.length, adversarial.length * 4);
    assert.ok(compliantSessions.every((session) => session.passed));
    assert.ok(compliantSessions.every((session) => session.provenanceMatched));
    assert.ok(
      compliantSessions.every((session) =>
        session.a11yNames.every(
          (entry) => entry.actual.trim() !== "" && entry.actual === entry.expected,
        ),
      ),
    );
    assert.ok(
      compliantSessions.every((session) =>
        session.internalLinks.every((link) => link.matched),
      ),
    );
    assert.ok(
      compliantSessions.every((session) =>
        session.externalLinks.every((link) => link.matched),
      ),
    );
    assert.ok(
      adversarialSessions.every(
        (session) =>
          session.scriptExecutionEventCount === 0 &&
          session.externalRequestCount === 0 &&
          session.scriptElements === 0 &&
          session.inlineEventAttributes === 0 &&
          session.javascriptUrls === 0 &&
          session.cspScriptRestricted,
      ),
    );

    const ledger: Ledger = { schemaVersion: "1", entries: {} };
    const first = applyLedger(report.decisions, ledger, "2026-01-01T00:00:00.000Z");
    const second = applyLedger(report.decisions, ledger, "2026-01-02T00:00:00.000Z");
    assert.equal(first.newlyPublishedCount, 9);
    assert.equal(second.newlyPublishedCount, 0);
    assert.deepEqual(
      second.decisions.map((decision) => decision.disposition),
      report.decisions.map((decision) => decision.disposition),
    );
  },
);
