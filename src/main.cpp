#include "dfk/distance_kernel.hpp"
#include "dfk/json.hpp"
#include "dfk/manifest.hpp"
#include "dfk/stream_probe.hpp"

#include <algorithm>
#include <atomic>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <map>
#include <numeric>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

#include <sys/resource.h>
#include <unistd.h>

namespace dfk {
namespace {

using Clock = std::chrono::steady_clock;

struct CliOptions {
    std::map<std::string, std::string> values;
    std::vector<std::string> flags;
};

CliOptions parse_options(int argc, char** argv, int first) {
    CliOptions options;
    for (int i = first; i < argc; ++i) {
        std::string argument = argv[i];
        if (argument.rfind("--", 0) == 0) {
            std::string key = argument.substr(2);
            const auto equals = key.find('=');
            if (equals != std::string::npos) {
                options.values[key.substr(0, equals)] = key.substr(equals + 1);
                continue;
            }
            if (i + 1 < argc && std::string(argv[i + 1]).rfind("--", 0) != 0) {
                options.values[key] = argv[i + 1];
                ++i;
            } else {
                options.flags.push_back(key);
            }
        }
    }
    return options;
}

std::string option_or(const CliOptions& options, const std::string& key,
                      const std::string& fallback) {
    const auto found = options.values.find(key);
    return found == options.values.end() ? fallback : found->second;
}

int64_t option_int(const CliOptions& options, const std::string& key, int64_t fallback) {
    const auto found = options.values.find(key);
    if (found == options.values.end()) return fallback;
    return std::stoll(found->second);
}

bool has_flag(const CliOptions& options, const std::string& key) {
    return std::find(options.flags.begin(), options.flags.end(), key) != options.flags.end();
}

std::string json_quote(const std::string& value) {
    std::string out = "\"";
    for (unsigned char ch : value) {
        switch (ch) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (ch < 0x20) {
                    char buffer[8];
                    std::snprintf(buffer, sizeof(buffer), "\\u%04x", ch);
                    out += buffer;
                } else {
                    out.push_back(static_cast<char>(ch));
                }
        }
    }
    out.push_back('"');
    return out;
}

void ensure_parent(const std::string& path) {
    std::filesystem::path file(path);
    if (file.has_parent_path()) {
        std::filesystem::create_directories(file.parent_path());
    }
}

void write_text_file(const std::string& path, const std::string& content) {
    ensure_parent(path);
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) throw std::runtime_error("cannot write file: " + path);
    out << content;
    if (!out) throw std::runtime_error("failed writing file: " + path);
}

int64_t proc_status_kb(const std::string& key) {
    std::ifstream input("/proc/self/status");
    std::string line;
    const std::string prefix = key + ":";
    while (std::getline(input, line)) {
        if (line.rfind(prefix, 0) == 0) {
            std::istringstream stream(line.substr(prefix.size()));
            int64_t value = 0;
            stream >> value;
            return value;
        }
    }
    return -1;
}

int64_t rusage_max_rss_kb() {
    struct rusage usage {};
    if (getrusage(RUSAGE_SELF, &usage) != 0) return -1;
    return static_cast<int64_t>(usage.ru_maxrss);
}

double steady_seconds(Clock::time_point start, Clock::time_point end) {
    return std::chrono::duration<double>(end - start).count();
}

double nearest_rank_percentile(std::vector<double> values, double percentile) {
    if (values.empty()) return 0.0;
    std::sort(values.begin(), values.end());
    const double rank = percentile * static_cast<double>(values.size());
    size_t index = static_cast<size_t>(std::ceil(rank)) - 1;
    index = std::min(index, values.size() - 1);
    return values[index];
}

std::string cpu_model() {
    std::ifstream input("/proc/cpuinfo");
    std::string line;
    while (std::getline(input, line)) {
        if (line.rfind("model name", 0) == 0) {
            const auto colon = line.find(':');
            if (colon != std::string::npos) return line.substr(colon + 2);
        }
    }
    return "unknown";
}

int64_t mem_total_kb() {
    std::ifstream input("/proc/meminfo");
    std::string line;
    while (std::getline(input, line)) {
        if (line.rfind("MemTotal:", 0) == 0) {
            std::istringstream stream(line.substr(9));
            int64_t value = 0;
            stream >> value;
            return value;
        }
    }
    return -1;
}

