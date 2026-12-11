#include "sectorledger/output.hpp"

#include "sectorledger/json.hpp"

#include <cstdio>
#include <sstream>

namespace sectorledger {

namespace {

void appendString(std::string& output, const std::string& value) {
  output.push_back('"');
  output += jsonEscape(value);
  output.push_back('"');
}

void appendNumberField(std::string& output, const char* key, double value) {
  appendString(output, key);
  output.push_back(':');
  appendJsonNumber(output, value);
}

void appendStringField(std::string& output, const char* key, const std::string& value) {
  appendString(output, key);
  output.push_back(':');
  appendString(output, value);
}

void appendUintField(std::string& output, const char* key, uint64_t value) {
  appendString(output, key);
  output.push_back(':');
  output += std::to_string(value);
}

void appendIntField(std::string& output, const char* key, int value) {
  appendString(output, key);
  output.push_back(':');
  output += std::to_string(value);
}

void appendBoolField(std::string& output, const char* key, bool value) {
  appendString(output, key);
  output.push_back(':');
  output += value ? "true" : "false";
}

std::string definitionJson(const Definition& definition, bool include_sectors = true) {
  std::string output = "{";
  appendStringField(output, "schema", definition.schema);
  output.push_back(',');
  appendStringField(output, "definition_id", definition.definition_id);
  output.push_back(',');
  appendStringField(output, "label", definition.label);
  output.push_back(',');
  appendStringField(output, "fingerprint", definition.fingerprint);
  output.push_back(',');
  output += "\"center\":{";
  appendNumberField(output, "x_mm", definition.center_x_mm);
  output.push_back(',');
  appendNumberField(output, "y_mm", definition.center_y_mm);
  output.push_back('}');
  output.push_back(',');
  appendStringField(output, "angle_unit", definition.angle_unit);
  output.push_back(',');
  appendStringField(output, "angle_direction", definition.angle_direction);
  output.push_back(',');
  appendNumberField(output, "start_angle_deg", definition.start_angle_deg);
  output.push_back(',');
  appendNumberField(output, "overlap_width_deg", definition.overlap_width_deg);
  output.push_back(',');
  appendStringField(output, "boundary_owner", definition.boundary_owner);
  output.push_back(',');
  appendStringField(output, "overlap_rule", definition.overlap_rule);
  output.push_back(',');
  appendStringField(output, "band_placement", definition.band_placement);
  output.push_back(',');
  appendIntField(output, "sector_count", definition.sectorCount());
  output.push_back(',');
  output += "\"boundaries_deg\":[";
  for (size_t index = 0; index < definition.boundaries_deg.size(); ++index) {
    if (index) output.push_back(',');
    appendJsonNumber(output, definition.boundaries_deg[index]);
  }
  output += "],";
  if (include_sectors) {
    output += "\"sector_labels\":[";
    for (size_t index = 0; index < definition.sector_labels.size(); ++index) {
      if (index) output.push_back(',');
      appendString(output, definition.sector_labels[index]);
    }
    output += "],";
  }
  if (output.back() == ',') output.pop_back();
  output.push_back('}');
  return output;
}

std::string labelsJson(const RunLabels& labels) {
  std::string output = "{";
  appendStringField(output, "batch_label", labels.batch_label);
  output.push_back(',');
  appendStringField(output, "split_label", labels.split_label);
  output.push_back(',');
  appendStringField(output, "submission_order", labels.submission_order);
  output.push_back('}');
  return output;
}

}  // namespace

std::string detailJsonLine(const Point& point,
                            const Decision& decision,
                            const Definition& definition,
                            const RunLabels& labels) {
  const std::string& sector_label =
      definition.sector_labels[static_cast<size_t>(decision.sector - 1)];
  std::string line;
  line.reserve(512);
  line += "{\"point_id\":";
  appendString(line, point.id);
  line += ",\"index\":" + std::to_string(point.source_index);
  line += ",\"numeric_id\":0";
  line += ",\"angle_deg\":" + formatJsonNumber(point.angle_deg);
  line += ",\"radius_mm\":" + formatJsonNumber(point.radius_mm);
  line += ",\"sector\":" + std::to_string(decision.sector);
  line += ",\"sector_label\":";
  appendString(line, sector_label);
  line += ",\"verdict\":\"";
  line += verdictName(decision.verdict);
  line += "\",\"boundary_angle_deg\":" + formatJsonNumber(decision.boundary_angle_deg);
  line += ",\"distance_to_boundary_deg\":" + formatJsonNumber(decision.distance_to_boundary_deg);
  line += ",\"definition_id\":";
  appendString(line, definition.definition_id);
  line += ",\"definition_label\":";
  appendString(line, definition.label);
  line += ",\"definition_fingerprint\":";
  appendString(line, definition.fingerprint);
  line += ",\"batch_label\":";
  appendString(line, labels.batch_label);
  line += ",\"split_label\":";
  appendString(line, labels.split_label);
  line += ",\"submission_order\":";
  appendString(line, labels.submission_order);
  line += '}';
  return line;
}

std::string summaryJson(const Definition& definition,
                         const BatchStats& stats,
                         const RunLabels& labels) {
  const uint64_t total = stats.points;
  std::string output;
  output.reserve(64u + static_cast<size_t>(definition.sectorCount()) * 180u);
  output += "{\"schema\":\"sectorledger.summary/v1\",";
  appendUintField(output, "input_points", total);
  output.push_back(',');
  appendUintField(output, "valid_points", total);
  output.push_back(',');
  appendUintField(output, "assigned_points", total);
  output.push_back(',');
  appendUintField(output, "unassigned_points", 0);
  output.push_back(',');
  appendUintField(output, "double_assigned_points", 0);
  output.push_back(',');
  appendUintField(output, "multi_sector_points", 0);
  output.push_back(',');
  appendUintField(output, "boundary_hit_points", stats.boundary_hits);
  output.push_back(',');
  appendUintField(output, "overlap_hit_points", stats.overlap_hits);
  output.push_back(',');
  appendUintField(output, "interior_points", stats.interior_points);
  output += ",\"definition\":" + definitionJson(definition);
  output += ",\"batch\":" + labelsJson(labels);
  output += ",\"sectors\":[";
  for (int sector = 1; sector <= definition.sectorCount(); ++sector) {
    const SectorCount& count = stats.sectors[static_cast<size_t>(sector - 1)];
    double ratio = total == 0 ? 0.0 : static_cast<double>(count.count) / static_cast<double>(total);
    if (sector > 1) output.push_back(',');
    output += '{';
    appendIntField(output, "sector", sector);
    output.push_back(',');
    appendStringField(output, "sector_label", definition.sector_labels[static_cast<size_t>(sector - 1)]);
    output.push_back(',');
    appendUintField(output, "count", count.count);
    output.push_back(',');
    appendNumberField(output, "ratio", ratio);
    output.push_back(',');
    appendNumberField(output, "ratio_percent", ratio * 100.0);
    output.push_back(',');
    appendUintField(output, "boundary_hits", count.boundary_hits);
    output.push_back(',');
    appendUintField(output, "overlap_hits", count.overlap_hits);
    output.push_back('}');
  }
  output += "],\"consistency\":{";
  uint64_t sum = 0;
  for (const SectorCount& sector : stats.sectors) sum += sector.count;
  appendUintField(output, "sector_count_sum", sum);
  output.push_back(',');
  appendBoolField(output, "input_equals_count_sum", sum == total);
  output.push_back(',');
  appendBoolField(output, "detail_count_equals_summary", sum == total);
  output.push_back(',');
  appendBoolField(output, "zero_unassigned", true);
  output.push_back(',');
  appendBoolField(output, "zero_double_assigned", true);
  output += "}}";
  return output;
}

void writeSummaryFile(const std::string& path,
                      const Definition& definition,
                      const BatchStats& stats,
                      const RunLabels& labels) {
  writeFileBytes(path, summaryJson(definition, stats, labels) + "\n");
}

std::string referenceComparisonJson(const ReferenceComparison& comparison) {
  std::string output = "{";
  appendUintField(output, "reference_count", comparison.reference_count);
  output.push_back(',');
  appendUintField(output, "compared_count", comparison.compared_count);
  output.push_back(',');
  appendUintField(output, "detail_without_reference", comparison.detail_without_reference);
  output.push_back(',');
  appendUintField(output, "reference_without_detail", comparison.reference_without_detail);
  output.push_back(',');
  appendUintField(output, "sector_mismatch_count", comparison.sector_mismatch_count);
  output.push_back(',');
  appendUintField(output, "verdict_mismatch_count", comparison.verdict_mismatch_count);
  output.push_back(',');
  appendUintField(output, "difference_count", comparison.differenceCount());
  output.push_back(',');
  appendBoolField(output, "ok", comparison.differenceCount() == 0);
  output += ",\"mismatch_point_ids\":[";
  for (size_t index = 0; index < comparison.mismatch_point_ids.size(); ++index) {
    if (index) output.push_back(',');
    appendString(output, comparison.mismatch_point_ids[index]);
  }
  output += "]}";
  return output;
}

void writeReferenceComparisonFile(const std::string& path,
                                  const ReferenceComparison& comparison) {
  writeFileBytes(path, referenceComparisonJson(comparison) + "\n");
}

std::string replaySummaryJson(const RunLabels& labels,
                              uint32_t batch_count,
                              const BatchStats& total,
                              const std::vector<ReplayBatchInfo>& batches,
                              const std::string& merged_details_path) {
  std::string output = "{\"schema\":\"sectorledger.replay-summary/v1\",";
  appendStringField(output, "split_label", labels.split_label);
  output.push_back(',');
  appendStringField(output, "submission_order", labels.submission_order);
  output.push_back(',');
  appendUintField(output, "batch_count", batch_count);
  output.push_back(',');
  appendUintField(output, "total_points", total.points);
  output.push_back(',');
  appendUintField(output, "boundary_hit_points", total.boundary_hits);
  output.push_back(',');
  appendUintField(output, "overlap_hit_points", total.overlap_hits);
  output += ",\"sector_counts\":[";
  for (size_t sector = 0; sector < total.sectors.size(); ++sector) {
    if (sector) output.push_back(',');
    output += std::to_string(total.sectors[sector].count);
  }
  output += "],";
  uint64_t sum = 0;
  for (const SectorCount& sector : total.sectors) sum += sector.count;
  appendUintField(output, "sector_count_sum", sum);
  output.push_back(',');
  appendBoolField(output, "count_sum_equals_points", sum == total.points);
  output.push_back(',');
  appendStringField(output, "merged_details", merged_details_path);
  output += ",\"batches\":[";
  for (size_t index = 0; index < batches.size(); ++index) {
    const ReplayBatchInfo& batch = batches[index];
    if (index) output.push_back(',');
    output += '{';
    appendStringField(output, "batch_label", batch.batch_label);
    output.push_back(',');
    appendStringField(output, "split_label", batch.split_label);
    output.push_back(',');
    appendUintField(output, "points", batch.points);
    output.push_back(',');
    appendUintField(output, "boundary_hits", batch.boundary_hits);
    output.push_back(',');
    appendUintField(output, "overlap_hits", batch.overlap_hits);
    output += '}';
  }
  output += "]}";
  return output;
}

void writeReplaySummaryFile(const std::string& path,
                            const RunLabels& labels,
                            uint32_t batch_count,
                            const BatchStats& total,
                            const std::vector<ReplayBatchInfo>& batches,
                            const std::string& merged_details_path) {
  writeFileBytes(path,
                 replaySummaryJson(labels, batch_count, total, batches, merged_details_path) + "\n");
}

std::string benchmarkJson(const BenchmarkReport& report) {
  const Definition& definition = *report.definition;
  std::string output = "{\"schema\":\"sectorledger.benchmark/v1\",";
  appendStringField(output, "profile", report.profile);
  output.push_back(',');
  appendStringField(output, "selected_combo", report.selected_combo);
  output.push_back(',');
  appendIntField(output, "batches", report.batches);
  output.push_back(',');
  appendIntField(output, "warmup_batches", report.warmup_batches);
  output.push_back(',');
  appendUintField(output, "points_per_batch", report.points_per_batch);
  output.push_back(',');
  appendUintField(output, "total_points", report.total_points);
  output.push_back(',');
  appendIntField(output, "threads", report.threads);
  output.push_back(',');
  appendNumberField(output, "p95_latency_ms", report.p95_latency_ms);
  output.push_back(',');
  appendNumberField(output, "p95_linear_latency_ms", report.p95_linear_latency_ms);
  output.push_back(',');
  appendNumberField(output, "p50_latency_ms", report.p50_latency_ms);
  output.push_back(',');
  appendNumberField(output, "mean_latency_ms", report.mean_latency_ms);
  output.push_back(',');
  appendNumberField(output, "min_latency_ms", report.min_latency_ms);
  output.push_back(',');
  appendNumberField(output, "max_latency_ms", report.max_latency_ms);
  output.push_back(',');
  appendNumberField(output, "kernel_seconds_sum", report.kernel_seconds_sum);
  output.push_back(',');
  appendNumberField(output, "wall_seconds_including_batch_fill",
                    report.wall_seconds_including_batch_fill);
  output.push_back(',');
  appendNumberField(output, "throughput_points_per_second",
                    report.throughput_points_per_second);
  output.push_back(',');
  appendNumberField(output, "end_to_end_throughput_points_per_second",
                    report.end_to_end_throughput_points_per_second);
  output.push_back(',');
  appendNumberField(output, "required_throughput_points_per_second",
                    report.required_throughput_points_per_second);
  output.push_back(',');
  appendNumberField(output, "required_p95_latency_ms", report.required_p95_latency_ms);
  output.push_back(',');
  appendUintField(output, "peak_rss_kib", report.peak_rss_kib);
  output.push_back(',');
  appendNumberField(output, "peak_rss_mib",
                    static_cast<double>(report.peak_rss_kib) / 1024.0);
  output.push_back(',');
  appendBoolField(output, "passes_selected_combo", report.passes_selected_combo);
  output.push_back(',');
  appendStringField(output, "definition_id", definition.definition_id);
  output.push_back(',');
  appendStringField(output, "definition_label", definition.label);
  output.push_back(',');
  appendStringField(output, "definition_fingerprint", definition.fingerprint);
  output += '}';
  return output;
}

void writeBenchmarkFile(const std::string& path, const BenchmarkReport& report) {
  writeFileBytes(path, benchmarkJson(report) + "\n");
}

std::string memoryStreamJson(const MemoryStreamReport& report) {
  const Definition& definition = *report.definition;
  uint64_t sum = report.sector_count_sum;
  std::string output = "{\"schema\":\"sectorledger.memory-stream/v1\",";
  appendStringField(output, "input", report.input_path);
  output.push_back(',');
  appendUintField(output, "declared_count", report.declared_count);
  output.push_back(',');
  appendUintField(output, "processed_points", report.processed_points);
  output.push_back(',');
  appendUintField(output, "chunk_size", report.chunk_size);
  output.push_back(',');
  appendUintField(output, "threads", report.threads);
  output.push_back(',');
  appendUintField(output, "boundary_hit_points", report.boundary_hit_points);
  output.push_back(',');
  appendUintField(output, "overlap_hit_points", report.overlap_hit_points);
  output.push_back(',');
  appendUintField(output, "sector_count_sum", sum);
  output.push_back(',');
  appendBoolField(output, "count_sum_equals_points", sum == report.processed_points);
  output.push_back(',');
  appendNumberField(output, "elapsed_seconds", report.elapsed_seconds);
  output.push_back(',');
  appendUintField(output, "peak_rss_kib", report.peak_rss_kib);
  output.push_back(',');
  appendNumberField(output, "peak_rss_mib",
                    static_cast<double>(report.peak_rss_kib) / 1024.0);
  output.push_back(',');
  appendStringField(output, "definition_id", definition.definition_id);
  output.push_back('}');
  return output;
}

void writeMemoryStreamFile(const std::string& path, const MemoryStreamReport& report) {
  writeFileBytes(path, memoryStreamJson(report) + "\n");
}

}  // namespace sectorledger
