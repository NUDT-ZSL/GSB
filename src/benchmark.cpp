#include "gsb/runner.hpp"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <map>
#include <memory>
#include <stdexcept>
#include <string>
#include <thread>
#include <utility>
#include <vector>

namespace gsb {
namespace {

using Clock = std::chrono::steady_clock;

class DurationHistogram {
public:
    void add(std::uint64_t nanoseconds) {
        max_ns = std::max(max_ns, nanoseconds);
        ++count;
        const std::size_t index = bucket_index(nanoseconds);
        if (index >= buckets.size()) {
            buckets.resize(index + 1, 0);
        }
        ++buckets[index];
    }

    void merge(const DurationHistogram& other) {
        max_ns = std::max(max_ns, other.max_ns);
        count += other.count;
        if (buckets.size() < other.buckets.size()) {
            buckets.resize(other.buckets.size(), 0);
        }
        for (std::size_t i = 0; i < other.buckets.size(); ++i) {
            buckets[i] += other.buckets[i];
        }
    }

    std::uint64_t p99_upper() const {
        if (count == 0) {
            return 0;
        }
        const std::uint64_t target = (count * 99 + 99) / 100;
        std::uint64_t accumulated = 0;
        for (std::size_t i = 0; i < buckets.size(); ++i) {
            accumulated += buckets[i];
            if (accumulated >= target) {
                return bucket_upper(i);
            }
        }
        return max_ns;
    }

    std::uint64_t count{};
    std::uint64_t max_ns{};

private:
    static std::size_t bucket_index(std::uint64_t value) {
        if (value < 1024) {
            return static_cast<std::size_t>(value);
        }
        if (value < (1ULL << 16)) {
            return 1024 + static_cast<std::size_t>((value - 1024) / 64);
        }
        if (value < (1ULL << 20)) {
            return 1024 + 960 + static_cast<std::size_t>((value - (1ULL << 16)) / 4096);
        }
        return 1024 + 960 + 240 + static_cast<std::size_t>(value / (1ULL << 20));
    }

    static std::uint64_t bucket_upper(std::size_t index) {
        if (index < 1024) {
            return index;
        }
        if (index < 1024 + 960) {
            return 1024 + static_cast<std::uint64_t>(index - 1024 + 1) * 64 - 1;
        }
        if (index < 1024 + 960 + 240) {
            return (1ULL << 16) +
                   static_cast<std::uint64_t>(index - 1024 - 960 + 1) * 4096 - 1;
        }
        return static_cast<std::uint64_t>(index - 1024 - 960 - 240 + 1) * (1ULL << 20) - 1;
    }

    std::vector<std::uint64_t> buckets;
};

class SplitMix64 {
public:
    explicit SplitMix64(std::uint64_t seed) : state_(seed) {}

    std::uint64_t next() {
        std::uint64_t z = (state_ += 0x9e3779b97f4a7c15ULL);
        z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
        z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
        return z ^ (z >> 31);
    }

    std::uint32_t range(std::uint32_t low, std::uint32_t high) {
        return low + static_cast<std::uint32_t>(next() % (high - low + 1));
    }

private:
    std::uint64_t state_;
};

struct SemanticSink final : Sink {
    std::uint64_t digest{0xcbf29ce484222325ULL};
    std::uint64_t documents{};
    std::uint64_t sensors{};
    std::uint64_t values{};
    std::uint64_t pending_snapshots{};
    std::uint64_t pending_fields{};
    std::uint64_t malformed_tags{};
    std::uint64_t unmatched_close_tags{};
    std::uint64_t numeric_errors{};

    static void mix(std::uint64_t& hash, std::string_view value) {
        hash = fnv1a64(value, hash);
        hash = fnv1a64("\x1f", hash);
    }

    static void mix_number(std::uint64_t& hash, std::uint64_t value) {
        const std::string text = std::to_string(value);
        mix(hash, text);
    }

    void on_document(const DocumentEvent& event) override {
        ++documents;
        mix(digest, "D");
        mix(digest, event.source);
        mix_number(digest, event.doc_seq);
        mix_number(digest, event.start);
        mix_number(digest, event.end);
        mix(digest, event.linkage);
        mix_number(digest, event.gap_bytes);
        mix(digest, event.buoy);
        mix(digest, event.station);
        mix(digest, event.document_id);
    }

