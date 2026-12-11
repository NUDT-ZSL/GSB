#include "gsb/network.hpp"
#include "generator.hpp"
#include "io.hpp"

#include <algorithm>
#include <charconv>
#include <chrono>
#include <cctype>
#include <cmath>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <map>
#include <optional>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace {

using gsb::network::BuildOptions;
using gsb::network::GenerateOptions;
using gsb::network::NetworkKernel;
using gsb::network::Result;

struct Arguments {
    std::string command;
    std::map<std::string, std::string> values;
    std::vector<std::string> flags;

    bool has(const std::string& key) const {
        return values.find(key) != values.end() ||
               std::find(flags.begin(), flags.end(), key) != flags.end();
    }

    std::string get(const std::string& key, std::string fallback = {}) const {
        const auto found = values.find(key);
        return found == values.end() ? fallback : found->second;
    }

    std::uint64_t get_u64(const std::string& key, std::uint64_t fallback) const {
        const std::string text = get(key);
        if (text.empty()) {
            return fallback;
        }
        std::uint64_t value = 0;
        const auto parsed =
            std::from_chars(text.data(), text.data() + text.size(), value);
        if (parsed.ec != std::errc{} || parsed.ptr != text.data() + text.size()) {
            throw std::invalid_argument("invalid unsigned integer for --" + key);
        }
        return value;
    }

    double get_double(const std::string& key, double fallback) const {
        const std::string text = get(key);
        if (text.empty()) {
            return fallback;
        }
        std::size_t consumed = 0;
        const double value = std::stod(text, &consumed);
        if (consumed != text.size() || !std::isfinite(value)) {
            throw std::invalid_argument("invalid number for --" + key);
        }
        return value;
    }
};

Arguments parse_arguments(int argc, char** argv) {
    if (argc < 2) {
        throw std::invalid_argument("missing command");
    }
    Arguments arguments;
    arguments.command = argv[1];
    for (int index = 2; index < argc; ++index) {
        std::string token = argv[index];
        if (token.rfind("--", 0) != 0) {
            throw std::invalid_argument("unexpected positional argument: " + token);
        }
        token.erase(0, 2);
        if (token.find('=') != std::string::npos) {
            const std::size_t split = token.find('=');
            arguments.values.emplace(token.substr(0, split),
                                     token.substr(split + 1));
            continue;
        }
        if (index + 1 < argc && std::string(argv[index + 1]).rfind("--", 0) != 0) {
            arguments.values.emplace(token, argv[++index]);
        } else {
            arguments.flags.push_back(token);
        }
    }
    return arguments;
}

void usage(std::ostream& out) {
    out <<
        "gsb_net - deterministic sparse normal-equation kernel\n\n"
        "Commands:\n"
        "  generate --out DIR [--profile base|3x|mixed|tiny] [--seed N]\n"
        "  analyze  --points FILE --edges FILE --out DIR\n"
        "           [--batch-size N] [--shuffle-seed N] [--edges-first]\n"
        "           [--correction-limit X] [--long-chain-threshold N] [--no-csr]\n"
        "  bench    --points FILE --edges FILE [--calls N] [--batch-size N]\n"
        "           [--shuffle-seed N] [--out FILE]\n"
        "  serve\n"
        "  selftest\n\n"
        "Convenience: --corpus DIR expands to DIR/points.tsv and DIR/edges.tsv.\n";
}

std::filesystem::path corpus_points(const Arguments& arguments) {
    if (arguments.has("points")) {
        return arguments.get("points");
    }
    if (arguments.has("corpus")) {
        return std::filesystem::path(arguments.get("corpus")) / "points.tsv";
    }
    throw std::invalid_argument("missing --points or --corpus");
}

std::filesystem::path corpus_edges(const Arguments& arguments) {
    if (arguments.has("edges")) {
        return arguments.get("edges");
    }
    if (arguments.has("corpus")) {
        return std::filesystem::path(arguments.get("corpus")) / "edges.tsv";
    }
    throw std::invalid_argument("missing --edges or --corpus");
}

