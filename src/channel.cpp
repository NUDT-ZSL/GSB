#include "channel.hpp"
#include "json.hpp"

#include <algorithm>
#include <atomic>
#include <cmath>
#include <chrono>
#include <charconv>
#include <condition_variable>
#include <functional>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <mutex>
#include <set>
#include <sstream>
#include <stdexcept>
#include <thread>
#include <unordered_map>

#include <sys/resource.h>

namespace gsb {

using gsbjson::Value;

uint64_t fnv1a64(const void* data, size_t len, uint64_t seed) {
    const unsigned char* p = static_cast<const unsigned char*>(data);
    uint64_t h = seed;
    for (size_t i = 0; i < len; ++i) {
        h ^= p[i];
        h *= 1099511628211ull;
    }
    return h;
}

uint64_t fnv1a64Str(const std::string& s, uint64_t seed) {
    return fnv1a64(s.data(), s.size(), seed);
}

namespace {

std::string readFile(const std::string& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) throw std::runtime_error("cannot open file: " + path);
    std::ostringstream ss;
    ss << in.rdbuf();
    return ss.str();
}

int64_t parseI64(const std::string& s) {
    if (s.empty()) return 0;
    return std::strtoll(s.c_str(), nullptr, 10);
}

// Allocation-free signed integer reader for tab-delimited point lines.
int64_t readIntAdvance(const char*& p) {
    while (*p == ' ' || *p == '\t' || *p == '\r') ++p;
    bool negative = false;
    if (*p == '-') { negative = true; ++p; }
    int64_t value = 0;
    while (*p >= '0' && *p <= '9') {
        value = value * 10 + (*p - '0');
        ++p;
    }
    return negative ? -value : value;
}

void appendInt(std::string& out, int64_t value) {
    char buffer[24];
    auto result = std::to_chars(buffer, buffer + sizeof(buffer), value);
    out.append(buffer, result.ptr - buffer);
}

std::vector<std::string> splitTabs(const std::string& line) {
    std::vector<std::string> out;
    size_t start = 0;
    while (true) {
        size_t pos = line.find('\t', start);
        if (pos == std::string::npos) {
            out.push_back(line.substr(start));
            break;
        }
        out.push_back(line.substr(start, pos - start));
        start = pos + 1;
    }
    return out;
}

std::vector<std::string> splitChar(const std::string& s, char sep) {
    std::vector<std::string> out;
    size_t start = 0;
    while (true) {
        size_t pos = s.find(sep, start);
        if (pos == std::string::npos) {
            out.push_back(s.substr(start));
            break;
        }
        out.push_back(s.substr(start, pos - start));
        start = pos + 1;
    }
    return out;
}

std::vector<Vertex> parseVertices(const std::string& encoded) {
    std::vector<Vertex> verts;
    for (const auto& token : splitChar(encoded, ';')) {
        if (token.empty()) continue;
        auto xy = splitChar(token, ',');
        if (xy.size() < 2) throw std::runtime_error("bad vertex encoding: " + token);
        verts.push_back({parseI64(xy[0]), parseI64(xy[1])});
    }
    return verts;
}

struct PairHash {
    size_t operator()(const std::pair<int64_t, int64_t>& p) const noexcept {
        uint64_t h = static_cast<uint64_t>(p.first);
        h ^= static_cast<uint64_t>(p.second) + 0x9e3779b97f4a7c15ull + (h << 6) + (h >> 2);
        h ^= h >> 33;
        h *= 0xff51afd7ed558ccdull;
        h ^= h >> 33;
        return static_cast<size_t>(h);
    }
};

struct CEdge {
    int64_t x1 = 0, y1 = 0, x2 = 0, y2 = 0;
    int64_t minx = 0, maxx = 0, miny = 0, maxy = 0;
    int32_t local = 0;
};

struct CPoly {
    int64_t pid = 0;
    int64_t rid = 0;
    std::vector<Vertex> vertices;
    std::vector<CEdge> edges;
    int64_t minx = 0, maxx = 0, miny = 0, maxy = 0;
    int64_t y0 = 0, yCell = 1;
    int yRows = 1;
    std::vector<std::vector<int32_t>> yBuckets;
    std::unordered_set<std::pair<int64_t, int64_t>, PairHash> repeatedCoords;
};

struct GEdge {
    int polyIndex = 0;
    int32_t local = 0;
    CEdge edge;
};

struct Scratch {
    std::vector<int32_t> contactUids;
    std::vector<int> candidatePolys;
    std::vector<int8_t> parity;
    std::vector<int> touched;
    std::vector<EdgeRef> rayRefs;
    std::vector<int64_t> candidateRegions;
    std::vector<int32_t> groupLocals;
};

inline bool onSegment(const CEdge& e, const Point& p) {
    __int128 cr = static_cast<__int128>(e.x2 - e.x1) * (p.y - e.y1)
                - static_cast<__int128>(e.y2 - e.y1) * (p.x - e.x1);
    if (cr != 0) return false;
    return p.x >= e.minx && p.x <= e.maxx && p.y >= e.miny && p.y <= e.maxy;
}

inline bool edgesAdjacent(int32_t a, int32_t b, int n) {
    if (a == b) return true;
    return (a + 1) % n == b || (b + 1) % n == a;
}

class Engine {
public:
    struct WorkerState {
        Scratch scratch;
        std::vector<EdgeRef> arena;
        std::string json;
        uint64_t checksum = 0;
    };
    Engine(const Bundle& bundle, int threads) : b_(bundle), threads_(threads > 0 ? threads : 1) {
        build();
    }
    ~Engine() { stopPool(); }