std::string safe_filename(const std::string& value) {
    std::string result;
    result.reserve(value.size());
    for (char ch : value) {
        const unsigned char uc = static_cast<unsigned char>(ch);
        if ((uc >= 'a' && uc <= 'z') || (uc >= 'A' && uc <= 'Z') ||
            (uc >= '0' && uc <= '9') || ch == '-' || ch == '_' || ch == '.') {
            result.push_back(ch);
        } else {
            result.push_back('_');
        }
    }
    if (result.empty() || result == ".") result = "mask";
    return result;
}

struct MaskVerifyOutcome {
    std::string id;
    int64_t cells = 0;
    int64_t distance_mismatches = 0;
    int64_t owner_mismatches = 0;
    int64_t mismatch_cells = 0;
    int64_t expected_max = -1;
    int64_t actual_max = -1;
    int64_t expected_insufficient = 0;
    int64_t actual_insufficient = 0;
    std::string error;
    std::vector<CellMismatch> examples;
};

int cmd_verify(const CliOptions& options) {
    const std::string manifest_path = option_or(options, "manifest", "");
    const std::string report_path = option_or(options, "report", "");
    const int64_t max_examples = option_int(options, "max-examples", 20);
    if (manifest_path.empty()) throw std::runtime_error("usage: dfkctl verify --manifest PATH --report PATH");

    Manifest manifest = load_manifest(manifest_path);
    std::vector<MaskVerifyOutcome> outcomes;
    int64_t total_cells = 0;
    int64_t total_distance_bad = 0;
    int64_t total_owner_bad = 0;
    int64_t total_mismatch_cells = 0;
    int64_t missing_references = 0;
    bool ok = true;

    for (const ManifestEntry& entry : manifest.entries) {
        MaskVerifyOutcome outcome;
        outcome.id = entry.id;
        try {
            if (entry.reference_path.empty()) {
                ++missing_references;
                outcome.error = "missing reference path";
                ok = false;
                outcomes.push_back(std::move(outcome));
                continue;
            }
            Mask mask = load_mask_file(entry.mask_path);
            mask.id = entry.id;
            mask.clearance_squared = entry.clearance_squared;
            DistanceResult result = solve_distance_field(mask);
            MaskSummary summary = summarize_result(mask, result);
            ReferenceField reference = load_reference_file(entry.reference_path);

            outcome.cells = static_cast<int64_t>(result.distance_squared.size());
            total_cells += outcome.cells;
            outcome.actual_max = summary.max_distance_squared;
            outcome.actual_insufficient = summary.insufficient_count;
            if (reference.width != mask.width || reference.height != mask.height ||
                reference.distance_squared.size() != result.distance_squared.size()) {
                throw std::runtime_error("reference dimensions/count mismatch");
            }
            outcome.expected_max = -1;
            for (int64_t i = 0; i < outcome.cells; ++i) {
                const int32_t expected_distance = reference.distance_squared[static_cast<size_t>(i)];
                const int32_t actual_distance = result.distance_squared[static_cast<size_t>(i)];
                if (expected_distance >= 0) {
                    outcome.expected_max = std::max<int64_t>(outcome.expected_max, expected_distance);
                }
                if (expected_distance < mask.clearance_squared && expected_distance >= 0) {
                    ++outcome.expected_insufficient;
                }

                const int32_t actual_owner_index = result.owner_index[static_cast<size_t>(i)];
                const int32_t actual_y = actual_owner_index < 0 ? -1 : actual_owner_index / mask.width;
                const int32_t actual_x = actual_owner_index < 0 ? -1 : actual_owner_index % mask.width;
                const int32_t expected_y = reference.owner_y[static_cast<size_t>(i)];
                const int32_t expected_x = reference.owner_x[static_cast<size_t>(i)];

                const bool distance_bad = expected_distance != actual_distance;
                const bool owner_bad = expected_y != actual_y || expected_x != actual_x;
                if (distance_bad) ++outcome.distance_mismatches;
                if (owner_bad) ++outcome.owner_mismatches;
                if (distance_bad || owner_bad) {
                    ++outcome.mismatch_cells;
                    if (static_cast<int64_t>(outcome.examples.size()) < max_examples) {
                        CellMismatch example;
                        example.index = i;
                        example.row = static_cast<int32_t>(i / mask.width);
                        example.col = static_cast<int32_t>(i % mask.width);
                        example.expected_distance = expected_distance;
                        example.actual_distance = actual_distance;
                        example.expected_owner_y = expected_y;
                        example.expected_owner_x = expected_x;
                        example.actual_owner_y = actual_y;
                        example.actual_owner_x = actual_x;
                        outcome.examples.push_back(example);
                    }
                }
            }
            total_distance_bad += outcome.distance_mismatches;
            total_owner_bad += outcome.owner_mismatches;
            total_mismatch_cells += outcome.mismatch_cells;
            if (outcome.mismatch_cells != 0 ||
                outcome.expected_insufficient != outcome.actual_insufficient ||
                outcome.expected_max != outcome.actual_max) {
                ok = false;
            }
        } catch (const std::exception& error) {
            outcome.error = error.what();
            ok = false;
        }
        outcomes.push_back(std::move(outcome));
    }

    std::ostringstream report;
    report << "{\n"
           << "  \"schema\":\"dfk.verify-report/v1\",\n"
           << "  \"manifest\":" << json_quote(manifest_path) << ",\n"
           << "  \"batch_id\":" << json_quote(manifest.batch_id) << ",\n"
           << "  \"mask_count\":" << manifest.entries.size() << ",\n"
           << "  \"cells\":" << total_cells << ",\n"
           << "  \"distance_mismatches\":" << total_distance_bad << ",\n"
           << "  \"owner_mismatches\":" << total_owner_bad << ",\n"
           << "  \"mismatch_cells\":" << total_mismatch_cells << ",\n"
           << "  \"missing_references\":" << missing_references << ",\n"
           << "  \"ok\":" << (ok ? "true" : "false") << ",\n"
           << "  \"masks\":[\n";
    for (size_t m = 0; m < outcomes.size(); ++m) {
        const auto& item = outcomes[m];
        report << "    {\"id\":" << json_quote(item.id)
               << ",\"cells\":" << item.cells
               << ",\"distance_mismatches\":" << item.distance_mismatches
               << ",\"owner_mismatches\":" << item.owner_mismatches
               << ",\"mismatch_cells\":" << item.mismatch_cells
               << ",\"expected_max_distance_squared\":" << item.expected_max
               << ",\"actual_max_distance_squared\":" << item.actual_max
               << ",\"expected_insufficient_count\":" << item.expected_insufficient
               << ",\"actual_insufficient_count\":" << item.actual_insufficient
               << ",\"error\":" << json_quote(item.error)
               << ",\"examples\":[";
        for (size_t e = 0; e < item.examples.size(); ++e) {
            const auto& ex = item.examples[e];
            if (e) report << ',';
            report << "{\"index\":" << ex.index << ",\"row\":" << ex.row
                   << ",\"col\":" << ex.col
                   << ",\"expected_distance_squared\":" << ex.expected_distance
                   << ",\"actual_distance_squared\":" << ex.actual_distance
                   << ",\"expected_owner\":{\"row\":" << ex.expected_owner_y
                   << ",\"col\":" << ex.expected_owner_x << '}'
                   << ",\"actual_owner\":{\"row\":" << ex.actual_owner_y
                   << ",\"col\":" << ex.actual_owner_x << "}}";
        }
        report << "]}";
        if (m + 1 < outcomes.size()) report << ',';
        report << '\n';
    }
    report << "  ]\n}\n";
    if (!report_path.empty()) write_text_file(report_path, report.str());

    std::cout << "verify masks=" << manifest.entries.size()
              << " cells=" << total_cells
              << " distance_mismatches=" << total_distance_bad
              << " owner_mismatches=" << total_owner_bad
              << " mismatch_cells=" << total_mismatch_cells
              << " ok=" << (ok ? "true" : "false") << '\n';
    if (!report_path.empty()) std::cout << "report=" << report_path << '\n';
    return ok ? 0 : 2;
}

