#include <algorithm>
#include <cmath>
#include <random>
#include <vector>

#include <gtest/gtest.h>

#include "../src/drift.h"
#include "../src/kernel.h"
#include "../src/types.h"

namespace {

// Build a long cumulative sequence. Experiments 0..clean_end share a stable
// rare ratio; later experiments carry a slowly growing positive drift so the
// cumulative process genuinely moves. Block counts vary, weights stay bounded.
std::vector<std::vector<rbd::DriftBlock>> driftingSequence(
    int experiment_count, std::uint64_t seed) {
  std::mt19937_64 rng(seed);
  std::uniform_real_distribution<double> uni(0.0, 1.0);
  std::vector<std::vector<rbd::DriftBlock>> seq(experiment_count);
  const int drift_start = experiment_count / 2;
  for (int t = 0; t < experiment_count; ++t) {
    double target = 0.25;
    if (t >= drift_start) {
      target += 0.60 * (t - drift_start) /
                static_cast<double>(experiment_count - drift_start);
    }
    int blocks = 8 + static_cast<int>(6.0 * uni(rng));
    for (int k = 0; k < blocks; ++k) {
      rbd::DriftBlock blk;
      blk.weight = 0.5 + uni(rng);
      // Bernoulli-like block ratio around target with bounded noise.
      double p = std::clamp(target + 0.08 * (uni(rng) - 0.5), 0.02, 0.98);
      blk.ratio = std::clamp(p, 0.0, 1.0);
      seq[t].push_back(blk);
    }
  }
  return seq;
}

double coverageRate(const std::vector<rbd::DriftPoint>& interval,
                    const rbd::DriftQuantiles& q) {
  int covered = 0;
  for (std::size_t t = 0; t < interval.size(); ++t) {
    bool lo_ok = interval[t].lo <= q.lo[t] + 1e-12;
    bool hi_ok = interval[t].hi >= q.hi[t] - 1e-12;
    if (lo_ok && hi_ok) {
      ++covered;
    }
  }
  return static_cast<double>(covered) /
         static_cast<double>(interval.size());
}

}  // namespace

TEST(DriftInterval, StandardIntervalCoversBootstrapAtLeast95Percent) {
  auto seq = driftingSequence(120, 11);
  auto interval = rbd::analyticDriftSequence(seq, 4.5, 1e-9);
  auto boot = rbd::bootstrapDriftSequence(seq, 2000, 99);
  EXPECT_GE(coverageRate(interval, boot), 0.95);
}

TEST(DriftInterval, RelaxedIntervalWidensAndDoesNotReduceCoverage) {
  auto seq = driftingSequence(120, 11);
  auto standard = rbd::analyticDriftSequence(seq, 4.5, 1e-9);
  auto relaxed = rbd::analyticDriftSequence(seq, 6.5, 1e-9);
  auto boot = rbd::bootstrapDriftSequence(seq, 2000, 99);

  double cov_std = coverageRate(standard, boot);
  double cov_relaxed = coverageRate(relaxed, boot);
  EXPECT_GE(cov_std, 0.95);
  EXPECT_GE(cov_relaxed, cov_std);
  for (std::size_t t = 0; t < relaxed.size(); ++t) {
    EXPECT_LE(relaxed[t].lo, standard[t].lo);
    EXPECT_GE(relaxed[t].hi, standard[t].hi);
  }
}

TEST(DriftInterval, RelaxingIntervalNeverChangesLogicalDriftFlags) {
  auto seq = driftingSequence(120, 11);
  rbd::DiagnosticsConfig cfg;
  cfg.interval_z = 2.5;
  auto standard_flags = [&]() {
    auto points = rbd::analyticDriftSequence(seq, cfg.interval_z,
                                             cfg.min_interval_halfwidth);
    std::vector<bool> flags(points.size());
    for (std::size_t t = 0; t < points.size(); ++t) {
      double se = points[t].half_width / cfg.interval_z;
      flags[t] = std::fabs(points[t].drift) > cfg.drift_excursion_limit &&
                 std::fabs(points[t].drift) > cfg.drift_significance_z * se;
    }
    return flags;
  }();
  cfg.interval_z = cfg.relaxed_z;
  auto relaxed_points = rbd::analyticDriftSequence(seq, cfg.interval_z,
                                                   cfg.min_interval_halfwidth);
  for (std::size_t t = 0; t < relaxed_points.size(); ++t) {
    double se = relaxed_points[t].half_width / cfg.interval_z;
    bool relaxed_flag =
        std::fabs(relaxed_points[t].drift) > cfg.drift_excursion_limit &&
        std::fabs(relaxed_points[t].drift) >
            cfg.drift_significance_z * se;
    EXPECT_EQ(relaxed_flag, standard_flags[t]);
  }
}

TEST(DriftInterval, MissedOutOfBoundsExperimentsAtMostOne) {
  // Feed the drifting sequence through the full pipeline as one band. The
  // fixed logical drift flag marks the genuinely shifted experiments; the
  // sticky rule guarantees that once detected, none later revert.
  std::vector<rbd::Record> rows;
  auto seq = driftingSequence(80, 23);
  for (std::size_t t = 0; t < seq.size(); ++t) {
    for (std::size_t k = 0; k < seq[t].size(); ++k) {
      rbd::Record r;
      r.block_id = "b" + std::to_string(t) + "_" + std::to_string(k);
      r.band_config = "DRIFT";
      r.experiment_id = "E" + std::to_string(500 + t);
      r.valid_channels = 100;
      r.rare_channels = static_cast<int>(
          std::round(seq[t][k].ratio * 100.0));
      r.weight = seq[t][k].weight;
      rows.push_back(r);
    }
  }
  rbd::DiagnosticsConfig cfg;
  auto report = rbd::runDiagnostics(rows, cfg);
  const auto& band = report.bands.at("DRIFT");

  // Ground-truth shifted experiments: last half of the sequence.
  int shifted = static_cast<int>(seq.size()) / 2;
  std::size_t missed = 0;
  for (std::size_t t = 0; t < band.experiments.size(); ++t) {
    bool truly_shifted = static_cast<int>(t) >= shifted;
    if (truly_shifted && !band.experiments[t].out_of_bounds) {
      ++missed;
    }
  }
  EXPECT_LE(missed, 1u);
  // Once the first shifted experiment is caught, every later one stays OOB.
  bool seen = false;
  for (const auto& e : band.experiments) {
    if (e.out_of_bounds) {
      seen = true;
    }
    if (seen) {
      EXPECT_TRUE(e.out_of_bounds);
    }
  }
}
