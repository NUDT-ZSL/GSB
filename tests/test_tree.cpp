#include <gtest/gtest.h>

#include <cstdio>
#include <string>

#include "chessstream/generator.hpp"
#include "chessstream/protocol.hpp"
#include "chessstream/runner.hpp"
#include "chessstream/store.hpp"

using namespace chessstream;

namespace {

ScenarioResult runMini(FeedMode mode = FeedMode::Whole) {
  return runScenario(generateMiniStream(), mode);
}

}  // namespace

TEST(Tree, MiniStreamBranchesAndNodes) {
  ScenarioResult result = runMini();
  const Receiver& receiver = result.receiver;
  ASSERT_EQ(receiver.store().branchCount(), 3u);
  EXPECT_EQ(receiver.store().nodeCount(), 6u);  // 3 + 2 + 1
  ASSERT_EQ(receiver.outcomes().size(), 3u);
  for (const BranchOutcome& outcome : receiver.outcomes()) {
    EXPECT_EQ(outcome.state, BranchState::Complete) << outcome.id;
  }

  const StoredBranch* rootA = receiver.queryBranch("rootA");
  ASSERT_NE(rootA, nullptr);
  EXPECT_EQ(rootA->nodes.size(), 3u);
  // 中文着法名与转义引号还原为真实字符，无替换字符。
  EXPECT_EQ(rootA->nodes[0].move, "炮二平五（\"当头炮\"）");
  EXPECT_EQ(rootA->nodes[1].move, "马八进七（含\\反斜杠与\\|竖线）");
  EXPECT_TRUE(isValidUtf8(rootA->nodes[0].move));
  EXPECT_EQ(rootA->nodes[0].move.find("\xEF\xBF\xBD"), std::string::npos);
  EXPECT_TRUE(isValidUtf8(rootA->nodes[1].move));
  EXPECT_EQ(rootA->nodes[1].move.find("\xEF\xBF\xBD"), std::string::npos);
}

TEST(Tree, AncestorPathUsesForkAnchor) {
  ScenarioResult result = runMini();
  const Receiver& receiver = result.receiver;

  // childA forks at rootA seq 2; childA node 2 path = rootA[1..2] + childA[1..2]
  std::vector<NodeRef> path = receiver.ancestorPath("childA", 2);
  ASSERT_EQ(path.size(), 4u);
  EXPECT_EQ(path[0].branchId, "rootA");
  EXPECT_EQ(path[0].seq, 1u);
  EXPECT_EQ(path[1].branchId, "rootA");
  EXPECT_EQ(path[1].seq, 2u);
  EXPECT_EQ(path[2].branchId, "childA");
  EXPECT_EQ(path[2].seq, 1u);
  EXPECT_EQ(path[3].branchId, "childA");
  EXPECT_EQ(path[3].seq, 2u);
  EXPECT_EQ(path.back().move, "马8进7");

  // Root branch node path is just its prefix.
  std::vector<NodeRef> rootPath = receiver.ancestorPath("rootA", 3);
  ASSERT_EQ(rootPath.size(), 3u);
  EXPECT_EQ(rootPath.back().seq, 3u);

  // Second root is independent.
  std::vector<NodeRef> rootBPath = receiver.ancestorPath("rootB", 1);
  ASSERT_EQ(rootBPath.size(), 1u);
  EXPECT_EQ(rootBPath[0].branchId, "rootB");
}

TEST(Tree, SnapshotDiffIsEmptyForSameRun) {
  ScenarioResult result = runMini();
  CanonicalTree snapshot = result.receiver.store().snapshot();
  EXPECT_TRUE(diffCanonicalTrees(snapshot, snapshot).identical());
}

TEST(Tree, DiffDetectsMisattachedPath) {
  ScenarioResult result = runMini();
  CanonicalTree expected = result.receiver.store().snapshot();
  CanonicalTree mutated = expected;
  // Corrupt the fork anchor of childA: path must change.
  for (CanonicalBranch& branch : mutated.branches) {
    if (branch.id == "childA") branch.forkSeq = 1;
  }
  TreeDiff diff = diffCanonicalTrees(expected, mutated);
  EXPECT_GT(diff.fieldMismatches + diff.misattachedNodes, 0u);
}

TEST(Tree, AllPositionIdsEqualStillKeepsNodesAndPaths) {
  Corpus corpus = generateSamePositionIdCorpus();
  ScenarioResult result = runScenario(corpus.bytes, FeedMode::Whole);
  EXPECT_EQ(result.receiver.store().branchCount(), 30u);
  EXPECT_EQ(result.receiver.store().nodeCount(), 750u);
  for (const StoredBranch& branch : result.receiver.store().branches()) {
    for (const NodeData& node : branch.nodes) {
      EXPECT_EQ(node.positionId, "POS-SAME-ALL-NODES-0000");
    }
  }
  // Keys are (ordinal, seq), so nothing collapses despite identical position ids.
  const std::vector<NodeRef> path =
      result.receiver.ancestorPath("b000029", 25);
  ASSERT_GE(path.size(), 25u);
  for (const NodeRef& ref : path) {
    EXPECT_EQ(ref.positionId, "POS-SAME-ALL-NODES-0000");
  }
  // The final 25 path nodes are b000029's own sequence 1..25.
  const std::size_t ownOffset = path.size() - 25;
  for (std::uint32_t seq = 1; seq <= 25; ++seq) {
    EXPECT_EQ(path[ownOffset + seq - 1].branchId, "b000029");
    EXPECT_EQ(path[ownOffset + seq - 1].seq, seq);
  }
  EXPECT_EQ(path.back().positionId, "POS-SAME-ALL-NODES-0000");
}

TEST(Tree, DuplicateBranchIdRejectedButOriginalKept) {
  std::string stream = generateMiniStream();
  // Append a second branch reusing rootA id after rootA closed.
  stream += "BR|rootA|ROOT|0|+0.99\n";
  stream += "N|1|P-DUP|重复标识着法|+0.9|";
  char crc[9];
  std::uint32_t value = crc32(canonicalNodeText(1, "P-DUP", "重复标识着法", "+0.9"));
  std::snprintf(crc, sizeof(crc), "%08x", value);
  stream += crc;
  stream += "\nE|rootA|1|";
  std::uint32_t ecrc = crc32(canonicalNodeText(1, "P-DUP", "重复标识着法", "+0.9"));
  std::snprintf(crc, sizeof(crc), "%08x", ecrc);
  stream += crc;
  stream += "\n";

  ScenarioResult result = runScenario(stream, FeedMode::Whole);
  // Original rootA remains queryable with its 3 nodes.
  const StoredBranch* rootA = result.receiver.queryBranch("rootA");
  ASSERT_NE(rootA, nullptr);
  EXPECT_EQ(rootA->nodes.size(), 3u);
  // The duplicate attempt is a rejected outcome.
  bool foundDuplicateRejection = false;
  for (const BranchOutcome& outcome : result.receiver.outcomes()) {
    if (outcome.ordinal == 3 && outcome.state == BranchState::Rejected &&
        outcome.reason == RejectReason::DuplicateBranch) {
      foundDuplicateRejection = true;
    }
  }
  EXPECT_TRUE(foundDuplicateRejection);
}
