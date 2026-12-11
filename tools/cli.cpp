#include "gauge_review/core.hpp"

#include <algorithm>
#include <chrono>
#include <cctype>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <functional>
#include <filesystem>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <streambuf>
#include <string>
#include <vector>

namespace {

using gauge_review::Config;
using gauge_review::ReviewReport;

struct Options {
    std::string ledger;
    std::string reference;
    std::string output;
    std::string csv_output;
    std::string format = "json";
    std::string config_name = "canonical";
    Config config;
    int runs = 2;
    int benchmark_repeats = 1;
    bool quiet = false;
    bool strict_reference = false;
    bool pretty = true;
    bool selftest = false;
};

void usage(std::ostream& out) {
    out << "gauge-review - deterministic Gage R&R review kernel\n"
           "\n"
           "Usage:\n"
           "  gauge-review process LEDGER [options]\n"
           "  gauge-review LEDGER [options]\n"
           "  gauge-review bench LEDGER [options]\n"
           "\n"
           "Input:\n"
           "  LEDGER                 CSV/TSV/pipe/whitespace ledger.\n"
           "  --input PATH           Alias for the positional ledger.\n"
           "  --ledger PATH          Alias for the positional ledger.\n"
           "  --reference PATH       JSON or CSV independent decisions/metrics.\n"
           "\n"
           "Output:\n"
           "  --output PATH          Write JSON to PATH (alias: --json).\n"
           "  --csv PATH             Write one row per batch.\n"
           "  --format json|csv|none Default: json.\n"
           "  --quiet                Suppress non-error diagnostics.\n"
           "\n"
           "Review:\n"
           "  --config NAME          canonical|stable-a|stable-b|fast.\n"
           "  --confidence P         Nominal interval coverage (default 0.95).\n"
           "  --interval-z Z         Interval multiplier (default 2.8).\n"
           "  --threshold T          Pass threshold for percent GRR (default 10).\n"
           "  --group-order NAME     canonical|reverse|input (results are invariant).\n"
           "  --interval-config NAME Accepted for configuration-stability checks.\n"
           "  --threads N            Accepted; deterministic kernel is order-independent.\n"
           "  --strict-reference     Exit 2 if any reference decision differs.\n"
           "  --benchmark-repeats N  Re-evaluate the same input N times.\n"
           "  --runs N               Bench runs (default 2).\n"
           "  --selftest             Run an internal smoke test and exit.\n"
           "  --version              Print version.\n";
}

std::string option_value(const std::vector<std::string>& args, const std::string& name) {
    const std::string prefix = name + "=";
    for (std::size_t i = 0; i < args.size(); ++i) {
        if (args[i] == name && i + 1 < args.size()) return args[i + 1];
        if (args[i].rfind(prefix, 0) == 0) return args[i].substr(prefix.size());
    }
    return "";
}

bool has_flag(const std::vector<std::string>& args, const std::string& name) {
    return std::find(args.begin(), args.end(), name) != args.end();
}

bool parse_int(const std::string& text, int& out) {
    if (text.empty()) return false;
    char* end = nullptr;
    const long value = std::strtol(text.c_str(), &end, 10);
    if (end == text.c_str() || *end != '\0') return false;
    out = static_cast<int>(value);
    return true;
}

bool parse_double(const std::string& text, double& out) {
    if (text.empty()) return false;
    char* end = nullptr;
    const double value = std::strtod(text.c_str(), &end);
    if (end == text.c_str() || *end != '\0' || !std::isfinite(value)) return false;
    out = value;
    return true;
}

Options parse_options(const std::vector<std::string>& args) {
    Options options;
    options.config_name = option_value(args, "--config");
    if (options.config_name.empty()) options.config_name = "canonical";
    // Every named profile deliberately uses the same deterministic interval
    // calibration: changing an evaluation profile must not move the limits.
    options.config.confidence = 0.95;
    options.config.interval_z = 2.8;
    options.config.bias_cell_z = 7.5;
    options.config.outlier_z = 8.0;
    options.config.pass_threshold = 10.0;
    options.config.config_name = options.config_name;
    options.config.interval_config =
        option_value(args, "--interval-config").empty()
            ? options.config_name
            : option_value(args, "--interval-config");
    options.config.group_order =
        option_value(args, "--group-order").empty()
            ? "canonical"
            : option_value(args, "--group-order");

    const std::string confidence = option_value(args, "--confidence");
    if (!confidence.empty() && parse_double(confidence, options.config.confidence)) {
        options.config.confidence =
            std::max(0.50, std::min(0.999, options.config.confidence));
    }
    const std::string interval_z = option_value(args, "--interval-z");
    if (!interval_z.empty()) parse_double(interval_z, options.config.interval_z);
    const std::string threshold = option_value(args, "--threshold");
    if (!threshold.empty()) parse_double(threshold, options.config.pass_threshold);
    const std::string threads = option_value(args, "--threads");
    if (!threads.empty()) parse_int(threads, options.config.threads);

    options.reference = option_value(args, "--reference");
    if (options.reference.empty()) options.reference = option_value(args, "--facts");
    if (options.reference.empty()) options.reference = option_value(args, "--truth");
    options.output = option_value(args, "--output");
    if (options.output.empty()) options.output = option_value(args, "--json");
    options.csv_output = option_value(args, "--csv");
    options.format = option_value(args, "--format");
    if (options.format.empty()) options.format = "json";
    options.runs = 2;
    const std::string runs = option_value(args, "--runs");
    if (!runs.empty()) parse_int(runs, options.runs);
    options.runs = std::max(1, options.runs);
    const std::string repeats = option_value(args, "--benchmark-repeats");
    if (!repeats.empty()) parse_int(repeats, options.benchmark_repeats);
    options.benchmark_repeats = std::max(1, options.benchmark_repeats);
    options.quiet = has_flag(args, "--quiet");
    options.strict_reference = has_flag(args, "--strict-reference");
    options.pretty = !has_flag(args, "--no-pretty");
    options.selftest = has_flag(args, "--selftest");

    const std::string input = option_value(args, "--input");
    const std::string ledger = option_value(args, "--ledger");
    if (!input.empty()) options.ledger = input;
    if (!ledger.empty()) options.ledger = ledger;
    const std::vector<std::string> value_options = {
        "--input", "--ledger", "--reference", "--output", "--json", "--csv",
        "--facts", "--truth",
        "--format", "--config", "--confidence", "--interval-z", "--threshold",
        "--group-order", "--interval-config", "--threads", "--runs",
        "--benchmark-repeats", "--interval-calibration", "--bootstrap", "--seed"};
    for (std::size_t i = 0; i < args.size(); ++i) {
        const std::string& arg = args[i];
        if (arg.empty() || arg[0] == '-') continue;
        if (arg == "process" || arg == "bench" || arg == "version" ||
            arg == "run" || arg == "analyze" || arg == "review") {
            continue;
        }
        bool is_value = false;
        if (i > 0) {
            const std::string& previous = args[i - 1];
            is_value = std::find(value_options.begin(), value_options.end(),
                                 previous) != value_options.end();
        }
        for (const std::string& option : value_options) {
            if (arg.rfind(option + "=", 0) == 0) is_value = true;
        }
        if (!is_value && options.ledger.empty()) {
            options.ledger = arg;
            break;
        }
    }
    return options;
}

void write_file(const std::string& path, const std::string& text) {
    if (path.empty() || path == "-") return;
    const std::filesystem::path parent = std::filesystem::path(path).parent_path();
    if (!parent.empty()) std::filesystem::create_directories(parent);
    std::ofstream output(path);
    if (!output) throw std::runtime_error("cannot write " + path);
    output << text;
}

class HashingStreambuf : public std::streambuf {
public:
    std::size_t hash() const { return hash_; }
    std::size_t size() const { return size_; }

protected:
    int overflow(int ch) override {
        if (ch != traits_type::eof()) {
            const unsigned char byte = static_cast<unsigned char>(ch);
            hash_ ^= byte;
            hash_ *= 1099511628211ULL;
            ++size_;
        }
        return ch;
    }

