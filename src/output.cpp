#include "phyto/output.hpp"

#include <cmath>
#include <cstdio>
#include <iomanip>
#include <sstream>

namespace phyto {
namespace {

std::string json_escape(const std::string& value) {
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
          char buffer[8];
          std::snprintf(buffer, sizeof(buffer), "\\u%04x", static_cast<unsigned>(c));
          out += buffer;
        } else {
          out.push_back(static_cast<char>(c));
        }
    }
  }
  return out;
}

std::string quote(const std::string& value) {
  return "\"" + json_escape(value) + "\"";
}

std::string number(double value, int digits = 12) {
  if (!std::isfinite(value)) return "null";
  char buffer[96];
  std::snprintf(buffer, sizeof(buffer), "%.*f", digits, value);
  return buffer;
}

std::string json_string_array(const std::vector<std::string>& values) {
  std::ostringstream out;
  out << '[';
  for (std::size_t i = 0; i < values.size(); ++i) {
    if (i) out << ',';
    out << quote(values[i]);
  }
  out << ']';
  return out.str();
}

std::string flag(bool value) {
  return value ? "true" : "false";
}

std::string digest_hex(u64 value) {
  char buffer[32];
  std::snprintf(buffer, sizeof(buffer), "%016llx",
                static_cast<unsigned long long>(value));
  return buffer;
}

std::string participating_digest(const DiagnosisResult& result) {
  return "sum:" + digest_hex(result.digest_sum) + "/xor:" + digest_hex(result.digest_xor);
}

std::string duplicate_digest(const DiagnosisResult& result) {
  return "sum:" + digest_hex(result.duplicate_digest_sum) + "/xor:" +
         digest_hex(result.duplicate_digest_xor);
}

void write_drift_causes(std::ostringstream& out, const std::vector<DriftCause>& causes) {
  out << '[';
  for (std::size_t i = 0; i < causes.size(); ++i) {
    if (i) out << ',';
    const auto& cause = causes[i];
    out << "{\"cause\":" << quote(cause.cause)
        << ",\"action\":" << quote(cause.action)
        << ",\"records\":" << cause.records
        << ",\"voyages\":" << json_string_array(cause.voyages)
        << ",\"evidence\":" << quote(cause.evidence)
        << ",\"decision_consistent\":" << flag(cause.decision_consistent) << '}';
  }
  out << ']';
}

void write_interval(std::ostringstream& out, const Interval& interval) {
  out << "{\"level\":0.95"
      << ",\"low\":" << number(interval.low)
      << ",\"high\":" << number(interval.high)
      << ",\"width\":" << number(interval.width)
      << ",\"effective_n\":" << number(interval.effective_n, 6)
      << ",\"design_effect\":" << number(interval.design_effect, 6) << '}';
}

void write_category(std::ostringstream& out, const CategoryEstimate& category) {
  out << "{\"category\":" << quote(category.category)
      << ",\"count\":" << category.count
      << ",\"included_records\":" << category.included_records
      << ",\"duplicate_records\":" << category.duplicate_records
      << ",\"missing_records\":" << category.missing_records
      << ",\"imputed_records\":" << category.imputed_records
      << ",\"boundary_records\":" << category.boundary_records
      << ",\"extreme_records\":" << category.extreme_records
      << ",\"numerator_weight\":" << quote(i128_to_decimal(category.numerator_weight, 9))
      << ",\"denominator_weight\":" << quote(i128_to_decimal(category.denominator_weight, 9))
      << ",\"proportion\":" << number(category.proportion)
      << ",\"proportion_percent\":" << number(category.proportion_percent, 9)
      << ",\"ci95\":";
  write_interval(out, category.interval);
  out << ",\"ci95_low\":" << number(category.interval.low)
      << ",\"ci95_high\":" << number(category.interval.high)
      << ",\"ci_width\":" << number(category.interval.width)
      << ",\"decision\":" << quote(category.decision)
      << ",\"trusted_for_report\":" << flag(category.trusted_for_report)
      << ",\"review_required\":" << flag(category.review_required)
      << ",\"review_status\":" << quote(category.review_status)
      << ",\"reasons\":" << json_string_array(category.reasons)
      << ",\"drift_causes\":";
  write_drift_causes(out, category.drift_causes);
  out << '}';
}

