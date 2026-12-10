#include "msmatch/core.hpp"
#include "msmatch/json.hpp"

#include <algorithm>
#include <cmath>
#include <fstream>
#include <iostream>
#include <string>

static int g_failures = 0;
static int g_checks = 0;

#define CHECK(condition)                                                                \
  do {                                                                                  \
    ++g_checks;                                                                         \
    if (!(condition)) {                                                                 \
      ++g_failures;                                                                     \
      std::cerr << "CHECK failed: " << #condition << " at " << __FILE__ << ':'         \
                << __LINE__ << '\n';                                                    \
    }                                                                                   \
  } while (0)

static bool nearlyEqual(double a, double b, double tolerance = 1e-9) {
  return std::fabs(a - b) <= tolerance;
}

static void testJson() {
  msmatch::json::Value root;
  std::string error;
  const std::string text =
      "{\"tiers\":[{\"id\":-1,\"name\":\"narrow\",\"halfwidth\":6},"
      "{\"id\":0,\"name\":\"base\",\"halfwidth\":9}],"
      "\"ok\":true,\"ratio\":0.5,\"empty\":null}";
  CHECK(msmatch::json::parseText(text, root, error));
  CHECK(root.at("ok").asBool() == true);
  CHECK(nearlyEqual(root.at("ratio").asNumber(), 0.5));
  CHECK(root.at("empty").type == msmatch::json::Type::Null);
  const auto* tiers = root.find("tiers");
  CHECK(tiers != nullptr && tiers->items.size() == 2);
  CHECK(tiers->items[0].at("name").asString() == "narrow");
  CHECK(tiers->items[1].at("halfwidth").asInt() == 9);
  msmatch::json::Value built = msmatch::json::makeObject();
  msmatch::json::setMember(built, "id", msmatch::json::makeNumber(7));
  msmatch::json::setMember(built, "name", msmatch::json::makeString("x\ny"));
  const std::string dumped = msmatch::json::dumpCompact(built);
  CHECK(dumped.find("\\n") != std::string::npos);
  msmatch::json::Value reparsed;
  CHECK(msmatch::json::parseText(dumped, reparsed, error));
  CHECK(reparsed.at("id").asInt() == 7);
  CHECK(reparsed.at("name").asString() == "x\ny");
}

static void testGradeAndKernel() {
  msmatch::GradeThresholds thresholds;
  CHECK(msmatch::gradeFor(0.95, 0.3, 0.99, 20, thresholds) == "A");
  CHECK(msmatch::gradeFor(0.80, 0.06, 0.80, 20, thresholds) == "B");
  CHECK(msmatch::gradeFor(0.50, 0.01, 0.60, 20, thresholds) == "C");
  CHECK(msmatch::gradeFor(0.1, 0.0, 0.1, 20, thresholds) == "D");
  CHECK(msmatch::gradeFor(0.99, 0.9, 1.0, 0, thresholds) == "D");

  auto table = msmatch::buildKernelTable(12, 1.5);
  CHECK(table.size() == 13);
  CHECK(nearlyEqual(table[0], 1.0));
  CHECK(table[1] < table[0]);
  CHECK(table[12] > 0.0 && table[12] < 0.01);
  CHECK(msmatch::classifyDirection(1e-12) == 0);
  CHECK(msmatch::classifyDirection(1e-3) == 1);
  CHECK(msmatch::classifyDirection(-1e-3) == -1);
  CHECK(msmatch::fnv1a64("abc") == msmatch::fnv1a64("abc"));
  CHECK(msmatch::fnv1a64("abc") != msmatch::fnv1a64("abd"));
}

static msmatch::Panel makeSyntheticPanel() {
  msmatch::Panel panel;
  auto add = [&](const std::string& id, const std::string& standard, int pos,
                 double intensity) {
    int index = static_cast<int>(panel.candidates.size());
    panel.candidates.push_back({id, standard, pos, intensity});
    panel.by_standard[standard].push_back(index);
  };
  add("C1", "STD_A", 100, 1.0);
  add("C2", "STD_A", 111, 0.9);
  add("C3", "STD_A", 122, 0.8);
  add("D1", "STD_B", 200, 1.0);
  add("D2", "STD_B", 211, 0.9);
  panel.standards = {"STD_A", "STD_B"};
  for (auto& entry : panel.by_standard) {
    std::sort(entry.second.begin(), entry.second.end(), [&](int a, int b) {
      return panel.candidates[a].pos < panel.candidates[b].pos;
    });
  }
  return panel;
}

static msmatch::Config makeSyntheticConfig() {
  msmatch::Config config;
  config.sigma = 1.5;
  config.tiers = {
      {-1, "narrow", 6},
      {0, "base", 9},
      {1, "wide", 12},
  };
  return config;
}