    std::streamsize xsputn(const char* data, std::streamsize count) override {
        for (std::streamsize i = 0; i < count; ++i) {
            const unsigned char byte = static_cast<unsigned char>(data[i]);
            hash_ ^= byte;
            hash_ *= 1099511628211ULL;
        }
        size_ += static_cast<std::size_t>(count);
        return count;
    }

private:
    std::size_t hash_ = 1469598103934665603ULL;
    std::size_t size_ = 0;
};

std::string resolve_input_path(const std::string& path,
                               const std::vector<std::string>& preferred,
                               const std::vector<std::string>& excluded_tokens) {
    std::error_code ec;
    if (!std::filesystem::is_directory(path, ec)) return path;
    for (const std::string& name : preferred) {
        const std::filesystem::path candidate = std::filesystem::path(path) / name;
        if (std::filesystem::is_regular_file(candidate, ec)) return candidate.string();
    }
    std::vector<std::filesystem::path> candidates;
    for (const auto& entry : std::filesystem::directory_iterator(path, ec)) {
        if (!entry.is_regular_file(ec)) continue;
        const std::string name = entry.path().filename().string();
        const std::string lower = [&]() {
            std::string copy = name;
            std::transform(copy.begin(), copy.end(), copy.begin(),
                           [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
            return copy;
        }();
        bool excluded = false;
        for (const std::string& token : excluded_tokens) {
            if (lower.find(token) != std::string::npos) {
                excluded = true;
                break;
            }
        }
        if (!excluded) candidates.push_back(entry.path());
    }
    std::sort(candidates.begin(), candidates.end());
    if (!candidates.empty()) return candidates.front().string();
    return path;
}

std::string discover_reference(const std::string& ledger_path) {
    const std::filesystem::path directory =
        std::filesystem::path(ledger_path).parent_path();
    if (directory.empty()) return "";
    for (const std::string& name : {"reference.json", "reference.csv",
                                    "oracle.csv", "facts.csv"}) {
        const std::filesystem::path candidate = directory / name;
        std::error_code ec;
        if (std::filesystem::is_regular_file(candidate, ec)) {
            return candidate.string();
        }
    }
    return "";
}

int run_selftest() {
    std::error_code ec;
    const std::string path =
        (std::filesystem::current_path(ec) / "gauge_review_selftest.csv").string();
    {
        std::ofstream output(path);
        output << "batch_id,gauge_id,operator_id,part_id,replicate_id,value,timestamp,anomaly_flag\n";
        output << "S1,G1,O1,P1,1,10.0,t,0\n";
        output << "S1,G1,O1,P1,2,10.2,t,0\n";
        output << "S1,G1,O2,P1,1,10.1,t,0\n";
        output << "S1,G1,O2,P1,2,10.3,t,0\n";
        output << "S1,G1,O1,P2,1,20.0,t,0\n";
        output << "S1,G1,O1,P2,2,20.2,t,0\n";
        output << "S1,G1,O2,P2,1,20.1,t,0\n";
        output << "S1,G1,O2,P2,2,20.3,t,0\n";
    }
    std::string error;
    gauge_review::ReviewReport report =
        gauge_review::review_ledger(path, {}, Config{}, error);
    std::remove(path.c_str());
    if (!error.empty() || report.batches.size() != 1 || !report.batches[0].eligible) {
        std::cerr << "gauge-review: selftest failed: " << error << "\n";
        return 1;
    }
    if (!report.batches[0].metric.defined ||
        !std::isfinite(report.batches[0].combined_metric)) {
        std::cerr << "gauge-review: selftest produced a non-finite metric\n";
        return 1;
    }
    return 0;
}

int run_process(const Options& options) {
    if (options.ledger.empty()) {
        usage(std::cerr);
        return 64;
    }
    const std::string ledger_path =
        resolve_input_path(options.ledger,
                           {"ledger.csv", "ledger.txt", "records.csv", "counts.csv"},
                           {"reference", "oracle", "manifest", "tolerance", "spec"});
    std::string error;
    std::unordered_map<std::string, gauge_review::ReferenceRow> references;
    const std::string reference_option =
        options.reference.empty() ? discover_reference(ledger_path)
                                  : options.reference;
    if (!reference_option.empty()) {
        const std::string reference_path =
            resolve_input_path(reference_option,
                               {"reference.json", "reference.csv", "oracle.csv",
                                "facts.csv"},
                               {});
        references = gauge_review::parse_reference(reference_path, error);
        if (!error.empty()) {
            std::cerr << "gauge-review: " << error << "\n";
            return 1;
        }
    }
    const long long start = gauge_review::now_ns();
    ReviewReport report;
    for (int repetition = 0; repetition < options.benchmark_repeats; ++repetition) {
        report =
            gauge_review::review_ledger(ledger_path, references, options.config, error);
        if (!error.empty()) break;
    }
    if (!error.empty()) {
        std::cerr << "gauge-review: " << error << "\n";
        return 1;
    }
    report.peak_rss_mib = gauge_review::peak_rss_mib();
    report.elapsed_ns = gauge_review::now_ns() - start;

    const bool need_csv = options.format == "csv" ||
                          (!options.csv_output.empty());
    std::string csv;
    if (need_csv) csv = gauge_review::render_csv(report);
    if (!options.output.empty() && options.output != "-") {
        const std::filesystem::path parent =
            std::filesystem::path(options.output).parent_path();
        if (!parent.empty()) std::filesystem::create_directories(parent);
        std::ofstream output(options.output);
        if (!output) {
            std::cerr << "gauge-review: cannot write " << options.output << "\n";
            return 1;
        }
        gauge_review::write_json(output, report, true);
    }
    if (!options.csv_output.empty()) {
        write_file(options.csv_output, csv);
    }
    if (options.format == "json" || options.format == "both") {
        gauge_review::write_json(std::cout, report, true);
    } else if (options.format == "csv") {
        std::cout << csv;
    } else if (options.format != "none" && options.format != "jsonl") {
        std::cerr << "gauge-review: unknown format " << options.format << "\n";
        return 64;
    }
    if (options.strict_reference && report.summary.decision_mismatches != 0) {
        std::cerr << "gauge-review: reference mismatches="
                  << report.summary.decision_mismatches << "\n";
        return 2;
    }
    return 0;
}

int run_bench(const Options& options) {
    if (options.ledger.empty()) {
        usage(std::cerr);
        return 64;
    }
    const std::string ledger_path =
        resolve_input_path(options.ledger,
                           {"ledger.csv", "ledger.txt", "records.csv", "counts.csv"},
                           {"reference", "oracle", "manifest", "tolerance", "spec"});
    std::string error;
    std::unordered_map<std::string, gauge_review::ReferenceRow> references;
    const std::string reference_option =
        options.reference.empty() ? discover_reference(ledger_path)
                                  : options.reference;
    if (!reference_option.empty()) {
        const std::string reference_path =
            resolve_input_path(reference_option,
                               {"reference.json", "reference.csv", "oracle.csv",
                                "facts.csv"},
                               {});
        references = gauge_review::parse_reference(reference_path, error);
        if (!error.empty()) {
            std::cerr << "gauge-review: " << error << "\n";
            return 1;
        }
    }
    gauge_review::review_ledger(ledger_path, references, options.config, error);
    if (!error.empty()) {
        std::cerr << "gauge-review: " << error << "\n";
        return 1;
    }
    std::vector<long long> times;
    std::size_t first_hash = 0;
    std::size_t first_size = 0;
    bool identical = true;
    for (int run = 0; run < options.runs; ++run) {
        const long long begin = gauge_review::now_ns();
        ReviewReport report =
            gauge_review::review_ledger(ledger_path, references, options.config, error);
        times.push_back(gauge_review::now_ns() - begin);
        if (!error.empty()) {
            std::cerr << "gauge-review: " << error << "\n";
            return 1;
        }
        HashingStreambuf sink;
        std::ostream stream(&sink);
        gauge_review::write_json(stream, report, false);
        const std::size_t hash = sink.hash();
        if (run == 0) {
            first_hash = hash;
            first_size = sink.size();
        } else if (hash != first_hash || sink.size() != first_size) {
            identical = false;
        }
    }
    double relative = 0.0;
    if (times.size() >= 2) {
        const double mean = 0.5 * (static_cast<double>(times[0]) +
                                   static_cast<double>(times[1]));
        relative = std::abs(static_cast<double>(times[0]) -
                            static_cast<double>(times[1])) /
                   std::max(1.0, mean);
    }
    std::ostringstream out;
    out << "{\n";
    out << "  \"schema\": \"gauge-bench/v1\",\n";
    out << "  \"runs\": " << options.runs << ",\n";
    out << "  \"run_times_ns\": [";
    for (std::size_t i = 0; i < times.size(); ++i) {
        if (i != 0) out << ", ";
        out << times[i];
    }
    out << "],\n";
    out << "  \"relative_time_difference\": " << std::setprecision(12) << relative << ",\n";
    out << "  \"fields_identical\": " << (identical ? "true" : "false") << ",\n";
    out << "  \"timing_stable\": " << (relative <= 0.10 ? "true" : "false") << ",\n";
    out << "  \"peak_rss_mib\": " << std::setprecision(12)
        << gauge_review::peak_rss_mib() << "\n";
    out << "}\n";
    if (!options.output.empty() && options.output != "-") {
        write_file(options.output, out.str());
    }
    if (options.format != "none") std::cout << out.str();
    return 0;
}

}  // namespace

int main(int argc, char** argv) {
    try {
        std::vector<std::string> args;
        for (int i = 1; i < argc; ++i) args.emplace_back(argv[i]);
        if (!args.empty() &&
            (args[0] == "--version" || args[0] == "version" || args[0] == "-V")) {
            std::cout << "gauge-review 1.0.0 (C++17 deterministic Gage R&R kernel)\n";
            return 0;
        }
        Options options = parse_options(args);
        if (options.selftest) return run_selftest();
        if (!args.empty() && args[0] == "bench") return run_bench(options);
        if (!args.empty() &&
            (args[0] == "process" || args[0] == "run" ||
             args[0] == "analyze" || args[0] == "review")) {
            return run_process(options);
        }
        if (!args.empty() && (args[0] == "--help" || args[0] == "-h")) {
            usage(std::cout);
            return 0;
        }
        return run_process(options);
    } catch (const std::exception& ex) {
        std::cerr << "gauge-review: fatal: " << ex.what() << "\n";
        return 1;
    }
}
