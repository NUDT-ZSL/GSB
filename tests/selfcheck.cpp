#include "gsb/format.hpp"
#include "gsb/generator.hpp"
#include "gsb/json.hpp"
#include "gsb/reducer.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <iterator>
#include <limits>
#include <string>
#include <system_error>
#include <unistd.h>
#include <vector>

namespace {

struct Tally {
    std::uint32_t label_count = 0;
    std::uint64_t records = 0;
    std::uint64_t accepted = 0;
    std::uint64_t rejected = 0;
    std::uint64_t padding_points_ignored = 0;
    std::array<std::uint64_t, 5> rejected_by_reason{};
    std::vector<std::uint64_t> frequency;
};

struct Checker {
    std::uint64_t checks = 0;
    std::uint64_t failures = 0;

    void check(bool condition, const std::string& message) {
        ++checks;
        if (!condition) {
            ++failures;
            std::cerr << "FAIL: " << message << "\n";
        }
    }
};

std::string temp_dir() {
    const auto path = std::filesystem::temp_directory_path() /
                      ("gsb-selfcheck-" + std::to_string(::getpid()));
    std::error_code ec;
    std::filesystem::remove_all(path, ec);
    std::filesystem::create_directories(path, ec);
    return path.string();
}

bool read_exact(std::ifstream& in, void* data, std::size_t size) {
    in.read(static_cast<char*>(data), static_cast<std::streamsize>(size));
    return static_cast<std::size_t>(in.gcount()) == size;
}

bool naive_evaluate(const std::string& path, Tally& tally, std::string& error) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        error = "cannot open " + path;
        return false;
    }
    std::array<std::uint8_t, gsb::kHeaderSize> raw_header{};
    if (!read_exact(in, raw_header.data(), raw_header.size())) {
        error = "short header";
        return false;
    }
    gsb::FileHeader header;
    if (!gsb::parse_header(raw_header.data(), raw_header.size(), header, error)) {
        return false;
    }
    if (tally.label_count == 0) {
        tally.label_count = header.label_count;
        tally.frequency.assign(header.label_count, 0);
    } else if (tally.label_count != header.label_count) {
        error = "label domain mismatch in naive evaluator";
        return false;
    }

    std::uint64_t stride = 0;
    if (!gsb::expected_record_stride(header, stride, error)) {
        return false;
    }
    if (stride > std::numeric_limits<std::size_t>::max()) {
        error = "record too large";
        return false;
    }
    std::vector<std::uint8_t> record(static_cast<std::size_t>(stride));
    for (std::uint64_t i = 0; i < header.sample_count; ++i) {
        if (!read_exact(in, record.data(), record.size())) {
            error = "short record";
            return false;
        }
        const std::uint32_t label = gsb::load_le32(record.data() + 8);
        const std::uint32_t valid = gsb::load_le32(record.data() + 12);
        std::uint8_t status = 0;
        if (label >= header.label_count) {
            status = gsb::kStatusLabelOutOfRange;
        } else if (valid == 0) {
            status = gsb::kStatusEmptyPoints;
        } else if (valid > header.points_per_sample) {
            status = gsb::kStatusInvalidPointLength;
        } else {
            const std::uint64_t padding_begin =
                gsb::kRecordHeaderSize +
                static_cast<std::uint64_t>(valid) * header.point_width;
            const std::uint64_t padding_bytes =
                static_cast<std::uint64_t>(header.points_per_sample - valid) *
                header.point_width;
            for (std::uint64_t byte = 0; byte < padding_bytes; ++byte) {
                if (record[static_cast<std::size_t>(padding_begin + byte)] != 0) {
                    status = gsb::kStatusPaddingNonzero;
                    break;
                }
            }
        }
        ++tally.records;
        if (status == 0) {
            ++tally.accepted;
            ++tally.frequency[label];
            tally.padding_points_ignored +=
                header.points_per_sample - valid;
        } else {
            ++tally.rejected;
            ++tally.rejected_by_reason[status];
        }
    }
    return true;
}

