#pragma once

#include "adjudicator.hpp"
#include "generator.hpp"
#include "jsonmini.hpp"

#include <string>
#include <vector>

namespace gsb {

struct ReferenceRound {
    std::string roundId;
    double offset = 0.0;
    double sigma = 0.0;
    int usableParts = 0;
    int totalParts = 0;
    bool comparable = false;
};

std::vector<ReferenceRound> evaluateLedgerReference(const Dataset& dataset);

struct BoundaryInfo {
    std::string beforeRound;
    std::string afterRound;
    std::string trigger;
    int sharedParts = 0;
    int flippedParts = 0;
    std::vector<std::string> flippedPartIds;
    int flippedPairs = 0;
    std::vector<std::string> flippedPairDescriptions;
};

std::vector<BoundaryInfo> analyzeBoundaryFlips(const Dataset& dataset,
                                               const Report& report);

struct CoverageResult {
    int outlierInjections = 0;
    int outlierCovered = 0;
    int missingInjections = 0;
    int missingCovered = 0;
    bool allRoundsHaveVerdict = true;
};

CoverageResult checkInjectionCoverage(const Dataset& dataset, const Report& report,
                                     const InjectionManifest& manifest);

struct AcceptanceMetrics {
    std::string scaleLabel;
    int rounds = 0;
    int agreementMatches = 0;
    double agreementRate = 0.0;
    bool roundAgreementPass = false;
    int intactRounds = 0;
    int intactFalseFails = 0;
    bool intactFalseFailPass = false;
    std::vector<BoundaryInfo> boundaries;
    double maxFlipRatio = 0.0;
    bool flipPass = false;
    int ledgerSupportedParts = 0;
    int kernelReleasableParts = 0;
    bool releaseFloorPass = false;
    int largeGapPairsTotal = 0;
    int largeGapCallsDistinguishable = 0;
    double largeGapCallRate = 0.0;
    bool noBlanketPass = false;
    int duplicateParts = 0;
    int duplicateUnmarked = 0;
    bool duplicatePass = false;
    CoverageResult coverage;
    bool qualityCoveragePass = false;
    double p95Ms = 0.0;
    bool timingP95Pass = false;
    double totalMs = 0.0;
    bool timingTotalPass = false;
    double peakRssKib = 0.0;
    bool memoryAbsolutePass = false;
    double memoryGrowthRatio = 0.0;
    bool memoryGrowthPass = false;
    bool allPassed = false;
    std::vector<std::string> failures;
};

AcceptanceMetrics computeAcceptanceMetrics(const Dataset& dataset, const Report& report,
                                           const std::string& scaleLabel);

Json acceptanceMetricsToJson(const AcceptanceMetrics& metrics);

}  // namespace gsb
