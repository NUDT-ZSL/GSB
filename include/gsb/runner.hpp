#pragma once

#include "gsb/gsb.hpp"

#include <cstdint>
#include <filesystem>
#include <ostream>
#include <string>
#include <vector>

namespace gsb {

struct ReplayOptions {
    std::filesystem::path streams_dir;
    std::filesystem::path chunks_file;
    std::filesystem::path output_dir;
    std::filesystem::path truth_docs;
    std::filesystem::path truth_gen;
    std::filesystem::path reference_values;
    std::string label;
    std::size_t max_evidence{65536};
};

struct ChunkEvent {
    char kind{};
    std::uint64_t seq{};
    std::string source;
    std::uint64_t offset{};
    std::uint64_t length{};
};

std::vector<ChunkEvent> load_chunks(const std::filesystem::path& path);

struct ReplaySummary {
    std::string label;
    std::size_t streams{};
    std::uint64_t input_bytes{};
    std::uint64_t input_digest{};
    std::uint64_t chunks_digest{};
    std::uint64_t chunk_events{};
    std::uint64_t snapshot_events{};
    std::uint64_t elapsed_ns{};
    double throughput_mib_s{};
    std::uint64_t p99_chunk_ns_upper{};
    std::uint64_t max_chunk_ns{};
    std::uint64_t peak_rss_bytes{};
    std::uint64_t completed_docs{};
    std::uint64_t expected_docs{};
    std::uint64_t expected_sensor_decisions{};
    double boundary_consistency{};
    double generation_consistency{};
    std::uint64_t boundary_mismatches{};
    std::uint64_t sensor_count_mismatches{};
    std::uint64_t generation_mismatches{};
    std::uint64_t false_continuations{};
    std::uint64_t false_resets{};
    std::uint64_t extra_sensors{};
    std::uint64_t max_source_generation_errors{};
    std::uint64_t max_interface_generation_errors{};
    std::uint64_t pending_snapshots{};
    std::uint64_t pending_fields{};
    std::uint64_t pending_invariant_failures{};
    std::uint64_t final_pending_docs{};
    std::uint64_t evidence_stored{};
    std::uint64_t evidence_dropped{};
    std::uint64_t malformed_tags{};
    std::uint64_t unmatched_close_tags{};
    std::uint64_t numeric_errors{};
    std::uint64_t numeric_fields_completed{};
    bool ok{};
};

std::string json_escape(std::string_view text);
void write_summary_json(const ReplaySummary& summary, std::ostream& out);

ReplaySummary replay_run(const ReplayOptions& options);
void reproduce_fixture(const std::filesystem::path& fixture_dir,
                       const std::filesystem::path& output_dir,
                       std::size_t max_evidence,
                       bool keep_existing_inputs);

struct FixtureOptions {
    std::filesystem::path output_dir;
    std::uint64_t seed{20261207};
    std::size_t streams{4};
    std::size_t docs_per_stream{40};
};

struct FixtureSummary {
    std::size_t streams{};
    std::uint64_t documents{};
    std::uint64_t bytes{};
    std::uint64_t sensor_decisions{};
    std::uint64_t values{};
};

FixtureSummary generate_fixture(const FixtureOptions& options);
void build_chunk_plans(const std::filesystem::path& fixture_dir, std::uint64_t seed);

struct BenchmarkOptions {
    std::filesystem::path fixture_12;
    std::filesystem::path fixture_4;
    std::filesystem::path fixture_scale;
    std::filesystem::path output_json;
    std::uint64_t chunk_seed{1111};
    std::uint32_t max_chunk_bytes{24};
};

struct BenchmarkSummary {
    std::uint64_t chunk_seed{};
    std::uint32_t max_chunk_bytes{};
    std::size_t streams{};
    std::uint64_t input_bytes{};
    std::uint64_t input_digest{};
    std::uint64_t byte_digest{};
    std::uint64_t block_digest{};
    std::uint64_t documents{};
    std::uint64_t sensor_decisions{};
    std::uint64_t chunk_events{};
    std::uint64_t byte_elapsed_ns{};
    std::uint64_t block_elapsed_ns{};
    std::uint64_t byte_p99_ns_upper{};
    std::uint64_t block_p99_ns_upper{};
    std::uint64_t byte_max_ns{};
    std::uint64_t block_max_ns{};
    double byte_throughput_mib_s{};
    double block_throughput_mib_s{};
    double throughput_ratio{};
    double p99_ratio{};
    double max_ratio{};
    double peak_rss_per_input{};
    std::uint64_t peak_rss_bytes{};
    double single_stream_throughput_mib_s{};
    double four_lane_throughput_mib_s{};
    double twelve_lane_throughput_mib_s{};
    double concurrency_throughput_drop_pct{};
    double four_to_twelve_throughput_drop_pct{};
    double four_lane_consistency{};
    double twelve_lane_consistency{};
    double scale_rss_ratio{};
    double scale_elapsed_ratio{};
    double scale_per_doc_elapsed_ratio{};
    std::uint64_t scaled_input_bytes{};
    std::uint64_t scaled_documents{};
    bool correctness_equal{};
    bool performance_ok{};
    bool ok{};
};

BenchmarkSummary run_benchmark(const BenchmarkOptions& options);
void write_benchmark_json(const BenchmarkSummary& summary, std::ostream& out);

}  // namespace gsb
