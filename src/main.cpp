#include "archaeodensity/core.hpp"

#include <algorithm>
#include <filesystem>
#include <iostream>
#include <map>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

struct Args {
    std::map<std::string, std::string> values;
    std::map<std::string, bool> flags;

    bool has(const std::string& key) const {
        return values.find(key) != values.end() || flags.find(key) != flags.end();
    }
    std::string get(const std::string& key, const std::string& fallback = "") const {
        auto it = values.find(key);
        return it == values.end() ? fallback : it->second;
    }
    int get_int(const std::string& key, int fallback) const {
        auto it = values.find(key);
        if (it == values.end()) return fallback;
        return std::stoi(it->second);
    }
    double get_double(const std::string& key, double fallback) const {
        auto it = values.find(key);
        if (it == values.end()) return fallback;
        return std::stod(it->second);
    }
};

Args parse_args(int argc, char** argv) {
    Args args;
    for (int i = 1; i < argc; ++i) {
        std::string token = argv[i];
        if (token.rfind("--", 0) == 0) {
            const std::string key = token.substr(2);
            if (i + 1 < argc && std::string(argv[i + 1]).rfind("--", 0) != 0) {
                args.values[key] = argv[++i];
            } else {
                args.flags[key] = true;
            }
        }
    }
    return args;
}

const ad::LayerSplit& find_split(const ad::Dataset& ds, const std::string& id) {
    for (const auto& split : ds.cfg.layer_splits) {
        if (split.id == id) return split;
    }
    return ds.cfg.layer_splits.front();
}

const ad::AreaScheme& find_scheme(const ad::Dataset& ds, const std::string& id) {
    for (const auto& scheme : ds.cfg.area_schemes) {
        if (scheme.id == id) return scheme;
    }
    return ds.cfg.area_schemes.front();
}

std::string resolve_path(const Args& args, std::initializer_list<const char*> keys,
                         std::initializer_list<const char*> candidates,
                         const std::string& workspace) {
    for (const char* key : keys) {
        if (args.has(key)) return args.get(key);
    }
    for (const char* candidate : candidates) {
        const std::filesystem::path rooted = std::filesystem::path(workspace) / candidate;
        if (std::filesystem::exists(rooted) && std::filesystem::is_regular_file(rooted)) {
            return rooted.string();
        }
        const std::filesystem::path direct(candidate);
        if (std::filesystem::exists(direct) && std::filesystem::is_regular_file(direct)) {
            return direct.string();
        }
    }
    return "";
}

double measure_p95_batch_ms(const ad::Dataset& ds, const ad::ImputeResult& impute,
                            int batch_size) {
    std::vector<double> times;
    volatile double checksum = 0.0;
    const int ncats = static_cast<int>(ds.cfg.categories.size());
    for (std::size_t begin = 0; begin < ds.records.size(); begin += batch_size) {
        const std::size_t end = std::min(ds.records.size(), begin + static_cast<std::size_t>(batch_size));
        const double start = ad::now_ms();
        double local = 0.0;
        for (std::size_t i = begin; i < end; ++i) {
            for (int c = 0; c < ncats; ++c) {
                local += impute.value[i * ncats + c] +
                         ds.records[i].area +
                         ds.records[i].observed[c];
            }
        }
        checksum = checksum + local;
        times.push_back(ad::now_ms() - start);
    }
    if (checksum < 0.0) std::cerr << "";
    return ad::percentile(std::move(times), 0.95);
}

void apply_record_selection_to_combos(const ad::Dataset& ds,
                                      const ad::SelectionResult& selection,
                                      std::vector<ad::ComboResult>& combos) {
    const int ncats = static_cast<int>(ds.cfg.categories.size());
    struct FlagAgg {
        double area = 0.0;
        std::vector<double> category_area;
    };
    std::vector<std::map<std::pair<int, int>, FlagAgg>> aggregates(combos.size());
    for (std::size_t index = 0; index < ds.records.size(); ++index) {
        if (!selection.record_selection_flag[index]) continue;
        const ad::Record& record = ds.records[index];
        for (std::size_t combo_index = 0; combo_index < combos.size(); ++combo_index) {
            auto& combo = combos[combo_index];
            const ad::LayerSplit& split = find_split(ds, combo.layer_split_id);
            const ad::AreaScheme& scheme = find_scheme(ds, combo.area_scheme_id);
            const int layer_group = split.group_for(record.layer, record.layer_name);
            const int area_bin = scheme.bin(record.area);
            FlagAgg& aggregate = aggregates[combo_index][{layer_group, area_bin}];
            if (aggregate.category_area.empty()) aggregate.category_area.assign(ncats, 0.0);
            aggregate.area += record.area;
            for (int c = 0; c < ncats; ++c) {
                if (selection.record_category_flag[index][c]) {
                    aggregate.category_area[c] += record.area;
                }
            }
        }
    }
    for (std::size_t combo_index = 0; combo_index < combos.size(); ++combo_index) {
        auto& combo = combos[combo_index];
        for (auto& group : combo.groups) {
            auto it = aggregates[combo_index].find({group.layer_group, group.area_bin});
            if (it == aggregates[combo_index].end() || group.sample_area <= 0.0) continue;
            const FlagAgg& aggregate = it->second;
            if (aggregate.area / group.sample_area < 0.10) continue;
            for (int c = 0; c < ncats; ++c) {
                if (aggregate.category_area[c] / group.sample_area < 0.05) continue;
                group.selection_effect[c] = 1;
                group.attribution[c] = "missing_selection";
            }
        }
    }
}

