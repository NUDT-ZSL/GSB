#include <gtest/gtest.h>

#include <cstdio>
#include <cstdint>
#include <string>

#include "chessstream/generator.hpp"
#include "chessstream/protocol.hpp"
#include "chessstream/runner.hpp"

using namespace chessstream;

namespace {

std::string nodeLine(std::uint32_t seq, const std::string& pid,
                     const std::string& move, const std::string& eval,
                     const std::string& crcOverride = "") {
  std::uint32_t crc = crc32(canonicalNodeText(seq, pid, move, eval));
  char hex[9];
  std::snprintf(hex, sizeof(hex), "%08x", crc);
  return "N|" + std::to_string(seq) + "|" + pid + "|" + move + "|" + eval +
         "|" + (crcOverride.empty() ? std::string(hex) : crcOverride) + "\n";
}

std::string endLine(const std::string& id, std::uint32_t count,
                    const std::string& canonical,
                    const std::string& crcOverride = "") {
  char hex[9];
  std::snprintf(hex, sizeof(hex), "%08x", crc32(canonical));
  return "E|" + id + "|" + std::to_string(count) + "|" +
         (crcOverride.empty() ? std::string(hex) : crcOverride) + "\n";
}

// good branch with two nodes; returns its canonical E crc input.
std::string goodBranch(const std::string& id, const std::string& parent,
                        int fork, const std::string& move1,
                        const std::string& move2) {
  std::string s = "BR|" + id + "|" + parent + "|" + std::to_string(fork) +
                  "|+0.10\n";
  s += nodeLine(1, id + "-P1", move1, "+0.12");
  s += nodeLine(2, id + "-P2", move2, "+0.15");
  std::string canonical =
      canonicalNodeText(1, id + "-P1", move1, "+0.12") + "\n" +
      canonicalNodeText(2, id + "-P2", move2, "+0.15");
  s += endLine(id, 2, canonical);
  return s;
}

}  // namespace

TEST(FaultIsolation, BadEscapeRejectsOnlyItsBranch) {
  std::string stream;
  stream += goodBranch("neighborBefore", "ROOT", 0, "炮二平五", "马八进七");

  // Middle branch: valid first node, then a node with an illegal escape, then
  // a valid third node and a correct E (kernel must resync to the E).
  stream += "BR|badBranch|ROOT|0|+0.00\n";
  stream += nodeLine(1, "bad-P1", "车一进一", "+0.05");
  std::size_t faultLineBegin = stream.size();
  stream += "N|2|bad-P2|兵七进一\\q非法|+0.06|"
            "11111111\n";  // crc irrelevant: escape fails first
  std::size_t faultLineEnd = stream.size();
  stream += nodeLine(3, "bad-P3", "相三进五", "+0.07");
  stream += "E|badBranch|3|00000000\n";

  stream += goodBranch("neighborAfter", "ROOT", 0, "兵三进一", "卒7进1");

  ScenarioResult result = runScenario(stream, FeedMode::Whole);
  const Receiver& receiver = result.receiver;
  ASSERT_EQ(receiver.outcomes().size(), 3u);

  EXPECT_EQ(receiver.outcomes()[0].state, BranchState::Complete);
  EXPECT_EQ(receiver.outcomes()[2].state, BranchState::Complete);

  const BranchOutcome& bad = receiver.outcomes()[1];
  EXPECT_EQ(bad.state, BranchState::Rejected);
  EXPECT_EQ(bad.reason, RejectReason::BadEscape);
  EXPECT_EQ(bad.faultBegin, faultLineBegin);
  EXPECT_EQ(bad.faultEnd, faultLineEnd);
  ASSERT_TRUE(bad.hasLastDelivered);
  EXPECT_EQ(bad.lastDelivered.seq, 1u);
  EXPECT_EQ(bad.lastDelivered.move, "车一进一");

  // Both neighbours are fully in the tree with their nodes and paths.
  EXPECT_NE(receiver.queryBranch("neighborBefore"), nullptr);
  EXPECT_NE(receiver.queryBranch("neighborAfter"), nullptr);
  EXPECT_EQ(receiver.store().nodeCount(), 4u);
  EXPECT_EQ(receiver.ancestorPath("neighborAfter", 2).size(), 2u);
}

TEST(FaultIsolation, SameFaultIsolatedUnderEveryChunkShape) {
  std::string stream;
  stream += goodBranch("n1", "ROOT", 0, "炮二平五", "马八进七");
  stream += "BR|bad|ROOT|0|+0.0\n";
  stream += nodeLine(1, "b1", "车九平八", "+0.1");
  stream += "N|2|b2|\xff坏UTF8|+0.2|00000000\n";
  stream += "E|bad|2|00000000\n";
  stream += goodBranch("n2", "ROOT", 0, "兵七进一", "相三进五");

  ScenarioResult whole = runScenario(stream, FeedMode::Whole);
  for (FeedMode mode : {FeedMode::ByteAtATime, FeedMode::Utf8Split,
                         FeedMode::MarkerSplit, FeedMode::Boundary,
                         FeedMode::Burst, FeedMode::SmallBlocks}) {
    ScenarioResult chunked = runScenario(stream, mode);
    OutcomeDiff diff =
        compareOutcomes(whole.receiver.outcomes(), chunked.receiver.outcomes());
    EXPECT_TRUE(diff.identical()) << toString(mode) << " "
                                  << (diff.details.empty() ? "" : diff.details.front());
    EXPECT_EQ(chunked.receiver.store().nodeCount(), 4u) << toString(mode);
  }
}