struct BatchIndexItem {
    std::string id;
    std::string json_path;
    std::string full_path;
    int64_t max_distance_squared = -1;
    int64_t insufficient_count = 0;
    int64_t unreachable_cells = 0;
    uint64_t field_checksum = 0;
    double elapsed_ms = 0.0;
    std::string error;
};

int cmd_batch(const CliOptions& options) {
    const std::string manifest_path = option_or(options, "manifest", "");
    const std::string output_dir = option_or(options, "output-dir", "");
    if (manifest_path.empty() || output_dir.empty()) {
        throw std::runtime_error("usage: dfkctl batch --manifest PATH --output-dir DIR [--full]");
    }
    Manifest manifest = load_manifest(manifest_path);
    std::filesystem::create_directories(output_dir);
    const bool write_full = has_flag(options, "full");
    std::ofstream summary_lines(std::filesystem::path(output_dir) / "batch_summary.jsonl",
                                std::ios::binary | std::ios::trunc);
    if (!summary_lines) throw std::runtime_error("cannot open batch_summary.jsonl");

    int64_t failed = 0;
    int64_t list_total = 0;
    std::vector<BatchIndexItem> index_items;
    index_items.reserve(manifest.entries.size());
    for (size_t index = 0; index < manifest.entries.size(); ++index) {
        const ManifestEntry& entry = manifest.entries[index];
        const auto started = Clock::now();
        BatchIndexItem index_item;
        index_item.id = entry.id;
        try {
            Mask mask = load_mask_file(entry.mask_path);
            mask.id = entry.id;
            mask.clearance_squared = entry.clearance_squared;
            DistanceResult result = solve_distance_field(mask);
            MaskSummary summary = summarize_result(mask, result);
            const std::string base =
                std::to_string(index) + "_" + safe_filename(entry.id);
            const std::string json_path =
                (std::filesystem::path(output_dir) / (base + ".json")).string();
            const int64_t list_written = write_result_json(json_path, mask, result, summary);
            if (list_written != summary.insufficient_count) {
                throw std::runtime_error("insufficient list count mismatch");
            }
            list_total += list_written;
            std::string full_path;
            if (write_full) {
                full_path =
                    (std::filesystem::path(output_dir) / (base + ".dfk")).string();
                write_full_output(full_path, result);
            }
            const double elapsed_ms = steady_seconds(started, Clock::now()) * 1000.0;
            index_item.json_path = json_path;
            index_item.full_path = full_path;
            index_item.max_distance_squared = summary.max_distance_squared;
            index_item.insufficient_count = summary.insufficient_count;
            index_item.unreachable_cells = summary.unreachable_cells;
            index_item.field_checksum = summary.field_checksum;
            index_item.elapsed_ms = elapsed_ms;
            summary_lines << json_quote(entry.id) << '\t'
                          << summary.max_distance_squared << '\t'
                          << summary.insufficient_count << '\t'
                          << summary.unreachable_cells << '\t'
                          << summary.field_checksum << '\t'
                          << std::fixed << std::setprecision(6) << elapsed_ms << '\n';
            summary_lines.flush();
        } catch (const std::exception& error) {
            ++failed;
            index_item.error = error.what();
            summary_lines << json_quote(entry.id) << "\tERROR\t"
                          << json_quote(error.what()) << '\n';
            std::cerr << "batch entry failed id=" << entry.id << ": " << error.what() << '\n';
        }
        index_items.push_back(std::move(index_item));
    }
    summary_lines.close();

    std::ostringstream batch_index;
    batch_index << "{\n  \"schema\":\"dfk.batch-index/v1\",\n"
                << "  \"manifest\":" << json_quote(manifest_path) << ",\n"
                << "  \"output_dir\":" << json_quote(output_dir) << ",\n"
                << "  \"entries\":[\n";
    for (size_t i = 0; i < index_items.size(); ++i) {
        const auto& item = index_items[i];
        batch_index << "    {\"id\":" << json_quote(item.id)
                    << ",\"json_path\":" << json_quote(item.json_path)
                    << ",\"full_path\":" << json_quote(item.full_path)
                    << ",\"max_distance_squared\":" << item.max_distance_squared
                    << ",\"insufficient_count\":" << item.insufficient_count
                    << ",\"unreachable_cells\":" << item.unreachable_cells
                    << ",\"field_checksum\":" << item.field_checksum
                    << ",\"elapsed_ms\":" << std::fixed << std::setprecision(6) << item.elapsed_ms
                    << ",\"error\":" << json_quote(item.error) << '}';
        if (i + 1 < index_items.size()) batch_index << ',';
        batch_index << '\n';
    }
    batch_index << "  ]\n}\n";
    write_text_file((std::filesystem::path(output_dir) / "batch_index.json").string(),
                    batch_index.str());
    std::cout << "batch entries=" << manifest.entries.size()
              << " failed=" << failed << " insufficient_list_entries=" << list_total
              << " output_dir=" << output_dir << '\n';
    return failed == 0 ? 0 : 2;
}