int command_estimate(const Args& args) {
    const double total_start = ad::now_ms();
    ad::Paths paths;
    const std::string workspace = args.get("workspace", ".");
    paths.records = resolve_path(args, {"records", "input", "records_file"},
                                 {"trenches.jsonl", "records.jsonl", "data/trenches.jsonl",
                                  "artifacts/data/trenches.jsonl"},
                                 workspace);
    paths.frame = resolve_path(args, {"frame", "frame_file"},
                               {"frame.jsonl", "data/frame.jsonl",
                                "artifacts/data/frame.jsonl"},
                               workspace);
    paths.config = resolve_path(args, {"config", "sampling_plan", "config_file"},
                                {"config.json", "sampling_plan.json", "data/config.json",
                                 "artifacts/data/config.json"},
                                workspace);
    paths.reference = resolve_path(args, {"reference", "truth"},
                                   {"reference.json", "data/reference.json",
                                    "artifacts/data/reference.json"},
                                   workspace);
    if (paths.records.empty()) {
        throw std::runtime_error(
            "--records is required (or place trenches.jsonl in the workspace)");
    }

    ad::Dataset ds = ad::load_dataset(paths);
    if (args.has("bootstrap")) ds.cfg.bootstrap_reps = args.get_int("bootstrap", ds.cfg.bootstrap_reps);
    if (args.has("seed")) ds.cfg.seed = static_cast<std::uint64_t>(args.get_int("seed", static_cast<int>(ds.cfg.seed)));
    if (args.has("batch-size")) ds.cfg.batch_size = args.get_int("batch-size", ds.cfg.batch_size);
    ad::Reference reference = ad::load_reference(paths.reference);
    ad::align_reference(reference, ds.cfg.categories);

    std::vector<int> sample_idx(ds.records.size());
    for (std::size_t i = 0; i < ds.records.size(); ++i) sample_idx[i] = static_cast<int>(i);

    const double impute_start = ad::now_ms();
    ad::ImputeResult impute = ad::compute_imputation(ds, sample_idx, true);
    ds.impute_ms = ad::now_ms() - impute_start;

    const ad::LayerSplit& split = find_split(ds, ds.cfg.main_layer_split_id);
    const ad::AreaScheme& scheme = find_scheme(ds, ds.cfg.main_area_scheme_id);

    const double estimate_start = ad::now_ms();
    ad::ComboResult main = ad::estimate_combo(ds, sample_idx, impute, split, scheme,
                                              ds.cfg.bootstrap_reps, ds.cfg.confidence,
                                              ds.cfg.seed);
    main.layer_split_id = split.id;
    main.area_scheme_id = scheme.id;
    main.combination_id = split.id + "__" + scheme.id;

    std::vector<ad::ComboResult> combos;
    for (const auto& combo_split : ds.cfg.layer_splits) {
        for (const auto& combo_scheme : ds.cfg.area_schemes) {
            if (combo_split.id == split.id && combo_scheme.id == scheme.id) {
                combos.push_back(main);
                continue;
            }
            ad::ComboResult combo = ad::estimate_combo(ds, sample_idx, impute, combo_split,
                                                       combo_scheme, 0, ds.cfg.confidence,
                                                       ds.cfg.seed);
            combos.push_back(std::move(combo));
        }
    }
    const double estimate_ms = ad::now_ms() - estimate_start;

    ad::SelectionResult selection = ad::analyze_selection(ds, sample_idx, impute, main, split, scheme);
    apply_record_selection_to_combos(ds, selection, combos);

    const std::string out_dir = args.get("out", "artifacts/run");
    std::filesystem::create_directories(out_dir);

    if (!args.has("no-groups")) {
        ad::write_groups_json(ds, combos, out_dir + "/groups.json");
    }
    if (!args.has("no-details")) {
        ad::write_details_jsonl(ds, impute, main, selection, split, scheme,
                                out_dir + "/details.jsonl");
    }
    ad::write_supplementary_json(ds, impute, selection, split, scheme,
                                 out_dir + "/supplementary.json");
    ad::write_dataset_manifest(ds, out_dir + "/manifest.json");

    ad::Performance perf;
    perf.total_records = static_cast<double>(ds.records.size());
    perf.load_ms = ds.load_ms;
    perf.impute_ms = impute.elapsed_ms;
    perf.estimate_ms = estimate_ms;
    perf.core_ms = ds.load_ms + impute.elapsed_ms + estimate_ms;
    perf.p95_batch_ms = measure_p95_batch_ms(ds, impute, ds.cfg.batch_size);
    perf.batches = static_cast<int>((ds.records.size() + ds.cfg.batch_size - 1) / ds.cfg.batch_size);
    perf.core_records_per_second =
        perf.core_ms > 0.0 ? perf.total_records * 1000.0 / perf.core_ms : 0.0;
    perf.end_to_end_ms = ad::now_ms() - total_start;
    perf.end_to_end_records_per_second =
        perf.end_to_end_ms > 0.0 ? perf.total_records * 1000.0 / perf.end_to_end_ms : 0.0;
    perf.peak_rss_mib = ad::current_peak_rss_mib();

    ad::write_summary_json(ds, main, combos, selection, reference, perf,
                           out_dir + "/summary.json");

    std::cout << "{\"ok\":true,\"out\":\"" << out_dir << "\",\"records\":"
              << ds.records.size() << ",\"frame_units\":" << ds.frame.size()
              << ",\"core_records_per_second\":" << perf.core_records_per_second
              << ",\"p95_batch_ms\":" << perf.p95_batch_ms
              << ",\"peak_rss_mib\":" << perf.peak_rss_mib
              << ",\"end_to_end_ms\":" << perf.end_to_end_ms << "}\n";
    return 0;
}

