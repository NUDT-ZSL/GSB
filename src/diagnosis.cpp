#include "phyto/diagnosis.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <limits>
#include <map>
#include <set>
#include <sstream>
#include <unordered_map>
#include <unordered_set>

namespace phyto {
namespace {

struct StationCategoryKey {
  std::uint32_t station = 0;
  std::uint32_t category = 0;
};

struct StationCategoryHash {
  std::size_t operator()(const StationCategoryKey& key) const noexcept {
    u64 x = static_cast<u64>(key.station) * 0x9e3779b185ebca87ULL;
    x ^= static_cast<u64>(key.category) * 0xc2b2ae3d27d4eb4fULL;
    x ^= x >> 30;
    x *= 0xbf58476d1ce4e5b9ULL;
    return static_cast<std::size_t>(x ^ (x >> 27));
  }
};

struct StationCategoryEqual {
  bool operator()(const StationCategoryKey& a, const StationCategoryKey& b) const noexcept {
    return a.station == b.station && a.category == b.category;
  }
};

struct StationVoyageKey {
  std::uint32_t station = 0;
  std::uint32_t voyage = 0;
};

struct StationVoyageHash {
  std::size_t operator()(const StationVoyageKey& key) const noexcept {
    u64 x = static_cast<u64>(key.station) * 0x9e3779b185ebca87ULL;
    x ^= static_cast<u64>(key.voyage) * 0xc2b2ae3d27d4eb4fULL;
    x ^= x >> 30;
    x *= 0xbf58476d1ce4e5b9ULL;
    return static_cast<std::size_t>(x ^ (x >> 27));
  }
};

struct StationVoyageEqual {
  bool operator()(const StationVoyageKey& a, const StationVoyageKey& b) const noexcept {
    return a.station == b.station && a.voyage == b.voyage;
  }
};

struct Aggregate {
  i64 included_records = 0;
  i64 count = 0;
  i128 weighted = 0;
  i128 weighted_sq = 0;
  i64 duplicate_records = 0;
  i64 duplicate_without_primary = 0;
  i64 missing_records = 0;
  i64 imputed_records = 0;
  i64 boundary_records = 0;
  i64 extreme_records = 0;
  i64 min_length_fp = std::numeric_limits<i64>::max();
  i64 max_length_fp = 0;
  bool has_length = false;
};

struct VoyageAggregate {
  i64 included_records = 0;
  i64 count = 0;
  i128 weighted = 0;
  i64 duplicate_records = 0;
  i64 missing_records = 0;
  i64 imputed_records = 0;
  i64 boundary_records = 0;
  i64 extreme_records = 0;
  std::set<std::uint32_t> categories;
};

struct CellReference {
  std::uint32_t voyage = 0;
  const CellStats* stats = nullptr;
};

struct StationBuild {
  Aggregate total;
  std::vector<std::uint32_t> categories;
  std::unordered_map<std::uint32_t, Aggregate> by_category;
  std::unordered_map<std::uint32_t, std::vector<CellReference>> cells_by_category;
};

struct VoyageBuild {
  VoyageAggregate aggregate;
};

struct EstimateBuild {
  std::uint32_t station = 0;
  std::uint32_t category = 0;
  Aggregate aggregate;
  std::vector<CellReference> cells;
  double proportion = 0.0;
  Interval interval;
};

void merge_aggregate(Aggregate& dst, const CellStats& src) {
  dst.included_records += src.included_records;
  dst.count += src.count;
  dst.weighted += src.weighted;
  dst.weighted_sq += src.weighted_sq;
  dst.duplicate_records += src.duplicate_records;
  dst.duplicate_without_primary += src.duplicate_without_primary;
  dst.missing_records += src.missing_records;
  dst.imputed_records += src.imputed_records;
  dst.boundary_records += src.boundary_records;
  dst.extreme_records += src.extreme_records;
  if (src.has_length) {
    dst.min_length_fp = std::min(dst.min_length_fp, src.min_length_fp);
    dst.max_length_fp = std::max(dst.max_length_fp, src.max_length_fp);
    dst.has_length = true;
  }
}

double aggregate_mean_length(const Aggregate& aggregate) {
  if (aggregate.count <= 0 || aggregate.weighted <= 0) return 0.0;
  return i128_to_double(aggregate.weighted) /
         (static_cast<double>(aggregate.count) * static_cast<double>(kLengthScale));
}

std::string fixed12(double value) {
  char buffer[64];
  std::snprintf(buffer, sizeof(buffer), "%.12f", value);
  return buffer;
}

u64 mix_hash(u64 value) {
  value += 0x9e3779b97f4a7c15ULL;
  value = (value ^ (value >> 30)) * 0xbf58476d1ce4e5b9ULL;
  value = (value ^ (value >> 27)) * 0x94d049bb133111ebULL;
  return value ^ (value >> 31);
}

u64 add_text(u64 hash, const std::string& text) {
  for (unsigned char c : text) {
    hash ^= static_cast<u64>(c);
    hash *= 1099511628211ULL;
  }
  hash ^= 0xffU;
  return hash * 1099511628211ULL;
}

u64 add_number(u64 hash, i64 value) {
  return add_text(hash, std::to_string(value));
}

u64 add_double(u64 hash, double value) {
  return add_text(hash, fixed12(value));
}

bool contains_version_conflict(const ParsedState& parsed) {
  return parsed.mixed_length_versions.size() > 1;
}

double cluster_factor_for(
    std::uint32_t station_id, const std::vector<CellReference>& cells,
    const Aggregate& station_total, double p,
    const std::unordered_map<StationVoyageKey, VoyageBuild, StationVoyageHash,
                             StationVoyageEqual>& voyage_builds) {
  if (!(p > 0.0 && p < 1.0) || station_total.weighted <= 0) return 1.0;
  const double total_weight = i128_to_double(station_total.weighted);
  double between = 0.0;
  i64 voyages = 0;
  for (const auto& ref : cells) {
    if (!ref.stats || ref.stats->weighted <= 0) continue;
    const auto voyage_it = voyage_builds.find(StationVoyageKey{station_id, ref.voyage});
    if (voyage_it == voyage_builds.end() || voyage_it->second.aggregate.weighted <= 0) continue;
    const double voyage_weight =
        i128_to_double(voyage_it->second.aggregate.weighted);
    const double voyage_p =
        i128_to_double(ref.stats->weighted) / voyage_weight;
    if (!std::isfinite(voyage_p)) continue;
    const double weight_share = voyage_weight / total_weight;
    const double delta = voyage_p - p;
    between += weight_share * weight_share * delta * delta;
    ++voyages;
  }
  if (voyages <= 1 || between <= 0.0) return 1.0;
  const double count = std::max(1.0, static_cast<double>(station_total.count));
  const double binomial = p * (1.0 - p) / count;
  if (binomial <= 0.0) return 1.0;
  return std::max(1.0, between / binomial);
}

std::string station_category_id(const std::string& station, const std::string& category) {
  return station + "\t" + category;
}

}  // namespace

double i128_to_double(i128 value) {
  return static_cast<double>(value);
}

std::string i128_to_decimal(i128 value, int scale) {
  if (value == 0) {
    if (scale > 0) return "0." + std::string(static_cast<std::size_t>(scale), '0');
    return "0";
  }
  const bool negative = value < 0;
  __uint128_t magnitude = negative
                              ? static_cast<__uint128_t>(-(value + 1)) + 1U
                              : static_cast<__uint128_t>(value);
  std::string digits;
  do {
    const unsigned digit = static_cast<unsigned>(magnitude % 10U);
    digits.push_back(static_cast<char>('0' + digit));
    magnitude /= 10U;
  } while (magnitude != 0);
  std::reverse(digits.begin(), digits.end());
  if (scale > 0) {
    if (digits.size() <= static_cast<std::size_t>(scale)) {
      digits.insert(digits.begin(), static_cast<std::size_t>(scale) + 1 - digits.size(), '0');
    }
    digits.insert(digits.end() - scale, '.');
  }
  if (negative) digits.insert(digits.begin(), '-');
  return digits;
}

Interval weighted_wilson_interval(double proportion, i64 count, i128 weighted,
                                  i128 weighted_sq, double cluster_factor) {
  Interval interval;
  if (count <= 0 || weighted <= 0) {
    interval.low = 0.0;
    interval.high = 1.0;
    interval.width = 1.0;
    interval.effective_n = 0.0;
    interval.design_effect = 1.0;
    return interval;
  }

  const double p = std::min(1.0, std::max(0.0, proportion));
  const double count_d = static_cast<double>(count);
  const double weight = i128_to_double(weighted);
  const double weight_sq = i128_to_double(weighted_sq);
  double design = count_d * weight_sq / (weight * weight);
  if (!std::isfinite(design) || design < 1.0) design = 1.0;
  if (cluster_factor > 1.0 && std::isfinite(cluster_factor)) design *= cluster_factor;
  design = std::min(kMaxDesignEffect, std::max(1.0, design));
  const double n = std::max(1.0, count_d / design);
  const double z = kIntervalZ;
  const double z2 = z * z;
  const double denominator = 1.0 + z2 / n;
  const double center = (p + z2 / (2.0 * n)) / denominator;
  constexpr double kWorstCaseBernoulliVariance = 0.25;
  const double variance =
      kWorstCaseBernoulliVariance / n + z2 / (4.0 * n * n);
  const double half = z * std::sqrt(std::max(0.0, variance)) / denominator;

  interval.low = std::max(0.0, center - half);
  interval.high = std::min(1.0, center + half);
  if (interval.high < interval.low) std::swap(interval.high, interval.low);
  interval.high = std::max(interval.high, interval.low);
  interval.width = interval.high - interval.low;
  interval.effective_n = n;
  interval.design_effect = design;
  return interval;
}

std::string category_decision(const CategoryEstimate& estimate) {
  return estimate.decision;
}

DiagnosisResult diagnose(ParsedState&& parsed, const PriorReport& prior) {
  DiagnosisResult result;
  result.category_spec = parsed.category_spec;
  result.length_spec = parsed.length_spec;
  result.metadata = parsed.metadata;
  result.prior = prior;
  result.mixed_length_versions = parsed.mixed_length_versions;
  result.digest_sum = parsed.digest_sum;
  result.digest_xor = parsed.digest_xor;
  result.duplicate_digest_sum = parsed.duplicate_digest_sum;
  result.duplicate_digest_xor = parsed.duplicate_digest_xor;

  const bool methodology_changed =
      !prior.methodology_version.empty() &&
      !parsed.length_spec.version.empty() &&
      prior.methodology_version != parsed.length_spec.version;
  result.methodology_changed = methodology_changed;
  result.stale_prior_marked = methodology_changed;
  const bool version_conflict = contains_version_conflict(parsed);

  if (result.category_spec.categories.empty()) {
    result.category_spec.categories = parsed.categories;
  }
  std::unordered_set<std::string> category_seen(result.category_spec.categories.begin(),
                                                result.category_spec.categories.end());
  for (const auto& category : parsed.categories) {
    if (category_seen.insert(category).second) {
      result.category_spec.categories.push_back(category);
    }
  }
  std::sort(result.category_spec.categories.begin(), result.category_spec.categories.end(),
            [](const std::string& a, const std::string& b) {
    return canonical_order_key(a) < canonical_order_key(b);
  });

  std::vector<std::uint32_t> station_order(parsed.stations.size());
  for (std::size_t i = 0; i < station_order.size(); ++i) {
    station_order[i] = static_cast<std::uint32_t>(i);
  }
  std::sort(station_order.begin(), station_order.end(), [&](std::uint32_t a, std::uint32_t b) {
    return canonical_order_key(parsed.stations[a]) < canonical_order_key(parsed.stations[b]);
  });

  std::vector<std::uint32_t> category_order(parsed.categories.size());
  for (std::size_t i = 0; i < category_order.size(); ++i) {
    category_order[i] = static_cast<std::uint32_t>(i);
  }
  std::sort(category_order.begin(), category_order.end(), [&](std::uint32_t a, std::uint32_t b) {
    return canonical_order_key(parsed.categories[a]) < canonical_order_key(parsed.categories[b]);
  });

  std::vector<std::uint32_t> voyage_order(parsed.voyages.size());
  for (std::size_t i = 0; i < voyage_order.size(); ++i) {
    voyage_order[i] = static_cast<std::uint32_t>(i);
  }
  std::sort(voyage_order.begin(), voyage_order.end(), [&](std::uint32_t a, std::uint32_t b) {
    return canonical_order_key(parsed.voyages[a]) < canonical_order_key(parsed.voyages[b]);
  });

  std::unordered_map<std::uint32_t, StationBuild> station_builds;
  std::unordered_map<StationVoyageKey, VoyageBuild, StationVoyageHash, StationVoyageEqual>
      voyage_builds;
  for (std::size_t i = 0; i < parsed.cells.size(); ++i) {
    const CellKey key = parsed.keys[i];
    const CellStats& cell = parsed.cells[i];
    StationBuild& station = station_builds[key.station];
    merge_aggregate(station.total, cell);
    Aggregate& category = station.by_category[key.category];
    merge_aggregate(category, cell);
    station.cells_by_category[key.category].push_back(CellReference{key.voyage, &cell});

    StationVoyageKey voyage_key{key.station, key.voyage};
    VoyageAggregate& voyage = voyage_builds[voyage_key].aggregate;
    voyage.included_records += cell.included_records;
    voyage.count += cell.count;
    voyage.weighted += cell.weighted;
    voyage.duplicate_records += cell.duplicate_records;
    voyage.missing_records += cell.missing_records;
    voyage.imputed_records += cell.imputed_records;
    voyage.boundary_records += cell.boundary_records;
    voyage.extreme_records += cell.extreme_records;
    voyage.categories.insert(key.category);
  }

  for (auto& entry : station_builds) {
    entry.second.categories.assign(entry.second.by_category.size(), 0);
    std::size_t cursor = 0;
    for (const auto& category : entry.second.by_category) {
      entry.second.categories[cursor++] = category.first;
    }
    std::sort(entry.second.categories.begin(), entry.second.categories.end(),
              [&](std::uint32_t a, std::uint32_t b) {
      return canonical_order_key(parsed.categories[a]) <
             canonical_order_key(parsed.categories[b]);
    });
  }

  std::vector<EstimateBuild> estimate_builds;
  estimate_builds.reserve(parsed.cells.size());
  for (const auto& station_entry : station_builds) {
    const std::uint32_t station_id = station_entry.first;
    const StationBuild& station = station_entry.second;
    for (std::uint32_t category_id : station.categories) {
      EstimateBuild build;
      build.station = station_id;
      build.category = category_id;
      const Aggregate& aggregate = station.by_category.at(category_id);
      build.aggregate = aggregate;
      build.cells = station.cells_by_category.at(category_id);
      std::sort(build.cells.begin(), build.cells.end(),
                [&](const CellReference& a, const CellReference& b) {
        return canonical_order_key(parsed.voyages[a.voyage]) <
               canonical_order_key(parsed.voyages[b.voyage]);
      });
      estimate_builds.push_back(std::move(build));
    }
  }
  std::sort(estimate_builds.begin(), estimate_builds.end(),
            [&](const EstimateBuild& a, const EstimateBuild& b) {
    const std::string& sa = parsed.stations[a.station];
    const std::string& sb = parsed.stations[b.station];
    const std::string& ca = parsed.categories[a.category];
    const std::string& cb = parsed.categories[b.category];
    const std::string ka = canonical_order_key(sa) + "\x03" + canonical_order_key(ca);
    const std::string kb = canonical_order_key(sb) + "\x03" + canonical_order_key(cb);
    return ka < kb;
  });

  std::unordered_map<std::uint32_t, std::vector<std::size_t>> estimates_by_station;
  for (std::size_t i = 0; i < estimate_builds.size(); ++i) {
    estimates_by_station[estimate_builds[i].station].push_back(i);
  }

  std::map<std::pair<std::string, std::string>, std::vector<std::string>> resample_reasons;
  std::map<std::pair<std::string, std::string>, std::set<std::string>> resample_categories;
  std::set<std::tuple<std::string, std::string, std::string>> boundary_seen;

  result.stations.reserve(station_order.size());
  for (std::uint32_t station_id : station_order) {
    const auto station_it = station_builds.find(station_id);
    if (station_it == station_builds.end()) continue;
    const StationBuild& station = station_it->second;
    StationResult station_result;
    station_result.station = parsed.stations[station_id];
    station_result.included_records = station.total.included_records;
    station_result.count = station.total.count;
    station_result.denominator_weight = station.total.weighted;
    station_result.duplicate_records = station.total.duplicate_records;
    station_result.missing_records = station.total.missing_records;
    station_result.imputed_records = station.total.imputed_records;
    station_result.boundary_records = station.total.boundary_records;
    station_result.extreme_records = station.total.extreme_records;

    for (std::uint32_t voyage_id : voyage_order) {
      const auto voyage_it = voyage_builds.find(StationVoyageKey{station_id, voyage_id});
      if (voyage_it == voyage_builds.end()) continue;
      const VoyageAggregate& voyage = voyage_it->second.aggregate;
      VoyageStationEvidence evidence;
      evidence.station = station_result.station;
      evidence.voyage = parsed.voyages[voyage_id];
      evidence.included_records = voyage.included_records;
      evidence.duplicate_records = voyage.duplicate_records;
      evidence.missing_records = voyage.missing_records;
      evidence.imputed_records = voyage.imputed_records;
      evidence.boundary_records = voyage.boundary_records;
      evidence.extreme_records = voyage.extreme_records;
      evidence.count = voyage.count;
      evidence.weighted = voyage.weighted;
      evidence.mean_effective_length =
          voyage.count > 0
              ? i128_to_double(voyage.weighted) /
                    (static_cast<double>(voyage.count) * static_cast<double>(kLengthScale))
              : 0.0;
      for (std::uint32_t category_id : voyage.categories) {
        evidence.categories.push_back(parsed.categories[category_id]);
      }
      std::sort(evidence.categories.begin(), evidence.categories.end(),
                [](const std::string& a, const std::string& b) {
        return canonical_order_key(a) < canonical_order_key(b);
      });
      station_result.voyages.push_back(std::move(evidence));
    }
    std::sort(station_result.voyages.begin(), station_result.voyages.end(),
              [](const VoyageStationEvidence& a, const VoyageStationEvidence& b) {
      return canonical_order_key(a.voyage) < canonical_order_key(b.voyage);
    });

    const double station_mean_length = aggregate_mean_length(station.total);
    const auto list_it = estimates_by_station.find(station_id);
    if (list_it != estimates_by_station.end()) {
      for (std::size_t build_index : list_it->second) {
        EstimateBuild& build = estimate_builds[build_index];
        CategoryEstimate estimate;
        estimate.category = parsed.categories[build.category];
        estimate.count = build.aggregate.count;
        estimate.included_records = build.aggregate.included_records;
        estimate.duplicate_records = build.aggregate.duplicate_records;
        estimate.missing_records = build.aggregate.missing_records;
        estimate.imputed_records = build.aggregate.imputed_records;
        estimate.boundary_records = build.aggregate.boundary_records;
        estimate.extreme_records = build.aggregate.extreme_records;
        estimate.numerator_weight = build.aggregate.weighted;
        estimate.denominator_weight = station.total.weighted;
        if (station.total.weighted > 0) {
          estimate.proportion =
              i128_to_double(build.aggregate.weighted) /
              i128_to_double(station.total.weighted);
        }
        estimate.proportion = std::min(1.0, std::max(0.0, estimate.proportion));
        estimate.proportion_percent = estimate.proportion * 100.0;
        const double cluster = cluster_factor_for(
            station_id, build.cells, station.total, estimate.proportion, voyage_builds);
        estimate.interval = weighted_wilson_interval(
            estimate.proportion, station.total.count, station.total.weighted,
            station.total.weighted_sq, cluster);

        if (build.aggregate.duplicate_records > 0) {
          DriftCause cause;
          cause.cause = "duplicate_return_merged";
          cause.action = "suppressed_flagged_duplicate_without_changing_primary";
          cause.records = build.aggregate.duplicate_records;
          for (const auto& ref : build.cells) {
            if (ref.stats && ref.stats->duplicate_records > 0) {
              cause.voyages.push_back(parsed.voyages[ref.voyage]);
            }
          }
          std::sort(cause.voyages.begin(), cause.voyages.end(),
                    [](const std::string& a, const std::string& b) {
            return canonical_order_key(a) < canonical_order_key(b);
          });
          cause.voyages.erase(std::unique(cause.voyages.begin(), cause.voyages.end()),
                              cause.voyages.end());
          cause.evidence = "duplicate_flag=1 records are excluded from the primary numerator and denominator";
          estimate.drift_causes.push_back(std::move(cause));
        }

        if (build.aggregate.missing_records > 0 || build.aggregate.imputed_records > 0) {
          DriftCause cause;
          cause.cause = "missing_observation";
          cause.action = build.aggregate.imputed_records > 0
                             ? "retained_with_explicit_length_or_count_imputation"
                             : "retained_complete_fields_with_missing_marker";
          cause.records = build.aggregate.missing_records;
          for (const auto& ref : build.cells) {
            if (ref.stats && (ref.stats->missing_records > 0 || ref.stats->imputed_records > 0)) {
              cause.voyages.push_back(parsed.voyages[ref.voyage]);
            }
          }
          std::sort(cause.voyages.begin(), cause.voyages.end(),
                    [](const std::string& a, const std::string& b) {
            return canonical_order_key(a) < canonical_order_key(b);
          });
          cause.voyages.erase(std::unique(cause.voyages.begin(), cause.voyages.end()),
                              cause.voyages.end());
          cause.evidence = "station and category remain in the report; missing records are not silently skipped";
          estimate.drift_causes.push_back(std::move(cause));
        }

        bool bin_shift = false;
        std::vector<std::string> bin_shift_voyages;
        for (const auto& ref : build.cells) {
          if (!ref.stats || ref.stats->count <= 0 || ref.stats->weighted <= 0) continue;
          const double cell_mean =
              i128_to_double(ref.stats->weighted) /
              (static_cast<double>(ref.stats->count) * static_cast<double>(kLengthScale));
          const double share = station.total.weighted > 0
                                   ? i128_to_double(ref.stats->weighted) /
                                         i128_to_double(station.total.weighted)
                                   : 0.0;
          const bool extreme_ratio =
              station_mean_length > 0.0 &&
              (cell_mean > station_mean_length * 2.0 ||
               cell_mean < station_mean_length * 0.5);
          if (ref.stats->boundary_records > 0 || ref.stats->extreme_records > 0 ||
              (extreme_ratio && share >= 0.01)) {
            bin_shift = true;
            bin_shift_voyages.push_back(parsed.voyages[ref.voyage]);
          }
        }
        if (bin_shift) {
          DriftCause cause;
          cause.cause = "length_bin_shift";
          cause.action = "retained_in_summary_and_listed_for_boundary_review";
          cause.voyages = std::move(bin_shift_voyages);
          std::sort(cause.voyages.begin(), cause.voyages.end(),
                    [](const std::string& a, const std::string& b) {
            return canonical_order_key(a) < canonical_order_key(b);
          });
          cause.voyages.erase(std::unique(cause.voyages.begin(), cause.voyages.end()),
                              cause.voyages.end());
          cause.records = build.aggregate.boundary_records + build.aggregate.extreme_records;
          cause.evidence = "length boundary/extreme or >2x station-category mean length; interval design effect capped";
          estimate.drift_causes.push_back(std::move(cause));
        }

        if (methodology_changed || version_conflict) {
          DriftCause cause;
          cause.cause = "effective_length_methodology";
          cause.action = methodology_changed
                             ? "current_interval_uses_new_version;previous_result_marked_pending_recheck"
                             : "mixed_length_versions_preserved_for_recheck";
          cause.evidence = methodology_changed
                               ? "prior=" + prior.methodology_version +
                                     "; current=" + parsed.length_spec.version
                               : "ledger contains more than one length methodology version";
          estimate.drift_causes.push_back(std::move(cause));
        }

        std::vector<std::string> reasons;
        if (station.total.weighted <= 0 || station.total.count <= 0 ||
            build.aggregate.included_records <= 0) {
          reasons.push_back("no_effective_length_evidence");
        }
        if (version_conflict) reasons.push_back("mixed_effective_length_methodology");
        if (reasons.empty()) {
          estimate.decision = "accepted";
          estimate.trusted_for_report = true;
        } else {
          estimate.decision = "pending_recheck";
          estimate.trusted_for_report = false;
        }
        estimate.reasons = std::move(reasons);
        if (build.aggregate.boundary_records > 0 || build.aggregate.extreme_records > 0) {
          estimate.review_required = true;
          estimate.review_status = "pending_boundary_review";
        }
        if (!estimate.trusted_for_report) {
          result.pending_recheck_list.push_back(
              station_category_id(station_result.station, estimate.category));
        }

        for (const auto& ref : build.cells) {
          if (!ref.stats) continue;
          const std::string voyage_name = parsed.voyages[ref.voyage];
          const std::pair<std::string, std::string> key{station_result.station, voyage_name};
          if (ref.stats->missing_records > 0 || ref.stats->imputed_records > 0) {
            resample_reasons[key].push_back("missing_observation");
            resample_categories[key].insert(estimate.category);
          }
          if (ref.stats->duplicate_without_primary > 0) {
            resample_reasons[key].push_back("duplicate_return_without_primary");
            resample_categories[key].insert(estimate.category);
          }
          if (ref.stats->boundary_records > 0 || ref.stats->extreme_records > 0) {
            resample_reasons[key].push_back("length_bin_boundary");
            resample_categories[key].insert(estimate.category);
            if (boundary_seen
                    .emplace(station_result.station, estimate.category, voyage_name)
                    .second) {
              BoundaryReviewItem item;
              item.station = station_result.station;
              item.category = estimate.category;
              item.voyage = voyage_name;
              item.reason = ref.stats->extreme_records > 0 ? "extreme_length"
                                                           : "length_bin_boundary";
              item.decision = estimate.decision;
              result.boundary_review_list.push_back(std::move(item));
            }
          }
          const double cell_mean =
              ref.stats->count > 0 && ref.stats->weighted > 0
                  ? i128_to_double(ref.stats->weighted) /
                        (static_cast<double>(ref.stats->count) *
                         static_cast<double>(kLengthScale))
                  : 0.0;
          const double share = station.total.weighted > 0
                                   ? i128_to_double(ref.stats->weighted) /
                                         i128_to_double(station.total.weighted)
                                   : 0.0;
          if (station_mean_length > 0.0 && share >= 0.01 &&
              (cell_mean > station_mean_length * 2.0 ||
               cell_mean < station_mean_length * 0.5)) {
            resample_reasons[key].push_back("length_bin_shift");
            resample_categories[key].insert(estimate.category);
          }
        }

        if (estimate.decision == "pending_recheck" && station.total.weighted > 0 &&
            build.aggregate.included_records > 0 && !version_conflict) {
          ++result.validation.decision_attribution_conflicts;
        }
        if (estimate.count == 0) ++result.validation.zero_count_station_categories;
        if (estimate.count == 1) {
          ++result.validation.single_record_station_categories;
        }
        if (estimate.decision == "accepted") ++result.validation.accepted;
        else ++result.validation.pending_recheck;
        if (estimate.review_required) ++result.validation.review_required;
        station_result.categories.push_back(std::move(estimate));
      }
    }

    if (station.total.has_length &&
        station.total.min_length_fp == station.total.max_length_fp) {
      ++result.validation.equal_length_stations;
    }
    result.stations.push_back(std::move(station_result));
  }

  // Merge station-category weighted contributions for the combined estimate.
  std::unordered_map<std::uint32_t, Aggregate> overall_by_category;
  Aggregate overall_total;
  for (const auto& entry : station_builds) {
    const StationBuild& station = entry.second;
    overall_total.included_records += station.total.included_records;
    overall_total.count += station.total.count;
    overall_total.weighted += station.total.weighted;
    overall_total.weighted_sq += station.total.weighted_sq;
    overall_total.duplicate_records += station.total.duplicate_records;
    overall_total.missing_records += station.total.missing_records;
    overall_total.imputed_records += station.total.imputed_records;
    overall_total.boundary_records += station.total.boundary_records;
    overall_total.extreme_records += station.total.extreme_records;
    for (const auto& category : station.by_category) {
      Aggregate& dst = overall_by_category[category.first];
      dst.included_records += category.second.included_records;
      dst.count += category.second.count;
      dst.weighted += category.second.weighted;
      dst.weighted_sq += category.second.weighted_sq;
      dst.duplicate_records += category.second.duplicate_records;
      dst.missing_records += category.second.missing_records;
      dst.imputed_records += category.second.imputed_records;
      dst.boundary_records += category.second.boundary_records;
      dst.extreme_records += category.second.extreme_records;
    }
  }
  result.overall.included_records = overall_total.included_records;
  result.overall.count = overall_total.count;
  result.overall.denominator_weight = overall_total.weighted;
  std::vector<std::uint32_t> overall_category_ids;
  for (const auto& category : overall_by_category) overall_category_ids.push_back(category.first);
  std::sort(overall_category_ids.begin(), overall_category_ids.end(),
            [&](std::uint32_t a, std::uint32_t b) {
    return canonical_order_key(parsed.categories[a]) <
           canonical_order_key(parsed.categories[b]);
  });
  for (std::uint32_t category_id : overall_category_ids) {
    const Aggregate& aggregate = overall_by_category.at(category_id);
    CategoryEstimate estimate;
    estimate.category = parsed.categories[category_id];
    estimate.count = aggregate.count;
    estimate.included_records = aggregate.included_records;
    estimate.duplicate_records = aggregate.duplicate_records;
    estimate.missing_records = aggregate.missing_records;
    estimate.imputed_records = aggregate.imputed_records;
    estimate.boundary_records = aggregate.boundary_records;
    estimate.extreme_records = aggregate.extreme_records;
    estimate.numerator_weight = aggregate.weighted;
    estimate.denominator_weight = overall_total.weighted;
    if (overall_total.weighted > 0) {
      estimate.proportion =
          i128_to_double(aggregate.weighted) / i128_to_double(overall_total.weighted);
    }
    estimate.proportion = std::min(1.0, std::max(0.0, estimate.proportion));
    estimate.proportion_percent = estimate.proportion * 100.0;
    estimate.interval = weighted_wilson_interval(
        estimate.proportion, overall_total.count, overall_total.weighted,
        overall_total.weighted_sq, 1.0);
    if (overall_total.weighted <= 0 || aggregate.included_records <= 0) {
      estimate.decision = "pending_recheck";
      estimate.reasons.push_back("no_effective_length_evidence");
    } else {
      estimate.decision = "accepted";
      estimate.trusted_for_report = true;
    }
    if (aggregate.boundary_records > 0 || aggregate.extreme_records > 0) {
      estimate.review_required = true;
      estimate.review_status = "pending_boundary_review";
    }
    result.overall.categories.push_back(std::move(estimate));
  }

  for (const auto& entry : resample_reasons) {
    ResampleItem item;
    item.station = entry.first.first;
    item.voyage = entry.first.second;
    item.reasons = entry.second;
    std::sort(item.reasons.begin(), item.reasons.end());
    item.reasons.erase(std::unique(item.reasons.begin(), item.reasons.end()), item.reasons.end());
    const auto category_it = resample_categories.find(entry.first);
    if (category_it != resample_categories.end()) {
      item.categories.assign(category_it->second.begin(), category_it->second.end());
      std::sort(item.categories.begin(), item.categories.end(),
                [](const std::string& a, const std::string& b) {
        return canonical_order_key(a) < canonical_order_key(b);
      });
    }
    result.resample_list.push_back(std::move(item));
  }
  std::sort(result.resample_list.begin(), result.resample_list.end(),
            [](const ResampleItem& a, const ResampleItem& b) {
    const std::string ka = canonical_order_key(a.station) + "\x03" +
                           canonical_order_key(a.voyage);
    const std::string kb = canonical_order_key(b.station) + "\x03" +
                           canonical_order_key(b.voyage);
    return ka < kb;
  });

  std::sort(result.boundary_review_list.begin(), result.boundary_review_list.end(),
            [](const BoundaryReviewItem& a, const BoundaryReviewItem& b) {
    const std::string ka = canonical_order_key(a.station) + "\x03" +
                           canonical_order_key(a.category) + "\x03" +
                           canonical_order_key(a.voyage);
    const std::string kb = canonical_order_key(b.station) + "\x03" +
                           canonical_order_key(b.category) + "\x03" +
                           canonical_order_key(b.voyage);
    return ka < kb;
  });
  std::sort(result.pending_recheck_list.begin(), result.pending_recheck_list.end());

  result.validation.records_seen = parsed.rows_seen;
  result.validation.records_included = parsed.rows_included;
  result.validation.records_duplicate_suppressed = parsed.rows_duplicate;
  result.validation.records_missing_flagged = parsed.rows_missing;
  result.validation.records_imputed = parsed.rows_imputed;
  result.validation.records_invalid = parsed.rows_invalid;
  result.validation.resample_station_voyages = result.resample_list.size();
  result.validation.boundary_review_items = result.boundary_review_list.size();

  // The result digest excludes timing and is computed only after all keys have
  // been canonicalised. Consequently input order cannot change this field.
  u64 digest = 1469598103934665603ULL;
  digest = add_text(digest, result.length_spec.version);
  digest = add_text(digest, result.category_spec.version);
  digest = add_number(digest, static_cast<i64>(result.stations.size()));
  for (const auto& station : result.stations) {
    digest = add_text(digest, station.station);
    digest = add_number(digest, station.count);
    for (const auto& category : station.categories) {
      digest = add_text(digest, category.category);
      digest = add_text(digest, i128_to_decimal(category.numerator_weight));
      digest = add_text(digest, i128_to_decimal(category.denominator_weight));
      digest = add_double(digest, category.proportion);
      digest = add_double(digest, category.interval.low);
      digest = add_double(digest, category.interval.high);
      digest = add_text(digest, category.decision);
      digest = add_text(digest, category.review_status);
      for (const auto& cause : category.drift_causes) {
        digest = add_text(digest, cause.cause);
        for (const auto& voyage : cause.voyages) digest = add_text(digest, voyage);
      }
    }
  }
  for (const auto& category : result.overall.categories) {
    digest = add_text(digest, "overall");
    digest = add_text(digest, category.category);
    digest = add_text(digest, i128_to_decimal(category.numerator_weight));
    digest = add_text(digest, i128_to_decimal(category.denominator_weight));
    digest = add_double(digest, category.proportion);
    digest = add_double(digest, category.interval.low);
    digest = add_double(digest, category.interval.high);
    digest = add_text(digest, category.decision);
  }
  for (const auto& item : result.resample_list) {
    digest = add_text(digest, item.station);
    digest = add_text(digest, item.voyage);
    for (const auto& category : item.categories) digest = add_text(digest, category);
    for (const auto& reason : item.reasons) digest = add_text(digest, reason);
  }
  for (const auto& item : result.boundary_review_list) {
    digest = add_text(digest, item.station);
    digest = add_text(digest, item.category);
    digest = add_text(digest, item.voyage);
    digest = add_text(digest, item.reason);
  }
  for (const auto& item : result.pending_recheck_list) digest = add_text(digest, item);
  result.result_digest = [&]() {
    char buffer[32];
    std::snprintf(buffer, sizeof(buffer), "%016llx",
                  static_cast<unsigned long long>(mix_hash(digest)));
    return std::string(buffer);
  }();

  return result;
}

}  // namespace phyto
