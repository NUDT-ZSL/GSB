#include "generator.hpp"
#include "jsonmini.hpp"
#include "loader.hpp"
#include "stats.hpp"

#include <algorithm>
#include <cmath>
#include <filesystem>
#include <functional>
#include <map>
#include <set>
#include <sstream>
#include <utility>

namespace gsb {

namespace {

struct PanelPart {
    std::string id;
    double value;
    bool duplicate = false;
};

struct Condition {
    const char* batch;
    const char* op;
    const char* gear;
    double opBias;
    double gearOffset;
    double sigma;
};

constexpr double kDupValue = 12.000;
constexpr const char* kDupId = "WP-004";

uint64_t mixSeed(uint64_t seed, int a, int b) {
    uint64_t h = seed ^ static_cast<uint64_t>(a) * 0x9e3779b97f4a7c15ULL;
    h ^= static_cast<uint64_t>(b) * 0xbf58476d1ce4e5b9ULL;
    return h;
}

int plannedReplicatesFor(uint64_t seed, int roundIndex, const std::string& partId,
                         const std::set<std::string>& forceThree) {
    if (forceThree.count(partId)) return 3;
    uint64_t h = mixSeed(seed, roundIndex + 1, static_cast<int>(partId.size()));
    for (char ch : partId) h = h * 131 + static_cast<unsigned char>(ch);
    return (h % 100) < 68 ? 3 : 2;
}

std::vector<PanelPart> explicitPanelA() {
    return {
        {"WA-01", 10.000, false},
        {"WA-02", 10.620, false},
        {"WA-03", 11.950, false},
        {kDupId, kDupValue, true},
        {"WA-04", 12.060, false},
        {"WA-05", 12.260, false},
        {"WA-06", 12.860, false},
        {"WA-07", 12.915, false},
        {"WA-08", 13.515, false},
        {"WA-09", 14.165, false},
    };
}

std::vector<PanelPart> explicitPanelB() {
    return {
        {"WB-01", 11.300, false},
        {"WB-02", 11.945, false},
        {kDupId, kDupValue, true},
        {"WB-03", 12.065, false},
        {"WB-04", 12.285, false},
        {"WB-05", 12.855, false},
        {"WB-06", 13.065, false},
        {"WB-07", 13.095, false},
        {"WB-08", 13.695, false},
        {"WB-09", 14.355, false},
    };
}

std::vector<PanelPart> scaledPanel(int count, uint64_t seed, bool panelA) {
    DeterministicRng rng(seed + (panelA ? 0xA17A : 0xB17B));
    std::vector<double> gaps;
    gaps.reserve(count - 1);
    int dupRank = 3;
    std::vector<int> nearSlots = {dupRank - 1, dupRank};
    for (int i = 0; i < count - 1; ++i) {
        bool forcedNear = false;
        for (int slot : nearSlots) {
            if (i == slot) forcedNear = true;
        }
        if (i == dupRank + 5 || i == dupRank + 12 || i == count - 6) forcedNear = true;
        if (forcedNear) {
            gaps.push_back(0.035 + rng.nextUniform() * 0.030);
        } else {
            gaps.push_back(0.45 + rng.nextUniform() * 0.60);
        }
    }
    std::vector<double> raw(count, 0.0);
    for (int i = 1; i < count; ++i) raw[i] = raw[i - 1] + gaps[i - 1];
    double shift = kDupValue - raw[dupRank];
    std::vector<PanelPart> panel;
    int panelCounter = 1;
    for (int i = 0; i < count; ++i) {
        PanelPart part;
        part.value = raw[i] + shift;
        if (i == dupRank) {
            part.id = kDupId;
            part.duplicate = true;
        } else {
            char buffer[16];
            std::snprintf(buffer, sizeof(buffer), "%s-%02d", panelA ? "WA" : "WB",
                          panelCounter++);
            part.id = buffer;
        }
        panel.push_back(part);
    }
    return panel;
}

std::vector<Condition> conditions() {
    return {
        {"LOT-A-26Q4", "OP-A", "G25", 0.012, 0.000, 0.035},
        {"LOT-A-26Q4", "OP-A", "G25", 0.012, 0.000, 0.035},
        {"LOT-A-26Q4", "OP-A", "G25", 0.012, 0.000, 0.035},
        {"LOT-A-26Q4", "OP-A", "G25", 0.012, 0.000, 0.035},
        {"LOT-A-26Q4", "OP-B", "G25", -0.070, 0.000, 0.035},
        {"LOT-B-26Q4", "OP-B", "G25", -0.070, 0.000, 0.035},
        {"LOT-B-26Q4", "OP-C", "G25", 0.055, 0.000, 0.035},
        {"LOT-B-26Q4", "OP-C", "G100", 0.055, 0.150, 0.075},
        {"LOT-B-26Q4", "OP-C", "G100", 0.055, 0.150, 0.075},
        {"LOT-B-26Q4", "OP-C", "G100", 0.055, 0.150, 0.075},
    };
}

std::vector<OutlierInjection> outlierPlan() {
    return {
        {0, "WA-08", 2, -0.65},
        {1, "WA-06", 1, 0.85},
        {3, "WA-02", 0, -0.70},
        {4, "WA-03", 1, 0.80},
        {6, "WB-05", 2, 0.95},
        {8, kDupId, 1, 0.80},
        {9, "WB-02", 0, 0.75},
    };
}

std::vector<MissingInjection> missingPlan() {
    return {
        {0, "WA-01", 1, false},
        {2, kDupId, 1, false},
        {8, "WB-07", 2, true},
        {9, "WB-06", 1, false},
        {7, "WB-01", 1, false},
        {9, "WB-09", 2, true},
    };
}

}  // namespace

Dataset generateDataset(const GenConfig& config, InjectionManifest* manifestOut) {
    Dataset dataset;
    dataset.unit = config.unit;
    dataset.schema = "gsb-gauge-trials/1";

    InjectionManifest manifest;
    manifest.config = config;
    manifest.duplicatePartId = kDupId;

    std::vector<PanelPart> panelA;
    std::vector<PanelPart> panelB;
    if (config.partsPerRound == 10) {
        panelA = explicitPanelA();
        panelB = explicitPanelB();
    } else {
        panelA = scaledPanel(config.partsPerRound, config.seed, true);
        panelB = scaledPanel(config.partsPerRound, config.seed, false);
    }

    manifest.panelAParts.reserve(panelA.size());
    manifest.panelBParts.reserve(panelB.size());
    for (const PanelPart& part : panelA) manifest.panelAParts.push_back(part.id);
    for (const PanelPart& part : panelB) manifest.panelBParts.push_back(part.id);
    manifest.panelAValues.push_back({});
    manifest.panelBValues.push_back({});
    for (const PanelPart& part : panelA) manifest.panelAValues[0].push_back(part.value);
    for (const PanelPart& part : panelB) manifest.panelBValues[0].push_back(part.value);

    for (const Condition& condition : conditions()) {
        manifest.operatorBias[condition.op] = condition.opBias;
        manifest.gearOffset[condition.gear] = condition.gearOffset;
        manifest.gearSigma[condition.gear] = condition.sigma;
    }
    manifest.outliers = outlierPlan();
    manifest.missing = missingPlan();

    std::set<std::string> forceThree;
    for (const OutlierInjection& outlier : manifest.outliers) forceThree.insert(outlier.partId);

    DeterministicRng rng(config.seed);
    std::vector<Condition> conds = conditions();

    for (int roundIndex = 0; roundIndex < config.rounds; ++roundIndex) {
        const Condition& condition = conds[roundIndex % conds.size()];
        const std::vector<PanelPart>& panel =
            (roundIndex < 5) ? panelA : panelB;

        Round round;
        round.fileIndex = roundIndex;
        char roundBuffer[16];
        std::snprintf(roundBuffer, sizeof(roundBuffer), "R%02d", roundIndex + 1);
        round.id = roundBuffer;
        round.batchId = condition.batch;
        round.operators.push_back(condition.op);
        round.gears.push_back(condition.gear);
        round.rangeNominal = (std::string(condition.gear) == "G100") ? 100.0 : 25.0;
        round.partIds.clear();

        for (size_t partIndex = 0; partIndex < panel.size(); ++partIndex) {
            const PanelPart& part = panel[partIndex];
            round.partIds.push_back(part.id);

            int planned = plannedReplicatesFor(config.seed, roundIndex, part.id, forceThree);

            std::vector<int> missingSlots;
            for (const MissingInjection& missing : manifest.missing) {
                if (missing.roundIndex == roundIndex && missing.partId == part.id) {
                    if (missing.wholePair) {
                        planned = 2;
                        for (int slot = 0; slot < planned; ++slot) missingSlots.push_back(slot);
                    } else {
                        missingSlots.push_back(planned - 1);
                    }
                }
            }

            std::vector<int> outlierSlots;
            for (const OutlierInjection& outlier : manifest.outliers) {
                if (outlier.roundIndex == roundIndex && outlier.partId == part.id) {
                    outlierSlots.push_back(outlier.slot);
                }
            }

            Cell cell;
            cell.roundId = round.id;
            cell.batchId = round.batchId;
            cell.partId = part.id;
            cell.operatorId = condition.op;
            cell.gear = condition.gear;
            cell.rangeNominal = round.rangeNominal;
            cell.orderIndex = static_cast<int>(partIndex) + 1;
            cell.plannedReplicates = planned;
            cell.sourceOrdinal = static_cast<int>(round.cells.size());

            double base = part.value + condition.opBias + condition.gearOffset;
            for (int slot = 0; slot < planned; ++slot) {
                double reading = base + rng.nextNormal() * condition.sigma;
                for (const OutlierInjection& outlier : manifest.outliers) {
                    if (outlier.roundIndex == roundIndex &&
                        outlier.partId == part.id && outlier.slot == slot) {
                        reading += outlier.offset;
                    }
                }
                bool isMissing = std::find(missingSlots.begin(), missingSlots.end(), slot) !=
                                 missingSlots.end();
                cell.values.push_back(reading);
                cell.present.push_back(!isMissing);
            }
            round.cells.push_back(std::move(cell));
        }
        dataset.rounds.push_back(std::move(round));
    }

    std::map<std::string, double> ledgerValues;
    auto addLedger = [&](const PanelPart& part) {
        if (ledgerValues.emplace(part.id, part.value).second) {
            LedgerEntry entry;
            entry.partId = part.id;
            entry.calibratedValue = part.value;
            int index = static_cast<int>(dataset.ledger.size());
            entry.uncertainty = 0.010 + 0.002 * (index % 3);
            entry.coverageFactor = 2.0;
            dataset.ledger.push_back(entry);
        }
    };
    for (const PanelPart& part : panelA) addLedger(part);
    for (const PanelPart& part : panelB) addLedger(part);
    dataset.indexLedger();

    if (manifestOut != nullptr) *manifestOut = manifest;
    return dataset;
}

Json manifestToJson(const InjectionManifest& manifest) {
    Json root = Json::objectValue();
    root.set("schema", Json::stringValue("gsb-generation-manifest/1"));
    root.set("seed", Json::numberValue(static_cast<double>(manifest.config.seed)));
    root.set("parts_per_round", Json::numberValue(manifest.config.partsPerRound));
    root.set("rounds", Json::numberValue(manifest.config.rounds));
    root.set("duplicate_part_id", Json::stringValue(manifest.duplicatePartId));
    root.set("batch_a", Json::stringValue(manifest.batchA));
    root.set("batch_b", Json::stringValue(manifest.batchB));

    Json ops = Json::objectValue();
    for (const auto& [id, bias] : manifest.operatorBias) {
        ops.set(id, Json::numberValue(bias));
    }
    root.set("operator_bias_mm", ops);
    Json gears = Json::objectValue();
    for (const auto& [id, offset] : manifest.gearOffset) {
        Json gear = Json::objectValue();
        gear.set("offset_mm", Json::numberValue(offset));
        gear.set("repeatability_sigma_mm",
                 Json::numberValue(manifest.gearSigma.at(id)));
        gears.set(id, gear);
    }
    root.set("range_gear_effects", gears);

    Json outliers = Json::arrayValue();
    for (const OutlierInjection& outlier : manifest.outliers) {
        Json item = Json::objectValue();
        char roundBuffer[16];
        std::snprintf(roundBuffer, sizeof(roundBuffer), "R%02d", outlier.roundIndex + 1);
        item.set("round_id", Json::stringValue(roundBuffer));
        item.set("round_index", Json::numberValue(outlier.roundIndex));
        item.set("part_id", Json::stringValue(outlier.partId));
        item.set("slot", Json::numberValue(outlier.slot));
        item.set("offset_mm", Json::numberValue(outlier.offset));
        outliers.push(std::move(item));
    }
    root.set("outlier_injections", outliers);

    Json missing = Json::arrayValue();
    for (const MissingInjection& injection : manifest.missing) {
        Json item = Json::objectValue();
        char roundBuffer[16];
        std::snprintf(roundBuffer, sizeof(roundBuffer), "R%02d", injection.roundIndex + 1);
        item.set("round_id", Json::stringValue(roundBuffer));
        item.set("part_id", Json::stringValue(injection.partId));
        item.set("removed_slots", Json::numberValue(injection.removedSlots));
        item.set("whole_pair", Json::boolValue(injection.wholePair));
        missing.push(std::move(item));
    }
    root.set("missing_injections", missing);
    return root;
}

void writeGeneratedFiles(const Dataset& dataset, const InjectionManifest& manifest,
                        const std::string& directory) {
    std::filesystem::create_directories(directory);

    Json trials = Json::objectValue();
    trials.set("schema", Json::stringValue(dataset.schema));
    trials.set("unit", Json::stringValue(dataset.unit));
    Json roundsJson = Json::arrayValue();
    for (const Round& round : dataset.rounds) {
        Json roundJson = Json::objectValue();
        roundJson.set("round_id", Json::stringValue(round.id));
        roundJson.set("batch_id", Json::stringValue(round.batchId));
        Json operators = Json::arrayValue();
        for (const std::string& op : round.operators) operators.push(Json::stringValue(op));
        roundJson.set("operators", std::move(operators));
        Json gears = Json::arrayValue();
        for (const std::string& gear : round.gears) gears.push(Json::stringValue(gear));
        roundJson.set("range_gears", std::move(gears));
        roundJson.set("range_nominal_mm", Json::numberValue(round.rangeNominal));
        Json partIds = Json::arrayValue();
        for (const std::string& partId : round.partIds) {
            partIds.push(Json::stringValue(partId));
        }
        roundJson.set("part_ids", std::move(partIds));
        Json cells = Json::arrayValue();
        for (const Cell& cell : round.cells) {
            Json cellJson = Json::objectValue();
            cellJson.set("part_id", Json::stringValue(cell.partId));
            cellJson.set("operator", Json::stringValue(cell.operatorId));
            cellJson.set("range_gear", Json::stringValue(cell.gear));
            cellJson.set("range_nominal_mm", Json::numberValue(cell.rangeNominal));
            cellJson.set("order_index", Json::numberValue(cell.orderIndex));
            cellJson.set("planned_replicates", Json::numberValue(cell.plannedReplicates));
            Json values = Json::arrayValue();
            for (size_t i = 0; i < cell.present.size(); ++i) {
                if (cell.present[i]) values.push(Json::numberValue(cell.values[i]));
                else values.push(Json::nullValue());
            }
            cellJson.set("values", std::move(values));
            cells.push(std::move(cellJson));
        }
        roundJson.set("cells", std::move(cells));
        roundsJson.push(std::move(roundJson));
    }
    trials.set("rounds", std::move(roundsJson));
    writeTextFile(directory + "/trials.json", trials.dump(2));

    Json ledger = Json::objectValue();
    ledger.set("schema", Json::stringValue("gsb-truth-ledger/1"));
    ledger.set("unit", Json::stringValue(dataset.unit));
    Json entries = Json::arrayValue();
    for (const LedgerEntry& entry : dataset.ledger) {
        Json item = Json::objectValue();
        item.set("part_id", Json::stringValue(entry.partId));
        item.set("calibrated_value", Json::numberValue(entry.calibratedValue));
        item.set("calibration_uncertainty", Json::numberValue(entry.uncertainty));
        item.set("coverage_factor", Json::numberValue(entry.coverageFactor));
        entries.push(std::move(item));
    }
    ledger.set("ledger", std::move(entries));
    writeTextFile(directory + "/truth_ledger.json", ledger.dump(2));

    writeTextFile(directory + "/ground_truth.json", manifestToJson(manifest).dump(2));
}

}  // namespace gsb