std::uint64_t label_differences(const std::vector<std::uint64_t>& actual,
                                const std::vector<std::uint64_t>& expected) {
    const std::size_t count = std::max(actual.size(), expected.size());
    std::uint64_t differences = 0;
    for (std::size_t i = 0; i < count; ++i) {
        const std::uint64_t a = i < actual.size() ? actual[i] : 0;
        const std::uint64_t b = i < expected.size() ? expected[i] : 0;
        differences += a == b ? 0 : 1;
    }
    return differences;
}

bool compare_snapshot(Checker& checker, const gsb::Snapshot& snapshot,
                      const Tally& expected, const std::string& context) {
    const std::uint64_t differences =
        label_differences(snapshot.frequency, expected.frequency);
    checker.check(differences == 0, context + ": label differences " +
                                       std::to_string(differences));
    checker.check(snapshot.label_count == expected.label_count,
                  context + ": label_count");
    checker.check(snapshot.records == expected.records,
                  context + ": records");
    checker.check(snapshot.accepted == expected.accepted,
                  context + ": accepted");
    checker.check(snapshot.rejected == expected.rejected,
                  context + ": rejected");
    checker.check(snapshot.padding_points_ignored ==
                      expected.padding_points_ignored,
                  context + ": ignored padding points");
    checker.check(snapshot.label_contributions_from_padding == 0,
                  context + ": padding label contributions must be zero");
    checker.check(snapshot.rejected_by_reason ==
                      expected.rejected_by_reason,
                  context + ": rejection reason counts");
    return differences == 0;
}

void compare_batch_frequency(Checker& checker, const gsb::BatchInfo& batch,
                             const Tally& expected,
                             const std::string& context) {
    std::vector<std::uint64_t> actual(expected.label_count, 0);
    for (const auto& item : batch.frequency) {
        if (item.label < actual.size()) {
            actual[item.label] = item.samples;
        }
    }
    const std::uint64_t differences =
        label_differences(actual, expected.frequency);
    checker.check(differences == 0, context + ": batch label differences " +
                                       std::to_string(differences));
    checker.check(batch.label_contributions_from_padding == 0,
                  context + ": batch padding contributions");
    checker.check(batch.diagnostics.size() == expected.rejected,
                  context + ": diagnostic count");
}

bool write_padding_case(const std::string& path, std::string& error) {
    constexpr std::uint32_t points = 8;
    constexpr std::uint64_t samples = 4;
    constexpr std::uint32_t labels = 3;
    constexpr std::uint64_t stride = gsb::kRecordHeaderSize + points;
    gsb::FileHeader header;
    header.version = gsb::kVersion;
    header.header_size = gsb::kHeaderSize;
    header.point_width = 1;
    header.flags = gsb::kFlagFixedWidth;
    header.label_count = labels;
    header.sample_count = samples;
    header.points_per_sample = points;
    header.record_header_size = gsb::kRecordHeaderSize;
    header.point_total = samples * points;
    header.payload_bytes = samples * stride;

    std::vector<std::uint8_t> bytes(
        static_cast<std::size_t>(gsb::kHeaderSize + samples * stride), 0);
    gsb::write_header(bytes.data(), header);
    auto record = [&](std::uint64_t index) {
        return bytes.data() + gsb::kHeaderSize + index * stride;
    };
    auto fill = [&](std::uint64_t index, std::uint64_t id, std::uint32_t label,
                    std::uint32_t valid) {
        gsb::store_le64(record(index), id);
        gsb::store_le32(record(index) + 8, label);
        gsb::store_le32(record(index) + 12, valid);
    };
    fill(0, 100, 0, 1);
    fill(1, 101, 1, 0);
    fill(2, 102, labels, 1);
    fill(3, 103, 2, 1);
    record(3)[gsb::kRecordHeaderSize + 5] = 9;

    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) {
        error = "cannot create padding case";
        return false;
    }
    out.write(reinterpret_cast<const char*>(bytes.data()),
              static_cast<std::streamsize>(bytes.size()));
    if (!out) {
        error = "cannot write padding case";
        return false;
    }
    return true;
}

