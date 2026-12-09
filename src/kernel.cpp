#include "waste_assign.h"
#include "json.hpp"

#include <algorithm>
#include <array>
#include <cctype>
#include <fstream>
#include <iomanip>
#include <limits>
#include <map>
#include <set>
#include <sstream>
#include <stdexcept>
#include <tuple>
#include <unordered_set>

namespace waste {
namespace {

using I128 = __int128_t;

I128 orientation(Point a, Point b, Point p) {
    return static_cast<I128>(b.x - a.x) * static_cast<I128>(p.y - a.y) -
           static_cast<I128>(b.y - a.y) * static_cast<I128>(p.x - a.x);
}

bool point_equal(Point a, Point b) {
    return a.x == b.x && a.y == b.y;
}

bool point_on_segment(Point a, Point b, Point p) {
    if (orientation(a, b, p) != 0) {
        return false;
    }
    return std::min(a.x, b.x) <= p.x && p.x <= std::max(a.x, b.x) &&
           std::min(a.y, b.y) <= p.y && p.y <= std::max(a.y, b.y);
}

enum class RingClass { Outside, Inside, Boundary, Vertex };

struct RingResult {
    RingClass kind = RingClass::Outside;
    std::size_t edge_index = 0;
    std::size_t vertex_index = 0;
};

RingResult classify_ring(const Ring& ring, Point p) {
    RingResult result;
    const auto& vertices = ring.vertices;
    if (vertices.size() < 3) {
        return result;
    }
    for (std::size_t i = 0; i < vertices.size(); ++i) {
        if (point_equal(vertices[i], p)) {
            result.kind = RingClass::Vertex;
            result.vertex_index = i;
            result.edge_index = i;
            return result;
        }
    }
    for (std::size_t i = 0; i < vertices.size(); ++i) {
        const Point& a = vertices[i];
        const Point& b = vertices[(i + 1) % vertices.size()];
        if (point_on_segment(a, b, p)) {
            result.kind = RingClass::Boundary;
            result.edge_index = i;
            return result;
        }
    }
    int winding = 0;
    for (std::size_t i = 0; i < vertices.size(); ++i) {
        const Point& a = vertices[i];
        const Point& b = vertices[(i + 1) % vertices.size()];
        if (a.y <= p.y) {
            if (b.y > p.y && orientation(a, b, p) > 0) {
                ++winding;
            }
        } else if (b.y <= p.y && orientation(a, b, p) < 0) {
            --winding;
        }
    }
    result.kind = (winding != 0) ? RingClass::Inside : RingClass::Outside;
    return result;
}

struct BoundaryHit {
    std::uint32_t area_index;
    RingClass ring_kind;
    bool hole;
    std::string hole_id;
};

uint64_t fnv1a_update(uint64_t hash, const std::string& text) {
    for (unsigned char c : text) {
        hash ^= static_cast<uint64_t>(c);
        hash *= 0x100000001b3ULL;
    }
    hash ^= 0x1fULL;
    hash *= 0x100000001b3ULL;
    return hash;
}

std::string fingerprint_geometry(const Geometry& geometry) {
    uint64_t hash = 0xcbf29ce484222325ULL;
    std::ostringstream canonical;
    canonical << "waste-geometry-v1|" << geometry.min_x << ',' << geometry.min_y << ','
              << geometry.max_x << ',' << geometry.max_y << '|';
    hash = fnv1a_update(hash, canonical.str());
    for (const Region& region : geometry.regions) {
        std::ostringstream line;
        line << "R|" << region.region_id << '|' << region.name << '|';
        hash = fnv1a_update(hash, line.str());
    }
    for (const ServiceArea& area : geometry.areas) {
        std::ostringstream line;
        line << "A|" << area.area_id << '|' << area.region_id << "|O";
        for (const Point& p : area.outer.vertices) {
            line << ';' << p.x << ',' << p.y;
        }
        line << '|';
        hash = fnv1a_update(hash, line.str());
        for (std::size_t i = 0; i < area.holes.size(); ++i) {
            std::ostringstream hole;
            hole << "H|" << area.hole_ids[i] << '|';
            for (const Point& p : area.holes[i].vertices) {
                hole << ';' << p.x << ',' << p.y;
            }
            hole << '|';
            hash = fnv1a_update(hash, hole.str());
        }
    }
    std::ostringstream hex;
    hex << std::hex << std::setfill('0') << std::setw(16) << hash;
    return hex.str();
}

std::vector<Point> parse_ring(const json::Value& value, const std::string& context) {
    if (!value.is_array()) {
        throw std::runtime_error(context + " must be an array");
    }
    std::vector<Point> vertices;
    for (const json::Value& item : value.as_array()) {
        if (!item.is_array() || item.as_array().size() != 2) {
            throw std::runtime_error(context + " vertex must be [x,y]");
        }
        vertices.push_back(Point{item.as_array()[0].as_i64(), item.as_array()[1].as_i64()});
    }
    if (vertices.size() < 3) {
        throw std::runtime_error(context + " must have at least 3 vertices");
    }
    return vertices;
}

std::uint8_t category_code(EvidenceCategory category) {
    switch (category) {
        case EvidenceCategory::Interior: return 0;
        case EvidenceCategory::OuterEdge: return 1;
        case EvidenceCategory::OuterVertex: return 2;
        case EvidenceCategory::SharedEdge: return 3;
        case EvidenceCategory::SharedVertex: return 4;
        case EvidenceCategory::HoleEdge: return 5;
        case EvidenceCategory::HoleVertex: return 6;
        case EvidenceCategory::Overlap: return 7;
        case EvidenceCategory::InsideHole: return 8;
        case EvidenceCategory::OutsideAll: return 9;
    }
    return 9;
}

EvidenceCategory category_from_code(int code) {
    switch (code) {
        case 0: return EvidenceCategory::Interior;
        case 1: return EvidenceCategory::OuterEdge;
        case 2: return EvidenceCategory::OuterVertex;
        case 3: return EvidenceCategory::SharedEdge;
        case 4: return EvidenceCategory::SharedVertex;
        case 5: return EvidenceCategory::HoleEdge;
        case 6: return EvidenceCategory::HoleVertex;
        case 7: return EvidenceCategory::Overlap;
        case 8: return EvidenceCategory::InsideHole;
        case 9: return EvidenceCategory::OutsideAll;
        default: throw std::runtime_error("invalid cached evidence category code");
    }
}

std::uint8_t boundary_kind_code(const std::string& name) {
    if (name == "none") return 0;
    if (name == "shared_vertex") return 1;
    if (name == "shared_edge") return 2;
    if (name == "outer_vertex") return 3;
    if (name == "outer_edge") return 4;
    if (name == "hole_vertex") return 5;
    if (name == "hole_edge") return 6;
    if (name == "overlap") return 7;
    if (name == "hole_interior") return 8;
    if (name == "outside") return 9;
    throw std::runtime_error("unknown boundary kind: " + name);
}

std::string boundary_kind_from_code(int code) {
    switch (code) {
        case 0: return "none";
        case 1: return "shared_vertex";
        case 2: return "shared_edge";
        case 3: return "outer_vertex";
        case 4: return "outer_edge";
        case 5: return "hole_vertex";
        case 6: return "hole_edge";
        case 7: return "overlap";
        case 8: return "hole_interior";
        case 9: return "outside";
        default: throw std::runtime_error("invalid cached boundary kind code");
    }
}

std::uint8_t boundary_rule_code(const std::string& name) {
    if (name == "none") return 0;
    if (name == "min_area_id") return 1;
    if (name == "sole_boundary_candidate") return 2;
    throw std::runtime_error("unknown boundary rule: " + name);
}

std::string boundary_rule_from_code(int code) {
    switch (code) {
        case 0: return "none";
        case 1: return "min_area_id";
        case 2: return "sole_boundary_candidate";
        default: throw std::runtime_error("invalid cached boundary rule code");
    }
}

std::string cached_detail(EvidenceCategory category, std::size_t candidate_count, const std::string& hole_id) {
    switch (category) {
        case EvidenceCategory::SharedVertex:
            return "point on a shared vertex; selected least area_id among " + std::to_string(candidate_count) + " candidates";
        case EvidenceCategory::SharedEdge:
            return "point on a shared edge; selected least area_id among " + std::to_string(candidate_count) + " candidates";
        case EvidenceCategory::HoleVertex:
        case EvidenceCategory::HoleEdge:
            return "point on hole " + hole_id + " boundary; assigned to its owning service area";
        case EvidenceCategory::OuterVertex:
        case EvidenceCategory::OuterEdge:
            return "point on the sole area's outer boundary";
        case EvidenceCategory::Interior:
            return "point strictly inside outer ring and outside all holes";
        case EvidenceCategory::Overlap:
            return "point inside multiple service areas; selected least area_id";
        case EvidenceCategory::InsideHole:
            return "point is inside excluded hole " + hole_id + "; not counted for its host area";
        case EvidenceCategory::OutsideAll:
            return "point is outside every service area";
    }
    return "";
}

std::vector<std::string> sorted_strings(std::vector<std::string> values) {
    std::sort(values.begin(), values.end());
    values.erase(std::unique(values.begin(), values.end()), values.end());
    return values;
}

}  // namespace

std::string evidence_category_name(EvidenceCategory category) {
    switch (category) {
        case EvidenceCategory::Interior: return "interior";
        case EvidenceCategory::OuterEdge: return "boundary_outer_edge";
        case EvidenceCategory::OuterVertex: return "boundary_outer_vertex";
        case EvidenceCategory::SharedEdge: return "boundary_shared_edge";
        case EvidenceCategory::SharedVertex: return "boundary_shared_vertex";
        case EvidenceCategory::HoleEdge: return "boundary_hole_edge";
        case EvidenceCategory::HoleVertex: return "boundary_hole_vertex";
        case EvidenceCategory::Overlap: return "overlap";
        case EvidenceCategory::InsideHole: return "inside_hole";
        case EvidenceCategory::OutsideAll: return "outside_all";
    }
    return "outside_all";
}

Geometry load_geometry(const std::string& path, std::int64_t grid_cell_size) {
    (void)grid_cell_size;
    json::Value root = json::parse_file(path);
    if (!root.is_object()) {
        throw std::runtime_error("geometry root must be an object");
    }
    Geometry geometry;
    if (const auto* value = root.find("min_x")) {
        geometry.min_x = value->as_i64();
    }
    if (const auto* value = root.find("min_y")) {
        geometry.min_y = value->as_i64();
    }
    if (const auto* value = root.find("max_x")) {
        geometry.max_x = value->as_i64();
    }
    if (const auto* value = root.find("max_y")) {
        geometry.max_y = value->as_i64();
    }

    const json::Value& region_values = root.at("regions");
    if (!region_values.is_array()) {
        throw std::runtime_error("regions must be an array");
    }
    std::set<std::string> region_ids;
    for (const json::Value& item : region_values.as_array()) {
        Region region;
        region.region_id = item.at("region_id").as_string();
        const auto* name = item.find("name");
        region.name = name != nullptr ? name->as_string() : region.region_id;
        if (region.region_id.empty() || !region_ids.insert(region.region_id).second) {
            throw std::runtime_error("empty or duplicate region_id: " + region.region_id);
        }
        geometry.regions.push_back(std::move(region));
    }
    std::sort(geometry.regions.begin(), geometry.regions.end(),
              [](const Region& a, const Region& b) { return a.region_id < b.region_id; });

    const json::Value& area_values = root.at("areas");
    if (!area_values.is_array()) {
        throw std::runtime_error("areas must be an array");
    }
    std::set<std::string> area_ids;
    for (const json::Value& item : area_values.as_array()) {
        ServiceArea area;
        area.area_id = item.at("area_id").as_string();
        area.region_id = item.at("region_id").as_string();
        if (area.area_id.empty() || !area_ids.insert(area.area_id).second) {
            throw std::runtime_error("empty or duplicate area_id: " + area.area_id);
        }
        if (region_ids.find(area.region_id) == region_ids.end()) {
            throw std::runtime_error("area " + area.area_id + " references unknown region " + area.region_id);
        }
        area.outer.vertices = parse_ring(item.at("outer"), "area " + area.area_id + " outer");
        if (const auto* holes = item.find("holes")) {
            if (!holes->is_array()) {
                throw std::runtime_error("area " + area.area_id + " holes must be an array");
            }
            std::size_t hole_number = 0;
            for (const json::Value& hole_value : holes->as_array()) {
                Ring hole;
                std::string hole_id;
                if (hole_value.is_array()) {
                    hole.vertices = parse_ring(hole_value, "area " + area.area_id + " hole");
                    hole_id = "H" + std::to_string(hole_number);
                } else if (hole_value.is_object()) {
                    const auto* id_value = hole_value.find("hole_id");
                    hole_id = id_value != nullptr ? id_value->as_string() : ("H" + std::to_string(hole_number));
                    hole.vertices = parse_ring(hole_value.at("ring"), "area " + area.area_id + " hole");
                } else {
                    throw std::runtime_error("hole must be an array or object");
                }
                area.holes.push_back(std::move(hole));
                area.hole_ids.push_back(std::move(hole_id));
                ++hole_number;
            }
        }
        if (!area.holes.empty()) {
            std::vector<std::string> ids = area.hole_ids;
            std::sort(ids.begin(), ids.end());
            if (std::adjacent_find(ids.begin(), ids.end()) != ids.end()) {
                throw std::runtime_error("duplicate hole_id in area " + area.area_id);
            }
        }
        geometry.areas.push_back(std::move(area));
    }
    std::sort(geometry.areas.begin(), geometry.areas.end(),
              [](const ServiceArea& a, const ServiceArea& b) { return a.area_id < b.area_id; });

    bool explicit_bounds = root.find("min_x") || root.find("min_y") || root.find("max_x") || root.find("max_y");
    if (!explicit_bounds && !geometry.areas.empty()) {
        geometry.min_x = std::numeric_limits<std::int64_t>::max();
        geometry.min_y = std::numeric_limits<std::int64_t>::max();
        geometry.max_x = std::numeric_limits<std::int64_t>::min();
        geometry.max_y = std::numeric_limits<std::int64_t>::min();
        for (const ServiceArea& area : geometry.areas) {
            for (const Point& p : area.outer.vertices) {
                geometry.min_x = std::min(geometry.min_x, p.x);
                geometry.min_y = std::min(geometry.min_y, p.y);
                geometry.max_x = std::max(geometry.max_x, p.x);
                geometry.max_y = std::max(geometry.max_y, p.y);
            }
        }
    }
    if (geometry.max_x < geometry.min_x || geometry.max_y < geometry.min_y) {
        throw std::runtime_error("invalid geometry bounds");
    }
    return geometry;
}

Kernel::Kernel(Geometry geometry, KernelMode mode, std::int64_t grid_cell_size)
    : geometry_(std::move(geometry)),
      mode_(mode),
      geometry_fingerprint_(fingerprint_geometry(geometry_)),
      cell_size_(std::max<std::int64_t>(1, grid_cell_size)) {
    if (mode_ == KernelMode::Indexed) {
        std::int64_t width = geometry_.max_x - geometry_.min_x + 1;
        std::int64_t height = geometry_.max_y - geometry_.min_y + 1;
        grid_w_ = std::max<std::int64_t>(1, (width + cell_size_ - 1) / cell_size_);
        grid_h_ = std::max<std::int64_t>(1, (height + cell_size_ - 1) / cell_size_);
        if (grid_w_ > 65536 || grid_h_ > 65536 ||
            grid_w_ * grid_h_ > 16777216) {
            throw std::runtime_error("grid dimensions are unreasonable");
        }
        cells_.assign(static_cast<std::size_t>(grid_w_ * grid_h_), {});
        for (std::size_t area_index = 0; area_index < geometry_.areas.size(); ++area_index) {
            const auto& vertices = geometry_.areas[area_index].outer.vertices;
            std::int64_t x0 = vertices[0].x, x1 = vertices[0].x;
            std::int64_t y0 = vertices[0].y, y1 = vertices[0].y;
            for (const Point& p : vertices) {
                x0 = std::min(x0, p.x);
                x1 = std::max(x1, p.x);
                y0 = std::min(y0, p.y);
                y1 = std::max(y1, p.y);
            }
            std::int64_t cx0 = std::max<std::int64_t>(0, (x0 - geometry_.min_x) / cell_size_);
            std::int64_t cy0 = std::max<std::int64_t>(0, (y0 - geometry_.min_y) / cell_size_);
            std::int64_t cx1 = std::min<std::int64_t>(grid_w_ - 1, (x1 - geometry_.min_x) / cell_size_);
            std::int64_t cy1 = std::min<std::int64_t>(grid_h_ - 1, (y1 - geometry_.min_y) / cell_size_);
            for (std::int64_t cy = cy0; cy <= cy1; ++cy) {
                for (std::int64_t cx = cx0; cx <= cx1; ++cx) {
                    cells_[static_cast<std::size_t>(cy * grid_w_ + cx)].push_back(static_cast<std::uint32_t>(area_index));
                }
            }
        }
    }
}

std::size_t Kernel::indexed_candidate_count(Point point) const {
    if (mode_ != KernelMode::Indexed) {
        return geometry_.areas.size();
    }
    if (point.x < geometry_.min_x || point.y < geometry_.min_y ||
        point.x > geometry_.max_x || point.y > geometry_.max_y) {
        return 0;
    }
    std::int64_t cx = (point.x - geometry_.min_x) / cell_size_;
    std::int64_t cy = (point.y - geometry_.min_y) / cell_size_;
    if (cx < 0 || cy < 0 || cx >= grid_w_ || cy >= grid_h_) {
        return 0;
    }
    return cells_[static_cast<std::size_t>(cy * grid_w_ + cx)].size();
}

Assignment Kernel::assign(Point point, AssignmentCache* cache, ReuseStats* stats) const {
    if (cache != nullptr) {
        ReuseStats local_stats;
        ReuseStats& active_stats = stats != nullptr ? *stats : local_stats;
        Assignment cached;
        if (cache->find(point, cached, active_stats)) {
            return cached;
        }
    }

    std::vector<std::uint32_t> candidates;
    if (mode_ == KernelMode::Indexed) {
        if (point.x < geometry_.min_x || point.y < geometry_.min_y ||
            point.x > geometry_.max_x || point.y > geometry_.max_y) {
            candidates.clear();
        } else {
            std::int64_t cx = (point.x - geometry_.min_x) / cell_size_;
            std::int64_t cy = (point.y - geometry_.min_y) / cell_size_;
            if (cx >= 0 && cy >= 0 && cx < grid_w_ && cy < grid_h_) {
                candidates = cells_[static_cast<std::size_t>(cy * grid_w_ + cx)];
            }
        }
    } else {
        candidates.reserve(geometry_.areas.size());
        for (std::size_t i = 0; i < geometry_.areas.size(); ++i) {
            candidates.push_back(static_cast<std::uint32_t>(i));
        }
    }

    std::sort(candidates.begin(), candidates.end(), [&](std::uint32_t a, std::uint32_t b) {
        return geometry_.areas[a].area_id < geometry_.areas[b].area_id;
    });
    candidates.erase(std::unique(candidates.begin(), candidates.end()), candidates.end());

    std::vector<std::uint32_t> interiors;
    std::vector<BoundaryHit> boundary_hits;
    std::vector<std::pair<std::uint32_t, std::string>> excluded_holes;

    for (std::uint32_t area_index : candidates) {
        const ServiceArea& area = geometry_.areas[area_index];
        RingResult outer = classify_ring(area.outer, point);
        if (outer.kind == RingClass::Outside) {
            continue;
        }
        if (outer.kind == RingClass::Boundary || outer.kind == RingClass::Vertex) {
            boundary_hits.push_back(BoundaryHit{area_index, outer.kind, false, ""});
            continue;
        }

        bool blocked_by_hole = false;
        for (std::size_t i = 0; i < area.holes.size(); ++i) {
            RingResult hole = classify_ring(area.holes[i], point);
            if (hole.kind == RingClass::Boundary || hole.kind == RingClass::Vertex) {
                boundary_hits.push_back(BoundaryHit{area_index, hole.kind, true, area.hole_ids[i]});
                blocked_by_hole = true;
                break;
            }
            if (hole.kind == RingClass::Inside) {
                excluded_holes.emplace_back(area_index, area.hole_ids[i]);
                blocked_by_hole = true;
                break;
            }
        }
        if (!blocked_by_hole) {
            interiors.push_back(area_index);
        }
    }

    Assignment result;
    if (!boundary_hits.empty()) {
        std::sort(boundary_hits.begin(), boundary_hits.end(), [&](const BoundaryHit& a, const BoundaryHit& b) {
            return geometry_.areas[a.area_index].area_id < geometry_.areas[b.area_index].area_id;
        });
        const BoundaryHit& chosen = boundary_hits.front();
        const ServiceArea& area = geometry_.areas[chosen.area_index];
        result.assigned = true;
        result.region_id = area.region_id;
        result.area_id = area.area_id;
        result.boundary_flag = true;
        result.hole_id = chosen.hole_id;
        result.boundary_rule = boundary_hits.size() > 1 ? "min_area_id" : "sole_boundary_candidate";
        for (const BoundaryHit& hit : boundary_hits) {
            result.boundary_candidates.push_back(geometry_.areas[hit.area_index].area_id);
        }
        result.boundary_candidates = sorted_strings(result.boundary_candidates);
        bool vertex = chosen.ring_kind == RingClass::Vertex;
        if (boundary_hits.size() > 1) {
            result.category = vertex ? EvidenceCategory::SharedVertex : EvidenceCategory::SharedEdge;
            result.boundary_kind = vertex ? "shared_vertex" : "shared_edge";
            result.detail = "point on a shared " + std::string(vertex ? "vertex" : "edge") +
                            "; selected least area_id among " + std::to_string(boundary_hits.size()) + " candidates";
        } else if (chosen.hole) {
            result.category = vertex ? EvidenceCategory::HoleVertex : EvidenceCategory::HoleEdge;
            result.boundary_kind = vertex ? "hole_vertex" : "hole_edge";
            result.detail = "point on hole " + chosen.hole_id + " boundary; assigned to its owning service area";
        } else {
            result.category = vertex ? EvidenceCategory::OuterVertex : EvidenceCategory::OuterEdge;
            result.boundary_kind = vertex ? "outer_vertex" : "outer_edge";
            result.detail = "point on the sole area's outer boundary";
        }
    } else if (!interiors.empty()) {
        std::sort(interiors.begin(), interiors.end(), [&](std::uint32_t a, std::uint32_t b) {
            return geometry_.areas[a].area_id < geometry_.areas[b].area_id;
        });
        const ServiceArea& area = geometry_.areas[interiors.front()];
        result.assigned = true;
        result.region_id = area.region_id;
        result.area_id = area.area_id;
        result.boundary_candidates.push_back(area.area_id);
        if (interiors.size() == 1) {
            result.category = EvidenceCategory::Interior;
            result.boundary_kind = "none";
            result.boundary_rule = "none";
            result.detail = "point strictly inside outer ring and outside all holes";
        } else {
            result.category = EvidenceCategory::Overlap;
            result.boundary_flag = true;
            result.boundary_kind = "overlap";
            result.boundary_rule = "min_area_id";
            for (std::uint32_t index : interiors) {
                result.boundary_candidates.push_back(geometry_.areas[index].area_id);
            }
            result.boundary_candidates = sorted_strings(result.boundary_candidates);
            result.detail = "point inside multiple service areas; selected least area_id";
        }
    } else if (!excluded_holes.empty()) {
        std::sort(excluded_holes.begin(), excluded_holes.end(),
                  [](const auto& a, const auto& b) { return a.second < b.second; });
        result.category = EvidenceCategory::InsideHole;
        result.hole_id = excluded_holes.front().second;
        result.boundary_kind = "hole_interior";
        result.boundary_rule = "none";
        result.detail = "point is inside excluded hole " + result.hole_id + "; not counted for its host area";
    } else {
        result.category = EvidenceCategory::OutsideAll;
        result.boundary_kind = "outside";
        result.boundary_rule = "none";
        result.detail = "point is outside every service area";
    }

    if (cache != nullptr) {
        cache->insert(point, result, 200000);
    }
    return result;
}

bool AssignmentCache::load(const std::string& path, const std::string& expected_geometry_fingerprint) {
    entries_.clear();
    if (geometry_ == nullptr) {
        throw std::runtime_error("assignment cache has no geometry binding");
    }
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        throw std::runtime_error("cannot open state file: " + path);
    }
    std::string line;
    if (!std::getline(in, line)) {
        throw std::runtime_error("empty state file: " + path);
    }
    json::Value meta = json::parse(line);
    const std::string& fingerprint = meta.at("geometry_fingerprint").as_string();
    if (fingerprint != expected_geometry_fingerprint) {
        return false;
    }
    std::size_t declared_count = 0;
    if (const auto* count = meta.find("count")) {
        declared_count = static_cast<std::size_t>(count->as_i64());
    }
    entries_.reserve(std::min<std::size_t>(declared_count, 200000));
    while (entries_.size() < 200000 && std::getline(in, line)) {
        if (line.empty() || line == "\r") {
            continue;
        }
        json::Value item = json::parse(line);
        Point point{item.at("x").as_i64(), item.at("y").as_i64()};
        CachedAssignment cached;
        cached.area_index = static_cast<std::int32_t>(item.at("ai").as_i64());
        cached.hole_area_index = static_cast<std::int32_t>(item.at("ha").as_i64());
        cached.hole_index = static_cast<std::int32_t>(item.at("hi").as_i64());
        cached.category = static_cast<std::uint8_t>(item.at("c").as_i64());
        cached.boundary_flag = static_cast<std::uint8_t>(item.at("b").as_i64());
        cached.boundary_kind = static_cast<std::uint8_t>(item.at("k").as_i64());
        cached.boundary_rule = static_cast<std::uint8_t>(item.at("r").as_i64());
        const json::Value& q = item.at("q");
        if (!q.is_array() || q.as_array().size() > 8) {
            throw std::runtime_error("invalid cached candidate list");
        }
        cached.candidate_count = static_cast<std::uint8_t>(q.as_array().size());
        for (std::size_t i = 0; i < q.as_array().size(); ++i) {
            cached.candidates[i] = static_cast<std::int32_t>(q.as_array()[i].as_i64());
        }
        if (cached.area_index >= 0 &&
            static_cast<std::size_t>(cached.area_index) >= geometry_->areas.size()) {
            throw std::runtime_error("cached area index out of range");
        }
        if (cached.hole_area_index >= 0 &&
            static_cast<std::size_t>(cached.hole_area_index) >= geometry_->areas.size()) {
            throw std::runtime_error("cached hole area index out of range");
        }
        for (std::uint8_t i = 0; i < cached.candidate_count; ++i) {
            if (cached.candidates[i] < 0 ||
                static_cast<std::size_t>(cached.candidates[i]) >= geometry_->areas.size()) {
                throw std::runtime_error("cached candidate index out of range");
            }
        }
        category_from_code(cached.category);
        boundary_kind_from_code(cached.boundary_kind);
        boundary_rule_from_code(cached.boundary_rule);
        entries_[PointKey{point.x, point.y}] = cached;
    }
    return true;
}

