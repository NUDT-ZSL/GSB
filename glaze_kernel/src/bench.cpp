#include <algorithm>
#include <cmath>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

#include "glaze/kernel.hpp"

namespace {

using glaze::u32;
using glaze::u64;

u64 parse_u64(const std::string& text, const std::string& option) {
    std::size_t used = 0;
    unsigned long long value = 0;
    try {
        value = std::stoull(text, &used, 10);
    } catch (const std::exception&) {
        throw std::runtime_error(option + " expects an integer");
    }
    if (used != text.size()) {
        throw std::runtime_error(option + " has trailing text");
    }
    return static_cast<u64>(value);
}

}  // namespace

int main(int argc, char** argv) {
    try {
        std::string input;
        std::string output;
        u64 calls = 201;
        u64 warmup = 31;
        glaze::u32 cutoff = glaze::kDefaultCutoff;

        for (int i = 1; i < argc; ++i) {
            const std::string option = argv[i];
            auto next_value = [&]() -> std::string {
                if (i + 1 >= argc) {
                    throw std::runtime_error("missing value for " + option);
                }
                return argv[++i];
            };
            if (option == "--input") {
                input = next_value();
            } else if (option == "--output") {
                output = next_value();
            } else if (option == "--calls") {
                calls = parse_u64(next_value(), option);
            } else if (option == "--warmup") {
                warmup = parse_u64(next_value(), option);
            } else if (option == "--cutoff") {
                cutoff = static_cast<u32>(parse_u64(next_value(), option));
            } else if (option == "--help" || option == "-h") {
                std::cout << "Usage: glaze_bench --input CORPUS.glz [--calls 201] "
                             "[--warmup 31] [--cutoff 4] [--output bench.json]\n";
                return 0;
            } else {
                throw std::runtime_error("unknown option: " + option);
            }
        }
        if (input.empty()) {
            throw std::runtime_error("--input is required");
        }
        if (calls == 0 || warmup >= calls) {
            throw std::runtime_error("calls must be positive and greater than warmup");
        }

        const glaze::Options options{cutoff};
        std::vector<double> latencies_ms;
        latencies_ms.reserve(static_cast<std::size_t>(calls - warmup));
        u64 total_codes_per_call = 0;
        u64 checksum = 0;

        for (u64 iteration = 0; iteration < calls; ++iteration) {
            const double started = glaze::monotonic_milliseconds();
            glaze::AnalysisResult result = glaze::analyze_paths({input}, options);
            const double elapsed = glaze::monotonic_milliseconds() - started;
            if (iteration >= warmup) {
                latencies_ms.push_back(elapsed);
            }
            total_codes_per_call = result.summary.total_codes;
            checksum ^= result.summary.batch_count;
            checksum ^= result.summary.group_count;
            for (const glaze::BatchAccount& batch : result.batches) {
                checksum += batch.sort_position + batch.group_index + batch.group_lcp;
            }
        }

        std::vector<double> sorted = latencies_ms;
        std::sort(sorted.begin(), sorted.end());
        const double min_ms = sorted.front();
        const double max_ms = sorted.back();
        const double p50_ms = glaze::percentile_nearest_rank(latencies_ms, 0.50);
        const double p95_ms = glaze::percentile_nearest_rank(latencies_ms, 0.95);
        const double p99_ms = glaze::percentile_nearest_rank(latencies_ms, 0.99);
        double sum_ms = 0.0;
        double throughput_sum = 0.0;
        for (double latency : latencies_ms) {
            sum_ms += latency;
            throughput_sum += static_cast<double>(total_codes_per_call) / (latency / 1000.0);
        }
        const double mean_ms = sum_ms / static_cast<double>(latencies_ms.size());
        const double sum_seconds = sum_ms / 1000.0;
        const double aggregate_throughput =
            static_cast<double>(total_codes_per_call) *
            static_cast<double>(latencies_ms.size()) / sum_seconds;
        const double mean_call_throughput =
            throughput_sum / static_cast<double>(latencies_ms.size());
        const u64 peak_rss_kib = glaze::current_peak_rss_kib();

        std::ostringstream out;
        out << std::fixed << std::setprecision(6);
        out << "{\n"
            << "  \"schema\": \"glaze-bench/v1\",\n"
            << "  \"input\": ";
        {
            std::string escaped;
            for (char ch : input) {
                if (ch == '"' || ch == '\\') {
                    escaped.push_back('\\');
                }
                escaped.push_back(ch);
            }
            out << '"' << escaped << "\",\n";
        }
        out << "  \"measured_calls\": " << latencies_ms.size() << ",\n"
            << "  \"warmup_calls\": " << warmup << ",\n"
            << "  \"cutoff\": " << cutoff << ",\n"
            << "  \"codes_per_call\": " << total_codes_per_call << ",\n"
            << "  \"latency_ms\": {\"min\": " << min_ms << ", \"mean\": " << mean_ms
            << ", \"p50\": " << p50_ms << ", \"p95\": " << p95_ms
            << ", \"p99\": " << p99_ms << ", \"max\": " << max_ms << "},\n"
            << "  \"sum_latency_seconds\": " << sum_seconds << ",\n"
            << "  \"aggregate_throughput_codes_per_second\": " << aggregate_throughput
            << ",\n"
            << "  \"mean_call_throughput_codes_per_second\": " << mean_call_throughput
            << ",\n"
            << "  \"peak_rss_kib\": " << peak_rss_kib << ",\n"
            << "  \"checksum\": " << checksum << "\n"
            << "}\n";

        if (!output.empty()) {
            std::ofstream file(output, std::ios::binary | std::ios::trunc);
            if (!file) {
                throw std::runtime_error("cannot write " + output);
            }
            file << out.str();
        }
        std::cout << "glaze_bench: codes=" << total_codes_per_call
                  << " calls=" << latencies_ms.size()
                  << " p95_ms=" << p95_ms << " max_ms=" << max_ms
                  << " throughput_codes/s=" << aggregate_throughput
                  << " peak_rss_kib=" << peak_rss_kib << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "glaze_bench: " << error.what() << '\n';
        return 1;
    }
}
