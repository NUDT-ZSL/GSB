#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace dfk {

inline constexpr int32_t kUnreachable = -1;
inline constexpr char kMaskMagic[8] = {'D', 'F', 'K', 'M', 'A', 'S', 'K', '1'};
inline constexpr char kReferenceMagic[8] = {'D', 'F', 'K', 'R', 'E', 'F', '1', '\n'};
inline constexpr char kOutputMagic[8] = {'D', 'F', 'K', 'O', 'U', 'T', '1', '\n'};

struct Mask {
    std::string id;
    int32_t width = 0;
    int32_t height = 0;
    std::vector<int32_t> category;
    std::vector<uint8_t> obstacle;
    int64_t clearance_squared = 4;
};

struct DistanceResult {
    int32_t width = 0;
    int32_t height = 0;
    std::vector<int32_t> distance_squared;
    std::vector<int32_t> owner_index;
    int64_t max_distance_squared = kUnreachable;
    int64_t reachable_cells = 0;
    int64_t unreachable_cells = 0;
};

struct MaskSummary {
    std::string id;
    int32_t width = 0;
    int32_t height = 0;
    int64_t clearance_squared = 0;
    bool reachable = false;
    int64_t max_distance_squared = kUnreachable;
    int64_t insufficient_count = 0;
    int64_t reachable_cells = 0;
    int64_t unreachable_cells = 0;
    std::vector<int32_t> category_codes;
    uint64_t field_checksum = 0;
};

struct ReferenceField {
    std::string id;
    int32_t width = 0;
    int32_t height = 0;
    std::vector<int32_t> distance_squared;
    std::vector<int32_t> owner_y;
    std::vector<int32_t> owner_x;
};

struct CellMismatch {
    int64_t index = 0;
    int32_t row = 0;
    int32_t col = 0;
    int32_t expected_distance = 0;
    int32_t actual_distance = 0;
    int32_t expected_owner_y = -1;
    int32_t expected_owner_x = -1;
    int32_t actual_owner_y = -1;
    int32_t actual_owner_x = -1;
};

struct VerificationReport {
    std::string manifest;
    int64_t masks = 0;
    int64_t cells = 0;
    int64_t distance_mismatches = 0;
    int64_t owner_mismatches = 0;
    int64_t mismatch_cells = 0;
    int64_t missing_references = 0;
    bool ok = false;
    std::vector<CellMismatch> examples;
};

}  // namespace dfk