    void run(const std::vector<Point>& points, std::vector<Result>& results,
             std::vector<EdgeRef>& arena) {
        const size_t n = points.size();
        results.assign(n, Result{});
        arena.clear();
        if (n == 0) return;
        int workers = threads_;
        if (workers > 1 && n < 40000) workers = 1;
        if (workers <= 1) {
            Scratch& sc = singleScratch_;
            sc.parity.assign(polys_.size(), 0);
            for (size_t i = 0; i < n; ++i)
                classify(points[i], results[i], arena, sc);
            return;
        }
        ensurePool(workers);
        for (auto& ws : workerStates_) ws.arena.clear();
        size_t chunk = (n + static_cast<size_t>(workers) - 1) / workers;
        {
            std::unique_lock<std::mutex> lock(poolMutex_);
            job_ = [&, chunk, workers](int t) {
                size_t lo = static_cast<size_t>(t) * chunk;
                size_t hi = std::min(n, lo + chunk);
                WorkerState& ws = workerStates_[t];
                ws.scratch.parity.assign(polys_.size(), 0);
                for (size_t i = lo; i < hi; ++i)
                    classify(points[i], results[i], ws.arena, ws.scratch);
            };
            pending_ = workers;
            ++generation_;
        }
        cvJob_.notify_all();
        {
            std::unique_lock<std::mutex> lock(poolMutex_);
            cvDone_.wait(lock, [&] { return pending_ == 0; });
        }
        for (int t = 0; t < workers; ++t) {
            size_t lo = static_cast<size_t>(t) * chunk;
            size_t hi = std::min(n, lo + chunk);
            uint32_t base = static_cast<uint32_t>(arena.size());
            arena.insert(arena.end(), workerStates_[t].arena.begin(), workerStates_[t].arena.end());
            for (size_t i = lo; i < hi; ++i)
                if (results[i].count != 0) results[i].begin += base;
        }
    }

    int polygonCount() const { return static_cast<int>(polys_.size()); }
    int edgeCount() const { return static_cast<int>(gedges_.size()); }

    // Classify a contiguous point range and render JSONL in bounded
    // sub-chunks. When retainJson is set the full range text accumulates in
    // fullJson (used by the ordered file writer); otherwise only a streaming
    // checksum is kept (used by the continuous benchmark).
    void processRangeRender(const std::vector<Point>& points, size_t lo, size_t hi,
                            WorkerState& ws, bool retainJson, bool formatJson,
                            uint64_t& checksumOut) {
        ws.scratch.parity.assign(polys_.size(), 0);
        ws.arena.clear();
        constexpr size_t kSub = 4096;
        Result result;
        uint64_t cs = 0xcbf29ce484222325ull;
        std::string sub;
        sub.reserve(kSub * 96);
        for (size_t begin = lo; begin < hi;) {
            size_t end = std::min(hi, begin + kSub);
            sub.clear();
            // Evidence refs are rendered immediately inside this sub-chunk;
            // reuse one bounded arena instead of retaining the whole range.
            ws.arena.clear();
            for (size_t i = begin; i < end; ++i) {
                classify(points[i], result, ws.arena, ws.scratch);
                if (formatJson) {
                    appendDecisionJson(sub, points[i].id, result, ws.arena);
                    sub.push_back('\n');
                } else {
                    cs ^= static_cast<uint64_t>(result.regionId) * 0x9e3779b97f4a7c15ull
                        + static_cast<uint64_t>(result.flags) * 131u
                        + static_cast<uint64_t>(result.count) + points[i].id;
                }
            }
            if (formatJson) {
                cs = fnv1a64(sub.data(), sub.size(), cs);
                if (retainJson) ws.json.append(sub);
            }
            begin = end;
        }
        checksumOut = cs;
    }

    // One continuous-review batch: parallel classification plus parallel
    // JSON rendering, reusing persistent worker state across batches.
    uint64_t benchProcess(const std::vector<Point>& points, bool formatJson) {
        const size_t n = points.size();
        if (n == 0) return 0;
        int workers = threads_;
        if (workers > 1 && n < 40000) workers = 1;
        if (workers <= 1) {
            WorkerState ws;
            uint64_t cs = 0;
            processRangeRender(points, 0, n, ws, false, formatJson, cs);
            return cs;
        }
        ensurePool(workers);
        for (auto& ws : workerStates_) {
            ws.arena.clear();
            ws.json.clear();
            ws.checksum = 0;
        }
        size_t chunk = (n + static_cast<size_t>(workers) - 1) / workers;
        {
            std::unique_lock<std::mutex> lock(poolMutex_);
            job_ = [&, chunk, workers](int t) {
                size_t lo = static_cast<size_t>(t) * chunk;
                size_t hi = std::min(n, lo + chunk);
                uint64_t cs = 0;
                processRangeRender(points, lo, hi, workerStates_[t], false, formatJson, cs);
                workerStates_[t].checksum = cs;
            };
            pending_ = workers;
            ++generation_;
        }
        cvJob_.notify_all();
        {
            std::unique_lock<std::mutex> lock(poolMutex_);
            cvDone_.wait(lock, [&] { return pending_ == 0; });
        }
        uint64_t combined = 0;
        for (int t = 0; t < workers; ++t) combined ^= workerStates_[t].checksum;
        return combined;
    }

    // Parallel classify + render directly to an ordered JSONL file.
    void renderToFile(const std::vector<Point>& points, const std::string& path) {
        const size_t n = points.size();
        std::ofstream out(path, std::ios::binary | std::ios::trunc);
        if (!out) throw std::runtime_error("cannot write output: " + path);
        int workers = threads_;
        if (workers > 1 && n < 40000) workers = 1;
        if (workers <= 1) {
            WorkerState ws;
            uint64_t cs = 0;
            processRangeRender(points, 0, n, ws, true, true, cs);
            out << ws.json;
            return;
        }
        ensurePool(workers);
        for (auto& ws : workerStates_) {
            ws.arena.clear();
            ws.json.clear();
        }
        size_t chunk = (n + static_cast<size_t>(workers) - 1) / workers;
        {
            std::unique_lock<std::mutex> lock(poolMutex_);
            job_ = [&, chunk, workers](int t) {
                size_t lo = static_cast<size_t>(t) * chunk;
                size_t hi = std::min(n, lo + chunk);
                uint64_t cs = 0;
                processRangeRender(points, lo, hi, workerStates_[t], true, true, cs);
            };
            pending_ = workers;
            ++generation_;
        }
        cvJob_.notify_all();
        {
            std::unique_lock<std::mutex> lock(poolMutex_);
            cvDone_.wait(lock, [&] { return pending_ == 0; });
        }
        for (int t = 0; t < workers; ++t) {
            out << workerStates_[t].json;
            workerStates_[t].json.clear();
        }
    }

private:
    const Bundle& b_;
    int threads_;
    Scratch singleScratch_;
    std::vector<WorkerState> workerStates_;
    std::vector<std::thread> poolThreads_;
    std::mutex poolMutex_;
    std::condition_variable cvJob_, cvDone_;
    std::function<void(int)> job_;
    int pending_ = 0;
    uint64_t generation_ = 0;
    std::vector<uint64_t> seenGeneration_;
    bool poolStop_ = false;

