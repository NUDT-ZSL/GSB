#include <chrono>
#include <cstdint>
#include <filesystem>
#include <algorithm>
#include <random>
#include <vector>

#include <gtest/gtest.h>

#include "../src/evidence.h"
#include "../src/ingest.h"
#include "../src/kernel.h"

namespace {
namespace fs = std::filesystem;

// Full-scale synthetic observation set: ~12k blocks, 300 experiments, 5 band
// configs, with zero-valid/full-hit/wide-weight contamination and a drifting
// band, matching the stated operational envelope.
std::vector<rbd::Record> fullScaleDataset(std::uint64_t seed) {
  std::mt19937_64 rng(seed);
  std::uniform_real_distribution<double> uni(0.0, 1.0);
  std::vector<rbd::Record> rows;
  const int bands = 5;
  const int experiments_per_band = 60;
  for (int b = 0; b < bands; ++b) {
    std::string band = "BAND" + std::to_string(b);
    for (int e = 0; e < experiments_per_band; ++e) {
      std::string exp = "E" + std::to_string(7000 + b * 100 + e);
      double base_p = 0.15 + 0.05 * b;
      if (b == 4 && e >= experiments_per_band / 2) {
        base_p += 0.25 * (e - experiments_per_band / 2.0) /
                  (experiments_per_band / 2.0);
      }
      int block_count = 38 + static_cast<int>(uni(rng) * 6);
      for (int k = 0; k < block_count; ++k) {
        rbd::Record r;
        r.block_id = band + "_" + exp + "_" + std::to_string(k);
        r.band_config = band;
        r.experiment_id = exp;
        r.valid_channels = 16 + static_cast<int>(uni(rng) * 48);
        double p = std::clamp(base_p + 0.05 * (uni(rng) - 0.5), 0.01, 0.99);
        r.rare_channels = std::min(r.valid_channels,
                                   static_cast<int>(std::round(p *
                                                               r.valid_channels)));
        r.weight = 0.5 + uni(rng) * 2.0;
        rows.push_back(r);
      }
    }
  }

  // Deterministic contamination across distinct bands/experiments.
  auto add_zero = [&](const std::string& band, const std::string& exp) {
    rbd::Record r;
    r.block_id = band + "_" + exp + "_zero";
    r.band_config = band;
    r.experiment_id = exp;
    r.valid_channels = 0;
    r.rare_channels = 0;
    r.weight = 1.5;
    rows.push_back(r);
  };
  auto add_full = [&](const std::string& band, const std::string& exp) {
    rbd::Record r;
    r.block_id = band + "_" + exp + "_full";
    r.band_config = band;
    r.experiment_id = exp;
    r.valid_channels = 20;
    r.rare_channels = 20;
    r.weight = 1.2;
    rows.push_back(r);
  };
  add_zero("BAND0", "E7010");
  add_full("BAND1", "E7120");
  // Wide weight spread: 0.01 vs 10 -> ratio 1000.
  rbd::Record small;
  small.block_id = "BAND2_E7230_ws";
  small.band_config = "BAND2";
  small.experiment_id = "E7230";
  small.valid_channels = 20;
  small.rare_channels = 4;
  small.weight = 0.01;
  rows.push_back(small);
  rbd::Record large = small;
  large.block_id = "BAND2_E7230_wl";
  large.weight = 10.0;
  rows.push_back(large);
  return rows;
}

}  // namespace

TEST(ScalePerformance, EndToEndWithinTimeAndRetentionBounds) {
  auto rows = rbd::canonicalizeRecords(fullScaleDataset(42));
  EXPECT_GE(rows.size(), 10000u);

  rbd::DiagnosticsConfig cfg;
  auto start = std::chrono::steady_clock::now();
  auto report = rbd::runDiagnostics(rows, cfg);
  auto end = std::chrono::steady_clock::now();
  double seconds = std::chrono::duration<double>(end - start).count();
  EXPECT_LT(seconds, 90.0);

  // Retention: simulate multiple retained runs, capped at 4 entries per
  // experiment. Persisted evidence must stay far below 32 MiB.
  rbd::EvidenceStore store(cfg.max_entries_per_experiment);
  for (std::uint64_t run = 1; run <= 4; ++run) {
    store.appendRun(run, report);
  }
  fs::path path = fs::temp_directory_path() / "rbd_perf_evidence.txt";
  fs::remove(path);
  store.writeTo(path.string());
  std::uintmax_t bytes = fs::file_size(path);
  EXPECT_LT(bytes, 32ull * 1024ull * 1024ull);
  // Cap honored even after four runs.
  std::size_t experiments = 0;
  for (const auto& kv : report.bands) {
    experiments += kv.second.experiments.size();
  }
  EXPECT_EQ(store.totalEntries(),
            experiments * static_cast<std::size_t>(
                              cfg.max_entries_per_experiment));
  fs::remove(path);
}

TEST(ScalePerformance, ScaledReplicaVerdictsIdenticalAtFullScale) {
  auto rows = rbd::canonicalizeRecords(fullScaleDataset(42));
  auto base = rbd::runDiagnostics(rows);
  auto scaled = rbd::runDiagnostics(rbd::scaleWeights(rows, 137.0));
  ASSERT_EQ(base.bands.size(), scaled.bands.size());
  for (const auto& kv : base.bands) {
    const auto& other = scaled.bands.at(kv.first);
    EXPECT_EQ(kv.second.verdict, other.verdict);
    EXPECT_EQ(kv.second.oob_count, other.oob_count);
    EXPECT_EQ(kv.second.first_divergence, other.first_divergence);
    for (std::size_t i = 0; i < kv.second.experiments.size(); ++i) {
      EXPECT_EQ(kv.second.experiments[i].out_of_bounds,
                other.experiments[i].out_of_bounds);
      EXPECT_NEAR(kv.second.experiments[i].ratio_estimate,
                  other.experiments[i].ratio_estimate, 1e-12);
    }
  }
}
