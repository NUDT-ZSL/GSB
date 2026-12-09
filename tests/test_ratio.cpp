#include <cmath>
#include <vector>

#include <gtest/gtest.h>

#include "../src/ingest.h"
#include "../src/kernel.h"
#include "../src/types.h"
#include "reference.h"

namespace {

rbd::Record rec(std::string block, std::string band, std::string exp,
                int valid, int rare, double weight) {
  rbd::Record r;
  r.block_id = std::move(block);
  r.band_config = std::move(band);
  r.experiment_id = std::move(exp);
  r.valid_channels = valid;
  r.rare_channels = rare;
  r.weight = weight;
  return r;
}

std::vector<rbd::Record> mixedDataset() {
  std::vector<rbd::Record> rows;
  // band B1, experiment E000: normal blocks + zero-valid + full-hit.
  rows.push_back(rec("b00", "B1", "E000", 10, 2, 1.0));
  rows.push_back(rec("b01", "B1", "E000", 10, 5, 2.0));
  rows.push_back(rec("b02", "B1", "E000", 0, 0, 1.5));   // zero valid
  rows.push_back(rec("b03", "B1", "E000", 8, 8, 0.5));    // full hit
  // band B1, experiment E001: clean blocks.
  rows.push_back(rec("b10", "B1", "E001", 12, 3, 1.0));
  rows.push_back(rec("b11", "B1", "E001", 12, 6, 3.0));
  // band B2 single-block experiment.
  rows.push_back(rec("b20", "B2", "E000", 4, 1, 2.5));
  // band B3 single experiment with only zero-valid blocks.
  rows.push_back(rec("b30", "B3", "E000", 0, 0, 4.0));
  rows.push_back(rec("b31", "B3", "E000", 0, 0, 1.0));
  return rows;
}

}  // namespace

TEST(RatioKernel, MatchesIndependentBlockByBlockReference) {
  auto rows = rbd::canonicalizeRecords(mixedDataset());
  auto report = rbd::runDiagnostics(rows);
  auto ref = rbd_ref::referenceGroup(rows);

  ASSERT_EQ(report.bands.size(), ref.size());
  for (const auto& band_kv : ref) {
    auto found_band = report.bands.find(band_kv.first);
    ASSERT_NE(found_band, report.bands.end());
    const auto& exps = found_band->second.experiments;
    ASSERT_EQ(exps.size(), band_kv.second.size());
    for (std::size_t i = 0; i < exps.size(); ++i) {
      EXPECT_EQ(exps[i].experiment_id, band_kv.second[i].experiment_id);
      EXPECT_NEAR(exps[i].ratio_estimate, band_kv.second[i].ratio,
                  rbd::kRatioTolerance);
      EXPECT_DOUBLE_EQ(exps[i].total_weight,
                       band_kv.second[i].total_weight);
      EXPECT_EQ(exps[i].zero_valid_blocks,
                band_kv.second[i].zero_valid_blocks);
      EXPECT_EQ(exps[i].full_hit_blocks,
                band_kv.second[i].full_hit_blocks);
    }
  }
}

TEST(RatioKernel, ZeroAndFullHitBlocksAreNeverDropped) {
  auto rows = rbd::canonicalizeRecords(mixedDataset());
  auto report = rbd::runDiagnostics(rows);
  const auto* exp = report.findExperiment("B1", "E000");
  ASSERT_NE(exp, nullptr);
  // All four blocks retained: weights 1 + 2 + 1.5 + 0.5 = 5.
  EXPECT_EQ(exp->block_count, 4u);
  EXPECT_DOUBLE_EQ(exp->total_weight, 5.0);
  EXPECT_EQ(exp->zero_valid_blocks, 1u);
  EXPECT_EQ(exp->full_hit_blocks, 1u);
  // Hand calculation: (1*0.2 + 2*0.5 + 1.5*0 + 0.5*1) / 5 = 1.7/5.
  EXPECT_NEAR(exp->ratio_estimate, 1.7 / 5.0, 1e-12);

  // Zero-only experiment keeps its weight in the denominator, ratio 0.
  const auto* zero_only = report.findExperiment("B3", "E000");
  ASSERT_NE(zero_only, nullptr);
  EXPECT_EQ(zero_only->block_count, 2u);
  EXPECT_DOUBLE_EQ(zero_only->total_weight, 5.0);
  EXPECT_DOUBLE_EQ(zero_only->ratio_estimate, 0.0);
  EXPECT_EQ(zero_only->zero_valid_blocks, 2u);
}

TEST(RatioKernel, TwoRunsAreFieldForFieldIdentical) {
  auto rows = rbd::canonicalizeRecords(mixedDataset());
  auto first = rbd::runDiagnostics(rows);
  auto second = rbd::runDiagnostics(rows);

  ASSERT_EQ(first.bands.size(), second.bands.size());
  for (const auto& kv : first.bands) {
    const auto& a = kv.second.experiments;
    const auto& b = second.bands.at(kv.first).experiments;
    ASSERT_EQ(a.size(), b.size());
    for (std::size_t i = 0; i < a.size(); ++i) {
      EXPECT_EQ(a[i].experiment_id, b[i].experiment_id);
      EXPECT_DOUBLE_EQ(a[i].ratio_estimate, b[i].ratio_estimate);
      EXPECT_DOUBLE_EQ(a[i].total_weight, b[i].total_weight);
      EXPECT_DOUBLE_EQ(a[i].drift, b[i].drift);
      EXPECT_DOUBLE_EQ(a[i].drift_lo, b[i].drift_lo);
      EXPECT_DOUBLE_EQ(a[i].drift_hi, b[i].drift_hi);
      EXPECT_EQ(a[i].out_of_bounds, b[i].out_of_bounds);
      EXPECT_EQ(static_cast<int>(a[i].reason),
                static_cast<int>(b[i].reason));
    }
    EXPECT_EQ(kv.second.verdict, second.bands.at(kv.first).verdict);
  }
}

TEST(RatioKernel, RejectsInvalidRecords) {
  rbd::Record bad = rec("bx", "B1", "E0", 5, 6, 1.0);  // rare > valid
  EXPECT_THROW(rbd::validateRecord(bad), std::invalid_argument);
  rbd::Record zero_weight = rec("by", "B1", "E0", 5, 1, 0.0);
  EXPECT_THROW(rbd::validateRecord(zero_weight), std::invalid_argument);
}
