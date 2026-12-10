#include "dfk/distance_kernel.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <limits>
#include <stdexcept>
#include <string>
#include <vector>

namespace dfk {
namespace {

int64_t floor_div_positive(int64_t numerator, int64_t denominator) {
    int64_t quotient = numerator / denominator;
    const int64_t remainder = numerator % denominator;
    if (remainder != 0 && numerator < 0) {
        --quotient;
    }
    return quotient;
}

std::string json_escape(const std::string& value) {
    std::string out;
    out.reserve(value.size() + 8);
    for (const unsigned char ch : value) {
        switch (ch) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (ch < 0x20) {
                    char buffer[8];
                    std::snprintf(buffer, sizeof(buffer), "\\u%04x", ch);
                    out += buffer;
                } else {
                    out.push_back(static_cast<char>(ch));
                }
                break;
        }
    }
    return out;
}

struct HullCandidate {
    int32_t row = 0;
    int32_t horizontal_squared = 0;
    int32_t owner_index = -1;
    int64_t start = std::numeric_limits<int64_t>::min() / 4;
};

}  // namespace

DistanceResult solve_distance_field(const Mask& mask) {
    const int32_t width = mask.width;
    const int32_t height = mask.height;
    const int64_t cell_count = static_cast<int64_t>(width) * height;

    DistanceResult result;
    result.width = width;
    result.height = height;
    result.distance_squared.assign(static_cast<size_t>(cell_count), kUnreachable);
    result.owner_index.assign(static_cast<size_t>(cell_count), kUnreachable);

    bool has_obstacle = false;
    for (uint8_t value : mask.obstacle) {
        if (value != 0) {
            has_obstacle = true;
            break;
        }
    }
    if (!has_obstacle) {
        result.max_distance_squared = kUnreachable;
        result.unreachable_cells = cell_count;
        return result;
    }

    // Pass 1: exact one-dimensional nearest obstacle in each row. The arrays
    // are reused as the final field after the column pass.
    std::vector<uint8_t> row_has_obstacle(static_cast<size_t>(height), 0);
    for (int32_t row = 0; row < height; ++row) {
        const int64_t row_base = static_cast<int64_t>(row) * width;
        int32_t last_obstacle = -1;
        for (int32_t col = 0; col < width; ++col) {
            const int64_t index = row_base + col;
            if (mask.obstacle[static_cast<size_t>(index)] != 0) {
                last_obstacle = col;
                row_has_obstacle[static_cast<size_t>(row)] = 1;
            }
            if (last_obstacle >= 0) {
                const int32_t delta = col - last_obstacle;
                result.distance_squared[static_cast<size_t>(index)] = delta * delta;
                result.owner_index[static_cast<size_t>(index)] =
                    static_cast<int32_t>(row_base + last_obstacle);
            } else {
                result.distance_squared[static_cast<size_t>(index)] =
                    std::numeric_limits<int32_t>::max();
                result.owner_index[static_cast<size_t>(index)] = kUnreachable;
            }
        }

        int32_t next_obstacle = width;
        for (int32_t col = width - 1; col >= 0; --col) {
            const int64_t index = row_base + col;
            if (mask.obstacle[static_cast<size_t>(index)] != 0) {
                next_obstacle = col;
            }
            if (next_obstacle < width) {
                const int32_t delta = next_obstacle - col;
                const int32_t candidate_distance = delta * delta;
                const int32_t candidate_owner =
                    static_cast<int32_t>(row_base + next_obstacle);
                const int32_t current_distance =
                    result.distance_squared[static_cast<size_t>(index)];
                const int32_t current_owner =
                    result.owner_index[static_cast<size_t>(index)];
                if (current_distance == std::numeric_limits<int32_t>::max() ||
                    candidate_distance < current_distance ||
                    (candidate_distance == current_distance &&
                     candidate_owner < current_owner)) {
                    result.distance_squared[static_cast<size_t>(index)] =
                        candidate_distance;
                    result.owner_index[static_cast<size_t>(index)] = candidate_owner;
                }
            }
        }
    }

    // Pass 2 works on a column-major temporary so each vertical transform is
    // one contiguous segment. The tie-aware envelope remains order-independent.
    std::vector<int32_t> column_distance(static_cast<size_t>(cell_count));
    std::vector<int32_t> column_owner(static_cast<size_t>(cell_count));
    constexpr int32_t kTransposeTile = 16;
    for (int32_t row_block = 0; row_block < height; row_block += kTransposeTile) {
        const int32_t row_end = std::min(height, row_block + kTransposeTile);
        for (int32_t col_block = 0; col_block < width; col_block += kTransposeTile) {
            const int32_t col_end = std::min(width, col_block + kTransposeTile);
            for (int32_t row = row_block; row < row_end; ++row) {
                for (int32_t col = col_block; col < col_end; ++col) {
                    const size_t row_major = static_cast<size_t>(row) * width + col;
                    const size_t column_major = static_cast<size_t>(col) * height + row;
                    column_distance[column_major] = result.distance_squared[row_major];
                    column_owner[column_major] = result.owner_index[row_major];
                }
            }
        }
    }

    std::vector<HullCandidate> hull;
    hull.reserve(static_cast<size_t>(height));
    result.max_distance_squared = 0;
    for (int32_t col = 0; col < width; ++col) {
        int32_t* distance_column =
            column_distance.data() + static_cast<size_t>(col) * height;
        int32_t* owner_column =
            column_owner.data() + static_cast<size_t>(col) * height;
        hull.clear();

        for (int32_t row = 0; row < height; ++row) {
            if (row_has_obstacle[static_cast<size_t>(row)] == 0) {
                continue;
            }
            HullCandidate candidate;
            candidate.row = row;
            candidate.horizontal_squared = distance_column[row];
            candidate.owner_index = owner_column[row];
            const int64_t candidate_constant =
                static_cast<int64_t>(row) * row + candidate.horizontal_squared;

            while (!hull.empty()) {
                const HullCandidate& top = hull.back();
                const int64_t top_constant =
                    static_cast<int64_t>(top.row) * top.row +
                    top.horizontal_squared;
                const int64_t row_gap = candidate.row - top.row;
                const int64_t numerator = candidate_constant - top_constant;
                const int64_t denominator = 2 * row_gap;
                const int64_t first_strict =
                    floor_div_positive(numerator, denominator) + 1;

                if (first_strict <= top.start) {
                    hull.pop_back();
                } else {
                    candidate.start = first_strict;
                    break;
                }
            }
            if (hull.empty()) {
                candidate.start = std::numeric_limits<int64_t>::min() / 4;
            }
            hull.push_back(candidate);
        }

        size_t hull_position = 0;
        int64_t column_max = 0;
        for (int32_t row = 0; row < height; ++row) {
            while (hull_position + 1 < hull.size() &&
                   static_cast<int64_t>(row) >= hull[hull_position + 1].start) {
                ++hull_position;
            }
            const HullCandidate& winner = hull[hull_position];
            const int64_t row_delta = static_cast<int64_t>(row) - winner.row;
            const int64_t distance =
                row_delta * row_delta + winner.horizontal_squared;
            distance_column[row] = static_cast<int32_t>(distance);
            owner_column[row] = winner.owner_index;
            column_max = std::max(column_max, distance);
        }
        result.max_distance_squared =
            std::max(result.max_distance_squared, column_max);
    }

    for (int32_t row_block = 0; row_block < height; row_block += kTransposeTile) {
        const int32_t row_end = std::min(height, row_block + kTransposeTile);
        for (int32_t col_block = 0; col_block < width; col_block += kTransposeTile) {
            const int32_t col_end = std::min(width, col_block + kTransposeTile);
            for (int32_t row = row_block; row < row_end; ++row) {
                for (int32_t col = col_block; col < col_end; ++col) {
                    const size_t row_major = static_cast<size_t>(row) * width + col;
                    const size_t column_major = static_cast<size_t>(col) * height + row;
                    result.distance_squared[row_major] = column_distance[column_major];
                    result.owner_index[row_major] = column_owner[column_major];
                }
            }
        }
    }

    result.reachable_cells = cell_count;
    return result;
}

