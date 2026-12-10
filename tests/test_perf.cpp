#include "gtest/gtest.h"

#include <algorithm>
#include <random>
#include <sys/resource.h>
#include <vector>

#include "birdstream/generator.hpp"
#include "birdstream/runner.hpp"
#include "birdstream/sinks.hpp"

using namespace birdstream;

namespace {

double percentile(std::vector<double> values, double quantile) {
  std::sort(values.begin(), values.end());
  if (values.empty()) return 0.0;
  std::size_t index = static_cast<std::size_t>(
      quantile * static_cast<double>(values.size() - 1) + 0.5);
  return values[std::min(index, values.size() - 1)];
}

long peakRssMiB() {
  rusage usage{};
  getrusage(RUSAGE_SELF, &usage);
  return usage.ru_maxrss / 1024;
}

}  // namespace

TEST(Performance, ThroughputAndLatencyMixedFeeding) {
  GenConfig config;
  config.targetBytes = 2 * 1024 * 1024;
  std::string bytes = generateStream(config);

  for (FeedMode mode : {FeedMode::Mixed, FeedMode::ByteAtATime,
                        FeedMode::Burst}) {
    FeedResult result = runStream(bytes, mode, 0x55AA);
    double p95Ms = percentile(result.confirmationLatencyUs, 0.95) / 1000.0;
    double maxMs = result.confirmationLatencyUs.empty()
                       ? 0.0
                       : *std::max_element(result.confirmationLatencyUs.begin(),
                                           result.confirmationLatencyUs.end()) /
                             1000.0;
    EXPECT_GE(result.throughputMiBs(), 6.0) << toString(mode);
    EXPECT_LE(p95Ms, 5.0) << toString(mode);
    EXPECT_LE(maxMs, 25.0) << toString(mode);
  }
}

TEST(Performance, StreamingMemoryBoundedAtFourTimesLoad) {
  // 预热一轮，让分配器竞技场与文件缓冲区进入稳态后再测量。
  {
    GenConfig warm;
    warm.targetBytes = 128 * 1024;
    std::string warmBytes = generateStream(warm);
    StreamParser parser([](const CallRecord&) {});
    parser.feed(warmBytes);
    parser.finish();
  }
  long firstPeak = 0;
  long fourthPeak = 0;
  for (int factor : {1, 4}) {
    GenConfig config;
    config.targetBytes = 256 * 1024 * static_cast<std::size_t>(factor);
    std::string bytes = generateStream(config);
    std::string path =
        std::string(BIRDSTREAM_SOURCE_DIR) +
        "/.tmp/birdstream_perf_" + std::to_string(factor) + ".jsonl";
    {
      JsonlAuditSink sink(path);
      StreamParser parser([&sink](const CallRecord& record) { sink(record); });
      std::mt19937 rng(1234);
      std::size_t pos = 0;
      while (pos < bytes.size()) {
        std::size_t step =
            1 + rng() % std::min<std::size_t>(96 * 1024, bytes.size() - pos);
        parser.feed(bytes.data() + pos, step);
        pos += step;
      }
      parser.finish();
    }
    long peak = peakRssMiB();
    if (factor == 1) firstPeak = peak;
    if (factor == 4) fourthPeak = peak;
  }
  EXPECT_LT(fourthPeak, 256);
  long delta = fourthPeak - firstPeak;
  double growth = 100.0 * static_cast<double>(std::max(0L, delta)) /
                  static_cast<double>(std::max(1L, firstPeak));
  EXPECT_LE(growth, 30.0) << "rss growth percent=" << growth;
}
