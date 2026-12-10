#include "archive.hpp"
#include "io.hpp"
#include "kernel.hpp"
#include "report.hpp"
#include "sha256.hpp"
#include "system.hpp"

#include <algorithm>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <map>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

using gsk::u128;

struct Options {
    std::string command;
    std::map<std::string, std::string> values;
    std::vector<std::string> flags;

    bool has(const std::string& key) const {
        return values.find(key) != values.end() ||
               std::find(flags.begin(), flags.end(), key) != flags.end();
    }

    std::string get(const std::string& key, const std::string& fallback = "") const {
        const auto it = values.find(key);
        return it == values.end() ? fallback : it->second;
    }

    std::uint64_t get_u64(const std::string& key, std::uint64_t fallback) const {
        const std::string text = get(key);
        if (text.empty()) {
            return fallback;
        }
        std::size_t used = 0;
        unsigned long long value = 0;
        try {
            value = std::stoull(text, &used, 10);
        } catch (const std::exception&) {
            throw std::runtime_error("--" + key + " expects an integer");
        }
        if (used != text.size() || value == 0) {
            throw std::runtime_error("--" + key + " expects a positive integer");
        }
        return static_cast<std::uint64_t>(value);
    }

    double get_double(const std::string& key, double fallback) const {
        const std::string text = get(key);
        if (text.empty()) {
            return fallback;
        }
        std::size_t used = 0;
        double value = 0.0;
        try {
            value = std::stod(text, &used);
        } catch (const std::exception&) {
            throw std::runtime_error("--" + key + " expects a number");
        }
        if (used != text.size() || value <= 0.0) {
            throw std::runtime_error("--" + key + " expects a positive number");
        }
        return value;
    }
};

Options parse_options(int argc, char** argv) {
    Options options;
    if (argc < 2) {
        throw std::runtime_error("missing command");
    }
    options.command = argv[1];
    for (int i = 2; i < argc; ++i) {
        std::string arg = argv[i];
        if (arg.rfind("--", 0) != 0) {
            throw std::runtime_error("unexpected positional argument: " + arg);
        }
        const std::size_t equal = arg.find('=');
        if (equal != std::string::npos) {
            options.values[arg.substr(2, equal - 2)] = arg.substr(equal + 1);
        } else if (i + 1 < argc && std::string(argv[i + 1]).rfind("--", 0) != 0) {
            options.values[arg.substr(2)] = argv[++i];
        } else {
            options.flags.push_back(arg.substr(2));
        }
    }
    return options;
}

void ensure_directory(const std::string& path) {
    if (path.empty()) {
        throw std::runtime_error("output directory must not be empty");
    }
    std::filesystem::create_directories(path);
}

std::string json_escape(const std::string& value) {
    std::string out;
    out.reserve(value.size() + 2);
    for (char ch : value) {
        switch (ch) {
        case '"': out += "\\\""; break;
        case '\\': out += "\\\\"; break;
        case '\b': out += "\\b"; break;
        case '\f': out += "\\f"; break;
        case '\n': out += "\\n"; break;
        case '\r': out += "\\r"; break;
        case '\t': out += "\\t"; break;
        default:
            if (static_cast<unsigned char>(ch) < 0x20) {
                std::ostringstream encoded;
                encoded << "\\u" << std::hex << std::setw(4) << std::setfill('0')
                        << static_cast<unsigned>(ch);
                out += encoded.str();
            } else {
                out.push_back(ch);
            }
            break;
        }
    }
    return out;
}

double duplicate_ratio(const gsk::QueryBatch& batch) {
    if (batch.rows.empty()) {
        return 0.0;
    }
    return 1.0 - static_cast<double>(batch.groups.size()) /
                     static_cast<double>(batch.rows.size());
}

struct CallMetrics {
    std::vector<double> times_ms;
    std::vector<std::uint64_t> peaks_kib;
    std::uint64_t start_rss_kib = 0;
    std::uint64_t end_rss_kib = 0;
    bool peak_reset_ok = true;
    gsk::RunResult result;
};

template <typename Callable>
CallMetrics measure_calls(std::uint64_t calls, Callable&& callable) {
    CallMetrics metrics;
    metrics.times_ms.reserve(calls);
    metrics.peaks_kib.reserve(calls);
    metrics.start_rss_kib = gsk::read_memory_snapshot().rss_kib;
    for (std::uint64_t call = 0; call < calls; ++call) {
        const bool reset_ok = gsk::reset_peak_rss();
        metrics.peak_reset_ok = metrics.peak_reset_ok && reset_ok;
        const double begin = gsk::monotonic_ms();
        gsk::RunResult result = callable();
        const double end = gsk::monotonic_ms();
        const gsk::MemorySnapshot snapshot = gsk::read_memory_snapshot();
        metrics.times_ms.push_back(end - begin);
        metrics.peaks_kib.push_back(snapshot.peak_kib);
        metrics.result = std::move(result);
    }
    metrics.end_rss_kib = gsk::read_memory_snapshot().rss_kib;
    return metrics;
}

