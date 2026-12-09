#include "chunk_plan.hpp"
#include "facility_kernel/facility_kernel.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

#include <sys/resource.h>
#include <unistd.h>

namespace {

using fkplan::ChunkPlan;
using fkplan::ChunkRange;

constexpr uint64_t kLatencyBinNs = 100;
constexpr size_t kLatencyBins = 200001; // 0..20 ms in 100 ns bins

uint64_t now_ns() {
  timespec ts{};
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return static_cast<uint64_t>(ts.tv_sec) * 1000000000ULL +
         static_cast<uint64_t>(ts.tv_nsec);
}

std::string read_file(const std::string &path) {
  std::ifstream input(path, std::ios::binary);
  if (!input) {
    throw std::runtime_error("cannot read " + path);
  }
  std::ostringstream buffer;
  buffer << input.rdbuf();
  return buffer.str();
}

void write_file(const std::string &path, const std::string &contents) {
  std::filesystem::path file_path(path);
  if (file_path.has_parent_path()) {
    std::filesystem::create_directories(file_path.parent_path());
  }
  std::ofstream output(path, std::ios::binary | std::ios::trunc);
  if (!output) {
    throw std::runtime_error("cannot write " + path);
  }
  output.write(contents.data(), static_cast<std::streamsize>(contents.size()));
  if (!output) {
    throw std::runtime_error("write failed " + path);
  }
}

std::string json_quote(const std::string &value) {
  std::string result;
  result.reserve(value.size() + 2);
  result.push_back('"');
  for (unsigned char byte : value) {
    if (byte == '"') result += "\\\"";
    else if (byte == '\\') result += "\\\\";
    else if (byte == '\n') result += "\\n";
    else if (byte == '\r') result += "\\r";
    else if (byte == '\t') result += "\\t";
    else result.push_back(static_cast<char>(byte));
  }
  result.push_back('"');
  return result;
}

double round6(double value) { return std::round(value * 1000000.0) / 1000000.0; }

std::string number(double value) {
  char buffer[32];
  std::snprintf(buffer, sizeof(buffer), "%.6f", value);
  return buffer;
}

uint64_t fnv1a_64(const char *data, size_t length) {
  uint64_t hash = 0xcbf29ce484222325ULL;
  for (size_t i = 0; i < length; ++i) {
    hash ^= static_cast<unsigned char>(data[i]);
    hash *= 0x100000001b3ULL;
  }
  return hash;
}

class LatencyHistogram {
public:
  void record(uint64_t latency_ns) {
    ++count_;
    sum_ns_ += latency_ns;
    min_ns_ = std::min(min_ns_, latency_ns);
    max_ns_ = std::max(max_ns_, latency_ns);
    size_t bin = static_cast<size_t>(latency_ns / kLatencyBinNs);
    if (bin >= bins_.size()) {
      bin = bins_.size() - 1;
      ++overflow_count_;
    }
    ++bins_[bin];
  }

  uint64_t percentile(double percentile) const {
    if (count_ == 0) return 0;
    const uint64_t target = std::max<uint64_t>(1,
        static_cast<uint64_t>(std::ceil(static_cast<double>(count_) * percentile)));
    uint64_t cumulative = 0;
    for (size_t i = 0; i < bins_.size(); ++i) {
      cumulative += bins_[i];
      if (cumulative >= target) {
        return static_cast<uint64_t>(i + 1) * kLatencyBinNs;
      }
    }
    return max_ns_;
  }

