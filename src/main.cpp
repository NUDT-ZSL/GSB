#include "gsb/runner.hpp"

#include <filesystem>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <string>
#include <string_view>

namespace {

std::string next_value(int& index, int argc, char** argv, std::string_view flag) {
    if (index + 1 >= argc) {
        throw std::runtime_error("missing value for " + std::string(flag));
    }
    return argv[++index];
}

void print_summary(const gsb::ReplaySummary& summary) {
    std::cout << "label=" << summary.label << " ok=" << (summary.ok ? "true" : "false")
              << " docs=" << summary.completed_docs << '/' << summary.expected_docs
              << " boundary=" << std::setprecision(9) << summary.boundary_consistency
              << " generation=" << summary.generation_consistency
              << " false_cont=" << summary.false_continuations
              << " false_reset=" << summary.false_resets
              << " pending=" << summary.final_pending_docs
              << " throughput_mib_s=" << std::setprecision(3) << summary.throughput_mib_s
              << '\n';
}

int run_replay(int argc, char** argv) {
    gsb::ReplayOptions options;
    options.label = "replay";
    options.max_evidence = 65536;
    for (int i = 2; i < argc; ++i) {
        const std::string_view flag = argv[i];
        if (flag == "--streams-dir") {
            options.streams_dir = next_value(i, argc, argv, flag);
        } else if (flag == "--chunks") {
            options.chunks_file = next_value(i, argc, argv, flag);
        } else if (flag == "--out") {
            options.output_dir = next_value(i, argc, argv, flag);
        } else if (flag == "--truth-docs") {
            options.truth_docs = next_value(i, argc, argv, flag);
        } else if (flag == "--truth-gen") {
            options.truth_gen = next_value(i, argc, argv, flag);
        } else if (flag == "--reference-values") {
            options.reference_values = next_value(i, argc, argv, flag);
        } else if (flag == "--label") {
            options.label = next_value(i, argc, argv, flag);
        } else if (flag == "--max-evidence") {
            options.max_evidence = static_cast<std::size_t>(
                std::stoull(next_value(i, argc, argv, flag)));
        } else {
            throw std::runtime_error("unknown replay option: " + std::string(flag));
        }
    }
    if (options.streams_dir.empty() || options.chunks_file.empty() ||
        options.output_dir.empty()) {
        throw std::runtime_error("replay requires --streams-dir, --chunks and --out");
    }
    const auto summary = gsb::replay_run(options);
    print_summary(summary);
    return summary.ok ? 0 : 2;
}

int run_reproduce(int argc, char** argv) {
    std::filesystem::path fixture_dir = "artifacts/reproduction/fixture";
    std::filesystem::path output_dir = "artifacts/reproduction/runs";
    std::size_t max_evidence = 65536;
    for (int i = 2; i < argc; ++i) {
        const std::string_view flag = argv[i];
        if (flag == "--fixture-dir") {
            fixture_dir = next_value(i, argc, argv, flag);
        } else if (flag == "--out") {
            output_dir = next_value(i, argc, argv, flag);
        } else if (flag == "--max-evidence") {
            max_evidence = static_cast<std::size_t>(
                std::stoull(next_value(i, argc, argv, flag)));
        } else {
            throw std::runtime_error("unknown reproduce option: " + std::string(flag));
        }
    }
    gsb::reproduce_fixture(fixture_dir, output_dir, max_evidence, true);
    std::cout << "reproduced six split modes into " << output_dir << '\n';
    return 0;
}

int run_generate(int argc, char** argv) {
    gsb::FixtureOptions options;
    options.output_dir = "artifacts/generated/fixture";
    bool make_plans = false;
    for (int i = 2; i < argc; ++i) {
        const std::string_view flag = argv[i];
        if (flag == "--out") {
            options.output_dir = next_value(i, argc, argv, flag);
        } else if (flag == "--seed") {
            options.seed = std::stoull(next_value(i, argc, argv, flag));
        } else if (flag == "--streams") {
            options.streams =
                static_cast<std::size_t>(std::stoull(next_value(i, argc, argv, flag)));
        } else if (flag == "--docs-per-stream") {
            options.docs_per_stream =
                static_cast<std::size_t>(std::stoull(next_value(i, argc, argv, flag)));
        } else if (flag == "--plans") {
            make_plans = true;
        } else {
            throw std::runtime_error("unknown generate option: " + std::string(flag));
        }
    }
    if (options.streams == 0 || options.docs_per_stream == 0) {
        throw std::runtime_error("--streams and --docs-per-stream must be positive");
    }
    const auto summary = gsb::generate_fixture(options);
    if (make_plans) {
        gsb::build_chunk_plans(options.output_dir, options.seed);
    }
    std::cout << "generated " << summary.documents << " documents, " << summary.bytes
              << " bytes, " << summary.sensor_decisions << " sensor decisions into "
              << options.output_dir << '\n';
    return 0;
}

int run_plan(int argc, char** argv) {
    std::filesystem::path fixture_dir = "artifacts/reproduction/fixture";
    std::uint64_t seed = 20261207;
    for (int i = 2; i < argc; ++i) {
        const std::string_view flag = argv[i];
        if (flag == "--fixture-dir") {
            fixture_dir = next_value(i, argc, argv, flag);
        } else if (flag == "--seed") {
            seed = std::stoull(next_value(i, argc, argv, flag));
        } else {
            throw std::runtime_error("unknown plan option: " + std::string(flag));
        }
    }
    gsb::build_chunk_plans(fixture_dir, seed);
    std::cout << "rebuilt six chunk plans under " << fixture_dir / "scenarios" << '\n';
    return 0;
}

int run_bench(int argc, char** argv) {
    gsb::BenchmarkOptions options;
    options.output_json = "artifacts/benchmark-24m.json";
    for (int i = 2; i < argc; ++i) {
        const std::string_view flag = argv[i];
        if (flag == "--fixture-12") {
            options.fixture_12 = next_value(i, argc, argv, flag);
        } else if (flag == "--fixture-4") {
            options.fixture_4 = next_value(i, argc, argv, flag);
        } else if (flag == "--fixture-scale") {
            options.fixture_scale = next_value(i, argc, argv, flag);
        } else if (flag == "--out") {
            options.output_json = next_value(i, argc, argv, flag);
        } else if (flag == "--chunk-seed") {
            options.chunk_seed = std::stoull(next_value(i, argc, argv, flag));
        } else if (flag == "--max-chunk-bytes") {
            options.max_chunk_bytes = static_cast<std::uint32_t>(
                std::stoull(next_value(i, argc, argv, flag)));
        } else {
            throw std::runtime_error("unknown bench option: " + std::string(flag));
        }
    }
    if (options.fixture_12.empty() || options.fixture_4.empty() ||
        options.fixture_scale.empty()) {
        throw std::runtime_error(
            "bench requires --fixture-12, --fixture-4 and --fixture-scale");
    }
    const auto summary = gsb::run_benchmark(options);
    std::cout << "bench ok=" << (summary.ok ? "true" : "false")
              << " throughput_ratio=" << std::setprecision(3) << summary.throughput_ratio
              << " p99_ratio=" << summary.p99_ratio << " max_ratio=" << summary.max_ratio
              << " rss_per_input=" << summary.peak_rss_per_input
              << " concurrency_drop=" << summary.concurrency_throughput_drop_pct << '%'
              << '\n';
    return summary.ok ? 0 : 2;
}

void usage() {
    std::cout
        << "usage:\n"
        << "  gsb replay --streams-dir DIR --chunks FILE --out DIR "
           "[--truth-docs FILE] [--truth-gen FILE] [--reference-values FILE]\n"
        << "  gsb reproduce [--fixture-dir DIR] [--out DIR] [--max-evidence N]\n"
        << "  gsb generate [--out DIR] [--seed N] [--streams N] [--docs-per-stream N]\n"
        << "  gsb plan [--fixture-dir DIR] [--seed N]\n"
        << "  gsb bench --fixture-12 DIR --fixture-4 DIR --fixture-scale DIR "
           "[--out FILE]\n";
}

}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc < 2) {
            usage();
            return 1;
        }
        const std::string_view command = argv[1];
        if (command == "replay") {
            return run_replay(argc, argv);
        }
        if (command == "reproduce") {
            return run_reproduce(argc, argv);
        }
        if (command == "generate") {
            return run_generate(argc, argv);
        }
        if (command == "plan") {
            return run_plan(argc, argv);
        }
        if (command == "bench") {
            return run_bench(argc, argv);
        }
        usage();
        return 1;
    } catch (const std::exception& error) {
        std::cerr << "gsb: " << error.what() << '\n';
        return 2;
    }
}