struct BenchRound {
    int64_t round = 0;
    int64_t calls = 0;
    double wall_seconds = 0.0;
    double throughput = 0.0;
    std::vector<std::string> errors;
};

int cmd_bench(const CliOptions& options) {
    const std::string manifest_path = option_or(options, "manifest", "");
    const std::string report_path = option_or(options, "report", "");
    const std::string label = option_or(options, "label", "bench");
    const int64_t rounds = std::max<int64_t>(1, option_int(options, "rounds", 1));
    const int64_t warmup_rounds = std::max<int64_t>(0, option_int(options, "warmup", 0));
    const unsigned hardware_threads = std::thread::hardware_concurrency();
    const int64_t default_threads = std::max<int64_t>(
        1, std::min<int64_t>(8, hardware_threads == 0 ? 4 : static_cast<int64_t>(hardware_threads)));
    const int64_t thread_count =
        std::max<int64_t>(1, option_int(options, "threads", default_threads));
    if (manifest_path.empty()) {
        throw std::runtime_error("usage: dfkctl bench --manifest PATH [--rounds N] [--report PATH]");
    }
    Manifest manifest = load_manifest(manifest_path);

    std::atomic<uint64_t> benchmark_checksum{0};
    std::atomic<int64_t> benchmark_cells{0};

    auto run_round = [&](int64_t round_number, bool record_latency,
                         std::vector<double>* latencies) -> BenchRound {
        BenchRound round;
        round.round = round_number;
        round.calls = static_cast<int64_t>(manifest.entries.size());
        std::vector<double> round_latency(manifest.entries.size(), 0.0);
        std::vector<std::string> round_errors(manifest.entries.size());
        std::atomic<size_t> next_entry{0};
        const auto start = Clock::now();
        const int64_t worker_count =
            std::min<int64_t>(thread_count, static_cast<int64_t>(manifest.entries.size()));
        std::vector<std::thread> workers;
        workers.reserve(static_cast<size_t>(worker_count));
        for (int64_t worker = 0; worker < worker_count; ++worker) {
            workers.emplace_back([&]() {
                while (true) {
                    const size_t index = next_entry.fetch_add(1, std::memory_order_relaxed);
                    if (index >= manifest.entries.size()) break;
                    try {
                    const ManifestEntry& entry = manifest.entries[index];
                    const auto call_start = Clock::now();
                    Mask mask = load_mask_file(entry.mask_path);
                    mask.id = entry.id;
                    mask.clearance_squared = entry.clearance_squared;
                    DistanceResult result = solve_distance_field(mask);
                    MaskSummary summary = summarize_result(mask, result);
                    round_latency[index] =
                        steady_seconds(call_start, Clock::now()) * 1000.0;
                    benchmark_checksum.fetch_add(summary.field_checksum,
                                                std::memory_order_relaxed);
                    benchmark_cells.fetch_add(
                        static_cast<int64_t>(mask.width) * mask.height,
                        std::memory_order_relaxed);
                    } catch (const std::exception& error) {
                        round_errors[index] = error.what();
                    }
                }
            });
        }
        for (std::thread& worker : workers) worker.join();
        round.wall_seconds = steady_seconds(start, Clock::now());
        round.throughput = round.calls / round.wall_seconds;
        for (std::string& error : round_errors) {
            if (!error.empty()) round.errors.push_back(std::move(error));
        }
        if (record_latency && latencies != nullptr) {
            latencies->insert(latencies->end(), round_latency.begin(), round_latency.end());
        }
        return round;
    };
    for (int64_t warmup = 0; warmup < warmup_rounds; ++warmup) {
        run_round(warmup, false, nullptr);
    }
    benchmark_checksum.store(0, std::memory_order_relaxed);
    benchmark_cells.store(0, std::memory_order_relaxed);

    std::vector<double> latencies;
    latencies.reserve(static_cast<size_t>(manifest.entries.size() * rounds));
    std::vector<BenchRound> round_reports;
    const auto total_start = Clock::now();
    timespec cpu_start_ts {};
    clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &cpu_start_ts);
    for (int64_t round = 1; round <= rounds; ++round) {
        round_reports.push_back(run_round(round, true, &latencies));
    }
    const double wall_seconds = steady_seconds(total_start, Clock::now());
    timespec cpu_end_ts {};
    clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &cpu_end_ts);
    const double cpu_seconds =
        static_cast<double>(cpu_end_ts.tv_sec - cpu_start_ts.tv_sec) +
        static_cast<double>(cpu_end_ts.tv_nsec - cpu_start_ts.tv_nsec) / 1'000'000'000.0;

    const int64_t calls = static_cast<int64_t>(latencies.size());
    const double throughput = static_cast<double>(calls) / wall_seconds;
    const int64_t cells_processed = benchmark_cells.load(std::memory_order_relaxed);
    const uint64_t checksum_total = benchmark_checksum.load(std::memory_order_relaxed);
    const double cell_throughput = static_cast<double>(cells_processed) / wall_seconds / 1'000'000.0;
    const double p50 = nearest_rank_percentile(latencies, 0.50);
    const double p95 = nearest_rank_percentile(latencies, 0.95);
    const double p99 = nearest_rank_percentile(latencies, 0.99);
    const double max_latency = latencies.empty() ? 0.0 : *std::max_element(latencies.begin(), latencies.end());
    double mean_latency = 0.0;
    for (double value : latencies) mean_latency += value;
    mean_latency /= std::max<int64_t>(1, calls);
    int64_t task_errors = 0;
    for (const BenchRound& round : round_reports) {
        task_errors += static_cast<int64_t>(round.errors.size());
    }

    const int64_t hwm_kb = proc_status_kb("VmHWM");
    const int64_t rss_kb = proc_status_kb("VmRSS");
    const int64_t rusage_kb = rusage_max_rss_kb();
    const int64_t peak_kb = hwm_kb > 0 ? hwm_kb : std::max<int64_t>(rusage_kb, int64_t{0});
    const bool strict_pass = throughput >= 400.0 && p95 <= 25.0;
    const bool relaxed_pass = throughput >= 260.0 && p95 <= 40.0;
    const bool memory_512_pass = peak_kb >= 0 && peak_kb <= 524'288;

    std::ostringstream report;
    report << "{\n"
           << "  \"schema\":\"dfk.bench-report/v1\",\n"
           << "  \"label\":" << json_quote(label) << ",\n"
           << "  \"manifest\":" << json_quote(manifest_path) << ",\n"
           << "  \"batch_id\":" << json_quote(manifest.batch_id) << ",\n"
           << "  \"timed_scope\":\"worker task: load_mask + solve_distance_field + summarize_result\",\n"
           << "  \"execution\":{\"threads\":" << thread_count << ",\"scheduling\":\"atomic FIFO index queue; results remain input-order indexed\"},\n"
           << "  \"machine\":{\"cpu_count\":" << std::thread::hardware_concurrency()
           << ",\"cpu_model\":" << json_quote(cpu_model())
           << ",\"mem_total_kb\":" << mem_total_kb() << "},\n"
           << "  \"workload\":{\"masks_per_round\":" << manifest.entries.size()
           << ",\"rounds\":" << rounds << ",\"warmup_rounds\":" << warmup_rounds
           << ",\"calls\":" << calls << ",\"task_errors\":" << task_errors
           << ",\"cells_processed\":" << cells_processed << "},\n"
           << "  \"timing\":{\"wall_seconds\":" << std::setprecision(9) << wall_seconds
           << ",\"cpu_seconds\":" << cpu_seconds
           << ",\"throughput_masks_per_s\":" << std::setprecision(9) << throughput
           << ",\"cell_throughput_mcells_per_s\":" << cell_throughput << "},\n"
           << "  \"latency_ms\":{\"mean\":" << std::setprecision(6) << mean_latency
           << ",\"p50_nearest_rank\":" << p50
           << ",\"p95_nearest_rank\":" << p95
           << ",\"p99_nearest_rank\":" << p99
           << ",\"max\":" << max_latency << "},\n"
           << "  \"memory_kb\":{\"vm_hwm\":" << hwm_kb << ",\"vm_rss\":" << rss_kb
           << ",\"rusage_maxrss\":" << rusage_kb << ",\"peak_used\":" << peak_kb
           << ",\"limit_512mib\":" << 524288 << "},\n"
           << "  \"criteria\":{\"strict_400_mps_p95_25ms\":" << (strict_pass ? "true" : "false")
           << ",\"relaxed_260_mps_p95_40ms\":" << (relaxed_pass ? "true" : "false")
           << ",\"memory_peak_le_512mib\":" << (memory_512_pass ? "true" : "false")
           << ",\"accepted_profile\":" << (strict_pass ? "\"strict\"" : relaxed_pass ? "\"relaxed\"" : "null") << "},\n"
           << "  \"checksum_sum\":" << checksum_total << ",\n"
           << "  \"rounds\":[";
    for (size_t i = 0; i < round_reports.size(); ++i) {
        const auto& round = round_reports[i];
        if (i) report << ',';
        report << "{\"round\":" << round.round << ",\"calls\":" << round.calls
               << ",\"wall_seconds\":" << std::setprecision(9) << round.wall_seconds
               << ",\"throughput_masks_per_s\":" << round.throughput << '}';
    }
    report << "]\n}\n";
    if (!report_path.empty()) write_text_file(report_path, report.str());

    std::cout << "bench label=" << label << " calls=" << calls
              << " throughput=" << std::fixed << std::setprecision(2) << throughput
              << " masks/s p95=" << std::setprecision(3) << p95 << " ms"
              << " peak_rss=" << peak_kb << " KiB"
              << " strict=" << (strict_pass ? "true" : "false")
              << " relaxed=" << (relaxed_pass ? "true" : "false") << '\n';
    if (!report_path.empty()) std::cout << "report=" << report_path << '\n';
    if (task_errors != 0) {
        std::cerr << "bench task errors: " << task_errors << '\n';
        for (const BenchRound& round : round_reports) {
            for (const std::string& error : round.errors) std::cerr << error << '\n';
        }
        return 2;
    }
    return (strict_pass || relaxed_pass) && memory_512_pass ? 0 : 3;
}

