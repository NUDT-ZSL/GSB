#ifndef WASTE_ASSIGN_H
#define WASTE_ASSIGN_H

#include <cstdint>
#include <string>
#include <unordered_map>
#include <vector>

namespace waste {

struct Point {
    std::int64_t x;
    std::int64_t y;
};

struct Ring {
    std::vector<Point> vertices;
};

struct ServiceArea {
    std::string area_id;
    std::string region_id;
    Ring outer;
    std::vector<Ring> holes;
    std::vector<std::string> hole_ids;
};

struct Region {
    std::string region_id;
    std::string name;
};

struct Geometry {
    std::int64_t min_x = 0;
    std::int64_t min_y = 0;
    std::int64_t max_x = 0;
    std::int64_t max_y = 0;
    std::vector<Region> regions;
    std::vector<ServiceArea> areas;
};

enum class KernelMode {
    Indexed,
    Recompute
};

enum class EvidenceCategory {
    Interior,
    OuterEdge,
    OuterVertex,
    SharedEdge,
    SharedVertex,
    HoleEdge,
    HoleVertex,
    Overlap,
    InsideHole,
    OutsideAll
};

struct Assignment {
    bool assigned = false;
    std::string region_id;
    std::string area_id;
    EvidenceCategory category = EvidenceCategory::OutsideAll;
    bool boundary_flag = false;
    std::string boundary_kind = "none";
    std::string boundary_rule = "none";
    std::vector<std::string> boundary_candidates;
    std::string hole_id;
    std::string detail;
};

struct PointKey {
    std::int64_t x;
    std::int64_t y;

    bool operator==(const PointKey& other) const {
        return x == other.x && y == other.y;
    }
};

struct PointKeyHash {
    std::size_t operator()(const PointKey& key) const {
        std::uint64_t h = static_cast<std::uint64_t>(key.x) * 0x9e3779b185ebca87ULL;
        h ^= static_cast<std::uint64_t>(key.y) + 0xc2b2ae3d27d4eb4fULL + (h << 6) + (h >> 2);
        return static_cast<std::size_t>(h);
    }
};

struct ReuseStats {
    bool state_loaded = false;
    bool state_invalidated = false;
    std::uint64_t lookup_count = 0;
    std::uint64_t hit_count = 0;
    std::uint64_t miss_count = 0;
};

class AssignmentCache {
public:
    explicit AssignmentCache(const Geometry* geometry = nullptr) : geometry_(geometry) {}

    void set_geometry(const Geometry* geometry) { geometry_ = geometry; }
    bool load(const std::string& path, const std::string& expected_geometry_fingerprint);
    void save(const std::string& path, const std::string& geometry_fingerprint) const;
    bool find(Point point, Assignment& output, ReuseStats& stats) const;
    void insert(Point point, const Assignment& assignment, std::size_t cap);
    void clear();
    std::size_t size() const { return entries_.size(); }

private:
    struct CachedAssignment {
        std::int32_t area_index = -1;
        std::int32_t hole_area_index = -1;
        std::int32_t hole_index = -1;
        std::uint8_t category = 0;
        std::uint8_t boundary_flag = 0;
        std::uint8_t boundary_kind = 0;
        std::uint8_t boundary_rule = 0;
        std::uint8_t candidate_count = 0;
        std::int32_t candidates[8] = {};
    };

    const Geometry* geometry_ = nullptr;
    std::unordered_map<PointKey, CachedAssignment, PointKeyHash> entries_;
};

class Kernel {
public:
    Kernel(Geometry geometry, KernelMode mode, std::int64_t grid_cell_size);

    Assignment assign(Point point, AssignmentCache* cache = nullptr, ReuseStats* stats = nullptr) const;

    const Geometry& geometry() const { return geometry_; }
    const std::string& geometry_fingerprint() const { return geometry_fingerprint_; }
    KernelMode mode() const { return mode_; }
    std::size_t indexed_candidate_count(Point point) const;

private:
    Geometry geometry_;
    KernelMode mode_;
    std::string geometry_fingerprint_;
    std::int64_t cell_size_;
    std::int64_t grid_w_;
    std::int64_t grid_h_;
    std::vector<std::vector<std::uint32_t>> cells_;
};

Geometry load_geometry(const std::string& path, std::int64_t grid_cell_size = 128);
std::string evidence_category_name(EvidenceCategory category);

}  // namespace waste

#endif