bool AssignmentCache::find(Point point, Assignment& output, ReuseStats& stats) const {
    ++stats.lookup_count;
    auto it = entries_.find(PointKey{point.x, point.y});
    if (it == entries_.end()) {
        ++stats.miss_count;
        return false;
    }
    ++stats.hit_count;
    if (geometry_ == nullptr) {
        throw std::runtime_error("assignment cache has no geometry binding");
    }
    const CachedAssignment& cached = it->second;
    output = Assignment{};
    output.category = category_from_code(cached.category);
    output.boundary_flag = cached.boundary_flag != 0;
    output.boundary_kind = boundary_kind_from_code(cached.boundary_kind);
    output.boundary_rule = boundary_rule_from_code(cached.boundary_rule);
    if (cached.area_index >= 0) {
        const ServiceArea& area = geometry_->areas[static_cast<std::size_t>(cached.area_index)];
        output.assigned = true;
        output.region_id = area.region_id;
        output.area_id = area.area_id;
    }
    if (cached.hole_area_index >= 0 && cached.hole_index >= 0) {
        const ServiceArea& area = geometry_->areas[static_cast<std::size_t>(cached.hole_area_index)];
        if (static_cast<std::size_t>(cached.hole_index) < area.hole_ids.size()) {
            output.hole_id = area.hole_ids[static_cast<std::size_t>(cached.hole_index)];
        }
    }
    for (std::uint8_t i = 0; i < cached.candidate_count; ++i) {
        output.boundary_candidates.push_back(
            geometry_->areas[static_cast<std::size_t>(cached.candidates[i])].area_id);
    }
    output.detail = cached_detail(output.category, output.boundary_candidates.size(), output.hole_id);
    return true;
}