    void poolLoop(int id) {
        for (;;) {
            std::unique_lock<std::mutex> lock(poolMutex_);
            cvJob_.wait(lock, [&] {
                return poolStop_ || generation_ != seenGeneration_[id];
            });
            if (poolStop_) return;
            seenGeneration_[id] = generation_;
            std::function<void(int)> fn = job_;
            lock.unlock();
            fn(id);
            std::lock_guard<std::mutex> doneLock(poolMutex_);
            if (--pending_ == 0) cvDone_.notify_one();
        }
    }

    void ensurePool(int workers) {
        if (static_cast<int>(poolThreads_.size()) == workers) return;
        stopPool();
        poolStop_ = false;
        workerStates_.assign(workers, WorkerState{});
        seenGeneration_.assign(workers, 0);
        poolThreads_.clear();
        for (int t = 0; t < workers; ++t)
            poolThreads_.emplace_back([this, t] { poolLoop(t); });
    }

    void stopPool() {
        {
            std::lock_guard<std::mutex> lock(poolMutex_);
            poolStop_ = true;
        }
        cvJob_.notify_all();
        for (auto& th : poolThreads_)
            if (th.joinable()) th.join();
        poolThreads_.clear();
    }
    std::vector<CPoly> polys_;
    std::vector<GEdge> gedges_;
    int64_t originX_ = 0, originY_ = 0, cell_ = 1;
    int cols_ = 0, rows_ = 0;
    std::vector<std::vector<int32_t>> edgeGrid_;
    std::vector<std::vector<int32_t>> polyGrid_;

    int cellX(int64_t x) const {
        int c = static_cast<int>((x - originX_) / cell_);
        return std::max(0, std::min(cols_ - 1, c));
    }
    int cellY(int64_t y) const {
        int r = static_cast<int>((y - originY_) / cell_);
        return std::max(0, std::min(rows_ - 1, r));
    }

    void build() {
        polys_.reserve(b_.polygons.size());
        for (const auto& pi : b_.polygons) {
            CPoly q;
            q.pid = pi.pid;
            auto it = b_.regionOf.find(pi.pid);
            if (it == b_.regionOf.end())
                throw std::runtime_error("polygon " + std::to_string(pi.pid) + " has no region mapping");
            q.rid = it->second;
            q.vertices = pi.vertices;
            int n = static_cast<int>(q.vertices.size());
            if (n < 3) throw std::runtime_error("polygon " + std::to_string(pi.pid) + " has fewer than 3 vertices");
            std::unordered_map<std::pair<int64_t, int64_t>, int, PairHash> coordCount;
            q.minx = q.maxx = q.vertices[0].x;
            q.miny = q.maxy = q.vertices[0].y;
            for (const auto& v : q.vertices) {
                ++coordCount[{v.x, v.y}];
                q.minx = std::min(q.minx, v.x);
                q.maxx = std::max(q.maxx, v.x);
                q.miny = std::min(q.miny, v.y);
                q.maxy = std::max(q.maxy, v.y);
            }
            for (const auto& kv : coordCount)
                if (kv.second >= 2) q.repeatedCoords.insert(kv.first);
            q.edges.reserve(n);
            for (int i = 0; i < n; ++i) {
                const Vertex& a = q.vertices[i];
                const Vertex& c = q.vertices[(i + 1) % n];
                CEdge e;
                e.x1 = a.x; e.y1 = a.y; e.x2 = c.x; e.y2 = c.y;
                e.minx = std::min(e.x1, e.x2); e.maxx = std::max(e.x1, e.x2);
                e.miny = std::min(e.y1, e.y2); e.maxy = std::max(e.y1, e.y2);
                e.local = i;
                q.edges.push_back(e);
            }
            int64_t ySpan = q.maxy - q.miny;
            q.y0 = q.miny;
            q.yCell = std::max<int64_t>(1, ySpan / 64);
            q.yRows = static_cast<int>(ySpan / q.yCell) + 2;
            q.yBuckets.assign(q.yRows, {});
            for (const CEdge& e : q.edges) {
                if (e.y1 == e.y2) continue; // horizontal edges never cross the ray
                int c0 = static_cast<int>((std::min(e.y1, e.y2) - q.y0) / q.yCell);
                int c1 = static_cast<int>((std::max(e.y1, e.y2) - q.y0) / q.yCell);
                c0 = std::max(0, std::min(q.yRows - 1, c0));
                c1 = std::max(0, std::min(q.yRows - 1, c1));
                int32_t local = e.local;
                for (int c = c0; c <= c1; ++c) q.yBuckets[c].push_back(local);
            }
            polys_.push_back(std::move(q));
        }

        if (polys_.empty()) {
            originX_ = originY_ = 0;
            cell_ = 1;
            cols_ = rows_ = 0;
            return;
        }
        int64_t gx0 = polys_[0].minx, gx1 = polys_[0].maxx;
        int64_t gy0 = polys_[0].miny, gy1 = polys_[0].maxy;
        for (const CPoly& q : polys_) {
            gx0 = std::min(gx0, q.minx); gx1 = std::max(gx1, q.maxx);
            gy0 = std::min(gy0, q.miny); gy1 = std::max(gy1, q.maxy);
        }
        originX_ = gx0; originY_ = gy0;
        int64_t span = std::max(gx1 - gx0, gy1 - gy0);
        cell_ = std::max<int64_t>(1, span / 256);
        cols_ = static_cast<int>((gx1 - gx0) / cell_) + 2;
        rows_ = static_cast<int>((gy1 - gy0) / cell_) + 2;
        edgeGrid_.assign(static_cast<size_t>(cols_) * rows_, {});
        polyGrid_.assign(static_cast<size_t>(cols_) * rows_, {});

        gedges_.reserve(0);
        for (int pi = 0; pi < static_cast<int>(polys_.size()); ++pi) {
            CPoly& q = polys_[pi];
            int pc0 = cellX(q.minx), pc1 = cellX(q.maxx);
            int pr0 = cellY(q.miny), pr1 = cellY(q.maxy);
            for (int r = pr0; r <= pr1; ++r)
                for (int c = pc0; c <= pc1; ++c)
                    polyGrid_[static_cast<size_t>(r) * cols_ + c].push_back(pi);
            for (const CEdge& e : q.edges) {
                int uid = static_cast<int>(gedges_.size());
                gedges_.push_back({pi, e.local, e});
                int ec0 = cellX(e.minx), ec1 = cellX(e.maxx);
                int er0 = cellY(e.miny), er1 = cellY(e.maxy);
                for (int r = er0; r <= er1; ++r)
                    for (int c = ec0; c <= ec1; ++c)
                        edgeGrid_[static_cast<size_t>(r) * cols_ + c].push_back(static_cast<int32_t>(uid));
            }
        }
    }

