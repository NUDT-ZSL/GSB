#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

#include "glaze/kernel.hpp"
#include "glaze/report.hpp"

namespace fs = std::filesystem;

namespace {

using glaze::u32;
using glaze::u64;

void print_usage(std::ostream& out) {
    out <<
        "Usage:\n"
        "  glaze_group run --input CORPUS.glz [--input SHARD.glz ...] \\\n"
        "                  --out-dir DIR [--cutoff 4]\n\n"
        "Outputs in DIR:\n"
        "  canonical.json          Complete deterministic canonical result\n"
        "  batch_accounts.jsonl     One review account per batch\n"
        "  batches.csv              Per-batch ledger\n"
        "  groups.csv               Prefix-family groups and reductions\n"
        "  batch_conflicts.csv      First ordinal conflict per batch\n"
        "  group_conflicts.csv      Flattened group-level conflict sides\n"
        "  batch-observations.csv  Controlled per-batch scale/time/RSS telemetry\n"
        "  run-summary.json         Counts, elapsed time and peak RSS\n";
}

std::string require_value(const std::vector<std::string>& args, std::size_t& index,
                          const std::string& option) {
    if (index + 1 >= args.size()) {
        throw std::runtime_error("missing value for " + option);
    }
    return args[++index];
}

glaze::u32 parse_cutoff(const std::string& text) {
    std::size_t used = 0;
    unsigned long long value = 0;
    try {
        value = std::stoull(text, &used, 10);
    } catch (const std::exception&) {
        throw std::runtime_error("--cutoff must be an integer in [1,1024]");
    }
    if (used != text.size() || value < 1 || value > 1024) {
        throw std::runtime_error("--cutoff must be an integer in [1,1024]");
    }
    return static_cast<u32>(value);
}

}  // namespace

int main(int argc, char** argv) {
    try {
        std::vector<std::string> args;
        for (int i = 1; i < argc; ++i) {
            args.emplace_back(argv[i]);
        }
        if (args.empty() || args[0] == "--help" || args[0] == "-h" || args[0] == "help") {
            print_usage(std::cout);
            return args.empty() ? 2 : 0;
        }
        if (args[0] != "run") {
            print_usage(std::cerr);
            std::cerr << "unknown command: " << args[0] << '\n';
            return 2;
        }

        std::vector<std::string> inputs;
        std::string out_dir;
        glaze::u32 cutoff = glaze::kDefaultCutoff;

        for (std::size_t i = 1; i < args.size(); ++i) {
            const std::string& option = args[i];
            if (option == "--input") {
                inputs.push_back(require_value(args, i, option));
            } else if (option.rfind("--input=", 0) == 0) {
                inputs.push_back(option.substr(std::string("--input=").size()));
            } else if (option == "--out-dir") {
                out_dir = require_value(args, i, option);
            } else if (option.rfind("--out-dir=", 0) == 0) {
                out_dir = option.substr(std::string("--out-dir=").size());
            } else if (option == "--cutoff") {
                cutoff = parse_cutoff(require_value(args, i, option));
            } else if (option.rfind("--cutoff=", 0) == 0) {
                cutoff = parse_cutoff(option.substr(std::string("--cutoff=").size()));
            } else if (option == "--help" || option == "-h") {
                print_usage(std::cout);
                return 0;
            } else {
                throw std::runtime_error("unknown option: " + option);
            }
        }

        if (inputs.empty()) {
            throw std::runtime_error("at least one --input corpus is required");
        }
        if (out_dir.empty()) {
            throw std::runtime_error("--out-dir is required");
        }
        fs::create_directories(out_dir);

        const glaze::Options options{cutoff, true};
        const double started = glaze::monotonic_milliseconds();
        glaze::AnalysisResult result = glaze::analyze_paths(inputs, options);
        const double analyze_ms = glaze::monotonic_milliseconds() - started;

        const std::string canonical_path = (fs::path(out_dir) / "canonical.json").string();
        const std::string jsonl_path =
            (fs::path(out_dir) / "batch_accounts.jsonl").string();
        const std::string batches_csv = (fs::path(out_dir) / "batches.csv").string();
        const std::string groups_csv = (fs::path(out_dir) / "groups.csv").string();
        const std::string conflicts_csv =
            (fs::path(out_dir) / "batch_conflicts.csv").string();
        const std::string group_conflicts_csv =
            (fs::path(out_dir) / "group_conflicts.csv").string();
        const std::string observations_csv =
            (fs::path(out_dir) / "batch-observations.csv").string();

        glaze::write_canonical_json(result, canonical_path);
        glaze::write_batch_accounts_jsonl(result, jsonl_path);
        glaze::write_batches_csv(result, batches_csv);
        glaze::write_groups_csv(result, groups_csv);
        glaze::write_batch_conflicts_csv(result, conflicts_csv);
        glaze::write_group_conflicts_csv(result, group_conflicts_csv);
        glaze::write_batch_observations_csv(result, observations_csv);

        const glaze::u64 peak_rss_kib = glaze::current_peak_rss_kib();
        std::vector<double> batch_elapsed_ms;
        batch_elapsed_ms.reserve(result.observations.size());
        for (const glaze::BatchObservation& observation : result.observations) {
            batch_elapsed_ms.push_back(
                static_cast<double>(observation.processing_elapsed_ns) / 1'000'000.0);
        }
        const double batch_elapsed_p50_ms =
            glaze::percentile_nearest_rank(batch_elapsed_ms, 0.50);
        const double batch_elapsed_p95_ms =
            glaze::percentile_nearest_rank(batch_elapsed_ms, 0.95);
        const std::string summary_path = (fs::path(out_dir) / "run-summary.json").string();
        std::ofstream summary(summary_path, std::ios::binary | std::ios::trunc);
        if (!summary) {
            throw std::runtime_error("cannot write " + summary_path);
        }
        summary << "{\n"
                << "  \"schema\": \"glaze-run-summary/v1\",\n"
                << "  \"analyze_elapsed_ms\": " << analyze_ms << ",\n"
                << "  \"peak_rss_kib\": " << peak_rss_kib << ",\n"
                << "  \"observation_records\": " << result.observations.size() << ",\n"
                << "  \"batch_observation_file\": \"batch-observations.csv\",\n"
                << "  \"batch_processing_ms\": {\"p50\": " << std::setprecision(6)
                << batch_elapsed_p50_ms << ", \"p95\": " << batch_elapsed_p95_ms
                << "},\n"
                << "  \"batch_count\": " << result.summary.batch_count << ",\n"
                << "  \"group_count\": " << result.summary.group_count << ",\n"
                << "  \"total_codes\": " << result.summary.total_codes << ",\n"
                << "  \"batch_conflict_count\": " << result.summary.batch_conflict_count
                << ",\n"
                << "  \"group_conflict_count\": " << result.summary.group_conflict_count
                << ",\n"
                << "  \"cutoff\": " << result.summary.cutoff << ",\n"
                << "  \"input_paths\": [";
        for (std::size_t i = 0; i < result.input_paths.size(); ++i) {
            if (i != 0) {
                summary << ',';
            }
            summary << glaze::json_escape(result.input_paths[i]);
        }
        summary << "]\n}\n";

        std::cout << "glaze_group: batches=" << result.summary.batch_count
                  << " groups=" << result.summary.group_count
                  << " codes=" << result.summary.total_codes
                  << " analyze_ms=" << analyze_ms
                  << " peak_rss_kib=" << peak_rss_kib
                  << " observations=" << result.observations.size()
                  << " output=" << out_dir << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "glaze_group: " << error.what() << '\n';
        return 1;
    }
}