bool compare_generated_expected(Checker& checker,
                                const gsb::Snapshot& snapshot,
                                const gsb::GenerateResult& generated,
                                const std::string& context) {
    checker.check(snapshot.accepted == generated.accepted,
                  context + ": generated accepted");
    checker.check(snapshot.rejected == generated.rejected,
                  context + ": generated rejected");
    checker.check(snapshot.frequency == generated.frequency,
                  context + ": generated frequency");
    checker.check(snapshot.padding_points_ignored ==
                      generated.padding_points_ignored,
                  context + ": generated padding points");
    return snapshot.frequency == generated.frequency;
}

struct BenchResult {
    std::uint64_t elapsed_us = 0;
    std::uint64_t peak_rss_kib = 0;
    std::uint64_t bytes = 0;
    std::uint64_t samples = 0;
    bool labels_match = false;
};

struct StressResult {
    std::uint64_t submissions = 0;
    std::uint64_t p95_us = 0;
    std::uint64_t max_us = 0;
    std::uint64_t peak_rss_kib = 0;
    std::uint64_t rss_first_kib = 0;
    std::uint64_t rss_last_kib = 0;
    std::uint64_t retained_entries = 0;
};

BenchResult run_bench_once(const std::filesystem::path& root,
                           const gsb::GenerateOptions& options,
                           Checker& checker, const std::string& context) {
    gsb::GenerateOptions actual = options;
    actual.output_dir = root.string();
    actual.write_manifest = false;
    actual.write_expected = false;
    const gsb::GenerateResult generated = gsb::generate_samples(actual);
    checker.check(generated.ok, context + ": generation " + generated.error);

    std::vector<std::string> paths;
    std::uint64_t bytes = 0;
    for (const auto& file : generated.files) {
        paths.push_back(file.path);
        bytes += file.bytes;
    }
    gsb::Reducer reducer;
    const gsb::BatchInfo warmup = reducer.submit(paths);
    checker.check(warmup.ok, context + ": warmup " + warmup.error);
    reducer.reset();
    const gsb::BatchInfo batch = reducer.submit(paths);
    const gsb::Snapshot snapshot = reducer.snapshot();
    checker.check(batch.ok, context + ": reducer " + batch.error);
    checker.check(compare_generated_expected(checker, snapshot, generated, context),
                  context + ": expected frequency");
    BenchResult result;
    result.elapsed_us = batch.elapsed_us;
    result.peak_rss_kib = std::max(snapshot.peak_rss_kib, batch.peak_rss_kib);
    result.bytes = bytes;
    result.samples = options.samples;
    result.labels_match = snapshot.frequency == generated.frequency;
    return result;
}

void print_bench_json(const std::string& name, const BenchResult& result) {
    std::string out;
    out += "{\"name\":";
    gsb::json_string(out, name);
    out += ",\"samples\":";
    gsb::json_u64(out, result.samples);
    out += ",\"bytes\":";
    gsb::json_u64(out, result.bytes);
    out += ",\"elapsed_us\":";
    gsb::json_u64(out, result.elapsed_us);
    out += ",\"peak_rss_kib\":";
    gsb::json_u64(out, result.peak_rss_kib);
    out += ",\"labels_match\":";
    out += result.labels_match ? "true" : "false";
    out.push_back('}');
    std::cout << out << '\n';
}

