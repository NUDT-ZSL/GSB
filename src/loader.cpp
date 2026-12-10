#include "loader.hpp"
#include "jsonmini.hpp"

#include <algorithm>
#include <cstdio>
#include <fstream>
#include <map>
#include <tuple>
#include <stdexcept>
#include <sstream>

namespace gsb {

std::string readTextFile(const std::string& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input.is_open()) {
        throw std::runtime_error("cannot open input file: " + path);
    }
    std::ostringstream buffer;
    buffer << input.rdbuf();
    return buffer.str();
}

void writeTextFile(const std::string& path, const std::string& content) {
    std::ofstream output(path, std::ios::binary | std::ios::trunc);
    if (!output.is_open()) {
        throw std::runtime_error("cannot write output file: " + path);
    }
    output.write(content.data(), static_cast<std::streamsize>(content.size()));
    if (!output.good()) throw std::runtime_error("write failed: " + path);
}

namespace {

std::string scalarId(const Json& value) {
    if (value.isString()) return value.text;
    if (value.isBool()) return value.boolean ? "true" : "false";
    if (value.isNumber()) {
        char buffer[32];
        std::snprintf(buffer, sizeof(buffer), "%.10g", value.number);
        return buffer;
    }
    if (value.isNull()) return "";
    throw std::runtime_error("expected scalar identifier, got composite JSON");
}

std::string firstString(const Json& node, std::initializer_list<const char*> keys,
                        const std::string& fallback = "") {
    for (const char* key : keys) {
        const Json* found = node.find(key);
        if (found != nullptr) {
            if (found->isString()) return found->text;
            if (found->isNumber() || found->isBool()) return scalarId(*found);
            if (found->isArray() && !found->items.empty()) return scalarId(found->items.front());
        }
    }
    return fallback;
}

double firstNumber(const Json& node, std::initializer_list<const char*> keys,
                   double fallback = 0.0) {
    for (const char* key : keys) {
        const Json* found = node.find(key);
        if (found != nullptr && found->isNumber()) return found->number;
    }
    return fallback;
}

std::vector<std::string> stringList(const Json& node,
                                    std::initializer_list<const char*> keys) {
    std::vector<std::string> result;
    for (const char* key : keys) {
        const Json* found = node.find(key);
        if (found == nullptr) continue;
        if (found->isArray()) {
            for (const Json& item : found->items) {
                std::string id = scalarId(item);
                if (!id.empty()) result.push_back(id);
            }
            return result;
        }
        if (found->isString() || found->isNumber() || found->isBool()) {
            std::string id = scalarId(*found);
            if (!id.empty()) result.push_back(id);
            return result;
        }
    }
    return result;
}

void appendSlotValues(Cell& cell, const Json& valuesNode) {
    if (valuesNode.isArray()) {
        for (const Json& slot : valuesNode.items) {
            if (slot.isNull()) {
                cell.values.push_back(0.0);
                cell.present.push_back(false);
            } else if (slot.isNumber()) {
                cell.values.push_back(slot.number);
                cell.present.push_back(true);
            } else if (slot.isObject()) {
                const Json* measurement = slot.find("value");
                if (measurement == nullptr) measurement = slot.find("measurement");
                if (measurement != nullptr && measurement->isNumber()) {
                    cell.values.push_back(measurement->number);
                    cell.present.push_back(true);
                } else {
                    cell.values.push_back(0.0);
                    cell.present.push_back(false);
                }
            } else {
                cell.values.push_back(0.0);
                cell.present.push_back(false);
            }
        }
    } else if (valuesNode.isNumber()) {
        cell.values.push_back(valuesNode.number);
        cell.present.push_back(true);
    } else if (valuesNode.isString()) {
        try {
            double parsed = std::stod(valuesNode.text);
            cell.values.push_back(parsed);
            cell.present.push_back(true);
        } catch (...) {
            // Non-numeric textual slots are recorded as missing rather than invented.
            cell.values.push_back(0.0);
            cell.present.push_back(false);
        }
    }
}

Cell parseCell(const Json& node, const Round& round, int ordinal) {
    Cell cell;
    cell.sourceOrdinal = ordinal;
    cell.roundId = round.id;
    cell.batchId = firstString(node, {"batch_id", "batchId", "batch", "lot_id",
                                      "lot", "批次", "批次标识"}, round.batchId);
    cell.partId = firstString(node, {"part_id", "partId", "part", "workpiece_id",
                                     "workpiece", "工件编号", "工件号", "工件"}, "");
    if (cell.partId.empty()) {
        throw std::runtime_error("cell without part id in round " + round.id);
    }
    cell.operatorId = firstString(node, {"operator_id", "operatorId", "operator",
                                         "operator_name", "操作者编号", "操作者号",
                                         "操作者", "操作员"},
                                  round.operators.empty() ? "" : round.operators.front());
    cell.gear = firstString(node, {"range_gear", "rangeGear", "gear", "range",
                                   "nominal_range", "range_label", "量程档位",
                                   "量程档", "量程"},
                            round.gears.empty() ? "" : round.gears.front());
    cell.rangeNominal = firstNumber(node, {"range_nominal_mm", "range_nominal",
                                           "nominal_range_mm", "range_value",
                                           "标称量程值", "标称量程"},
                                    round.rangeNominal);
    cell.orderIndex = static_cast<int>(firstNumber(node, {"order_index", "orderIndex",
                                                         "order", "sequence_index",
                                                         "sequence", "measurement_order",
                                                         "测量顺序序号", "顺序序号"}, 0.0));
    cell.plannedReplicates = static_cast<int>(firstNumber(
        node, {"planned_replicates", "plannedReplicates", "replicates_planned",
               "n_replicates", "replicate_count", "重复次数"}, 0.0));

    const Json* valuesNode = node.find("values");
    if (valuesNode == nullptr) valuesNode = node.find("measurements");
    if (valuesNode == nullptr) valuesNode = node.find("replicates");
    if (valuesNode == nullptr) valuesNode = node.find("readings");
    if (valuesNode == nullptr) valuesNode = node.find("测量值");
    if (valuesNode == nullptr) valuesNode = node.find("重复测量值");
    if (valuesNode != nullptr) {
        appendSlotValues(cell, *valuesNode);
    } else {
        const Json* scalar = node.find("value");
        if (scalar == nullptr) scalar = node.find("measurement");
        if (scalar == nullptr) scalar = node.find("reading");
        if (scalar == nullptr) scalar = node.find("测量值");
        if (scalar != nullptr) appendSlotValues(cell, *scalar);
    }
    if (cell.plannedReplicates <= 0) {
        cell.plannedReplicates = static_cast<int>(cell.present.size());
    }
    return cell;
}

Round parseRound(const Json& node, int fileIndex) {
    Round round;
    round.fileIndex = fileIndex;
    round.id = firstString(node, {"round_id", "roundId", "round", "round_no",
                                  "trial_id", "轮次标识", "轮次号", "轮次", "id"},
                           "R" + std::to_string(fileIndex + 1));
    round.batchId = firstString(node, {"batch_id", "batchId", "batch", "lot_id",
                                       "lot", "批次", "批次标识"}, "");
    round.operators = stringList(node, {"operators", "operator_combo",
                                        "operator_ids", "操作者组合", "操作者编号组合"});
    if (round.operators.empty()) {
        std::string single = firstString(node, {"operator_id", "operatorId", "operator",
                                                "operator_name", "操作者编号",
                                                "操作者", "操作员"}, "");
        if (!single.empty()) round.operators.push_back(single);
    }
    round.gears = stringList(node, {"range_gears", "gears", "gear_combo",
                                    "量程档位组合", "量程组合"});
    if (round.gears.empty()) {
        std::string single = firstString(node, {"range_gear", "rangeGear", "gear",
                                                "range", "nominal_range",
                                                "range_label", "量程档位", "量程档",
                                                "量程"}, "");
        if (!single.empty()) round.gears.push_back(single);
    }
    round.rangeNominal = firstNumber(node, {"range_nominal_mm", "range_nominal",
                                            "nominal_range_mm", "range_value",
                                            "标称量程值", "标称量程"}, 0.0);
    round.partIds = stringList(node, {"part_ids", "partIds", "parts", "workpiece_ids",
                                     "workpieces", "工件编号", "工件号", "工件清单",
                                     "工件"});

    const Json* cellsNode = node.find("cells");
    if (cellsNode == nullptr) cellsNode = node.find("observations");
    if (cellsNode == nullptr) cellsNode = node.find("measurements_cells");
    if (cellsNode != nullptr && cellsNode->isArray()) {
        int ordinal = 0;
        for (const Json& cellNode : cellsNode->items) {
            if (!cellNode.isObject()) continue;
            round.cells.push_back(parseCell(cellNode, round, ordinal++));
        }
    }
    return round;
}

void appendFlatRecords(Dataset& dataset, const Json& root) {
    const Json* records = root.find("records");
    if (records == nullptr) records = root.find("measurements");
    if (records == nullptr) records = root.find("试验记录");
    if (records == nullptr || !records->isArray()) return;

    std::map<std::string, size_t> roundIndexById;
    for (size_t i = 0; i < dataset.rounds.size(); ++i) {
        roundIndexById[dataset.rounds[i].id] = i;
    }

    struct CellKey {
        std::string round;
        std::string part;
        std::string op;
        std::string gear;
        bool operator<(const CellKey& other) const {
            return std::tie(round, part, op, gear) <
                   std::tie(other.round, other.part, other.op, other.gear);
        }
    };
    std::map<CellKey, size_t> cellIndex;
    for (size_t ri = 0; ri < dataset.rounds.size(); ++ri) {
        for (size_t ci = 0; ci < dataset.rounds[ri].cells.size(); ++ci) {
            const Cell& cell = dataset.rounds[ri].cells[ci];
            CellKey key{cell.roundId, cell.partId, cell.operatorId, cell.gear};
            cellIndex[key] = ci;
        }
    }

    for (const Json& record : records->items) {
        if (!record.isObject()) continue;
        std::string roundId = firstString(record, {"round_id", "roundId", "round",
                                                   "轮次标识", "轮次"}, "");
        if (roundId.empty()) continue;
        size_t ri;
        auto roundIt = roundIndexById.find(roundId);
        if (roundIt == roundIndexById.end()) {
            Round round = parseRound(record, static_cast<int>(dataset.rounds.size()));
            round.id = roundId;
            dataset.rounds.push_back(std::move(round));
            ri = dataset.rounds.size() - 1;
            roundIndexById[roundId] = ri;
        } else {
            ri = roundIt->second;
        }
        Round& round = dataset.rounds[ri];
        Cell cell = parseCell(record, round, static_cast<int>(round.cells.size()));
        CellKey key{cell.roundId, cell.partId, cell.operatorId, cell.gear};
        auto cellIt = cellIndex.find(key);
        if (cellIt == cellIndex.end()) {
            round.cells.push_back(std::move(cell));
            cellIndex[key] = round.cells.size() - 1;
        } else {
            Cell& existing = round.cells[cellIt->second];
            for (size_t i = 0; i < cell.present.size(); ++i) {
                existing.values.push_back(cell.values[i]);
                existing.present.push_back(cell.present[i]);
            }
            existing.plannedReplicates += cell.plannedReplicates;
        }
        if (!cell.partId.empty() &&
            std::find(round.partIds.begin(), round.partIds.end(), cell.partId) ==
                round.partIds.end()) {
            round.partIds.push_back(cell.partId);
        }
    }
}

void parseLedgerArray(Dataset& dataset, const Json& ledgerNode) {
    const Json* entries = &ledgerNode;
    if (ledgerNode.isObject()) {
        entries = ledgerNode.find("ledger");
        if (entries == nullptr) entries = ledgerNode.find("entries");
        if (entries == nullptr) entries = ledgerNode.find("items");
        if (entries == nullptr) entries = ledgerNode.find("台账");
        if (entries == nullptr) entries = ledgerNode.find("工件真值台账");
    }
    if (entries == nullptr || !entries->isArray()) {
        throw std::runtime_error("truth ledger array not found");
    }
    for (const Json& item : entries->items) {
        if (!item.isObject()) continue;
        LedgerEntry entry;
        entry.partId = firstString(item, {"part_id", "partId", "part", "workpiece_id",
                                          "workpiece", "工件编号", "工件号", "工件"}, "");
        if (entry.partId.empty()) {
            throw std::runtime_error("ledger entry without part id");
        }
        entry.calibratedValue = firstNumber(item, {"calibrated_value",
                                                   "calibration_value",
                                                   "calibrated", "true_value",
                                                   "reference_value", "nominal_value",
                                                   "标定值", "校准值", "真值"}, 0.0);
        entry.uncertainty = firstNumber(item, {"uncertainty",
                                               "calibration_uncertainty",
                                               "uncertainty_expanded",
                                               "expanded_uncertainty",
                                               "U", "标定不确定度", "校准不确定度",
                                               "不确定度"}, 0.0);
        entry.coverageFactor = firstNumber(item, {"coverage_factor", "k", "factor",
                                                  "包含因子", "扩展因子"}, 2.0);
        dataset.ledger.push_back(entry);
    }
    dataset.indexLedger();
}

Json parseJsonFileOrThrow(const std::string& path) {
    std::string text = readTextFile(path);
    try {
        return Json::parse(text);
    } catch (const std::exception& error) {
        throw std::runtime_error(std::string("failed to parse JSON file ") + path +
                                 ": " + error.what());
    }
}

}  // namespace

