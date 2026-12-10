#pragma once

#include <cstdint>
#include <string>

namespace dfk {

struct StreamProbeSummary {
    std::string id;
    int32_t width = 0;
    int32_t height = 0;
    int64_t obstacle_count = 0;
    int64_t max_distance_squared = -1;
    int64_t insufficient_count = 0;
    int64_t unreachable_cells = 0;
    uint64_t field_checksum = 0;
    double elapsed_ms = 0.0;
};

// Exact canonical distance summary using O(H + obstacle-coordinate) working
// storage instead of retaining the full N-cell result arrays. It is used by
// the memory-scaling probe and is validated against the full kernel in tests.
StreamProbeSummary stream_probe_mask(const std::string& path,
                                    const std::string& id,
                                    int64_t clearance_squared);

}  // namespace dfk