    void on_sensor(const SensorEvent& event) override {
        if (event.decision != Decision::Boundary) {
            ++sensors;
        }
        mix(digest, "S");
        mix(digest, event.source);
        mix_number(digest, event.doc_seq);
        mix_number(digest, event.start);
        mix_number(digest, event.end);
        mix_number(digest, event.occurrence);
        mix(digest, event.interface_id);
        mix(digest, event.generation);
        mix(digest, decision_name(event.decision));
        mix(digest, event.reason);
    }

    void on_value(const ValueEvent& event) override {
        ++values;
        if (event.status != "valid") {
            ++numeric_errors;
        }
        mix(digest, "V");
        mix(digest, event.source);
        mix_number(digest, event.doc_seq);
        mix_number(digest, event.occurrence);
        mix(digest, event.interface_id);
        mix(digest, event.field);
        mix(digest, event.value);
        mix(digest, event.status);
    }

    void on_pending(const PendingEvent& event) override {
        ++pending_snapshots;
        pending_fields += event.fields.size();
    }

    void on_diagnostic(const DiagnosticEvent& event) override {
        if (event.kind == "unmatched-close-tag" || event.kind == "unmatched-sensor-close") {
            ++unmatched_close_tags;
        } else {
            ++malformed_tags;
        }
    }
};

struct RunResult {
    std::uint64_t bytes{};
    std::uint64_t digest{0xcbf29ce484222325ULL};
    std::uint64_t documents{};
    std::uint64_t sensors{};
    std::uint64_t values{};
    std::uint64_t pending_snapshots{};
    std::uint64_t pending_fields{};
    std::uint64_t malformed_tags{};
    std::uint64_t unmatched_close_tags{};
    std::uint64_t numeric_errors{};
    DurationHistogram durations;
};

class SourceRunner {
public:
    SourceRunner(std::string source, std::string_view data, std::uint64_t chunk_seed,
                 std::uint32_t max_chunk_bytes)
        : source_(std::move(source)),
          data_(data),
          rng_(chunk_seed ^ fnv1a64(source_)),
          parser_(source_, sink_),
          max_chunk_bytes_(max_chunk_bytes) {}

    RunResult result() const {
        RunResult result;
        result.bytes = data_.size();
        result.digest = sink_.digest;
        result.documents = sink_.documents;
        result.sensors = sink_.sensors;
        result.values = sink_.values;
        result.pending_snapshots = sink_.pending_snapshots;
        result.pending_fields = sink_.pending_fields;
        result.malformed_tags = sink_.malformed_tags;
        result.unmatched_close_tags = sink_.unmatched_close_tags;
        result.numeric_errors = sink_.numeric_errors;
        result.durations = durations_;
        return result;
    }

    void feed_one_byte() {
        if (offset_ >= data_.size()) {
            return;
        }
        const auto start = Clock::now();
        parser_.feed_byte(data_[offset_]);
        const auto elapsed = Clock::now() - start;
        durations_.add(static_cast<std::uint64_t>(
            std::chrono::duration_cast<std::chrono::nanoseconds>(elapsed).count()));
        ++offset_;
        maybe_snapshot();
    }

    void feed_one_chunk() {
        if (offset_ >= data_.size()) {
            return;
        }
        const std::size_t remaining = data_.size() - offset_;
        const std::uint32_t requested =
            rng_.range(1, static_cast<std::uint32_t>(max_chunk_bytes_));
        const std::size_t length = std::min<std::size_t>(remaining, requested);
        const auto start = Clock::now();
        parser_.feed(data_.substr(offset_, length));
        const auto elapsed = Clock::now() - start;
        durations_.add(static_cast<std::uint64_t>(
            std::chrono::duration_cast<std::chrono::nanoseconds>(elapsed).count()));
        offset_ += length;
        maybe_snapshot();
    }

    void run_bytes() {
        while (offset_ < data_.size()) {
            feed_one_byte();
        }
        parser_.finish();
    }

    void run_chunks() {
        while (offset_ < data_.size()) {
            feed_one_chunk();
        }
        parser_.finish();
    }

    void finish() {
        parser_.finish();
    }

    bool done() const {
        return offset_ >= data_.size();
    }

    const std::string& source() const {
        return source_;
    }

private:
    void maybe_snapshot() {
        if (!snapshot_done_ && offset_ >= data_.size() / 2) {
            parser_.snapshot();
            snapshot_done_ = true;
        }
    }