MaskSummary summarize_result(const Mask& mask, const DistanceResult& result) {
    MaskSummary summary;
    summary.id = mask.id;
    summary.width = mask.width;
    summary.height = mask.height;
    summary.clearance_squared = mask.clearance_squared;
    summary.reachable = result.max_distance_squared >= 0;
    summary.max_distance_squared = result.max_distance_squared;

    std::vector<int32_t> codes;
    codes.reserve(16);
    for (int32_t code : mask.category) {
        if (std::find(codes.begin(), codes.end(), code) == codes.end()) {
            codes.push_back(code);
        }
    }
    std::sort(codes.begin(), codes.end());
    summary.category_codes = std::move(codes);

    uint64_t checksum = 0xcbf29ce484222325ULL;
    auto mix = [&](int32_t value) {
        checksum ^= static_cast<uint64_t>(static_cast<uint32_t>(value));
        checksum *= 0x100000001b3ULL;
    };
    for (int32_t value : result.distance_squared) {
        mix(value);
    }
    for (int32_t value : result.owner_index) {
        mix(value);
    }
    summary.field_checksum = checksum;
    for (int64_t i = 0; i < static_cast<int64_t>(result.distance_squared.size()); ++i) {
        const int32_t distance = result.distance_squared[static_cast<size_t>(i)];
        if (distance == kUnreachable) {
            ++summary.unreachable_cells;
            continue;
        }
        if (static_cast<int64_t>(distance) < mask.clearance_squared) {
            ++summary.insufficient_count;
        }
    }
    summary.reachable_cells =
        static_cast<int64_t>(result.distance_squared.size()) -
        summary.unreachable_cells;
    return summary;
}

