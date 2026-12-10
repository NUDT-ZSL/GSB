#include "dfk/stream_probe.hpp"

#include <algorithm>
#include <chrono>
#include <cstring>
#include <fstream>
#include <limits>
#include <stdexcept>
#include <vector>

namespace dfk {
namespace {

using Clock = std::chrono::steady_clock;

void read_exact(std::istream& input, void* destination, std::size_t size) {
    input.read(static_cast<char*>(destination), static_cast<std::streamsize>(size));
    if (!input) throw std::runtime_error("unexpected end in streaming mask");
}

uint32_t read_u32(std::istream& input) {
    unsigned char bytes[4] = {};
    read_exact(input, bytes, sizeof(bytes));
    return static_cast<uint32_t>(bytes[0]) |
           (static_cast<uint32_t>(bytes[1]) << 8) |
           (static_cast<uint32_t>(bytes[2]) << 16) |
           (static_cast<uint32_t>(bytes[3]) << 24);
}

int32_t read_i32(std::istream& input) {
    return static_cast<int32_t>(read_u32(input));
}

int64_t floor_div_positive(int64_t numerator, int64_t denominator) {
    int64_t quotient = numerator / denominator;
    const int64_t remainder = numerator % denominator;
    if (remainder != 0 && numerator < 0) --quotient;
    return quotient;
}

struct StreamHullCandidate {
    int32_t row = 0;
    int32_t horizontal_squared = 0;
    int32_t owner_col = -1;
    int64_t start = std::numeric_limits<int64_t>::min() / 4;
};

}  // namespace

StreamProbeSummary stream_probe_mask(const std::string& path,
                                    const std::string& id,
                                    int64_t clearance_squared) {
    const auto started = Clock::now();
    std::ifstream input(path, std::ios::binary);
    if (!input) throw std::runtime_error("cannot open streaming mask: " + path);

    char magic[8] = {};
    read_exact(input, magic, sizeof(magic));
    const char expected_magic[8] = {'D', 'F', 'K', 'M', 'A', 'S', 'K', '1'};
    if (std::memcmp(magic, expected_magic, sizeof(magic)) != 0) {
        throw std::runtime_error("bad mask magic in streaming probe: " + path);
    }
    if (read_u32(input) != 1) throw std::runtime_error("unsupported mask version");

    const uint32_t id_length = read_u32(input);
    std::string file_id(static_cast<size_t>(id_length), '\0');
    if (id_length != 0) read_exact(input, file_id.data(), id_length);

    const int32_t width = read_i32(input);
    const int32_t height = read_i32(input);
    if (width <= 0 || height <= 0 ||
        static_cast<int64_t>(width) * height > 200'000'000LL) {
        throw std::runtime_error("invalid streaming mask dimensions");
    }

    const uint32_t category_count = read_u32(input);
    if (static_cast<int64_t>(category_count) != static_cast<int64_t>(width) * height) {
        throw std::runtime_error("streaming mask category count mismatch");
    }
    input.seekg(static_cast<std::streamoff>(category_count) * 4, std::ios::cur);
    if (!input) throw std::runtime_error("cannot skip category grid");

    const uint32_t obstacle_count = read_u32(input);
    std::vector<std::vector<uint16_t>> row_columns(static_cast<size_t>(height));
    for (uint32_t i = 0; i < obstacle_count; ++i) {
        const int32_t row = read_i32(input);
        const int32_t col = read_i32(input);
        if (row < 0 || row >= height || col < 0 || col >= width || col > 65535) {
            throw std::runtime_error("streaming mask obstacle coordinate out of range");
        }
        row_columns[static_cast<size_t>(row)].push_back(static_cast<uint16_t>(col));
    }
    for (auto& columns : row_columns) {
        std::sort(columns.begin(), columns.end());
        columns.erase(std::unique(columns.begin(), columns.end()), columns.end());
    }

    StreamProbeSummary summary;
    summary.id = id.empty() ? file_id : id;
    summary.width = width;
    summary.height = height;
    summary.obstacle_count = obstacle_count;
    if (obstacle_count == 0) {
        summary.max_distance_squared = -1;
        summary.unreachable_cells = static_cast<int64_t>(width) * height;
        summary.elapsed_ms = std::chrono::duration<double, std::milli>(
            Clock::now() - started).count();
        return summary;
    }

    uint64_t checksum = 0xcbf29ce484222325ULL;
    auto mix = [&](int32_t value) {
        checksum ^= static_cast<uint64_t>(static_cast<uint32_t>(value));
        checksum *= 0x100000001b3ULL;
    };

    std::vector<StreamHullCandidate> hull;
    hull.reserve(static_cast<size_t>(height));
    int64_t maximum_distance = 0;
    int64_t insufficient = 0;

    for (int32_t col = 0; col < width; ++col) {
        hull.clear();
        for (int32_t row = 0; row < height; ++row) {
            const auto& columns = row_columns[static_cast<size_t>(row)];
            if (columns.empty()) continue;

            auto right = std::lower_bound(columns.begin(), columns.end(),
                                          static_cast<uint16_t>(col));
            int32_t horizontal_distance = std::numeric_limits<int32_t>::max();
            int32_t owner_col = -1;
            auto consider = [&](int32_t candidate_col) {
                const int32_t delta = candidate_col - col;
                const int32_t distance = delta * delta;
                if (distance < horizontal_distance ||
                    (distance == horizontal_distance && candidate_col < owner_col)) {
                    horizontal_distance = distance;
                    owner_col = candidate_col;
                }
            };
            if (right != columns.end()) consider(static_cast<int32_t>(*right));
            if (right != columns.begin()) {
                auto left = std::prev(right);
                consider(static_cast<int32_t>(*left));
            }

            StreamHullCandidate candidate;
            candidate.row = row;
            candidate.horizontal_squared = horizontal_distance;
            candidate.owner_col = owner_col;
            const int64_t candidate_constant =
                static_cast<int64_t>(row) * row + horizontal_distance;

            while (!hull.empty()) {
                const StreamHullCandidate& top = hull.back();
                const int64_t top_constant =
                    static_cast<int64_t>(top.row) * top.row + top.horizontal_squared;
                const int64_t row_gap = candidate.row - top.row;
                const int64_t first_strict =
                    floor_div_positive(candidate_constant - top_constant,
                                      2 * row_gap) + 1;
                if (first_strict <= top.start) {
                    hull.pop_back();
                } else {
                    candidate.start = first_strict;
                    break;
                }
            }
            if (hull.empty()) candidate.start = std::numeric_limits<int64_t>::min() / 4;
            hull.push_back(candidate);
        }

        size_t position = 0;
        for (int32_t row = 0; row < height; ++row) {
            while (position + 1 < hull.size() &&
                   static_cast<int64_t>(row) >= hull[position + 1].start) {
                ++position;
            }
            const StreamHullCandidate& winner = hull[position];
            const int64_t row_delta = static_cast<int64_t>(row) - winner.row;
            const int32_t distance = static_cast<int32_t>(
                row_delta * row_delta + winner.horizontal_squared);
            const int32_t owner_index = winner.row * width + winner.owner_col;
            maximum_distance = std::max<int64_t>(maximum_distance, distance);
            if (static_cast<int64_t>(distance) < clearance_squared) ++insufficient;
            mix(distance);
            mix(owner_index);
        }
    }

    summary.max_distance_squared = maximum_distance;
    summary.insufficient_count = insufficient;
    summary.field_checksum = checksum;
    summary.elapsed_ms = std::chrono::duration<double, std::milli>(
        Clock::now() - started).count();
    return summary;
}

}  // namespace dfk
