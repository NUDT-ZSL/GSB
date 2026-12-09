#include "acoustic/generator.hpp"

#include "acoustic/csv.hpp"

#include <algorithm>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <map>
#include <random>
#include <set>
#include <sstream>
#include <tuple>

namespace acoustic {

namespace {

const std::vector<std::string> kDefaultSites = {
    "core_marsh", "riparian_forest", "agri_buffer", "rare_mudflat"};
const std::vector<std::string> kDefaultBands = {"dawn", "dusk", "night"};
const std::vector<double> kSiteRates = {0.080, 0.045, 0.020, 0.006};
const std::vector<double> kBandEffort = {0.82, 1.00, 1.12};
const std::vector<double> kBandRateFactor = {0.88, 1.12, 1.00};
const std::vector<double> kBandReportFactor = {1.00, 0.92, 0.72};

double uniform01(std::mt19937_64& rng) {
  return std::uniform_real_distribution<double>(0.0, 1.0)(rng);
}

long long binomialSample(std::mt19937_64& rng, long long n, double p) {
  if (n <= 0 || p <= 0.0) return 0;
  p = std::clamp(p, 0.0, 1.0);
  std::binomial_distribution<long long> distribution(n, p);
  return distribution(rng);
}

void writeCsvRow(std::ofstream& output, const std::vector<std::string>& fields) {
  for (size_t i = 0; i < fields.size(); ++i) {
    if (i) output << ',';
    output << csvEscape(fields[i]);
  }
  output << '\n';
}

std::string fixedDouble(double value, int digits = 6) {
  std::ostringstream out;
  out << std::fixed << std::setprecision(digits) << value;
  return out.str();
}

struct TruthAggregate {
  long long rare = 0;
  long long total = 0;
  bool drift_active = false;
  bool delay_active = false;
};

void writeSchemeCsv(const std::string& path) {
  std::ofstream output(path, std::ios::binary | std::ios::trunc);
  writeCsvRow(output, {"scheme_id", "stratification", "round_order",
                       "weight_mode", "description"});
  const std::vector<std::pair<std::string, std::string>> plans = {
      {"cross_design", "canonical site_type x time_band design weights"},
      {"time_group_calibrated", "crepuscular/nocturnal groups calibrated to design marginals"},
      {"station_cluster_calibrated", "station clusters calibrated to site-type marginals"}};
  const std::vector<std::pair<std::string, std::string>> orders = {
      {"ascending", "round 1..R"},
      {"descending", "round R..1"},
      {"wave_parity", "even rounds then odd rounds in canonical groups"}};
  int id = 1;
  for (const auto& [plan, plan_desc] : plans) {
    for (const auto& [order, order_desc] : orders) {
      std::ostringstream scheme_id;
      scheme_id << "SCH" << std::setw(2) << std::setfill('0') << id++;
      writeCsvRow(output, {scheme_id.str(), plan, order, "design_calibrated",
                          plan_desc + "; " + order_desc});
    }
  }
}

void writeCatalogAndWeights(const std::string& catalog_path,
                            const std::string& weights_path,
                            const std::vector<std::string>& sites,
                            const std::vector<std::string>& bands) {
  std::ofstream catalog(catalog_path, std::ios::binary | std::ios::trunc);
  std::ofstream weights(weights_path, std::ios::binary | std::ios::trunc);
  writeCsvRow(catalog, {"site_type", "time_band", "prior_rate"});
  writeCsvRow(weights, {"site_type", "time_band", "target_weight", "prior_rate"});
  for (size_t i = 0; i < sites.size(); ++i) {
    double site_base = i < kSiteRates.size() ? kSiteRates[i] : 0.03;
    for (size_t j = 0; j < bands.size(); ++j) {
      double factor = j < kBandRateFactor.size() ? kBandRateFactor[j] : 1.0;
      double effort = j < kBandEffort.size() ? kBandEffort[j] : 1.0;
      double weight = effort;
      double prior = std::clamp(site_base * factor, 1e-5, 0.5);
      writeCsvRow(catalog, {sites[i], bands[j], fixedDouble(prior, 8)});
      writeCsvRow(weights, {sites[i], bands[j], fixedDouble(weight, 8),
                            fixedDouble(prior, 8)});
    }
  }
}

}  // namespace

std::vector<std::string> defaultSiteTypes() { return kDefaultSites; }
std::vector<std::string> defaultTimeBands() { return kDefaultBands; }

std::string sliceId(const std::string& site, const std::string& band) {
  return site + "|" + band;
}

int generateScenario(const GeneratorOptions& options) {
  std::filesystem::create_directories(options.out_dir);
  const std::string reports_path = options.out_dir + "/reports.csv";
  const std::string full_path = options.out_dir + "/full_sequence.csv";
  const std::string schemes_path = options.out_dir + "/schemes.csv";
  const std::string catalog_path = options.out_dir + "/catalog.csv";
  const std::string weights_path = options.out_dir + "/weights.csv";
  const std::string site_truth_path = options.out_dir + "/truth_site_round.csv";
  const std::string slice_truth_path = options.out_dir + "/truth_slice_round.csv";
  const std::string injections_path = options.out_dir + "/injections.csv";
  const std::string manifest_path = options.out_dir + "/manifest.txt";

  std::vector<std::string> sites = kDefaultSites;
  while (sites.size() < static_cast<size_t>(options.site_count)) {
    std::ostringstream name;
    name << "synthetic_site_" << std::setw(2) << std::setfill('0') << sites.size() + 1;
    sites.push_back(name.str());
  }
  sites.resize(static_cast<size_t>(options.site_count));
  std::vector<std::string> bands = kDefaultBands;
  while (bands.size() < static_cast<size_t>(options.band_count)) {
    std::ostringstream name;
    name << "synthetic_band_" << std::setw(2) << std::setfill('0') << bands.size() + 1;
    bands.push_back(name.str());
  }
  bands.resize(static_cast<size_t>(options.band_count));

  std::vector<std::string> all_slice_ids;
  for (const auto& site : sites) {
    for (const auto& band : bands) all_slice_ids.push_back(sliceId(site, band));
  }
  std::set<std::string> delay_slice_set;
  if (!options.delay_slice_ids.empty()) {
    for (const auto& id : options.delay_slice_ids) delay_slice_set.insert(id);
  } else {
    for (int k = 0; k < options.delay_slice_count; ++k) {
      size_t index = static_cast<size_t>(
          (options.delay_start_index + k) % static_cast<int>(all_slice_ids.size()));
      delay_slice_set.insert(all_slice_ids[index]);
    }
  }
  std::string drift_site = options.drift_site_id;
  if (drift_site.empty()) {
    int index = std::clamp(options.drift_site_index, 0,
                           static_cast<int>(sites.size()) - 1);
    drift_site = sites[static_cast<size_t>(index)];
  }

  writeSchemeCsv(schemes_path);
  writeCatalogAndWeights(catalog_path, weights_path, sites, bands);

  std::ofstream reports(reports_path, std::ios::binary | std::ios::trunc);
  std::ofstream full(full_path, std::ios::binary | std::ios::trunc);
  if (!reports || !full) return 2;
  const std::vector<std::string> report_header = {
      "record_id", "station_id", "site_type", "time_band", "round", "delay_ms",
      "effective_duration_s", "rare_calls", "total_calls", "backfill", "batch_id"};
  writeCsvRow(reports, report_header);
  writeCsvRow(full, report_header);

  std::map<std::pair<int, std::string>, TruthAggregate> site_truth;
  std::map<std::tuple<int, std::string, std::string>, TruthAggregate> slice_truth;
  std::mt19937_64 rng(options.seed);
  uint64_t record_counter = 0;

  for (int round = 1; round <= options.rounds; ++round) {
    const bool drift_active = options.enable_drift && round >= options.drift_change_round;
    for (size_t site_index = 0; site_index < sites.size(); ++site_index) {
      const std::string& site = sites[site_index];
      const double site_base =
          site_index < kSiteRates.size() ? kSiteRates[site_index] : 0.03;
      for (size_t band_index = 0; band_index < bands.size(); ++band_index) {
        const std::string& band = bands[band_index];
        const std::string slice = sliceId(site, band);
        const double effort =
            band_index < kBandEffort.size() ? kBandEffort[band_index] : 1.0;
        const double factor =
            band_index < kBandRateFactor.size() ? kBandRateFactor[band_index] : 1.0;
        double true_rate = std::clamp(site_base * factor, 1e-5, 0.5);
        if (drift_active && site == drift_site) {
          true_rate = std::clamp(true_rate + options.drift_delta, 1e-5, 0.65);
        }
        const bool delay_active = delay_slice_set.count(slice) > 0 &&
                                  round <= options.delay_impact_rounds;
        double recovery = 1.0;
        if (delay_active && options.delay_impact_rounds > 1) {
          double progress = static_cast<double>(round - 1) /
                            static_cast<double>(options.delay_impact_rounds - 1);
          recovery = options.delay_min_recovery +
                     (1.0 - options.delay_min_recovery) * progress;
        }

        for (int station = 1; station <= options.stations_per_site; ++station) {
          const std::string station_id =
              "ST-" + std::to_string(site_index + 1) + "-" +
              std::to_string(station);
          for (int batch = 0; batch < options.batches_per_cell; ++batch) {
            const double duration = 900.0 * effort * (0.85 + 0.30 * uniform01(rng));
            const double expected_total =
                230.0 * options.call_scale * effort * (0.85 + 0.30 * uniform01(rng));
            const long long total = std::max(0LL, std::llround(expected_total));
            const long long rare_true = binomialSample(rng, total, true_rate);
            const long long ordinary_delay =
                delay_active ? options.delay_ms
                             : 120LL + static_cast<long long>(uniform01(rng) * 4200.0);
            const std::string record_id =
                "REC-" + std::to_string(++record_counter);
            std::vector<std::string> full_row = {
                record_id, station_id, site, band, std::to_string(round),
                std::to_string(ordinary_delay), fixedDouble(duration, 2),
                std::to_string(rare_true), std::to_string(total), "false",
                "B" + std::to_string(batch)};
            writeCsvRow(full, full_row);

            auto& site_agg = site_truth[{round, site}];
            site_agg.rare += rare_true;
            site_agg.total += total;
            site_agg.drift_active = drift_active && site == drift_site;
            auto& slice_agg = slice_truth[{round, site, band}];
            slice_agg.rare += rare_true;
            slice_agg.total += total;
            slice_agg.drift_active = drift_active && site == drift_site;
            slice_agg.delay_active = delay_active;

            const double band_report_factor =
                band_index < kBandReportFactor.size() ? kBandReportFactor[band_index] : 1.0;
            const double inclusion_probability =
                options.report_row_fraction * band_report_factor;
            const bool report_included =
                inclusion_probability >= 1.0 ||
                uniform01(rng) < inclusion_probability;
            if (!report_included) continue;

            long long reported_rare = rare_true;
            long long reported_delay = ordinary_delay;
            bool backfill = false;
            if (delay_active) {
              reported_rare = binomialSample(rng, rare_true, recovery);
              reported_delay = options.delay_ms;
            } else if (uniform01(rng) < options.routine_backfill_probability) {
              backfill = true;
            }
            std::vector<std::string> report_row = {
                record_id, station_id, site, band, std::to_string(round),
                std::to_string(reported_delay), fixedDouble(duration, 2),
                std::to_string(reported_rare), std::to_string(total),
                backfill ? "true" : "false", "B" + std::to_string(batch)};
            writeCsvRow(reports, report_row);
          }

          if (delay_active && options.add_delay_backfill) {
            const double backfill_duration = 900.0 * effort * 0.55;
            const long long backfill_total = std::max(
                1LL, std::llround(230.0 * options.call_scale * effort * 0.55));
            const long long backfill_rare =
                binomialSample(rng, backfill_total, true_rate);
            const std::string backfill_id = "BF-" + std::to_string(++record_counter);
            writeCsvRow(reports, {backfill_id, station_id, site, band,
                                  std::to_string(round),
                                  std::to_string(options.delay_ms),
                                  fixedDouble(backfill_duration, 2),
                                  std::to_string(backfill_rare),
                                  std::to_string(backfill_total), "true", "CAL"});
          }
        }
      }
    }
  }
  reports.close();
  full.close();

  std::ofstream site_truth_out(site_truth_path, std::ios::binary | std::ios::trunc);
  writeCsvRow(site_truth_out,
              {"round", "site_type", "true_ratio", "rare_calls", "total_calls",
               "drift_active"});
  for (const auto& [key, agg] : site_truth) {
    double ratio = agg.total > 0 ? static_cast<double>(agg.rare) / agg.total : 0.0;
    writeCsvRow(site_truth_out,
                {std::to_string(key.first), key.second, fixedDouble(ratio, 10),
                 std::to_string(agg.rare), std::to_string(agg.total),
                 agg.drift_active ? "true" : "false"});
  }
  site_truth_out.close();

  std::ofstream slice_truth_out(slice_truth_path, std::ios::binary | std::ios::trunc);
  writeCsvRow(slice_truth_out,
              {"round", "site_type", "time_band", "true_ratio", "rare_calls",
               "total_calls", "drift_active", "delay_bias_active"});
  for (const auto& [key, agg] : slice_truth) {
    double ratio = agg.total > 0 ? static_cast<double>(agg.rare) / agg.total : 0.0;
    writeCsvRow(slice_truth_out,
                {std::to_string(std::get<0>(key)), std::get<1>(key),
                 std::get<2>(key), fixedDouble(ratio, 10),
                 std::to_string(agg.rare), std::to_string(agg.total),
                 agg.drift_active ? "true" : "false",
                 agg.delay_active ? "true" : "false"});
  }
  slice_truth_out.close();

  std::ofstream injections(injections_path, std::ios::binary | std::ios::trunc);
  writeCsvRow(injections,
              {"kind", "target_type", "target_band", "change_round", "delay_ms",
               "min_recovery", "impact_rounds"});
  if (options.enable_drift) {
    writeCsvRow(injections,
                {"drift", drift_site, "ALL",
                 std::to_string(options.drift_change_round), "0", "0", "0"});
  }
  for (const auto& id : delay_slice_set) {
    auto pos = id.find('|');
    std::string site = id.substr(0, pos);
    std::string band = id.substr(pos + 1);
    writeCsvRow(injections,
                {"delay", site, band, "0", std::to_string(options.delay_ms),
                 fixedDouble(options.delay_min_recovery, 4),
                 std::to_string(options.delay_impact_rounds)});
  }
  injections.close();

  std::ofstream manifest(manifest_path, std::ios::binary | std::ios::trunc);
  manifest << "seed=" << options.seed << '\n';
  manifest << "rounds=" << options.rounds << '\n';
  manifest << "sites=" << sites.size() << '\n';
  manifest << "bands=" << bands.size() << '\n';
  manifest << "stations_per_site=" << options.stations_per_site << '\n';
  manifest << "batches_per_cell=" << options.batches_per_cell << '\n';
  manifest << "call_scale=" << options.call_scale << '\n';
  manifest << "report_row_fraction=" << options.report_row_fraction << '\n';
  manifest << "delay_slices=" << delay_slice_set.size() << '\n';
  manifest << "drift_enabled=" << (options.enable_drift ? "1" : "0") << '\n';
  manifest << "drift_site=" << drift_site << '\n';
  manifest << "drift_change_round=" << options.drift_change_round << '\n';
  manifest.close();
  return 0;
}

int generateEdgeScenario(const std::string& out_dir, uint64_t seed) {
  std::filesystem::create_directories(out_dir);
  const std::string reports_path = out_dir + "/reports.csv";
  const std::string full_path = out_dir + "/full_sequence.csv";
  const std::string schemes_path = out_dir + "/schemes.csv";
  const std::string catalog_path = out_dir + "/catalog.csv";
  const std::string weights_path = out_dir + "/weights.csv";
  const std::string site_truth_path = out_dir + "/truth_site_round.csv";
  const std::string slice_truth_path = out_dir + "/truth_slice_round.csv";
  const std::string injections_path = out_dir + "/injections.csv";
  writeSchemeCsv(schemes_path);

  std::ofstream reports(reports_path, std::ios::binary | std::ios::trunc);
  std::ofstream full(full_path, std::ios::binary | std::ios::trunc);
  std::ofstream catalog(catalog_path, std::ios::binary | std::ios::trunc);
  std::ofstream weights(weights_path, std::ios::binary | std::ios::trunc);
  std::ofstream site_truth(site_truth_path, std::ios::binary | std::ios::trunc);
  std::ofstream slice_truth(slice_truth_path, std::ios::binary | std::ios::trunc);
  std::ofstream injections(injections_path, std::ios::binary | std::ios::trunc);
  const std::vector<std::string> header = {
      "record_id", "station_id", "site_type", "time_band", "round", "delay_ms",
      "effective_duration_s", "rare_calls", "total_calls", "backfill", "batch_id"};
  writeCsvRow(reports, header);
  writeCsvRow(full, header);
  writeCsvRow(catalog, {"site_type", "time_band", "prior_rate"});
  writeCsvRow(weights, {"site_type", "time_band", "target_weight", "prior_rate"});
  writeCsvRow(site_truth,
              {"round", "site_type", "true_ratio", "rare_calls", "total_calls",
               "drift_active"});
  writeCsvRow(slice_truth,
              {"round", "site_type", "time_band", "true_ratio", "rare_calls",
               "total_calls", "drift_active", "delay_bias_active"});
  writeCsvRow(injections, {"kind", "target_type", "target_band", "change_round",
                          "delay_ms", "min_recovery", "impact_rounds"});
  (void)seed;

  struct EdgeSite {
    std::string id;
    double rate;
    bool observed;
    bool zero_rare;
    bool single_row;
  };
  const std::vector<EdgeSite> edge_sites = {
      {"edge_stable", 0.030, true, false, false},
      {"edge_weak", 0.004, true, false, false},
      {"edge_zero_season", 0.020, false, false, false},
      {"edge_zero_rare", 0.001, true, true, false},
      {"edge_single", 0.005, true, false, true}};
  const std::vector<std::string> bands = {"dawn", "dusk", "night"};
  const std::vector<double> band_weight = {0.30, 0.34, 0.36};
  int record = 0;

  auto addTruth = [&](int round, const std::string& site, const std::string& band,
                      double rate, long long y, long long n) {
    writeCsvRow(slice_truth, {std::to_string(round), site, band,
                             fixedDouble(rate, 10), std::to_string(y),
                             std::to_string(n), "false", "false"});
  };

  for (const auto& site : edge_sites) {
    std::vector<std::string> site_bands;
    if (site.single_row) site_bands = {"dawn"};
    else site_bands = bands;
    for (size_t j = 0; j < site_bands.size(); ++j) {
      const std::string& band = site_bands[j];
      double weight = site.single_row ? 1.0 : band_weight[j];
      writeCsvRow(catalog, {site.id, band, fixedDouble(site.rate, 8)});
      writeCsvRow(weights, {site.id, band, fixedDouble(weight, 8),
                            fixedDouble(site.rate, 8)});
    }
    for (int round = 1; round <= 3; ++round) {
      long long site_y = 0;
      long long site_n = 0;
      for (size_t j = 0; j < site_bands.size(); ++j) {
        const std::string& band = site_bands[j];
        const bool global_zero_round = round == 2;
        long long n_full = site.single_row ? 200 : 600;
        long long y_full = site.zero_rare ? 0 : std::llround(n_full * site.rate);
        if (site.single_row && round != 1) {
          n_full = 200;
          y_full = std::llround(n_full * site.rate);
        }
        writeCsvRow(full, {"EF-" + std::to_string(++record),
                           "ST-" + site.id + "-" + band, site.id, band,
                           std::to_string(round), "500", "600",
                           std::to_string(y_full), std::to_string(n_full),
                           "false", "FULL"});
        addTruth(round, site.id, band, site.rate, y_full, n_full);
        site_y += y_full;
        site_n += n_full;

        if (!site.observed) continue;
        if (site.single_row && !(round == 1 && band == "dawn")) continue;
        long long report_n = global_zero_round ? 0 : (site.single_row ? 200 : 180);
        long long report_y = 0;
        if (!global_zero_round) {
          if (site.single_row) report_y = 1;
          else if (!site.zero_rare) report_y = std::llround(report_n * site.rate);
        }
        writeCsvRow(reports,
                    {"ER-" + std::to_string(++record),
                     "ST-" + site.id + "-" + band, site.id, band,
                     std::to_string(round), "750",
                     global_zero_round ? "0" : "240",
                     std::to_string(report_y), std::to_string(report_n),
                     "false", "EDGE"});
      }
      writeCsvRow(site_truth,
                  {std::to_string(round), site.id, fixedDouble(site.rate, 10),
                   std::to_string(site_y), std::to_string(site_n), "false"});
    }
  }
  injections.close();
  return 0;
}

}  // namespace acoustic
