#include "gtest/gtest.h"

#include <array>
#include <cstdio>
#include "birdstream/generator.hpp"
#include "birdstream/parser.hpp"
#include "birdstream/protocol.hpp"
#include "birdstream/runner.hpp"
#include "birdstream/sinks.hpp"

using namespace birdstream;

namespace {

FeedResult parseAll(const std::string& bytes) {
  CollectingSink sink;
  StreamParser parser([&](const CallRecord& record) { sink(record); });
  parser.feed(bytes);
  parser.finish();
  return {std::move(sink.records), parser.stats(), 0.0, {}};
}

std::string paramLine(const std::string& id, const std::string& name,
                      const std::string& value) {
  char crc[8];
  std::snprintf(crc, sizeof(crc), "%04x",
                crc16Ccitt(value.data(), value.size()));
  return "P|" + id + "|" + name + "|" + crc + "|" + value + "\n";
}

}  // namespace

TEST(EdgeCases, EmptyStreamNoHang) {
  FeedResult result = parseAll("");
  EXPECT_TRUE(result.records.empty());
  EXPECT_EQ(result.stats.openSlotsAtEof, 0u);
  EXPECT_EQ(result.stats.totalBytes, 0u);
}

TEST(EdgeCases, OnlyMalformedBlocks) {
  FeedResult result = parseAll("###\ngarbage\nBEGIN|\nEND|\nP|\n");
  EXPECT_TRUE(result.records.empty());
  EXPECT_EQ(result.stats.openSlotsAtEof, 0u);
  EXPECT_GE(result.stats.malformedControl, 5u);
}

TEST(EdgeCases, CancelOnlyMarkerIsTerminal) {
  FeedResult result = parseAll("CANCEL|C404\n");
  EXPECT_TRUE(result.records.empty());
  EXPECT_EQ(result.stats.orphanFragments, 1u);
  EXPECT_EQ(result.stats.openSlotsAtEof, 0u);
}

TEST(EdgeCases, MidStreamTruncationThenRecovery) {
  std::string bytes =
      "BEGIN|C1\n" + paramLine("C1", "species", "x") + "END|C1\n"
      "BEGIN|C2\n" + paramLine("C2", "species", "y") + "\n"
      "BEGIN|C3\nEND|C3\n";
  FeedResult result = parseAll(bytes);
  ASSERT_EQ(result.records.size(), 3u);
  EXPECT_EQ(result.records[0].callId, "C1");
  // C2 与 C3 在 EOF 按出现顺序统一收束：先 C2(截断) 后 C3(空)。
  const CallRecord* c2 = nullptr;
  const CallRecord* c3 = nullptr;
  for (const CallRecord& record : result.records) {
    if (record.callId == "C2") c2 = &record;
    if (record.callId == "C3") c3 = &record;
  }
  ASSERT_NE(c2, nullptr);
  ASSERT_NE(c3, nullptr);
  EXPECT_EQ(c2->state, CallState::Truncated);
  EXPECT_EQ(c3->state, CallState::Empty);
  EXPECT_EQ(result.stats.openSlotsAtEof, 0u);
}

TEST(EdgeCases, ResumeAfterInterruptConvergesUniquely) {
  std::string tail = "END|C500\n";
  std::string head = "BEGIN|C500\n";
  CollectingSink sink;
  StreamParser parser([&](const CallRecord& record) { sink(record); });
  for (std::size_t i = 0; i < head.size(); ++i) parser.feed(head.data() + i, 1);
  EXPECT_EQ(parser.openSlots(), 1u);
  EXPECT_TRUE(sink.records.empty());
  std::string p1 = paramLine("C500", "species", "遗鸥");
  for (std::size_t i = 0; i < p1.size(); ++i) parser.feed(p1.data() + i, 1);
  parser.feed(tail);
  EXPECT_EQ(parser.openSlots(), 0u);
  ASSERT_EQ(sink.records.size(), 1u);
  EXPECT_EQ(sink.records[0].state, CallState::Completed);
  parser.finish();
  EXPECT_EQ(sink.records.size(), 1u);  // 无重复收束
}

