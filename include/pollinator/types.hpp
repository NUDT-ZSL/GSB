#pragma once

#include <array>
#include <cstdint>
#include <map>
#include <string>
#include <vector>

namespace pollinator {

struct Record {
  int period = 0;
  int plot = 0;
  int group = 0;
  std::int64_t duration_sec = 0;
  std::int64_t count = 0;
  bool interrupted = false;
};

struct Ledger {
  std::string schema = "pollinator-ledger-v1";
  int seed = 0;
  int declared_periods = 0;
  int declared_plots = 0;
  int declared_groups = 0;
  std::vector<Record> records;

  std::vector<int> periods() const;
  std::vector<int> plots() const;
  std::vector<int> groups() const;
};

struct Interval {
  double lo = 0.0;
  double hi = 0.0;
  bool finite = true;
  double width() const { return hi - lo; }
};

enum class GroupBoundaryClass {
  Ordinary,
  ZeroCount,
  SingletonCount,
  SinglePlot,
  ZeroCountSinglePlot,
  SingletonCountSinglePlot,
};

struct GroupComposition {
  int group = 0;
  std::int64_t effective_records = 0;
  std::int64_t positive_records = 0;
  std::int64_t zero_records = 0;
  std::int64_t effective_duration_sec = 0;
  std::int64_t total_count = 0;
  std::int64_t max_record_count = 0;
  int effective_periods = 0;
  int occupied_plots = 0;
  int total_periods_available = 0;
  int total_plots_available = 0;
  std::vector<int> plot_ids;
  double pooled_raw_rate_per_1000s = 0.0;
};

struct GroupEstimate {
  GroupComposition composition;
  double richness = 0.0;
  Interval richness_ci;
  double evenness = 0.0;
  Interval evenness_ci;
  GroupBoundaryClass boundary_class = GroupBoundaryClass::Ordinary;
  bool zero_count = false;
  bool singleton_count = false;
  bool single_plot = false;
  std::string conclusion;

  double richness_with_interrupted = 0.0;
  double evenness_with_interrupted = 0.0;
  double deviation_without_reference = 0.0;
  double deviation_with_interrupted_reference = 0.0;

  double reference_richness = 0.0;
  double reference_evenness = 0.0;
  Interval reference_richness_ci;
  Interval reference_evenness_ci;
  double width_ratio_richness = 1.0;
  double width_ratio_evenness = 1.0;
  bool reference_covered_richness = false;
  bool reference_covered_evenness = false;
};

struct Window {
  int id = 0;
  std::vector<int> period_ids;
  double duration_scale = 1.0;
};

struct AggregateResult {
  std::vector<GroupEstimate> groups;
  std::vector<int> order;
  int window_count = 0;
  double mean_richness = 0.0;
  std::int64_t included_records = 0;
  std::int64_t excluded_interrupted_records = 0;
  std::string estimator_name;
};

struct TierResult {
  std::string name;
  std::string description;
  AggregateResult aggregate;
  std::vector<int> order;
  int consistent_prefix_length = 0;
  double consistent_prefix_ratio = 0.0;
  int order_swaps = 0;
  bool ranking_consistent = false;
};

struct SwapPair {
  std::string tier;
  int group_a = 0;
  int group_b = 0;
  int reference_a_position = 0;
  int reference_b_position = 0;
  int tier_a_position = 0;
  int tier_b_position = 0;
};

struct IncomparableCell {
  int period = 0;
  int plot = 0;
  int group = 0;
  std::int64_t duration_sec = 0;
  std::int64_t count = 0;
  std::string reason;
};

struct IncomparablePeriod {
  int period = 0;
  int dominant_group = 0;
  std::int64_t dominant_duration_sec = 0;
  std::int64_t dominant_count = 0;
  int affected_group_count = 0;
  std::int64_t affected_duration_sec = 0;
  std::int64_t affected_count = 0;
  std::vector<int> affected_groups;
  std::vector<IncomparableCell> cells;
  std::map<std::string, int> dominant_rank_by_tier;
  int dominant_rank_swing = 0;
  std::string reason;
};

struct ClassSummary {
  std::string name;
  std::vector<int> group_ids;
  int group_count = 0;
  std::int64_t effective_records = 0;
  std::int64_t effective_duration_sec = 0;
  std::int64_t total_count = 0;
  std::string conclusion;
};

struct AnalysisReport {
  std::string schema = "pollinator-report-v1";
  std::string ledger_path;
  std::string reference_definition;
  int seed = 0;
  int period_count = 0;
  int plot_count = 0;
  int group_count = 0;
  std::int64_t record_count = 0;
  std::int64_t interrupted_record_count = 0;
  AggregateResult reference;
  TierResult primary;
  std::vector<TierResult> tiers;
  std::vector<SwapPair> swap_pairs;
  std::vector<IncomparablePeriod> incomparable_periods;
  int incomparable_period_count = 0;
  double incomparable_period_fraction = 0.0;
  std::vector<IncomparableCell> removed_interrupted_cells;
  std::vector<ClassSummary> classes;
  int boundary_periods_present = 0;
  int boundary_periods_dropped = 0;
  int groups_merged = 0;
  double max_richness_relative_deviation = 0.0;
  double max_evenness_relative_deviation = 0.0;
  double max_interval_width_ratio = 0.0;
  double max_interrupted_estimate_deviation = 0.0;
  bool all_richness_covered = true;
  bool all_evenness_covered = true;
  bool all_intervals_finite = true;
  double min_consistent_prefix_ratio = 1.0;
  int swapped_pair_count = 0;
  int ranking_contradiction_count = 0;
  double shortest_two_width_ratio = 0.0;
  double max_observation_relative_width = 0.0;
  bool width_allowance_ok = true;
  std::string boundary_form_conclusion;
};

struct BankRun {
  double wall_ms = 0.0;
  double p95_ms = 0.0;
  double max_ms = 0.0;
  double mean_ms = 0.0;
  long peak_rss_kib = 0;
};

}  // namespace pollinator
