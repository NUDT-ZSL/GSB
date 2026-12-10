// wxbench: 连续多轮送入同一投递序列，观测调用级吞吐、尾耗时与峰值常驻内存。
//
// 用法: wxbench --dir DATA --rounds 10 [--label base]
//   每轮: begin_round() 后连续调用 process_delivery 处理全部投递批次；
//   轮间不重启进程、不跳过批次；逐轮校验航线时段摘要与全局汇总一致；
//   输出并留存当前批次/轮次的有界资源摘要 resource_summary.txt。
#include "wx/kernel.h"

#include <algorithm>
#include <chrono>
#include <cinttypes>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

namespace {

struct Rss {
  uint64_t rss_kb = 0;
  uint64_t hwm_kb = 0;
};

Rss read_rss() {
  Rss r;
  FILE* f = std::fopen("/proc/self/status", "r");
  if (!f) return r;
  char line[256];
  while (std::fgets(line, sizeof line, f)) {
    if (std::strncmp(line, "VmRSS:", 6) == 0)
      r.rss_kb = std::strtoull(line + 6, nullptr, 10);
    else if (std::strncmp(line, "VmHWM:", 6) == 0)
      r.hwm_kb = std::strtoull(line + 6, nullptr, 10);
  }
  std::fclose(f);
  return r;
}

std::vector<std::vector<wx::DeliveryEntry>> load_deliveries(const std::string& dir,
                                                            uint32_t count) {
  std::vector<std::vector<wx::DeliveryEntry>> out(count);
  for (uint32_t d = 0; d < count; ++d) {
    char name[64];
    std::snprintf(name, sizeof name, "/deliveries/d_%05u.txt", d);
    FILE* f = std::fopen((dir + name).c_str(), "r");
    if (!f) { std::perror(name); std::exit(1); }
    unsigned long long off;
    unsigned len;
    while (std::fscanf(f, "%llu %u", &off, &len) == 2)
      out[d].push_back({off, len});
    std::fclose(f);
  }
  return out;
}

uint64_t meta_value(const std::string& dir, const char* key) {
  FILE* f = std::fopen((dir + "/meta.txt").c_str(), "r");
  if (!f) { std::perror("meta.txt"); std::exit(1); }
  char k[64];
  unsigned long long v, result = 0;
  while (std::fscanf(f, "%63[^=]=%llu\n", k, &v) == 2)
    if (std::strcmp(k, key) == 0) result = v;
  std::fclose(f);
  return result;
}

double p95(std::vector<double> v) {
  if (v.empty()) return 0;
  std::sort(v.begin(), v.end());
  size_t idx = (v.size() * 95 + 99) / 100;  // ceil(0.95n)
  if (idx == 0) idx = 1;
  return v[idx - 1];
}

}  // namespace

