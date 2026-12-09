#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace acoustic {

struct GeneratorOptions {
  std::string out_dir = "generated";
  uint64_t seed = 20261210ULL;
  int rounds = 32;
  int site_count = 4;
  int band_count = 3;
  int stations_per_site = 12;
  int batches_per_cell = 1;
  double call_scale = 1.0;
  double report_row_fraction = 1.0;
  double routine_backfill_probability = 0.02;
  int delay_slice_count = 1;
  int delay_start_index = 6;
  std::vector<std::string> delay_slice_ids;
  long long delay_ms = 120000;
  int delay_impact_rounds = 10;
  double delay_min_recovery = 0.55;
  bool enable_drift = true;
  std::string drift_site_id;
  int drift_site_index = 0;
  int drift_change_round = 17;
  double drift_delta = 0.05;
  bool add_delay_backfill = true;
};

std::vector<std::string> defaultSiteTypes();
std::vector<std::string> defaultTimeBands();
std::string sliceId(const std::string& site, const std::string& band);

int generateScenario(const GeneratorOptions& options);
int generateEdgeScenario(const std::string& out_dir, uint64_t seed = 424242ULL);

}  // namespace acoustic
