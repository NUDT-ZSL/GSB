// Repeatable benchmark driver for the GSB frame-stream query kernels.
//
// For one (tier, implementation) process it:
//   1. reads frames.bin + keys.txt (same inputs for fast and baseline);
//   2. builds the kernel (one-time ingestion/index cost is reported separately);
//   3. runs warmup rounds;
//   4. times every single Query() and CategorySummary() call individually and
//      runs R full key-sweep rounds, recording total wall time and the number
//      of materialized attribution records;
//   5. writes a seq-ordered query-path TSV dump for independent verification;
//   6. reports throughput, latency percentiles (p50/p95/max/min/mean) and
//      peak resident set (VmHWM) as JSON.
//
// Each invocation measures ONE implementation in its own process so VmHWM is
// attributable. The Python orchestrator runs the matrix and evaluates gates.
#include <algorithm>
#include <cmath>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <ctime>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <cstdio>
#include <memory>
#include <numeric>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

#include "gsb/attribution.hpp"
#include "gsb/baseline_kernel.hpp"
#include "gsb/frame_kernel.hpp"

using namespace gsb;

namespace {

int64_t NowNs() {
  return std::chrono::duration_cast<std::chrono::nanoseconds>(
             std::chrono::steady_clock::now().time_since_epoch())
      .count();
}

struct LatencyStats {
  int64_t min_ns = 0;
  int64_t p50_ns = 0;
  int64_t p95_ns = 0;
  int64_t max_ns = 0;
  double mean_ns = 0.0;
  size_t samples = 0;
};

LatencyStats ComputeStats(std::vector<int64_t> samples) {
  LatencyStats stats;
  stats.samples = samples.size();
  if (samples.empty()) return stats;
  std::sort(samples.begin(), samples.end());
  stats.min_ns = samples.front();
  stats.max_ns = samples.back();
  const double sum = std::accumulate(samples.begin(), samples.end(), 0.0);
  stats.mean_ns = sum / static_cast<double>(samples.size());
  auto nearest_rank = [&](double p) -> int64_t {
    const size_t idx =
        static_cast<size_t>(std::ceil(p * static_cast<double>(samples.size()))) - 1;
    return samples[std::min(idx, samples.size() - 1)];
  };
  stats.p50_ns = nearest_rank(0.50);
  stats.p95_ns = nearest_rank(0.95);
  return stats;
}

std::string JsonEscape(const std::string& s) {
  std::string out;
  out.reserve(s.size() + 8);
  for (char c : s) {
    switch (c) {
      case '"': out += "\\\""; break;
      case '\\': out += "\\\\"; break;
      case '\n': out += "\\n"; break;
      case '\r': out += "\\r"; break;
      case '\t': out += "\\t"; break;
      default:
        if (static_cast<unsigned char>(c) < 0x20) {
          char buf[8];
          std::snprintf(buf, sizeof(buf), "\\u%04x", c);
          out += buf;
        } else {
          out.push_back(c);
        }
    }
  }
  return out;
}

std::string NowIso() {
  std::time_t now = std::time(nullptr);
  std::tm tm{};
  gmtime_r(&now, &tm);
  char buf[32];
  std::strftime(buf, sizeof(buf), "%Y-%m-%dT%H:%M:%SZ", &tm);
  return buf;
}

struct Args {
  std::string impl;
  std::string dir;
  std::string out;
  std::string dump;
  std::string label;
  int rounds = 5;
  int warmup = 2;
};

bool ParseArgs(int argc, char** argv, Args& args) {
  for (int i = 1; i < argc; ++i) {
    const std::string flag = argv[i];
    auto value = [&]() -> std::string {
      if (i + 1 >= argc) throw std::runtime_error("missing value for " + flag);
      return argv[++i];
    };
    if (flag == "--impl") args.impl = value();
    else if (flag == "--dir") args.dir = value();
    else if (flag == "--out") args.out = value();
    else if (flag == "--dump") args.dump = value();
    else if (flag == "--label") args.label = value();
    else if (flag == "--rounds") args.rounds = std::stoi(value());
    else if (flag == "--warmup") args.warmup = std::stoi(value());
    else if (flag == "--help" || flag == "-h") {
      std::cerr << "usage: gsb-bench --impl fast|baseline --dir DIR --out "
                   "result.json [--dump dump.tsv] [--label L] "
                   "[--rounds R] [--warmup W]\n";
      return false;
    } else {
      throw std::runtime_error("unknown argument: " + flag);
    }
  }
  if (args.impl != "fast" && args.impl != "baseline")
    throw std::runtime_error("--impl must be fast or baseline");
  if (args.dir.empty() || args.out.empty())
    throw std::runtime_error("--dir and --out are required");
  if (args.rounds < 1 || args.warmup < 0)
    throw std::runtime_error("bad rounds/warmup");
  return true;
}

void WriteLatencyJson(std::ofstream& out, const char* name, const LatencyStats& s) {
  out << "    \"" << name << "\": {\"samples\": " << s.samples
      << ", \"min_ns\": " << s.min_ns << ", \"p50_ns\": " << s.p50_ns
      << ", \"p95_ns\": " << s.p95_ns << ", \"max_ns\": " << s.max_ns
      << ", \"mean_ns\": " << std::fixed << std::setprecision(1) << s.mean_ns
      << std::defaultfloat << "}\n";
}

}  // namespace

