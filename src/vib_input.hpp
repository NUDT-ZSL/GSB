#pragma once

#include "vib_common.hpp"

#include <random>

namespace vib {

enum class SegKind { Unknown, Stable, Missing, Spike, Zero };

inline std::string kindName(SegKind kind) {
    switch (kind) {
        case SegKind::Stable: return "stable";
        case SegKind::Missing: return "missing";
        case SegKind::Spike: return "spike";
        case SegKind::Zero: return "zero";
        default: return "unknown";
    }
}

inline SegKind parseKind(const std::string& value) {
    if (value == "missing" || value == "miss" || value == "gap") return SegKind::Missing;
    if (value == "spike" || value == "outlier") return SegKind::Spike;
    if (value == "zero" || value == "all-zero") return SegKind::Zero;
    if (value == "stable" || value == "normal" || value == "steady") return SegKind::Stable;
    return SegKind::Unknown;
}

struct Segment {
    std::string id;
    i64 begin = 0;
    i64 end = 0;
    SegKind kind = SegKind::Unknown;
    size_t validBegin = 0;
    size_t validEnd = 0;
    i64 validCount = 0;
    i64 missingCount = 0;
};

struct PointData {
    std::string id;
    i64 declaredN = 0;
    std::string timeUnit = "ns";
    i64 timeStart = 1765000000000000000LL;
    i64 timeStepNs = 1000000;
    std::vector<Segment> segments;
    std::vector<i64> sourceIndex;
    std::vector<i64> timestampNs;
    std::vector<f64> value;
    std::vector<u16> segmentOf;
    i64 rowCount = 0;
    i64 missingCount = 0;
    u64 inputFingerprint = 1469598103934665603ULL;
    bool ok = true;
    std::string error;
};

inline void addAutoSegments(PointData& point) {
    if (point.declaredN <= 0) return;
    const i64 count = std::min<i64>(12, std::max<i64>(1, point.declaredN));
    for (i64 s = 0; s < count; ++s) {
        Segment segment;
        segment.id = "T" + leftPad3(s + 1);
        segment.begin = (s * point.declaredN) / count;
        segment.end = ((s + 1) * point.declaredN) / count;
        segment.kind = SegKind::Unknown;
        point.segments.push_back(segment);
    }
}

inline void finalizePoint(PointData& point) {
    if (point.segments.empty()) addAutoSegments(point);
    if (point.segments.size() > 65535) {
        point.ok = false;
        point.error = "too many segments";
        return;
    }
    i64 expectedBegin = 0;
    for (size_t s = 0; s < point.segments.size(); ++s) {
        Segment& segment = point.segments[s];
        if (segment.begin != expectedBegin || segment.end <= segment.begin ||
            segment.end > point.declaredN) {
            point.ok = false;
            point.error = "segment boundaries do not partition source index range";
            return;
        }
        expectedBegin = segment.end;
    }
    if (expectedBegin != point.declaredN) {
        point.ok = false;
        point.error = "segment table does not cover all declared cycles";
        return;
    }
    if (point.segmentOf.size() != point.value.size()) {
        point.ok = false;
        point.error = "internal valid-record index mismatch";
        return;
    }
    size_t position = 0;
    for (size_t s = 0; s < point.segments.size(); ++s) {
        Segment& segment = point.segments[s];
        segment.validBegin = position;
        while (position < point.segmentOf.size() &&
               static_cast<size_t>(point.segmentOf[position]) == s) {
            ++position;
        }
        segment.validEnd = position;
        segment.validCount = static_cast<i64>(segment.validEnd - segment.validBegin);
    }
    if (position != point.value.size()) {
        point.ok = false;
        point.error = "segment assignment does not cover valid records";
    }
}

inline bool parseRowLine(const std::string& line, i64& sourceIndex, i64& timestampNs,
                         f64& value, int& missingFlag) {
    std::istringstream input(line);
    if (!(input >> sourceIndex >> timestampNs >> value >> missingFlag)) return false;
    return missingFlag == 0 || missingFlag == 1;
}

template <class Callback>
void forEachPoint(const std::string& path, Callback&& callback) {
    std::ifstream input(path);
    if (!input) throw std::runtime_error("cannot open input file: " + path);
    std::string line;
    size_t lineNumber = 0;
    while (std::getline(input, line)) {
        ++lineNumber;
        const std::string directive = trim(line);
        if (directive.empty() || directive[0] == '#') continue;
        if (directive.rfind("@dataset", 0) == 0 || directive.rfind("@enddataset", 0) == 0) continue;
        if (directive.rfind("@point", 0) != 0) {
            throw std::runtime_error("unexpected directive at line " + std::to_string(lineNumber) + ": " + directive);
        }

        PointData point;
        auto attrs = parseAttrs(directive);
        point.id = attr(attrs, "id", "PUNKNOWN");
        point.declaredN = attrI64(attrs, "n", 0);
        point.timeUnit = attr(attrs, "time_unit", "ns");
        point.timeStart = attrI64(attrs, "time_start", point.timeStart);
        point.timeStepNs = attrI64(attrs, "time_step_ns", point.timeStepNs);
        if (point.declaredN < 0) throw std::runtime_error("negative point length in " + path);

        bool rowsStarted = false;
        while (std::getline(input, line)) {
            ++lineNumber;
            const std::string item = trim(line);
            if (item.empty() || item[0] == '#') continue;
            if (item.rfind("@segment", 0) == 0) {
                auto segmentAttrs = parseAttrs(item);
                Segment segment;
                segment.id = attr(segmentAttrs, "id", "S" + std::to_string(point.segments.size() + 1));
                segment.begin = attrI64(segmentAttrs, "begin", 0);
                segment.end = attrI64(segmentAttrs, "end", 0);
                segment.kind = parseKind(attr(segmentAttrs, "kind", "unknown"));
                point.segments.push_back(segment);
            } else if (item.rfind("@rows", 0) == 0) {
                rowsStarted = true;
                break;
            } else {
                throw std::runtime_error("expected @rows or @segment at line " + std::to_string(lineNumber));
            }
        }
        if (!rowsStarted) throw std::runtime_error("missing @rows for point " + point.id);
        if (point.segments.empty()) addAutoSegments(point);

        size_t segmentCursor = 0;
        for (i64 row = 0; row < point.declaredN; ++row) {
            if (!std::getline(input, line)) {
                throw std::runtime_error("unexpected EOF while reading " + point.id + " row " + std::to_string(row));
            }
            ++lineNumber;
            const std::string rowText = trim(line);
            if (rowText.empty() || rowText[0] == '#') {
                --row;
                continue;
            }
            i64 sourceIndex = 0;
            i64 timestampNs = 0;
            f64 value = 0.0;
            int missingFlag = 0;
            if (!parseRowLine(rowText, sourceIndex, timestampNs, value, missingFlag)) {
                throw std::runtime_error("invalid row at line " + std::to_string(lineNumber) + ": " + rowText);
            }
            point.inputFingerprint = fnv1aString(rowText, point.inputFingerprint);
            if (sourceIndex != point.rowCount) {
                point.ok = false;
                point.error = "row source index is not contiguous";
            }
            while (segmentCursor + 1 < point.segments.size() &&
                   sourceIndex >= point.segments[segmentCursor].end) {
                ++segmentCursor;
            }
            if (segmentCursor >= point.segments.size() ||
                sourceIndex < point.segments[segmentCursor].begin ||
                sourceIndex >= point.segments[segmentCursor].end) {
                point.ok = false;
                point.error = "source index outside declared segments";
            }
            point.rowCount++;
            if (missingFlag) {
                point.missingCount++;
                if (segmentCursor < point.segments.size()) {
                    point.segments[segmentCursor].missingCount++;
                }
            } else {
                if (!std::isfinite(value)) {
                    point.ok = false;
                    point.error = "non-finite observed vibration value";
                }
                point.sourceIndex.push_back(sourceIndex);
                point.timestampNs.push_back(timestampNs);
                point.value.push_back(value);
                point.segmentOf.push_back(static_cast<u16>(segmentCursor));
            }
        }

        bool endpointFound = false;
        while (std::getline(input, line)) {
            ++lineNumber;
            const std::string item = trim(line);
            if (item.empty() || item[0] == '#') continue;
            if (item.rfind("@endpoint", 0) == 0) {
                endpointFound = true;
                break;
            }
            throw std::runtime_error("expected @endpoint after " + point.id + " at line " + std::to_string(lineNumber));
        }
        if (!endpointFound) throw std::runtime_error("missing @endpoint for " + point.id);
        finalizePoint(point);
        if (!callback(point)) break;
    }
}

struct ReferenceScanResult {
    i64 rows = 0;
    i64 missing = 0;
    i64 valid = 0;
    f64 sum = 0.0;
    f64 minimum = std::numeric_limits<f64>::infinity();
    f64 maximum = -std::numeric_limits<f64>::infinity();
    u64 fingerprint = 1469598103934665603ULL;
    f64 elapsedMs = 0.0;
};

inline ReferenceScanResult scanReference(const std::string& path) {
    ReferenceScanResult result;
    const f64 start = nowMs();
    std::ifstream input(path);
    if (!input) throw std::runtime_error("cannot open reference input: " + path);
    std::string line;
    while (std::getline(input, line)) {
        const std::string text = trim(line);
        if (text.empty() || text[0] == '#' || text[0] == '@') continue;
        i64 sourceIndex = 0, timestampNs = 0;
        f64 value = 0.0;
        int missingFlag = 0;
        if (!parseRowLine(text, sourceIndex, timestampNs, value, missingFlag)) {
            throw std::runtime_error("reference scan encountered invalid row: " + text);
        }
        result.fingerprint = fnv1aString(text, result.fingerprint);
        ++result.rows;
        if (missingFlag) {
            ++result.missing;
        } else {
            ++result.valid;
            result.sum += value;
            result.minimum = std::min(result.minimum, value);
            result.maximum = std::max(result.maximum, value);
        }
    }
    result.elapsedMs = nowMs() - start;
    return result;
}

struct GenConfig {
    std::string path;
    int pointCount = 3;
    i64 length = 180000;
    f64 missingRate = 0.28;
    f64 spikeRate = 0.01;
    int segmentCount = 12;
    u64 seed = 20261209ULL;
    std::string datasetId = "vib-dataset";
};

struct PlanSegment {
    std::string id;
    i64 begin = 0;
    i64 end = 0;
    SegKind kind = SegKind::Stable;
};

inline std::vector<PlanSegment> buildSegmentPlan(i64 n, int requestedK, f64 missingRate) {
    int k = std::max(1, std::min(requestedK, static_cast<int>(std::min<i64>(64, n))));
    std::vector<SegKind> kinds(static_cast<size_t>(k), SegKind::Stable);
    int missingBlocks = static_cast<int>(std::floor(
        missingRate * static_cast<f64>(k) + 1e-12));
    missingBlocks = std::max(0, std::min(k, missingBlocks));
    for (int j = 0; j < missingBlocks; ++j) {
        int position = static_cast<int>(std::floor((static_cast<f64>(j) + 0.5) * k / missingBlocks));
        position = std::max(0, std::min(k - 1, position));
        kinds[static_cast<size_t>(position)] = SegKind::Missing;
    }

    std::vector<int> available;
    for (int s = 0; s < k; ++s) {
        if (kinds[static_cast<size_t>(s)] == SegKind::Stable) available.push_back(s);
    }
    int spikeBlocks = std::min(3, static_cast<int>(available.size()));
    if (spikeBlocks > 0) {
        for (int j = 0; j < spikeBlocks; ++j) {
            int index = static_cast<int>(std::floor(
                (static_cast<f64>(j) + 0.5) * static_cast<f64>(available.size()) / spikeBlocks));
            index = std::max(0, std::min(static_cast<int>(available.size()) - 1, index));
            kinds[static_cast<size_t>(available[index])] = SegKind::Spike;
        }
    }

    std::vector<PlanSegment> plan;
    for (int s = 0; s < k; ++s) {
        PlanSegment segment;
        segment.id = "S" + leftPad3(s + 1);
        segment.begin = (static_cast<i64>(s) * n) / k;
        segment.end = (static_cast<i64>(s + 1) * n) / k;
        segment.kind = kinds[static_cast<size_t>(s)];
        plan.push_back(segment);
    }
    return plan;
}

inline f64 randomUnit(std::mt19937_64& rng) {
    std::uniform_real_distribution<f64> distribution(0.0, 1.0);
    return distribution(rng);
}

inline void generateDataset(const GenConfig& config) {
    ensureParentDir(config.path);
    std::ofstream out(config.path, std::ios::binary | std::ios::trunc);
    if (!out) throw std::runtime_error("cannot create generated input: " + config.path);
    out << "# VIBTEXT/1 deterministic vibration audit input\n";
    out << "@dataset id=" << csvField(config.datasetId)
        << " points=" << config.pointCount
        << " length=" << config.length
        << " missing_rate=" << f17(config.missingRate)
        << " spike_rate=" << f17(config.spikeRate)
        << " seed=" << config.seed << "\n";

    const f64 piConstant = std::acos(-1.0);
    for (int point = 0; point < config.pointCount; ++point) {
        const std::string pointId = "P" + leftPad3(point + 1);
        std::mt19937_64 rng(config.seed + static_cast<u64>(point) * 0x9e3779b97f4a7c15ULL + 0x1234567ULL);
        std::normal_distribution<f64> normalNoise(0.0, 1.0);
        auto plan = buildSegmentPlan(config.length, config.segmentCount, config.missingRate);

        std::vector<unsigned char> isSpike(static_cast<size_t>(config.length), 0);
        std::vector<i64> spikeBlockLengths;
        std::vector<size_t> spikePlanIndexes;
        for (size_t s = 0; s < plan.size(); ++s) {
            if (plan[s].kind == SegKind::Spike) {
                spikePlanIndexes.push_back(s);
                spikeBlockLengths.push_back(plan[s].end - plan[s].begin);
            }
        }
        const i64 totalSpikes = std::max<i64>(0, std::llround(config.length * config.spikeRate));
        auto spikeAllocations = largestRemainderCounts(spikeBlockLengths, totalSpikes);
        for (size_t bi = 0; bi < spikePlanIndexes.size(); ++bi) {
            const PlanSegment& segment = plan[spikePlanIndexes[bi]];
            const i64 length = segment.end - segment.begin;
            const i64 count = std::min(spikeAllocations[bi], length);
            std::vector<int> positions(static_cast<size_t>(length));
            std::iota(positions.begin(), positions.end(), 0);
            std::uniform_int_distribution<i64> positionDistribution(0, std::max<i64>(0, length - 1));
            for (i64 j = 0; j < count; ++j) {
                const i64 range = length - j;
                std::uniform_int_distribution<i64> swapDistribution(0, range - 1);
                const i64 selected = swapDistribution(rng);
                std::swap(positions[static_cast<size_t>(j)], positions[static_cast<size_t>(j + selected)]);
            }
            for (i64 j = 0; j < count; ++j) {
                isSpike[static_cast<size_t>(segment.begin + positions[static_cast<size_t>(j)])] = 1;
            }
        }

        i64 forcedMissingRows = 0;
        for (const PlanSegment& segment : plan) {
            if (segment.kind == SegKind::Missing) forcedMissingRows += segment.end - segment.begin;
        }
        const f64 forcedFraction = static_cast<f64>(forcedMissingRows) / static_cast<f64>(config.length);
        f64 extraMissingProbability = 0.0;
        if (config.missingRate > forcedFraction) {
            extraMissingProbability = (config.missingRate - forcedFraction) / (1.0 - forcedFraction);
            extraMissingProbability = std::min(0.95, std::max(0.0, extraMissingProbability));
        }

        out << "@point id=" << pointId
            << " n=" << config.length
            << " time_unit=ns"
            << " time_start=1765000000000000000"
            << " time_step_ns=1000000"
            << " seed=" << (config.seed + static_cast<u64>(point) * 0x9e3779b97f4a7c15ULL) << "\n";
        for (size_t s = 0; s < plan.size(); ++s) {
            out << "@segment id=" << plan[s].id
                << " begin=" << plan[s].begin
                << " end=" << plan[s].end
                << " kind=" << kindName(plan[s].kind) << "\n";
        }
        out << "@rows\n";

        const f64 basePeriod = 0.0120 + 0.00065 * static_cast<f64>(point) +
                                0.00010 * std::sin(static_cast<f64>(point + 1) * 1.7);
        size_t planCursor = 0;
        for (i64 i = 0; i < config.length; ++i) {
            while (planCursor + 1 < plan.size() && i >= plan[planCursor].end) ++planCursor;
            const PlanSegment& segment = plan[planCursor];
            const bool spikeRow = isSpike[static_cast<size_t>(i)] != 0;
            const bool forcedMissing = segment.kind == SegKind::Missing;
            const bool randomMissing = !forcedMissing && !spikeRow && randomUnit(rng) < extraMissingProbability;
            const bool missing = forcedMissing || randomMissing;
            const f64 t = static_cast<f64>(i);
            f64 value = basePeriod
                      + 0.00115 * std::sin(2.0 * piConstant * t / 37.0 + 0.37 * piConstant)
                      + 0.00035 * std::sin(2.0 * piConstant * t / 4999.0 + 1.3)
                      + 0.00022 * normalNoise(rng);
            if (segment.kind == SegKind::Spike) {
                value = basePeriod * 1.06
                      + 0.00090 * std::sin(2.0 * piConstant * t / 53.0)
                      + 0.00030 * normalNoise(rng);
            }
            if (spikeRow) {
                value = basePeriod * (8.0 + 4.0 * randomUnit(rng)) + 0.00005 * normalNoise(rng);
            }
            const i64 timestampNs = 1765000000000000000LL + i * 1000000LL;
            out << i << ' ' << timestampNs << ' ' << f17(value) << ' ' << (missing ? 1 : 0) << '\n';
        }
        out << "@endpoint\n";
    }
    out << "@enddataset\n";
    out.close();
    if (!out) throw std::runtime_error("failed writing generated input: " + config.path);

    std::ofstream manifest(config.path + ".manifest", std::ios::trunc);
    manifest << "dataset=" << config.datasetId << "\n";
    manifest << "format=VIBTEXT/1\n";
    manifest << "points=" << config.pointCount << "\n";
    manifest << "length=" << config.length << "\n";
    manifest << "missing_rate=" << f17(config.missingRate) << "\n";
    manifest << "spike_rate=" << f17(config.spikeRate) << "\n";
    manifest << "seed=" << config.seed << "\n";
    manifest << "point_ids=";
    for (int p = 0; p < config.pointCount; ++p) {
        if (p) manifest << ',';
        manifest << 'P' << leftPad3(p + 1);
    }
    manifest << "\n";
}

inline void writeSpecialPoint(const std::string& path, const std::string& pointId, i64 n,
                              const std::string& mode, u64 seed) {
    ensureParentDir(path);
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) throw std::runtime_error("cannot create special input: " + path);
    out << "# VIBTEXT/1 boundary fixture\n";
    out << "@dataset id=" << mode << " points=1 length=" << n << " seed=" << seed << "\n";
    out << "@point id=" << pointId << " n=" << n << " time_unit=ns"
           " time_start=1765000000000000000 time_step_ns=1000000 seed=" << seed << "\n";

