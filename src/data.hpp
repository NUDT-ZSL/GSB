#pragma once

#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace gsb {

constexpr double Z_CRIT = 2.0;
constexpr double ROBUST_Z_OUTLIER = 5.0;
constexpr double BIAS_TOL_MM = 0.040;
constexpr double SIGMA_TOL_MM = 0.055;
constexpr double FAIL_BIAS_MM = 0.300;
constexpr double FAIL_SIGMA_MM = 0.090;
constexpr double RELEASE_BIAS_TOL_MM = 0.060;
constexpr double MIN_USABLE_RATIO = 0.60;

struct Cell {
    std::string roundId;
    std::string batchId;
    std::string partId;
    std::string operatorId;
    std::string gear;
    double rangeNominal = 0.0;
    int orderIndex = 0;
    int plannedReplicates = 0;
    std::vector<double> values;
    std::vector<bool> present;
    int sourceOrdinal = 0;

    int presentCount() const {
        int count = 0;
        for (bool kept : present) {
            if (kept) ++count;
        }
        return count;
    }

    int missingCount() const {
        int planned = plannedReplicates > 0 ? plannedReplicates
                                            : static_cast<int>(values.size());
        return planned - presentCount();
    }

    bool hasAnyReading() const { return presentCount() > 0; }
};

struct Round {
    std::string id;
    std::string batchId;
    std::vector<std::string> operators;
    std::vector<std::string> gears;
    double rangeNominal = 0.0;
    std::vector<std::string> partIds;
    std::vector<Cell> cells;
    int fileIndex = 0;
};

struct LedgerEntry {
    std::string partId;
    double calibratedValue = 0.0;
    double uncertainty = 0.0;
    double coverageFactor = 2.0;

    double standardUncertainty() const {
        double k = coverageFactor > 0.0 ? coverageFactor : 2.0;
        return uncertainty / k;
    }
};

struct Dataset {
    std::string unit = "mm";
    std::string schema;
    std::vector<Round> rounds;
    std::vector<LedgerEntry> ledger;
    std::map<std::string, int> ledgerIndex;

    const LedgerEntry* ledgerOf(const std::string& partId) const {
        auto it = ledgerIndex.find(partId);
        if (it == ledgerIndex.end()) return nullptr;
        return &ledger[it->second];
    }

    void indexLedger() {
        ledgerIndex.clear();
        for (int i = 0; i < static_cast<int>(ledger.size()); ++i) {
            ledgerIndex.emplace(ledger[i].partId, i);
        }
    }

    int totalPlannedSlots() const {
        int total = 0;
        for (const Round& round : rounds) {
            for (const Cell& cell : round.cells) total += cell.plannedReplicates;
        }
        return total;
    }

    int totalPresentReadings() const {
        int total = 0;
        for (const Round& round : rounds) {
            for (const Cell& cell : round.cells) total += cell.presentCount();
        }
        return total;
    }
};

struct GenConfig {
    int partsPerRound = 10;
    int rounds = 10;
    uint64_t seed = 20261210ULL;
    std::string unit = "mm";
};

struct OutlierInjection {
    int roundIndex = 0;
    std::string partId;
    int slot = 0;
    double offset = 0.0;
};

struct MissingInjection {
    int roundIndex = 0;
    std::string partId;
    int removedSlots = 1;
    bool wholePair = false;
};

struct InjectionManifest {
    GenConfig config;
    std::string duplicatePartId = "WP-004";
    std::string batchA = "LOT-A-26Q4";
    std::string batchB = "LOT-B-26Q4";
    std::vector<std::string> panelAParts;
    std::vector<std::string> panelBParts;
    std::vector<OutlierInjection> outliers;
    std::vector<MissingInjection> missing;
    std::map<std::string, double> operatorBias;
    std::map<std::string, double> gearOffset;
    std::map<std::string, double> gearSigma;
    std::vector<std::vector<double>> panelAValues;
    std::vector<std::vector<double>> panelBValues;
};

}  // namespace gsb
