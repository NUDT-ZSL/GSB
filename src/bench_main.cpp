#include "landscape/candidate_kernel.hpp"
#include "landscape/cli.hpp"
#include "landscape/model.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <map>
#include <numeric>
#include <sstream>
#include <string>
#include <vector>

using namespace landscape;
using namespace landscape::cli;

namespace {

using Clock = std::chrono::steady_clock;

uint64_t now_ns() {
  return static_cast<uint64_t>(
      std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now().time_since_epoch())
          .count());
}

uint64_t percentile_nearest_rank(std::vector<uint64_t> values, double probability) {
  if (values.empty()) return 0;
  std::sort(values.begin(), values.end());
  const size_t index = static_cast<size_t>(
      std::ceil(probability * static_cast<double>(values.size()))) - 1;
  return values[std::min(index, values.size() - 1)];
}

struct TimingStats {
  uint64_t calls = 0;
  uint64_t warmup = 0;
  double qps = 0.0;
  uint64_t p50_ns = 0;
  uint64_t p95_ns = 0;
  uint64_t p99_ns = 0;
  uint64_t max_ns = 0;
  uint64_t checksum = 0;
  std::vector<uint64_t> samples;
};

std::vector<Point> load_points(const std::string& path) {
  const std::vector<PointFileRow> rows = read_points_tsv(path);
  std::vector<Point> points;
  points.reserve(rows.size());
  for (const PointFileRow& row : rows) {
    Point point;
    point.id = row.id;
    point.category = row.category;
    point.x_m = static_cast<double>(row.x_m);
    point.y_m = static_cast<double>(row.y_m);
    point.crown_dm = static_cast<double>(row.crown_dm);
    point.height_dm = static_cast<double>(row.height_dm);
    points.push_back(std::move(point));
  }
  return points;
}

std::vector<Query> make_queries(const CandidateKernel& kernel,
                                const std::vector<QueryFileRow>& rows) {
  std::vector<Query> queries;
  queries.reserve(rows.size());
  for (const QueryFileRow& row : rows) {
    int32_t category_id = -1;
    if (!row.category.empty()) {
      category_id = kernel.category_id(row.category);
      if (category_id < 0) category_id = 65535;
    }
    queries.push_back(query_from_file_row(row, category_id));
  }
  return queries;
}

TimingStats measure_reused(const CandidateKernel& kernel,
                           const std::vector<Query>& queries,
                           uint32_t call_count,
                           uint32_t warmup_count,
                           bool keep_samples) {
  if (queries.empty()) fail("benchmark query list is empty");
  TimingStats stats;
  stats.calls = call_count;
  stats.warmup = warmup_count;
  QueryResult result;

  for (uint32_t i = 0; i < warmup_count; ++i) {
    kernel.query_into(queries[i % queries.size()], result);
    stats.checksum += result.hits.size();
  }

  if (keep_samples) stats.samples.resize(call_count);
  const uint64_t wall_start = now_ns();
  for (uint32_t i = 0; i < call_count; ++i) {
    const uint64_t start = now_ns();
    kernel.query_into(queries[i % queries.size()], result);
    const uint64_t end = now_ns();
    if (keep_samples) stats.samples[i] = end - start;
    stats.checksum += result.hits.size() * 1000003ULL;
    if (!result.hits.empty()) stats.checksum += result.hits.front().point_index;
  }
  const uint64_t wall_end = now_ns();
  const double seconds = static_cast<double>(wall_end - wall_start) / 1'000'000'000.0;
  stats.qps = static_cast<double>(call_count) / std::max(1e-9, seconds);

  std::vector<uint64_t> latency = stats.samples;
  if (!keep_samples) {
    // Re-measure is unnecessary for combo tables; derive percentiles from a
    // local sample vector collected below by callers that need stats.
    latency.resize(call_count);
  }
  if (!stats.samples.empty()) {
    stats.p50_ns = percentile_nearest_rank(stats.samples, 0.50);
    stats.p95_ns = percentile_nearest_rank(stats.samples, 0.95);
    stats.p99_ns = percentile_nearest_rank(stats.samples, 0.99);
    stats.max_ns = *std::max_element(stats.samples.begin(), stats.samples.end());
  }
  return stats;
}

