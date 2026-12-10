#include "gtest/gtest.h"

#include <filesystem>
#include <fstream>
#include <sstream>

#include "birdstream/generator.hpp"
#include "birdstream/runner.hpp"

using namespace birdstream;

namespace {

std::string readFile(const std::string& path) {
  std::ifstream file(path, std::ios::binary);
  std::ostringstream buffer;
  buffer << file.rdbuf();
  return buffer.str();
}

std::string samplePath(const char* name) {
  const char* root = std::getenv("BIRDSTREAM_SAMPLES");
  std::filesystem::path base =
      root ? root : std::filesystem::path(BIRDSTREAM_SOURCE_DIR) / "samples";
  return (base / name).string();
}

const FeedMode kAllModes[] = {
    FeedMode::ByteAtATime,   FeedMode::MarkerSplit,
    FeedMode::Utf8Split,     FeedMode::EscapeSplit,
    FeedMode::FragmentBoundary, FeedMode::Burst,
    FeedMode::Mixed};

class ChunkEquivalence : public ::testing::TestWithParam<FeedMode> {};

TEST_P(ChunkEquivalence, EdgeStreamFieldByField) {
  std::string bytes = generateEdgeStream();
  FeedResult reference = runStream(bytes, FeedMode::Whole);
  FeedResult actual = runStream(bytes, GetParam(), 42);
  std::vector<Mismatch> mismatches = compareRuns(reference, actual);
  EXPECT_TRUE(mismatches.empty()) << mismatches.front().detail;
  EXPECT_EQ(actual.stats.openSlotsAtEof, 0u);
}

TEST_P(ChunkEquivalence, MainSampleFieldByField) {
  std::string bytes = readFile(samplePath("acoustic_events_800k.bs"));
  ASSERT_GT(bytes.size(), 100 * 1024u);
  FeedResult reference = runStream(bytes, FeedMode::Whole);
  FeedResult actual = runStream(bytes, GetParam(), 99);
  std::vector<Mismatch> mismatches = compareRuns(reference, actual);
  EXPECT_TRUE(mismatches.empty())
      << (mismatches.empty() ? "" : mismatches.front().detail);
  EXPECT_EQ(reference.records.size(), actual.records.size());
}

INSTANTIATE_TEST_SUITE_P(
    SixFeedShapes, ChunkEquivalence, ::testing::ValuesIn(kAllModes),
    [](const ::testing::TestParamInfo<FeedMode>& info) {
      return toString(info.param);
    });

TEST(ChunkEquivalence, EveryUtf8AndEscapeCutPoint) {
  std::string bytes = generateEdgeStream();
  FeedResult reference = runStream(bytes, FeedMode::Whole);
  for (FeedMode mode :
       {FeedMode::Utf8Split, FeedMode::EscapeSplit, FeedMode::MarkerSplit,
        FeedMode::FragmentBoundary}) {
    FeedResult actual = runStream(bytes, mode);
    EXPECT_TRUE(compareRuns(reference, actual).empty()) << toString(mode);
  }
}

TEST(ChunkEquivalence, RandomCutPointsFuzz) {
  std::string bytes = readFile(samplePath("acoustic_events_800k.bs"));
  FeedResult reference = runStream(bytes, FeedMode::Whole);
  for (std::uint64_t seed = 1; seed <= 20; ++seed) {
    FeedResult actual = runStream(bytes, FeedMode::Mixed, seed * 0xABCDEF);
    std::vector<Mismatch> mismatches = compareRuns(reference, actual);
    EXPECT_TRUE(mismatches.empty())
        << "seed " << seed << " "
        << (mismatches.empty() ? "" : mismatches.front().detail);
  }
}

TEST(ChunkEquivalence, SingleByteAndWholeShareStats) {
  std::string bytes = generateEdgeStream();
  FeedResult whole = runStream(bytes, FeedMode::Whole);
  FeedResult byteMode = runStream(bytes, FeedMode::ByteAtATime);
  EXPECT_EQ(whole.stats.totalBytes, byteMode.stats.totalBytes);
  EXPECT_EQ(whole.stats.totalCalls, byteMode.stats.totalCalls);
  EXPECT_EQ(whole.stats.totalFragments, byteMode.stats.totalFragments);
  EXPECT_EQ(whole.stats.writableCalls, byteMode.stats.writableCalls);
  EXPECT_EQ(whole.stats.resendCalls, byteMode.stats.resendCalls);
}

}  // namespace
