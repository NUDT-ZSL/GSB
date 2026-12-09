#pragma once

#include "vib_input.hpp"

namespace vib {

constexpr u64 FNV_OFFSET = 1469598103934665603ULL;

struct ArchiveSample {
    std::string sampleId;
    std::string pointId;
    std::string segmentId;
    i64 sourceIndex = 0;
    i64 timestampNs = 0;
    f64 value = 0.0;
    int segmentIndex = 0;
};

struct SegmentAudit {
    Segment segment;
    size_t quota = 0;
    size_t archivedCount = 0;
    f64 fullShare = 0.0;
    f64 archiveShare = 0.0;
    f64 absDeviation = 0.0;
    f64 samplingFraction = 0.0;
    u64 idHash = 0;
    i64 idMinSource = 0;
    i64 idMaxSource = 0;
    bool hasIds = false;
};

struct PointAuditResult {
    std::string pointId;
    int pointIndex = 0;
    i64 declaredN = 0;
    i64 rowCount = 0;
    i64 missingCount = 0;
    i64 validCount = 0;
    i64 declaredCapacity = 0;
    size_t effectiveCapacity = 0;
    bool boundarySmall = false;
    bool emptyMissing = false;
    u64 rebalanceSwaps = 0;
    std::vector<SegmentAudit> segments;
    std::vector<ArchiveSample> samples;
    QuantileSet fullQuantiles;
    QuantileSet archiveQuantiles;
    f64 relP50 = std::numeric_limits<f64>::infinity();
    f64 relP90 = std::numeric_limits<f64>::infinity();
    f64 relP99 = std::numeric_limits<f64>::infinity();
    f64 shareMae = 0.0;
    f64 shareMax = 0.0;
    u64 inputFingerprint = FNV_OFFSET;
    u64 validIdHash = FNV_OFFSET;
    u64 archivedIdHash = FNV_OFFSET;
    u64 archiveContentHash = FNV_OFFSET;
    f64 globalMin = 0.0;
    f64 globalMax = 0.0;
    i64 globalMinSource = -1;
    i64 globalMaxSource = -1;
    int spikeCandidatesFull = 0;
    int spikeCandidatesArchive = 0;
    bool globalMaxRetained = false;
    bool capacityConservationPass = false;
    bool identityPass = false;
    bool ledgerPass = false;
    bool spikeGuardPass = false;
    bool conservationPass = false;
    bool sharePass = false;
    bool quantilePass = false;
    bool behaviorPass = false;
    bool accepted = false;
    std::string adjudication;
    std::string reasons;
    f64 computeMs = 0.0;
};

struct PointBrief {
    int pointIndex = 0;
    std::string pointId;
    std::string adjudication;
    bool accepted = false;
    bool conservationPass = false;
    bool sharePass = false;
    bool quantilePass = false;
    bool behaviorPass = false;
    i64 declaredCapacity = 0;
    i64 validCount = 0;
    i64 archiveCount = 0;
    f64 shareMae = 0.0;
    f64 shareMax = 0.0;
    f64 relP50 = 0.0;
    f64 relP90 = 0.0;
    f64 relP99 = 0.0;
    u64 archivedIdHash = 0;
    u64 archiveContentHash = 0;
};

struct RunAuditSummary {
    std::string inputPath;
    std::string outDir;
    i64 declaredCapacity = 0;
    u64 inputBytes = 0;
    f64 elapsedMs = 0.0;
    u64 peakRssKiB = 0;
    int pointCount = 0;
    int acceptedCount = 0;
    bool overallPass = false;
    std::vector<PointBrief> points;
};

inline u32 closestUnselectedInOrder(const PointData& point,
                                    const std::vector<u32>& order,
                                    const std::vector<char>& selected,
                                    f64 target) {
    auto it = std::lower_bound(order.begin(), order.end(), target,
                                [&](u32 offset, f64 value) { return point.value[offset] < value; });
    const ptrdiff_t right = it - order.begin();
    const ptrdiff_t left = right - 1;
    u32 best = std::numeric_limits<u32>::max();
    f64 bestDistance = std::numeric_limits<f64>::infinity();
    for (ptrdiff_t j = right; j < static_cast<ptrdiff_t>(order.size()); ++j) {
        const u32 offset = order[static_cast<size_t>(j)];
        if (!selected[offset]) {
            const f64 distance = std::abs(point.value[offset] - target);
            if (distance < bestDistance) {
                bestDistance = distance;
                best = offset;
            }
            break;
        }
    }
    for (ptrdiff_t j = left; j >= 0; --j) {
        const u32 offset = order[static_cast<size_t>(j)];
        if (!selected[offset]) {
            const f64 distance = std::abs(point.value[offset] - target);
            if (distance < bestDistance) {
                bestDistance = distance;
                best = offset;
            }
            break;
        }
    }
    return best;
}

// Deterministic constrained quantile-grid archive.
// The first C slots are a systematic sample of the globally sorted valid values.
// Identity-preserving swaps then move slots between time segments until the
// largest-remainder time-stratum quotas are exact. Every swap keeps C unique IDs.
inline u64 buildConstrainedArchive(const PointData& point,
                                  const std::vector<std::vector<u32>>& segmentOrders,
                                  const std::vector<size_t>& quotas,
                                  std::vector<char>& selected) {
    const size_t validCount = point.value.size();
    const size_t capacity = std::accumulate(quotas.begin(), quotas.end(), size_t(0));
    if (capacity == 0 || capacity > validCount) {
        throw std::runtime_error("constrained archive requires 0 < capacity <= valid count");
    }

    std::vector<u32> globalOrder(validCount);
    std::iota(globalOrder.begin(), globalOrder.end(), 0u);
    std::sort(globalOrder.begin(), globalOrder.end(), [&](u32 left, u32 right) {
        if (point.value[left] != point.value[right]) return point.value[left] < point.value[right];
        return point.sourceIndex[left] < point.sourceIndex[right];
    });

    for (size_t slot = 0; slot < capacity; ++slot) {
        size_t rank;
        if (capacity == 1) {
            rank = validCount / 2;
        } else {
            const f64 rawRank = static_cast<f64>(slot) * static_cast<f64>(validCount - 1) /
                                static_cast<f64>(capacity - 1);
            rank = static_cast<size_t>(std::llround(rawRank));
        }
        selected[globalOrder[rank]] = 1;
    }

    std::vector<char> protectedRecord(validCount, 0);
    protectedRecord[globalOrder.front()] = 1;
    protectedRecord[globalOrder.back()] = 1;

    const size_t segmentCount = point.segments.size();
    std::vector<size_t> currentCount(segmentCount, 0);
    for (size_t offset = 0; offset < validCount; ++offset) {
        if (selected[offset]) ++currentCount[point.segmentOf[offset]];
    }

    u64 swaps = 0;
    while (true) {
        int over = -1;
        int under = -1;
        i64 overExcess = 0;
        i64 underDeficit = 0;
        for (size_t s = 0; s < segmentCount; ++s) {
            const i64 difference = static_cast<i64>(currentCount[s]) - static_cast<i64>(quotas[s]);
            if (difference > overExcess) {
                overExcess = difference;
                over = static_cast<int>(s);
            }
            if (-difference > underDeficit) {
                underDeficit = -difference;
                under = static_cast<int>(s);
            }
        }
        if (over == -1 && under == -1) break;
        if (over == -1 || under == -1) throw std::runtime_error("segment quota allocation is not conserved");

        u32 removeOffset = std::numeric_limits<u32>::max();
        u32 addOffset = std::numeric_limits<u32>::max();
        f64 bestDistance = std::numeric_limits<f64>::infinity();
        for (u32 candidate : segmentOrders[static_cast<size_t>(over)]) {
            if (!selected[candidate] || protectedRecord[candidate]) continue;
            const u32 replacement = closestUnselectedInOrder(
                point, segmentOrders[static_cast<size_t>(under)], selected, point.value[candidate]);
            if (replacement == std::numeric_limits<u32>::max()) continue;
            const f64 distance = std::abs(point.value[replacement] - point.value[candidate]);
            if (distance < bestDistance) {
                bestDistance = distance;
                removeOffset = candidate;
                addOffset = replacement;
            }
        }
        if (removeOffset == std::numeric_limits<u32>::max() ||
            addOffset == std::numeric_limits<u32>::max()) {
            throw std::runtime_error("cannot rebalance archive segment quotas");
        }
        selected[removeOffset] = 0;
        --currentCount[static_cast<size_t>(over)];
        selected[addOffset] = 1;
        ++currentCount[static_cast<size_t>(under)];
        ++swaps;
        if (swaps > capacity + 16) throw std::runtime_error("archive quota rebalance did not converge");
    }

    for (size_t s = 0; s < segmentCount; ++s) {
        if (currentCount[s] != quotas[s]) throw std::runtime_error("archive segment count mismatch after rebalance");
    }
    return swaps;
}

inline PointAuditResult auditPoint(const PointData& point, int pointIndex, i64 declaredCapacity) {
    const f64 computeStart = nowMs();
    PointAuditResult result;
    result.pointId = point.id;
    result.pointIndex = pointIndex;
    result.declaredN = point.declaredN;
    result.rowCount = point.rowCount;
    result.missingCount = point.missingCount;
    result.validCount = static_cast<i64>(point.value.size());
    result.declaredCapacity = declaredCapacity;
    result.inputFingerprint = point.inputFingerprint;
    result.validIdHash = hashI64Vector(point.sourceIndex);

    if (declaredCapacity <= 0) throw std::runtime_error("capacity must be positive");

    const size_t validCount = point.value.size();
    const std::vector<f64> sortedValues = sortedCopy(point.value);
    result.fullQuantiles = quantilesFromSorted(sortedValues);
    if (validCount > 0) {
        result.globalMin = sortedValues.front();
        result.globalMax = sortedValues.back();
        auto minIt = std::min_element(point.value.begin(), point.value.end());
        auto maxIt = std::max_element(point.value.begin(), point.value.end());
        result.globalMinSource = point.sourceIndex[static_cast<size_t>(minIt - point.value.begin())];
        result.globalMaxSource = point.sourceIndex[static_cast<size_t>(maxIt - point.value.begin())];
    }

    for (const Segment& segment : point.segments) {
        SegmentAudit auditSegment;
        auditSegment.segment = segment;
        result.segments.push_back(auditSegment);
    }

    if (validCount == 0) {
        result.emptyMissing = true;
        result.effectiveCapacity = 0;
        result.adjudication = "REJECTED_ALL_MISSING";
        result.reasons = "no valid observed cycle; quantiles are undefined and the point is not silently accepted";
        result.computeMs = nowMs() - computeStart;
        return result;
    }

    const bool boundarySmall = validCount < static_cast<size_t>(declaredCapacity);
    result.boundarySmall = boundarySmall;
    result.effectiveCapacity = boundarySmall ? validCount : static_cast<size_t>(declaredCapacity);

    std::vector<i64> weights;
    weights.reserve(point.segments.size());
    for (const Segment& segment : point.segments) weights.push_back(segment.validCount);

    std::vector<size_t> quotas(point.segments.size(), 0);
    if (boundarySmall) {
        for (size_t s = 0; s < point.segments.size(); ++s) {
            quotas[s] = static_cast<size_t>(point.segments[s].validCount);
        }
    } else {
        quotas = largestRemainderQuotas(weights, static_cast<size_t>(declaredCapacity));
    }

    std::vector<std::vector<u32>> segmentOrders(point.segments.size());
    for (size_t s = 0; s < point.segments.size(); ++s) {
        const Segment& segment = point.segments[s];
        segmentOrders[s].reserve(static_cast<size_t>(segment.validCount));
        for (size_t offset = segment.validBegin; offset < segment.validEnd; ++offset) {
            segmentOrders[s].push_back(static_cast<u32>(offset));
        }
        std::sort(segmentOrders[s].begin(), segmentOrders[s].end(), [&](u32 left, u32 right) {
            if (point.value[left] != point.value[right]) return point.value[left] < point.value[right];
            return point.sourceIndex[left] < point.sourceIndex[right];
        });
    }

    std::vector<char> selected(validCount, 0);
    if (boundarySmall) {
        std::fill(selected.begin(), selected.end(), 1);
    } else {
        result.rebalanceSwaps = buildConstrainedArchive(point, segmentOrders, quotas, selected);
    }

    for (size_t offset = 0; offset < validCount; ++offset) {
        if (!selected[offset]) continue;
        ArchiveSample sample;
        sample.pointId = point.id;
        sample.segmentIndex = static_cast<int>(point.segmentOf[offset]);
        sample.segmentId = point.segments[static_cast<size_t>(sample.segmentIndex)].id;
        sample.sourceIndex = point.sourceIndex[offset];
        sample.timestampNs = point.timestampNs[offset];
        sample.value = point.value[offset];
        sample.sampleId = point.id + ":r" + std::to_string(sample.sourceIndex);
        result.samples.push_back(sample);
    }
    std::sort(result.samples.begin(), result.samples.end(),
              [](const ArchiveSample& left, const ArchiveSample& right) {
                  return left.sourceIndex < right.sourceIndex;
              });

    const size_t archiveCount = result.samples.size();
    std::vector<size_t> segmentCounts(point.segments.size(), 0);
    std::vector<u64> segmentHashes(point.segments.size(), FNV_OFFSET);
    std::vector<i64> segmentMin(point.segments.size(), std::numeric_limits<i64>::max());
    std::vector<i64> segmentMax(point.segments.size(), std::numeric_limits<i64>::min());
    std::vector<char> segmentHasIds(point.segments.size(), 0);
    result.archivedIdHash = FNV_OFFSET;

    for (const ArchiveSample& sample : result.samples) {
        const size_t s = static_cast<size_t>(sample.segmentIndex);
        ++segmentCounts[s];
        segmentHashes[s] = fnv1a64Bytes(&sample.sourceIndex, sizeof(i64), segmentHashes[s]);
        result.archivedIdHash = fnv1a64Bytes(&sample.sourceIndex, sizeof(i64), result.archivedIdHash);
        result.archiveContentHash = fnv1a64Bytes(
            &sample.sourceIndex, sizeof(i64), result.archiveContentHash);
        result.archiveContentHash = fnv1a64Bytes(
            &sample.timestampNs, sizeof(i64), result.archiveContentHash);
        result.archiveContentHash = fnv1a64Bytes(
            &sample.value, sizeof(f64), result.archiveContentHash);
        segmentMin[s] = std::min(segmentMin[s], sample.sourceIndex);
        segmentMax[s] = std::max(segmentMax[s], sample.sourceIndex);
        segmentHasIds[s] = 1;
    }

    std::vector<f64> archiveValues;
    archiveValues.reserve(archiveCount);
    for (const ArchiveSample& sample : result.samples) archiveValues.push_back(sample.value);
    const std::vector<f64> sortedArchiveValues = sortedCopy(archiveValues);
    result.archiveQuantiles = quantilesFromSorted(sortedArchiveValues);
    result.relP50 = relativeDeviation(result.archiveQuantiles.p50, result.fullQuantiles.p50);
    result.relP90 = relativeDeviation(result.archiveQuantiles.p90, result.fullQuantiles.p90);
    result.relP99 = relativeDeviation(result.archiveQuantiles.p99, result.fullQuantiles.p99);

    f64 maeSum = 0.0;
    for (size_t s = 0; s < point.segments.size(); ++s) {
        SegmentAudit& auditSegment = result.segments[s];
        auditSegment.quota = quotas[s];
        auditSegment.archivedCount = segmentCounts[s];
        auditSegment.idHash = segmentHashes[s];
        auditSegment.hasIds = segmentHasIds[s] != 0;
        if (auditSegment.hasIds) {
            auditSegment.idMinSource = segmentMin[s];
            auditSegment.idMaxSource = segmentMax[s];
        }
        auditSegment.fullShare = static_cast<f64>(point.segments[s].validCount) /
                                 static_cast<f64>(validCount);
        auditSegment.archiveShare = archiveCount == 0 ? 0.0 :
            static_cast<f64>(segmentCounts[s]) / static_cast<f64>(archiveCount);
        auditSegment.absDeviation = std::abs(auditSegment.archiveShare - auditSegment.fullShare);
        auditSegment.samplingFraction = point.segments[s].validCount == 0 ? 0.0 :
            static_cast<f64>(segmentCounts[s]) / static_cast<f64>(point.segments[s].validCount);
        maeSum += auditSegment.absDeviation;
        result.shareMax = std::max(result.shareMax, auditSegment.absDeviation);
    }
    result.shareMae = point.segments.empty() ? 0.0 : maeSum / static_cast<f64>(point.segments.size());

    std::vector<f64> deviations;
    deviations.reserve(validCount);
    for (f64 value : point.value) deviations.push_back(std::abs(value - result.fullQuantiles.p50));
    const f64 mad = quantileLinearSorted(sortedCopy(deviations), 0.50);
    const f64 robustSigma = 1.4826 * mad;
    f64 spikeThreshold = result.fullQuantiles.p50 + 10.0 * robustSigma;
    if (!(robustSigma > 0.0)) {
        spikeThreshold = result.fullQuantiles.p50 +
                         std::max(1e-12, std::abs(result.fullQuantiles.p50) * 1e-9);
    }
    for (f64 value : point.value) if (value > spikeThreshold) ++result.spikeCandidatesFull;
    for (const ArchiveSample& sample : result.samples) {
        if (sample.value > spikeThreshold) ++result.spikeCandidatesArchive;
        if (sample.sourceIndex == result.globalMaxSource) result.globalMaxRetained = true;
    }

    result.identityPass = true;
    std::unordered_set<std::string> uniqueSampleIds;
    std::unordered_set<i64> uniqueSourceIndexes;
    uniqueSampleIds.reserve(archiveCount * 2 + 1);
    uniqueSourceIndexes.reserve(archiveCount * 2 + 1);
    for (const ArchiveSample& sample : result.samples) {
        if (!uniqueSampleIds.insert(sample.sampleId).second) result.identityPass = false;
        if (!uniqueSourceIndexes.insert(sample.sourceIndex).second) result.identityPass = false;
        if (sample.sourceIndex < 0 || sample.sourceIndex >= point.declaredN) result.identityPass = false;
        if (!std::isfinite(sample.value)) result.identityPass = false;
        if (sample.segmentIndex < 0 ||
            static_cast<size_t>(sample.segmentIndex) >= point.segments.size()) {
            result.identityPass = false;
        }
    }
    if (result.samples.size() != archiveCount) result.identityPass = false;
    for (size_t s = 0; s < point.segments.size(); ++s) {
        if (segmentCounts[s] != quotas[s]) result.identityPass = false;
    }

    i64 segmentValidSum = 0;
    for (const Segment& segment : point.segments) segmentValidSum += segment.validCount;
    result.ledgerPass = point.ok &&
                        point.rowCount == point.declaredN &&
                        point.missingCount + result.validCount == point.rowCount &&
                        segmentValidSum == result.validCount;

    if (boundarySmall) {
        result.capacityConservationPass =
            archiveCount == validCount && archiveCount == result.effectiveCapacity;
    } else {
        const f64 capacity = static_cast<f64>(declaredCapacity);
        result.capacityConservationPass =
            archiveCount == static_cast<size_t>(declaredCapacity) &&
            archiveCount >= CAPACITY_LOW_RATIO * capacity - 1e-9 &&
            archiveCount <= CAPACITY_HIGH_RATIO * capacity + 1e-9;
    }

    result.spikeGuardPass = true;
    if (result.spikeCandidatesFull > 0) {
        if (result.spikeCandidatesArchive < 1 || !result.globalMaxRetained) {
            result.spikeGuardPass = false;
        }
    }

    result.conservationPass = result.capacityConservationPass && result.identityPass &&
                              result.ledgerPass && result.spikeGuardPass;
    result.sharePass = result.shareMae <= SHARE_MAE_LIMIT + 1e-12 &&
                       result.shareMax <= SHARE_MAX_LIMIT + 1e-12;
    result.quantilePass = std::isfinite(result.relP50) && result.relP50 <= LIMIT_P50 + 1e-12 &&
                          std::isfinite(result.relP90) && result.relP90 <= LIMIT_P90 + 1e-12 &&
                          std::isfinite(result.relP99) && result.relP99 <= LIMIT_P99 + 1e-12;
    result.behaviorPass = result.spikeGuardPass && validCount > 0;
    result.accepted = result.conservationPass && result.sharePass &&
                     result.quantilePass && result.behaviorPass;

    if (!point.ok) {
        result.adjudication = "REJECTED_INPUT_INVALID";
        result.reasons = point.error;
    } else if (result.accepted && boundarySmall) {
        result.adjudication = "BOUNDARY_ALL_VALID_RETAINED";
        result.reasons = "fewer valid cycles than declared capacity; all unique valid cycles are archived";
    } else if (result.accepted) {
        result.adjudication = "ACCEPTED";
        result.reasons = "conservation, time-share, quantile and alternating-regime checks pass";
    } else {
        result.adjudication = "REJECTED_METRIC_FAILURE";
        if (!result.conservationPass) result.reasons += "conservation;";
        if (!result.sharePass) result.reasons += "time_share;";
        if (!result.quantilePass) result.reasons += "quantile;";
        if (!result.behaviorPass) result.reasons += "behavior;";
    }
    result.computeMs = nowMs() - computeStart;
    return result;
}

inline std::string metricCell(f64 value) {
    return std::isfinite(value) ? f17(value) : "";
}

inline std::string metricsCsvHeader() {
    return "point_index,point_id,adjudication,accepted,boundary_small,"
           "declared_capacity,effective_capacity,input_cycles,parsed_rows,missing_cycles,"
           "valid_cycles,archive_count,share_mae,share_max,full_p50,full_p90,full_p99,"
           "archive_p50,archive_p90,archive_p99,rel_p50,rel_p90,rel_p99,"
           "conservation_pass,identity_pass,ledger_pass,spike_guard_pass,share_pass,"
           "quantile_pass,behavior_pass,rebalance_swaps,spike_full,spike_archive,"
           "archived_id_hash,archive_content_hash,input_fingerprint,compute_ms\n";
}

inline void writeMetricsRow(std::ofstream& output, const PointAuditResult& result) {
    output << result.pointIndex << ','
           << csvField(result.pointId) << ','
           << csvField(result.adjudication) << ','
           << (result.accepted ? 1 : 0) << ','
           << (result.boundarySmall ? 1 : 0) << ','
           << result.declaredCapacity << ','
           << result.effectiveCapacity << ','
           << result.declaredN << ','
           << result.rowCount << ','
           << result.missingCount << ','
           << result.validCount << ','
           << result.samples.size() << ','
           << metricCell(result.shareMae) << ','
           << metricCell(result.shareMax) << ','
           << metricCell(result.fullQuantiles.p50) << ','
           << metricCell(result.fullQuantiles.p90) << ','
           << metricCell(result.fullQuantiles.p99) << ','
           << metricCell(result.archiveQuantiles.p50) << ','
           << metricCell(result.archiveQuantiles.p90) << ','
           << metricCell(result.archiveQuantiles.p99) << ','
           << metricCell(result.relP50) << ','
           << metricCell(result.relP90) << ','
           << metricCell(result.relP99) << ','
           << (result.conservationPass ? 1 : 0) << ','
           << (result.identityPass ? 1 : 0) << ','
           << (result.ledgerPass ? 1 : 0) << ','
           << (result.spikeGuardPass ? 1 : 0) << ','
           << (result.sharePass ? 1 : 0) << ','
           << (result.quantilePass ? 1 : 0) << ','
           << (result.behaviorPass ? 1 : 0) << ','
           << result.rebalanceSwaps << ','
           << result.spikeCandidatesFull << ','
           << result.spikeCandidatesArchive << ','
           << hex16(result.archivedIdHash) << ','
           << hex16(result.archiveContentHash) << ','
           << hex16(result.inputFingerprint) << ','
           << f17(result.computeMs) << '\n';
}

inline void writePointArtifacts(const PointAuditResult& result, const std::string& runDir) {
    const std::string tag = "point_" + leftPad3(result.pointIndex);
    ensureDir(runDir + "/samples");
    ensureDir(runDir + "/accounts");
    ensureDir(runDir + "/results");
    ensureDir(runDir + "/conservation");

    {
        std::ofstream out(runDir + "/samples/" + tag + ".samples.csv", std::ios::trunc);
        if (!out) throw std::runtime_error("cannot write sample account");
        out << "archive_rank,point_id,point_index,sample_id,source_index,timestamp_ns,value,segment_index,segment_id\n";
        for (size_t i = 0; i < result.samples.size(); ++i) {
            const ArchiveSample& sample = result.samples[i];
            out << i + 1 << ','
                << csvField(sample.pointId) << ','
                << result.pointIndex << ','
                << csvField(sample.sampleId) << ','
                << sample.sourceIndex << ','
                << sample.timestampNs << ','
                << f17(sample.value) << ','
                << sample.segmentIndex << ','
                << csvField(sample.segmentId) << '\n';
        }
    }

    {
        std::ofstream out(runDir + "/accounts/" + tag + ".account.csv", std::ios::trunc);
        if (!out) throw std::runtime_error("cannot write segment ledger");
        out << "point_id,point_index,segment_index,segment_id,segment_kind,"
               "segment_begin,segment_end,declared_capacity_total,effective_capacity,"
               "segment_capacity_quota,input_cycles,missing_cycles,valid_cycles,"
               "archived_count,retention_share_archive,full_time_share,share_abs_deviation,"
               "segment_sampling_fraction,id_count,id_min_source,id_max_source,id_hash\n";
        for (size_t s = 0; s < result.segments.size(); ++s) {
            const SegmentAudit& segment = result.segments[s];
            const Segment& raw = segment.segment;
            out << csvField(result.pointId) << ','
                << result.pointIndex << ','
                << s << ','
                << csvField(raw.id) << ','
                << kindName(raw.kind) << ','
                << raw.begin << ','
                << raw.end << ','
                << result.declaredCapacity << ','
                << result.effectiveCapacity << ','
                << segment.quota << ','
                << (raw.end - raw.begin) << ','
                << raw.missingCount << ','
                << raw.validCount << ','
                << segment.archivedCount << ','
                << metricCell(segment.archiveShare) << ','
                << metricCell(segment.fullShare) << ','
                << metricCell(segment.absDeviation) << ','
                << metricCell(segment.samplingFraction) << ','
                << segment.archivedCount << ','
                << (segment.hasIds ? std::to_string(segment.idMinSource) : "") << ','
                << (segment.hasIds ? std::to_string(segment.idMaxSource) : "") << ','
                << hex16(segment.idHash) << '\n';
        }
    }

    {
        std::ostringstream json;
        json << "{\n"
             << "  \"schema\": \"vib-audit-conservation/1\",\n"
             << "  \"point_id\": " << jsonString(result.pointId) << ",\n"
             << "  \"point_index\": " << result.pointIndex << ",\n"
             << "  \"declared_capacity\": " << result.declaredCapacity << ",\n"
             << "  \"effective_capacity\": " << result.effectiveCapacity << ",\n"
             << "  \"capacity_mode\": \"" << (result.emptyMissing ? "empty_rejected" :
                 result.boundarySmall ? "boundary_all_valid" : "fixed") << "\",\n"
             << "  \"input_rows\": " << result.declaredN << ",\n"
             << "  \"parsed_rows\": " << result.rowCount << ",\n"
             << "  \"missing_rows\": " << result.missingCount << ",\n"
             << "  \"valid_rows\": " << result.validCount << ",\n"
             << "  \"archive_rows\": " << result.samples.size() << ",\n"
             << "  \"unselected_valid_rows\": " << (result.validCount - static_cast<i64>(result.samples.size())) << ",\n"
             << "  \"segment_count\": " << result.segments.size() << ",\n"
             << "  \"rebalance_swaps\": " << result.rebalanceSwaps << ",\n"
             << "  \"input_fingerprint\": \"" << hex16(result.inputFingerprint) << "\",\n"
             << "  \"valid_id_hash\": \"" << hex16(result.validIdHash) << "\",\n"
             << "  \"archived_id_hash\": \"" << hex16(result.archivedIdHash) << "\",\n"
             << "  \"checks\": {\n"
             << "    \"capacity_band\": " << (result.capacityConservationPass ? "true" : "false") << ",\n"
             << "    \"unique_identities\": " << (result.identityPass ? "true" : "false") << ",\n"
             << "    \"ledger_conservation\": " << (result.ledgerPass ? "true" : "false") << ",\n"
             << "    \"spike_guard\": " << (result.spikeGuardPass ? "true" : "false") << ",\n"
             << "    \"conservation_overall\": " << (result.conservationPass ? "true" : "false") << "\n"
             << "  },\n"
             << "  \"verdict\": " << jsonString(result.adjudication) << "\n"
             << "}\n";
        writeTextFile(runDir + "/conservation/" + tag + ".conservation.json", json.str());
    }

    {
        std::ostringstream json;
        json << "{\n"
             << "  \"schema\": \"vib-audit-point-result/1\",\n"
             << "  \"point_id\": " << jsonString(result.pointId) << ",\n"
             << "  \"point_index\": " << result.pointIndex << ",\n"
             << "  \"adjudication\": " << jsonString(result.adjudication) << ",\n"
             << "  \"reasons\": " << jsonString(result.reasons) << ",\n"
             << "  \"accepted\": " << (result.accepted ? "true" : "false") << ",\n"
             << "  \"thresholds\": {\"p50_relative\": " << LIMIT_P50
             << ", \"p90_relative\": " << LIMIT_P90
             << ", \"p99_relative\": " << LIMIT_P99
             << ", \"share_mae\": " << SHARE_MAE_LIMIT
             << ", \"share_max\": " << SHARE_MAX_LIMIT << "},\n"
             << "  \"counts\": {\"input\": " << result.declaredN
             << ", \"parsed\": " << result.rowCount
             << ", \"missing\": " << result.missingCount
             << ", \"valid\": " << result.validCount
             << ", \"archive\": " << result.samples.size()
             << ", \"declared_capacity\": " << result.declaredCapacity
             << ", \"effective_capacity\": " << result.effectiveCapacity << "},\n"
             << "  \"quantiles\": {\n"
             << "    \"full\": {\"p50\": " << jsonNumber(result.fullQuantiles.p50)
             << ", \"p90\": " << jsonNumber(result.fullQuantiles.p90)
             << ", \"p99\": " << jsonNumber(result.fullQuantiles.p99) << "},\n"
             << "    \"archive\": {\"p50\": " << jsonNumber(result.archiveQuantiles.p50)
             << ", \"p90\": " << jsonNumber(result.archiveQuantiles.p90)
             << ", \"p99\": " << jsonNumber(result.archiveQuantiles.p99) << "},\n"
             << "    \"relative_deviation\": {\"p50\": " << jsonNumber(result.relP50)
             << ", \"p90\": " << jsonNumber(result.relP90)
             << ", \"p99\": " << jsonNumber(result.relP99) << "}\n"
             << "  },\n"
             << "  \"time_share\": {\"mae\": " << jsonNumber(result.shareMae)
             << ", \"max\": " << jsonNumber(result.shareMax)
             << ", \"mae_pass\": " << (result.sharePass ? "true" : "false") << "},\n"
             << "  \"behavior\": {\"spike_candidates_full\": " << result.spikeCandidatesFull
             << ", \"spike_candidates_archive\": " << result.spikeCandidatesArchive
             << ", \"global_max_source_retained\": " << (result.globalMaxRetained ? "true" : "false")
             << ", \"ruling\": " << jsonString(
                    result.emptyMissing ? "ALL_MISSING_REJECTED" :
                    result.spikeCandidatesFull > 0 ? "ALTERNATING_SPIKE_STABLE_MISSING_REPRESENTED" :
                    "NO_SPIKE_TAIL_OR_BOUNDARY_EXACT") << "},\n"
             << "  \"checks\": {\"conservation\": " << (result.conservationPass ? "true" : "false")
             << ", \"identity\": " << (result.identityPass ? "true" : "false")
             << ", \"ledger\": " << (result.ledgerPass ? "true" : "false")
             << ", \"spike_guard\": " << (result.spikeGuardPass ? "true" : "false")
             << ", \"time_share\": " << (result.sharePass ? "true" : "false")
             << ", \"quantiles\": " << (result.quantilePass ? "true" : "false")
             << ", \"behavior\": " << (result.behaviorPass ? "true" : "false") << "},\n"
             << "  \"hashes\": {\"input_fingerprint\": \"" << hex16(result.inputFingerprint)
             << "\", \"valid_id_hash\": \"" << hex16(result.validIdHash)
             << "\", \"archive_id_hash\": \"" << hex16(result.archivedIdHash) << "\"},\n"
             << "  \"segments\": [\n";
        for (size_t s = 0; s < result.segments.size(); ++s) {
            const SegmentAudit& segment = result.segments[s];
            json << "    {\"index\": " << s
                 << ", \"id\": " << jsonString(segment.segment.id)
                 << ", \"kind\": " << jsonString(kindName(segment.segment.kind))
                 << ", \"begin\": " << segment.segment.begin
                 << ", \"end\": " << segment.segment.end
                 << ", \"valid\": " << segment.segment.validCount
                 << ", \"missing\": " << segment.segment.missingCount
                 << ", \"quota\": " << segment.quota
                 << ", \"archived\": " << segment.archivedCount
                 << ", \"archive_share\": " << jsonNumber(segment.archiveShare)
                 << ", \"full_share\": " << jsonNumber(segment.fullShare)
                 << ", \"abs_deviation\": " << jsonNumber(segment.absDeviation)
                 << ", \"id_hash\": \"" << hex16(segment.idHash) << "\"}"
                 << (s + 1 == result.segments.size() ? "\n" : ",\n");
        }
        json << "  ]\n}\n";
        writeTextFile(runDir + "/results/" + tag + ".json", json.str());
    }
}

inline PointBrief makeBrief(const PointAuditResult& result) {
    PointBrief brief;
    brief.pointIndex = result.pointIndex;
    brief.pointId = result.pointId;
    brief.adjudication = result.adjudication;
    brief.accepted = result.accepted;
    brief.conservationPass = result.conservationPass;
    brief.sharePass = result.sharePass;
    brief.quantilePass = result.quantilePass;
    brief.behaviorPass = result.behaviorPass;
    brief.declaredCapacity = result.declaredCapacity;
    brief.validCount = result.validCount;
    brief.archiveCount = static_cast<i64>(result.samples.size());
    brief.shareMae = result.shareMae;
    brief.shareMax = result.shareMax;
    brief.relP50 = result.relP50;
    brief.relP90 = result.relP90;
    brief.relP99 = result.relP99;
    brief.archivedIdHash = result.archivedIdHash;
    brief.archiveContentHash = result.archiveContentHash;
    return brief;
}

inline void writeRunSummaryJson(const RunAuditSummary& summary) {
    std::ostringstream json;
    json << "{\n"
         << "  \"schema\": \"vib-audit-run-summary/1\",\n"
         << "  \"input\": " << jsonString(summary.inputPath) << ",\n"
         << "  \"output_directory\": " << jsonString(summary.outDir) << ",\n"
         << "  \"declared_capacity\": " << summary.declaredCapacity << ",\n"
         << "  \"input_bytes\": " << summary.inputBytes << ",\n"
         << "  \"elapsed_ms\": " << jsonNumber(summary.elapsedMs) << ",\n"
         << "  \"peak_rss_kib\": " << summary.peakRssKiB << ",\n"
         << "  \"point_count\": " << summary.pointCount << ",\n"
         << "  \"accepted_count\": " << summary.acceptedCount << ",\n"
         << "  \"overall_verdict\": " << jsonString(summary.overallPass ? "PASS" : "REJECTED") << ",\n"
         << "  \"points\": [\n";
    for (size_t i = 0; i < summary.points.size(); ++i) {
        const PointBrief& point = summary.points[i];
        json << "    {\"point_index\": " << point.pointIndex
             << ", \"point_id\": " << jsonString(point.pointId)
             << ", \"adjudication\": " << jsonString(point.adjudication)
             << ", \"accepted\": " << (point.accepted ? "true" : "false")
             << ", \"conservation_pass\": " << (point.conservationPass ? "true" : "false")
             << ", \"share_pass\": " << (point.sharePass ? "true" : "false")
             << ", \"quantile_pass\": " << (point.quantilePass ? "true" : "false")
             << ", \"behavior_pass\": " << (point.behaviorPass ? "true" : "false")
             << ", \"valid_cycles\": " << point.validCount
             << ", \"archive_count\": " << point.archiveCount
             << ", \"share_mae\": " << jsonNumber(point.shareMae)
             << ", \"share_max\": " << jsonNumber(point.shareMax)
             << ", \"rel_p50\": " << jsonNumber(point.relP50)
             << ", \"rel_p90\": " << jsonNumber(point.relP90)
             << ", \"rel_p99\": " << jsonNumber(point.relP99)
             << ", \"archive_id_hash\": \"" << hex16(point.archivedIdHash) << "\","
             << ", \"archive_content_hash\": \"" << hex16(point.archiveContentHash) << "\"}"
             << (i + 1 == summary.points.size() ? "\n" : ",\n");
    }
    json << "  ]\n}\n";
    writeTextFile(summary.outDir + "/summary.json", json.str());
}

inline RunAuditSummary runAuditFile(const std::string& inputPath,
                                    const std::string& outDir,
                                    i64 declaredCapacity) {
    ensureDir(outDir);
    RunAuditSummary summary;
    summary.inputPath = inputPath;
    summary.outDir = outDir;
    summary.declaredCapacity = declaredCapacity;
    summary.inputBytes = fileSizeBytes(inputPath);
    const f64 start = nowMs();

    std::ofstream metrics(outDir + "/run_metrics.csv", std::ios::trunc);
    if (!metrics) throw std::runtime_error("cannot write run metrics CSV: " + outDir);
    metrics << metricsCsvHeader();

    forEachPoint(inputPath, [&](const PointData& point) {
        const int index = static_cast<int>(summary.points.size());
        PointAuditResult result = auditPoint(point, index, declaredCapacity);
        writePointArtifacts(result, outDir);
        writeMetricsRow(metrics, result);
        metrics.flush();
        summary.points.push_back(makeBrief(result));
        if (result.accepted) ++summary.acceptedCount;
        return true;
    });
    metrics.close();

    summary.elapsedMs = nowMs() - start;
    summary.peakRssKiB = peakRssKiB();
    summary.pointCount = static_cast<int>(summary.points.size());
    summary.overallPass = summary.pointCount > 0 &&
                          summary.acceptedCount == summary.pointCount;
    writeRunSummaryJson(summary);
    writeTextFile(outDir + "/run_verdict.txt", summary.overallPass ? "PASS\n" : "REJECTED\n");
    return summary;
}

inline u64 parseHexU64(const std::string& value) {
    if (value.empty()) return 0;
    try { return static_cast<u64>(std::stoull(value, nullptr, 16)); }
    catch (...) { return 0; }
}

struct RecomputeOutcome {
    bool completed = false;
    bool reconciled = false;
    bool trustworthy = false;
    std::string verdict;
    std::string outputPath;
    std::vector<std::string> mismatches;
    f64 relP50 = std::numeric_limits<f64>::quiet_NaN();
    f64 relP90 = std::numeric_limits<f64>::quiet_NaN();
    f64 relP99 = std::numeric_limits<f64>::quiet_NaN();
    u64 archiveHash = 0;
    u64 contentHash = 0;
};

inline bool closeMetric(f64 left, f64 right) {
    if (!std::isfinite(left) || !std::isfinite(right)) {
        return !std::isfinite(left) && !std::isfinite(right);
    }
    const f64 tolerance = 1e-10 * std::max(1.0, std::max(std::abs(left), std::abs(right)));
    return std::abs(left - right) <= tolerance;
}

inline RecomputeOutcome recomputePoint(const std::string& inputPath,
                                      const std::string& runDir,
                                      const std::string& pointId,
                                      const std::string& outputPath) {
    RecomputeOutcome outcome;
    outcome.outputPath = outputPath;

    const CsvTable metrics = readCsv(runDir + "/run_metrics.csv");
    const std::vector<std::string>* firstRow = nullptr;
    for (const auto& row : metrics.rows) {
        if (metrics.get(row, "point_id") == pointId) {
            firstRow = &row;
            break;
        }
    }
    if (firstRow == nullptr) throw std::runtime_error("point not found in run metrics: " + pointId);
    const int pointIndex = static_cast<int>(metrics.getI64(*firstRow, "point_index"));
    const i64 capacity = metrics.getI64(*firstRow, "declared_capacity", 256);
    const bool firstAccepted = metrics.getBool(*firstRow, "accepted");
    const u64 firstHash = parseHexU64(metrics.get(*firstRow, "archived_id_hash"));
    const u64 firstFingerprint = parseHexU64(metrics.get(*firstRow, "input_fingerprint"));
    const i64 firstArchiveCount = metrics.getI64(*firstRow, "archive_count");
    const u64 firstContentHash = parseHexU64(metrics.get(*firstRow, "archive_content_hash"));

    PointData loaded;
    bool found = false;
    forEachPoint(inputPath, [&](const PointData& candidate) {
        if (candidate.id == pointId) {
            loaded = candidate;
            found = true;
            return false;
        }
        return true;
    });
    if (!found) throw std::runtime_error("point not found in input: " + pointId);

    const std::string tag = "point_" + leftPad3(pointIndex);
    const CsvTable sampleTable = readCsv(runDir + "/samples/" + tag + ".samples.csv");
    std::vector<ArchiveSample> persisted;
    std::vector<i64> persistedSources;
    for (const auto& row : sampleTable.rows) {
        ArchiveSample sample;
        sample.sampleId = sampleTable.get(row, "sample_id");
        sample.pointId = sampleTable.get(row, "point_id");
        sample.segmentId = sampleTable.get(row, "segment_id");
        sample.sourceIndex = sampleTable.getI64(row, "source_index");
        sample.timestampNs = sampleTable.getI64(row, "timestamp_ns");
        sample.value = sampleTable.getNumber(row, "value");
        sample.segmentIndex = static_cast<int>(sampleTable.getI64(row, "segment_index"));
        persisted.push_back(sample);
        persistedSources.push_back(sample.sourceIndex);
    }
    std::sort(persisted.begin(), persisted.end(), [](const ArchiveSample& left,
                                                     const ArchiveSample& right) {
        return left.sourceIndex < right.sourceIndex;
    });
    std::sort(persistedSources.begin(), persistedSources.end());
    const u64 persistedHash = hashI64Vector(persistedSources);
    outcome.archiveHash = persistedHash;
    u64 persistedContentHash = FNV_OFFSET;
    for (const ArchiveSample& sample : persisted) {
        persistedContentHash = fnv1a64Bytes(&sample.sourceIndex, sizeof(i64), persistedContentHash);
        persistedContentHash = fnv1a64Bytes(&sample.timestampNs, sizeof(i64), persistedContentHash);
        persistedContentHash = fnv1a64Bytes(&sample.value, sizeof(f64), persistedContentHash);
    }
    outcome.contentHash = persistedContentHash;

    const std::vector<f64> fullSorted = sortedCopy(loaded.value);
    const QuantileSet fullQuantiles = quantilesFromSorted(fullSorted);
    std::vector<f64> persistedValues;
    persistedValues.reserve(persisted.size());
    for (const ArchiveSample& sample : persisted) persistedValues.push_back(sample.value);
    const QuantileSet recomputedArchive = quantilesFromSorted(sortedCopy(persistedValues));
    outcome.relP50 = relativeDeviation(recomputedArchive.p50, fullQuantiles.p50);
    outcome.relP90 = relativeDeviation(recomputedArchive.p90, fullQuantiles.p90);
    outcome.relP99 = relativeDeviation(recomputedArchive.p99, fullQuantiles.p99);

    const PointAuditResult rebuilt = auditPoint(loaded, pointIndex, capacity);

    if (static_cast<i64>(persisted.size()) != firstArchiveCount) {
        outcome.mismatches.push_back("persisted sample count differs from first-run metrics");
    }
    if (persisted.size() != rebuilt.samples.size()) {
        outcome.mismatches.push_back("persisted sample count differs from deterministic rebuild");
    }
    if (persistedHash != firstHash || rebuilt.archivedIdHash != firstHash ||
        persistedHash != rebuilt.archivedIdHash) {
        outcome.mismatches.push_back("archive identity hash mismatch");
    }
    if (persistedContentHash != firstContentHash ||
        rebuilt.archiveContentHash != firstContentHash ||
        persistedContentHash != rebuilt.archiveContentHash) {
        outcome.mismatches.push_back("archive sample content hash mismatch");
    }
    if (loaded.inputFingerprint != firstFingerprint) {
        outcome.mismatches.push_back("input fingerprint mismatch");
    }
    if (!closeMetric(outcome.relP50, metrics.getNumber(*firstRow, "rel_p50",
                                                         std::numeric_limits<f64>::quiet_NaN())) ||
        !closeMetric(outcome.relP90, metrics.getNumber(*firstRow, "rel_p90",
                                                         std::numeric_limits<f64>::quiet_NaN())) ||
        !closeMetric(outcome.relP99, metrics.getNumber(*firstRow, "rel_p99",
                                                         std::numeric_limits<f64>::quiet_NaN()))) {
        outcome.mismatches.push_back("recomputed deviation differs from first-run deviation");
    }

    const CsvTable accountTable = readCsv(runDir + "/accounts/" + tag + ".account.csv");
    std::map<int, size_t> persistedBySegment;
    for (const ArchiveSample& sample : persisted) ++persistedBySegment[sample.segmentIndex];
    for (const auto& row : accountTable.rows) {
        const int segmentIndex = static_cast<int>(accountTable.getI64(row, "segment_index"));
        const i64 ledgerCount = accountTable.getI64(row, "archived_count");
        const size_t actualCount = persistedBySegment[segmentIndex];
        if (static_cast<i64>(actualCount) != ledgerCount) {
            outcome.mismatches.push_back("account segment count mismatch at segment " +
                                         std::to_string(segmentIndex));
        }
    }

    outcome.completed = true;
    outcome.reconciled = outcome.mismatches.empty();
    outcome.trustworthy = outcome.reconciled && firstAccepted;
    if (!outcome.reconciled) {
        outcome.verdict = "MISMATCH_ARCHIVE_UNTRUSTWORTHY";
    } else if (firstAccepted) {
        outcome.verdict = "RECONCILED_TRUSTED";
    } else {
        outcome.verdict = "RECONCILED_POINT_MARKED_UNTRUSTWORTHY";
    }

    std::ostringstream json;
    json << "{\n"
         << "  \"schema\": \"vib-recompute/1\",\n"
         << "  \"point_id\": " << jsonString(pointId) << ",\n"
         << "  \"input\": " << jsonString(inputPath) << ",\n"
         << "  \"run_directory\": " << jsonString(runDir) << ",\n"
         << "  \"verdict\": " << jsonString(outcome.verdict) << ",\n"
         << "  \"reconciled\": " << (outcome.reconciled ? "true" : "false") << ",\n"
         << "  \"trustworthy\": " << (outcome.trustworthy ? "true" : "false") << ",\n"
         << "  \"first_run_accepted\": " << (firstAccepted ? "true" : "false") << ",\n"
         << "  \"archive_id_hash\": \"" << hex16(outcome.archiveHash) << "\",\n"
         << "  \"archive_content_hash\": \"" << hex16(outcome.contentHash) << "\",\n"
         << "  \"recomputed_relative_deviation\": {"
         << "\"p50\": " << jsonNumber(outcome.relP50)
         << ", \"p90\": " << jsonNumber(outcome.relP90)
         << ", \"p99\": " << jsonNumber(outcome.relP99) << "},\n"
         << "  \"mismatches\": [";
    for (size_t i = 0; i < outcome.mismatches.size(); ++i) {
        json << jsonString(outcome.mismatches[i]) << (i + 1 == outcome.mismatches.size() ? "" : ", ");
    }
    json << "]\n}\n";
    writeTextFile(outputPath, json.str());
    return outcome;
}

} // namespace vib