static void testPerfectMatchAndEmpty() {
  msmatch::Panel panel = makeSyntheticPanel();
  msmatch::Config config = makeSyntheticConfig();
  auto table = msmatch::buildKernelTable(12, config.sigma);

  msmatch::PeakFile file;
  file.batch_id = "B001";
  file.round = 0;
  msmatch::SampleBlock block;
  block.sample_id = "B001-S001";
  block.row_begin = 0;
  block.entry_start = 0;
  file.entries.push_back({0, 100, 80000.0});
  file.entries.push_back({1, 111, 60000.0});
  file.entries.push_back({2, 122, 4000.0});
  block.count = file.entries.size();
  block.entry_end = static_cast<int>(block.count);
  file.blocks.push_back(block);

  msmatch::CellResult base = msmatch::matchCell(file, block, panel, config.tiers[1],
                                                config, table);
  CHECK(base.attribution == "STD_A");
  CHECK(base.grade == "A");
  CHECK(base.quality > 0.85);
  CHECK(base.attribution_margin > 0.5);
  CHECK(base.low_intensity_count == 1);
  CHECK(!base.empty);
  CHECK(base.renorm_delta <= 1e-9);

  msmatch::SampleBlock empty_block;
  empty_block.sample_id = "B001-S002";
  empty_block.row_begin = file.entries.size();
  empty_block.count = 0;
  empty_block.entry_start = 3;
  empty_block.entry_end = 3;
  file.blocks.push_back(empty_block);
  msmatch::CellResult empty = msmatch::matchCell(file, empty_block, panel, config.tiers[1],
                                                config, table);
  CHECK(empty.empty);
  CHECK(empty.grade == "D");
  CHECK(empty.peak_count == 0);
}

static void testMultiCandidateRenorm() {
  msmatch::Panel panel;
  int index = 0;
  auto add = [&](int pos, double rel) {
    panel.candidates.push_back({"C" + std::to_string(index), "STD_X", pos, rel});
    panel.by_standard["STD_X"].push_back(index);
    ++index;
  };
  add(100, 0.9);
  add(103, 0.7);  // close doublet: both inside a base window around 100.5
  panel.standards = {"STD_X"};
  msmatch::Config config = makeSyntheticConfig();
  auto table = msmatch::buildKernelTable(12, config.sigma);

  msmatch::PeakFile file;
  msmatch::SampleBlock block;
  block.sample_id = "B002-S001";
  block.row_begin = 0;
  block.entry_start = 0;
  // Strong probe sitting between the doublet candidates, closer to the first.
  file.entries.push_back({0, 101, 100000.0});
  for (int i = 0; i < 5; ++i) {
    file.entries.push_back({static_cast<int>(file.entries.size()), 200 + i * 11, 20000.0});
  }
  // Add distant unrelated candidates so the other peaks score low.
  panel.candidates.push_back({"F1", "STD_Y", 200, 1.0});
  panel.by_standard["STD_Y"].push_back(static_cast<int>(panel.candidates.size()) - 1);
  panel.standards.push_back("STD_Y");
  block.count = 1 + 5;
  block.entry_end = static_cast<int>(block.count);
  file.blocks.push_back(block);

  msmatch::CellResult cell = msmatch::matchCell(file, block, panel, config.tiers[1],
                                                config, table);
  CHECK(cell.multi_candidate_attributed >= 1);
  CHECK(cell.renorm_delta > 0.0);
  CHECK(cell.quality >= cell.quality_pre_renorm);
}

static void testPeakFileRoundTrip() {
  const std::string path = "/tmp/msmatch_test_peak_column.tsv";
  {
    std::ofstream out(path, std::ios::trunc);
    out << "# msmatch-peak-column/v1\n";
    out << "@RECORD\tB009-S001\t2\n";
    out << "0\t500\t12345.5\n";
    out << "1\t511\t6789.0\n";
    out << "@RECORD\tB009-S002\t0\n";
  }
  std::string error;
  msmatch::PeakFile file;
  CHECK(msmatch::PeakFile::load(path, "B009", 2, file, error));
  CHECK(file.blocks.size() == 2);
  CHECK(file.entries.size() == 2);
  CHECK(file.blocks[0].sample_id == "B009-S001");
  CHECK(file.blocks[0].entry_start == 0);
  CHECK(file.blocks[0].entry_end == 2);
  CHECK(file.blocks[1].sample_id == "B009-S002");
  CHECK(file.blocks[1].count == 0);
  CHECK(file.blocks[1].entry_start == 2);
  CHECK(file.blocks[1].entry_end == 2);
  const msmatch::SampleBlock* found = file.findBlock("B009-S001");
  CHECK(found != nullptr && found->count == 2);
  std::remove(path.c_str());
}

int main() {
  testJson();
  testGradeAndKernel();
  testPerfectMatchAndEmpty();
  testMultiCandidateRenorm();
  testPeakFileRoundTrip();
  std::cout << "msmatch_tests: " << g_checks << " checks, " << g_failures
            << " failures\n";
  return g_failures == 0 ? 0 : 1;
}
