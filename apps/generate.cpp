#include <cstdlib>
#include <iostream>
#include <string>
#include <vector>

#include "acoustic/generator.hpp"

namespace {

std::string value(int argc, char** argv, const std::string& name,
                 const std::string& fallback) {
  for (int i = 1; i + 1 < argc; ++i) {
    if (name == argv[i]) return argv[i + 1];
  }
  return fallback;
}

int integer(int argc, char** argv, const std::string& name, int fallback) {
  std::string text = value(argc, argv, name, "");
  if (text.empty()) return fallback;
  try { return std::stoi(text); } catch (...) { return fallback; }
}

uint64_t unsignedInteger(int argc, char** argv, const std::string& name, uint64_t fallback) {
  std::string text = value(argc, argv, name, "");
  if (text.empty()) return fallback;
  try { return std::stoull(text); } catch (...) { return fallback; }
}

double number(int argc, char** argv, const std::string& name, double fallback) {
  std::string text = value(argc, argv, name, "");
  if (text.empty()) return fallback;
  try { return std::stod(text); } catch (...) { return fallback; }
}

bool hasFlag(int argc, char** argv, const std::string& name) {
  for (int i = 1; i < argc; ++i) if (name == argv[i]) return true;
  return false;
}

std::vector<std::string> splitComma(const std::string& text) {
  std::vector<std::string> result;
  std::string current;
  for (char ch : text) {
    if (ch == ',') {
      if (!current.empty()) result.push_back(current);
      current.clear();
    } else {
      current.push_back(ch);
    }
  }
  if (!current.empty()) result.push_back(current);
  return result;
}

}  // namespace

int main(int argc, char** argv) {
  if (argc == 2 && (std::string(argv[1]) == "--help" || std::string(argv[1]) == "-h")) {
    std::cout << "Usage: acoustic_gen --out-dir DIR [--edge] [--seed N] "
                 "[--rounds R] [--stations N] [--drift-site ID] "
                 "[--change-round K] [--delay-slices a|b,c|d]\n";
    return 0;
  }
  try {
    std::string out_dir = value(argc, argv, "--out-dir", "generated");
    if (hasFlag(argc, argv, "--edge")) {
      uint64_t seed = unsignedInteger(argc, argv, "--seed", 424242ULL);
      int status = acoustic::generateEdgeScenario(out_dir, seed);
      if (status == 0) std::cout << "edge_fixture_ok out=" << out_dir << '\n';
      return status;
    }

    acoustic::GeneratorOptions options;
    options.out_dir = out_dir;
    options.seed = unsignedInteger(argc, argv, "--seed", options.seed);
    options.rounds = integer(argc, argv, "--rounds", options.rounds);
    options.site_count = integer(argc, argv, "--sites", options.site_count);
    options.band_count = integer(argc, argv, "--bands", options.band_count);
    options.stations_per_site = integer(argc, argv, "--stations", options.stations_per_site);
    options.batches_per_cell = integer(argc, argv, "--batches", options.batches_per_cell);
    options.call_scale = number(argc, argv, "--call-scale", options.call_scale);
    options.report_row_fraction = number(argc, argv, "--report-fraction",
                                         options.report_row_fraction);
    options.routine_backfill_probability = number(argc, argv, "--routine-backfill",
                                                   options.routine_backfill_probability);
    options.delay_slice_count = integer(argc, argv, "--delay-count", options.delay_slice_count);
    options.delay_start_index = integer(argc, argv, "--delay-start", options.delay_start_index);
    options.delay_ms = static_cast<long long>(
        number(argc, argv, "--delay-ms", static_cast<double>(options.delay_ms)));
    options.delay_impact_rounds = integer(argc, argv, "--delay-impact",
                                          options.delay_impact_rounds);
    options.delay_min_recovery = number(argc, argv, "--delay-min-recovery",
                                        options.delay_min_recovery);
    options.enable_drift = !hasFlag(argc, argv, "--no-drift");
    options.drift_site_id = value(argc, argv, "--drift-site", "");
    options.drift_site_index = integer(argc, argv, "--drift-index", options.drift_site_index);
    options.drift_change_round = integer(argc, argv, "--change-round",
                                         options.drift_change_round);
    options.drift_delta = number(argc, argv, "--drift-delta", options.drift_delta);
    options.add_delay_backfill = !hasFlag(argc, argv, "--no-delay-backfill");
    std::string slices = value(argc, argv, "--delay-slices", "");
    if (!slices.empty()) options.delay_slice_ids = splitComma(slices);

    int status = acoustic::generateScenario(options);
    if (status == 0) std::cout << "fixture_ok out=" << out_dir << '\n';
    return status;
  } catch (const std::exception& error) {
    std::cerr << "acoustic_gen failed: " << error.what() << '\n';
    return 1;
  }
}