    void classify(const Point& p, Result& r, std::vector<EdgeRef>& arena, Scratch& sc) {
        r.pointId = p.id;
        r.regionId = 0;
        r.flags = 0;
        r.begin = static_cast<uint32_t>(arena.size());
        r.count = 0;
        sc.contactUids.clear();
        sc.candidatePolys.clear();
        sc.touched.clear();
        sc.rayRefs.clear();
        sc.candidateRegions.clear();
        sc.groupLocals.clear();

        if (cols_ > 0 && rows_ > 0) {
            const auto& bucket = edgeGrid_[static_cast<size_t>(cellY(p.y)) * cols_ + cellX(p.x)];
            for (int32_t uid : bucket) {
                if (onSegment(gedges_[uid].edge, p)) sc.contactUids.push_back(uid);
            }
            const auto& pbucket = polyGrid_[static_cast<size_t>(cellY(p.y)) * cols_ + cellX(p.x)];
            for (int pi : pbucket) sc.candidatePolys.push_back(pi);
        }

        // Deterministic order for evidence and stable aggregation.
        std::sort(sc.contactUids.begin(), sc.contactUids.end(), [&](int32_t u1, int32_t u2) {
            const GEdge& a = gedges_[u1];
            const GEdge& c = gedges_[u2];
            int64_t pa = polys_[a.polyIndex].pid;
            int64_t pc = polys_[c.polyIndex].pid;
            if (pa != pc) return pa < pc;
            return a.local < c.local;
        });

        // Ray-cast parity per polygon (half-open vertex rule, exact signs).
        for (int pi : sc.candidatePolys) {
            const CPoly& q = polys_[pi];
            if (p.y < q.miny || p.y > q.maxy) continue;
            if (p.x > q.maxx) continue; // ray toward +x cannot hit anything east of bbox
            int ry = static_cast<int>((p.y - q.y0) / q.yCell);
            ry = std::max(0, std::min(q.yRows - 1, ry));
            size_t rayMark = sc.rayRefs.size();
            int parity = 0;
            for (int32_t le : q.yBuckets[ry]) {
                const CEdge& e = q.edges[le];
                if ((e.y1 > p.y) == (e.y2 > p.y)) continue;
                __int128 cr = static_cast<__int128>(e.x2 - e.x1) * (p.y - e.y1)
                            - static_cast<__int128>(e.y2 - e.y1) * (p.x - e.x1);
                bool crossesRight = (cr > 0 && e.y2 > e.y1) || (cr < 0 && e.y2 < e.y1);
                if (crossesRight) {
                    parity ^= 1;
                    sc.rayRefs.push_back({q.pid, le, 1});
                }
            }
            if (parity) {
                sc.parity[pi] = 1;
                sc.touched.push_back(pi);
                sc.candidateRegions.push_back(q.rid);
            } else {
                sc.rayRefs.resize(rayMark);
            }
        }
        for (int pi : sc.touched) sc.parity[pi] = 0;

        bool selfContact = false;
        size_t contactBegin = arena.size();
        // Emit contact evidence grouped by polygon (contactUids is pid-sorted).
        for (size_t k = 0; k < sc.contactUids.size();) {
            int pi = gedges_[sc.contactUids[k]].polyIndex;
            const CPoly& q = polys_[pi];
            size_t j = k;
            sc.groupLocals.clear();
            while (j < sc.contactUids.size() && gedges_[sc.contactUids[j]].polyIndex == pi) {
                int32_t local = gedges_[sc.contactUids[j]].local;
                sc.groupLocals.push_back(local);
                arena.push_back({q.pid, local, 0});
                ++j;
            }
            sc.candidateRegions.push_back(q.rid);
            if (q.repeatedCoords.find({p.x, p.y}) != q.repeatedCoords.end())
                selfContact = true;
            int n = static_cast<int>(q.vertices.size());
            for (size_t a = 0; a < sc.groupLocals.size() && !selfContact; ++a) {
                for (size_t c = a + 1; c < sc.groupLocals.size(); ++c) {
                    if (!edgesAdjacent(sc.groupLocals[a], sc.groupLocals[c], n)) {
                        selfContact = true;
                        break;
                    }
                }
            }
            if (sc.groupLocals.size() >= 3) selfContact = true;
            k = j;
        }

        std::sort(sc.candidateRegions.begin(), sc.candidateRegions.end());
        sc.candidateRegions.erase(std::unique(sc.candidateRegions.begin(), sc.candidateRegions.end()),
                                   sc.candidateRegions.end());
        bool hasContact = !sc.contactUids.empty();
        bool multiRegion = sc.candidateRegions.size() >= 2;
        if (sc.candidateRegions.empty()) {
            r.begin = 0;
            r.count = 0;
            return;
        }
        r.regionId = sc.candidateRegions.front(); // deterministic min region id
        uint32_t flags = 0;
        if (hasContact) flags |= F_R_BOUNDARY;
        if (selfContact) flags |= F_R_SELF_CONTACT;
        if (multiRegion) flags |= F_R_MULTI_REGION;
        if (hasContact || multiRegion) flags |= F_REVIEW;
        r.flags = flags;
        if (hasContact) {
            r.begin = static_cast<uint32_t>(contactBegin);
            r.count = static_cast<uint32_t>(sc.contactUids.size());
        } else if (multiRegion && !sc.rayRefs.empty()) {
            std::sort(sc.rayRefs.begin(), sc.rayRefs.end(), [](const EdgeRef& a, const EdgeRef& c) {
                if (a.pid != c.pid) return a.pid < c.pid;
                return a.edgeIndex < c.edgeIndex;
            });
            r.begin = static_cast<uint32_t>(arena.size());
            for (const EdgeRef& ref : sc.rayRefs) arena.push_back(ref);
            r.count = static_cast<uint32_t>(sc.rayRefs.size());
        } else {
            r.begin = 0;
            r.count = 0;
        }
    }
};

std::string jsonEscape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (char c : s) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default: out.push_back(c); break;
        }
    }
    return out;
}

} // namespace