    std::string source_;
    std::string_view data_;
    SplitMix64 rng_;
    SemanticSink sink_;
    StreamParser parser_;
    std::size_t offset_{};
    std::uint32_t max_chunk_bytes_;
    bool snapshot_done_{};
    DurationHistogram durations_;
};

struct Dataset {
    std::map<std::string, std::string> streams;
    std::uint64_t bytes{};
    std::uint64_t digest{0xcbf29ce484222325ULL};
    std::uint64_t documents{};
    std::uint64_t sensors{};
    std::uint64_t values{};
};

std::uint64_t count_data_lines(const std::filesystem::path& path) {
    if (!std::filesystem::exists(path)) {
        return 0;
    }
    std::ifstream input(path);
    std::string line;
    std::uint64_t count = 0;
    while (std::getline(input, line)) {
        if (!line.empty() && line.front() != '#') {
            ++count;
        }
    }
    return count;
}

Dataset load_dataset(const std::filesystem::path& directory) {
    Dataset dataset;
    if (!std::filesystem::exists(directory)) {
        throw std::runtime_error("benchmark fixture does not exist: " + directory.string());
    }
    for (const auto& entry : std::filesystem::directory_iterator(directory / "streams")) {
        if (!entry.is_regular_file() || entry.path().extension() != ".bin") {
            continue;
        }
        std::ifstream input(entry.path(), std::ios::binary);
        std::string data((std::istreambuf_iterator<char>(input)),
                         std::istreambuf_iterator<char>());
        dataset.bytes += data.size();
        dataset.digest = fnv1a64(data, dataset.digest);
        dataset.streams.emplace(entry.path().stem().string(), std::move(data));
    }
    dataset.documents = count_data_lines(directory / "truth_docs.tsv");
    dataset.sensors = count_data_lines(directory / "truth_gen.tsv");
    dataset.values = count_data_lines(directory / "truth_values.tsv");
    return dataset;
}

RunResult merge_results(const std::vector<RunResult>& results) {
    RunResult merged;
    std::uint64_t digest = 0xcbf29ce484222325ULL;
    for (const auto& result : results) {
        merged.bytes += result.bytes;
        merged.documents += result.documents;
        merged.sensors += result.sensors;
        merged.values += result.values;
        merged.pending_snapshots += result.pending_snapshots;
        merged.pending_fields += result.pending_fields;
        merged.malformed_tags += result.malformed_tags;
        merged.unmatched_close_tags += result.unmatched_close_tags;
        merged.numeric_errors += result.numeric_errors;
        merged.durations.merge(result.durations);
        digest = fnv1a64(std::to_string(result.digest), digest);
    }
    merged.digest = digest;
    return merged;
}

std::uint64_t elapsed_ns(Clock::time_point start, Clock::time_point end) {
    return static_cast<std::uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(end - start).count());
}

double throughput_mib(std::uint64_t bytes, std::uint64_t nanoseconds) {
    if (nanoseconds == 0) {
        return 0.0;
    }
    return (static_cast<double>(bytes) / (1024.0 * 1024.0)) /
           (static_cast<double>(nanoseconds) / 1e9);
}

RunResult run_sequential(const Dataset& dataset, bool byte_mode,
                         std::uint32_t max_chunk_bytes, std::uint64_t chunk_seed,
                         std::uint64_t& wall_ns) {
    std::vector<std::unique_ptr<SourceRunner>> runners;
    runners.reserve(dataset.streams.size());
    for (const auto& [source, data] : dataset.streams) {
        runners.push_back(
            std::make_unique<SourceRunner>(source, data, chunk_seed, max_chunk_bytes));
    }

    const auto start = Clock::now();
    bool any = true;
    while (any) {
        any = false;
        for (auto& runner : runners) {
            if (runner->done()) {
                continue;
            }
            any = true;
            if (byte_mode) {
                runner->feed_one_byte();
            } else {
                runner->feed_one_chunk();
            }
        }
    }
    for (auto& runner : runners) {
        runner->finish();
    }
    const auto end = Clock::now();
    wall_ns = elapsed_ns(start, end);

    std::vector<RunResult> results;
    results.reserve(runners.size());
    for (const auto& runner : runners) {
        results.push_back(runner->result());
    }
    return merge_results(results);
}

RunResult run_parallel(const Dataset& dataset, std::uint32_t max_chunk_bytes,
                       std::uint64_t chunk_seed, std::uint64_t& wall_ns) {
    std::vector<std::unique_ptr<SourceRunner>> runners;
    runners.reserve(dataset.streams.size());
    for (const auto& [source, data] : dataset.streams) {
        runners.push_back(
            std::make_unique<SourceRunner>(source, data, chunk_seed, max_chunk_bytes));
    }
    std::vector<RunResult> results(runners.size());
    std::vector<std::thread> threads;
    threads.reserve(runners.size());
    const auto start = Clock::now();
    for (std::size_t i = 0; i < runners.size(); ++i) {
        threads.emplace_back([&, i] {
            runners[i]->run_chunks();
            results[i] = runners[i]->result();
        });
    }
    for (auto& thread : threads) {
        thread.join();
    }
    const auto end = Clock::now();
    wall_ns = elapsed_ns(start, end);
    return merge_results(results);
}

}  // namespace

