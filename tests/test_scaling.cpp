#include <cmath>
#include <vector>

#include <gtest/gtest.h>

#include "../src/ingest.h"
#include "../src/kernel.h"
#include "reference.h"

namespace {

rbd::Record rec(const std::string& block, const std::string& band,
                const std::string& exp, int valid, int rare, double w) {
  rbd::Record r;
  r.block_id = block;
  r.band_config = band;
  r.experiment_id = exp;
  r.valid_channels = valid;
  r.rare_channels = rare;
  r.weight = w;
  return r;
}

std::vector<rbd::Record> dataset() {
  std::vector<rbd::Record> rows;
  const std::string bands[] = {"B1", "B2", "B3"};
  int seq = 0;
  for (const auto& band : bands) {
    for (int e = 0; e < 6; ++e) {
      for (int k = 0; k < 5; ++k) {
        int valid = 10 + (seq % 7);
        int rare = (seq % 4) + 1;
        if (rare > valid) {
          rare = valid / 2;
        }
        double w = 0.7 + 0.13 * (seq % 11);
        rows.push_back(rec("blk" + std::to_string(seq), band,
                           "E" + std::to_string(100 + e), valid, rare, w));
        ++seq;
      }
    }
  }
  // Inject contamination into one B1 experiment.
  rows.push_back(rec("blk_zero", "B1", "E103", 0, 0, 2.0));
  rows.push_back(rec("blk_full", "B1", "E103", 9, 9, 3.0));
  return rows;
}

}  // namespace

TEST(Scaling, RestoredRatiosWithinRelativeTolerance) {
  auto base = rbd::canonicalizeRecords(dataset());
  const double coefficients[] = {3.7, 1000.0, 0.013, 12500.0};
  for (double coef : coefficients) {
    auto scaled = rbd::scaleWeights(base, coef);
    auto report_base = rbd::runDiagnostics(base);
    auto report_scaled = rbd::runDiagnostics(scaled);

    for (const auto& kv : report_base.bands) {
      const auto& other_band = report_scaled.bands.at(kv.first);
      ASSERT_EQ(kv.second.experiments.size(), other_band.experiments.size());
      for (std::size_t i = 0; i < kv.second.experiments.size(); ++i) {
        const auto& a = kv.second.experiments[i];
        const auto& b = other_band.experiments[i];
        double denom = std::max(std::fabs(a.ratio_estimate), 1e-12);
        double rel = std::fabs(a.ratio_estimate - b.ratio_estimate) / denom;
        EXPECT_LE(rel, 5e-3) << "coef=" << coef << " exp="
                             << a.experiment_id;
        // Weights scale exactly, ratios are effectively identical.
        EXPECT_NEAR(a.ratio_estimate, b.ratio_estimate, 1e-12);
      }
    }
  }
}

TEST(Scaling, VerdictsAndOobSetsAreIdentical) {
  auto base = rbd::canonicalizeRecords(dataset());
  auto report_base = rbd::runDiagnostics(base);
  for (double coef : {2.5, 777.0, 0.0007}) {
    auto scaled = rbd::scaleWeights(base, coef);
    auto report_scaled = rbd::runDiagnostics(scaled);

    ASSERT_EQ(report_base.bands.size(), report_scaled.bands.size());
    for (const auto& kv : report_base.bands) {
      const auto& a = kv.second;
      const auto& b = report_scaled.bands.at(kv.first);
      EXPECT_EQ(a.verdict, b.verdict);
      EXPECT_EQ(a.oob_count, b.oob_count);
      EXPECT_EQ(a.first_divergence, b.first_divergence);
      ASSERT_EQ(a.experiments.size(), b.experiments.size());
      for (std::size_t i = 0; i < a.experiments.size(); ++i) {
        EXPECT_EQ(a.experiments[i].out_of_bounds,
                  b.experiments[i].out_of_bounds);
        EXPECT_EQ(static_cast<int>(a.experiments[i].reason),
                  static_cast<int>(b.experiments[i].reason));
      }
    }
    EXPECT_EQ(report_base.global_verdict, report_scaled.global_verdict);
  }
}

TEST(Scaling, WeightSpreadSurvivesUniformScaling) {
  auto base = rbd::canonicalizeRecords(dataset());
  auto wide = base;
  wide.push_back(rec("wide_small", "B2", "E105", 10, 2, 0.01));
  wide.push_back(rec("wide_large", "B2", "E105", 10, 3, 10.0));  // x1000
  auto report = rbd::runDiagnostics(wide);
  auto report_scaled = rbd::runDiagnostics(rbd::scaleWeights(wide, 91.0));
  const auto* a = report.findExperiment("B2", "E105");
  const auto* b = report_scaled.findExperiment("B2", "E105");
  ASSERT_NE(a, nullptr);
  ASSERT_NE(b, nullptr);
  EXPECT_GE(a->weight_spread, 1.0e3);
  EXPECT_NEAR(a->weight_spread, b->weight_spread, 1e-12);
  EXPECT_TRUE(a->out_of_bounds);
  EXPECT_TRUE(b->out_of_bounds);
}