const Cut* Bundle::findCut(const std::string& id) const {
    for (const Cut& c : cuts)
        if (c.id == id) return &c;
    return nullptr;
}

Bundle loadBundle(const std::string& dir, bool loadPoints) {
    Bundle b;
    b.dir = dir;
    auto loadTsvRows = [&](const std::string& name) {
        std::vector<std::vector<std::string>> rows;
        std::string text = readFile(dir + "/" + name);
        std::istringstream ss(text);
        std::string line;
        while (std::getline(ss, line)) {
            if (!line.empty() && line.back() == '\r') line.pop_back();
            if (line.empty() || line[0] == '#') continue;
            rows.push_back(splitTabs(line));
        }
        return rows;
    };

    for (const auto& row : loadTsvRows("regions.tsv")) {
        if (row.size() < 2) continue;
        RegionRow r;
        r.id = parseI64(row[0]);
        r.zoneType = row.size() > 1 ? row[1] : "";
        r.name = row.size() > 2 ? row[2] : "";
        b.regions.push_back(std::move(r));
    }
    for (const auto& row : loadTsvRows("polygon_region.tsv")) {
        if (row.size() < 2) continue;
        int64_t pid = parseI64(row[0]);
        int64_t rid = parseI64(row[1]);
        b.polygonRegionRows.emplace_back(pid, rid);
        b.regionOf[pid] = rid;
    }
    for (const auto& row : loadTsvRows("polygons.tsv")) {
        if (row.size() < 3) continue;
        PolygonInput p;
        p.pid = parseI64(row[0]);
        p.vertices = parseVertices(row[2]);
        if (p.vertices.size() < 3)
            throw std::runtime_error("polygon " + std::to_string(p.pid) + " vertex count < 3");
        b.polygons.push_back(std::move(p));
    }
    if (loadPoints) {
        std::ifstream pin(dir + "/points.tsv", std::ios::binary);
        if (!pin) throw std::runtime_error("cannot open points.tsv in " + dir);
        std::string line;
        b.points.reserve(1 << 20);
        while (std::getline(pin, line)) {
            if (!line.empty() && line.back() == '\r') line.pop_back();
            if (line.empty() || line[0] == '#') continue;
            Point p;
            const char* cursor = line.c_str();
            p.id = readIntAdvance(cursor);
            p.x = readIntAdvance(cursor);
            p.y = readIntAdvance(cursor);
            b.points.push_back(p);
        }
        b.points.shrink_to_fit();
    }
    std::string cutsPath = dir + "/cuts.json";
    std::ifstream cutsTest(cutsPath);
    if (cutsTest.good()) {
        Value root = gsbjson::parse(readFile(cutsPath));
        if (root.type == Value::Obj) {
            const Value* cuts = root.find("cuts");
            if (cuts && cuts->type == Value::Arr) {
                for (const Value& cv : cuts->arr) {
                    Cut cut;
                    cut.id = cv.at("cut_id").asStr();
                    const Value* sheets = cv.find("sheets");
                    if (sheets && sheets->type == Value::Arr) {
                        for (const Value& sv : sheets->arr) {
                            Sheet s;
                            s.id = sv.at("sheet_id").asStr();
                            const Value* bounds = sv.find("bounds");
                            if (bounds && bounds->type == Value::Arr && bounds->arr.size() == 4) {
                                s.xmin = bounds->arr[0].asInt();
                                s.ymin = bounds->arr[1].asInt();
                                s.xmax = bounds->arr[2].asInt();
                                s.ymax = bounds->arr[3].asInt();
                            }
                            cut.sheets.push_back(std::move(s));
                        }
                    }
                    b.cuts.push_back(std::move(cut));
                }
            }
        }
    }
    return b;
}

void reviewPoints(const Bundle& bundle, const std::vector<Point>& points, int threads,
                  std::vector<Result>& results, std::vector<EdgeRef>& arena) {
    Engine engine(bundle, threads);
    engine.run(points, results, arena);
}

void reviewToJsonlFile(const Bundle& bundle, const std::string& path, int threads) {
    Engine engine(bundle, threads);
    engine.renderToFile(bundle.points, path);
}

