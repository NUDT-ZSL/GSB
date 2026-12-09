#include "landscape/reference.hpp"

#include <algorithm>
#include <cmath>
#include <string>
#include <utility>
#include <vector>

namespace landscape {
namespace {

struct ReferenceHit {
  uint32_t point_index;
  std::string point_id;
  long long distance_squared;
};

bool passes_file_filters(const PointFileRow& point, const QueryFileRow& query) {
  if (!query.category.empty() && point.category != query.category) return false;
  if (query.has_min_crown && point.crown_dm < query.min_crown_dm) return false;
  if (query.has_max_crown && point.crown_dm > query.max_crown_dm) return false;
  if (query.has_min_height && point.height_dm < query.min_height_dm) return false;
  if (query.has_max_height && point.height_dm > query.max_height_dm) return false;
  return true;
}

bool reference_hit_order(const ReferenceHit& left, const ReferenceHit& right) {
  if (left.distance_squared != right.distance_squared) {
    return left.distance_squared < right.distance_squared;
  }
  const int id_compare = left.point_id.compare(right.point_id);
  if (id_compare != 0) return id_compare < 0;
  return left.point_index < right.point_index;
}

}  // namespace

ReferenceReport run_brute_force_reference(const std::vector<PointFileRow>& points,
                                         const std::vector<QueryFileRow>& queries) {
  ReferenceReport report;
  report.rows.reserve(queries.size() * 8);

  for (const QueryFileRow& query : queries) {
    std::vector<ReferenceHit> hits;
    hits.reserve(std::min<size_t>(points.size(), query.limit * 4 + 16));
    const long long radius_squared =
        static_cast<long long>(query.radius_m) * query.radius_m;

    for (uint32_t index = 0; index < points.size(); ++index) {
      const PointFileRow& point = points[index];
      ++report.point_scans;
      if (!passes_file_filters(point, query)) continue;

      const long long dx = point.x_m - query.x_m;
      const long long dy = point.y_m - query.y_m;
      const long long distance_squared = dx * dx + dy * dy;
      if (distance_squared > radius_squared) continue;

      ++report.radius_matches;
      hits.push_back({index, point.id, distance_squared});
    }

    std::sort(hits.begin(), hits.end(), reference_hit_order);
    const size_t take = std::min<size_t>(hits.size(), query.limit);
    for (uint32_t rank = 0; rank < take; ++rank) {
      const ReferenceHit& hit = hits[rank];
      ResultRow row;
      row.query_id = query.query_id;
      row.rank = rank;
      row.point_index = hit.point_index;
      row.point_id = hit.point_id;
      row.distance_squared = static_cast<double>(hit.distance_squared);
      report.rows.push_back(std::move(row));
    }
  }
  return report;
}

}  // namespace landscape
