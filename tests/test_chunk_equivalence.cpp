#include <gtest/gtest.h>

#include <cstdint>
#include <iostream>
#include <string>
#include <vector>

#include "chessstream/generator.hpp"
#include "chessstream/runner.hpp"
#include "chessstream/store.hpp"

using namespace chessstream;

namespace {

const FeedMode kAllModes[] = {
    FeedMode::Whole,          FeedMode::ByteAtATime,
    FeedMode::MarkerSplit,    FeedMode::Utf8Split,
    FeedMode::EscapeSplit,    FeedMode::Boundary,
    FeedMode::Burst,          FeedMode::SmallBlocks,
    FeedMode::Batch64,         FeedMode::Mixed};

GenConfig mediumConfig() {
  GenConfig config;
  config.seed = 31337;
  config.branchCount = 160;
  config.minNodes = 20;
  config.maxNodes = 40;
  return config;
}

}  // namespace

class ChunkEquivalence : public ::testing::TestWithParam<FeedMode> {};

TEST_P(ChunkEquivalence, MiniStreamNodeByNode) {
  const std::string bytes = generateMiniStream();
  ScenarioResult reference = runScenario(bytes, FeedMode::Whole);
  CanonicalTree expected = reference.receiver.store().snapshot();

  RunOptions options;
  options.seed = 20261210;
  ScenarioResult actual = runScenario(bytes, GetParam(), options);
  CanonicalTree got = actual.receiver.store().snapshot();
  TreeDiff diff = diffCanonicalTrees(expected, got);
  EXPECT_TRUE(diff.identical()) << (diff.details.empty() ? "" : diff.details.front());

  OutcomeDiff outcomeDiff =
      compareOutcomes(reference.receiver.outcomes(), actual.receiver.outcomes());
  EXPECT_TRUE(outcomeDiff.identical())
      << (outcomeDiff.details.empty() ? "" : outcomeDiff.details.front());
}

TEST_P(ChunkEquivalence, MediumGeneratedStreamNodeByNode) {
  Corpus corpus = generateScaleCorpus(mediumConfig());
  ASSERT_GT(corpus.bytes.size(), 100 * 1024u);
  ScenarioResult reference = runScenario(corpus.bytes, FeedMode::Whole);
  CanonicalTree expected = reference.receiver.store().snapshot();

  RunOptions options;
  options.seed = 99 + static_cast<unsigned>(GetParam());
  ScenarioResult actual = runScenario(corpus.bytes, GetParam(), options);
  TreeDiff diff =
      diffCanonicalTrees(expected, actual.receiver.store().snapshot());
  EXPECT_EQ(diff.missingNodes, 0u) << (diff.details.empty() ? "" : diff.details.front());
  EXPECT_EQ(diff.misattachedNodes, 0u);
  EXPECT_EQ(diff.duplicateNodes, 0u);
  EXPECT_EQ(diff.fieldMismatches, 0u);
  EXPECT_TRUE(compareOutcomes(reference.receiver.outcomes(),
                              actual.receiver.outcomes())
                  .identical());
}

INSTANTIATE_TEST_SUITE_P(
    TenArrivalShapes, ChunkEquivalence, ::testing::ValuesIn(kAllModes),
    [](const ::testing::TestParamInfo<FeedMode>& info) {
      return std::string(toString(info.param));
    });

TEST(ChunkEquivalence, EveryBytePrefixMatchesGate) {
  const std::string bytes = generateMiniStream();
  CanonicalTree oracle = runWholeTree(bytes);
  for (std::size_t r = 0; r <= bytes.size(); ++r) {
    Receiver receiver;
    receiver.feed(bytes.data(), r);  // 前缀一次送入，不调用 finish
    CheckpointReport report;
    verifyCheckpointStore(receiver.store(), oracle, r, report);
    EXPECT_TRUE(report.ok()) << "prefix R=" << r
                             << (report.details.empty() ? "" : " " + report.details.front());
  }
}

TEST(ChunkEquivalence, EveryUtf8InteriorCutOnChineseStream) {
  const std::string bytes = generateMiniStream();
  CanonicalTree oracle = runWholeTree(bytes);
  // 逐一切在每个多字节字符内部（Utf8Split 模式已覆盖全部切点）。
  ScenarioResult actual = runScenario(bytes, FeedMode::Utf8Split);
  EXPECT_TRUE(
      diffCanonicalTrees(oracle, actual.receiver.store().snapshot()).identical());
}

TEST(ChunkEquivalence, RandomCutFuzzSeeds) {
  Corpus corpus = generateScaleCorpus(mediumConfig());
  CanonicalTree oracle = runWholeTree(corpus.bytes);
  std::cout << "fuzz corpus bytes=" << corpus.bytes.size()
            << " rss_after_oracle=" << peakRssMiB() << " MiB\n";
  for (std::uint64_t seed = 1; seed <= 12; ++seed) {
    RunOptions options;
    options.seed = seed * 0xABCDEF1234ULL;
    ScenarioResult actual = runScenario(corpus.bytes, FeedMode::Mixed, options);
    TreeDiff diff =
        diffCanonicalTrees(oracle, actual.receiver.store().snapshot());
    std::cout << "fuzz seed=" << seed << " chunks=" << actual.metrics.chunks
              << " samples=" << actual.metrics.samples.size()
              << " feedCalls=" << actual.metrics.feedCalls
              << " rss=" << peakRssMiB() << " MiB\n";
    EXPECT_TRUE(diff.identical())
        << "seed=" << seed
        << (diff.details.empty() ? "" : " " + diff.details.front());
  }
}

TEST(ChunkEquivalence, ByteModeSharesStatsWithWhole) {
  Corpus corpus = generateScaleCorpus(mediumConfig());
  ScenarioResult whole = runScenario(corpus.bytes, FeedMode::Whole);
  ScenarioResult byteMode = runScenario(corpus.bytes, FeedMode::ByteAtATime);
  EXPECT_EQ(whole.receiver.stats().totalBytes,
            byteMode.receiver.stats().totalBytes);
  EXPECT_EQ(whole.receiver.stats().branchStarts,
            byteMode.receiver.stats().branchStarts);
  EXPECT_EQ(whole.receiver.stats().completeBranches,
            byteMode.receiver.stats().completeBranches);
  EXPECT_EQ(whole.receiver.stats().totalNodes,
            byteMode.receiver.stats().totalNodes);
}
