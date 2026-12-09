#include "ocean/checks.hpp"

#include "ocean/reference.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <numeric>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace ocean {
namespace {

uint64_t nowNs() {
  return static_cast<uint64_t>(
      std::chrono::duration_cast<std::chrono::nanoseconds>(
          std::chrono::steady_clock::now().time_since_epoch())
          .count());
}

uint64_t medianU64(std::vector<uint64_t> values) {
  if (values.empty()) return 0;
  std::sort(values.begin(), values.end());
  return values[(values.size() - 1) / 2];
}

uint64_t percentileNearestRank(std::vector<uint64_t>& samples, double fraction) {
  if (samples.empty()) return 0;
  std::size_t index = static_cast<std::size_t>(std::ceil(fraction * static_cast<double>(samples.size())));
  if (index == 0) index = 1;
  --index;
  std::nth_element(samples.begin(), samples.begin() + static_cast<std::ptrdiff_t>(index),
                   samples.end());
  return samples[index];
}

std::string jsonArray(const std::vector<uint64_t>& values) {
  std::string out = "[";
  for (std::size_t i = 0; i < values.size(); ++i) {
    if (i) out.push_back(',');
    out += std::to_string(values[i]);
  }
  out.push_back(']');
  return out;
}

struct LatencyMeasurement {
  uint64_t chunks = 0;
  uint64_t records = 0;
  uint64_t p99_ns = 0;
  uint64_t max_ns = 0;
  uint64_t sum_ns = 0;
};

std::vector<uint64_t> measureKernelThroughputRuns(const std::string& source, ChunkMode mode,
                                                  uint64_t seed, uint64_t repeat_count) {
  std::vector<uint64_t> runs;
  for (uint64_t run = 0; run < repeat_count + 1; ++run) {
    ChunkScheduler scheduler(mode, source.size(), seed);
    std::istringstream peek_stream(source);
    CountingSink sink;
    StreamingAttributor kernel(sink);
    uint64_t position = 0;
    uint64_t start = nowNs();
    while (position < source.size()) {
      std::istream* peek = nullptr;
      if (mode == ChunkMode::Utf8Break) {
        peek_stream.seekg(static_cast<std::streamoff>(position));
        peek = &peek_stream;
      }
      std::size_t length = scheduler.nextLength(position, peek);
      if (length == 0) break;
      kernel.feed(source.data() + position, length);
      position += length;
    }
    kernel.finish();
    uint64_t end = nowNs();
    if (run != 0) runs.push_back(end - start);
  }
  return runs;
}

LatencyMeasurement measureLatency(const std::string& source, ChunkMode mode, uint64_t seed) {
  ChunkScheduler scheduler(mode, source.size(), seed);
  std::istringstream peek_stream(source);

  CountingSink sink;
  StreamingAttributor kernel(sink);
  std::vector<uint64_t> samples;
  if (mode == ChunkMode::Byte) samples.reserve(static_cast<std::size_t>(scheduler.totalBytes()));

  std::string chunk;
  uint64_t position = 0;
  while (position < scheduler.totalBytes()) {
    std::istream* peek = nullptr;
    if (mode == ChunkMode::Utf8Break) {
      peek_stream.seekg(static_cast<std::streamoff>(position));
      peek = &peek_stream;
    }
    std::size_t length = scheduler.nextLength(position, peek);
    if (length == 0) break;
    chunk.assign(source.data() + position, length);
    std::uint64_t start = nowNs();
    kernel.feed(chunk.data(), length);
    std::uint64_t end = nowNs();
    uint64_t elapsed = end - start;
    samples.push_back(elapsed);
    position += length;
  }
  kernel.finish();

  LatencyMeasurement measurement;
  measurement.chunks = samples.size();
  measurement.records = sink.records;
  measurement.sum_ns = std::accumulate(samples.begin(), samples.end(), uint64_t{0});
  measurement.max_ns = samples.empty() ? 0 : *std::max_element(samples.begin(), samples.end());
  measurement.p99_ns = percentileNearestRank(samples, 0.99);
  return measurement;
}

struct ModeBenchmark {
  ChunkMode mode;
  std::vector<uint64_t> throughput_wall_ns;
  uint64_t median_wall_ns = 0;
  uint64_t chunks = 0;
  uint64_t records = 0;
  uint64_t p99_chunk_ns = 0;
  uint64_t max_chunk_ns = 0;
  uint64_t latency_samples = 0;
  std::vector<uint64_t> p99_runs_ns;
};

}  // namespace

