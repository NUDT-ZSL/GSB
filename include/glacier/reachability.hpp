#pragma once

#include <cstddef>
#include <cstdint>
#include <filesystem>
#include <iosfwd>
#include <memory>
#include <string>
#include <string_view>
#include <vector>

namespace glacier {

enum class Verdict : std::uint8_t {
  kReachable = 0,
  kUnreachable = 1,
  kInvalid = 2,
};

enum class Reason : std::uint8_t {
  kNone = 0,
  kSameUsableSegment,
  kActivePath,
  kUnknownSource,
  kUnknownTarget,
  kMalformedQuery,
  kSourceOnCycle,
  kTargetOnCycle,
  kSourceBlocked,
  kTargetBlocked,
  kNoActivePath,
  kFirstReachableInterruption,
};

struct SegmentEvidence {
  std::string_view id;
  std::uint32_t line = 0;
  bool declared = false;
  bool blocked = false;
  bool missing = false;
  bool histogram_zero_weight = false;
  bool cyclic = false;
  bool has_valid_sample_mask = false;
};

struct QueryAnswer {
  Verdict verdict = Verdict::kInvalid;
  Reason reason = Reason::kMalformedQuery;
  std::uint32_t source = UINT32_MAX;
  std::uint32_t target = UINT32_MAX;
  std::uint32_t first_break = UINT32_MAX;
  std::uint32_t cycle_component = UINT32_MAX;
};

struct QueryRecord {
  std::uint32_t line = 0;
  std::string source_id;
  std::string target_id;
  QueryAnswer answer;
  std::uint32_t source_segment_line = 0;
  std::uint32_t target_segment_line = 0;
  std::string first_break_id;
  std::uint32_t first_break_segment_line = 0;
};

struct BatchCounters {
  std::uint64_t queries = 0;
  std::uint64_t reachable = 0;
  std::uint64_t unreachable = 0;
  std::uint64_t invalid = 0;
  std::uint64_t duplicate_queries = 0;
};

struct PairRecord {
  std::string source_id;
  std::string target_id;
  Verdict verdict = Verdict::kUnreachable;
  Reason reason = Reason::kNone;
  std::uint32_t source_line = 0;
  std::uint32_t target_line = 0;
  std::uint32_t query_line = 0;
  std::string first_break_id;
  std::uint32_t first_break_line = 0;
  std::uint32_t cycle_component = UINT32_MAX;
};

struct BatchResult {
  std::string label;
  std::string source_path;
  BatchCounters counters;
  std::vector<QueryRecord> records;
  std::vector<PairRecord> settlement;
  std::vector<PairRecord> resample;
  std::vector<PairRecord> invalid;
  std::uint32_t query_header_line = 0;
  std::vector<std::pair<std::uint32_t, std::string>> parse_errors;
};

struct CycleRecord {
  std::uint32_t component = 0;
  std::string registry_id;
  std::vector<std::string> sequence;
  std::vector<std::string> component_segments;
  std::vector<std::uint32_t> segment_lines;
  bool registered = false;
  bool edges_valid = true;
  bool set_matches_detected_component = true;
};

struct SegmentStats {
  std::uint64_t data_lines = 0;
  std::uint64_t declared_segments = 0;
  std::uint64_t duplicate_declarations = 0;
  std::uint64_t dangling_references = 0;
  std::uint64_t zero_weight_segments = 0;
  std::uint64_t missing_segments = 0;
  std::uint64_t blocked_segments = 0;
  std::uint64_t edge_declarations = 0;
  std::uint64_t unique_edges = 0;
  std::uint64_t graph_nodes = 0;
  std::uint64_t active_nodes = 0;
  std::uint64_t cycle_components = 0;
  std::uint64_t cyclic_segments = 0;
  std::uint64_t self_loops = 0;
};

struct DisplacementStats {
  std::uint64_t data_lines = 0;
  std::uint64_t valid_samples = 0;
  std::uint64_t invalid_samples = 0;
  std::uint64_t unknown_segments = 0;
  std::uint64_t segments_with_valid_mask = 0;
};

struct BuildOptions {
  bool parse_displacements = true;
  bool build_chain_labels = true;
  std::uint64_t label_budget_bytes = 64ULL * 1024 * 1024;
  std::uint64_t query_cache_bytes = 32ULL * 1024 * 1024;
};

struct BuildStats {
  SegmentStats segments;
  DisplacementStats displacement;
  std::uint64_t chain_count = 0;
  std::uint64_t label_entries = 0;
  std::uint64_t label_bytes = 0;
  bool chain_labels_ready = false;
  bool labels_fell_back = false;
  double build_milliseconds = 0.0;
  double peak_rss_mib = 0.0;
};

struct BenchOptions {
  std::uint32_t warmup_passes = 1;
  std::uint32_t measured_passes = 3;
  bool verify_truth = true;
};

struct TruthRecord {
  std::string batch_path;
  std::uint32_t line = 0;
  Verdict expected = Verdict::kInvalid;
  std::string expected_code;
};

struct CompactTruthRecord {
  std::uint32_t line = 0;
  Verdict expected = Verdict::kInvalid;
  bool blocked_or_cycle = false;
};

struct TruthBatch {
  std::string path;
  std::vector<CompactTruthRecord> rows;
};

struct TruthTable {
  std::vector<TruthBatch> batches;
  std::uint64_t records = 0;
};

struct BatchMeasurement {
  std::string label;
  std::uint64_t queries = 0;
  std::uint64_t reachable = 0;
  std::uint64_t unreachable = 0;
  std::uint64_t invalid = 0;
  double milliseconds = 0.0;
};

struct BenchReport {
  std::uint64_t total_queries = 0;
  std::uint64_t measured_queries = 0;
  std::uint64_t truth_records = 0;
  std::uint64_t mismatches = 0;
  std::uint64_t blocked_transit_false_reachable = 0;
  std::uint64_t reachable_false_unreachable = 0;
  double throughput_queries_per_second = 0.0;
  double p95_batch_milliseconds = 0.0;
  double max_batch_milliseconds = 0.0;
  double peak_rss_mib = 0.0;
  std::uint64_t settlement_items = 0;
  std::uint64_t resample_items = 0;
  std::uint64_t invalid_items = 0;
  std::vector<BatchMeasurement> batches;
};

class Kernel {
 public:
  Kernel();
  ~Kernel();
  Kernel(Kernel&&) noexcept;
  Kernel& operator=(Kernel&&) noexcept;
  Kernel(const Kernel&) = delete;
  Kernel& operator=(const Kernel&) = delete;

