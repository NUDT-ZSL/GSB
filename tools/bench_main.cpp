#include "ivk/kernel.hpp"
#include "ivk/model.hpp"
#include "ivk/parser.hpp"
#include "ivk/util.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <fstream>
#include <iostream>
#include <numeric>
#include <random>
#include <sstream>
#include <string>
#include <thread>
#include <sys/resource.h>
#include <vector>

namespace {

struct SplitMix64 {
    std::uint64_t state;
    explicit SplitMix64(std::uint64_t seed) : state(seed) {}
    std::uint64_t next() {
        std::uint64_t z = (state += 0x9e3779b97f4a7c15ULL);
        z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
        z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
        return z ^ (z >> 31);
    }
};

struct ProfileConfig {
    std::string name;
    std::size_t samples_per_batch;
    std::size_t sites_per_sample;
    std::size_t interval_declarations;
    double zero_site_ratio;
    std::size_t duplicate_rows;
};

std::int64_t read_rss_kib() {
    std::ifstream status("/proc/self/status");
    std::string key;
    std::int64_t value = 0;
    std::string unit;
    while (status >> key) {
        if (key == "VmRSS:") {
            status >> value >> unit;
            return value;
        }
        std::string rest;
        std::getline(status, rest);
    }
    return -1;
}

std::int64_t peak_rss_kib() {
    struct rusage usage {};
    if (getrusage(RUSAGE_SELF, &usage) == 0) {
        return static_cast<std::int64_t>(usage.ru_maxrss);
    }
    return -1;
}

std::vector<ivk::IntervalDeclaration> make_panel(const ProfileConfig& config,
                                                 std::uint64_t seed) {
    const std::size_t unique_count =
        config.interval_declarations - config.duplicate_rows;
    constexpr std::int64_t coordinate_max = 10'000'000;
    std::vector<std::int64_t> boundary(unique_count + 1);
    for (std::size_t i = 0; i <= unique_count; ++i) {
        boundary[i] =
            static_cast<std::int64_t>(static_cast<std::int64_t>(i) * coordinate_max /
                                      static_cast<std::int64_t>(unique_count));
    }
    boundary[unique_count] = coordinate_max;

    std::vector<ivk::IntervalDeclaration> panel;
    panel.reserve(config.interval_declarations);
    for (std::size_t i = 0; i < unique_count; ++i) {
        ivk::IntervalDeclaration interval;
        interval.interval_id = "I" + std::to_string(i + 1);
        interval.declaration_uid = interval.interval_id + "#base";
        interval.start = boundary[i];
        interval.end = boundary[i + 1];
        interval.target_labels.push_back("G" + std::to_string(i % 4));
        panel.push_back(interval);
    }

    SplitMix64 rng(seed ^ 0xD1B54A32D192ED03ULL);
    for (std::size_t duplicate = 0; duplicate < config.duplicate_rows;
         ++duplicate) {
        const std::size_t source = rng.next() % unique_count;
        ivk::IntervalDeclaration copy = panel[source];
        copy.declaration_uid = copy.interval_id + "#duplicate-" +
                               std::to_string(duplicate + 1);
        copy.target_labels = panel[source].target_labels;
        panel.push_back(copy);
    }

    std::shuffle(panel.begin(), panel.end(),
                  std::mt19937_64(seed ^ 0x243F6A8885A308D3ULL));
    for (std::size_t row = 0; row < panel.size(); ++row) {
        panel[row].row_index = row;
        if (panel[row].declaration_uid.empty()) {
            panel[row].declaration_uid =
                panel[row].interval_id + "#" + std::to_string(row + 1);
        }
    }
    return panel;
}

std::vector<ivk::SampleRecord> make_samples(const ProfileConfig& config,
                                           std::size_t batch_index,
                                           std::uint64_t seed) {
    SplitMix64 rng(seed + batch_index * 0x9E3779B97F4A7C15ULL + 17ULL);
    static const std::int64_t depth_choices[] = {1, 4, 8, 12, 16, 24, 32, 64};
    constexpr std::int64_t coordinate_max = 10'000'000;

    std::vector<ivk::SampleRecord> samples;
    samples.reserve(config.samples_per_batch);
    for (std::size_t i = 0; i < config.samples_per_batch; ++i) {
        ivk::SampleRecord sample;
        char id_buffer[32];
        std::snprintf(id_buffer, sizeof(id_buffer), "S%06zu", i);
        sample.sample_id = id_buffer;
        sample.group_label = "G" + std::to_string(i % 8);
        sample.labels.push_back(sample.group_label);

        const bool forced_zero =
            config.zero_site_ratio > 0.0 && (i % 5 == 4);
        if (forced_zero) {
            samples.push_back(std::move(sample));
            continue;
        }

        sample.positions.reserve(config.sites_per_sample);
        sample.depths.reserve(config.sites_per_sample);
        for (std::size_t site = 0; site < config.sites_per_sample; ++site) {
            sample.positions.push_back(
                static_cast<std::int64_t>(rng.next() %
                                          static_cast<std::uint64_t>(
                                              coordinate_max -
                                              static_cast<std::int64_t>(
                                                  config.sites_per_sample))));
            sample.depths.push_back(
                depth_choices[rng.next() %
                              (sizeof(depth_choices) / sizeof(depth_choices[0]))]);
        }
        std::sort(sample.positions.begin(), sample.positions.end());
        for (std::size_t site = 1; site < sample.positions.size(); ++site) {
            if (sample.positions[site] <= sample.positions[site - 1]) {
                sample.positions[site] = sample.positions[site - 1] + 1;
            }
        }
        samples.push_back(std::move(sample));
    }
    return samples;
}

double percentile_ms(std::vector<double> values, double fraction) {
    std::sort(values.begin(), values.end());
    if (values.empty()) return 0.0;
    const std::size_t index = static_cast<std::size_t>(
        std::ceil(fraction * static_cast<double>(values.size()))) - 1;
    return values[std::min(index, values.size() - 1)];
}

int run_profile(const ProfileConfig& config, std::size_t batches,
                std::uint64_t seed, const std::string& output_path,
                unsigned thread_count) {
    const std::vector<ivk::ViewSpec> views =
        ivk::make_depth_views({8, 24});
    const std::vector<ivk::IntervalDeclaration> panel =
        make_panel(config, seed);

    std::vector<double> kernel_ms;
    kernel_ms.reserve(batches);
    std::uint64_t checksum = 0;
    std::int64_t rss_at_100_kib = -1;

    const auto overall_start = std::chrono::steady_clock::now();
    for (std::size_t batch = 0; batch < batches; ++batch) {
        std::vector<ivk::SampleRecord> samples =
            make_samples(config, batch, seed);
        const auto start = std::chrono::steady_clock::now();
        ivk::BatchResult result = ivk::process_batch_parallel(
            samples, panel, views, thread_count);
        const auto finish = std::chrono::steady_clock::now();
        const double elapsed_ms =
            std::chrono::duration<double, std::milli>(finish - start).count();
        kernel_ms.push_back(elapsed_ms);
        checksum += result.intervals.size();
        if (batch + 1 == 100) {
            rss_at_100_kib = read_rss_kib();
        }
        if (batch + 1 == batches) {
            checksum += result.intervals[0].coverage[0].covered_sites;
        }
    }
    const auto overall_finish = std::chrono::steady_clock::now();
    const double wall_seconds =
        std::chrono::duration<double>(overall_finish - overall_start).count();
    const double kernel_seconds =
        std::accumulate(kernel_ms.begin(), kernel_ms.end(), 0.0) / 1000.0;
    const std::int64_t rss_final_kib = read_rss_kib();
    const std::int64_t rss_peak_kib = peak_rss_kib();
    const double p95_ms = percentile_ms(kernel_ms, 0.95);
    const double max_ms = kernel_ms.empty() ? 0.0 : *std::max_element(
                                                       kernel_ms.begin(),
                                                       kernel_ms.end());
    const double mean_ms = kernel_seconds * 1000.0 /
                           static_cast<double>(kernel_ms.empty() ? 1 : kernel_ms.size());
    const std::uint64_t total_samples =
        static_cast<std::uint64_t>(batches) * config.samples_per_batch;
    const double kernel_rps =
        static_cast<double>(total_samples) / std::max(kernel_seconds, 1e-12);
    const double wall_rps =
        static_cast<double>(total_samples) / std::max(wall_seconds, 1e-12);
    const double rss_growth =
        rss_at_100_kib > 0 && rss_final_kib > 0
            ? static_cast<double>(rss_final_kib) /
                  static_cast<double>(rss_at_100_kib)
            : 0.0;

    std::ostringstream json;
    json << "{\n";
    json << "  \"schema\": \"ivk-bench/v1\",\n";
    json << "  \"profile\": " << ivk::util::json_quote(config.name) << ",\n";
    json << "  \"seed\": " << seed << ",\n";
    json << "  \"batches\": " << batches << ",\n";
    json << "  \"samples_per_batch\": " << config.samples_per_batch << ",\n";
    json << "  \"sites_per_sample\": " << config.sites_per_sample << ",\n";
    json << "  \"interval_declarations\": " << config.interval_declarations << ",\n";
    json << "  \"zero_site_ratio\": " << config.zero_site_ratio << ",\n";
    json << "  \"duplicate_rows\": " << config.duplicate_rows << ",\n";
    json << "  \"threads\": " << thread_count << ",\n";
    json << "  \"total_samples\": " << total_samples << ",\n";
    json << "  \"kernel_seconds\": " << kernel_seconds << ",\n";
    json << "  \"wall_seconds_including_generation\": " << wall_seconds << ",\n";
    json << "  \"throughput_samples_per_second_kernel\": " << kernel_rps << ",\n";
    json << "  \"throughput_samples_per_second_wall\": " << wall_rps << ",\n";
    json << "  \"mean_call_ms\": " << mean_ms << ",\n";
    json << "  \"p95_call_ms\": " << p95_ms << ",\n";
    json << "  \"max_call_ms\": " << max_ms << ",\n";
    json << "  \"p95_over_max\": " << (max_ms > 0 ? p95_ms / max_ms : 0.0) << ",\n";
    json << "  \"max_over_p95\": " << (p95_ms > 0 ? max_ms / p95_ms : 0.0) << ",\n";
    json << "  \"rss_at_batch_100_kib\": " << rss_at_100_kib << ",\n";
    json << "  \"rss_at_final_kib\": " << rss_final_kib << ",\n";
    json << "  \"rss_peak_kib\": " << rss_peak_kib << ",\n";
    json << "  \"rss_peak_mib\": " << static_cast<double>(rss_peak_kib) / 1024.0
         << ",\n";
    json << "  \"rss_growth_final_over_100\": " << rss_growth << ",\n";
    json << "  \"checksum\": " << checksum << "\n";
    json << "}\n";

    if (!output_path.empty()) {
        std::ofstream output(output_path, std::ios::trunc);
        if (!output) {
            std::cerr << "cannot write bench report: " << output_path << '\n';
            return 1;
        }
        output << json.str();
    }
    std::cout << json.str();
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    try {
        std::string profile_name = "baseline";
        std::size_t batches = 0;
        std::uint64_t seed = 20261211ULL;
        std::string output_path;
        unsigned threads = 8;
        for (int i = 1; i < argc; ++i) {
            std::string arg = argv[i];
            auto value = [&](const std::string& name) -> std::string {
                if (i + 1 >= argc) throw ivk::FormatError("missing value for " + name);
                return argv[++i];
            };
            if (arg == "--profile") profile_name = value(arg);
            else if (arg == "--batches") batches = static_cast<std::size_t>(
                ivk::util::parse_size(value(arg), "--batches"));
            else if (arg == "--seed") seed = static_cast<std::uint64_t>(
                std::stoull(value(arg)));
            else if (arg == "--threads")
                threads = static_cast<unsigned>(
                    ivk::util::parse_size(value(arg), "--threads"));
            else if (arg == "--out") output_path = value(arg);
            else if (arg == "-h" || arg == "--help") {
                std::cout << "usage: interval-bench --profile baseline|scale "
                             "[--batches N] [--threads N] [--seed S] "
                             "[--out report.json]\n";
                return 0;
            } else {
                throw ivk::FormatError("unknown argument: " + arg);
            }
        }

        ProfileConfig config;
        if (profile_name == "baseline") {
            config = {"baseline", 1000, 200, 256, 0.0, 16};
            if (batches == 0) batches = 2000;
        } else if (profile_name == "scale") {
            config = {"scale-3x", 3000, 600, 768, 0.20, 48};
            if (batches == 0) batches = 64;
        } else {
            throw ivk::FormatError("unknown profile: " + profile_name);
        }
        return run_profile(config, batches, seed, output_path, threads);
    } catch (const std::exception& error) {
        std::cerr << "interval-bench: error: " << error.what() << '\n';
        return 1;
    }
}
