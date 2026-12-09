#pragma once

#include <cstdint>
#include <map>
#include <optional>
#include <string>
#include <vector>

namespace acoustic {

constexpr int kSchemaVersion = 1;
constexpr double kRatioEpsilon = 1e-12;

struct ReportRow {
  std::string record_id;
  std::string station_id;
  std::string site_type;
  std::string time_band;
  int round = 0;
  long long delay_ms = 0;
  double effective_duration_s = 0.0;
  long long rare_calls = 0;
  long long total_calls = 0;
  bool backfill = false;
  size_t source_line = 0;
};

struct Scheme {
  std::string id;
  std::string stratification = "cross";
  std::string round_order = "asc";
  std::string weight_mode = "design";
  std::string description;
};

struct WeightEntry {
  std::string site_type;
  std::string time_band;
  double weight = 1.0;
  std::optional<double> prior_rate;
};

struct CatalogSlice {
  std::string site_type;
  std::string time_band;
  std::optional<double> prior_rate;
};

struct CellKey {
  int round = 0;
  std::string site_type;
  std::string time_band;

  bool operator<(const CellKey& other) const {
    if (round != other.round) return round < other.round;
    if (site_type != other.site_type) return site_type < other.site_type;
    return time_band < other.time_band;
  }

  bool operator==(const CellKey& other) const {
    return round == other.round && site_type == other.site_type &&
           time_band == other.time_band;
  }
};

struct CellAggregate {
  CellKey key;
  long long row_count = 0;
  long long station_count = 0;
  std::vector<std::string> station_ids;
  long long rare_calls = 0;
  long long total_calls = 0;
  double effective_duration_s = 0.0;
  long long ordinary_rows = 0;
  long long ordinary_rare = 0;
  long long ordinary_total = 0;
  long long backfill_rows = 0;
  long long backfill_rare = 0;
  long long backfill_total = 0;
  std::vector<long long> delay_ms_values;

  double raw_ratio() const {
    return total_calls > 0 ? static_cast<double>(rare_calls) / total_calls : 0.0;
  }

  double ordinary_ratio() const {
    return ordinary_total > 0
               ? static_cast<double>(ordinary_rare) / ordinary_total
               : 0.0;
  }

  double backfill_ratio() const {
    return backfill_total > 0
               ? static_cast<double>(backfill_rare) / backfill_total
               : 0.0;
  }

