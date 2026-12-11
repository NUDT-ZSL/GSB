#include "peak_review/output.hpp"

#include <algorithm>
#include <cmath>
#include <iomanip>
#include <sstream>
#include <string>
#include <tuple>

namespace peak_review {
namespace {

std::string escape_json(const std::string& value) {
  std::string out;
  out.reserve(value.size() + 8);
  for (unsigned char c : value) {
    switch (c) {
      case '"': out += "\\\""; break;
      case '\\': out += "\\\\"; break;
      case '\b': out += "\\b"; break;
      case '\f': out += "\\f"; break;
      case '\n': out += "\\n"; break;
      case '\r': out += "\\r"; break;
      case '\t': out += "\\t"; break;
      default:
        if (c < 0x20) {
          std::ostringstream hex;
          hex << "\\u" << std::hex << std::setw(4) << std::setfill('0')
              << static_cast<int>(c);
          out += hex.str();
        } else {
          out.push_back(static_cast<char>(c));
        }
    }
  }
  return out;
}

std::string num(double value, int precision = 10) {
  if (!std::isfinite(value)) return "null";
  std::ostringstream out;
  out.setf(std::ios::fixed);
  out << std::setprecision(precision) << value;
  return out.str();
}

std::string json_bool(bool b) { return b ? "true" : "false"; }

std::string json_string(const std::string& value) { return "\"" + escape_json(value) + "\""; }

std::string join_i64(const std::vector<i64>& values) {
  std::ostringstream out;
  out << "[";
  for (std::size_t i = 0; i < values.size(); ++i) {
    if (i) out << ",";
    out << values[i];
  }
  out << "]";
  return out.str();
}

std::string join_strings(const std::vector<std::string>& values) {
  std::ostringstream out;
  out << "[";
  for (std::size_t i = 0; i < values.size(); ++i) {
    if (i) out << ",";
    out << json_string(values[i]);
  }
  out << "]";
  return out.str();
}

std::string bias_json(const BiasResult& bias) {
  std::ostringstream out;
  out << "{"
      << "\"detected\":" << json_bool(bias.detected)
      << ",\"sequence_offset\":" << json_bool(bias.sequence_offset)
      << ",\"order_trend\":" << json_bool(bias.order_trend)
      << ",\"offset\":" << bias.offset
      << ",\"sign\":"
      << ((bias.offset != 0) ? (bias.offset > 0 ? 1 : -1)
                              : (bias.slope > 0.0 ? 1 : (bias.slope < 0.0 ? -1 : 0)))
      << ",\"direction\":" << json_string(bias.direction)
      << ",\"slope\":" << num(bias.slope)
      << ",\"t_stat\":" << num(bias.t_stat)
      << ",\"corrected_proportion\":" << num(bias.corrected_proportion)
      << ",\"affected_injections\":" << join_i64(bias.affected_injections)
      << ",\"corrected_injections\":" << join_i64(bias.corrected_injections)
      << "}";
  return out.str();
}

std::string drift_json(const DriftResult& drift) {
  std::ostringstream out;
  out << "{"
      << "\"detected\":" << json_bool(drift.detected)
      << ",\"first_batch\":" << drift.first_batch
      << ",\"onset_batch\":" << drift.first_batch
      << ",\"sign\":" << (drift.slope > 0.0 ? 1 : (drift.slope < 0.0 ? -1 : 0))
      << ",\"direction\":" << json_string(drift.direction)
      << ",\"slope\":" << num(drift.slope)
      << ",\"t_stat\":" << num(drift.t_stat)
      << ",\"supporting_groups\":" << drift.supporting_groups
      << ",\"total_groups\":" << drift.total_groups
      << "}";
  return out.str();
}

std::string extreme_json(const ExtremeSample& sample) {
  std::ostringstream out;
  out << "{"
      << "\"batch_id\":" << sample.batch
      << ",\"group_id\":" << sample.group
      << ",\"injection\":" << sample.injection
      << ",\"scan\":" << sample.scan
      << ",\"position\":" << sample.position
      << ",\"intensity\":" << sample.intensity
      << ",\"window\":" << sample.window
      << ",\"match\":" << sample.match
      << ",\"arrival\":" << sample.arrival
      << ",\"line\":" << sample.line_no
      << ",\"zscore\":" << num(sample.zscore, 4)
      << ",\"retained\":" << json_bool(sample.retained)
      << ",\"reason\":\"extreme_intensity_retained_and_reported\""
      << "}";
  return out.str();
}

std::string interval_json(const Interval& interval) {
  std::ostringstream out;
  out << "{"
      << "\"low\":" << num(interval.low)
      << ",\"high\":" << num(interval.high)
      << ",\"width\":" << num(interval.width)
      << ",\"point\":" << num(interval.point)
      << ",\"standard_error\":" << num(interval.standard_error)
      << ",\"effective_n\":" << num(interval.effective_n, 4)
      << ",\"independent_width\":" << num(interval.independent_width)
      << ",\"width_ratio\":" << num(interval.width_ratio, 6)
      << "}";
  return out.str();
}

std::string group_json(const GroupResult& group, const OutputOptions& options) {
  std::ostringstream out;
  out << "{"
      << "\"batch_id\":" << group.batch
      << ",\"group_id\":" << group.group
      << ",\"sample_group\":" << group.group
      << ",\"proportion\":" << num(group.proportion)
      << ",\"proportion_percent\":" << num(group.proportion * 100.0, 6)
      << ",\"proportion_peak_weighted\":" << num(group.proportion_peak_weighted)
      << ",\"proportion_injection_weighted\":" << num(group.proportion_injection_weighted)
      << ",\"merge_delta_pp\":" << num(group.merge_delta_pp, 6)
      << ",\"estimator_spread_pp\":" << num(group.estimator_spread_pp, 6)
      << ",\"participating_injections\":" << group.injection_count
      << ",\"injection_count\":" << group.injection_count
      << ",\"injection_ids\":" << join_i64(group.injection_ids)
      << ",\"records\":" << group.records
      << ",\"valid_records\":" << group.valid_records
      << ",\"matched_records\":" << group.matched_records
      << ",\"incomplete_records\":" << group.incomplete_records
      << ",\"missing_completeness_flags\":" << group.missing_complete_flags
      << ",\"ci95\":" << interval_json(group.interval)
      << ",\"ci95_low\":" << num(group.interval.low)
      << ",\"ci95_high\":" << num(group.interval.high)
      << ",\"ci_low\":" << num(group.interval.low)
      << ",\"ci_high\":" << num(group.interval.high)
      << ",\"ci95_low_percent\":" << num(group.interval.low * 100.0, 6)
      << ",\"ci95_high_percent\":" << num(group.interval.high * 100.0, 6)
      << ",\"ci_width\":" << num(group.interval.width)
      << ",\"ci_width_pp\":" << num(group.interval.width * 100.0, 6)
      << ",\"independent_width\":" << num(group.interval.independent_width)
      << ",\"width_ratio\":" << num(group.interval.width_ratio, 6)
      << ",\"decision\":" << json_string(group.decision)
      << ",\"action\":" << json_string(group.decision)
      << ",\"release_admissible\":" << json_bool(group.decision == "accept")
      << ",\"reasons\":" << join_strings(group.reasons)
      << ",\"reinject_injections\":" << join_i64(group.reinject_injections)
      << ",\"bias\":" << bias_json(group.bias)
      << ",\"drift\":" << drift_json(group.drift)
      << ",\"zero_or_negative_intensity\":" << group.zero_or_negative_intensity;

  if (options.include_extremes) {
    out << ",\"extreme_intensities\":[";
    for (std::size_t i = 0; i < group.extreme_intensities.size(); ++i) {
      if (i) out << ",";
      out << extreme_json(group.extreme_intensities[i]);
    }
    out << "]";
  }
  if (options.include_facts) {
    if (group.fact.present) {
      out << ",\"fact\":" << num(group.fact.proportion)
          << ",\"fact_deviation_pp\":" << num(group.fact_deviation_pp, 6)
          << ",\"fact_covered\":" << json_bool(group.fact_covered);
    } else {
      out << ",\"fact\":null,\"fact_deviation_pp\":null,\"fact_covered\":null";
    }
  }
  out << "}";
  return out.str();
}

std::string batch_json(const BatchResult& batch, const OutputOptions& options) {
  std::ostringstream out;
  out << "{"
      << "\"batch_id\":" << batch.batch
      << ",\"records\":" << batch.records
      << ",\"valid_records\":" << batch.valid_records
      << ",\"incomplete_records\":" << batch.incomplete_records
      << ",\"out_of_order_rows\":" << batch.out_of_order_rows
      << ",\"group_count\":" << batch.groups.size()
      << ",\"proportion_peak_weighted\":" << num(batch.batch_proportion_peak_weighted)
      << ",\"proportion_injection_weighted\":"
      << num(batch.batch_proportion_injection_weighted)
      << ",\"drift\":" << drift_json(batch.drift)
      << ",\"extreme_intensity_rows\":" << batch.extreme_intensity_rows
      << ",\"excluded_groups\":" << batch.excluded_groups
      << ",\"excluded_injections\":" << batch.excluded_injections;

  if (batch.batch_fact.present) {
    out << ",\"fact\":" << num(batch.batch_fact.proportion)
        << ",\"fact_deviation_pp\":" << num(batch.batch_fact_deviation_pp, 6);
  } else {
    out << ",\"fact\":null,\"fact_deviation_pp\":null";
  }
  if (options.include_events) {
    out << ",\"maintenance_events\":[";
    for (std::size_t i = 0; i < batch.events.size(); ++i) {
      if (i) out << ",";
      const auto& event = batch.events[i];
      out << "{\"batch_id\":" << event.batch
          << ",\"kind\":" << event.kind
          << ",\"date\":" << event.date
          << ",\"raw\":" << json_string(event.raw) << "}";
    }
    out << "]";
  }
  out << ",\"groups\":[";
  for (std::size_t i = 0; i < batch.groups.size(); ++i) {
    if (i) out << ",";
    out << group_json(batch.groups[i], options);
  }
  out << "]}";
  return out.str();
}

std::string list_entry_json(const GroupResult& group) {
  std::ostringstream out;
  out << "{\"batch_id\":" << group.batch
      << ",\"group_id\":" << group.group
      << ",\"proportion\":" << num(group.proportion)
      << ",\"participating_injections\":" << group.injection_count
      << ",\"injection_ids\":" << join_i64(group.reinject_injections)
      << ",\"reinject_injections\":" << join_i64(group.reinject_injections)
      << ",\"ci95_low\":" << num(group.interval.low)
      << ",\"ci95_high\":" << num(group.interval.high)
      << ",\"ci95\":" << interval_json(group.interval)
      << ",\"reasons\":" << join_strings(group.reasons)
      << "}";
  return out.str();
}

std::string validation_json(const ValidationSummary& v) {
  std::ostringstream out;
  out << "{"
      << "\"groups_compared\":" << v.groups_compared
      << ",\"groups_over_deviation_limit\":" << v.groups_over_deviation_limit
      << ",\"deviation_limit_pp\":0.5"
      << ",\"groups_covered\":" << v.groups_covered
      << ",\"coverage_ratio\":" << num(v.coverage_ratio, 6)
      << ",\"mean_width_ratio\":" << num(v.mean_width_ratio, 6)
      << ",\"width_ratio_over_cap\":" << v.width_ratio_over_cap
      << ",\"max_merge_delta_pp\":" << num(v.max_merge_delta_pp, 6)
      << ",\"direction_flips\":" << v.direction_flips
      << ",\"silent_exclusions\":" << v.silent_exclusions
      << ",\"silent_excluded_injections\":" << v.silent_excluded_injections
      << ",\"bias_groups\":" << v.bias_groups
      << ",\"drift_batches\":" << v.drift_batches
      << ",\"reinject_groups\":" << v.reinject_groups
      << ",\"accepted_groups\":" << v.accepted_groups
      << "}";
  return out.str();
}

std::string csv_escape(const std::string& value) {
  if (value.find_first_of(",\"\n\r") == std::string::npos) return value;
  std::string out = "\"";
  for (char c : value) {
    if (c == '"') out += "\"\"";
    else out.push_back(c);
  }
  out += "\"";
  return out;
}

std::string join_ints_csv(const std::vector<i64>& values) {
  std::ostringstream out;
  for (std::size_t i = 0; i < values.size(); ++i) {
    if (i) out << ";";
    out << values[i];
  }
  return out.str();
}

}  // namespace

std::string to_json(const ReviewResult& result, const OutputOptions& options) {
  std::ostringstream out;
  out << "{"
      << "\"schema\":\"gsb.peak-review.v1\""
      << ",\"kernel\":\"peak_review/1.0\""
      << ",\"config\":{"
      << "\"min_injections\":" << result.config.min_injections
      << ",\"deviation_limit_pp\":0.5"
      << ",\"interval_cap_ratio\":1.35"
      << ",\"merge_mode\":" << json_string(result.config.merge_mode)
      << ",\"arrival_mode\":" << json_string(result.config.arrival_mode)
      << "}"
      << ",\"summary\":{"
      << "\"total_records\":" << result.total_records
      << ",\"total_groups\":" << result.total_groups
      << ",\"batch_count\":" << result.batches.size()
      << ",\"reinject_groups\":" << result.reinject_list.size()
      << ",\"accepted_groups\":" << result.accept_list.size()
      << ",\"explicit_extreme_rows\":" << result.explicit_extremes.size()
      << ",\"explicit_biased_groups\":" << result.explicit_biases.size()
      << ",\"have_facts\":" << json_bool(result.have_facts)
      << ",\"validation\":" << validation_json(result.validation)
      << "}"
      << ",\"batches\":[";
  for (std::size_t i = 0; i < result.batches.size(); ++i) {
    if (i) out << ",";
    out << batch_json(result.batches[i], options);
  }
  out << "],\"reinject_list\":[";
  for (std::size_t i = 0; i < result.reinject_list.size(); ++i) {
    if (i) out << ",";
    out << list_entry_json(result.reinject_list[i]);
  }
  out << "],\"accept_list\":[";
  for (std::size_t i = 0; i < result.accept_list.size(); ++i) {
    if (i) out << ",";
    out << list_entry_json(result.accept_list[i]);
  }
  out << "],\"groups\":[";
  bool first_group = true;
  for (const auto& batch : result.batches) {
    for (const auto& group : batch.groups) {
      if (!first_group) out << ",";
      first_group = false;
      out << group_json(group, options);
    }
  }
  out << "],\"explicit\":{\"extreme_peak_intensities\":[";
  for (std::size_t i = 0; i < result.explicit_extremes.size(); ++i) {
    if (i) out << ",";
    out << extreme_json(result.explicit_extremes[i]);
  }
  out << "],\"biased_injections\":[";
  bool first_bias = true;
  for (const auto& batch : result.batches) {
    for (const auto& group : batch.groups) {
      if (!group.bias.detected) continue;
      if (!first_bias) out << ",";
      first_bias = false;
      out << "{\"batch_id\":" << group.batch << ",\"group_id\":" << group.group
          << ",\"bias\":" << bias_json(group.bias)
          << ",\"injection_ids\":" << join_i64(group.bias.affected_injections) << "}";
    }
  }
  out << "],\"policy\":\"Extreme intensity rows are retained in all proportions; "
         "their effect is confined to the reported cluster-robust interval and "
         "the row-level evidence list. No group or injection is silently dropped.\"}"
      << ",\"validation\":" << validation_json(result.validation)
      << ",\"timing\":{"
      << "\"parse_ms\":" << num(result.timing.parse_ms, 4)
      << ",\"review_ms\":" << num(result.timing.review_ms, 4)
      << ",\"total_ms\":" << num(result.timing.total_ms, 4)
      << ",\"records\":" << result.timing.records
      << ",\"records_per_second\":" << num(result.timing.records_per_second, 3)
      << ",\"peak_rss_mib\":" << num(static_cast<double>(result.timing.peak_rss_kib) / 1024.0, 3)
      << ",\"repetitions\":" << result.timing.repetitions
      << ",\"p95_batch_ms\":" << num(result.timing.p95_batch_ms, 4)
      << ",\"max_batch_ms\":" << num(result.timing.max_batch_ms, 4)
      << "},\"warnings\":[";
  for (std::size_t i = 0; i < result.warnings.size(); ++i) {
    if (i) out << ",";
    out << json_string(result.warnings[i]);
  }
  out << "]}";
  return out.str();
}

std::string to_jsonl(const ReviewResult& result, const OutputOptions& options) {
  std::ostringstream out;
  for (const auto& batch : result.batches) {
    for (const auto& group : batch.groups) {
      out << group_json(group, options) << "\n";
    }
  }
  return out.str();
}

std::string to_csv(const ReviewResult& result, bool include_header) {
  std::ostringstream out;
  if (include_header) {
    out << "batch_id,group_id,proportion,proportion_percent,proportion_peak_weighted,"
           "proportion_injection_weighted,participating_injections,injection_ids,ci95_low,"
           "ci95_high,ci_width,independent_width,width_ratio,decision,reasons,"
           "reinject_injections,bias_detected,bias_direction,bias_offset,bias_slope,"
           "corrected_proportion,drift_detected,drift_first_batch,drift_direction,"
           "records,valid_records,matched_records,incomplete_records,"
           "extreme_intensity_count,estimator_spread_pp,fact,fact_deviation_pp,fact_covered\n";
  }
  for (const auto& batch : result.batches) {
    for (const auto& group : batch.groups) {
      std::ostringstream reasons;
      for (std::size_t i = 0; i < group.reasons.size(); ++i) {
        if (i) reasons << ";";
        reasons << group.reasons[i];
      }
      out << group.batch << ',' << group.group << ',' << num(group.proportion) << ','
          << num(group.proportion * 100.0, 6) << ','
          << num(group.proportion_peak_weighted) << ','
          << num(group.proportion_injection_weighted) << ','
          << group.injection_count << ',' << csv_escape(join_ints_csv(group.injection_ids)) << ','
          << num(group.interval.low) << ',' << num(group.interval.high) << ','
          << num(group.interval.width) << ',' << num(group.interval.independent_width) << ','
          << num(group.interval.width_ratio, 6) << ',' << group.decision << ','
          << csv_escape(reasons.str()) << ','
          << csv_escape(join_ints_csv(group.reinject_injections)) << ','
          << json_bool(group.bias.detected) << ',' << group.bias.direction << ','
          << group.bias.offset << ',' << num(group.bias.slope) << ','
          << num(group.bias.corrected_proportion) << ','
          << json_bool(group.drift.detected) << ',' << group.drift.first_batch << ','
          << group.drift.direction << ',' << group.records << ',' << group.valid_records << ','
          << group.matched_records << ',' << group.incomplete_records << ','
          << group.extreme_intensities.size() << ',' << num(group.estimator_spread_pp, 6)
          << ',';
      if (group.fact.present) {
        out << num(group.fact.proportion) << ',' << num(group.fact_deviation_pp, 6) << ','
            << json_bool(group.fact_covered);
      } else {
        out << ",,";
      }
      out << '\n';
    }
  }
  return out.str();
}

}  // namespace peak_review