Dataset loadDataset(const std::string& trialsPath, const std::string& ledgerPath) {
    Dataset dataset;
    Json trialsRoot = parseJsonFileOrThrow(trialsPath);

    const Json* roundsNode = trialsRoot.find("rounds");
    if (roundsNode == nullptr) roundsNode = trialsRoot.find("trials");
    if (roundsNode == nullptr) roundsNode = trialsRoot.find("round_list");
    if (roundsNode == nullptr) roundsNode = trialsRoot.find("轮次");
    if (roundsNode == nullptr && trialsRoot.isArray()) roundsNode = &trialsRoot;
    if (roundsNode != nullptr && roundsNode->isArray()) {
        for (size_t i = 0; i < roundsNode->items.size(); ++i) {
            const Json& roundNode = roundsNode->items[i];
            if (roundNode.isObject()) dataset.rounds.push_back(parseRound(roundNode,
                                                                          static_cast<int>(i)));
        }
    }
    appendFlatRecords(dataset, trialsRoot);

    const Json* unitNode = trialsRoot.find("unit");
    if (unitNode != nullptr && unitNode->isString()) dataset.unit = unitNode->text;
    const Json* schemaNode = trialsRoot.find("schema");
    if (schemaNode != nullptr && schemaNode->isString()) dataset.schema = schemaNode->text;

    if (!ledgerPath.empty()) {
        Json ledgerRoot = parseJsonFileOrThrow(ledgerPath);
        parseLedgerArray(dataset, ledgerRoot);
    } else {
        const Json* embedded = trialsRoot.find("truth_ledger");
        if (embedded == nullptr) embedded = trialsRoot.find("ledger");
        if (embedded == nullptr) embedded = trialsRoot.find("工件真值台账");
        if (embedded != nullptr) parseLedgerArray(dataset, *embedded);
    }

    if (dataset.rounds.empty()) {
        throw std::runtime_error("no rounds found in " + trialsPath);
    }
    if (dataset.ledger.empty()) {
        throw std::runtime_error("no ledger entries found for " + trialsPath);
    }
    std::map<std::string, int> roundIds;
    for (const Round& round : dataset.rounds) {
        if (roundIds.count(round.id)) {
            throw std::runtime_error("duplicate round id: " + round.id);
        }
        roundIds[round.id] = 1;
    }
    return dataset;
}

Dataset loadDatasetFromDirectory(const std::string& directory) {
    std::string trials = directory + "/trials.json";
    std::string ledger = directory + "/truth_ledger.json";
    std::ifstream probe(trials);
    if (!probe.is_open()) {
        trials = directory + "/measurements.json";
        ledger = directory + "/ledger.json";
    }
    return loadDataset(trials, ledger);
}

}  // namespace gsb