BuildOptions options_from(const Arguments& arguments) {
    BuildOptions options;
    options.correction_limit =
        arguments.get_double("correction-limit", options.correction_limit);
    options.long_chain_threshold = static_cast<std::uint32_t>(
        arguments.get_u64("long-chain-threshold", options.long_chain_threshold));
    options.mark_long_chain_ends = !arguments.has("no-long-chain-ends");
    return options;
}

Result load_and_build(const Arguments& arguments) {
    NetworkKernel kernel;
    kernel.reserve(200000, 2000000);
    const std::size_t batch_size = static_cast<std::size_t>(
        arguments.get_u64("batch-size", 8192));
    const std::filesystem::path points_path = corpus_points(arguments);
    const std::filesystem::path edges_path = corpus_edges(arguments);
    if (arguments.has("edges-first")) {
        gsb::network::io::load_edges_file(edges_path, kernel, batch_size);
        gsb::network::io::load_points_file(points_path, kernel, batch_size);
    } else {
        gsb::network::io::load_points_file(points_path, kernel, batch_size);
        gsb::network::io::load_edges_file(edges_path, kernel, batch_size);
    }
    if (arguments.has("shuffle-seed")) {
        kernel.shuffle_submission_order(
            arguments.get_u64("shuffle-seed", 0));
    }
    return kernel.build(options_from(arguments));
}

int command_generate(const Arguments& arguments) {
    if (!arguments.has("out")) {
        throw std::invalid_argument("generate requires --out DIR");
    }
    GenerateOptions options;
    options.output_directory = arguments.get("out");
    options.profile = arguments.get("profile", "base");
    options.seed = arguments.get_u64("seed", 20261211);
    const auto summary = gsb::network::generate_corpus(options);
    std::cout << "generated"
              << " points=" << summary.points
              << " edges=" << summary.edges
              << " bands=" << summary.bands
              << " dense_row=" << summary.dense_row_neighbors
              << " chain_vertices=" << summary.long_chain_vertices
              << " duplicate_records=" << summary.duplicate_records
              << " voided_records=" << summary.voided_records
              << " self_loops=" << summary.self_loop_records
              << " isolated=" << summary.isolated_points << '\n';
    return 0;
}

int command_analyze(const Arguments& arguments) {
    if (!arguments.has("out")) {
        throw std::invalid_argument("analyze requires --out DIR");
    }
    Result result = load_and_build(arguments);
    gsb::network::io::write_result(
        result, arguments.get("out"), !arguments.has("no-csr"));
    const auto& stats = result.stats();
    std::cout << "analyze_ok"
              << " points=" << stats.unique_points
              << " edges=" << stats.input_edges
              << " accepted_edges=" << stats.accepted_edges
              << " csr_nnz=" << stats.csr_nonzeros
              << " accepted_points=" << stats.accepted_points
              << " rejected_points=" << stats.rejected_points
              << " retest_edges=" << stats.retest_edges
              << " compute_ms=" << result.elapsed_compute_ms() << '\n';
    return 0;
}

double percentile(std::vector<double> values, double fraction) {
    if (values.empty()) {
        return 0.0;
    }
    std::sort(values.begin(), values.end());
    const double position = fraction * static_cast<double>(values.size() - 1);
    const std::size_t lower = static_cast<std::size_t>(std::floor(position));
    const std::size_t upper = static_cast<std::size_t>(std::ceil(position));
    if (lower == upper) {
        return values[lower];
    }
    const double weight = position - static_cast<double>(lower);
    return values[lower] * (1.0 - weight) + values[upper] * weight;
}

std::uint64_t peak_rss_kib() {
    std::ifstream status("/proc/self/status");
    std::string line;
    while (std::getline(status, line)) {
        if (line.rfind("VmHWM:", 0) == 0) {
            std::istringstream input(line.substr(6));
            std::uint64_t value = 0;
            input >> value;
            return value;
        }
    }
    return 0;
}

