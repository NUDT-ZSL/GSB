#include "dfk/distance_kernel.hpp"

#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <iostream>
#include <vector>

using namespace dfk;
using Clock = std::chrono::steady_clock;

int main(int argc, char** argv) {
    if (argc < 2) {
        std::cerr << "usage: profile_kernel MASK [iterations]\n";
        return 2;
    }
    const int iterations = argc > 2 ? std::atoi(argv[2]) : 20;
    auto load_start = Clock::now();
    Mask mask = load_mask_file(argv[1]);
    mask.clearance_squared = 4;
    const double load_ms = std::chrono::duration<double, std::milli>(
        Clock::now() - load_start).count();

    for (int warm = 0; warm < 3; ++warm) {
        volatile auto sink = solve_distance_field(mask);
        (void)sink;
    }

    std::vector<double> solve_ms;
    std::vector<double> summary_ms;
    uint64_t checksum = 0;
    for (int i = 0; i < iterations; ++i) {
        auto start = Clock::now();
        DistanceResult result = solve_distance_field(mask);
        auto after_solve = Clock::now();
        MaskSummary summary = summarize_result(mask, result);
        auto after_summary = Clock::now();
        solve_ms.push_back(std::chrono::duration<double, std::milli>(after_solve - start).count());
        summary_ms.push_back(std::chrono::duration<double, std::milli>(after_summary - after_solve).count());
        checksum ^= summary.field_checksum;
    }
    auto stats = [](const std::vector<double>& values) {
        double sum = 0;
        double minimum = values.front();
        double maximum = values.front();
        std::vector<double> sorted = values;
        std::sort(sorted.begin(), sorted.end());
        for (double value : values) { sum += value; minimum = std::min(minimum, value); maximum = std::max(maximum, value); }
        return "mean=" + std::to_string(sum / values.size()) + " min=" + std::to_string(minimum) +
               " p95=" + std::to_string(sorted[static_cast<size_t>(0.95 * (sorted.size() - 1))]) +
               " max=" + std::to_string(maximum);
    };
    std::cout << "load_ms=" << load_ms << " cells=" << mask.width * mask.height
              << " checksum=" << checksum << '\n';
    std::cout << "solve " << stats(solve_ms) << '\n';
    std::cout << "summary " << stats(summary_ms) << '\n';
    return 0;
}
