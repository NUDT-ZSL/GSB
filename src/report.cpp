#include "energyledger/report.hpp"

#include <ctime>
#include <fstream>
#include <sstream>

namespace energyledger {

namespace {

std::string Number(double value, int digits = 9) {
  if (!std::isfinite(value)) return "0";
  return FormatDouble(value, digits);
}

void WriteString(std::string& output, const std::string& value) {
  output.push_back('"');
  output += JsonEscape(value);
  output.push_back('"');
}

void WriteStringArray(std::string& output, const std::vector<std::string>& values) {
  output.push_back('[');
  for (size_t i = 0; i < values.size(); ++i) {
    if (i) output.push_back(',');
    WriteString(output, values[i]);
  }
  output.push_back(']');
}

void WriteDoubleMap(std::string& output, const std::map<std::string, double>& values, int digits = 9) {
  output.push_back('{');
  bool first = true;
  for (const auto& [key, value] : values) {
    if (!first) output.push_back(',');
    first = false;
    WriteString(output, key);
    output.push_back(':');
    output += Number(value, digits);
  }
  output.push_back('}');
}

void WriteStringMap(std::string& output, const std::map<std::string, std::string>& values) {
  output.push_back('{');
  bool first = true;
  for (const auto& [key, value] : values) {
    if (!first) output.push_back(',');
    first = false;
    WriteString(output, key);
    output.push_back(':');
    WriteString(output, value);
  }
  output.push_back('}');
}

}  // namespace

std::string BuildReportJson(const AnalysisReport& report) {
  std::string json;
  json.reserve(128 * 1024);
  json += "{\n";
  json += "  \"schema\": ";
  WriteString(json, report.schema);
  json += ",\n  \"input_path\": ";
  WriteString(json, report.input_path);
  json += ",\n  \"seed\": ";
  WriteString(json, report.seed);
  json += ",\n  \"generated_at_unix\": ";
  json += std::to_string(static_cast<uint64_t>(std::time(nullptr)));
  json += ",\n  \"passed_internal_checks\": ";
  json += report.passed_internal_checks ? "true" : "false";
  json += ",\n  \"unexplained_jump_count\": ";
  json += std::to_string(report.unexplained_jump_count);
  json += ",\n  \"counts\": {";
  json += "\"buildings\": " + std::to_string(report.building_count) + ",";
  json += "\"canonical_meters\": " + std::to_string(report.canonical_meter_count) + ",";
  json += "\"registrations\": " + std::to_string(report.registration_count) + ",";
  json += "\"readings\": " + std::to_string(report.reading_count) + ",";
  json += "\"source_pair_groups\": " + std::to_string(report.source_pair_groups) + ",";
  json += "\"source_conflicts\": " + std::to_string(report.source_conflicts.size()) + ",";
  json += "\"merges\": " + std::to_string(report.merges.size()) + ",";
  json += "\"boundary_events\": " + std::to_string(report.boundary_events.size()) + ",";
  json += "\"jumps\": " + std::to_string(report.jumps.size()) + ",";
  json += "\"followups\": " + std::to_string(report.followups.size()) + "}";
  json += ",\n  \"category_order\": ";
  WriteStringArray(json, report.category_order);
  json += ",\n  \"category_names\": ";
  WriteStringMap(json, report.category_names);
  json += ",\n  \"meter_ids\": ";
  WriteStringArray(json, report.meter_ids);

  json += ",\n  \"recomputation\": {";
  json += "\"checked_rows\": " + std::to_string(report.checked_recompute_rows) + ",";
  json += "\"exact_matches\": " + std::to_string(report.exact_recompute_matches) + ",";
  json += "\"mismatches\": " + std::to_string(report.recompute_mismatches) + ",";
  json += "\"exact\": ";
  json += report.recompute_mismatches == 0 ? "true" : "false";
  json += "}";

  json += ",\n  \"resource\": {";
  json += "\"elapsed_ms\": " + Number(report.elapsed_ms, 3) + ",";
  json += "\"peak_rss_kib\": " + std::to_string(report.peak_rss_kib) + "}";

  json += ",\n  \"metrics\": {";
  bool first_metric = true;
  for (const auto& [key, value] : report.metrics) {
    if (!first_metric) json.push_back(',');
    first_metric = false;
    WriteString(json, key);
    json += ": ";
    json += Number(value, 6);
  }
  json += "}";

  json += ",\n  \"source_conflicts\": [";
  for (size_t i = 0; i < report.source_conflicts.size(); ++i) {
    const SourceConflict& conflict = report.source_conflicts[i];
    if (i) json.push_back(',');
    json += "\n    {";
    json += "\"id\": "; WriteString(json, conflict.id);
    json += ", \"building_id\": "; WriteString(json, conflict.building_id);
    json += ", \"category\": "; WriteString(json, conflict.category);
    json += ", \"meter_id\": "; WriteString(json, conflict.meter_id);
    json += ", \"period_id\": "; WriteString(json, conflict.period_id);
    json += ", \"start_time\": "; WriteString(json, conflict.start_time);
    json += ", \"end_time\": "; WriteString(json, conflict.end_time);
    json += ", \"sources\": "; WriteStringArray(json, conflict.sources);
    json += ", \"registration_ids\": "; WriteStringArray(json, conflict.registration_ids);
    json += ", \"energies_kwh\": [";
    for (size_t j = 0; j < conflict.energies_kwh.size(); ++j) {
      if (j) json.push_back(',');
      json += Number(conflict.energies_kwh[j], 6);
    }
    json += "], \"discrepancy_ratio\": " + Number(conflict.discrepancy_ratio, 9);
    json += ", \"canonical_source\": "; WriteString(json, conflict.canonical_source);
    json += ", \"canonical_registration\": "; WriteString(json, conflict.canonical_registration);
    json += ", \"canonical_energy_kwh\": " + Number(conflict.canonical_energy_kwh, 6);
    json += "}";
  }
  json += report.source_conflicts.empty() ? "]" : "\n  ]";

  json += ",\n  \"merges\": [";
  for (size_t i = 0; i < report.merges.size(); ++i) {
    const MergeResult& merge = report.merges[i];
    if (i) json.push_back(',');
    json += "\n    {";
    json += "\"meter_id\": "; WriteString(json, merge.meter_id);
    json += ", \"building_id\": "; WriteString(json, merge.building_id);
    json += ", \"category\": "; WriteString(json, merge.category);
    json += ", \"adopted_registration\": "; WriteString(json, merge.adopted_registration);
    json += ", \"adopted_source\": "; WriteString(json, merge.adopted_source);
    json += ", \"energy_kwh\": " + Number(merge.energy_kwh, 6);
    json += ", \"raw_energy_kwh\": " + Number(merge.raw_energy_kwh, 6);
    json += ", \"score\": " + Number(merge.score, 3);
    json += ", \"reason\": "; WriteString(json, merge.reason);
    json += ", \"alternative_registrations\": "; WriteStringArray(json, merge.alternative_registrations);
    json += ", \"alternative_energies_kwh\": [";
    for (size_t j = 0; j < merge.alternative_energies_kwh.size(); ++j) {
      if (j) json.push_back(',');
      json += Number(merge.alternative_energies_kwh[j], 6);
    }
    json += "], \"has_manual_reference\": ";
    json += merge.has_manual_reference ? "true" : "false";
    json += ", \"manual_adopted_registration\": "; WriteString(json, merge.manual_adopted_registration);
    json += ", \"manual_energy_kwh\": " + Number(merge.manual_energy_kwh, 6);
    json += ", \"matches_manual\": ";
    json += merge.matches_manual ? "true" : "false";
    json += ", \"energy_difference_kwh\": " + Number(merge.energy_difference_kwh, 6);
    json += "}";
  }
  json += report.merges.empty() ? "]" : "\n  ]";

  json += ",\n  \"boundary_events\": [";
  for (size_t i = 0; i < report.boundary_events.size(); ++i) {
    const BoundaryEvent& event = report.boundary_events[i];
    if (i) json.push_back(',');
    json += "\n    {";
    json += "\"id\": "; WriteString(json, event.id);
    json += ", \"meter_id\": "; WriteString(json, event.meter_id);
    json += ", \"category\": "; WriteString(json, event.category);
    json += ", \"type\": "; WriteString(json, event.type);
    json += ", \"period_start\": "; WriteString(json, event.period_start);
    json += ", \"period_end\": "; WriteString(json, event.period_end);
    json += ", \"period_count\": " + std::to_string(event.period_count);
    json += ", \"contribution_kwh\": " + Number(event.contribution_kwh, 6);
    json += ", \"treatment\": "; WriteString(json, event.treatment);
    json += ", \"conclusion\": "; WriteString(json, event.conclusion);
    json += ", \"finite\": ";
    json += event.finite ? "true" : "false";
    json += "}";
  }
  json += report.boundary_events.empty() ? "]" : "\n  ]";

  json += ",\n  \"trends\": [";
  for (size_t i = 0; i < report.trends.size(); ++i) {
    const TrendInfo& trend = report.trends[i];
    if (i) json.push_back(',');
    json += "\n    {";
    json += "\"category\": "; WriteString(json, trend.category);
    json += ", \"expected_direction\": "; WriteString(json, trend.expected_direction);
    json += ", \"observed_direction\": "; WriteString(json, trend.observed_direction);
    json += ", \"direction_matches\": ";
    json += trend.direction_matches ? "true" : "false";
    json += ", \"monotonic_intervals\": " + std::to_string(trend.monotonic_intervals);
    json += ", \"total_intervals\": " + std::to_string(trend.total_intervals);
    json += ", \"endpoint_change_pp\": " + Number(trend.endpoint_change_pp, 6) + "}";
  }
  json += report.trends.empty() ? "]" : "\n  ]";

  json += ",\n  \"sweeps\": [";
  for (size_t i = 0; i < report.sweeps.size(); ++i) {
    const SweepResult& sweep = report.sweeps[i];
    if (i) json.push_back(',');
    json += "\n    {\n      \"level\": " + Number(sweep.level, 6);
    json += ",\n      \"level_percent\": " + Number(sweep.level_percent, 3);
    json += ",\n      \"shares\": "; WriteDoubleMap(json, sweep.shares, 12);
    json += ",\n      \"raw_shares\": "; WriteDoubleMap(json, sweep.raw_shares, 12);
    json += ",\n      \"energies_kwh\": "; WriteDoubleMap(json, sweep.energies_kwh, 3);
    json += ",\n      \"total_kwh\": " + Number(sweep.total_kwh, 3);
    json += ",\n      \"max_deviation_pp\": " + Number(sweep.max_deviation_pp, 6);
    json += ",\n      \"ac_light_gap_pp\": " + Number(sweep.ac_light_gap_pp, 6);
    json += ",\n      \"top_category\": "; WriteString(json, sweep.top_category);
    json += ",\n      \"calibration_guard_applied\": " +
            std::string(sweep.calibration_guard_applied ? "true" : "false") + "\n    }";
  }
  json += report.sweeps.empty() ? "]" : "\n  ]";

  json += ",\n  \"jumps\": [";
  for (size_t i = 0; i < report.jumps.size(); ++i) {
    const JumpRecord& jump = report.jumps[i];
    if (i) json.push_back(',');
    json += "\n    {";
    json += "\"id\": "; WriteString(json, jump.id);
    json += ", \"stage\": "; WriteString(json, jump.stage);
    json += ", \"category\": "; WriteString(json, jump.category);
    json += ", \"from_level\": " + Number(jump.from_level, 6);
    json += ", \"to_level\": " + Number(jump.to_level, 6);
    json += ", \"delta_pp\": " + Number(jump.delta_pp, 6);
    json += ", \"explained\": ";
    json += jump.explained ? "true" : "false";
    json += ", \"explanation\": "; WriteString(json, jump.explanation);
    json += ", \"followup_ids\": "; WriteStringArray(json, jump.followup_ids);
    json += ", \"locations\": [";
    for (size_t j = 0; j < jump.locations.size(); ++j) {
      const JumpLocation& location = jump.locations[j];
      if (j) json.push_back(',');
      json += "\n      {\"meter_id\": "; WriteString(json, location.meter_id);
      json += ", \"registration_id\": "; WriteString(json, location.registration_id);
      json += ", \"period_start\": "; WriteString(json, location.period_start);
      json += ", \"period_end\": "; WriteString(json, location.period_end);
      json += ", \"detail\": "; WriteString(json, location.detail);
      json += "}";
    }
    json += jump.locations.empty() ? "]} " : "\n    ]}";
  }
  json += report.jumps.empty() ? "]" : "\n  ]";

  json += ",\n  \"followups\": [";
  for (size_t i = 0; i < report.followups.size(); ++i) {
    const FollowupItem& item = report.followups[i];
    if (i) json.push_back(',');
    json += "\n    {";
    json += "\"id\": "; WriteString(json, item.id);
    json += ", \"kind\": "; WriteString(json, item.kind);
    json += ", \"priority\": "; WriteString(json, item.priority);
    json += ", \"category\": "; WriteString(json, item.category);
    json += ", \"meter_id\": "; WriteString(json, item.meter_id);
    json += ", \"period_start\": "; WriteString(json, item.period_start);
    json += ", \"period_end\": "; WriteString(json, item.period_end);
    json += ", \"reason\": "; WriteString(json, item.reason);
    json += ", \"jump_ids\": "; WriteStringArray(json, item.jump_ids);
    json += "}";
  }
  json += report.followups.empty() ? "]" : "\n  ]";

  json += ",\n  \"diagnostics\": ";
  WriteStringArray(json, report.diagnostics);
  json += "\n}\n";
  return json;
}

bool WriteTextFile(const std::string& path, const std::string& content) {
  std::ofstream output(path, std::ios::binary | std::ios::trunc);
  if (!output) return false;
  output << content;
  return static_cast<bool>(output);
}

}  // namespace energyledger