uint64_t checksum_fields(const DistanceResult& result) {
    Mask dummy;
    dummy.width = result.width;
    dummy.height = result.height;
    return summarize_result(dummy, result).field_checksum;
}

int64_t write_result_json(const std::string& path, const Mask& mask,
                          const DistanceResult& result,
                          const MaskSummary& summary) {
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) {
        throw std::runtime_error("cannot open result JSON: " + path);
    }

    out << "{\"schema\":\"dfk.mask-result/v1\","
        << "\"id\":\"" << json_escape(mask.id) << "\","
        << "\"width\":" << mask.width << ','
        << "\"height\":" << mask.height << ','
        << "\"clearance_cells\":";
    if (mask.clearance_squared > 0) {
        const int64_t root = static_cast<int64_t>(
            std::llround(std::sqrt(static_cast<long double>(mask.clearance_squared))));
        if (root * root == mask.clearance_squared) {
            out << root;
        } else {
            out << "null";
        }
    } else {
        out << 0;
    }
    out << ",\"clearance_squared\":" << mask.clearance_squared
        << ",\"reachable\":" << (summary.reachable ? "true" : "false")
        << ",\"unreachable_cells\":" << summary.unreachable_cells
        << ",\"max_distance_squared\":";
    if (summary.max_distance_squared < 0) {
        out << "null";
    } else {
        out << summary.max_distance_squared;
    }
    out << ",\"insufficient_count\":" << summary.insufficient_count
        << ",\"category_codes\":[";
    for (size_t i = 0; i < summary.category_codes.size(); ++i) {
        if (i) out << ',';
        out << summary.category_codes[i];
    }
    out << "],\"insufficient_cells\":[";

    int64_t written = 0;
    bool first = true;
    for (int64_t i = 0; i < static_cast<int64_t>(result.distance_squared.size()); ++i) {
        const int32_t distance = result.distance_squared[static_cast<size_t>(i)];
        if (distance == kUnreachable ||
            static_cast<int64_t>(distance) >= mask.clearance_squared) {
            continue;
        }
        const int32_t owner_index = result.owner_index[static_cast<size_t>(i)];
        const int32_t row = static_cast<int32_t>(i / mask.width);
        const int32_t col = static_cast<int32_t>(i % mask.width);
        const int32_t owner_row = owner_index < 0 ? -1 : owner_index / mask.width;
        const int32_t owner_col = owner_index < 0 ? -1 : owner_index % mask.width;
        const int32_t category = mask.category[static_cast<size_t>(i)];
        if (!first) out << ',';
        first = false;
        out << "{\"row\":" << row << ",\"col\":" << col
            << ",\"x\":" << col << ",\"y\":" << row
            << ",\"distance_squared\":" << distance
            << ",\"owner\":{\"row\":" << owner_row << ",\"col\":" << owner_col
            << ",\"x\":" << owner_col << ",\"y\":" << owner_row << '}'
            << ",\"category\":" << category << '}';
        ++written;
    }
    out << "]}";
    if (!out) {
        throw std::runtime_error("failed writing result JSON: " + path);
    }
    return written;
}

void write_full_output(const std::string& path, const DistanceResult& result) {
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) {
        throw std::runtime_error("cannot open full output: " + path);
    }
    out.write(kOutputMagic, sizeof(kOutputMagic));
    auto write_i32 = [&](int32_t value) {
        char bytes[4];
        bytes[0] = static_cast<char>(static_cast<uint32_t>(value) & 0xffu);
        bytes[1] = static_cast<char>((static_cast<uint32_t>(value) >> 8) & 0xffu);
        bytes[2] = static_cast<char>((static_cast<uint32_t>(value) >> 16) & 0xffu);
        bytes[3] = static_cast<char>((static_cast<uint32_t>(value) >> 24) & 0xffu);
        out.write(bytes, sizeof(bytes));
    };
    write_i32(result.width);
    write_i32(result.height);
    for (int32_t value : result.distance_squared) write_i32(value);
    for (int32_t value : result.owner_index) write_i32(value);
    if (!out) {
        throw std::runtime_error("failed writing full output: " + path);
    }
}

}  // namespace dfk
