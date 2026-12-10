#pragma once

#include <cstdint>
#include <optional>
#include <string>
#include <vector>

namespace gsb {

struct CopySpec {
    std::string id;
    std::vector<double> exposure_lengths_s;
    std::vector<double> boundaries_s;
};

struct Criteria {
    double max_drift_relative = 0.008;
    double max_quantile_relative = 0.03;
    double max_tail_relative = 0.05;
    double max_time_ratio = 3.0;
    double max_memory_ratio = 1.5;
    double hard_max_time_ratio = 4.0;
    double hard_max_memory_ratio = 1.9;
    double time_swap_step = 0.3;
    double memory_swap_step = 0.1;
    double min_tail_correction_fraction = 0.01;
    std::vector<double> quantile_probabilities = {
        0.10, 0.20, 0.30, 0.40, 0.50, 0.60, 0.70, 0.80, 0.90
    };
    bool require_performance_evidence = true;
};

struct CampaignConfig {
    std::string source_path;
    std::string observations_path;
    std::string reference_path;
    std::string output_path;
    std::string ledger_csv_path;
    std::vector<CopySpec> copies;
    Criteria criteria;
};

struct ConfigLoadResult {
    bool ok = false;
    CampaignConfig config;
    std::string error;
};

struct RunOptions {
    std::string output_json;
    std::string ledger_csv;
    std::optional<double> baseline_time_ms;
};

struct SegmentReport {
    std::string copy_id;
    std::string segment_id;
    double start_s = 0.0;
    double end_s = 0.0;
    double exposure_s = 0.0;
    double observed_count = 0.0;
    double compensated_count = 0.0;
    double observed_rate = 0.0;
    double compensated_rate = 0.0;
    double tail_contribution_ratio = 0.0;
    std::uint64_t interval_count = 0;
    std::uint64_t saturated_interval_count = 0;
    std::uint64_t split_interval_count = 0;
    std::uint64_t excluded_interval_count = 0;
    std::vector<std::string> reasons;
    std::vector<std::string> sample_interval_ids;
};

struct CopyReport {
    std::string id;
    std::size_t order = 0;
    std::vector<double> exposure_lengths_s;
    std::vector<double> boundaries_s;
    std::uint64_t rows_seen = 0;
    std::uint64_t trusted_intervals = 0;
    std::uint64_t untrusted_intervals = 0;
    double trusted_exposure_s = 0.0;
    double observed_count = 0.0;
    double compensated_count = 0.0;
    double observed_rate = 0.0;
    double compensated_rate = 0.0;
    double truncated_tail_correction = 0.0;
    double middle_correction = 0.0;
    bool rate_available = false;
    std::string rate_status;
    std::string drift_source;
};

struct TailComparison {
    std::string copy_id;
    double exposure_s = 0.0;
    int saturation_cap = 0;
    std::uint64_t saturated_intervals = 0;
    double estimated_tail_fraction = 0.0;
    double reference_tail_fraction = 0.0;
    double relative_deviation = 0.0;
    std::uint64_t reference_conditional_samples = 0;
    bool above_30_percent = false;
    bool reference_available = false;
};

struct QuantileComparison {
    std::string copy_id;
    std::string segment_id;
    double probability = 0.0;
    double compensated_quantile = 0.0;
    double reference_quantile = 0.0;
    double relative_deviation = 0.0;
};

struct StabilityRecord {
    std::string category;
    bool observed = false;
    std::uint64_t occurrences = 0;
    std::string disposition;
    std::string reproduction_rule;
    std::vector<std::string> sample_interval_ids;
};

struct AffectedSegment {
    std::string copy_id;
    std::string segment_id;
    std::vector<std::string> reasons;
    std::uint64_t affected_intervals = 0;
    std::uint64_t saturated_intervals = 0;
    std::uint64_t excluded_intervals = 0;
    std::vector<std::string> sample_interval_ids;
};

struct PerformanceReport {
    double elapsed_ms = 0.0;
    std::optional<double> baseline_time_ms;
    std::optional<double> time_ratio;
    std::uint64_t peak_rss_bytes = 0.0;
    std::uint64_t input_bytes = 0.0;
    double memory_ratio = 0.0;
    double allowed_memory_ratio_at_time = 0.0;
    bool time_ok = false;
    bool memory_ok = false;
    bool verified = false;
};

struct CampaignReport {
    std::vector<CopyReport> copies;
    std::vector<SegmentReport> segments;
    std::vector<TailComparison> tail_comparisons;
    std::vector<QuantileComparison> quantile_comparisons;
    std::vector<AffectedSegment> affected_segments;
    std::vector<StabilityRecord> stability_records;
    double total_trusted_exposure_s = 0.0;
    double total_observed_count = 0.0;
    double total_compensated_count = 0.0;
    double observed_rate = 0.0;
    double compensated_rate = 0.0;
    double tail_correction_fraction = 0.0;
    double drift_min_rate = 0.0;
    double drift_max_rate = 0.0;
    double drift_relative_range = 0.0;
    double observed_drift_relative_range = 0.0;
    bool drift_covers_all_copies = false;
    bool monotonic_increasing = false;
    double drift_spearman = 0.0;
    double max_quantile_relative_deviation = 0.0;
    double max_tail_relative_deviation = 0.0;
    double max_tail_relative_deviation_above_30_percent = 0.0;
    PerformanceReport performance;
    bool published = false;
    std::string publication_decision;
    std::vector<std::string> publication_reasons;
};

ConfigLoadResult loadConfig(const std::string& path);

// Returns a complete, finite report. Detailed per-interval accounting is
// streamed to the JSON and optional CSV outputs.
CampaignReport runCampaign(const CampaignConfig& config,
                           const RunOptions& options,
                           std::string& error);

double poissonPmf(int k, double mean);
double poissonSurvival(int cap, double mean);
double poissonConditionalMean(int cap, double mean);
double poissonConditionalQuantile(int cap, double mean, double probability);

double empiricalQuantile(const std::vector<double>& sorted_values, double probability);
double relativeDeviation(double measured, double reference, double scale_floor = 1e-12);

}  // namespace gsb
