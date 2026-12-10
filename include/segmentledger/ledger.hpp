#pragma once

#include "segmentledger/declaration.hpp"
#include "segmentledger/json.hpp"
#include "segmentledger/model.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace segmentledger {

class Ledger {
 public:
  explicit Ledger(Declaration declaration);

  const Declaration& declaration() const { return declaration_; }
  const std::vector<SegmentAccumulator>& segments() const { return slots_; }
  std::vector<SegmentAccumulator>& mutable_segments() { return slots_; }
  uint64_t total_records() const { return total_records_; }
  __int128 global_total_milli() const { return global_total_; }

  int FindSlot(uint32_t code) const;
  void AddRecord(const Record& record, const Location& location);
  BatchStat ProcessBatch(const BatchInput& batch, uint64_t sequence);
  std::vector<BatchStat> ProcessManifest(const Manifest& manifest);

  std::string ResultJson() const;
  std::string StateJson() const;
  void SaveState(const std::string& path) const;
  void LoadState(const std::string& path);

 private:
  Declaration declaration_;
  std::vector<SegmentAccumulator> slots_;
  std::vector<int32_t> probe_table_;
  size_t probe_mask_ = 0;
  uint64_t total_records_ = 0;
  __int128 global_total_ = 0;
};

struct SegmentDifference {
  uint32_t code = 0;
  std::string name;
  std::string direction;
  std::string direction_label;
  __int128 expected_total_milli = 0;
  __int128 candidate_total_milli = 0;
  __int128 difference_milli = 0;
  uint64_t expected_count = 0;
  uint64_t candidate_count = 0;
  int64_t count_difference = 0;
  Location location;
};

struct ReconcileReport {
  bool match = true;
  std::vector<SegmentDifference> differences;
};

ReconcileReport ReconcileCandidate(const Ledger& expected, const json::Value& candidate_root);
std::string BuildReconcileJson(const Ledger& expected, const ReconcileReport& report);

std::string BuildBatchJsonl(const std::vector<BatchStat>& batches);
std::string BuildBatchSummaryJson(const std::vector<BatchStat>& batches, uint64_t peak_rss_kib);

}  // namespace segmentledger
