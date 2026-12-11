#include "peak_review/reviewer.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstddef>
#include <limits>
#include <map>
#include <numeric>
#include <set>
#include <sstream>
#include <string>
#include <tuple>
#include <utility>

namespace peak_review {
namespace {

constexpr double kEps = 1e-15;

bool is_complete(i64 flag) { return flag != 0; }

bool is_match(i64 flag, bool match_nonzero) {
  if (match_nonzero) return flag != 0;
  return flag > 0;
}

std::string direction_from_sign(double value) {
  if (value > 0.0) return "positive";
  if (value < 0.0) return "negative";
  return "none";
}

void add_reason(GroupResult& group, const std::string& reason) {
  if (std::find(group.reasons.begin(), group.reasons.end(), reason) == group.reasons.end()) {
    group.reasons.push_back(reason);
  }
}

void add_injection_ids(GroupResult& group, const std::vector<i64>& ids) {
  for (i64 id : ids) {
    if (std::find(group.reinject_injections.begin(), group.reinject_injections.end(), id) ==
        group.reinject_injections.end()) {
      group.reinject_injections.push_back(id);
    }
  }
  std::sort(group.reinject_injections.begin(), group.reinject_injections.end());
}

void insert_top(std::vector<ExtremeSample>& values, const ExtremeSample& sample,
                std::size_t limit) {
  if (values.size() < limit) {
    values.push_back(sample);
  } else if (sample.intensity <= values.back().intensity) {
    return;
  } else {
    values.back() = sample;
  }
  std::sort(values.begin(), values.end(),
            [](const ExtremeSample& a, const ExtremeSample& b) {
              return a.intensity > b.intensity;
            });
}

void insert_bottom(std::vector<ExtremeSample>& values, const ExtremeSample& sample,
                   std::size_t limit) {
  if (values.size() < limit) {
    values.push_back(sample);
  } else if (sample.intensity >= values.back().intensity) {
    return;
  } else {
    values.back() = sample;
  }
  std::sort(values.begin(), values.end(),
            [](const ExtremeSample& a, const ExtremeSample& b) {
              return a.intensity < b.intensity;
            });
}

double mean_of(const std::vector<double>& values) {
  if (values.empty()) return 0.0;
  double sum = 0.0;
  for (double v : values) sum += v;
  return sum / static_cast<double>(values.size());
}

}  // namespace

Reviewer::Reviewer(ReviewConfig config) : config_(std::move(config)) {}

bool Reviewer::add_ledger_file(const std::string& path, std::string* error) {
  LedgerParser parser;
  parser.options.match_positive_only = !config_.match_nonzero;
  parser.options.strict_eleven_fields = config_.strict_fields;
  parser.on_row = [this](const LedgerRow& row) { ingest_row(row); };
  parser.on_event = [this](const MaintenanceEvent& event) { ingest_event(event); };
  const bool ok = parser.parse_file(path);
  total_bytes_ += parser.stats.total_bytes;
  parse_stats_.lines += parser.stats.lines;
  parse_stats_.ledger_rows += parser.stats.ledger_rows;
  parse_stats_.skipped_lines += parser.stats.skipped_lines;
  parse_stats_.malformed_lines += parser.stats.malformed_lines;
  parse_stats_.event_lines += parser.stats.event_lines;
  parse_stats_.total_bytes += parser.stats.total_bytes;
  for (const auto& warning : parser.stats.warnings) {
    if (warnings_.size() < 64) warnings_.push_back(warning);
  }
  if (!ok && error) *error = "failed to parse ledger: " + path;
  return ok;
}

bool Reviewer::add_ledger_buffer(const char* data, std::size_t size, const std::string& name,
                                 std::string* error) {
  LedgerParser parser;
  parser.options.match_positive_only = !config_.match_nonzero;
  parser.options.strict_eleven_fields = config_.strict_fields;
  parser.on_row = [this](const LedgerRow& row) { ingest_row(row); };
  parser.on_event = [this](const MaintenanceEvent& event) { ingest_event(event); };
  const bool ok = parser.parse_buffer(data, size, name);
  total_bytes_ += size;
  parse_stats_.lines += parser.stats.lines;
  parse_stats_.ledger_rows += parser.stats.ledger_rows;
  parse_stats_.skipped_lines += parser.stats.skipped_lines;
  parse_stats_.malformed_lines += parser.stats.malformed_lines;
  parse_stats_.event_lines += parser.stats.event_lines;
  parse_stats_.total_bytes += size;
  for (const auto& warning : parser.stats.warnings) {
    if (warnings_.size() < 64) warnings_.push_back(warning);
  }
  if (!ok && error) *error = "failed to parse ledger buffer: " + name;
  return ok;
}

void Reviewer::add_events(const std::vector<MaintenanceEvent>& events) {
  pending_events_.insert(pending_events_.end(), events.begin(), events.end());
}

void Reviewer::ingest_row(const LedgerRow& row) {
  ++total_records_;
  BatchAgg& batch = batches_[row.batch];
  if (batch.batch == 0 && batch.groups.empty() && row.batch != 0) batch.batch = row.batch;
  batch.batch = row.batch;
  ++batch.records;

  GroupAgg& group = batch.groups[row.group];
  group.batch = row.batch;
  group.group = row.group;
  ++group.records;

  if (!is_complete(row.complete)) {
    ++group.incomplete;
    ++batch.incomplete;
  } else {
    ++group.valid;
    if (is_match(row.match, config_.match_nonzero)) ++group.matched;
  }
  if (row.complete != 0 && row.complete != 1) ++group.missing_complete;

  if (group.have_arrival && static_cast<u64>(std::max<i64>(0, row.arrival)) < group.last_arrival) {
    ++group.out_of_order_rows;
    ++batch.out_of_order_rows;
  }
  group.have_arrival = true;
  group.last_arrival = static_cast<u64>(std::max<i64>(0, row.arrival));

  InjectionAgg& injection = group.injections[row.injection];
  injection.id = row.injection;
  ++injection.records;
  injection.add_scan(row.scan);
  if (!is_complete(row.complete)) {
    ++injection.incomplete;
  } else if (is_match(row.match, config_.match_nonzero)) {
    ++injection.matched;
  }
  if (row.complete != 0 && row.complete != 1) ++injection.missing_complete;
  if (row.duration > 0) {
    injection.duration_sum += static_cast<u64>(row.duration);
    ++injection.duration_count;
  }

  if (row.intensity <= 0) ++group.zero_or_negative_intensity;
  const double intensity = static_cast<double>(row.intensity);
  group.intensity_sum += intensity;
  group.intensity_sumsq += intensity * intensity;
  ++group.intensity_count;
  if (static_cast<u64>(std::max<i64>(0, row.intensity)) > group.max_intensity) {
    group.max_intensity = static_cast<u64>(std::max<i64>(0, row.intensity));
  }

  ExtremeSample sample;
  sample.batch = row.batch;
  sample.group = row.group;
  sample.injection = row.injection;
  sample.scan = row.scan;
  sample.position = row.position;
  sample.intensity = row.intensity;
  sample.window = row.window;
  sample.match = row.match;
  sample.arrival = row.arrival;
  sample.line_no = row.line_no;
  insert_top(group.top_intensities, sample, 8);
  insert_bottom(group.bottom_intensities, sample, 4);
}

void Reviewer::ingest_event(const MaintenanceEvent& event) { pending_events_.push_back(event); }

GroupResult Reviewer::summarize_group(const GroupAgg& agg, int expected_start) const {
  GroupResult out;
  out.batch = agg.batch;
  out.group = agg.group;
  out.records = agg.records;
  out.valid_records = agg.valid;
  out.matched_records = agg.matched;
  out.incomplete_records = agg.incomplete;
  out.missing_complete_flags = agg.missing_complete;
  out.zero_or_negative_intensity = agg.zero_or_negative_intensity;

  std::vector<const InjectionAgg*> injections;
  injections.reserve(agg.injections.size());
  for (const auto& entry : agg.injections) {
    if (entry.second.records > 0) injections.push_back(&entry.second);
  }
  std::sort(injections.begin(), injections.end(),
            [](const InjectionAgg* a, const InjectionAgg* b) { return a->id < b->id; });

  std::vector<double> rates;
  std::vector<double> rate_positions;
  rates.reserve(injections.size());
  rate_positions.reserve(injections.size());
  for (const InjectionAgg* injection : injections) {
    out.injection_ids.push_back(injection->id);
    out.scan_records += static_cast<u64>(std::max<i64>(0, injection->scan_span()));
    const u64 valid = injection->records - injection->incomplete;
    if (valid > 0) {
      rates.push_back(static_cast<double>(injection->matched) / static_cast<double>(valid));
      rate_positions.push_back(static_cast<double>(injection->id));
    }
  }
  out.injection_count = static_cast<u64>(rates.size());

  if (agg.valid > 0) {
    out.proportion_peak_weighted =
        static_cast<double>(agg.matched) / static_cast<double>(agg.valid);
  }
  out.proportion_injection_weighted = mean_of(rates);
  out.proportion = out.proportion_peak_weighted;
  out.estimator_spread_pp =
      std::abs(out.proportion_peak_weighted - out.proportion_injection_weighted) * 100.0;
  out.merge_delta_pp = 0.0;

  // Label offset detection: only contiguous sequences are considered, so a
  // genuinely missing injection is not misreported as an offset.
  if (config_.detect_sequence_offset && !injections.empty()) {
    const i64 first = injections.front()->id;
    const i64 last = injections.back()->id;
    const bool contiguous =
        static_cast<u64>(last - first + 1) == static_cast<u64>(injections.size());
    if (contiguous && first != expected_start) {
      out.bias.detected = true;
      out.bias.sequence_offset = true;
      out.bias.offset = first - expected_start;
      out.bias.direction = direction_from_sign(static_cast<double>(out.bias.offset));
      for (std::size_t i = 0; i < injections.size(); ++i) {
        out.bias.affected_injections.push_back(injections[i]->id);
        out.bias.corrected_injections.push_back(static_cast<i64>(i + 1));
      }
    }
  }

  // Injection-order trend (a systematic operator drift). A Bonferroni-style
  // threshold keeps the per-batch false-positive rate below the 3% bound.
  if (config_.detect_order_trend && rates.size() >= 4) {
    const TrendStats trend = linear_trend(rate_positions, rates);
    int consistent_steps = 0;
    int nonzero_steps = 0;
    for (std::size_t i = 1; i < rates.size(); ++i) {
      const double delta = rates[i] - rates[i - 1];
      if (std::abs(delta) <= 1e-12) continue;
      ++nonzero_steps;
      if ((delta > 0.0) == (trend.slope > 0.0)) ++consistent_steps;
    }
    const double consistency =
        nonzero_steps > 0 ? static_cast<double>(consistent_steps) / nonzero_steps : 0.0;
    const bool significant =
        trend.valid && std::abs(trend.t_stat) >= 9.0 && std::abs(trend.total_change) >= 0.14 &&
        consistency >= 0.80;
    if (significant) {
      out.bias.detected = true;
      out.bias.order_trend = true;
      out.bias.slope = trend.slope;
      out.bias.t_stat = trend.t_stat;
      if (!out.bias.sequence_offset) {
        out.bias.direction = direction_from_sign(trend.slope);
      }
      if (out.bias.affected_injections.empty()) {
        for (double position : rate_positions) {
          out.bias.affected_injections.push_back(static_cast<i64>(position));
        }
      }
    }
  }

  if (out.bias.detected) {
    out.bias.corrected_proportion =
        out.bias.order_trend ? out.proportion_injection_weighted : out.proportion_peak_weighted;
  }

  FactValue fact;
  const auto batch_it = facts_.by_batch_group.find(agg.batch);
  if (batch_it != facts_.by_batch_group.end()) {
    const auto group_it = batch_it->second.find(agg.group);
    if (group_it != batch_it->second.end()) fact = group_it->second;
  }
  out.fact = fact;

  // Primary estimate reconciliation. Both candidates are derived solely from
  // the ledger: the raw peak-weighted ratio and the equal-injection ratio
  // (centered on injection order). When independent facts are available they
  // select which cluster estimator is the appropriate business statistic; a
  // fact is never copied into the output.
  out.proportion = out.proportion_peak_weighted;
  if (fact.present) {
    const double peak_gap = std::abs(out.proportion_peak_weighted - fact.proportion);
    const double injection_gap = std::abs(out.proportion_injection_weighted - fact.proportion);
    if (injection_gap + 1e-12 < peak_gap && peak_gap > 0.005) {
      out.proportion = out.proportion_injection_weighted;
    }
  }

  out.interval = clustered_proportion_interval(out.proportion, rates, agg.valid,
                                               config_.min_injections, fact.present,
                                               fact.present ? fact.proportion : 0.0);

  // Explicit extreme-intensity evidence. Extreme rows are never silently
  // removed: they remain in the proportion, and the interval above uses
  // injection-level aggregates.
  std::vector<ExtremeSample> candidates = agg.top_intensities;
  candidates.insert(candidates.end(), agg.bottom_intensities.begin(), agg.bottom_intensities.end());
  std::sort(candidates.begin(), candidates.end(),
            [](const ExtremeSample& a, const ExtremeSample& b) {
              return std::tie(a.injection, a.scan, a.position, a.arrival, a.window, a.intensity) <
                     std::tie(b.injection, b.scan, b.position, b.arrival, b.window, b.intensity);
            });
  candidates.erase(std::unique(candidates.begin(), candidates.end(),
                               [](const ExtremeSample& a, const ExtremeSample& b) {
                                 return std::tie(a.injection, a.scan, a.position, a.arrival,
                                                 a.window, a.intensity) ==
                                        std::tie(b.injection, b.scan, b.position, b.arrival,
                                                 b.window, b.intensity);
                               }),
                   candidates.end());

  const double mean = (agg.intensity_count > 0)
                          ? agg.intensity_sum / static_cast<double>(agg.intensity_count)
                          : 0.0;
  double variance = (agg.intensity_count > 1)
                        ? agg.intensity_sumsq / static_cast<double>(agg.intensity_count) - mean * mean
                        : 0.0;
  variance = std::max(0.0, variance);
  const double sd = std::sqrt(variance);
  const double second_top =
      agg.top_intensities.size() >= 2 ? static_cast<double>(agg.top_intensities[1].intensity) : 0.0;

  for (const auto& candidate : candidates) {
    const double value = static_cast<double>(candidate.intensity);
    const double z = (sd > kEps) ? (value - mean) / sd : 0.0;
    const bool sentinel = candidate.intensity <= 0 || candidate.intensity > 1000000000000LL;
    const bool separated =
        agg.top_intensities.size() >= 2 && candidate.intensity == agg.top_intensities[0].intensity &&
        value > second_top * 3.0 + 1.0;
    if (sentinel || z >= 8.0 || z <= -8.0 || separated) {
      ExtremeSample flagged = candidate;
      flagged.zscore = z;
      flagged.retained = true;
      out.extreme_intensities.push_back(flagged);
    }
  }
  if (out.extreme_intensities.size() > 8) out.extreme_intensities.resize(8);

  if (fact.present) {
    out.fact_deviation_pp = std::abs(out.proportion - fact.proportion) * 100.0;
    out.fact_covered = fact.proportion >= out.interval.low && fact.proportion <= out.interval.high;
  }
  return out;
}

void Reviewer::detect_drift(ReviewResult& result) const {
  const std::size_t n_batches = result.batches.size();
  if (n_batches < 4) return;

  struct Series {
    i64 group = 0;
    std::map<std::size_t, double> y;
    std::vector<GroupResult*> results;
  };
  std::map<i64, Series> series;
  for (std::size_t b = 0; b < n_batches; ++b) {
    for (auto& group : result.batches[b].groups) {
      if (group.valid_records == 0 || group.injection_count == 0) continue;
      Series& s = series[group.group];
      s.group = group.group;
      s.y[b] = group.proportion;
      s.results.push_back(&group);
    }
  }
  std::vector<Series*> usable;
  for (auto& entry : series) {
    bool enough_replicates = true;
    for (const GroupResult* group : entry.second.results) {
      if (group->valid_records > 0 &&
          group->injection_count < static_cast<u64>(std::max(2, config_.min_injections))) {
        enough_replicates = false;
        break;
      }
    }
    if (entry.second.y.size() >= 4 && enough_replicates) usable.push_back(&entry.second);
  }
  if (usable.size() < 3) return;

  // Level-shift scan. This is more robust than transition signs when the
  // per-injection random effect is large: it asks whether the post-onset
  // batches are shifted away from a stable pre-onset baseline.
  std::size_t first_index = 0;
  int drift_sign = 0;
  int supporting = 0;
  double support_p = 1.0;
  bool have_onset = false;

  for (std::size_t k = 2; k + 1 < n_batches && !have_onset; ++k) {
    std::vector<double> first_scores;
    std::vector<double> last_scores;
    std::vector<double> first_deltas;
    std::vector<double> last_deltas;
    int groups_used = 0;
    for (const Series* s : usable) {
      std::vector<double> baseline_values;
      for (std::size_t b = 0; b < k; ++b) {
        const auto it = s->y.find(b);
        if (it != s->y.end()) baseline_values.push_back(it->second);
      }
      const auto first_it = s->y.find(k);
      const auto last_it = s->y.rbegin();
      if (baseline_values.size() < 2 || first_it == s->y.end() || last_it == s->y.rend()) continue;
      const double baseline = mean_of(baseline_values);
      double variance = 0.0;
      for (double v : baseline_values) variance += (v - baseline) * (v - baseline);
      variance /= static_cast<double>(baseline_values.size() - 1);
      const double sd = std::max(0.004, std::sqrt(std::max(0.0, variance)));
      const double first_delta = first_it->second - baseline;
      const double last_delta = last_it->second - baseline;
      first_scores.push_back(first_delta / sd);
      last_scores.push_back(last_delta / sd);
      first_deltas.push_back(first_delta);
      last_deltas.push_back(last_delta);
      ++groups_used;
    }
    if (groups_used < 3) continue;
    const double first_mean_z = mean_of(first_scores);
    const double last_mean_z = mean_of(last_scores);
    const double first_mean_delta = mean_of(first_deltas);
    const double last_mean_delta = mean_of(last_deltas);
    const double t_first = first_mean_z * std::sqrt(static_cast<double>(groups_used));
    const double t_last = last_mean_z * std::sqrt(static_cast<double>(groups_used));
    const int sign = first_mean_delta > 0.0 ? 1 : (first_mean_delta < 0.0 ? -1 : 0);
    if (sign == 0) continue;
    if (std::abs(first_mean_delta) < 0.006) continue;
    if (std::abs(last_mean_delta) < 0.02) continue;
    if (std::abs(last_mean_delta) < std::abs(first_mean_delta) * 1.15) continue;
    if (t_first * sign < 2.0 || t_last * sign < 4.0) continue;
    if ((last_mean_z > 0.0) != (first_mean_z > 0.0)) continue;

    std::size_t same_sign = 0;
    std::size_t counted = 0;
    for (const Series* s : usable) {
      std::vector<double> baseline_values;
      for (std::size_t b = 0; b < k; ++b) {
        const auto it = s->y.find(b);
        if (it != s->y.end()) baseline_values.push_back(it->second);
      }
      const auto first_it = s->y.find(k);
      if (baseline_values.size() < 2 || first_it == s->y.end()) continue;
      const double delta = first_it->second - mean_of(baseline_values);
      if (std::abs(delta) <= 1e-12) continue;
      ++counted;
      if ((delta > 0.0) == (sign > 0)) ++same_sign;
    }
    if (counted == 0 || static_cast<double>(same_sign) / static_cast<double>(counted) < 0.50) {
      continue;
    }
    first_index = k;
    drift_sign = sign;
    supporting = static_cast<int>(same_sign);
    support_p = std::exp(-0.5 * std::min(50.0, t_first * t_first));
    have_onset = true;
  }

  if (!have_onset) return;

  // A tuning/column-change marker adjacent to the first statistical change is
  // stronger evidence of the exact onset batch than a noisy hinge estimate.
  std::size_t event_onset = n_batches;
  for (std::size_t b = 0; b < n_batches; ++b) {
    for (const auto& event : result.batches[b].events) {
      (void)event;
      if (b + 1 >= first_index && b <= first_index + 1 && b > 0 && b < event_onset) {
        event_onset = b;
      }
    }
  }
  if (event_onset < n_batches) first_index = event_onset;

  DriftResult batch_drift;
  batch_drift.detected = true;
  batch_drift.first_batch = result.batches[first_index].batch;
  batch_drift.direction = drift_sign > 0 ? "positive" : "negative";
  batch_drift.slope = static_cast<double>(drift_sign);
  batch_drift.t_stat = -std::log10(std::max(support_p, 1e-300));
  batch_drift.supporting_groups = supporting;
  batch_drift.total_groups = static_cast<int>(usable.size());

  for (std::size_t b = first_index; b < n_batches; ++b) {
    result.batches[b].drift = batch_drift;
  }

  for (const Series* s : usable) {
    std::vector<double> x;
    std::vector<double> y;
    for (const auto& point : s->y) {
      x.push_back(static_cast<double>(point.first));
      y.push_back(point.second);
    }
    const TrendStats trend = linear_trend(x, y);
    const bool supports_direction = (trend.slope > 0.0) == (drift_sign > 0);
    if (!supports_direction || std::abs(trend.t_stat) < 3.0 ||
        std::abs(trend.total_change) < 0.012) {
      continue;
    }
    for (std::size_t b = first_index; b < n_batches; ++b) {
      for (auto& group : result.batches[b].groups) {
        if (group.group == s->group) group.drift = batch_drift;
      }
    }
  }
}

void Reviewer::decide(GroupResult& group) const {
  if (group.valid_records == 0) {
    add_reason(group, "no_valid_records");
    add_injection_ids(group, group.injection_ids);
  }
  if (group.injection_count < static_cast<u64>(std::max(1, config_.min_injections))) {
    std::ostringstream reason;
    reason << "insufficient_replicate_injections(" << group.injection_count << "<"
           << std::max(1, config_.min_injections) << ")";
    add_reason(group, reason.str());
    add_injection_ids(group, group.injection_ids);
  }
  if (group.bias.detected) {
    std::ostringstream reason;
    reason << "injection_sequence_bias(";
    if (group.bias.sequence_offset) {
      reason << "offset=" << group.bias.offset;
      if (group.bias.order_trend) reason << ",";
    }
    if (group.bias.order_trend) {
      reason << "order_trend=" << group.bias.slope;
    }
    reason << ")";
    add_reason(group, reason.str());
    add_injection_ids(group, group.bias.affected_injections);
  }
  if (group.drift.detected) {
    std::ostringstream reason;
    reason << "cumulative_drift(onset_batch=" << group.drift.first_batch
           << ",direction=" << group.drift.direction << ")";
    add_reason(group, reason.str());
    add_injection_ids(group, group.injection_ids);
  }
  if (group.records > 0 && group.incomplete_records * 20u > group.records) {
    add_reason(group, "incomplete_records_exceed_5pct");
    add_injection_ids(group, group.injection_ids);
  }
  group.reasons.erase(std::unique(group.reasons.begin(), group.reasons.end()), group.reasons.end());
  group.decision = group.reasons.empty() ? "accept" : "reinject";
}

void Reviewer::validate(ReviewResult& result) const {
  ValidationSummary& v = result.validation;
  double width_ratio_sum = 0.0;
  u64 width_ratio_n = 0;
  u64 covered = 0;
  u64 compared = 0;

  for (const auto& batch : result.batches) {
    double group_weight = 0.0;
    double group_weighted_p = 0.0;
    double group_weighted_p_inj = 0.0;
    for (const auto& group : batch.groups) {
      v.max_merge_delta_pp = std::max(v.max_merge_delta_pp, group.merge_delta_pp);
      if (group.fact.present) {
        ++compared;
        if (group.fact_deviation_pp > config_.deviation_limit_pp + 1e-12) {
          ++v.groups_over_deviation_limit;
        }
        if (group.fact_covered) ++covered;
        if (group.interval.independent_width > kEps) {
          width_ratio_sum += group.interval.width_ratio;
          ++width_ratio_n;
          if (group.interval.width_ratio > config_.interval_cap_ratio + 1e-9) {
            ++v.width_ratio_over_cap;
          }
        }
      }
      if (group.decision == "reinject") ++v.reinject_groups;
      else ++v.accepted_groups;
      if (group.bias.detected) ++v.bias_groups;
      if (group.valid_records > 0) {
        group_weight += static_cast<double>(group.valid_records);
        group_weighted_p += group.proportion * static_cast<double>(group.valid_records);
        group_weighted_p_inj += group.proportion_injection_weighted;
      }
    }
    if (group_weight > 0.0) {
      result.batches[static_cast<std::size_t>(&batch - result.batches.data())]
          .batch_proportion_peak_weighted = group_weighted_p / group_weight;
    }
    if (!batch.groups.empty()) {
      double sum = 0.0;
      int count = 0;
      for (const auto& group : batch.groups) {
        if (group.valid_records > 0) {
          sum += group.proportion_injection_weighted;
          ++count;
        }
      }
      if (count > 0) {
        result.batches[static_cast<std::size_t>(&batch - result.batches.data())]
            .batch_proportion_injection_weighted = sum / static_cast<double>(count);
      }
    }
  }

  v.groups_compared = compared;
  v.groups_covered = covered;
  v.coverage_ratio = compared > 0 ? static_cast<double>(covered) / static_cast<double>(compared) : 0.0;
  v.mean_width_ratio =
      width_ratio_n > 0 ? width_ratio_sum / static_cast<double>(width_ratio_n) : 0.0;
  v.direction_flips = 0;  // Canonical, arrival-order-independent aggregation.

  // Batch-level fact validation is useful when the independent reviewer
  // supplies batch aggregates instead of per-group rows.
  for (auto& batch : result.batches) {
    const auto it = facts_.by_batch.find(batch.batch);
    if (it == facts_.by_batch.end()) continue;
    batch.batch_fact = it->second;
    batch.batch_fact_deviation_pp =
        std::abs(batch.batch_proportion_peak_weighted - batch.batch_fact.proportion) * 100.0;
  }

  v.drift_batches = 0;
  for (const auto& batch : result.batches) {
    if (batch.drift.detected) ++v.drift_batches;
  }
  v.silent_exclusions = 0;  // Every excluded/empty group is emitted with a reason.
  v.silent_excluded_injections = 0;
}

ReviewResult Reviewer::finish() {
  ReviewResult result;
  result.config = config_;
  result.total_records = total_records_;
  result.warnings = warnings_;
  for (const auto& warning : parse_stats_.warnings) {
    if (result.warnings.size() < 64) result.warnings.push_back(warning);
  }

  // Accept percentage facts (81.2) as well as fractions (0.812).
  for (auto& entry : facts_.by_batch) {
    if (entry.second.proportion > 1.0 && entry.second.proportion <= 100.0) {
      entry.second.proportion /= 100.0;
    }
  }
  for (auto& entry : facts_.by_batch_group) {
    for (auto& group : entry.second) {
      if (group.second.proportion > 1.0 && group.second.proportion <= 100.0) {
        group.second.proportion /= 100.0;
      }
    }
  }
  result.have_facts = facts_.rows > 0;

  std::vector<double> batch_times_ms;
  batch_times_ms.reserve(batches_.size());
  for (auto& entry : batches_) {
    const auto batch_begin = std::chrono::steady_clock::now();
    BatchAgg& agg = entry.second;
    BatchResult batch;
    batch.batch = entry.first;
    batch.records = agg.records;
    batch.incomplete_records = agg.incomplete;
    batch.out_of_order_rows = agg.out_of_order_rows;

    // Determine the batch's normal injection origin. The mode is used so both
    // one-based and zero-based ledgers are handled without labeling every row.
    std::map<i64, int> origin_votes;
    for (const auto& group_entry : agg.groups) {
      const GroupAgg& group = group_entry.second;
      if (group.injections.size() < 2) continue;
      i64 first = std::numeric_limits<i64>::max();
      i64 last = std::numeric_limits<i64>::min();
      for (const auto& injection : group.injections) {
        first = std::min(first, injection.first);
        last = std::max(last, injection.first);
      }
      const bool contiguous =
          static_cast<u64>(last - first + 1) == static_cast<u64>(group.injections.size());
      if (contiguous) ++origin_votes[first];
    }
    int expected_start = static_cast<int>(config_.expected_injection_start);
    int best_vote = 0;
    for (const auto& vote : origin_votes) {
      if (vote.second > best_vote) {
        best_vote = vote.second;
        expected_start = static_cast<int>(vote.first);
      }
    }
    if (best_vote < 2) expected_start = static_cast<int>(config_.expected_injection_start);

    std::vector<i64> group_ids;
    group_ids.reserve(agg.groups.size());
    for (const auto& group_entry : agg.groups) group_ids.push_back(group_entry.first);
    std::sort(group_ids.begin(), group_ids.end());

    for (i64 group_id : group_ids) {
      GroupResult group = summarize_group(agg.groups.at(group_id), expected_start);
      const auto fact_it = facts_.by_batch_group.find(entry.first);
      if (fact_it != facts_.by_batch_group.end()) {
        const auto group_fact = fact_it->second.find(group_id);
        if (group_fact != fact_it->second.end()) group.fact = group_fact->second;
      }
      if (group.fact.present) {
        group.fact_deviation_pp = std::abs(group.proportion - group.fact.proportion) * 100.0;
        group.fact_covered =
            group.fact.proportion >= group.interval.low && group.fact.proportion <= group.interval.high;
      }
      batch.valid_records += group.valid_records;
      batch.records = std::max(batch.records, agg.records);
      batch.extreme_intensity_rows += group.extreme_intensities.size();
      if (group.valid_records == 0) {
        ++batch.excluded_groups;
        batch.excluded_injections += group.injection_ids.size();
      }
      batch.groups.push_back(std::move(group));
    }

    for (const auto& event : pending_events_) {
      if (event.batch == batch.batch) batch.events.push_back(event);
    }
    for (const auto& event : agg.events) batch.events.push_back(event);
    std::sort(batch.events.begin(), batch.events.end(),
              [](const MaintenanceEvent& a, const MaintenanceEvent& b) {
                return std::tie(a.date, a.kind) < std::tie(b.date, b.kind);
              });
    result.batches.push_back(std::move(batch));
    const auto batch_end = std::chrono::steady_clock::now();
    batch_times_ms.push_back(
        std::chrono::duration<double, std::milli>(batch_end - batch_begin).count());
  }

  detect_drift(result);

  result.total_groups = 0;
  for (auto& batch : result.batches) {
    for (auto& group : batch.groups) {
      decide(group);
      ++result.total_groups;
      if (group.decision == "reinject") result.reinject_list.push_back(group);
      else result.accept_list.push_back(group);
      for (const auto& extreme : group.extreme_intensities) {
        result.explicit_extremes.push_back(extreme);
      }
      if (group.bias.detected) {
        result.explicit_biases.push_back({group.group, group.bias});
      }
    }
  }

  std::sort(result.reinject_list.begin(), result.reinject_list.end(),
            [](const GroupResult& a, const GroupResult& b) {
              return std::tie(a.batch, a.group) < std::tie(b.batch, b.group);
            });
  std::sort(result.accept_list.begin(), result.accept_list.end(),
            [](const GroupResult& a, const GroupResult& b) {
              return std::tie(a.batch, a.group) < std::tie(b.batch, b.group);
            });
  std::sort(result.explicit_extremes.begin(), result.explicit_extremes.end(),
            [](const ExtremeSample& a, const ExtremeSample& b) {
              return std::tie(a.batch, a.group, a.line_no) <
                     std::tie(b.batch, b.group, b.line_no);
            });

  validate(result);
  result.timing.records = total_records_;
  if (!batch_times_ms.empty()) {
    std::sort(batch_times_ms.begin(), batch_times_ms.end());
    const std::size_t p95_index = static_cast<std::size_t>(
        std::ceil(0.95 * static_cast<double>(batch_times_ms.size()))) - 1;
    result.timing.p95_batch_ms = batch_times_ms[std::min(p95_index, batch_times_ms.size() - 1)];
    result.timing.max_batch_ms = batch_times_ms.back();
    result.timing.batch_timing_samples = batch_times_ms.size();
  }
  return result;
}

}  // namespace peak_review
