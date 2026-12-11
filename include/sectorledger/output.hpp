#pragma once

#include "sectorledger/core.hpp"

#include <cstddef>
#include <string>
#include <vector>

namespace sectorledger {

std::string detailJsonLine(const Point& point,
                            const Decision& decision,
                            const Definition& definition,
                            const RunLabels& labels);

std::string summaryJson(const Definition& definition,
                         const BatchStats& stats,
                         const RunLabels& labels);

void writeSummaryFile(const std::string& path,
                      const Definition& definition,
                      const BatchStats& stats,
                      const RunLabels& labels);

struct ReferenceComparison {
  uint64_t reference_count = 0;
  uint64_t compared_count = 0;
  uint64_t detail_without_reference = 0;
  uint64_t reference_without_detail = 0;
  uint64_t sector_mismatch_count = 0;
  uint64_t verdict_mismatch_count = 0;
  std::vector<std::string> mismatch_point_ids;

  uint64_t differenceCount() const {
    return sector_mismatch_count + verdict_mismatch_count +
           detail_without_reference + reference_without_detail;
  }
};

std::string referenceComparisonJson(const ReferenceComparison& comparison);
void writeReferenceComparisonFile(const std::string& path,
                                  const ReferenceComparison& comparison);

struct ReplayBatchInfo {
  std::string batch_label;
  std::string split_label;
  std::string submission_order;
  uint64_t points = 0;
  uint64_t boundary_hits = 0;
  uint64_t overlap_hits = 0;
};

std::string replaySummaryJson(const RunLabels& labels,
                              uint32_t batch_count,
                              const BatchStats& total,
                              const std::vector<ReplayBatchInfo>& batches,
                              const std::string& merged_details_path);

void writeReplaySummaryFile(const std::string& path,
                            const RunLabels& labels,
                            uint32_t batch_count,
                            const BatchStats& total,
                            const std::vector<ReplayBatchInfo>& batches,
                            const std::string& merged_details_path);

struct BenchmarkReport {
  std::string profile = "standard";
  std::string selected_combo;
  bool passes_selected_combo = false;
  int batches = 0;
  int warmup_batches = 0;
  int threads = 1;
  uint64_t points_per_batch = 0;
  uint64_t total_points = 0;
  std::vector<double> latency_ms;
  double p95_latency_ms = 0.0;
  double p95_linear_latency_ms = 0.0;
  double p50_latency_ms = 0.0;
  double mean_latency_ms = 0.0;
  double min_latency_ms = 0.0;
  double max_latency_ms = 0.0;
  double kernel_seconds_sum = 0.0;
  double wall_seconds_including_batch_fill = 0.0;
  double throughput_points_per_second = 0.0;
  double end_to_end_throughput_points_per_second = 0.0;
  double required_throughput_points_per_second = 20000000.0;
  double required_p95_latency_ms = 60.0;
  uint64_t peak_rss_kib = 0;
  const Definition* definition = nullptr;
};

std::string benchmarkJson(const BenchmarkReport& report);
void writeBenchmarkFile(const std::string& path, const BenchmarkReport& report);

struct MemoryStreamReport {
  std::string input_path;
  uint64_t declared_count = 0;
  uint64_t processed_points = 0;
  size_t chunk_size = 0;
  unsigned threads = 1;
  uint64_t boundary_hit_points = 0;
  uint64_t overlap_hit_points = 0;
  uint64_t sector_count_sum = 0;
  double elapsed_seconds = 0.0;
  uint64_t peak_rss_kib = 0;
  const Definition* definition = nullptr;
};

std::string memoryStreamJson(const MemoryStreamReport& report);
void writeMemoryStreamFile(const std::string& path, const MemoryStreamReport& report);

}  // namespace sectorledger
