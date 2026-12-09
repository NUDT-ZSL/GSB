import { readFile, writeFile, mkdir } from 'node:fs/promises';
import { dirname, resolve } from 'node:path';
import { runBatch, verifyAgainstCriteria, buildAuditRecords, auditRecordsToJsonl, buildShiftConclusions, decisionStableKey, } from '../core/index.js';
function parseArgs(argv) {
    const positional = [];
    const flags = new Map();
    for (let index = 0; index < argv.length; index += 1) {
        const arg = argv[index];
        if (arg.startsWith('--')) {
            const key = arg.slice(2);
            const next = argv[index + 1];
            if (next !== undefined && !next.startsWith('--')) {
                flags.set(key, next);
                index += 1;
            }
            else {
                flags.set(key, 'true');
            }
        }
        else {
            positional.push(arg);
        }
    }
    return {
        command: positional[0] ?? 'verify',
        batch: flags.get('batch') ?? 'data/batch/batch.json',
        criteria: flags.get('criteria'),
        report: flags.get('report'),
        audit: flags.get('audit'),
        repeat: Number(flags.get('repeat') ?? '2'),
    };
}
async function readJson(path) {
    const raw = await readFile(resolve(path), 'utf8');
    return JSON.parse(raw);
}
function percentile(sorted, p) {
    if (sorted.length === 0)
        return 0;
    const index = Math.min(sorted.length - 1, Math.ceil(sorted.length * p) - 1);
    return sorted[Math.max(0, index)];
}
async function main() {
    const args = parseArgs(process.argv.slice(2));
    const batch = await readJson(args.batch);
    const runs = [];
    for (let round = 0; round < Math.max(1, args.repeat); round += 1) {
        runs.push(runBatch(batch));
    }
    const run = runs[0];
    const allSamples = run.samples.map((sample) => sample.ms).sort((a, b) => a - b);
    const latency = {
        count: allSamples.length,
        p50Ms: percentile(allSamples, 0.5),
        p95Ms: percentile(allSamples, 0.95),
        p99Ms: percentile(allSamples, 0.99),
        maxMs: allSamples[allSamples.length - 1] ?? 0,
        limitP95Ms: 150,
        limitMaxMs: 600,
    };
    const determinism = runs.slice(1).map((other) => {
        const a = run.decisions.map(decisionStableKey);
        const b = other.decisions.map(decisionStableKey);
        return JSON.stringify(a) === JSON.stringify(b);
    });
    const deterministic = determinism.every(Boolean);
    const conclusions = buildShiftConclusions(run.decisions);
    let verification = null;
    if (args.criteria) {
        const criteria = await readJson(args.criteria);
        verification = verifyAgainstCriteria(batch, criteria, run.decisions);
    }
    if (args.audit) {
        const runId = `RUN-${new Date().toISOString().replace(/[-:T.Z]/g, '').slice(0, 14)}`;
        const records = buildAuditRecords(batch, run, runId, new Date().toISOString());
        await mkdir(dirname(resolve(args.audit)), { recursive: true });
        await writeFile(resolve(args.audit), auditRecordsToJsonl(records), 'utf8');
    }
    const report = {
        generatedAt: new Date().toISOString(),
        cwd: process.cwd(),
        batchId: batch.batchId,
        packageCount: batch.packages.length,
        verdictCounts: {
            accept: run.decisions.filter((d) => d.verdict === 'accept').length,
            reject: run.decisions.filter((d) => d.verdict === 'reject').length,
        },
        latency,
        deterministic,
        repeatRuns: runs.length,
        conclusions: {
            consistent: conclusions.consistent,
            noteDelivery: {
                go: conclusions.noteDelivery.go,
                accepted: conclusions.noteDelivery.accepted,
                blocked: conclusions.noteDelivery.blocked,
                statement: conclusions.noteDelivery.statement,
                blockedEntries: conclusions.noteDelivery.blockedEntries,
            },
            announcementSync: {
                go: conclusions.announcementSync.go,
                accepted: conclusions.announcementSync.accepted,
                blocked: conclusions.announcementSync.blocked,
                statement: conclusions.announcementSync.statement,
                blockedEntries: conclusions.announcementSync.blockedEntries,
            },
        },
        criteria: verification ? {
            manifestPackages: verification.total,
            legalTotal: verification.legalTotal,
            mismatchCount: verification.mismatchCount,
            mismatches: verification.mismatches,
            falseRejects: verification.falseRejects,
            falseRejectRate: verification.falseRejectRate,
            illegalAccepted: verification.illegalAccepted,
            verdictAgreement: verification.verdictAgreement,
        } : null,
        decisionSummaries: run.decisions.map((decision) => ({
            packageId: decision.packageId,
            verdict: decision.verdict,
            selectedRepresentationId: decision.selectedRepresentationId,
            selectedMimeType: decision.selectedMimeType,
            sourceDeclared: decision.sourceDeclared,
            fields: decision.fields,
            linkDestinations: decision.links.map((link) => link.canonical),
            imageDestinations: decision.images.map((image) => image.canonical),
            contradictions: decision.contradictions,
            landing: decision.landing,
            reasons: decision.reasons,
            adjudicationMs: Number(decision.adjudicationMs.toFixed(4)),
        })),
    };
    if (args.report) {
        await mkdir(dirname(resolve(args.report)), { recursive: true });
        await writeFile(resolve(args.report), JSON.stringify(report, null, 2), 'utf8');
    }
    console.log(JSON.stringify({
        batchId: report.batchId,
        packageCount: report.packageCount,
        verdictCounts: report.verdictCounts,
        latency,
        deterministic,
        criteria: report.criteria ? {
            mismatchCount: report.criteria.mismatchCount,
            falseRejectRate: report.criteria.falseRejectRate,
            falseRejects: report.criteria.falseRejects,
            illegalAccepted: report.criteria.illegalAccepted,
        } : null,
        exits: {
            note: conclusions.noteDelivery.go ? 'GO' : 'NO-GO',
            announcement: conclusions.announcementSync.go ? 'GO' : 'NO-GO',
            consistent: conclusions.consistent,
        },
    }, null, 2));
    const criteriaFailed = verification !== null && verification.mismatchCount > 0;
    const latencyFailed = latency.p95Ms > 150 || latency.maxMs > 600;
    return criteriaFailed || latencyFailed || !deterministic ? 1 : 0;
}
main().then((code) => process.exit(code)).catch((error) => {
    console.error(error);
    process.exit(2);
});