std::uint64_t max_peak_kib(const CallMetrics& metrics) {
    return metrics.peaks_kib.empty()
               ? 0
               : *std::max_element(metrics.peaks_kib.begin(), metrics.peaks_kib.end());
}

double max_time_ms(const CallMetrics& metrics) {
    return metrics.times_ms.empty()
               ? 0.0
               : *std::max_element(metrics.times_ms.begin(), metrics.times_ms.end());
}

bool results_equal(const gsk::RunResult& lhs, const gsk::RunResult& rhs) {
    if (lhs.groups.size() != rhs.groups.size() ||
        lhs.own_weighted_sum != rhs.own_weighted_sum ||
        lhs.merged_weighted_sum != rhs.merged_weighted_sum ||
        lhs.record_count_sum != rhs.record_count_sum ||
        lhs.hit_count_sum != rhs.hit_count_sum ||
        lhs.excluded_count_sum != rhs.excluded_count_sum) {
        return false;
    }
    for (std::size_t i = 0; i < lhs.groups.size(); ++i) {
        const gsk::GroupResult& a = lhs.groups[i];
        const gsk::GroupResult& b = rhs.groups[i];
        if (a.hit_count != b.hit_count || a.matching_count != b.matching_count ||
            a.record_count != b.record_count || a.min_entry_id != b.min_entry_id ||
            a.max_entry_id != b.max_entry_id ||
            a.matching_min_entry_id != b.matching_min_entry_id ||
            a.matching_max_entry_id != b.matching_max_entry_id ||
            a.excluded_count != b.excluded_count ||
            a.merged_weighted_sum != b.merged_weighted_sum) {
            return false;
        }
    }
    return true;
}

struct Summary {
    std::string round_tag;
    std::string timestamp;
    std::string entries_sha256;
    std::string queries_sha256;
    std::uint64_t entry_count = 0;
    std::uint64_t active_entry_count = 0;
    std::uint64_t void_entry_count = 0;
    std::uint64_t query_count = 0;
    std::uint64_t unique_fragments = 0;
    double duplicate_ratio = 0.0;
    std::uint64_t calls = 0;
    double p50_ms = 0.0;
    double p95_ms = 0.0;
    double p99_ms = 0.0;
    double max_ms = 0.0;
    std::uint64_t start_rss_kib = 0;
    std::uint64_t end_rss_kib = 0;
    std::uint64_t peak_rss_kib = 0;
    bool peak_reset_ok = true;
    double baseline_p95_ms = 0.0;
    double speedup_p95 = 0.0;
    bool expected_present = false;
    bool expected_ok = true;
    std::uint64_t diff_queries = 0;
    std::uint64_t weighted_bias_entries = 0;
    std::vector<std::string> rerun_batches;
    bool rss_ok = true;
    bool speed_ok = true;
    std::string decision;
};

