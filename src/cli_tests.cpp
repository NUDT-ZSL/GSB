#include "adjudicator.hpp"
#include "generator.hpp"
#include "jsonmini.hpp"
#include "loader.hpp"
#include "reference.hpp"
#include "stats.hpp"

#include <cmath>
#include <set>
#include <filesystem>
#include <iostream>
#include <system_error>
#include <string>

using namespace gsb;

namespace {

int g_failures = 0;
int g_checks = 0;

void check(bool condition, const std::string& message) {
    ++g_checks;
    if (!condition) {
        ++g_failures;
        std::cerr << "CHECK FAILED: " << message << "\n";
    }
}

bool nearly(double a, double b, double tolerance = 1e-9) {
    return std::fabs(a - b) <= tolerance;
}

void testStatistics() {
    check(nearly(medianValue({1.0, 2.0, 3.0}), 2.0), "median odd");
    check(nearly(medianValue({1.0, 2.0, 3.0, 4.0}), 2.5), "median even");
    std::vector<double> skewed = {10, 11, 12, 13, 100};
    check(nearly(medianValue(skewed), 12.0), "median resists extreme");
    check(percentileNearestRank({1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0}, 0.95) ==
              10.0,
          "p95 nearest rank");
    DeterministicRng rngA(42);
    DeterministicRng rngB(42);
    bool same = true;
    for (int i = 0; i < 100; ++i) {
        if (rngA.nextNormal() != rngB.nextNormal()) same = false;
    }
    check(same, "rng deterministic");
    DeterministicRng rngC(43);
    check(rngC.nextUniform() >= 0.0 && rngC.nextUniform() < 1.0, "rng uniform range");
}

void testJson() {
    Json root = Json::parse(R"({"rounds":[{"id":"R1","values":[1.5,null,2.5]}],"ok":true})");
    const Json* rounds = root.find("rounds");
    check(rounds != nullptr && rounds->isArray() && rounds->items.size() == 1, "json array");
    const Json* values = rounds->items[0].find("values");
    check(values != nullptr && values->items[1].isNull(), "json null slot");
    check(nearly(values->items[0].number, 1.5), "json number");
    Json roundtrip = Json::parse(root.dump(2));
    check(roundtrip.find("ok")->boolean, "json roundtrip bool");
}

Dataset buildCanonicalFixture(InjectionManifest* manifest) {
    GenConfig config;
    config.partsPerRound = 10;
    config.rounds = 10;
    config.seed = 20261210ULL;
    return generateDataset(config, manifest);
}

void testGeneratedWorld() {
    InjectionManifest manifest;
    Dataset dataset = buildCanonicalFixture(&manifest);
    check(dataset.rounds.size() == 10, "ten rounds");
    check(dataset.ledger.size() == 19, "ledger has 19 distinct parts");
    check(dataset.ledgerOf("WP-004") != nullptr, "duplicate has one ledger entry");

    std::set<std::string> batchesForDup;
    int dupAppearances = 0;
    for (const Round& round : dataset.rounds) {
        check(static_cast<int>(round.cells.size()) == 10, "ten cells per round");
        for (const Cell& cell : round.cells) {
            if (cell.partId == "WP-004") {
                batchesForDup.insert(cell.batchId);
                ++dupAppearances;
            }
        }
    }
    check(dupAppearances == 10, "duplicate appears in all ten rounds");
    check(batchesForDup.size() == 2, "duplicate spans two batches");
    check(manifest.outliers.size() == 7, "seven outlier injections");
    check(manifest.missing.size() == 6, "six missing injections");

    const Cell* wholeMissing = nullptr;
    for (const Round& round : dataset.rounds) {
        if (round.id != "R09") continue;
        for (const Cell& cell : round.cells) {
            if (cell.partId == "WB-07") wholeMissing = &cell;
        }
    }
    check(wholeMissing != nullptr && wholeMissing->presentCount() == 0,
          "whole missing pair encoded as null slots");
}

void testAdjudicationGates() {
    InjectionManifest manifest;
    Dataset dataset = buildCanonicalFixture(&manifest);
    Report report = adjudicateDataset(dataset);

    std::vector<ReferenceRound> reference = evaluateLedgerReference(dataset);
    int matches = 0;
    int intactFalseFails = 0;
    std::map<std::string, const RoundReport*> byId;
    for (const RoundReport& round : report.rounds) byId[round.roundId] = &round;
    for (const ReferenceRound& ref : reference) {
        bool kernelOk = byId[ref.roundId]->verdict == kVerdictComparable;
        if (kernelOk == ref.comparable) ++matches;
        if (ref.comparable && !kernelOk) ++intactFalseFails;
    }
    check(matches >= 9, "round agreement >= 9/10, got " + std::to_string(matches));
    check(intactFalseFails <= 1, "intact false fails <= 1");

    std::vector<BoundaryInfo> boundaries = analyzeBoundaryFlips(dataset, report);
    check(boundaries.size() == 3, "three condition-change boundaries, got " +
                                      std::to_string(boundaries.size()));
    for (const BoundaryInfo& boundary : boundaries) {
        double ratio = static_cast<double>(boundary.flippedParts) / boundary.sharedParts;
        check(ratio <= 0.10 + 1e-9,
              "boundary " + boundary.beforeRound + "->" + boundary.afterRound +
                  " flip ratio " + std::to_string(ratio));
    }

    check(report.duplicates.size() == 1, "exactly one duplicate report");
    if (!report.duplicates.empty()) {
        const DuplicateReport& duplicate = report.duplicates.front();
        check(duplicate.partId == "WP-004", "duplicate is WP-004");
        check(!duplicate.unmarkedInconsistency, "no unmarked duplicate inconsistency");
        check(duplicate.consistency == "both_marked_retest" ||
                  duplicate.consistency == "agreed_release",
              "duplicate resolved by a valid rule");
    }

    CoverageResult coverage = checkInjectionCoverage(dataset, report, manifest);
    check(coverage.outlierCovered == coverage.outlierInjections, "all outliers annotated");
    check(coverage.missingCovered == coverage.missingInjections, "all missing pairs annotated");
    check(coverage.allRoundsHaveVerdict, "every round has a definite verdict");
    check(report.p95RoundMsNearestRank < 900.0, "p95 round under 900 ms");
    check(report.totalAdjudicationMs < 120000.0, "total under 120 s");

    AcceptanceMetrics metrics = computeAcceptanceMetrics(dataset, report, "unit");
    check(metrics.roundAgreementPass, "metrics round agreement pass");
    check(metrics.intactFalseFailPass, "metrics intact false fail pass");
    check(metrics.flipPass, "metrics flip pass");
    check(metrics.releaseFloorPass,
          "release floor " + std::to_string(metrics.kernelReleasableParts) + ">=" +
              std::to_string(metrics.ledgerSupportedParts));
    check(metrics.noBlanketPass, "no blanket indistinguishability");
    check(metrics.duplicatePass, "metrics duplicate pass");
}

void testLoaderRoundtrip() {
    InjectionManifest manifest;
    Dataset dataset = buildCanonicalFixture(&manifest);
    std::string workdir = "gsb-test-work";
    std::filesystem::create_directories(workdir);
    writeGeneratedFiles(dataset, manifest, workdir);
    Dataset reloaded = loadDatasetFromDirectory(workdir);
    check(reloaded.rounds.size() == 10, "reloaded ten rounds");
    check(reloaded.ledger.size() == 19, "reloaded ledger");
    check(reloaded.totalPresentReadings() == dataset.totalPresentReadings(),
          "present reading count survives roundtrip");
    check(reloaded.totalPlannedSlots() == dataset.totalPlannedSlots(),
          "planned slot count survives roundtrip");
    std::error_code cleanupError;
    std::filesystem::remove_all(workdir, cleanupError);
}

void testDuplicateConflictRule() {
    Dataset dataset;
    dataset.unit = "mm";
    LedgerEntry p1;
    p1.partId = "P1";
    p1.calibratedValue = 10.0;
    p1.uncertainty = 0.01;
    p1.coverageFactor = 2.0;
    LedgerEntry p2;
    p2.partId = "P2";
    p2.calibratedValue = 10.5;
    p2.uncertainty = 0.01;
    p2.coverageFactor = 2.0;
    dataset.ledger = {p1, p2};
    dataset.indexLedger();

    auto makeRound = [](const std::string& id, const std::string& batch,
                        const std::string& op, double shift,
                        const std::vector<std::string>& parts) {
        Round round;
        round.id = id;
        round.batchId = batch;
        round.operators = {op};
        round.gears = {"G1"};
        round.rangeNominal = 10.0;
        round.partIds = parts;
        for (const std::string& partId : round.partIds) {
            Cell cell;
            cell.roundId = id;
            cell.batchId = batch;
            cell.partId = partId;
            cell.operatorId = op;
            cell.gear = "G1";
            cell.plannedReplicates = 3;
            double trueValue = partId == "P1" ? 10.0 : 10.5;
            for (int slot = 0; slot < 3; ++slot) {
                cell.values.push_back(trueValue + shift + (slot - 1) * 0.01);
                cell.present.push_back(true);
            }
            round.cells.push_back(cell);
        }
        return round;
    };
    dataset.rounds.push_back(
        makeRound("T1", "BATCH-X", "OP1", 0.0, {"P1", "P2"}));
    dataset.rounds.push_back(
        makeRound("T2", "BATCH-Y", "OP2", 0.55, {"P1"}));

    Report report = adjudicateDataset(dataset);
    check(report.duplicates.size() == 1, "synthetic duplicate detected");
    if (!report.duplicates.empty()) {
        const DuplicateReport& duplicate = report.duplicates.front();
        check(duplicate.consistency == "both_marked_retest",
              "conflicting placements both marked retest");
        check(!duplicate.unmarkedInconsistency, "synthetic conflict has zero unmarked");
        for (const DuplicatePlacement& placement : duplicate.placements) {
            check(placement.release == kPartRetest, "each placement retest");
        }
    }
    bool p1Retest = false;
    for (const PartReport& part : report.parts) {
        if (part.partId == "P1" && part.overallRelease == kPartRetest) p1Retest = true;
    }
    check(p1Retest, "duplicated part overall retest");
}

void testSeedRobustness() {
    const uint64_t seeds[] = {1ULL, 7ULL, 20261210ULL, 99ULL, 123456ULL};
    for (uint64_t seed : seeds) {
        GenConfig config;
        config.partsPerRound = 10;
        config.rounds = 10;
        config.seed = seed;
        InjectionManifest manifest;
        Dataset dataset = generateDataset(config, &manifest);
        Report report = adjudicateDataset(dataset);
        AcceptanceMetrics metrics = computeAcceptanceMetrics(dataset, report,
                                                             "seed-robustness");
        check(metrics.roundAgreementPass,
              "seed " + std::to_string(seed) + " round agreement " +
                  std::to_string(metrics.agreementMatches) + "/10");
        check(metrics.intactFalseFailPass,
              "seed " + std::to_string(seed) + " intact false fails");
        check(metrics.flipPass,
              "seed " + std::to_string(seed) + " boundary flip <= 10%");
        check(metrics.kernelReleasableParts >= 18,
              "seed " + std::to_string(seed) +
                  " at least the 18 non-duplicate parts remain releasable, got " +
                  std::to_string(metrics.kernelReleasableParts));
        check(metrics.largeGapCallRate >= 0.90,
              "seed " + std::to_string(seed) + " large-gap call rate stays high");
        check(metrics.duplicatePass,
              "seed " + std::to_string(seed) + " duplicate rule");
        check(report.p95RoundMsNearestRank < 900.0,
              "seed " + std::to_string(seed) + " p95 timing");
    }
}

}  // namespace

int main() {
    testStatistics();
    testJson();
    testGeneratedWorld();
    testAdjudicationGates();
    testLoaderRoundtrip();
    testDuplicateConflictRule();
    testSeedRobustness();

    std::cout << "gsb_tests: " << g_checks << " checks, " << g_failures
              << " failures\n";
    return g_failures == 0 ? 0 : 1;
}
