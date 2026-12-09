#include <filesystem>
#include <vector>

#include <gtest/gtest.h>

#include "../src/evidence.h"
#include "../src/ingest.h"
#include "../src/kernel.h"

namespace {
namespace fs = std::filesystem;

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

}  // namespace

TEST(Verdict, AllCleanBandIsAcceptableWithRationale) {
  std::vector<rbd::Record> rows;
  for (int k = 0; k < 5; ++k) {
    rows.push_back(rec("b" + std::to_string(k), "CLEAN", "E10", 10, 3,
                       1.0 + 0.01 * k));
  }
  auto report = rbd::runDiagnostics(rbd::canonicalizeRecords(rows));
  const auto& band = report.bands.at("CLEAN");
  EXPECT_EQ(band.verdict, rbd::Verdict::ACCEPTABLE);
  EXPECT_EQ(band.oob_count, 0u);
  EXPECT_FALSE(band.rationale.empty());
  EXPECT_NE(band.rationale.find("ACCEPTABLE"), std::string::npos);
}

TEST(Verdict, SingleExperimentAndSingleBlockStillAdjudicated) {
  // Single experiment, single clean block.
  std::vector<rbd::Record> one = {rec("only", "SOLO", "E1", 10, 2, 1.0)};
  auto report = rbd::runDiagnostics(rbd::canonicalizeRecords(one));
  const auto& band = report.bands.at("SOLO");
  ASSERT_EQ(band.experiments.size(), 1u);
  EXPECT_EQ(band.verdict, rbd::Verdict::ACCEPTABLE);
  EXPECT_FALSE(band.rationale.empty());

  // Single experiment with a zero-valid block must be a definite RESAMPLE.
  std::vector<rbd::Record> bad = {rec("z", "SOLO2", "E1", 0, 0, 1.0)};
  auto bad_report = rbd::runDiagnostics(rbd::canonicalizeRecords(bad));
  const auto& bad_band = bad_report.bands.at("SOLO2");
  EXPECT_EQ(bad_band.verdict, rbd::Verdict::RESAMPLE);
  EXPECT_EQ(bad_band.oob_count, 1u);
  EXPECT_EQ(bad_band.experiments.front().reason,
            rbd::Reason::ZERO_VALID_BLOCK);
}

TEST(Evidence, RingKeepsAtMostFourNewestEntriesPerExperiment) {
  rbd::EvidenceStore store(4);
  std::vector<rbd::Record> rows = {rec("b0", "B1", "E1", 10, 2, 1.0),
                                   rec("b1", "B1", "E2", 10, 3, 1.0)};
  auto base = rbd::canonicalizeRecords(rows);
  for (std::uint64_t run = 1; run <= 9; ++run) {
    auto report = rbd::runDiagnostics(base);
    store.appendRun(run, report);
  }
  const auto& e1 = store.entriesFor("B1", "E1");
  ASSERT_EQ(e1.size(), 4u);
  EXPECT_EQ(e1.front().run_id, 6u);
  EXPECT_EQ(e1.back().run_id, 9u);
  EXPECT_EQ(store.totalEntries(), 8u);
}

TEST(Evidence, PersistedEvidenceIsReadableAndMatchesLatestRun) {
  fs::path path = fs::temp_directory_path() / "rbd_evidence.bin";
  fs::remove(path);
  std::vector<rbd::Record> rows = {
      rec("b0", "B1", "E1", 10, 2, 1.0),
      rec("b1", "B1", "E2", 0, 0, 1.0),
      rec("b2", "B1", "E3", 8, 8, 1.0)};
  auto input = rbd::canonicalizeRecords(rows);
  rbd::EvidenceStore store(4);
  rbd::DiagnosticReport latest;
  for (std::uint64_t run = 1; run <= 3; ++run) {
    latest = rbd::runDiagnostics(input);
    store.appendRun(run, latest);
  }
  store.writeTo(path.string());

  auto reloaded = rbd::EvidenceStore::readFrom(path.string(), 4);
  ASSERT_EQ(reloaded.totalEntries(), store.totalEntries());
  const auto& live = store.entriesFor("B1", "E2");
  const auto& back = reloaded.entriesFor("B1", "E2");
  ASSERT_EQ(live.size(), back.size());
  const auto& last_live = live.back();
  const auto& last_back = back.back();
  EXPECT_EQ(last_live.run_id, last_back.run_id);
  EXPECT_EQ(last_live.reason, last_back.reason);
  EXPECT_DOUBLE_EQ(last_live.ratio_estimate, last_back.ratio_estimate);
  EXPECT_DOUBLE_EQ(last_live.drift, last_back.drift);
  EXPECT_EQ(last_live.verdict, last_back.verdict);
  EXPECT_EQ(last_live.basis, last_back.basis);

  // The re-read basis must match the latest band rationale entry.
  const auto& band = latest.bands.at("B1");
  EXPECT_NE(last_back.basis.find(rbd::verdictName(band.verdict)),
            std::string::npos);
  fs::remove(path);
}

TEST(Evidence, RationaleCategoriesAppearInEvidenceBasis) {
  std::vector<rbd::Record> rows;
  for (int e = 0; e < 4; ++e) {
    for (int k = 0; k < 4; ++k) {
      rows.push_back(rec("c" + std::to_string(e) + std::to_string(k), "B1",
                         "E" + std::to_string(600 + e), 10, 3, 1.0));
    }
  }
  rows.push_back(rec("zero", "B1", "E601", 0, 0, 1.0));
  auto report = rbd::runDiagnostics(rbd::canonicalizeRecords(rows));
  rbd::EvidenceStore store;
  store.appendRun(1, report);
  const auto& entries = store.entriesFor("B1", "E601");
  ASSERT_EQ(entries.size(), 1u);
  EXPECT_EQ(entries.front().reason, "ZERO_VALID_BLOCK");
  EXPECT_NE(entries.front().basis.find("ZERO_VALID_BLOCK"),
            std::string::npos);
  EXPECT_NE(entries.front().basis.find("RESAMPLE"), std::string::npos);
}