TEST(FaultIsolation, TruncatedTailHasUniquePendingState) {
  std::string stream = goodBranch("completeOne", "ROOT", 0, "炮二平五", "马八进七");
  stream += "BR|hanging|completeOne|2|+0.4\n";
  stream += nodeLine(1, "h-P1", "马二进三", "+0.3");
  stream += nodeLine(2, "h-P2", "车九进二", "+0.35");
  // 没有 E 结束标记

  Receiver receiver;
  receiver.feed(stream);
  receiver.finish();
  receiver.finish();  // 重复 finish 必须幂等

  ASSERT_EQ(receiver.outcomes().size(), 2u);
  EXPECT_EQ(receiver.outcomes()[0].state, BranchState::Complete);
  const BranchOutcome& pending = receiver.outcomes()[1];
  EXPECT_EQ(pending.state, BranchState::Pending);
  EXPECT_EQ(pending.reason, RejectReason::TruncatedMissingEnd);
  EXPECT_EQ(pending.endOffset, stream.size());
  ASSERT_TRUE(pending.hasLastDelivered);
  EXPECT_EQ(pending.lastDelivered.seq, 2u);
  // 挂起分支不得进入可查询树。
  EXPECT_EQ(receiver.store().branchCount(), 1u);
  EXPECT_EQ(receiver.queryBranch("hanging"), nullptr);
}

TEST(Boundaries, EmptyInputIsDeterministicEmptyTree) {
  Receiver receiver;
  receiver.feed("", 0);
  receiver.finish();
  EXPECT_TRUE(receiver.outcomes().empty());
  EXPECT_EQ(receiver.store().branchCount(), 0u);
  EXPECT_EQ(receiver.store().nodeCount(), 0u);
  EXPECT_EQ(receiver.stats().totalBytes, 0u);
}

TEST(Boundaries, BlockMalformedGivesExplicitRejections) {
  std::string malformed = generateBlockMalformedStream();
  ScenarioResult result = runScenario(malformed, FeedMode::Whole);
  EXPECT_TRUE(result.receiver.outcomes().empty());
  EXPECT_EQ(result.receiver.store().branchCount(), 0u);
  EXPECT_FALSE(result.receiver.incidents().empty());
  for (const IncidentRecord& incident : result.receiver.incidents()) {
    EXPECT_GT(incident.end, incident.begin);
    EXPECT_LE(incident.end, malformed.size());
    EXPECT_FALSE(incident.category.empty());
  }
  // 逐字节送入结论一致。
  ScenarioResult byteRun = runScenario(malformed, FeedMode::ByteAtATime);
  EXPECT_EQ(byteRun.receiver.incidents().size(),
            result.receiver.incidents().size());
}

TEST(FaultIsolation, ParentUnresolvedRejectsWithoutMisattachment) {
  std::string stream = goodBranch("root", "ROOT", 0, "炮二平五", "马八进七");
  stream += "BR|orphanChild|b999999|1|+0.5\n";
  stream += nodeLine(1, "oc-P1", "车一进一", "+0.4");
  stream += endLine("orphanChild", 1,
                    canonicalNodeText(1, "oc-P1", "车一进一", "+0.4"));
  stream += goodBranch("after", "root", 0, "兵七进一", "卒3进1");

  ScenarioResult result = runScenario(stream, FeedMode::Whole);
  const BranchOutcome& rejected = result.receiver.outcomes()[1];
  EXPECT_EQ(rejected.state, BranchState::Rejected);
  EXPECT_EQ(rejected.reason, RejectReason::ParentUnresolved);
  // 相邻分支树与路径完好。
  EXPECT_EQ(result.receiver.store().branchCount(), 2u);
  EXPECT_NE(result.receiver.queryBranch("after"), nullptr);
  EXPECT_EQ(result.receiver.ancestorPath("after", 2).size(), 2u);
}

TEST(FaultIsolation, EndCountMismatchRejectsBranch) {
  std::string stream = "BR|b1|ROOT|0|+0.1\n";
  stream += nodeLine(1, "p1", "炮二平五", "+0.1");
  stream += "E|b1|2|00000000\n";  // 声明 2 个但只有 1 个节点
  ScenarioResult result = runScenario(stream, FeedMode::Whole);
  ASSERT_EQ(result.receiver.outcomes().size(), 1u);
  EXPECT_EQ(result.receiver.outcomes()[0].state, BranchState::Rejected);
  EXPECT_EQ(result.receiver.outcomes()[0].reason,
            RejectReason::EndCountMismatch);
  EXPECT_EQ(result.receiver.store().branchCount(), 0u);
}