    if (mode == "zero_segment") {
        const i64 third = n / 3;
        const i64 second = 2 * third;
        out << "@segment id=Z01 begin=0 end=" << third << " kind=stable\n";
        out << "@segment id=Z02 begin=" << third << " end=" << second << " kind=zero\n";
        out << "@segment id=Z03 begin=" << second << " end=" << n << " kind=stable\n";
        out << "@rows\n";
        std::mt19937_64 rng(seed);
        std::normal_distribution<f64> noise(0.0, 1.0);
        const f64 pi = std::acos(-1.0);
        for (i64 i = 0; i < n; ++i) {
            f64 value = 0.015 + 0.0010 * std::sin(2.0 * pi * i / 31.0) + 0.0002 * noise(rng);
            int missing = 0;
            if (i >= third && i < second) {
                value = 0.0;
            } else if (i >= second) {
                value = 0.016 + 0.0008 * std::sin(2.0 * pi * i / 41.0) + 0.00025 * noise(rng);
            }
            out << i << ' ' << 1765000000000000000LL + i * 1000000LL
                << ' ' << f17(value) << ' ' << missing << '\n';
        }
    } else {
        std::string kind = "stable";
        if (mode == "zero_point") kind = "zero";
        if (mode == "all_missing") kind = "missing";
        out << "@segment id=B01 begin=0 end=" << n << " kind=" << kind << "\n";
        out << "@rows\n";
        for (i64 i = 0; i < n; ++i) {
            f64 value = 0.0;
            int missing = 0;
            if (mode == "constant_point") value = 3.14159265358979323846;
            if (mode == "single_point") value = 0.0123456789012345;
            if (mode == "zero_point") value = 0.0;
            if (mode == "all_missing") {
                value = 0.0;
                missing = 1;
            }
            out << i << ' ' << 1765000000000000000LL + i * 1000000LL
                << ' ' << f17(value) << ' ' << missing << '\n';
        }
    }
    out << "@endpoint\n@enddataset\n";
    out.close();
    if (!out) throw std::runtime_error("failed writing special input: " + path);
}

inline void generateBoundaryFixtures(const std::string& directory) {
    ensureDir(directory);
    writeSpecialPoint(directory + "/zero_point.vib.txt", "B-ZERO-POINT", 20000, "zero_point", 7001);
    writeSpecialPoint(directory + "/constant_point.vib.txt", "B-CONSTANT", 20000, "constant_point", 7002);
    writeSpecialPoint(directory + "/single_point.vib.txt", "B-SINGLE", 1, "single_point", 7003);
    writeSpecialPoint(directory + "/all_missing.vib.txt", "B-ALL-MISSING", 20000, "all_missing", 7004);
    writeSpecialPoint(directory + "/zero_segment.vib.txt", "B-ZERO-SEGMENT", 30000, "zero_segment", 7005);
}

} // namespace vib
