import assert from "node:assert/strict";
import { test } from "node:test";
import { canonicalizeBatch, hostileCodes } from "../src/batch.js";
import { detectHostileMarkers, escapeHtml, normalizeHostileText } from "../src/security.js";
import { baseBatch } from "../src/manuscripts.js";
import { renderManuscriptPage } from "../src/render.js";
import { applyLedger, type Ledger } from "../src/ledger.js";
import { MAX_ARCHIVE_BYTES, MAX_ARCHIVE_RUNS } from "../src/archive.js";

test("HTML rendering escapes hostile markup without dropping text", () => {
  assert.equal(
    escapeHtml('<script>alert("x")</script>'),
    "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;",
  );
  const adversarial = baseBatch().find((manuscript) => manuscript.id === "x-01");
  assert.ok(adversarial);
  const html = renderManuscriptPage(adversarial, {
    buildId: "b".repeat(32),
    publicationId: "p".repeat(20),
    cssHref: "/assets/site.css",
  });
  assert.equal(/<script[\s>]/i.test(html), false);
  assert.equal(/\son[a-z]+\s*=\s*["']/i.test(html), false);
  assert.equal(/javascript\s*:/i.test(html), false);
  assert.match(html, /&amp;lt;script&amp;gt;/);
  assert.match(html, /&lt;div hidden&gt;/);
  assert.match(html, /script-src &#39;none&#39;/);
});

test("multi-encoded hostile text is detected after bounded decoding", () => {
  const payload =
    "%253Cscript%253Ewindow.x%253D1%253C/script%253E";
  assert.match(normalizeHostileText(payload), /<script>window\.x=1<\/script>/);
  assert.deepEqual(detectHostileMarkers(payload), ["script-tag"]);
  const adversarial = baseBatch().find((manuscript) => manuscript.id === "x-02");
  assert.ok(adversarial);
  assert.ok(hostileCodes(adversarial).includes("script-tag"));
  const compliant = baseBatch().find((manuscript) => manuscript.id === "c-01");
  assert.ok(compliant);
  assert.deepEqual(hostileCodes(compliant), []);
});

test("order and exact duplicates canonicalize to the same decisions input", () => {
  const original = baseBatch();
  const shuffled = [...original].reverse();
  const duplicated = [...shuffled, structuredClone(shuffled[0]!), structuredClone(shuffled[5]!)];
  const first = canonicalizeBatch(original);
  const second = canonicalizeBatch(duplicated);
  assert.deepEqual(
    first.manuscripts.map((manuscript) => manuscript.id),
    second.manuscripts.map((manuscript) => manuscript.id),
  );
  assert.equal(second.duplicateCount, 2);
  assert.equal(first.conflicts.length, 0);
  assert.equal(second.conflicts.length, 0);
});

test("ledger suppresses second publication and preserves a prior return", () => {
  const decisions = [
    {
      manuscriptId: "c-01",
      contentDigest: "d1",
      disposition: "publish" as const,
      findings: [],
      findingsTruncated: 0,
      publicationId: "pub1",
      publicationPath: "/p/pub1.html",
    },
    {
      manuscriptId: "x-01",
      contentDigest: "d2",
      disposition: "return" as const,
      findings: [],
      findingsTruncated: 0,
      publicationId: "pub2",
      publicationPath: "/p/pub2.html",
    },
  ];
  const ledger: Ledger = { schemaVersion: "1", entries: {} };
  const first = applyLedger(decisions, ledger, "2026-01-01T00:00:00.000Z");
  assert.equal(first.newlyPublishedCount, 1);
  const second = applyLedger(decisions, ledger, "2026-01-02T00:00:00.000Z");
  assert.equal(second.newlyPublishedCount, 0);
  assert.equal(second.duplicateSuppressedCount, 1);
  const attemptedPromotion = applyLedger(
    [{ ...decisions[1]!, disposition: "publish" as const }],
    ledger,
    "2026-01-03T00:00:00.000Z",
  );
  assert.equal(attemptedPromotion.decisions[0]?.disposition, "return");
});

test("archive and record budgets are explicit and finite", () => {
  assert.ok(MAX_ARCHIVE_RUNS > 0 && MAX_ARCHIVE_RUNS <= 10);
  assert.ok(MAX_ARCHIVE_BYTES > 0 && MAX_ARCHIVE_BYTES <= 8 * 1024 * 1024);
});