int command_coverage(const Args& args) {
    ad::Paths paths;
    const std::string workspace = args.get("workspace", ".");
    paths.records = resolve_path(args, {"records", "input", "records_file"},
                                 {"trenches.jsonl", "records.jsonl", "data/trenches.jsonl",
                                  "artifacts/data/trenches.jsonl"},
                                 workspace);
    paths.frame = resolve_path(args, {"frame", "frame_file"},
                               {"frame.jsonl", "data/frame.jsonl",
                                "artifacts/data/frame.jsonl"},
                               workspace);
    paths.config = resolve_path(args, {"config", "sampling_plan", "config_file"},
                                {"config.json", "sampling_plan.json", "data/config.json",
                                 "artifacts/data/config.json"},
                                workspace);
    paths.reference = resolve_path(args, {"reference", "truth"},
                                   {"reference.json", "data/reference.json",
                                    "artifacts/data/reference.json"},
                                   workspace);
    if (paths.records.empty()) {
        throw std::runtime_error(
            "--records is required (or place trenches.jsonl in the workspace)");
    }
    if (paths.reference.empty()) throw std::runtime_error("--reference is required for coverage");

    ad::Dataset ds = ad::load_dataset(paths);
    ad::Reference reference = ad::load_reference(paths.reference);
    ad::align_reference(reference, ds.cfg.categories);
    int experiments = args.get_int("experiments", ds.cfg.coverage_experiments);
    int sample_size = args.get_int("sample-size", ds.cfg.coverage_sample_size);
    int bootstrap = args.get_int("bootstrap", ds.cfg.bootstrap_reps);
    double confidence = args.get_double("confidence", ds.cfg.confidence);
    std::uint64_t seed = static_cast<std::uint64_t>(
        args.get_int("seed", static_cast<int>(ds.cfg.seed)));
    ad::CoverageResult coverage =
        ad::run_coverage(ds, reference, experiments, sample_size, bootstrap, confidence, seed);
    const std::string out = args.get("out", "artifacts/run/coverage.json");
    const std::filesystem::path out_path(out);
    if (out_path.has_parent_path()) std::filesystem::create_directories(out_path.parent_path());
    ad::write_coverage_json(coverage, out);
    std::cout << "{\"ok\":true,\"out\":\"" << out << "\",\"experiments\":"
              << coverage.experiments << "}\n";
    return 0;
}

void print_usage() {
    std::cout
        << "archaeodensity estimate [--workspace DIR] [--records FILE] [--frame FILE] [--config FILE]\n"
        << "  [--reference FILE] [--out DIR] [--bootstrap N] [--seed N]\n"
        << "  [--batch-size N] [--no-details] [--no-groups]\n"
        << "archaeodensity coverage [--workspace DIR] [--records FILE] --reference FILE [--frame FILE]\n"
        << "  [--config FILE] [--out FILE] [--experiments N] [--sample-size N]\n"
        << "  [--bootstrap N] [--confidence Q] [--seed N]\n";
}

}  // namespace

int main(int argc, char** argv) {
    try {
        if (argc < 2) {
            print_usage();
            return 1;
        }
        const std::string command = argv[1];
        const Args args = parse_args(argc, argv);
        if (command == "estimate") return command_estimate(args);
        if (command == "coverage") return command_coverage(args);
        if (command == "help" || command == "--help" || command == "-h") {
            print_usage();
            return 0;
        }
        throw std::runtime_error("unknown command: " + command);
    } catch (const std::exception& ex) {
        std::cerr << "archaeodensity: error: " << ex.what() << "\n";
        return 2;
    }
}
