#include <gtest/gtest.h>

#include <algorithm>
#include <iostream>
#include <vector>

#include "chessstream/generator.hpp"
#include "chessstream/runner.hpp"

using namespace chessstream;

namespace {

GenConfig perfConfig() {
  GenConfig config;
  config.seed = 8675309;
  config.branchCount = 240;
  config.minNodes = 20;
  config.maxNodes = 40;
  return config;
}

}  // namespace

TEST(Performance, MediumBatchThroughputAndLatency) {
  Corpus corpus = generateScaleCorpus(perfConfig());
  ASSERT_GT(corpus.bytes.size(), 500 * 1024u);

  for (FeedMode mode : {FeedMode::Whole, FeedMode::SmallBlocks,
                         FeedMode::Batch64, FeedMode::Burst}) {
    ScenarioResult result = runScenario(corpus.bytes, mode);
    double p95Wait = result.metrics.percentileCompleteWaitMs(0.95);
    double p95Work = result.metrics.percentileCompleteWorkMs(0.95);
    std::cout << "[perf] mode=" << toString(mode)
              << " bytes=" << corpus.bytes.size()
              << " tput=" << result.metrics.throughputMiBps
              << " MiB/s p95_wait=" << p95Wait
              << " ms p95_work=" << p95Work << " ms rss=" << peakRssMiB()
              << " MiB\n";
    // Conservative sanity bounds for the unit suite; the strict 24-32 MiB
    // gates are enforced by the full_acceptance ctest / chess_acceptance.
    EXPECT_GE(result.metrics.throughputMiBps, 4.0) << toString(mode);
    EXPECT_LE(p95Work, 120.0) << toString(mode);
    EXPECT_LE(peakRssMiB(), 384L);
  }
}

TEST(Performance, ByteAtATimeMediumCompletesAndStaysFastEnough) {
  GenConfig config = perfConfig();
  config.branchCount = 40;
  Corpus corpus = generateScaleCorpus(config);
  ScenarioResult result = runScenario(corpus.bytes, FeedMode::ByteAtATime);
  EXPECT_EQ(result.receiver.store().nodeCount(),
            result.receiver.stats().totalNodes);
  EXPECT_LT(result.metrics.processMs, 30000.0);
  EXPECT_LE(peakRssMiB(), 384L);
}