int cmd_memory_probe(const CliOptions& options) {
    const std::string manifest_path = option_or(options, "manifest", "");
    const std::string report_path = option_or(options, "report", "");
    if (manifest_path.empty()) {
        throw std::runtime_error("usage: dfkctl memory-probe --manifest PATH [--report PATH]");
    }
    Manifest manifest = load_manifest(manifest_path);
    const auto total_start = Clock::now();
    std::ostringstream entries;
    entries << '[';
    int64_t total_cells = 0;
    for (size_t i = 0; i < manifest.entries.size(); ++i) {
        const ManifestEntry& entry = manifest.entries[i];
        StreamProbeSummary summary =
            stream_probe_mask(entry.mask_path, entry.id, entry.clearance_squared);
        total_cells += static_cast<int64_t>(summary.width) * summary.height;
        if (i) entries << ',';
        entries << "{\"id\":" << json_quote(summary.id)
                << ",\"width\":" << summary.width
                << ",\"height\":" << summary.height
                << ",\"obstacle_count\":" << summary.obstacle_count
                << ",\"max_distance_squared\":" << summary.max_distance_squared
                << ",\"insufficient_count\":" << summary.insufficient_count
                << ",\"unreachable_cells\":" << summary.unreachable_cells
                << ",\"field_checksum\":" << summary.field_checksum
                << ",\"elapsed_ms\":" << std::fixed << std::setprecision(6) << summary.elapsed_ms << '}';
    }
    entries << ']';
    const double wall_seconds = steady_seconds(total_start, Clock::now());
    const int64_t hwm_kb = proc_status_kb("VmHWM");
    const int64_t rss_kb = proc_status_kb("VmRSS");
    const int64_t rusage_kb = rusage_max_rss_kb();
    const int64_t peak_kb = hwm_kb > 0 ? hwm_kb : std::max<int64_t>(rusage_kb, int64_t{0});

    std::ostringstream report;
    report << "{\n"
           << "  \"schema\":\"dfk.memory-probe/v1\",\n"
           << "  \"manifest\":" << json_quote(manifest_path) << ",\n"
           << "  \"batch_id\":" << json_quote(manifest.batch_id) << ",\n"
           << "  \"mode\":\"streaming-column-envelope\",\n"
           << "  \"execution\":{\"threads\":1,\"full_field_arrays_retained\":false},\n"
           << "  \"workload\":{\"masks\":" << manifest.entries.size()
           << ",\"cells\":" << total_cells << "},\n"
           << "  \"timing\":{\"wall_seconds\":" << std::setprecision(9) << wall_seconds
           << ",\"masks_per_s\":" << static_cast<double>(manifest.entries.size()) / wall_seconds << "},\n"
           << "  \"memory_kb\":{\"vm_hwm\":" << hwm_kb << ",\"vm_rss\":" << rss_kb
           << ",\"rusage_maxrss\":" << rusage_kb << ",\"peak_used\":" << peak_kb
           << ",\"limit_512mib\":" << 524288 << "},\n"
           << "  \"entries\": " << entries.str() << '\n'
           << "}\n";
    if (!report_path.empty()) write_text_file(report_path, report.str());
    std::cout << "memory-probe masks=" << manifest.entries.size()
              << " peak_rss=" << peak_kb << " KiB wall="
              << std::fixed << std::setprecision(3) << wall_seconds << " s\n";
    if (!report_path.empty()) std::cout << "report=" << report_path << '\n';
    return peak_kb <= 524'288 ? 0 : 3;
}