  double median_delay_ms() const;
};

struct QuantileReport {
  bool defined = false;
  size_t sample_size = 0;
  double q05 = 0.0;
  double q25 = 0.0;
  double q50 = 0.0;
  double q75 = 0.0;
  double q95 = 0.0;
  std::string method = "hyndman_fan_type_7_linear";
  std::string note;
};

struct SchemeRoundEstimate {
  std::string scheme_id;
  double raw_ratio = 0.0;
  double corrected_ratio = 0.0;
  double correction_scale = 1.0;
  double adjusted_rare = 0.0;
  double effective_total = 0.0;
  bool measurable = false;
};

struct RoundEstimate {
  int round = 0;
  std::string site_type;
  double raw_ratio = 0.0;
  double estimate = 0.0;
  double corrected_ratio = 0.0;
  double stabilized_ratio = 0.0;
  double correction_scale = 1.0;
  long long rare_calls = 0;
  long long total_calls = 0;
  double adjusted_rare = 0.0;
  double effective_total = 0.0;
  int cell_count = 0;
  int row_count = 0;
  int station_count = 0;
  bool measurable = false;
  bool imputed = false;
  std::string determinability = "observed";
  bool acceptable = false;
  std::string acceptance_status;
  double stability_coefficient = 1.0;
  double robust_z = 0.0;
  double scheme_range = 0.0;
  double scheme_cv = 0.0;
  std::vector<SchemeRoundEstimate> scheme_values;
  QuantileReport scheme_quantiles;
};

struct SiteSeries {
  std::string site_type;
  std::vector<RoundEstimate> rounds;
  QuantileReport estimate_quantiles;
  std::vector<std::string> slices;
};

struct SliceContribution {
  std::string site_type;
  std::string time_band;
  std::string slice_id;
  int round = 0;
  double target_weight = 0.0;
  double raw_ratio = 0.0;
  double corrected_ratio = 0.0;
  double correction_scale = 1.0;
  long long rare_calls = 0;
  long long total_calls = 0;
  double adjusted_rare = 0.0;
  double contribution_weight = 0.0;
  double weighted_contribution = 0.0;
  double baseline_rate = 0.0;
  double post_rate = 0.0;
  double shift_pp = 0.0;
  double likelihood_gain = 0.0;
  double responsibility_score = 0.0;
  bool slice_drift_detected = false;
  std::string round_scope;
  std::string evidence;
};

struct DriftEvent {
  std::string drift_id;
  std::string site_type;
  int first_round = 0;
  int last_round = 0;
  std::string direction = "up";
  double pre_rate = 0.0;
  double post_rate = 0.0;
  double effect_pp = 0.0;
  double likelihood_gain = 0.0;
  double confidence = 0.0;
  std::vector<std::string> responsible_slices;
  std::vector<SliceContribution> contributions;
  std::string basis;
};

struct RoundAccount {
  int round = 0;
  std::string site_type;
  std::string round_status = "stable";
  std::string drift_id;
  double site_raw_ratio = 0.0;
  double site_corrected_ratio = 0.0;
  double stability_coefficient = 1.0;
  std::vector<SliceContribution> slices;
  std::string basis;
};

struct DelayAttribution {
  std::string slice_id;
  std::string site_type;
  std::string time_band;
  long long delay_ms = 0;
  std::string mechanism = "fixed_report_delay";
  std::vector<int> affected_rounds;
  int start_round = 0;
  int end_round = 0;
  double naive_early_rate = 0.0;
  double corrected_rate = 0.0;
  double estimated_underestimation_pp = 0.0;
  double correction_scale = 1.0;
  double backfill_share = 0.0;
  double confidence = 0.0;
  std::string classification;
  std::string evidence;
};

struct RepresentativenessAttribution {
  std::string slice_id;
  std::string site_type;
  std::string time_band;
  double target_weight = 0.0;
  double observed_weight = 0.0;
  double weight_gap = 0.0;
  double weighted_rate = 0.0;
  double pooled_rate = 0.0;
  double composition_bias_pp = 0.0;
  std::vector<int> affected_rounds;
  int start_round = 0;
  int end_round = 0;
  std::string mechanism = "time_band_undersampling";
  std::string evidence;
};

struct RecollectItem {
  std::string site_type;
  std::vector<std::string> slices;
  std::string priority;
  std::vector<int> rounds;
  std::vector<std::string> reasons;
  std::string action;
};

struct AcceptanceInterval {
  std::string site_type;
  int start_round = 0;
  int end_round = 0;
  int round_count = 0;
  std::string status = "accepted";
};

struct EdgeDiagnosis {
  int round_count = 0;
  int catalog_slice_count = 0;
  int observed_cell_count = 0;
  int zero_season_sites = 0;
  int zero_total_rounds = 0;
  int single_observation_slices = 0;
  std::vector<std::string> notes;
  bool completed = true;
};

struct RuntimeInfo {
  double wall_seconds = 0.0;
  long long peak_rss_kb = 0;
  size_t input_rows = 0;
  size_t cell_count = 0;
  int scheme_count = 0;
};

struct DiagnosticResult {
  int schema_version = kSchemaVersion;
  std::string generated_by = "wetland-acoustic-diagnostic";
  std::string input_digest;
  std::string scheme_digest;
  std::vector<int> rounds;
  std::vector<std::string> site_types;
  std::vector<std::string> time_bands;
  std::vector<std::string> slice_ids;
  std::vector<Scheme> schemes;
  std::vector<SiteSeries> site_series;
  std::vector<DriftEvent> drift_events;
  std::vector<RoundAccount> round_accounts;
  std::vector<DelayAttribution> delay_attributions;
  std::vector<RepresentativenessAttribution> representativeness_attributions;
  std::vector<RecollectItem> recollect_list;
  std::vector<AcceptanceInterval> acceptable_intervals;
  EdgeDiagnosis edge;
  RuntimeInfo runtime;
  std::vector<std::string> warnings;
};

struct LoadedInput {
  std::vector<ReportRow> rows;
  std::map<CellKey, CellAggregate> cells;
  std::vector<int> rounds;
  std::vector<std::string> site_types;
  std::vector<std::string> time_bands;
  std::vector<std::string> slice_ids;
  size_t parse_errors = 0;
  std::string digest;
};

double quantileLinear(const std::vector<double>& sorted_values, double probability);
QuantileReport makeQuantileReport(std::vector<double> values, const std::string& note = "");
long long peakRssKb();

}  // namespace acoustic