void write_summary_files(const std::string& output_dir, const Summary& summary) {
    const std::string json_path = output_dir + "/summary.json";
    std::ofstream json(json_path, std::ios::binary);
    if (!json) {
        throw std::runtime_error("cannot write " + json_path);
    }
    json << std::setprecision(10);
    json << "{\n"
         << "  \"schema\": \"gskernel-summary-v1\",\n"
         << "  \"round_tag\": \"" << json_escape(summary.round_tag) << "\",\n"
         << "  \"timestamp\": \"" << json_escape(summary.timestamp) << "\",\n"
         << "  \"entries_sha256\": \"" << summary.entries_sha256 << "\",\n"
         << "  \"queries_sha256\": \"" << summary.queries_sha256 << "\",\n"
         << "  \"entry_count\": " << summary.entry_count << ",\n"
         << "  \"active_entry_count\": " << summary.active_entry_count << ",\n"
         << "  \"void_entry_count\": " << summary.void_entry_count << ",\n"
         << "  \"query_count\": " << summary.query_count << ",\n"
         << "  \"unique_fragments\": " << summary.unique_fragments << ",\n"
         << "  \"duplicate_ratio\": " << summary.duplicate_ratio << ",\n"
         << "  \"calls\": " << summary.calls << ",\n"
         << "  \"time_ms\": {\"p50\": " << summary.p50_ms
         << ", \"p95\": " << summary.p95_ms << ", \"p99\": " << summary.p99_ms
         << ", \"max\": " << summary.max_ms << "},\n"
         << "  \"rss_kib\": {\"start\": " << summary.start_rss_kib
         << ", \"end\": " << summary.end_rss_kib
         << ", \"peak\": " << summary.peak_rss_kib
         << ", \"peak_reset_ok\": "
         << (summary.peak_reset_ok ? "true" : "false") << "},\n"
         << "  \"baseline_p95_ms\": " << summary.baseline_p95_ms << ",\n"
         << "  \"speedup_p95\": " << summary.speedup_p95 << ",\n"
         << "  \"expected_present\": "
         << (summary.expected_present ? "true" : "false") << ",\n"
         << "  \"diff_queries\": " << summary.diff_queries << ",\n"
         << "  \"weighted_bias_entries\": " << summary.weighted_bias_entries
         << ",\n"
         << "  \"rerun_batches\": [";
    for (std::size_t i = 0; i < summary.rerun_batches.size(); ++i) {
        if (i != 0) {
            json << ", ";
        }
        json << "\"" << json_escape(summary.rerun_batches[i]) << "\"";
    }
    json << "],\n"
         << "  \"gates\": {\"expected\": "
         << (summary.expected_ok ? "true" : "false")
         << ", \"rss\": " << (summary.rss_ok ? "true" : "false")
         << ", \"speed\": " << (summary.speed_ok ? "true" : "false") << "},\n"
         << "  \"decision\": \"" << json_escape(summary.decision) << "\"\n"
         << "}\n";

    const std::string tsv_path = output_dir + "/summary.tsv";
    std::ofstream tsv(tsv_path, std::ios::binary);
    if (!tsv) {
        throw std::runtime_error("cannot write " + tsv_path);
    }
    tsv << std::setprecision(10)
        << "round_tag\ttimestamp\tentries_sha256\tqueries_sha256\tentry_count\t"
           "query_count\tunique_fragments\tduplicate_ratio\tcalls\tp50_ms\tp95_ms\t"
           "p99_ms\tmax_ms\tstart_rss_kib\tend_rss_kib\tpeak_rss_kib\t"
           "baseline_p95_ms\tspeedup_p95\tdiff_queries\tweighted_bias_entries\t"
           "decision\n"
        << gsk::escape_field(summary.round_tag) << '\t'
        << gsk::escape_field(summary.timestamp) << '\t' << summary.entries_sha256 << '\t'
        << summary.queries_sha256 << '\t' << summary.entry_count << '\t'
        << summary.query_count << '\t' << summary.unique_fragments << '\t'
        << summary.duplicate_ratio << '\t' << summary.calls << '\t' << summary.p50_ms
        << '\t' << summary.p95_ms << '\t' << summary.p99_ms << '\t' << summary.max_ms
        << '\t' << summary.start_rss_kib << '\t' << summary.end_rss_kib << '\t'
        << summary.peak_rss_kib << '\t' << summary.baseline_p95_ms << '\t'
        << summary.speedup_p95 << '\t' << summary.diff_queries << '\t'
        << summary.weighted_bias_entries << '\t'
        << gsk::escape_field(summary.decision) << '\n';
}

std::string make_decision(const std::string& expected_path, const Summary& summary,
                          bool baseline_known) {
    if (summary.expected_present && summary.diff_queries == 0 && summary.rss_ok &&
        (!baseline_known || summary.speed_ok)) {
        return "SIGN";
    }
    if (summary.expected_present) {
        return "RERUN";
    }
    return baseline_known && summary.speed_ok && summary.rss_ok ? "UNVERIFIED"
                                                               : "UNVERIFIED";
}

void print_query_help() {
    std::cout
        << "query --entries FILE --queries FILE --out-dir DIR [options]\n"
        << "  --expected FILE          independent result file for diff.tsv\n"
        << "  --repeat N               measured calls of the same batch (default 1)\n"
        << "  --warmup N               uncounted warm-up calls (default 0)\n"
        << "  --baseline-p95-ms X      measured naive p95 for the 8x gate\n"
        << "  --baseline-calls N       run the inline naive baseline N times\n"
        << "  --round-tag TAG          archive round identifier\n"
        << "  --archive FILE           bounded archive path (default out/archive.tsv)\n"
        << "  --archive-capacity N     fixed archive rows (default 64)\n"
        << "  --max-rss-mib N          per-call peak limit (default 192)\n";
}

