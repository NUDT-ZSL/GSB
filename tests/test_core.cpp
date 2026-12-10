#include "segmentledger/ledger.hpp"
#include "segmentledger/model.hpp"

#include <array>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

namespace {

int g_failures = 0;

#define CHECK(condition)                                                                           \
  do {                                                                                             \
    if (!(condition)) {                                                                           \
      std::cerr << "CHECK failed at " << __FILE__ << ':' << __LINE__ << ": " << #condition << '\n'; \
      ++g_failures;                                                                               \
    }                                                                                              \
  } while (0)

void WriteRecords(const std::filesystem::path& path, const std::vector<segmentledger::Record>& records) {
  std::ofstream output(path, std::ios::binary | std::ios::trunc);
  std::array<uint8_t, segmentledger::kRecordSize> bytes{};
  for (const segmentledger::Record& record : records) {
    segmentledger::EncodeRecord(record, bytes.data());
    output.write(reinterpret_cast<const char*>(bytes.data()),
                 static_cast<std::streamsize>(bytes.size()));
  }
}

segmentledger::Record MakeRecord(uint32_t code, int64_t load_milli) {
  segmentledger::Record record;
  record.ply_id = 1234;
  record.channel = 7;
  record.step_no = 42;
  record.load_milli = load_milli;
  record.segment_code = code;
  return record;
}

const char* kDeclaration = R"JSON(
{
  "schema": "segment-ledger-declaration/v1",
  "batch_set_id": "TEST-SET",
  "record_format": "SLR1",
  "record_size": 28,
  "load_scale": 1000,
  "sort_rule": "declaration",
  "segments": [
    {"code": 100, "name": "EMPTY", "kind": "declared_empty"},
    {"code": 101, "name": "SOLO", "kind": "single_record"},
    {"code": 102, "name": "CROSS", "kind": "cross_batch"},
    {"code": 103, "name": "NORMAL", "kind": "normal"}
  ]
}
)JSON";

const char* kReversedDeclaration = R"JSON(
{
  "schema": "segment-ledger-declaration/v1",
  "batch_set_id": "TEST-SET",
  "record_format": "SLR1",
  "record_size": 28,
  "load_scale": 1000,
  "sort_rule": "declaration",
  "segments": [
    {"code": 103, "name": "NORMAL", "kind": "normal"},
    {"code": 102, "name": "CROSS", "kind": "cross_batch"},
    {"code": 101, "name": "SOLO", "kind": "single_record"},
    {"code": 100, "name": "EMPTY", "kind": "declared_empty"}
  ]
}
)JSON";

void TestWireRoundtrip() {
  segmentledger::Record original = MakeRecord(0xABCDEF01U, -12'345'678);
  original.magic = segmentledger::kMagic;
  std::array<uint8_t, segmentledger::kRecordSize> bytes{};
  segmentledger::EncodeRecord(original, bytes.data());
  segmentledger::Record decoded = segmentledger::DecodeRecord(bytes.data(), 4096);
  CHECK(decoded.ply_id == original.ply_id);
  CHECK(decoded.channel == original.channel);
  CHECK(decoded.step_no == original.step_no);
  CHECK(decoded.load_milli == original.load_milli);
  CHECK(decoded.segment_code == original.segment_code);
}