void appendDecisionJson(std::string& out, int64_t pointId, const Result& r,
                        const std::vector<EdgeRef>& arena) {
    out += "{\"point_id\":";
    appendInt(out, pointId);
    out += ",\"region_id\":";
    appendInt(out, r.regionId);
    out += ",\"review\":";
    out += (r.flags & F_REVIEW) ? '1' : '0';
    out += ",\"reasons\":[";
    bool first = true;
    auto addReason = [&](const char* name, uint32_t bit) {
        if (r.flags & bit) {
            if (!first) out.push_back(',');
            first = false;
            out += '"';
            out += name;
            out += '"';
        }
    };
    addReason("boundary", F_R_BOUNDARY);
    addReason("self_contact", F_R_SELF_CONTACT);
    addReason("multi_region", F_R_MULTI_REGION);
    out += "],\"boundary_edges\":[";
    for (uint32_t k = 0; k < r.count; ++k) {
        const EdgeRef& e = arena[r.begin + k];
        if (k) out.push_back(',');
        out += "{\"polygon_id\":";
        appendInt(out, e.pid);
        out += ",\"edge_index\":";
        appendInt(out, e.edgeIndex);
        out += ",\"edge_no\":";
        appendInt(out, static_cast<int64_t>(e.edgeIndex) + 1);
        out += ",\"role\":\"";
        out += e.role == 1 ? "ray_cross" : "contact";
        out += "\"}";
    }
    out += "]}";
}

void appendDecisionsJsonl(std::string& out, const std::vector<Point>& points,
                          const std::vector<Result>& results,
                          const std::vector<EdgeRef>& arena) {
    for (size_t i = 0; i < results.size(); ++i) {
        appendDecisionJson(out, points[i].id, results[i], arena);
        out.push_back('\n');
    }
}

void writeDecisionsJsonl(const std::string& path, const std::vector<Point>& points,
                         const std::vector<Result>& results,
                         const std::vector<EdgeRef>& arena) {
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) throw std::runtime_error("cannot write output: " + path);
    constexpr size_t kChunk = 8192;
    std::string buf;
    buf.reserve(kChunk * 96);
    for (size_t begin = 0; begin < results.size(); begin += kChunk) {
        size_t end = std::min(results.size(), begin + kChunk);
        buf.clear();
        for (size_t i = begin; i < end; ++i) {
            appendDecisionJson(buf, points[i].id, results[i], arena);
            buf.push_back('\n');
        }
        out.write(buf.data(), static_cast<std::streamsize>(buf.size()));
    }
}

BenchReport runBenchmark(const Bundle& bundle, int batches, int warmup, int threads,
                         bool serialize, bool streamPoints) {
    BenchReport rep;
    rep.batches = batches;
    rep.warmup = warmup;
    rep.threads = threads > 0 ? threads : static_cast<int>(std::thread::hardware_concurrency());
    rep.pointCount = static_cast<int64_t>(bundle.points.size());
    rep.polygonCount = static_cast<int64_t>(bundle.polygons.size());

    auto now = []() { return std::chrono::steady_clock::now(); };
    auto tLoad0 = now();
    Engine engine(bundle, rep.threads);
    rep.loadSeconds = std::chrono::duration<double>(now() - tLoad0).count();
    rep.edgeCount = engine.edgeCount();

    uint64_t checksum = 0xcbf29ce484222325ull;
    constexpr size_t kStreamChunk = 200000;
    auto runOneBatch = [&](int batchIndex) -> uint64_t {
        if (!streamPoints) {
            rep.pointCount = static_cast<int64_t>(bundle.points.size());
            return engine.benchProcess(bundle.points, serialize);
        }
        std::ifstream in(bundle.dir + "/points.tsv", std::ios::binary);
        if (!in) throw std::runtime_error("bench cannot open points.tsv");
        std::string line;
        std::vector<Point> chunk;
        chunk.reserve(kStreamChunk);
        uint64_t combined = 0;
        int64_t total = 0;
        auto flush = [&]() {
            if (chunk.empty()) return;
            combined ^= engine.benchProcess(chunk, serialize);
            total += static_cast<int64_t>(chunk.size());
            chunk.clear();
        };
        while (std::getline(in, line)) {
            if (!line.empty() && line.back() == '\r') line.pop_back();
            if (line.empty() || line[0] == '#') continue;
            Point p;
            const char* cursor = line.c_str();
            p.id = readIntAdvance(cursor);
            p.x = static_cast<int32_t>(readIntAdvance(cursor));
            p.y = static_cast<int32_t>(readIntAdvance(cursor));
            chunk.push_back(p);
            if (chunk.size() >= kStreamChunk) flush();
        }
        flush();
        rep.pointCount = total;
        (void)batchIndex;
        return combined;
    };
    for (int w = 0; w < warmup; ++w)
        checksum = runOneBatch(w);

    rep.sampleNs.reserve(batches);
    auto wall0 = now();
    for (int b = 0; b < batches; ++b) {
        auto s = now();
        checksum = runOneBatch(b);
        auto e = now();
        rep.sampleNs.push_back(static_cast<long long>(
            std::chrono::duration_cast<std::chrono::nanoseconds>(e - s).count()));
    }
    auto wall1 = now();
    rep.loopSeconds = std::chrono::duration<double>(wall1 - wall0).count();
    rep.throughputBps = batches / rep.loopSeconds;
    rep.checksum = checksum;

    std::vector<long long> sorted = rep.sampleNs;
    std::sort(sorted.begin(), sorted.end());
    auto percentile = [&](double q) -> double {
        if (sorted.empty()) return 0.0;
        size_t idx = static_cast<size_t>(std::ceil(q * sorted.size())) - 1;
        idx = std::min(idx, sorted.size() - 1);
        return sorted[idx] / 1e6;
    };
    rep.p50Ms = percentile(0.50);
    rep.p95Ms = percentile(0.95);
    rep.p99Ms = percentile(0.99);
    rep.maxMs = sorted.empty() ? 0.0 : sorted.back() / 1e6;
    long double sum = 0;
    for (long long v : rep.sampleNs) sum += v;
    rep.meanMs = rep.sampleNs.empty() ? 0.0 : static_cast<double>(sum / rep.sampleNs.size() / 1e6);

    struct rusage ru;
    if (getrusage(RUSAGE_SELF, &ru) == 0) rep.rssKb = ru.ru_maxrss;
    {
        std::ifstream status("/proc/self/status");
        std::string line;
        while (std::getline(status, line)) {
            if (line.rfind("VmHWM:", 0) == 0 || line.rfind("VmRSS:", 0) == 0) {
                long long value = 0;
                const char* p = line.c_str() + 6;
                while (*p && (*p < '0' || *p > '9')) ++p;
                while (*p >= '0' && *p <= '9') { value = value * 10 + (*p - '0'); ++p; }
                if (line.rfind("VmHWM:", 0) == 0) rep.vmHwmKb = value;
                else rep.vmRssKb = value;
            }
        }
    }
    return rep;
}

