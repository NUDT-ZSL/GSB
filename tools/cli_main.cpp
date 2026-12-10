#include "ivk/kernel.hpp"
#include "ivk/parser.hpp"
#include "ivk/output.hpp"
#include "ivk/reconcile.hpp"
#include "ivk/util.hpp"

#include <chrono>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

namespace fs = std::filesystem;

namespace {

struct CliOptions {
    std::string samples_path;
    std::string intervals_path;
    std::string output_dir = "artifacts/interval_output";
    std::vector<std::int64_t> thresholds = {8, 24};
    std::string selection_reference;
    std::string coverage_reference;
    std::string mismatch_output;
    bool normalize_identifiers = false;
    bool write_mask_files = false;
    unsigned threads = 1;
    double tolerance = 1e-9;
};

void print_usage(std::ostream& output) {
    output <<
        "Usage:\n"
        "  interval-kernel process --samples SAMPLES.tsv --intervals INTERVALS.tsv \\\n"
        "      [--output-dir DIR] [--thresholds 8,24] \\\n"
        "      [--selection-reference selection.tsv] [--coverage-reference coverage.tsv] \\\n"
        "      [--mismatch-output mismatches.jsonl] [--normalize-identifiers] \\\n"
        "      [--write-mask-files] [--threads N] [--coverage-tolerance 1e-9]\n"
        "  interval-kernel version\n";
}

std::vector<std::int64_t> parse_thresholds(const std::string& text) {
    std::vector<std::int64_t> thresholds;
    for (const std::string& item : ivk::util::split_delimited(text, ',')) {
        if (!item.empty()) {
            thresholds.push_back(ivk::util::parse_i64(item, "--thresholds"));
        }
    }
    if (thresholds.empty()) {
        throw ivk::FormatError("--thresholds requires at least one integer");
    }
    return thresholds;
}

CliOptions parse_options(int argc, char** argv) {
    CliOptions options;
    for (int i = 2; i < argc; ++i) {
        const std::string argument = argv[i];
        auto require_value = [&](const std::string& name) -> std::string {
            if (i + 1 >= argc) {
                throw ivk::FormatError("missing value for " + name);
            }
            return argv[++i];
        };
        if (argument == "--samples") {
            options.samples_path = require_value(argument);
        } else if (argument == "--intervals") {
            options.intervals_path = require_value(argument);
        } else if (argument == "--output-dir") {
            options.output_dir = require_value(argument);
        } else if (argument == "--thresholds") {
            options.thresholds = parse_thresholds(require_value(argument));
        } else if (argument == "--selection-reference") {
            options.selection_reference = require_value(argument);
        } else if (argument == "--coverage-reference") {
            options.coverage_reference = require_value(argument);
        } else if (argument == "--mismatch-output") {
            options.mismatch_output = require_value(argument);
        } else if (argument == "--coverage-tolerance") {
            options.tolerance = std::stod(require_value(argument));
        } else if (argument == "--normalize-identifiers") {
            options.normalize_identifiers = true;
        } else if (argument == "--write-mask-files") {
            options.write_mask_files = true;
        } else if (argument == "--threads") {
            options.threads = static_cast<unsigned>(
                ivk::util::parse_size(require_value(argument), "--threads"));
        } else if (argument == "-h" || argument == "--help") {
            print_usage(std::cout);
            std::exit(0);
        } else {
            throw ivk::FormatError("unknown argument: " + argument);
        }
    }
    if (options.samples_path.empty() || options.intervals_path.empty()) {
        throw ivk::FormatError("--samples and --intervals are required");
    }
    return options;
}

void write_raw_mask_files(const std::string& output_dir,
                          const ivk::BatchResult& result) {
    const fs::path mask_directory = fs::path(output_dir) / "masks";
    fs::create_directories(mask_directory);
    for (const ivk::IntervalResult& interval : result.intervals) {
        const auto& declaration = *interval.declaration;
        for (std::size_t view_index = 0; view_index < result.views.size();
             ++view_index) {
            const std::string filename =
                "decl_" +
                std::to_string(declaration.row_index) + "_" +
                result.views[view_index].name + ".mask";
            std::ofstream output(mask_directory / filename, std::ios::binary | std::ios::trunc);
            if (!output) {
                throw ivk::FormatError("cannot write mask file: " + filename);
            }
            const auto& mask = interval.packed_masks[view_index];
            output.write(reinterpret_cast<const char*>(mask.data()),
                         static_cast<std::streamsize>(mask.size()));
        }
    }
}

int run_process(const CliOptions& options) {
    fs::create_directories(options.output_dir);

    const std::vector<ivk::SampleRecord> samples =
        ivk::parse_samples_file(options.samples_path);
    const std::vector<ivk::IntervalDeclaration> intervals =
        ivk::parse_intervals_file(options.intervals_path);
    const std::vector<ivk::ViewSpec> views =
        ivk::make_depth_views(options.thresholds);

    const auto started = std::chrono::steady_clock::now();
    ivk::BatchResult result = ivk::process_batch_parallel(
        samples, intervals, views, options.threads);
    const auto finished = std::chrono::steady_clock::now();
    const std::int64_t elapsed_ns =
        std::chrono::duration_cast<std::chrono::nanoseconds>(finished - started).count();

    ivk::OutputPaths paths;
    paths.interval_results = (fs::path(options.output_dir) / paths.interval_results).string();
    paths.coverage = (fs::path(options.output_dir) / paths.coverage).string();
    paths.gaps = (fs::path(options.output_dir) / paths.gaps).string();
    paths.summary = (fs::path(options.output_dir) / paths.summary).string();
    paths.mismatches = (fs::path(options.output_dir) / paths.mismatches).string();

    ivk::write_interval_results_jsonl(paths.interval_results, result, samples);
    ivk::write_coverage_jsonl(paths.coverage, result);
    ivk::write_gaps_jsonl(paths.gaps, result);
    if (options.write_mask_files) {
        write_raw_mask_files(options.output_dir, result);
    }

    ivk::ReconcileReport reconcile_report;
    const bool has_reference = !options.selection_reference.empty() ||
                               !options.coverage_reference.empty();
    if (has_reference) {
        ivk::ReconcileOptions reconcile_options;
        reconcile_options.selection_reference_path = options.selection_reference;
        reconcile_options.coverage_reference_path = options.coverage_reference;
        reconcile_options.mismatch_output_path =
            options.mismatch_output.empty() ? paths.mismatches
                                             : options.mismatch_output;
        reconcile_options.normalize_sample_identifiers =
            options.normalize_identifiers;
        reconcile_options.coverage_relative_tolerance = options.tolerance;
        reconcile_report =
            ivk::reconcile_against_reference(result, samples, reconcile_options);
        paths.mismatches = reconcile_options.mismatch_output_path;
    }

    ivk::write_summary_json(paths.summary, result, paths, elapsed_ns);

    std::cout << "{\"ok\":" << (reconcile_report.ok ? "true" : "false")
              << ",\"schema\":\"ivk-cli-summary/v1\",\"sample_count\":"
              << samples.size() << ",\"interval_declaration_count\":"
              << intervals.size() << ",\"view_count\":" << views.size()
              << ",\"elapsed_ns\":" << elapsed_ns
              << ",\"mismatch_count\":" << reconcile_report.mismatch_count
              << ",\"output_dir\":" << ivk::util::json_quote(options.output_dir)
              << ",\"interval_results\":" << ivk::util::json_quote(paths.interval_results)
              << ",\"coverage\":" << ivk::util::json_quote(paths.coverage)
              << ",\"gaps\":" << ivk::util::json_quote(paths.gaps)
              << ",\"summary\":" << ivk::util::json_quote(paths.summary)
              << '}' << '\n';

    return reconcile_report.ok ? 0 : 2;
}

}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc < 2) {
            print_usage(std::cerr);
            return 1;
        }
        const std::string command = argv[1];
        if (command == "version" || command == "--version") {
            std::cout << "interval-kernel 1.0.0 (C++17, no third-party dependencies)\n";
            return 0;
        }
        if (command == "process") {
            return run_process(parse_options(argc, argv));
        }
        if (command == "-h" || command == "--help") {
            print_usage(std::cout);
            return 0;
        }
        std::cerr << "unknown command: " << command << '\n';
        print_usage(std::cerr);
        return 1;
    } catch (const std::exception& error) {
        std::cerr << "interval-kernel: error: " << error.what() << '\n';
        return 1;
    }
}
