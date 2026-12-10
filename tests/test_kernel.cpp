#include "dfk/distance_kernel.hpp"

#include <algorithm>
#include <cassert>
#include <cstdlib>
#include <cstdint>
#include <limits>
#include <iostream>
#include <random>
#include <vector>

using namespace dfk;

namespace {

struct BruteField {
    std::vector<int32_t> distance;
    std::vector<int32_t> owner;
};

BruteField brute_force(const Mask& mask) {
    const int32_t width = mask.width;
    const int32_t height = mask.height;
    const int64_t count = static_cast<int64_t>(width) * height;
    std::vector<std::pair<int32_t, int32_t>> obstacles;
    for (int32_t row = 0; row < height; ++row) {
        for (int32_t col = 0; col < width; ++col) {
            if (mask.obstacle[static_cast<size_t>(row * width + col)]) {
                obstacles.emplace_back(row, col);
            }
        }
    }
    BruteField field;
    field.distance.assign(static_cast<size_t>(count), kUnreachable);
    field.owner.assign(static_cast<size_t>(count), kUnreachable);
    if (obstacles.empty()) return field;

    for (int32_t row = 0; row < height; ++row) {
        for (int32_t col = 0; col < width; ++col) {
            int64_t best_distance = std::numeric_limits<int64_t>::max();
            int32_t best_owner = kUnreachable;
            for (const auto& [obstacle_row, obstacle_col] : obstacles) {
                const int64_t dy = static_cast<int64_t>(row) - obstacle_row;
                const int64_t dx = static_cast<int64_t>(col) - obstacle_col;
                const int64_t distance = dy * dy + dx * dx;
                const int32_t owner_index = obstacle_row * width + obstacle_col;
                if (distance < best_distance ||
                    (distance == best_distance && owner_index < best_owner)) {
                    best_distance = distance;
                    best_owner = owner_index;
                }
            }
            const int64_t index = static_cast<int64_t>(row) * width + col;
            field.distance[static_cast<size_t>(index)] =
                static_cast<int32_t>(best_distance);
            field.owner[static_cast<size_t>(index)] = best_owner;
        }
    }
    return field;
}

Mask make_mask(int32_t width, int32_t height, uint8_t fill_code = 0) {
    Mask mask;
    mask.id = "test";
    mask.width = width;
    mask.height = height;
    mask.category.assign(static_cast<size_t>(width * height), fill_code);
    mask.obstacle.assign(static_cast<size_t>(width * height), 0);
    mask.clearance_squared = 4;
    return mask;
}

void check_against_brute(const Mask& mask, const char* label) {
    DistanceResult actual = solve_distance_field(mask);
    BruteField expected = brute_force(mask);
    assert(actual.distance_squared.size() == expected.distance.size());
    for (size_t i = 0; i < expected.distance.size(); ++i) {
        if (actual.distance_squared[i] != expected.distance[i] ||
            actual.owner_index[i] != expected.owner[i]) {
            const int32_t width = mask.width;
            const int32_t row = static_cast<int32_t>(i / width);
            const int32_t col = static_cast<int32_t>(i % width);
            std::cerr << "mismatch in " << label << " at " << row << ',' << col
                      << " expected d=" << expected.distance[i]
                      << " owner=" << expected.owner[i]
                      << " actual d=" << actual.distance_squared[i]
                      << " owner=" << actual.owner_index[i] << '\n';
            std::abort();
        }
    }
}

void test_fixed_shapes() {
    {
        Mask mask = make_mask(8, 8, 3);
        std::fill(mask.obstacle.begin(), mask.obstacle.end(), 1);
        check_against_brute(mask, "all-obstacle");
        DistanceResult result = solve_distance_field(mask);
        assert(result.max_distance_squared == 0);
    }
    {
        Mask mask = make_mask(16, 12, 0);
        check_against_brute(mask, "no-obstacle");
        DistanceResult result = solve_distance_field(mask);
        assert(result.max_distance_squared == kUnreachable);
        assert(result.unreachable_cells == 192);
        assert(std::all_of(result.distance_squared.begin(),
                           result.distance_squared.end(),
                           [](int32_t value) { return value == kUnreachable; }));
    }
    {
        Mask mask = make_mask(33, 31, 1);
        mask.obstacle[15 * mask.width + 16] = 1;
        check_against_brute(mask, "single-obstacle");
    }
    {
        Mask mask = make_mask(64, 48, 2);
        for (int32_t x = 0; x < mask.width; ++x) {
            mask.obstacle[x] = 1;
            mask.obstacle[(mask.height - 1) * mask.width + x] = 1;
        }
        for (int32_t y = 0; y < mask.height; ++y) {
            mask.obstacle[y * mask.width] = 1;
            mask.obstacle[y * mask.width + mask.width - 1] = 1;
        }
        check_against_brute(mask, "boundary-ring");
    }
    {
        Mask mask = make_mask(128, 96, 4);
        std::mt19937 rng(0xDF1234);
        std::uniform_int_distribution<int> row_dist(0, mask.height - 1);
        std::uniform_int_distribution<int> col_dist(0, mask.width - 1);
        for (int cluster = 0; cluster < 90; ++cluster) {
            const int cy = row_dist(rng);
            const int cx = col_dist(rng);
            const int radius = static_cast<int>(rng() % 3);
            for (int dy = -radius; dy <= radius; ++dy) {
                for (int dx = -radius; dx <= radius; ++dx) {
                    const int y = cy + dy;
                    const int x = cx + dx;
                    if (y >= 0 && y < mask.height && x >= 0 && x < mask.width &&
                        (dy * dy + dx * dx <= radius * radius + 1)) {
                        mask.obstacle[y * mask.width + x] = 1;
                    }
                }
            }
        }
        for (int x = 0; x < mask.width; x += 7) mask.obstacle[x] = 1;
        for (int y = 0; y < mask.height; y += 5) {
            mask.obstacle[y * mask.width + mask.width - 1] = 1;
        }
        check_against_brute(mask, "islands-and-edge");
    }
    {
        Mask mask = make_mask(121, 81, 5);
        mask.obstacle[30 * mask.width + 40] = 1;
        mask.obstacle[30 * mask.width + 80] = 1;
        mask.obstacle[70 * mask.width + 40] = 1;
        mask.obstacle[70 * mask.width + 80] = 1;
        check_against_brute(mask, "four-way-tie");
        DistanceResult result = solve_distance_field(mask);
        const int center = 50 * mask.width + 60;
        assert(result.distance_squared[center] == 20 * 20 + 20 * 20);
        assert(result.owner_index[center] == 30 * mask.width + 40);
        const int row_mid = 30 * mask.width + 60;
        assert(result.distance_squared[row_mid] == 20 * 20);
        assert(result.owner_index[row_mid] == 30 * mask.width + 40);
    }
}

void test_random_masks() {
    std::mt19937_64 rng(0xC0FFEEULL);
    for (int seed = 1; seed <= 300; ++seed) {
        const int32_t width = 1 + static_cast<int32_t>(rng() % 41);
        const int32_t height = 1 + static_cast<int32_t>(rng() % 37);
        Mask mask = make_mask(width, height, static_cast<uint8_t>(seed % 9));
        const double probability = static_cast<double>(rng() % 101) / 100.0;
        std::bernoulli_distribution take(probability);
        for (uint8_t& value : mask.obstacle) value = take(rng) ? 1 : 0;
        if (seed % 17 == 0) {
            std::fill(mask.obstacle.begin(), mask.obstacle.end(), 1);
        }
        if (seed % 19 == 0) {
            std::fill(mask.obstacle.begin(), mask.obstacle.end(), 0);
        }
        check_against_brute(mask, ("random-" + std::to_string(seed)).c_str());

        DistanceResult first = solve_distance_field(mask);
        DistanceResult second = solve_distance_field(mask);
        assert(first.distance_squared == second.distance_squared);
        assert(first.owner_index == second.owner_index);
    }
}

}  // namespace

int main() {
    test_fixed_shapes();
    test_random_masks();
    std::cout << "test_kernel: all brute-force tie/shape checks passed\n";
    return 0;
}