int command_query(const Options& options) {
    if (options.has("help")) {
        print_query_help();
        return 0;
    }
    const std::string entries_path = options.get("entries");
    const std::string queries_path = options.get("queries");
    const std::string output_dir = options.get("out-dir");
    if (entries_path.empty() || queries_path.empty() || output_dir.empty()) {
        throw std::runtime_error(
            "query requires --entries, --queries and --out-dir");
    }
    ensure_directory(output_dir);

    const std::uint64_t calls = options.get_u64("repeat", 1);
    const std::uint64_t warmup = options.has("warmup") ? options.get_u64("warmup", 0) : 0;
    const std::uint64_t baseline_calls =
        options.has("baseline-calls") ? options.get_u64("baseline-calls", 0) : 0;
    const std::uint64_t archive_capacity = options.get_u64("archive-capacity", 64);
    const double max_rss_mib = options.get_double("max-rss-mib", 192.0);
    const std::string round_tag =
        options.get("round-tag", "round-" + gsk::local_timestamp_iso());
    const std::string expected_path = options.get("expected");
    const std::string archive_path =
        options.get("archive", output_dir + "/archive.tsv");

    const std::string entries_sha = gsk::sha256_file(entries_path);
    const std::string queries_sha = gsk::sha256_file(queries_path);
    std::vector<gsk::Entry> entries = gsk::read_entries_file(entries_path);
    const double build_begin = gsk::monotonic_ms();
    gsk::SuffixIndex index(std::move(entries));
    const double build_ms = gsk::monotonic_ms() - build_begin;
    const double query_read_begin = gsk::monotonic_ms();
    gsk::QueryBatch batch = gsk::read_queries_file(queries_path);
    const double query_read_ms = gsk::monotonic_ms() - query_read_begin;

    for (std::uint64_t i = 0; i < warmup; ++i) {
        gsk::execute_query_batch(index, batch);
    }
    CallMetrics measured = measure_calls(
        calls, [&]() { return gsk::execute_query_batch(index, batch); });

    double baseline_p95 = options.get_double("baseline-p95-ms", 0.0);
    if (baseline_calls != 0) {
        CallMetrics baseline = measure_calls(
            baseline_calls,
            [&]() { return gsk::execute_query_batch_naive(index.entries(), batch); });
        if (!results_equal(baseline.result, measured.result)) {
            throw std::runtime_error("internal index/naive result mismatch");
        }
        baseline_p95 = gsk::percentile(baseline.times_ms, 0.95);
    }

    gsk::write_result_files(index, batch, measured.result, output_dir);
    gsk::ComparisonResult comparison;
    if (!expected_path.empty()) {
        comparison =
            gsk::compare_expected_file(expected_path, batch, measured.result, output_dir);
    } else {
        const std::string diff_path = output_dir + "/diff.tsv";
        std::ofstream diff(diff_path, std::ios::binary);
        diff << "classification\tquery_id\tbatch_id\tbatches\tfragment\t"
                "expected_min\tactual_min\texpected_max\tactual_max\t"
                "expected_hit_count\tactual_hit_count\texpected_matching_count\t"
                "actual_matching_count\texpected_record_count\tactual_record_count\t"
                "expected_weighted_sum\tactual_weighted_sum\t"
                "expected_merged_weighted_sum\tactual_merged_weighted_sum\t"
                "expected_excluded_count\tactual_excluded_count\toccurrence_count\n";
    }

    Summary summary;
    summary.round_tag = round_tag;
    summary.timestamp = gsk::local_timestamp_iso();
    summary.entries_sha256 = entries_sha;
    summary.queries_sha256 = queries_sha;
    summary.entry_count = index.size();
    summary.active_entry_count = index.active_size();
    summary.void_entry_count = index.void_size();
    summary.query_count = batch.rows.size();
    summary.unique_fragments = batch.groups.size();
    summary.duplicate_ratio = duplicate_ratio(batch);
    summary.calls = calls;
    summary.p50_ms = gsk::percentile(measured.times_ms, 0.50);
    summary.p95_ms = gsk::percentile(measured.times_ms, 0.95);
    summary.p99_ms = gsk::percentile(measured.times_ms, 0.99);
    summary.max_ms = max_time_ms(measured);
    summary.start_rss_kib = measured.start_rss_kib;
    summary.end_rss_kib = measured.end_rss_kib;
    summary.peak_rss_kib = max_peak_kib(measured);
    summary.peak_reset_ok = measured.peak_reset_ok;
    summary.baseline_p95_ms = baseline_p95;
    summary.speedup_p95 =
        (baseline_p95 > 0.0 && summary.p95_ms > 0.0)
            ? baseline_p95 / summary.p95_ms
            : 0.0;
    summary.expected_present = !expected_path.empty();
    summary.diff_queries = comparison.diff_queries;
    summary.weighted_bias_entries = comparison.weighted_bias_entries;
    summary.rerun_batches = comparison.rerun_batches;
    summary.rss_ok =
        summary.peak_rss_kib <= static_cast<std::uint64_t>(max_rss_mib * 1024.0);
    const bool baseline_known = baseline_p95 > 0.0;
    summary.speed_ok = baseline_known ? summary.speedup_p95 >= 8.0 : true;
    summary.expected_ok = summary.expected_present && summary.diff_queries == 0;
    summary.decision = make_decision(expected_path, summary, baseline_known);
    write_summary_files(output_dir, summary);

    gsk::ArchiveRow archive;
    archive.round_tag = summary.round_tag;
    archive.timestamp = summary.timestamp;
    archive.entries_sha256 = summary.entries_sha256;
    archive.queries_sha256 = summary.queries_sha256;
    archive.entry_count = summary.entry_count;
    archive.query_count = summary.query_count;
    archive.unique_fragments = summary.unique_fragments;
    archive.duplicate_ratio = summary.duplicate_ratio;
    archive.calls = summary.calls;
    archive.p50_ms = summary.p50_ms;
    archive.p95_ms = summary.p95_ms;
    archive.p99_ms = summary.p99_ms;
    archive.max_ms = summary.max_ms;
    archive.peak_rss_kib = summary.peak_rss_kib;
    archive.start_rss_kib = summary.start_rss_kib;
    archive.end_rss_kib = summary.end_rss_kib;
    archive.decision = summary.decision;
    gsk::append_archive(archive_path, archive, archive_capacity);

    std::cout << std::setprecision(10)
              << "round=" << gsk::escape_field(summary.round_tag)
              << " entries=" << summary.entry_count << " queries=" << summary.query_count
              << " unique=" << summary.unique_fragments
              << " calls=" << summary.calls << " p50_ms=" << summary.p50_ms
              << " p95_ms=" << summary.p95_ms << " p99_ms=" << summary.p99_ms
              << " max_ms=" << summary.max_ms << " peak_rss_kib="
              << summary.peak_rss_kib << " diff_queries=" << summary.diff_queries
              << " speedup_p95=" << summary.speedup_p95
              << " decision=" << summary.decision << '\n';
    if (summary.expected_present && summary.diff_queries != 0) {
        return 2;
    }
    if (!summary.rss_ok) {
        return 5;
    }
    if (baseline_known && !summary.speed_ok) {
        return 6;
    }
    return 0;
}

