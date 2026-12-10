#include "report.hpp"
#include "loader.hpp"

#include <cmath>
#include <cstdio>
#include <filesystem>
#include <sstream>

namespace gsb {

namespace {

std::string num(double value, int digits = 4) {
    if (!std::isfinite(value)) return "NA";
    char buffer[48];
    std::snprintf(buffer, sizeof(buffer), "%.*f", digits, value);
    return buffer;
}

std::string joinIdsForMarkdown(const std::vector<std::string>& ids) {
    std::string result;
    for (size_t i = 0; i < ids.size(); ++i) {
        if (i) result += ", ";
        result += ids[i];
    }
    return result;
}

Json stringArray(const std::vector<std::string>& values) {
    Json array = Json::arrayValue();
    for (const std::string& value : values) array.push(Json::stringValue(value));
    return array;
}

Json pairToJson(const PairVerdict& pair) {
    Json node = Json::objectValue();
    node.set("neighbor_id", Json::stringValue(pair.neighborId));
    node.set("ledger_gap_mm", Json::numberValue(pair.ledgerGap));
    node.set("observed_gap_raw_mm", Json::numberValue(pair.observedGapRaw));
    node.set("observed_gap_corrected_mm", Json::numberValue(pair.observedGapCorrected));
    node.set("uncertainty_mm", Json::numberValue(pair.uncertainty));
    node.set("z_system_scale", Json::numberValue(pair.z));
    node.set("z_round_scale", Json::numberValue(pair.roundZ));
    node.set("distinguishable", Json::boolValue(pair.distinguishable));
    node.set("raw_round_distinguishable", Json::boolValue(pair.rawDistinguishable));
    node.set("direction_correct", Json::boolValue(pair.directionCorrect));
    node.set("ledger_detection_limit_mm", Json::numberValue(pair.ledgerDetectionLimit));
    node.set("ledger_resolvable", Json::boolValue(pair.ledgerResolvable));
    return node;
}

Json partRoundToJson(const PartRoundVerdict& verdict) {
    Json node = Json::objectValue();
    node.set("round_id", Json::stringValue(verdict.roundId));
    node.set("batch_id", Json::stringValue(verdict.batchId));
    node.set("operator_id", Json::stringValue(verdict.operatorId));
    node.set("range_gear", Json::stringValue(verdict.gear));
    node.set("order_index", Json::numberValue(verdict.orderIndex));
    node.set("planned_replicates", Json::numberValue(verdict.plannedReplicates));
    node.set("present_count", Json::numberValue(verdict.presentCount));
    node.set("robust_estimate_mm", Json::numberValue(verdict.robustEstimate));
    node.set("corrected_estimate_mm", Json::numberValue(verdict.correctedEstimate));
    node.set("robust_sigma_mm", Json::numberValue(verdict.robustSigma));
    node.set("has_reading", Json::boolValue(verdict.hasReading));
    node.set("outlier_flagged", Json::boolValue(verdict.outlierFlagged));
    node.set("missing_flagged", Json::boolValue(verdict.missingFlagged));
    node.set("round_release", Json::stringValue(verdict.roundRelease));
    Json pairs = Json::arrayValue();
    for (const PairVerdict& pair : verdict.pairs) pairs.push(pairToJson(pair));
    node.set("adjacent_pairs", std::move(pairs));
    node.set("reasons", stringArray(verdict.reasons));
    return node;
}

Json partToJson(const PartReport& part) {
    Json node = Json::objectValue();
    node.set("part_id", Json::stringValue(part.partId));
    node.set("calibrated_value_mm", Json::numberValue(part.calibratedValue));
    node.set("calibration_uncertainty_mm", Json::numberValue(part.ledgerUncertainty));
    node.set("coverage_factor", Json::numberValue(part.coverageFactor));
    node.set("has_ledger_entry", Json::boolValue(part.hasLedgerEntry));
    node.set("corrected_center_mm", Json::numberValue(part.correctedCenter));
    node.set("ledger_deviation_mm", Json::numberValue(part.ledgerDeviation));
    node.set("ledger_consistent", Json::boolValue(part.ledgerConsistent));
    node.set("overall_release", Json::stringValue(part.overallRelease));
    node.set("needs_retest", Json::boolValue(part.needsRetest));
    node.set("duplicate_part", Json::boolValue(part.duplicatePart));
    node.set("affected_rounds", stringArray(part.affectedRounds));
    node.set("retest_reasons", stringArray(part.retestReasons));
    Json rounds = Json::arrayValue();
    for (const PartRoundVerdict& verdict : part.rounds) {
        rounds.push(partRoundToJson(verdict));
    }
    node.set("rounds", std::move(rounds));
    return node;
}

Json roundToJson(const RoundReport& round) {
    Json node = Json::objectValue();
    node.set("round_id", Json::stringValue(round.roundId));
    node.set("batch_id", Json::stringValue(round.batchId));
    node.set("operators", stringArray(round.operators));
    node.set("range_gears", stringArray(round.gears));
    node.set("range_nominal_mm", Json::numberValue(round.rangeNominal));
    node.set("part_count", Json::numberValue(round.partCount));
    node.set("part_ids", stringArray(round.partIds));
    Json range = Json::arrayValue();
    range.push(Json::numberValue(round.ledgerValueLow));
    range.push(Json::numberValue(round.ledgerValueHigh));
    node.set("ledger_value_range_mm", std::move(range));
    node.set("verdict", Json::stringValue(round.verdict));
    node.set("comparable", Json::boolValue(round.comparable));
    node.set("bias_vs_ledger_mm", Json::numberValue(round.biasVsLedger));
    node.set("pooled_repeatability_sigma_mm", Json::numberValue(round.pooledSigma));
    node.set("condition_offset_mm", Json::numberValue(round.conditionOffset));
    node.set("dominant_operator", Json::stringValue(round.dominantOperator));
    node.set("dominant_source", Json::stringValue(round.dominantSource));
    node.set("affected_parts", stringArray(round.affectedParts));
    node.set("affected_gears", stringArray(round.affectedGears));
    node.set("outlier_count", Json::numberValue(round.outlierCount));
    node.set("missing_cell_count", Json::numberValue(round.missingCellCount));
    node.set("empty_cell_count", Json::numberValue(round.emptyCellCount));
    node.set("usable_cell_count", Json::numberValue(round.usableCellCount));
    node.set("adjudication_ms", Json::numberValue(round.adjudicationMs));
    node.set("reasons", stringArray(round.reasons));
    return node;
}

Json duplicateToJson(const DuplicateReport& duplicate) {
    Json node = Json::objectValue();
    node.set("part_id", Json::stringValue(duplicate.partId));
    node.set("consistency", Json::stringValue(duplicate.consistency));
    node.set("unmarked_inconsistency", Json::boolValue(duplicate.unmarkedInconsistency));
    node.set("resolution", Json::stringValue(duplicate.resolution));
    Json placements = Json::arrayValue();
    for (const DuplicatePlacement& placement : duplicate.placements) {
        Json item = Json::objectValue();
        item.set("batch_id", Json::stringValue(placement.batchId));
        item.set("round_ids", stringArray(placement.roundIds));
        item.set("comparability", Json::stringValue(placement.comparability));
        item.set("release", Json::stringValue(placement.release));
        item.set("raw_center_mm", Json::numberValue(placement.rawCenter));
        item.set("corrected_center_mm", Json::numberValue(placement.correctedCenter));
        item.set("ledger_deviation_mm", Json::numberValue(placement.ledgerDeviation));
        item.set("flags", stringArray(placement.flags));
        placements.push(std::move(item));
    }
    node.set("placements", std::move(placements));
    return node;
}

Json qualityToJson(const Report& report) {
    Json root = Json::objectValue();
    Json outliers = Json::arrayValue();
    for (const OutlierFlag& flag : report.outliers) {
        Json item = Json::objectValue();
        item.set("round_id", Json::stringValue(flag.roundId));
        item.set("batch_id", Json::stringValue(flag.batchId));
        item.set("part_id", Json::stringValue(flag.partId));
        item.set("operator_id", Json::stringValue(flag.operatorId));
        item.set("range_gear", Json::stringValue(flag.gear));
        item.set("value_mm", Json::numberValue(flag.value));
        item.set("robust_center_mm", Json::numberValue(flag.center));
        item.set("robust_z", Json::numberValue(flag.robustZ));
        item.set("handling", Json::stringValue(flag.action));
        outliers.push(std::move(item));
    }
    root.set("extreme_readings", std::move(outliers));
    Json missing = Json::arrayValue();
    for (const MissingFlag& flag : report.missing) {
        Json item = Json::objectValue();
        item.set("round_id", Json::stringValue(flag.roundId));
        item.set("batch_id", Json::stringValue(flag.batchId));
        item.set("part_id", Json::stringValue(flag.partId));
        item.set("operator_id", Json::stringValue(flag.operatorId));
        item.set("range_gear", Json::stringValue(flag.gear));
        item.set("planned_replicates", Json::numberValue(flag.plannedReplicates));
        item.set("present_count", Json::numberValue(flag.presentCount));
        item.set("kind", Json::stringValue(flag.kind));
        missing.push(std::move(item));
    }
    root.set("missing_pairs", std::move(missing));
    root.set("handling_policy", Json::stringValue(
        "极端读数与缺失配对全部保留留痕并标注受影响工件；裁定使用稳健中位数与系统尺度，"
        "不静默删除记录，不按默认值补测；受影响单元进入针对性重测范围。"));
    return root;
}

}  // namespace

Json buildBatchSummaryJson(const Report& report, const Dataset& dataset) {
    Json root = Json::objectValue();
    root.set("schema", Json::stringValue("gsb-batch-summary/1"));
    root.set("kernel_version", Json::stringValue(report.kernelVersion));
    root.set("unit", Json::stringValue(report.unit));
    root.set("batch_decision", Json::stringValue(report.batchDecision));
    root.set("decision_reasons", stringArray(report.decisionReasons));

    Json counts = Json::objectValue();
    counts.set("rounds_total", Json::numberValue(report.rounds.size()));
    counts.set("rounds_comparable", Json::numberValue(report.roundsComparable));
    counts.set("rounds_retest_required", Json::numberValue(report.roundsRetest));
    counts.set("rounds_not_comparable", Json::numberValue(report.roundsNotComparable));
    counts.set("parts_total", Json::numberValue(report.partsTotal));
    counts.set("parts_release", Json::numberValue(report.partsReleasable));
    counts.set("parts_conditional_release", Json::numberValue(report.partsConditional));
    counts.set("parts_retest", Json::numberValue(report.partsRetest));
    counts.set("parts_hold", Json::numberValue(report.partsHold));
    counts.set("outlier_flags", Json::numberValue(report.outliers.size()));
    counts.set("missing_flags", Json::numberValue(report.missing.size()));
    counts.set("duplicate_parts", Json::numberValue(report.duplicates.size()));
    root.set("counts", std::move(counts));

    Json effects = Json::objectValue();
    Json ops = Json::objectValue();
    for (const auto& [id, value] : report.effects.operatorBias) {
        ops.set(id, Json::numberValue(value));
    }
    effects.set("operator_bias_mm", std::move(ops));
    Json gears = Json::objectValue();
    for (const auto& [id, value] : report.effects.gearOffset) {
        gears.set(id, Json::numberValue(value));
    }
    effects.set("gear_offset_mm", std::move(gears));
    effects.set("reference_gear", Json::stringValue(report.effects.referenceGear));
    effects.set("residual_sigma_mm", Json::numberValue(report.effects.residualSigma));
    root.set("condition_effects", std::move(effects));

    Json performance = Json::objectValue();
    performance.set("total_adjudication_ms", Json::numberValue(report.totalAdjudicationMs));
    performance.set("p95_round_ms_nearest_rank",
                    Json::numberValue(report.p95RoundMsNearestRank));
    performance.set("p95_round_ms_linear", Json::numberValue(report.p95RoundMsLinear));
    performance.set("peak_rss_kib", Json::numberValue(report.peakRssKib));
    Json timings = Json::arrayValue();
    for (double ms : report.roundTimingMs) timings.push(Json::numberValue(ms));
    performance.set("per_round_ms", std::move(timings));
    root.set("performance", std::move(performance));

    root.set("input_planned_slots", Json::numberValue(dataset.totalPlannedSlots()));
    root.set("input_present_readings", Json::numberValue(dataset.totalPresentReadings()));
    return root;
}

std::string renderMarkdownReport(const Report& report, const Dataset& dataset) {
    std::ostringstream out;
    out << "# 量具重复性试验测量系统可比性裁定报告\n\n";
    out << "内核版本 " << report.kernelVersion << "；计量单位 " << report.unit
        << "；输入轮次 " << report.rounds.size() << "；台账工件 " << dataset.ledger.size()
        << " 件。\n\n";
    out << "## 批次总裁定\n\n";
    out << "**" << report.batchDecision << "**\n\n";
    for (const std::string& reason : report.decisionReasons) {
        out << "- " << reason << "\n";
    }
    out << "\n计数：轮次可比 " << report.roundsComparable << "，需重测 "
        << report.roundsRetest << "，不可比 " << report.roundsNotComparable
        << "；工件放行 " << report.partsReleasable << "，附条件放行 "
        << report.partsConditional << "，需重测 " << report.partsRetest << "，暂缓 "
        << report.partsHold << "。极端读数标记 " << report.outliers.size()
        << " 条，缺失配对标记 " << report.missing.size() << " 条，重复编入工件 "
        << report.duplicates.size() << " 件。\n\n";

    out << "## 逐轮可比性与位置归属\n\n";
    out << "| 轮次 | 批次 | 操作者 | 量程档位 | 工件数 | 裁定 | 条件偏移mm | 稳健σmm | 主导来源 | 主导操作者 | 受影响工件 |\n";
    out << "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |\n";
    for (const RoundReport& round : report.rounds) {
        out << "| " << round.roundId << " | " << round.batchId << " | "
            << joinIdsForMarkdown(round.operators) << " | "
            << joinIdsForMarkdown(round.gears) << " | " << round.partCount << " | "
            << round.verdict << " | " << num(round.conditionOffset, 3) << " | "
            << num(round.pooledSigma, 4) << " | " << round.dominantSource << " | "
            << (round.dominantOperator.empty() ? "-" : round.dominantOperator) << " | "
            << joinIdsForMarkdown(round.affectedParts) << " |\n";
    }
    out << "\n逐轮裁定理由与指标见 `round_verdicts.json`；条件留痕见 `condition_trace.jsonl`。\n\n";

    out << "## 条件效应分解（相对独立台账）\n\n";
    out << "操作者偏移（mm）：";
    bool first = true;
    for (const auto& [id, value] : report.effects.operatorBias) {
        if (!first) out << "，";
        out << id << "=" << num(value, 4);
        first = false;
    }
    out << "；量程档位偏移（mm）：";
    first = true;
    for (const auto& [id, value] : report.effects.gearOffset) {
        if (!first) out << "，";
        out << id << "=" << num(value, 4);
        first = false;
    }
    out << "（参考档位 " << report.effects.referenceGear << "）；拟合残差稳健σ="
        << num(report.effects.residualSigma, 4) << " mm。\n\n";

    out << "## 重复编入工件核对\n\n";
    if (report.duplicates.empty()) {
        out << "未发现跨批次重复编入的工件。\n\n";
    } else {
        for (const DuplicateReport& duplicate : report.duplicates) {
            out << "- 工件 " << duplicate.partId << "：一致性 " << duplicate.consistency
                << "；未标记不一致数 " << (duplicate.unmarkedInconsistency ? 1 : 0)
                << "。" << duplicate.resolution << "\n";
            for (const DuplicatePlacement& placement : duplicate.placements) {
                out << "  - 批次 " << placement.batchId << "（轮次 "
                    << joinIdsForMarkdown(placement.roundIds) << "）：可比性 "
                    << placement.comparability << "，放行 " << placement.release
                    << "，原始中心 " << num(placement.rawCenter, 4)
                    << "，校正中心 " << num(placement.correctedCenter, 4)
                    << "，台账偏差 " << num(placement.ledgerDeviation, 4) << " mm。\n";
            }
        }
        out << "\n";
    }

    out << "## 极端读数与缺失配对\n\n";
    out << "极端读数 " << report.outliers.size() << " 条：\n";
    for (const OutlierFlag& flag : report.outliers) {
        out << "- " << flag.roundId << " " << flag.partId << "（" << flag.operatorId
            << " / " << flag.gear << "）读数 " << num(flag.value, 3)
            << "，稳健 z=" << num(flag.robustZ, 2) << "；已标注并稳健处理。\n";
    }
    out << "\n缺失配对 " << report.missing.size() << " 个：\n";
    for (const MissingFlag& flag : report.missing) {
        out << "- " << flag.roundId << " " << flag.partId << "（" << flag.operatorId
            << " / " << flag.gear << "）计划 " << flag.plannedReplicates
            << " 次、实有 " << flag.presentCount << " 次（" << flag.kind << "）。\n";
    }
    out << "\n";

    out << "## 逐工件清单（台账对照与各轮相邻可分辨）\n\n";
    out << "| 工件 | 台账值±U (mm) | 校正中心 | 偏差 | 总体放行 | 需重测 | 各轮官方可分辨相邻结论 |\n";
    out << "| --- | --- | --- | --- | --- | --- | --- |\n";
    for (const PartReport& part : report.parts) {
        std::ostringstream calls;
        for (const PartRoundVerdict& roundVerdict : part.rounds) {
            if (!calls.str().empty()) calls << "；";
            calls << roundVerdict.roundId << "[";
            bool firstPair = true;
            for (const PairVerdict& pair : roundVerdict.pairs) {
                if (!firstPair) calls << ",";
                firstPair = false;
                calls << pair.neighborId << (pair.distinguishable ? "Y" : "N");
            }
            calls << "]";
        }
        out << "| " << part.partId << " | " << num(part.calibratedValue, 3) << "±"
            << num(part.ledgerUncertainty, 3) << " | " << num(part.correctedCenter, 4)
            << " | " << num(part.ledgerDeviation, 4) << " | " << part.overallRelease
            << " | " << (part.needsRetest ? "是" : "否") << " | " << calls.str() << " |\n";
    }
    out << "\n完整逐轮逐对数值与原始单轮检验见 `part_verdicts.json`。\n\n";

    out << "## 接近标称值相邻工件的两层判定\n\n";
    out << "下表只列台账间距不超过 0.10 mm 的接近相邻对。“单轮朴素判定”使用该轮自己的"
           "稳健散度与实际重复次数；“官方裁定”使用全研究估计的系统尺度并与台账检出限核对，"
           "用于控制条件更换边界的结论翻转。两层差异正是需要向工艺与计量说明的波动来源。\n\n";
    out << "| 轮次 | 相邻工件 | 台账间距mm | 单轮z | 单轮朴素 | 系统尺度z | 官方裁定 |\n";
    out << "| --- | --- | --- | --- | --- | --- | --- |\n";
    for (const RoundReport& round : report.rounds) {
        for (const PartReport& part : report.parts) {
            const PartRoundVerdict* roundVerdict = nullptr;
            for (const PartRoundVerdict& candidate : part.rounds) {
                if (candidate.roundId == round.roundId) {
                    roundVerdict = &candidate;
                    break;
                }
            }
            if (roundVerdict == nullptr) continue;
            for (const PairVerdict& pair : roundVerdict->pairs) {
                if (pair.ledgerGap <= 0.0 || pair.ledgerGap > 0.10) continue;
                out << "| " << round.roundId << " | " << part.partId << "↔"
                    << pair.neighborId << " | " << num(pair.ledgerGap, 3) << " | "
                    << num(pair.roundZ, 2) << " | "
                    << (pair.rawDistinguishable ? "可分辨" : "不可分辨") << " | "
                    << num(pair.z, 2) << " | "
                    << (pair.distinguishable ? "可分辨" : "不可分辨") << " |\n";
            }
        }
    }
    out << "\n";

    out << "## 性能\n\n";
    out << "裁定总耗时 " << num(report.totalAdjudicationMs, 2) << " ms；单轮 p95（最近秩）"
        << num(report.p95RoundMsNearestRank, 2) << " ms；进程峰值常驻 "
        << num(report.peakRssKib / 1024.0, 2) << " MiB。\n";
    return out.str();
}

void writeReports(const Report& report, const Dataset& dataset,
                  const std::string& outDirectory) {
    std::filesystem::create_directories(outDirectory);

    Json rounds = Json::arrayValue();
    for (const RoundReport& round : report.rounds) rounds.push(roundToJson(round));
    Json roundRoot = Json::objectValue();
    roundRoot.set("schema", Json::stringValue("gsb-round-verdicts/1"));
    roundRoot.set("rounds", std::move(rounds));
    writeTextFile(outDirectory + "/round_verdicts.json", roundRoot.dump(2));

    Json parts = Json::arrayValue();
    for (const PartReport& part : report.parts) parts.push(partToJson(part));
    Json partRoot = Json::objectValue();
    partRoot.set("schema", Json::stringValue("gsb-part-verdicts/1"));
    partRoot.set("parts", std::move(parts));
    writeTextFile(outDirectory + "/part_verdicts.json", partRoot.dump(2));

    Json duplicates = Json::arrayValue();
    for (const DuplicateReport& duplicate : report.duplicates) {
        duplicates.push(duplicateToJson(duplicate));
    }
    Json duplicateRoot = Json::objectValue();
    duplicateRoot.set("schema", Json::stringValue("gsb-duplicate-parts/1"));
    duplicateRoot.set("duplicates", std::move(duplicates));
    writeTextFile(outDirectory + "/duplicate_parts.json", duplicateRoot.dump(2));

    writeTextFile(outDirectory + "/quality_flags.json", qualityToJson(report).dump(2));
    writeTextFile(outDirectory + "/batch_summary.json",
                  buildBatchSummaryJson(report, dataset).dump(2));

    std::ostringstream trace;
    for (const RoundReport& round : report.rounds) {
        Json record = Json::objectValue();
        record.set("round_id", Json::stringValue(round.roundId));
        record.set("batch_id", Json::stringValue(round.batchId));
        record.set("operators", stringArray(round.operators));
        record.set("range_gears", stringArray(round.gears));
        record.set("range_nominal_mm", Json::numberValue(round.rangeNominal));
        record.set("part_count", Json::numberValue(round.partCount));
        record.set("part_id_range", stringArray(round.partIds));
        record.set("verdict", Json::stringValue(round.verdict));
        record.set("dominant_operator", Json::stringValue(round.dominantOperator));
        record.set("dominant_source", Json::stringValue(round.dominantSource));
        record.set("affected_parts", stringArray(round.affectedParts));
        record.set("affected_gears", stringArray(round.affectedGears));
        trace << record.dumpCompact() << '\n';
    }
    writeTextFile(outDirectory + "/condition_trace.jsonl", trace.str());

    writeTextFile(outDirectory + "/adjudication_report.md",
                  renderMarkdownReport(report, dataset));
}

}  // namespace gsb