void write_common_header(std::ostringstream& out, const DiagnosisResult& result) {
  out << "\"schema\":\"gsb.phytoplankton-diagnosis.v1\""
      << ",\"result_digest\":" << quote(result.result_digest)
      << ",\"methodology\":{"
      << "\"methodology_version\":" << quote(result.length_spec.version)
      << ",\"length_version\":" << quote(result.length_spec.version)
      << ",\"length_scale_label\":" << quote(result.metadata.length_scale_label)
      << ",\"category_version\":" << quote(result.category_spec.version)
      << ",\"length_basis\":" << quote(result.length_spec.basis)
      << ",\"description\":"
      << quote(result.length_spec.description.empty()
                    ? "category share = sum(observed_count * effective_sequence_length) / station total"
                    : result.length_spec.description)
      << ",\"interval_method\":\"conservative weighted Wilson score with worst-case variance floor, count/length design effect capped at 2.20\""
      << ",\"interval_level\":0.95"
      << ",\"scale_invariant\":true"
      << ",\"missing_policy\":\"retain marked records when count/length are usable; impute only absent numeric fields and report them\""
      << ",\"duplicate_policy\":\"duplicate_return_flag records are excluded from the primary numerator/denominator and separately audited\""
      << ",\"bin_boundaries\":[";
  for (std::size_t i = 0; i < result.length_spec.bin_boundaries_fp.size(); ++i) {
    if (i) out << ',';
    out << quote(i128_to_decimal(result.length_spec.bin_boundaries_fp[i], 9));
  }
  out << "],\"boundary_labels\":" << json_string_array(result.length_spec.boundary_labels)
      << ",\"categories\":" << json_string_array(result.category_spec.categories)
      << ",\"notes\":" << json_string_array(result.category_spec.notes)
      << ",\"length_notes\":" << json_string_array(result.length_spec.notes)
      << ",\"record_set\":{"
      << "\"rows_seen\":" << result.validation.records_seen
      << ",\"records_included\":" << result.validation.records_included
      << ",\"records_duplicate_suppressed\":" << result.validation.records_duplicate_suppressed
      << ",\"records_missing_flagged\":" << result.validation.records_missing_flagged
      << ",\"records_imputed\":" << result.validation.records_imputed
      << ",\"records_invalid\":" << result.validation.records_invalid
      << ",\"participating_digest\":" << quote(participating_digest(result))
      << ",\"duplicate_digest\":" << quote(duplicate_digest(result))
      << ",\"mixed_length_versions\":" << json_string_array(result.mixed_length_versions)
      << "},\"prior\":{"
      << "\"path\":" << quote(result.prior.path)
      << ",\"methodology_version\":" << quote(result.prior.methodology_version)
      << ",\"category_version\":" << quote(result.prior.category_version)
      << ",\"methodology_changed\":" << flag(result.methodology_changed)
      << ",\"status\":"
      << quote(result.methodology_changed
                    ? "pending_recheck_superseded"
                    : (result.prior.path.empty() ? "none" : "compatible"))
      << "},\"stale_prior_marked\":" << flag(result.stale_prior_marked)
      << ",\"stale_result_returned\":false"
      << '}';
}

}  // namespace