int command_bench(const Arguments& arguments) {
    Result result = load_and_build(arguments);
    const std::uint64_t warmup = arguments.get_u64("warmup", 20);
    const std::uint64_t requested_calls = arguments.get_u64("calls", 500);
    if (requested_calls == 0) {
        throw std::invalid_argument("--calls must be positive");
    }

    struct RowChunk {
        std::size_t begin = 0;
        std::size_t end = 0;
        std::uint64_t nonzeros = 0;
    };
    std::vector<RowChunk> chunks;
    const std::uint64_t nonzero_budget =
        arguments.get_u64("batch-nonzeros", 0);
    if (nonzero_budget > 0) {
        const auto& offsets = result.row_offsets();
        std::size_t begin = 0;
        std::uint64_t count = 0;
        for (std::size_t row = 0; row < result.points().size(); ++row) {
            const std::uint64_t row_nonzeros = offsets[row + 1] - offsets[row];
            if (row > begin && count > 0 &&
                count + row_nonzeros > nonzero_budget) {
                chunks.push_back(
                    RowChunk{begin, row, offsets[row] - offsets[begin]});
                begin = row;
                count = 0;
            }
            count += row_nonzeros;
        }
        chunks.push_back(RowChunk{begin, result.points().size(),
                                  offsets.back() - offsets[begin]});
    } else {
        chunks.push_back(RowChunk{0, result.points().size(),
                                  result.stats().csr_nonzeros});
    }
    const std::uint64_t chunks_per_pass =
        static_cast<std::uint64_t>(chunks.size());
    const std::uint64_t passes =
        std::max<std::uint64_t>(1, (requested_calls + chunks_per_pass - 1) /
                                       chunks_per_pass);
    const std::uint64_t calls = passes * chunks_per_pass;

    for (std::uint64_t index = 0; index < warmup; ++index) {
        const RowChunk& chunk = chunks[index % chunks.size()];
        if (!result.recompute_rows(chunk.begin, chunk.end, false)) {
            throw std::runtime_error("recompute failed");
        }
    }
    std::vector<double> latencies;
    latencies.reserve(static_cast<std::size_t>(calls));
    double total_ms = 0.0;
    std::uint64_t total_nonzeros = 0;
    for (std::uint64_t pass = 0; pass < passes; ++pass) {
        for (const RowChunk& chunk : chunks) {
            const auto started = std::chrono::steady_clock::now();
            if (!result.recompute_rows(chunk.begin, chunk.end, false)) {
                throw std::runtime_error("recompute failed");
            }
            const auto finished = std::chrono::steady_clock::now();
            const double elapsed =
                std::chrono::duration<double, std::milli>(finished - started)
                    .count();
            latencies.push_back(elapsed);
            total_ms += elapsed;
            total_nonzeros += chunk.nonzeros;
        }
    }
    result.recompute();
    const auto& stats = result.stats();
    const double throughput =
        total_ms > 0.0
            ? static_cast<double>(total_nonzeros) / (total_ms / 1000.0)
            : 0.0;
    const double p50 = percentile(latencies, 0.50);
    const double p95 = percentile(latencies, 0.95);
    const double p99 = percentile(latencies, 0.99);
    const double maximum = *std::max_element(latencies.begin(), latencies.end());
    const std::uint64_t peak_rss = peak_rss_kib();

    std::ostringstream report;
    report << "{\n"
           << "  \"format\": \"gsb-sparse-bench-v1\",\n"
           << "  \"calls\": " << calls << ",\n"
           << "  \"warmup_calls\": " << warmup << ",\n"
           << "  \"mode\": \""
           << (nonzero_budget > 0 ? "nonzero-budget" : "whole-graph")
           << "\",\n"
           << "  \"batch_nonzeros\": " << nonzero_budget << ",\n"
           << "  \"row_chunks_per_pass\": " << chunks.size() << ",\n"
           << "  \"points\": " << stats.unique_points << ",\n"
           << "  \"edges\": " << stats.input_edges << ",\n"
           << "  \"bands\": " << stats.band_count << ",\n"
           << "  \"csr_nonzeros_per_call\": " << stats.csr_nonzeros << ",\n"
           << "  \"total_nonzeros\": " << total_nonzeros << ",\n"
           << "  \"elapsed_ms\": " << std::setprecision(17)
           << total_ms << ",\n"
           << "  \"throughput_nonzeros_per_s\": " << std::setprecision(17)
           << throughput << ",\n"
           << "  \"p50_ms\": " << std::setprecision(17) << p50 << ",\n"
           << "  \"p95_ms\": " << std::setprecision(17) << p95 << ",\n"
           << "  \"p99_ms\": " << std::setprecision(17) << p99 << ",\n"
           << "  \"max_ms\": " << std::setprecision(17) << maximum << ",\n"
           << "  \"peak_rss_kib\": " << peak_rss << "\n"
           << "}\n";
    const std::string text = report.str();
    if (arguments.has("out")) {
        std::ofstream out(arguments.get("out"), std::ios::binary);
        out << text;
        std::cout << "bench_ok"
                  << " calls=" << calls
                  << " csr_nnz=" << stats.csr_nonzeros
                  << " throughput_nz_per_s=" << throughput
                  << " p95_ms=" << p95
                  << " max_ms=" << maximum
                  << " peak_rss_kib=" << peak_rss << '\n';
    } else {
        std::cout << text;
    }
    return 0;
}