  static std::unique_ptr<Kernel> LoadFromFiles(
      const std::filesystem::path& segment_path,
      const std::filesystem::path& displacement_path,
      const std::filesystem::path& cycle_registry_path,
      const BuildOptions& options,
      std::string* error);

  QueryAnswer Query(std::string_view source, std::string_view target) const;
  QueryAnswer QueryIds(std::uint32_t source, std::uint32_t target) const;

  BatchResult ProcessBatch(const std::filesystem::path& path,
                           std::string_view label) const;
  BatchResult ProcessBatchLines(std::string_view text,
                                std::string_view label,
                                std::string_view source_path = {}) const;
  BatchResult ProcessParsedBatch(
      const std::vector<std::pair<std::string, std::string>>& pairs,
      std::string_view label, std::string_view source_path = {}) const;

  const BuildStats& stats() const;
  const std::vector<CycleRecord>& cycles() const;
  SegmentEvidence Evidence(std::string_view id) const;
  SegmentEvidence EvidenceById(std::uint32_t id) const;
  std::string IdOf(std::uint32_t id) const;

  bool HasSegment(std::string_view id) const;
  std::uint32_t ActiveNodeCount() const;
  std::uint32_t GraphNodeCount() const;

  BenchReport RunBenchmark(
      const std::vector<std::filesystem::path>& batch_paths,
      const TruthTable& truth,
      const BenchOptions& options) const;

 private:
  struct Impl;
  std::unique_ptr<Impl> impl_;
};

const char* VerdictName(Verdict verdict);
const char* ReasonName(Reason reason);
std::string JsonEscape(std::string_view text);
double CurrentPeakRssMiB();

void WriteBatchSummaryJson(const BatchResult& result, std::ostream& out);
void WriteBatchLedgerTsv(const BatchResult& result, std::ostream& out);
void WritePairsTsv(const std::vector<PairRecord>& pairs, std::ostream& out);
void WriteCyclesJson(const Kernel& kernel, std::ostream& out);
void WriteBuildStatsJson(const Kernel& kernel, std::ostream& out);
void WriteBenchReportJson(const BenchReport& report, std::ostream& out);

std::vector<std::filesystem::path> ExpandBatchPaths(
    const std::vector<std::filesystem::path>& inputs, std::string* error);
std::vector<TruthRecord> ReadTruthFile(const std::filesystem::path& path,
                                       std::string* error);
TruthTable ReadTruthTable(const std::filesystem::path& path,
                          std::string* error);

}  // namespace glacier
