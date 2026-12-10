#include <algorithm>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <sys/resource.h>
#include <vector>

#include "birdstream/generator.hpp"
#include "birdstream/runner.hpp"
#include "birdstream/sinks.hpp"

using namespace birdstream;

namespace {

long peakRssMiB() {
  rusage usage{};
  getrusage(RUSAGE_SELF, &usage);
  return usage.ru_maxrss / 1024;  // Linux ru_maxrss 单位 KB
}

double percentile(std::vector<double> values, double quantile) {
  if (values.empty()) return 0.0;
  std::sort(values.begin(), values.end());
  std::size_t index = static_cast<std::size_t>(
      quantile * static_cast<double>(values.size() - 1) + 0.5);
  return values[std::min(index, values.size() - 1)];
}

struct NullSink {
  void operator()(const CallRecord&) {}
};

void memoryProbe(std::size_t baseBytes) {
  std::cout << "\n[memory] kernel streaming sink (spool via JsonlAuditSink)\n";
  std::filesystem::create_directories(".tmp");
  long baseline = peakRssMiB();
  long prevPeak = 0;
  for (int factor = 1; factor <= 4; factor *= 2) {
    GenConfig config;
    config.targetBytes = baseBytes * static_cast<std::size_t>(factor);
    std::string stream = generateStream(config);
    std::string path =
        ".tmp/birdstream_mem_" + std::to_string(factor) + ".jsonl";
    {
      JsonlAuditSink sink(path);
      StreamParser parser([&sink](const CallRecord& record) { sink(record); });
      std::size_t pos = 0;
      while (pos < stream.size()) {
        std::size_t step = std::min<std::size_t>(64 * 1024, stream.size() - pos);
        parser.feed(stream.data() + pos, step);
        pos += step;
      }
      parser.finish();
    }
    long peak = peakRssMiB();
    std::cout << "  factor=" << factor << " stream_MiB="
              << stream.size() / (1024 * 1024) << " peak_rss_MiB=" << peak
              << '\n';
    if (factor == 1) prevPeak = peak;
    if (factor == 4 && prevPeak > 0) {
      double growth = 100.0 * static_cast<double>(peak - baseline) /
                      static_cast<double>(prevPeak - baseline + 1);
      std::cout << "  rss_growth_1x_to_4x_percent=" << growth << '\n';
    }
  }
}

}  // namespace

int main() {
  GenConfig config;
  config.targetBytes = 4 * 1024 * 1024;
  std::string stream = generateStream(config);
  std::cout << "benchmark stream bytes=" << stream.size() << '\n';

  const FeedMode modes[] = {FeedMode::ByteAtATime, FeedMode::Burst,
                            FeedMode::Mixed, FeedMode::MarkerSplit,
                            FeedMode::Utf8Split, FeedMode::EscapeSplit,
                            FeedMode::FragmentBoundary, FeedMode::Whole};
  for (FeedMode mode : modes) {
    FeedResult result = runStream(stream, mode);
    double p95Ms = percentile(result.confirmationLatencyUs, 0.95) / 1000.0;
    double maxMs = result.confirmationLatencyUs.empty()
                       ? 0.0
                       : *std::max_element(result.confirmationLatencyUs.begin(),
                                           result.confirmationLatencyUs.end()) /
                             1000.0;
    std::printf("mode=%-17s throughput=%8.2f MiB/s  p95=%.4f ms  max=%.4f ms\n",
                toString(mode), result.throughputMiBs(), p95Ms, maxMs);
  }
  memoryProbe(512 * 1024);
  std::cout << "\npeak rss at exit: " << peakRssMiB() << " MiB (limit 256 MiB)\n";
  return 0;
}
