#include <gtest/gtest.h>

#include <cstdio>
#include <filesystem>
#include <fstream>
#include <sstream>
#include <string>

#include "chessstream/generator.hpp"
#include "chessstream/ledger.hpp"
#include "chessstream/protocol.hpp"
#include "chessstream/runner.hpp"

using namespace chessstream;
namespace fs = std::filesystem;

namespace {

std::string readText(const fs::path& path) {
  std::ifstream in(path, std::ios::binary);
  std::ostringstream buffer;
  buffer << in.rdbuf();
  return buffer.str();
}

std::string faultStream() {
  std::string stream = generateMiniStream();
  // Append a rejected branch and a pending branch.
  stream += "BR|rejectMe|ROOT|0|+0.1\n";
  stream += "N|1|rp1|坏着法\\q|+0.1|00000000\n";
  stream += "E|rejectMe|1|00000000\n";
  stream += "BR|pendingMe|rootA|2|+0.2\n";
  stream += "N|1|pp1|马8进7|+0.2|";
  std::uint32_t crc = crc32(canonicalNodeText(1, "pp1", "马8进7", "+0.2"));
  char hex[9];
  std::snprintf(hex, sizeof(hex), "%08x", crc);
  stream += hex;
  stream += "\n";
  return stream;
}

}  // namespace

TEST(Ledger, OneRowPerBranchWithStateAndRoot) {
  fs::path dir = fs::temp_directory_path() / "chess_ledger_test";
  fs::create_directories(dir);
  std::string stream = faultStream();
  ScenarioResult result = runScenario(stream, FeedMode::Whole);

  fs::path ledgerPath = dir / "ledger.jsonl";
  LedgerWriteResult ledger = writeDeliveryLedger(result.receiver, ledgerPath.string());
  EXPECT_EQ(ledger.records, result.receiver.outcomes().size());
  EXPECT_LE(ledger.bytes, kLedgerByteLimit);

  std::string text = readText(ledgerPath);
  EXPECT_NE(text.find("\"state\":\"COMPLETE\""), std::string::npos);
  EXPECT_NE(text.find("\"state\":\"REJECTED\""), std::string::npos);
  EXPECT_NE(text.find("\"state\":\"PENDING\""), std::string::npos);
  // childA root must be rootA; pending child of rootA resolves root too.
  EXPECT_NE(text.find("\"branch\":\"childA\",\"state\":\"COMPLETE\",\"root\":\"rootA\""),
            std::string::npos);
  EXPECT_NE(text.find("\"branch\":\"pendingMe\",\"state\":\"PENDING\",\"root\":\"rootA\""),
            std::string::npos);

  fs::path binPath = dir / "ledger.bin";
  LedgerWriteResult bin = writeBinaryLedger(result.receiver, binPath.string());
  EXPECT_EQ(bin.records, result.receiver.outcomes().size());
  EXPECT_EQ(bin.bytes, 16 + 40 * result.receiver.outcomes().size());
  std::ifstream binIn(binPath, std::ios::binary);
  char magic[4] = {};
  binIn.read(magic, 4);
  EXPECT_EQ(std::string(magic, 4), "CSLD");

  fs::path auditPath = dir / "audit.jsonl";
  LedgerWriteResult audit = writeBranchAudit(result.receiver, auditPath.string());
  EXPECT_EQ(audit.records, result.receiver.outcomes().size());
  std::string auditText = readText(auditPath);
  EXPECT_NE(auditText.find("\"category\":\"encoding\""), std::string::npos);
  EXPECT_NE(auditText.find("\"fault_range\""), std::string::npos);
  EXPECT_NE(auditText.find("\"last_delivered_node\""), std::string::npos);

  fs::path incidentPath = dir / "incidents.jsonl";
  writeIncidentLog(result.receiver, incidentPath.string());
  // The injected bad escape rejects its branch (no orphan incident); the mini
  // stream is clean, so the incident log may be empty but must be writable.
  EXPECT_TRUE(fs::exists(incidentPath));

  fs::remove_all(dir);
}

TEST(Ledger, CompactScaleAccountUnder256KiB) {
  GenConfig config;
  config.branchCount = 2700;
  config.minNodes = 20;
  config.maxNodes = 40;
  Corpus corpus = generateScaleCorpus(config);
  ScenarioResult result = runScenario(corpus.bytes, FeedMode::Whole);
  fs::path dir = fs::temp_directory_path() / "chess_ledger_scale";
  fs::create_directories(dir);
  LedgerWriteResult ledger =
      writeDeliveryLedger(result.receiver, (dir / "ledger.jsonl").string());
  EXPECT_EQ(ledger.records, 2700u);
  EXPECT_LE(ledger.bytes, kLedgerByteLimit);
  LedgerWriteResult bin =
      writeBinaryLedger(result.receiver, (dir / "ledger.bin").string());
  EXPECT_LE(bin.bytes, kLedgerByteLimit);
  fs::remove_all(dir);
}