StressResult run_stress(const std::filesystem::path& root,
                        std::uint64_t samples, std::uint32_t points,
                        std::uint32_t labels, Checker& checker) {
    gsb::GenerateOptions options;
    options.output_dir = (root / "stress").string();
    options.samples = samples;
    options.points_per_sample = points;
    options.point_width = 1;
    options.label_count = labels;
    options.shards = 2000;
    options.write_manifest = false;
    options.write_expected = false;
    const gsb::GenerateResult generated = gsb::generate_samples(options);
    checker.check(generated.ok, "stress generation: " + generated.error);

    gsb::Reducer reducer;
    std::vector<std::uint64_t> latencies;
    latencies.reserve(generated.files.size());
    StressResult result;
    std::uint64_t max_batch_records = 0;
    bool any_failure = false;
    for (const auto& file : generated.files) {
        const gsb::BatchInfo batch = reducer.submit({file.path});
        if (!batch.ok) {
            any_failure = true;
            checker.check(false, "stress submit: " + batch.error);
            break;
        }
        max_batch_records =
            std::max(max_batch_records,
                     static_cast<std::uint64_t>(
                         batch.files.empty() ? 0 : batch.files[0].records));
        latencies.push_back(batch.elapsed_us);
        result.peak_rss_kib =
            std::max(result.peak_rss_kib, batch.peak_rss_kib);
        if (result.rss_first_kib == 0) {
            result.rss_first_kib = batch.rss_kib;
        }
        result.rss_last_kib = batch.rss_kib;
    }
    if (!any_failure && !latencies.empty()) {
        std::sort(latencies.begin(), latencies.end());
        const std::size_t p95_rank =
            std::max<std::size_t>(
                1, (latencies.size() * 95U + 99U) / 100U) -
            1U;
        result.submissions = latencies.size();
        result.p95_us = latencies[p95_rank];
        result.max_us = latencies.back();
        const gsb::Summary summary = reducer.summary();
        result.retained_entries = summary.retained_location_entries;
        checker.check(result.submissions >= 2000,
                      "stress requires at least 2000 submissions");
        checker.check(result.p95_us <= 60'000,
                      "stress p95 exceeds 60 ms");
        checker.check(result.max_us <= 600'000,
                      "stress maximum exceeds 600 ms");
        checker.check(result.peak_rss_kib <= 512U * 1024U,
                      "stress peak RSS exceeds 512 MiB");
        checker.check(result.retained_entries == max_batch_records,
                      "stress locator retention grows across submissions");
        checker.check(summary.overall.latency.count == result.submissions,
                      "stress summary latency count");
    }

    std::string out;
    out += "{\"name\":\"stress\",\"submissions\":";
    gsb::json_u64(out, result.submissions);
    out += ",\"p95_us\":";
    gsb::json_u64(out, result.p95_us);
    out += ",\"max_us\":";
    gsb::json_u64(out, result.max_us);
    out += ",\"peak_rss_kib\":";
    gsb::json_u64(out, result.peak_rss_kib);
    out += ",\"rss_first_kib\":";
    gsb::json_u64(out, result.rss_first_kib);
    out += ",\"rss_last_kib\":";
    gsb::json_u64(out, result.rss_last_kib);
    out += ",\"retained_entries\":";
    gsb::json_u64(out, result.retained_entries);
    out.push_back('}');
    std::cout << out << '\n';
    return result;
}

