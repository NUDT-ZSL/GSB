#include "pollinator/report.hpp"

#include <cmath>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <stdexcept>

namespace pollinator {

namespace {

std::string escape_json(const std::string& input) {
  std::ostringstream output;
  for (unsigned char character : input) {
    switch (character) {
      case '\\':
        output << "\\\\";
        break;
      case '"':
        output << "\\\"";
        break;
      case '\n':
        output << "\\n";
        break;
      case '\r':
        output << "\\r";
        break;
      case '\t':
        output << "\\t";
        break;
      default:
        if (character < 0x20) {
          output << "\\u" << std::hex << std::setw(4) << std::setfill('0')
                 << static_cast<int>(character) << std::dec << std::setfill(' ');
        } else {
          output << character;
        }
    }
  }
  return output.str();
}

std::string quoted(const std::string& value) {
  return "\"" + escape_json(value) + "\"";
}

std::string number(double value) {
  if (!std::isfinite(value)) {
    return "null";
  }
  std::ostringstream output;
  output << std::setprecision(12) << value;
  return output.str();
}

std::string boundary_class_name(GroupBoundaryClass value) {
  switch (value) {
    case GroupBoundaryClass::ZeroCount:
      return "zero_count";
    case GroupBoundaryClass::SingletonCount:
      return "singleton_count";
    case GroupBoundaryClass::SinglePlot:
      return "single_plot";
    case GroupBoundaryClass::ZeroCountSinglePlot:
      return "zero_count_single_plot";
    case GroupBoundaryClass::SingletonCountSinglePlot:
      return "singleton_count_single_plot";
    case GroupBoundaryClass::Ordinary:
      return "ordinary";
  }
  return "ordinary";
}

void write_interval(std::ostringstream& output, const Interval& interval) {
  output << "{\"lo\": " << number(interval.lo) << ", \"hi\": " << number(interval.hi)
         << ", \"width\": " << number(interval.width())
         << ", \"finite\": " << (interval.finite ? "true" : "false") << "}";
}

void write_group(std::ostringstream& output, const GroupEstimate& group, bool full) {
  output << "    {\n";
  output << "      \"group_id\": " << group.composition.group << ",\n";
  output << "      \"boundary_class\": " << quoted(boundary_class_name(group.boundary_class))
         << ",\n";
  output << "      \"zero_count\": " << (group.zero_count ? "true" : "false") << ",\n";
  output << "      \"singleton_count\": " << (group.singleton_count ? "true" : "false")
         << ",\n";
  output << "      \"single_plot\": " << (group.single_plot ? "true" : "false") << ",\n";
  output << "      \"effective_records\": " << group.composition.effective_records << ",\n";
  output << "      \"positive_records\": " << group.composition.positive_records << ",\n";
  output << "      \"zero_records\": " << group.composition.zero_records << ",\n";
  output << "      \"effective_duration_sec\": " << group.composition.effective_duration_sec
         << ",\n";
  output << "      \"effective_periods\": " << group.composition.effective_periods << ",\n";
  output << "      \"occupied_plots\": " << group.composition.occupied_plots << ",\n";
  output << "      \"plot_ids\": [";
  for (std::size_t index = 0; index < group.composition.plot_ids.size(); ++index) {
    if (index > 0) {
      output << ", ";
    }
    output << group.composition.plot_ids[index];
  }
  output << "],\n";
  output << "      \"total_count\": " << group.composition.total_count << ",\n";
  output << "      \"max_record_count\": " << group.composition.max_record_count << ",\n";
  output << "      \"pooled_raw_rate_per_1000s\": "
         << number(group.composition.pooled_raw_rate_per_1000s) << ",\n";
  output << "      \"richness\": " << number(group.richness) << ",\n";
  output << "      \"richness_ci\": ";
  write_interval(output, group.richness_ci);
  output << ",\n";
  output << "      \"evenness\": " << number(group.evenness) << ",\n";
  output << "      \"evenness_ci\": ";
  write_interval(output, group.evenness_ci);
  output << ",\n";
  if (full) {
    output << "      \"richness_with_interrupted\": "
           << number(group.richness_with_interrupted) << ",\n";
    output << "      \"evenness_with_interrupted\": "
           << number(group.evenness_with_interrupted) << ",\n";
    output << "      \"reference_richness\": " << number(group.reference_richness) << ",\n";
    output << "      \"reference_evenness\": " << number(group.reference_evenness) << ",\n";
    output << "      \"reference_richness_ci\": ";
    write_interval(output, group.reference_richness_ci);
    output << ",\n";
    output << "      \"reference_evenness_ci\": ";
    write_interval(output, group.reference_evenness_ci);
    output << ",\n";
    output << "      \"deviation_without_reference\": "
           << number(group.deviation_without_reference) << ",\n";
    output << "      \"deviation_with_interrupted_reference\": "
           << number(group.deviation_with_interrupted_reference) << ",\n";
    output << "      \"width_ratio_richness\": " << number(group.width_ratio_richness)
           << ",\n";
    output << "      \"width_ratio_evenness\": " << number(group.width_ratio_evenness)
           << ",\n";
    output << "      \"reference_covered_richness\": "
           << (group.reference_covered_richness ? "true" : "false") << ",\n";
    output << "      \"reference_covered_evenness\": "
           << (group.reference_covered_evenness ? "true" : "false") << ",\n";
  }
  output << "      \"conclusion\": " << quoted(group.conclusion) << "\n";
  output << "    }";
}

void write_order(std::ostringstream& output, const std::vector<int>& order) {
  output << "[";
  for (std::size_t index = 0; index < order.size(); ++index) {
    if (index > 0) {
      output << ", ";
    }
    output << order[index];
  }
  output << "]";
}

void write_aggregate(std::ostringstream& output, const AggregateResult& aggregate,
                     const std::string& indent, bool full) {
  output << indent << "\"estimator\": " << quoted(aggregate.estimator_name) << ",\n";
  output << indent << "\"window_count\": " << aggregate.window_count << ",\n";
  output << indent << "\"included_records\": " << aggregate.included_records << ",\n";
  output << indent << "\"excluded_interrupted_records\": "
         << aggregate.excluded_interrupted_records << ",\n";
  output << indent << "\"mean_richness\": " << number(aggregate.mean_richness) << ",\n";
  output << indent << "\"order\": ";
  write_order(output, aggregate.order);
  output << ",\n";
  output << indent << "\"groups\": [\n";
  for (std::size_t index = 0; index < aggregate.groups.size(); ++index) {
    write_group(output, aggregate.groups[index], full);
    if (index + 1 < aggregate.groups.size()) {
      output << ",";
    }
    output << "\n";
  }
  output << indent << "]\n";
}

void write_tier(std::ostringstream& output, const TierResult& tier, bool full) {
  output << "  {\n";
  output << "    \"name\": " << quoted(tier.name) << ",\n";
  output << "    \"description\": " << quoted(tier.description) << ",\n";
  output << "    \"consistent_prefix_length\": " << tier.consistent_prefix_length << ",\n";
  output << "    \"consistent_prefix_ratio\": " << number(tier.consistent_prefix_ratio)
         << ",\n";
  output << "    \"order_swaps\": " << tier.order_swaps << ",\n";
  output << "    \"ranking_consistent\": "
         << (tier.ranking_consistent ? "true" : "false") << ",\n";
  write_aggregate(output, tier.aggregate, "    ", full);
  output << "  }";
}

}  // namespace

std::string analysis_report_json(const AnalysisReport& report) {
  std::ostringstream output;
  output << "{\n";
  output << "  \"schema\": " << quoted(report.schema) << ",\n";
  output << "  \"ledger_path\": " << quoted(report.ledger_path) << ",\n";
  output << "  \"reference_definition\": " << quoted(report.reference_definition) << ",\n";
  output << "  \"seed\": " << report.seed << ",\n";
  output << "  \"periods\": " << report.period_count << ",\n";
  output << "  \"plots\": " << report.plot_count << ",\n";
  output << "  \"groups\": " << report.group_count << ",\n";
  output << "  \"records\": " << report.record_count << ",\n";
  output << "  \"interrupted_records\": " << report.interrupted_record_count << ",\n";

  output << "  \"reference\": {\n";
  write_aggregate(output, report.reference, "    ", true);
  output << "  },\n";
  output << "  \"primary\": {\n";
  output << "    \"name\": " << quoted(report.primary.name) << ",\n";
  output << "    \"description\": " << quoted(report.primary.description) << ",\n";
  output << "    \"consistent_prefix_length\": " << report.primary.consistent_prefix_length
         << ",\n";
  output << "    \"consistent_prefix_ratio\": " << number(report.primary.consistent_prefix_ratio)
         << ",\n";
  write_aggregate(output, report.primary.aggregate, "    ", true);
  output << "  },\n";

  output << "  \"tiers\": [\n";
  for (std::size_t index = 0; index < report.tiers.size(); ++index) {
    write_tier(output, report.tiers[index], true);
    if (index + 1 < report.tiers.size()) {
      output << ",";
    }
    output << "\n";
  }
  output << "  ],\n";

  output << "  \"swap_pairs\": [\n";
  for (std::size_t index = 0; index < report.swap_pairs.size(); ++index) {
    const SwapPair& pair = report.swap_pairs[index];
    output << "    {\"tier\": " << quoted(pair.tier) << ", \"group_a\": " << pair.group_a
           << ", \"group_b\": " << pair.group_b
           << ", \"reference_positions\": [" << pair.reference_a_position << ", "
           << pair.reference_b_position << "]"
           << ", \"tier_positions\": [" << pair.tier_a_position << ", "
           << pair.tier_b_position << "]}";
    if (index + 1 < report.swap_pairs.size()) {
      output << ",";
    }
    output << "\n";
  }
  output << "  ],\n";

  output << "  \"incomparable_periods\": [\n";
  for (std::size_t index = 0; index < report.incomparable_periods.size(); ++index) {
    const IncomparablePeriod& period = report.incomparable_periods[index];
    output << "    {\n";
    output << "      \"period\": " << period.period << ",\n";
    output << "      \"reason\": " << quoted(period.reason) << ",\n";
    output << "      \"dominant_group\": " << period.dominant_group << ",\n";
    output << "      \"dominant_duration_sec\": " << period.dominant_duration_sec << ",\n";
    output << "      \"dominant_count\": " << period.dominant_count << ",\n";
    output << "      \"affected_group_count\": " << period.affected_group_count << ",\n";
    output << "      \"affected_duration_sec\": " << period.affected_duration_sec << ",\n";
    output << "      \"affected_count\": " << period.affected_count << ",\n";
    output << "      \"affected_groups\": ";
    write_order(output, period.affected_groups);
    output << ",\n";
    output << "      \"dominant_rank_by_tier\": {";
    bool first = true;
    for (const auto& entry : period.dominant_rank_by_tier) {
      if (!first) {
        output << ", ";
      }
      first = false;
      output << quoted(entry.first) << ": " << entry.second;
    }
    output << "},\n";
    output << "      \"dominant_rank_swing\": " << period.dominant_rank_swing << ",\n";
    output << "      \"cells\": [";
    for (std::size_t cell_index = 0; cell_index < period.cells.size(); ++cell_index) {
      const IncomparableCell& cell = period.cells[cell_index];
      if (cell_index > 0) {
        output << ", ";
      }
      output << "{\"period\": " << cell.period << ", \"plot\": " << cell.plot
             << ", \"group\": " << cell.group << ", \"duration_sec\": " << cell.duration_sec
             << ", \"count\": " << cell.count << ", \"reason\": " << quoted(cell.reason)
             << "}";
    }
    output << "]\n";
    output << "    }";
    if (index + 1 < report.incomparable_periods.size()) {
      output << ",";
    }
    output << "\n";
  }
  output << "  ],\n";
  output << "  \"removed_interrupted_cells\": [\n";
  for (std::size_t index = 0; index < report.removed_interrupted_cells.size(); ++index) {
    const IncomparableCell& cell = report.removed_interrupted_cells[index];
    output << "    {\"period\": " << cell.period << ", \"plot\": " << cell.plot
           << ", \"group\": " << cell.group << ", \"duration_sec\": " << cell.duration_sec
           << ", \"count\": " << cell.count << ", \"reason\": " << quoted(cell.reason) << "}";
    if (index + 1 < report.removed_interrupted_cells.size()) {
      output << ",";
    }
    output << "\n";
  }
  output << "  ],\n";

  output << "  \"classes\": [\n";
  for (std::size_t index = 0; index < report.classes.size(); ++index) {
    const ClassSummary& summary = report.classes[index];
    output << "    {\"name\": " << quoted(summary.name) << ", \"group_ids\": ";
    write_order(output, summary.group_ids);
    output << ", \"group_count\": " << summary.group_count
           << ", \"effective_records\": " << summary.effective_records
           << ", \"effective_duration_sec\": " << summary.effective_duration_sec
           << ", \"total_count\": " << summary.total_count
           << ", \"conclusion\": " << quoted(summary.conclusion) << "}";
    if (index + 1 < report.classes.size()) {
      output << ",";
    }
    output << "\n";
  }
  output << "  ],\n";

  output << "  \"summary\": {\n";
  output << "    \"incomparable_period_count\": " << report.incomparable_period_count << ",\n";
  output << "    \"incomparable_period_fraction\": "
         << number(report.incomparable_period_fraction) << ",\n";
  output << "    \"boundary_periods_present\": " << report.boundary_periods_present << ",\n";
  output << "    \"boundary_periods_dropped\": " << report.boundary_periods_dropped << ",\n";
  output << "    \"groups_merged\": " << report.groups_merged << ",\n";
  output << "    \"max_richness_relative_deviation\": "
         << number(report.max_richness_relative_deviation) << ",\n";
  output << "    \"max_evenness_relative_deviation\": "
         << number(report.max_evenness_relative_deviation) << ",\n";
  output << "    \"max_interval_width_ratio\": " << number(report.max_interval_width_ratio)
         << ",\n";
  output << "    \"max_interrupted_estimate_deviation\": "
         << number(report.max_interrupted_estimate_deviation) << ",\n";
  output << "    \"all_richness_covered\": "
         << (report.all_richness_covered ? "true" : "false") << ",\n";
  output << "    \"all_evenness_covered\": "
         << (report.all_evenness_covered ? "true" : "false") << ",\n";
  output << "    \"all_intervals_finite\": "
         << (report.all_intervals_finite ? "true" : "false") << ",\n";
  output << "    \"min_consistent_prefix_ratio\": "
         << number(report.min_consistent_prefix_ratio) << ",\n";
  output << "    \"swapped_pair_count\": " << report.swapped_pair_count << ",\n";
  output << "    \"ranking_contradiction_count\": " << report.ranking_contradiction_count
         << ",\n";
  output << "    \"shortest_two_width_ratio\": " << number(report.shortest_two_width_ratio)
         << ",\n";
  output << "    \"max_observation_relative_width\": "
         << number(report.max_observation_relative_width) << ",\n";
  output << "    \"width_allowance_ok\": "
         << (report.width_allowance_ok ? "true" : "false") << ",\n";
  output << "    \"boundary_form_conclusion\": "
         << quoted(report.boundary_form_conclusion) << "\n";
  output << "  }\n";
  output << "}\n";
  return output.str();
}

std::string bank_run_json(const BankRun& run, const std::string& ledger_path, int repeat) {
  std::ostringstream output;
  output << "{\n";
  output << "  \"schema\": \"pollinator-bench-v1\",\n";
  output << "  \"ledger_path\": " << quoted(ledger_path) << ",\n";
  output << "  \"repeat\": " << repeat << ",\n";
  output << "  \"wall_ms\": " << number(run.wall_ms) << ",\n";
  output << "  \"mean_ms\": " << number(run.mean_ms) << ",\n";
  output << "  \"p95_ms\": " << number(run.p95_ms) << ",\n";
  output << "  \"max_ms\": " << number(run.max_ms) << ",\n";
  output << "  \"peak_rss_kib\": " << run.peak_rss_kib << "\n";
  output << "}\n";
  return output.str();
}

void write_text_file(const std::string& path, const std::string& text) {
  std::ofstream output(path, std::ios::binary);
  if (!output) {
    throw std::runtime_error("cannot write file: " + path);
  }
  output << text;
}

}  // namespace pollinator
