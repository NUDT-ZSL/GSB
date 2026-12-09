#pragma once

#include "landscape/model.hpp"

#include <cstdint>
#include <vector>

namespace landscape {

struct ReferenceReport {
  std::vector<ResultRow> rows;
  uint64_t point_scans = 0;
  uint64_t radius_matches = 0;
};

// Independent brute-force oracle. Every query scans every input record and
// performs the same inclusive Euclidean predicate and deterministic total
// ordering as the kernel contract.
ReferenceReport run_brute_force_reference(const std::vector<PointFileRow>& points,
                                           const std::vector<QueryFileRow>& queries);

}  // namespace landscape