int main(int argc, char** argv) {
  try {
    Args args;
    if (!ParseArgs(argc, argv, args)) return 0;

    const std::string bin_path = args.dir + "/frames.bin";
    const std::string keys_path = args.dir + "/keys.txt";

    const int64_t read_start = NowNs();
    std::vector<uint8_t> bytes = ReadFileBytes(bin_path);
    const int64_t read_ns = NowNs() - read_start;
    const auto keys = ReadKeysFile(keys_path);

    std::unique_ptr<IQueryKernel> kernel;
    const int64_t build_start = NowNs();
    if (args.impl == "fast") {
      auto fast = std::make_unique<FastFrameKernel>();
      fast->LoadBlock(std::move(bytes));
      kernel = std::move(fast);
    } else {
      auto baseline = std::make_unique<BaselineFrameKernel>();
      baseline->LoadBlock(std::move(bytes));
      kernel = std::move(baseline);
    }
    const int64_t build_ns = NowNs() - build_start;
    const uint64_t frame_count = kernel->frame_count();

    auto sweep = [&](uint64_t& produced, uint64_t& sink) {
      for (const auto& [category, batch] : keys) {
        std::vector<AttributionRecord> records = kernel->Query(category, batch);
        produced += records.size();
        for (const AttributionRecord& r : records) sink ^= (uint64_t)r.seq + 1;
      }
      std::vector<CategorySummary> summary = kernel->CategorySummaries();
      sink += summary.size();
    };

    uint64_t sink = 0;
    uint64_t warm_produced = 0;
    for (int w = 0; w < args.warmup; ++w) sweep(warm_produced, sink);

    std::vector<int64_t> query_latencies;
    std::vector<int64_t> summary_latencies;
    query_latencies.reserve(static_cast<size_t>(args.rounds) * keys.size());
    summary_latencies.reserve(static_cast<size_t>(args.rounds));

    uint64_t produced_records = 0;
    const int64_t wall_start = NowNs();
    for (int r = 0; r < args.rounds; ++r) {
      for (const auto& [category, batch] : keys) {
        const int64_t t0 = NowNs();
        std::vector<AttributionRecord> records = kernel->Query(category, batch);
        const int64_t t1 = NowNs();
        query_latencies.push_back(t1 - t0);
        produced_records += records.size();
        for (const AttributionRecord& record : records) sink ^= (uint64_t)record.seq * 131 + 7;
      }
      const int64_t s0 = NowNs();
      std::vector<CategorySummary> summary = kernel->CategorySummaries();
      const int64_t s1 = NowNs();
      summary_latencies.push_back(s1 - s0);
      sink += summary.size();
    }
    const int64_t wall_ns = NowNs() - wall_start;

    const LatencyStats qstats = ComputeStats(std::move(query_latencies));
    const LatencyStats sstats = ComputeStats(std::move(summary_latencies));

    // Peak RSS attributable to the measured query/summary workload itself:
    // read before the optional verification dump, so memory gates compare the
    // kernel under identical work regardless of dump flags.
    const int64_t workload_rss_kb = ReadPeakRssKb();

    std::string dump_checksum;
    uint64_t dump_records = 0;
    if (!args.dump.empty()) {
      std::vector<AttributionRecord> all = CollectQueryRecords(*kernel, keys);
      std::sort(all.begin(), all.end(),
                [](const AttributionRecord& a, const AttributionRecord& b) {
                  return a.seq < b.seq;
                });
      CanonicalChecksum checksum;
      for (const AttributionRecord& record : all) checksum.UpdateRecord(record);
      dump_checksum = checksum.Hex();
      dump_records = all.size();
      WriteAttributionTsv(args.dump, std::move(all));
    }

    const int64_t peak_rss_kb = ReadPeakRssKb();  // process lifetime high-water
    const double wall_s = static_cast<double>(wall_ns) / 1e9;
    const double throughput_records_per_s =
        wall_s > 0 ? static_cast<double>(produced_records) / wall_s : 0.0;
    const double query_calls_per_s =
        wall_s > 0 ? static_cast<double>(qstats.samples) / wall_s : 0.0;

    std::ofstream out(args.out, std::ios::binary | std::ios::trunc);
    if (!out) throw std::runtime_error("cannot write result JSON: " + args.out);
    out << "{\n";
    out << "  \"label\": \"" << JsonEscape(args.label.empty() ? args.impl : args.label) << "\",\n";
    out << "  \"impl\": \"" << args.impl << "\",\n";
    out << "  \"tier_dir\": \"" << JsonEscape(args.dir) << "\",\n";
    out << "  \"measured_at_utc\": \"" << NowIso() << "\",\n";
    out << "  \"compiler\": \"" << JsonEscape(__VERSION__) << "\",\n";
    out << "  \"cpu_count\": " << std::thread::hardware_concurrency() << ",\n";
    out << "  \"frames\": " << frame_count << ",\n";
    out << "  \"query_keys\": " << keys.size() << ",\n";
    out << "  \"rounds\": " << args.rounds << ",\n";
    out << "  \"warmup\": " << args.warmup << ",\n";
    out << "  \"read_ns\": " << read_ns << ",\n";
    out << "  \"build_ns\": " << build_ns << ",\n";
    out << "  \"wall_ns\": " << wall_ns << ",\n";
    out << "  \"produced_records\": " << produced_records << ",\n";
    out << "  \"sink\": " << sink << ",\n";
    out << "  \"throughput_attributed_records_per_s\": " << std::fixed
        << std::setprecision(2) << throughput_records_per_s << std::defaultfloat << ",\n";
    out << "  \"query_calls_per_s\": " << std::fixed << std::setprecision(2)
        << query_calls_per_s << std::defaultfloat << ",\n";
    WriteLatencyJson(out, "query_latency_ns", qstats);
    out << ",\n";
    WriteLatencyJson(out, "summary_latency_ns", sstats);
    out << ",\n";
    out << "  \"workload_peak_rss_kb\": " << workload_rss_kb << ",\n";
    out << "  \"peak_rss_kb\": " << peak_rss_kb << ",\n";
    out << "  \"dump\": {\"path\": \"" << JsonEscape(args.dump) << "\", "
           "\"records\": " << dump_records << ", \"checksum_fnv1a\": \""
        << dump_checksum << "\"}\n";
    out << "}\n";
    out.close();

    std::cout << "BENCH_OK label=" << (args.label.empty() ? args.impl : args.label)
              << " impl=" << args.impl << " frames=" << frame_count
              << " keys=" << keys.size() << " rounds=" << args.rounds
              << " throughput=" << std::fixed << std::setprecision(1)
              << throughput_records_per_s << " rec/s"
              << " qp95=" << qstats.p95_ns << "ns qmax=" << qstats.max_ns
              << "ns workload_rss=" << workload_rss_kb << "KB"
              << " process_rss_hwm=" << peak_rss_kb << "KB checksum=" << dump_checksum << '\n';
    return 0;
  } catch (const std::exception& e) {
    std::cerr << "gsb-bench failed: " << e.what() << '\n';
    return 1;
  }
}
