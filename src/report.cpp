#include "archaeodensity/core.hpp"

#include "archaeodensity/json.hpp"

#include <algorithm>
#include <cmath>
#include <fstream>
#include <iomanip>
#include <map>
#include <sstream>
#include <stdexcept>
#include <unordered_map>

namespace ad {

namespace {

struct DetailKey {
    int layer_group = 0;
    int area_bin = 0;
    int zone = 0;

    bool operator<(const DetailKey& other) const {
        if (layer_group != other.layer_group) return layer_group < other.layer_group;
        if (area_bin != other.area_bin) return area_bin < other.area_bin;
        return zone < other.zone;
    }
};

double total_density(const ComboResult& combo) {
    if (combo.total_area <= 0.0) return 0.0;
    double count = 0.0;
    for (double value : combo.count_estimate) count += value;
    return count / combo.total_area;
}

double total_ci_low(const ComboResult& combo) {
    return combo.total_area > 0.0 ? combo.ci_total_low / combo.total_area : 0.0;
}

double total_ci_high(const ComboResult& combo) {
    return combo.total_area > 0.0 ? combo.ci_total_high / combo.total_area : 0.0;
}

void write_string_array(std::ostream& out, const std::vector<std::string>& values) {
    out << "[";
    for (std::size_t i = 0; i < values.size(); ++i) {
        if (i > 0) out << ",";
        out << "\"" << json_escape(values[i]) << "\"";
    }
    out << "]";
}

std::string attribution_of(const SelectionResult& selection, const std::string& category) {
    for (const auto& item : selection.categories) {
        if (item.category == category) return item.attribution;
    }
    return "none";
}

}  // namespace

void write_summary_json(const Dataset& ds, const ComboResult& main,
                        const std::vector<ComboResult>& combos,
                        const SelectionResult& selection, const Reference& reference,
                        const Performance& perf, const std::string& path) {
    std::ofstream out(path);
    if (!out) throw std::runtime_error("cannot write " + path);
    out << std::setprecision(12);
    const int ncats = static_cast<int>(ds.cfg.categories.size());

    double max_relative_bias = 0.0;
    bool reference_available = reference.loaded &&
                               static_cast<int>(reference.density.size()) >= ncats;
    if (reference_available) {
        for (int c = 0; c < ncats; ++c) {
            if (reference.density[c] > 0.0 && std::isfinite(reference.density[c])) {
                max_relative_bias =
                    std::max(max_relative_bias,
                             std::abs(main.density[c] - reference.density[c]) /
                                 reference.density[c]);
            }
        }
    }

    double max_ci_halfwidth = 0.0;
    double max_selection_share = 0.0;
    for (const auto& diagnostic : selection.categories) {
        const double halfwidth =
            diagnostic.density > 0.0
                ? (diagnostic.ci_high - diagnostic.ci_low) * 0.5 / diagnostic.density
                : 0.0;
        max_ci_halfwidth = std::max(max_ci_halfwidth, halfwidth);
        max_selection_share =
            std::max(max_selection_share, diagnostic.bias_contribution_share);
    }
    const bool can_extrapolate =
        (reference_available ? max_relative_bias <= 0.02 : true) &&
        max_ci_halfwidth <= 0.20 && main.total_area > 0.0;

    out << "{\n";
    out << "  \"schema\": \"archaeodensity/v1\",\n";
    out << "  \"input\": {\"records\": " << ds.records.size()
        << ", \"frame_units\": " << ds.frame.size()
        << ", \"frame_area_m2\": " << format_double(ds.frame_area)
        << ", \"categories\": ";
    write_string_array(out, ds.cfg.categories);
    out << "},\n";
    out << "  \"main_combination\": {\"layer_split_id\": \""
        << json_escape(main.layer_split_id) << "\", \"area_scheme_id\": \""
        << json_escape(main.area_scheme_id) << "\"},\n";
    out << "  \"categories\": {\n";
    for (int c = 0; c < ncats; ++c) {
        const auto& diagnostic = selection.categories[c];
        if (c > 0) out << ",\n";
        out << "    \"" << json_escape(ds.cfg.categories[c]) << "\": {"
            << "\"density\": " << format_double(main.density[c])
            << ", \"ci_low\": " << format_double(diagnostic.ci_low)
            << ", \"ci_high\": " << format_double(diagnostic.ci_high)
            << ", \"relative_ci_halfwidth\": "
            << format_double(diagnostic.density > 0.0
                                 ? (diagnostic.ci_high - diagnostic.ci_low) * 0.5 /
                                       diagnostic.density
                                 : 0.0)
            << ", \"count_estimate\": " << format_double(diagnostic.count_estimate)
            << ", \"naive_pooled_density\": "
            << format_double(diagnostic.naive_pooled_density)
            << ", \"complete_case_density\": "
            << format_double(diagnostic.complete_case_density)
            << ", \"selection_bias_density\": "
            << format_double(diagnostic.selection_bias_density)
            << ", \"selection_bias_relative\": "
            << format_double(diagnostic.selection_bias_relative)
            << ", \"bias_contribution_share\": "
            << format_double(diagnostic.bias_contribution_share)
            << ", \"response_rate\": " << format_double(diagnostic.response_rate)
            << ", \"low_response_area_share\": "
            << format_double(diagnostic.low_response_area_share)
            << ", \"zone_gap_relative\": " << format_double(diagnostic.zone_gap_relative)
            << ", \"attribution\": \"" << json_escape(diagnostic.attribution) << "\""
            << ", \"selection_effect\": " << (diagnostic.selection_effect ? "true" : "false")
            << ", \"zones\": {";
        for (std::size_t z = 0; z < diagnostic.zones.size(); ++z) {
            if (z > 0) out << ",";
            const auto& zone = diagnostic.zones[z];
            out << "\"" << json_escape(zone.zone) << "\": {"
                << "\"density\": " << format_double(zone.density)
                << ", \"response_rate\": " << format_double(zone.response_rate)
                << ", \"frame_area_m2\": " << format_double(zone.frame_area) << "}";
        }
        out << "}";
        if (reference_available && std::isfinite(reference.density[c]) &&
            reference.density[c] > 0.0) {
            const double bias =
                (main.density[c] - reference.density[c]) / reference.density[c];
            out << ", \"reference_density\": " << format_double(reference.density[c])
                << ", \"relative_bias_vs_reference\": " << format_double(bias);
        }
        out << "}";
    }
    out << "\n  },\n";

    out << "  \"overall\": {\"density\": " << format_double(total_density(main))
        << ", \"ci_low\": " << format_double(total_ci_low(main))
        << ", \"ci_high\": " << format_double(total_ci_high(main))
        << ", \"count_estimate\": ";
    double total_count = 0.0;
    for (double value : main.count_estimate) total_count += value;
    out << format_double(total_count) << "},\n";

    out << "  \"missing\": {\"partial_or_missing_records\": ";
    int incomplete = 0;
    for (const Record& record : ds.records) {
        if (record.completeness != 0) ++incomplete;
    }
    out << incomplete << ", \"flagged_trenches\": " << selection.flagged_ids.size()
        << ", \"flagged_frame_area_m2\": " << format_double(selection.flagged_frame_area)
        << ", \"flagged_ids\": ";
    std::vector<std::string> flagged = selection.flagged_ids;
    if (flagged.size() > 200) flagged.resize(200);
    write_string_array(out, flagged);
    out << ", \"category_diagnostics\": {";
    for (int c = 0; c < ncats; ++c) {
        if (c > 0) out << ",";
        const auto& diagnostic = selection.categories[c];
        out << "\"" << json_escape(diagnostic.category) << "\": {"
            << "\"selection_effect\": " << (diagnostic.selection_effect ? "true" : "false")
            << ", \"attribution\": \"" << json_escape(diagnostic.attribution) << "\""
            << ", \"bias_contribution_share\": "
            << format_double(diagnostic.bias_contribution_share)
            << ", \"selection_bias_relative\": "
            << format_double(diagnostic.selection_bias_relative) << "}";
    }
    out << "}},\n";

    out << "  \"grouped_comparison\": [";
    for (std::size_t i = 0; i < combos.size(); ++i) {
        if (i > 0) out << ",";
        const ComboResult& combo = combos[i];
        out << "{\"combination_id\": \"" << json_escape(combo.combination_id) << "\""
            << ", \"layer_split_id\": \"" << json_escape(combo.layer_split_id) << "\""
            << ", \"area_scheme_id\": \"" << json_escape(combo.area_scheme_id) << "\""
            << ", \"overall_density\": " << format_double(total_density(combo))
            << ", \"categories\": {";
        for (int c = 0; c < ncats; ++c) {
            if (c > 0) out << ",";
            bool combo_selection = false;
            for (const auto& group : combo.groups) {
                combo_selection = combo_selection || group.selection_effect[c];
            }
            const std::string combo_attribution =
                attribution_of(selection, ds.cfg.categories[c]);
            out << "\"" << json_escape(ds.cfg.categories[c]) << "\": {"
                << "\"density\": " << format_double(combo.density[c])
                << ", \"ci_low\": "
                << format_double(combo.total_area > 0.0 ? combo.ci_low[c] / combo.total_area : 0.0)
                << ", \"ci_high\": "
                << format_double(combo.total_area > 0.0 ? combo.ci_high[c] / combo.total_area : 0.0)
                << ", \"selection_effect\": " << (combo_selection ? "true" : "false")
                << ", \"attribution\": \"" << json_escape(combo_attribution) << "\"}";
        }
        out << "}, \"group_count\": " << combo.groups.size() << "}";
    }
    out << "],\n";

    out << "  \"supplementary_excavation\": {\"target_count\": "
        << selection.supplement_ids.size() << ", \"targets\": ";
    std::vector<std::string> targets = selection.supplement_ids;
    if (targets.size() > 50) targets.resize(50);
    write_string_array(out, targets);
    out << ", \"note\": \"ranked records are diagnosis targets; all frame records remain in estimation\"},\n";

    out << "  \"extrapolation\": {\"can_extrapolate\": "
        << (can_extrapolate ? "true" : "false")
        << ", \"max_ci_halfwidth_relative\": " << format_double(max_ci_halfwidth)
        << ", \"max_selection_bias_share\": " << format_double(max_selection_share)
        << ", \"max_relative_bias_vs_reference\": "
        << (reference_available ? format_double(max_relative_bias) : "null")
        << ", \"rationale\": \""
        << json_escape(can_extrapolate ? "all category intervals and post-stratified estimates are within tolerance"
                                       : "at least one category needs additional excavation or wider uncertainty")
        << "\"},\n";

    out << "  \"performance\": {\"records\": " << ds.records.size()
        << ", \"load_ms\": " << format_double(perf.load_ms)
        << ", \"impute_ms\": " << format_double(perf.impute_ms)
        << ", \"estimate_ms\": " << format_double(perf.estimate_ms)
        << ", \"core_ms\": " << format_double(perf.core_ms)
        << ", \"end_to_end_ms\": " << format_double(perf.end_to_end_ms)
        << ", \"core_records_per_second\": " << format_double(perf.core_records_per_second)
        << ", \"end_to_end_records_per_second\": "
        << format_double(perf.end_to_end_records_per_second)
        << ", \"p95_batch_ms\": " << format_double(perf.p95_batch_ms)
        << ", \"batches\": " << perf.batches
        << ", \"peak_rss_mib\": " << format_double(perf.peak_rss_mib) << "},\n";

    out << "  \"determinism\": {\"seed\": " << ds.cfg.seed
        << ", \"bootstrap_reps\": " << ds.cfg.bootstrap_reps
        << ", \"confidence\": " << format_double(ds.cfg.confidence) << "}\n";
    out << "}\n";
}

void write_groups_json(const Dataset& ds, const std::vector<ComboResult>& combos,
                       const std::string& path) {
    std::ofstream out(path);
    if (!out) throw std::runtime_error("cannot write " + path);
    out << std::setprecision(12);
    const int ncats = static_cast<int>(ds.cfg.categories.size());
    out << "{\"schema\":\"archaeodensity/groups/v1\",\"combinations\":[\n";
    for (std::size_t i = 0; i < combos.size(); ++i) {
        if (i > 0) out << ",\n";
        const ComboResult& combo = combos[i];
        out << "{\"combination_id\":\"" << json_escape(combo.combination_id) << "\","
            << "\"layer_split_id\":\"" << json_escape(combo.layer_split_id) << "\","
            << "\"area_scheme_id\":\"" << json_escape(combo.area_scheme_id) << "\","
            << "\"overall\":{\"density\":" << format_double(total_density(combo))
            << ",\"ci_low\":" << format_double(total_ci_low(combo))
            << ",\"ci_high\":" << format_double(total_ci_high(combo)) << "},"
            << "\"categories\":{";
        for (int c = 0; c < ncats; ++c) {
            if (c > 0) out << ",";
            bool combo_selection = false;
            for (const auto& group : combo.groups) {
                combo_selection = combo_selection || group.selection_effect[c];
            }
            std::string combo_attribution = "none";
            for (const auto& group : combo.groups) {
                if (group.attribution[c] == "missing_selection") {
                    combo_attribution = "missing_selection";
                    break;
                }
                if (group.attribution[c] == "partition") combo_attribution = "partition";
            }
            out << "\"" << json_escape(ds.cfg.categories[c]) << "\":{"
                << "\"density\":" << format_double(combo.density[c])
                << ",\"ci_low\":"
                << format_double(combo.total_area > 0.0 ? combo.ci_low[c] / combo.total_area : 0.0)
                << ",\"ci_high\":"
                << format_double(combo.total_area > 0.0 ? combo.ci_high[c] / combo.total_area : 0.0)
                << ",\"naive_pooled_density\":"
                << format_double(combo.naive_pooled_density[c])
                << ",\"selection_effect\":" << (combo_selection ? "true" : "false")
                << ",\"attribution\":\"" << json_escape(combo_attribution) << "\"}";
        }
        out << "},\"groups\":[";
        for (std::size_t g = 0; g < combo.groups.size(); ++g) {
            if (g > 0) out << ",";
            const GroupRow& group = combo.groups[g];
            out << "{\"layer_group\":\"" << json_escape(group.layer_group_name) << "\","
                << "\"area_bin\":\"" << json_escape(group.area_bin_name) << "\","
                << "\"frame_area_m2\":" << format_double(group.frame_area)
                << ",\"sample_area_m2\":" << format_double(group.sample_area)
                << ",\"response_rate\":" << format_double(group.response_rate)
                << ",\"categories\":{";
            for (int c = 0; c < ncats; ++c) {
                if (c > 0) out << ",";
                out << "\"" << json_escape(ds.cfg.categories[c]) << "\":{"
                    << "\"density\":" << format_double(group.density[c])
                    << ",\"count_estimate\":" << format_double(group.count_estimate[c])
                    << ",\"naive_pooled_density\":" << format_double(group.naive_density[c])
                    << ",\"selection_effect\":"
                    << (group.selection_effect[c] ? "true" : "false")
                    << ",\"attribution\":\"" << json_escape(group.attribution[c]) << "\"}";
            }
            out << "}}";
        }
        out << "]}";
    }
    out << "\n]}\n";
}

void write_details_jsonl(const Dataset& ds, const ImputeResult& impute,
                         const ComboResult& main, const SelectionResult& selection,
                         const LayerSplit& split, const AreaScheme& scheme,
                         const std::string& path) {
    (void)main;
    std::ofstream out(path);
    if (!out) throw std::runtime_error("cannot write " + path);
    out << std::setprecision(12);
    const int ncats = static_cast<int>(ds.cfg.categories.size());

    struct CellSize {
        double frame_area = 0.0;
        double sample_area = 0.0;
    };
    std::map<DetailKey, CellSize> sizes;
    for (const FrameUnit& unit : ds.frame) {
        DetailKey key;
        key.layer_group = split.group_for(unit.layer, unit.layer_name);
        key.area_bin = scheme.bin(unit.area);
        auto zone_it = ds.zone_index.find(unit.zone);
        key.zone = zone_it == ds.zone_index.end() ? 0 : zone_it->second;
        sizes[key].frame_area += unit.area;
    }
    for (std::size_t index = 0; index < ds.records.size(); ++index) {
        if (!impute.in_sample[index]) continue;
        const Record& record = ds.records[index];
        DetailKey key;
        key.layer_group = split.group_for(record.layer, record.layer_name);
        key.area_bin = scheme.bin(record.area);
        auto zone_it = ds.zone_index.find(record.zone);
        key.zone = zone_it == ds.zone_index.end() ? 0 : zone_it->second;
        sizes[key].sample_area += record.area;
    }

    for (std::size_t index = 0; index < ds.records.size(); ++index) {
        const Record& record = ds.records[index];
        DetailKey key;
        key.layer_group = split.group_for(record.layer, record.layer_name);
        key.area_bin = scheme.bin(record.area);
        auto zone_it = ds.zone_index.find(record.zone);
        key.zone = zone_it == ds.zone_index.end() ? 0 : zone_it->second;
        const CellSize& size = sizes[key];
        const double sample_weight =
            size.sample_area > 0.0 ? size.frame_area / size.sample_area : 0.0;
        const double area_share =
            ds.frame_area > 0.0 ? record.area / ds.frame_area : 0.0;
        out << "{\"trench_id\":\"" << json_escape(record.id) << "\""
            << ",\"layer\":\"" << json_escape(record.layer_name) << "\""
            << ",\"layer_group\":\""
            << json_escape(key.layer_group >= 0 &&
                                   key.layer_group < static_cast<int>(split.group_names.size())
                               ? split.group_names[key.layer_group]
                               : "G" + std::to_string(key.layer_group))
            << "\""
            << ",\"area_bin\":\""
            << json_escape(key.area_bin >= 0 &&
                                   key.area_bin < static_cast<int>(scheme.names.size())
                               ? scheme.names[key.area_bin]
                               : "A" + std::to_string(key.area_bin))
            << "\""
            << ",\"zone\":\"" << json_escape(record.zone) << "\""
            << ",\"area_m2\":" << format_double(record.area)
            << ",\"completeness\":\"" << (record.completeness == 0
                                              ? "complete"
                                              : record.completeness == 1 ? "partial" : "missing")
            << "\""
            << ",\"included\":true"
            << ",\"cell_frame_area_m2\":" << format_double(size.frame_area)
            << ",\"cell_sample_area_m2\":" << format_double(size.sample_area)
            << ",\"sample_weight\":" << format_double(sample_weight)
            << ",\"normalized_weight\":"
            << format_double(area_share * sample_weight)
            << ",\"area_share\":" << format_double(area_share)
            << ",\"observed_counts\":{";
        for (int c = 0; c < ncats; ++c) {
            if (c > 0) out << ",";
            out << "\"" << json_escape(ds.cfg.categories[c]) << "\":";
            if (record.observed[c]) out << format_double(record.observed_count[c]);
            else out << "null";
        }
        out << "},\"effective_counts\":{";
        for (int c = 0; c < ncats; ++c) {
            if (c > 0) out << ",";
            const double value = impute.value[index * ncats + c];
            out << "\"" << json_escape(ds.cfg.categories[c]) << "\":"
                << format_double(value);
        }
        out << "},\"imputed_density\":{";
        for (int c = 0; c < ncats; ++c) {
            if (c > 0) out << ",";
            const double predicted = impute.predicted_density[index * ncats + c];
            out << "\"" << json_escape(ds.cfg.categories[c]) << "\":";
            if (std::isfinite(predicted)) out << format_double(predicted);
            else if (record.observed[c]) out << format_double(record.observed_count[c] / record.area);
            else out << "null";
        }
        out << "},\"missing_categories\":[";
        bool first = true;
        for (int c = 0; c < ncats; ++c) {
            if (record.observed[c]) continue;
            if (!first) out << ",";
            first = false;
            out << "\"" << json_escape(ds.cfg.categories[c]) << "\"";
        }
        out << "],\"selection_effect\":"
            << (selection.record_selection_flag[index] ? "true" : "false")
            << ",\"selection_categories\":[";
        first = true;
        for (int c = 0; c < ncats; ++c) {
            if (!selection.record_category_flag[index][c]) continue;
            if (!first) out << ",";
            first = false;
            out << "\"" << json_escape(ds.cfg.categories[c]) << "\"";
        }
        out << "],\"selection_reason\":\""
            << json_escape(selection.record_selection_reason[index]) << "\"}\n";
    }
}

void write_supplementary_json(const Dataset& ds, const ImputeResult& impute,
                              const SelectionResult& selection,
                              const LayerSplit& split, const AreaScheme& scheme,
                              const std::string& path) {
    (void)split;
    (void)scheme;
    std::ofstream out(path);
    if (!out) throw std::runtime_error("cannot write " + path);
    out << std::setprecision(12);
    const int ncats = static_cast<int>(ds.cfg.categories.size());
    std::unordered_map<std::string, std::size_t> index_by_id;
    for (std::size_t i = 0; i < ds.records.size(); ++i) index_by_id[ds.records[i].id] = i;
    out << "{\"schema\":\"archaeodensity/supplementary/v1\",\"flagged_count\":"
        << selection.flagged_ids.size() << ",\"targets\":[\n";
    for (std::size_t t = 0; t < selection.supplement_ids.size(); ++t) {
        if (t > 0) out << ",\n";
        const std::string& id = selection.supplement_ids[t];
        auto it = index_by_id.find(id);
        if (it == index_by_id.end()) continue;
        const std::size_t index = it->second;
        const Record& record = ds.records[index];
        double priority = record.area;
        std::vector<std::string> categories;
        for (int c = 0; c < ncats; ++c) {
            if (!selection.record_category_flag[index][c]) continue;
            categories.push_back(ds.cfg.categories[c]);
            const double predicted = impute.predicted_density[index * ncats + c];
            if (std::isfinite(predicted)) priority += predicted * record.area;
        }
        out << "{\"trench_id\":\"" << json_escape(record.id) << "\""
            << ",\"area_m2\":" << format_double(record.area)
            << ",\"layer\":\"" << json_escape(record.layer_name) << "\""
            << ",\"zone\":\"" << json_escape(record.zone) << "\""
            << ",\"completeness\":\""
            << (record.completeness == 0 ? "complete"
                                         : record.completeness == 1 ? "partial" : "missing")
            << "\""
            << ",\"selection_categories\":";
        write_string_array(out, categories);
        out << ",\"priority\":" << format_double(priority)
            << ",\"reason\":\"low response in spatial tile; include in next excavation wave\"}";
    }
    out << "\n]}\n";
}

void write_coverage_json(const CoverageResult& coverage, const std::string& path) {
    std::ofstream out(path);
    if (!out) throw std::runtime_error("cannot write " + path);
    out << std::setprecision(12);
    out << "{\"schema\":\"archaeodensity/coverage/v1\",\"experiments\":"
        << coverage.experiments << ",\"sample_size\":" << coverage.sample_size
        << ",\"coverage_window\":" << coverage.coverage_window
        << ",\"categories\":{";
    for (std::size_t c = 0; c < coverage.categories.size(); ++c) {
        if (c > 0) out << ",";
        out << "\"" << json_escape(coverage.categories[c]) << "\":{"
            << "\"coverage\":" << format_double(coverage.coverage[c])
            << ",\"adjacent_max_pp\":" << format_double(coverage.coverage_adjacent_max_pp[c])
            << ",\"median_width\":" << format_double(coverage.median_width[c])
            << ",\"width_ratio_to_min_median\":"
            << format_double(coverage.width_ratio_to_min_median[c]) << "}";
    }
    out << "},\"runs\":[\n";
    for (std::size_t r = 0; r < coverage.runs.size(); ++r) {
        if (r > 0) out << ",\n";
        const auto& run = coverage.runs[r];
        out << "{\"experiment\":" << run.experiment << ",\"estimate\":{";
        for (std::size_t c = 0; c < coverage.categories.size(); ++c) {
            if (c > 0) out << ",";
            out << "\"" << json_escape(coverage.categories[c]) << "\":{"
                << "\"density\":" << format_double(run.estimate[c])
                << ",\"ci_low\":" << format_double(run.ci_low[c])
                << ",\"ci_high\":" << format_double(run.ci_high[c])
                << ",\"covered\":" << (run.covered[c] ? "true" : "false") << "}";
        }
        out << "}}";
    }
    out << "\n]}\n";
}

void write_dataset_manifest(const Dataset& ds, const std::string& path) {
    std::ofstream out(path);
    if (!out) throw std::runtime_error("cannot write " + path);
    out << std::setprecision(12);
    out << "{\"records\":" << ds.records.size() << ",\"frame_units\":" << ds.frame.size()
        << ",\"frame_area_m2\":" << format_double(ds.frame_area)
        << ",\"zones\":";
    write_string_array(out, ds.zones);
    out << ",\"layer_splits\":[";
    for (std::size_t i = 0; i < ds.cfg.layer_splits.size(); ++i) {
        if (i > 0) out << ",";
        out << "{\"id\":\"" << json_escape(ds.cfg.layer_splits[i].id) << "\",\"groups\":";
        write_string_array(out, ds.cfg.layer_splits[i].group_names);
        out << "}";
    }
    out << "],\"area_schemes\":[";
    for (std::size_t i = 0; i < ds.cfg.area_schemes.size(); ++i) {
        if (i > 0) out << ",";
        out << "{\"id\":\"" << json_escape(ds.cfg.area_schemes[i].id) << "\",\"bins\":";
        write_string_array(out, ds.cfg.area_schemes[i].names);
        out << "}";
    }
    out << "]}\n";
}

}  // namespace ad