int cmd_solve(const CliOptions& options) {
    const std::string mask_path = option_or(options, "mask", "");
    const std::string json_path = option_or(options, "json-output", "");
    const std::string full_path = option_or(options, "full-output", "");
    const int64_t clearance_cells = option_int(options, "clearance-cells", 2);
    if (mask_path.empty()) throw std::runtime_error("usage: dfkctl solve --mask PATH [--json-output PATH] [--full-output PATH]");
    Mask mask = load_mask_file(mask_path);
    mask.clearance_squared = clearance_cells * clearance_cells;
    DistanceResult result = solve_distance_field(mask);
    MaskSummary summary = summarize_result(mask, result);
    if (!json_path.empty()) write_result_json(json_path, mask, result, summary);
    if (!full_path.empty()) write_full_output(full_path, result);
    std::cout << json_quote(mask.id)
              << " width=" << mask.width << " height=" << mask.height
              << " max_sq=" << summary.max_distance_squared
              << " insufficient=" << summary.insufficient_count
              << " unreachable=" << summary.unreachable_cells
              << " checksum=" << summary.field_checksum << '\n';
    return 0;
}

int cmd_help() {
    std::cout <<
        "dfkctl - deterministic Euclidean distance-field reconciliation kernel\n"
        "Usage:\n"
        "  dfkctl verify --manifest M.json --report R.json [--max-examples N]\n"
        "  dfkctl batch --manifest M.json --output-dir DIR [--full]\n"
        "  dfkctl bench --manifest M.json [--rounds N] [--warmup N] --report R.json\n"
        "  dfkctl memory-probe --manifest M.json [--report R.json]\n"
        "  dfkctl solve --mask M.bin [--json-output J.json] [--full-output F.dfk]\n"
        "  dfkctl help\n";
    return 0;
}

}  // namespace
}  // namespace dfk

int main(int argc, char** argv) {
    try {
        if (argc < 2) return dfk::cmd_help();
        const std::string command = argv[1];
        dfk::CliOptions options = dfk::parse_options(argc, argv, 2);
        if (command == "verify") return dfk::cmd_verify(options);
        if (command == "batch") return dfk::cmd_batch(options);
        if (command == "bench") return dfk::cmd_bench(options);
        if (command == "memory-probe") return dfk::cmd_memory_probe(options);
        if (command == "solve") return dfk::cmd_solve(options);
        if (command == "help" || command == "--help" || command == "-h") return dfk::cmd_help();
        std::cerr << "unknown command: " << command << '\n';
        return 64;
    } catch (const std::exception& error) {
        std::cerr << "dfkctl error: " << error.what() << '\n';
        return 1;
    }
}