int runBench(const std::string& input_path, const std::string& tier,
             const std::string& output_path, uint64_t repeat_count, uint64_t seed) {
  if (input_path.empty() || output_path.empty()) {
    std::cerr << "bench requires --input and --out\n";
    return 2;
  }
  if (repeat_count == 0) repeat_count = 1;
  const uint64_t file_bytes = static_cast<uint64_t>(std::filesystem::file_size(input_path));
  const std::string benchmark_source = readFileBinary(input_path);

  // Independent whole-read + one-pass reference. One warmup avoids page/cache noise.
  std::vector<uint64_t> reference_total_ns;
  std::vector<uint64_t> reference_doc_avg_ns;
  for (uint64_t run = 0; run < repeat_count + 1; ++run) {
    uint64_t read_start = nowNs();
    std::string data = readFileBinary(input_path);
    uint64_t read_end = nowNs();
    uint64_t parse_start = nowNs();
    ReferenceResult truth = parseWholeStream(data);
    uint64_t parse_end = nowNs();
    uint64_t parse_ns = parse_end - parse_start;
    uint64_t read_ns = read_end - read_start;
    if (run != 0) {
      reference_total_ns.push_back(read_ns + parse_ns);
      uint64_t sum_doc = std::accumulate(truth.document_parse_ns.begin(),
                                         truth.document_parse_ns.end(), uint64_t{0});
      reference_doc_avg_ns.push_back(truth.document_parse_ns.empty()
                                         ? 0
                                         : sum_doc / truth.document_parse_ns.size());
    }
  }

  const ChunkMode modes[] = {ChunkMode::Byte, ChunkMode::HalfLabel,
                             ChunkMode::Utf8Break, ChunkMode::BurstLarge};
  std::vector<ModeBenchmark> mode_results;
  for (ChunkMode mode : modes) {
    ModeBenchmark result;
    result.mode = mode;

    result.throughput_wall_ns =
        measureKernelThroughputRuns(benchmark_source, mode, seed, repeat_count);
    result.median_wall_ns = medianU64(result.throughput_wall_ns);
    std::vector<uint64_t> p99_runs;
    uint64_t max_seen = 0;
    uint64_t samples_last = 0;
    uint64_t records_last = 0;
    for (int latency_run = 0; latency_run < 3; ++latency_run) {
      LatencyMeasurement latency = measureLatency(benchmark_source, mode, seed);
      p99_runs.push_back(latency.p99_ns);
      max_seen = std::max(max_seen, latency.max_ns);
      samples_last = latency.chunks;
      records_last = latency.records;
    }
    result.chunks = samples_last;
    result.records = records_last;
    result.p99_runs_ns = p99_runs;
    result.p99_chunk_ns = medianU64(p99_runs);
    result.max_chunk_ns = max_seen;
    result.latency_samples = samples_last;
    mode_results.push_back(std::move(result));
    std::cout << "bench " << tier << ' ' << chunkModeName(mode)
              << " median_wall_ms=" << result.median_wall_ns / 1'000'000
              << " p99_us=" << result.p99_chunk_ns / 1'000
              << " rss_kb=" << peakRssKb() << '\n';
  }

  std::ostringstream out;
  out << "{\n"
      << "  \"schema\": \"ocean-attribution-bench/v1\",\n"
      << "  \"tier\": " << jsonQuote(tier) << ",\n"
      << "  \"input\": " << jsonQuote(input_path) << ",\n"
      << "  \"input_bytes\": " << file_bytes << ",\n"
      << "  \"seed\": " << seed << ",\n"
      << "  \"repeat_count\": " << repeat_count << ",\n"
      << "  \"reference\": {\n"
      << "    \"total_ns_runs\": " << jsonArray(reference_total_ns) << ",\n"
      << "    \"median_total_ns\": " << medianU64(reference_total_ns) << ",\n"
      << "    \"document_block_avg_ns_runs\": " << jsonArray(reference_doc_avg_ns) << ",\n"
      << "    \"median_document_block_avg_ns\": " << medianU64(reference_doc_avg_ns) << "\n"
      << "  },\n"
      << "  \"modes\": [\n";
  for (std::size_t i = 0; i < mode_results.size(); ++i) {
    const ModeBenchmark& m = mode_results[i];
    out << "    {\n"
        << "      \"mode\": " << jsonQuote(chunkModeName(m.mode)) << ",\n"
        << "      \"kernel_feed_wall_ns_runs\": " << jsonArray(m.throughput_wall_ns) << ",\n"
        << "      \"median_kernel_feed_ns\": " << m.median_wall_ns << ",\n"
        << "      \"chunks\": " << m.chunks << ",\n"
        << "      \"records\": " << m.records << ",\n"
        << "      \"p99_chunk_ns\": " << m.p99_chunk_ns << ",\n"
        << "      \"p99_runs_ns\": " << jsonArray(m.p99_runs_ns) << ",\n"
        << "      \"max_chunk_ns\": " << m.max_chunk_ns << ",\n"
        << "      \"latency_samples\": " << m.latency_samples << "\n"
        << "    }";
    if (i + 1 != mode_results.size()) out << ',';
    out << '\n';
  }
  out << "  ]\n}\n";
  writeFileBinary(output_path, out.str());
  return 0;
}

}  // namespace ocean
