#include "landscape/cli.hpp"

#include <algorithm>
#include <cctype>
#include <chrono>
#include <ctime>
#include <fstream>
#include <iomanip>
#include <map>
#include <sstream>
#include <string>
#include <vector>

using namespace landscape::cli;

namespace {

constexpr uint64_t kP95LimitNs = 1'000'000ULL;
constexpr uint64_t kMaxLimitNs = 15'000'000ULL;
constexpr double kMaxScaleMinQps = 2000.0;
constexpr double kThroughputRetention = 0.60;
constexpr long long kMemoryLimitKb = 256LL * 1024LL;
constexpr long long kMemoryGrowthLimitKb = 128LL * 1024LL;

struct ComboMetric {
  std::string key;
  uint64_t calls = 0;
  uint64_t warmup = 0;
  double qps = 0.0;
  uint64_t p50_ns = 0;
  uint64_t p95_ns = 0;
  uint64_t p99_ns = 0;
  uint64_t max_ns = 0;
  std::string value;
};

struct ScaleRecord {
  std::string name;
  uint64_t point_count = 0;
  std::vector<ComboMetric> combos;
  ComboMetric latency;
  ComboMetric direct;
  long long peak_rss_kb = 0;
  long long current_rss_kb = 0;
  double tail_rho = 0.0;
  double tail_slope = 0.0;
  bool tail_pass = false;
  bool diff_ok = false;
  uint64_t diff_queries = 0;
  uint64_t missing = 0;
  uint64_t extra = 0;
  uint64_t order_differences = 0;
  std::string first_category;
  std::string first_query_id;
  int64_t first_order = -1;
  bool stability_ok = false;
  uint64_t stability_rounds = 0;
  uint64_t stability_queries = 0;
  uint64_t stability_mismatches = 0;
};

std::vector<std::string> split_tab(const std::string& line) {
  std::vector<std::string> fields;
  std::size_t start = 0;
  while (true) {
    const std::size_t tab = line.find('\t', start);
    if (tab == std::string::npos) {
      fields.push_back(line.substr(start));
      break;
    }
    fields.push_back(line.substr(start, tab - start));
    start = tab + 1;
  }
  return fields;
}

std::string read_file(const std::string& path) {
  std::ifstream input(path);
  if (!input.good()) return {};
  std::ostringstream buffer;
  buffer << input.rdbuf();
  return buffer.str();
}

std::string json_escape(const std::string& value) {
  std::string out;
  for (char ch : value) {
    if (ch == '"') out += "\\\"";
    else if (ch == '\\') out += "\\\\";
    else if (ch == '\n') out += "\\n";
    else out.push_back(ch);
  }
  return out;
}

std::size_t find_json_key(const std::string& json, const std::string& key) {
  const std::string token = "\"" + key + "\"";
  const std::size_t pos = json.find(token);
  if (pos == std::string::npos) return std::string::npos;
  return json.find(':', pos + token.size());
}

uint64_t json_uint(const std::string& json, const std::string& key) {
  const std::size_t colon = find_json_key(json, key);
  if (colon == std::string::npos) return 0;
  std::size_t pos = colon + 1;
  while (pos < json.size() && std::isspace(static_cast<unsigned char>(json[pos]))) ++pos;
  try {
    return std::stoull(json.substr(pos));
  } catch (...) {
    return 0;
  }
}

bool json_bool(const std::string& json, const std::string& key) {
  const std::size_t colon = find_json_key(json, key);
  if (colon == std::string::npos) return false;
  std::size_t pos = colon + 1;
  while (pos < json.size() && std::isspace(static_cast<unsigned char>(json[pos]))) ++pos;
  return json.compare(pos, 4, "true") == 0;
}

std::string json_string(const std::string& json, const std::string& key) {
  const std::size_t colon = find_json_key(json, key);
  if (colon == std::string::npos) return "";
  std::size_t pos = json.find('"', colon + 1);
  if (pos == std::string::npos) return "";
  std::size_t end = pos + 1;
  while (end < json.size()) {
    if (json[end] == '\\') {
      end += 2;
      continue;
    }
    if (json[end] == '"') break;
    ++end;
  }
  return json.substr(pos + 1, end - pos - 1);
}

double parse_double(const std::string& value) {
  if (value.empty()) return 0.0;
  try {
    return std::stod(value);
  } catch (...) {
    return 0.0;
  }
}

uint64_t parse_u64(const std::string& value) {
  if (value.empty()) return 0;
  try {
    return std::stoull(value);
  } catch (...) {
    return 0;
  }
}

long long parse_i64(const std::string& value) {
  if (value.empty()) return 0;
  try {
    return std::stoll(value);
  } catch (...) {
    return 0;
  }
}

void load_summary(const std::string& path, ScaleRecord& record) {
  std::ifstream input(path);
  if (!input.good()) fail("missing benchmark summary: " + path);
  std::string line;
  bool header = true;
  while (std::getline(input, line)) {
    if (line.empty()) continue;
    if (header) {
      header = false;
      continue;
    }
    const std::vector<std::string> field = split_tab(line);
    if (field.size() < 11) continue;
    const std::string& section = field[1];
    const std::string& key = field[2];
    if (section == "combo") {
      ComboMetric metric;
      metric.key = key;
      metric.calls = parse_u64(field[3]);
      metric.warmup = parse_u64(field[4]);
      metric.qps = parse_double(field[5]);
      metric.p50_ns = parse_u64(field[6]);
      metric.p95_ns = parse_u64(field[7]);
      metric.p99_ns = parse_u64(field[8]);
      metric.max_ns = parse_u64(field[9]);
      metric.value = field[10];
      record.combos.push_back(std::move(metric));
    } else if (section == "latency") {
      record.latency.key = key;
      record.latency.calls = parse_u64(field[3]);
      record.latency.warmup = parse_u64(field[4]);
      record.latency.qps = parse_double(field[5]);
      record.latency.p50_ns = parse_u64(field[6]);
      record.latency.p95_ns = parse_u64(field[7]);
      record.latency.p99_ns = parse_u64(field[8]);
      record.latency.max_ns = parse_u64(field[9]);
      record.latency.value = field[10];
    } else if (section == "direct") {
      record.direct.key = key;
      record.direct.calls = parse_u64(field[3]);
      record.direct.warmup = parse_u64(field[4]);
      record.direct.qps = parse_double(field[5]);
      record.direct.p50_ns = parse_u64(field[6]);
      record.direct.p95_ns = parse_u64(field[7]);
      record.direct.p99_ns = parse_u64(field[8]);
      record.direct.max_ns = parse_u64(field[9]);
    } else if (section == "memory" && key == "peak_rss_kb") {
      record.peak_rss_kb = parse_i64(field[10]);
    } else if (section == "memory" && key == "current_rss_kb") {
      record.current_rss_kb = parse_i64(field[10]);
    } else if (section == "tail" && key == "spearman_p95_block_vs_index") {
      record.tail_rho = parse_double(field[10]);
    } else if (section == "tail" && key == "slope_p95_ns_per_block") {
      record.tail_slope = parse_double(field[10]);
    } else if (section == "tail" && key == "stable_pass") {
      record.tail_pass = parse_u64(field[10]) != 0;
    }
  }
}

std::string cpu_model() {
  const std::string text = read_file("/proc/cpuinfo");
  std::istringstream input(text);
  std::string line;
  while (std::getline(input, line)) {
    const std::string prefix = "model name\t: ";
    if (line.rfind(prefix, 0) == 0) return line.substr(prefix.size());
  }
  return "unknown";
}

std::string utc_now() {
  const std::time_t now = std::time(nullptr);
  std::tm utc{};
#if defined(_WIN32)
  gmtime_s(&utc, &now);
#else
  gmtime_r(&now, &utc);
#endif
  char buffer[32];
  std::strftime(buffer, sizeof(buffer), "%Y-%m-%dT%H:%M:%SZ", &utc);
  return buffer;
}

double ms(uint64_t ns) { return static_cast<double>(ns) / 1'000'000.0; }
double mb(long long kb) { return static_cast<double>(kb) / 1024.0; }

std::string combo_table_markdown(const ScaleRecord& record) {
  std::ostringstream out;
  out << "\n#### " << record.name << " 查询组合\n\n";
  out << "| combo | calls | QPS | p50 ms | p95 ms | p99 ms | max ms |\n";
  out << "|---|---:|---:|---:|---:|---:|---:|\n";
  for (const ComboMetric& combo : record.combos) {
    out << "| `" << json_escape(combo.key) << "` | " << combo.calls << " | "
        << std::fixed << std::setprecision(1) << combo.qps << " | "
        << std::setprecision(4) << ms(combo.p50_ns) << " | "
        << ms(combo.p95_ns) << " | " << ms(combo.p99_ns) << " | "
        << ms(combo.max_ns) << " |\n";
  }
  if (record.direct.calls) {
    out << "| `oneshot_public_api` | " << record.direct.calls << " | "
        << std::fixed << std::setprecision(1) << record.direct.qps << " | "
        << std::setprecision(4) << ms(record.direct.p50_ns) << " | "
        << ms(record.direct.p95_ns) << " | " << ms(record.direct.p99_ns) << " | "
        << ms(record.direct.max_ns) << " |\n";
  }
  return out.str();
}

}  // namespace