BenchmarkSummary run_benchmark(const BenchmarkOptions& options) {
    Dataset twelve = load_dataset(options.fixture_12);
    if (twelve.bytes < 24ULL * 1024ULL * 1024ULL) {
        throw std::runtime_error("benchmark fixture is smaller than 24 MiB");
    }

    BenchmarkSummary summary;
    summary.chunk_seed = options.chunk_seed;
    summary.max_chunk_bytes = options.max_chunk_bytes;
    summary.streams = twelve.streams.size();
    summary.input_bytes = twelve.bytes;
    summary.input_digest = twelve.digest;
    summary.documents = twelve.documents;
    summary.sensor_decisions = twelve.sensors;

    std::uint64_t baseline_wall = 0;
    const RunResult baseline =
        run_sequential(twelve, true, options.max_chunk_bytes, options.chunk_seed,
                       baseline_wall);
    const RunResult block =
        run_sequential(twelve, false, options.max_chunk_bytes, options.chunk_seed,
                       summary.block_elapsed_ns);
    summary.byte_elapsed_ns = baseline_wall;
    summary.byte_digest = baseline.digest;
    summary.block_digest = block.digest;
    summary.byte_p99_ns_upper = baseline.durations.p99_upper();
    summary.block_p99_ns_upper = block.durations.p99_upper();
    summary.byte_max_ns = baseline.durations.max_ns;
    summary.block_max_ns = block.durations.max_ns;
    summary.byte_throughput_mib_s = throughput_mib(twelve.bytes, baseline_wall);
    summary.block_throughput_mib_s = throughput_mib(twelve.bytes, summary.block_elapsed_ns);
    summary.throughput_ratio =
        baseline_wall == 0 ? 0.0
                           : static_cast<double>(baseline_wall) /
                                 static_cast<double>(summary.block_elapsed_ns);
    summary.p99_ratio = summary.byte_p99_ns_upper == 0
                            ? 1.0
                            : static_cast<double>(summary.block_p99_ns_upper) /
                                  static_cast<double>(summary.byte_p99_ns_upper);
    summary.max_ratio = summary.byte_max_ns == 0
                            ? 1.0
                            : static_cast<double>(summary.block_max_ns) /
                                  static_cast<double>(summary.byte_max_ns);

    summary.correctness_equal =
        baseline.digest == block.digest && baseline.documents == block.documents &&
        baseline.sensors == block.sensors && baseline.values == block.values &&
        baseline.numeric_errors == 0 && baseline.malformed_tags == 0 &&
        baseline.unmatched_close_tags == 0 && block.numeric_errors == 0 &&
        (twelve.documents == 0 || block.documents == twelve.documents) &&
        (twelve.sensors == 0 || block.sensors == twelve.sensors) &&
        (twelve.values == 0 || block.values == twelve.values);

    std::uint64_t sequential_wall = 0;
    const RunResult sequential_twelve =
        run_sequential(twelve, false, options.max_chunk_bytes, options.chunk_seed,
                       sequential_wall);
    summary.single_stream_throughput_mib_s = throughput_mib(twelve.bytes, sequential_wall);

    std::uint64_t parallel_twelve_wall = 0;
    const RunResult parallel_twelve =
        run_parallel(twelve, options.max_chunk_bytes, options.chunk_seed,
                     parallel_twelve_wall);
    summary.twelve_lane_throughput_mib_s = throughput_mib(twelve.bytes, parallel_twelve_wall);
    summary.throughput_ratio =
        summary.block_elapsed_ns == 0
            ? 0.0
            : static_cast<double>(baseline_wall) /
                  static_cast<double>(summary.block_elapsed_ns);
    const bool concurrency_digest_ok = parallel_twelve.digest == sequential_twelve.digest;
    summary.twelve_lane_consistency = concurrency_digest_ok ? 1.0 : 0.0;
    summary.correctness_equal = summary.correctness_equal && concurrency_digest_ok;

    summary.peak_rss_bytes = peak_rss_bytes();
    summary.peak_rss_per_input =
        twelve.bytes == 0
            ? 0.0
            : static_cast<double>(summary.peak_rss_bytes) /
                  static_cast<double>(twelve.bytes);
    std::map<std::string, std::string>().swap(twelve.streams);

    Dataset four = load_dataset(options.fixture_4);
    std::uint64_t four_sequential_wall = 0;
    const RunResult four_sequential =
        run_sequential(four, false, options.max_chunk_bytes, options.chunk_seed,
                       four_sequential_wall);
    std::uint64_t four_wall = 0;
    const RunResult four_result =
        run_parallel(four, options.max_chunk_bytes, options.chunk_seed, four_wall);
    summary.four_lane_throughput_mib_s = throughput_mib(four.bytes, four_wall);
    summary.four_to_twelve_throughput_drop_pct =
        summary.four_lane_throughput_mib_s == 0.0
            ? 0.0
            : (summary.four_lane_throughput_mib_s -
               summary.twelve_lane_throughput_mib_s) /
                  summary.four_lane_throughput_mib_s * 100.0;
    summary.concurrency_throughput_drop_pct =
        summary.single_stream_throughput_mib_s == 0.0
            ? 0.0
            : (summary.single_stream_throughput_mib_s -
               summary.twelve_lane_throughput_mib_s) /
                  summary.single_stream_throughput_mib_s * 100.0;

    std::uint64_t parallel_twelve_count = parallel_twelve.documents;
    summary.correctness_equal =
        summary.correctness_equal && parallel_twelve_count == block.documents &&
        four_result.documents == four.documents && four_result.sensors == four.sensors;
    const bool four_consistent =
        four_result.digest == four_sequential.digest &&
        four_result.documents == four_sequential.documents &&
        four_result.sensors == four_sequential.sensors;
    summary.four_lane_consistency = four_consistent ? 1.0 : 0.0;
    summary.correctness_equal = summary.correctness_equal && four_consistent;
    (void)four_sequential_wall;

    const std::uint64_t small_peak = summary.peak_rss_bytes;
    std::map<std::string, std::string>().swap(four.streams);
    Dataset scale = load_dataset(options.fixture_scale);
    summary.scaled_input_bytes = scale.bytes;
    summary.scaled_documents = scale.documents;
    std::uint64_t scale_wall = 0;
    const RunResult scale_result =
        run_parallel(scale, options.max_chunk_bytes, options.chunk_seed, scale_wall);
    const std::uint64_t scale_peak = peak_rss_bytes();
    summary.scale_rss_ratio =
        small_peak == 0 ? 0.0 : static_cast<double>(scale_peak) / static_cast<double>(small_peak);
    summary.scale_elapsed_ratio =
        parallel_twelve_wall == 0
            ? 0.0
            : static_cast<double>(scale_wall) / static_cast<double>(parallel_twelve_wall);
    const double small_doc_elapsed =
        static_cast<double>(parallel_twelve_wall) /
        static_cast<double>(std::max<std::uint64_t>(1, parallel_twelve.documents));
    const double scale_doc_elapsed =
        static_cast<double>(scale_wall) /
        static_cast<double>(std::max<std::uint64_t>(1, scale_result.documents));
    summary.scale_per_doc_elapsed_ratio =
        small_doc_elapsed == 0.0 ? 0.0 : scale_doc_elapsed / small_doc_elapsed;

    summary.performance_ok =
        summary.throughput_ratio >= 3.0 && summary.p99_ratio <= 4.0 &&
        summary.max_ratio <= 8.0 && summary.peak_rss_per_input <= 6.0 &&
        summary.scale_rss_ratio <= 4.5 && summary.scale_elapsed_ratio <= 4.5 &&
        summary.scale_per_doc_elapsed_ratio <= 4.5 &&
        summary.four_to_twelve_throughput_drop_pct <= 40.0 &&
        summary.concurrency_throughput_drop_pct <= 40.0;
    summary.ok = summary.correctness_equal && summary.performance_ok;

    if (!options.output_json.empty()) {
        std::filesystem::create_directories(options.output_json.parent_path());
        std::ofstream output(options.output_json);
        write_benchmark_json(summary, output);
    }
    return summary;
}