std::string to_json(const DiagnosisResult& result, const OutputOptions& options) {
  std::ostringstream out;
  const char* nl = options.pretty ? "\n" : "";
  (void)nl;
  out << '{';
  write_common_header(out, result);

  out << ",\"superseded_previous_intervals\":{\"status\":"
      << quote(result.methodology_changed ? "pending_recheck" : "not_applicable")
      << ",\"count\":";
  if (result.methodology_changed) {
    std::size_t count = 0;
    for (const auto& station : result.stations) count += station.categories.size();
    out << count << ",\"scope\":[";
    bool first = true;
    for (const auto& station : result.stations) {
      for (const auto& category : station.categories) {
        if (!first) out << ',';
        first = false;
        out << "{\"station\":" << quote(station.station)
            << ",\"category\":" << quote(category.category)
            << ",\"previous_interval_status\":\"pending_recheck\"}";
      }
    }
    out << ']';
  } else {
    out << "0,\"scope\":[]";
  }
  out << '}';

  out << ",\"summary\":{"
      << "\"stations\":" << result.stations.size()
      << ",\"categories\":" << result.category_spec.categories.size()
      << ",\"accepted_station_categories\":" << result.validation.accepted
      << ",\"pending_recheck\":" << result.validation.pending_recheck
      << ",\"review_required\":" << result.validation.review_required
      << ",\"resample_station_voyages\":" << result.validation.resample_station_voyages
      << ",\"boundary_review_items\":" << result.validation.boundary_review_items
      << ",\"zero_count_station_categories\":"
      << result.validation.zero_count_station_categories
      << ",\"single_record_station_categories\":"
      << result.validation.single_record_station_categories
      << ",\"equal_length_stations\":" << result.validation.equal_length_stations
      << ",\"decision_attribution_conflicts\":"
      << result.validation.decision_attribution_conflicts
      << ",\"result_digest\":" << quote(result.result_digest)
      << '}';

  out << ",\"overall\":{"
      << "\"included_records\":" << result.overall.included_records
      << ",\"count\":" << result.overall.count
      << ",\"denominator_weight\":"
      << quote(i128_to_decimal(result.overall.denominator_weight, 9))
      << ",\"categories\":[";
  for (std::size_t i = 0; i < result.overall.categories.size(); ++i) {
    if (i) out << ',';
    write_category(out, result.overall.categories[i]);
  }
  out << "]}";

  out << ",\"stations\":[";
  for (std::size_t i = 0; i < result.stations.size(); ++i) {
    if (i) out << ',';
    const StationResult& station = result.stations[i];
    out << "{\"station_id\":" << quote(station.station)
        << ",\"station\":" << quote(station.station)
        << ",\"included_records\":" << station.included_records
        << ",\"count\":" << station.count
        << ",\"denominator_weight\":" << quote(i128_to_decimal(station.denominator_weight, 9))
        << ",\"duplicate_records\":" << station.duplicate_records
        << ",\"missing_records\":" << station.missing_records
        << ",\"imputed_records\":" << station.imputed_records
        << ",\"boundary_records\":" << station.boundary_records
        << ",\"extreme_records\":" << station.extreme_records
        << ",\"categories\":[";
    for (std::size_t j = 0; j < station.categories.size(); ++j) {
      if (j) out << ',';
      write_category(out, station.categories[j]);
    }
    out << "],\"voyages\":[";
    for (std::size_t j = 0; j < station.voyages.size(); ++j) {
      if (j) out << ',';
      const VoyageStationEvidence& voyage = station.voyages[j];
      out << "{\"voyage\":" << quote(voyage.voyage)
          << ",\"voyage_id\":" << quote(voyage.voyage)
          << ",\"included_records\":" << voyage.included_records
          << ",\"duplicate_records\":" << voyage.duplicate_records
          << ",\"missing_records\":" << voyage.missing_records
          << ",\"imputed_records\":" << voyage.imputed_records
          << ",\"boundary_records\":" << voyage.boundary_records
          << ",\"extreme_records\":" << voyage.extreme_records
          << ",\"count\":" << voyage.count
          << ",\"weighted_length\":" << quote(i128_to_decimal(voyage.weighted, 9))
          << ",\"mean_effective_length\":" << number(voyage.mean_effective_length, 9)
          << ",\"categories\":" << json_string_array(voyage.categories) << '}';
    }
    out << "]}";
  }
  out << ']';

  out << ",\"untrusted_list\":[";
  bool first_untrusted = true;
  for (const auto& station : result.stations) {
    for (const auto& category : station.categories) {
      if (category.trusted_for_report) continue;
      if (!first_untrusted) out << ',';
      first_untrusted = false;
      out << "{\"station\":" << quote(station.station)
          << ",\"category\":" << quote(category.category)
          << ",\"reasons\":" << json_string_array(category.reasons) << '}';
    }
  }
  out << ']';

  out << ",\"resample_list\":[";
  for (std::size_t i = 0; i < result.resample_list.size(); ++i) {
    if (i) out << ',';
    const auto& item = result.resample_list[i];
    out << "{\"station\":" << quote(item.station)
        << ",\"station_id\":" << quote(item.station)
        << ",\"voyage\":" << quote(item.voyage)
        << ",\"voyage_id\":" << quote(item.voyage)
        << ",\"categories\":" << json_string_array(item.categories)
        << ",\"reasons\":" << json_string_array(item.reasons) << '}';
  }
  out << ']';

  out << ",\"boundary_review_list\":[";
  for (std::size_t i = 0; i < result.boundary_review_list.size(); ++i) {
    if (i) out << ',';
    const auto& item = result.boundary_review_list[i];
    out << "{\"station\":" << quote(item.station)
        << ",\"category\":" << quote(item.category)
        << ",\"voyage\":" << quote(item.voyage)
        << ",\"voyage_position\":" << quote(item.voyage)
        << ",\"reason\":" << quote(item.reason)
        << ",\"decision\":" << quote(item.decision)
        << ",\"retained_in_summary\":true}";
  }
  out << ']';

  out << ",\"pending_recheck_list\":" << json_string_array(result.pending_recheck_list);

  if (options.include_digest) {
    out << ",\"digest\":{"
        << "\"result\":" << quote(result.result_digest)
        << ",\"participating_record_set\":" << quote(participating_digest(result))
        << ",\"duplicate_record_set\":" << quote(duplicate_digest(result))
        << '}';
  }
  if (options.include_validation) {
    out << ",\"validation\":{"
        << "\"records_seen\":" << result.validation.records_seen
        << ",\"records_included\":" << result.validation.records_included
        << ",\"records_duplicate_suppressed\":"
        << result.validation.records_duplicate_suppressed
        << ",\"records_missing_flagged\":" << result.validation.records_missing_flagged
        << ",\"records_imputed\":" << result.validation.records_imputed
        << ",\"records_invalid\":" << result.validation.records_invalid
        << ",\"zero_count_station_categories\":"
        << result.validation.zero_count_station_categories
        << ",\"single_record_station_categories\":"
        << result.validation.single_record_station_categories
        << ",\"equal_length_stations\":" << result.validation.equal_length_stations
        << ",\"accepted\":" << result.validation.accepted
        << ",\"pending_recheck\":" << result.validation.pending_recheck
        << ",\"review_required\":" << result.validation.review_required
        << ",\"resample_station_voyages\":"
        << result.validation.resample_station_voyages
        << ",\"boundary_review_items\":" << result.validation.boundary_review_items
        << ",\"decision_attribution_conflicts\":"
        << result.validation.decision_attribution_conflicts
        << '}';
  }
  out << ",\"timing\":{"
      << "\"parse_ms\":" << number(result.timing.parse_ms, 6)
      << ",\"diagnosis_ms\":" << number(result.timing.diagnosis_ms, 6)
      << ",\"total_ms\":" << number(result.timing.total_ms, 6)
      << ",\"records_per_second\":" << number(result.timing.records_per_second, 3)
      << ",\"peak_rss_bytes\":" << result.timing.peak_rss_bytes
      << '}';
  out << '}';
  return out.str();
}

