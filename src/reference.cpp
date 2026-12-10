#include "reference.hpp"
#include "stats.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <map>
#include <set>
#include <tuple>

namespace gsb {

namespace {

std::string roundLabel(int index) {
    char buffer[16];
    std::snprintf(buffer, sizeof(buffer), "R%02d", index + 1);
    return buffer;
}

struct CanonicalPair {
    std::string left;
    std::string right;
    double gap;
};

std::vector<CanonicalPair> canonicalPairsForRound(const Dataset& dataset,
                                                 const Round& round) {
    std::vector<std::string> parts;
    for (const std::string& partId : round.partIds) {
        if (dataset.ledgerOf(partId) != nullptr) parts.push_back(partId);
    }
    std::sort(parts.begin(), parts.end(), [&](const std::string& a, const std::string& b) {
        return dataset.ledgerOf(a)->calibratedValue <
               dataset.ledgerOf(b)->calibratedValue;
    });
    std::vector<CanonicalPair> pairs;
    for (size_t i = 0; i + 1 < parts.size(); ++i) {
        pairs.push_back({parts[i], parts[i + 1],
                         dataset.ledgerOf(parts[i + 1])->calibratedValue -
                             dataset.ledgerOf(parts[i])->calibratedValue});
    }
    return pairs;
}

using CallMap = std::map<std::tuple<std::string, std::string, std::string>, bool>;

CallMap buildCallMap(const Report& report) {
    CallMap calls;
    for (const PartReport& part : report.parts) {
        for (const PartRoundVerdict& roundVerdict : part.rounds) {
            for (const PairVerdict& pair : roundVerdict.pairs) {
                calls[{roundVerdict.roundId, part.partId, pair.neighborId}] =
                    pair.distinguishable;
            }
        }
    }
    return calls;
}

}  // namespace

std::vector<ReferenceRound> evaluateLedgerReference(const Dataset& dataset) {
    std::vector<ReferenceRound> results;
    for (const Round& round : dataset.rounds) {
        ReferenceRound reference;
        reference.roundId = round.id;

        std::map<std::string, std::vector<double>> readingsByPart;
        for (const Cell& cell : round.cells) {
            for (size_t i = 0; i < cell.present.size(); ++i) {
                if (cell.present[i]) readingsByPart[cell.partId].push_back(cell.values[i]);
            }
        }

        std::vector<double> centers;
        std::vector<std::vector<double>> cellReadings;
        for (auto& [partId, readings] : readingsByPart) {
            if (readings.empty()) continue;
            double center = medianValue(readings);
            centers.push_back(center);
            cellReadings.push_back(readings);
        }
        double sigma = pooledRepeatabilitySigma(cellReadings);
        if (sigma < 1e-6) sigma = 1e-3;
        reference.sigma = sigma;

        std::vector<double> offsets;
        for (const auto& [partId, readings] : readingsByPart) {
            const LedgerEntry* ledger = dataset.ledgerOf(partId);
            if (ledger == nullptr || readings.empty()) continue;
            offsets.push_back(medianValue(readings) - ledger->calibratedValue);
        }
        reference.offset = offsets.empty() ? 0.0 : medianValue(offsets);
        reference.usableParts = static_cast<int>(centers.size());
        reference.totalParts = static_cast<int>(round.partIds.size());
        double usableRatio = reference.totalParts == 0
                                 ? 0.0
                                 : static_cast<double>(reference.usableParts) /
                                       static_cast<double>(reference.totalParts);
        reference.comparable = usableRatio >= MIN_USABLE_RATIO &&
                               std::fabs(reference.offset) <= BIAS_TOL_MM &&
                               reference.sigma <= SIGMA_TOL_MM;
        results.push_back(reference);
    }
    return results;
}

std::vector<BoundaryInfo> analyzeBoundaryFlips(const Dataset& dataset,
                                               const Report& report) {
    CallMap calls = buildCallMap(report);
    std::vector<BoundaryInfo> boundaries;

    for (size_t i = 0; i + 1 < dataset.rounds.size(); ++i) {
        const Round& before = dataset.rounds[i];
        const Round& after = dataset.rounds[i + 1];

        std::set<std::string> opsBefore(before.operators.begin(), before.operators.end());
        std::set<std::string> opsAfter(after.operators.begin(), after.operators.end());
        std::set<std::string> gearsBefore(before.gears.begin(), before.gears.end());
        std::set<std::string> gearsAfter(after.gears.begin(), after.gears.end());
        bool operatorChanged = opsBefore != opsAfter;
        bool gearChanged = gearsBefore != gearsAfter;
        if (!operatorChanged && !gearChanged) continue;

        std::set<std::string> afterParts(after.partIds.begin(), after.partIds.end());
        std::vector<std::string> shared;
        for (const std::string& partId : before.partIds) {
            if (afterParts.count(partId)) shared.push_back(partId);
        }
        double overlapRatio =
            static_cast<double>(shared.size()) /
            std::max(1.0, static_cast<double>(
                              std::min(before.partIds.size(), after.partIds.size())));
        if (overlapRatio < 0.5) continue;

        BoundaryInfo boundary;
        boundary.beforeRound = before.id;
        boundary.afterRound = after.id;
        boundary.sharedParts = static_cast<int>(shared.size());
        if (operatorChanged && gearChanged) boundary.trigger = "操作者轮换且量程档位更换";
        else if (operatorChanged) boundary.trigger = "操作者轮换";
        else boundary.trigger = "量程档位更换";

        std::vector<CanonicalPair> pairs = canonicalPairsForRound(dataset, before);
        for (const CanonicalPair& pair : pairs) {
            auto beforeCall = calls.find({before.id, pair.left, pair.right});
            auto afterCall = calls.find({after.id, pair.left, pair.right});
            if (beforeCall == calls.end() || afterCall == calls.end()) continue;
            if (beforeCall->second != afterCall->second) {
                boundary.flippedPairs += 1;
                boundary.flippedPairDescriptions.push_back(
                    before.id + " " + pair.left + "<->" + pair.right + " => " + after.id);
            }
        }

        for (const std::string& partId : shared) {
            const CanonicalPair* nearest = nullptr;
            for (const CanonicalPair& pair : pairs) {
                if (pair.left != partId && pair.right != partId) continue;
                if (nearest == nullptr || pair.gap < nearest->gap) nearest = &pair;
            }
            if (nearest == nullptr) continue;
            std::string neighbor = nearest->left == partId ? nearest->right : nearest->left;
            auto beforeCall = calls.find({before.id, partId, neighbor});
            auto afterCall = calls.find({after.id, partId, neighbor});
            if (beforeCall == calls.end() || afterCall == calls.end()) continue;
            if (beforeCall->second != afterCall->second) {
                boundary.flippedParts += 1;
                boundary.flippedPartIds.push_back(partId);
            }
        }
        boundaries.push_back(std::move(boundary));
    }
    return boundaries;
}

CoverageResult checkInjectionCoverage(const Dataset& dataset, const Report& report,
                                     const InjectionManifest& manifest) {
    CoverageResult coverage;
    coverage.outlierInjections = static_cast<int>(manifest.outliers.size());
    coverage.missingInjections = static_cast<int>(manifest.missing.size());

    std::set<std::pair<std::string, std::string>> outlierKeys;
    for (const OutlierFlag& flag : report.outliers) {
        outlierKeys.insert({flag.roundId, flag.partId});
    }
    std::set<std::pair<std::string, std::string>> missingKeys;
    for (const MissingFlag& flag : report.missing) {
        missingKeys.insert({flag.roundId, flag.partId});
    }
    for (const OutlierInjection& injection : manifest.outliers) {
        if (outlierKeys.count({roundLabel(injection.roundIndex), injection.partId})) {
            coverage.outlierCovered += 1;
        }
    }
    for (const MissingInjection& injection : manifest.missing) {
        if (missingKeys.count({roundLabel(injection.roundIndex), injection.partId})) {
            coverage.missingCovered += 1;
        }
    }
    for (const RoundReport& round : report.rounds) {
        if (round.verdict != kVerdictComparable &&
            round.verdict != kVerdictRetest &&
            round.verdict != kVerdictNotComparable) {
            coverage.allRoundsHaveVerdict = false;
        }
    }
    (void)dataset;
    return coverage;
}

AcceptanceMetrics computeAcceptanceMetrics(const Dataset& dataset, const Report& report,
                                           const std::string& scaleLabel) {
    AcceptanceMetrics metrics;
    metrics.scaleLabel = scaleLabel;
    metrics.rounds = static_cast<int>(dataset.rounds.size());

    std::vector<ReferenceRound> reference = evaluateLedgerReference(dataset);
    std::map<std::string, const RoundReport*> kernelRoundById;
    for (const RoundReport& round : report.rounds) kernelRoundById[round.roundId] = &round;

    for (const ReferenceRound& ref : reference) {
        auto it = kernelRoundById.find(ref.roundId);
        if (it == kernelRoundById.end()) continue;
        bool kernelComparable = it->second->verdict == kVerdictComparable;
        if (kernelComparable == ref.comparable) metrics.agreementMatches += 1;
        if (ref.comparable) {
            metrics.intactRounds += 1;
            if (!kernelComparable) metrics.intactFalseFails += 1;
        }
    }
    metrics.agreementRate = metrics.rounds == 0
                                ? 0.0
                                : static_cast<double>(metrics.agreementMatches) /
                                      static_cast<double>(metrics.rounds);
    metrics.roundAgreementPass = metrics.agreementRate >= 0.90 - 1e-12;
    metrics.intactFalseFailPass = metrics.intactFalseFails <= 1;

    metrics.boundaries = analyzeBoundaryFlips(dataset, report);
    double maxRatio = 0.0;
    bool flipOk = true;
    for (const BoundaryInfo& boundary : metrics.boundaries) {
        auto roundIt = std::find_if(dataset.rounds.begin(), dataset.rounds.end(),
                                    [&](const Round& round) {
                                        return round.id == boundary.beforeRound;
                                    });
        int totalParts = roundIt == dataset.rounds.end() ? boundary.sharedParts
                                                         : static_cast<int>(roundIt->partIds.size());
        double ratio = static_cast<double>(boundary.flippedParts) / std::max(1, totalParts);
        maxRatio = std::max(maxRatio, ratio);
        if (ratio > 0.10 + 1e-9) flipOk = false;
    }
    metrics.maxFlipRatio = maxRatio;
    metrics.flipPass = flipOk && !metrics.boundaries.empty();

    std::vector<double> sigmas;
    for (const ReferenceRound& ref : reference) sigmas.push_back(ref.sigma);
    double sigmaBase = medianValue(sigmas);
    double floorLimit = Z_CRIT * 1.2533141373155 * sigmaBase * std::sqrt(2.0 / 3.0);
    double blanketThreshold = 2.0 * floorLimit;

    std::set<std::string> supportedParts;
    int largeTotal = 0;
    int largeCorrect = 0;
    CallMap calls = buildCallMap(report);
    for (const Round& round : dataset.rounds) {
        std::vector<CanonicalPair> pairs = canonicalPairsForRound(dataset, round);
        for (const CanonicalPair& pair : pairs) {
            if (pair.gap > floorLimit) {
                supportedParts.insert(pair.left);
                supportedParts.insert(pair.right);
            }
            if (pair.gap >= blanketThreshold) {
                auto call = calls.find({round.id, pair.left, pair.right});
                if (call != calls.end()) {
                    largeTotal += 1;
                    if (call->second) largeCorrect += 1;
                }
            }
        }
    }
    metrics.ledgerSupportedParts = static_cast<int>(supportedParts.size());
    metrics.kernelReleasableParts =
        report.partsReleasable + report.partsConditional;
    metrics.releaseFloorPass =
        metrics.kernelReleasableParts >= metrics.ledgerSupportedParts;
    metrics.largeGapPairsTotal = largeTotal;
    metrics.largeGapCallsDistinguishable = largeCorrect;
    metrics.largeGapCallRate =
        largeTotal == 0 ? 0.0 : static_cast<double>(largeCorrect) / largeTotal;
    metrics.noBlanketPass = largeTotal > 0 && metrics.largeGapCallRate >= 0.90;

    metrics.duplicateParts = static_cast<int>(report.duplicates.size());
    for (const DuplicateReport& duplicate : report.duplicates) {
        bool validState = duplicate.consistency == "agreed_release" ||
                          duplicate.consistency == "both_marked_retest";
        bool consistent = !duplicate.unmarkedInconsistency && validState;
        if (duplicate.consistency == "both_marked_retest") {
            for (const DuplicatePlacement& placement : duplicate.placements) {
                if (placement.release != kPartRetest ||
                    placement.comparability != kVerdictRetest) {
                    consistent = false;
                }
            }
        }
        if (duplicate.consistency == "agreed_release") {
            for (const DuplicatePlacement& placement : duplicate.placements) {
                if (placement.release != kRelease) consistent = false;
            }
        }
        if (!consistent) metrics.duplicateUnmarked += 1;
    }
    metrics.duplicatePass = metrics.duplicateUnmarked == 0 && metrics.duplicateParts >= 1;

    metrics.p95Ms = report.p95RoundMsNearestRank;
    metrics.timingP95Pass = metrics.p95Ms <= 900.0;
    metrics.totalMs = report.totalAdjudicationMs;
    metrics.timingTotalPass = metrics.totalMs <= 120000.0;

    metrics.failures.clear();
    if (!metrics.roundAgreementPass)
        metrics.failures.push_back("逐轮一致率 " +
                                   std::to_string(metrics.agreementRate).substr(0, 5) +
                                   " 低于 0.90");
    if (!metrics.intactFalseFailPass)
        metrics.failures.push_back("完好轮次误判失效 " +
                                   std::to_string(metrics.intactFalseFails) + " 轮，超过 1 轮");
    if (!metrics.flipPass)
        metrics.failures.push_back("条件更换边界翻转比例 " +
                                   std::to_string(metrics.maxFlipRatio).substr(0, 5) +
                                   " 超过 0.10 或缺少边界");
    if (!metrics.releaseFloorPass)
        metrics.failures.push_back("可放行工件 " +
                                   std::to_string(metrics.kernelReleasableParts) +
                                   " 少于台账支持 " +
                                   std::to_string(metrics.ledgerSupportedParts));
    if (!metrics.noBlanketPass)
        metrics.failures.push_back("大间距相邻工件可分辨率 " +
                                   std::to_string(metrics.largeGapCallRate).substr(0, 5) +
                                   " 异常，疑似整体抬高门槛");
    if (!metrics.duplicatePass)
        metrics.failures.push_back("重复编入工件存在未标记不一致");
    if (!metrics.timingP95Pass)
        metrics.failures.push_back("单轮 p95 耗时 " + std::to_string(metrics.p95Ms) +
                                   " ms 超过 900 ms");
    if (!metrics.timingTotalPass)
        metrics.failures.push_back("总判定耗时超过 120 s");
    return metrics;
}

Json acceptanceMetricsToJson(const AcceptanceMetrics& metrics) {
    Json root = Json::objectValue();
    root.set("scale_label", Json::stringValue(metrics.scaleLabel));
    root.set("rounds", Json::numberValue(metrics.rounds));
    root.set("round_agreement_matches", Json::numberValue(metrics.agreementMatches));
    root.set("round_agreement_rate", Json::numberValue(metrics.agreementRate));
    root.set("round_agreement_pass", Json::boolValue(metrics.roundAgreementPass));
    root.set("intact_rounds", Json::numberValue(metrics.intactRounds));
    root.set("intact_false_fails", Json::numberValue(metrics.intactFalseFails));
    root.set("intact_false_fail_pass", Json::boolValue(metrics.intactFalseFailPass));

    Json boundaries = Json::arrayValue();
    for (const BoundaryInfo& boundary : metrics.boundaries) {
        Json item = Json::objectValue();
        item.set("before_round", Json::stringValue(boundary.beforeRound));
        item.set("after_round", Json::stringValue(boundary.afterRound));
        item.set("trigger", Json::stringValue(boundary.trigger));
        item.set("shared_parts", Json::numberValue(boundary.sharedParts));
        item.set("flipped_parts", Json::numberValue(boundary.flippedParts));
        item.set("flipped_pairs", Json::numberValue(boundary.flippedPairs));
        Json ids = Json::arrayValue();
        for (const std::string& id : boundary.flippedPartIds) ids.push(Json::stringValue(id));
        item.set("flipped_part_ids", std::move(ids));
        Json pairDesc = Json::arrayValue();
        for (const std::string& desc : boundary.flippedPairDescriptions) {
            pairDesc.push(Json::stringValue(desc));
        }
        item.set("flipped_pairs_detail", std::move(pairDesc));
        boundaries.push(std::move(item));
    }
    root.set("boundary_flips", std::move(boundaries));
    root.set("max_flip_ratio", Json::numberValue(metrics.maxFlipRatio));
    root.set("flip_pass", Json::boolValue(metrics.flipPass));
    root.set("ledger_supported_releasable_parts",
             Json::numberValue(metrics.ledgerSupportedParts));
    root.set("kernel_releasable_parts", Json::numberValue(metrics.kernelReleasableParts));
    root.set("release_floor_pass", Json::boolValue(metrics.releaseFloorPass));
    root.set("large_gap_pair_observations", Json::numberValue(metrics.largeGapPairsTotal));
    root.set("large_gap_distinguishable", Json::numberValue(metrics.largeGapCallsDistinguishable));
    root.set("large_gap_call_rate", Json::numberValue(metrics.largeGapCallRate));
    root.set("no_blanket_indistinguishable_pass", Json::boolValue(metrics.noBlanketPass));
    root.set("duplicate_parts", Json::numberValue(metrics.duplicateParts));
    root.set("duplicate_unmarked_inconsistencies", Json::numberValue(metrics.duplicateUnmarked));
    root.set("duplicate_pass", Json::boolValue(metrics.duplicatePass));
    root.set("outlier_injections", Json::numberValue(metrics.coverage.outlierInjections));
    root.set("outlier_covered", Json::numberValue(metrics.coverage.outlierCovered));
    root.set("missing_injections", Json::numberValue(metrics.coverage.missingInjections));
    root.set("missing_covered", Json::numberValue(metrics.coverage.missingCovered));
    root.set("all_rounds_have_verdict", Json::boolValue(metrics.coverage.allRoundsHaveVerdict));
    root.set("quality_coverage_pass", Json::boolValue(metrics.qualityCoveragePass));
    root.set("p95_round_ms_nearest_rank", Json::numberValue(metrics.p95Ms));
    root.set("timing_p95_pass", Json::boolValue(metrics.timingP95Pass));
    root.set("total_adjudication_ms", Json::numberValue(metrics.totalMs));
    root.set("timing_total_pass", Json::boolValue(metrics.timingTotalPass));
    root.set("peak_rss_kib", Json::numberValue(metrics.peakRssKib));
    root.set("memory_absolute_pass_192mib", Json::boolValue(metrics.memoryAbsolutePass));
    root.set("memory_growth_ratio_10_to_40", Json::numberValue(metrics.memoryGrowthRatio));
    root.set("memory_growth_pass_2x", Json::boolValue(metrics.memoryGrowthPass));
    root.set("all_passed", Json::boolValue(metrics.allPassed));
    Json failures = Json::arrayValue();
    for (const std::string& failure : metrics.failures) {
        failures.push(Json::stringValue(failure));
    }
    root.set("failures", std::move(failures));
    return root;
}

}  // namespace gsb
