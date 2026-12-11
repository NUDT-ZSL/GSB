#pragma once

#include <cstdint>
#include <map>
#include <ostream>
#include <string>
#include <unordered_map>
#include <vector>

namespace gauge_review {

struct Config {
    double confidence = 0.95;
    double interval_z = 2.8;
    double pass_threshold = 10.0;
    double outlier_z = 8.0;
    double bias_cell_z = 7.5;
    int min_bias_cells = 2;
    int threads = 1;
    std::string config_name = "canonical";
    std::string group_order = "canonical";
    std::string interval_config = "canonical";
};

struct Reading {
    std::string batch_id;
    std::string gauge_id;
    std::string operator_id;
    std::string part_id;
    std::string replicate_id;
    std::string timestamp;
    std::string anomaly_flag;
    double value = 0.0;
    std::uint32_t source_line = 0;
    bool marked = false;
};

struct ReferenceRow {
    std::string batch_id;
    std::string decision;
    double metric = 0.0;
    bool has_metric = false;
    bool has_decision = false;
};

struct OutlierDiagnostic {
    std::string batch_id;
    std::string operator_id;
    std::string part_id;
    std::string replicate_id;
    std::string timestamp;
    double value = 0.0;
    double zscore = 0.0;
    double replacement = 0.0;
    std::uint32_t line = 0;
    bool marked = false;
    bool excluded = true;
    bool imputed = true;
    std::string reason;
};

struct OffsetCellDiagnostic {
    std::string operator_id;
    std::string part_id;
    double operator_mean = 0.0;
    double peer_mean = 0.0;
    double offset = 0.0;
    int direction_sign = 1;
    double standard_error = 0.0;
    double zscore = 0.0;
    std::string reason = "operator_part_offset";
};

struct OperatorDiagnostic {
    std::string operator_id;
    double mean = 0.0;
    double effect = 0.0;
    double standard_error = 0.0;
    double zscore = 0.0;
    int readings = 0;
    bool flagged = false;
};

struct BiasDiagnostic {
    bool detected = false;
    std::string operator_id;
    double offset = 0.0;
    double effect_size = 0.0;
    double zscore = 0.0;
    std::string direction;
    std::string reason;
    std::vector<OperatorDiagnostic> operators;
    std::vector<OffsetCellDiagnostic> affected_combinations;
};

struct BoundaryEntry {
    std::string batch_id;
    std::string operator_id;
    std::string part_id;
    std::string combination;
    std::string reason;
    std::string detail;
    int readings = 0;
    double value = 0.0;
};

struct VarianceComponents {
    double repeatability = 0.0;
    double operator_component = 0.0;
    double interaction = 0.0;
    double reproducibility = 0.0;
    double part = 0.0;
    double grr = 0.0;
    double total = 0.0;
    double repeatability_sd = 0.0;
    double reproducibility_sd = 0.0;
    double grr_sd = 0.0;
    double total_sd = 0.0;
};

struct AnovaTable {
    double ss_operator = 0.0;
    double ss_part = 0.0;
    double ss_interaction = 0.0;
    double ss_repeatability = 0.0;
    double ms_operator = 0.0;
    double ms_part = 0.0;
    double ms_interaction = 0.0;
    double ms_repeatability = 0.0;
    int df_operator = 0;
    int df_part = 0;
    int df_interaction = 0;
    int df_repeatability = 0;
    int repeat_effective = 0;
    int operator_effective = 0;
    int part_effective = 0;
};

struct MetricSummary {
    bool defined = false;
    std::string primary = "study_percent_grr";
    double percent_grr = 0.0;
    double combined_metric = 0.0;
    double study_percent_grr = 0.0;
    double tolerance_percent_grr = 0.0;
    bool tolerance_available = false;
    double tolerance = 0.0;
    double capability_index = 0.0;
    double standard_error = 0.0;
    double ci95_low = 0.0;
    double ci95_high = 0.0;
    double ci95_width = 0.0;
    double nominal_coverage = 0.95;
    double z_used = 2.8;
    std::string interval_method = "satterthwaite-delta-conservative";
};

struct ReferenceComparison {
    bool found = false;
    bool has_metric = false;
    bool has_decision = false;
    bool decision_match = false;
    bool covers = false;
    double metric_abs_diff = 0.0;
    double metric_rel_diff = 0.0;
    std::string reference_decision;
};

struct BatchResult {
    std::string batch_id;
    std::string gauge_id;
    bool eligible = false;
    bool available = false;
    std::string decision = "not_evaluated";
    std::vector<std::string> decision_reasons;
    int n_operators = 0;
    int n_parts = 0;
    int n_cells = 0;
    int n_readings = 0;
    int n_analyzed_readings = 0;
    int n_retained_readings = 0;
    bool tolerance_available = false;
    double tolerance = 0.0;
    double repeatability_variance = 0.0;
    double reproducibility_variance = 0.0;
    double combined_metric = 0.0;
    double percent_grr = 0.0;
    double ci95_low = 0.0;
    double ci95_high = 0.0;
    VarianceComponents variance_components;
    AnovaTable anova;
    MetricSummary metric;
    BiasDiagnostic bias;
    std::vector<OutlierDiagnostic> outliers;
    std::vector<BoundaryEntry> boundary_exclusions;
    std::vector<std::string> missing_cells;
    ReferenceComparison reference;
};

struct ParseIssue {
    std::string kind;
    std::uint32_t line = 0;
    std::string detail;
};

struct Summary {
    int batch_count = 0;
    long long total_readings = 0;
    int evaluated_batches = 0;
    int boundary_batches = 0;
    int pass_batches = 0;
    int retest_batches = 0;
    int not_evaluated_batches = 0;
    int reference_batches = 0;
    int reference_decisions = 0;
    int decision_mismatches = 0;
    int coverage_n = 0;
    int coverage_covered = 0;
    double coverage_ratio = 0.0;
    double maximum_metric_abs_error = 0.0;
    double mean_metric_abs_error = 0.0;
    int outlier_count = 0;
    int outlier_batches = 0;
    int bias_batches = 0;
    int bias_combinations = 0;
    int boundary_combinations = 0;
    long long malformed_rows = 0;
    long long nonfinite_values = 0;
    long long missing_fields = 0;
    long long silent_boundary_drops = 0;
    double pass_threshold = 10.0;
    std::string group_order = "canonical";
    std::string interval_config = "canonical";
};

struct ReviewReport {
    std::string schema = "gsb.gage-rr.v1";
    std::string kernel = "gage_rr/1.0";
    Config config;
    std::vector<BatchResult> batches;
    Summary summary;
    std::vector<BoundaryEntry> boundary_list;
    std::vector<OutlierDiagnostic> outlier_list;
    std::vector<BiasDiagnostic> bias_list;
    std::vector<ParseIssue> parse_issues;
    long long parse_ns = 0;
    long long analyze_ns = 0;
    long long elapsed_ns = 0;
    double peak_rss_mib = 0.0;
};

std::unordered_map<std::string, ReferenceRow> parse_reference(
    const std::string& path, std::string& error);

ReviewReport review_ledger(
    const std::string& ledger_path,
    const std::unordered_map<std::string, ReferenceRow>& references,
    const Config& config,
    std::string& error);

std::string render_json(const ReviewReport& report, bool include_timing);
void write_json(std::ostream& out, const ReviewReport& report,
                bool include_timing);
std::string render_csv(const ReviewReport& report);

double median_value(std::vector<double> values);
double normal_quantile(double probability);
double peak_rss_mib();
long long now_ns();

}  // namespace gauge_review