std::string to_csv(const DiagnosisResult& result) {
  std::ostringstream out;
  out << "station_id,category,count,included_records,numerator_weight,denominator_weight,"
         "proportion,proportion_percent,ci95_low,ci95_high,ci_width,effective_n,"
         "design_effect,decision,trusted_for_report,review_status,drift_causes,reasons\n";
  for (const auto& station : result.stations) {
    for (const auto& category : station.categories) {
      auto csv_quote = [](const std::string& value) {
        if (value.find_first_of(",\"\n\r") == std::string::npos) return value;
        std::string escaped = "\"";
        for (char c : value) {
          if (c == '"') escaped += "\"\"";
          else escaped.push_back(c);
        }
        escaped += '"';
        return escaped;
      };
      std::string causes;
      for (std::size_t i = 0; i < category.drift_causes.size(); ++i) {
        if (i) causes += '|';
        causes += category.drift_causes[i].cause;
      }
      std::string reasons;
      for (std::size_t i = 0; i < category.reasons.size(); ++i) {
        if (i) reasons += '|';
        reasons += category.reasons[i];
      }
      out << csv_quote(station.station) << ',' << csv_quote(category.category) << ','
          << category.count << ',' << category.included_records << ','
          << i128_to_decimal(category.numerator_weight, 9) << ','
          << i128_to_decimal(category.denominator_weight, 9) << ','
          << std::setprecision(12) << category.proportion << ','
          << category.proportion_percent << ','
          << category.interval.low << ',' << category.interval.high << ','
          << category.interval.width << ',' << category.interval.effective_n << ','
          << category.interval.design_effect << ',' << category.decision << ','
          << flag(category.trusted_for_report) << ','
          << csv_quote(category.review_status) << ',' << csv_quote(causes) << ','
          << csv_quote(reasons) << '\n';
    }
  }
  return out.str();
}

std::string to_jsonl(const DiagnosisResult& result) {
  std::ostringstream out;
  for (const auto& station : result.stations) {
    for (const auto& category : station.categories) {
      out << "{\"station\":" << quote(station.station)
          << ",\"category\":" << quote(category.category)
          << ",\"proportion\":" << number(category.proportion)
          << ",\"ci95_low\":" << number(category.interval.low)
          << ",\"ci95_high\":" << number(category.interval.high)
          << ",\"decision\":" << quote(category.decision)
          << ",\"review_status\":" << quote(category.review_status)
          << ",\"methodology_version\":" << quote(result.length_spec.version)
          << ",\"result_digest\":" << quote(result.result_digest) << "}\n";
    }
  }
  return out.str();
}

}  // namespace phyto