TimingStats measure_one_shot(const CandidateKernel& kernel,
                             const std::vector<Query>& queries,
                             uint32_t call_count,
                             uint32_t warmup_count) {
  TimingStats stats;
  stats.calls = call_count;
  stats.warmup = warmup_count;
  for (uint32_t i = 0; i < warmup_count; ++i) {
    QueryResult result = kernel.query(queries[i % queries.size()]);
    stats.checksum += result.hits.size();
  }

  stats.samples.resize(call_count);
  const uint64_t wall_start = now_ns();
  for (uint32_t i = 0; i < call_count; ++i) {
    const uint64_t start = now_ns();
    QueryResult result = kernel.query(queries[i % queries.size()]);
    const uint64_t end = now_ns();
    stats.samples[i] = end - start;
    stats.checksum += result.hits.size() * 1000003ULL;
    if (!result.hits.empty()) stats.checksum += result.hits.front().point_index;
  }
  const uint64_t wall_end = now_ns();
  const double seconds = static_cast<double>(wall_end - wall_start) / 1'000'000'000.0;
  stats.qps = static_cast<double>(call_count) / std::max(1e-9, seconds);
  stats.p50_ns = percentile_nearest_rank(stats.samples, 0.50);
  stats.p95_ns = percentile_nearest_rank(stats.samples, 0.95);
  stats.p99_ns = percentile_nearest_rank(stats.samples, 0.99);
  stats.max_ns = *std::max_element(stats.samples.begin(), stats.samples.end());
  return stats;
}

struct BlockTail {
  std::vector<uint64_t> p95;
  std::vector<uint64_t> max;
};

BlockTail block_tail(const std::vector<uint64_t>& samples, uint32_t block_count) {
  BlockTail tail;
  if (samples.empty()) return tail;
  const size_t block_size = std::max<size_t>(1, samples.size() / block_count);
  const size_t actual_blocks = samples.size() / block_size;
  tail.p95.reserve(actual_blocks);
  tail.max.reserve(actual_blocks);
  for (size_t block = 0; block < actual_blocks; ++block) {
    const size_t begin = block * block_size;
    const size_t end = samples.size() - begin < block_size
                           ? samples.size()
                           : begin + block_size;
    std::vector<uint64_t> slice(samples.begin() + begin, samples.begin() + end);
    tail.p95.push_back(percentile_nearest_rank(slice, 0.95));
    tail.max.push_back(*std::max_element(slice.begin(), slice.end()));
  }
  return tail;
}

std::vector<double> average_ranks(const std::vector<double>& values) {
  std::vector<size_t> order(values.size());
  std::iota(order.begin(), order.end(), size_t{0});
  std::sort(order.begin(), order.end(), [&](size_t left, size_t right) {
    if (values[left] != values[right]) return values[left] < values[right];
    return left < right;
  });
  std::vector<double> ranks(values.size());
  for (size_t i = 0; i < order.size();) {
    size_t j = i + 1;
    while (j < order.size() && values[order[j]] == values[order[i]]) ++j;
    const double average_rank = (static_cast<double>(i) + static_cast<double>(j - 1)) / 2.0 + 1.0;
    for (size_t k = i; k < j; ++k) ranks[order[k]] = average_rank;
    i = j;
  }
  return ranks;
}

double pearson_correlation(const std::vector<double>& left,
                           const std::vector<double>& right) {
  if (left.size() != right.size() || left.size() < 2) return 0.0;
  const double mean_left = std::accumulate(left.begin(), left.end(), 0.0) / left.size();
  const double mean_right = std::accumulate(right.begin(), right.end(), 0.0) / right.size();
  double numerator = 0.0;
  double left_square = 0.0;
  double right_square = 0.0;
  for (size_t i = 0; i < left.size(); ++i) {
    const double dl = left[i] - mean_left;
    const double dr = right[i] - mean_right;
    numerator += dl * dr;
    left_square += dl * dl;
    right_square += dr * dr;
  }
  const double denominator = std::sqrt(left_square * right_square);
  return denominator > 0.0 ? numerator / denominator : 0.0;
}

double linear_slope(const std::vector<double>& x, const std::vector<double>& y) {
  if (x.size() < 2) return 0.0;
  const double mean_x = std::accumulate(x.begin(), x.end(), 0.0) / x.size();
  const double mean_y = std::accumulate(y.begin(), y.end(), 0.0) / y.size();
  double numerator = 0.0;
  double denominator = 0.0;
  for (size_t i = 0; i < x.size(); ++i) {
    numerator += (x[i] - mean_x) * (y[i] - mean_y);
    denominator += (x[i] - mean_x) * (x[i] - mean_x);
  }
  return denominator > 0.0 ? numerator / denominator : 0.0;
}

struct MemoryInfo {
  long long peak_rss_kb = 0;
  long long current_rss_kb = 0;
};

