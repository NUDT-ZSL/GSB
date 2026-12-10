#pragma once

#include <cstdint>
#include <limits>
#include <map>
#include <string>
#include <unordered_map>
#include <vector>

namespace ad {

constexpr double kNaN = std::numeric_limits<double>::quiet_NaN();

struct Record {
    std::string id;
    double area = 0.0;
    int layer = 0;
    std::string layer_name;
    double x = 0.0;
    double y = 0.0;
    std::string zone;
    // 0 = complete, 1 = partial, 2 = missing
    int completeness = 0;
    std::vector<double> observed_count;
    std::vector<char> observed;
    std::string source_status;
};

struct FrameUnit {
    std::string id;
    double area = 0.0;
    int layer = 0;
    std::string layer_name;
    double x = 0.0;
    double y = 0.0;
    std::string zone;
};

struct LayerSplit {
    std::string id;
    std::vector<std::string> group_names;
    std::unordered_map<int, int> by_number;
    std::unordered_map<std::string, int> by_name;

    int group_for(int layer_number, const std::string& layer_name) const;
};

struct AreaScheme {
    std::string id;
    std::vector<double> edges;
    std::vector<std::string> names;

    int bin(double area) const;
};

struct ZoneRule {
    bool enabled = false;
    char axis = 'x';
    double split = 0.0;
    std::string low_name = "west";
    std::string high_name = "east";
};

struct Config {
    std::vector<std::string> categories;
    std::vector<LayerSplit> layer_splits;
    std::vector<AreaScheme> area_schemes;
    std::string main_layer_split_id;
    std::string main_area_scheme_id;

    int bootstrap_reps = 200;
    int coverage_experiments = 200;
    int coverage_sample_size = 12000;
    double confidence = 0.95;
    double ci_inflation = 1.25;
    std::map<std::string, double> ci_inflation_by_category;
    std::uint64_t seed = 20261211ULL;

    int k_neighbors = 12;
    double grid_size_m = 10.0;
    double tile_size_m = 18.0;
    double selection_response_threshold = 0.80;
    double group_response_threshold = 0.85;
    double selection_relative_threshold = 0.005;
    double zone_gap_threshold = 0.15;
    int supplementary_limit = 10000;
    int batch_size = 4096;

