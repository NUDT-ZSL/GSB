#include "archaeodensity/core.hpp"

#include "archaeodensity/json.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <functional>
#include <iomanip>
#include <limits>
#include <map>
#include <numeric>
#include <set>
#include <sstream>
#include <stdexcept>
#include <unordered_set>

namespace ad {

namespace {

using Clock = std::chrono::steady_clock;

std::string lower(std::string value) {
    std::transform(value.begin(), value.end(), value.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    return value;
}

std::string trim(const std::string& value) {
    std::size_t first = 0;
    while (first < value.size() && std::isspace(static_cast<unsigned char>(value[first]))) ++first;
    std::size_t last = value.size();
    while (last > first && std::isspace(static_cast<unsigned char>(value[last - 1]))) --last;
    return value.substr(first, last - first);
}

const Json* get_any(const Json& object, std::initializer_list<const char*> keys) {
    for (const char* key : keys) {
        const Json* value = object.find(key);
        if (value != nullptr && !value->is_null()) return value;
    }
    return nullptr;
}

std::string get_string(const Json& object, std::initializer_list<const char*> keys,
                       const std::string& fallback = "") {
    const Json* value = get_any(object, keys);
    if (value == nullptr) return fallback;
    if (value->is_string()) return value->string();
    if (value->is_number()) return format_double(value->number());
    return fallback;
}

double get_number(const Json& object, std::initializer_list<const char*> keys,
                  double fallback = 0.0) {
    const Json* value = get_any(object, keys);
    if (value == nullptr) return fallback;
    if (value->is_number()) return value->number();
    if (value->is_string()) {
        char* end = nullptr;
        const double parsed = std::strtod(value->string().c_str(), &end);
        if (end != nullptr && *end == '\0') return parsed;
    }
    return fallback;
}

void for_each_json(const std::string& path, const std::function<void(const Json&)>& callback) {
    std::ifstream in(path, std::ios::binary);
    if (!in) throw std::runtime_error("cannot open input file: " + path);

    char first = '\0';
    while (in.get(first)) {
        if (!std::isspace(static_cast<unsigned char>(first))) break;
    }
    if (!in) return;
    if (first == '[') {
        std::ostringstream ss;
        ss << first << in.rdbuf();
        const Json array = Json::parse(ss.str());
        if (!array.is_array()) throw std::runtime_error("expected a JSON array in " + path);
        for (const Json& item : array.array()) callback(item);
        return;
    }
    in.clear();
    in.seekg(0, std::ios::beg);
    std::string line;
    std::size_t line_number = 0;
    while (std::getline(in, line)) {
        ++line_number;
        std::string cleaned = trim(line);
        if (cleaned.empty()) continue;
        try {
            callback(Json::parse(cleaned));
        } catch (const std::exception& ex) {
            throw std::runtime_error(path + ":" + std::to_string(line_number) + ": " + ex.what());
        }
    }
}

std::pair<int, std::string> parse_layer(const Json& object) {
    const Json* value = get_any(object, {"layer", "level", "stratum", "层位", "layer_id"});
    if (value == nullptr) return {0, "L0"};
    if (value->is_number()) {
        const int number = static_cast<int>(std::llround(value->number()));
        return {number, "L" + std::to_string(number)};
    }
    const std::string text = trim(value->string());
    std::string digits;
    for (char c : text) {
        if (std::isdigit(static_cast<unsigned char>(c))) digits.push_back(c);
    }
    int number = 0;
    if (!digits.empty()) {
        try {
            number = std::stoi(digits);
        } catch (...) {
            number = 0;
        }
    }
    return {number, text.empty() ? ("L" + std::to_string(number)) : text};
}

int normalize_completeness(const std::string& raw, bool has_counts) {
    const std::string value = lower(trim(raw));
    if (value.empty()) return has_counts ? 0 : 2;
    if (value.find("miss") != std::string::npos || value.find("absent") != std::string::npos ||
        value.find("lost") != std::string::npos || value.find("缺失") != std::string::npos ||
        value.find("未记录") != std::string::npos || value.find("无记录") != std::string::npos) {
        return 2;
    }
    if (value.find("part") != std::string::npos || value.find("incomplete") != std::string::npos ||
        value.find("部分") != std::string::npos || value.find("不完整") != std::string::npos) {
        return 1;
    }
    if (value.find("complete") != std::string::npos || value.find("full") != std::string::npos ||
        value.find("完整") != std::string::npos) {
        return 0;
    }
    return has_counts ? 0 : 2;
}

std::string derive_zone(const Json& object, const Config& cfg) {
    const Json* value = get_any(object, {"zone", "terrain", "side", "地形", "坡侧", "区域"});
    if (value != nullptr) {
        if (value->is_string()) {
            const std::string text = trim(value->string());
            if (!text.empty()) return text;
        } else if (value->type() == Json::Type::Bool) {
            return value->boolean() ? "east_slope" : "floor";
        }
    }
    const Json* slope = get_any(object, {"slope_side", "on_slope", "坡地"});
    if (slope != nullptr) {
        if (slope->type() == Json::Type::Bool) return slope->boolean() ? "east_slope" : "floor";
        if (slope->is_number()) return slope->number() != 0.0 ? "east_slope" : "floor";
    }
    if (cfg.zone_rule.enabled) {
        const double coordinate = cfg.zone_rule.axis == 'y'
                                      ? get_number(object, {"y", "northing"}, 0.0)
                                      : get_number(object, {"x", "easting"}, 0.0);
        return coordinate >= cfg.zone_rule.split ? cfg.zone_rule.high_name
                                                 : cfg.zone_rule.low_name;
    }
    return "all";
}

}  // namespace

int LayerSplit::group_for(int layer_number, const std::string& layer_name) const {
    auto by_name_it = by_name.find(layer_name);
    if (by_name_it != by_name.end()) return by_name_it->second;
    auto by_number_it = by_number.find(layer_number);
    if (by_number_it != by_number.end()) return by_number_it->second;
    if (!group_names.empty()) return 0;
    return 0;
}

int AreaScheme::bin(double area) const {
    if (edges.empty()) return 0;
    auto it = std::upper_bound(edges.begin(), edges.end(), area);
    int index = static_cast<int>(it - edges.begin()) - 1;
    if (index < 0) index = 0;
    if (index >= static_cast<int>(names.size())) index = static_cast<int>(names.size()) - 1;
    if (index < 0) index = 0;
    return index;
}

Rng::Rng(std::uint64_t seed) : state_(seed + 0x9e3779b97f4a7c15ULL) {}

std::uint64_t Rng::next() {
    std::uint64_t z = (state_ += 0x9e3779b97f4a7c15ULL);
    z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
    z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
    return z ^ (z >> 31);
}

std::uint32_t Rng::next_below(std::uint32_t bound) {
    if (bound == 0) return 0;
    const std::uint64_t limit = std::numeric_limits<std::uint32_t>::max() -
                                (std::numeric_limits<std::uint32_t>::max() % bound);
    while (true) {
        const std::uint64_t value = next() & 0xffffffffULL;
        if (value < limit) return static_cast<std::uint32_t>(value % bound);
    }
}

double Rng::uniform() {
    return static_cast<double>(next() >> 11) * (1.0 / 9007199254740992.0);
}

double now_ms() {
    return std::chrono::duration<double, std::milli>(Clock::now().time_since_epoch()).count();
}

double current_peak_rss_mib() {
    std::ifstream status("/proc/self/status");
    std::string line;
    while (std::getline(status, line)) {
        if (line.rfind("VmHWM:", 0) == 0) {
            std::istringstream ss(line.substr(6));
            double kib = 0.0;
            ss >> kib;
            return kib / 1024.0;
        }
    }
    return 0.0;
}

double percentile(std::vector<double> values, double q) {
    if (values.empty()) return 0.0;
    std::sort(values.begin(), values.end());
    if (q <= 0.0) return values.front();
    if (q >= 1.0) return values.back();
    const double position = q * static_cast<double>(values.size() - 1);
    const std::size_t lower_index = static_cast<std::size_t>(std::floor(position));
    const std::size_t upper_index = static_cast<std::size_t>(std::ceil(position));
    if (lower_index == upper_index) return values[lower_index];
    const double fraction = position - static_cast<double>(lower_index);
    return values[lower_index] * (1.0 - fraction) + values[upper_index] * fraction;
}

namespace {

std::vector<std::string> infer_categories_from_records(const std::string& path) {
    std::set<std::string> found;
    std::size_t seen = 0;
    std::ifstream in(path, std::ios::binary);
    if (!in) return {};
    std::string line;
    while (std::getline(in, line) && seen < 200) {
        std::string cleaned = trim(line);
        if (cleaned.empty()) continue;
        ++seen;
        try {
            const Json object = Json::parse(cleaned);
            const Json* counts = object.find("counts");
            if (counts != nullptr && counts->is_object()) {
                for (const auto& item : counts->object()) found.insert(item.first);
            }
        } catch (...) {
            // Let the main parser produce the useful error message.
        }
    }
    return std::vector<std::string>(found.begin(), found.end());
}

void add_default_splits(Config& cfg, const std::vector<int>& layers) {
    if (!cfg.layer_splits.empty()) return;
    std::vector<int> sorted_layers = layers;
    std::sort(sorted_layers.begin(), sorted_layers.end());
    sorted_layers.erase(std::unique(sorted_layers.begin(), sorted_layers.end()), sorted_layers.end());
    if (sorted_layers.empty()) sorted_layers.push_back(0);

    LayerSplit individual;
    individual.id = "layer_each";
    for (std::size_t i = 0; i < sorted_layers.size(); ++i) {
        individual.group_names.push_back("L" + std::to_string(sorted_layers[i]));
        individual.by_number[sorted_layers[i]] = static_cast<int>(i);
    }
    cfg.layer_splits.push_back(individual);

    if (sorted_layers.size() > 1) {
        LayerSplit halves;
        halves.id = "layer_halves";
        halves.group_names = {"lower", "upper"};
        const std::size_t middle = std::max<std::size_t>(1, sorted_layers.size() / 2);
        for (std::size_t i = 0; i < sorted_layers.size(); ++i) {
            halves.by_number[sorted_layers[i]] = i < middle ? 0 : 1;
        }
        cfg.layer_splits.push_back(halves);
    }

    LayerSplit all;
    all.id = "layer_all";
    all.group_names = {"all_layers"};
    for (int layer : sorted_layers) all.by_number[layer] = 0;
    cfg.layer_splits.push_back(all);
}

void add_default_area_schemes(Config& cfg) {
    if (!cfg.area_schemes.empty()) return;
    AreaScheme fine;
    fine.id = "area_4bin";
    fine.edges = {0.0, 6.0, 10.0, 18.0, 1.0e12};
    fine.names = {"area[0,6)", "area[6,10)", "area[10,18)", "area[18,inf)"};
    cfg.area_schemes.push_back(fine);

    AreaScheme coarse;
    coarse.id = "area_2bin";
    coarse.edges = {0.0, 10.0, 1.0e12};
    coarse.names = {"area[0,10)", "area[10,inf)"};
    cfg.area_schemes.push_back(coarse);
}

Record parse_record(const Json& object, const Config& cfg) {
    Record record;
    record.id = get_string(object, {"trench_id", "unit_id", "id", "探方编号", "探方号"});
    if (record.id.empty()) throw std::runtime_error("record is missing trench_id");
    record.area = get_number(object, {"area_m2", "area", "excavated_area_m2", "面积", "发掘面积"});
    if (!(record.area > 0.0) || !std::isfinite(record.area)) {
        throw std::runtime_error("record " + record.id + " has non-positive area");
    }
    auto layer = parse_layer(object);
    record.layer = layer.first;
    record.layer_name = layer.second;
    record.x = get_number(object, {"x", "easting", "coord_x", "横坐标"}, 0.0);
    record.y = get_number(object, {"y", "northing", "coord_y", "纵坐标"}, 0.0);
    record.zone = derive_zone(object, cfg);

    const Json* counts = object.find("counts");
    if (counts == nullptr) counts = object.find("count");
    const Json* observed_list = object.find("observed_categories");
    std::unordered_set<std::string> allowed;
    bool restrict = false;
    if (observed_list != nullptr && observed_list->is_array()) {
        restrict = true;
        for (const Json& item : observed_list->array()) {
            if (item.is_string()) allowed.insert(item.string());
        }
    }

    const std::size_t ncats = cfg.categories.size();
    record.observed_count.assign(ncats, kNaN);
    record.observed.assign(ncats, 0);
    bool any_counts_object = false;
    if (counts != nullptr && counts->is_object()) {
        any_counts_object = true;
        for (std::size_t c = 0; c < ncats; ++c) {
            const std::string& category = cfg.categories[c];
            const Json* value = counts->find(category);
            if (value == nullptr) value = counts->find(lower(category));
            if (value == nullptr || value->is_null()) continue;
            if (restrict && allowed.find(category) == allowed.end()) continue;
            double count = 0.0;
            if (value->is_number()) count = value->number();
            else if (value->is_string()) {
                char* end = nullptr;
                count = std::strtod(value->string().c_str(), &end);
                if (end == nullptr || *end != '\0') continue;
            } else {
                continue;
            }
            if (!std::isfinite(count) || count < 0.0) count = 0.0;
            record.observed_count[c] = count;
            record.observed[c] = 1;
        }
    } else if (counts != nullptr && counts->is_number()) {
        if (ncats == 1) {
            record.observed_count[0] = std::max(0.0, counts->number());
            record.observed[0] = 1;
            any_counts_object = true;
        }
    }
    if (!any_counts_object) {
        for (std::size_t c = 0; c < ncats; ++c) {
            const Json* value = object.find(cfg.categories[c]);
            if (value == nullptr || value->is_null() || !value->is_number()) continue;
            if (restrict && allowed.find(cfg.categories[c]) == allowed.end()) continue;
            record.observed_count[c] = std::max(0.0, value->number());
            record.observed[c] = 1;
            any_counts_object = true;
        }
    }

    std::string completeness_text = get_string(
        object, {"completeness", "record_completeness", "status", "record_status", "完整性"});
    if (completeness_text.empty()) {
        const Json* complete = get_any(object, {"complete", "is_complete"});
        if (complete != nullptr) {
            record.completeness = complete->boolean(true) ? 0 : 1;
        } else {
            record.completeness = normalize_completeness("", any_counts_object);
        }
    } else {
        record.completeness = normalize_completeness(completeness_text, any_counts_object);
    }
    record.source_status = completeness_text;

    bool any_observed = false;
    for (char v : record.observed) any_observed = any_observed || v;
    if (record.completeness == 0 && !any_observed && !any_counts_object) record.completeness = 2;
    if (record.completeness == 2) {
        for (std::size_t c = 0; c < ncats; ++c) {
            record.observed[c] = 0;
            record.observed_count[c] = kNaN;
        }
    }
    return record;
}

FrameUnit frame_from_record(const Record& record) {
    FrameUnit unit;
    unit.id = record.id;
    unit.area = record.area;
    unit.layer = record.layer;
    unit.layer_name = record.layer_name;
    unit.x = record.x;
    unit.y = record.y;
    unit.zone = record.zone;
    return unit;
}

FrameUnit parse_frame_unit(const Json& object, const Config& cfg) {
    FrameUnit unit;
    unit.id = get_string(object, {"trench_id", "unit_id", "id", "探方编号", "探方号"});
    if (unit.id.empty()) throw std::runtime_error("frame unit is missing trench_id");
    unit.area = get_number(object, {"area_m2", "area", "excavated_area_m2", "面积", "发掘面积"});
    if (!(unit.area > 0.0) || !std::isfinite(unit.area)) {
        throw std::runtime_error("frame unit " + unit.id + " has non-positive area");
    }
    auto layer = parse_layer(object);
    unit.layer = layer.first;
    unit.layer_name = layer.second;
    unit.x = get_number(object, {"x", "easting", "coord_x", "横坐标"}, 0.0);
    unit.y = get_number(object, {"y", "northing", "coord_y", "纵坐标"}, 0.0);
    unit.zone = derive_zone(object, cfg);
    return unit;
}

}  // namespace

Config load_config(const std::string& path) {
    Config cfg;
    if (path.empty()) return cfg;
    const Json root = Json::parse_file(path);
    if (!root.is_object()) throw std::runtime_error("config root must be a JSON object");

    if (const Json* categories = root.find("categories")) {
        if (categories->is_array()) {
            for (const Json& item : categories->array()) {
                if (item.is_string()) cfg.categories.push_back(item.string());
            }
        }
    }

    const Json* splits = root.find("layer_splits");
    if (splits == nullptr) splits = root.find("layer_cuts");
    if (splits != nullptr && splits->is_array()) {
        for (const Json& split_json : splits->array()) {
            LayerSplit split;
            split.id = get_string(split_json, {"id", "name"}, "layer_split");
            const Json* groups = split_json.find("groups");
            if (groups == nullptr) groups = split_json.find("cuts");
            if (groups != nullptr && groups->is_array()) {
                int group_index = 0;
                for (const Json& group : groups->array()) {
                    std::string group_name = "G" + std::to_string(group_index);
                    if (group.is_array()) {
                        for (const Json& layer : group.array()) {
                            if (layer.is_string()) {
                                split.by_name[layer.string()] = group_index;
                                std::string digits;
                                for (char c : layer.string()) {
                                    if (std::isdigit(static_cast<unsigned char>(c))) digits.push_back(c);
                                }
                                if (!digits.empty()) {
                                    try {
                                        split.by_number[std::stoi(digits)] = group_index;
                                    } catch (...) {
                                    }
                                }
                            } else if (layer.is_number()) {
                                split.by_number[static_cast<int>(std::llround(layer.number()))] =
                                    group_index;
                            }
                        }
                    } else {
                        if (group.is_string()) {
                            split.by_name[group.string()] = group_index;
                            group_name = group.string();
                        } else if (group.is_number()) {
                            split.by_number[static_cast<int>(std::llround(group.number()))] =
                                group_index;
                        }
                    }
                    split.group_names.push_back(group_name);
                    ++group_index;
                }
            }
            if (const Json* names = split_json.find("group_names")) {
                if (names->is_array() && names->array().size() == split.group_names.size()) {
                    for (std::size_t i = 0; i < split.group_names.size(); ++i) {
                        split.group_names[i] = names->array()[i].string();
                    }
                }
            }
            if (!split.group_names.empty()) cfg.layer_splits.push_back(std::move(split));
        }
    }

    const Json* schemes = root.find("area_bin_schemes");
    if (schemes == nullptr) schemes = root.find("area_schemes");
    if (schemes == nullptr) schemes = root.find("area_bins");
    if (schemes != nullptr && schemes->is_array()) {
        for (const Json& scheme_json : schemes->array()) {
            AreaScheme scheme;
            scheme.id = get_string(scheme_json, {"id", "name"}, "area_scheme");
            const Json* edges = scheme_json.find("edges");
            if (edges != nullptr && edges->is_array()) {
                for (const Json& edge : edges->array()) {
                    if (edge.is_number()) scheme.edges.push_back(edge.number());
                }
            }
            if (scheme.edges.size() < 2) continue;
            std::sort(scheme.edges.begin(), scheme.edges.end());
            if (const Json* names = scheme_json.find("names")) {
                if (names->is_array()) {
                    for (const Json& item : names->array()) {
                        if (item.is_string()) scheme.names.push_back(item.string());
                    }
                }
            }
            const std::size_t bin_count = scheme.edges.size() - 1;
            if (scheme.names.size() > bin_count) scheme.names.resize(bin_count);
            while (scheme.names.size() < bin_count) {
                const std::size_t i = scheme.names.size();
                std::ostringstream label;
                label << "area[" << format_double(scheme.edges[i]) << ","
                      << format_double(scheme.edges[i + 1]) << ")";
                scheme.names.push_back(label.str());
            }
            if (!scheme.names.empty()) cfg.area_schemes.push_back(std::move(scheme));
        }
    }

    cfg.main_layer_split_id = get_string(root, {"main_layer_split", "main_layer_split_id"});
    cfg.main_area_scheme_id = get_string(root, {"main_area_scheme", "main_area_scheme_id"});

    const Json* sampling = root.find("sampling");
    if (sampling == nullptr) sampling = &root;
    cfg.bootstrap_reps = static_cast<int>(get_number(*sampling, {"bootstrap_reps", "repeats"}, 200));
    cfg.coverage_experiments =
        static_cast<int>(get_number(*sampling, {"coverage_experiments", "experiments"}, 200));
    cfg.coverage_sample_size =
        static_cast<int>(get_number(*sampling, {"coverage_sample_size", "sample_size"}, 12000));
    cfg.confidence = get_number(*sampling, {"confidence", "coverage_confidence"}, 0.95);
    cfg.ci_inflation = get_number(*sampling, {"ci_inflation", "interval_inflation"}, 1.25);
    if (const Json* by_category = sampling->find("ci_inflation_by_category")) {
        if (by_category->is_object()) {
            for (const auto& item : by_category->object()) {
                if (item.second.is_number()) {
                    cfg.ci_inflation_by_category[item.first] = item.second.number();
                }
            }
        }
    }
    cfg.seed = static_cast<std::uint64_t>(get_number(*sampling, {"seed"}, 20261211.0));

    const Json* diagnostics = root.find("diagnostics");
    if (diagnostics == nullptr) diagnostics = &root;
    cfg.k_neighbors = static_cast<int>(get_number(*diagnostics, {"k_neighbors", "k"}, 12));
    cfg.grid_size_m = get_number(*diagnostics, {"grid_size_m", "grid_m"}, 10.0);
    cfg.tile_size_m = get_number(*diagnostics, {"tile_size_m", "tile_m"}, 18.0);
    cfg.selection_response_threshold =
        get_number(*diagnostics, {"selection_response_threshold", "response_threshold"}, 0.80);
    cfg.group_response_threshold =
        get_number(*diagnostics, {"group_response_threshold"}, 0.85);
    cfg.selection_relative_threshold =
        get_number(*diagnostics, {"selection_relative_threshold"}, 0.005);
    cfg.zone_gap_threshold = get_number(*diagnostics, {"zone_gap_threshold"}, 0.15);
    cfg.supplementary_limit =
        static_cast<int>(get_number(*diagnostics, {"supplementary_limit"}, 10000));
    cfg.batch_size = static_cast<int>(get_number(*diagnostics, {"batch_size"}, 4096));
    cfg.frame_file = get_string(root, {"frame_file", "frame"});

    const Json* zone_rule = root.find("zone_rule");
    if (zone_rule != nullptr && zone_rule->is_object()) {
        cfg.zone_rule.enabled = true;
        cfg.zone_rule.axis = get_string(*zone_rule, {"axis"}, "x").empty() ? 'x'
                                                                          : lower(get_string(*zone_rule, {"axis"}, "x"))[0];
        cfg.zone_rule.split = get_number(*zone_rule, {"split", "threshold"}, 0.0);
        cfg.zone_rule.low_name = get_string(*zone_rule, {"low", "low_name"}, "west");
        cfg.zone_rule.high_name = get_string(*zone_rule, {"high", "high_name"}, "east");
    }

    if (cfg.k_neighbors < 1) cfg.k_neighbors = 1;
    if (cfg.grid_size_m <= 0.0) cfg.grid_size_m = 10.0;
    if (cfg.tile_size_m <= 0.0) cfg.tile_size_m = 18.0;
    if (cfg.batch_size < 1) cfg.batch_size = 4096;
    return cfg;
}

Dataset load_dataset(const Paths& paths) {
    Dataset ds;
    double start = now_ms();
    ds.cfg = load_config(paths.config);
    if (ds.cfg.categories.empty()) ds.cfg.categories = infer_categories_from_records(paths.records);
    if (ds.cfg.categories.empty()) {
        throw std::runtime_error("no artifact categories configured or inferable");
    }

    std::map<std::string, Record> record_map;
    for_each_json(paths.records, [&](const Json& object) {
        Record record = parse_record(object, ds.cfg);
        auto it = record_map.find(record.id);
        if (it == record_map.end()) {
            record_map.emplace(record.id, std::move(record));
        } else {
            const Record& existing = it->second;
            int existing_observed = 0;
            int new_observed = 0;
            for (char v : existing.observed) existing_observed += v;
            for (char v : record.observed) new_observed += v;
            if (record.completeness < existing.completeness ||
                (record.completeness == existing.completeness &&
                 new_observed > existing_observed)) {
                it->second = std::move(record);
            }
        }
    });
    ds.records.reserve(record_map.size());
    for (auto& item : record_map) ds.records.push_back(std::move(item.second));

    std::map<std::string, FrameUnit> frame_map;
    const std::string frame_path =
        paths.frame.empty() ? ds.cfg.frame_file : paths.frame;
    if (!frame_path.empty()) {
        for_each_json(frame_path, [&](const Json& object) {
            FrameUnit unit = parse_frame_unit(object, ds.cfg);
            frame_map.emplace(unit.id, std::move(unit));
        });
    }
    if (frame_map.empty()) {
        for (const Record& record : ds.records) frame_map.emplace(record.id, frame_from_record(record));
    }
    // Records not represented in the frame are appended so that no sampled area disappears.
    for (const Record& record : ds.records) {
        if (frame_map.find(record.id) == frame_map.end()) {
            frame_map.emplace(record.id, frame_from_record(record));
        }
    }
    ds.frame.reserve(frame_map.size());
    for (auto& item : frame_map) ds.frame.push_back(std::move(item.second));

    std::set<std::string> zone_set;
    for (const FrameUnit& unit : ds.frame) zone_set.insert(unit.zone);
    for (const Record& record : ds.records) zone_set.insert(record.zone);
    ds.zones.assign(zone_set.begin(), zone_set.end());
    for (std::size_t i = 0; i < ds.zones.size(); ++i) ds.zone_index[ds.zones[i]] = static_cast<int>(i);

    std::vector<int> layers;
    layers.reserve(ds.frame.size());
    for (const FrameUnit& unit : ds.frame) layers.push_back(unit.layer);
    add_default_splits(ds.cfg, layers);
    add_default_area_schemes(ds.cfg);
    if (ds.cfg.main_layer_split_id.empty()) ds.cfg.main_layer_split_id = ds.cfg.layer_splits.front().id;
    if (ds.cfg.main_area_scheme_id.empty()) ds.cfg.main_area_scheme_id = ds.cfg.area_schemes.front().id;

    bool main_split_found = false;
    bool main_scheme_found = false;
    for (const auto& split : ds.cfg.layer_splits) {
        if (split.id == ds.cfg.main_layer_split_id) main_split_found = true;
    }
    for (const auto& scheme : ds.cfg.area_schemes) {
        if (scheme.id == ds.cfg.main_area_scheme_id) main_scheme_found = true;
    }
    if (!main_split_found) ds.cfg.main_layer_split_id = ds.cfg.layer_splits.front().id;
    if (!main_scheme_found) ds.cfg.main_area_scheme_id = ds.cfg.area_schemes.front().id;

    for (const FrameUnit& unit : ds.frame) ds.frame_area += unit.area;
    for (const Record& record : ds.records) ds.sampled_area += record.area;
    ds.load_ms = now_ms() - start;
    return ds;
}

Reference load_reference(const std::string& path) {
    Reference reference;
    if (path.empty()) return reference;
    const Json root = Json::parse_file(path);
    reference.loaded = true;
    reference.total_area = get_number(root, {"total_area_m2", "site_area_m2", "area_m2"}, 0.0);

    const Json* categories = root.find("categories");
    if (categories != nullptr && categories->is_array()) {
        for (const Json& item : categories->array()) {
            if (item.is_string()) reference.categories.push_back(item.string());
        }
    }
    const Json* density = root.find("density");
    if (density == nullptr) density = root.find("reference_density");
    const Json* count = root.find("count");
    if (count == nullptr) count = root.find("counts");
    if (density != nullptr && density->is_object()) {
        for (const auto& item : density->object()) {
            reference.density_by_name[item.first] = item.second.number();
        }
        if (count != nullptr && count->is_object()) {
            for (const auto& item : count->object()) {
                reference.count_by_name[item.first] = item.second.number();
            }
        }
        if (reference.categories.empty()) {
            for (const auto& item : density->object()) reference.categories.push_back(item.first);
        }
        for (const std::string& category : reference.categories) {
            const Json* value = density->find(category);
            reference.density.push_back(value != nullptr ? value->number() : kNaN);
            const Json* count_value = count != nullptr && count->is_object()
                                          ? count->find(category)
                                          : nullptr;
            reference.count.push_back(count_value != nullptr ? count_value->number() : kNaN);
        }
    } else if (count != nullptr && count->is_object() && reference.total_area > 0.0) {
        if (reference.categories.empty()) {
            for (const auto& item : count->object()) reference.categories.push_back(item.first);
        }
        for (const std::string& category : reference.categories) {
            const Json* value = count->find(category);
            const double c = value != nullptr ? value->number() : kNaN;
            reference.count.push_back(c);
            reference.density.push_back(c / reference.total_area);
        }
    }
    return reference;
}

void align_reference(Reference& reference, const std::vector<std::string>& category_order) {
    if (!reference.loaded || reference.density_by_name.empty()) return;
    reference.categories = category_order;
    reference.density.clear();
    reference.count.clear();
    for (const std::string& category : category_order) {
        auto density_it = reference.density_by_name.find(category);
        reference.density.push_back(density_it == reference.density_by_name.end()
                                        ? kNaN
                                        : density_it->second);
        auto count_it = reference.count_by_name.find(category);
        reference.count.push_back(count_it == reference.count_by_name.end()
                                      ? kNaN
                                      : count_it->second);
    }
}

namespace {

struct GridCellKey {
    std::uint32_t x = 0;
    std::uint32_t y = 0;
};

std::uint64_t grid_hash(std::int64_t x, std::int64_t y) {
    const std::uint64_t ux = static_cast<std::uint64_t>(x + 1000000000LL);
    const std::uint64_t uy = static_cast<std::uint64_t>(y + 1000000000LL);
    return (ux << 32) ^ uy;
}

struct Grid {
    std::unordered_map<std::uint64_t, std::vector<int>> cells;
};

struct ObservedTotals {
    double area = 0.0;
    double count = 0.0;
};

}  // namespace

ImputeResult compute_imputation(const Dataset& ds, const std::vector<int>& sample_idx,
                                bool predict_missing) {
    const double start = now_ms();
    const std::size_t n = ds.records.size();
    const int ncats = static_cast<int>(ds.cfg.categories.size());
    ImputeResult result;
    result.in_sample.assign(n, 0);
    result.value.assign(n * ncats, 0.0);
    result.predicted_density.assign(n * ncats, kNaN);
    for (int index : sample_idx) {
        if (index >= 0 && index < static_cast<int>(n)) result.in_sample[index] = 1;
    }

    if (!predict_missing) {
        for (int index : sample_idx) {
            const Record& record = ds.records[index];
            for (int c = 0; c < ncats; ++c) {
                if (record.observed[c]) result.value[static_cast<std::size_t>(index) * ncats + c] =
                    record.observed_count[c];
            }
        }
        result.elapsed_ms = now_ms() - start;
        return result;
    }

    const double grid_size = ds.cfg.grid_size_m;
    const int k = ds.cfg.k_neighbors;
    std::vector<std::unordered_map<int, Grid>> by_layer(ncats);
    std::vector<Grid> all_layers(ncats);
    // Donors are also matched on the main area bin.  This matters when missingness
    // is concentrated in large, rich trenches: a large missing trench should not be
    // imputed from a small neighbour with a systematically different density.
    const AreaScheme* donor_scheme = &ds.cfg.area_schemes.front();
    for (const auto& scheme : ds.cfg.area_schemes) {
        if (scheme.id == ds.cfg.main_area_scheme_id) donor_scheme = &scheme;
    }
    std::vector<std::unordered_map<std::uint64_t, Grid>> by_layer_area(ncats);
    std::vector<std::unordered_map<std::uint64_t, ObservedTotals>> layer_area_totals(ncats);
    std::vector<std::unordered_map<int, ObservedTotals>> layer_totals(ncats);
    std::vector<ObservedTotals> global_totals(ncats);

    for (int index : sample_idx) {
        const Record& record = ds.records[index];
        if (!(record.area > 0.0)) continue;
        const std::int64_t gx = static_cast<std::int64_t>(std::floor(record.x / grid_size));
        const std::int64_t gy = static_cast<std::int64_t>(std::floor(record.y / grid_size));
        const std::uint64_t area_layer_key =
            (static_cast<std::uint64_t>(static_cast<std::uint32_t>(record.layer)) << 32) |
            static_cast<std::uint32_t>(donor_scheme->bin(record.area));
        for (int c = 0; c < ncats; ++c) {
            if (!record.observed[c]) continue;
            const double count = record.observed_count[c];
            by_layer[c][record.layer].cells[grid_hash(gx, gy)].push_back(index);
            by_layer_area[c][area_layer_key].cells[grid_hash(gx, gy)].push_back(index);
            all_layers[c].cells[grid_hash(gx, gy)].push_back(index);
            layer_totals[c][record.layer].area += record.area;
            layer_totals[c][record.layer].count += count;
            layer_area_totals[c][area_layer_key].area += record.area;
            layer_area_totals[c][area_layer_key].count += count;
            global_totals[c].area += record.area;
            global_totals[c].count += count;
        }
    }

    auto find_density = [&](int c, int index,
                            const std::vector<int>& candidates) -> double {
        const Record& target = ds.records[index];
        std::vector<std::pair<double, int>> ranked;
        ranked.reserve(candidates.size());
        for (int candidate_index : candidates) {
            if (candidate_index == index) continue;
            const Record& candidate = ds.records[candidate_index];
            const double dx = candidate.x - target.x;
            const double dy = candidate.y - target.y;
            ranked.emplace_back(dx * dx + dy * dy, candidate_index);
        }
        if (ranked.empty()) return kNaN;
        std::sort(ranked.begin(), ranked.end(), [&](const auto& a, const auto& b) {
            if (a.first != b.first) return a.first < b.first;
            return ds.records[a.second].id < ds.records[b.second].id;
        });
        const std::size_t limit = std::min<std::size_t>(ranked.size(), static_cast<std::size_t>(k));
        double weight_sum = 0.0;
        double density_sum = 0.0;
        for (std::size_t i = 0; i < limit; ++i) {
            const Record& candidate = ds.records[ranked[i].second];
            if (!(candidate.area > 0.0)) continue;
            const double distance = std::sqrt(ranked[i].first);
            const double weight = 1.0 / (distance + 1.0);
            weight_sum += weight;
            density_sum += weight * (candidate.observed_count[c] / candidate.area);
        }
        if (!(weight_sum > 0.0)) return kNaN;
        return density_sum / weight_sum;
    };

    auto query_grid = [&](int c, int index, const Grid& grid) -> double {
        const Record& target = ds.records[index];
        const std::int64_t center_x = static_cast<std::int64_t>(std::floor(target.x / grid_size));
        const std::int64_t center_y = static_cast<std::int64_t>(std::floor(target.y / grid_size));
        std::vector<int> candidates;
        for (int radius = 0; radius <= 40; ++radius) {
            if (radius == 0) {
                const auto it = grid.cells.find(grid_hash(center_x, center_y));
                if (it != grid.cells.end()) candidates.insert(candidates.end(), it->second.begin(),
                                                              it->second.end());
            } else {
                for (int dx = -radius; dx <= radius; ++dx) {
                    for (int dy = -radius; dy <= radius; ++dy) {
                        if (std::max(std::abs(dx), std::abs(dy)) != radius) continue;
                        const auto it = grid.cells.find(grid_hash(center_x + dx, center_y + dy));
                        if (it != grid.cells.end()) candidates.insert(candidates.end(),
                                                                      it->second.begin(),
                                                                      it->second.end());
                    }
                }
            }
            if (static_cast<int>(candidates.size()) >= k * 3 && radius >= 1) break;
        }
        if (candidates.empty()) return kNaN;
        return find_density(c, index, candidates);
    };

    for (int index : sample_idx) {
        const Record& record = ds.records[index];
        const std::uint64_t area_layer_key =
            (static_cast<std::uint64_t>(static_cast<std::uint32_t>(record.layer)) << 32) |
            static_cast<std::uint32_t>(donor_scheme->bin(record.area));
        for (int c = 0; c < ncats; ++c) {
            const std::size_t offset = static_cast<std::size_t>(index) * ncats + c;
            if (record.observed[c]) {
                result.value[offset] = record.observed_count[c];
                continue;
            }
            double prediction = kNaN;
            auto precise_it = by_layer_area[c].find(area_layer_key);
            if (precise_it != by_layer_area[c].end()) {
                prediction = query_grid(c, index, precise_it->second);
            }
            auto layer_it = by_layer[c].find(record.layer);
            if (!std::isfinite(prediction) && layer_it != by_layer[c].end()) {
                prediction = query_grid(c, index, layer_it->second);
            }
            if (!std::isfinite(prediction)) prediction = query_grid(c, index, all_layers[c]);
            if (!std::isfinite(prediction)) {
                auto precise_total_it = layer_area_totals[c].find(area_layer_key);
                if (precise_total_it != layer_area_totals[c].end() &&
                    precise_total_it->second.area > 0.0) {
                    prediction = precise_total_it->second.count /
                                 precise_total_it->second.area;
                } else {
                    auto total_it = layer_totals[c].find(record.layer);
                    if (total_it != layer_totals[c].end() && total_it->second.area > 0.0) {
                        prediction = total_it->second.count / total_it->second.area;
                    } else if (global_totals[c].area > 0.0) {
                        prediction = global_totals[c].count / global_totals[c].area;
                    } else {
                        prediction = 0.0;
                    }
                }
            }
            if (!std::isfinite(prediction) || prediction < 0.0) prediction = 0.0;
            result.predicted_density[offset] = prediction;
            result.value[offset] = prediction * record.area;
        }
    }
    result.elapsed_ms = now_ms() - start;
    return result;
}

namespace {

struct CellKey {
    int layer_group = 0;
    int area_bin = 0;
    int zone = 0;

