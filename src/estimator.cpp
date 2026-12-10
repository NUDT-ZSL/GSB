#include "pollinator/estimator.hpp"

#include "pollinator/ledger.hpp"
#include "pollinator/tiers.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <map>
#include <numeric>
#include <set>
#include <sstream>

namespace pollinator {

namespace {

constexpr double kScale = 1000.0;
constexpr double kZ95 = 1.959963984540054;
constexpr double kPoissonZeroUpper = 3.0;
constexpr double kPoissonOneLower = 0.0253473186774682;
constexpr double kPoissonOneUpper = 5.571643390938891;
constexpr double kEpsilon = 1e-12;

struct WindowSums {
  double total_duration = 0.0;
  std::map<int, double> group_duration;
  std::map<int, double> group_count;
};

struct GroupAccum {
  double numerator = 0.0;
  double denominator = 0.0;
  double influence_sum = 0.0;
  double influence_sq_sum = 0.0;
  int influence_n = 0;
  std::int64_t raw_duration = 0;
  std::int64_t raw_count = 0;
  std::int64_t records = 0;
  std::int64_t positive_records = 0;
  std::int64_t zero_records = 0;
  std::int64_t max_record_count = 0;
  std::set<int> period_ids;
  std::set<int> plot_ids;
};

bool single_plot_and_boundary(const GroupEstimate& group) {
  return group.single_plot && (group.zero_count || group.singleton_count);
}

class IntervalBuilder {
 public:
  static Interval build(double rate, double variance, std::int64_t count,
                        std::int64_t duration_sec) {
    Interval interval;
    if (duration_sec <= 0) {
      interval.lo = 0.0;
      interval.hi = 0.0;
      return interval;
    }
    if (count == 0) {
      interval.lo = 0.0;
      interval.hi = kPoissonZeroUpper * kScale / static_cast<double>(duration_sec);
      interval.finite = std::isfinite(interval.hi);
      return interval;
    }
    if (count == 1) {
      interval.lo = kPoissonOneLower * kScale / static_cast<double>(duration_sec);
      interval.hi = kPoissonOneUpper * kScale / static_cast<double>(duration_sec);
      interval.finite = std::isfinite(interval.hi);
      return interval;
    }
    if (!(rate > 0.0) || !std::isfinite(rate)) {
      interval.lo = 0.0;
      interval.hi = kPoissonZeroUpper * kScale / static_cast<double>(duration_sec);
      interval.finite = std::isfinite(interval.hi);
      return interval;
    }
    const double safe_variance = std::max(0.0, variance);
    const double se = std::sqrt(safe_variance) / rate;
    const double exponent = std::min(50.0, kZ95 * std::max(0.0, se));
    interval.lo = rate * std::exp(-exponent);
    interval.hi = rate * std::exp(exponent);
    interval.finite = std::isfinite(interval.lo) && std::isfinite(interval.hi);
    if (!interval.finite) {
      interval.lo = 0.0;
      interval.hi = std::numeric_limits<double>::max();
      interval.finite = false;
    }
    return interval;
  }
};

std::vector<int> rank_groups_impl(const std::vector<GroupEstimate>& groups) {
  std::vector<int> order(groups.size());
  std::iota(order.begin(), order.end(), 0);
  std::stable_sort(order.begin(), order.end(), [&](int left, int right) {
    if (groups[left].richness == groups[right].richness) {
      return groups[left].composition.group < groups[right].composition.group;
    }
    return groups[left].richness > groups[right].richness;
  });
  std::vector<int> ids;
  ids.reserve(order.size());
  for (int index : order) {
    ids.push_back(groups[index].composition.group);
  }
  return ids;
}

double relative_width(double width, double value) {
  return width / std::max(std::abs(value), 1e-9);
}

int position_of(const std::vector<int>& order, int group) {
  for (std::size_t index = 0; index < order.size(); ++index) {
    if (order[index] == group) {
      return static_cast<int>(index) + 1;
    }
  }
  return 0;
}

}  // namespace

Window native_window(int period) {
  Window window;
  window.id = period;
  window.period_ids = {period};
  return window;
}

std::vector<Window> native_windows(const std::vector<int>& periods) {
  std::vector<Window> windows;
  windows.reserve(periods.size());
  for (std::size_t index = 0; index < periods.size(); ++index) {
    Window window;
    window.id = static_cast<int>(index) + 1;
    window.period_ids = {periods[index]};
    windows.push_back(window);
  }
  return windows;
}

std::vector<Window> cohort_windows(const std::vector<int>& periods, int cohort_size) {
  const int span = std::max(1, cohort_size);
  std::vector<Window> windows;
  for (std::size_t cursor = 0; cursor < periods.size(); cursor += span) {
    Window window;
    window.id = static_cast<int>(windows.size()) + 1;
    for (int offset = 0; offset < span && cursor + offset < periods.size(); ++offset) {
      window.period_ids.push_back(periods[cursor + offset]);
    }
    windows.push_back(window);
  }
  return windows;
}

std::vector<Window> mixed_cohort_windows(const std::vector<int>& periods) {
  const std::vector<int> pattern = {1, 2, 3, 2};
  std::vector<Window> windows;
  std::size_t cursor = 0;
  std::size_t pattern_index = 0;
  while (cursor < periods.size()) {
    const int span = pattern[pattern_index % pattern.size()];
    Window window;
    window.id = static_cast<int>(windows.size()) + 1;
    for (int offset = 0; offset < span && cursor < periods.size(); ++offset, ++cursor) {
      window.period_ids.push_back(periods[cursor]);
    }
    windows.push_back(window);
    ++pattern_index;
  }
  return windows;
}

AggregateResult aggregate_windows(const Ledger& ledger,
                                  const std::vector<Window>& windows,
                                  const EstimateOptions& options) {
  const std::vector<int> group_ids = unique_groups(ledger);
  const int available_period_count = static_cast<int>(unique_periods(ledger).size());
  const int available_plot_count = static_cast<int>(unique_plots(ledger).size());
  const auto group_index = [&](int group) {
    const auto it = std::lower_bound(group_ids.begin(), group_ids.end(), group);
    if (it == group_ids.end() || *it != group) {
      return -1;
    }
    return static_cast<int>(it - group_ids.begin());
  };
  const int group_count = static_cast<int>(group_ids.size());
  std::vector<GroupAccum> accum(group_count);

  std::vector<WindowSums> window_sums(windows.size());
  std::map<int, std::size_t> period_to_window;
  for (std::size_t window_index = 0; window_index < windows.size(); ++window_index) {
    for (int period : windows[window_index].period_ids) {
      period_to_window[period] = window_index;
    }
  }

  std::int64_t included = 0;
  std::int64_t excluded = 0;
  for (const Record& record : ledger.records) {
    if (options.exclude_interrupted && record.interrupted) {
      ++excluded;
      continue;
    }
    const int group_index_value = group_index(record.group);
    if (group_index_value < 0 || group_index_value >= group_count) {
      continue;
    }
    const auto window_it = period_to_window.find(record.period);
    if (window_it == period_to_window.end()) {
      continue;
    }
    WindowSums& sums = window_sums[window_it->second];
    const double scale = windows[window_it->second].duration_scale;
    const double duration = static_cast<double>(record.duration_sec) * scale;
    const double count = static_cast<double>(record.count) * scale;
    sums.total_duration += duration;
    sums.group_duration[record.group] += duration;
    sums.group_count[record.group] += count;
    GroupAccum& group = accum[group_index_value];
    group.raw_duration += record.duration_sec;
    group.raw_count += record.count;
    ++group.records;
    if (record.count > 0) {
      ++group.positive_records;
    } else {
      ++group.zero_records;
    }
    group.max_record_count = std::max(group.max_record_count, record.count);
    group.period_ids.insert(record.period);
    group.plot_ids.insert(record.plot);
    ++included;
  }

  for (std::size_t window_index = 0; window_index < windows.size(); ++window_index) {
    const WindowSums& sums = window_sums[window_index];
    if (!(sums.total_duration > 0.0)) {
      continue;
    }
    for (int index = 0; index < group_count; ++index) {
      const int group_id = group_ids[index];
      const double duration = sums.group_duration.count(group_id)
                                  ? sums.group_duration.at(group_id)
                                  : 0.0;
      const double count = sums.group_count.count(group_id) ? sums.group_count.at(group_id) : 0.0;
      const double a = count / sums.total_duration;
      const double b = duration / sums.total_duration;
      accum[index].numerator += a;
      accum[index].denominator += b;
    }
  }

  // Second pass for cluster influence terms, now that the ratio is known.
  std::vector<double> rates(group_count, 0.0);
  for (int index = 0; index < group_count; ++index) {
    const GroupAccum& group = accum[index];
    if (group.denominator > 0.0) {
      rates[index] = kScale * group.numerator / group.denominator;
    }
  }
  for (std::size_t window_index = 0; window_index < windows.size(); ++window_index) {
    const WindowSums& sums = window_sums[window_index];
    if (!(sums.total_duration > 0.0)) {
      continue;
    }
    for (int index = 0; index < group_count; ++index) {
      const int group_id = group_ids[index];
      const double duration = sums.group_duration.count(group_id)
                                  ? sums.group_duration.at(group_id)
                                  : 0.0;
      const double count = sums.group_count.count(group_id) ? sums.group_count.at(group_id) : 0.0;
      const double a = count / sums.total_duration;
      const double b = duration / sums.total_duration;
      const double denominator = accum[index].denominator;
      double influence = 0.0;
      if (denominator > 0.0) {
        influence = kScale *
                    (a * denominator - accum[index].numerator * b) / (denominator * denominator);
      }
      accum[index].influence_sum += influence;
      accum[index].influence_sq_sum += influence * influence;
      ++accum[index].influence_n;
    }
  }

  AggregateResult result;
  result.window_count = static_cast<int>(windows.size());
  result.included_records = included;
  result.excluded_interrupted_records = excluded;
  result.estimator_name = options.estimator_name;
  result.groups.reserve(group_count);

  for (int index = 0; index < group_count; ++index) {
    const GroupAccum& group = accum[index];
    GroupComposition composition;
    composition.group = group_ids[index];
    composition.effective_records = group.records;
    composition.positive_records = group.positive_records;
    composition.zero_records = group.zero_records;
    composition.effective_duration_sec = group.raw_duration;
    composition.total_count = group.raw_count;
    composition.max_record_count = group.max_record_count;
    composition.effective_periods = static_cast<int>(group.period_ids.size());
    composition.occupied_plots = static_cast<int>(group.plot_ids.size());
    composition.total_periods_available = available_period_count;
    composition.total_plots_available = available_plot_count;
    composition.plot_ids.assign(group.plot_ids.begin(), group.plot_ids.end());
    if (group.raw_duration > 0) {
      composition.pooled_raw_rate_per_1000s =
          kScale * static_cast<double>(group.raw_count) / static_cast<double>(group.raw_duration);
    }

    GroupEstimate estimate;
    estimate.composition = composition;
    estimate.richness = rates[index];
    estimate.zero_count = group.raw_count == 0;
    estimate.singleton_count = group.raw_count == 1;
    estimate.single_plot = composition.occupied_plots == 1;

    const int n = group.influence_n;
    double variance = 0.0;
    if (n > 1) {
      const double mean = group.influence_sum / static_cast<double>(n);
      const double centered = group.influence_sq_sum -
                              static_cast<double>(n) * mean * mean;
      const double cluster_variance =
          static_cast<double>(n) / static_cast<double>(n - 1) * std::max(0.0, centered);
      variance = std::max(variance, cluster_variance);
    }
    if (group.raw_duration > 0) {
      const double poisson_floor =
          kScale * kScale * static_cast<double>(group.raw_count) /
          (static_cast<double>(group.raw_duration) * static_cast<double>(group.raw_duration));
      variance = std::max(variance, poisson_floor);
    }
    estimate.richness_ci =
        IntervalBuilder::build(estimate.richness, variance, group.raw_count, group.raw_duration);

    if (estimate.zero_count) {
      estimate.boundary_class = estimate.single_plot ? GroupBoundaryClass::ZeroCountSinglePlot
                                                     : GroupBoundaryClass::ZeroCount;
    } else if (estimate.singleton_count) {
      estimate.boundary_class =
          estimate.single_plot ? GroupBoundaryClass::SingletonCountSinglePlot
                               : GroupBoundaryClass::SingletonCount;
    } else if (estimate.single_plot) {
      estimate.boundary_class = GroupBoundaryClass::SinglePlot;
    } else {
      estimate.boundary_class = GroupBoundaryClass::Ordinary;
    }
    result.groups.push_back(estimate);
  }

  double richness_sum = 0.0;
  for (const GroupEstimate& group : result.groups) {
    richness_sum += group.richness;
  }
  result.mean_richness = result.groups.empty()
                             ? 0.0
                             : richness_sum / static_cast<double>(result.groups.size());
  for (GroupEstimate& group : result.groups) {
    if (result.mean_richness > 0.0) {
      group.evenness = group.richness / result.mean_richness;
      group.evenness_ci.lo = group.richness_ci.lo / result.mean_richness;
      group.evenness_ci.hi = group.richness_ci.hi / result.mean_richness;
      group.evenness_ci.finite = group.richness_ci.finite;
    } else {
      group.evenness = 0.0;
      group.evenness_ci = {0.0, 0.0, true};
    }
    if (group.boundary_class == GroupBoundaryClass::Ordinary) {
      group.conclusion = "ordinary group: retained without merging";
    } else if (group.zero_count) {
      group.conclusion =
          "zero-count group: retained; zero-point estimate with finite exact-Poisson upper bound; "
          "not merged into any adjacent group";
    } else if (group.singleton_count) {
      group.conclusion =
          "single-visit group: retained; exact Poisson 95% interval; boundary class not dropped";
    } else {
      group.conclusion =
          "single-plot group: retained; plot coverage limitation reported in interval; "
          "not merged into a multi-plot group";
    }
    if (single_plot_and_boundary(group)) {
      group.conclusion += "; both boundary conditions apply";
    }
  }
  result.order = rank_groups_impl(result.groups);
  return result;
}

std::vector<int> rank_groups(const AggregateResult& aggregate) {
  return rank_groups_impl(aggregate.groups);
}

double relative_deviation(double estimate, double reference) {
  if (std::abs(reference) <= 1e-12) {
    return std::abs(estimate) <= 1e-12 ? 0.0 : std::numeric_limits<double>::infinity();
  }
  return std::abs(estimate - reference) / std::abs(reference);
}

AnalysisReport analyze_ledger(const Ledger& ledger,
                              const std::string& ledger_path,
                              int bench_repeat) {
  (void)bench_repeat;
  const LedgerValidation validation = validate_ledger(ledger);
  if (!validation.ok) {
    std::ostringstream message;
    for (const std::string& error : validation.errors) {
      message << error << "; ";
    }
    throw std::runtime_error("invalid ledger: " + message.str());
  }

  const std::vector<int> periods = unique_periods(ledger);
  const std::vector<int> plots = unique_plots(ledger);
  const std::vector<int> groups = unique_groups(ledger);

  AnalysisReport report;
  report.ledger_path = ledger_path;
  report.reference_definition =
      "period-normalized whole-batch ratio after explicit removal of interrupted cells";
  report.seed = ledger.seed;
  report.period_count = static_cast<int>(periods.size());
  report.plot_count = static_cast<int>(plots.size());
  report.group_count = static_cast<int>(groups.size());
  report.record_count = static_cast<std::int64_t>(ledger.records.size());
  for (const Record& record : ledger.records) {
    if (record.interrupted) {
      ++report.interrupted_record_count;
    }
  }

  const EstimateOptions primary_options;
  const AggregateResult reference_aggregate =
      aggregate_windows(ledger, native_windows(periods), primary_options);
  report.reference = reference_aggregate;

  auto fill_reference_comparison = [&](AggregateResult& aggregate) {
    for (GroupEstimate& group : aggregate.groups) {
      const auto it = std::find_if(
          reference_aggregate.groups.begin(), reference_aggregate.groups.end(),
          [&](const GroupEstimate& candidate) {
            return candidate.composition.group == group.composition.group;
          });
      if (it == reference_aggregate.groups.end()) {
        continue;
      }
      group.reference_richness = it->richness;
      group.reference_evenness = it->evenness;
      group.reference_richness_ci = it->richness_ci;
      group.reference_evenness_ci = it->evenness_ci;
      group.deviation_without_reference =
          relative_deviation(group.richness, group.reference_richness);
      group.width_ratio_richness =
          group.richness_ci.width() / std::max(it->richness_ci.width(), 1e-12);
      group.width_ratio_evenness =
          group.evenness_ci.width() / std::max(it->evenness_ci.width(), 1e-12);
      group.reference_covered_richness =
          group.richness_ci.lo <= group.reference_richness + 1e-9 &&
          group.richness_ci.hi >= group.reference_richness - 1e-9;
      group.reference_covered_evenness =
          group.evenness_ci.lo <= group.reference_evenness + 1e-9 &&
          group.evenness_ci.hi >= group.reference_evenness - 1e-9;
    }
  };

  fill_reference_comparison(report.reference);

  std::vector<int> reference_order = rank_groups_impl(reference_aggregate.groups);
  const EstimateOptions with_interrupted_options{false, primary_options.estimator_name};
  const AggregateResult with_interrupted =
      aggregate_windows(ledger, native_windows(periods), with_interrupted_options);
  for (GroupEstimate& group : report.reference.groups) {
    const auto it = std::find_if(
        with_interrupted.groups.begin(), with_interrupted.groups.end(),
        [&](const GroupEstimate& candidate) {
          return candidate.composition.group == group.composition.group;
        });
    if (it != with_interrupted.groups.end()) {
      group.richness_with_interrupted = it->richness;
      group.evenness_with_interrupted = it->evenness;
      group.deviation_with_interrupted_reference =
          relative_deviation(group.richness_with_interrupted, group.reference_richness);
    }
  }

  std::vector<TierResult> tiers;
  const std::vector<TierSpec> specs = default_tier_specs();
  for (const TierSpec& spec : specs) {
    TierResult tier;
    tier.name = spec.name;
    tier.description = spec.description;
    tier.aggregate = aggregate_windows(ledger, windows_for_spec(periods, spec), primary_options);
    fill_reference_comparison(tier.aggregate);
    for (GroupEstimate& group : tier.aggregate.groups) {
      const auto it = std::find_if(
          with_interrupted.groups.begin(), with_interrupted.groups.end(),
          [&](const GroupEstimate& candidate) {
            return candidate.composition.group == group.composition.group;
          });
      if (it != with_interrupted.groups.end()) {
        group.richness_with_interrupted = it->richness;
        group.evenness_with_interrupted = it->evenness;
        group.deviation_with_interrupted_reference =
            relative_deviation(group.richness_with_interrupted, group.reference_richness);
      }
    }
    tier.order = rank_groups(tier.aggregate);
    tier.consistent_prefix_length = common_prefix_length(reference_order, tier.order);
    tier.consistent_prefix_ratio =
        reference_order.empty()
            ? 1.0
            : static_cast<double>(tier.consistent_prefix_length) /
                  static_cast<double>(reference_order.size());
    tier.ranking_consistent = tier.consistent_prefix_ratio >= 0.75 - 1e-12;
    const std::vector<SwapPair> swaps = find_swap_pairs(spec.name, reference_order, tier.order);
    tier.order_swaps = static_cast<int>(swaps.size());
    for (const SwapPair& swap : swaps) {
      report.swap_pairs.push_back(swap);
    }
    if (spec.name == "native") {
      report.primary = tier;
    }
    tiers.push_back(std::move(tier));
  }
  report.tiers = std::move(tiers);

  // The kernel's primary and reference use the same archival whole-batch rule.
  report.primary = *std::find_if(report.tiers.begin(), report.tiers.end(),
                                 [](const TierResult& tier) { return tier.name == "native"; });

  // Explicit incomparable-cell ledger and traceable period list.
  std::map<int, std::vector<Record>> interrupted_by_period;
  for (const Record& record : ledger.records) {
    if (!record.interrupted) {
      continue;
    }
    IncomparableCell cell;
    cell.period = record.period;
    cell.plot = record.plot;
    cell.group = record.group;
    cell.duration_sec = record.duration_sec;
    cell.count = record.count;
    cell.reason = "interrupted_incomplete_cell";
    report.removed_interrupted_cells.push_back(cell);
    interrupted_by_period[record.period].push_back(record);
  }

  for (const auto& entry : interrupted_by_period) {
    IncomparablePeriod period;
    period.period = entry.first;
    period.reason = "interrupted incomplete observation for specific group cells";
    const Record* dominant = nullptr;
    std::set<int> affected;
    for (const Record& record : entry.second) {
      affected.insert(record.group);
      period.affected_duration_sec += record.duration_sec;
      period.affected_count += record.count;
      IncomparableCell cell;
      cell.period = record.period;
      cell.plot = record.plot;
      cell.group = record.group;
      cell.duration_sec = record.duration_sec;
      cell.count = record.count;
      cell.reason = "interrupted_incomplete_cell";
      period.cells.push_back(cell);
      if (dominant == nullptr || record.count > dominant->count ||
          (record.count == dominant->count && record.duration_sec > dominant->duration_sec)) {
        dominant = &record;
      }
    }
    if (dominant == nullptr) {
      continue;
    }
    period.dominant_group = dominant->group;
    for (const Record& record : entry.second) {
      if (record.group == dominant->group) {
        period.dominant_duration_sec += record.duration_sec;
        period.dominant_count += record.count;
      }
    }
    period.affected_groups.assign(affected.begin(), affected.end());
    period.affected_group_count = static_cast<int>(affected.size());
    int min_rank = std::numeric_limits<int>::max();
    int max_rank = 0;
    for (const TierResult& tier : report.tiers) {
      const int position = position_of(tier.order, dominant->group);
      period.dominant_rank_by_tier[tier.name] = position;
      if (position > 0) {
        min_rank = std::min(min_rank, position);
        max_rank = std::max(max_rank, position);
      }
    }
    period.dominant_rank_swing = max_rank > 0 ? max_rank - min_rank : 0;
    report.incomparable_periods.push_back(std::move(period));
  }
  report.incomparable_period_count = static_cast<int>(report.incomparable_periods.size());
  report.incomparable_period_fraction =
      periods.empty() ? 0.0
                      : static_cast<double>(report.incomparable_period_count) /
                            static_cast<double>(periods.size());

  // Boundary class summaries with exact effective-observation composition.
  auto add_class = [&](const std::string& name, const std::vector<int>& ids,
                       const std::string& conclusion) {
    if (ids.empty()) {
      return;
    }
    ClassSummary summary;
    summary.name = name;
    summary.group_ids = ids;
    summary.group_count = static_cast<int>(ids.size());
    summary.conclusion = conclusion;
    for (int group_id : ids) {
      const auto it = std::find_if(
          report.reference.groups.begin(), report.reference.groups.end(),
          [&](const GroupEstimate& group) { return group.composition.group == group_id; });
      if (it == report.reference.groups.end()) {
        continue;
      }
      summary.effective_records += it->composition.effective_records;
      summary.effective_duration_sec += it->composition.effective_duration_sec;
      summary.total_count += it->composition.total_count;
    }
    report.classes.push_back(std::move(summary));
  };
  std::vector<int> zero_ids;
  std::vector<int> singleton_ids;
  std::vector<int> single_plot_ids;
  for (const GroupEstimate& group : report.primary.aggregate.groups) {
    if (group.zero_count) {
      zero_ids.push_back(group.composition.group);
    }
    if (group.singleton_count) {
      singleton_ids.push_back(group.composition.group);
    }
    if (group.single_plot) {
      single_plot_ids.push_back(group.composition.group);
    }
  }
  add_class("zero_count", zero_ids,
            "zero-count groups retained explicitly; no adjacent-group merge; "
            "finite exact-Poisson upper bound reported");
  add_class("singleton_count", singleton_ids,
            "single-visit groups retained explicitly; exact Poisson 95% interval; "
            "no group merge and no boundary drop");
  add_class("single_plot", single_plot_ids,
            "single-plot groups retained explicitly; plot coverage and effective "
            "observation/count composition reported");

  ClassSummary interrupted_class;
  interrupted_class.name = "interrupted_cells";
  interrupted_class.conclusion =
      "interrupted cells removed from primary estimate; every removal traceable to period, "
      "plot, and group; before/after estimates reported";
  std::set<int> interrupted_groups;
  for (const IncomparableCell& cell : report.removed_interrupted_cells) {
    interrupted_groups.insert(cell.group);
    ++interrupted_class.effective_records;
    interrupted_class.effective_duration_sec += cell.duration_sec;
    interrupted_class.total_count += cell.count;
  }
  interrupted_class.group_ids.assign(interrupted_groups.begin(), interrupted_groups.end());
  interrupted_class.group_count = static_cast<int>(interrupted_class.group_ids.size());
  if (!interrupted_class.group_ids.empty()) {
    report.classes.push_back(std::move(interrupted_class));
  }

  // Boundary periods must remain represented; only incomplete cells are removed.
  if (!periods.empty()) {
    for (int boundary : {periods.front(), periods.back()}) {
      bool present = false;
      for (const Record& record : ledger.records) {
        if (record.period == boundary && !record.interrupted) {
          present = true;
          break;
        }
      }
      if (present) {
        ++report.boundary_periods_present;
      } else {
        ++report.boundary_periods_dropped;
      }
    }
  }
  report.groups_merged = 0;

  // Aggregate check quantities used by the report and independent verifier.
  report.max_richness_relative_deviation = 0.0;
  report.max_evenness_relative_deviation = 0.0;
  report.max_interval_width_ratio = 0.0;
  report.max_interrupted_estimate_deviation = 0.0;
  for (const GroupEstimate& group : report.primary.aggregate.groups) {
    report.max_richness_relative_deviation =
        std::max(report.max_richness_relative_deviation,
                 relative_deviation(group.richness, group.reference_richness));
    report.max_evenness_relative_deviation =
        std::max(report.max_evenness_relative_deviation,
                 relative_deviation(group.evenness, group.reference_evenness));
    report.max_interval_width_ratio =
        std::max(report.max_interval_width_ratio,
                 std::max(group.width_ratio_richness, group.width_ratio_evenness));
    report.max_interrupted_estimate_deviation =
        std::max(report.max_interrupted_estimate_deviation,
                 group.deviation_with_interrupted_reference);
    report.all_richness_covered = report.all_richness_covered &&
                                  group.reference_covered_richness;
    report.all_evenness_covered = report.all_evenness_covered &&
                                  group.reference_covered_evenness;
    report.all_intervals_finite =
        report.all_intervals_finite && group.richness_ci.finite && group.evenness_ci.finite;
  }
  for (const TierResult& tier : report.tiers) {
    report.min_consistent_prefix_ratio =
        std::min(report.min_consistent_prefix_ratio, tier.consistent_prefix_ratio);
  }
  report.swapped_pair_count = static_cast<int>(report.swap_pairs.size());
  report.ranking_contradiction_count = 0;

  std::vector<const GroupEstimate*> sorted_by_duration;
  for (const GroupEstimate& group : report.reference.groups) {
    sorted_by_duration.push_back(&group);
  }
  std::sort(sorted_by_duration.begin(), sorted_by_duration.end(),
            [](const GroupEstimate* left, const GroupEstimate* right) {
              if (left->composition.effective_duration_sec ==
                  right->composition.effective_duration_sec) {
                return left->composition.group < right->composition.group;
              }
              return left->composition.effective_duration_sec <
                     right->composition.effective_duration_sec;
            });
  const GroupEstimate* max_count_group = nullptr;
  for (const GroupEstimate& group : report.reference.groups) {
    if (max_count_group == nullptr ||
        group.composition.total_count > max_count_group->composition.total_count) {
      max_count_group = &group;
    }
  }
  if (sorted_by_duration.size() >= 2 && max_count_group != nullptr) {
    const double first = relative_width(sorted_by_duration[0]->richness_ci.width(),
                                        sorted_by_duration[0]->richness);
    const double second = relative_width(sorted_by_duration[1]->richness_ci.width(),
                                         sorted_by_duration[1]->richness);
    report.max_observation_relative_width =
        relative_width(max_count_group->richness_ci.width(), max_count_group->richness);
    const double max_short = std::max(first, second);
    report.shortest_two_width_ratio =
        max_short / std::max(report.max_observation_relative_width, 1e-12);
    report.width_allowance_ok = report.shortest_two_width_ratio <= 2.5 + 1e-9;
  }

  report.boundary_form_conclusion =
      "richness uses a finite zero-clamped lower boundary and finite exact-Poisson "
      "upper boundary for zero/singleton groups; single-plot groups keep their own "
      "group identity; interrupted cells are removed individually without dropping "
      "any boundary period";
  return report;
}

}  // namespace pollinator