    std::string frame_file;
    ZoneRule zone_rule;
};

struct Dataset {
    Config cfg;
    std::vector<Record> records;
    std::vector<FrameUnit> frame;
    std::vector<std::string> zones;
    std::unordered_map<std::string, int> zone_index;
    double frame_area = 0.0;
    double sampled_area = 0.0;
    double load_ms = 0.0;
    double impute_ms = 0.0;
};

struct Paths {
    std::string records;
    std::string frame;
    std::string config;
    std::string reference;
};

struct ImputeResult {
    std::vector<char> in_sample;
    // Effective category count: observed count, or predicted density * area.
    std::vector<double> value;
    // Predicted density for unobserved categories; NaN when a count is observed.
    std::vector<double> predicted_density;
    double elapsed_ms = 0.0;
};

struct GroupRow {
    int layer_group = 0;
    int area_bin = 0;
    std::string layer_group_name;
    std::string area_bin_name;
    double frame_area = 0.0;
    double sample_area = 0.0;
    double response_rate = 0.0;
    std::vector<double> density;
    std::vector<double> count_estimate;
    std::vector<double> naive_density;
    std::vector<char> selection_effect;
    std::vector<std::string> attribution;
};

struct ComboResult {
    std::string combination_id;
    std::string layer_split_id;
    std::string area_scheme_id;
    std::vector<double> count_estimate;
    std::vector<double> density;
    std::vector<double> ci_low;
    std::vector<double> ci_high;
    double ci_total_low = 0.0;
    double ci_total_high = 0.0;
    std::vector<double> naive_pooled_density;
    std::vector<double> response_rate;
    std::vector<GroupRow> groups;
    double total_area = 0.0;
    double median_ci_width = 0.0;
};

struct ZoneDensity {
    std::string zone;
    double frame_area = 0.0;
    double sample_area = 0.0;
    double response_rate = 0.0;
    double density = 0.0;
};

struct CategoryDiagnostic {
    std::string category;
    double density = 0.0;
    double ci_low = 0.0;
    double ci_high = 0.0;
    double count_estimate = 0.0;
    double naive_pooled_density = 0.0;
    double complete_case_density = 0.0;
    double selection_bias_density = 0.0;
    double selection_bias_relative = 0.0;
    double bias_contribution_share = 0.0;
    double response_rate = 0.0;
    double low_response_area_share = 0.0;
    double zone_gap_relative = 0.0;
    std::string attribution = "none";
    bool selection_effect = false;
    std::vector<ZoneDensity> zones;
};

struct SelectionResult {
    std::vector<CategoryDiagnostic> categories;
    std::vector<char> record_selection_flag;
    std::vector<std::vector<char>> record_category_flag;
    std::vector<std::string> record_selection_reason;
    std::vector<std::string> flagged_ids;
    std::vector<std::string> supplement_ids;
    double flagged_frame_area = 0.0;
    double low_response_frame_area = 0.0;
};

struct CoverageRun {
    int experiment = 0;
    std::vector<double> estimate;
    std::vector<double> ci_low;
    std::vector<double> ci_high;
    std::vector<char> covered;
    std::vector<double> width;
};

struct CoverageResult {
    int experiments = 0;
    int sample_size = 0;
    int coverage_window = 40;
    std::vector<std::string> categories;
    std::vector<double> coverage;
    std::vector<double> coverage_adjacent_max_pp;
    std::vector<double> median_width;
    std::vector<double> width_ratio_to_min_median;
    std::vector<CoverageRun> runs;
};

struct Performance {
    double total_records = 0.0;
    double load_ms = 0.0;
    double impute_ms = 0.0;
    double estimate_ms = 0.0;
    double core_ms = 0.0;
    double end_to_end_ms = 0.0;
    double core_records_per_second = 0.0;
    double end_to_end_records_per_second = 0.0;
    double p95_batch_ms = 0.0;
    double peak_rss_mib = 0.0;
    int batches = 0;
};

struct Reference {
    bool loaded = false;
    double total_area = 0.0;
    std::vector<std::string> categories;
    std::vector<double> density;
    std::vector<double> count;
    std::map<std::string, double> density_by_name;
    std::map<std::string, double> count_by_name;
};

// IO/config.
Config load_config(const std::string& path);
Dataset load_dataset(const Paths& paths);
Reference load_reference(const std::string& path);
void align_reference(Reference& reference, const std::vector<std::string>& category_order);
void write_dataset_manifest(const Dataset& ds, const std::string& path);

// Core estimator.
ImputeResult compute_imputation(const Dataset& ds, const std::vector<int>& sample_idx,
                                bool predict_missing = true);
ComboResult estimate_combo(const Dataset& ds, const std::vector<int>& sample_idx,
                           const ImputeResult& impute, const LayerSplit& split,
                           const AreaScheme& scheme, int bootstrap_reps,
                           double confidence, std::uint64_t seed);
SelectionResult analyze_selection(const Dataset& ds, const std::vector<int>& sample_idx,
                                  const ImputeResult& impute, const ComboResult& main,
                                  const LayerSplit& split, const AreaScheme& scheme);
CoverageResult run_coverage(const Dataset& ds, const Reference& reference,
                            int experiments, int sample_size, int bootstrap_reps,
                            double confidence, std::uint64_t seed);

// Reporting.
void write_summary_json(const Dataset& ds, const ComboResult& main,
                        const std::vector<ComboResult>& combos,
                        const SelectionResult& selection, const Reference& reference,
                        const Performance& perf, const std::string& path);
void write_groups_json(const Dataset& ds, const std::vector<ComboResult>& combos,
                       const std::string& path);
void write_details_jsonl(const Dataset& ds, const ImputeResult& impute,
                         const ComboResult& main, const SelectionResult& selection,
                         const LayerSplit& split, const AreaScheme& scheme,
                         const std::string& path);
void write_supplementary_json(const Dataset& ds, const ImputeResult& impute,
                              const SelectionResult& selection,
                              const LayerSplit& split, const AreaScheme& scheme,
                              const std::string& path);
void write_coverage_json(const CoverageResult& coverage, const std::string& path);

// Deterministic RNG.
class Rng {
public:
    explicit Rng(std::uint64_t seed);
    std::uint64_t next();
    std::uint32_t next_below(std::uint32_t bound);
    double uniform();

private:
    std::uint64_t state_;
};

double now_ms();
double current_peak_rss_mib();
double percentile(std::vector<double> values, double q);

}  // namespace ad
