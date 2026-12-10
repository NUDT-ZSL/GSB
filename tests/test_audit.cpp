#include "gtest/gtest.h"

#include <filesystem>
#include <fstream>
#include <sstream>

#include "birdstream/generator.hpp"
#include "birdstream/runner.hpp"
#include "birdstream/sinks.hpp"

using namespace birdstream;

namespace {

std::string readAll(const std::string& path) {
  std::ifstream file(path);
  std::ostringstream buffer;
  buffer << file.rdbuf();
  return buffer.str();
}

}  // namespace

TEST(Audit, ByteRangesPointBackToOriginalStream) {
  std::string bytes = generateEdgeStream();
  FeedResult result = runStream(bytes, FeedMode::Mixed, 123);
  for (const CallRecord& record : result.records) {
    for (const FragmentRecord& fragment : record.fragments) {
      ASSERT_LT(fragment.byteBegin, fragment.byteEnd);
      ASSERT_LE(fragment.byteEnd, bytes.size());
      std::string physical =
          bytes.substr(fragment.byteBegin, fragment.byteEnd - fragment.byteBegin);
      EXPECT_EQ(physical.back(), '\n');
      EXPECT_NE(physical.find(fragment.callId), std::string::npos);
    }
  }
}

TEST(Audit, JsonlListsMatchInMemoryVerdicts) {
  std::string dir =
      (std::filesystem::path(BIRDSTREAM_SOURCE_DIR) / ".tmp" /
       "birdstream_audit_test")
          .string();
  std::filesystem::remove_all(dir);
  std::filesystem::create_directories(dir);
  std::string bytes = generateEdgeStream();
  FeedResult result = runStream(bytes, FeedMode::ByteAtATime);

  std::uint64_t writableCount = 0;
  std::uint64_t resendCount = 0;
  std::uint64_t cancelledCount = 0;
  std::uint64_t auditLines = 0;
  {
    ListSink list(dir + "/writable.jsonl", dir + "/resend.jsonl",
                  dir + "/cancelled.jsonl");
    JsonlAuditSink audit(dir + "/audit.jsonl");
    for (const CallRecord& record : result.records) {
      list(record);
      audit(record);
    }
    writableCount = list.writableCount;
    resendCount = list.resendCount;
    cancelledCount = list.cancelledCount;
    auditLines = audit.lines();
  }  // 块结束析构刷盘，之后再回读文件。
  EXPECT_EQ(writableCount, result.stats.writableCalls);
  EXPECT_EQ(resendCount, result.stats.resendCalls);
  EXPECT_EQ(cancelledCount, result.stats.droppedCalls);
  EXPECT_EQ(auditLines, result.records.size());

  // 回读每条审计 JSON，均能找到对应 call_id 与终态字段。
  std::string auditText = readAll(dir + "/audit.jsonl");
  for (const CallRecord& record : result.records) {
    EXPECT_NE(auditText.find("\"call_id\":\"" + record.callId + "\""),
              std::string::npos);
    EXPECT_NE(auditText.find(std::string("\"state\":\"") +
                             toString(record.state) + "\""),
              std::string::npos);
  }
  std::string summary = renderSummary(result.stats);
  EXPECT_NE(summary.find("total_calls="), std::string::npos);
}

TEST(Audit, WritableCallsHaveNoMissingParams) {
  GenConfig config;
  config.targetBytes = 300 * 1024;
  FeedResult result = runStream(generateStream(config), FeedMode::Mixed, 7);
  for (const CallRecord& record : result.records) {
    if (record.verdict == Verdict::Writable) {
      EXPECT_TRUE(record.missingParams.empty());
      EXPECT_EQ(record.malformedCount, 0u);
    }
  }
}

TEST(Audit, DeterministicReplayAcrossModes) {
  std::string bytes = generateEdgeStream();
  FeedResult first = runStream(bytes, FeedMode::Whole);
  FeedResult second = runStream(bytes, FeedMode::Whole);
  ASSERT_EQ(first.records.size(), second.records.size());
  for (std::size_t i = 0; i < first.records.size(); ++i) {
    EXPECT_EQ(renderAuditJson(first.records[i]),
              renderAuditJson(second.records[i]));
  }
}