void AssignmentCache::insert(Point point, const Assignment& assignment, std::size_t cap) {
    if (entries_.size() >= cap || geometry_ == nullptr || assignment.boundary_candidates.size() > 8) {
        return;
    }
    CachedAssignment cached;
    cached.category = category_code(assignment.category);
    cached.boundary_flag = assignment.boundary_flag ? 1 : 0;
    cached.boundary_kind = boundary_kind_code(assignment.boundary_kind);
    cached.boundary_rule = boundary_rule_code(assignment.boundary_rule);
    if (assignment.assigned) {
        auto area_it = std::lower_bound(
            geometry_->areas.begin(), geometry_->areas.end(), assignment.area_id,
            [](const ServiceArea& area, const std::string& id) { return area.area_id < id; });
        if (area_it == geometry_->areas.end() || area_it->area_id != assignment.area_id) {
            return;
        }
        cached.area_index = static_cast<std::int32_t>(area_it - geometry_->areas.begin());
    }
    if (!assignment.hole_id.empty()) {
        bool found = false;
        if (cached.area_index >= 0) {
            const ServiceArea& area = geometry_->areas[static_cast<std::size_t>(cached.area_index)];
            for (std::size_t i = 0; i < area.hole_ids.size(); ++i) {
                if (area.hole_ids[i] == assignment.hole_id) {
                    cached.hole_area_index = cached.area_index;
                    cached.hole_index = static_cast<std::int32_t>(i);
                    found = true;
                    break;
                }
            }
        }
        if (!found) {
            for (std::size_t a = 0; a < geometry_->areas.size() && !found; ++a) {
                for (std::size_t i = 0; i < geometry_->areas[a].hole_ids.size(); ++i) {
                    if (geometry_->areas[a].hole_ids[i] == assignment.hole_id) {
                        cached.hole_area_index = static_cast<std::int32_t>(a);
                        cached.hole_index = static_cast<std::int32_t>(i);
                        found = true;
                        break;
                    }
                }
            }
        }
        if (!found) {
            return;
        }
    }
    cached.candidate_count = static_cast<std::uint8_t>(assignment.boundary_candidates.size());
    for (std::size_t i = 0; i < assignment.boundary_candidates.size(); ++i) {
        auto area_it = std::lower_bound(
            geometry_->areas.begin(), geometry_->areas.end(), assignment.boundary_candidates[i],
            [](const ServiceArea& area, const std::string& id) { return area.area_id < id; });
        if (area_it == geometry_->areas.end() || area_it->area_id != assignment.boundary_candidates[i]) {
            return;
        }
        cached.candidates[i] = static_cast<std::int32_t>(area_it - geometry_->areas.begin());
    }
    entries_[PointKey{point.x, point.y}] = cached;
}