TEST(EdgeCases, GarbledFragmentIsolatesToOwner) {
  FeedResult result = parseAll(generateStressStream());
  // 全畸形块不属于任何调用：畸形片段只出现在显式畸形调用内部。
  std::size_t collateral = 0;
  std::size_t writable = 0;
  for (const CallRecord& record : result.records) {
    if (record.verdict == Verdict::Writable) ++writable;
    else if (record.reason != ResendReason::MalformedFragment)
      collateral += record.malformedCount;
  }
  EXPECT_EQ(collateral, 0u);
  EXPECT_GE(writable, 100u);
  EXPECT_GE(result.stats.malformedControl, 2u);
}

TEST(EdgeCases, EdgeStreamTerminalStates) {
  FeedResult result = parseAll(generateEdgeStream());
  std::size_t truncated = 0;
  std::size_t cancelled = 0;
  std::size_t empty = 0;
  for (const CallRecord& record : result.records) {
    truncated += record.state == CallState::Truncated;
    cancelled += record.state == CallState::Cancelled;
    empty += record.state == CallState::Empty;
  }
  EXPECT_EQ(truncated, 1u);
  EXPECT_GE(cancelled, 2u);
  EXPECT_EQ(empty, 1u);
  EXPECT_EQ(result.stats.openSlotsAtEof, 0u);
}

TEST(EdgeCases, NoReplacementCharEverAssembled) {
  FeedResult result = parseAll(generateEdgeStream());
  for (const CallRecord& record : result.records) {
    for (const FragmentRecord& fragment : record.fragments) {
      EXPECT_EQ(fragment.assembled.find('\xEF'), std::string::npos)
          << record.callId;
      static constexpr std::array<char, 3> kReplacement = {
          static_cast<char>(0xEF), static_cast<char>(0xBF),
          static_cast<char>(0xBD)};
      std::string replacement(kReplacement.begin(), kReplacement.end());
      EXPECT_EQ(fragment.assembled.find(replacement), std::string::npos);
    }
  }
}

TEST(EdgeCases, RatioGuardrailsOnMainShape) {
  GenConfig config;
  config.targetBytes = 800 * 1024;
  FeedResult result = parseAll(generateStream(config));
  const ParserStats& stats = result.stats;
  ASSERT_GT(stats.totalCalls, 0u);
  double truncatedWritable = 0;
  for (const CallRecord& record : result.records) {
    if (record.state == CallState::Truncated &&
        record.verdict == Verdict::Writable) {
      ++truncatedWritable;
    }
  }
  EXPECT_EQ(truncatedWritable, 0.0);
  // 已完整结束调用的重发率（缺参数/畸形片段）须 ≤1%；
  // 空调用单列，截断重发不进入该口径。
  std::uint64_t endedResend =
      stats.missingParamResends + stats.malformedFragmentResends;
  std::uint64_t ended = stats.completedCalls + stats.emptyCalls;
  EXPECT_LE(endedResend * 100, ended) << "ended-call resend ratio above 1%";
  EXPECT_LE(stats.missingParamResends * 100, stats.totalCalls * 5)
      << "missing-param ratio above 5%";
  EXPECT_LE(stats.emptyResends * 100, stats.totalCalls)
      << "empty-call resend ratio above 1%";
}

TEST(EdgeCases, SplitInsideMultibyteStillWritable) {
  std::string bytes = generateEdgeStream();
  FeedResult whole = runStream(bytes, FeedMode::Whole);
  FeedResult split = runStream(bytes, FeedMode::Utf8Split);
  ASSERT_EQ(whole.records.size(), split.records.size());
  for (std::size_t i = 0; i < whole.records.size(); ++i) {
    EXPECT_EQ(whole.records[i].params, split.records[i].params);
  }
}