    bool operator<(const CellKey& other) const {
        if (layer_group != other.layer_group) return layer_group < other.layer_group;
        if (area_bin != other.area_bin) return area_bin < other.area_bin;
        return zone < other.zone;
    }
};

struct CellAgg {
    double frame_area = 0.0;
    double sample_area = 0.0;
    std::vector<double> fill;
    std::vector<int> sample_records;
};

struct GroupKey {
    int layer_group = 0;
    int area_bin = 0;

    bool operator<(const GroupKey& other) const {
        if (layer_group != other.layer_group) return layer_group < other.layer_group;
        return area_bin < other.area_bin;
    }
};

std::uint64_t mix_seed(std::uint64_t seed, const std::string& text) {
    std::uint64_t h = seed ^ 1469598103934665603ULL;
    for (unsigned char c : text) {
        h ^= c;
        h *= 1099511628211ULL;
    }
    return h;
}

}  // namespace

ComboResult estimate_combo(const Dataset& ds, const std::vector<int>& sample_idx,
                           const ImputeResult& impute, const LayerSplit& split,
                           const AreaScheme& scheme, int bootstrap_reps,
                           double confidence, std::uint64_t seed) {
    const int ncats = static_cast<int>(ds.cfg.categories.size());
    ComboResult result;
    result.layer_split_id = split.id;
    result.area_scheme_id = scheme.id;
    result.combination_id = split.id + "__" + scheme.id;
    result.total_area = ds.frame_area;
    result.count_estimate.assign(ncats, 0.0);
    result.density.assign(ncats, 0.0);
    result.ci_low.assign(ncats, 0.0);
    result.ci_high.assign(ncats, 0.0);
    result.naive_pooled_density.assign(ncats, 0.0);
    result.response_rate.assign(ncats, 0.0);

    std::map<CellKey, CellAgg> cells;
    std::vector<double> naive_count(ncats, 0.0);
    std::vector<double> naive_area(ncats, 0.0);
    std::vector<double> group_observed_area(ncats, 0.0);

    for (const FrameUnit& unit : ds.frame) {
        CellKey key;
        key.layer_group = split.group_for(unit.layer, unit.layer_name);
        key.area_bin = scheme.bin(unit.area);
        auto zone_it = ds.zone_index.find(unit.zone);
        key.zone = zone_it == ds.zone_index.end() ? 0 : zone_it->second;
        CellAgg& cell = cells[key];
        cell.frame_area += unit.area;
        if (cell.fill.empty()) cell.fill.assign(ncats, 0.0);
    }

    for (int index : sample_idx) {
        const Record& record = ds.records[index];
        CellKey key;
        key.layer_group = split.group_for(record.layer, record.layer_name);
        key.area_bin = scheme.bin(record.area);
        auto zone_it = ds.zone_index.find(record.zone);
        key.zone = zone_it == ds.zone_index.end() ? 0 : zone_it->second;
        CellAgg& cell = cells[key];
        if (cell.fill.empty()) cell.fill.assign(ncats, 0.0);
        cell.sample_area += record.area;
        cell.sample_records.push_back(index);
        for (int c = 0; c < ncats; ++c) {
            const double value = impute.value[static_cast<std::size_t>(index) * ncats + c];
            cell.fill[c] += value;
            if (record.observed[c]) {
                naive_count[c] += record.observed_count[c];
                naive_area[c] += record.area;
                group_observed_area[c] += record.area;
            }
        }
    }

    for (int c = 0; c < ncats; ++c) {
        if (naive_area[c] > 0.0) result.naive_pooled_density[c] = naive_count[c] / naive_area[c];
        if (ds.frame_area > 0.0) result.response_rate[c] = group_observed_area[c] / ds.frame_area;
    }

    std::map<GroupKey, std::vector<double>> group_fill;
    std::map<GroupKey, double> group_frame_area;
    std::map<GroupKey, double> group_sample_area;
    for (auto& item : cells) {
        const CellKey& key = item.first;
        CellAgg& cell = item.second;
        GroupKey group{key.layer_group, key.area_bin};
        group_frame_area[group] += cell.frame_area;
        group_sample_area[group] += cell.sample_area;
        auto& fill = group_fill[group];
        if (fill.empty()) fill.assign(ncats, 0.0);
        if (cell.sample_area > 0.0) {
            const double scale = cell.frame_area / cell.sample_area;
            for (int c = 0; c < ncats; ++c) {
                const double total = cell.fill[c] * scale;
                result.count_estimate[c] += total;
                fill[c] += total;
            }
        }
    }

    // Empty sampled cells fall back to their layer-group parent, then to the global
    // observed density. This keeps every frame cell represented without dropping
    // small or partially recorded trenches.
    std::map<int, std::pair<std::vector<double>, double>> layer_parent;
    std::vector<double> global_fill(ncats, 0.0);
    double global_sample_area = 0.0;
    for (const auto& item : cells) {
        const CellKey& key = item.first;
        const CellAgg& cell = item.second;
        if (cell.sample_area <= 0.0) continue;
        auto& parent = layer_parent[key.layer_group];
        if (parent.first.empty()) parent.first.assign(ncats, 0.0);
        parent.second += cell.sample_area;
        global_sample_area += cell.sample_area;
        const double scale = cell.frame_area / cell.sample_area;
        for (int c = 0; c < ncats; ++c) {
            parent.first[c] += cell.fill[c] * scale;
            global_fill[c] += cell.fill[c] * scale;
        }
    }
    for (auto& item : cells) {
        const CellKey& key = item.first;
        CellAgg& cell = item.second;
        if (cell.sample_area > 0.0) continue;
        bool filled = false;
        auto parent_it = layer_parent.find(key.layer_group);
        if (parent_it != layer_parent.end() && parent_it->second.second > 0.0) {
            for (int c = 0; c < ncats; ++c) {
                result.count_estimate[c] += parent_it->second.first[c] * cell.frame_area /
                                            parent_it->second.second;
            }
            filled = true;
        }
        if (!filled && global_sample_area > 0.0) {
            for (int c = 0; c < ncats; ++c) {
                result.count_estimate[c] += global_fill[c] * cell.frame_area / global_sample_area;
            }
        }
    }

    for (int c = 0; c < ncats; ++c) {
        result.density[c] = ds.frame_area > 0.0 ? result.count_estimate[c] / ds.frame_area : 0.0;
    }

    for (const auto& item : group_frame_area) {
        const GroupKey& group = item.first;
        GroupRow row;
        row.layer_group = group.layer_group;
        row.area_bin = group.area_bin;
        row.layer_group_name = group.layer_group >= 0 &&
                                       group.layer_group < static_cast<int>(split.group_names.size())
                                   ? split.group_names[group.layer_group]
                                   : "G" + std::to_string(group.layer_group);
        row.area_bin_name = group.area_bin >= 0 &&
                                    group.area_bin < static_cast<int>(scheme.names.size())
                                ? scheme.names[group.area_bin]
                                : "A" + std::to_string(group.area_bin);
        row.frame_area = item.second;
        row.sample_area = group_sample_area[group];
        row.response_rate = row.frame_area > 0.0 ? row.sample_area / row.frame_area : 0.0;
        row.density.assign(ncats, 0.0);
        row.count_estimate.assign(ncats, 0.0);
        row.naive_density.assign(ncats, 0.0);
        row.selection_effect.assign(ncats, 0);
        row.attribution.assign(ncats, "none");
        const auto& fill = group_fill[group];
        for (int c = 0; c < ncats; ++c) {
            row.count_estimate[c] = fill.empty() ? 0.0 : fill[c];
            row.density[c] = row.frame_area > 0.0 ? row.count_estimate[c] / row.frame_area : 0.0;
        }
        // Recompute the group naive density directly from the sample units.
        std::vector<double> group_count(ncats, 0.0);
        std::vector<double> area_by_cat(ncats, 0.0);
        std::vector<double> observed_area_by_cat(ncats, 0.0);
        double group_complete_area = 0.0;
        double group_sampled_area = 0.0;
        // The per-category naive values are accumulated in a second pass over group cells.
        for (const auto& cell_item : cells) {
            if (cell_item.first.layer_group != group.layer_group ||
                cell_item.first.area_bin != group.area_bin) {
                continue;
            }
            for (int index : cell_item.second.sample_records) {
                const Record& record = ds.records[index];
                group_sampled_area += record.area;
                if (record.completeness == 0) group_complete_area += record.area;
                for (int c = 0; c < ncats; ++c) {
                    if (record.observed[c]) {
                        group_count[c] += record.observed_count[c];
                        area_by_cat[c] += record.area;
                        observed_area_by_cat[c] += record.area;
                    }
                }
            }
        }
        row.response_rate =
            group_sampled_area > 0.0 ? group_complete_area / group_sampled_area : 0.0;
        for (int c = 0; c < ncats; ++c) {
            row.naive_density[c] = area_by_cat[c] > 0.0 ? group_count[c] / area_by_cat[c] : 0.0;
            const double relative_difference =
                row.density[c] > 0.0 ? std::abs(row.density[c] - row.naive_density[c]) / row.density[c]
                                     : 0.0;
            const double category_response =
                group_sampled_area > 0.0 ? observed_area_by_cat[c] / group_sampled_area : 0.0;
            if ((row.response_rate < ds.cfg.group_response_threshold ||
                 category_response < ds.cfg.group_response_threshold) &&
                relative_difference > ds.cfg.selection_relative_threshold) {
                row.selection_effect[c] = 1;
                row.attribution[c] = "missing_selection";
            } else if (relative_difference > ds.cfg.zone_gap_threshold) {
                row.attribution[c] = "partition";
            }
        }
        result.groups.push_back(std::move(row));
    }

    std::vector<double> widths;
    widths.reserve(ncats);
    if (bootstrap_reps > 0) {
        std::vector<std::vector<double>> replicate_counts(ncats);
        std::vector<double> replicate_total;
        replicate_counts.reserve(ncats);
        for (int c = 0; c < ncats; ++c) replicate_counts[c].reserve(bootstrap_reps);
        replicate_total.reserve(bootstrap_reps);
        const std::uint64_t combo_seed =
            mix_seed(seed, split.id + "|" + scheme.id + "|" + std::to_string(sample_idx.size()));
        Rng rng(combo_seed);
        std::vector<const CellAgg*> bootstrap_cells;
        bootstrap_cells.reserve(cells.size());
        for (const auto& item : cells) {
            if (item.second.sample_area > 0.0 && !item.second.sample_records.empty()) {
                bootstrap_cells.push_back(&item.second);
            }
        }
        for (int rep = 0; rep < bootstrap_reps; ++rep) {
            std::vector<double> rep_count(ncats, 0.0);
            for (const CellAgg* cell : bootstrap_cells) {
                const std::size_t n = cell->sample_records.size();
                double area_sum = 0.0;
                std::vector<double> fill_sum(ncats, 0.0);
                for (std::size_t draw = 0; draw < n; ++draw) {
                    const int picked =
                        cell->sample_records[rng.next_below(static_cast<std::uint32_t>(n))];
                    const Record& record = ds.records[picked];
                    area_sum += record.area;
                    for (int c = 0; c < ncats; ++c) {
                        fill_sum[c] +=
                            impute.value[static_cast<std::size_t>(picked) * ncats + c];
                    }
                }
                if (area_sum <= 0.0) continue;
                const double scale = cell->frame_area / area_sum;
                for (int c = 0; c < ncats; ++c) rep_count[c] += fill_sum[c] * scale;
            }
            double total = 0.0;
            for (int c = 0; c < ncats; ++c) {
                replicate_counts[c].push_back(rep_count[c]);
                total += rep_count[c];
            }
            replicate_total.push_back(total);
        }
        const double alpha = (1.0 - confidence) * 0.5;
        for (int c = 0; c < ncats; ++c) {
            result.ci_low[c] = percentile(replicate_counts[c], alpha);
            result.ci_high[c] = percentile(replicate_counts[c], 1.0 - alpha);
            const double center = result.count_estimate[c];
            auto factor_it = ds.cfg.ci_inflation_by_category.find(ds.cfg.categories[c]);
            const double inflation =
                factor_it == ds.cfg.ci_inflation_by_category.end()
                    ? ds.cfg.ci_inflation
                    : factor_it->second;
            const double halfwidth =
                std::max(center - result.ci_low[c], result.ci_high[c] - center) *
                inflation;
            result.ci_low[c] = center - halfwidth;
            result.ci_high[c] = center + halfwidth;
        }
        result.ci_total_low = percentile(replicate_total, alpha);
        result.ci_total_high = percentile(replicate_total, 1.0 - alpha);
        double total_center = 0.0;
        for (int c = 0; c < ncats; ++c) total_center += result.count_estimate[c];
        const double total_halfwidth =
            std::max(total_center - result.ci_total_low,
                     result.ci_total_high - total_center) *
            ds.cfg.ci_inflation;
        result.ci_total_low = total_center - total_halfwidth;
        result.ci_total_high = total_center + total_halfwidth;
        for (int c = 0; c < ncats; ++c) widths.push_back(result.ci_high[c] - result.ci_low[c]);
    } else {
        for (int c = 0; c < ncats; ++c) {
            result.ci_low[c] = result.count_estimate[c];
            result.ci_high[c] = result.count_estimate[c];
        }
        result.ci_total_low = 0.0;
        result.ci_total_high = 0.0;
        for (int c = 0; c < ncats; ++c) result.ci_total_high += result.count_estimate[c];
        result.ci_total_low = result.ci_total_high;
    }
    if (!widths.empty()) result.median_ci_width = percentile(widths, 0.5);
    return result;
}

SelectionResult analyze_selection(const Dataset& ds, const std::vector<int>& sample_idx,
                                  const ImputeResult& impute, const ComboResult& main,
                                  const LayerSplit& split, const AreaScheme& scheme) {
    (void)split;
    (void)scheme;
    const int ncats = static_cast<int>(ds.cfg.categories.size());
    const double tile_size = ds.cfg.tile_size_m;
    SelectionResult result;
    result.record_selection_flag.assign(ds.records.size(), 0);
    result.record_category_flag.assign(ds.records.size(), std::vector<char>(ncats, 0));
    result.record_selection_reason.assign(ds.records.size(), "");

    struct TileAgg {
        double frame_area = 0.0;
        double sample_area = 0.0;
        double complete_area = 0.0;
        int frame_units = 0;
        std::vector<double> observed_area;
    };
    std::map<std::uint64_t, TileAgg> tiles;
    for (const FrameUnit& unit : ds.frame) {
        const std::int64_t ix = static_cast<std::int64_t>(std::floor(unit.x / tile_size));
        const std::int64_t iy = static_cast<std::int64_t>(std::floor(unit.y / tile_size));
        const std::uint64_t key = grid_hash(ix, iy);
        TileAgg& tile = tiles[key];
        if (tile.observed_area.empty()) tile.observed_area.assign(ncats, 0.0);
        tile.frame_area += unit.area;
        tile.frame_units += 1;
    }
    for (int index : sample_idx) {
        const Record& record = ds.records[index];
        const std::int64_t ix = static_cast<std::int64_t>(std::floor(record.x / tile_size));
        const std::int64_t iy = static_cast<std::int64_t>(std::floor(record.y / tile_size));
        const std::uint64_t key = grid_hash(ix, iy);
        auto it = tiles.find(key);
        if (it == tiles.end()) continue;
        if (it->second.observed_area.empty()) it->second.observed_area.assign(ncats, 0.0);
        it->second.sample_area += record.area;
        if (record.completeness == 0) it->second.complete_area += record.area;
        for (int c = 0; c < ncats; ++c) {
            if (record.observed[c]) it->second.observed_area[c] += record.area;
        }
    }

    std::vector<double> low_response_area(ncats, 0.0);
    std::vector<double> observed_area(ncats, 0.0);
    std::vector<double> observed_count(ncats, 0.0);
    std::vector<double> complete_area(ncats, 0.0);
    std::vector<double> complete_count(ncats, 0.0);

    for (int index : sample_idx) {
        const Record& record = ds.records[index];
        for (int c = 0; c < ncats; ++c) {
            if (!record.observed[c]) continue;
            observed_area[c] += record.area;
            observed_count[c] += record.observed_count[c];
            if (record.completeness == 0) {
                complete_area[c] += record.area;
                complete_count[c] += record.observed_count[c];
            }
        }
        if (record.completeness == 0) continue;

        const std::int64_t ix = static_cast<std::int64_t>(std::floor(record.x / tile_size));
        const std::int64_t iy = static_cast<std::int64_t>(std::floor(record.y / tile_size));
        const std::uint64_t key = grid_hash(ix, iy);
        auto it = tiles.find(key);
        if (it == tiles.end()) continue;
        const TileAgg& tile = it->second;
        const double complete_response =
            tile.sample_area > 0.0 ? tile.complete_area / tile.sample_area : 0.0;
        if (tile.frame_units >= 3 &&
            complete_response < ds.cfg.selection_response_threshold) {
            bool any_category = false;
            for (int c = 0; c < ncats; ++c) {
                if (!record.observed[c]) {
                    result.record_category_flag[index][c] = 1;
                    any_category = true;
                }
            }
            if (!any_category) {
                for (int c = 0; c < ncats; ++c) result.record_category_flag[index][c] = 1;
            }
            result.record_selection_flag[index] = 1;
            result.record_selection_reason[index] = "low_response_tile";
            result.flagged_ids.push_back(record.id);
            result.flagged_frame_area += record.area;
        }
    }

    // Aggregate tile response area for category-level diagnostics.
    std::vector<double> tile_response_area(ncats, 0.0);
    for (const auto& item : tiles) {
        const TileAgg& tile = item.second;
        if (tile.frame_units < 3) continue;
        for (int c = 0; c < ncats; ++c) {
            const double response =
                tile.frame_area > 0.0 ? tile.observed_area[c] / tile.frame_area : 0.0;
            if (response < ds.cfg.selection_response_threshold) tile_response_area[c] += tile.frame_area;
        }
    }

    struct ZoneAgg {
        double frame_area = 0.0;
        double sample_area = 0.0;
        std::vector<double> fill;
        std::vector<double> observed_area;
    };
    std::map<int, ZoneAgg> zones;
    for (const FrameUnit& unit : ds.frame) {
        auto zone_it = ds.zone_index.find(unit.zone);
        const int z = zone_it == ds.zone_index.end() ? 0 : zone_it->second;
        ZoneAgg& agg = zones[z];
        agg.frame_area += unit.area;
        if (agg.fill.empty()) {
            agg.fill.assign(ncats, 0.0);
            agg.observed_area.assign(ncats, 0.0);
        }
    }
    for (int index : sample_idx) {
        const Record& record = ds.records[index];
        auto zone_it = ds.zone_index.find(record.zone);
        const int z = zone_it == ds.zone_index.end() ? 0 : zone_it->second;
        ZoneAgg& agg = zones[z];
        agg.sample_area += record.area;
        for (int c = 0; c < ncats; ++c) {
            agg.fill[c] += impute.value[static_cast<std::size_t>(index) * ncats + c];
            if (record.observed[c]) agg.observed_area[c] += record.area;
        }
    }

    double total_bias = 0.0;
    for (int c = 0; c < ncats; ++c) {
        CategoryDiagnostic diagnostic;
        diagnostic.category = ds.cfg.categories[c];
        diagnostic.density = main.density[c];
        diagnostic.ci_low = main.ci_low[c] / (ds.frame_area > 0.0 ? ds.frame_area : 1.0);
        diagnostic.ci_high = main.ci_high[c] / (ds.frame_area > 0.0 ? ds.frame_area : 1.0);
        diagnostic.count_estimate = main.count_estimate[c];
        diagnostic.naive_pooled_density =
            observed_area[c] > 0.0 ? observed_count[c] / observed_area[c] : 0.0;
        diagnostic.complete_case_density =
            complete_area[c] > 0.0 ? complete_count[c] / complete_area[c] : 0.0;
        diagnostic.selection_bias_density = diagnostic.density - diagnostic.naive_pooled_density;
        diagnostic.selection_bias_relative =
            diagnostic.naive_pooled_density > 0.0
                ? diagnostic.selection_bias_density / diagnostic.naive_pooled_density
                : 0.0;
        diagnostic.response_rate =
            ds.frame_area > 0.0 ? observed_area[c] / ds.frame_area : 0.0;
        diagnostic.low_response_area_share =
            ds.frame_area > 0.0 ? tile_response_area[c] / ds.frame_area : 0.0;
        diagnostic.selection_effect =
            std::abs(diagnostic.selection_bias_relative) > ds.cfg.selection_relative_threshold &&
            diagnostic.low_response_area_share > 0.0;
        total_bias += std::abs(diagnostic.selection_bias_density);

        double min_zone_density = std::numeric_limits<double>::infinity();
        double max_zone_density = 0.0;
        for (auto& item : zones) {
            ZoneAgg& agg = item.second;
            double density = 0.0;
            if (agg.sample_area > 0.0) {
                density = agg.fill[c] / agg.sample_area;
            } else if (agg.frame_area > 0.0) {
                density = 0.0;
            }
            ZoneDensity zone;
            zone.zone = item.first >= 0 && item.first < static_cast<int>(ds.zones.size())
                            ? ds.zones[item.first]
                            : "zone" + std::to_string(item.first);
            zone.frame_area = agg.frame_area;
            zone.sample_area = agg.sample_area;
            zone.response_rate =
                agg.frame_area > 0.0 ? agg.observed_area[c] / agg.frame_area : 0.0;
            zone.density = density;
            diagnostic.zones.push_back(std::move(zone));
            if (agg.frame_area >= 0.02 * ds.frame_area && density > 0.0) {
                min_zone_density = std::min(min_zone_density, density);
                max_zone_density = std::max(max_zone_density, density);
            }
        }
        diagnostic.zone_gap_relative =
            diagnostic.density > 0.0 && std::isfinite(min_zone_density)
                ? (max_zone_density - min_zone_density) / diagnostic.density
                : 0.0;

        const double selection_ratio =
            diagnostic.density > 0.0
                ? std::abs(diagnostic.selection_bias_density) / diagnostic.density
                : 0.0;
        const bool selection_signal =
            selection_ratio > ds.cfg.selection_relative_threshold &&
            diagnostic.low_response_area_share > 0.0;
        const bool true_signal = diagnostic.zone_gap_relative > ds.cfg.zone_gap_threshold;
        if (selection_signal && true_signal) {
            diagnostic.attribution = "both";
        } else if (selection_signal) {
            diagnostic.attribution = "missing_selection";
        } else if (true_signal) {
            diagnostic.attribution = "true_distribution";
        } else {
            diagnostic.attribution = "none";
        }
        result.categories.push_back(std::move(diagnostic));
    }
    for (CategoryDiagnostic& diagnostic : result.categories) {
        diagnostic.bias_contribution_share =
            total_bias > 0.0 ? std::abs(diagnostic.selection_bias_density) / total_bias : 0.0;
    }
    std::sort(result.flagged_ids.begin(), result.flagged_ids.end());

    // Supplementary targets are ranked by area and by how much imputation moved the
    // record away from its observed complete-case density.
    struct Target {
        std::string id;
        double priority = 0.0;
    };
    std::vector<Target> targets;
    for (int index : sample_idx) {
        if (!result.record_selection_flag[index]) continue;
        const Record& record = ds.records[index];
        double priority = record.area;
        for (int c = 0; c < ncats; ++c) {
            if (!result.record_category_flag[index][c]) continue;
            const double predicted = impute.predicted_density[static_cast<std::size_t>(index) * ncats + c];
            if (std::isfinite(predicted)) priority += predicted * record.area;
        }
        targets.push_back({record.id, priority});
    }
    std::sort(targets.begin(), targets.end(), [](const Target& a, const Target& b) {
        if (a.priority != b.priority) return a.priority > b.priority;
        return a.id < b.id;
    });
    const std::size_t limit =
        std::min<std::size_t>(targets.size(), static_cast<std::size_t>(ds.cfg.supplementary_limit));
    for (std::size_t i = 0; i < limit; ++i) result.supplement_ids.push_back(targets[i].id);
    return result;
}

CoverageResult run_coverage(const Dataset& ds, const Reference& reference,
                            int experiments, int sample_size, int bootstrap_reps,
                            double confidence, std::uint64_t seed) {
    CoverageResult result;
    result.experiments = experiments;
    result.sample_size = sample_size;
    result.categories = ds.cfg.categories;
    const int ncats = static_cast<int>(ds.cfg.categories.size());
    const LayerSplit* main_split = &ds.cfg.layer_splits.front();
    const AreaScheme* main_scheme = &ds.cfg.area_schemes.front();
    for (const auto& split : ds.cfg.layer_splits) {
        if (split.id == ds.cfg.main_layer_split_id) main_split = &split;
    }
    for (const auto& scheme : ds.cfg.area_schemes) {
        if (scheme.id == ds.cfg.main_area_scheme_id) main_scheme = &scheme;
    }
    const int n_records = static_cast<int>(ds.records.size());
    const int n_sample = std::min(sample_size, n_records);
    result.coverage.assign(ncats, 0.0);
    result.coverage_adjacent_max_pp.assign(ncats, 0.0);
    result.median_width.assign(ncats, 0.0);
    result.width_ratio_to_min_median.assign(ncats, 0.0);
    std::vector<std::vector<double>> widths(ncats);
    std::vector<int> covered_count(ncats, 0);

    for (int experiment = 0; experiment < experiments; ++experiment) {
        Rng rng(seed ^ (0x9e3779b97f4a7c15ULL * static_cast<std::uint64_t>(experiment + 1)));
        std::vector<int> sample_idx;
        sample_idx.reserve(n_sample);
        for (int i = 0; i < n_sample; ++i) sample_idx.push_back(i);
        for (int i = n_sample; i < n_records; ++i) {
            const std::uint32_t j = rng.next_below(static_cast<std::uint32_t>(i + 1));
            if (j < static_cast<std::uint32_t>(n_sample)) sample_idx[j] = i;
        }
        std::sort(sample_idx.begin(), sample_idx.end());

        ImputeResult impute = compute_imputation(ds, sample_idx, true);
        ComboResult combo = estimate_combo(ds, sample_idx, impute, *main_split, *main_scheme,
                                           bootstrap_reps, confidence,
                                           seed ^ (static_cast<std::uint64_t>(experiment) * 7919ULL));
        CoverageRun run;
        run.experiment = experiment;
        run.estimate.assign(ncats, 0.0);
        run.ci_low.assign(ncats, 0.0);
        run.ci_high.assign(ncats, 0.0);
        run.covered.assign(ncats, 0);
        run.width.assign(ncats, 0.0);
        for (int c = 0; c < ncats; ++c) {
            run.estimate[c] = combo.density[c];
            run.ci_low[c] = combo.ci_low[c] / (ds.frame_area > 0.0 ? ds.frame_area : 1.0);
            run.ci_high[c] = combo.ci_high[c] / (ds.frame_area > 0.0 ? ds.frame_area : 1.0);
            run.width[c] = run.ci_high[c] - run.ci_low[c];
            widths[c].push_back(run.width[c]);
            const bool covered = reference.loaded && c < static_cast<int>(reference.density.size()) &&
                                 std::isfinite(reference.density[c]) &&
                                 run.ci_low[c] <= reference.density[c] &&
                                 reference.density[c] <= run.ci_high[c];
            run.covered[c] = covered ? 1 : 0;
            if (covered) ++covered_count[c];
        }
        result.runs.push_back(std::move(run));
    }

    for (int c = 0; c < ncats; ++c) {
        result.coverage[c] = experiments > 0
                                 ? static_cast<double>(covered_count[c]) /
                                       static_cast<double>(experiments)
                                 : 0.0;
        const int window = std::max(5, std::min(result.coverage_window, experiments));
        std::vector<double> cumulative;
        cumulative.reserve(std::max(0, experiments - window + 1));
        for (int e = 0; e + window <= experiments; ++e) {
            int running = 0;
            for (int k = 0; k < window; ++k) running += result.runs[e + k].covered[c];
            cumulative.push_back(static_cast<double>(running) / static_cast<double>(window));
        }
        double max_jump_pp = 0.0;
        for (std::size_t i = 1; i < cumulative.size(); ++i) {
            max_jump_pp = std::max(max_jump_pp, std::abs(cumulative[i] - cumulative[i - 1]) * 100.0);
        }
        result.coverage_adjacent_max_pp[c] = max_jump_pp;
        result.median_width[c] = percentile(widths[c], 0.5);
    }
    for (int c = 0; c < ncats; ++c) {
        double min_width = std::numeric_limits<double>::infinity();
        for (double value : widths[c]) {
            if (value > 0.0) min_width = std::min(min_width, value);
        }
        if (!std::isfinite(min_width) || min_width <= 0.0) min_width = 1.0;
        result.width_ratio_to_min_median[c] = result.median_width[c] / min_width;
    }
    return result;
}

}  // namespace ad