int main(int argc, char** argv) {
  try {
    const std::string raw_dir = option_value(argc, argv, "--raw-dir", "build/acceptance");
    const std::string out_json =
        option_value(argc, argv, "--out", "benchmarks/benchmark_record.json");
    const std::string out_md =
        option_value(argc, argv, "--markdown", "benchmarks/benchmark_report.md");

    const std::vector<std::pair<std::string, uint64_t>> scales = {
        {"small", 80000}, {"medium", 90000}, {"large", 100000}, {"xlarge", 120000}};
    std::vector<ScaleRecord> records;
    records.reserve(scales.size());

    for (const auto& [name, points] : scales) {
      ScaleRecord record;
      record.name = name;
      record.point_count = points;
      load_summary(raw_dir + "/bench-" + name + ".summary.tsv", record);

      const std::string diff = read_file(raw_dir + "/diff-" + name + ".json");
      if (!diff.empty()) {
        record.diff_ok = json_bool(diff, "ok");
        record.diff_queries = json_uint(diff, "queries_checked");
        record.missing = json_uint(diff, "missing_entries");
        record.extra = json_uint(diff, "extra_entries");
        record.order_differences = json_uint(diff, "order_differences");
        record.first_category = json_string(diff, "category");
        record.first_query_id = json_string(diff, "query_id");
        record.first_order = static_cast<int64_t>(json_uint(diff, "query_order_1_based")) - 1;
      }

      const std::string stability = read_file(raw_dir + "/stability-" + name + ".json");
      if (!stability.empty()) {
        record.stability_ok = json_bool(stability, "ok");
        record.stability_rounds = json_uint(stability, "rounds");
        record.stability_queries = json_uint(stability, "stable_queries");
        record.stability_mismatches = json_uint(stability, "mismatches");
      }
      records.push_back(std::move(record));
    }

    std::vector<std::pair<std::string, bool>> checks;
    auto add_check = [&](const std::string& name, bool pass, const std::string& detail) {
      checks.emplace_back(name, pass);
      if (!pass) std::cerr << "CHECK FAILED: " << name << " — " << detail << '\n';
    };

    for (const ScaleRecord& record : records) {
      add_check(record.name + ": differential zero differences",
                record.diff_ok && record.missing == 0 && record.extra == 0 &&
                    record.order_differences == 0,
                "missing=" + std::to_string(record.missing) +
                    " extra=" + std::to_string(record.extra) +
                    " order=" + std::to_string(record.order_differences));
      add_check(record.name + ": ten-round stability",
                record.stability_ok && record.stability_mismatches == 0 &&
                    record.stability_rounds >= 10,
                "rounds=" + std::to_string(record.stability_rounds) +
                    " mismatches=" + std::to_string(record.stability_mismatches));
      add_check(record.name + ": p95 <= 1 ms",
                record.latency.p95_ns <= kP95LimitNs,
                "p95_ns=" + std::to_string(record.latency.p95_ns));
      add_check(record.name + ": max <= 15 ms",
                record.latency.max_ns <= kMaxLimitNs,
                "max_ns=" + std::to_string(record.latency.max_ns));
      add_check(record.name + ": tail trend stable", record.tail_pass,
                "rho=" + std::to_string(record.tail_rho) +
                    " slope=" + std::to_string(record.tail_slope));
      add_check(record.name + ": peak RSS <= 256 MiB",
                record.peak_rss_kb <= kMemoryLimitKb,
                "peak_rss_kb=" + std::to_string(record.peak_rss_kb));
    }

    const ScaleRecord& small = records.front();
    const ScaleRecord& xlarge = records.back();
    const double throughput_ratio =
        small.latency.qps > 0.0 ? xlarge.latency.qps / small.latency.qps : 0.0;
    const long long memory_growth_kb = xlarge.peak_rss_kb - small.peak_rss_kb;

    add_check("xlarge batch throughput >= 2000 qps",
              xlarge.latency.qps >= kMaxScaleMinQps,
              "qps=" + std::to_string(xlarge.latency.qps));
    add_check("xlarge throughput retention >= 60% of small",
              throughput_ratio >= kThroughputRetention,
              "ratio=" + std::to_string(throughput_ratio));
    add_check("xlarge memory growth <= 128 MiB",
              memory_growth_kb <= kMemoryGrowthLimitKb,
              "growth_kb=" + std::to_string(memory_growth_kb));

    const bool acceptance_pass = std::all_of(
        checks.begin(), checks.end(), [](const auto& check) { return check.second; });

    std::ostringstream json;
    json << "{\n"
         << "  \"record_schema\": \"landscape-benchmark-record-v1\",\n"
         << "  \"generated_utc\": \"" << utc_now() << "\",\n"
         << "  \"replay_command\": \"make benchmark\",\n"
         << "  \"environment\": {\n"
         << "    \"compiler\": \"" << json_escape(std::string(__VERSION__)) << "\",\n"
         << "    \"cpu_model\": \"" << json_escape(cpu_model()) << "\",\n"
         << "    \"standard\": \"C++17\",\n"
         << "    \"third_party_packages\": false\n"
         << "  },\n"
         << "  \"thresholds\": {\n"
         << "    \"p95_ns\": " << kP95LimitNs << ",\n"
         << "    \"max_ns\": " << kMaxLimitNs << ",\n"
         << "    \"xlarge_min_qps\": " << kMaxScaleMinQps << ",\n"
         << "    \"throughput_retention_ratio\": " << kThroughputRetention << ",\n"
         << "    \"peak_rss_kb\": " << kMemoryLimitKb << ",\n"
         << "    \"memory_growth_kb\": " << kMemoryGrowthLimitKb << "\n"
         << "  },\n"
         << "  \"aggregate\": {\n"
         << "    \"xlarge_latency_qps\": " << std::fixed << std::setprecision(3)
         << xlarge.latency.qps << ",\n"
         << "    \"small_latency_qps\": " << small.latency.qps << ",\n"
         << "    \"throughput_ratio_xlarge_over_small\": " << throughput_ratio << ",\n"
         << "    \"xlarge_peak_rss_kb\": " << xlarge.peak_rss_kb << ",\n"
         << "    \"small_peak_rss_kb\": " << small.peak_rss_kb << ",\n"
         << "    \"memory_growth_kb\": " << memory_growth_kb << ",\n"
         << "    \"acceptance_pass\": " << (acceptance_pass ? "true" : "false") << "\n"
         << "  },\n"
         << "  \"checks\": [\n";
    for (size_t i = 0; i < checks.size(); ++i) {
      json << "    {\"name\": \"" << json_escape(checks[i].first)
           << "\", \"pass\": " << (checks[i].second ? "true" : "false") << '}';
      if (i + 1 < checks.size()) json << ',';
      json << '\n';
    }
    json << "  ],\n  \"scales\": [\n";
    for (size_t s = 0; s < records.size(); ++s) {
      const ScaleRecord& record = records[s];
      json << "    {\n"
           << "      \"name\": \"" << record.name << "\",\n"
           << "      \"point_count\": " << record.point_count << ",\n"
           << "      \"differential\": {\n"
           << "        \"ok\": " << (record.diff_ok ? "true" : "false") << ",\n"
           << "        \"queries_checked\": " << record.diff_queries << ",\n"
           << "        \"missing_entries\": " << record.missing << ",\n"
           << "        \"extra_entries\": " << record.extra << ",\n"
           << "        \"order_differences\": " << record.order_differences << ",\n"
           << "        \"first_mismatch_category\": \"" << json_escape(record.first_category)
           << "\",\n"
           << "        \"first_mismatch_query_id\": \"" << json_escape(record.first_query_id)
           << "\"\n"
           << "      },\n"
           << "      \"stability\": {\n"
           << "        \"ok\": " << (record.stability_ok ? "true" : "false") << ",\n"
           << "        \"rounds\": " << record.stability_rounds << ",\n"
           << "        \"queries\": " << record.stability_queries << ",\n"
           << "        \"mismatches\": " << record.stability_mismatches << "\n"
           << "      },\n"
           << "      \"latency_50k\": {\n"
           << "        \"calls\": " << record.latency.calls << ",\n"
           << "        \"qps\": " << std::fixed << std::setprecision(3) << record.latency.qps
           << ",\n"
           << "        \"p50_ns\": " << record.latency.p50_ns << ",\n"
           << "        \"p95_ns\": " << record.latency.p95_ns << ",\n"
           << "        \"p99_ns\": " << record.latency.p99_ns << ",\n"
           << "        \"max_ns\": " << record.latency.max_ns << ",\n"
           << "        \"tail_spearman_rho\": " << std::setprecision(6) << record.tail_rho
           << ",\n"
           << "        \"tail_slope_ns_per_block\": " << std::setprecision(3)
           << record.tail_slope << ",\n"
           << "        \"tail_stable_pass\": " << (record.tail_pass ? "true" : "false")
           << "\n"
           << "      },\n"
           << "      \"oneshot_api_check\": {\n"
           << "        \"calls\": " << record.direct.calls << ",\n"
           << "        \"qps\": " << std::fixed << std::setprecision(3) << record.direct.qps
           << ",\n"
           << "        \"p95_ns\": " << record.direct.p95_ns << ",\n"
           << "        \"max_ns\": " << record.direct.max_ns << "\n"
           << "      },\n"
           << "      \"memory\": {\n"
           << "        \"peak_rss_kb\": " << record.peak_rss_kb << ",\n"
           << "        \"current_rss_kb\": " << record.current_rss_kb
           << ",\n"
           << "        \"peak_rss_mib\": " << std::setprecision(2) << mb(record.peak_rss_kb)
           << "\n"
           << "      },\n"
           << "      \"combo_metrics\": [\n";
      for (size_t c = 0; c < record.combos.size(); ++c) {
        const ComboMetric& combo = record.combos[c];
        json << "        {\"combo_id\": \"" << json_escape(combo.key) << "\", "
             << "\"calls\": " << combo.calls << ", \"qps\": " << std::fixed
             << std::setprecision(1) << combo.qps << ", \"p95_ns\": " << combo.p95_ns
             << ", \"max_ns\": " << combo.max_ns << "}";
        if (c + 1 < record.combos.size()) json << ',';
        json << '\n';
      }
      json << "      ]\n    }";
      if (s + 1 < records.size()) json << ',';
      json << '\n';
    }
    json << "  ]\n}\n";

    std::ofstream json_out(out_json, std::ios::trunc);
    if (!json_out.good()) fail("cannot write JSON record: " + out_json);
    json_out << json.str();

    std::ostringstream md;
    md << "# 园林景观候选选择内核 — 可回看基准记录\n\n";
    md << "- 生成时间(UTC): `" << utc_now() << "`\n";
    md << "- 重放命令: `make benchmark`（或 `bash scripts/run_acceptance.sh`）\n";
    md << "- 编译: `" << __VERSION__ << "`，C++17 标准库，无第三方依赖\n";
    md << "- CPU: " << cpu_model() << "\n";
    md << "- 总体结论: **" << (acceptance_pass ? "PASS" : "FAIL") << "**\n\n";
    md << "## 验收阈值与汇总\n\n";
    md << "| 指标 | 阈值 | 实测 |\n|---|---:|---:|\n";
    md << "| 最大档 50k p95 | ≤ 1.000 ms | " << std::fixed << std::setprecision(4)
       << ms(xlarge.latency.p95_ns) << " ms |\n";
    md << "| 最大档 50k 最长 | ≤ 15.000 ms | " << ms(xlarge.latency.max_ns) << " ms |\n";
    md << "| 最大档批量吞吐 | ≥ 2000 qps | " << std::setprecision(1) << xlarge.latency.qps
       << " qps |\n";
    md << "| 最大/最小吞吐保留 | ≥ 60% | " << std::setprecision(2) << throughput_ratio * 100.0
       << "% |\n";
    md << "| 最大档峰值 RSS | ≤ 256 MiB | " << std::setprecision(2)
       << mb(xlarge.peak_rss_kb) << " MiB |\n";
    md << "| 最大-最小 RSS 增长 | ≤ 128 MiB | " << mb(memory_growth_kb) << " MiB |\n";
    md << "| 四档差异 | 缺失/多选/次序均 0 | missing=" << xlarge.missing
       << " extra=" << xlarge.extra << " order=" << xlarge.order_differences << "（最大档） |\n\n";

    md << "## 分档位结果\n\n";
    md << "| 档位 | 点数 | 比对查询 | 缺失 | 多选 | 次序差 | 十轮稳定性 | p95 ms | max ms | 50k QPS | 尾趋势 ρ | 峰值 RSS MiB |\n";
    md << "|---|---:|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|\n";
    for (const ScaleRecord& record : records) {
      md << "| `" << record.name << "` | " << record.point_count << " | "
         << record.diff_queries << " | " << record.missing << " | " << record.extra
         << " | " << record.order_differences << " | "
         << (record.stability_ok ? "10/10 一致" : "失败") << " | "
         << std::fixed << std::setprecision(4) << ms(record.latency.p95_ns) << " | "
         << ms(record.latency.max_ns) << " | " << std::setprecision(1)
         << record.latency.qps << " | " << std::setprecision(3) << record.tail_rho
         << " | " << std::setprecision(2) << mb(record.peak_rss_kb) << " |\n";
    }
    md << '\n';

    md << "## 检查项\n\n";
    for (const auto& [name, pass] : checks) {
      md << "- " << (pass ? "✅" : "❌") << " " << name << "\n";
    }
    md << '\n';

    md << "## 查询组合明细\n\n";
    md << "每个组合默认 2000 次调用、200 次预热；延迟样本为内核 `query_into` 热路径，"
          "另含 2000 次 `Kernel::query` 一次性公开 API 抽查。\n";
    for (const ScaleRecord& record : records) md << combo_table_markdown(record);

    md << "\n## 原始记录与复现产物\n\n";
    md << "- 机器可读总记录: `benchmarks/benchmark_record.json`\n";
    md << "- 分档摘要: `build/acceptance/bench-<scale>.summary.tsv`\n";
    md << "- 逐条差异报告: `build/acceptance/diff-<scale>.json`\n";
    md << "- 十轮稳定性报告: `build/acceptance/stability-<scale>.json`\n";
    md << "- 最大档 50k 逐次延迟: `benchmarks/latency-detail-xlarge-50k.tsv`\n";
    md << "- 最大档分块尾延迟: `benchmarks/tail-blocks-xlarge.tsv`\n";
    md << "- 固定种子清单与校验和: `build/acceptance/manifest-<scale>.json`\n";

    std::ofstream md_out(out_md, std::ios::trunc);
    if (!md_out.good()) fail("cannot write markdown record: " + out_md);
    md_out << md.str();

    std::cout << "report " << out_json << " and " << out_md
              << " acceptance_pass=" << (acceptance_pass ? "true" : "false")
              << " throughput_ratio=" << throughput_ratio
              << " memory_growth_mib=" << mb(memory_growth_kb) << '\n';
    return acceptance_pass ? 0 : 1;
  } catch (const std::exception& error) {
    fail(error.what());
  }
}