int run_quick(const std::string& root) {
    Checker checker;
    const auto base_dir = std::filesystem::path(root) / "base";
    gsb::GenerateOptions options;
    options.output_dir = base_dir.string();
    options.samples = 12'000;
    options.points_per_sample = 64;
    options.point_width = 1;
    options.label_count = 7;
    options.shards = 17;
    options.duplicate_every = 53;
    options.invalid_label_every = 97;
    options.empty_every = 89;
    options.write_manifest = false;
    options.write_expected = false;

    const gsb::GenerateResult generated = gsb::generate_samples(options);
    checker.check(generated.ok, "generation: " + generated.error);
    std::vector<std::string> paths;
    for (const auto& file : generated.files) {
        paths.push_back(file.path);
    }

    Tally expected;
    std::string error;
    for (const auto& path : paths) {
        checker.check(naive_evaluate(path, expected, error),
                      "naive evaluation: " + error);
    }

    gsb::Reducer reducer;
    const gsb::BatchInfo large = reducer.submit(paths);
    checker.check(large.ok, "large batch: " + large.error);
    checker.check(large.mode == "large", "large batch mode");
    checker.check(large.encoded_points ==
                      static_cast<std::uint64_t>(options.samples) *
                          options.points_per_sample,
                  "large batch encoded point total");
    const gsb::Snapshot large_snapshot = reducer.snapshot();
    checker.check(compare_snapshot(checker, large_snapshot, expected, "large"),
                  "large snapshot differs from independent evaluation");
    compare_batch_frequency(checker, large, expected, "large");

    const gsb::LocateResult duplicate = reducer.locate(52, 16);
    checker.check(duplicate.total_found >= 2,
                  "duplicate sample id must be retained as distinct occurrences");
    for (const auto& item : duplicate.items) {
        checker.check(item.counted, "duplicate locate counted flag");
        checker.check(item.path.find(".gsb") != std::string::npos,
                      "duplicate locate file path");
    }

    gsb::Summary summary = reducer.summary();
    checker.check(summary.batches == 1, "summary batch count");
    checker.check(summary.retained_location_entries == options.samples,
                  "summary retains only the last batch");
    checker.check(summary.overall.latency.count == 1,
                  "summary latency count");

    reducer.reset();
    for (const auto& path : paths) {
        const gsb::BatchInfo batch = reducer.submit({path});
        checker.check(batch.ok, "parallel single-file submission: " + batch.error);
    }
    const gsb::Snapshot split_snapshot = reducer.snapshot();
    checker.check(compare_snapshot(checker, split_snapshot, expected, "split"),
                  "re-sharded submission differs");
    checker.check(label_differences(split_snapshot.frequency,
                                    large_snapshot.frequency) == 0,
                  "large and re-sharded labels differ");

    reducer.reset();
    std::vector<std::string> order;
    for (int round = 0; round < 2; ++round) {
        for (std::size_t i = 0; i < paths.size(); ++i) {
            order.push_back(paths[(i * 7 + 3) % paths.size()]);
        }
    }
    for (const auto& path : order) {
        const gsb::BatchInfo batch = reducer.submit({path});
        checker.check(batch.ok, "interleaved submission: " + batch.error);
    }
    Tally doubled = expected;
    for (auto& count : doubled.frequency) {
        count *= 2;
    }
    doubled.records *= 2;
    doubled.accepted *= 2;
    doubled.rejected *= 2;
    doubled.padding_points_ignored *= 2;
    for (auto& count : doubled.rejected_by_reason) {
        count *= 2;
    }
    const gsb::Snapshot interleaved = reducer.snapshot();
    checker.check(compare_snapshot(checker, interleaved, doubled, "interleaved"),
                  "interleaved repeated submissions differ");

    reducer.reset();
    const auto single_dir = std::filesystem::path(root) / "single";
    gsb::GenerateOptions single_options = options;
    single_options.output_dir = single_dir.string();
    single_options.samples = 96;
    single_options.points_per_sample = 32;
    single_options.shards = 96;
    single_options.duplicate_every = 11;
    single_options.invalid_label_every = 41;
    single_options.empty_every = 37;
    const gsb::GenerateResult single_generated =
        gsb::generate_samples(single_options);
    checker.check(single_generated.ok,
                  "single generation: " + single_generated.error);
    Tally single_expected;
    for (const auto& file : single_generated.files) {
        checker.check(naive_evaluate(file.path, single_expected, error),
                      "single naive evaluation: " + error);
        const gsb::BatchInfo batch = reducer.submit({file.path});
        checker.check(batch.ok, "single submission: " + batch.error);
        checker.check(batch.mode == "single", "single submission mode");
    }
    const gsb::Snapshot single_snapshot = reducer.snapshot();
    checker.check(compare_snapshot(checker, single_snapshot, single_expected,
                                   "single-mode"),
                  "single-record submission differs");

    reducer.reset();
    Tally wide_expected;
    std::vector<std::string> wide_paths;
    for (std::uint8_t width : {std::uint8_t{2}, std::uint8_t{4}}) {
        gsb::GenerateOptions wide_options = options;
        wide_options.output_dir =
            (std::filesystem::path(root) /
             ("wide-" + std::to_string(width)))
                .string();
        wide_options.samples = 128;
        wide_options.points_per_sample = width == 2 ? 31 : 17;
        wide_options.point_width = width;
        wide_options.shards = 2;
        const gsb::GenerateResult wide_generated =
            gsb::generate_samples(wide_options);
        checker.check(wide_generated.ok,
                      "wide generation: " + wide_generated.error);
        for (const auto& file : wide_generated.files) {
            wide_paths.push_back(file.path);
            checker.check(naive_evaluate(file.path, wide_expected, error),
                          "wide naive evaluation: " + error);
        }
    }
    const gsb::BatchInfo wide_batch = reducer.submit(wide_paths);
    checker.check(wide_batch.ok, "wide batch: " + wide_batch.error);
    checker.check(compare_snapshot(checker, reducer.snapshot(), wide_expected,
                                   "wide-points"),
                  "2-byte/4-byte point batches differ");

    reducer.reset();
    const auto padding_path = std::filesystem::path(root) / "padding.gsb";
    checker.check(write_padding_case(padding_path.string(), error),
                  "padding case: " + error);
    const gsb::BatchInfo padding_batch = reducer.submit({padding_path.string()});
    checker.check(padding_batch.ok, "padding case rejected as batch: " +
                                        padding_batch.error);
    checker.check(padding_batch.accepted == 1, "padding case accepted count");
    checker.check(padding_batch.rejected == 3, "padding case rejected count");
    checker.check(padding_batch.rejected_by_reason[gsb::kStatusEmptyPoints] == 1,
                  "padding case empty rejection");
    checker.check(padding_batch.rejected_by_reason[gsb::kStatusLabelOutOfRange] == 1,
                  "padding case label rejection");
    checker.check(padding_batch.rejected_by_reason[gsb::kStatusPaddingNonzero] == 1,
                  "padding case padding rejection");
    checker.check(padding_batch.diagnostics.size() == 3,
                  "padding case diagnostics");
    bool padding_location_ok = false;
    for (const auto& item : padding_batch.diagnostics) {
        if (item.status == gsb::kStatusPaddingNonzero && item.sample_id == 103 &&
            item.point_index == 5) {
            padding_location_ok = true;
        }
    }
    checker.check(padding_location_ok,
                  "padding rejection must identify sample 103 point 5");
    const gsb::Snapshot padding_snapshot = reducer.snapshot();
    checker.check(padding_snapshot.frequency[0] == 1,
                  "single-point sample must count once");
    checker.check(padding_snapshot.frequency[2] == 0,
                  "sample with nonzero padding must not be counted");
    checker.check(padding_snapshot.padding_points_ignored == 7,
                  "padding point tally");
    const gsb::LocateResult padding_locate = reducer.locate(103, 8);
    checker.check(padding_locate.total_found == 1 &&
                      padding_locate.items.size() == 1 &&
                      padding_locate.items[0].point_index == 5 &&
                      padding_locate.items[0].status ==
                          gsb::kStatusPaddingNonzero,
                  "LOCATE must explain sample 103 at point 5");

    const auto truncated_path = std::filesystem::path(root) / "truncated.gsb";
    {
        std::ifstream in(padding_path, std::ios::binary);
        std::vector<std::uint8_t> bytes(
            (std::istreambuf_iterator<char>(in)),
            std::istreambuf_iterator<char>());
        if (!bytes.empty()) {
            bytes.resize(bytes.size() - 1);
        }
        std::ofstream out(truncated_path, std::ios::binary | std::ios::trunc);
        out.write(reinterpret_cast<const char*>(bytes.data()),
                  static_cast<std::streamsize>(bytes.size()));
    }
    const gsb::BatchInfo truncated =
        reducer.submit({truncated_path.string()});
    checker.check(!truncated.ok, "truncated file must be rejected");
    const gsb::Snapshot after_truncated = reducer.snapshot();
    checker.check(after_truncated.records == padding_snapshot.records &&
                      after_truncated.frequency == padding_snapshot.frequency,
                  "failed submission must not partially mutate the index");

    std::cout << "{\"ok\":";
    std::cout << (checker.failures == 0 ? "true" : "false");
    std::cout << ",\"mode\":\"quick\",\"checks\":";
    std::cout << checker.checks;
    std::cout << ",\"failures\":";
    std::cout << checker.failures;
    std::cout << "}\n";
    return checker.failures == 0 ? 0 : 1;
}