MemoryInfo read_memory_info() {
  MemoryInfo info;
  std::ifstream status("/proc/self/status");
  std::string line;
  while (std::getline(status, line)) {
    if (line.rfind("VmHWM:", 0) == 0 || line.rfind("VmRSS:", 0) == 0) {
      std::istringstream stream(line);
      std::string key;
      long long value = 0;
      std::string unit;
      stream >> key >> value >> unit;
      if (key == "VmHWM:") info.peak_rss_kb = value;
      if (key == "VmRSS:") info.current_rss_kb = value;
    }
  }
  return info;
}

void write_summary_header(std::ofstream& out) {
  out << "scale\tsection\tkey\tcalls\twarmup\tqps\tp50_ns\tp95_ns\tp99_ns\tmax_ns\tvalue\n";
}

void write_metric_row(std::ofstream& out, const std::string& scale,
                      const std::string& section, const std::string& key,
                      const TimingStats& stats, const std::string& value = "") {
  out << scale << '\t' << section << '\t' << key << '\t' << stats.calls << '\t'
      << stats.warmup << '\t' << std::fixed << std::setprecision(3) << stats.qps << '\t'
      << stats.p50_ns << '\t' << stats.p95_ns << '\t' << stats.p99_ns << '\t'
      << stats.max_ns << '\t' << value << '\n';
}