std::vector<std::string> split_command(std::string_view line) {
    std::vector<std::string> tokens;
    std::size_t index = 0;
    while (index < line.size()) {
        while (index < line.size() &&
               std::isspace(static_cast<unsigned char>(line[index])) != 0) {
            ++index;
        }
        if (index >= line.size()) {
            break;
        }
        std::string token;
        if (line[index] == '"') {
            ++index;
            while (index < line.size() && line[index] != '"') {
                if (line[index] == '\\' && index + 1 < line.size()) {
                    ++index;
                }
                token.push_back(line[index++]);
            }
            if (index < line.size()) {
                ++index;
            }
        } else {
            while (index < line.size() &&
                   std::isspace(static_cast<unsigned char>(line[index])) == 0) {
                token.push_back(line[index++]);
            }
        }
        tokens.push_back(std::move(token));
    }
    return tokens;
}

int command_serve() {
    NetworkKernel kernel;
    std::optional<Result> result;
    std::string line;
    while (std::getline(std::cin, line)) {
        const std::vector<std::string> tokens = split_command(line);
        if (tokens.empty()) {
            continue;
        }
        std::string command = tokens[0];
        std::transform(command.begin(), command.end(), command.begin(),
                       [](unsigned char ch) {
                           return static_cast<char>(std::toupper(ch));
                       });
        try {
            if (command == "QUIT" || command == "EXIT") {
                std::cout << "{\"ok\":true,\"bye\":true}\n" << std::flush;
                return 0;
            }
            if (command == "PING") {
                std::cout << "{\"ok\":true,\"pong\":true}\n" << std::flush;
                continue;
            }
            if (command == "RESET") {
                kernel.clear();
                result.reset();
                std::cout << "{\"ok\":true,\"reset\":true}\n" << std::flush;
                continue;
            }
            if (command == "POINTS" || command == "EDGES") {
                if (tokens.size() < 2) {
                    throw std::invalid_argument("missing file path");
                }
                const std::size_t batch =
                    tokens.size() >= 3
                        ? static_cast<std::size_t>(std::stoull(tokens[2]))
                        : std::size_t{8192};
                if (command == "POINTS") {
                    gsb::network::io::load_points_file(tokens[1], kernel, batch);
                } else {
                    gsb::network::io::load_edges_file(tokens[1], kernel, batch);
                }
                std::cout << "{\"ok\":true,\"ingested\":\"" << command
                          << "\",\"points\":" << kernel.point_input_count()
                          << ",\"edges\":" << kernel.edge_input_count() << "}\n"
                          << std::flush;
                continue;
            }
            if (command == "SHUFFLE") {
                const std::uint64_t seed =
                    tokens.size() >= 2 ? std::stoull(tokens[1]) : 0;
                kernel.shuffle_submission_order(seed);
                std::cout << "{\"ok\":true,\"shuffled\":" << seed << "}\n"
                          << std::flush;
                continue;
            }
            if (command == "BUILD") {
                BuildOptions options;
                if (tokens.size() >= 2) {
                    options.correction_limit = std::stod(tokens[1]);
                }
                result = kernel.build(options);
                const auto& stats = result->stats();
                std::cout << "{\"ok\":true,\"csr_nonzeros\":"
                          << stats.csr_nonzeros << ",\"accepted_points\":"
                          << stats.accepted_points << ",\"rejected_points\":"
                          << stats.rejected_points << ",\"p95_ms\":"
                          << result->elapsed_compute_ms() << "}\n"
                          << std::flush;
                continue;
            }
            if (command == "WRITE") {
                if (!result.has_value()) {
                    throw std::runtime_error("BUILD has not run");
                }
                if (tokens.size() < 2) {
                    throw std::invalid_argument("missing output directory");
                }
                gsb::network::io::write_result(*result, tokens[1], true);
                std::cout << "{\"ok\":true,\"written\":\"" << tokens[1]
                          << "\"}\n" << std::flush;
                continue;
            }
            if (command == "SUMMARY") {
                if (!result.has_value()) {
                    throw std::runtime_error("BUILD has not run");
                }
                const auto& stats = result->stats();
                std::cout << "{\"ok\":true,\"points\":"
                          << stats.unique_points << ",\"edges\":"
                          << stats.input_edges << ",\"csr_nonzeros\":"
                          << stats.csr_nonzeros << ",\"accepted_points\":"
                          << stats.accepted_points << ",\"rejected_points\":"
                          << stats.rejected_points << ",\"retest_edges\":"
                          << stats.retest_edges << "}\n" << std::flush;
                continue;
            }
            if (command == "CORRECTION") {
                if (!result.has_value()) {
                    throw std::runtime_error("BUILD has not run");
                }
                if (tokens.size() < 2) {
                    throw std::invalid_argument("missing point id");
                }
                const auto& points = result->points();
                const auto found = std::find_if(
                    points.begin(), points.end(),
                    [&tokens](const auto& point) { return point.id == tokens[1]; });
                if (found == points.end()) {
                    throw std::invalid_argument("point not found");
                }
                const std::size_t point_index =
                    static_cast<std::size_t>(found - points.begin());
                std::cout << "{\"ok\":true,\"point_id\":\"" << found->id
                          << "\",\"accepted\":"
                          << (found->accepted ? "true" : "false")
                          << ",\"reason\":\"" << gsb::network::point_reason_name(
                                                     found->reason)
                          << "\",\"bands\":[";
                for (std::size_t band = 0; band < result->bands().size();
                     ++band) {
                    if (band != 0) {
                        std::cout << ',';
                    }
                    const auto& item = result->account(point_index, band);
                    std::cout << "{\"band\":\""
                              << result->bands()[band] << "\",\"correction\":"
                              << std::setprecision(17) << item.correction
                              << ",\"diag\":" << item.normal_diag
                              << ",\"rhs\":" << item.normal_rhs << '}';
                }
                std::cout << "]}\n" << std::flush;
                continue;
            }
            std::cout << "{\"ok\":false,\"error\":\"unknown command\"}\n"
                      << std::flush;
        } catch (const std::exception& error) {
            std::cout << "{\"ok\":false,\"error\":\"" << error.what()
                      << "\"}\n" << std::flush;
        }
    }
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc < 2) {
            usage(std::cerr);
            return 2;
        }
        const Arguments arguments = parse_arguments(argc, argv);
        if (arguments.command == "generate") {
            return command_generate(arguments);
        }
        if (arguments.command == "analyze" || arguments.command == "run") {
            return command_analyze(arguments);
        }
        if (arguments.command == "bench") {
            return command_bench(arguments);
        }
        if (arguments.command == "serve") {
            return command_serve();
        }
        if (arguments.command == "selftest") {
            NetworkKernel kernel;
            std::vector<gsb::network::PointInput> points = {
                {"A", 0, "控制点", true}, {"B", 10, "控制点", true}};
            kernel.add_points(points);
            std::vector<gsb::network::EdgeInput> edges = {
                {"A", "B", "0", 10, 1.0, false}};
            kernel.add_edges(edges);
            Result result = kernel.build();
            if (result.stats().accepted_edges != 1 ||
                result.entries().empty()) {
                std::cerr << "selftest failed\n";
                return 1;
            }
            std::cout << "selftest_ok\n";
            return 0;
        }
        if (arguments.command == "help" || arguments.command == "--help") {
            usage(std::cout);
            return 0;
        }
        usage(std::cerr);
        return 2;
    } catch (const std::exception& error) {
        std::cerr << "error: " << error.what() << '\n';
        return 1;
    }
}
