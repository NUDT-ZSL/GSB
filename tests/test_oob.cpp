#include <algorithm>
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

// Clean band with several stable experiments; contamination is injected by
// individual tests at controlled positions.
std::vector<rbd::Record> cleanBand(int experiment_count, int blocks_per_exp,
                                   const std::string& band = "B1") {
  std::vector<rbd::Record> rows;
  for (int e = 0; e < experiment_count; ++e) {
    for (int k = 0; k < blocks_per_exp; ++k) {
      rows.push_back(rec(
          band + "_b" + std::to_string(e) + "_" + std::to_string(k), band,
          "E" + std::to_string(200 + e), 10, 3, 1.0 + 0.01 * k));
    }
  }
  return rows;
}

}  // namespace

TEST(OobLocalization, ZeroValidBlockCategory) {
  auto rows = cleanBand(4, 5);
  rows.push_back(rec("zero1", "B1", "E202", 0, 0, 1.0));
  auto report = rbd::runDiagnostics(rows);
  const auto* hit = report.findExperiment("B1", "E202");
  ASSERT_NE(hit, nullptr);
  EXPECT_TRUE(hit->out_of_bounds);
  EXPECT_EQ(hit->reason, rbd::Reason::ZERO_VALID_BLOCK);
}

TEST(OobLocalization, FullHitBlockCategory) {
  auto rows = cleanBand(4, 5);
  rows.push_back(rec("full1", "B1", "E201", 10, 10, 1.0));
  auto report = rbd::runDiagnostics(rows);
  const auto* hit = report.findExperiment("B1", "E201");
  ASSERT_NE(hit, nullptr);
  EXPECT_TRUE(hit->out_of_bounds);
  EXPECT_EQ(hit->reason, rbd::Reason::FULL_HIT_BLOCK);
}

TEST(OobLocalization, ThreeOrderMagnitudeWeightCategory) {
  auto rows = cleanBand(4, 5);
  rows.push_back(rec("w_small", "B1", "E203", 10, 3, 0.01));
  rows.push_back(rec("w_large", "B1", "E203", 10, 3, 10.0));
  auto report = rbd::runDiagnostics(rows);
  const auto* hit = report.findExperiment("B1", "E203");
  ASSERT_NE(hit, nullptr);
  EXPECT_TRUE(hit->out_of_bounds);
  EXPECT_EQ(hit->reason, rbd::Reason::WIDE_WEIGHT_SPREAD);
}

TEST(OobLocalization, FirstDivergenceMatchesIndependentReference) {
  auto rows = cleanBand(8, 6);
  // Contamination starts at E204; earlier experiments stay clean.
  rows.push_back(rec("zero_mid", "B1", "E204", 0, 0, 1.0));
  rows.push_back(rec("full_late", "B1", "E206", 12, 12, 2.0));
  rows.push_back(rec("wide_late", "B1", "E207", 10, 3, 20.0));

  auto report = rbd::runDiagnostics(rows);
  auto ref = rbd_ref::referenceClassify(rows);

  const auto& band = report.bands.at("B1");
  EXPECT_EQ(band.first_divergence, ref.first_divergence);
  EXPECT_EQ(band.first_divergence, "E204");

  std::vector<std::string> kernel_oob;
  for (const auto& e : band.experiments) {
    if (e.out_of_bounds) {
      kernel_oob.push_back(e.experiment_id);
    }
  }
  EXPECT_EQ(kernel_oob, ref.oob_experiments);
  for (const auto& e : band.experiments) {
    if (e.out_of_bounds) {
      auto rit = ref.reasons.find(e.experiment_id);
      ASSERT_NE(rit, ref.reasons.end());
      EXPECT_EQ(e.reason, rit->second);
    }
  }
}

TEST(OobLocalization, NoRevertAfterFirstDivergence) {
  auto rows = cleanBand(6, 5);
  rows.push_back(rec("zero_once", "B1", "E202", 0, 0, 1.0));
  auto report = rbd::runDiagnostics(rows);
  const auto& band = report.bands.at("B1");
  bool seen = false;
  for (const auto& e : band.experiments) {
    if (e.experiment_id == "E202") {
      seen = true;
      EXPECT_TRUE(e.out_of_bounds);
      EXPECT_NE(e.reason, rbd::Reason::STICKY_DIVERGENCE);
      continue;
    }
    if (seen) {
      EXPECT_TRUE(e.out_of_bounds) << e.experiment_id;
      EXPECT_EQ(e.reason, rbd::Reason::STICKY_DIVERGENCE);
    } else {
      EXPECT_FALSE(e.out_of_bounds);
    }
  }
}

TEST(OobLocalization, ExactlyOnePrimaryReasonPerExperiment) {
  auto rows = cleanBand(5, 4);
  // One experiment has all three contamination types simultaneously.
  std::string target = "E203";
  rows.push_back(rec("z", "B1", target, 0, 0, 1.0));
  rows.push_back(rec("f", "B1", target, 8, 8, 1.0));
  rows.push_back(rec("ws", "B1", target, 8, 2, 0.001));
  rows.push_back(rec("wl", "B1", target, 8, 2, 10.0));
  auto report = rbd::runDiagnostics(rows);
  const auto* hit = report.findExperiment("B1", target);
  ASSERT_NE(hit, nullptr);
  EXPECT_TRUE(hit->out_of_bounds);
  // Single deterministic primary reason: zero-valid takes priority.
  EXPECT_EQ(hit->reason, rbd::Reason::ZERO_VALID_BLOCK);
}

TEST(OobLocalization, RatioDeviationCategory) {
  std::vector<rbd::Record> rows;
  for (int e = 0; e < 5; ++e) {
    for (int k = 0; k < 6; ++k) {
      rows.push_back(rec("c" + std::to_string(e) + std::to_string(k), "B1",
                         "E" + std::to_string(300 + e), 10, 2, 1.0));
    }
  }
  // Last experiment: ratio 0.9 with no structural anomaly, far from baseline.
  for (int k = 0; k < 6; ++k) {
    rows.push_back(rec("d" + std::to_string(k), "B1", "E305", 10, 9, 1.0));
  }
  auto report = rbd::runDiagnostics(rows);
  const auto* hit = report.findExperiment("B1", "E305");
  ASSERT_NE(hit, nullptr);
  EXPECT_TRUE(hit->out_of_bounds);
  EXPECT_EQ(hit->reason, rbd::Reason::RATIO_DEVIATION);
}