int run_bench(const std::string& root, std::uint64_t samples,
              std::uint32_t points, std::uint32_t labels) {
    Checker checker;
    gsb::GenerateOptions base_options;
    base_options.samples = samples;
    base_options.points_per_sample = points;
    base_options.point_width = 1;
    base_options.label_count = labels;
    base_options.shards = 16;
    base_options.write_manifest = false;
    base_options.write_expected = false;

    const auto base_dir = std::filesystem::path(root) / "bench-base";
    const BenchResult base =
        run_bench_once(base_dir, base_options, checker, "base");

    gsb::GenerateOptions extended_options = base_options;
    extended_options.samples = samples * 3;
    extended_options.shards = 32;
    const auto extended_dir =
        std::filesystem::path(root) / "bench-extended";
    const BenchResult extended =
        run_bench_once(extended_dir, extended_options, checker, "extended");
    const StressResult stress =
        run_stress(root, samples, points, labels, checker);

    const bool base_256 = base.peak_rss_kib <= 256U * 1024U &&
                          base.elapsed_us <= 12'000'000U;
    const bool base_512 = base.peak_rss_kib <= 512U * 1024U &&
                          base.elapsed_us <= 6'000'000U;
    const bool extended_ok =
        extended.peak_rss_kib <= 768U * 1024U &&
        (base.elapsed_us == 0 ||
         static_cast<double>(extended.elapsed_us) <=
             4.5 * static_cast<double>(base.elapsed_us));
    checker.check(base_256,
                  "base does not satisfy <=256 MiB and <=12 s");
    checker.check(base_512,
                  "base does not satisfy <=512 MiB and <=6 s");
    checker.check(extended_ok, "extended does not satisfy 4.5x and <=768 MiB");
    checker.check(stress.retained_entries > 0,
                  "stress did not retain the last batch locator");

    print_bench_json("base", base);
    print_bench_json("extended", extended);
    std::string verdict;
    verdict += "{\"ok\":";
    verdict += checker.failures == 0 ? "true" : "false";
    verdict += ",\"mode\":\"bench\",\"checks\":";
    verdict += std::to_string(checker.checks);
    verdict += ",\"failures\":";
    verdict += std::to_string(checker.failures);
    verdict += ",\"base_within_256mib_12s\":";
    verdict += base_256 ? "true" : "false";
    verdict += ",\"base_within_512mib_6s\":";
    verdict += base_512 ? "true" : "false";
    verdict += ",\"extended_within_4_5x_768mib\":";
    verdict += extended_ok ? "true" : "false";
    verdict.push_back('}');
    std::cout << verdict << '\n';
    return checker.failures == 0 ? 0 : 1;
}

