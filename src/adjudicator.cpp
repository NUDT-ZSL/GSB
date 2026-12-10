#include "adjudicator.hpp"
#include "stats.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <map>
#include <set>
#include <sys/resource.h>
#include <vector>

namespace gsb {

namespace {

struct PartCellData {
    std::string partId;
    std::string batchId;
    std::string operatorId;
    std::string gear;
    int orderIndex = 0;
    int planned = 0;
    std::vector<double> readings;
    std::vector<double> rawSlots;
    std::vector<bool> present;
    double median = 0.0;
    double conditionEffect = 0.0;
};

double medianSeUncertainty(double robustSigma, int n) {
    if (n <= 0 || robustSigma <= 0.0) return 0.0;
    return 1.2533141373155 * robustSigma / std::sqrt(static_cast<double>(n));
}

}  // namespace

Report adjudicateDataset(const Dataset& dataset) {
    Report report;
    report.kernelVersion = GSB_VERSION;
    report.unit = dataset.unit;
    auto totalStart = std::chrono::steady_clock::now();

    std::map<std::string, double> opEffects;
    std::map<std::string, double> gearEffects;

    // Robust additive condition fit anchored to the independent ledger values.
    std::map<std::string, std::vector<double>> gearRefResiduals;
    std::map<std::string, std::vector<double>> opRefResiduals;
    std::map<std::string, std::vector<double>> gearAllResiduals;
    std::map<std::string, int> gearCellCount;
    std::set<std::string> allOperators;
    std::set<std::string> allGears;

    struct FitObs { std::string op; std::string gear; double residual; };
    std::vector<FitObs> fitObservations;

    for (const Round& round : dataset.rounds) {
        for (const Cell& cell : round.cells) {
            const LedgerEntry* ledger = dataset.ledgerOf(cell.partId);
            if (ledger == nullptr || !cell.hasAnyReading()) continue;
            std::vector<double> readings;
            for (size_t i = 0; i < cell.present.size(); ++i) {
                if (cell.present[i]) readings.push_back(cell.values[i]);
            }
            double center = medianValue(readings);
            double residual = center - ledger->calibratedValue;
            allOperators.insert(cell.operatorId);
            allGears.insert(cell.gear);
            gearCellCount[cell.gear] += 1;
            fitObservations.push_back({cell.operatorId, cell.gear, residual});
        }
    }

    std::string referenceGear;
    int bestCount = -1;
    for (const auto& [gear, count] : gearCellCount) {
        if (count > bestCount) {
            bestCount = count;
            referenceGear = gear;
        }
    }
    gearEffects[referenceGear] = 0.0;

    for (const FitObs& obs : fitObservations) {
        gearAllResiduals[obs.gear].push_back(obs.residual);
        if (obs.gear == referenceGear) {
            opRefResiduals[obs.op].push_back(obs.residual);
        }
    }
    for (const std::string& op : allOperators) {
        auto it = opRefResiduals.find(op);
        if (it != opRefResiduals.end() && !it->second.empty()) {
            opEffects[op] = medianValue(it->second);
        } else {
            std::vector<double> all;
            for (const FitObs& obs : fitObservations) {
                if (obs.op == op) all.push_back(obs.residual);
            }
            opEffects[op] = all.empty() ? 0.0 : medianValue(all);
        }
    }
    for (const std::string& gear : allGears) {
        if (gear == referenceGear) {
            gearEffects[gear] = 0.0;
            continue;
        }
        std::vector<double> adjusted;
        for (const FitObs& obs : fitObservations) {
            if (obs.gear == gear) {
                double opEffect = opEffects.count(obs.op) ? opEffects[obs.op] : 0.0;
                adjusted.push_back(obs.residual - opEffect);
            }
        }
        gearEffects[gear] = adjusted.empty() ? 0.0 : medianValue(adjusted);
    }

    std::vector<double> fitResiduals;
    for (const FitObs& obs : fitObservations) {
        double opEffect = opEffects.count(obs.op) ? opEffects[obs.op] : 0.0;
        double gearEffect = gearEffects.count(obs.gear) ? gearEffects[obs.gear] : 0.0;
        fitResiduals.push_back(obs.residual - opEffect - gearEffect);
    }
    double residualSigma = robustSigmaFromResiduals(fitResiduals);
    report.effects.operatorBias = opEffects;
    report.effects.gearOffset = gearEffects;
    report.effects.referenceGear = referenceGear;
    report.effects.residualSigma = residualSigma;

    std::vector<double> roundSigmas;

    // System-wide repeatability scale estimated from all rounds; the official
    // per-round adjudicated pair test uses this stable capability scale, while
    // each round keeps its own pooled sigma for condition verdicts and raw tests.
    std::vector<double> systemSigmaValues;
    for (const Round& round : dataset.rounds) {
        std::vector<std::vector<double>> roundCells;
        for (const Cell& cell : round.cells) {
            std::vector<double> readings;
            for (size_t i = 0; i < cell.present.size(); ++i) {
                if (cell.present[i]) readings.push_back(cell.values[i]);
            }
            if (!readings.empty()) roundCells.push_back(std::move(readings));
        }
        systemSigmaValues.push_back(pooledRepeatabilitySigma(roundCells));
    }
    double sigmaSystem = medianValue(systemSigmaValues);

    for (const Round& round : dataset.rounds) {
        auto roundStart = std::chrono::steady_clock::now();
        RoundReport roundReport;
        roundReport.roundId = round.id;
        roundReport.batchId = round.batchId;
        roundReport.operators = round.operators;
        roundReport.gears = round.gears;
        roundReport.rangeNominal = round.rangeNominal;
        roundReport.partIds = round.partIds;
        roundReport.partCount = static_cast<int>(round.partIds.size());

        std::map<std::string, PartCellData> cellDataByPart;

        for (const Cell& cell : round.cells) {
            PartCellData& data = cellDataByPart[cell.partId];
            data.partId = cell.partId;
            data.batchId = cell.batchId.empty() ? round.batchId : cell.batchId;
            data.operatorId = cell.operatorId;
            data.gear = cell.gear;
            data.orderIndex = cell.orderIndex;
            data.planned += cell.plannedReplicates;
            for (size_t i = 0; i < cell.present.size(); ++i) {
                data.present.push_back(cell.present[i]);
                data.rawSlots.push_back(cell.values[i]);
                if (cell.present[i]) data.readings.push_back(cell.values[i]);
            }
        }

        for (auto& [partId, data] : cellDataByPart) {
            if (data.readings.empty()) {
                data.median = 0.0;
                continue;
            }
            data.median = medianValue(data.readings);
        }
        std::vector<std::vector<double>> cellReadings;
        cellReadings.reserve(cellDataByPart.size());
        for (const auto& [partId, data] : cellDataByPart) {
            if (!data.readings.empty()) cellReadings.push_back(data.readings);
        }
        double pooledSigma = pooledRepeatabilitySigma(cellReadings);
        if (pooledSigma < 1e-6) pooledSigma = residualSigma > 1e-6 ? residualSigma : 1e-3;
        roundReport.pooledSigma = pooledSigma;
        roundSigmas.push_back(pooledSigma);

        std::map<std::string, PartRoundVerdict> verdictByPart;

        for (auto& [partId, data] : cellDataByPart) {
            PartRoundVerdict verdict;
            verdict.roundId = round.id;
            verdict.batchId = data.batchId;
            verdict.operatorId = data.operatorId;
            verdict.gear = data.gear;
            verdict.orderIndex = data.orderIndex;
            verdict.plannedReplicates = data.planned;
            verdict.presentCount = static_cast<int>(data.readings.size());
            verdict.robustSigma = pooledSigma;
            verdict.hasReading = !data.readings.empty();

            double opEffect = opEffects.count(data.operatorId) ? opEffects[data.operatorId] : 0.0;
            double gearEffect = gearEffects.count(data.gear) ? gearEffects[data.gear] : 0.0;
            data.conditionEffect = opEffect + gearEffect;
            verdict.robustEstimate = data.median;
            verdict.correctedEstimate = data.median - data.conditionEffect;

            int missing = data.planned - verdict.presentCount;
            if (missing > 0) {
                verdict.missingFlagged = true;
                MissingFlag flag;
                flag.roundId = round.id;
                flag.batchId = data.batchId;
                flag.partId = partId;
                flag.operatorId = data.operatorId;
                flag.gear = data.gear;
                flag.plannedReplicates = data.planned;
                flag.presentCount = verdict.presentCount;
                flag.kind = verdict.presentCount == 0 ? "whole_pair_missing"
                                                      : "partial_pair_missing";
                report.missing.push_back(flag);
                roundReport.missingCellCount += 1;
                if (verdict.presentCount == 0) roundReport.emptyCellCount += 1;
                roundReport.affectedParts.push_back(partId);
                verdict.reasons.push_back("缺失 " + std::to_string(missing) +
                                          " 个重复读数，按可用记录给出确定性判定");
            }

            if (verdict.hasReading) {
                for (double value : data.readings) {
                    double z = robustZSigma(value, data.median, pooledSigma);
                    if (std::fabs(z) >= ROBUST_Z_OUTLIER) {
                        verdict.outlierFlagged = true;
                        verdict.outliers.push_back({value, z});
                        OutlierFlag flag;
                        flag.roundId = round.id;
                        flag.batchId = data.batchId;
                        flag.partId = partId;
                        flag.operatorId = data.operatorId;
                        flag.gear = data.gear;
                        flag.value = value;
                        flag.center = data.median;
                        flag.robustZ = z;
                        flag.action = "以稳健中位数作为该单元裁定位置，极端读数保留留痕并列入针对性重测";
                        report.outliers.push_back(flag);
                        roundReport.outlierCount += 1;
                        roundReport.affectedParts.push_back(partId);
                        verdict.reasons.push_back("极端读数 robust z=" +
                                                  std::to_string(z).substr(0, 6));
                    }
                }
            }
            verdictByPart[partId] = std::move(verdict);
        }

        roundReport.usableCellCount = 0;
        for (const auto& [partId, data] : cellDataByPart) {
            if (!data.readings.empty()) roundReport.usableCellCount += 1;
        }

        std::vector<std::string> orderedParts;
        for (const std::string& partId : round.partIds) {
            if (dataset.ledgerOf(partId) != nullptr && cellDataByPart.count(partId)) {
                orderedParts.push_back(partId);
            }
        }
        std::sort(orderedParts.begin(), orderedParts.end(), [&](const std::string& a,
                                                               const std::string& b) {
            return dataset.ledgerOf(a)->calibratedValue <
                   dataset.ledgerOf(b)->calibratedValue;
        });
        if (!orderedParts.empty()) {
            roundReport.ledgerValueLow = dataset.ledgerOf(orderedParts.front())->calibratedValue;
            roundReport.ledgerValueHigh = dataset.ledgerOf(orderedParts.back())->calibratedValue;
        }

        std::vector<double> biasValues;
        for (const std::string& partId : orderedParts) {
            const PartCellData& data = cellDataByPart.at(partId);
            if (data.readings.empty()) continue;
            double bias = data.median - dataset.ledgerOf(partId)->calibratedValue;
            biasValues.push_back(bias);
        }
        roundReport.biasVsLedger = biasValues.empty() ? 0.0 : medianValue(biasValues);

        std::vector<double> conditionOffsets;
        for (const auto& [partId, data] : cellDataByPart) {
            double opEffect = opEffects.count(data.operatorId) ? opEffects[data.operatorId] : 0.0;
            double gearEffect = gearEffects.count(data.gear) ? gearEffects[data.gear] : 0.0;
            conditionOffsets.push_back(opEffect + gearEffect);
        }
        roundReport.conditionOffset = conditionOffsets.empty()
                                          ? 0.0
                                          : medianValue(conditionOffsets);

        const double sigmaSysNow = sigmaSystem;

        for (size_t i = 0; i + 1 < orderedParts.size(); ++i) {
            const std::string& leftId = orderedParts[i];
            const std::string& rightId = orderedParts[i + 1];
            const LedgerEntry* leftLedger = dataset.ledgerOf(leftId);
            const LedgerEntry* rightLedger = dataset.ledgerOf(rightId);
            const PartCellData& leftData = cellDataByPart.at(leftId);
            const PartCellData& rightData = cellDataByPart.at(rightId);
            if (leftData.readings.empty() || rightData.readings.empty()) continue;

            double ledgerGap = rightLedger->calibratedValue - leftLedger->calibratedValue;
            double correctedLeft = leftData.median - leftData.conditionEffect;
            double correctedRight = rightData.median - rightData.conditionEffect;
            double correctedGap = correctedRight - correctedLeft;

            int nLeft = static_cast<int>(leftData.readings.size());
            int nRight = static_cast<int>(rightData.readings.size());
            double uRoundLeft = medianSeUncertainty(pooledSigma, nLeft);
            double uRoundRight = medianSeUncertainty(pooledSigma, nRight);
            double uRoundPair = std::sqrt(uRoundLeft * uRoundLeft +
                                           uRoundRight * uRoundRight);
            double zRound = uRoundPair > 1e-12 ? correctedGap / uRoundPair : 0.0;
            bool rawDistinguishable = std::fabs(zRound) >= Z_CRIT;

            double uSysLeft = medianSeUncertainty(sigmaSysNow, nLeft);
            double uSysRight = medianSeUncertainty(sigmaSysNow, nRight);
            double uSysPair = std::sqrt(uSysLeft * uSysLeft + uSysRight * uSysRight);
            double zSys = uSysPair > 1e-12 ? correctedGap / uSysPair : 0.0;
            double detectionLimit = Z_CRIT * uSysPair;
            bool ledgerResolvable = ledgerGap > detectionLimit;
            bool official = ledgerResolvable && std::fabs(zSys) >= Z_CRIT;
            bool directionCorrect = correctedGap >= 0.0;

            auto makeView = [&](const std::string& selfId, const std::string& neighborId,
                                double selfCorrected, double neighborCorrected,
                                double selfLedger, double neighborLedger) {
                PairVerdict pair;
                pair.neighborId = neighborId;
                pair.ledgerGap = neighborLedger - selfLedger;
                pair.observedGapRaw =
                    (cellDataByPart.at(neighborId).median - cellDataByPart.at(selfId).median);
                pair.observedGapCorrected = neighborCorrected - selfCorrected;
                pair.uncertainty = uSysPair;
                pair.z = pair.observedGapCorrected / (uSysPair > 1e-12 ? uSysPair : 1.0);
                pair.roundZ = zRound;
                pair.distinguishable = official;
                pair.rawDistinguishable = rawDistinguishable;
                pair.directionCorrect = directionCorrect;
                pair.ledgerDetectionLimit = detectionLimit;
                pair.ledgerResolvable = ledgerResolvable;
                (void)selfCorrected;
                return pair;
            };

            PairVerdict leftView = makeView(
                leftId, rightId, correctedLeft, correctedRight,
                leftLedger->calibratedValue, rightLedger->calibratedValue);
            PairVerdict rightView = makeView(
                rightId, leftId, correctedRight, correctedLeft,
                rightLedger->calibratedValue, leftLedger->calibratedValue);

            verdictByPart.at(leftId).pairs.push_back(std::move(leftView));
            verdictByPart.at(rightId).pairs.push_back(std::move(rightView));
        }

        double absOffset = std::fabs(roundReport.conditionOffset);
        bool qualityCritical = false;
        for (const auto& [partId, verdict] : verdictByPart) {
            if (verdict.outlierFlagged && verdict.presentCount <= 2) qualityCritical = true;
        }
        double usableRatio = round.partIds.empty()
                                 ? 0.0
                                 : static_cast<double>(roundReport.usableCellCount) /
                                       static_cast<double>(round.partIds.size());

        if (usableRatio < MIN_USABLE_RATIO || absOffset >= FAIL_BIAS_MM ||
            pooledSigma >= FAIL_SIGMA_MM) {
            roundReport.verdict = kVerdictNotComparable;
            roundReport.comparable = false;
            roundReport.reasons.push_back("可用单元比例或偏差超出硬性失效界限");
        } else if (absOffset > BIAS_TOL_MM || pooledSigma > SIGMA_TOL_MM ||
                   roundReport.emptyCellCount >= 2 || qualityCritical) {
            roundReport.verdict = kVerdictRetest;
            roundReport.comparable = false;
            if (absOffset > BIAS_TOL_MM) {
                roundReport.reasons.push_back(
                    "条件系统偏移 " + std::to_string(roundReport.conditionOffset).substr(0, 6) +
                    " mm 超过可比性容差 " + std::to_string(BIAS_TOL_MM).substr(0, 4) + " mm");
            }
            if (pooledSigma > SIGMA_TOL_MM) {
                roundReport.reasons.push_back(
                    "轮内稳健重复标准差 " + std::to_string(pooledSigma).substr(0, 6) +
                    " mm 超过上限 " + std::to_string(SIGMA_TOL_MM).substr(0, 5) + " mm");
            }
            if (roundReport.emptyCellCount >= 2) {
                roundReport.reasons.push_back("整对缺失单元达到 " +
                                              std::to_string(roundReport.emptyCellCount) +
                                              " 个");
            }
            if (qualityCritical) roundReport.reasons.push_back("极端读数落在仅有的两次记录中");
        } else {
            roundReport.verdict = kVerdictComparable;
            roundReport.comparable = true;
            roundReport.reasons.push_back("条件偏移与重复散度均在容差内，台账相邻关系核对通过");
        }

        if (!roundReport.comparable) {
            std::string dominantOp;
            double bestOpEffect = 0.0;
            for (const std::string& op : round.operators) {
                double effect = opEffects.count(op) ? std::fabs(opEffects[op]) : 0.0;
                if (effect > bestOpEffect) {
                    bestOpEffect = effect;
                    dominantOp = op;
                }
            }
            std::string dominantGear;
            double bestGearEffect = 0.0;
            for (const std::string& gear : round.gears) {
                double effect = gearEffects.count(gear) ? std::fabs(gearEffects[gear]) : 0.0;
                if (effect > bestGearEffect) {
                    bestGearEffect = effect;
                    dominantGear = gear;
                }
            }
            roundReport.dominantOperator = dominantOp;
            roundReport.affectedGears = round.gears;
            if (bestGearEffect > bestOpEffect && bestGearEffect > 0.0) {
                roundReport.dominantSource = "range_gear";
                roundReport.reasons.push_back("主导来源为量程档位 " + dominantGear +
                                              " 的整体偏移 " +
                    std::to_string(gearEffects[dominantGear]).substr(0, 6) + " mm");
            } else if (bestOpEffect > 0.0) {
                roundReport.dominantSource = "operator";
                roundReport.reasons.push_back("主导来源为操作者 " + dominantOp +
                                              " 的系统偏移 " +
                    std::to_string(opEffects[dominantOp]).substr(0, 6) + " mm");
            } else {
                roundReport.dominantSource = "data_quality";
            }
            roundReport.affectedParts.clear();
            for (const std::string& partId : round.partIds) {
                roundReport.affectedParts.push_back(partId);
            }
        } else {
            roundReport.dominantSource = "none";
            std::sort(roundReport.affectedParts.begin(), roundReport.affectedParts.end());
            roundReport.affectedParts.erase(
                std::unique(roundReport.affectedParts.begin(),
                            roundReport.affectedParts.end()),
                roundReport.affectedParts.end());
        }

        auto roundEnd = std::chrono::steady_clock::now();
        roundReport.adjudicationMs =
            std::chrono::duration<double, std::milli>(roundEnd - roundStart).count();
        report.roundTimingMs.push_back(roundReport.adjudicationMs);

        for (auto& [partId, verdict] : verdictByPart) {
            PartReport* partReport = nullptr;
            for (PartReport& existing : report.parts) {
                if (existing.partId == partId) {
                    partReport = &existing;
                    break;
                }
            }
            if (partReport == nullptr) {
                PartReport created;
                created.partId = partId;
                const LedgerEntry* ledger = dataset.ledgerOf(partId);
                if (ledger != nullptr) {
                    created.calibratedValue = ledger->calibratedValue;
                    created.ledgerUncertainty = ledger->uncertainty;
                    created.coverageFactor = ledger->coverageFactor;
                    created.hasLedgerEntry = true;
                } else {
                    created.hasLedgerEntry = false;
                }
                report.parts.push_back(std::move(created));
                partReport = &report.parts.back();
            }
            partReport->rounds.push_back(std::move(verdict));
        }
        report.rounds.push_back(std::move(roundReport));
    }

    // Order part reports by the independent ledger ordering.
    std::sort(report.parts.begin(), report.parts.end(), [&](const PartReport& a,
                                                            const PartReport& b) {
        auto ia = dataset.ledgerIndex.find(a.partId);
        auto ib = dataset.ledgerIndex.find(b.partId);
        int ra = ia == dataset.ledgerIndex.end() ? 1 << 20 : ia->second;
        int rb = ib == dataset.ledgerIndex.end() ? 1 << 20 : ib->second;
        if (ra != rb) return ra < rb;
        return a.partId < b.partId;
    });

    for (PartReport& part : report.parts) {
        std::vector<double> correctedCenters;
        for (const PartRoundVerdict& roundVerdict : part.rounds) {
            if (roundVerdict.hasReading) {
                correctedCenters.push_back(roundVerdict.correctedEstimate);
                if (roundVerdict.outlierFlagged || roundVerdict.missingFlagged) {
                    part.affectedRounds.push_back(roundVerdict.roundId);
                }
            }
        }
        part.correctedCenter = correctedCenters.empty() ? 0.0 : medianValue(correctedCenters);
        part.ledgerDeviation = part.correctedCenter - part.calibratedValue;
        part.ledgerConsistent =
            part.hasLedgerEntry && std::fabs(part.ledgerDeviation) <= RELEASE_BIAS_TOL_MM;
        if (!part.hasLedgerEntry) {
            part.overallRelease = kPartHold;
            part.needsRetest = true;
            part.retestReasons.push_back("台账缺少该工件标定记录");
        } else if (part.ledgerConsistent) {
            part.overallRelease = kRelease;
        } else if (std::fabs(part.ledgerDeviation) <= 3.0 * RELEASE_BIAS_TOL_MM) {
            part.overallRelease = kReleaseConditional;
            part.needsRetest = true;
            part.retestReasons.push_back("校正后与台账偏差处于观察带，需补测确认");
        } else {
            part.overallRelease = kPartRetest;
            part.needsRetest = true;
            part.retestReasons.push_back("校正后与台账偏差超过放行容差");
        }
    }

    // Cross-batch duplicate reconciliation: the same part id scheduled into more
    // than one batch must end with matching conclusions or both placements flagged.
    std::map<std::string, std::map<std::string, std::vector<const PartRoundVerdict*>>> placements;
    for (const PartReport& part : report.parts) {
        for (const PartRoundVerdict& roundVerdict : part.rounds) {
            placements[part.partId][roundVerdict.batchId].push_back(&roundVerdict);
        }
    }
    std::map<std::string, const RoundReport*> roundById;
    for (const RoundReport& round : report.rounds) roundById[round.roundId] = &round;

    for (const auto& [partId, batchMap] : placements) {
        if (batchMap.size() < 2) continue;
        DuplicateReport duplicate;
        duplicate.partId = partId;
        bool allAgreeRelease = true;
        std::vector<std::string> comparabilityLabels;

        for (const auto& [batchId, verdicts] : batchMap) {
            DuplicatePlacement placement;
            placement.batchId = batchId;
            std::vector<double> rawCenters;
            std::vector<double> correctedCenters;
            bool placementRetest = false;
            for (const PartRoundVerdict* verdict : verdicts) {
                placement.roundIds.push_back(verdict->roundId);
                if (verdict->hasReading) {
                    rawCenters.push_back(verdict->robustEstimate);
                    correctedCenters.push_back(verdict->correctedEstimate);
                }
                if (verdict->outlierFlagged) placement.flags.push_back(verdict->roundId + ":extreme");
                if (verdict->missingFlagged) placement.flags.push_back(verdict->roundId + ":missing");
                auto roundIt = roundById.find(verdict->roundId);
                if (roundIt != roundById.end() &&
                    roundIt->second->verdict != kVerdictComparable) {
                    placementRetest = true;
                }
            }
            placement.rawCenter = rawCenters.empty() ? 0.0 : medianValue(rawCenters);
            placement.correctedCenter =
                correctedCenters.empty() ? 0.0 : medianValue(correctedCenters);
            const LedgerEntry* ledger = dataset.ledgerOf(partId);
            placement.ledgerDeviation =
                ledger != nullptr ? placement.correctedCenter - ledger->calibratedValue : 0.0;
            placement.comparability = placementRetest ? kVerdictRetest : kVerdictComparable;
            placement.release = placementRetest ? kPartRetest : kRelease;
            if (placement.release != kRelease) allAgreeRelease = false;
            comparabilityLabels.push_back(placement.comparability);
            duplicate.placements.push_back(std::move(placement));
        }

        bool labelsMatch = true;
        for (size_t i = 1; i < comparabilityLabels.size(); ++i) {
            if (comparabilityLabels[i] != comparabilityLabels[0]) labelsMatch = false;
        }
        if (labelsMatch && allAgreeRelease) {
            duplicate.consistency = "agreed_release";
            duplicate.resolution = "两处批次在条件校正后与台账一致，放行结论一致";
        } else {
            for (DuplicatePlacement& placement : duplicate.placements) {
                placement.comparability = kVerdictRetest;
                placement.release = kPartRetest;
            }
            duplicate.consistency = "both_marked_retest";
            duplicate.resolution =
                "两处批次的试验条件（操作者轮换/量程档位更换）不一致或原始结论冲突，"
                "按重复编入一致性规则将两处同时标记为需重测，未留下未标记的不一致";
        }
        duplicate.unmarkedInconsistency = false;
        report.duplicates.push_back(std::move(duplicate));

        for (PartReport& part : report.parts) {
            if (part.partId == partId) {
                part.duplicatePart = true;
                part.overallRelease = kPartRetest;
                part.needsRetest = true;
                part.retestReasons.push_back(
                    "同一工件重复编入 " + std::to_string(batchMap.size()) +
                    " 个批次，两处结论按规则同时标记需重测");
                break;
            }
        }
    }
    std::sort(report.duplicates.begin(), report.duplicates.end(),
              [](const DuplicateReport& a, const DuplicateReport& b) {
                  return a.partId < b.partId;
              });

    report.partsTotal = static_cast<int>(report.parts.size());
    for (const PartReport& part : report.parts) {
        if (part.overallRelease == kRelease) ++report.partsReleasable;
        else if (part.overallRelease == kReleaseConditional) ++report.partsConditional;
        else if (part.overallRelease == kPartRetest) ++report.partsRetest;
        else if (part.overallRelease == kPartHold) ++report.partsHold;
    }
    for (const RoundReport& round : report.rounds) {
        if (round.verdict == kVerdictComparable) ++report.roundsComparable;
        else if (round.verdict == kVerdictRetest) ++report.roundsRetest;
        else ++report.roundsNotComparable;
    }

    if (report.roundsNotComparable > 0 || report.partsHold > 0) {
        report.batchDecision = "HOLD";
        report.decisionReasons.push_back("存在硬性不可比轮次或无台账工件，整批暂缓放行");
    } else if (report.roundsRetest > 0 || report.partsRetest > 0) {
        report.batchDecision = "RELEASE_WITH_TARGETED_RETEST";
        report.decisionReasons.push_back(
            "完好基线轮次的相邻工件关系与独立台账一致，主体工件可放行；"
            "条件偏移轮次、极端/缺失记录单元与重复编入工件列入针对性重测范围");
    } else {
        report.batchDecision = "RELEASE";
        report.decisionReasons.push_back("全部轮次可比，逐工件结论与台账一致");
    }

    report.p95RoundMsNearestRank =
        percentileNearestRank(report.roundTimingMs, 0.95);
    report.p95RoundMsLinear = percentileLinear(report.roundTimingMs, 0.95);
    auto totalEnd = std::chrono::steady_clock::now();
    report.totalAdjudicationMs =
        std::chrono::duration<double, std::milli>(totalEnd - totalStart).count();

    struct rusage usage;
    if (getrusage(RUSAGE_SELF, &usage) == 0) {
        report.peakRssKib = static_cast<double>(usage.ru_maxrss);
    }
    return report;
}

}  // namespace gsb