void print_bench_help() {
    std::cout
        << "bench --entries FILE --queries FILE [options]\n"
        << "  --calls N          measured indexed calls (default 7)\n"
        << "  --naive-calls N    measured naive calls (default same as --calls)\n"
        << "  --warmup N         uncounted indexed warm-ups (default 1)\n"
        << "  --summary FILE     output TSV summary (default stdout)\n"
        << "  --max-rss-mib N    per-call memory limit (default 192)\n";
}

int command_bench(const Options& options) {
    if (options.has("help")) {
        print_bench_help();
        return 0;
    }
    const std::string entries_path = options.get("entries");
    const std::string queries_path = options.get("queries");
    if (entries_path.empty() || queries_path.empty()) {
        throw std::runtime_error("bench requires --entries and --queries");
    }
    const std::uint64_t calls = options.get_u64("calls", 7);
    const std::uint64_t naive_calls = options.get_u64("naive-calls", calls);
    const std::uint64_t warmup = options.has("warmup") ? options.get_u64("warmup", 0) : 1;
    const double max_rss_mib = options.get_double("max-rss-mib", 192.0);
    const std::string summary_path = options.get("summary");

    const double load_begin = gsk::monotonic_ms();
    std::vector<gsk::Entry> entries = gsk::read_entries_file(entries_path);
    const double build_begin = gsk::monotonic_ms();
    gsk::SuffixIndex index(std::move(entries));
    const double build_end = gsk::monotonic_ms();
    gsk::QueryBatch batch = gsk::read_queries_file(queries_path);
    const double load_ms = build_end - load_begin;
    const double build_ms = build_end - build_begin;

    for (std::uint64_t i = 0; i < warmup; ++i) {
        gsk::execute_query_batch(index, batch);
    }
    CallMetrics indexed = measure_calls(
        calls, [&]() { return gsk::execute_query_batch(index, batch); });
    CallMetrics naive = measure_calls(
        naive_calls,
        [&]() { return gsk::execute_query_batch_naive(index.entries(), batch); });
    const bool equal = results_equal(indexed.result, naive.result);

    const double index_p50 = gsk::percentile(indexed.times_ms, 0.50);
    const double index_p95 = gsk::percentile(indexed.times_ms, 0.95);
    const double index_p99 = gsk::percentile(indexed.times_ms, 0.99);
    const double index_max = max_time_ms(indexed);
    const double naive_p50 = gsk::percentile(naive.times_ms, 0.50);
    const double naive_p95 = gsk::percentile(naive.times_ms, 0.95);
    const double naive_p99 = gsk::percentile(naive.times_ms, 0.99);
    const double naive_max = max_time_ms(naive);
    const double speedup = index_p95 > 0.0 ? naive_p95 / index_p95 : 0.0;
    const double dup_ratio = duplicate_ratio(batch);
    const bool rss_ok =
        static_cast<double>(max_peak_kib(indexed)) / 1024.0 <= max_rss_mib;

    std::ostringstream out;
    out << std::setprecision(10)
        << "entry_count\tquery_count\tunique_fragments\tduplicate_ratio\t"
           "index_calls\tnaive_calls\tindex_p50_ms\tindex_p95_ms\tindex_p99_ms\t"
           "index_max_ms\tnaive_p50_ms\tnaive_p95_ms\tnaive_p99_ms\tnaive_max_ms\t"
           "speedup_p95\tindex_peak_rss_kib\tnaive_peak_rss_kib\t"
           "max_rss_limit_kib\tboundaries_equal\tload_ms\tbuild_ms\t"
           "warmup_calls\tpeak_reset_ok\n"
        << index.size() << '\t' << batch.rows.size() << '\t' << batch.groups.size()
        << '\t' << dup_ratio << '\t' << calls << '\t' << naive_calls << '\t'
        << index_p50 << '\t' << index_p95 << '\t' << index_p99 << '\t' << index_max
        << '\t' << naive_p50 << '\t' << naive_p95 << '\t' << naive_p99 << '\t'
        << naive_max << '\t' << speedup << '\t'
        << max_peak_kib(indexed) << '\t' << max_peak_kib(naive) << '\t'
        << static_cast<std::uint64_t>(max_rss_mib * 1024.0) << '\t'
        << (equal ? "true" : "false") << '\t' << load_ms << '\t' << build_ms
        << '\t' << warmup << '\t'
        << ((indexed.peak_reset_ok && naive.peak_reset_ok) ? "true" : "false")
        << '\n';

    if (summary_path.empty()) {
        std::cout << out.str();
    } else {
        std::ofstream summary(summary_path, std::ios::binary);
        if (!summary) {
            throw std::runtime_error("cannot write benchmark summary: " + summary_path);
        }
        summary << out.str();
    }
    return equal && rss_ok && speedup >= 8.0 ? 0 : 3;
}