int main(int argc, char** argv) {
  std::string dir = "data";
  std::string label = "base";
  uint32_t rounds = 10;
  for (int i = 1; i + 1 < argc; i += 2) {
    std::string k = argv[i];
    if (k == "--dir") dir = argv[i + 1];
    else if (k == "--rounds") rounds = std::stoul(argv[i + 1]);
    else if (k == "--label") label = argv[i + 1];
  }

  const uint64_t n_deliveries = meta_value(dir, "deliveries");
  const uint64_t n_bulletins = meta_value(dir, "bulletins");
  auto batches = load_deliveries(dir, static_cast<uint32_t>(n_deliveries));
  const std::string pack_path = dir + "/pack.wxp";

  wx::Kernel kernel;
  uint64_t round1_peak_kb = 0;
  double worst_p95 = 0, worst_max = 0, worst_tput = 1e18;
  uint64_t worst_peak_kb = 0;
  bool consistent = true;
  std::vector<std::pair<uint32_t, int64_t>> round1_summary;
  int64_t round1_total = 0;

  FILE* summary_file = std::fopen((dir + "/resource_summary.txt").c_str(), "w");

  for (uint32_t round = 1; round <= rounds; ++round) {
    kernel.begin_round();
    std::vector<double> lat_ms;
    lat_ms.reserve(batches.size());
    uint64_t arrivals = 0;
    uint64_t peak_kb = 0;
    const auto t_round0 = std::chrono::steady_clock::now();
    for (const auto& entries : batches) {
      const auto t0 = std::chrono::steady_clock::now();
      arrivals += kernel.process_delivery(pack_path, entries);
      const auto t1 = std::chrono::steady_clock::now();
      lat_ms.push_back(
          std::chrono::duration<double, std::milli>(t1 - t0).count());
      peak_kb = std::max(peak_kb, read_rss().hwm_kb);
    }
    const auto t_round1 = std::chrono::steady_clock::now();
    const double round_s =
        std::chrono::duration<double>(t_round1 - t_round0).count();

    const double p95_ms = p95(lat_ms);
    const double max_ms = *std::max_element(lat_ms.begin(), lat_ms.end());
    const double tput = round_s > 0 ? arrivals / round_s : 0;

    // 逐轮一致性：航线时段摘要与全局汇总须与首轮一致
    std::vector<std::pair<uint32_t, int64_t>> snap(kernel.summary().begin(),
                                                   kernel.summary().end());
    std::sort(snap.begin(), snap.end());
    if (round == 1) {
      round1_summary = snap;
      round1_total = kernel.total_value();
      round1_peak_kb = peak_kb;
    } else {
      if (snap != round1_summary || kernel.total_value() != round1_total) {
        consistent = false;
        std::printf("第 %u 轮摘要与首轮不一致！\n", round);
      }
    }

    worst_p95 = std::max(worst_p95, p95_ms);
    worst_max = std::max(worst_max, max_ms);
    worst_tput = std::min(worst_tput, tput);
    worst_peak_kb = std::max(worst_peak_kb, peak_kb);

    const auto& st = kernel.stats();
    std::printf("[%s] 轮 %u/%u: 到达=%" PRIu64 " 吞吐=%.0f份/s p95=%.2fms "
                "max=%.2fms 峰值RSS=%.1fMiB(较首轮%+.1f%%)\n",
                label.c_str(), round, rounds, arrivals, tput, p95_ms, max_ms,
                peak_kb / 1024.0,
                round1_peak_kb ? 100.0 * ((double)peak_kb / round1_peak_kb - 1.0)
                               : 0.0);

    // 有界留存：仅当前批次与当前轮次关键统计，逐轮覆盖
    std::rewind(summary_file);
    std::fprintf(summary_file,
                 "label=%s round=%u/%u\n"
                 "bulletins=%llu arrivals=%llu deliveries=%llu\n"
                 "seg_hist(0,1,2-4,5-8,9-16,17-32,33+)=%llu,%llu,%llu,%llu,%llu,%llu,%llu\n"
                 "duplicates=%llu stale=%llu replaced=%llu duprev_ratio=%.4f\n"
                 "throughput_per_sec=%.0f\n"
                 "call_p95_ms=%.3f\ncall_max_ms=%.3f\n"
                 "call_peak_rss_mib=%.2f\n"
                 "round1_peak_rss_mib=%.2f\n"
                 "peak_rss_growth_pct=%.2f\n",
                 label.c_str(), round, rounds,
                 (unsigned long long)n_bulletins, (unsigned long long)arrivals,
                 (unsigned long long)n_deliveries,
                 (unsigned long long)st.seg_hist[0], (unsigned long long)st.seg_hist[1],
                 (unsigned long long)st.seg_hist[2], (unsigned long long)st.seg_hist[3],
                 (unsigned long long)st.seg_hist[4], (unsigned long long)st.seg_hist[5],
                 (unsigned long long)st.seg_hist[6],
                 (unsigned long long)st.duplicates, (unsigned long long)st.stale,
                 (unsigned long long)st.replaced,
                 arrivals ? (double)(st.duplicates + st.stale + st.replaced) / arrivals
                          : 0.0,
                 tput, p95_ms, max_ms, peak_kb / 1024.0, round1_peak_kb / 1024.0,
                 round1_peak_kb ? 100.0 * ((double)peak_kb / round1_peak_kb - 1.0) : 0.0);
    std::fflush(summary_file);
  }
  std::fclose(summary_file);

  const double growth =
      round1_peak_kb ? 100.0 * ((double)worst_peak_kb / round1_peak_kb - 1.0) : 0.0;
  std::printf("\n== %s 汇总（%u 轮）==\n", label.c_str(), rounds);
  std::printf("调用级吞吐(最差轮)=%.0f 份/s\n", worst_tput);
  std::printf("单次调用 p95(最差轮)=%.2f ms\n", worst_p95);
  std::printf("单次调用 max(最差轮)=%.2f ms\n", worst_max);
  std::printf("单次调用峰值 RSS(最差轮)=%.1f MiB，较首轮 %+.2f%%\n",
              worst_peak_kb / 1024.0, growth);
  std::printf("多轮摘要一致性=%s\n", consistent ? "一致" : "不一致");
  std::printf("资源摘要已留存 %s/resource_summary.txt\n", dir.c_str());
  return consistent ? 0 : 1;
}
