#include "landscape/generator.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdio>
#include <iomanip>
#include <random>
#include <sstream>
#include <utility>
#include <unordered_map>

namespace landscape {
namespace {

uint64_t fnv1a_bytes(const std::string& bytes) {
  uint64_t hash = 1469598103934665603ULL;
  for (unsigned char value : bytes) {
    hash ^= static_cast<uint64_t>(value);
    hash *= 1099511628211ULL;
  }
  return hash;
}

class DeterministicRng {
 public:
  explicit DeterministicRng(uint64_t seed) : state_(seed == 0 ? 0x9e3779b97f4a7c15ULL : seed) {}

  uint64_t next_u64() {
    uint64_t z = (state_ += 0x9e3779b97f4a7c15ULL);
    z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
    z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
    return z ^ (z >> 31);
  }

  double unit() {
    return static_cast<double>(next_u64() >> 11) *
           (1.0 / 9007199254740992.0);
  }

  uint32_t below(uint32_t bound) {
    if (bound == 0) return 0;
    return static_cast<uint32_t>(next_u64() % bound);
  }

  int between(int low, int high) {
    if (high <= low) return low;
    return low + static_cast<int>(next_u64() % static_cast<uint64_t>(high - low + 1));
  }

 private:
  uint64_t state_;
};

std::string padded(uint64_t value, int width) {
  std::ostringstream out;
  out << std::setw(width) << std::setfill('0') << value;
  return out.str();
}

std::string json_escape(const std::string& value) {
  std::string escaped;
  escaped.reserve(value.size() + 8);
  for (char ch : value) {
    switch (ch) {
      case '"': escaped += "\\\""; break;
      case '\\': escaped += "\\\\"; break;
      case '\n': escaped += "\\n"; break;
      case '\r': escaped += "\\r"; break;
      case '\t': escaped += "\\t"; break;
      default:
        if (static_cast<unsigned char>(ch) < 0x20) {
          char buffer[8];
          std::snprintf(buffer, sizeof(buffer), "\\u%04x",
                        static_cast<unsigned char>(ch));
          escaped += buffer;
        } else {
          escaped.push_back(ch);
        }
    }
  }
  return escaped;
}

std::string checksum_points(const std::vector<PointFileRow>& points) {
  std::string canonical;
  canonical.reserve(points.size() * 80);
  for (const PointFileRow& point : points) {
    canonical += point.id;
    canonical.push_back('\t');
    canonical += point.category;
    canonical.push_back('\t');
    canonical += std::to_string(point.x_m);
    canonical.push_back('\t');
    canonical += std::to_string(point.y_m);
    canonical.push_back('\t');
    canonical += std::to_string(point.crown_dm);
    canonical.push_back('\t');
    canonical += std::to_string(point.height_dm);
    canonical.push_back('\t');
    canonical += point.provenance;
    canonical.push_back('\n');
  }
  return std::to_string(fnv1a_bytes(canonical));
}

std::string checksum_queries(const std::vector<QueryFileRow>& queries) {
  std::string canonical;
  canonical.reserve(queries.size() * 160);
  for (const QueryFileRow& query : queries) {
    canonical += query.query_id;
    canonical.push_back('\t');
    canonical += query.group;
    canonical.push_back('\t');
    canonical += query.combo_id;
    canonical.push_back('\t');
    canonical += query.repeat_of;
    canonical.push_back('\t');
    canonical += std::to_string(query.x_m);
    canonical.push_back('\t');
    canonical += std::to_string(query.y_m);
    canonical.push_back('\t');
    canonical += std::to_string(query.radius_m);
    canonical.push_back('\t');
    canonical += std::to_string(query.limit);
    canonical.push_back('\t');
    canonical += query.category;
    canonical.push_back('\t');
    canonical += query.has_min_crown ? std::to_string(query.min_crown_dm) : "";
    canonical.push_back('\t');
    canonical += query.has_max_crown ? std::to_string(query.max_crown_dm) : "";
    canonical.push_back('\t');
    canonical += query.has_min_height ? std::to_string(query.min_height_dm) : "";
    canonical.push_back('\t');
    canonical += query.has_max_height ? std::to_string(query.max_height_dm) : "";
    canonical.push_back('\n');
  }
  return std::to_string(fnv1a_bytes(canonical));
}

QueryFileRow random_query_spec(DeterministicRng& rng, int domain) {
  static const std::array<int, 4> radii = {6, 15, 40, 100};
  static const std::array<uint32_t, 4> limits = {1, 5, 20, 100};
  QueryFileRow query;
  query.x_m = rng.between(0, domain);
  query.y_m = rng.between(0, domain);
  query.radius_m = radii[rng.below(static_cast<uint32_t>(radii.size()))];
  query.limit = limits[rng.below(static_cast<uint32_t>(limits.size()))];
  return query;
}

struct RepeatSequence {
  std::vector<QueryFileRow> rows;
  RepeatDistribution distribution;
};

RepeatSequence build_repeat_sequence(DeterministicRng& rng,
                                      uint32_t call_count,
                                      uint32_t unique_count,
                                      const std::string& id_prefix,
                                      const std::string& group,
                                      const std::string& combo_id) {
  if (unique_count == 0 || unique_count > call_count) {
    throw std::invalid_argument("repeat sequence requires 0 < unique_count <= call_count");
  }

  std::vector<QueryFileRow> bases(unique_count);
  for (uint32_t i = 0; i < unique_count; ++i) {
    bases[i] = random_query_spec(rng, 2000);
    bases[i].query_id = id_prefix + "-BASE-" + padded(i + 1, 5);
    bases[i].group = group;
    bases[i].combo_id = combo_id;
  }

  std::vector<uint32_t> tokens;
  tokens.reserve(call_count);
  for (uint32_t i = 0; i < unique_count; ++i) tokens.push_back(i);
  for (uint32_t i = unique_count; i < call_count; ++i) {
    tokens.push_back(rng.below(unique_count));
  }

  for (std::size_t i = tokens.size() - 1; i > 0; --i) {
    const std::size_t j = rng.below(static_cast<uint32_t>(i + 1));
    std::swap(tokens[i], tokens[j]);
  }

  std::vector<uint64_t> calls(unique_count, 0);
  std::vector<bool> seen(unique_count, false);
  RepeatSequence sequence;
  sequence.rows.reserve(call_count);

  for (uint32_t position = 0; position < call_count; ++position) {
    const uint32_t base_index = tokens[position];
    ++calls[base_index];

    QueryFileRow row = bases[base_index];
    row.query_id = id_prefix + "-Q-" + padded(position + 1, 6);
    row.order = static_cast<int64_t>(position);
    row.group = group;
    row.combo_id = combo_id;
    row.repeat_of = seen[base_index] ? bases[base_index].query_id : std::string();
    seen[base_index] = true;
    sequence.rows.push_back(std::move(row));
  }

  uint64_t max_multiplicity = 0;
  for (uint64_t count : calls) max_multiplicity = std::max(max_multiplicity, count);
  sequence.distribution.calls = call_count;
  sequence.distribution.unique_queries = unique_count;
  sequence.distribution.repeat_calls = call_count - unique_count;
  sequence.distribution.repeat_rate =
      static_cast<double>(sequence.distribution.repeat_calls) /
      static_cast<double>(call_count);
  sequence.distribution.max_multiplicity = max_multiplicity;
  sequence.distribution.multiplicity_histogram.assign(max_multiplicity + 1, 0);
  for (uint64_t count : calls) {
    ++sequence.distribution.multiplicity_histogram[count];
  }
  sequence.distribution.description =
      "Each token is an exact query parameter tuple; repeat_of links a later "
      "call to its first generated template.";
  return sequence;
}

std::string format_repeat_distribution_json(const RepeatDistribution& distribution) {
  std::ostringstream out;
  out << "{\n"
      << "      \"calls\": " << distribution.calls << ",\n"
      << "      \"unique_queries\": " << distribution.unique_queries << ",\n"
      << "      \"repeat_calls\": " << distribution.repeat_calls << ",\n"
      << "      \"repeat_rate\": " << std::fixed << std::setprecision(6)
      << distribution.repeat_rate << ",\n"
      << "      \"max_multiplicity\": " << distribution.max_multiplicity << ",\n"
      << "      \"multiplicity_histogram_by_template_call_count\": [";
  for (std::size_t i = 0; i < distribution.multiplicity_histogram.size(); ++i) {
    if (i) out << ',';
    out << distribution.multiplicity_histogram[i];
  }
  out << "],\n"
      << "      \"description\": \"" << json_escape(distribution.description) << "\"\n"
      << '}';
  return out.str();
}

}  // namespace

std::vector<ScaleSpec> scale_specs() {
  return {
      {"small", 80000, 0x4c414e4453434150ULL + 0x1000ULL, 2000},
      {"medium", 90000, 0x4c414e4453434150ULL + 0x2000ULL, 2000},
      {"large", 100000, 0x4c414e4453434150ULL + 0x3000ULL, 2000},
      {"xlarge", 120000, 0x4c414e4453434150ULL + 0x4000ULL, 2000},
  };
}

const ScaleSpec& scale_spec_by_name(const std::string& name) {
  static const std::vector<ScaleSpec> specs = scale_specs();
  for (const ScaleSpec& spec : specs) {
    if (spec.name == name) return spec;
  }
  throw std::invalid_argument("unknown scale: " + name);
}

std::string repeat_distribution_json(const RepeatDistribution& distribution) {
  return format_repeat_distribution_json(distribution);
}

std::vector<QueryFileRow> generate_latency_queries(const ScaleSpec& spec,
                                                    uint32_t count) {
  DeterministicRng rng(spec.seed ^ 0x4c4154454e435951ULL);
  const uint32_t unique_count = count * 2u / 5u;  // 60% repeat calls
  return build_repeat_sequence(rng, count, unique_count, "LAT", "latency",
                               "latency_mixed")
      .rows;
}

GeneratedDataset generate_dataset(const ScaleSpec& spec, uint32_t latency_count) {
  if (latency_count == 0) throw std::invalid_argument("latency_count must be positive");
  const uint32_t latency_unique_count = latency_count * 2u / 5u;
  GeneratedDataset dataset;
  DeterministicRng point_rng(spec.seed);
  DeterministicRng query_rng(spec.seed ^ 0x5155455259313030ULL);
  DeterministicRng latency_rng(spec.seed ^ 0x4c4154454e435951ULL);

  static const std::vector<std::string> categories = {
      "tree", "shrub", "groundcover", "structure", "rock", "water"};
  static const std::array<double, 6> category_weights = {
      0.30, 0.24, 0.20, 0.10, 0.09, 0.07};

  std::vector<std::pair<int, int>> centers;
  centers.reserve(32);
  for (int i = 0; i < 32; ++i) {
    centers.emplace_back(point_rng.between(80, spec.domain_m - 80),
                         point_rng.between(80, spec.domain_m - 80));
  }

  dataset.points.resize(spec.point_count);
  std::vector<uint32_t> special_anchors;
  special_anchors.reserve(80);

  for (uint32_t i = 0; i < spec.point_count; ++i) {
    PointFileRow& point = dataset.points[i];
    point.id = "P" + padded(static_cast<uint64_t>(i + 1), 7);

    double category_draw = point_rng.unit();
    double cumulative = 0.0;
    size_t category_index = categories.size() - 1;
    for (size_t c = 0; c < categories.size(); ++c) {
      cumulative += category_weights[c];
      if (category_draw <= cumulative) {
        category_index = c;
        break;
      }
    }
    point.category = categories[category_index];

    if (point.category == "tree") {
      point.crown_dm = point_rng.between(40, 120);
      point.height_dm = point_rng.between(60, 220);
    } else if (point.category == "shrub") {
      point.crown_dm = point_rng.between(8, 35);
      point.height_dm = point_rng.between(10, 45);
    } else if (point.category == "groundcover") {
      point.crown_dm = point_rng.between(5, 20);
      point.height_dm = point_rng.between(3, 15);
    } else if (point.category == "structure") {
      point.crown_dm = point_rng.between(20, 80);
      point.height_dm = point_rng.between(20, 120);
    } else if (point.category == "rock") {
      point.crown_dm = point_rng.between(10, 60);
      point.height_dm = point_rng.between(5, 30);
    } else {
      point.crown_dm = point_rng.between(30, 150);
      point.height_dm = point_rng.between(1, 8);
    }

    if (point_rng.unit() < 0.58) {
      const auto center = centers[point_rng.below(static_cast<uint32_t>(centers.size()))];
      const int spread = 20 + point_rng.between(0, 70);
      const int dx = (point_rng.between(-spread, spread) +
                      point_rng.between(-spread, spread)) /
                     2;
      const int dy = (point_rng.between(-spread, spread) +
                      point_rng.between(-spread, spread)) /
                     2;
      point.x_m = std::clamp(center.first + dx, 0, spec.domain_m);
      point.y_m = std::clamp(center.second + dy, 0, spec.domain_m);
      point.provenance = "cluster";
    } else {
      point.x_m = point_rng.between(0, spec.domain_m);
      point.y_m = point_rng.between(0, spec.domain_m);
      point.provenance = "uniform";
    }
  }

  const uint32_t exact_groups =
      std::max<uint32_t>(8, std::min<uint32_t>(48, spec.point_count / 2500));
  for (uint32_t group = 0; group < exact_groups; ++group) {
    const uint32_t anchor = point_rng.below(spec.point_count);
    special_anchors.push_back(anchor);
    dataset.points[anchor].provenance = "special_anchor";
    const int copies = 2 + point_rng.between(0, 3);
    for (int copy = 0; copy < copies; ++copy) {
      uint32_t target = point_rng.below(spec.point_count);
      while (target == anchor) target = point_rng.below(spec.point_count);
      PointFileRow& anchor_point = dataset.points[anchor];
      PointFileRow& target_point = dataset.points[target];
      target_point.x_m = anchor_point.x_m;
      target_point.y_m = anchor_point.y_m;
      target_point.provenance = "exact_duplicate";
      if (copy == 0) {
        target_point.id = anchor_point.id;
        target_point.category = anchor_point.category;
        target_point.crown_dm = anchor_point.crown_dm;
        target_point.height_dm = anchor_point.height_dm;
      }
    }
  }

  const uint32_t near_groups =
      std::max<uint32_t>(12, std::min<uint32_t>(36, spec.point_count / 4000));
  for (uint32_t group = 0; group < near_groups; ++group) {
    const uint32_t anchor = point_rng.below(spec.point_count);
    special_anchors.push_back(anchor);
    dataset.points[anchor].provenance = "special_anchor";
    const int members = 3 + point_rng.between(0, 5);
    for (int member = 0; member < members; ++member) {
      uint32_t target = point_rng.below(spec.point_count);
      while (target == anchor) target = point_rng.below(spec.point_count);
      const int dx = point_rng.between(-3, 3);
      const int dy = point_rng.between(-3, 3);
      PointFileRow& target_point = dataset.points[target];
      target_point.x_m = std::clamp(dataset.points[anchor].x_m + dx,
                                     int64_t{0}, static_cast<int64_t>(spec.domain_m));
      target_point.y_m = std::clamp(dataset.points[anchor].y_m + dy,
                                     int64_t{0}, static_cast<int64_t>(spec.domain_m));
      target_point.provenance = "near_coincident";
    }
  }

  std::vector<QueryFileRow>& queries = dataset.correctness_queries;
  auto add_query = [&](QueryFileRow query) {
    query.order = static_cast<int64_t>(queries.size());
    queries.push_back(std::move(query));
  };

  auto make_query = [&](const std::string& id, const std::string& group,
                        const std::string& combo, int64_t x, int64_t y,
                        int64_t radius, uint32_t limit) {
    QueryFileRow query;
    query.query_id = id;
    query.group = group;
    query.combo_id = combo;
    query.repeat_of = "";
    query.x_m = x;
    query.y_m = y;
    query.radius_m = radius;
    query.limit = limit;
    return query;
  };

  const std::array<int, 4> matrix_radii = {6, 15, 40, 100};
  const std::array<uint32_t, 4> matrix_limits = {1, 5, 20, 100};
  uint32_t matrix_serial = 0;
  for (int radius : matrix_radii) {
    for (uint32_t limit : matrix_limits) {
      const std::string combo = "matrix_r" + std::to_string(radius) +
                                "_k" + std::to_string(limit) + "_all";
      for (int position_type = 0; position_type < 3; ++position_type) {
        int64_t x = 0;
        int64_t y = 0;
        if (position_type == 0) {
          x = query_rng.between(0, spec.domain_m);
          y = query_rng.between(0, spec.domain_m);
        } else if (position_type == 1) {
          const PointFileRow& point =
              dataset.points[query_rng.below(spec.point_count)];
          x = point.x_m;
          y = point.y_m;
        } else {
          const uint32_t anchor =
              special_anchors[query_rng.below(static_cast<uint32_t>(special_anchors.size()))];
          x = dataset.points[anchor].x_m;
          y = dataset.points[anchor].y_m;
        }
        add_query(make_query("M-" + padded(++matrix_serial, 5), "matrix", combo,
                             x, y, radius, limit));
      }
    }
  }

  uint32_t filter_serial = 0;
  for (const std::string& category : categories) {
    const PointFileRow& center =
        dataset.points[query_rng.below(spec.point_count)];
    QueryFileRow query = make_query(
        "F-CAT-" + category + "-" + padded(++filter_serial, 3), "filter",
        "filter_category_" + category, center.x_m, center.y_m, 40, 20);
    query.category = category;
    add_query(std::move(query));
  }

  const std::array<std::pair<int64_t, int64_t>, 4> crown_ranges = {
      std::make_pair<int64_t, int64_t>(0, 30),
      std::make_pair<int64_t, int64_t>(31, 80),
      std::make_pair<int64_t, int64_t>(81, 200),
      std::make_pair<int64_t, int64_t>(0, 200)};
  for (const auto& range : crown_ranges) {
    const PointFileRow& center =
        dataset.points[query_rng.below(spec.point_count)];
    QueryFileRow query = make_query(
        "F-CROWN-" + padded(++filter_serial, 3), "filter",
        "filter_crown_" + std::to_string(range.first) + "_" + std::to_string(range.second),
        center.x_m, center.y_m, 60, 50);
    query.has_min_crown = true;
    query.has_max_crown = true;
    query.min_crown_dm = range.first;
    query.max_crown_dm = range.second;
    add_query(std::move(query));
  }

  const std::array<std::pair<int64_t, int64_t>, 4> height_ranges = {
      std::make_pair<int64_t, int64_t>(0, 45),
      std::make_pair<int64_t, int64_t>(46, 120),
      std::make_pair<int64_t, int64_t>(121, 300),
      std::make_pair<int64_t, int64_t>(0, 300)};
  for (const auto& range : height_ranges) {
    const PointFileRow& center =
        dataset.points[query_rng.below(spec.point_count)];
    QueryFileRow query = make_query(
        "F-HEIGHT-" + padded(++filter_serial, 3), "filter",
        "filter_height_" + std::to_string(range.first) + "_" + std::to_string(range.second),
        center.x_m, center.y_m, 60, 50);
    query.has_min_height = true;
    query.has_max_height = true;
    query.min_height_dm = range.first;
    query.max_height_dm = range.second;
    add_query(std::move(query));
  }

  struct CombinedFilter {
    std::string category;
    int64_t crown_min;
    int64_t crown_max;
    int64_t height_min;
    int64_t height_max;
  };
  const std::array<CombinedFilter, 3> combined = {{
      {"tree", 40, 120, 60, 220},
      {"shrub", 8, 35, 10, 45},
      {"structure", 20, 80, 20, 120},
  }};
  for (const CombinedFilter& filter : combined) {
    const PointFileRow& center =
        dataset.points[query_rng.below(spec.point_count)];
    QueryFileRow query = make_query(
        "F-COMBINED-" + padded(++filter_serial, 3), "filter",
        "filter_combined_" + filter.category, center.x_m, center.y_m, 60, 50);
    query.category = filter.category;
    query.has_min_crown = query.has_max_crown = true;
    query.min_crown_dm = filter.crown_min;
    query.max_crown_dm = filter.crown_max;
    query.has_min_height = query.has_max_height = true;
    query.min_height_dm = filter.height_min;
    query.max_height_dm = filter.height_max;
    add_query(std::move(query));
  }

  QueryFileRow empty_filter = make_query("EDGE-EMPTY", "edge", "edge_empty_filter",
                                         spec.domain_m / 2, spec.domain_m / 2, 40, 20);
  add_query(std::move(empty_filter));

  QueryFileRow missing_category = make_query("EDGE-NO-CATEGORY", "edge",
                                            "edge_all_excluded_category",
                                            spec.domain_m / 2, spec.domain_m / 2, 40, 20);
  missing_category.category = "__no_such_category__";
  add_query(std::move(missing_category));

  QueryFileRow impossible_crown = make_query("EDGE-NO-CROWN", "edge",
                                             "edge_all_excluded_crown",
                                             spec.domain_m / 2, spec.domain_m / 2, 40, 20);
  impossible_crown.has_min_crown = true;
  impossible_crown.min_crown_dm = 999999;
  add_query(std::move(impossible_crown));

  QueryFileRow impossible_height = make_query("EDGE-NO-HEIGHT", "edge",
                                             "edge_all_excluded_height",
                                             spec.domain_m / 2, spec.domain_m / 2, 40, 20);
  impossible_height.has_min_height = true;
  impossible_height.min_height_dm = 999999;
  add_query(std::move(impossible_height));

  QueryFileRow impossible_combined = make_query("EDGE-NO-COMBINED", "edge",
                                                "edge_all_excluded_combined",
                                                spec.domain_m / 2, spec.domain_m / 2, 40, 20);
  impossible_combined.category = "tree";
  impossible_combined.has_min_crown = true;
  impossible_combined.min_crown_dm = 999999;
  add_query(std::move(impossible_combined));

  RepeatSequence correctness_repeats =
      build_repeat_sequence(query_rng, 1000, 400, "R60", "repeat60", "repeat60");
  dataset.correctness_repeats = correctness_repeats.distribution;
  queries.insert(queries.end(), correctness_repeats.rows.begin(),
                correctness_repeats.rows.end());

  std::vector<uint32_t> stability_anchors = special_anchors;
  std::shuffle(stability_anchors.begin(), stability_anchors.end(),
               std::mt19937(static_cast<uint32_t>(query_rng.next_u64())));
  const size_t stability_anchor_count = std::min<size_t>(24, stability_anchors.size());
  const std::array<int, 4> stability_radii = {1, 2, 4, 8};
  const std::array<uint32_t, 4> stability_limits = {1, 3, 10, 50};
  uint32_t stability_serial = 0;
  for (size_t a = 0; a < stability_anchor_count; ++a) {
    const PointFileRow& anchor = dataset.points[stability_anchors[a]];
    for (int radius : stability_radii) {
      for (uint32_t limit : stability_limits) {
        QueryFileRow query = make_query(
            "STAB-" + padded(++stability_serial, 5), "stability",
            "stability_r" + std::to_string(radius) + "_k" + std::to_string(limit),
            anchor.x_m, anchor.y_m, radius, limit);
        add_query(std::move(query));
      }
    }
  }

  RepeatSequence latency_sequence =
      build_repeat_sequence(latency_rng, latency_count, latency_unique_count,
                            "LAT", "latency", "latency_mixed");
  dataset.latency_queries = std::move(latency_sequence.rows);
  dataset.latency_repeats = latency_sequence.distribution;

  uint64_t provenance_normal = 0;
  uint64_t provenance_cluster = 0;
  uint64_t provenance_uniform = 0;
  uint64_t provenance_exact = 0;
  uint64_t provenance_near = 0;
  uint64_t provenance_anchor = 0;
  std::unordered_map<std::string, uint64_t> provenance_counts;
  for (const PointFileRow& point : dataset.points) {
    ++provenance_counts[point.provenance];
  }
  provenance_normal = provenance_counts["normal"];
  provenance_cluster = provenance_counts["cluster"];
  provenance_uniform = provenance_counts["uniform"];
  provenance_exact = provenance_counts["exact_duplicate"];
  provenance_near = provenance_counts["near_coincident"];
  provenance_anchor = provenance_counts["special_anchor"];

  std::ostringstream manifest;
  manifest << "{\n"
           << "  \"schema\": \"landscape-fixed-seed-v1\",\n"
           << "  \"generator\": \"landscape-generate\",\n"
           << "  \"seed\": " << spec.seed << ",\n"
           << "  \"scale\": {\n"
           << "    \"name\": \"" << json_escape(spec.name) << "\",\n"
           << "    \"point_count\": " << spec.point_count << ",\n"
           << "    \"domain_m\": " << spec.domain_m << "\n"
           << "  },\n"
           << "  \"counts\": {\n"
           << "    \"points\": " << dataset.points.size() << ",\n"
           << "    \"correctness_queries\": " << dataset.correctness_queries.size() << ",\n"
           << "    \"latency_queries\": " << dataset.latency_queries.size() << "\n"
           << "  },\n"
           << "  \"ordering\": {\n"
           << "    \"primary\": \"distance_squared_ascending\",\n"
           << "    \"secondary\": \"point_id_lexicographic_ascending\",\n"
           << "    \"tertiary\": \"input_record_index_ascending\"\n"
           << "  },\n"
           << "  \"categories\": [";
  for (size_t i = 0; i < categories.size(); ++i) {
    if (i) manifest << ", ";
    manifest << '"' << categories[i] << '"';
  }
  manifest << "],\n"
           << "  \"provenance_counts\": {\n"
           << "    \"normal\": " << provenance_normal << ",\n"
           << "    \"cluster\": " << provenance_cluster << ",\n"
           << "    \"uniform\": " << provenance_uniform << ",\n"
           << "    \"special_anchor\": " << provenance_anchor << ",\n"
           << "    \"exact_duplicate\": " << provenance_exact << ",\n"
           << "    \"near_coincident\": " << provenance_near << "\n"
           << "  },\n"
           << "  \"checksums_fnv1a\": {\n"
           << "    \"points\": \"" << checksum_points(dataset.points) << "\",\n"
           << "    \"correctness_queries\": \""
           << checksum_queries(dataset.correctness_queries) << "\",\n"
           << "    \"latency_queries\": \""
           << checksum_queries(dataset.latency_queries) << "\"\n"
           << "  },\n"
           << "  \"correctness_repeat_distribution\": "
           << format_repeat_distribution_json(dataset.correctness_repeats) << ",\n"
           << "  \"latency_repeat_distribution\": "
           << format_repeat_distribution_json(dataset.latency_repeats) << "\n"
           << "}\n";
  dataset.manifest_json = manifest.str();
  return dataset;
}

}  // namespace landscape