  uint64_t count() const { return count_; }
  uint64_t min_ns() const { return min_ns_ == UINT64_MAX ? 0 : min_ns_; }
  uint64_t max_ns() const { return max_ns_; }
  uint64_t mean_ns() const { return count_ ? sum_ns_ / count_ : 0; }
  uint64_t overflow_count() const { return overflow_count_; }

private:
  std::vector<uint32_t> bins_ = std::vector<uint32_t>(kLatencyBins, 0);
  uint64_t count_ = 0;
  uint64_t sum_ns_ = 0;
  uint64_t min_ns_ = UINT64_MAX;
  uint64_t max_ns_ = 0;
  uint64_t overflow_count_ = 0;
};

struct IterationResult {
  double elapsed_seconds = 0;
  double throughput_mbps = 0;
  uint64_t output_hash = 0;
  uint64_t create_ns = 0;
  uint64_t feed_ns = 0;
  uint64_t finish_ns = 0;
};

struct SchemeReport {
  std::string scale;
  std::string scheme;
  std::string stream_path;
  std::string plan_path;
  uint64_t seed = 20261209;
  uint64_t input_bytes = 0;
  uint64_t chunk_count = 0;
  uint32_t plan_mode = 0;
  uint64_t fixed_size = 0;
  std::vector<IterationResult> iterations;
  double median_mbps = 0;
  double min_mbps = 0;
  double best_mbps = 0;
  double feed_median_mbps = 0;
  double feed_min_mbps = 0;
  double feed_best_mbps = 0;
  LatencyHistogram latency;
  int64_t peak_rss_kb = 0;
  int64_t current_rss_kb = 0;
  std::string kernel_output_path;
};

int64_t read_vm_status_kb(const char *key) {
  std::ifstream status("/proc/self/status");
  std::string line;
  while (std::getline(status, line)) {
    if (line.rfind(key, 0) == 0) {
      const char *colon = std::strchr(line.c_str(), ':');
      if (colon == nullptr) return 0;
      return std::strtoll(colon + 1, nullptr, 10);
    }
  }
  return 0;
}

void check_status(fk_status status, const std::string &context) {
  if (status != FK_OK) {
    throw std::runtime_error(context + ": " + fk_status_string(status));
  }
}

void feed_plan(fk_session *session, const std::string &input,
               const ChunkPlan &plan) {
  fkplan::for_each_chunk(plan, [&](const ChunkRange &range) {
    if (range.offset + range.length > input.size()) {
      throw std::runtime_error("chunk range exceeds input");
    }
    check_status(fk_session_feed(
        session, input.data() + static_cast<ptrdiff_t>(range.offset),
        range.length), "chunk feed failed");
  });
}

SchemeReport evaluate_scheme(const std::string &root,
                            const std::string &report_dir,
                            const std::string &scale,
                            const std::string &scheme,
                            uint64_t seed,
                            uint32_t iterations,
                            bool write_kernel_output) {
  SchemeReport report;
  report.scale = scale;
  report.scheme = scheme;
  report.seed = seed;
  report.stream_path = root + "/datasets/" + scale + ".bin";
  report.plan_path = root + "/splits/" + scale + "/" + scheme + ".plan";
  report.kernel_output_path =
      report_dir + "/results/" + scale + "." + scheme + ".kernel.json";

  const std::string input = read_file(report.stream_path);
  ChunkPlan plan;
  std::string plan_error;
  if (!fkplan::read_plan(report.plan_path, plan, plan_error)) {
    throw std::runtime_error(plan_error);
  }
  report.input_bytes = input.size();
  report.chunk_count = fkplan::chunk_count(plan);
  report.plan_mode = plan.mode;
  report.fixed_size = plan.fixed_size;

  auto run_pass = [&]() -> IterationResult {
    fk_options options;
    fk_options_init(&options);
    fk_session *session = nullptr;
    fk_result *result = nullptr;

    const uint64_t start = now_ns();
    check_status(fk_session_create(&options, &session), "session create");
    const uint64_t create_stop = now_ns();
    feed_plan(session, input, plan);
    const uint64_t feed_stop = now_ns();
    check_status(fk_session_finish(session, &result), "session finish");
    const uint64_t stop = now_ns();

    if (result == nullptr || result->json == nullptr) {
      throw std::runtime_error("missing kernel result");
    }
    const size_t json_length = std::strlen(result->json);
    IterationResult item;
    item.elapsed_seconds =
        static_cast<double>(stop - start) / 1000000000.0;
    item.create_ns = create_stop - start;
    item.feed_ns = feed_stop - create_stop;
    item.finish_ns = stop - feed_stop;
    item.throughput_mbps =
        static_cast<double>(input.size()) / 1000000.0 /
        item.elapsed_seconds;
    item.output_hash = fnv1a_64(result->json, json_length);
    fk_result_free(result);
    fk_session_destroy(session);
    return item;
  };

  // One warm-up pass stabilizes allocator and CPU caches; it is not reported.
  (void)run_pass();

  for (uint32_t iteration = 0; iteration < iterations; ++iteration) {
    IterationResult iteration_result = run_pass();
    report.iterations.push_back(iteration_result);
    if (write_kernel_output && iteration + 1 == iterations) {
      // Re-run is avoided by writing the last result inside run_pass? The
      // driver keeps only a hash there; output files are produced by the
      // dedicated final pass below when requested.
    }
  }

  if (write_kernel_output) {
    fk_options options;
    fk_options_init(&options);
    fk_session *session = nullptr;
    fk_result *result = nullptr;
    check_status(fk_session_create(&options, &session), "session create");
    feed_plan(session, input, plan);
    check_status(fk_session_finish(session, &result), "session finish");
    write_file(report.kernel_output_path, result->json);
    fk_result_free(result);
    fk_session_destroy(session);
  }

  std::vector<double> speeds;
  speeds.reserve(report.iterations.size());
  for (const IterationResult &item : report.iterations) {
    speeds.push_back(item.throughput_mbps);
  }
  std::sort(speeds.begin(), speeds.end());
  report.min_mbps = speeds.front();
  report.best_mbps = speeds.back();
  report.median_mbps = speeds[speeds.size() / 2];
  if (speeds.size() % 2 == 0) {
    report.median_mbps = (speeds[speeds.size() / 2 - 1] +
                         speeds[speeds.size() / 2]) / 2.0;
  }
  report.median_mbps = round6(report.median_mbps);
  report.min_mbps = round6(report.min_mbps);
  report.best_mbps = round6(report.best_mbps);

  std::vector<double> feed_speeds;
  feed_speeds.reserve(report.iterations.size());
  for (const IterationResult &item : report.iterations) {
    if (item.feed_ns != 0) {
      feed_speeds.push_back(
          static_cast<double>(report.input_bytes) / 1000000.0 /
          (static_cast<double>(item.feed_ns) / 1000000000.0));
    }
  }
  if (!feed_speeds.empty()) {
    std::sort(feed_speeds.begin(), feed_speeds.end());
    report.feed_min_mbps = round6(feed_speeds.front());
    report.feed_best_mbps = round6(feed_speeds.back());
    report.feed_median_mbps =
        round6(feed_speeds[feed_speeds.size() / 2]);
    if (feed_speeds.size() % 2 == 0) {
      report.feed_median_mbps = round6(
          (feed_speeds[feed_speeds.size() / 2 - 1] +
           feed_speeds[feed_speeds.size() / 2]) / 2.0);
    }
  }

  // Dedicated instrumented pass: each call is one chunk-feed C ABI call.
  fk_options latency_options;
  fk_options_init(&latency_options);
  fk_session *latency_session = nullptr;
  check_status(fk_session_create(&latency_options, &latency_session),
               "latency session create");
  fkplan::for_each_chunk(plan, [&](const ChunkRange &range) {
    const uint64_t call_start = now_ns();
    check_status(fk_session_feed(
        latency_session, input.data() + static_cast<ptrdiff_t>(range.offset),
        range.length), "instrumented feed failed");
    const uint64_t call_stop = now_ns();
    report.latency.record(call_stop - call_start);
  });
  fk_result *latency_result = nullptr;
  check_status(fk_session_finish(latency_session, &latency_result),
               "latency finish");
  fk_result_free(latency_result);
  fk_session_destroy(latency_session);

  rusage usage{};
  if (getrusage(RUSAGE_SELF, &usage) == 0) {
    report.peak_rss_kb = static_cast<int64_t>(usage.ru_maxrss);
  }
  report.current_rss_kb = read_vm_status_kb("VmRSS:");
  return report;
}

std::string metrics_json(const SchemeReport &report) {
  std::string json;
  json += "{\n";
  json += "  \"schema\": \"fk-replay-metrics/1\",\n";
  json += "  \"scale\": " + json_quote(report.scale) + ",\n";
  json += "  \"scheme\": " + json_quote(report.scheme) + ",\n";
  json += "  \"seed\": " + std::to_string(report.seed) + ",\n";
  json += "  \"stream_path\": " + json_quote(report.stream_path) + ",\n";
  json += "  \"plan_path\": " + json_quote(report.plan_path) + ",\n";
  json += "  \"kernel_output\": " + json_quote(report.kernel_output_path) + ",\n";
  json += "  \"input_bytes\": " + std::to_string(report.input_bytes) + ",\n";
  json += "  \"chunk_count\": " + std::to_string(report.chunk_count) + ",\n";
  json += "  \"plan_mode\": " + std::to_string(report.plan_mode) + ",\n";
  json += "  \"fixed_size\": " + std::to_string(report.fixed_size) + ",\n";
  json += "  \"throughput_thresholds_mbps\": {\"byte\": 30, \"regular\": 150},\n";
  json += "  \"iterations\": [\n";
  for (size_t i = 0; i < report.iterations.size(); ++i) {
    const IterationResult &item = report.iterations[i];
    json += "    {\"elapsed_seconds\": " + number(item.elapsed_seconds) +
            ", \"throughput_mbps\": " + number(item.throughput_mbps) +
            ", \"create_ns\": " + std::to_string(item.create_ns) +
            ", \"feed_ns\": " + std::to_string(item.feed_ns) +
            ", \"finish_ns\": " + std::to_string(item.finish_ns) +
            ", \"output_hash\": " + std::to_string(item.output_hash) + "}";
    json += i + 1 == report.iterations.size() ? "\n" : ",\n";
  }
  json += "  ],\n";
  json += "  \"throughput\": {\n";
  json += "    \"throughput_mbps\": " + number(report.median_mbps) + ",\n";
  json += "    \"median_mbps\": " + number(report.median_mbps) + ",\n";
  json += "    \"min_mbps\": " + number(report.min_mbps) + ",\n";
  json += "    \"best_mbps\": " + number(report.best_mbps) + "\n";
  json += "  },\n";
  json += "  \"feed_throughput\": {\n";
  json += "    \"timed_region\": \"all fk_session_feed calls for the chunk plan\",\n";
  json += "    \"throughput_mbps\": " + number(report.feed_median_mbps) + ",\n";
  json += "    \"median_mbps\": " + number(report.feed_median_mbps) + ",\n";
  json += "    \"min_mbps\": " + number(report.feed_min_mbps) + ",\n";
  json += "    \"best_mbps\": " + number(report.feed_best_mbps) + "\n";
  json += "  },\n";
  json += "  \"call_latency_ns\": {\n";
  json += "    \"call_kind\": \"fk_session_feed\",\n";
  json += "    \"calls\": " + std::to_string(report.latency.count()) + ",\n";
  json += "    \"min\": " + std::to_string(report.latency.min_ns()) + ",\n";
  json += "    \"p50\": " + std::to_string(report.latency.percentile(0.50)) + ",\n";
  json += "    \"p95\": " + std::to_string(report.latency.percentile(0.95)) + ",\n";
  json += "    \"p99\": " + std::to_string(report.latency.percentile(0.99)) + ",\n";
  json += "    \"max\": " + std::to_string(report.latency.max_ns()) + ",\n";
  json += "    \"mean\": " + std::to_string(report.latency.mean_ns()) + ",\n";
  json += "    \"histogram_bin_ns\": " + std::to_string(kLatencyBinNs) + ",\n";
  json += "    \"overflow_bins\": " + std::to_string(report.latency.overflow_count()) + "\n";
  json += "  },\n";
  json += "  \"memory_kb\": {\n";
  json += "    \"peak_rss\": " + std::to_string(report.peak_rss_kb) + ",\n";
  json += "    \"current_rss\": " + std::to_string(report.current_rss_kb) + "\n";
  json += "  },\n";
  json += "  \"status\": \"ok\"\n";
  json += "}\n";
  return json;
}

std::string pair_json(const SchemeReport &byte_report,
                      const SchemeReport &regular_report) {
  auto summary = [](const SchemeReport &report) {
    std::string json = "{";
    json += "\"scheme\": " + json_quote(report.scheme) + ", ";
    json += "\"input_bytes\": " + std::to_string(report.input_bytes) + ", ";
    json += "\"chunk_count\": " + std::to_string(report.chunk_count) + ", ";
    json += "\"feed_throughput_mbps\": " + number(report.feed_median_mbps) + ", ";
    json += "\"end_to_end_throughput_mbps\": " + number(report.median_mbps) + ", ";
    json += "\"throughput_mbps\": " + number(report.feed_median_mbps) + ", ";
    json += "\"feed_min_mbps\": " + number(report.feed_min_mbps) + ", ";
    json += "\"feed_best_mbps\": " + number(report.feed_best_mbps) + ", ";
    json += "\"end_to_end_min_mbps\": " + number(report.min_mbps) + ", ";
    json += "\"end_to_end_best_mbps\": " + number(report.best_mbps) + ", ";
    json += "\"call_latency_ns\": {\"calls\": " +
            std::to_string(report.latency.count()) +
            ", \"p95\": " + std::to_string(report.latency.percentile(0.95)) +
            ", \"max\": " + std::to_string(report.latency.max_ns()) + "}, ";
    json += "\"peak_rss_kb\": " + std::to_string(report.peak_rss_kb) + "}";
    return json;
  };

  std::string json = "{\n";
  json += "  \"schema\": \"fk-throughput-pair/1\",\n";
  json += "  \"same_input\": true,\n";
  json += "  \"same_process\": true,\n";
  json += "  \"scale\": " + json_quote(byte_report.scale) + ",\n";
  json += "  \"seed\": " + std::to_string(byte_report.seed) + ",\n";
  json += "  \"input_bytes\": " + std::to_string(byte_report.input_bytes) + ",\n";
  json += "  \"byte\": " + summary(byte_report) + ",\n";
  json += "  \"regular\": " + summary(regular_report) + "\n";
  json += "}\n";
  return json;
}

struct CliConfig {
  std::string root = "generated";
  std::string report_dir = "reports";
  std::string scale = "bench";
  std::string scheme = "byte";
  std::string metrics_out;
  uint64_t seed = 20261209;
  uint32_t iterations = 5;
  bool pair = false;
};

CliConfig parse_args(int argc, char **argv) {
  CliConfig config;
  for (int i = 1; i < argc; ++i) {
    std::string argument = argv[i];
    auto require_value = [&]() -> std::string {
      if (i + 1 >= argc) throw std::runtime_error("missing value for " + argument);
      return argv[++i];
    };
    if (argument == "--root") config.root = require_value();
    else if (argument == "--report-dir") config.report_dir = require_value();
    else if (argument == "--scale") config.scale = require_value();
    else if (argument == "--scheme") config.scheme = require_value();
    else if (argument == "--metrics-out") config.metrics_out = require_value();
    else if (argument == "--seed") config.seed = std::stoull(require_value());
    else if (argument == "--iterations") config.iterations =
        static_cast<uint32_t>(std::stoul(require_value()));
    else if (argument == "--pair") config.pair = true;
    else if (argument == "--help" || argument == "-h") {
      std::cout << "Usage: fk-replay [--root generated --report-dir reports]\n"
                   "                 [--scale bench --scheme byte]\n"
                   "                 [--metrics-out PATH] [--iterations 5]\n"
                   "                 [--pair]\n";
      std::exit(0);
    } else {
      throw std::runtime_error("unknown argument: " + argument);
    }
  }
  return config;
}

int run_one(const CliConfig &config) {
  const std::string metrics_path = config.metrics_out.empty()
      ? config.report_dir + "/metrics/" + config.scale + "." + config.scheme + ".json"
      : config.metrics_out;
  const SchemeReport report = evaluate_scheme(
      config.root, config.report_dir, config.scale, config.scheme,
      config.seed, config.iterations, true);
  write_file(metrics_path, metrics_json(report));
  std::cout << "replay " << config.scale << "/" << config.scheme
            << " bytes=" << report.input_bytes
            << " chunks=" << report.chunk_count
            << " feed_median_mbps=" << report.feed_median_mbps
            << " end_to_end_median_mbps=" << report.median_mbps
            << " p95_ns=" << report.latency.percentile(0.95)
            << " max_ns=" << report.latency.max_ns()
            << " peak_rss_kb=" << report.peak_rss_kb << "\n";
  return 0;
}

int run_pair(const CliConfig &config) {
  const SchemeReport byte_report = evaluate_scheme(
      config.root, config.report_dir, config.scale, "byte",
      config.seed, config.iterations, false);
  const SchemeReport regular_report = evaluate_scheme(
      config.root, config.report_dir, config.scale, "regular",
      config.seed, config.iterations, false);
  const std::string pair_path = config.report_dir + "/throughput_pair.json";
  write_file(pair_path, pair_json(byte_report, regular_report));
  std::cout << "pair " << config.scale
            << " byte_feed_median_mbps=" << byte_report.feed_median_mbps
            << " regular_feed_median_mbps=" << regular_report.feed_median_mbps
            << " -> " << pair_path << "\n";
  return 0;
}

} // namespace

int main(int argc, char **argv) {
  try {
    const CliConfig config = parse_args(argc, argv);
    return config.pair ? run_pair(config) : run_one(config);
  } catch (const std::exception &error) {
    std::cerr << "fk-replay failed: " << error.what() << "\n";
    return 1;
  }
}