std::string buildImpactJson(const Bundle& base, const std::string& revisionsPath,
                            const std::string& cutId) {
    Value root = gsbjson::parse(readFile(revisionsPath));
    const Value* batches = root.find("batches");
    if (!batches || batches->type != Value::Arr)
        throw std::runtime_error("revisions.json missing batches array");
    const Cut* cut = base.findCut(cutId);
    if (!cut && !base.cuts.empty()) cut = &base.cuts.front();
    if (!cut) throw std::runtime_error("no cut configuration available for impact report");

    std::string out;
    out += "{\n  \"generated_by\": \"gsb-channel impact\",\n";
    out += "  \"bundle_dir\": \"" + jsonEscape(base.dir) + "\",\n";
    out += "  \"cut_config_id\": \"" + jsonEscape(cut->id) + "\",\n";
    out += "  \"batches\": [";
    bool firstBatch = true;
    for (const Value& bv : batches->arr) {
        std::string bid = bv.at("batch_id").asStr();
        const Value* bcut = bv.find("cut_config_id");
        std::string batchCut = bcut ? bcut->asStr() : cut->id;
        const Cut* activeCut = base.findCut(batchCut);
        if (!activeCut) activeCut = cut;

        std::set<int64_t> affectedRegions;
        std::set<std::string> affectedSheets;
        std::string polysJson;
        bool firstPoly = true;
        const Value* ops = bv.find("ops");
        if (ops && ops->type == Value::Arr) {
            for (const Value& op : ops->arr) {
                std::string kind = op.at("op").asStr();
                int64_t pid = op.at("polygon_id").asInt();
                int64_t rid = 0;
                auto mapIt = base.regionOf.find(pid);
                if (mapIt != base.regionOf.end()) rid = mapIt->second;
                const Value* ridVal = op.find("region_id");
                if (ridVal) rid = ridVal->asInt();
                if (rid == 0) throw std::runtime_error("revision op for polygon " + std::to_string(pid) + " has no region");
                affectedRegions.insert(rid);

                int64_t x0 = 0, y0 = 0, x1 = 0, y1 = 0;
                bool haveBox = false;
                auto includeVerts = [&](const Value* verts) {
                    if (!verts || verts->type != Value::Arr || verts->arr.empty()) return;
                    for (const Value& vv : verts->arr) {
                        if (vv.type != Value::Arr || vv.arr.size() < 2) continue;
                        int64_t x = vv.arr[0].asInt(), y = vv.arr[1].asInt();
                        if (!haveBox) { x0 = x1 = x; y0 = y1 = y; haveBox = true; }
                        else {
                            x0 = std::min(x0, x); x1 = std::max(x1, x);
                            y0 = std::min(y0, y); y1 = std::max(y1, y);
                        }
                    }
                };
                if (kind == "add_polygon") {
                    includeVerts(op.find("vertices"));
                } else if (kind == "delete_polygon") {
                    for (const auto& p : base.polygons) {
                        if (p.pid != pid) continue;
                        for (const auto& v : p.vertices) {
                            if (!haveBox) { x0 = x1 = v.x; y0 = y1 = v.y; haveBox = true; }
                            else {
                                x0 = std::min(x0, v.x); x1 = std::max(x1, v.x);
                                y0 = std::min(y0, v.y); y1 = std::max(y1, v.y);
                            }
                        }
                    }
                } else if (kind == "modify_vertices") {
                    for (const auto& p : base.polygons) {
                        if (p.pid != pid) continue;
                        for (const auto& v : p.vertices) {
                            if (!haveBox) { x0 = x1 = v.x; y0 = y1 = v.y; haveBox = true; }
                            else {
                                x0 = std::min(x0, v.x); x1 = std::max(x1, v.x);
                                y0 = std::min(y0, v.y); y1 = std::max(y1, v.y);
                            }
                        }
                    }
                    includeVerts(op.find("vertices"));
                } else {
                    throw std::runtime_error("unknown revision op: " + kind);
                }
                if (!haveBox) throw std::runtime_error("revision op has no geometry: " + kind + " " + std::to_string(pid));

                for (const Sheet& s : activeCut->sheets) {
                    bool intersects = !(x1 < s.xmin || x0 > s.xmax || y1 < s.ymin || y0 > s.ymax);
                    if (intersects) affectedSheets.insert(s.id);
                }

                if (!firstPoly) polysJson += ",";
                firstPoly = false;
                polysJson += "{\"polygon_id\":" + std::to_string(pid)
                          + ",\"op\":\"" + jsonEscape(kind) + "\""
                          + ",\"region_id\":" + std::to_string(rid) + "}";
            }
        }
        if (!firstBatch) out += ",";
        firstBatch = false;
        out += "\n    {\"batch_id\":\"" + jsonEscape(bid) + "\""
             + ",\"cut_config_id\":\"" + jsonEscape(activeCut->id) + "\""
             + ",\"affected_regions\":[";
        bool firstR = true;
        for (int64_t r : affectedRegions) { if (!firstR) out += ','; firstR = false; out += std::to_string(r); }
        out += "],\"affected_polygons\":[" + polysJson + "]"
             + ",\"affected_sheets\":[";
        bool firstS = true;
        for (const std::string& s : affectedSheets) {
            if (!firstS) out += ',';
            firstS = false;
            out += '"' + jsonEscape(s) + '"';
        }
        out += "]}";
    }
    out += "\n  ]\n}\n";
    return out;
}

