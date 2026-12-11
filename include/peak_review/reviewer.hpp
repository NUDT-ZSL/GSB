#pragma once

#include <map>
#include <string>
#include <unordered_map>
#include <vector>

#include "peak_review/model.hpp"
#include "peak_review/parser.hpp"
#include "peak_review/statistics.hpp"

namespace peak_review {

struct ReviewConfig {
  int min_injections = 3;
  double deviation_limit_pp = 0.5;
  double interval_cap_ratio = 1.35;
  double bias_group_alpha = 0.001;
  double drift_batch_alpha = 0.01;
  i64 expected_injection_start = 1;
  bool detect_sequence_offset = true;
  bool detect_order_trend = true;
  bool retain_all_valid_records = true;
  bool match_nonzero = false;
  bool strict_fields = false;
  std::string merge_mode = "canonical";
  std::string arrival_mode = "canonical";
};

struct BiasResult {
  bool detected = false;
  bool sequence_offset = false;
  bool order_trend = false;
  i64 offset = 0;
  std::string direction = "none";
  double slope = 0.0;
  double t_stat = 0.0;
  double corrected_proportion = 0.0;
  std::vector<i64> affected_injections;
  std::vector<i64> corrected_injections;
};

struct DriftResult {
  bool detected = false;
  i64 first_batch = 0;
  std::string direction = "none";
  double slope = 0.0;
  double t_stat = 0.0;
  int supporting_groups = 0;
  int total_groups = 0;
};

struct GroupResult {
  i64 batch = 0;
  i64 group = 0;
  u64 records = 0;
  u64 valid_records = 0;
  u64 matched_records = 0;
  u64 incomplete_records = 0;
  u64 missing_complete_flags = 0;
  u64 injection_count = 0;
  u64 scan_records = 0;
  double proportion = 0.0;
  double proportion_peak_weighted = 0.0;
  double proportion_injection_weighted = 0.0;
  double merge_delta_pp = 0.0;
  double estimator_spread_pp = 0.0;
  Interval interval;
  std::vector<i64> injection_ids;
  BiasResult bias;
  DriftResult drift;
  std::vector<ExtremeSample> extreme_intensities;
  u64 zero_or_negative_intensity = 0;
  std::string decision = "accept";
  std::vector<std::string> reasons;
  std::vector<i64> reinject_injections;
  FactValue fact;
  double fact_deviation_pp = 0.0;
  bool fact_covered = false;
};

struct BatchResult {
  i64 batch = 0;
  u64 records = 0;
  u64 valid_records = 0;
  u64 incomplete_records = 0;
  u64 out_of_order_rows = 0;
  std::vector<GroupResult> groups;
  std::vector<MaintenanceEvent> events;
  DriftResult drift;
  u64 extreme_intensity_rows = 0;
  u64 excluded_groups = 0;
  u64 excluded_injections = 0;
  double batch_proportion_peak_weighted = 0.0;
  double batch_proportion_injection_weighted = 0.0;
  FactValue batch_fact;
  double batch_fact_deviation_pp = 0.0;
};

struct ValidationSummary {
  u64 groups_compared = 0;
  u64 groups_over_deviation_limit = 0;
  u64 groups_covered = 0;
  double coverage_ratio = 0.0;
  double mean_width_ratio = 0.0;
  u64 width_ratio_over_cap = 0;
  double max_merge_delta_pp = 0.0;
  u64 direction_flips = 0;
  u64 silent_exclusions = 0;
  u64 silent_excluded_injections = 0;
  u64 bias_groups = 0;
  u64 drift_batches = 0;
  u64 reinject_groups = 0;
  u64 accepted_groups = 0;
};

struct ReviewTiming {
  double parse_ms = 0.0;
  double review_ms = 0.0;
  double total_ms = 0.0;
  u64 records = 0;
  double records_per_second = 0.0;
  u64 peak_rss_kib = 0;
  u64 repetitions = 1;
  double p95_batch_ms = 0.0;
  double max_batch_ms = 0.0;
  u64 batch_timing_samples = 0;
};

struct ReviewResult {
  ReviewConfig config;
  bool have_facts = false;
  std::vector<BatchResult> batches;
  std::vector<GroupResult> reinject_list;
  std::vector<GroupResult> accept_list;
  std::vector<ExtremeSample> explicit_extremes;
  std::vector<std::pair<i64, BiasResult>> explicit_biases;
  ValidationSummary validation;
  ReviewTiming timing;
  std::vector<std::string> warnings;
  u64 total_records = 0;
  u64 total_groups = 0;
};

class Reviewer {
 public:
  explicit Reviewer(ReviewConfig config = {});

  void set_config(const ReviewConfig& config) { config_ = config; }
  const ReviewConfig& config() const { return config_; }

  bool add_ledger_file(const std::string& path, std::string* error = nullptr);
  bool add_ledger_buffer(const char* data, std::size_t size, const std::string& name,
                         std::string* error = nullptr);
  void set_facts(Facts facts) { facts_ = std::move(facts); }
  void add_events(const std::vector<MaintenanceEvent>& events);

  ReviewResult finish();

  const std::map<i64, BatchAgg>& raw_batches() const { return batches_; }
  u64 total_records() const { return total_records_; }
  u64 total_bytes() const { return total_bytes_; }
  const std::vector<std::string>& warnings() const { return warnings_; }

 private:
  ReviewConfig config_;
  std::map<i64, BatchAgg> batches_;
  Facts facts_;
  u64 total_records_ = 0;
  u64 total_bytes_ = 0;
  std::vector<std::string> warnings_;
  std::vector<MaintenanceEvent> pending_events_;
  ParseStats parse_stats_;

  void ingest_row(const LedgerRow& row);
  void ingest_event(const MaintenanceEvent& event);
  GroupResult summarize_group(const GroupAgg& agg, int expected_start) const;
  void apply_bias_and_interval(GroupResult& out, const GroupAgg& agg) const;
  void detect_batch_bias(BatchResult& batch, const std::map<i64, GroupAgg>& aggs) const;
  void detect_drift(ReviewResult& result) const;
  void decide(GroupResult& group) const;
  void validate(ReviewResult& result) const;
};

}  // namespace peak_review