void TestCrossBatchOrderAndState(const std::filesystem::path& directory) {
  std::filesystem::create_directories(directory);
  std::string declaration_path = (directory / "decl.json").string();
  std::string reversed_path = (directory / "reversed.json").string();
  segmentledger::WriteFileAtomic(declaration_path, kDeclaration);
  segmentledger::WriteFileAtomic(reversed_path, kReversedDeclaration);

  std::vector<segmentledger::Record> batch_one = {
      MakeRecord(102, 1'000),
      MakeRecord(103, 1'000),
      MakeRecord(101, 500),
      MakeRecord(103, 2'000),
  };
  std::vector<segmentledger::Record> batch_two = {
      MakeRecord(103, 4'000),
      MakeRecord(102, 3'000),
  };
  std::string batch_one_path = (directory / "b1.bin").string();
  std::string batch_two_path = (directory / "b2.bin").string();
  WriteRecords(batch_one_path, batch_one);
  WriteRecords(batch_two_path, batch_two);

  segmentledger::Declaration declaration = segmentledger::LoadDeclaration(declaration_path);
  segmentledger::Ledger ledger(std::move(declaration));
  segmentledger::BatchStat first =
      ledger.ProcessBatch({"B1", batch_one_path, batch_one.size()}, 0);
  segmentledger::BatchStat second =
      ledger.ProcessBatch({"B2", batch_two_path, batch_two.size()}, 1);
  CHECK(first.records == 4);
  CHECK(second.records == 2);
  CHECK(ledger.total_records() == 6);
  CHECK(ledger.global_total_milli() == 11'500);

  auto slot = [&](uint32_t code) -> const segmentledger::SegmentAccumulator& {
    int index = ledger.FindSlot(code);
    CHECK(index >= 0);
    return ledger.segments()[static_cast<size_t>(index)];
  };
  CHECK(slot(100).count == 0);
  CHECK(slot(100).total_milli == 0);
  CHECK(slot(101).count == 1);
  CHECK(slot(101).total_milli == 500);
  CHECK(slot(102).count == 2);
  CHECK(slot(102).total_milli == 4'000);
  CHECK(slot(102).batch_count == 2);
  CHECK(slot(102).last_location.batch_id == "B2");
  CHECK(slot(102).last_location.record_index == 1);
  CHECK(slot(102).last_location.byte_offset == segmentledger::kRecordSize);
  CHECK(slot(103).count == 3);
  CHECK(slot(103).total_milli == 7'000);

  segmentledger::Declaration reversed_declaration =
      segmentledger::LoadDeclaration(reversed_path);
  segmentledger::Ledger reversed_ledger(std::move(reversed_declaration));
  reversed_ledger.ProcessBatch({"B1", batch_one_path, batch_one.size()}, 0);
  reversed_ledger.ProcessBatch({"B2", batch_two_path, batch_two.size()}, 1);
  for (uint32_t code : {100U, 101U, 102U, 103U}) {
    int left = ledger.FindSlot(code);
    int right = reversed_ledger.FindSlot(code);
    CHECK(left >= 0 && right >= 0);
    CHECK(ledger.segments()[left].total_milli == reversed_ledger.segments()[right].total_milli);
    CHECK(ledger.segments()[left].count == reversed_ledger.segments()[right].count);
  }

  std::string state_path = (directory / "state.txt").string();
  ledger.SaveState(state_path);
  segmentledger::Declaration restored_declaration =
      segmentledger::LoadDeclaration(declaration_path);
  segmentledger::Ledger restored(std::move(restored_declaration));
  restored.LoadState(state_path);
  CHECK(restored.total_records() == 6);
  CHECK(restored.global_total_milli() == 11'500);
  CHECK(restored.segments()[ledger.FindSlot(102)].total_milli == 4'000);
}

void TestUnknownCodeAndReconcile(const std::filesystem::path& directory) {
  std::filesystem::create_directories(directory);
  std::string declaration_path = (directory / "decl.json").string();
  segmentledger::WriteFileAtomic(declaration_path, kDeclaration);
  std::vector<segmentledger::Record> bad = {MakeRecord(999, 1)};
  std::string bad_path = (directory / "bad.bin").string();
  WriteRecords(bad_path, bad);
  segmentledger::Declaration declaration = segmentledger::LoadDeclaration(declaration_path);
  segmentledger::Ledger ledger(std::move(declaration));
  bool threw = false;
  try {
    ledger.ProcessBatch({"BAD", bad_path, 1}, 0);
  } catch (const segmentledger::SegmentLedgerError& error) {
    threw = error.code() == "UNDECLARED_SEGMENT_CODE";
  }
  CHECK(threw);

  std::vector<segmentledger::Record> good = {MakeRecord(102, 4'000), MakeRecord(103, 7'000)};
  std::string good_path = (directory / "good.bin").string();
  WriteRecords(good_path, good);
  segmentledger::Declaration expected_declaration =
      segmentledger::LoadDeclaration(declaration_path);
  segmentledger::Ledger expected(std::move(expected_declaration));
  expected.ProcessBatch({"GOOD", good_path, good.size()}, 0);

  const char* candidate = R"JSON(
{
  "segments": [
    {"code": 101, "total_milli": "500", "count": 1},
    {"code": 102, "total_milli": "4234", "count": 2},
    {"code": 103, "total_milli": "7000", "count": 3}
  ]
}
  )JSON";
  segmentledger::json::Value root = segmentledger::json::Parse(candidate);
  segmentledger::ReconcileReport report = segmentledger::ReconcileCandidate(expected, root);
  CHECK(!report.match);
  CHECK(report.differences.size() == 4);
  const segmentledger::SegmentDifference* cross = nullptr;
  const segmentledger::SegmentDifference* empty = nullptr;
  for (const auto& difference : report.differences) {
    if (difference.code == 102) cross = &difference;
    if (difference.code == 100) empty = &difference;
  }
  CHECK(cross != nullptr);
  CHECK(cross->direction == "candidate_over_expected");
  CHECK(cross->difference_milli == 234);
  CHECK(cross->location.valid);
  CHECK(empty != nullptr);
  CHECK(empty->direction == "missing_candidate_segment");
  CHECK(empty->difference_milli == 0);
}

void TestPercentile() {
  std::vector<uint64_t> values = {1, 2, 3, 4, 5, 6, 7, 8, 9, 100};
  CHECK(segmentledger::PercentileNearestRank(values, 0.95) == 100);
  CHECK(segmentledger::PercentileNearestRank(values, 0.50) == 5);
  CHECK(segmentledger::PercentileNearestRank(values, 1.00) == 100);
}

}  // namespace

int main() {
  std::filesystem::path directory =
      std::filesystem::temp_directory_path() / "segmentledger_tests";
  std::error_code error;
  std::filesystem::remove_all(directory, error);
  TestWireRoundtrip();
  TestCrossBatchOrderAndState(directory / "merge");
  TestUnknownCodeAndReconcile(directory / "reconcile");
  TestPercentile();
  if (g_failures == 0) {
    std::cout << "segment_tests: all checks passed\n";
    return 0;
  }
  std::cerr << "segment_tests: " << g_failures << " check(s) failed\n";
  return 1;
}