void print_serve_help() {
    std::cout
        << "serve --entries FILE [options]\n"
        << " stdin commands:\n"
        << "   LOAD<TAB>queries.tsv\n"
        << "   RUN<TAB>round_tag<TAB>out_dir<TAB>calls<TAB>expected_or_-\n"
        << "   RUN_FILE<TAB>queries.tsv<TAB>round_tag<TAB>out_dir<TAB>calls<TAB>expected_or_-\n"
        << "   QUIT\n"
        << "  --archive FILE           bounded archive path\n"
        << "  --archive-capacity N     fixed archive rows (default 64)\n"
        << "  --max-rss-mib N          per-call peak limit (default 192)\n";
}

std::vector<std::string> split_tsv(const std::string& line) {
    std::vector<std::string> fields;
    std::size_t begin = 0;
    while (true) {
        const std::size_t tab = line.find('\t', begin);
        if (tab == std::string::npos) {
            fields.push_back(line.substr(begin));
            break;
        }
        fields.push_back(line.substr(begin, tab - begin));
        begin = tab + 1;
    }
    return fields;
}

int command_serve(const Options& options) {
    if (options.has("help")) {
        print_serve_help();
        return 0;
    }
    const std::string entries_path = options.get("entries");
    if (entries_path.empty()) {
        throw std::runtime_error("serve requires --entries");
    }
    const std::uint64_t archive_capacity = options.get_u64("archive-capacity", 64);
    const double max_rss_mib = options.get_double("max-rss-mib", 192.0);
    const std::string archive_path = options.get("archive", "");
    const std::string entries_sha = gsk::sha256_file(entries_path);
    std::vector<gsk::Entry> entries = gsk::read_entries_file(entries_path);
    gsk::SuffixIndex index(std::move(entries));

    std::vector<gsk::ArchiveRow> archive_rows;
    if (!archive_path.empty()) {
        archive_rows = gsk::read_archive(archive_path, archive_capacity);
    }

    gsk::QueryBatch loaded_batch;
    std::string loaded_sha;
    std::string loaded_path;
    bool has_loaded = false;
    std::uint64_t rounds = 0;
    std::uint64_t first_peak = 0;
    std::uint64_t last_peak = 0;
    double first_p95 = 0.0;
    double last_p95 = 0.0;
    bool serve_ok = true;

    std::cout << "round_tag\ttimestamp\tentries_sha256\tqueries_sha256\tentry_count\t"
                 "query_count\tunique_fragments\tduplicate_ratio\tcalls\tp50_ms\t"
                 "p95_ms\tp99_ms\tmax_ms\tstart_rss_kib\tend_rss_kib\tpeak_rss_kib\t"
                 "diff_queries\tdecision\n";

    std::string line;
    while (std::getline(std::cin, line)) {
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        if (line.empty() || line[0] == '#') {
            continue;
        }
        std::vector<std::string> fields = split_tsv(line);
        const std::string command = fields.empty() ? "" : fields[0];
        if (command == "QUIT" || command == "EXIT") {
            break;
        }
        try {
            if (command == "LOAD") {
                if (fields.size() < 2) {
                    throw std::runtime_error("LOAD requires a queries path");
                }
                loaded_path = fields[1];
                loaded_sha = gsk::sha256_file(loaded_path);
                loaded_batch = gsk::read_queries_file(loaded_path);
                has_loaded = true;
                std::cout << "LOADED\t" << gsk::escape_field(loaded_path) << '\t'
                          << loaded_sha << '\t' << loaded_batch.rows.size() << '\t'
                          << loaded_batch.groups.size() << '\n';
                continue;
            }
            const bool from_file = command == "RUN_FILE";
            if (command != "RUN" && !from_file) {
                throw std::runtime_error("unknown command: " + command);
            }
            const std::size_t offset = from_file ? 1 : 1;
            if (fields.size() < offset + 3) {
                throw std::runtime_error(
                    "RUN needs round_tag, out_dir, calls[, expected|-]");
            }
            std::string round_tag;
            std::string output_dir;
            std::uint64_t calls = 1;
            std::string expected_path;
            if (from_file) {
                if (fields.size() < 5) {
                    throw std::runtime_error(
                        "RUN_FILE needs queries, round_tag, out_dir, calls[, expected|-]");
                }
                loaded_path = fields[1];
                loaded_sha = gsk::sha256_file(loaded_path);
                loaded_batch = gsk::read_queries_file(loaded_path);
                has_loaded = true;
                round_tag = fields[2];
                output_dir = fields[3];
                calls = static_cast<std::uint64_t>(std::stoull(fields[4]));
                if (fields.size() >= 6 && fields[5] != "-") {
                    expected_path = fields[5];
                }
            } else {
                if (!has_loaded) {
                    throw std::runtime_error("RUN requires a prior LOAD");
                }
                round_tag = fields[1];
                output_dir = fields[2];
                calls = static_cast<std::uint64_t>(std::stoull(fields[3]));
                if (fields.size() >= 5 && fields[4] != "-") {
                    expected_path = fields[4];
                }
            }
            if (calls == 0) {
                throw std::runtime_error("calls must be positive");
            }
            ensure_directory(output_dir);
            CallMetrics measured = measure_calls(
                calls, [&]() { return gsk::execute_query_batch(index, loaded_batch); });
            gsk::write_result_files(index, loaded_batch, measured.result, output_dir);

            gsk::ComparisonResult comparison;
            if (!expected_path.empty()) {
                comparison = gsk::compare_expected_file(expected_path, loaded_batch,
                                                       measured.result, output_dir);
            }
            Summary summary;
            summary.round_tag = round_tag;
            summary.timestamp = gsk::local_timestamp_iso();
            summary.entries_sha256 = entries_sha;
            summary.queries_sha256 = loaded_sha;
            summary.entry_count = index.size();
            summary.active_entry_count = index.active_size();
            summary.void_entry_count = index.void_size();
            summary.query_count = loaded_batch.rows.size();
            summary.unique_fragments = loaded_batch.groups.size();
            summary.duplicate_ratio = duplicate_ratio(loaded_batch);
            summary.calls = calls;
            summary.p50_ms = gsk::percentile(measured.times_ms, 0.50);
            summary.p95_ms = gsk::percentile(measured.times_ms, 0.95);
            summary.p99_ms = gsk::percentile(measured.times_ms, 0.99);
            summary.max_ms = max_time_ms(measured);
            summary.start_rss_kib = measured.start_rss_kib;
            summary.end_rss_kib = measured.end_rss_kib;
            summary.peak_rss_kib = max_peak_kib(measured);
            summary.peak_reset_ok = measured.peak_reset_ok;
            summary.expected_present = !expected_path.empty();
            summary.diff_queries = comparison.diff_queries;
            summary.weighted_bias_entries = comparison.weighted_bias_entries;
            summary.rerun_batches = comparison.rerun_batches;
            summary.rss_ok =
                summary.peak_rss_kib <= static_cast<std::uint64_t>(max_rss_mib * 1024.0);
            summary.speed_ok = true;
            summary.expected_ok = summary.expected_present && summary.diff_queries == 0;
            summary.decision = make_decision(expected_path, summary, false);
            write_summary_files(output_dir, summary);

            gsk::ArchiveRow row;
            row.round_tag = summary.round_tag;
            row.timestamp = summary.timestamp;
            row.entries_sha256 = summary.entries_sha256;
            row.queries_sha256 = summary.queries_sha256;
            row.entry_count = summary.entry_count;
            row.query_count = summary.query_count;
            row.unique_fragments = summary.unique_fragments;
            row.duplicate_ratio = summary.duplicate_ratio;
            row.calls = summary.calls;
            row.p50_ms = summary.p50_ms;
            row.p95_ms = summary.p95_ms;
            row.p99_ms = summary.p99_ms;
            row.max_ms = summary.max_ms;
            row.peak_rss_kib = summary.peak_rss_kib;
            row.start_rss_kib = summary.start_rss_kib;
            row.end_rss_kib = summary.end_rss_kib;
            row.decision = summary.decision;
            archive_rows.push_back(row);
            if (archive_capacity != 0 && archive_rows.size() > archive_capacity) {
                archive_rows.erase(
                    archive_rows.begin(),
                    archive_rows.begin() +
                        static_cast<std::ptrdiff_t>(archive_rows.size() - archive_capacity));
            }
            if (!archive_path.empty()) {
                gsk::write_archive(archive_path, archive_rows, archive_capacity);
            }

            if (rounds == 0) {
                first_peak = summary.peak_rss_kib;
                first_p95 = summary.p95_ms;
            }
            last_peak = summary.peak_rss_kib;
            last_p95 = summary.p95_ms;
            ++rounds;
            if (!summary.rss_ok || (summary.expected_present && summary.diff_queries != 0)) {
                serve_ok = false;
            }
            std::cout << std::setprecision(10) << gsk::escape_field(summary.round_tag)
                      << '\t' << gsk::escape_field(summary.timestamp) << '\t'
                      << summary.entries_sha256 << '\t' << summary.queries_sha256 << '\t'
                      << summary.entry_count << '\t' << summary.query_count << '\t'
                      << summary.unique_fragments << '\t' << summary.duplicate_ratio
                      << '\t' << summary.calls << '\t' << summary.p50_ms << '\t'
                      << summary.p95_ms << '\t' << summary.p99_ms << '\t'
                      << summary.max_ms << '\t' << summary.start_rss_kib << '\t'
                      << summary.end_rss_kib << '\t' << summary.peak_rss_kib << '\t'
                      << summary.diff_queries << '\t'
                      << gsk::escape_field(summary.decision) << std::endl;
        } catch (const std::exception& error) {
            std::cout << "ERROR\t" << gsk::escape_field(error.what()) << std::endl;
            serve_ok = false;
        }
    }

    const double growth_percent =
        first_peak == 0 ? 0.0
                        : 100.0 * (static_cast<double>(last_peak) - first_peak) /
                              static_cast<double>(first_peak);
    std::cout << std::setprecision(10) << "SERVE_END\trounds=" << rounds
              << "\tfirst_peak_rss_kib=" << first_peak
              << "\tlast_peak_rss_kib=" << last_peak
              << "\tpeak_growth_percent=" << growth_percent
              << "\tfirst_p95_ms=" << first_p95 << "\tlast_p95_ms=" << last_p95
              << "\tstatus=" << (serve_ok ? "PASS" : "FAIL") << '\n';
    return serve_ok ? 0 : 4;
}

int command_hash(const Options& options) {
    const std::string path = options.get("file");
    if (path.empty()) {
        throw std::runtime_error("hash requires --file");
    }
    std::cout << gsk::sha256_file(path) << '\n';
    return 0;
}

void print_help() {
    std::cout
        << "gskernel commands:\n"
        << "  query   one batch, one or more measured calls, diff and summary\n"
        << "  bench   indexed vs independent naive timing and memory\n"
        << "  serve   persistent index over stdin-driven rounds\n"
        << "  hash    print a file SHA-256 identifier\n";
}

} // namespace

int main(int argc, char** argv) {
    try {
        const Options options = parse_options(argc, argv);
        if (options.command == "help" || options.command == "--help") {
            print_help();
            return 0;
        }
        if (options.command == "query") {
            return command_query(options);
        }
        if (options.command == "bench") {
            return command_bench(options);
        }
        if (options.command == "serve") {
            return command_serve(options);
        }
        if (options.command == "hash") {
            return command_hash(options);
        }
        throw std::runtime_error("unknown command: " + options.command);
    } catch (const std::exception& error) {
        std::cerr << "gskernel: " << error.what() << '\n';
        return 1;
    }
}