void AssignmentCache::clear() {
    entries_.clear();
}

void AssignmentCache::save(const std::string& path, const std::string& geometry_fingerprint) const {
    if (geometry_ == nullptr) {
        throw std::runtime_error("assignment cache has no geometry binding");
    }
    std::vector<std::pair<PointKey, const CachedAssignment*>> ordered;
    ordered.reserve(entries_.size());
    for (const auto& item : entries_) {
        ordered.emplace_back(item.first, &item.second);
    }
    std::sort(ordered.begin(), ordered.end(), [](const auto& a, const auto& b) {
        return std::tie(a.first.x, a.first.y) < std::tie(b.first.x, b.first.y);
    });
    std::ofstream out(path, std::ios::binary);
    if (!out) {
        throw std::runtime_error("cannot write state file: " + path);
    }
    out << "{\"schema\":\"waste-assignment-cache-v2\",\"geometry_fingerprint\":";
    json::write_escaped(out, geometry_fingerprint);
    out << ",\"count\":" << ordered.size() << "}\n";
    for (std::size_t i = 0; i < ordered.size(); ++i) {
        const auto& entry = ordered[i];
        const CachedAssignment& cached = *entry.second;
        out << "{\"x\":" << entry.first.x << ",\"y\":" << entry.first.y
            << ",\"ai\":" << cached.area_index
            << ",\"ha\":" << cached.hole_area_index
            << ",\"hi\":" << cached.hole_index
            << ",\"c\":" << static_cast<unsigned int>(cached.category)
            << ",\"b\":" << static_cast<unsigned int>(cached.boundary_flag)
            << ",\"k\":" << static_cast<unsigned int>(cached.boundary_kind)
            << ",\"r\":" << static_cast<unsigned int>(cached.boundary_rule)
            << ",\"q\":[";
        for (std::uint8_t j = 0; j < cached.candidate_count; ++j) {
            if (j != 0) {
                out << ',';
            }
            out << cached.candidates[j];
        }
        out << "]}\n";
    }
}

}  // namespace waste