int runSelfTest() {
    int failures = 0;
    auto check = [&](bool cond, const std::string& msg) {
        std::printf("[selftest] %s : %s\n", cond ? "PASS" : "FAIL", msg.c_str());
        if (!cond) ++failures;
    };

    auto makeBundle = [&](std::vector<PolygonInput> polys, std::vector<Point> pts) {
        Bundle b;
        b.dir = "<selftest>";
        b.polygons = std::move(polys);
        b.points = std::move(pts);
        for (const auto& p : b.polygons) b.regionOf[p.pid] = p.pid; // rid==pid in tests
        return b;
    };

    // Case 1: clean square.
    {
        PolygonInput sq;
        sq.pid = 1;
        sq.vertices = {{0, 0}, {100, 0}, {100, 100}, {0, 100}};
        Bundle b = makeBundle({sq}, {
            {1, 50, 50}, {2, 200, 50}, {3, 50, 0}, {4, 0, 0}, {5, 50, 100}, {6, 100, 50}
        });
        std::vector<Result> res; std::vector<EdgeRef> arena;
        reviewPoints(b, b.points, 1, res, arena);
        auto byId = [&](int64_t id) -> const Result& {
            for (const auto& r : res) if (r.pointId == id) return r;
            throw std::runtime_error("missing result");
        };
        check(byId(1).regionId == 1 && !(byId(1).flags & F_REVIEW), "square interior assigned, no review");
        check(byId(2).regionId == 0 && !(byId(2).flags & F_REVIEW), "square exterior is region 0");
        const Result& bottom = byId(3);
        check((bottom.flags & F_REVIEW) && (bottom.flags & F_R_BOUNDARY) && bottom.count == 1
                  && arena[bottom.begin].edgeIndex == 0,
              "edge midpoint review with edge 0 evidence");
        const Result& corner = byId(4);
        check((corner.flags & F_REVIEW) && corner.count == 2, "corner touches two closing edges");
        const Result& top = byId(5);
        check(top.count == 1 && arena[top.begin].edgeIndex == 2, "top edge index 2");
        const Result& right = byId(6);
        check(right.count == 1 && arena[right.begin].edgeIndex == 1, "right edge index 1");
    }

    // Case 2: duplicate vertices and a zero-length degenerate edge.
    {
        PolygonInput p;
        p.pid = 2;
        p.vertices = {{0, 0}, {100, 0}, {100, 0}, {100, 100}, {100, 100}, {0, 100}};
        Bundle b = makeBundle({p}, {{1, 50, 50}, {2, 100, 0}, {3, 100, 100}});
        std::vector<Result> res; std::vector<EdgeRef> arena;
        reviewPoints(b, b.points, 1, res, arena);
        auto byId = [&](int64_t id) -> const Result& {
            for (const auto& r : res) if (r.pointId == id) return r;
            throw std::runtime_error("missing result");
        };
        check(byId(1).regionId == 2 && !(byId(1).flags & F_REVIEW), "degenerate ring interior stable");
        const Result& dup = byId(2);
        check((dup.flags & F_R_SELF_CONTACT) && dup.count == 3,
              "duplicate vertex point flagged self-contact with 3 incident edges");
        const Result& dup2 = byId(3);
        check((dup2.flags & F_R_SELF_CONTACT) && dup2.count >= 2, "repeated top-right vertex handled");
    }

    // Case 3: self-touching pinch (two lobes sharing C=(50,50)).
    {
        PolygonInput p;
        p.pid = 3;
        p.vertices = {{50, 50}, {0, 50}, {0, 0}, {50, 0}, {50, 50}, {100, 50}, {100, 100}, {50, 100}};
        Bundle b = makeBundle({p}, {
            {1, 25, 25}, {2, 75, 75}, {3, 25, 75}, {4, 50, 50}, {5, 75, 25}
        });
        std::vector<Result> res; std::vector<EdgeRef> arena;
        reviewPoints(b, b.points, 1, res, arena);
        auto byId = [&](int64_t id) -> const Result& {
            for (const auto& r : res) if (r.pointId == id) return r;
            throw std::runtime_error("missing result");
        };
        check(byId(1).regionId == 3 && !(byId(1).flags & F_REVIEW), "left lobe interior");
        check(byId(2).regionId == 3 && !(byId(2).flags & F_REVIEW), "right lobe interior");
        check(byId(3).regionId == 0, "gap point outside both lobes");
        check(byId(5).regionId == 0, "southeast gap outside");
        const Result& c = byId(4);
        check((c.flags & F_REVIEW) && (c.flags & F_R_SELF_CONTACT) && c.count == 4,
              "pinch contact flagged with four boundary edges");
    }

    // Case 4: two regions with a proper area overlap -> deterministic min region.
    {
        PolygonInput a;
        a.pid = 10;
        a.vertices = {{0, 0}, {100, 0}, {100, 100}, {0, 100}};
        PolygonInput c;
        c.pid = 11;
        c.vertices = {{50, 50}, {150, 50}, {150, 150}, {50, 150}};
        Bundle b = makeBundle({a, c}, {{1, 75, 75}, {2, 50, 50}});
        b.regionOf[10] = 100;
        b.regionOf[11] = 200;
        std::vector<Result> res; std::vector<EdgeRef> arena;
        reviewPoints(b, b.points, 1, res, arena);
        auto byId = [&](int64_t id) -> const Result& {
            for (const auto& r : res) if (r.pointId == id) return r;
            throw std::runtime_error("missing result");
        };
        const Result& overlap = byId(1);
        check(overlap.regionId == 100 && (overlap.flags & F_REVIEW)
                  && (overlap.flags & F_R_MULTI_REGION) && overlap.count > 0,
              "area overlap -> review, min region, ray evidence");
        const Result& shared = byId(2);
        check((shared.flags & F_R_MULTI_REGION) && (shared.flags & F_R_BOUNDARY) && shared.count >= 2,
              "shared corner -> boundary + multi-region evidence");
    }

    std::printf("[selftest] %s (%d failure%s)\n", failures == 0 ? "ALL PASS" : "HAS FAILURES",
                failures, failures == 1 ? "" : "s");
    return failures == 0 ? 0 : 1;
}

} // namespace gsb
