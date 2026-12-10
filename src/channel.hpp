#pragma once
#include <cstdint>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

namespace gsb {

constexpr uint32_t F_REVIEW = 1u << 0;
constexpr uint32_t F_R_BOUNDARY = 1u << 1;
constexpr uint32_t F_R_SELF_CONTACT = 1u << 2;
constexpr uint32_t F_R_MULTI_REGION = 1u << 3;

struct Point {
    int64_t id = 0;
    // Coordinates are integer 1e-4-degree geographic values; every conforming
    // dataset fits int32 (|coord| < 2.1e9 ~= 214k degrees).
    int32_t x = 0;
    int32_t y = 0;
};

struct Vertex {
    int64_t x = 0;
    int64_t y = 0;
};

struct Sheet {
    std::string id;
    int64_t xmin = 0, ymin = 0, xmax = 0, ymax = 0;
};

struct Cut {
    std::string id;
    std::vector<Sheet> sheets;
};

struct RegionRow {
    int64_t id = 0;
    std::string zoneType;
    std::string name;
};

struct PolygonInput {
    int64_t pid = 0;
    std::vector<Vertex> vertices;
};

struct Bundle {
    std::string dir;
    std::vector<RegionRow> regions;
    std::vector<std::pair<int64_t, int64_t>> polygonRegionRows;
    std::vector<PolygonInput> polygons;
    std::vector<Point> points;
    std::vector<Cut> cuts;
    std::unordered_map<int64_t, int64_t> regionOf;

    const Cut* findCut(const std::string& id) const;
};

struct EdgeRef {
    int64_t pid = 0;
    int32_t edgeIndex = 0; // 0-based original edge index
    uint8_t role = 0;      // 0 = contact (point on segment), 1 = ray crossing
};

struct Result {
    int64_t pointId = 0;
    int64_t regionId = 0;
    uint32_t flags = 0;
    uint32_t begin = 0; // offset into merged edge arena
    uint32_t count = 0;
};

struct BenchReport {
    int batches = 0;
    int warmup = 0;
    int threads = 1;
    int64_t pointCount = 0;
    int64_t polygonCount = 0;
    int64_t edgeCount = 0;
    double loadSeconds = 0.0;
    double loopSeconds = 0.0;
    double throughputBps = 0.0;
    double p50Ms = 0.0, p95Ms = 0.0, p99Ms = 0.0, maxMs = 0.0;
    double meanMs = 0.0;
    long long rssKb = 0;
    long long vmHwmKb = 0; // /proc/self/status VmHWM (KiB)
    long long vmRssKb = 0; // /proc/self/status VmRSS (KiB)
    uint64_t checksum = 0;
    std::vector<long long> sampleNs;
};

Bundle loadBundle(const std::string& dir, bool loadPoints);

// Classify every bundle point in input order; results are aligned with the
// supplied point vector. Edge references are merged into the flat arena and
// Result::begin/count address that arena.
void reviewPoints(const Bundle& bundle, const std::vector<Point>& points, int threads,
                  std::vector<Result>& results, std::vector<EdgeRef>& arena);

// Classify and write decisions JSONL directly with parallel rendering
// (ordered output, bounded per-worker buffering).
void reviewToJsonlFile(const Bundle& bundle, const std::string& path, int threads);

// FNV-1a 64-bit hash used for cut/config fingerprinting and output checksums.
uint64_t fnv1a64(const void* data, size_t len, uint64_t seed = 1469598103934665603ull);
uint64_t fnv1a64Str(const std::string& s, uint64_t seed = 1469598103934665603ull);

// Canonical JSONL rendering of one result row (without trailing newline).
void appendDecisionJson(std::string& out, int64_t pointId, const Result& r,
                         const std::vector<EdgeRef>& arena);

// Append all decision rows (with trailing newlines) for the supplied points.
void appendDecisionsJsonl(std::string& out, const std::vector<Point>& points,
                          const std::vector<Result>& results,
                          const std::vector<EdgeRef>& arena);

// Write decisions JSONL in point order, streaming in bounded chunks.
void writeDecisionsJsonl(const std::string& path, const std::vector<Point>& points,
                         const std::vector<Result>& results,
                         const std::vector<EdgeRef>& arena);

// Run the continuous-batch benchmark in one process. When serialize is false
// only the classification kernel is timed (diagnostic mode).
BenchReport runBenchmark(const Bundle& bundle, int batches, int warmup, int threads,
                         bool serialize = true, bool streamPoints = false);

// Build revision impact JSON for revisions.json against a base bundle.
std::string buildImpactJson(const Bundle& base, const std::string& revisionsPath,
                             const std::string& cutId);

// Small built-in geometric self-check (returns 0 on success, prints failures).
int runSelfTest();

} // namespace gsb