int run_measure(int argc, char** argv) {
  const std::string scale = option_value(argc, argv, "--scale", "unknown");
  const std::string points_path = option_value(argc, argv, "--points", "points.tsv");
  const std::string queries_path = option_value(argc, argv, "--queries", "queries.tsv");
  const std::string latency_path =
      option_value(argc, argv, "--latency-queries", "latency.tsv");
  const std::string summary_path =
      option_value(argc, argv, "--summary", "bench-summary.tsv");
  const std::string latency_detail_path =
      option_value(argc, argv, "--latency-detail", "latency-detail.tsv");
  const std::string block_detail_path =
      option_value(argc, argv, "--block-detail", "tail-blocks.tsv");
  const uint32_t combo_calls =
      static_cast<uint32_t>(parse_int(option_value(argc, argv, "--combo-calls", "2000"), 2000));
  const uint32_t combo_warmup =
      static_cast<uint32_t>(parse_int(option_value(argc, argv, "--combo-warmup", "200"), 200));
  const uint32_t latency_warmup =
      static_cast<uint32_t>(parse_int(option_value(argc, argv, "--latency-warmup", "1000"), 1000));
  const uint32_t direct_calls =
      static_cast<uint32_t>(parse_int(option_value(argc, argv, "--direct-calls", "2000"), 2000));

  CandidateKernel kernel(load_points(points_path));
  const std::vector<QueryFileRow> query_rows = read_queries_tsv(queries_path);

  std::vector<std::string> combo_order;
  std::map<std::string, std::vector<QueryFileRow>> combo_rows_map;
  for (const QueryFileRow& row : query_rows) {
    if (row.combo_id.empty()) continue;
    if (!combo_rows_map.count(row.combo_id)) combo_order.push_back(row.combo_id);
    combo_rows_map[row.combo_id].push_back(row);
  }

  std::ofstream summary(summary_path, std::ios::trunc);
  if (!summary.good()) fail("cannot write summary: " + summary_path);
  write_summary_header(summary);

  uint64_t combo_checksum = 0;
  for (const std::string& combo_id : combo_order) {
    const std::vector<Query> queries = make_queries(kernel, combo_rows_map[combo_id]);
    TimingStats stats = measure_one_shot(kernel, queries, combo_calls, combo_warmup);
    combo_checksum += stats.checksum;
    write_metric_row(summary, scale, "combo", combo_id, stats,
                     std::to_string(stats.checksum));
    std::cout << "combo " << scale << ' ' << combo_id
              << " qps=" << static_cast<uint64_t>(stats.qps)
              << " p95_us=" << stats.p95_ns / 1000.0
              << " max_us=" << stats.max_ns / 1000.0 << '\n';
  }

  const std::vector<QueryFileRow> latency_rows = read_queries_tsv(latency_path);
  if (latency_rows.empty()) fail("latency query file is empty: " + latency_path);
  const std::vector<Query> latency_queries = make_queries(kernel, latency_rows);
  TimingStats latency_stats =
      measure_reused(kernel, latency_queries,
                     static_cast<uint32_t>(latency_queries.size()), latency_warmup, true);

  const BlockTail tail = block_tail(latency_stats.samples, 100);
  std::vector<double> block_indices(tail.p95.size());
  for (size_t i = 0; i < block_indices.size(); ++i) block_indices[i] = static_cast<double>(i);
  std::vector<double> block_p95_doubles(tail.p95.begin(), tail.p95.end());
  const double rho = pearson_correlation(average_ranks(block_indices),
                                        average_ranks(block_p95_doubles));
  const double slope = linear_slope(block_indices, block_p95_doubles);
  const size_t half_blocks = tail.p95.size() / 2;
  std::vector<uint64_t> first_half_p95(tail.p95.begin(),
                                      tail.p95.begin() + half_blocks);
  std::vector<uint64_t> last_half_p95(tail.p95.begin() + half_blocks,
                                     tail.p95.end());
  const uint64_t first_half_median = percentile_nearest_rank(first_half_p95, 0.50);
  const uint64_t last_half_median = percentile_nearest_rank(last_half_p95, 0.50);
  const double half_median_ratio =
      first_half_median > 0 ? static_cast<double>(last_half_median) /
                                  static_cast<double>(first_half_median)
                            : 1.0;
  const bool strong_monotonic_drift =
      rho > 0.90 && slope > 0.0 && half_median_ratio > 1.50;
  const bool tail_pass = !strong_monotonic_drift;

  write_metric_row(summary, scale, "latency", "reused_50k_sequence", latency_stats,
                   std::to_string(latency_stats.checksum));
  summary << scale << "\ttail\tspearman_p95_block_vs_index\t0\t0\t0\t0\t0\t0\t0\t"
          << std::fixed << std::setprecision(6) << rho << '\n';
  summary << scale << "\ttail\tslope_p95_ns_per_block\t0\t0\t0\t0\t0\t0\t0\t"
          << std::fixed << std::setprecision(3) << slope << '\n';
  summary << scale << "\ttail\tlast_half_over_first_half_p95_median\t0\t0\t0\t0\t0\t0\t0\t"
          << std::fixed << std::setprecision(3) << half_median_ratio << '\n';
  summary << scale << "\ttail\tstable_pass\t0\t0\t0\t0\t0\t0\t0\t"
          << (tail_pass ? 1 : 0) << '\n';

  TimingStats direct_stats =
      measure_one_shot(kernel, latency_queries, direct_calls, combo_warmup);
  write_metric_row(summary, scale, "direct", "oneshot_public_api", direct_stats,
                   std::to_string(direct_stats.checksum));

  const MemoryInfo memory = read_memory_info();
  summary << scale << "\tmemory\tpeak_rss_kb\t0\t0\t0\t0\t0\t0\t0\t"
          << memory.peak_rss_kb << '\n';
  summary << scale << "\tmemory\tcurrent_rss_kb\t0\t0\t0\t0\t0\t0\t0\t"
          << memory.current_rss_kb << '\n';
  summary.close();

  std::ofstream detail(latency_detail_path, std::ios::trunc);
  if (!detail.good()) fail("cannot write latency detail: " + latency_detail_path);
  detail << "index\tquery_id\trepeat_of\tlatency_ns\n";
  for (size_t i = 0; i < latency_stats.samples.size(); ++i) {
    detail << i << '\t' << latency_rows[i].query_id << '\t'
           << latency_rows[i].repeat_of << '\t' << latency_stats.samples[i] << '\n';
  }

  std::ofstream blocks(block_detail_path, std::ios::trunc);
  if (!blocks.good()) fail("cannot write block detail: " + block_detail_path);
  blocks << "block\tp95_ns\tmax_ns\n";
  for (size_t i = 0; i < tail.p95.size(); ++i) {
    blocks << i << '\t' << tail.p95[i] << '\t' << tail.max[i] << '\n';
  }

  std::cout << "benchmark " << scale << " combos=" << combo_order.size()
            << " latency_calls=" << latency_stats.calls
            << " latency_qps=" << static_cast<uint64_t>(latency_stats.qps)
            << " p95_us=" << latency_stats.p95_ns / 1000.0
            << " max_us=" << latency_stats.max_ns / 1000.0
            << " tail_rho=" << rho << " tail_half_ratio=" << half_median_ratio
            << " tail_pass=" << tail_pass
            << " peak_rss_kb=" << memory.peak_rss_kb
            << " checksum=" << (combo_checksum + latency_stats.checksum) << '\n';
  return 0;
}

}  // namespace

int main(int argc, char** argv) {
  try {
    const std::string command = argc > 1 ? argv[1] : "measure";
    if (command == "measure") return run_measure(argc, argv);
    fail("unknown benchmark command: " + command);
  } catch (const std::exception& error) {
    fail(error.what());
  }
}
