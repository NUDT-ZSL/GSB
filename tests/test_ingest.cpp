#include <algorithm>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>

#include <gtest/gtest.h>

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

std::vector<rbd::Record> dataset() {
  std::vector<rbd::Record> rows;
  for (int e = 0; e < 6; ++e) {
    for (int k = 0; k < 4; ++k) {
      rows.push_back(rec("b" + std::to_string(e) + std::to_string(k),
                         "B" + std::to_string(e % 2),
                         "E" + std::to_string(400 + e), 10, 2 + (k % 3),
                         1.0 + 0.2 * k));
    }
  }
  rows.push_back(rec("zero", "B0", "E402", 0, 0, 1.0));
  rows.push_back(rec("full", "B1", "E405", 6, 6, 2.0));
  return rows;
}

std::string serialize(const rbd::Record& r) {
  return r.block_id + " " + r.band_config + " " + r.experiment_id + " " +
         std::to_string(r.valid_channels) + " " +
         std::to_string(r.rare_channels) + " " +
         std::to_string(r.weight);
}

void writeLines(const fs::path& p, const std::vector<std::string>& lines) {
  std::ofstream out(p);
  for (const auto& line : lines) {
    out << line << '\n';
  }
}

std::string fingerprint(const rbd::DiagnosticReport& report) {
  std::string s;
  for (const auto& kv : report.bands) {
    s += kv.first + "|" + rbd::verdictName(kv.second.verdict) + "|" +
         kv.second.first_divergence + "|";
    for (const auto& e : kv.second.experiments) {
      s += e.experiment_id + ":" +
           std::to_string(e.ratio_estimate) + ":" +
           std::to_string(e.drift) + ":" +
           std::to_string(e.drift_lo) + ":" +
           std::to_string(e.drift_hi) + ":" +
           std::to_string(static_cast<int>(e.reason)) + ":" +
           (e.out_of_bounds ? "1" : "0") + ";";
    }
  }
  return s;
}

}  // namespace

TEST(Ingest, ShardOrderAndSplittingDoNotChangeConclusions) {
  auto rows = dataset();
  fs::path dir = fs::temp_directory_path() / "rbd_ingest_test";
  fs::remove_all(dir);
  fs::create_directories(dir);

  std::vector<std::string> lines;
  for (const auto& r : rows) {
    lines.push_back(serialize(r));
  }

  // Layout A: one shard, original order.
  writeLines(dir / "a_all.txt", lines);

  // Layout B: two shards, interleaved split.
  std::vector<std::string> b1;
  std::vector<std::string> b2;
  for (std::size_t i = 0; i < lines.size(); ++i) {
    (i % 2 == 0 ? b1 : b2).push_back(lines[i]);
  }
  writeLines(dir / "b1.txt", b1);
  writeLines(dir / "b2.txt", b2);

  // Layout C: reversed lines shuffled into three shards, plus comments/blanks.
  auto reversed = lines;
  std::reverse(reversed.begin(), reversed.end());
  std::vector<std::string> c[3];
  for (std::size_t i = 0; i < reversed.size(); ++i) {
    c[i % 3].push_back(reversed[i]);
    if (i % 5 == 0) {
      c[i % 3].push_back("# comment line");
    }
    if (i % 7 == 0) {
      c[i % 3].emplace_back("");
    }
  }
  for (int i = 0; i < 3; ++i) {
    writeLines(dir / ("c" + std::to_string(i) + ".txt"), c[i]);
  }

  auto in_memory = rbd::canonicalizeRecords(rows);
  auto ref_report = rbd::runDiagnostics(in_memory);
  std::string ref_fp = fingerprint(ref_report);

  auto a = rbd::readAndCanonicalize({(dir / "a_all.txt").string()});
  auto b = rbd::readAndCanonicalize(
      {(dir / "b2.txt").string(), (dir / "b1.txt").string()});
  std::vector<std::string> cpaths;
  for (int i = 2; i >= 0; --i) {
    cpaths.push_back((dir / ("c" + std::to_string(i) + ".txt")).string());
  }
  auto c_records = rbd::readAndCanonicalize(cpaths);

  ASSERT_EQ(a.size(), rows.size());
  ASSERT_EQ(b.size(), rows.size());
  ASSERT_EQ(c_records.size(), rows.size());
  EXPECT_EQ(fingerprint(rbd::runDiagnostics(a)), ref_fp);
  EXPECT_EQ(fingerprint(rbd::runDiagnostics(b)), ref_fp);
  EXPECT_EQ(fingerprint(rbd::runDiagnostics(c_records)), ref_fp);

  fs::remove_all(dir);
}

TEST(Ingest, DuplicateBlockKeyIsRejected) {
  auto rows = dataset();
  auto dup = rows;
  dup.push_back(rows.front());
  EXPECT_THROW(rbd::canonicalizeRecords(dup), std::invalid_argument);
}

TEST(Ingest, MalformedLineReportsLineNumber) {
  EXPECT_THROW(rbd::parseLine("only three fields", 7),
               std::invalid_argument);
}
