#pragma once

#include "data.hpp"

#include <map>
#include <string>
#include <vector>

namespace gsb {

constexpr const char* kVerdictComparable = "comparable";
constexpr const char* kVerdictRetest = "retest_required";
constexpr const char* kVerdictNotComparable = "not_comparable";

constexpr const char* kRelease = "release";
constexpr const char* kReleaseConditional = "conditional_release";
constexpr const char* kPartRetest = "retest";
constexpr const char* kPartHold = "hold";

struct PairVerdict {
    std::string neighborId;
    double ledgerGap = 0.0;
    double observedGapRaw = 0.0;
    double observedGapCorrected = 0.0;
    double uncertainty = 0.0;
    double z = 0.0;
    double roundZ = 0.0;
    bool distinguishable = false;
    bool rawDistinguishable = false;
    bool directionCorrect = true;
    double ledgerDetectionLimit = 0.0;
    bool ledgerResolvable = false;
};

struct FlaggedReading {
    double value = 0.0;
    double robustZ = 0.0;
};

struct PartRoundVerdict {
    std::string roundId;
    std::string batchId;
    std::string operatorId;
    std::string gear;
    int orderIndex = 0;
    int plannedReplicates = 0;
    int presentCount = 0;
    double robustEstimate = 0.0;
    double correctedEstimate = 0.0;
    double robustSigma = 0.0;
    bool hasReading = false;
    bool outlierFlagged = false;
    bool missingFlagged = false;
    std::vector<FlaggedReading> outliers;
    std::vector<PairVerdict> pairs;
    std::string roundRelease = kRelease;
    std::vector<std::string> reasons;
};

struct PartReport {
    std::string partId;
    double calibratedValue = 0.0;
    double ledgerUncertainty = 0.0;
    double coverageFactor = 2.0;
    bool hasLedgerEntry = true;
    std::vector<PartRoundVerdict> rounds;
    double correctedCenter = 0.0;
    double ledgerDeviation = 0.0;
    bool ledgerConsistent = true;
    std::string overallRelease = kRelease;
    bool needsRetest = false;
    std::vector<std::string> retestReasons;
    std::vector<std::string> affectedRounds;
    bool duplicatePart = false;
};

struct OutlierFlag {
    std::string roundId;
    std::string batchId;
    std::string partId;
    std::string operatorId;
    std::string gear;
    double value = 0.0;
    double center = 0.0;
    double robustZ = 0.0;
    std::string action;
};

struct MissingFlag {
    std::string roundId;
    std::string batchId;
    std::string partId;
    std::string operatorId;
    std::string gear;
    int plannedReplicates = 0;
    int presentCount = 0;
    std::string kind;
};

struct RoundReport {
    std::string roundId;
    std::string batchId;
    std::vector<std::string> operators;
    std::vector<std::string> gears;
    double rangeNominal = 0.0;
    int partCount = 0;
    std::vector<std::string> partIds;
    double ledgerValueLow = 0.0;
    double ledgerValueHigh = 0.0;
    std::string verdict = kVerdictComparable;
    bool comparable = true;
    double biasVsLedger = 0.0;
    double pooledSigma = 0.0;
    double conditionOffset = 0.0;
    std::string dominantOperator;
    std::string dominantSource = "none";
    std::vector<std::string> affectedParts;
    std::vector<std::string> affectedGears;
    std::vector<std::string> reasons;
    int outlierCount = 0;
    int missingCellCount = 0;
    int emptyCellCount = 0;
    int usableCellCount = 0;
    double adjudicationMs = 0.0;
};

struct DuplicatePlacement {
    std::string batchId;
    std::vector<std::string> roundIds;
    std::string comparability;
    std::string release;
    double rawCenter = 0.0;
    double correctedCenter = 0.0;
    double ledgerDeviation = 0.0;
    std::vector<std::string> flags;
};

struct DuplicateReport {
    std::string partId;
    std::vector<DuplicatePlacement> placements;
    std::string consistency;
    bool unmarkedInconsistency = false;
    std::string resolution;
};

struct ConditionEffects {
    std::map<std::string, double> operatorBias;
    std::map<std::string, double> gearOffset;
    std::string referenceGear;
    double residualSigma = 0.0;
};

struct Report {
    int schemaVersion = 1;
    std::string kernelVersion;
    std::string unit = "mm";
    std::vector<RoundReport> rounds;
    std::vector<PartReport> parts;
    std::vector<OutlierFlag> outliers;
    std::vector<MissingFlag> missing;
    std::vector<DuplicateReport> duplicates;
    ConditionEffects effects;
    double peakRssKib = 0.0;
    double totalAdjudicationMs = 0.0;
    std::vector<double> roundTimingMs;
    double p95RoundMsNearestRank = 0.0;
    double p95RoundMsLinear = 0.0;
    std::string batchDecision;
    std::vector<std::string> decisionReasons;
    int partsTotal = 0;
    int partsReleasable = 0;
    int partsConditional = 0;
    int partsRetest = 0;
    int partsHold = 0;
    int roundsComparable = 0;
    int roundsRetest = 0;
    int roundsNotComparable = 0;
};

Report adjudicateDataset(const Dataset& dataset);

}  // namespace gsb