void write_benchmark_json(const BenchmarkSummary& summary, std::ostream& out) {
    out << std::fixed << std::setprecision(3);
    out << "{\n";
    out << "  \"schema\": \"gsb-bench-v1\",\n";
    out << "  \"chunk_seed\": \"" << summary.chunk_seed << "\",\n";
    out << "  \"chunk_shape\": \"ultra-1-" << summary.max_chunk_bytes << "-bytes\",\n";
    out << "  \"streams\": " << summary.streams << ",\n";
    out << "  \"input_bytes\": " << summary.input_bytes << ",\n";
    out << "  \"input_digest_fnv1a64\": \"" << std::hex << summary.input_digest << std::dec
        << "\",\n";
    out << "  \"byte_digest\": \"" << std::hex << summary.byte_digest << std::dec << "\",\n";
    out << "  \"block_digest\": \"" << std::hex << summary.block_digest << std::dec << "\",\n";
    out << "  \"documents\": " << summary.documents << ",\n";
    out << "  \"sensor_decisions\": " << summary.sensor_decisions << ",\n";
    out << "  \"byte_elapsed_ns\": " << summary.byte_elapsed_ns << ",\n";
    out << "  \"block_elapsed_ns\": " << summary.block_elapsed_ns << ",\n";
    out << "  \"byte_p99_ns_upper\": " << summary.byte_p99_ns_upper << ",\n";
    out << "  \"block_p99_ns_upper\": " << summary.block_p99_ns_upper << ",\n";
    out << "  \"byte_max_ns\": " << summary.byte_max_ns << ",\n";
    out << "  \"block_max_ns\": " << summary.block_max_ns << ",\n";
    out << "  \"byte_throughput_mib_s\": " << summary.byte_throughput_mib_s << ",\n";
    out << "  \"block_throughput_mib_s\": " << summary.block_throughput_mib_s << ",\n";
    out << "  \"throughput_ratio\": " << summary.throughput_ratio << ",\n";
    out << "  \"p99_ratio\": " << summary.p99_ratio << ",\n";
    out << "  \"max_ratio\": " << summary.max_ratio << ",\n";
    out << "  \"peak_rss_bytes\": " << summary.peak_rss_bytes << ",\n";
    out << "  \"peak_rss_per_input\": " << summary.peak_rss_per_input << ",\n";
    out << "  \"single_stream_throughput_mib_s\": "
        << summary.single_stream_throughput_mib_s << ",\n";
    out << "  \"four_lane_throughput_mib_s\": " << summary.four_lane_throughput_mib_s
        << ",\n";
    out << "  \"twelve_lane_throughput_mib_s\": " << summary.twelve_lane_throughput_mib_s
        << ",\n";
    out << "  \"concurrency_throughput_drop_pct\": "
        << summary.concurrency_throughput_drop_pct << ",\n";
    out << "  \"four_to_twelve_throughput_drop_pct\": "
        << summary.four_to_twelve_throughput_drop_pct << ",\n";
    out << "  \"four_lane_consistency\": " << summary.four_lane_consistency << ",\n";
    out << "  \"twelve_lane_consistency\": " << summary.twelve_lane_consistency << ",\n";
    out << "  \"scale_rss_ratio\": " << summary.scale_rss_ratio << ",\n";
    out << "  \"scale_elapsed_ratio\": " << summary.scale_elapsed_ratio << ",\n";
    out << "  \"scale_per_doc_elapsed_ratio\": " << summary.scale_per_doc_elapsed_ratio
        << ",\n";
    out << "  \"scaled_input_bytes\": " << summary.scaled_input_bytes << ",\n";
    out << "  \"scaled_documents\": " << summary.scaled_documents << ",\n";
    out << "  \"correctness_equal\": " << (summary.correctness_equal ? "true" : "false")
        << ",\n";
    out << "  \"performance_ok\": " << (summary.performance_ok ? "true" : "false") << ",\n";
    out << "  \"ok\": " << (summary.ok ? "true" : "false") << "\n";
    out << "}\n";
}

}  // namespace gsb