bool parse_u64(const std::string& text, std::uint64_t& value) {
    if (text.empty() || text[0] == '-') {
        return false;
    }
    char* end = nullptr;
    const unsigned long long parsed = std::strtoull(text.c_str(), &end, 10);
    if (end == text.c_str() || *end != '\0') {
        return false;
    }
    value = static_cast<std::uint64_t>(parsed);
    return true;
}

}  // namespace

int main(int argc, char** argv) {
    bool bench = false;
    std::uint64_t samples = 600'000;
    std::uint32_t points = 224;
    std::uint32_t labels = 256;
    for (int i = 1; i < argc; ++i) {
        const std::string arg = argv[i];
        auto next = [&](const char* name) -> std::string {
            if (i + 1 >= argc) {
                std::cerr << "missing value for " << name << "\n";
                std::exit(2);
            }
            return argv[++i];
        };
        if (arg == "--quick") {
            bench = false;
        } else if (arg == "--bench") {
            bench = true;
        } else if (arg == "--samples") {
            if (!parse_u64(next("--samples"), samples)) {
                std::cerr << "invalid --samples\n";
                return 2;
            }
        } else if (arg == "--points") {
            std::uint64_t value = 0;
            if (!parse_u64(next("--points"), value) ||
                value > std::numeric_limits<std::uint32_t>::max()) {
                std::cerr << "invalid --points\n";
                return 2;
            }
            points = static_cast<std::uint32_t>(value);
        } else if (arg == "--labels") {
            std::uint64_t value = 0;
            if (!parse_u64(next("--labels"), value) ||
                value > std::numeric_limits<std::uint32_t>::max()) {
                std::cerr << "invalid --labels\n";
                return 2;
            }
            labels = static_cast<std::uint32_t>(value);
        } else if (arg == "--help" || arg == "-h") {
            std::cout << "Usage: gsb_selfcheck [--quick|--bench] "
                         "[--samples N --points N --labels N]\n";
            return 0;
        } else {
            std::cerr << "unknown option: " << arg << "\n";
            return 2;
        }
    }

    const std::string root = temp_dir();
    const int code = bench ? run_bench(root, samples, points, labels)
                           : run_quick(root);
    std::error_code ec;
    std::filesystem::remove_all(root, ec);
    return code;
}
